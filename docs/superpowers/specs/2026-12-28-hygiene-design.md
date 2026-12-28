# Hygiene and UI minors (M12, group 3)

Date: 2026-12-28. Status: approved.

## Intent

Close M12 by clearing the deferred minors that are real hygiene: things a person running fontes locally would trip over (ports open to the network, small UI glitches, an eval that crashes on a Windows console) and things a reader of the repository on GitHub would notice (a README that contradicts itself, unpinned images, raw errors on `/health`, test-suite traps). Nothing here changes how documents are processed or how answers are produced.

## Scope (user picked items 1, 4, 8, 9, 10, 11, 13 of the deferred list)

1. **Ports.** Every host port in `docker-compose.yml` binds `127.0.0.1` only (Postgres, RabbitMQ AMQP and management, Ollama, api, frontend). README gets one line on overriding the frontend port to reach the UI from another device. The demo overlay's Caddy keeps 80/443 on all interfaces.
2. **UI.**
   - The follow-up chip is cleared when another history entry is opened.
   - A failure is announced once: no `role="alert"` inside the `aria-live` region.
   - History polling does not run while the tab is hidden (`document.visibilityState`), and resumes when it becomes visible.
   - `Retry` and Delete keep their visible text; each gets `aria-describedby` pointing at its document's title, so screen readers can tell rows apart.
3. **README.** The Limitations item "Each question stands alone" is rewritten to match explicit follow-up questions (M10).
4. **Images.** Base images (python, node, nginx, pgvector, rabbitmq, ollama, and Caddy in the demo overlay) are pinned by digest, with the tag kept in a comment. The backend image installs the package non-editable.
5. **Health and secrets.** `/health` reports only the error type per dependency, not the raw exception text. `scrub()` also hides percent-encoded passwords.
6. **Tests and code tidy.**
   - Rename `test_database_url` in `tests/integration/database.py` (pytest-collection trap); quote-escape the name in `CREATE DATABASE`.
   - Missing tests: retry lost-race branch, sequential double retry, nack still sent when give-back raises, API upload with a Unicode / upper-case filename.
   - Replace the idle-stop test's `sleep(1.0)` with a deterministic wait; rename `test_unacked_message_is_redelivered_after_consumer_dies` to what it checks.
   - `max_upload_bytes` is configured in one place (not passed to both `create_app` and `DocumentService`).
7. **Eval.**
   - Output works on a cp1251 console (reconfigure stdout/stderr to UTF-8 with replacement).
   - Ctrl+C writes the JSON report for the cases finished so far.
   - A sample stuck in `queued` for 60 s gives a clear "is the worker running?" error instead of waiting 300 s.
   - Samples are matched by title and content hash; a same-titled document with different content is reported, not silently used.

## Non-goals

Behaviour changes held for a separate decision: documents stuck after a Postgres outage, crash-counted attempts, number-check precision, language of answers, the lead-in heuristic, URL loader error classes, DOCX edge cases. All demo items (deploy is shelved).

## Anti-goals

- The local stack stops working out of the box (`docker compose up` then `http://localhost:28080` must still work).
- A pinned image that does not exist for the developer's platform (digests must be multi-arch index digests).
- Visible UI text changing (`Retry`, Delete labels stay).

## Approaches

One sensible way per item; no alternatives were worth weighing (each is a local fix in the file that owns it).

## Left to the builder

Exact digests (resolved at build time from the current tags), the exact `/health` error wording, the shape of the stuck-sample error, the deterministic wait in the idle-stop test.
