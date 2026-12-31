# Documents survive a Postgres outage: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A handler failure caused by an unreachable database no longer counts as a crash, so the message keeps cycling through the retry queue until Postgres is back instead of landing in the DLQ.

**Architecture:** A pure classifier `database_unavailable(exc)` in the persistence adapter; `IngestConsumer` takes an injected `transient` predicate and, for a transient crash, forwards to the retry queue with the crash header unchanged. `container.build_worker` wires the two. The messaging adapter never imports the persistence adapter.

**Tech Stack:** Python 3.12, SQLAlchemy async + asyncpg, aio-pika, pytest (integration tests on the local stack, `fontes_test` DB, RabbitMQ on 25672).

**Spec:** `docs/superpowers/specs/2026-12-31-database-outage-design.md`

## Global Constraints

- Only connection-class errors are transient; query, data and integrity errors (and anything else) keep today's crash counting and DLQ after `max_crashes`.
- A transient crash forwards to the retry queue with the error header set and the `x-fontes-crashes` header unchanged (absent stays absent).
- Logging: one warning on the first transient failure since the last success; one info line `Database reachable again` on the next successful outcome after transient failures.
- `IngestConsumer(..., transient=...)` defaults to a predicate that is always false.
- No new messages are published beyond the one retry copy per failure (no duplicates).
- Commits: author `siberian <siberian@sibprojects.com>`, no Co-Authored-By or any AI trailer.
- Docker safety: never `down`/`stop`/`rm`/`restart` the default compose project `fontes` or its volumes (`fontes_ollama`, `fontes_pgdata`, `fontes_rabbitmq`, `fontes_uploads`); scratch stacks use project `fontes-rel` and scratch image tags; never retag `fontes-backend`; never create, read or change the repo's `.env` (use `--env-file` with an empty scratch file).
- Checks (from `backend/`): `pytest -q -m "integration or not integration"`, `ruff check .`, `ruff format --check .`, `mypy --strict fontes tests alembic`.

## Review Focus

1. **Postgres stopped in compose (its DNS name disappears).** The worker sees `socket.gaierror`, possibly wrapped by SQLAlchemy; it must count as transient. Pinned by Task 1 `test_wrapped_errors_are_unavailable` (gaierror inside `DBAPIError`).
2. **Postgres restarting ("the database system is starting up").** Must be transient. Pinned by Task 1 `test_asyncpg_connection_errors_are_unavailable` (`CannotConnectNowError`).
3. **A long outage (minutes).** The message must not reach the DLQ however many times it cycles, and the log must not repeat the warning. Pinned by Task 2 `test_transient_crash_never_dead_letters` (10 failures, `max_crashes=2`, one warning).
4. **A real bug raising during an outage-free run.** Must still dead-letter. Pinned by the existing `test_handler_crash_is_retried_then_dead_lettered` plus Task 2's negative case.
5. **The real exception from a refused connection** (what asyncpg/SQLAlchemy actually raise, not what we assume). Pinned by Task 1 `test_refused_connection_is_recognised` (integration, closed port).

---

### Task 1: `database_unavailable` classifier

**Files:**
- Create: `backend/fontes/adapters/persistence/errors.py`
- Test: `backend/tests/adapters/test_database_errors.py` (unit), `backend/tests/integration/test_database_errors.py` (integration)

**Interfaces:**
- Produces: `database_unavailable(exc: BaseException) -> bool` in `fontes.adapters.persistence.errors`.

- [ ] **Step 1: Failing tests** (unit):
  - `test_connection_level_errors_are_unavailable`: `ConnectionRefusedError()`, `socket.gaierror(-2, "Name or service not known")`, `TimeoutError()`, `sqlalchemy.exc.TimeoutError()` (pool) → True.
  - `test_asyncpg_connection_errors_are_unavailable`: `asyncpg.exceptions.CannotConnectNowError("the database system is starting up")`, `asyncpg.exceptions.ConnectionDoesNotExistError()`, `asyncpg.exceptions.ConnectionFailureError()`, `asyncpg.exceptions.InterfaceError("connection is closed")` → True.
  - `test_wrapped_errors_are_unavailable`: `sqlalchemy.exc.DBAPIError("SELECT 1", None, socket.gaierror(-2, "x"))`, a `DBAPIError` with `connection_invalidated=True` and an unrelated `orig`, a `RuntimeError` raised `from ConnectionRefusedError()` → True.
  - `test_query_and_data_errors_are_not`: `sqlalchemy.exc.IntegrityError("x", None, Exception())`, `sqlalchemy.exc.ProgrammingError("x", None, Exception())`, `asyncpg.exceptions.UndefinedTableError()`, `ValueError()`, `RuntimeError("bug")` → False.
  - `test_cause_chains_are_bounded`: an exception whose `__cause__` chain is a cycle (a→b→a) returns without hanging (False).
