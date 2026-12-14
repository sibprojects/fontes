# Answer honesty: design

Date: 2026-12-14. Milestone M12, part 1 of 3 (then reliability of document processing, then hygiene).

## Intent

Fontes exists to show answers you can check: every paragraph cites a source, and the label says
whether the answer is backed. The eval (README, "Answer quality") found three ways the label
says "supported" when it should not, or the answer misses a document it should find:

1. **A refusal with a marker.** The model writes "the sources do not say [1]", and the paragraph
   counts as supported because it carries a valid `[1]` (`garden-en`).
2. **A wrong value from the right source.** The model wrote 70 °C for oolong (the green-tea value
   from the same table) and cited the right chunk: labelled supported (`kettle-ru`, run 2).
3. **Cross-language retrieval.** The English question about the Russian garden rules scores
   0.444 against its document, below `ASK_MIN_SCORE` 0.45.

Success: the label never says "supported" for a refusal or for a number the cited source does not
contain, the English question finds the Russian document, and the eval shows it with no loss on
the cases that pass today.

## Goals

1. A refusal is labelled `not_found`, whatever markers it carries.
2. A paragraph whose number is not in the sources it cites is not supported, and the reader can
   see which number failed.
3. Cross-language questions reach their document; off-topic questions still get `not_found`.
4. The eval set covers these cases, and the README reports before and after.

## Non-goals

- Checking claims that are not numbers (names, days, yes/no). That needs a second model call as a
  judge, about doubling the answer time on a CPU; declined in the approaches below.
- Translating the question before search.
- Changing the no-hits path (`NOT_FOUND_TEXT` stays English, as today).

## Anti-goals

