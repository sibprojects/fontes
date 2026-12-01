# M11: Public Demo Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only public Fontes for a resume link: the two samples, answers from Claude Haiku 5.5, hard limits on asking, private history, and a one-VPS deployment with automatic TLS.

**Architecture:** One switch, `DEMO_MODE`, changes behaviour in three places:
- **the API** refuses document writes and the shared question list, limits asking per visitor (in memory) and per UTC day (a counter row in Postgres), and prunes old questions;
- **the frontend** learns the mode from `GET /config`, then shows a banner and suggested questions, hides the document controls, and builds the history from question ids kept in `localStorage`;
- **a compose overlay** (`docker-compose.demo.yml`) puts Caddy in front, closes every other port, seeds the samples and sets the Claude settings.

Off by default: the local app behaves as before.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy/Alembic, Postgres, React + Vitest, Docker Compose, Caddy 2.

**Spec:** `docs/superpowers/specs/2026-12-01-public-demo-design.md` (approved 2026-12-01).

## Global Constraints

- Python checks run from `backend/`: `pytest -q -m "integration or not integration"`, `ruff check .`, `ruff format --check .`, `mypy --strict fontes tests alembic`, always under `set -o pipefail`.
- Frontend checks: `npm test`, `npm run lint`, `npm run build`.
- Integration tests wipe the local stack's tables. Before any live check, delete only their leftovers.
- The layering test (`tests/test_layering.py`) must stay green: application code imports ports only, never adapters.
- Commits carry no AI attribution trailer.
- Demo values, from the spec:
  - Haiku: `CLAUDE_MODEL=claude-haiku-5-5`, `CLAUDE_EFFORT=low`, `CLAUDE_MAX_TOKENS=4000`;
  - limits: `QUESTION_MAX_CHARS=500`, 10 questions a minute and 60 a day per IP, 300 a day in total;
  - retention: 7 days;
  - `localStorage` history: 30 ids.
- With `DEMO_MODE` off, every existing test passes unchanged and no endpoint changes behaviour.
- No secret goes in the repository. The key reaches the server only through its `.env`.

## Review Focus

1. **A visitor sends their own `X-Forwarded-For`.**
   - Expected: it changes nothing, because Caddy replaces it and the api reads the first entry.
   - Pinned by: Task 8, a Caddyfile without `trusted_proxies`; Task 3, a `client_ip` test.
2. **Many asks at once when the day is one question short of the cap.**
   - Expected: exactly one gets through.
   - Pinned by: Task 3, an integration test with 20 concurrent `reserve` calls at cap 5, of which exactly 5 succeed.
3. **`localStorage` that throws or is empty** (private window, blocked site data).
   - Expected: the app works and the history is just empty.
   - Pinned by: Task 6, an `ownHistory` test with a throwing storage.
4. **A pruned question the browser still remembers**, opened from history or followed up.
   - Expected: the sidebar drops it silently. A follow-up to it gives the existing 422 "The earlier question was not found", shown as an error.
   - Pinned by: Task 6, a 404 dropped from `loadOwnHistory`.
5. **The UTC day rolls over, or the api restarts mid-day.**
   - Expected: the global count continues for the same day and starts at 0 on the next one.
   - Pinned by: Task 3, a quota contract test across two days.

---

### Task 1: Claude Haiku without server-side fallback

**Files:**
- Modify: `backend/fontes/adapters/llm/claude.py`, `backend/tests/adapters/test_claude_llm.py`

**Interfaces:**
- Produces: `ClaudeLLM` sends `betas=[FALLBACK_BETA]` and `fallbacks="default"` only when `has_server_fallback(model)`. `def has_server_fallback(model: str) -> bool` is module level and is False for any model starting with `claude-haiku-`.

- [ ] **Step 1: Write the failing test**

```python
async def test_haiku_sends_no_fallback() -> None:
    # Same capture as test_streams_text_and_sends_the_request, with model="claude-haiku-5-5".
    ...
    body = json.loads(request.content)
    assert "fallbacks" not in body
    assert "server-side-fallback-2026-07-01" not in request.headers.get("anthropic-beta", "")
    assert body["output_config"] == {"effort": "low"}
```

`_llm(...)` gains a `model` parameter (default `"claude-opus-5-5"`) if it has none.

