"""Citation verification: is every paragraph of an answer backed by a real source?"""

import itertools
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation

from fontes.domain.answers import AnswerLabel, Paragraph

_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# The whitespace before a marker is matched too, so that a removed marker leaves no gap.
# Only spaces and tabs: a marker at the start of a line must not join it to the line above.
# A `[` right after a word character or `)` is an index (`a[2]`, `f(x)[1]`), not a marker;
# `]` is allowed, so `[1][2]` still counts. Fullwidth brackets (`【1】`, `［1］`), which some
# models write, are never indexes; `\d` also matches fullwidth digits, and `int()` reads them.
_MARKER = re.compile(r"([ \t]*)(?:(?<![\w)])\[|[［【])\s*(\d+(?:\s*[,，]\s*\d+)*)\s*[\]］】]")
_SEPARATOR = re.compile(r"\s*[,，]\s*")
_FENCE = "```"
# A sentence ends inside a would-be lead-in: then it holds a claim of its own.
_SENTENCE_END = re.compile(r"[.!?]\s|[。！？]")
# Code is quoted, never cited: fenced blocks (an unclosed fence runs to the end) and inline spans.
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
# A number: digits with an optional decimal part (`0.5`, `0,5`); groups of three digits may be
# separated by a space or a no-break space (`4 800`). A group must not run into more digits, so
# `2025 100` is two numbers.
_SPACE = "[ \u00a0\u202f]"
# Two or more comma groups (`1,000,000`) can only be thousands separators: one number.
_COMMA_GROUPS = r"\d{1,3}(?:,\d{3}){2,}(?!\d)(?:\.\d+)?"
_NUMBER = re.compile(
    rf"{_COMMA_GROUPS}|\d{{1,3}}(?:{_SPACE}\d{{3}}(?!\d))+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
)
_MANY_COMMA_GROUPS = re.compile(_COMMA_GROUPS)
_THOUSANDS_COMMAS = re.compile(r"\d{1,3}(?:,\d{3})")


SENTINEL = "NOT_FOUND"
# What a model writes instead of an answer: the sentinel (a space or hyphen may stand for the
# underscore, any case) after `[n]` markers, `*`, `_` and whitespace, not run into a longer word.
_SENTINEL_WORD = r"NOT[ _-]FOUND"
# What may stand before it: whitespace, emphasis, a quote or backtick, a quote block `>`, a list
# bullet or number. A closing quote or backtick after it is not a word character, so it is fine.
_SENTINEL_LEAD = r"[\s*_`\"'«»>+-]|\d+[.)]"
_SENTINEL_PARAGRAPH = re.compile(rf"(?:{_SENTINEL_LEAD}|\[\d+\])*{_SENTINEL_WORD}(?![^\W_])", re.I)
_SENTINEL_PREFIX_LEAD = re.compile(rf"^(?:{_SENTINEL_LEAD}|\[\s*\d+(?:\s*[,，]\s*\d+)*\s*\])+")
_UNFINISHED_MARKER = re.compile(r"\[[\d\s,，]*$")


@dataclass(frozen=True)
class Verification:
    text: str
    paragraphs: tuple[Paragraph, ...]
    label: AnswerLabel


def strip_markers(text: str) -> str:
    """The text without its [n] markers, for reusing an answer where its numbers mean nothing."""
    return _MARKER.sub("", text)


def is_sentinel_prefix(text: str) -> bool:
    """Whether `text` may still turn out to be a refusal: after the leading characters a refusal
    may carry (whitespace, `*`, `_`, quotes, backticks, `>`, a list bullet or number, `[n]`) it is
    a prefix of the sentinel, starts with the whole sentinel, or is an
    unfinished marker (`[`, `[1`, `[1,`)."""
    rest = _SENTINEL_PREFIX_LEAD.sub("", text, count=1)
    if _UNFINISHED_MARKER.match(rest):
        return True
    body = rest.upper().replace(" ", "_").replace("-", "_")
    return body.startswith(SENTINEL) or SENTINEL.startswith(body)


def verify(text: str, sources: Sequence[str], context: str = "") -> Verification:
    """Check each paragraph for `[n]` markers that name one of the `sources`.

    Invalid markers are removed from the text. A paragraph is supported if it keeps at least
    one valid marker. An answer with no paragraphs at all is unsupported. Brackets inside code
    (inline or fenced) and indexes such as `a[2]` are left alone: they are not markers.
    Fullwidth markers such as `【1】` count too and are rewritten as `[1]`.
    A lead-in line ending in `:` right before a list takes the citations of that list.
    A cited paragraph is also checked for numbers: each must appear in one of its cited
    sources or in `context` (the follow-up conversation), else it is listed in `unmatched`
    and the paragraph is not supported.
    """
    source_count = len(sources)
    cleaned = [
        (paragraph, is_item)
        for raw, is_item in _split(text.replace("\r\n", "\n"))
        if (paragraph := _clean(raw, source_count)).text
    ]
    kept = [(p, is_item) for p, is_item in cleaned if not _SENTINEL_PARAGRAPH.match(p.text)]
    refused = len(kept) < len(cleaned)
    if refused and not kept:
        return Verification("", (), AnswerLabel.NOT_FOUND)
    paragraphs = _check_numbers(_lend_to_lead_ins(kept), sources, context)
    supported = [p.supported for p in paragraphs]
    if supported and all(supported):
        # A refusal next to the rest: the answer is not whole.
        label = AnswerLabel.PARTIALLY_SUPPORTED if refused else AnswerLabel.SUPPORTED
    elif any(supported):
        label = AnswerLabel.PARTIALLY_SUPPORTED
    else:
        label = AnswerLabel.UNSUPPORTED
    return Verification("\n\n".join(p.text for p in paragraphs), paragraphs, label)


