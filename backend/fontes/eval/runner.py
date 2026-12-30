"""Asks the eval set through a running stack's HTTP API, the way a user's browser does."""

import asyncio
import json
import time
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import httpx

from fontes.eval.cases import Case
from fontes.eval.scoring import CaseResult, Outcome, score

# How long a sample may sit in `queued` with no attempt before the worker is blamed.
QUEUED_LIMIT_SECONDS = 60.0
NO_VERDICT = "the stream ended without a verdict"
NO_EARLIER_ANSWER = "the case it follows has no answer"

# What one /ask stream gave: answer, label, cited titles, error, and the stored question id.
type _Streamed = tuple[str, str | None, tuple[str, ...], str | None, str | None]


class StackError(RuntimeError):
    """The stack cannot be evaluated as it is; the message says why and is shown as is."""


class Interrupted(Exception):  # noqa: N818 - a signal, not a failure
    """Ctrl+C (or a cancel) during `run`; carries what was finished by then."""

    def __init__(self, results: list[CaseResult], provider: str | None, model: str | None) -> None:
        super().__init__("interrupted")
        self.results = results
        self.provider = provider
        self.model = model


class EvalClient:
    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        ready_timeout: float = 300.0,
        ask_timeout: float = 600.0,
        poll_seconds: float = 1.0,
        queued_limit: float = QUEUED_LIMIT_SECONDS,
    ) -> None:
        self._queued_limit = queued_limit
        self._base_url = base_url
        self._ready_timeout = ready_timeout
        self._ask_timeout = ask_timeout
        self._poll_seconds = poll_seconds
        self._http = httpx.AsyncClient(base_url=base_url, timeout=30.0, transport=transport)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def prepare(self, samples_dir: Path) -> None:
        """Check the stack holds only the samples, upload the missing ones, wait until ready."""
        samples = await asyncio.to_thread(_read_samples, samples_dir)
        names = set(samples)
        try:
            docs = await self._documents()
            foreign = sorted(d["title"] for d in docs if d["title"] not in names)
            if foreign:
                raise StackError(
                    f"the eval needs a stack holding only the samples in {samples_dir}; "
                    f"it also holds: {', '.join(foreign)}. "
                    "Delete them, or point --base-url at a fresh stack"
                )
            present = {d["title"] for d in docs}
            for name, data in samples.items():
                await self._upload(name, data, existed=name in present)
            await self._wait_ready(names)
        except httpx.TransportError as exc:
            raise StackError(f"cannot reach the API at {self._base_url}: {exc}") from exc

    async def ask(
        self, question: str, follow_up_of: str | None = None
    ) -> tuple[Outcome, str | None, str | None]:
        """One question through `POST /ask`, plus the provider and model it was stored with."""
        started = time.monotonic()
        qid: str | None = None
        try:
            answer, label, titles, error, qid = await self._stream(question, follow_up_of)
        except httpx.HTTPError as exc:
            answer, label, titles, error = "", None, (), f"{type(exc).__name__}: {exc}"
        except (ValueError, KeyError, TypeError) as exc:
            answer, label, titles, error = "", None, (), f"malformed event: {exc!r}"
        outcome = Outcome(answer, label, titles, error, time.monotonic() - started, qid)
        provider, model = await self._stored(qid) if qid else (None, None)
        return outcome, provider, model

    async def _documents(self) -> list[dict[str, Any]]:
        response = await self._http.get("/documents")
        not_api = f"{self._base_url} does not look like the Fontes API"
        if response.is_error:
            raise StackError(f"{not_api}: {_detail(response)}")
        try:
            docs = response.json()
        except ValueError:
            raise StackError(f"{not_api}: GET /documents did not return JSON") from None
        if not isinstance(docs, list) or not all(
            isinstance(d, dict) and {"title", "status"} <= d.keys() for d in docs
        ):
            raise StackError(f"{not_api}: GET /documents did not return a list of documents")
        return docs

    async def _upload(self, name: str, data: bytes, *, existed: bool) -> None:
        """Upload a sample. The API answers 200 for content it already holds and 201 for new
        content, so a 201 for a title that was already there means the stored copy differs."""
        files = {"file": (name, data, "text/markdown")}
        response = await self._http.post("/documents", files=files)
        if response.is_error:
            raise StackError(f"uploading {name} failed: {_detail(response)}")
        if existed and response.status_code == 201:
            discarded = await self._discard(response)
            tail = (
                "The copy just uploaded was deleted again"
                if discarded
                else "Could not delete the copy just uploaded; delete it by hand too"
            )
            raise StackError(
                f"{name} is already in the stack, but its stored copy differs from the sample "
                "(it was edited or replaced). Delete the old one, or point --base-url at a "
                f"fresh stack. {tail}"
            )

    async def _discard(self, response: httpx.Response) -> bool:
        """Best effort: remove the document an upload just created; whether that worked."""
        try:
            deleted = await self._http.delete(f"/documents/{response.json()['id']}")
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return False
        return deleted.is_success

    async def _wait_ready(self, names: set[str]) -> None:
        deadline = time.monotonic() + self._ready_timeout
        queued_since: dict[str, float] = {}
        while True:
            samples = [d for d in await self._documents() if d["title"] in names]
            for doc in samples:
                if doc["status"] == "failed":
                    raise StackError(
                        f"{doc['title']} failed: {doc['error']}; delete it and run again"
                    )
            now = time.monotonic()
            stuck: list[str] = []
            if any(d["status"] == "processing" for d in samples):
                # The worker is busy (prefetch 1): the others wait their turn, nothing is stuck.
                queued_since.clear()
                samples_to_check: list[dict[str, Any]] = []
            else:
                samples_to_check = samples
            for doc in samples_to_check:
                if doc["status"] == "queued" and not doc.get("attempts"):
                    if now - queued_since.setdefault(doc["title"], now) >= self._queued_limit:
                        stuck.append(doc["title"])
                else:
                    queued_since.pop(doc["title"], None)
            if stuck:
                raise StackError(
                    f"still queued after {self._queued_limit:.0f} s: {', '.join(sorted(stuck))}. "
                    "No worker seems to be picking documents up; check that the worker is "
                    "running and connected to the queue"
                )
            waiting = sorted(d["title"] for d in samples if d["status"] != "ready")
            if not waiting:
                return
            if time.monotonic() >= deadline:
                raise StackError(
                    f"not ready after {self._ready_timeout:.0f} s: {', '.join(waiting)}"
                )
            await asyncio.sleep(self._poll_seconds)

    async def _stream(self, question: str, follow_up_of: str | None) -> _Streamed:
        """Reads the SSE answer up to its verdict or error event."""
        body = {"question": question}
        if follow_up_of is not None:
            body["follow_up_of"] = follow_up_of
        async with self._http.stream(
            "POST", "/ask", json=body, timeout=self._ask_timeout
        ) as response:
            if response.is_error:
                await response.aread()
                return "", None, (), _detail(response), None
            event, data = "message", ""
            async for line in response.aiter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                elif not line and data:
                    if streamed := _event(event, json.loads(data)):
                        return streamed
                    event, data = "message", ""
        return "", None, (), NO_VERDICT, None

    async def _stored(self, question_id: str) -> tuple[str | None, str | None]:
        """Best effort: the answer counts even when its history lookup fails."""
        try:
            response = await self._http.get(f"/questions/{question_id}")
            body = response.json() if not response.is_error else {}
        except (httpx.HTTPError, ValueError):
            return None, None
        if not isinstance(body, dict):
            return None, None
        return body.get("provider"), body.get("model")