- [ ] **Step 2:** Run `pytest tests/adapters/test_claude_llm.py -q`. Expected: FAIL, because `fallbacks` is in the body.
- [ ] **Step 3:** Build the `stream(...)` keyword arguments once in `__init__` and leave out `betas` and `fallbacks` when `not has_server_fallback(model)`. The module docstring says Haiku has no server-side fallback, so a refusal becomes the existing "Claude declined to answer this question" error.
- [ ] **Step 4:** Run the full Python checks. Expected: all pass.
- [ ] **Step 5:** Commit `Claude Haiku: no server-side fallback, which it does not have`.

### Task 2: Demo mode, `GET /config`, read-only documents, no shared history

**Files:**
- Create: `backend/fontes/api/demo.py`, `backend/fontes/api/config.py`, `backend/tests/api/test_demo.py`
- Modify: `backend/fontes/config.py`, `backend/fontes/api/app.py`, `backend/fontes/api/documents.py`, `backend/fontes/api/ask.py`, `backend/fontes/api/schemas.py`, `backend/fontes/application/asking.py`, `backend/fontes/container.py`, `backend/tests/test_config.py`, `frontend/src/api/types.ts` (only `ConfigOut`)

**Interfaces:**
- Produces:
  - `Settings.demo_mode: bool = False`. The validator raises `ValueError("DEMO_MODE needs LLM_PROVIDER=claude")` when demo mode is on and the provider is not Claude.
  - `create_app(..., demo: bool = False)`, stored as `app.state.demo`.
  - `fontes/api/demo.py`:
    - `READ_ONLY = "This is a read-only demo: documents cannot be added or removed"`;
    - `PRIVATE_HISTORY = "In the demo, each visitor sees only their own questions"`;
    - `def refuse_document_writes(request: Request) -> None`, a FastAPI dependency that raises 403 `READ_ONLY` when `app.state.demo` is set;
    - `def refuse_shared_history(request: Request) -> None`, the same with 403 `PRIVATE_HISTORY`.
  - `AskService.provider -> str` and `AskService.model -> str` (properties, delegating to the LLM).
  - `ConfigOut(BaseModel)` with `demo: bool`, `provider: str` and `model: str`, returned by `GET /config`.
  - TypeScript: `export type ConfigOut = { demo: boolean; provider: string; model: string }`.

- [ ] **Step 1: Write the failing tests** in `tests/api/test_demo.py`, building the app the way `tests/api/test_ask.py`'s `Env` does, with `demo=True`:
  - `test_document_writes_are_refused`: `POST /documents` (a file), `POST /documents/url` and `DELETE /documents/{uuid}` each answer 403 with `{"detail": READ_ONLY}`, and the document repository is unchanged.
  - `test_reads_still_work`: `GET /documents`, `GET /documents/{id}/chunks` and `GET /questions/{id}` answer 200.
  - `test_shared_history_is_refused`: `GET /questions` answers 403 `PRIVATE_HISTORY`.
  - `test_config_reports_the_mode`: `GET /config` returns `{"demo": True, "provider": "fake", "model": <FakeLLM.model>}`, and `False` without demo.
  - `test_outside_demo_nothing_is_refused`: `demo=False`, and `POST /documents/url` is not 403.
  - In `tests/test_config.py`: `test_demo_needs_claude` (`DEMO_MODE=true` with the Ollama provider raises) and `test_demo_with_claude`.
- [ ] **Step 2:** Run them. Expected: FAIL (404 on `/config`; writes are not 403).
- [ ] **Step 3:** Implement as the Interfaces say. Add the dependencies with `dependencies=[Depends(...)]` on the three document routes and on `GET /questions`. Pass `demo=settings.demo_mode` in `build_app`. The 403 is checked before the body is parsed: a dependency runs before `UploadFile` is read, but the existing `BodySizeLimit` still caps the body first.
- [ ] **Step 4:** Run the full Python checks.
- [ ] **Step 5:** Commit `Demo mode: read-only documents, no shared history, GET /config`.

### Task 3: Limits on asking

**Files:**
- Create: `backend/fontes/application/ports/quota.py`, `backend/fontes/adapters/persistence/quota.py`, `backend/alembic/versions/0005_demo_usage.py`, `backend/tests/quota_contract.py`, `backend/tests/integration/test_quota.py`, `backend/tests/api/test_limits.py`
- Modify: `backend/fontes/api/demo.py`, `backend/fontes/api/ask.py`, `backend/fontes/api/app.py`, `backend/fontes/adapters/persistence/models.py`, `backend/fontes/config.py`, `backend/fontes/container.py`, `backend/tests/fakes.py`, `docker-compose.yml` (forward `DEMO_MODE` and `DEMO_*` to the api), `backend/tests/test_compose.py` (`TUNABLE` gains the new names)

