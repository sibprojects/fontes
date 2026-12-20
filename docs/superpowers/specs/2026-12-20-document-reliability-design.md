# Document processing reliability (M12, group 2)

Date: 2026-12-20. Status: approved.

## Intent

Someone runs fontes on their own machine and adds documents. Today a document can get stuck or fail for reasons that have nothing to do with the document itself, and the only way out is a restart they don't know about, or deleting and re-adding the document. After this work a document only ends up `failed` when the document really is the problem, a stuck document moves on by itself, and a failed one can be retried with one click.

The reader of the code on GitHub is secondary: the code should stay as clean as it is, but effort goes to what the person running it sees.

## What the person sees today (the problems)

1. **Stuck in `queued` forever.** If RabbitMQ is down or stalled when a document is added, the upload succeeds and the document is saved as `queued`, but the publish fails (it gives up after `PUBLISH_TIMEOUT_SECONDS`, 3 s). Only a worker restart republishes it (the startup sweep). Nothing tells the person.
2. **A restart costs an attempt.** On SIGTERM the worker closes its channel at once; the in-flight message goes back to the queue, but `start_processing` has already counted the attempt. `docker stop` waits 10 s by default, then kills. A few restarts (`docker compose restart`, an update) during processing push a healthy document to `failed` ("Gave up after 3 attempts").
3. **Dead end for a failed document.** A document that failed for a temporary reason (say, Ollama was off for all three attempts) can only be deleted and uploaded again (or the URL typed again).
4. **Upload minors.** `HTTP://Example.com/a` and `http://example.com/a` are added as two documents; a file named just `.pdf` gets 415 "(none)"; FastAPI's own 422 puts a list in `detail` while ours put a string; if deleting the stored file fails after the row is deleted, the file is orphaned and DELETE returns 500.

## Goals

- A document added while the broker was down starts processing within about a minute of the broker coming back, with no restart.
- Stopping or restarting the worker during processing does not cost the document an attempt when the worker gets to stop cleanly.
- A `failed` document can be retried from the documents list; the retry starts with a fresh attempt count and needs no re-upload.
- The four upload minors above are fixed.
- README "How ingestion works" and the API table describe the new behaviour.

## Non-goals

- Several workers. The design keeps assuming a single worker (the startup sweep already does).
- Quorum queues, delivery limits or any change of queue type.
- Outbox for retry/DLQ copies: the consumer already republishes them with confirms and nacks the original on failure.
- Progress within a document (percent done), cancelling a running document.
- Merging URL documents already stored in mixed case.
- The other deferred messaging minors (cancelled `AmqpConnection.get()` leak, NXDOMAIN as permanent, TimeoutError rewording, 30-minute consumer timeout for very long documents). They stay deferred.

## Anti-goals (a failure even if it works)

