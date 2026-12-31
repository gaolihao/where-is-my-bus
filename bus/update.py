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


async def schedule(client: httpx.AsyncClient, name: str = "schedule.db") -> Path:
    reply = await client.get(CATALOGUE, params={"id": "merged-gtfs-ttc-routes-and-schedules"})
    url = next(r["url"] for r in reply.json()["result"]["resources"] if r["format"] == "ZIP")
    with tempfile.TemporaryDirectory() as folder:
        zipped = Path(folder) / "schedule.zip"
        async with client.stream("GET", url) as body:
            body.raise_for_status()
            with zipped.open("wb") as out:
                async for part in body.aiter_bytes(1 << 20):
                    out.write(part)
        print("Building the schedule file. This takes about a minute.")
        await asyncio.to_thread(load, zipped, DATA / name)
    print("Schedule ready.")
    return DATA / name


async def rules(client: httpx.AsyncClient) -> None:
    passages = []
    for path in PAGES:
        page = await client.get(SITE + path)
        if page.status_code in (403, 429):
            # They don't want more requests. Keep what we had, and try again another day.
            print("The TTC's site asked us to stop, so the rules pages stay as they were.")
            return
        if page.status_code == 200:
            passages += split(page.text, SITE + path)
        await asyncio.sleep(5)
    # The same box of text appears on many pages. The first page listed keeps it.
    unique = {p.text: p for p in reversed(passages)}
    Rules(reversed(unique.values())).save(DATA / "rules.json")
    print(f"{len(unique)} passages.")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("only", nargs="?", choices=["schedule", "rules"])
    only = parser.parse_args().only
    DATA.mkdir(exist_ok=True)
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        jobs = {"schedule": schedule, "rules": rules}
        await asyncio.gather(*(job(client) for name, job in jobs.items() if only in (None, name)))


if __name__ == "__main__":
    asyncio.run(main())
