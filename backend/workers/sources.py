"""Sync the source manifest into source_registry and print each source's freshness.

    uv run python -m workers.sources
"""
import sys

from app.core.database import get_sessionmaker
from app.sources.registry import source_health, sync_registry


def main() -> int:
    sessions = get_sessionmaker()
    with sessions() as s, s.begin():
        n = sync_registry(s)
    print(f"synced {n} sources")
    with sessions() as s:
        for h in source_health(s):
            last = h["last_success_at"].isoformat(timespec="minutes") if h["last_success_at"] else "-"
            flag = "" if h["enabled"] else " (disabled)"
            print(f"{h['source_id']:24} {h['source_class']:22} {h['freshness']:12} last ok {last}{flag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
