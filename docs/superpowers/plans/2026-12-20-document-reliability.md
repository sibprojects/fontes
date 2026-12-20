# Document processing reliability: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A document added while RabbitMQ was down moves on by itself, a worker restart no longer costs a document an attempt, a failed document can be retried with one click, and four upload minors are fixed.

**Architecture:** `documents.published_at` records the broker's confirm; the API sets it after a confirmed publish, and a relay loop in the worker publishes `queued` rows that lack it. On stop the consumer stops taking messages and waits for the in-flight one up to a grace; if it is cut off, the attempt is returned and the message requeued. `POST /documents/{id}/retry` resets a `failed` row and publishes it; the documents page gets a Retry button.

**Tech Stack:** Python 3.12 (FastAPI, SQLAlchemy async, Alembic, aio-pika), Postgres, RabbitMQ, React + TypeScript (vitest), Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-20-document-reliability-design.md`

## Global Constraints

- Single worker is assumed throughout; no queue-type change, no delivery limits.
- New column `documents.published_at` (timestamptz, nullable), migration `0006`. Backfill `published_at = created_at` for `processing`, `ready`, `failed`; `queued` rows stay null.
- Relay picks rows with `status = 'queued' AND published_at IS NULL AND created_at < now - 30 s`, oldest first. The 30 s is a named constant `RELAY_MIN_AGE = timedelta(seconds=30)`.
- Settings (env): `WORKER_RELAY_INTERVAL_SECONDS` default `15.0`, `WORKER_STOP_GRACE_SECONDS` default `25.0`. Compose `worker`: `stop_grace_period: 30s`.
- A relay publish failure is logged at warning level once per outage (first failure after a success or after start), not on every tick; the loop never stops the worker.
- Clean stop: cancel the consumer first; wait for the in-flight handler up to the grace; a finished handler's outcome is carried out (ack / retry / DLQ). Cut off: the row goes `processing → queued`, `attempts - 1` (never below 0), error cleared, only if it is still `processing`; the message is nacked with `requeue=True`, unchanged, even if that update failed. A stop with nothing in flight returns at once.
- A real crash still costs the attempt (`start_processing` keeps counting at start).
- Retry: `POST /documents/{id}/retry`. `failed` → `queued`, `attempts = 0`, `error = null`, then bounded publish (`PUBLISH_TIMEOUT_SECONDS`); confirmed → `published_at = now`, failed → `published_at = null`. Returns 200 with the document. Unknown id → 404. Any other status → 409, detail exactly `Only a failed document can be retried`. Demo mode → 403 via `refuse_document_writes`. The retry message is fresh (no headers).
- UI: button text exactly `Retry`, shown only for `failed` documents and only when not read-only; busy pattern as Delete.
- `normalize_url` lowercases scheme and host only (port, userinfo, path, query, fragment unchanged).
- A filename whose base name is only an extension (`.pdf`) has that extension: type `pdf`, title `.pdf`.
- FastAPI's request-validation 422 returns `{"detail": "<string>"}`: each error as `<loc without "body">: <msg>`, joined with `; `.
- Delete: a failing file removal after the row is gone logs a warning and the request still returns 204.
- Commits: author `siberian <siberian@sibprojects.com>`, no Co-Authored-By or any AI trailer.
- Docker safety: never `down`/`stop`/`rm` the default compose project `fontes` or its volumes; never create, read or change the repo's `.env`. Integration tests use testcontainers (fine).
- Checks: backend (from `backend/`) `pytest -q -m "integration or not integration"`, `ruff check .`, `ruff format --check .`, `mypy --strict fontes tests alembic`; frontend (from `frontend/`) `npm test`, `npm run lint`, `npm run build`.

## Review Focus

1. **A batch upload of 20 documents waiting their turn.** The relay must not touch them (they are published). Pinned by Task 2 `test_relay_ignores_published_and_young_documents`.
2. **The broker stays down for minutes after the worker starts.** The relay keeps trying every interval, logs once, the worker keeps running, and the document is published once the broker is back. Pinned by Task 2 `test_relay_logs_one_warning_per_outage` and `test_relay_publishes_a_document_added_while_running`.
3. **`docker compose stop` with an idle worker.** It must stop at once, not wait 25 s. Pinned by Task 3 `test_stop_with_nothing_in_flight_returns_at_once`.
4. **A document deleted (or finished) during the stop grace.** It must not come back as `queued`. Pinned by Task 1 contract `test_return_attempt_only_from_processing`.
5. **Retry clicked twice, or on a document that has meanwhile become `queued`.** The second gets 409 and publishes nothing. Pinned by Task 4 `test_retry_of_a_queued_document_is_refused_and_publishes_nothing`.

---

### Task 1: `published_at`, repository methods, upload marks it

**Files:**
- Create: `backend/alembic/versions/0006_published_at.py`
- Modify: `backend/fontes/adapters/persistence/models.py`, `backend/fontes/adapters/persistence/documents.py`, `backend/fontes/domain/documents.py` (`Document.published_at: datetime | None = None`), `backend/fontes/application/ports/documents.py`, `backend/fontes/application/documents.py` (`_queued`), `backend/tests/fakes.py` (in-memory repo)
- Test: `backend/tests/repository_contract.py`, `backend/tests/integration/test_migrations.py`, `backend/tests/application/test_document_service.py`

**Interfaces:**
- Produces (on `DocumentRepository`, SQL and in-memory):
  - `async def set_published(self, id: UUID, at: datetime | None) -> None`
  - `async def list_unpublished(self, created_before: datetime) -> builtins.list[Document]` — `queued`, `published_at IS NULL`, `created_at < created_before`, oldest first
  - `async def return_attempt(self, id: UUID) -> bool` — only from `processing`: → `queued`, `attempts = max(attempts - 1, 0)`, `error = None`; False if the row is missing or not `processing`
  - `async def reset_for_retry(self, id: UUID) -> Document | None` — only from `failed`: → `queued`, `attempts = 0`, `error = None`; returns the updated document, None otherwise
  - `Document.published_at` round-trips through `add`/`get`.

- [ ] **Step 1: Failing contract tests** in `repository_contract.py` (run against both fake and Postgres):
  - `test_published_at_round_trips`: `set_published(d.id, T0)` → `get(d.id).published_at == T0`; `set_published(d.id, None)` → `None`.
  - `test_list_unpublished_picks_old_queued_unpublished_only`: four docs — queued unpublished at `T0`, queued unpublished at `T0 + 60 s`, queued published at `T0`, failed unpublished at `T0`; `list_unpublished(T0 + 30 s)` returns only the first.
  - `test_return_attempt_only_from_processing`: processing with attempts 1 → True, status `queued`, attempts 0, error None; a `ready` doc → False and unchanged; a missing id → False.
  - `test_reset_for_retry_only_from_failed`: failed with attempts 3 and an error → queued, 0, None, returned doc equals `get`; a `queued` doc → None and unchanged.
- [ ] **Step 2: Failing migration test** in `test_migrations.py`: upgrade to `0005`, insert one `queued` and one `ready` row, upgrade to head → `ready` row has `published_at == created_at`, `queued` row has `NULL`; downgrade to `0005` drops the column.
- [ ] **Step 3: Failing service tests** in `test_document_service.py`: `test_upload_marks_published_after_confirm` (FakePublisher ok → stored `published_at` equals the injected clock's now); `test_upload_leaves_unpublished_when_publish_fails` (`FakePublisher(fail=True)` → `published_at is None`, upload still returns created). Same pair for `add_url`.
- [ ] **Step 4:** Run them. Expected: FAIL (missing attribute/methods/column).
- [ ] **Step 5: Implement** the column, migration (with backfill), domain field, port methods, SQL and fake implementations, and `_queued` calling `set_published(doc.id, self._clock())` after a confirmed publish.
- [ ] **Step 6:** Backend checks. Expected: all pass. Commit `Record when the broker confirmed a document's message`.