- [ ] **Step 2:** Run them. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `database_unavailable`: walk `exc`, then `orig` (for `DBAPIError`), `__cause__`, `__context__`, at most 5 levels and never revisiting an object. True if any link is an `OSError` (includes `ConnectionError`, `gaierror`), `TimeoutError`, `sqlalchemy.exc.TimeoutError`, an asyncpg `PostgresConnectionError`, `CannotConnectNowError`, `ConnectionDoesNotExistError` or `InterfaceError` (`asyncpg.exceptions._base.InterfaceError`), or a `DBAPIError` with `connection_invalidated`. Check the real class hierarchy in the installed asyncpg before writing the tuple.
- [ ] **Step 4: Integration test** `test_refused_connection_is_recognised` (`pytest.mark.integration`): build an engine for `postgresql+asyncpg://fontes:fontes@127.0.0.1:5999/fontes`, call `SqlDocumentRepository(sessions).get(uuid4())`, catch the exception → `database_unavailable(exc)` is True. Record the actual exception type in the report.
- [ ] **Step 5:** Backend checks. Commit `Classify database-unavailable errors`.

### Task 2: Consumer keeps transient failures out of the crash count

**Files:**
- Modify: `backend/fontes/adapters/messaging/consumer.py` (`__init__`, `_carry_out`), `backend/fontes/container.py` (`build_worker`), `README.md` ("How ingestion works": one sentence)
- Test: `backend/tests/integration/test_messaging.py`, `backend/tests/test_wiring.py` (or the existing worker-wiring test)

**Interfaces:**
- Consumes: `database_unavailable` (Task 1).
- Produces: `IngestConsumer(connection, topology, handle, max_crashes, prefetch, give_back, transient: Callable[[BaseException], bool] = _never)`.

- [ ] **Step 1: Failing tests** (integration, `test_messaging.py`, reuse `ScriptedHandler`, `_get`, `_count`, `_consumer` — extend `_consumer` with a `transient` argument):
  - `test_transient_crash_never_dead_letters`: handler script = 10 × `ConnectionRefusedError("db")` then `IngestResult(IngestOutcome.ACK)`; consumer with `max_crashes=2`, `transient=lambda e: isinstance(e, ConnectionRefusedError)`; publish one id → eventually 11 calls; DLQ count 0; retry and main counts 0; caplog has exactly one WARNING record from the consumer about the database and one INFO record containing `Database reachable again`.
  - `test_transient_crash_keeps_the_crash_header`: handler script = `RuntimeError("bug")`, `ConnectionRefusedError("db")`, `ACK`; with a recording spy on the retry forward (or by reading the retry queue with a non-consuming peek), the copy after the transient failure carries `x-fontes-crashes == 1` (from the first, real crash), not 2.
  - `test_non_transient_crash_still_dead_letters`: same consumer with the transient predicate, handler raising `RuntimeError("bug")` always, `max_crashes=2` → lands in the DLQ after 3 calls.
- [ ] **Step 2:** Run them. Expected: FAIL (`transient` unknown).
- [ ] **Step 3: Implement.** In `_carry_out`'s `except Exception` branch: if `self._transient(exc)`, log the warning only when not already in a transient run, set the run flag, forward to `self._topology.retry` with the error text and `crashes=None` (headers copied unchanged), return. On any non-crash outcome, if the run flag is set, log `Database reachable again` at info and clear it. The default `_never` returns False.
- [ ] **Step 4: Wire** `transient=database_unavailable` in `container.build_worker`; add a test that the built worker's consumer uses it (e.g. `build_worker(settings)._consumer._transient is database_unavailable`, or follow the existing wiring-test style). README "How ingestion works": one sentence that a document whose processing hits an unreachable database waits in the retry queue until Postgres is back, without using up its crash allowance.
- [ ] **Step 5:** Backend checks. Commit `Worker waits out a database outage instead of dead-lettering`.

### Task 3: Live check on a scratch stack

**Files:** none changed (report only). Uses the scratch compose project `fontes-rel` with image tag `fontes-rel-backend`, an empty scratch env-file, and the repo's `docker-compose.yml`.

- [ ] **Step 1:** Build and start the scratch stack (`docker compose -p fontes-rel --env-file <empty> up -d --build` with scratch image tags via an override file in the scratchpad; host ports must not clash with the user's `fontes` stack — override them in the scratch override file).
- [ ] **Step 2:** The scratch Ollama needs bge-m3: seed its volume by copying from `fontes_ollama` mounted read-only (never write to `fontes_ollama`). Upload both `docs/samples/lumen-kettle.md` and `docs/samples/sad-pravila.md`, then at once `docker stop fontes-rel-postgres-1` (the second document's message is waiting in the main queue and will meet the outage), wait 40 s, `docker start fontes-rel-postgres-1`.
- [ ] **Step 3:** Expected: the document reaches `ready` within about a minute of Postgres coming back, without restarting the worker; the scratch DLQ (`fontes.ingest.dlq` in the scratch RabbitMQ) holds 0 messages; the worker log shows one database warning and one `Database reachable again`.
- [ ] **Step 4:** Tear down only the scratch project (`docker compose -p fontes-rel down -v`), remove the scratch image, verify the `fontes_*` volumes are untouched. Write the evidence to the report.
