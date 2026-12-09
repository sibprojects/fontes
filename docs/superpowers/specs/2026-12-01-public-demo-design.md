# Fontes public demo: design

The answering model changed on 2026-12-08: see [the demo on a local model](2026-12-08-demo-on-ollama-design.md).

Date: 2026-12-01. Milestone M11.

## Intent

A link in the author's resume opens a working Fontes. A recruiter or an engineer spends two or three minutes there: asks a question about the sample documents, gets an answer with verified citations, asks a follow-up, maybe in Russian. Nothing to install, no sign-up. The demo shows that the project works and how it behaves; the code and README on GitHub show how it is built.

Success:
- the page opens in about a second, and the first suggested question gets a streamed answer within a few seconds;
- it stays up for months with no attention, for about 5-8 € a month of server plus cents of API use;
- nothing a stranger can do costs real money beyond a fixed daily ceiling, stores their files, or shows their text to other visitors.

## Goals

1. **Demo mode** (`DEMO_MODE=true`): one switch that turns a normal Fontes into the public demo. Off by default; the local app is unchanged.
2. **Read-only documents.** The two fictional samples in `docs/samples/` are loaded when the demo is deployed. Uploads, URL adds and deletes are refused. The Documents tab still lists the samples and shows their chunks.
3. **Answers from Claude Haiku 5.5** (`claude-haiku-5-5`) through the existing Claude provider. Embeddings stay on Ollama (bge-m3, on CPU).
4. **Limits on asking:** a per-visitor rate limit and a global daily cap, each answered with a readable `429`.
5. **Private history:** a visitor sees only their own questions, never anyone else's.
6. **A first-minute path:** a short banner saying what this is, and suggested questions (English and Russian, including one follow-up) that a click asks.
7. **Deployment** on one small VPS with Docker Compose and automatic TLS, written down as a runbook a reader of the repo could follow.

## Non-goals

- Accounts, sign-in, per-visitor documents.
- Visitors uploading their own files (even temporary ones).
- High availability, autoscaling, zero-downtime deploys, automatic deploys from CI.
- Monitoring and alerting beyond container logs and the provider's spend limit.
- Making Ollama chat fast on CPU; the demo does not use Ollama chat.

## Anti-goals (a failure even if it works)

- An open file host or URL fetcher on the public internet.
- A bill that grows with traffic or with abuse.
- One visitor reading another visitor's questions.
- The API key in the repository, in an image, or pasted into a chat.
- A first visit that waits on a cold model or shows an empty page with no hint of what to ask.
- The demo diverging from the code on GitHub: it runs the same images, with settings.

## Constraints

- Cheap servers have no GPU. bge-m3 embeds a question on CPU in well under a second; a 7B chat model on CPU takes tens of seconds, which is why chat goes to Claude.
- The Claude provider (M7) was never run against the live API. It sends `betas=["server-side-fallback-2026-07-01"]` and `fallbacks="default"` on every request; Claude Haiku 5.5 has no server-side fallback, so the provider must not send them for it. Haiku 5.5 takes `output_config.effort` (default `medium`) and adaptive thinking, and rejects sampling parameters (already not sent).
- Cost: a question is about 3-5 K input tokens (system prompt, up to 6 excerpts, earlier turns) and a few hundred output tokens, about $0.001 on Haiku 5.5. A 300-question daily cap bounds the API at roughly $0.30 a day.
- The existing stack has six long-running services (postgres, rabbitmq, ollama, api, worker, frontend). bge-m3 needs about 1.5 GB of RAM; the whole stack fits in 4 GB, more comfortably in 8 GB.
- The author deploys; Claude Code has no access to the server. Every server step is a command in the runbook.

## Approaches considered

- **A. Claude Haiku 5.5 on a small CPU server** (chosen). Fast, good answers, about 5-8 € a month plus cents. Needs an API key on the server and a spend limit.
- **B. A small Ollama model on CPU.** No API cost, but 10-30 s answers and weaker citations: the visitor sees a slow, worse product.
- **C. A GPU server.** Same as local, from about $100 a month, or cold starts on a serverless GPU. Too expensive for a resume link.

The author chose A.

## Design

### Demo mode in the backend

- `Settings.demo_mode: bool = False`. In demo mode the settings check that `LLM_PROVIDER=claude` (an Ollama-chat demo on CPU is the slow product the anti-goals rule out).
- `POST /documents`, `POST /documents/url` and `DELETE /documents/{id}` answer `403` with `{"detail": "This is a read-only demo: documents cannot be added or removed"}`. Done in the API layer (a dependency or a small middleware), not by removing routes, so the frontend gets a readable error if it ever calls them.
- `GET /config` (new, both modes) returns `{"demo": bool, "provider": str, "model": str}` so the frontend knows what to show. Nothing secret in it.
- **Seeding:** a one-shot `seed` command (`python -m fontes.seed`), run by a one-shot compose service in the demo overlay, uploads each file of `docs/samples/` through the normal `DocumentService` unless a document of that name is already there. It runs inside the backend image, so the samples are copied into it (or mounted read-only in the overlay; the builder picks). Seeding goes through the service, not the HTTP API, so it is not blocked by the 403.

### Claude Haiku 5.5

