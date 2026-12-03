from datetime import date
from typing import Protocol


class DailyQuota(Protocol):
    """A cap on how many questions the whole service answers per day."""

    async def reserve(self, day: date) -> bool:
        """Take one slot for `day`; False once the cap is reached. Atomic."""
        ...

    async def forget_before(self, day: date) -> None:
        """Drop the counts of days earlier than `day`."""
        ...
