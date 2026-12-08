# Public demo on a local model: design

Date: 2026-12-08. Milestone M11, change to [the public demo design](2026-12-01-public-demo-design.md).

## Intent

The author has no Anthropic API key. The public demo for the resume link still has to work, so its answers come from a small open model run by Ollama on the demo server's CPU instead of Claude Haiku. Everything else in the demo design stays: read-only samples, per-visitor and daily limits, private history, banner and suggested questions, Caddy, the runbook.

Success: a visitor clicks a suggested question and sees the answer start within about 10-20 seconds and finish within about a minute, with verified citations; the server costs about 8-15 € a month and nothing else.

## Goals

1. Demo mode works with `LLM_PROVIDER=ollama`; the demo overlay uses it by default with `CHAT_MODEL=qwen2.5:3b`.
2. Switching the demo to Claude later stays a `.env` change (`LLM_PROVIDER=claude` and a key), with no code change.
3. The visitor is told, before and while waiting, that a small model on a CPU is answering and that it takes a while.

## Non-goals

- Making CPU inference faster (quantisation tuning, other runtimes, a GPU).
- Precomputed answers for the suggested questions (the author declined: option 3 of the measurement).
- Removing the Claude provider or the Haiku work of M11 Task 1: it stays for the switch in goal 2.

## Anti-goals

- A visitor staring at an empty answer with no sign anything is happening.
- A demo that needs a secret to start.

## Measurement (2026-12-08)

The eval set (26 cases) against the stack with Ollama limited to 4 CPUs (`cpus: 4`) on a Ryzen 9 5900XT:

| model | passed | median per question | first token (3 suggestions, warm) | whole answer |
|---|---|---|---|---|
| `qwen2.5:1.5b` | 10/26 | 3.8 s | - | - |
| `qwen2.5:3b` | 20/26 | 8.8 s | 4-6 s | 9-27 s |
| `qwen2.5:7b` | 23/26 | 13.6 s | 2-12 s | 10-37 s |

`1.5b` states facts but rarely cites, which is the point of the project. A shared VPS vCPU is slower than a desktop core, estimated 1.5-2.5 times. Ollama holding `bge-m3` and `qwen2.5:3b` used about 4.2 GiB.

## Approaches

1. **`qwen2.5:3b` on a 4-vCPU, 8 GB server** (chosen). 20/26 on the eval, the answer starts in about 10-15 s on a VPS, about 8-15 € a month.
2. **`qwen2.5:7b` on an 8-vCPU, 16 GB server.** 23/26, but about twice the wait and twice the price; for a recruiter's two or three minutes the wait matters more.
3. **Either, plus precomputed answers for the suggestions.** Instant first click, but extra code and a less live demo. Declined.

The author chose 1 without 3.

## Design

### Settings

- The `DEMO_MODE needs LLM_PROVIDER=claude` check is removed; demo mode works with either provider. `LLM_PROVIDER=claude` still needs a key, as today.

### Demo overlay (`docker-compose.demo.yml`)

- api: `LLM_PROVIDER: ${LLM_PROVIDER:-ollama}`, `CHAT_MODEL: ${CHAT_MODEL:-qwen2.5:3b}`, `LLM_MAX_TOKENS: "512"`; `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}` (no longer required); the `CLAUDE_*` values stay for the switch.
- `ollama-pull-chat` runs again (its `profiles: ["never"]` goes) and pulls the same `CHAT_MODEL`; with `LLM_PROVIDER=claude` it already skips the pull.
- ollama: `OLLAMA_KEEP_ALIVE: "-1"` (both models stay loaded), `OLLAMA_NUM_PARALLEL: "1"` (one answer at a time, so a second visitor waits rather than both slowing down), `OLLAMA_MAX_LOADED_MODELS: "2"`; `mem_limit` raised to fit both models (measured 4.2 GiB).
- Limits stay as they are: they now protect the CPU rather than a bill.

### Frontend

- The banner names the model from `GET /config` instead of "Claude Haiku". For Ollama: "Questions are answered by qwen2.5:3b, a small open model running on this server's CPU, so an answer takes up to a minute." For Claude: "Questions are answered by <model>." The rest of the banner text stays.
- While an answer streams and no text has arrived yet, the answer area shows "Waiting for the model…" (in both modes: it is not demo-specific and helps any slow model).

### Docs

- `docs/deploy.md`: no key needed; the Anthropic spend-limit step and the cost calculation become an optional "Answering with Claude instead" section; the first start downloads `bge-m3` and `qwen2.5:3b` (about 3.1 GB); 4 vCPU and 8 GB recommended.
- `.env.demo.example`: `ANTHROPIC_API_KEY` moves to an optional, commented-out block with `LLM_PROVIDER=claude`.
- README "Public demo" section: the demo answers with `qwen2.5:3b` on CPU. The "Answer quality" table gets a `qwen2.5:3b` row from the measurement above (4 CPUs, 20/26).
- The 2026-12-01 design gets a line at the top pointing here for the answering model.

### Task 9

Becomes: the author deploys by `docs/deploy.md` (no key) and sends the URL; the live check (banner, a suggestion streams an answer with a source, its follow-up works, a write is 403, streaming works through Caddy) and the README link as planned. The Haiku eval is dropped until there is a key.

## Calls made in writing this (the author can overturn any)

- `LLM_MAX_TOKENS=512` in the demo: answers to the eval are well under that, and it bounds a long answer's CPU time.
- `OLLAMA_NUM_PARALLEL=1`.
- The "Waiting for the model…" line in both modes.
- The banner wording above.

## Left to the builder

- Exact `mem_limit` for ollama after a local run of the overlay.
- Test names and where the banner gets the provider and model (it already fetches `/config`).
