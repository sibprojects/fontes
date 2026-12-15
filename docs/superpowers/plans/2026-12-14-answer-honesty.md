# Answer honesty: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The label never says "supported" for a model refusal or for a number the cited source does not contain, the English question finds the Russian document, and the eval shows it.

**Architecture:** The prompt asks for a fixed sentinel `NOT_FOUND` when the sources do not answer; `verify` drops sentinel paragraphs and checks every number of a cited paragraph against the texts of its cited sources; `AskService` holds back a possible sentinel while streaming and turns an all-sentinel answer into `not_found`. `ASK_MIN_SCORE` drops to 0.42. The eval gains 6 cases and is run before and after.

**Tech Stack:** Python 3.12 (FastAPI, SQLAlchemy JSONB), React + TypeScript (vitest), Docker Compose, Ollama.

**Spec:** `docs/superpowers/specs/2026-12-14-answer-honesty-design.md`

## Global Constraints

- Sentinel word: `NOT_FOUND`. Recognised after stripping `[n]` markers, `*`, `_` and whitespace from the paragraph's start; case-insensitive; a space or hyphen may stand for the underscore (`Not found`, `NOT-FOUND`). The rest of that paragraph is dropped with it.
- SYSTEM rule, replacing "If the sources do not answer the question, say so plainly instead of guessing.": `- If the sources do not answer the question, reply with exactly NOT_FOUND and nothing else.`
- All-sentinel answer: label `not_found`, text `NOT_FOUND_TEXT` ("I could not find anything about this in your documents."), no paragraphs, no citations, `provider`/`model`/`duration_ms` kept. Some sentinel paragraphs plus others: label at best `partially_supported`.
- `Paragraph.unmatched: tuple[str, ...] = ()`; `supported = bool(citations) and not unmatched`. Stored paragraphs without the key read as `()`; no migration.
- Number check skips: `[n]` markers, a list item's own numbering, code (inline and fenced), numbers in the follow-up context (current question, earlier questions, earlier answers). Derived numbers are flagged.
- New signature: `verify(text: str, sources: Sequence[str], context: str = "") -> Verification`; `len(sources)` replaces the old `source_count`.
- API: `ParagraphOut.unmatched: list[str]`. UI note, exact: `Not in the cited source: 70` (several numbers joined by `, `).
- `ask_min_score` default `0.42` (was 0.45) in `config.py`, `docker-compose.yml`, README, and the test that pins it.
- Eval: "no loss" = no case that passed both before-runs fails both after-runs. Before: 2 runs on `qwen2.5:7b`; after: 2 runs on `qwen2.5:7b` + 1 on `qwen2.5:3b`.
- Docker safety: eval stacks run as project `fontes-eval` only; never `down`/`stop`/`rm` the default project `fontes` or its volumes; never create, read or change the repo's `.env` (scratch env/override files live outside the repo, in the controller's scratchpad).
- Commits: author `siberian <siberian@sibprojects.com>`, no Co-Authored-By or any AI trailer.
- Checks: backend (from `backend/`) `pytest -q -m "integration or not integration"`, `ruff check .`, `ruff format --check .`, `mypy --strict fontes tests alembic`; frontend `npm test`, `npm run lint`, `npm run build`.

## Review Focus

1. **An English answer writes `4,800` for the source's `4800`, or `1,5` for `1.5`.** It must stay supported. Pinned by Task 2 `test_number_written_with_a_thousands_comma_matches`, `test_decimal_comma_matches_a_decimal_point`.
2. **The CI smoke runs on `qwen2.5:0.5b`, which may now refuse with the sentinel.** A model refusal is a working stack; smoke must fail only when the model was never asked. Pinned by Task 4 `test_smoke_checks_the_model_was_asked_not_the_label`.
3. **Answers stored before this change** (JSONB paragraphs without `unmatched`) still load, supported as before. Pinned by Task 2 `test_paragraph_without_unmatched_key_reads_as_empty`.
4. **An answer that starts like the sentinel but is not one** ("Note that…", "Nothing in…", "Not all models…"). It must stream in full and unchanged. Pinned by Task 4 `test_text_that_only_starts_like_the_sentinel_streams_unchanged`.
5. **A follow-up that echoes a number from the question or an earlier answer** ("In 2025 the fee…"). It must stay supported. Pinned by Task 2 `test_numbers_from_the_context_pass`.