async def run(
    cases: list[Case], client: EvalClient
) -> tuple[list[CaseResult], str | None, str | None]:
    """Asks the cases one at a time, in file order. Provider and model: the first pair seen.

    A case with `after` is asked as a follow-up to that case's stored answer.
    Raises `Interrupted`, carrying the finished cases, on Ctrl+C."""
    results: list[CaseResult] = []
    provider: str | None = None
    model: str | None = None
    stored: dict[str, str | None] = {}
    for case in cases:
        follow_up_of = stored.get(case.after) if case.after else None
        if case.after and follow_up_of is None:
            outcome = Outcome("", None, (), NO_EARLIER_ANSWER, 0.0)
        else:
            try:
                outcome, p, m = await client.ask(case.question, follow_up_of)
            except (KeyboardInterrupt, asyncio.CancelledError) as exc:
                raise Interrupted(results, provider, model) from exc
            if provider is None and p is not None:
                provider, model = p, m
        stored[case.id] = outcome.question_id
        results.append(score(case, outcome))
    return results, provider, model


def _read_samples(samples_dir: Path) -> dict[str, bytes]:
    """The sample Markdown files by name, in name order."""
    return {p.name: p.read_bytes() for p in sorted(samples_dir.glob("*.md"))}


def _event(event: str, data: dict[str, Any]) -> _Streamed | None:
    if event == "verdict":
        answer = "\n\n".join(p["text"] for p in data["paragraphs"])
        titles = tuple(dict.fromkeys(c["document_title"] for c in data["citations"]))
        return answer, data["label"], titles, None, data["question_id"]
    if event == "error":
        return "", None, (), str(data["detail"]), None
    return None


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return f"HTTP {response.status_code}: {detail if detail is not None else response.text}"
