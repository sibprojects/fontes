from datetime import UTC, datetime
from uuid import uuid4

from fontes.application.ports.chunks import SearchHit
from fontes.application.prompting import (
    EARLIER_ANSWER_MAX_CHARS,
    FOLLOW_UP_RULE,
    SYSTEM,
    build_prompt,
)
from fontes.domain.answers import Answer, AnswerLabel
from fontes.domain.chunks import Chunk


def _hit(title: str, chunk: Chunk, url: str | None = None) -> SearchHit:
    return SearchHit(uuid4(), title, url, chunk, total_chunks=4, score=0.8)


def test_sources_numbered_from_one_in_order() -> None:
    prompt = build_prompt(
        "Q?",
        [
            _hit("a.pdf", Chunk(0, "alpha text", 3, 3)),
            _hit("b.md", Chunk(1, "beta text", section="Install")),
        ],
    )
    first = prompt.user.index("[1] a.pdf — p. 3")
    second = prompt.user.index("[2] b.md — Install")
    assert first < prompt.user.index("alpha text") < second < prompt.user.index("beta text")


def test_url_source_shows_link() -> None:
    url = "https://x.test/page"
    prompt = build_prompt("Q?", [_hit(url, Chunk(0, "t", section="Intro"), url=url)])
    assert f"[1] {url} — Intro ({url})" in prompt.user


def test_position_label_uses_total() -> None:
    prompt = build_prompt("Q?", [_hit("c.html", Chunk(2, "t"))])
    assert "[1] c.html — part 3 of 4" in prompt.user


def test_question_is_last() -> None:
    question = "Как это работает?"
    prompt = build_prompt(question, [_hit("a.pdf", Chunk(0, "t", 1, 1))])
    assert prompt.user.rstrip().endswith(question)


def test_system_demands_markers_per_paragraph() -> None:
    system = build_prompt("Q?", [_hit("a.pdf", Chunk(0, "t", 1, 1))]).system
    assert "[n]" in system
    assert "every paragraph" in system
    assert "language of the question" in system


def test_unclear_language_falls_back_to_the_sources() -> None:
    system = build_prompt("Q", []).system
    assert "Answer in the language of the question." in system
    assert (
        "If the question has no clear language (only names, numbers or codes), "
        "answer in the language of the sources." in system
    )


def _earlier(question: str, text: str) -> Answer:
    return Answer(
        id=uuid4(),
        question=question,
        text=text,
        paragraphs=(),
        label=AnswerLabel.SUPPORTED,
        citations=(),
        provider=None,
        model=None,
        duration_ms=0,
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
    )


HIT = _hit("kettle.md", Chunk(0, "Green tea: 70 °C.", section="Presets"))


def test_earlier_turns_come_before_the_sources_without_markers() -> None:
    prompt = build_prompt(
        "And green tea?", [HIT], [_earlier("Oolong temperature?", "Use 90 °C [1][2].")]
    )
    user = prompt.user
    assert user.startswith("Earlier conversation:\n\nQ: Oolong temperature?\nA: Use 90 °C.\n\n")
    assert user.index("Earlier conversation:") < user.index("Sources:")
    assert "[2]" not in user
    assert FOLLOW_UP_RULE in prompt.system
    assert FOLLOW_UP_RULE == (
        "- The earlier conversation only shows what the question refers to; "
        "take facts from the sources only."
    )


def test_a_long_earlier_answer_is_cut() -> None:
    prompt = build_prompt("Q?", [HIT], [_earlier("P?", "a" * 3000)])
    assert f"A: {'a' * EARLIER_ANSWER_MAX_CHARS}…\n" in prompt.user
    assert "a" * (EARLIER_ANSWER_MAX_CHARS + 1) not in prompt.user
    assert EARLIER_ANSWER_MAX_CHARS == 1500


def test_without_earlier_turns_the_prompt_is_unchanged() -> None:
    prompt = build_prompt("Q?", [HIT])
    assert prompt.system == SYSTEM
    assert prompt.user.startswith("Sources:\n\n[1] kettle.md — Presets\n")


def test_system_asks_for_the_sentinel_on_a_refusal() -> None:
    rule = (
        "- If the sources do not answer the question, "
        "reply with exactly NOT_FOUND and nothing else."
    )
    assert rule in SYSTEM
    assert "say so plainly" not in SYSTEM
