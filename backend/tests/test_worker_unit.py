import asyncio
import logging
from typing import cast

import pytest

from fontes.application.ingestion import IngestionService
from fontes.worker import Worker


class FakeService:
    def __init__(self, outcomes: list[bool], wanted: int) -> None:
        self.outcomes = outcomes  # True: relay succeeds, False: it raises
        self.relay_calls = 0
        self.calls_seen = asyncio.Event()
        self.wanted = wanted

    async def requeue_unfinished(self) -> int:
        return 0

    async def relay_unpublished(self) -> int:
        i = self.relay_calls
        self.relay_calls += 1
        if self.relay_calls >= self.wanted:
            self.calls_seen.set()
        if i < len(self.outcomes) and not self.outcomes[i]:
            raise ConnectionError("broker down")
        return 0


class FakeConsumer:
    async def start(self) -> None: ...
    async def stop(self, grace: float) -> None: ...


async def _close() -> None: ...


def _worker(service: FakeService) -> Worker:
    return Worker(
        cast(IngestionService, service), FakeConsumer(), _close, relay_interval=0.01, stop_grace=1.0
    )


async def test_relay_runs_every_interval_until_stop() -> None:
    service, stop = FakeService([], wanted=2), asyncio.Event()
    task = asyncio.create_task(_worker(service).run(stop))
    await asyncio.wait_for(service.calls_seen.wait(), 3.0)
    stop.set()
    await asyncio.wait_for(task, 3.0)


async def test_relay_logs_one_warning_per_outage(caplog: pytest.LogCaptureFixture) -> None:
    service, stop = FakeService([False, False, False, True, False], wanted=7), asyncio.Event()
    with caplog.at_level(logging.WARNING, logger="fontes.worker"):
        task = asyncio.create_task(_worker(service).run(stop))
        await asyncio.wait_for(service.calls_seen.wait(), 3.0)
        assert not task.done()
        stop.set()
        await asyncio.wait_for(task, 3.0)
    warnings = [
        r for r in caplog.records if r.name == "fontes.worker" and r.levelno == logging.WARNING
    ]
    assert len(warnings) == 2
