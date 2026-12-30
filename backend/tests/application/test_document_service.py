import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from fontes.application.documents import (
    DocumentNotFoundError,
    DocumentNotRetryableError,
    DocumentService,
    EmptyFileError,
    FileTooLargeError,
)
from fontes.domain.chunks import Chunk
from fontes.domain.documents import Document, DocumentStatus, UnsupportedSourceError
from tests.fakes import (
    DeleteFailsStorage,
    FakePublisher,
    InMemoryChunkRepository,
    InMemoryDocumentRepository,
    InMemoryFileStorage,
)

T0 = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=1)


@pytest.fixture
def repo() -> InMemoryDocumentRepository:
    return InMemoryDocumentRepository()


@pytest.fixture
def storage() -> InMemoryFileStorage:
    return InMemoryFileStorage()


@pytest.fixture
def publisher() -> FakePublisher:
    return FakePublisher()


@pytest.fixture
def chunks(repo: InMemoryDocumentRepository) -> InMemoryChunkRepository:
    return InMemoryChunkRepository(repo)


@pytest.fixture
def svc(
    repo: InMemoryDocumentRepository,
    storage: InMemoryFileStorage,
    chunks: InMemoryChunkRepository,
    publisher: FakePublisher,
) -> DocumentService:
    return DocumentService(repo, storage, chunks, publisher, max_upload_bytes=100, clock=lambda: T0)


