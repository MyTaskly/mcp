"""Date/time helpers shared by the MCP tools.

The backend stores task datetimes in UTC and returns them as ISO strings, while the
AI sends (and the user thinks in) the user's local time. These helpers convert
between the two.
"""

from datetime import date, datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Same default the backend uses when a user has no timezone.
DEFAULT_TIMEZONE = "Europe/Rome"


def is_valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def get_zone(name: Optional[str]) -> ZoneInfo:
    """Return the ZoneInfo for ``name``, falling back to the default timezone."""
    if name and is_valid_timezone(name):
        return ZoneInfo(name)
    return ZoneInfo(DEFAULT_TIMEZONE)


def parse_backend_datetime(value: Any) -> Optional[datetime]:
    """Parse a backend datetime (ISO string); naive values are UTC. None if invalid."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def to_local_iso(value: Any, zone: ZoneInfo) -> Any:
    """Convert a backend datetime to ISO 8601 in ``zone`` with explicit offset.

    Unparseable values are returned unchanged.
    """
    dt = parse_backend_datetime(value)
    if dt is None:
        return value
    return dt.astimezone(zone).isoformat(timespec="seconds")


def local_today(zone: ZoneInfo, now: Optional[datetime] = None) -> date:
    """Current calendar date in ``zone``."""
    return (now or datetime.now(timezone.utc)).astimezone(zone).date()
