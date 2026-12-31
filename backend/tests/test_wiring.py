"""The real composition root must start and answer /health even when dependencies are down."""

import asyncio
import time

from httpx import ASGITransport, AsyncClient

from fontes.adapters.llm.claude import ClaudeLLM
from fontes.adapters.persistence.errors import database_unavailable
from fontes.config import Settings
from fontes.container import build_app, build_llm, build_worker
from tests.fakes import FakeEmbedder, FakeLLM

# 10.255.255.1 is a non-routable address: packets are silently dropped, so connects hang.
BLACK_HOLE = Settings(
    database_url="postgresql+asyncpg://fontes:fontes@10.255.255.1:5432/fontes",
    rabbitmq_url="amqp://fontes:fontes@10.255.255.1:5672/",
    health_check_timeout=0.5,
)


async def test_app_starts_and_reports_hung_dependencies() -> None:
    app = build_app(BLACK_HOLE)
    started = time.monotonic()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        r = await c.get("/health")
    assert time.monotonic() - started < 2.0
    assert r.status_code == 503
    checks = r.json()["checks"]
    assert set(checks) == {"database", "rabbitmq"}
    assert checks["database"] != "ok"
    assert checks["rabbitmq"] == "timeout"


async def test_demo_app_prunes_on_start() -> None:
    pruned = asyncio.Event()

    async def prune() -> int:
        pruned.set()
        return 0

    settings = Settings(
        _env_file=None,
        database_url=BLACK_HOLE.database_url,
        rabbitmq_url=BLACK_HOLE.rabbitmq_url,
        demo_mode=True,
        llm_provider="claude",
        anthropic_api_key="k",
    )
    app = build_app(settings, embedder=FakeEmbedder(), llm=FakeLLM(), prune=prune)
    async with app.router.lifespan_context(app):
        await asyncio.wait_for(pruned.wait(), timeout=2)


async def test_app_outside_demo_never_prunes() -> None:
    called = False

    async def prune() -> int:
        nonlocal called
        called = True
        return 0

    app = build_app(BLACK_HOLE, embedder=FakeEmbedder(), llm=FakeLLM(), prune=prune)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)
    assert not called


async def test_build_llm_picks_the_provider() -> None:
    ollama = build_llm(Settings(_env_file=None))
    claude = build_llm(
        Settings(
            _env_file=None,
            llm_provider="claude",
            anthropic_api_key="k",
            claude_model="claude-sonnet-5-5",
        )
    )
    try:
        assert ollama.provider == "ollama"
        assert isinstance(claude, ClaudeLLM)
        assert claude.model == "claude-sonnet-5-5"
    finally:
        await ollama.aclose()
        await claude.aclose()


async def test_worker_treats_an_unreachable_database_as_transient() -> None:
    worker = build_worker(BLACK_HOLE, embedder=FakeEmbedder())
    assert worker._consumer._transient is database_unavailable  # type: ignore[attr-defined]