- A check so strict that correct answers lose their "supported" label (an echoed year from the
  question, a list's own numbering, `1,5` written for `1.5`).
- A visitor seeing a raw sentinel word flash on screen.

## Measurement (2026-12-14)

bge-m3 cosine scores of each eval question against the 5 sample chunks, plus extra questions
(spike, not in the repo):

| questions | best score in their document | best score overall |
|---|---|---|
| answerable, same language (21) | 0.453-0.705 | |
| `garden-en` (English → Russian doc) | 0.444 (a kettle chunk ranks first, 0.502) | |
| 5 more English → Russian garden questions | 0.465-0.596 | |
| 2 Russian → English kettle questions | 0.546-0.608 | |
| off-topic in the eval (4) | | 0.257-0.391 |
| "near" off-topic (coffee machine, toaster warranty, dishwasher descaling, roses, parking, ...) (9) | | 0.230-0.613 |

The threshold cannot tell a near off-topic question from an answerable one: "What is the
warranty on the toaster?" scores 0.613, above most answerable questions. So the threshold is only
a cheap filter for clearly unrelated questions; the model's refusal is what keeps near off-topic
questions honest, which makes goal 1 the important one.

## Approaches

1. **Refusals.** (a) *Chosen:* the prompt tells the model to answer with one fixed word when the
   sources do not answer; the code recognises it. (b) Recognising refusal phrases in several
   languages: brittle.
2. **Wrong values.** (a) *Chosen:* a deterministic number check: every number in a paragraph must
   appear in a source it cites. Fast, language-independent; misses numbers written as words.
   (b) A second model call as a judge: catches more, about twice the answer time on CPU.
3. **Cross-language.** Decided by the measurement, as agreed: (a) *chosen:* lower
   `ASK_MIN_SCORE` to 0.42, between the highest off-topic eval score (0.391) and `garden-en`
   (0.444); (b) translating the question with the model before search: an extra model call per
   question, only needed if the scores did not separate.

The author approved 1a, 2a, and 3 decided by measurement.

## Design

### Refusals

- `SYSTEM` prompt: the "say so plainly" rule becomes: if the sources do not answer the question,
  reply with exactly `NOT_FOUND` and nothing else.
- In `verify`, a paragraph that starts with the sentinel once markers and formatting (`*`, `_`,
  whitespace) are stripped is dropped, with anything after the sentinel in that paragraph
  (`NOT_FOUND [1]`, `**NOT_FOUND**.`, `NOT_FOUND: the sources only cover...`). Matching ignores
  case and accepts a space or hyphen for the underscore (`Not found`, `NOT-FOUND`).
- If no paragraph is left, the answer is `not_found`: text `NOT_FOUND_TEXT`, no paragraphs, no
  citations. Unlike the no-hits path, `provider`, `model` and `duration_ms` are kept: the model
  did run.
- If other paragraphs are left, they are verified as usual, but the label is at best
  `partially_supported`: part of the question went unanswered.
- Streaming: `AskService` holds back tokens while the answer so far, stripped of leading
  whitespace and `*`/`_`, could still be the start of the sentinel (case-insensitive); once it
  cannot, the held text is released. When the answer turns out to be only the sentinel, the
  visitor gets `NOT_FOUND_TEXT` as a token before the verdict. The frontend already replaces the
  streamed text with the verdict's paragraphs, so the hold-back only prevents a flash of the
  sentinel while streaming.

### Number check

- `Paragraph` gains `unmatched: tuple[str, ...]` (numbers not found in its sources; default
  empty, so stored answers read as before: paragraphs live in a JSONB column, no migration).
  `supported` becomes `bool(citations) and not unmatched`.
- A number: a run of digits with an optional decimal part (`0.5`, `0,5`, `1 500` with a space or
  a no-break space between groups of three). Compared after normalising: decimal comma to point,
  group spaces removed. Source texts are read into numbers the same way, so units (`80°C`,
  `80 °C`), ranges (`80-85` is two numbers), dates and digits glued to letters are handled
  alike on both sides.
- Not checked: `[n]` markers, a list item's own numbering, numbers inside code, and numbers in
  the follow-up context (the current question, earlier questions, earlier answers: the model saw
  them outside the sources, and earlier answers were checked in their own turn).
- A derived or converted number (`3 minutes` for `180 seconds`, a sum) is not in the source and
  is flagged: an accepted cost, because it is honest ("not stated in the source"), and the eval
  measures whether it costs passing cases.
- Only a paragraph with citations is checked (one without is already unsupported); a number
  passes if it is in any of the paragraph's cited sources. A lead-in is checked after it borrows
  its list's citations.
- `verify` needs the source texts, not only their count: its signature becomes
  `verify(text, sources: Sequence[str], context: str = "")`, where `context` is the follow-up
  context above joined into one string.
- API: `ParagraphOut` gains `unmatched: list[str]`. Frontend: an unsupported paragraph with
  unmatched numbers shows a short note under it: "Not in the cited source: 70".

### Retrieval

- `ask_min_score` default 0.45 → 0.42: `config.py`, `docker-compose.yml` (`ASK_MIN_SCORE`
  default), the README settings paragraph, and the test that pins the default. The same threshold
  gates follow-up queries; no change there.
- More near off-topic questions now reach the model, so the sentinel carries them; the eval's
  near off-topic cases measure it, on the demo's 3b model too.

### Eval

- New cases in `eval/cases.toml`: two English questions about the Russian garden rules (from the
  measurement), with English `expect` values; and four near off-topic questions (two per
  language: toaster warranty, descaling a dishwasher, roses in winter, parking rules), which pass
  only as `not_found`.
- Before any code change: two runs of the new set (old + new cases) with the default local
  model, `qwen2.5:7b`. After: two runs again, and one run with `qwen2.5:3b` for the demo row.
  "No loss": no case that passed both runs before fails both runs after.
- README "Answer quality" gets the after table, the before numbers in a sentence, the 3b row
  updated, and the weak-spots paragraph rewritten to what remains.

## Calls made in writing this (the author can overturn any)

- The sentinel word `NOT_FOUND`, and holding back its prefix while streaming.
- A partial answer keeps its other paragraphs, labelled at best `partially_supported`; only an
  answer that is all sentinel is `not_found`. A model refusal keeps its provider and model.
- Numbers from the follow-up context are allowed in the answer; derived numbers are flagged.
- The threshold 0.42, with a margin of about 0.03 on each side on this small set.
- The note text "Not in the cited source: 70".
- The eval runs twice before and twice after on `qwen2.5:7b` (the default), plus once after on
  the demo's 3b.

## Left to the builder

- The exact number pattern and where the helpers live.
- How the frontend note is styled.