---

### Task 1: Eval cases and the before-runs

**Files:**
- Modify: `eval/cases.toml`, `README.md` ("Answer quality": the case-count bullets only)
- Test: `backend/tests/eval/test_cases.py`, `backend/tests/test_readme.py`

**Interfaces:**
- Produces: 32 cases (24 answerable, 8 off-topic); two before-run reports in `eval/results/` (git-ignored) whose file names and summary tables go in the task report, for Task 6.

- [ ] **Step 1: Failing tests.** `test_cases.py`: counts `32` (was 26); add `test_near_off_topic_cases`: ids `off-toaster`, `off-dishwasher`, `off-roses`, `off-parking` exist with no `document`. `test_readme.py`: `"holds 32 questions"` (was 26).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Cases.** After `garden-en`, under the same comment:
  - `garden-en-fee`: "How much is the membership fee in the garden club?", `sad-pravila.md`, expect `["4800|4,800"]`, `en`;
  - `garden-en-noise`: "On which day are noisy works not allowed in the garden partnership?", `sad-pravila.md`, expect `["sunday"]`, `en`.
  
  A new comment block `# --- near off-topic: about kettles or gardens, but not in the samples ---` after the off-topic ones:
  - `off-toaster` "What is the warranty on the toaster?" `en`;
  - `off-dishwasher` "How do I descale a dishwasher?" `en`;
  - `off-roses` "Как ухаживать за розами зимой?" `ru`;
  - `off-parking` "Какие правила парковки во дворе?" `ru`.
  
  README bullets: 24 answerable, four asked in the other language than their document; 8 off-topic, four of them near the samples' topics (a toaster, roses). Leave the results tables alone (Task 6).
- [ ] **Step 4:** Backend checks. Expected: all pass. Commit `Eval: cross-language and near off-topic cases`.
- [ ] **Step 5: Before-runs (no repo change).**
  - The user's `fontes` stack owns the fixed host ports, so the eval stack uses a scratch override file (outside the repo) that removes host ports with `ports: !reset []` from `postgres`, `rabbitmq`, `ollama`, `frontend`, and publishes only `api` on `28100:8000` (`!override`).
  - Copy the models into the eval volume once: `docker volume create fontes-eval_ollama`, then `docker run --rm -v fontes_ollama:/from:ro -v fontes-eval_ollama:/to alpine cp -a /from/. /to/` (`fontes_ollama` is mounted read-only).
  - `docker compose -p fontes-eval -f docker-compose.yml -f docker-compose.gpu.yml -f <override> build migrate`, then `up -d --wait api worker`. Default `CHAT_MODEL` is `qwen2.5:7b`.
  - From `backend/`, twice: `uv run python -m fontes.eval --base-url http://127.0.0.1:28100`.
  - `docker compose -p fontes-eval … down -v` (only `fontes-eval`).
  - Report: both summary tables, pass counts, median times, the failing case ids per run, the two result file names.

### Task 2: Number check

**Files:**
- Modify: `backend/fontes/domain/answers.py`, `backend/fontes/application/verification.py`, `backend/fontes/application/asking.py` (the `verify` call), `backend/fontes/adapters/persistence/questions.py`, `backend/fontes/api/schemas.py`
- Test: `backend/tests/application/test_verification.py`, `backend/tests/domain/test_answers.py`, `backend/tests/question_repository_contract.py`, `backend/tests/integration/test_question_repository.py`, `backend/tests/application/test_asking.py`, `backend/tests/api/test_ask.py`

**Interfaces:**
- Produces: `Paragraph(text, citations, unmatched=())`; `verify(text: str, sources: Sequence[str], context: str = "") -> Verification`; `ParagraphOut.unmatched: list[str]`.
- `AskService` passes `sources = [f"{h.document_title}\n{h.chunk.text}" for h in hits]` (the title is in what the model saw) and `context = "\n".join([*(a.question for a in earlier), *(a.text for a in earlier), question])`.