- The Claude provider sends the fallback beta and `fallbacks` only for models that have server-side fallback; for `claude-haiku-*` it sends neither. A `refusal` stop reason (no fallback) becomes the existing error event, worded for the visitor ("The model declined to answer this question").
- Demo settings: `CLAUDE_MODEL=claude-haiku-5-5`, `CLAUDE_EFFORT=low`, `CLAUDE_MAX_TOKENS=4000`.
- **First live check of the Claude provider**: the author runs the eval (`python -m fontes.eval`) once against Haiku with their key on their own machine or on the server, and the result goes into README next to the qwen baseline. About 26 questions, a few cents.

### Limits

- **Per visitor:** at most 10 questions a minute and 60 a day per client IP. In memory in the api process (one process); lost on restart, which is acceptable.
- **Global:** at most `DEMO_DAILY_QUESTIONS` (default 300) questions per UTC day across all visitors. A slot is reserved before the model is called, in a small persisted counter (one row per UTC day, incremented atomically with `UPDATE ... WHERE count < cap`), so a restart does not reset it and concurrent asks cannot overshoot. A question that then fails, is refused or is dropped by the client mid-stream keeps its slot: it may already have been billed. (Counting stored questions would not do: an answer is stored only when its stream finishes.)
- Both checked before any embedding or model call; the answer is `429` with a `detail` the Ask page shows as it shows other errors ("The demo has reached today's question limit; it resets at 00:00 UTC").
- The client IP comes from `X-Forwarded-For` as set by the demo's own reverse proxy; the api trusts that header only in demo mode, where port 8000 is not published.
- In demo mode `QUESTION_MAX_CHARS` is 500.

### Private history

- In demo mode `GET /questions` (the shared list) answers `403`; `GET /questions/{id}` stays: ids are random UUIDs, known only to whoever asked.
- The frontend, in demo mode, keeps the ids of the visitor's own answers in `localStorage` (the 30 most recent) and builds the history sidebar from them with `GET /questions/{id}`. An id that is gone (pruned) is dropped from the list. Follow-ups work as now: they need only the parent's id.
- **Retention:** in demo mode, questions older than 7 days are deleted (on api start and once a day). The banner says questions are kept for a week.

### Frontend

- On load the app fetches `GET /config`.
- In demo mode:
  - it opens on the Ask tab;
  - a banner above the tabs: "Demo of Fontes, a question-answering app over your own documents. Here it holds two fictional documents; uploads are off. Questions are answered by Claude Haiku and kept for a week, so don't type anything personal." with a link to the GitHub repository;
  - the Documents tab hides the upload form, the URL form and the delete buttons, and keeps the list and chunk view;
  - an empty Ask page shows 4-6 suggested questions as buttons (taken from the eval set: an English one, a Russian one, one asked in the other language than its document, one off-topic one that shows "nothing found"); a click fills the box and asks.
- Outside demo mode nothing changes.

### Deployment

- `docker-compose.demo.yml`, an overlay on `docker-compose.yml`:
  - adds a **Caddy** service in front of the frontend, on ports 80 and 443, with automatic Let's Encrypt certificates for `DEMO_DOMAIN`;
  - removes the published ports of postgres, rabbitmq (and its management UI), ollama, api and frontend;
  - sets the demo settings above; does not start `ollama-pull-chat`;
  - adds the one-shot `seed` service after `migrate`, the worker and `ollama-pull`;
  - gives each service a memory limit and `restart: unless-stopped`.
- Secrets (`ANTHROPIC_API_KEY`, database and RabbitMQ passwords) come from a `.env` file on the server that is not in git; `.env.demo.example` lists the names.
- `docs/deploy.md`, the runbook: pick a VPS (4-8 GB RAM, x86, Docker installed), point a DNS name at it, clone the repo, write `.env`, `docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d`, set a monthly spend limit on the Anthropic workspace that holds the key, update with `git pull` and the same command, and check the logs.
- README gets a "Demo" section with the link once it is live, and the spec's non-goal "Production deployment or hosting" is amended: the demo is a single read-only deployment, not production hosting.

### Testing

- Backend unit and API tests for: the 403s in demo mode, `GET /config`, the limits (rate, daily cap, 429 body), the shared list refused, retention, seeding being idempotent, and the Claude provider leaving out the fallback for Haiku.
- Frontend tests for: the banner, the hidden controls, the suggested questions, and the history built from stored ids.
- A local run of the demo overlay (with a stand-in domain, or Caddy's internal certificates) before the author deploys.

## Calls made in writing this (the author can overturn any)

- Limits: 10 a minute and 60 a day per IP, 300 a day in total, questions up to 500 characters.
- The daily cap is reserved before the model call; failed questions use up their slot.
- History is kept in the visitor's browser (`localStorage`), not tied to a server-side visitor id; questions are deleted after 7 days.
- Effort `low` for Haiku; Caddy for TLS; the runbook does not name a hosting provider.

## Left to the builder

- Where exactly the demo checks live (dependency vs middleware) and the names of settings, as long as the behaviour above holds.
- Whether the samples are copied into the image or mounted.
- Exact memory limits, after measuring the stack.
- Wording of messages, within the meaning above.