**Interfaces:**
- Consumes: `app.state.demo` (Task 2).
- Produces:
  - `class DailyQuota(Protocol)` in `ports/quota.py`:
    - `async def reserve(self, day: date) -> bool` takes one slot for `day`, or returns False at the cap; it is atomic;
    - `async def forget_before(self, day: date) -> None`.
  - `SqlDailyQuota(sessions, cap: int)`, backed by table `demo_usage (day DATE PRIMARY KEY, questions INTEGER NOT NULL)`, model `DemoUsageRow`. One statement: `INSERT ... VALUES (:day, 1) ON CONFLICT (day) DO UPDATE SET questions = demo_usage.questions + 1 WHERE demo_usage.questions < :cap RETURNING questions`; no row returned means full.
  - `InMemoryDailyQuota(cap)` in `tests/fakes.py`.
  - In `fontes/api/demo.py`:
    - `class VisitorLimiter(per_minute: int, per_day: int, clock: Callable[[], float] = time.monotonic)` with `def check(self, ip: str) -> str | None`. It returns the refusal detail, or records the question and returns None. The windows are rolling (60 s and 86 400 s), and an IP with no questions left in the window is dropped from memory.
    - `def client_ip(request: Request) -> str`: the first entry of `X-Forwarded-For`, stripped; otherwise `request.client.host`; otherwise `"unknown"`.
    - The messages:
      - `PER_MINUTE = "Too many questions in a minute; please wait a little"`;
      - `PER_DAY = "You have asked this demo's daily maximum of {n} questions; please come back tomorrow"`;
      - `DAILY_CAP = "The demo has reached today's question limit; it resets at 00:00 UTC"`.
  - `create_app(..., limiter: VisitorLimiter | None = None, quota: DailyQuota | None = None, today: Callable[[], date] = <UTC today>)`.
  - Settings:
    - `demo_ip_per_minute: int = 10`;
    - `demo_ip_per_day: int = 60`;
    - `demo_daily_questions: int = 300`.

  In `POST /ask`, demo mode only, in this order:
  1. the existing empty and length checks;
  2. `limiter.check(client_ip(request))`, refused with 429;
  3. the follow-up lookup;
  4. `quota.reserve(today())`, refused with 429 `DAILY_CAP`;
  5. the stream.

- [ ] **Step 1: Write the failing tests**
  - `tests/quota_contract.py`, run against both the fake and the SQL adapter:
    - `test_reserves_up_to_the_cap` (cap 2: True, True, False);
    - `test_a_new_day_starts_at_zero`;
    - `test_forget_before_keeps_that_day`.
  - `tests/integration/test_quota.py`:
    - the contract;
    - `test_concurrent_reserves_never_pass_the_cap`: 20 `asyncio.gather` reserves at cap 5, exactly 5 True.
  - `tests/api/test_limits.py`, an app with `demo=True`, a `VisitorLimiter` on a fake clock and an `InMemoryDailyQuota`:
    - `test_eleventh_question_in_a_minute_is_429` gives `PER_MINUTE`, and the LLM is called 10 times;
    - `test_a_minute_later_asking_works_again`;
    - `test_sixty_first_in_a_day_is_429` gives `PER_DAY` with 60;
    - `test_visitors_are_limited_separately`, by `X-Forwarded-For` `"1.1.1.1"` vs `"2.2.2.2"`;
    - `test_client_ip_is_the_first_forwarded_entry`: `"1.1.1.1, 172.18.0.5"` counts against `1.1.1.1`;
    - `test_daily_cap_is_429_before_the_model_is_called`: cap 1, the second ask is 429 `DAILY_CAP`, the LLM is called once;
    - `test_an_empty_question_uses_no_slot`: 422, the quota unchanged;
    - `test_outside_demo_there_are_no_limits`: 15 quick asks all stream.
  - `tests/integration/test_migrations.py`: the upgrade and downgrade round trip still passes with `0005`.
