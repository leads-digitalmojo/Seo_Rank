"""Compare locations.py with DataForSEO Labs' and the SERP API's own lists (free calls).

    make locations

Exit code 1 when they differ: update LABS_LOCATIONS in
packages/core/providers/dataforseo/locations.py.
"""

import asyncio
import sys

from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.locations import LABS_LOCATIONS, Location, serp_language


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
    differences += await check_serp(client)
    return 1 if differences else 0


async def check_serp(client: DataForSeoClient) -> int:
    """Rank checks send the same country and language codes to the SERP API (free calls)."""
    locations = await client.get("/v3/serp/google/locations")
    languages = await client.get("/v3/serp/google/languages")
    # Top-level places only; Hong Kong and Taiwan are typed "Region" there.
    countries = {
        row["location_code"]
        for row in locations.body["tasks"][0]["result"]
        if row.get("location_code_parent") is None
    }
    codes = {row["language_code"] for row in languages.body["tasks"][0]["result"]}
    missing = 0
    for iso, loc in sorted(LABS_LOCATIONS.items()):
        if loc.code not in countries:
            missing += 1
            print(f"{iso}: location {loc.code} is not a SERP country")
        for lang in loc.languages:
            if serp_language(lang) not in codes:
                missing += 1
                print(f"{iso}: language {lang!r} is not a SERP language")
    print(f"SERP: {len(countries)} countries, {len(codes)} languages, {missing} problems")
    return missing


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
