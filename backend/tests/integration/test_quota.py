import asyncio
from collections.abc import AsyncIterator
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from fontes.adapters.persistence.quota import SqlDailyQuota
from fontes.config import Settings
from tests.quota_contract import (  # noqa: F401
    test_a_new_day_starts_at_zero,
    test_forget_before_keeps_that_day,
    test_reserves_up_to_the_cap,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def engine(migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(Settings().database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE demo_usage"))
    yield engine
    await engine.dispose()


def _quota(engine: AsyncEngine, cap: int) -> SqlDailyQuota:
    return SqlDailyQuota(async_sessionmaker(engine, expire_on_commit=False), cap)


@pytest.fixture
def quota(engine: AsyncEngine) -> SqlDailyQuota:
    return _quota(engine, 2)


async def test_concurrent_reserves_never_pass_the_cap(engine: AsyncEngine) -> None:
    quota = _quota(engine, 5)
    results = await asyncio.gather(*(quota.reserve(date(2026, 12, 1)) for _ in range(20)))
    assert results.count(True) == 5
