# Public demo on a local model: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The public demo answers with `qwen2.5:3b` on the server's CPU through Ollama, with no API key, and tells the visitor that answers take a while.

**Architecture:** Demo mode stops requiring Claude; the demo overlay defaults to Ollama with `qwen2.5:3b`, pulls and preloads it, and keeps both models loaded. The banner names the model from `GET /config`, and the Ask page shows a waiting line until the first token.

**Tech Stack:** FastAPI/pydantic-settings, Docker Compose, Ollama, React + TypeScript (vitest).

**Spec:** `docs/superpowers/specs/2026-12-08-demo-on-ollama-design.md` (changes `docs/superpowers/specs/2026-12-01-public-demo-design.md`).

## Global Constraints

- Demo overlay defaults: `LLM_PROVIDER=${LLM_PROVIDER:-ollama}`, `CHAT_MODEL=${CHAT_MODEL:-qwen2.5:3b}`, `LLM_MAX_TOKENS="512"`, `ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY:-}`; the `CLAUDE_*` values stay (`claude-haiku-5-5`, `low`, `4000`).
- Ollama in the demo: `OLLAMA_KEEP_ALIVE: "-1"`, `OLLAMA_NUM_PARALLEL: "1"`, `OLLAMA_MAX_LOADED_MODELS: "2"`.
- Switching the demo to Claude is a `.env` change only (`LLM_PROVIDER=claude` and a key).
- Banner for Ollama, exact: "Questions are answered by qwen2.5:3b, a small open model running on this server's CPU, so an answer takes up to a minute." with the model name from `/config`; for Claude: "Questions are answered by <model>." The rest of the banner text is unchanged.
- Waiting line, exact: "Waiting for the model…" (with the single-character ellipsis), in both modes, while streaming and no text has arrived.
- No secret in the repo; outside demo mode only the waiting line changes.
- Checks: backend `pytest -q -m "integration or not integration"`, `ruff check .`, `ruff format --check .`, `mypy --strict fontes tests alembic`; frontend `npm test`, `npm run lint`, `npm run build`.

## Review Focus

1. **A second visitor asks while the first answer is still being written.** With `OLLAMA_NUM_PARALLEL=1` they wait; they must get their answer, not a timeout (nginx `proxy_read_timeout` is 600 s, `LLM_TIMEOUT_SECONDS` 300 s). Pinned by: Task 3, two concurrent asks through Caddy.
2. **The first visitor after a deploy or restart.** The chat model must already be loaded. Pinned by: Task 1, the pull service also loads the model (`test_chat_model_is_pulled_and_loaded`); Task 3 checks the first ask's time.
3. **An answer longer than 512 tokens.** It ends with the existing readable "cut off" error event. Pinned by: existing Ollama adapter tests (no change).
4. **The author switches the demo to Claude later.** With `LLM_PROVIDER=claude` and a key in `.env` the chat model is not pulled and the banner names the Claude model. Pinned by: Task 1 `test_api_runs_the_demo_on_a_local_model` (defaults are `${…:-…}`), Task 2 `test_banner_names_a_claude_model`.
5. **A visitor waiting with nothing on screen.** Pinned by: Task 2 `test_shows_a_waiting_line_until_the_first_token`.

---

### Task 1: Demo on Ollama: settings, overlay, docs

**Files:**
- Modify: `backend/fontes/config.py` (remove `_demo_runs_on_claude`), `docker-compose.demo.yml`, `.env.demo.example`, `docs/deploy.md`, `README.md` ("Public demo" section and the "Answer quality" section), `docs/superpowers/specs/2026-12-01-public-demo-design.md` (one line at the top)
- Test: `backend/tests/test_config.py`, `backend/tests/test_demo_compose.py`, `backend/tests/test_readme.py`

**Interfaces:**
- Produces: `Settings(demo_mode=True, llm_provider="ollama")` is valid; `GET /config` already returns `provider` and `model` (`"ollama"`, `"qwen2.5:3b"` in the demo), used by Task 2.