- [ ] **Step 2:** Run them. Expected: FAIL (an import error, then wrong statuses).
- [ ] **Step 3:** Implement as the Interfaces say. In `build_app`, only when `settings.demo_mode`: `VisitorLimiter(settings.demo_ip_per_minute, settings.demo_ip_per_day)` and `SqlDailyQuota(sessions, settings.demo_daily_questions)`. Migration `0005_demo_usage` revises `0004_follow_ups`.
- [ ] **Step 4:** Run the full Python checks, with the integration tests.
- [ ] **Step 5:** Commit `Demo limits: per visitor in memory, a daily cap reserved before the model is called`.

### Task 4: Retention

**Files:**
- Create: `backend/fontes/application/retention.py`, `backend/tests/application/test_retention.py`
- Modify:
  - `backend/fontes/application/ports/questions.py` and `backend/fontes/adapters/persistence/questions.py` (`delete_before`);
  - `backend/tests/fakes.py`, `backend/tests/question_repository_contract.py`;
  - `backend/fontes/config.py` (`demo_retention_days: int = 7`);
  - `backend/fontes/container.py` (the lifespan task);
  - `docker-compose.yml` (forward `DEMO_RETENTION_DAYS`).

**Interfaces:**
- Consumes: `DailyQuota.forget_before` (Task 3).
- Produces:
  - `QuestionRepository.delete_before(cutoff: datetime) -> int`, which deletes answers created before `cutoff` and returns the count. Follow-ups of deleted answers stay, unlinked, through the existing FK `SET NULL`.
  - `async def prune(questions: QuestionRepository, quota: DailyQuota, now: datetime, days: int) -> int` in `application/retention.py`. It deletes questions older than `now - days` and quota rows before `(now - days).date()`, and returns the number of questions deleted.
  - In `build_app`'s lifespan, demo mode only: run `prune` at start, then every 24 h in an `asyncio` task. The task is cancelled at shutdown, and a failure is logged without stopping the loop.

- [ ] **Step 1: Write the failing tests**
  - contract: `test_delete_before_removes_only_older` (answers at T0-8d, T0-6d and T0; cutoff T0-7d deletes 1) and `test_delete_before_unlinks_follow_ups` (in the SQL module; a follow-up of a deleted parent stays, with `follow_up_of is None`).
  - `test_retention.py`: `test_prune_deletes_old_questions_and_quota_rows`.
  - `tests/test_wiring.py`: `test_demo_app_prunes_on_start`, an app built with `demo_mode` against fakes whose `prune` is observed at startup (the builder picks the seam: an injectable `prune` callable or a fake repository).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement as the Interfaces say.
- [ ] **Step 4:** Run the full Python checks.
- [ ] **Step 5:** Commit `Demo retention: questions are deleted after 7 days`.

### Task 5: Seeding the samples

**Files:**
- Create: `backend/fontes/seed.py`, `backend/tests/test_seed.py`
- Modify: `backend/fontes/container.py`

**Interfaces:**
- Produces:
  - `async def seed(documents: DocumentService, directory: Path) -> list[AddResult]` uploads each regular file in `directory`, sorted by name, through `DocumentService.upload`. Subdirectories are skipped. It is idempotent because `upload` already returns the existing document for the same content (`created=False`).
  - `def build_documents(settings: Settings) -> tuple[DocumentService, Callable[[], Awaitable[None]]]` in `container.py` returns the service and its `close`. `build_app` and `build_documents` share one private helper, so the service is wired once.
  - `python -m fontes.seed <directory>` logs one line per file (`seeded <name>` or `already there: <name>`). It exits non-zero on any error, such as an unsupported file or a missing directory.

- [ ] **Step 1: Write the failing tests** in `tests/test_seed.py`, using the fake repository, storage and publisher:
  - `test_seed_uploads_each_file_once`: two files, then both again; the second run is all `created=False`, and the publisher saw 2 messages;
  - `test_seed_skips_directories`;
  - `test_seed_fails_on_an_unsupported_file` (`.exe` raises `UnsupportedSourceError`);
  - `test_seed_uploads_the_real_samples`: `docs/samples/`, 2 documents, titles `lumen-kettle.md` and `sad-pravila.md`.
- [ ] **Step 2:** Run them. Expected: FAIL (import error).
- [ ] **Step 3:** Implement as the Interfaces say.
- [ ] **Step 4:** Run the full Python checks.
- [ ] **Step 5:** Commit `Seed command: upload a directory of documents once`.

### Task 6: Frontend demo mode

