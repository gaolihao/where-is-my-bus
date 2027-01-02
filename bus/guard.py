"""Keeps the app on AWS free, by turning it off long before the free allowance runs out.

Amazon gives everybody 400,000 GB-seconds and 1,000,000 requests of Lambda each month, and charges
for more. It has no setting to stop there, so this looks every 15 minutes at what was used. Above
half of either one, the app gets no more copies to run on until the next month begins.
"""

import os
from datetime import UTC, datetime, timedelta

SECONDS, REQUESTS = 200_000, 500_000  # half of what's free


def used(metrics, functions: dict[str, int], now: datetime) -> tuple[float, float]:
    """GB-seconds and requests since the month began."""
    begun = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    seconds = requests = 0.0
    for name, memory in functions.items():

        def total(metric: str, name: str = name) -> float:
            points = metrics.get_metric_statistics(
                Namespace="AWS/Lambda",
                MetricName=metric,
                Dimensions=[{"Name": "FunctionName", "Value": name}],
                StartTime=begun,
                EndTime=now + timedelta(minutes=1),
                Period=86400,
                Statistics=["Sum"],
            )["Datapoints"]
            return sum(p["Sum"] for p in points)

        seconds += total("Duration") / 1000 * memory / 1024
        requests += total("Invocations")
    return seconds, requests


def check(metrics, functions_api, settings: dict[str, str], now: datetime) -> dict:
    web, copies = settings["WEB"], int(settings["COPIES"])
    sizes = dict(pair.split("=") for pair in settings["FUNCTIONS"].split(","))
    try:
        seconds, requests = used(metrics, {n: int(m) for n, m in sizes.items()}, now)
    except Exception:
        # Not knowing is treated as too much. The next look puts it right.
        functions_api.put_function_concurrency(FunctionName=web, ReservedConcurrentExecutions=0)
        raise
    allowed = functions_api.get_function_concurrency(FunctionName=web).get(
        "ReservedConcurrentExecutions"
    )
    on = seconds < SECONDS and requests < REQUESTS
    if not on and allowed != 0:
        functions_api.put_function_concurrency(FunctionName=web, ReservedConcurrentExecutions=0)
    elif on and allowed == 0:
        if copies:
            functions_api.put_function_concurrency(
                FunctionName=web, ReservedConcurrentExecutions=copies
            )
        else:
            functions_api.delete_function_concurrency(FunctionName=web)
    return {"on": on, "gb_seconds": round(seconds), "requests": round(requests)}


def handler(event: dict, context: object) -> dict:
    import boto3

    found = check(
        boto3.client("cloudwatch"), boto3.client("lambda"), dict(os.environ), datetime.now(UTC)
    )
    print(found)
    return found
