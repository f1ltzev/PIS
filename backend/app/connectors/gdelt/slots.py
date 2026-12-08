"""GDELT 2.0 publishes one set of files every 15 minutes, named by the slot timestamp (UTC)."""
from datetime import UTC, datetime, timedelta

SLOT = timedelta(minutes=15)
FMT = "%Y%m%d%H%M%S"


def parse_slot(value: str) -> datetime:
    """'20261208070000' → aware UTC datetime. Raises ValueError if not a valid 15-minute slot."""
    if len(value) != 14 or not value.isdigit():
        raise ValueError(f"not a GDELT slot: {value!r}")
    dt = datetime.strptime(value, FMT).replace(tzinfo=UTC)
    if dt.minute % 15 or dt.second:
        raise ValueError(f"not aligned to 15 minutes: {value!r}")
    return dt


def format_slot(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(FMT)


def slot_range(start: datetime, end: datetime) -> list[str]:
    """Slots from start to end inclusive, oldest first."""
    out, cur = [], start
    while cur <= end:
        out.append(format_slot(cur))
        cur += SLOT
    return out


def parse_lastupdate(text: str, suffix: str) -> tuple[str, str, str]:
    """Find the file ending in `suffix` in a lastupdate*.txt listing → (slot, url, md5)."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].endswith(suffix):
            name = parts[2].rsplit("/", 1)[-1]
            slot = name[:14]
            parse_slot(slot)
            return slot, parts[2], parts[1].lower()
    raise ValueError(f"no *{suffix} entry in update listing")
