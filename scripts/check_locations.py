"""Compare locations.py with DataForSEO Labs' own country and language list (free call).

    make locations

Exit code 1 when they differ: update LABS_LOCATIONS in
packages/core/providers/dataforseo/locations.py.
"""

import asyncio
import sys

from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.locations import LABS_LOCATIONS, Location


async def main() -> int:
    client = DataForSeoClient()
    result = await client.get("/v3/dataforseo_labs/locations_and_languages")
    theirs = {
        row["country_iso_code"]: Location(
            row["location_name"],
            row["location_code"],
            tuple(lang["language_code"] for lang in row["available_languages"]),
        )
        for row in result.body["tasks"][0]["result"]
        if row.get("country_iso_code")
    }
    differences = 0
    for code in sorted(set(theirs) | set(LABS_LOCATIONS)):
        ours, live = LABS_LOCATIONS.get(code), theirs.get(code)
        if ours != live:
            differences += 1
            print(f"{code}: ours {ours}, DataForSEO {live}")
    print(f"{len(theirs)} Labs locations, {differences} differences (cost ${result.cost_usd})")
    return 1 if differences else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