**Files:**
- Create: `frontend/src/ask/ownHistory.ts`, `frontend/src/ask/ownHistory.test.ts`, `frontend/src/DemoBanner.tsx`
- Modify:
  - `frontend/src/api/client.ts` (`getConfig`);
  - `frontend/src/App.tsx`, `frontend/src/App.test.tsx`;
  - `frontend/src/ask/HistorySidebar.tsx`, `frontend/src/ask/HistorySidebar.test.tsx`;
  - `frontend/src/documents/DocumentsPage.tsx`, `frontend/src/documents/DocumentsPage.test.tsx`;
  - `frontend/src/styles.css`.

**Interfaces:**
- Consumes: `GET /config` and `ConfigOut` (Task 2).
- Produces:
  - `getConfig(): Promise<ConfigOut>`.
  - `ownHistory.ts`:
    - `OWN_HISTORY_KEY = 'fontes.questions'` and `OWN_HISTORY_MAX = 30`;
    - `rememberQuestion(id: string): void` puts the id first, removes its duplicate and keeps 30;
    - `ownQuestionIds(): string[]` returns them newest first; storage that throws, is empty or holds a bad value gives `[]`;
    - `forgetQuestion(id: string): void`;
    - `loadOwnHistory(): Promise<QuestionSummaryOut[]>` calls `getQuestion` for each id. A 404 `ApiError` forgets the id and skips it; any other error rejects, and the sidebar's existing retry handles it.
  - `HistorySidebar` gains the prop `load?: () => Promise<QuestionSummaryOut[]>` (default `listQuestions`).
  - `DocumentsPage` gains the prop `readOnly?: boolean`. It hides the upload form, the URL form and every Delete button, and keeps the list and chunk view. The empty text becomes "No documents yet."
  - `App` fetches the config on mount and renders `main` only once it has arrived; a failure means not demo. In demo mode:
    - it opens on the Ask tab;
    - it renders `<DemoBanner />` above the header nav;
    - it passes `readOnly`;
    - it passes `load={loadOwnHistory}`;
    - it calls `rememberQuestion(id)` in `onAnswered`.
  - Banner copy, exact: "Demo of Fontes, a question-answering app over your own documents. Here it holds two fictional documents; uploads are off. Questions are answered by Claude Haiku and kept for a week, so don't type anything personal." It is followed by a link "Source on GitHub" to `https://github.com/sibprojects/fontes`, with `role="note"`.

- [ ] **Step 1: Write the failing tests**
  - `ownHistory.test.ts`:
    - remember, order and the cap of 30;
    - a duplicate moves to the front;
    - a throwing `localStorage` (stub `getItem`/`setItem` to throw) gives `[]` and remembering does not throw;
    - `loadOwnHistory` drops and forgets a 404 id and keeps the others in order.
  - `App.test.tsx`:
    - `demo mode opens on Ask with the banner and no upload form`;
    - `outside demo nothing changes` (Documents tab, no banner);
    - `a failed config loads the normal app`;
    - `an answered question is remembered`.
  - `DocumentsPage.test.tsx`: `readOnly hides upload, URL and delete`.
  - `HistorySidebar.test.tsx`: `uses the given loader`.
- [ ] **Step 2:** Run `npm test`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement as the Interfaces say. The banner is a quiet strip, not a modal.
- [ ] **Step 4:** Run `npm test`, `npm run lint` and `npm run build`. Expected: all pass.
- [ ] **Step 5:** Commit `Frontend demo mode: banner, read-only documents, history from this browser`.

### Task 7: Suggested questions

**Files:**
- Create: `frontend/src/ask/suggestions.ts`
- Modify: `frontend/src/ask/AskPage.tsx`, `frontend/src/ask/AskPage.test.tsx`, `frontend/src/ask/AnswerView.tsx`, `frontend/src/ask/AnswerView.test.tsx`, `frontend/src/App.tsx`, `frontend/src/styles.css`

