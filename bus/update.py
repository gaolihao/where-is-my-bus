"""Download the TTC's schedule and its pages about fares and rules, from the official sources."""

import argparse
import asyncio
import tempfile
from pathlib import Path

import httpx

from .rules import PAGES, SITE, Rules, split
from .schedule import load

CATALOGUE = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action/package_show"
DATA = Path(__file__).resolve().parent.parent / "data"


async def schedule(
    client: httpx.AsyncClient, name: str = "schedule.db", folder: Path = DATA
) -> Path:
    reply = await client.get(CATALOGUE, params={"id": "merged-gtfs-ttc-routes-and-schedules"})
    url = next(r["url"] for r in reply.json()["result"]["resources"] if r["format"] == "ZIP")
    with tempfile.TemporaryDirectory() as temporary:
        zipped = Path(temporary) / "schedule.zip"
        async with client.stream("GET", url) as body:
            body.raise_for_status()
            with zipped.open("wb") as out:
                async for part in body.aiter_bytes(1 << 20):
                    out.write(part)
        print("Building the schedule file. This takes about a minute.")
        await asyncio.to_thread(load, zipped, folder / name)
    print("Schedule ready.")
    return folder / name


async def rules(
    client: httpx.AsyncClient, pages: list[str] | None = None, folder: Path = DATA
) -> None:
    """Read the pages, or only some of them. A page that can't be read stays as it was."""
    known: dict[str, list] = {}
    for p in Rules.open(folder / "rules.json").passages:
        known.setdefault(p.link, []).append(p)
    for path in [f"/{p.strip('/')}" for p in pages or PAGES]:
        try:
            page = await client.get(SITE + path)
        except httpx.HTTPError as error:
            print(f"Couldn't read {path}: {type(error).__name__}")
            continue
        if page.status_code in (403, 429):
            # They don't want more requests. Keep what we had, and try again another day.
            print("The TTC's site asked us to stop, so the other pages stay as they were.")
            break
        if page.status_code == 200 and (found := split(page.text, SITE + path)):
            known[SITE + path] = found
        await asyncio.sleep(5)
    # The same box of text appears on many pages. The first page listed keeps it.
    order = {SITE + path: i for i, path in enumerate(PAGES)}
    passages = [p for link in sorted(known, key=lambda k: order.get(k, 99)) for p in known[link]]
    unique = {p.text: p for p in reversed(passages)}
    if unique:
        Rules(reversed(unique.values())).save(folder / "rules.json")
    print(f"{len(unique)} passages.")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("only", nargs="?", choices=["schedule", "rules"])
    parser.add_argument("pages", nargs="*", help="read only these, such as by-law-no-1")
    parser.add_argument("--missing", action="store_true", help="only what isn't there yet")
    said = parser.parse_args()
    only = said.only
    DATA.mkdir(exist_ok=True)
    there = {n for n in ("schedule.db", "rules.json") if (DATA / n).exists()}
    if said.missing and there:
        jobs_left = {"schedule.db": "schedule", "rules.json": "rules"}
        left = [job for name, job in jobs_left.items() if name not in there]
        if not left:
            return
        only = left[0]
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        jobs = {"schedule": schedule, "rules": lambda c: rules(c, said.pages)}
        await asyncio.gather(*(job(client) for name, job in jobs.items() if only in (None, name)))


if __name__ == "__main__":
    asyncio.run(main())
