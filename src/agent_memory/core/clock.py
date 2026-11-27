"""Wall-clock time source."""

from datetime import datetime, timezone


class SystemClock:
    """Current UTC time; the default ``Clock``."""

    def now_utc(self) -> datetime:
        return datetime.now(timezone.utc)
