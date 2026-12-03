from collections.abc import AsyncIterator
from datetime import date

import pytest
from httpx import ASGITransport, AsyncClient

from fontes.api.app import create_app
from fontes.api.demo import DAILY_CAP, PER_DAY, PER_MINUTE, VisitorLimiter
from fontes.application.documents import DocumentService
from tests.api.test_ask import Env
from tests.fakes import FakeLLM, FakePublisher, InMemoryDailyQuota, InMemoryFileStorage


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env() -> Env:
    return Env(FakeLLM(["The answer ", "is X [1]."]))


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def quota() -> InMemoryDailyQuota:
    return InMemoryDailyQuota(1000)


async def _client(
    env: Env, demo: bool, clock: Clock, quota: InMemoryDailyQuota
) -> AsyncIterator[AsyncClient]:
    documents = DocumentService(
        env.docs, InMemoryFileStorage(), env.chunks, FakePublisher(), max_upload_bytes=100
    )
    app = create_app(
        [],
        health_timeout=1.0,
        documents=documents,
        max_upload_bytes=100,
        max_attempts=3,
        ask=env.ask,
        question_max_chars=2000,
        demo=demo,
        limiter=VisitorLimiter(10, 60, clock),
        quota=quota,
        today=lambda: date(2026, 12, 1),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture
async def c(env: Env, clock: Clock, quota: InMemoryDailyQuota) -> AsyncIterator[AsyncClient]:
    await env.add_ready()
    async for client in _client(env, True, clock, quota):
        yield client


async def _ask(
    c: AsyncClient, ip: str | None = None, question: str = "What is X?"
) -> tuple[int, str]:
    headers = {"X-Forwarded-For": ip} if ip else {}
    r = await c.post("/ask", json={"question": question}, headers=headers)
    return r.status_code, r.text


async def test_eleventh_question_in_a_minute_is_429(env: Env, c: AsyncClient) -> None:
    for _ in range(10):
        assert (await _ask(c))[0] == 200
    r = await c.post("/ask", json={"question": "What is X?"})
    assert r.status_code == 429
    assert r.json() == {"detail": PER_MINUTE}
    assert len(env.llm.calls) == 10


async def test_a_minute_later_asking_works_again(c: AsyncClient, clock: Clock) -> None:
    for _ in range(10):
        await _ask(c)
    assert (await _ask(c))[0] == 429
    clock.now += 61
    assert (await _ask(c))[0] == 200


async def test_sixty_first_in_a_day_is_429(c: AsyncClient, clock: Clock) -> None:
    for _ in range(60):
        assert (await _ask(c))[0] == 200
        clock.now += 61
    r = await c.post("/ask", json={"question": "What is X?"})
    assert r.status_code == 429
    assert r.json() == {"detail": PER_DAY.format(n=60)}
    clock.now += 86_400
    assert (await _ask(c))[0] == 200


async def test_visitors_are_limited_separately(c: AsyncClient) -> None:
    for _ in range(10):
        assert (await _ask(c, "1.1.1.1"))[0] == 200
    assert (await _ask(c, "1.1.1.1"))[0] == 429
    assert (await _ask(c, "2.2.2.2"))[0] == 200


async def test_client_ip_is_the_first_forwarded_entry(c: AsyncClient) -> None:
    for i in range(10):
        assert (await _ask(c, f"1.1.1.1, 172.18.0.{i}"))[0] == 200
    assert (await _ask(c, "1.1.1.1, 172.18.0.99"))[0] == 429
    assert (await _ask(c, "3.3.3.3, 172.18.0.5"))[0] == 200


async def test_daily_cap_is_429_before_the_model_is_called(env: Env, clock: Clock) -> None:
    await env.add_ready()
    quota = InMemoryDailyQuota(1)
    async for c in _client(env, True, clock, quota):
        assert (await _ask(c))[0] == 200
        r = await c.post("/ask", json={"question": "What is X?"})
        assert r.status_code == 429
        assert r.json() == {"detail": DAILY_CAP}
        assert len(env.llm.calls) == 1


async def test_an_empty_question_uses_no_slot(c: AsyncClient, quota: InMemoryDailyQuota) -> None:
    for _ in range(12):
        status, _ = await _ask(c, question="   ")
        assert status == 422
    assert quota.used == {}
    assert (await _ask(c))[0] == 200


async def test_an_unknown_follow_up_uses_no_slot(c: AsyncClient, quota: InMemoryDailyQuota) -> None:
    r = await c.post(
        "/ask",
        json={"question": "What is X?", "follow_up_of": "00000000-0000-0000-0000-000000000000"},
    )
    assert r.status_code == 422
    assert quota.used == {}


async def test_outside_demo_there_are_no_limits(
    env: Env, clock: Clock, quota: InMemoryDailyQuota
) -> None:
    await env.add_ready()
    async for c in _client(env, False, clock, InMemoryDailyQuota(1)):
        for _ in range(15):
            status, text = await _ask(c)
            assert status == 200
            assert "verdict" in text
    assert len(env.llm.calls) == 15
