import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from fontes.application.ports.questions import QuestionRepository
from fontes.application.ports.quota import DailyQuota

log = logging.getLogger(__name__)

DAY_SECONDS = 24 * 60 * 60


async def prune(questions: QuestionRepository, quota: DailyQuota, now: datetime, days: int) -> int:
    """Forget questions and quota rows older than `days`; returns the questions deleted."""
    cutoff = now - timedelta(days=days)
    deleted = await questions.delete_before(cutoff)
    await quota.forget_before(cutoff.date())
    return deleted


async def prune_forever(job: Callable[[], Awaitable[int]], interval: float = DAY_SECONDS) -> None:
    """Run `job` now and then every `interval` seconds; a failure is logged, not fatal."""
    while True:
        try:
            deleted = await job()
            log.info("retention: deleted %d old questions", deleted)
        except Exception:
            log.exception("retention: prune failed")
        await asyncio.sleep(interval)