- [ ] **Step 1: Failing tests.** Update every existing `verify(text, n)` call to `verify(text, ["…"] * n)` style (sources with no numbers keep their meaning). New, in `test_verification.py`:
  - `test_number_missing_from_the_cited_source_is_unmatched`: `verify("Oolong needs 70 °C [1].", ["Oolong: 90 °C"])` → paragraph `unmatched == ("70",)`, `supported is False`, label `UNSUPPORTED`.
  - `test_number_in_another_cited_source_passes`: `verify("A 90 and 70 [1][2].", ["90", "70"])` → `unmatched == ()`.
  - `test_number_only_in_an_uncited_source_is_unmatched`: `verify("A 70 [1].", ["90", "70"])` → `("70",)`.
  - `test_decimal_comma_matches_a_decimal_point`: `verify("Pour 0,5 l [1].", ["at least 0.5 litres"])` and the reverse → supported.
  - `test_number_written_with_a_thousands_comma_matches`: `verify("The fee is 4,800 roubles [1].", ["Взнос 4800 рублей"])` → supported; and `verify("It is 4 800 [1].", ["4800"])`, `"4 800"` too.
  - `test_ranges_and_units_split_into_numbers`: `verify("Heat to 80-85°C [1].", ["80 °C to 85 °C"])` → supported.
  - `test_markers_list_numbers_and_code_are_not_checked`: `verify("1. Press `F2` twice [1].", ["Press it twice"])` → supported.
  - `test_numbers_from_the_context_pass`: `verify("In 2025 it costs 4800 [1].", ["4800"], context="What was the fee in 2025?")` → supported.
  - `test_uncited_paragraph_is_not_number_checked`: `verify("It is 70.", ["90"])` → `unmatched == ()`.
  - `test_lead_in_is_checked_with_its_lists_citations`: `verify("All 3 steps:\n- Fill [1].", ["Fill it"])` → first paragraph `unmatched == ("3",)`.
  - `test_unmatched_numbers_are_listed_once_as_written`: `verify("70, 70 and 0,7 [1].", ["90"])` → `("70", "0,7")`.
  
  `test_answers.py`: `Paragraph("a", (1,), ("7",))` is not supported. Contract: the stored answer's paragraphs include one with `unmatched=("70",)` and it reads back equal. Integration `test_paragraph_without_unmatched_key_reads_as_empty`: insert a row whose `paragraphs` JSON is `[{"text": "A [1].", "citations": [1]}]` with SQL, `get` it → `Paragraph("A [1].", (1,), ())`, supported. `test_asking.py`: a fake LLM answer "Oolong needs 70 °C [1]." with a hit whose chunk says 90 → stored paragraph `unmatched == ("70",)`, label `UNSUPPORTED`; and a follow-up whose earlier answer holds 2025 echoes it → supported. `test_ask.py`: verdict paragraphs carry `"unmatched": []` / `["70"]`.
- [ ] **Step 2:** Run them. Expected: FAIL (signature and attribute missing).
- [ ] **Step 3: Implement.** A number token is `\d+(?:[   ]\d{3})*(?:[.,]\d+)?`. Readings of a token: group spaces removed; a comma is a decimal point, except a token of the form `\d{1,3}(,\d{3})+`, which also reads as the integer without commas. Compare readings as `Decimal(...).normalize()`, so `7.00` equals `7`. A source or context contributes every reading of each of its tokens. A paragraph number passes if any of its readings is in the union of its cited sources' readings or the context's. Strip markers, the list-item prefix and code before tokenising the paragraph. Persistence writes `unmatched` and reads `p.get("unmatched", [])`.
- [ ] **Step 4:** Backend checks. Expected: all pass. Commit `Verification: a number the cited source lacks makes the paragraph unsupported`.

### Task 3: The refusal sentinel in the prompt and in `verify`; threshold 0.42

**Files:**
- Modify: `backend/fontes/application/prompting.py`, `backend/fontes/application/verification.py`, `backend/fontes/config.py`, `docker-compose.yml`, `README.md` (the `ASK_MIN_SCORE` settings paragraph and the "Not found" paragraph)
- Test: `backend/tests/application/test_prompting.py`, `backend/tests/application/test_verification.py`, `backend/tests/adapters/test_ollama_llm.py`, `backend/tests/test_compose.py`

