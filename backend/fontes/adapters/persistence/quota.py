from datetime import date

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fontes.adapters.persistence.models import DemoUsageRow

# One statement, so concurrent reserves cannot pass the cap: the update's WHERE is checked
# against the row as the winner of the conflict left it, and a refused update returns nothing.
_RESERVE = text(
    "INSERT INTO demo_usage (day, questions) VALUES (:day, 1) "
    "ON CONFLICT (day) DO UPDATE SET questions = demo_usage.questions + 1 "
    "WHERE demo_usage.questions < :cap RETURNING questions"
)


class SqlDailyQuota:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], cap: int) -> None:
        self._sessions = sessions
        self._cap = cap

    async def reserve(self, day: date) -> bool:
        if self._cap < 1:
            return False
        async with self._sessions.begin() as session:
            result = await session.execute(_RESERVE, {"day": day, "cap": self._cap})
            return result.first() is not None

    async def forget_before(self, day: date) -> None:
        async with self._sessions.begin() as session:
            await session.execute(delete(DemoUsageRow).where(DemoUsageRow.day < day))