**Interfaces:**
- Consumes: the demo flag in `App` (Task 6).
- Produces:
  - `export type Suggestion = { question: string; followUp?: string }`.
  - `export const SUGGESTIONS: Suggestion[]`, in this order:
    1. `{ question: 'What temperature should I use for oolong tea?', followUp: 'And for green tea?' }`
    2. `{ question: 'Сколько составляет членский взнос?', followUp: 'А до какого числа его платить?' }`
    3. `{ question: 'Какая температура нужна для улуна?' }` (Russian question, English document)
    4. `{ question: 'How do I descale the kettle?' }`
    5. `{ question: 'What is the capital of France?' }` (shows "nothing found")
  - `AskPage` gains the prop `suggestions?: Suggestion[]`. While no answer is shown and nothing is streaming, it renders a "Try one of these:" list of buttons. A click puts the question in the box and asks it at once, as a standalone question.
  - When the answer shown came from a suggestion with `followUp`, `AnswerView` gets `suggestedFollowUp?: string` and `onSuggestedFollowUp?: () => void`, and renders a button `Ask the follow-up: “<followUp>”`. A click asks `followUp` with `follow_up_of` set to that answer's id, through the same path as the Follow up button plus submit.
  - `App` passes `SUGGESTIONS` only in demo mode.

