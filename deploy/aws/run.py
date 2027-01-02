"""Put Where Is My Bus on AWS, look at what it used, or take all of it down.

python3 deploy/aws/run.py up
python3 deploy/aws/run.py status
python3 deploy/aws/run.py down

Meant for AWS CloudShell, the terminal inside the AWS website, which is already signed in. That way
no AWS keys are ever made or saved on a computer.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
NAME = "where-is-my-bus"
REGION = "us-east-1"  # CloudFront's firewall and its $0 plan can only be set up from here
NEEDS = ["fastapi", "gtfs-realtime-bindings", "httpx", "mangum", "tzdata"]
KINDS = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}


def client(service: str):
    # Arranging the schedule takes a few minutes, and the answer only comes at the end.
    return boto3.client(
        service, region_name=REGION, config=Config(read_timeout=660, retries={"max_attempts": 1})
    )


def outputs() -> dict:
    stack = client("cloudformation").describe_stacks(StackName=NAME)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def exists() -> bool:
    try:
        client("cloudformation").describe_stacks(StackName=NAME)
    except ClientError as error:
        if "does not exist" in str(error):
            return False
        raise
    return True


def package(folder: Path) -> bytes:
    """The app and its libraries, as the zip file that Lambda wants."""
    inside = folder / "package"
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
        + ["--target", str(inside), "--only-binary=:all:", "--python-version", "3.13"]
        + ["--implementation", "cp", "--platform", "manylinux2014_x86_64", *NEEDS],
        check=True,
    )
    shutil.rmtree(inside / "bin", ignore_errors=True)
    skip = shutil.ignore_patterns("__pycache__")
    shutil.copytree(ROOT / "bus", inside / "bus", ignore=skip)
    shutil.copytree(ROOT / "web", inside / "web", ignore=skip)
    return Path(shutil.make_archive(str(folder / "app"), "zip", inside)).read_bytes()


def copies() -> int:
    """How many copies of the app may run at once. Small accounts can't set this, but they're
    already held to about ten."""
    limits = client("lambda").get_account_settings()["AccountLimit"]
    return 2 if limits["UnreservedConcurrentExecutions"] >= 102 else 0


def up(email: str) -> None:
    formation = client("cloudformation")
    if exists():
        state = formation.describe_stacks(StackName=NAME)["Stacks"][0]["StackStatus"]
        if state in ("ROLLBACK_COMPLETE", "ROLLBACK_FAILED"):
            raise SystemExit("The last try failed. Run `down` first, then `up` again.")
    print("1/4 Packing the app")
    with tempfile.TemporaryDirectory() as folder:
        code = package(Path(folder))
    print(f"    {len(code) / 1e6:.0f} MB")

    print("2/4 Setting up AWS. This takes about 10 minutes")
    asked = {
        "StackName": NAME,
        "TemplateBody": (Path(__file__).parent / "template.yaml").read_text(encoding="utf-8"),
        "Capabilities": ["CAPABILITY_IAM"],
        "Parameters": [
            {"ParameterKey": "Email", "ParameterValue": email},
            {"ParameterKey": "Copies", "ParameterValue": str(copies())},
        ],
    }
    try:
        if exists():
            formation.update_stack(**asked)
            formation.get_waiter("stack_update_complete").wait(StackName=NAME)
        else:
            formation.create_stack(**asked)
            formation.get_waiter("stack_create_complete").wait(StackName=NAME)
    except ClientError as error:
        if "No updates are to be performed" not in str(error):
            raise
    except Exception:
        explain(formation)
        raise SystemExit(
            "AWS undid the setup. Run `down` to clear away what's left of it."
        ) from None

    print("3/4 Sending the app")
    made, functions = outputs(), client("lambda")
    for part in ("web", "renew", "guard"):
        functions.update_function_code(FunctionName=f"{NAME}-{part}", ZipFile=code)
        functions.get_waiter("function_updated_v2").wait(FunctionName=f"{NAME}-{part}")
    files = client("s3")
    for file in sorted(f for f in (ROOT / "web").rglob("*") if f.is_file()):
        files.put_object(
            Bucket=made["Bucket"],
            Key=f"site/{file.relative_to(ROOT / 'web').as_posix()}",
            Body=file.read_bytes(),
            ContentType=KINDS.get(file.suffix, "application/octet-stream"),
            CacheControl="max-age=300",
        )
    run("guard")

    print("4/4 Getting the TTC's schedule. This takes a few minutes")
    print("   ", run("renew"))
    print(f"\nReady: {made['Address']}")


def run(part: str) -> dict:
    reply = client("lambda").invoke(FunctionName=f"{NAME}-{part}", Payload=b"{}")
    said = json.loads(reply["Payload"].read() or b"{}")
    if reply.get("FunctionError"):
        raise SystemExit(f"{part} failed: {said.get('errorMessage')}")
    return said


def explain(formation) -> None:
    for event in formation.describe_stack_events(StackName=NAME)["StackEvents"]:
        if event["ResourceStatus"].endswith("FAILED"):
            print(f"  {event['LogicalResourceId']}: {event.get('ResourceStatusReason', '')}")


def status() -> None:
    if not exists():
        print("Nothing is on AWS.")
        return
    found = run("guard")
    print(f"Address       {outputs().get('Address')}")
    print(f"The app is    {'on' if found['on'] else 'off until next month, to stay free'}")
    print(f"Computing     {found['gb_seconds']:,} of 400,000 free GB-seconds this month")
    print(f"Requests      {found['requests']:,} of 1,000,000 free this month")


def down() -> None:
    if not exists():
        print("Nothing is on AWS.")
        return
    formation = client("cloudformation")
    parts = formation.describe_stack_resources(StackName=NAME)["StackResources"]
    buckets = [
        p["PhysicalResourceId"]
        for p in parts
        if p["ResourceType"] == "AWS::S3::Bucket" and p["ResourceStatus"] != "DELETE_COMPLETE"
    ]
    for bucket in filter(None, buckets):
        boto3.resource("s3", region_name=REGION).Bucket(bucket).objects.all().delete()
    print("Deleting everything. This takes about 10 minutes")
    formation.delete_stack(StackName=NAME)
    try:
        formation.get_waiter("stack_delete_complete").wait(StackName=NAME)
    except Exception:
        explain(formation)
        raise SystemExit("Some of it is still there. Run `down` again in a few minutes.") from None
    print("Everything is gone.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=["up", "status", "down"])
    what = parser.parse_args().what
    if what == "up":
        email = input("Where should AWS write if anything ever costs money? Email: ").strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise SystemExit("That isn't an email address.")
        up(email)
    elif what == "status":
        status()
    elif input(f"Delete {NAME} and everything it stored on AWS? Type yes: ").strip() == "yes":
        down()


if __name__ == "__main__":
    main()
