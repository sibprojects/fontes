"""The prompt that asks a model to answer only from numbered sources, citing them as [n]."""

from collections.abc import Sequence
from dataclasses import dataclass

from fontes.application.ports.chunks import SearchHit
from fontes.application.verification import SENTINEL, strip_markers
from fontes.domain.answers import Answer

SYSTEM = f"""You answer questions using only the numbered sources you are given.

Rules:
- Use only facts stated in the sources. Do not use outside knowledge.
- Cite the source of each statement with its number in square brackets, like [1] or [2][3].
- Put at least one [n] marker in every paragraph and in every list item.
- Use only the numbers of the sources listed below.
- If the sources do not answer the question, reply with exactly {SENTINEL} and nothing else.
- Answer in the language of the question.
- If the question has no clear language (only names, numbers or codes), answer in the language of the sources.
- Write plain paragraphs or lists. Do not use headings."""  # noqa: E501 (one rule per line)


# Added to SYSTEM only for a follow-up, so a standalone question's prompt stays as it was.
FOLLOW_UP_RULE = (
    "- The earlier conversation only shows what the question refers to; "
    "take facts from the sources only."
)
# An earlier answer is context, not a source: keep it short.
EARLIER_ANSWER_MAX_CHARS = 1500


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str


def build_prompt(
    question: str, hits: Sequence[SearchHit], earlier: Sequence[Answer] = ()
) -> Prompt:
    """`earlier`: the turns a follow-up continues, oldest first. Their markers are dropped,
    because their numbers referred to other sources."""
    sources = "\n\n".join(_source(n, hit) for n, hit in enumerate(hits, start=1))
    user = f"Sources:\n\n{sources}\n\nQuestion: {question}"
    if not earlier:
        return Prompt(SYSTEM, user)
    turns = "\n\n".join(f"Q: {a.question}\nA: {_earlier_answer(a.text)}" for a in earlier)
    return Prompt(f"{SYSTEM}\n{FOLLOW_UP_RULE}", f"Earlier conversation:\n\n{turns}\n\n{user}")


def _earlier_answer(text: str) -> str:
    text = strip_markers(text).strip()
    if len(text) > EARLIER_ANSWER_MAX_CHARS:
        return text[:EARLIER_ANSWER_MAX_CHARS] + "…"
    return text


def source_label(hit: SearchHit) -> str:
    """What names a source in the prompt: title, location and URL (without its number)."""
    label = f"{hit.document_title} — {hit.chunk.location_label(hit.total_chunks)}"
    if hit.document_url:
        label += f" ({hit.document_url})"
    return label


def _source(n: int, hit: SearchHit) -> str:
    return f"[{n}] {source_label(hit)}\n{hit.chunk.text}"