- [ ] **Step 1: Write the failing tests**
  - `AskPage.test.tsx`:
    - `suggestions are shown on an empty page and hidden once an answer is shown`;
    - `clicking a suggestion asks it` (`ask` called with the question and no follow-up id);
    - `the suggested follow-up asks with the answer as parent` (`ask` called with `'And for green tea?'` and the verdict's `question_id`);
    - `no suggestions prop shows nothing`.
  - `AnswerView.test.tsx`: `renders the suggested follow-up button only when given`.
- [ ] **Step 2:** Run `npm test`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement as the Interfaces say.
- [ ] **Step 4:** Run `npm test`, `npm run lint` and `npm run build`.
- [ ] **Step 5:** Commit `Demo: suggested questions, with a suggested follow-up`.

### Task 8: Deployment overlay, runbook, docs

**Files:**
- Create: `docker-compose.demo.yml`, `deploy/Caddyfile`, `.env.demo.example`, `docs/deploy.md`, `backend/tests/test_demo_compose.py`
- Modify: `README.md` (a "Public demo" section), `docs/superpowers/specs/2026-11-03-fontes-design.md` (the non-goal "Production deployment or hosting"), `backend/tests/test_readme.py`

**Interfaces:**
- Consumes:
  - `DEMO_MODE` and the settings of Tasks 2-4;
  - `python -m fontes.seed /samples` (Task 5).
- Produces:
  - `docker-compose.demo.yml`, used as `docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d`:
    - **`caddy`** (`caddy:2.10`): ports `${DEMO_HTTP_PORT:-80}:80` and `${DEMO_HTTPS_PORT:-443}:443`; mounts `./deploy/Caddyfile` read-only; volumes `caddy_data` and `caddy_config`; `DEMO_DOMAIN` from env; waits for `frontend` to be healthy; `restart: unless-stopped`.
    - **Ports:** `ports: !reset []` on postgres, rabbitmq, ollama, api and frontend.
    - **Passwords:** `POSTGRES_PASSWORD` and `RABBITMQ_PASSWORD` from `.env` with `:?` (required). `DATABASE_URL` and `RABBITMQ_URL` are overridden to use them in migrate, api, worker and seed.
    - **api environment:**
      - `DEMO_MODE: "true"`;
      - `LLM_PROVIDER: claude`;
      - `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:?set it in .env}`;
      - `CLAUDE_MODEL: claude-haiku-5-5`, `CLAUDE_EFFORT: low`, `CLAUDE_MAX_TOKENS: "4000"`;
      - `QUESTION_MAX_CHARS: "500"`;
      - `DEMO_DAILY_QUESTIONS: ${DEMO_DAILY_QUESTIONS:-300}`.
    - **`ollama-pull-chat`** gets `profiles: ["never"]`, so it does not start.
    - **`seed`** (`fontes-backend`): runs `["python", "-m", "fontes.seed", "/samples"]`; mounts `./docs/samples:/samples:ro` and `uploads:/data/uploads`; uses the same database and RabbitMQ URLs and `STORAGE_DIR`; depends on migrate completing and on rabbitmq being healthy; `restart: "no"`.
    - **Memory:** a `mem_limit` on every service, measured in the local run (Step 5).
  - `deploy/Caddyfile`:

    ```
    {$DEMO_DOMAIN} {
        encode gzip
        reverse_proxy frontend:80 {
            flush_interval -1
        }
    }
    ```

    It has no `trusted_proxies`, so Caddy replaces any `X-Forwarded-For` a visitor sends.
  - `.env.demo.example` lists the names with placeholder values and a comment for each: `DEMO_DOMAIN`, `ANTHROPIC_API_KEY`, `POSTGRES_PASSWORD`, `RABBITMQ_PASSWORD` and `DEMO_DAILY_QUESTIONS`.
  - `docs/deploy.md`:
    1. A VPS: x86, 4-8 GB RAM, Docker with Compose ≥ 2.24 (for `!reset`).
    2. A DNS A record for the domain.
    3. `git clone`, then `cp .env.demo.example .env` and edit it on the server; the key never leaves the server.
    4. The `up -d` command. The first start downloads bge-m3 (about 1.2 GB).
    5. Checks: `docker compose ... logs seed`, then open `https://<domain>`.
    6. In the Anthropic Console, a monthly spend limit on the workspace that holds the key.
    7. Updates: `git pull` and the same `up -d` (it rebuilds `migrate` and `frontend`, and `seed` re-runs harmlessly).
    8. Backups: none needed, because the demo has no data worth keeping.

- [ ] **Step 1: Write the failing tests** in `tests/test_demo_compose.py`, which parse the YAML with `yaml.safe_load` (add `pyyaml` as a dev dependency if it is missing; the `!reset` tag needs a loader that accepts it, for example a constructor that maps `!reset` to its value):
  - `test_only_caddy_publishes_ports`;
  - `test_api_runs_the_demo_on_haiku` (the values above, and the key has `:?`);
  - `test_passwords_are_required`;
  - `test_seed_mounts_the_samples_read_only`;
  - `test_chat_model_is_never_pulled`;
  - `test_caddy_does_not_trust_forwarded_headers_and_streams` (the Caddyfile has no `trusted_proxies` and has `flush_interval -1`);
  - `test_env_example_holds_no_secret` (no `sk-ant-` followed by more than three characters).
  - `test_readme.py`: `test_readme_points_to_the_deploy_runbook`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Write the files above:
  - **README:** a "Public demo" section saying what demo mode changes, with a link to `docs/deploy.md`.
  - **Spec:** the non-goal becomes "Production hosting. The app runs locally; the one exception is the read-only public demo (M11, see its design)".
- [ ] **Step 4: Local run of the overlay.**
  - A scratch `.env` (not committed) sets `DEMO_DOMAIN=localhost`, a dummy `ANTHROPIC_API_KEY=sk-ant-dummy`, local passwords and `DEMO_HTTP_PORT`/`DEMO_HTTPS_PORT` free on this machine. Caddy issues its own certificate for `localhost`.
  - Then `docker compose -p fontes-demo -f docker-compose.yml -f docker-compose.demo.yml up -d --wait`. The separate project name keeps the normal local stack and its volumes untouched.
  - Check, with the Playwright script:
    - the seed log shows 2 documents and both become ready;
    - the banner and the suggestions are shown, and the Documents tab is read-only;
    - `POST /api/documents/url` is 403 and `GET /api/questions` is 403;
    - asking gives the readable 401 error event, since the key is a dummy;
    - `docker stats` measures each service's memory, and the `mem_limit` values are set from it.
  - Remove it with `docker compose -p fontes-demo ... down -v`, which deletes only the `fontes-demo` volumes.
- [ ] **Step 5:** Run the full Python and frontend checks.
- [ ] **Step 6:** Commit `Demo deployment: Caddy overlay, seed service, runbook`.

### Task 9: Haiku baseline and going live (with the author)

These steps need the author's key and server; Claude Code never sees the key.

- [ ] **Step 1: the author** puts `LLM_PROVIDER=claude`, `CLAUDE_MODEL=claude-haiku-5-5`, `CLAUDE_EFFORT=low` and their key in the local `.env` next to `docker-compose.yml`, restarts the api, and runs `! cd backend && uv run python -m fontes.eval`. The eval needs the normal local stack, not the demo overlay, whose limits would stop it.
- [ ] **Step 2:** Read the newest report in `eval/results/`, and add a Haiku column to README's baseline table, with the date, model, effort and misses, as for qwen. Update the `test_readme` expectations that pin the table. Commit `Eval baseline on Claude Haiku 5.5`.
- [ ] **Step 3: the author** deploys by `docs/deploy.md` and sends the URL.
- [ ] **Step 4:** Check the live page with Playwright: banner, a suggested question streams an answer with a source, its suggested follow-up works, and a document write is 403. Put the link at the top of README ("Live demo: …"). Commit `README: link the live demo`.
