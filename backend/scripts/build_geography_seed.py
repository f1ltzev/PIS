"""Build backend/seed/geography.json: the map's geography IDs plus the codes needed to match
provider references to them.

    uv run python scripts/build_geography_seed.py

Inputs: public/data (the map's own IDs, always present) and raw/ Natural Earth GeoJSON
(FIPS codes and alternate city names; see the main README for where to get it).
The output is committed, so seeding the database does not need raw/.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "public" / "data"
RAW = ROOT / "raw"
OUT = ROOT / "backend" / "seed" / "geography.json"

# FIPS 10-4 codes missing from Natural Earth (FIPS_10 = -99) for countries GDELT reports under
# their own code. Codes shared by several map countries (NT: Curaçao and Sint Maarten) are left
# unmapped on purpose: an ambiguous code is not resolved by guessing.
FIPS_OVERRIDES = {"NOR": ["NO"], "ISR": ["IS"], "SDS": ["OD"], "PSX": ["WE", "GZ"]}
AMBIGUOUS = {"NT"}


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    if not RAW.exists():
        print("raw/ Natural Earth files are required to rebuild the seed", file=sys.stderr)
        return 1
    index = load(DATA / "index.json")["countries"]
    ne0 = {f["properties"]["ADM0_A3"]: f["properties"] for f in load(RAW / "ne_50m_admin_0_countries.geojson")["features"]}
    ne1 = {f["properties"]["adm1_code"]: f["properties"] for f in load(RAW / "ne_10m_admin_1_states_provinces.geojson")["features"]}
    nep = {str(f["properties"]["NE_ID"]): f["properties"] for f in load(RAW / "ne_10m_populated_places.geojson")["features"]}

    countries, regions, cities = [], [], []
    for c in index:
        fips = FIPS_OVERRIDES.get(c["id"])
        if fips is None:
            code = (ne0.get(c["id"]) or {}).get("FIPS_10")
            fips = [code] if code and code != "-99" and code not in AMBIGUOUS else []
        countries.append({"id": c["id"], "fips": fips, "name": c["name"]})

        path = DATA / "country" / f"{c['id']}.json"
        if not path.exists():
            continue
        raw = load(path)
        geoms = raw["regions"]["objects"]["regions"]["geometries"] if raw.get("regions") else []
        for g in geoms:
            p1 = ne1.get(g["id"], {})
            codes = {v for v in (p1.get("fips"), p1.get("fips_alt")) if v and v != "-99"}
            # GDELT writes US states with postal codes (USTX), Natural Earth with numeric FIPS (US48).
            iso = p1.get("iso_3166_2") or ""
            if c["id"] == "USA" and iso.startswith("US-") and len(iso) == 5:
                codes.add("US" + iso[3:])
            codes = sorted(codes)
            regions.append({"id": g["id"], "country_id": c["id"], "fips": codes, "name": g["properties"]["name"]})
        for ci in raw["cities"]:
            pp = nep.get(ci["id"], {})
            names = {ci.get("name"), ci.get("name_ru"), pp.get("NAMEASCII"), pp.get("NAME_EN"), *(pp.get("NAMEALT") or "").split("|")}
            cities.append({
                "id": ci["id"], "country_id": c["id"], "region_id": ci.get("region"),
                "lat": ci["lat"], "lon": ci["lon"], "names": sorted(n.strip() for n in names if n and n.strip()),
            })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": "Natural Earth via public/data", "countries": countries, "regions": regions, "cities": cities},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {len(countries)} countries ({sum(1 for c in countries if c['fips'])} with FIPS), "
          f"{len(regions)} regions ({sum(1 for r in regions if r['fips'])} with FIPS), {len(cities)} cities")
    return 0


if __name__ == "__main__":
    sys.exit(main())
