import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

from aio_pika.abc import AbstractIncomingMessage, AbstractQueue, AbstractRobustChannel

from fontes.adapters.messaging.connection import AmqpConnection
from fontes.adapters.messaging.topology import (
    CRASHES_HEADER,
    ERROR_HEADER,
    Topology,
    decode_document_id,
    ingest_message,
)
from fontes.application.ingestion import IngestOutcome, IngestResult

log = logging.getLogger(__name__)


@dataclass(eq=False)
class _InFlight:
    document_id: UUID
    message: AbstractIncomingMessage
    task: "asyncio.Future[IngestResult]"
    done: asyncio.Event = field(default_factory=asyncio.Event)
    cut: bool = False


def _never(exc: BaseException) -> bool:
    return False


class IngestConsumer:
    """Feeds the main queue to `handle` and carries out its decision.

    Retry and dead-letter are republished copies (with the error in a header), acked only
    after the broker confirms the copy. If the copy fails, the original goes back to the queue.
    A crash that `transient` recognises (the database is unreachable) goes to the retry queue
    without counting against `max_crashes`.
    """

    def __init__(
        self,
        connection: AmqpConnection,
        topology: Topology,
        handle: Callable[[UUID], Awaitable[IngestResult]],
        max_crashes: int,
        prefetch: int,
        give_back: Callable[[UUID], Awaitable[None]],
        transient: Callable[[BaseException], bool] = _never,
    ) -> None:
        self._connection = connection
        self._topology = topology
        self._handle = handle
        self._max_crashes = max_crashes
        self._prefetch = prefetch
        self._give_back = give_back
        self._transient = transient
        self._database_down = False
        self._inflight: set[_InFlight] = set()
        self._channel: AbstractRobustChannel | None = None
        self._queue: AbstractQueue | None = None
        self._tag: str | None = None

    async def start(self) -> None:
        connection = await self._connection.get()
        self._channel = await connection.channel(publisher_confirms=True)
        await self._channel.set_qos(prefetch_count=self._prefetch)
        await self._topology.declare(self._channel)
        self._queue = await self._channel.get_queue(self._topology.main)
        self._tag = await self._queue.consume(self._on_message)

    async def stop(self, grace: float) -> None:
        """Stop taking messages and give the handler in flight `grace` seconds to finish.

        A handler that finishes in time has its outcome carried out before the channel closes.
        One that does not is cancelled, its attempt is handed back and its message requeued.
        """
        try:
            if self._queue is not None and self._tag is not None:
                await self._queue.cancel(self._tag)
        except Exception:
            log.warning("Could not cancel the consumer", exc_info=True)
        pending = list(self._inflight)
        if pending:
            _, unfinished = await asyncio.wait(
                [asyncio.ensure_future(c.done.wait()) for c in pending], timeout=grace
            )
            for waiter in unfinished:
                waiter.cancel()
            for current in pending:
                if not current.done.is_set():
                    await self._cut_off(current)
        try:
            if self._channel is not None:
                await self._channel.close()
        except Exception:
            log.warning("Could not close the channel", exc_info=True)
        self._channel = self._queue = self._tag = None

    async def _cut_off(self, current: _InFlight) -> None:
        if current.task.done():
            # Only its outcome is still being carried out; closing the channel requeues the
            # message if that does not finish.
            return
        current.cut = True
        current.task.cancel()
        await asyncio.wait({current.task}, timeout=5.0)
        try:
            await self._give_back(current.document_id)
        except Exception:
            log.exception("Could not give back the attempt of %s", current.document_id)
        try:
            await current.message.nack(requeue=True)
        except Exception:
            log.warning("Could not requeue %s", current.document_id, exc_info=True)

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        try:
            document_id = decode_document_id(message.body)
        except Exception as exc:
            # Anything, not just ValueError: a deeply nested body raises RecursionError, and
            # an unacked message would hold one of the worker's prefetch slots.
            log.warning("Poison message sent to %s: %r", self._topology.dlq, exc)
            await self._forward(message, self._topology.dlq, f"{type(exc).__name__}: {exc}")
            return

        current = _InFlight(document_id, message, asyncio.ensure_future(self._handle(document_id)))
        self._inflight.add(current)
        try:
            await self._carry_out(message, document_id, current)
        finally:
            self._inflight.discard(current)
            current.done.set()

    async def _carry_out(
        self, message: AbstractIncomingMessage, document_id: UUID, current: _InFlight
    ) -> None:
        try:
            result = await current.task
        except asyncio.CancelledError:
            if current.cut:
                return  # `stop` gives the attempt back and requeues the message
            raise
        except Exception as exc:
            if self._transient(exc):
                if not self._database_down:
                    self._database_down = True
                    log.warning(
                        "Database unreachable; documents wait in %s until it is back: %s",
                        self._topology.retry,
                        exc,
                    )
                await self._forward(message, self._topology.retry, f"{type(exc).__name__}: {exc}")
                return
            crashes = _int_header(message, CRASHES_HEADER) + 1
            log.exception("Handler crashed on %s (crash %d)", document_id, crashes)
            target = self._topology.retry if crashes <= self._max_crashes else self._topology.dlq
            await self._forward(message, target, f"{type(exc).__name__}: {exc}", crashes)
            return

        if self._database_down:
            self._database_down = False
            log.info("Database reachable again")
        if result.outcome == IngestOutcome.ACK:
            await message.ack()
        elif result.outcome == IngestOutcome.RETRY:
            await self._forward(message, self._topology.retry, result.error)
        else:
            await self._forward(message, self._topology.dlq, result.error)

    async def _forward(
        self,
        message: AbstractIncomingMessage,
        queue: str,
        error: str | None,
        crashes: int | None = None,
    ) -> None:
        headers = dict(message.headers)
        if error is not None:
            headers[ERROR_HEADER] = error
        if crashes is not None:
            headers[CRASHES_HEADER] = crashes
        try:
            assert self._channel is not None
            await self._channel.default_exchange.publish(
                ingest_message(message.body, headers), routing_key=queue
            )
        except Exception:
            log.exception("Could not forward a message to %s; requeueing it", queue)
            await message.nack(requeue=True)
            return
        await message.ack()


def _int_header(message: AbstractIncomingMessage, name: str) -> int:
    value = message.headers.get(name)
    return value if isinstance(value, int) else 0
