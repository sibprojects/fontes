from datetime import UTC, date, datetime, timedelta

from fontes.application.retention import prune
from tests.fakes import InMemoryDailyQuota, InMemoryQuestionRepository
from tests.question_repository_contract import make_answer

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


async def test_prune_deletes_old_questions_and_quota_rows() -> None:
    questions = InMemoryQuestionRepository()
    old = make_answer(NOW - timedelta(days=8))
    fresh = make_answer(NOW - timedelta(days=6))
    await questions.add(old)
    await questions.add(fresh)
    quota = InMemoryDailyQuota(cap=5)
    for day in (date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 10)):
        await quota.reserve(day)

    assert await prune(questions, quota, NOW, days=7) == 1

    assert list(questions.rows) == [fresh.id]
    assert set(quota.used) == {date(2026, 12, 3), date(2026, 12, 10)}
