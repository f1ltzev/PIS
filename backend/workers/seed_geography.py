"""Load the map's geography IDs into the database (idempotent).

    uv run python -m workers.seed_geography
"""
import json
import sys

from sqlalchemy.dialects.postgresql import insert

from app.core.config import BACKEND_DIR
from app.core.database import get_sessionmaker
from app.models import GeoCity, GeoCountry, GeoRegion

SEED = BACKEND_DIR / "seed" / "geography.json"


def upsert(session, model, rows, keys):
    for i in range(0, len(rows), 1000):
        stmt = insert(model).values(rows[i : i + 1000])
        session.execute(stmt.on_conflict_do_update(index_elements=["id"], set_={k: stmt.excluded[k] for k in keys}))


def main() -> int:
    data = json.loads(SEED.read_text(encoding="utf-8"))
    with get_sessionmaker()() as s, s.begin():
        upsert(s, GeoCountry, [{"id": c["id"], "name": c["name"], "fips": c["fips"]} for c in data["countries"]], ["name", "fips"])
        upsert(s, GeoRegion, [{"id": r["id"], "country_id": r["country_id"], "name": r["name"], "fips": r["fips"]} for r in data["regions"]],
               ["country_id", "name", "fips"])
        upsert(s, GeoCity, [{k: c[k] for k in ("id", "country_id", "region_id", "names", "lat", "lon")} for c in data["cities"]],
               ["country_id", "region_id", "names", "lat", "lon"])
    print(f"geography: {len(data['countries'])} countries, {len(data['regions'])} regions, {len(data['cities'])} cities")
    return 0


if __name__ == "__main__":
    sys.exit(main())
