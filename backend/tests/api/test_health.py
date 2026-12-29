import asyncio
import logging
import time

import pytest

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from fontes.api.app import create_app
from fontes.application.documents import DocumentService
from fontes.application.ports.health import HealthCheck
from tests.fakes import (
    FakePublisher,
    InMemoryChunkRepository,
    InMemoryDocumentRepository,
    InMemoryFileStorage,
    fake_ask_service,
)


class OkCheck:
    def __init__(self, name: str) -> None:
        self.name = name

    async def check(self) -> None:
        return None


class FailCheck:
    def __init__(self, name: str, msg: str) -> None:
        self.name = name
        self.msg = msg

    async def check(self) -> None:
        raise RuntimeError(self.msg)


class SlowCheck:
    def __init__(self, name: str) -> None:
        self.name = name

    async def check(self) -> None:
        await asyncio.sleep(10)


def health_app(checks: list[HealthCheck], health_timeout: float) -> FastAPI:
    repo = InMemoryDocumentRepository()
    service = DocumentService(
        repo, InMemoryFileStorage(), InMemoryChunkRepository(repo), FakePublisher(), 100
    )
    return create_app(
        checks,
        health_timeout,
        documents=service,
        max_upload_bytes=100,
        max_attempts=3,
        ask=fake_ask_service(repo),
        question_max_chars=2000,
    )


def client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_health_ok() -> None:
    app = health_app([OkCheck("database"), OkCheck("rabbitmq")], health_timeout=1.0)
    async with client(app) as c:
        r = await c.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "checks": {"database": "ok", "rabbitmq": "ok"}}


async def test_health_reports_error_type_only(caplog: pytest.LogCaptureFixture) -> None:
    app = health_app(
        [
            OkCheck("database"),
            FailCheck("rabbitmq", "connect to 10.0.0.5:5432 password=s3cret failed"),
        ],
        health_timeout=1.0,
    )
    with caplog.at_level(logging.WARNING):
        async with client(app) as c:
            r = await c.get("/health")
    assert r.status_code == 503
    assert r.json() == {
        "status": "fail",
        "checks": {"database": "ok", "rabbitmq": "RuntimeError"},
    }
    assert "10.0.0.5" not in r.text
    assert "s3cret" not in r.text
    assert any(
        rec.levelno == logging.WARNING and "rabbitmq" in rec.getMessage() for rec in caplog.records
    )


async def test_health_timeout_and_ok_unchanged() -> None:
    app = health_app([SlowCheck("database"), OkCheck("rabbitmq")], health_timeout=0.1)
    async with client(app) as c:
        r = await c.get("/health")
    assert r.json()["checks"] == {"database": "timeout", "rabbitmq": "ok"}


async def test_health_times_out_slow_check() -> None:
    app = health_app([SlowCheck("database")], health_timeout=0.1)
    started = time.monotonic()
    async with client(app) as c:
        r = await c.get("/health")
    assert time.monotonic() - started < 1.0
    assert r.status_code == 503
    assert r.json()["checks"]["database"] == "timeout"