async def test_upload_stores_file_and_queues_document(
    svc: DocumentService, repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    r = await svc.upload("a.pdf", b"%PDF-1")
    assert r.created and r.document.status == DocumentStatus.QUEUED
    assert r.document.storage_key is not None
    assert storage.files[r.document.storage_key] == b"%PDF-1"
    assert await repo.get(r.document.id) == r.document
    assert r.document.content_hash == hashlib.sha256(b"%PDF-1").hexdigest()


async def test_upload_duplicate_returns_existing(
    svc: DocumentService, repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    first = await svc.upload("a.pdf", b"same")
    second = await svc.upload("b.pdf", b"same")
    assert not second.created and second.document.id == first.document.id
    assert len(storage.files) == 1 and len(await repo.list()) == 1


async def test_upload_rejects_empty(svc: DocumentService) -> None:
    with pytest.raises(EmptyFileError):
        await svc.upload("a.pdf", b"")


async def test_upload_rejects_too_large(svc: DocumentService) -> None:
    await svc.upload("a.pdf", b"x" * 100)  # exactly at the limit is fine
    with pytest.raises(FileTooLargeError):
        await svc.upload("b.pdf", b"y" * 101)


async def test_upload_rejects_unsupported_before_storing(
    svc: DocumentService, storage: InMemoryFileStorage
) -> None:
    with pytest.raises(UnsupportedSourceError):
        await svc.upload("a.doc", b"x")
    assert storage.files == {}


async def test_upload_removes_file_when_row_insert_fails(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    async def broken_add(doc: Document) -> None:
        raise RuntimeError("db down")

    repo.add = broken_add  # type: ignore[method-assign]
    svc = DocumentService(
        repo,
        storage,
        InMemoryChunkRepository(repo),
        FakePublisher(),
        max_upload_bytes=100,
        clock=lambda: T0,
    )
    with pytest.raises(RuntimeError, match="db down"):
        await svc.upload("a.pdf", b"x")
    assert storage.files == {}


async def test_add_url_and_duplicate(svc: DocumentService) -> None:
    a = await svc.add_url("https://e.com/x")
    b = await svc.add_url(" https://e.com/x ")
    assert a.created and not b.created and a.document.id == b.document.id


async def test_list_newest_first(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    times = iter([T0, T0, T1, T1])  # created, published, for each of the two documents
    svc = DocumentService(
        repo,
        storage,
        InMemoryChunkRepository(repo),
        FakePublisher(),
        max_upload_bytes=100,
        clock=lambda: next(times),
    )
    first = await svc.upload("a.pdf", b"1")
    second = await svc.add_url("https://e.com/x")
    assert await svc.list() == [second.document, first.document]


async def test_delete_removes_row_and_file(
    svc: DocumentService, repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    r = await svc.upload("a.pdf", b"x")
    await svc.delete(r.document.id)
    assert await repo.get(r.document.id) is None and storage.files == {}


async def test_delete_tolerates_missing_file(
    svc: DocumentService, repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    r = await svc.upload("a.pdf", b"x")
    storage.files.clear()
    await svc.delete(r.document.id)
    assert await repo.get(r.document.id) is None


async def test_delete_url_document_has_no_file(
    svc: DocumentService, repo: InMemoryDocumentRepository
) -> None:
    r = await svc.add_url("https://e.com/x")
    await svc.delete(r.document.id)
    assert await repo.get(r.document.id) is None


async def test_delete_unknown_raises(svc: DocumentService) -> None:
    with pytest.raises(DocumentNotFoundError):
        await svc.delete(uuid4())


async def test_concurrent_duplicate_upload_returns_existing(
    svc: DocumentService, repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    # Simulate the race: the other request inserts between our lookup and our insert.
    first = await svc.upload("a.pdf", b"same")

    async def lookup_misses_once(content_hash: str) -> Document | None:
        repo.find_by_hash = original  # type: ignore[method-assign]
        return None

    original = repo.find_by_hash
    repo.find_by_hash = lookup_misses_once  # type: ignore[method-assign]
    second = await svc.upload("b.pdf", b"same")
    assert not second.created and second.document.id == first.document.id
    assert list(storage.files) == [first.document.storage_key]


async def test_concurrent_duplicate_url_returns_existing(
    svc: DocumentService, repo: InMemoryDocumentRepository
) -> None:
    first = await svc.add_url("https://e.com/x")

    async def lookup_misses_once(url: str) -> Document | None:
        repo.find_by_url = original  # type: ignore[method-assign]
        return None

    original = repo.find_by_url
    repo.find_by_url = lookup_misses_once  # type: ignore[method-assign]
    second = await svc.add_url("https://e.com/x")
    assert not second.created and second.document.id == first.document.id


async def test_upload_publishes_new_document(
    svc: DocumentService, publisher: FakePublisher
) -> None:
    r = await svc.upload("a.pdf", b"x")
    assert publisher.published == [r.document.id]


async def test_duplicate_upload_does_not_publish(
    svc: DocumentService, publisher: FakePublisher
) -> None:
    first = await svc.upload("a.pdf", b"same")
    await svc.upload("b.pdf", b"same")
    assert publisher.published == [first.document.id]


async def test_add_url_publishes(svc: DocumentService, publisher: FakePublisher) -> None:
    a = await svc.add_url("https://e.com/x")
    await svc.add_url("https://e.com/x")
    assert publisher.published == [a.document.id]


async def test_upload_succeeds_when_publish_fails(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), FakePublisher(fail=True), max_upload_bytes=100
    )
    r = await svc.upload("a.pdf", b"x")
    assert r.created
    stored = await repo.get(r.document.id)
    assert stored is not None and stored.status == DocumentStatus.QUEUED


async def test_upload_marks_published_after_confirm(
    svc: DocumentService, repo: InMemoryDocumentRepository
) -> None:
    r = await svc.upload("a.pdf", b"x")
    stored = await repo.get(r.document.id)
    assert stored is not None and stored.published_at == T0


async def test_upload_leaves_unpublished_when_publish_fails(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), FakePublisher(fail=True), max_upload_bytes=100
    )
    r = await svc.upload("a.pdf", b"x")
    assert r.created
    stored = await repo.get(r.document.id)
    assert stored is not None and stored.published_at is None


async def test_add_url_marks_published_after_confirm(
    svc: DocumentService, repo: InMemoryDocumentRepository
) -> None:
    r = await svc.add_url("https://e.com/x")
    stored = await repo.get(r.document.id)
    assert stored is not None and stored.published_at == T0


async def test_add_url_leaves_unpublished_when_publish_fails(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), FakePublisher(fail=True), max_upload_bytes=100
    )
    r = await svc.add_url("https://e.com/x")
    assert r.created
    stored = await repo.get(r.document.id)
    assert stored is not None and stored.published_at is None


class HangingPublisher:
    """A broker that accepts the connection but never confirms (e.g. a disk alarm)."""

    async def publish_ingest(self, document_id: UUID) -> None:
        await asyncio.Event().wait()


async def test_upload_does_not_hang_when_publish_never_confirms(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    svc = DocumentService(
        repo,
        storage,
        InMemoryChunkRepository(repo),
        HangingPublisher(),
        max_upload_bytes=100,
        publish_timeout=0.05,
    )
    r = await asyncio.wait_for(svc.upload("a.pdf", b"x"), timeout=2)
    assert r.created
    stored = await repo.get(r.document.id)
    assert stored is not None and stored.status == DocumentStatus.QUEUED


async def test_list_chunks_in_order(svc: DocumentService, chunks: InMemoryChunkRepository) -> None:
    doc = (await svc.add_url("https://e.com/x")).document
    await chunks.replace(doc.id, [Chunk(1, "b"), Chunk(0, "a")], [[0.0], [0.0]])
    assert [c.text for c in await svc.list_chunks(doc.id)] == ["a", "b"]


async def test_list_chunks_unknown_raises(svc: DocumentService) -> None:
    with pytest.raises(DocumentNotFoundError):
        await svc.list_chunks(uuid4())


async def _failed(repo: InMemoryDocumentRepository) -> Document:
    doc = Document.from_url("https://e.com/x", now=T0)
    await repo.add(doc)
    for _ in range(3):
        await repo.start_processing(doc.id)
    await repo.set_status(doc.id, DocumentStatus.FAILED, "boom")
    failed = await repo.get(doc.id)
    assert failed is not None and failed.attempts == 3
    return failed


async def test_retry_resets_a_failed_document_and_publishes_it(
    svc: DocumentService, repo: InMemoryDocumentRepository, publisher: FakePublisher
) -> None:
    doc = await _failed(repo)
    returned = await svc.retry(doc.id)
    stored = await repo.get(doc.id)
    assert stored is not None
    for d in (returned, stored):
        assert (d.status, d.attempts, d.error) == (DocumentStatus.QUEUED, 0, None)
    assert stored.published_at == T0
    assert publisher.published == [doc.id]


async def test_retry_with_broker_down_leaves_it_for_the_relay(
    repo: InMemoryDocumentRepository, storage: InMemoryFileStorage
) -> None:
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), FakePublisher(fail=True), max_upload_bytes=100
    )
    doc = await _failed(repo)
    returned = await svc.retry(doc.id)
    assert returned.status == DocumentStatus.QUEUED
    stored = await repo.get(doc.id)
    assert stored is not None and stored.published_at is None


async def test_retry_of_a_queued_document_is_refused_and_publishes_nothing(
    svc: DocumentService, repo: InMemoryDocumentRepository, publisher: FakePublisher
) -> None:
    doc = (await svc.add_url("https://e.com/y")).document
    publisher.published.clear()
    before = await repo.get(doc.id)
    with pytest.raises(DocumentNotRetryableError, match="Only a failed document can be retried"):
        await svc.retry(doc.id)
    assert publisher.published == []
    assert await repo.get(doc.id) == before


class LosesRetryRaceRepository(InMemoryDocumentRepository):
    async def reset_for_retry(self, id: UUID) -> Document | None:
        return None  # another retry got there between our read and our reset


async def test_retry_that_loses_the_race_is_refused(
    storage: InMemoryFileStorage, publisher: FakePublisher
) -> None:
    repo = LosesRetryRaceRepository()
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), publisher, max_upload_bytes=100
    )
    doc = await _failed(repo)
    with pytest.raises(DocumentNotRetryableError):
        await svc.retry(doc.id)
    assert publisher.published == []


async def test_second_retry_in_a_row_is_refused(
    svc: DocumentService, repo: InMemoryDocumentRepository, publisher: FakePublisher
) -> None:
    doc = await _failed(repo)
    await svc.retry(doc.id)
    with pytest.raises(DocumentNotRetryableError):
        await svc.retry(doc.id)
    assert publisher.published == [doc.id]


async def test_retry_of_a_missing_document(svc: DocumentService) -> None:
    with pytest.raises(DocumentNotFoundError):
        await svc.retry(uuid4())


async def test_add_url_dedups_case_variants(svc: DocumentService) -> None:
    a = await svc.add_url("http://example.com/a")
    b = await svc.add_url("HTTP://EXAMPLE.com/a")
    assert a.created and not b.created and a.document.id == b.document.id


async def test_delete_survives_a_failing_file_removal(
    repo: InMemoryDocumentRepository,
    chunks: InMemoryChunkRepository,
    publisher: FakePublisher,
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = DocumentService(
        repo,
        DeleteFailsStorage(),
        chunks,
        publisher,
        max_upload_bytes=1000,
    )
    r = await svc.upload("a.pdf", b"x")
    with caplog.at_level(logging.WARNING):
        await svc.delete(r.document.id)
    assert await repo.get(r.document.id) is None
    assert any(rec.levelno == logging.WARNING for rec in caplog.records)


class MarkFailsRepository(InMemoryDocumentRepository):
    async def set_published(self, id: UUID, at: datetime | None) -> None:
        raise ConnectionError("database down")


async def test_failed_mark_is_not_logged_as_a_failed_publish(
    storage: InMemoryFileStorage, caplog: pytest.LogCaptureFixture
) -> None:
    repo = MarkFailsRepository()
    publisher = FakePublisher()
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), publisher, max_upload_bytes=100
    )
    with caplog.at_level(logging.WARNING):
        r = await svc.upload("a.pdf", b"x")
    assert publisher.published == [r.document.id]
    assert r.document.published_at is None
    messages = [rec.getMessage() for rec in caplog.records]
    assert not any("Could not publish" in m for m in messages)
    assert any("record" in m for m in messages)


async def test_failed_publish_is_logged_as_a_failed_publish(
    repo: InMemoryDocumentRepository,
    storage: InMemoryFileStorage,
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = DocumentService(
        repo, storage, InMemoryChunkRepository(repo), FakePublisher(fail=True), max_upload_bytes=100
    )
    with caplog.at_level(logging.WARNING):
        await svc.upload("a.pdf", b"x")
    assert any("Could not publish" in rec.getMessage() for rec in caplog.records)
