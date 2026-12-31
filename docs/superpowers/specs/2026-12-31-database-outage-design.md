# Documents survive a Postgres outage (deferred item 1)

Date: 2026-12-31. Status: approved (short design).

## Intent

Someone runs fontes locally and Postgres goes away for a while (container restarted, laptop asleep, `docker compose restart postgres`). Today any document whose message is in flight during that time is lost to the worker: the handler cannot reach the database, the consumer counts each failure as a crash (`x-fontes-crashes`), and after `INGEST_MAX_ATTEMPTS` (3) crashes, about 15–20 s with the 5 s retry delay, the message goes to the DLQ. The row stays `queued` with its published mark (the relay ignores it) or `processing` (no Retry button). Only a worker restart recovers it. After this change such a document simply waits for the database and is processed when it is back, with no restart.

## Goals

- A handler failure caused by the database being unreachable sends the message to the retry queue without increasing the crash count, so it keeps coming back every retry delay until Postgres answers.
- All other handler failures keep today's behaviour (crash count, DLQ after the limit).
- One warning per outage in the worker log, not one per message per 5 s; one info line when a message gets through again.

## Non-goals

- A Postgres outage in the middle of processing still costs the attempt `start_processing` already recorded (deferred item 2, handled next).
- The relay loop and the startup sweep are unchanged (the startup sweep still fails the worker start if Postgres is down; the container restart policy covers that).
- The API's behaviour during an outage.

## Anti-goals

- A document that really crashes the worker looping forever: only connection-class errors are exempt.
- Duplicate messages: none are added; the same message keeps cycling.
- Log spam during a long outage.

## Approaches

- **A. Do not count an unreachable database as a crash (chosen by the user).** Fixes the cause: the message never dies while the database is away.
- B. Re-run the startup sweep once after an outage is over. Also catches other losses, but republishes documents that are legitimately waiting (noisy duplicates).
- C. A Retry button for documents `queued`/`processing` longer than N minutes. Needs the person to notice; N is easy to confuse with a long batch.

## Design

- `fontes/adapters/persistence/errors.py` (new): `database_unavailable(exc: BaseException) -> bool`. True for (my call): `OSError` (includes `ConnectionRefusedError` and `socket.gaierror`, the DNS failure for `postgres` when its container is stopped), `TimeoutError`, SQLAlchemy's pool `TimeoutError`, asyncpg connection errors (`PostgresConnectionError` family, `CannotConnectNowError` "database is starting up", `ConnectionDoesNotExistError`, `InterfaceError` on a closed connection), and a SQLAlchemy `DBAPIError` whose `connection_invalidated` is true or whose `orig` (or `__cause__`) is one of these. False for query, data and integrity errors and anything else. It looks through `__cause__`/`__context__` chains at most a few levels deep.
- `IngestConsumer` gets `transient: Callable[[BaseException], bool]` (default: always false, so existing tests and callers keep today's behaviour). In the crash path, when `transient(exc)` is true: forward to the retry queue with the error header and the crash header unchanged; log a warning only on the first such failure since the last success; on the next successful outcome after such failures log once at info level ("Database reachable again").
- `container.build_worker` passes `database_unavailable`. The messaging adapter does not import the persistence adapter.

## Testing

- Unit tests of `database_unavailable` for each class above, wrapped and bare, and for negatives (`IntegrityError`, `ProgrammingError`, `ValueError`).
- Consumer integration test (local RabbitMQ): a handler raising a transient error 10 times then succeeding → the message is acked, never reaches the DLQ, and its crash header is unchanged; a non-transient error still dead-letters after the limit; one warning for the run of failures.
- Integration test: a repository pointed at a closed port (127.0.0.1:5999) raises something `database_unavailable` recognises.
- Live check on a scratch compose project (`fontes-rel`, never the user's `fontes`): upload a document, stop the scratch Postgres for 30–40 s, start it again; the document reaches `ready` without a worker restart, nothing in the DLQ.

## Left to the builder

The exact exception list after checking what asyncpg/SQLAlchemy actually raise in the closed-port test; the log wording; where the warning state lives in the consumer.