**Interfaces:**
- Consumes: Task 2's `verify(text, sources, context)`.
- Produces: `SENTINEL = "NOT_FOUND"` in `prompting.py`; `verify` returns `Verification(text="", paragraphs=(), label=AnswerLabel.NOT_FOUND)` when every paragraph is a sentinel (Task 4 fills in `NOT_FOUND_TEXT`); `is_sentinel_prefix(text: str) -> bool` in `verification.py`: True while `text`, stripped of leading whitespace, `*` and `_`, is a case-insensitive prefix of the sentinel (or the whole sentinel plus anything), with a space or hyphen allowed for `_`.

- [ ] **Step 1: Failing tests.**
  - `test_prompting.py`: SYSTEM contains the exact new rule line from Global Constraints and no longer "say so plainly".
  - `test_verification.py`: `test_sentinel_answer_is_not_found` for each of `"NOT_FOUND"`, `"NOT_FOUND [1]"`, `"**NOT_FOUND**."`, `"Not found: the sources only cover kettles [1]."`, `"NOT-FOUND"`, `" _not found_ "` → label `NOT_FOUND`, `paragraphs == ()`, `text == ""`. `test_sentinel_paragraph_is_dropped_and_caps_the_label`: `"A [1].\n\nNOT_FOUND [1]"` → one paragraph `"A [1]."`, label `PARTIALLY_SUPPORTED`. `test_words_starting_like_the_sentinel_are_kept`: `"Nothing in it is hot [1]."`, `"Note: 90 [1]."` keep their paragraph; `"NOT_FOUNDATION [1]"` is kept too (no word boundary after). `test_is_sentinel_prefix`: True for `""`, `" *No"`, `"not_"`, `"NOT FOUND"`, `"NOT_FOUND."`; False for `"Note"`, `"Nothing"`, `"The"`.
  - `test_ollama_llm.py:131`: `ask_min_score == 0.42`. `test_compose.py`: api env `ASK_MIN_SCORE == "${ASK_MIN_SCORE:-0.42}"`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Implement.** One sentinel pattern serves both functions. A sentinel paragraph is recognised on the cleaned paragraph text (markers already removed). The 0.42 default in `config.py`, `docker-compose.yml`, and the README settings paragraph; the README "Not found" paragraph adds one sentence: the model is asked to reply `NOT_FOUND` when the sources do not answer, and such an answer is labelled `not_found` too.
- [ ] **Step 4:** Backend checks. Expected: all pass. Commit `A model refusal is NOT_FOUND, never supported; ASK_MIN_SCORE 0.42`.

### Task 4: Streaming hold-back and the stored refusal

**Files:**
- Modify: `backend/fontes/application/asking.py`, `scripts/smoke.sh`
- Test: `backend/tests/application/test_asking.py`, `backend/tests/test_compose.py` (or the test file that already reads `scripts/smoke.sh`)

**Interfaces:**
- Consumes: Task 3's `is_sentinel_prefix` and the `NOT_FOUND` verification.

- [ ] **Step 1: Failing tests** in `test_asking.py` (fake LLM streams the given pieces):
  - `test_sentinel_refusal_is_stored_as_not_found`: pieces `["NOT", "_FO", "UND [1]"]` → token events are exactly `[TokenEvent(NOT_FOUND_TEXT)]`; stored answer label `NOT_FOUND`, text `NOT_FOUND_TEXT`, `paragraphs == ()`, `citations == ()`, `provider`/`model` are the fake LLM's (not None).
  - `test_text_that_only_starts_like_the_sentinel_streams_unchanged`: pieces `["No", "te: 90 [1]."]` → the joined token texts equal `"Note: 90 [1]."`; and for `["Not", " all ", "of it [1]."]`.
  - `test_streaming_starts_once_the_sentinel_is_ruled_out`: pieces `["The", " kettle [1]."]` → first token is `"The"` (nothing held).
  - `test_partial_refusal_streams_the_rest`: pieces `["NOT_FOUND", "\n\nA 90 [1]."]` with a source holding 90 → the tokens joined are `"NOT_FOUND\n\nA 90 [1]."` (held, then released at the end because the verdict is not `not_found`), label `PARTIALLY_SUPPORTED`.
  - `test_smoke_checks_the_model_was_asked_not_the_label`: `scripts/smoke.sh` contains `'"provider": null'` and no longer `'"label": "not_found"'`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Implement.** In `ask`: buffer pieces while `is_sentinel_prefix(buffer)`; the moment it turns False, yield the buffer as one token and stream the rest as it comes. At the end, if still holding: yield `NOT_FOUND_TEXT` when the verification is `NOT_FOUND`, else the held text. A `NOT_FOUND` verification stores `NOT_FOUND_TEXT` with `generated=True`. `smoke.sh`: fail when the verdict has `"provider": null` (the no-hits path, the model never asked); update its comment.