- [ ] **Step 1: Write the failing tests**
  - `test_config.py`: replace `test_demo_needs_claude` with `test_demo_runs_on_ollama`: `DEMO_MODE=true`, `LLM_PROVIDER=ollama` → `Settings().demo_mode is True`, no error. Keep `test_demo_with_claude`.
  - `test_demo_compose.py`:
    - rename `test_api_runs_the_demo_on_haiku` to `test_api_runs_the_demo_on_a_local_model`: api env has `LLM_PROVIDER == "${LLM_PROVIDER:-ollama}"`, `CHAT_MODEL == "${CHAT_MODEL:-qwen2.5:3b}"`, `LLM_MAX_TOKENS == "512"`, `ANTHROPIC_API_KEY == "${ANTHROPIC_API_KEY:-}"`, `DEMO_MODE == "true"`, `QUESTION_MAX_CHARS == "500"`, and still `CLAUDE_MODEL == "claude-haiku-5-5"`, `CLAUDE_EFFORT == "low"`, `CLAUDE_MAX_TOKENS == "4000"`;
    - replace `test_chat_model_is_never_pulled` with `test_chat_model_is_pulled_and_loaded`: merged `ollama-pull-chat` has no `profiles`, its command still skips when `LLM_PROVIDER` is `claude`, and it also loads the model after pulling (the command contains `ollama run` with `CHAT_MODEL`), so the first visitor does not wait for a load;
    - extend `test_embedding_model_stays_loaded` (or add `test_ollama_answers_one_question_at_a_time`): ollama env has `OLLAMA_NUM_PARALLEL == "1"` and `OLLAMA_MAX_LOADED_MODELS == "2"`;
    - `test_env_example_holds_no_secret` still passes; add `test_env_example_needs_no_key`: no uncommented line starts with `ANTHROPIC_API_KEY=`.
  - `test_readme.py`: `test_eval_section_has_the_demo_model`: the "Answer quality" section mentions `qwen2.5:3b` and `20/26`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `config.py`: delete the `_demo_runs_on_claude` validator; the claude-needs-a-key check stays.
  - `docker-compose.demo.yml`: the values in Global Constraints; `ollama-pull-chat` loses `profiles: ["never"]` and gets a command that keeps the claude skip, pulls `$${CHAT_MODEL}` and then loads it (for example `ollama run $${CHAT_MODEL} ""`); ollama env gains `OLLAMA_NUM_PARALLEL` and `OLLAMA_MAX_LOADED_MODELS`; ollama `mem_limit` raised to fit both models (start at 6g; Task 3 measures).
  - `.env.demo.example`: `ANTHROPIC_API_KEY` moves to a commented-out optional block together with `LLM_PROVIDER=claude`, explaining it switches answers to Claude.
  - `docs/deploy.md`: no key needed; 4 vCPU and 8 GB recommended; the first start downloads `bge-m3` and `qwen2.5:3b` (about 3.1 GB); a visitor's answer starts in roughly 10-20 s on a small VPS, and one answer is written at a time; the Anthropic spend-limit step and the cost calculation move to an optional "Answering with Claude instead" section.
  - README "Public demo": answers come from `qwen2.5:3b` on the server's CPU; switching to Claude is a `.env` change.
  - README "Answer quality": a short paragraph and table with the 2026-12-08 measurement for the demo model: `qwen2.5:3b`, Ollama limited to 4 CPUs (a Ryzen 9 5900XT), 20/26 passed, median 8.8 s; per check: found 22/22, cited 20/22, supported 18/22, facts 20/22, language 21/22, not_found 4/4. Mention `qwen2.5:1.5b` gave 10/26 (it rarely cites), which is why the demo does not use it.
  - Old spec: first line under the title: "The answering model changed on 2026-12-08: see [the demo on a local model](2026-12-08-demo-on-ollama-design.md)."
- [ ] **Step 4:** Run the backend checks. Expected: all pass.
- [ ] **Step 5: Commit** `Demo answers with qwen2.5:3b on the server's CPU; no key needed`.

### Task 2: Banner names the model; waiting line

**Files:**
- Modify: `frontend/src/DemoBanner.tsx`, `frontend/src/App.tsx`, `frontend/src/ask/AskPage.tsx`
- Test: `frontend/src/App.test.tsx` (or a new `DemoBanner.test.tsx`), `frontend/src/ask/AskPage.test.tsx`

**Interfaces:**
- Consumes: `ConfigOut { demo, provider, model, question_max_chars }` from `GET /config` (App already fetches it).
- Produces: `DemoBanner({ provider, model }: { provider: string; model: string })`.

- [ ] **Step 1: Write the failing tests**
  - `test_banner_names_a_local_model` (vitest name `banner names a local model`): config `{demo: true, provider: 'ollama', model: 'qwen2.5:3b'}` → the note contains "Questions are answered by qwen2.5:3b, a small open model running on this server's CPU, so an answer takes up to a minute." and still "Source on GitHub"; it does not contain "Claude".
  - `banner names a claude model`: provider `claude`, model `claude-haiku-5-5` → contains "Questions are answered by claude-haiku-5-5." and not "CPU".
  - `shows a waiting line until the first token`: a stream that yields no token yet → "Waiting for the model…" is shown; after the first token it is gone and the token text is shown.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Implement.** The banner keeps its first sentence ("Demo of Fontes, … uploads are off.") and its ending ("They are kept for a week, so don't type anything personal." plus the link), with the model sentence from Global Constraints in between; App passes `provider` and `model` from the config. In AskPage's streaming view, render the waiting line in place of the empty paragraph while `view.text === ''`.
- [ ] **Step 4:** Run the frontend checks. Expected: all pass.
- [ ] **Step 5: Commit** `Demo banner names the answering model; a waiting line until the first token`.

### Task 3: Local run of the overlay on CPU

No new code unless the run finds something; a fix found here gets a failing test first and goes in this task's commit.

- [ ] **Step 1:** Scratch env file outside the repo (never the repo's `.env`): `DEMO_DOMAIN=localhost`, local passwords, free `DEMO_HTTP_PORT`/`DEMO_HTTPS_PORT`, no key. `docker compose -p fontes-demo --env-file <scratch> -f docker-compose.yml -f docker-compose.demo.yml up -d --build`.
- [ ] **Step 2: Check** (Playwright for the page, curl for the API):
  - seed logs 2 documents, both ready; `ollama ps` shows `qwen2.5:3b` and `bge-m3` loaded before the first question;
  - the banner names `qwen2.5:3b`; a suggested question shows "Waiting for the model…", then streams tokens through Caddy (more than one token event arrives over time, not all at once) and ends supported with a source; its suggested follow-up works;
  - two questions asked at once both get answers; record both times;
  - `docker stats --no-stream` for every service; set ollama's `mem_limit` from it with headroom (update `test_every_service_has_a_memory_limit` only if its expectations name values).
- [ ] **Step 3:** `docker compose -p fontes-demo … down -v` (only the `fontes-demo` project).
- [ ] **Step 4:** Run the backend and frontend checks; commit any change as `Demo overlay: memory measured with the local model` (skip the commit if nothing changed).

### Task 4: Going live (with the author)

- [ ] **Step 1: the author** deploys by `docs/deploy.md` and sends the URL.
- [ ] **Step 2:** Live check with Playwright: banner, a suggestion streams an answer with a source, its follow-up works, a document write is 403; record the time to the first token on the real server. Put "Live demo: <url>" at the top of README. Commit `README: link the live demo`.
