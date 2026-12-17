"""HTTP client for user-related endpoints."""

import logging
import time
from typing import Dict, Tuple

from .base import BackendError, BaseClient
from src.utils.dates import DEFAULT_TIMEZONE, is_valid_timezone

logger = logging.getLogger(__name__)


class UserClient(BaseClient):
    """Client for the current user's profile endpoints."""

    # Timezones change rarely: cache them to avoid one extra backend call per tool call.
    timezone_ttl_seconds = 600.0

    def __init__(self) -> None:
        self._timezones: Dict[int, Tuple[str, float]] = {}

    async def get_timezone(self, user_id: int) -> str:
        """
        Return the user's IANA timezone (e.g. "Europe/Rome").

        The backend interprets naive datetimes received from the AI in this timezone and
        stores them in UTC, so the same zone is used to present dates back to the model.
        Falls back to the backend default ("Europe/Rome") if it cannot be read.
        """
        cached = self._timezones.get(user_id)
        now = time.monotonic()
        if cached and now - cached[1] < self.timezone_ttl_seconds:
            return cached[0]

        tz_name = DEFAULT_TIMEZONE
        try:
            token = await self._get_user_token(user_id)
            info = await self._get("/auth/current_user_info", token)
            candidate = (info or {}).get("timezone")
            if candidate and is_valid_timezone(candidate):
                tz_name = candidate
        except BackendError as exc:
            logger.warning("Cannot read timezone for user %s, using %s: %s", user_id, tz_name, exc)
            # Do not cache the fallback: retry on the next call.
            return tz_name

        self._timezones[user_id] = (tz_name, now)
        return tz_name


# Global client instance
user_client = UserClient()