def _lend_to_lead_ins(cleaned: list[tuple[Paragraph, bool]]) -> tuple[Paragraph, ...]:
    """A paragraph that is not a list item, cites nothing and ends with `:` ("Here is how:")
    introduces the list right after it, and takes the citations of that run of items."""
    result: list[Paragraph] = []
    for i, (paragraph, is_item) in enumerate(cleaned):
        if not is_item and not paragraph.citations and _is_lead_in(paragraph.text):
            cited: list[int] = []
            for item, _ in itertools.takewhile(lambda p: p[1], cleaned[i + 1 :]):
                cited.extend(n for n in item.citations if n not in cited)
            paragraph = Paragraph(paragraph.text, tuple(cited))
        result.append(paragraph)
    return tuple(result)


def _check_numbers(
    paragraphs: Iterable[Paragraph], sources: Sequence[str], context: str
) -> tuple[Paragraph, ...]:
    known_in_context = _readings(context)
    known_in_source = [_readings(source) for source in sources]
    checked: list[Paragraph] = []
    for paragraph in paragraphs:
        if paragraph.citations:
            known = known_in_context.union(*(known_in_source[n - 1] for n in paragraph.citations))
            unmatched = tuple(
                dict.fromkeys(
                    token
                    for token in _tokens(_checked_part(paragraph.text))
                    if known.isdisjoint(_token_readings(token))
                )
            )
            paragraph = replace(paragraph, unmatched=unmatched)
        checked.append(paragraph)
    return tuple(checked)


def _checked_part(text: str) -> str:
    """The text without code, its own [n] markers and a list item's numbering."""
    return _LIST_ITEM.sub("", _MARKER.sub("", _CODE.sub(" ", text)), count=1)


def _tokens(text: str) -> list[str]:
    return [match.group() for match in _NUMBER.finditer(text)]


def _readings(text: str) -> set[Decimal]:
    return {reading for token in _tokens(text) for reading in _token_readings(token)}


def _token_readings(token: str) -> set[Decimal]:
    """The values a number token may stand for: group spaces are dropped and a comma is a
    decimal point, except in `4,800`, which may also be the integer 4800."""
    digits = re.sub(_SPACE, "", token)
    if _MANY_COMMA_GROUPS.fullmatch(digits):
        candidates = [digits.replace(",", "")]
    else:
        candidates = [digits.replace(",", ".")]
        if _THOUSANDS_COMMAS.fullmatch(digits):
            candidates.append(digits.replace(",", ""))
    readings: set[Decimal] = set()
    for candidate in candidates:
        try:
            readings.add(Decimal(candidate).normalize())
        except InvalidOperation:  # pragma: no cover - the pattern only admits digits
            continue
    return readings


def _is_lead_in(text: str) -> bool:
    """A bare introduction: one line, one sentence, ending in a colon (`**Steps:**` and the
    fullwidth `：` too). A claim before it ("It holds 9 litres. Here is how:") is not lent."""
    body = text.rstrip("*_ \t")
    return "\n" not in body and body.endswith((":", "：")) and not _SENTENCE_END.search(body)


def _split(text: str) -> list[tuple[str, bool]]:
    """Blocks are separated by blank lines; inside a block, each list item stands alone.

    A fenced code block belongs to the paragraph it starts in: blank lines and list-like
    lines inside it split nothing. Each paragraph comes with whether it is a list item.
    """
    paragraphs: list[tuple[str, bool]] = []
    current: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if line.strip().startswith(_FENCE):
            in_fence = not in_fence
        elif not in_fence:
            if not line.strip():
                if current:
                    paragraphs.append(_block(current))
                    current = []
                continue
            if _LIST_ITEM.match(line) and current:
                paragraphs.append(_block(current))
                current = []
        current.append(line)
    if current:
        paragraphs.append(_block(current))
    return paragraphs


def _block(lines: list[str]) -> tuple[str, bool]:
    # A paragraph is a list item when it starts with a marker; a fence line never does.
    return "\n".join(lines), bool(_LIST_ITEM.match(lines[0]))


def _clean(raw: str, source_count: int) -> Paragraph:
    cited: list[int] = []

    def rewrite(match: re.Match[str]) -> str:
        numbers = [int(n) for n in _SEPARATOR.split(match.group(2))]
        valid = list(dict.fromkeys(n for n in numbers if 1 <= n <= source_count))
        if not valid:
            return ""
        cited.extend(n for n in valid if n not in cited)
        return match.group(1) + "".join(f"[{n}]" for n in valid)

    pieces: list[str] = []
    start = 0
    for code in _CODE.finditer(raw):
        pieces.append(_MARKER.sub(rewrite, raw[start : code.start()]))
        pieces.append(code.group())
        start = code.end()
    pieces.append(_MARKER.sub(rewrite, raw[start:]))
    return Paragraph("".join(pieces).strip(), tuple(cited))