- Duplicate messages piling up in the main queue during a normal batch upload (20 documents waiting their turn must not be republished).
- A document that crashes the worker (OOM, segfault, kill) looping forever. Crash protection stays.
- A retry button that can bypass demo mode's read-only rule.
- An upload that fails or slows down because the broker is down (today's "the upload still succeeds" stays).

## Approaches considered (for problem 1)

- **A. Periodic sweep by age.** Every 30 s the worker republishes documents `queued` for more than a minute. Simple and catches any lost message, but a batch upload legitimately waits in `queued` for minutes, so each sweep adds duplicates; the queue grows, and a duplicate arriving before a retry's delay can spend an attempt early. Rejected: it breaks the normal case.
- **B. "Published" mark (chosen by the user).** A document records when the broker confirmed its message. The API sets it right after a confirmed publish. The worker periodically publishes documents that have no mark. No duplicates in the normal case; costs one column and a migration. The startup sweep stays for messages lost inside the broker.

## Design

### 1. Published mark and relay (problem 1)

- New nullable column `documents.published_at` (timestamptz), migration `0006`. Backfill (my call): `published_at = created_at` for rows that are `processing`, `ready` or `failed`; `queued` rows stay null, so the relay publishes them once — correct, since a row still `queued` at upgrade time may well have lost its message.
- `DocumentService._queued`: after a confirmed `publish_ingest`, set `published_at = now`. If publishing fails or times out, leave it null (the upload still succeeds, as today).
- Retry (section 3) publishes like an upload: on a confirmed publish it sets `published_at = now`, on a failed one it sets `published_at = null` so the relay takes over. It does not clear the mark before publishing, so the relay cannot race it.
- Worker relay loop: every `WORKER_RELAY_INTERVAL_SECONDS` (default 15), select documents with `status = 'queued' AND published_at IS NULL AND created_at < now - 30 s`, publish each with confirms, set `published_at` on success. A failure (broker still down) is logged once per outage at warning level, not every tick, and the loop keeps going. The loop runs alongside the consumer and stops with the worker.
- The startup sweep stays as is (republish all `queued` and `processing`); it also sets `published_at` where it was null.
- The 30 s age condition (my call; ten times the default publish timeout) keeps the relay away from an upload whose publish is still in flight, so a normal upload never gets a duplicate.
- A message republished by the relay for a document the API did publish (the confirm arrived but the mark write failed) is a harmless duplicate: processing is idempotent.

### 2. Clean stop (problem 2)

- On SIGTERM/SIGINT: cancel the consumer (no new messages), then wait for the in-flight handler up to `WORKER_STOP_GRACE_SECONDS` (default 25).
- If it finishes, its outcome is carried out normally (ack / retry / DLQ) before the channel closes.
- If the grace runs out: cancel the handler; the document goes back to `queued` with the attempt returned (`attempts - 1`, error cleared) and the message is nacked with requeue, unchanged (headers included). Returning the attempt happens only on this cancel path.
- The give-back update is guarded (my call): only when the row is still `processing`, so a document deleted or finished during the grace is not resurrected. The nack is sent even if that update fails; `processing` is a runnable status, so the redelivery still processes it (at the cost of the attempt).
- `docker-compose.yml`: `stop_grace_period: 30s` on `worker` (above the 25 s grace so Docker does not kill it first).
- A real crash (kill -9, OOM, container killed) still costs the attempt: that is the loop guard the anti-goals keep.
- Windows dev runs have no loop signal handlers (Ctrl+C interrupts `asyncio.run`); clean stop there is not required.

### 3. Retry a failed document (problem 3)

How attempts work today (from the code, so the builder need not guess): the attempt count lives only in Postgres (`documents.attempts`, incremented by `start_processing`, compared with `INGEST_MAX_ATTEMPTS` by `IngestionService`). Messages carry only the document id plus two headers: `x-fontes-error` (informational) and `x-fontes-crashes` (counts unexpected handler exceptions, consumer-side, independent of the DB count). A failed document's last message went to the DLQ, which nothing consumes, and the retry queue only ever holds copies for `queued` documents. So resetting the row is enough, and a retry publishes a fresh message with no headers (crash count 0). A stray old message meeting a retried document is handled by the existing rule: `start_processing` only takes runnable rows.

- `POST /documents/{id}/retry`:
  - `failed` → set `status = queued`, `attempts = 0`, `error = null`, `published_at = null`, then publish (same bounded publish as an upload; on failure the relay picks it up). Returns 200 with the document.
  - unknown id → 404.
  - any other status → 409 with a `detail` string (e.g. "Only a failed document can be retried").
  - demo mode → 403, through the same `refuse_document_writes` dependency as other document writes.
- Chunks of a failed document: a failed document normally has none; the pipeline already replaces a document's chunks when it processes it. Builder confirms this and keeps it.
- UI: a "Retry" button next to a `failed` document's error in the documents list; hidden in demo mode like Delete. While the request runs the button is busy (same pattern as Delete); afterwards the list refreshes and starts polling because the document is `queued`.
- Permanent failures (a corrupt PDF) can be retried too; it will fail again with the same reason. Not worth a special case.

### 4. Upload minors (problem 4)

- **URL case.** `normalize_url` lowercases the scheme and the host (not the path, query or fragment). Duplicates are then found by the existing unique index. Already stored mixed-case URLs are not touched.
- **`.pdf` filename.** A filename whose base name is only an extension (`.pdf`) is treated as having that extension: type `pdf`, title `.pdf` (or an equivalent readable title — builder's call), instead of 415 "(none)".
- **Error format.** FastAPI's request-validation 422 returns `{"detail": "<one readable string>"}` like our own errors (fields and messages joined). The frontend already shows `detail` as text.
- **Orphaned file on delete.** If deleting the stored file fails after the row is deleted, log a warning and still return 204; the document is gone from the person's point of view.

### Settings and docs

- New settings: `WORKER_RELAY_INTERVAL_SECONDS` (15), `WORKER_STOP_GRACE_SECONDS` (25). Listed in README with the other ingestion settings.
- README "How ingestion works": replace "the document stays `queued`" with the relay behaviour; add clean stop and retry; API table gets the retry endpoint; Limitations keeps the 30-minute consumer timeout.

## Testing

Every behaviour change gets a failing test first. Integration tests (testcontainers Postgres and RabbitMQ) where the behaviour lives in the broker or the database: the relay publishing an unpublished document once the broker is reachable; a clean stop finishing the in-flight document; a cancelled one getting its attempt back and its message requeued; retry endpoint statuses and the demo 403. Unit tests for the URL, filename, 422 and delete cases. Frontend tests for the Retry button (shown only for `failed`, hidden in demo, busy state, refresh).

## Left to the builder

- Module placement of the relay loop (inside `Worker` or a small class next to it) and how the cancel-and-return-attempt path is wired between consumer and service.
- The exact 422 string format (check whether any frontend code or test asserts on 422 text).
- Whether the migration backfills `published_at`.
- Test helpers for stopping a worker mid-message.
