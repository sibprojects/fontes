from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from fontes.api.app import create_app
from fontes.api.demo import PRIVATE_HISTORY, READ_ONLY, VisitorLimiter
from fontes.application.documents import DocumentService
from tests.api.test_ask import Env
from tests.fakes import FakeLLM, FakePublisher, InMemoryDailyQuota, InMemoryFileStorage
from tests.sse import parse_sse


@pytest.fixture
def env() -> Env:
    return Env(FakeLLM(["The answer ", "is X [1]."]))


async def _client(env: Env, demo: bool) -> AsyncIterator[AsyncClient]:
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
        limiter=VisitorLimiter(10, 60),
        quota=InMemoryDailyQuota(100),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture
async def demo(env: Env) -> AsyncIterator[AsyncClient]:
    async for client in _client(env, True):
        yield client


async def test_document_writes_are_refused(env: Env, demo: AsyncClient) -> None:
    await env.add_ready()
    before = await env.docs.list()
    doc_id = before[0].id
    refused = [
        await demo.post("/documents", files={"file": ("a.md", b"# hi")}),
        await demo.post("/documents/url", json={"url": "https://example.com/a"}),
        await demo.delete(f"/documents/{doc_id}"),
        await demo.post(f"/documents/{doc_id}/retry"),
    ]
    for r in refused:
        assert r.status_code == 403
        assert r.json() == {"detail": READ_ONLY}
    assert await env.docs.list() == before


async def test_reads_still_work(env: Env, demo: AsyncClient) -> None:
    await env.add_ready()
    doc_id = (await env.docs.list())[0].id
    assert (await demo.get("/documents")).status_code == 200
    assert (await demo.get(f"/documents/{doc_id}/chunks")).status_code == 200
    r = await demo.post("/ask", json={"question": "What is X?"})
    qid = parse_sse(r.text)[-1][1]["question_id"]
    assert (await demo.get(f"/questions/{qid}")).status_code == 200


async def test_shared_history_is_refused(demo: AsyncClient) -> None:
    r = await demo.get("/questions")
    assert r.status_code == 403
    assert r.json() == {"detail": PRIVATE_HISTORY}


async def test_config_reports_the_mode(env: Env, demo: AsyncClient) -> None:
    assert (await demo.get("/config")).json() == {
        "demo": True,
        "provider": "fake",
        "model": FakeLLM.model,
        "question_max_chars": 2000,
    }
    async for client in _client(env, False):
        assert (await client.get("/config")).json() == {
            "demo": False,
            "provider": "fake",
            "model": FakeLLM.model,
            "question_max_chars": 2000,
        }


async def test_outside_demo_nothing_is_refused(env: Env) -> None:
    async for client in _client(env, False):
        r = await client.post("/documents/url", json={"url": "https://example.com/a"})
        assert r.status_code != 403
        assert (await client.get("/questions")).status_code == 200
        assert (await client.delete(f"/documents/{uuid4()}")).status_code != 403
