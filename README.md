# Fontes

[![CI](https://github.com/sibprojects/fontes/actions/workflows/ci.yml/badge.svg)](https://github.com/sibprojects/fontes/actions/workflows/ci.yml)

> *Fontes* is Latin for "sources".

Fontes answers questions about your own documents, and every answer cites its sources. You upload PDFs or other docs, ask a question, and each claim in the answer links back to the document and page it came from.

**Stack:** FastAPI · PostgreSQL + pgvector · RabbitMQ · Ollama (local LLM) or Claude · React

![An answer with its cited source opened](docs/screenshots/ask.png)

## Architecture

```mermaid
flowchart LR
    browser([Browser]) --> nginx["nginx<br/>(React UI)"]
    nginx -- "/api" --> api["api<br/>(FastAPI)"]
    api --> pg[("Postgres<br/>+ pgvector")]
    api -- "fontes.ingest" --> mq[["RabbitMQ"]]
    mq --> worker["worker"]
    worker --> pg
    worker -- "embeddings" --> ollama["Ollama<br/>bge-m3 · qwen2.5"]
    api -- "embeddings, chat" --> ollama
    api -. "chat (LLM_PROVIDER=claude)" .-> claude["Claude API"]
```

**Ingest path.** An upload or URL is stored and recorded as `queued`, and its id is published to RabbitMQ. The worker picks it up, parses it (PDF, Word, Markdown, HTML or a web page), splits it into chunks, embeds them with `bge-m3` on Ollama and stores the vectors in Postgres with pgvector. Failures are retried with a delay, then marked `failed` with the reason (see [How ingestion works](#how-ingestion-works)).

**Ask path.** The api embeds the question, finds the closest chunks in pgvector and hands them to the chat model (Ollama, or Claude when configured) as numbered sources. The answer streams back to the browser over SSE. When it is complete, the api checks every `[n]` citation against the sources it gave, labels the answer and stores it in the history.

## Run locally

You need Docker with Compose.

```bash
docker compose up --build
```

The first start downloads two models into the `ollama` volume, about 6 GB in total: the embedding model `bge-m3` (about 1.2 GB) and the chat model `qwen2.5:7b` (about 4.7 GB). That takes a while, and later starts reuse the volume. The worker starts as soon as `bge-m3` is there, so documents ingest while the chat model is still downloading; a question asked before it is there gets an error that names the pull command. On a smaller machine pick a smaller chat model, for example `CHAT_MODEL=qwen2.5:3b docker compose up --build` (or `qwen2.5:1.5b`); answers get weaker as the model shrinks. Answering also needs memory for the model: about 6 GB for `qwen2.5:7b`.

With an NVIDIA GPU, add the GPU overlay so Ollama runs on it (Docker Desktop on Windows supports this out of the box; Linux needs the NVIDIA Container Toolkit):

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

`qwen2.5:7b` fits in 8 GB of video memory. On a GPU an answer takes a second or two; on CPU, about a minute.

Then open **http://localhost:28080**: upload a document on the Documents tab, wait for it to be `ready`, and ask about it on the Ask tab. To try it without your own files, upload the fictional samples in [`docs/samples/`](docs/samples/): a kettle manual in English and garden-club rules in Russian.

To check the API directly, run:

```bash
curl localhost:8000/health
# {"status":"ok","checks":{"database":"ok","rabbitmq":"ok"}}
```

| Service | URL |
|---|---|
| Web UI | http://localhost:28080 (nginx; also proxies the API at `/api/...`) |
| API | http://localhost:8000 (OpenAPI docs at `/docs`) |
| RabbitMQ management | http://localhost:15672 (login `fontes` / `fontes`) |
| Ollama | http://localhost:11434 (local embeddings and chat) |
| Worker | no port: consumes the ingest queue (`docker compose logs -f worker`) |

Every port listens on `127.0.0.1` only, so nothing is reachable from other machines. To open the UI to your network, publish it on all interfaces in a `docker-compose.override.yml` (compose loads it automatically):

```yaml
# docker-compose.override.yml
services:
  frontend:
    ports: !override
      - "28080:80"
```

The `!override` tag needs Docker Compose 2.24.4 or later.

Database migrations run automatically: the one-shot `migrate` service applies them before `api` and `worker` start.

## Screenshots

![The Documents tab with two sample documents ready](docs/screenshots/documents.png)

The Documents tab: uploads and URLs with their ingest status, refreshed while anything is still processing.

![The Ask tab at phone width, with the history above the answer](docs/screenshots/history.png)

At phone width the history sits above the answer; picking an entry shows the stored answer with its sources.

## API

| Method | Path | What it does |
|---|---|---|
| `POST` | `/documents` | Upload a file (multipart field `file`): `.pdf`, `.docx`, `.md`, `.markdown`, `.html`, `.htm`, up to 20 MiB |
| `POST` | `/documents/url` | Add a web page by URL: `{"url": "https://..."}` |
| `GET` | `/documents` | List documents, newest first. Each has `status`, `error`, `attempts` and `max_attempts` (`INGEST_MAX_ATTEMPTS`), so a client can show "retry 2/3" |
| `GET` | `/documents/{id}/chunks` | The document's chunks in order: `[{"ordinal", "location", "text"}]` (empty until it is `ready`) |
| `POST` | `/documents/{id}/retry` | Requeue a `failed` document with its attempts reset; `409` if it is not `failed` |
| `DELETE` | `/documents/{id}` | Delete a document, its stored file and its chunks |
| `POST` | `/ask` | Ask a question: `{"question": "..."}`, or a follow-up: `{"question": "...", "follow_up_of": "<question id>"}`; the answer streams back as Server-Sent Events (see [Ask](#ask)) |
| `GET` | `/questions` | The 50 latest questions, newest first: `[{"id", "question", "label", "follow_up_of", "created_at"}]` |
| `GET` | `/questions/{id}` | One question with its full answer, paragraphs, citations and `follow_up_of` |

A new document is `201 Created`. Uploading the same content again, or adding the same URL, returns the existing document with `200 OK`. Errors come back as `{"detail": "..."}` with `400` (empty file), `413` (too large), `415` (unsupported type), `422` (invalid URL), `404` (unknown id) or `409` (retrying a document that is not failed: "Only a failed document can be retried"). Request-validation errors (`422`) also come back as a single string `detail`, e.g. `url: Field required`.

```bash
curl -F file=@notes.md localhost:8000/documents
curl -H 'content-type: application/json' -d '{"url":"https://example.com"}' localhost:8000/documents/url
curl localhost:8000/documents
curl localhost:8000/documents/<id>/chunks
curl -X DELETE localhost:8000/documents/<id>
```

A new document starts as `queued` and the worker takes it to `ready`; see [How ingestion works](#how-ingestion-works).

## Ask

`POST /ask` answers from the `ready` documents only. It finds the chunks closest to the question (cosine similarity of `bge-m3` vectors), hands them to the chat model as numbered sources, and streams the answer:

```bash
curl -N -H 'content-type: application/json' -d '{"question":"How do I install it?"}' localhost:8000/ask
```

```text
event: token
data: {"text": "Run `make install`"}

event: token
data: {"text": " [1]."}

event: verdict
data: {"question_id": "…", "label": "supported", "paragraphs": [{"text": "Run `make install` [1].", "supported": true, "citations": [1], "unmatched": []}], "citations": [{"n": 1, "document_id": "…", "document_title": "guide.md", "location": "Install", "url": null, "excerpt": "…"}]}
```

- **`token`** events carry the answer as the model writes it. This text is provisional.
- **`verdict`** comes once, at the end. It holds the verified answer, which is what is stored in the history. Show this one.
- **`error`** (`{"detail": "..."}`) replaces the verdict if anything fails mid-way, for example `Cannot reach Ollama at http://ollama:11434/: ...`. A failed question is not stored.

A blank question, or one over 2000 characters, is rejected with `422` before any streaming, and so is a `follow_up_of` naming no stored question ("The earlier question was not found"). A request body over 64 KiB (more if `QUESTION_MAX_CHARS` is raised) is refused with `413` before it is read in full.

**Follow-ups.** With `follow_up_of`, the earlier turns (that question and the one it followed up on, up to `ASK_FOLLOW_UP_TURNS`) are used twice. Their questions are embedded together with the new one, so "And for green tea?" still finds the kettle manual. And they go into the prompt as context, with their `[n]` markers removed and each answer cut to 1500 characters. The answer still has to cite the sources retrieved for this turn, so verification and `not_found` work as for any question.

**How verification works.** The model is told to put a source marker such as `[1]` or `[2][3]` in every paragraph and list item. After the answer is complete, Fontes splits it into paragraphs (blank-line separated) and list items, and checks each marker:

- **Valid markers.** A marker that names one of the sources given to the model is kept. A group like `[2, 1]` is rewritten as `[2][1]`.
- **Invalid markers.** A marker that names a source the model never saw, such as `[9]` when there were 6 sources, is removed from the text.
- **Paragraphs.** A paragraph is `supported` if at least one valid marker is left in it and every number in it appears in the cited sources.
- **Code.** Brackets inside code (`` `arr[0]` `` or a fenced block) and indexes such as `a[2]` are not markers: they are left as they are and never count as citations. A fenced block is one paragraph even with blank lines inside.
- **Fullwidth markers** such as `【1】` count too and are rewritten as `[1]`.
- **Lead-in lines.** A single line ending in `:` right before a list ("Here is how:", `**Steps:**`) counts as supported if the list cites a source. A line that also makes a claim ("It holds 9 litres. Here is how:") does not.

| Label | Meaning |
|---|---|
| `supported` | Every paragraph cites a real source, and every number in it appears in the cited sources |
| `partially_supported` | Some paragraphs do, some don't |
| `unsupported` | No paragraph does |
| `not_found` | Nothing relevant was found, so the model was not asked, or the model replied `NOT_FOUND` |

Verification checks that each claim *points at* a source. It also checks numbers: a paragraph whose number is not in the sources it cites is not supported, and the answer shows which number ("Not in the cited source: 70"). It only asks whether the number appears in the cited source, not whether it answers the question. Other claims are not checked against the source text. The source excerpt is in the verdict's `citations`, so a reader can check.

**Not found.** If no chunk scores at least `ASK_MIN_SCORE`, the model is not called at all. The answer is "I could not find anything about this in your documents." with the label `not_found`, and it is stored in the history like any other answer. The model is also asked to reply `NOT_FOUND` when the sources do not answer; such an answer is labelled `not_found` too.

**History** keeps a snapshot of each cited source (title, location, excerpt), so old answers still show their sources after the document is deleted.

Ask settings: `CHAT_MODEL` (`qwen2.5:7b`), `LLM_TIMEOUT_SECONDS` (300.0), `LLM_NUM_CTX` (8192: the model's context window, always sent, because Ollama's default would silently cut off the sources), `LLM_TEMPERATURE` (0.1), `LLM_MAX_TOKENS` (1024: the longest answer; a longer one ends with an `error` event saying it was cut off), `ASK_TOP_K` (6: how many chunks are given to the model), `QUESTION_MAX_CHARS` (2000), `ASK_FOLLOW_UP_TURNS` (2, from 0 to 5: how many earlier turns a follow-up brings along; 0 keeps the link but uses none), and `ASK_MIN_SCORE` (0.42). `ASK_MIN_SCORE` is a cosine similarity threshold and is worth tuning on your own documents: raise it if unrelated questions get answered, lower it if real questions come back `not_found`. Under Compose these settings are passed to the `api` service, so set them in the shell or in a `.env` file next to `docker-compose.yml`, for example `ASK_MIN_SCORE=0.35 docker compose up -d api`.

## Switch to Claude

Answers come from the local Ollama model by default. To answer with Claude instead, set two variables and recreate the `api` container:

```bash
export LLM_PROVIDER=claude ANTHROPIC_API_KEY=sk-ant-…
docker compose up -d api
```

Or put both lines in a `.env` file next to `docker-compose.yml`. No code changes. Without a key the `api` refuses to start: Compose keeps restarting it and the UI gets `502` errors. The reason, `LLM_PROVIDER=claude needs ANTHROPIC_API_KEY`, is in `docker compose logs api`.

| Setting | Default | Meaning |
|---|---|---|
| `CLAUDE_MODEL` | `claude-opus-5-5` | The Claude model that writes the answer |
| `CLAUDE_EFFORT` | `low` | How much the model thinks before answering: `low`, `medium`, `high`, `xhigh` or `max` |
| `CLAUDE_MAX_TOKENS` | `8000` | The longest response, thinking included; a longer one ends with an `error` event saying it was cut off |

`LLM_TIMEOUT_SECONDS` applies to Claude too. `CHAT_MODEL`, `LLM_NUM_CTX`, `LLM_TEMPERATURE` and `LLM_MAX_TOKENS` are Ollama settings and are ignored.

- **Embeddings stay local.** Documents and questions are still embedded by `bge-m3` on Ollama, so switching back and forth needs no re-ingestion. The Ollama chat model (`CHAT_MODEL`) is not downloaded while `LLM_PROVIDER=claude`; it is pulled on the first start after you switch back.
- **What leaves your machine.** With Claude, the question and the retrieved excerpts (up to `ASK_TOP_K` chunks) are sent to Anthropic's API. Whole documents are not.
- **History** records the `provider` and `model` of each answer, so answers from both providers can sit side by side.
- **Refusals.** If the model declines a question, the API falls back server-side to another Claude model (`fallbacks: "default"`). If that one declines too, the answer ends with an `error` event.
- **Errors** such as a wrong key (`HTTP 401`, naming `ANTHROPIC_API_KEY`) or an overloaded API (`HTTP 529`) end the answer with an `error` event that carries the status and Claude's message.

## Public demo

`DEMO_MODE=true` turns the app into a read-only public demo, for a server that anyone can open:

- **Documents are read-only.** Uploading, adding a URL and deleting are refused with `403`; the Documents tab only lists. The sample documents are loaded once by `python -m fontes.seed`.
- **Limits on asking.** Each visitor (by IP address) gets `DEMO_IP_PER_MINUTE` (10) and `DEMO_IP_PER_DAY` (60) questions, and all visitors together `DEMO_DAILY_QUESTIONS` (300) per day. The daily cap is reserved before the model is called, so it also caps the load (and the bill, if you switch to Claude).
- **Private history.** Each visitor sees only their own questions (kept in the browser), and `GET /questions` is refused. The server deletes questions after `DEMO_RETENTION_DAYS` (7).
- **A local model.** Answers come from `qwen2.5:3b` on the server's CPU, so no API key is needed. Questions are up to 500 characters. Switching to Claude is a `.env` change (`LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY`).
- **The page** shows a banner and suggested questions.

`docker-compose.demo.yml` adds Caddy for HTTPS, publishes no port but Caddy's, and requires passwords. The runbook is [docs/deploy.md](docs/deploy.md).

## Frontend

The web UI in `frontend/` is a small React + TypeScript app built with Vite. It has three areas:

- **Documents:** upload a file or add a URL, watch the status (`queued`, `processing…`, `retry 2/3`, `ready`, `failed` with the reason), retry a failed one, delete a document. The list refreshes itself while anything is being ingested.
- **Ask:** the answer streams in under a "verifying…" mark. When the verdict arrives it is replaced by the verified answer: the label, unsupported paragraphs highlighted, and the sources below; click a source to see the excerpt the model was given.
- **Follow up:** the button under an answer makes the next question a follow-up to it, shown as a "Following up on: …" chip above the box (× cancels it). The answer then says which question it follows, and the history marks it with ↳. It works on answers opened from the history too.
- **History:** a sidebar of past questions; click one to see its stored answer and sources.

The app calls the API under `/api`. In Compose, nginx serves the build and proxies `/api/` to the `api` service with buffering off, so the answer streams token by token; in development, Vite does the same proxying. The browser sees one origin, so the API needs no CORS. `POST /ask` is read with `fetch` and a small SSE parser, because the browser's `EventSource` only does `GET`.

It is kept deliberately plain, because the frontend is not the point of the project: no router (two tabs in `useState`), no state library, no CSS framework, no Markdown renderer (answers are shown as text with their line breaks). The API types in `src/api/types.ts` are written by hand to mirror `backend/fontes/api/schemas.py`.

## How ingestion works

Adding a document saves it as `queued` and publishes `{"document_id": "..."}` to RabbitMQ. The `worker` service consumes it, marks the document `processing`, processes it and marks it `ready`. The Postgres row is the source of truth for status; RabbitMQ only carries the work.

Processing means: extract the text, split it into chunks of up to about 1500 characters (with a 200-character overlap), embed each chunk with Ollama, and store the chunks and their vectors in Postgres (pgvector). A rerun replaces a document's chunks, so a retry never leaves duplicates. A document whose processing hits an unreachable database waits in the retry queue until Postgres is back, without using up its crash allowance (an attempt already under way still counts). A `failed` document can be retried by hand with `POST /documents/{id}/retry`: it goes back to `queued` with its attempts reset and is published again.

| Format | How a chunk is cited |
|---|---|
| PDF (`.pdf`) | page: `p. 4`, or `pp. 4–5` for a chunk that spans two pages |
| Word (`.docx`) | the nearest heading above it (paragraphs styled Title or Heading 1–9, in any language of Word, or styles based on them); tables are read row by row, one line per row; text boxes are not read |
| Markdown (`.md`, `.markdown`) | the nearest heading above it |
| HTML (`.html`, `.htm`) and web pages (by URL) | the nearest heading above it |

When there is no heading, the chunk is cited by position: `part 3 of 12`. Web pages are fetched by the worker (HTML only, up to 20 MiB, up to 5 redirects).

```mermaid
flowchart LR
    api[api] -->|publish| main[fontes.ingest]
    main --> worker[worker]
    worker -->|transient error| retry[fontes.ingest.retry<br/>TTL 5 s]
    retry -->|expires| main
    worker -->|permanent error or<br/>attempts used up| dlq[fontes.ingest.dlq]
```

- **Ack after the work.** A message is acked only after the document's new status is written, or after its retry or DLQ copy is confirmed by the broker. If the worker dies mid-way, RabbitMQ redelivers the message.
- **Clean stop.** On SIGTERM the worker stops taking messages and gives the document in flight up to 25 s (`WORKER_STOP_GRACE_SECONDS`) to finish; its ack, retry or DLQ copy is carried out before the channel closes. A document still running after that is cancelled, gets its attempt back (`queued`, nothing lost) and its message returns to the queue unchanged.
- **Retries.** A transient failure (say, a service is unreachable) puts the document back to `queued` and sends the message to `fontes.ingest.retry`. After a fixed 5 s TTL it flows back into the main queue. Attempts are counted in Postgres; after 3 the document is `failed` with the error stored, and the message goes to the DLQ with the error in the `x-fontes-error` header.
- **Permanent or transient.** A corrupt or password-protected PDF, a file with no extractable text, an unsupported content type or an HTTP 4xx from a URL is permanent: the document is `failed` at once. Ollama or Postgres being unreachable, a network error, or an HTTP 408, 429 or 5xx is transient and retried; the stored error says which service failed (for example `Cannot reach Ollama at http://ollama:11434/: ...`).
- **No loops.** A permanent failure (a corrupt file) goes to the DLQ at once. A message that cannot be decoded (not JSON, or nested too deeply to parse) goes straight to the DLQ. If the handler raises unexpectedly (say, Postgres is down), the message is retried with a crash count in the `x-fontes-crashes` header and goes to the DLQ on the 4th crash. If the worker process dies outright (a clean stop does not count), RabbitMQ redelivers the message; every delivery counts as an attempt, and once 3 are used up the next delivery marks the document `failed` ("Gave up after 3 attempts") without processing it again.
- **Idempotent.** A redelivered or duplicate message for a `ready` or `failed` document does nothing; one for a deleted document is dropped.
- **Broker down or stalled at upload time.** The upload still succeeds (publishing gives up after 3 s) and the document stays `queued`, unpublished. The worker relays it: every 15 s it publishes `queued` documents whose message never got a broker confirmation (older than 30 s), and keeps trying while the broker is down, logging one warning per outage.
- **Recovery sweep.** On startup the worker republishes every `queued` and `processing` document (and marks them published), so a message lost with the broker or the previous worker, or dead-lettered while the database was down, is picked up again. RabbitMQ keeps its data in a volume, so queued messages also survive `docker compose down`.

To watch it, open the management UI at http://localhost:15672 → **Queues**: the three `fontes.ingest*` queues, their message rates, and (via **Get messages** on the DLQ) the failed messages with their error headers. `docker compose logs -f worker` shows each outcome.

Settings (environment variables): `INGEST_MAX_ATTEMPTS` (3), `INGEST_RETRY_DELAY_MS` (5000), `WORKER_PREFETCH` (1), `WORKER_RELAY_INTERVAL_SECONDS` (15), `WORKER_STOP_GRACE_SECONDS` (25), `PUBLISH_TIMEOUT_SECONDS` (3.0). The retry delay is a queue argument: after changing it, delete `fontes.ingest.retry` so it is declared again.

Ingestion settings: `OLLAMA_URL` (`http://localhost:11434`; `http://ollama:11434` in Compose), `EMBEDDING_MODEL` (`bge-m3`), `EMBEDDING_DIMENSION` (1024), `EMBED_BATCH_SIZE` (16), `OLLAMA_TIMEOUT_SECONDS` (120.0), `URL_FETCH_TIMEOUT_SECONDS` (20.0, per network operation), `URL_FETCH_DEADLINE_SECONDS` (60.0, for the whole fetch), `CHUNK_MAX_CHARS` (1500), `CHUNK_OVERLAP_CHARS` (200), `CHUNK_MIN_CHARS` (300).

### Changing the embedding model

The vector dimension is fixed by the database migration (`vector(1024)` for `bge-m3`). To use another model:

1. Set `EMBEDDING_MODEL` and `EMBEDDING_DIMENSION`, and change the model in the `ollama-pull` service in `docker-compose.yml`.
2. Add an Alembic migration that changes the `chunks.embedding` column (and its HNSW index) to the new dimension.
3. Upload the documents again. Vectors from different models cannot be compared, and there is no re-index tool.

### Known limits

- **Scanned PDFs** (images with no text layer) are rejected with "No text could be extracted"; there is no OCR. DOCX is not supported.
- **Private addresses.** A URL whose host resolves to a private, loopback or link-local address is refused, at every redirect. DNS rebinding (a host that resolves differently between the check and the fetch) is not defended against; acceptable for a local, single-user app.
- **Long documents on CPU.** RabbitMQ's default consumer timeout is 30 minutes: a document that takes longer to embed is redelivered and counts another attempt.
- **Answer speed on CPU.** Without a GPU, `qwen2.5:7b` writes a few tokens per second, and the first question also loads the model into memory. A full answer can take a minute or more. A smaller `CHAT_MODEL` is faster.
- **Follow-ups are explicit.** A question sees earlier turns only when you ask it with **Follow up** (or `follow_up_of` in the API), and then only the last `ASK_FOLLOW_UP_TURNS` (2) turns. A plain new question does not see the previous one.

## Why not Celery

- **The stack is async end to end.** FastAPI, SQLAlchemy and `aio-pika` all run on one asyncio event loop. Celery's workers are synchronous at heart, so async code would need a bridge in every task.
- **The queue topology is explicit on purpose.** Queues, the TTL-based retry queue, the dead-letter queue and the ack rules are written out in `backend/fontes/adapters/messaging/` and can be read in one sitting. A framework would hide exactly the part this project means to show.

## Answer quality

`eval/cases.toml` holds 32 questions about the two fictional samples in `docs/samples/`:
- 24 can be answered from them, in English and Russian; four are asked in the other language than their document;
- two of those are follow-ups ("And for green tea?" after the oolong question, «А до какого числа его платить?» after the fee question), asked with `follow_up_of` set to the stored answer of the case they follow. Each asks for a fact another case asks for standalone, so the two can be compared;
- 8 are off-topic, four of them near the samples' topics (a toaster, roses), and the right answer to them is "nothing found".

The eval asks them through a running stack, the same way the web UI does:

```bash
cd backend
uv run python -m fontes.eval          # --base-url http://127.0.0.1:8000 by default
```

It uploads every sample (the API recognises copies it already holds, so an edited sample is detected and reported) and waits until each is `ready`; if nothing is being processed and a sample stays `queued` for 60 s, it stops with an error naming the worker. It refuses to run on a stack that holds any other document, because that would change what retrieval finds. Its questions land in the history like any other. It prints a summary and writes every answer to `eval/results/<time>.json`, which is git-ignored. Ctrl+C writes a partial report (`"interrupted": true`) and exits with code 130.

Each answerable question is checked for:
- **found**: the answer is not `not_found`;
- **cited**: it cites the expected document;
- **supported**: every paragraph cites a source;
- **facts**: it contains the expected facts (for example `90` for oolong). The match ignores case, the spaces inside numbers and the citation markers, a number only matches whole (`90` does not match `190`), and some facts list alternatives (`2 hours|two hours`);
- **language**: it is in the language of the question.

For an off-topic question, the check **not_found** passes when nothing was found. There is no second model judging the answers, so the scores are repeatable and free. The cost is that a correct answer worded differently from the expected fact counts as a miss.

Measured on 2026-12-18 with `qwen2.5:7b` on Ollama with an RTX 3070 Ti and the default settings, two runs on the 32 questions. Both gave the same result:

| check | run 1 | run 2 |
|---|---|---|
| found | 24/24 | 24/24 |
| cited | 23/24 | 23/24 |
| supported | 23/24 | 23/24 |
| facts | 21/24 | 21/24 |
| language | 21/24 | 21/24 |
| not_found | 8/8 | 8/8 |
| **passed** | 27/32 | 27/32 |

The median answer took 0.4 s and 0.3 s. Before the answer checks (`NOT_FOUND`, the number check, `ASK_MIN_SCORE` 0.45 instead of 0.42), the same 32 questions gave 24/32 twice on 2026-12-17, with the same model and hardware. The four near off-topic questions (toaster, dishwasher, roses, parking) were answered with "the sources do not say", labelled `supported` or `unsupported`; now the model replies `NOT_FOUND` and all 8 off-topic questions pass. The first baseline, on 2026-11-30 with 26 questions, gave 24/26 and 23/26.

The misses:
- **`kettle-vinegar`**, both runs. The answer is right ("no, use citric acid") but leaves out the warranty, which is the fact the case expects.
- **`garden-en-fee`** and **`garden-en-noise`**, both runs, the same as before the answer checks. The English question reaches the Russian document (as before), but the model answers in Russian. The prompt asks for the language of the question and the model does not follow it when the sources are in another language. The facts are right in the fee case; in the noise case the answer leaves out the hours.
- **`garden-en`**, both runs. Unlike the two above, it newly reaches the document (the lower `ASK_MIN_SCORE`); before, the model refused. But the answer is in Russian and misses the expected facts.
- **`garden-late-fee`**, both runs, and a loss: it passed both runs on 2026-12-17. The answer ("0,1 % в день") has no source marker, so it is labelled `unsupported`. The verification does its job here; the model skipped the citation.

Weak spots that remain: the language of an answer to a question asked in the other language than the document, and claims that are not numbers. The number check does not see a wrong word or a wrong date written in words. A number the model derives (a sum, a conversion) is not in the sources and is flagged as not found there, although it may be right. A number taken from elsewhere in the same cited source still passes: the green-tea temperature from the same table, given for oolong, is in the source, and the check only asks whether the number appears there.

The public demo answers with `qwen2.5:3b` on the CPU. Measured on 2026-12-18 with Ollama limited to 4 CPUs (a Ryzen 9 5900XT): 25/32 passed, median answer 7.5 s.

| check | result |
|---|---|
| found | 23/24 |
| cited | 23/24 |
| supported | 20/24 |
| facts | 21/24 |
| language | 20/24 |
| not_found | 8/8 |

The model shows its limits: `garden-en` was labelled `not_found` (it took 4.8 s against about 0.2 s for answers never sent to the model, so the model was asked and most likely replied `NOT_FOUND`), three kettle answers had a paragraph without a marker (`partially_supported`), and `kettle-ru` mixed English into a Russian answer. The 2026-12-08 run on 26 questions gave 20/26 with the same model and hardware.

`qwen2.5:1.5b` passed 10/26 because it rarely cites a source, which is why the demo does not use it.

## Development

The backend lives in `backend/` and is managed with [uv](https://docs.astral.sh/uv/):

```bash
cd backend
uv sync
cp .env.example .env            # optional: override DATABASE_URL / RABBITMQ_URL

uv run pytest                  # unit tests
uv run ruff check .            # lint
uv run ruff format --check .   # formatting
uv run mypy fontes tests       # type check (strict)
```

The frontend lives in `frontend/` (React, TypeScript, Vite) and uses npm:

```bash
cd frontend
npm ci
npm run dev      # http://localhost:25173, proxies /api to the API on localhost:8000
npm test         # unit tests (Vitest)
npm run lint     # lint (oxlint)
npm run build    # type check and production build
```

The README screenshots come from `npm run screenshots`. It drives the running Compose stack (or the URL given as its argument) with Playwright, uploads the samples from `docs/samples/` if they are missing, and writes `docs/screenshots/*.png`. It refuses to run if the stack holds any other document or any question, so your own files never end up in the screenshots. Install the browser once with `npx playwright install chromium`.

Base images are pinned as `name:tag@sha256:...` (the multi-arch index digest) in both Dockerfiles, the Compose files and the CI services. To bump one, run `docker buildx imagetools inspect name:tag` and copy the top-level `Digest:` into every place that image appears (`backend/tests/test_compose.py` checks that all are pinned).

If you bring your own Postgres instead of the Compose one, it needs pgvector 0.8 or later: the search sets `hnsw.iterative_scan`. The Compose image `pgvector/pgvector:pg17` has it.

The integration tests need real Postgres and RabbitMQ. Start them first, then run the tests:

```bash
docker compose up -d postgres rabbitmq
cd backend && uv run pytest -m integration
```

They run against their own `fontes_test` database, created on first run on the same Postgres server, and never touch your `fontes` database.

CI runs all of the above, backend and frontend, on every push and pull request to `main`. A second job then builds the images, starts the whole stack with Compose and runs `scripts/smoke.sh`, which checks that the UI is served and its `/api` proxy works, uploads a file, waits for it to become `ready` with real Ollama embeddings (the stack pulls `bge-m3`, and the job pulls the chat model in a step of its own), checks that its chunks are stored, then asks one question about the file through `POST /ask` and checks that it ends with a verdict other than `not_found` and lands in the history. CI uses the small `qwen2.5:0.5b` chat model: it checks the wiring, not the quality of answers. You can run the same check against your local stack:

```bash
scripts/smoke.sh   # or: scripts/smoke.sh http://host:8000 http://host:28080
```