- [ ] **Step 4:** Backend checks; `bash -n scripts/smoke.sh`. Expected: all pass. Commit `Hold back a possible NOT_FOUND while streaming; a refusal keeps its model`.

### Task 5: The unmatched note in the UI

**Files:**
- Modify: `frontend/src/api/types.ts`, `frontend/src/ask/AnswerView.tsx`, `frontend/src/styles.css`
- Test: `frontend/src/ask/AnswerView.test.tsx`, fixtures in `frontend/src/ask/AskPage.test.tsx`

**Interfaces:**
- Consumes: `ParagraphOut.unmatched: list[str]` from Task 2.

- [ ] **Step 1: Failing tests** in `AnswerView.test.tsx`:
  - `shows the numbers missing from the cited source`: paragraph `{ text: 'Oolong needs 70 °C [1].', supported: false, citations: [1], unmatched: ['70'] }` → the text `Not in the cited source: 70` is shown, the paragraph has class `unsupported`, and `(no source)` is not shown for it.
  - `joins several missing numbers`: `unmatched: ['70', '0,7']` → `Not in the cited source: 70, 0,7`.
  - Existing fixtures gain `unmatched: []`.
- [ ] **Step 2:** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement.** `ParagraphOut.unmatched: string[]`. A flagged paragraph with citations and unmatched numbers shows the note right under its text (its own element, muted warning style in `styles.css`) instead of ` (no source)`; a flagged paragraph without citations keeps ` (no source)`.
- [ ] **Step 4:** `npm test`, `npm run lint`, `npm run build`. Expected: all pass. Commit `UI: say which number the cited source lacks`.

### Task 6: After-runs and the README

**Files:**
- Modify: `README.md` ("Answer quality", the verification bullets under "Ask")
- Test: `backend/tests/test_readme.py`

- [ ] **Step 1: After-runs.** As Task 1 Step 5 (same override, volume copy, `fontes-eval` project): two runs on `qwen2.5:7b`; then `CHAT_MODEL=qwen2.5:3b` in the scratch env, recreate `api`, and one run with Ollama limited to 4 CPUs and no GPU overlay (as in the 2026-12-08 measurement). `down -v` the `fontes-eval` project. Compare with Task 1's before-runs per case: list any case that passed both before-runs and fails both after-runs ("loss").
- [ ] **Step 2: Failing test.** `test_readme.py`: the "Answer quality" section contains the after-run pass counts (`N/32`) for both 7b runs and the 3b run, the date `2026-12-15` or the run date, and `NOT_FOUND`; the old "20/26" assertion becomes the new 3b count. Run: FAIL.
- [ ] **Step 3: README.**
  - "Answer quality": the after table (two 7b runs, the six checks), a sentence with the before numbers on the same 32 cases, the 3b table replaced by its new run, the misses explained as before, and the weak-spots paragraph rewritten to what remains (claims that are not numbers; derived numbers flagged; anything the runs show). If there is a loss, say which case and why.
  - "Ask" bullets: a paragraph whose number is not in the sources it cites is not supported, and the answer shows which number; a reply of `NOT_FOUND` is labelled `not_found`.
- [ ] **Step 4:** Backend checks. Expected: all pass. Commit `README: answer quality after the honesty checks`.
