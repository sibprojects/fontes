"""Cases every DailyQuota must pass, with a cap of 2.

Imported by tests/test_fakes.py (in-memory fake) and by the integration tests (Postgres);
each module provides its own `quota` fixture.
"""

from datetime import date

from fontes.application.ports.quota import DailyQuota

D1 = date(2026, 12, 1)
D2 = date(2026, 12, 2)


async def test_reserves_up_to_the_cap(quota: DailyQuota) -> None:
    assert [await quota.reserve(D1) for _ in range(3)] == [True, True, False]


async def test_a_new_day_starts_at_zero(quota: DailyQuota) -> None:
    for _ in range(2):
        assert await quota.reserve(D1)
    assert not await quota.reserve(D1)
    assert await quota.reserve(D2)


async def test_forget_before_keeps_that_day(quota: DailyQuota) -> None:
    for _ in range(2):
        assert await quota.reserve(D1)
        assert await quota.reserve(D2)
    await quota.forget_before(D2)
    assert not await quota.reserve(D2)
    assert await quota.reserve(D1)