### Task 2: Relay loop in the worker

**Files:**
- Modify: `backend/fontes/application/ingestion.py`, `backend/fontes/worker/__init__.py`, `backend/fontes/config.py`, `backend/fontes/container.py`, `README.md` ("How ingestion works": replace the "Broker down or stalled at upload time … stays `queued`" bullet; "Recovery sweep" bullet notes it also marks published; settings line gains `WORKER_RELAY_INTERVAL_SECONDS` (15))
- Test: `backend/tests/application/test_ingestion_service.py`, `backend/tests/worker/` or `backend/tests/test_worker_unit.py` (builder's placement), `backend/tests/integration/test_worker.py`, `backend/tests/test_config.py`, `backend/tests/test_readme.py`

**Interfaces:**
- Consumes: Task 1 repo methods.
- Produces:
  - `IngestionService.__init__(..., clock: Callable[[], datetime] = <utc now>)`
  - `async def relay_unpublished(self) -> int` — publishes each `list_unpublished(clock() - RELAY_MIN_AGE)` doc and `set_published(id, clock())` after each confirm; a publish exception propagates (docs already published stay marked)
  - `requeue_unfinished` also calls `set_published(id, clock())` after each publish
  - `Worker.__init__(service, consumer, close, relay_interval: float, stop_grace: float)` (`stop_grace` is used in Task 3; store it now)
  - `Settings.worker_relay_interval_seconds: float = 15.0`, `Settings.worker_stop_grace_seconds: float = 25.0`

- [ ] **Step 1: Failing unit tests** (`test_ingestion_service.py`, fixed clock):
  - `test_relay_publishes_old_unpublished_queued_and_marks_them`: one doc created 60 s ago, unpublished → returns 1, publisher saw its id, `published_at == now`.
  - `test_relay_ignores_published_and_young_documents`: a published doc and a 10 s old unpublished doc → returns 0, nothing published.
  - `test_relay_publish_failure_propagates`: `FakePublisher(fail=True)` → raises, `published_at` stays None.
  - `test_requeue_unfinished_marks_published`.
- [ ] **Step 2: Failing worker-loop tests** (fake service/consumer, interval `0.01`):
  - `test_relay_runs_every_interval_until_stop`: relay called at least twice, then `stop.set()` ends `run`.
  - `test_relay_logs_one_warning_per_outage`: relay raises three times, succeeds, raises again → exactly two warning records from `fontes.worker` (caplog), and `run` is still running until stop.
- [ ] **Step 3: Failing integration test** `test_relay_publishes_a_document_added_while_running` (`test_worker.py`): start the worker with `worker_relay_interval_seconds=0.2`, then insert directly through `SqlDocumentRepository` a `queued` document with `created_at = now - 60 s` and no `published_at` (and its stored file) → it reaches `ready` within `WAIT_SECONDS`, `published_at` is set.
- [ ] **Step 4: Config test**: both defaults (`15.0`, `25.0`). **README test**: the README mentions `WORKER_RELAY_INTERVAL_SECONDS`.
- [ ] **Step 5:** Run them. Expected: FAIL.
- [ ] **Step 6: Implement** `RELAY_MIN_AGE`, `relay_unpublished`, the clock, the sweep marking, the worker's relay task (started after the startup sweep, cancelled in `finally` before the consumer stops), wiring in `build_worker`, settings, README.
- [ ] **Step 7:** Backend checks. Expected: all pass. Commit `Worker relays documents whose message never reached the broker`.

### Task 3: Clean stop

**Files:**
- Modify: `backend/fontes/adapters/messaging/consumer.py`, `backend/fontes/application/ingestion.py`, `backend/fontes/worker/__init__.py`, `backend/fontes/container.py`, `docker-compose.yml` (`worker`: `stop_grace_period: 30s`), `README.md` ("How ingestion works": a "Clean stop" bullet; the "If the worker process dies outright" sentence says a clean stop does not count; settings line gains `WORKER_STOP_GRACE_SECONDS` (25))
- Test: `backend/tests/integration/test_messaging.py` and/or `test_worker.py`, `backend/tests/application/test_ingestion_service.py`, `backend/tests/test_compose.py`, `backend/tests/test_readme.py`

**Interfaces:**
- Consumes: `return_attempt` (Task 1), `Worker.stop_grace` and `Settings.worker_stop_grace_seconds` (Task 2).
- Produces:
  - `IngestionService.return_attempt(self, document_id: UUID) -> None` (calls the repo; swallows nothing — the consumer decides)
  - `IngestConsumer.__init__(..., give_back: Callable[[UUID], Awaitable[None]])`
  - `IngestConsumer.stop(self, grace: float) -> None` and the `Consumer` protocol's `stop(self, grace: float) -> None`
  - `Worker.run` calls `consumer.stop(self._stop_grace)`

- [ ] **Step 1: Failing integration tests** (real RabbitMQ and Postgres; processors in the test module):
  - `test_clean_stop_finishes_the_document_in_flight`: processor sleeps 0.5 s; upload, wait for `processing`, stop the worker with grace 5 → document `ready`, attempts 1.
  - `test_cut_off_document_gets_its_attempt_back`: processor waits on an event that never fires; wait for `processing`, stop with grace 0.3 → document `queued`, attempts 0, error None; then a worker with a working processor takes it to `ready` with attempts 1 (the message was requeued, not lost).
  - `test_stop_with_nothing_in_flight_returns_at_once`: idle worker, grace 25 → `run` returns in under 2 s.
- [ ] **Step 2: Failing unit test**: `test_return_attempt_delegates_to_the_repository` (processing doc → queued, attempts back).
- [ ] **Step 3: Compose test** `test_worker_has_a_stop_grace_period`: `worker.stop_grace_period == "30s"`. **README test**: mentions `WORKER_STOP_GRACE_SECONDS`.
- [ ] **Step 4:** Run them. Expected: FAIL.
- [ ] **Step 5: Implement.** The consumer runs each `handle` call as a task it keeps a reference to; `stop` cancels the consume tag, then waits on that task up to `grace`; if still running, cancels it, calls `give_back(document_id)` (log and continue if it raises), then `message.nack(requeue=True)`, then closes the channel. A handler that finished within the grace has its outcome carried out before the channel closes.
- [ ] **Step 6:** Backend checks. Expected: all pass. Commit `Stop the worker cleanly; a cut-off document keeps its attempt`.

### Task 4: Retry endpoint

**Files:**
- Modify: `backend/fontes/application/documents.py`, `backend/fontes/api/documents.py`, `backend/fontes/api/app.py` (409 mapping), `README.md` (API table row for `POST /documents/{id}/retry`; "How ingestion works": one sentence on retry)
- Test: `backend/tests/application/test_document_service.py`, `backend/tests/api/test_documents.py`, `backend/tests/api/test_demo.py`, `backend/tests/integration/test_documents_api.py`, `backend/tests/test_readme.py`

**Interfaces:**
- Consumes: `reset_for_retry`, `set_published` (Task 1).
- Produces:
  - `class DocumentNotRetryableError(DocumentError)` in `application/documents.py`, mapped to 409 in `_ERROR_STATUS` (before `DocumentError`)
  - `async def DocumentService.retry(self, id: UUID) -> Document` — missing → `DocumentNotFoundError`; not failed → `DocumentNotRetryableError("Only a failed document can be retried")`; else reset, bounded publish, `set_published(id, now)` on confirm or `set_published(id, None)` on failure; returns the reset document
  - Route `POST /documents/{document_id}/retry` → `DocumentOut`, status 200, `dependencies=[Depends(refuse_document_writes)]`
  - Frontend-facing: response body is the same `DocumentOut` shape as `GET /documents` items.

- [ ] **Step 1: Failing service tests**:
  - `test_retry_resets_a_failed_document_and_publishes_it`: failed, attempts 3, error → returned and stored doc `queued`, 0, None; publisher saw the id; `published_at == now`.
  - `test_retry_with_broker_down_leaves_it_for_the_relay`: `FakePublisher(fail=True)` → still returns the queued doc; `published_at is None`.
  - `test_retry_of_a_queued_document_is_refused_and_publishes_nothing`: raises `DocumentNotRetryableError`, publisher saw nothing, row unchanged.
  - `test_retry_of_a_missing_document`: `DocumentNotFoundError`.
- [ ] **Step 2: Failing API tests**: 200 with `status == "queued"`, `attempts == 0`; 404 unknown id; 409 with `{"detail": "Only a failed document can be retried"}`; demo app → 403 (`test_demo.py`, alongside the other refused writes).
- [ ] **Step 3: Failing integration test** in `test_documents_api.py`: a document failed through the real repository → `POST …/retry` → 200 and the row is `queued` with attempts 0. Confirm in the same test that it has no chunks before and the pipeline's chunk replacement is unchanged (no code change expected).
- [ ] **Step 4: README test**: the API table mentions `/documents/{id}/retry`.
- [ ] **Step 5:** Run them. Expected: FAIL.
- [ ] **Step 6: Implement** the error, service method (reuse the bounded publish of `_queued`; do not duplicate the timeout block), route, mapping, README.
- [ ] **Step 7:** Backend checks. Expected: all pass. Commit `Retry a failed document`.

### Task 5: Retry button

**Files:**
- Modify: `frontend/src/api/client.ts`, `frontend/src/documents/DocumentsPage.tsx`, `README.md` (UI "Documents" bullet: "retry a failed one")
- Test: `frontend/src/api/client.test.ts`, `frontend/src/documents/DocumentsPage.test.tsx`, `backend/tests/test_readme.py` if the bullet is pinned

**Interfaces:**
- Consumes: Task 4 route.
- Produces: `export function retryDocument(id: string): Promise<DocumentOut>` — `POST /api/documents/{id}/retry`.

- [ ] **Step 1: Failing tests**:
  - client: `retryDocument` POSTs to `/api/documents/<id>/retry` and returns the body; a 409 rejects with `ApiError` carrying the detail.
  - page: a `failed` document shows a `Retry` button next to its error; `ready`, `queued`, `processing` documents show none; read-only (demo) shows none; clicking calls `retryDocument(id)`, disables buttons while it runs, then reloads the list; a rejected retry shows the error text in the alert like a failed delete.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Implement** using the page's existing `run(...)` busy/error helper (as `onDelete` does).
- [ ] **Step 4:** Frontend checks (`npm test`, `npm run lint`, `npm run build`) and backend `test_readme.py`. Expected: pass. Commit `UI: retry a failed document`.

### Task 6: Upload minors

**Files:**
- Modify: `backend/fontes/domain/documents.py` (`normalize_url`, `_base_name`/`source_type_for_filename`/`from_upload`), `backend/fontes/api/app.py` (RequestValidationError handler), `backend/fontes/application/documents.py` (`delete`), `frontend/src/api/client.test.ts` (the "422 whose detail is a list" case stays as a client fallback test — keep it)
- Test: `backend/tests/domain/test_documents.py`, `backend/tests/api/test_documents.py`, `backend/tests/application/test_document_service.py`, `backend/tests/fakes.py` (storage that fails on delete, if not already there)

**Interfaces:**
- Produces: behaviour only; no new public names besides the 422 handler.

- [ ] **Step 1: Failing tests**:
  - `test_normalize_url_lowercases_scheme_and_host`: `"HTTP://Example.COM:8080/A/b?Q=1#F"` → `"http://example.com:8080/A/b?Q=1#F"`; `"https://User:Pw@EXAMPLE.com/x"` → `"https://User:Pw@example.com/x"`.
  - `test_add_url_dedups_case_variants` (service): `add_url("http://example.com/a")` then `add_url("HTTP://EXAMPLE.com/a")` → second `created is False`, same id.
  - `test_bare_extension_filename`: `source_type_for_filename(".pdf") == SourceType.PDF`; `Document.from_upload(".pdf", "h", now=T0)` has title `".pdf"` and a storage key ending `.pdf`; `".PDF"` too; `"."` and `""` still raise `UnsupportedSourceError`.
  - `test_validation_error_detail_is_a_string`: `POST /documents/url` with `{}` → 422, `detail` is a `str` and equals `"url: Field required"`.
  - `test_delete_survives_a_failing_file_removal`: storage whose `delete` raises `OSError` → `DocumentService.delete` returns, the row is gone, a warning is logged; API returns 204.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Implement.** Rebuild the netloc with only the hostname lowercased (keep userinfo and port as written). Treat a base name that starts with `.` and has no other dot as its own suffix. The 422 handler formats `exc.errors()` per Global Constraints.
- [ ] **Step 4:** Backend and frontend checks. Expected: pass. Commit `Upload minors: URL case, bare-extension names, string 422 detail, orphan-safe delete`.

### Task 7: End-to-end check on a scratch stack

**Files:**
- Modify: `README.md` only if the run shows a wording mismatch.

- [ ] **Step 1:** Bring up a scratch stack as compose project `fontes-rel` with host ports overridden (override file outside the repo, `!reset []` on host ports, api on `28200:8000`, frontend not needed). Never touch project `fontes`.
- [ ] **Step 2: Relay.** Stop `rabbitmq` of `fontes-rel`, upload `docs/samples/lumen-kettle.md` → 201, status `queued`. Start `rabbitmq` → the document reaches `ready` within about 60 s without restarting the worker. Record the timings.
- [ ] **Step 3: Clean stop.** Upload `docs/samples/sad-pravila.md` and run `docker compose -p fontes-rel stop worker` while it is `processing` (if it finishes too fast to catch, record that and skip) → after `start worker` it ends `ready` with `attempts` 1.
- [ ] **Step 4: Retry.** Stop `ollama` of `fontes-rel`, upload a new small Markdown file, wait for `failed` (3 attempts), start `ollama`, `POST /documents/{id}/retry` → `ready`.
- [ ] **Step 5:** `docker compose -p fontes-rel down -v`. Record the results in the task report; commit only if README changed (`README: match the reliability check`).
