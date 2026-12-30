import asyncio
import builtins
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from fontes.application.ports.chunks import ChunkRepository
from fontes.application.ports.documents import (
    DocumentRepository,
    DuplicateDocumentError,
    FileStorage,
)
from fontes.application.ports.ingestion import MessagePublisher
from fontes.domain.chunks import Chunk
from fontes.domain.documents import Document, DocumentError, DocumentStatus, normalize_url

log = logging.getLogger(__name__)


class DocumentNotFoundError(Exception):
    pass


class EmptyFileError(DocumentError):
    pass


class FileTooLargeError(DocumentError):
    pass


class DocumentNotRetryableError(DocumentError):
    pass


@dataclass(frozen=True)
class AddResult:
    document: Document
    created: bool


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DocumentService:
    def __init__(
        self,
        repo: DocumentRepository,
        storage: FileStorage,
        chunks: ChunkRepository,
        publisher: MessagePublisher,
        max_upload_bytes: int,
        clock: Callable[[], datetime] = _utc_now,
        publish_timeout: float = 3.0,
    ) -> None:
        self._repo = repo
        self._storage = storage
        self._chunks = chunks
        self._publisher = publisher
        self._max_upload_bytes = max_upload_bytes
        self._clock = clock
        self._publish_timeout = publish_timeout

    @property
    def max_upload_bytes(self) -> int:
        return self._max_upload_bytes

    async def upload(self, filename: str, data: bytes) -> AddResult:
        if not data:
            raise EmptyFileError("The file is empty")
        if len(data) > self._max_upload_bytes:
            raise FileTooLargeError(f"The file exceeds the {self._max_upload_bytes}-byte limit")
        content_hash = hashlib.sha256(data).hexdigest()
        doc = Document.from_upload(filename, content_hash, now=self._clock())
        if existing := await self._repo.find_by_hash(content_hash):
            return AddResult(existing, created=False)
        assert doc.storage_key is not None
        await self._storage.save(doc.storage_key, data)
        try:
            await self._repo.add(doc)
        except BaseException as exc:
            await self._storage.delete(doc.storage_key)
            # A concurrent upload of the same content won the race: return its document.
            if isinstance(exc, DuplicateDocumentError) and (
                existing := await self._repo.find_by_hash(content_hash)
            ):
                return AddResult(existing, created=False)
            raise
        return await self._queued(doc)

    async def add_url(self, url: str) -> AddResult:
        normalized = normalize_url(url)
        if existing := await self._repo.find_by_url(normalized):
            return AddResult(existing, created=False)
        doc = Document.from_url(normalized, now=self._clock())
        try:
            await self._repo.add(doc)
        except DuplicateDocumentError:
            if existing := await self._repo.find_by_url(normalized):
                return AddResult(existing, created=False)
            raise
        return await self._queued(doc)

    async def _queued(self, doc: Document) -> AddResult:
        # The document is already saved as queued; if the broker is down, the worker's
        # relay publishes it later, so the upload itself still succeeds.
        published_at = await self._publish(doc.id)
        return AddResult(replace(doc, published_at=published_at), created=True)

    async def _publish(self, id: UUID) -> datetime | None:
        """Publish and record it; None when the broker did not confirm in time."""
        try:
            # Bounded: a broker that accepts but never confirms must not hang the request.
            async with asyncio.timeout(self._publish_timeout):
                await self._publisher.publish_ingest(id)
        except Exception as exc:
            log.warning("Could not publish document %s for ingestion: %r", id, exc)
            return None
        published_at = self._clock()
        try:
            await self._repo.set_published(id, published_at)
        except Exception as exc:
            log.warning(
                "Published document %s but could not record it; the relay may send it again: %r",
                id,
                exc,
            )
            return None
        return published_at

    async def retry(self, id: UUID) -> Document:
        doc = await self._repo.get(id)
        if doc is None:
            raise DocumentNotFoundError(f"Document {id} not found")
        if doc.status != DocumentStatus.FAILED:
            raise DocumentNotRetryableError("Only a failed document can be retried")
        reset = await self._repo.reset_for_retry(id)
        if reset is None:  # lost a race with another retry
            raise DocumentNotRetryableError("Only a failed document can be retried")
        published_at = await self._publish(id)
        if published_at is None:
            await self._repo.set_published(id, None)
        return replace(reset, published_at=published_at)

    async def list(self) -> list[Document]:
        return await self._repo.list()

    async def list_chunks(self, id: UUID) -> builtins.list[Chunk]:
        if await self._repo.get(id) is None:
            raise DocumentNotFoundError(f"Document {id} not found")
        return await self._chunks.list_for_document(id)

    async def delete(self, id: UUID) -> None:
        doc = await self._repo.get(id)
        if doc is None or not await self._repo.delete(id):
            raise DocumentNotFoundError(f"Document {id} not found")
        if doc.storage_key is not None:
            try:
                await self._storage.delete(doc.storage_key)
            except OSError:
                log.warning("Could not remove file %s of deleted document %s", doc.storage_key, id)
