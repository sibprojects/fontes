"""The ingestion worker: consumes ingest messages until told to stop."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol
from uuid import UUID

from fontes.application.ingestion import IngestionService, IngestResult

log = logging.getLogger(__name__)


class Consumer(Protocol):
    async def start(self) -> None: ...
    async def stop(self, grace: float) -> None: ...


class Worker:
    def __init__(
        self,
        service: IngestionService,
        consumer: Consumer,
        close: Callable[[], Awaitable[None]],
        relay_interval: float,
        stop_grace: float,
    ) -> None:
        self._service = service
        self._consumer = consumer
        self._close = close
        self._relay_interval = relay_interval
        self._stop_grace = stop_grace

    async def run(self, stop: asyncio.Event) -> None:
        relay: asyncio.Task[None] | None = None
        try:
            await self._consumer.start()
            # Documents whose message was lost: the broker was down at upload time, or the
            # message died with the previous worker or broker, or was dead-lettered by crashes.
            requeued = await self._service.requeue_unfinished()
            log.info("Worker started; requeued %d unfinished document(s)", requeued)
            relay = asyncio.create_task(self._relay_loop())
            await stop.wait()
        finally:
            if relay is not None:
                relay.cancel()
                await asyncio.gather(relay, return_exceptions=True)
            await self._consumer.stop(self._stop_grace)
            await self._close()
            log.info("Worker stopped")

    async def _relay_loop(self) -> None:
        """Publish documents the API could not; one warning per outage, never stops the worker."""
        down = False
        while True:
            await asyncio.sleep(self._relay_interval)
            try:
                relayed = await self._service.relay_unpublished()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not down:
                    log.warning("Relay failed: %s: %s", type(exc).__name__, exc)
                down = True
            else:
                down = False
                if relayed:
                    log.info("Relayed %d document(s) the API could not publish", relayed)


def logged(
    handle: Callable[[UUID], Awaitable[IngestResult]],
) -> Callable[[UUID], Awaitable[IngestResult]]:
    async def wrapper(document_id: UUID) -> IngestResult:
        result = await handle(document_id)
        log.info("Document %s: %s %s", document_id, result.outcome, result.error or "")
        return result

    return wrapper
