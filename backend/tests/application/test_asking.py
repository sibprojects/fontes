from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from fontes.application.asking import (
    NOT_FOUND_TEXT,
    AskEvent,
    AskService,
    QuestionNotFoundError,
    TokenEvent,
    VerdictEvent,
)
from fontes.domain.answers import Answer, AnswerLabel, Citation
from fontes.domain.chunks import Chunk
from fontes.domain.documents import Document, DocumentStatus
from tests.fakes import (
    FakeEmbedder,
    FakeLLM,
    InMemoryChunkRepository,
    InMemoryDocumentRepository,
    InMemoryQuestionRepository,
)

NOW = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
CHUNKS = ["The answer ", "is X [1].\n\nAlso Y [5]."]


class World:
    def __init__(self, llm: FakeLLM | None = None, min_score: float = 0.0) -> None:
        self.docs = InMemoryDocumentRepository()
        self.chunks = InMemoryChunkRepository(self.docs)
        self.questions = InMemoryQuestionRepository()
        self.llm = llm or FakeLLM(CHUNKS)
        self.embedder = FakeEmbedder()
        ticks = iter([0.0, 1.5])
        self.service = AskService(
            self.embedder,
            self.chunks,
            self.llm,
            self.questions,
            top_k=6,
            min_score=min_score,
            clock=lambda: NOW,
            timer=lambda: next(ticks),
        )

    async def add_ready(
        self, title: str = "guide.md", text: str = "X is the answer."
    ) -> tuple[Document, Chunk]:
        doc = Document.from_upload(title, f"hash-{uuid4()}", now=NOW)
        await self.docs.add(doc)
        await self.docs.set_status(doc.id, DocumentStatus.READY)
        chunk = Chunk(0, text, section="Install")
        await self.chunks.replace(doc.id, [chunk], await self.embedder.embed([chunk.text]))
        return doc, chunk


async def _collect(events: AsyncIterator[AskEvent]) -> list[AskEvent]:
    return [event async for event in events]


def _verdict(events: list[AskEvent]) -> Answer:
    last = events[-1]
    assert isinstance(last, VerdictEvent)
    return last.answer


async def test_no_hits_skips_llm() -> None:
    world = World()
    events = await _collect(world.service.ask("What is X?"))
    assert events[0] == TokenEvent(NOT_FOUND_TEXT)
    answer = _verdict(events)
    assert len(events) == 2
    assert answer.label == AnswerLabel.NOT_FOUND
    assert answer.text == NOT_FOUND_TEXT
    assert (answer.paragraphs, answer.citations) == ((), ())
    assert (answer.provider, answer.model) == (None, None)
    assert world.llm.calls == []
    assert await world.questions.list(10) == [answer]


async def test_hits_below_threshold_skip_llm() -> None:
    world = World(min_score=1.01)
    await world.add_ready()
    answer = _verdict(await _collect(world.service.ask("What is X?")))
    assert answer.label == AnswerLabel.NOT_FOUND
    assert world.llm.calls == []


async def test_tokens_streamed_then_verdict() -> None:
    world = World()
    await world.add_ready()
    events = await _collect(world.service.ask("What is X?"))
    assert [type(e) for e in events] == [TokenEvent, TokenEvent, VerdictEvent]
    assert [e.text for e in events if isinstance(e, TokenEvent)] == CHUNKS
    ((system, user),) = world.llm.calls
    assert "[1] guide.md — Install" in user
    assert user.rstrip().endswith("What is X?")


async def test_verdict_verifies_and_resolves_citations() -> None:
    world = World()
    doc, chunk = await world.add_ready()
    answer = _verdict(await _collect(world.service.ask("What is X?")))
    assert answer.text == "The answer is X [1].\n\nAlso Y."
    assert answer.label == AnswerLabel.PARTIALLY_SUPPORTED
    assert answer.citations == (Citation(1, doc.id, doc.title, "Install", None, chunk.text),)


async def test_answer_stored_with_provider_model_timing() -> None:
    world = World()
    await world.add_ready()
    answer = _verdict(await _collect(world.service.ask("  What is X?  ")))
    assert await world.questions.get(answer.id) == answer
    assert answer.question == "What is X?"
    assert (answer.provider, answer.model) == ("fake", "fake-1")
    assert answer.duration_ms == 1500
    assert answer.created_at == NOW


async def test_llm_failure_stores_nothing() -> None:
    world = World(FakeLLM(["part"], fail=ConnectionError("Cannot reach Ollama"), fail_after=1))
    await world.add_ready()
    seen: list[AskEvent] = []
    with pytest.raises(ConnectionError, match="Cannot reach Ollama"):
        async for event in world.service.ask("What is X?"):
            seen.append(event)
    assert seen == [TokenEvent("part")]
    assert await world.service.history() == []


async def test_embedder_failure_stores_nothing() -> None:
    world = World()
    world.embedder.fail = ConnectionError("Cannot reach Ollama")
    with pytest.raises(ConnectionError):
        await _collect(world.service.ask("What is X?"))
    assert await world.service.history() == []


async def test_history_and_get() -> None:
    world = World()
    answer = _verdict(await _collect(world.service.ask("What is X?")))
    assert await world.service.history() == [answer]
    assert await world.service.get(answer.id) == answer


async def test_get_unknown_raises() -> None:
    with pytest.raises(QuestionNotFoundError):
        await World().service.get(uuid4())


def _stored(question: str, follow_up_of: Answer | None = None, text: str = "Answer [1].") -> Answer:
    return Answer(
        id=uuid4(),
        question=question,
        text=text,
        paragraphs=(),
        label=AnswerLabel.SUPPORTED,
        citations=(),
        provider="fake",
        model="fake-1",
        duration_ms=1,
        created_at=NOW,
        follow_up_of=None if follow_up_of is None else follow_up_of.id,
    )


async def test_follow_up_embeds_earlier_questions() -> None:
    world = World()
    await world.add_ready()
    parent = _stored("Oolong temperature?")
    await world.questions.add(parent)
    earlier = await world.service.earlier(parent.id)
    world.embedder.calls.clear()
    await _collect(world.service.ask("And green tea?", parent.id, earlier))
    assert world.embedder.calls == [["Oolong temperature?\nAnd green tea?"]]
    assert "Earlier conversation:" in world.llm.calls[0][1]


async def test_follow_up_is_stored_with_its_parent() -> None:
    world = World()
    await world.add_ready()
    parent = _stored("Oolong temperature?")
    await world.questions.add(parent)
    answer = _verdict(
        await _collect(
            world.service.ask("And green tea?", parent.id, await world.service.earlier(parent.id))
        )
    )
    assert answer.follow_up_of == parent.id
    assert (await world.questions.get(answer.id) or answer).follow_up_of == parent.id


async def test_a_standalone_question_has_no_parent() -> None:
    world = World()
    await world.add_ready()
    assert _verdict(await _collect(world.service.ask("What is X?"))).follow_up_of is None


async def test_earlier_walks_at_most_n_turns() -> None:
    world = World()
    a = _stored("a?")
    b = _stored("b?", a)
    c = _stored("c?", b)
    d = _stored("d?", c)
    for answer in (a, b, c, d):
        await world.questions.add(answer)
    assert [x.question for x in await world.service.earlier(d.id)] == ["c?", "d?"]
    assert [x.question for x in await world.service.earlier(a.id)] == ["a?"]


async def test_earlier_stops_on_a_cycle() -> None:
    world = World()
    x = _stored("x?")
    looped = Answer(**{**x.__dict__, "follow_up_of": x.id})
    await world.questions.add(looped)
    assert [a.question for a in await world.service.earlier(x.id)] == ["x?", "x?"]


async def test_earlier_skips_a_deleted_link() -> None:
    world = World()
    orphan = _stored("b?", _stored("gone?"))
    await world.questions.add(orphan)
    assert [a.question for a in await world.service.earlier(orphan.id)] == ["b?"]


async def test_earlier_unknown_raises() -> None:
    world = World()
    with pytest.raises(QuestionNotFoundError, match="The earlier question was not found"):
        await world.service.earlier(uuid4())


async def test_zero_turns_links_but_adds_nothing() -> None:
    world = World()
    world.service = AskService(
        world.embedder,
        world.chunks,
        world.llm,
        world.questions,
        top_k=6,
        min_score=0.0,
        follow_up_turns=0,
    )
    await world.add_ready()
    parent = _stored("Oolong temperature?")
    await world.questions.add(parent)
    earlier = await world.service.earlier(parent.id)
    assert earlier == []
    world.embedder.calls.clear()
    answer = _verdict(await _collect(world.service.ask("And green tea?", parent.id, earlier)))
    assert world.embedder.calls == [["And green tea?"]]
    assert "Earlier conversation:" not in world.llm.calls[0][1]
    assert answer.follow_up_of == parent.id


async def test_zero_turns_still_checks_the_parent() -> None:
    world = World()
    world.service = AskService(
        world.embedder,
        world.chunks,
        world.llm,
        world.questions,
        top_k=6,
        min_score=0.0,
        follow_up_turns=0,
    )
    with pytest.raises(QuestionNotFoundError):
        await world.service.earlier(uuid4())


async def test_a_not_found_parent_is_still_an_earlier_turn() -> None:
    world = World()
    await world.add_ready()
    parent = Answer(
        **{**_stored("Oolong?", text=NOT_FOUND_TEXT).__dict__, "label": AnswerLabel.NOT_FOUND}
    )
    await world.questions.add(parent)
    earlier = await world.service.earlier(parent.id)
    assert earlier == [parent]
    await _collect(world.service.ask("And green tea?", parent.id, earlier))
    assert f"Q: Oolong?\nA: {NOT_FOUND_TEXT}" in world.llm.calls[0][1]


async def test_a_cycle_costs_exactly_n_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    world = World()
    world.service = AskService(
        world.embedder,
        world.chunks,
        world.llm,
        world.questions,
        top_k=6,
        min_score=0.0,
        follow_up_turns=5,
    )
    x = _stored("x?")
    await world.questions.add(Answer(**{**x.__dict__, "follow_up_of": x.id}))
    lookups: list[object] = []
    real_get = world.questions.get

    async def counting_get(question_id: UUID) -> Answer | None:
        lookups.append(question_id)
        return await real_get(question_id)

    monkeypatch.setattr(world.questions, "get", counting_get)
    assert len(await world.service.earlier(x.id)) == 5
    assert len(lookups) == 5


async def test_a_number_the_source_lacks_makes_the_paragraph_unsupported() -> None:
    world = World(FakeLLM(["Oolong needs 70 °C [1]."]))
    await world.add_ready(text="Oolong: 90 °C.")
    answer = _verdict(await _collect(world.service.ask("How hot for oolong?")))
    assert answer.label == AnswerLabel.UNSUPPORTED
    (paragraph,) = answer.paragraphs
    assert paragraph.unmatched == ("70",)
    assert await world.questions.get(answer.id) == answer


async def test_the_title_of_the_source_counts_for_numbers() -> None:
    world = World(FakeLLM(["The 2025 rules apply [1]."]))
    await world.add_ready(title="rules-2025.md")
    answer = _verdict(await _collect(world.service.ask("What rules?")))
    assert answer.label == AnswerLabel.SUPPORTED


async def test_a_follow_up_may_echo_numbers_of_the_earlier_turns() -> None:
    world = World(FakeLLM(["In 2025 it is X [1]."]))
    await world.add_ready()
    parent = _stored("What was the rule in 2025?", text="The rule of 2025 is Y.")
    await world.questions.add(parent)
    earlier = await world.service.earlier(parent.id)
    answer = _verdict(await _collect(world.service.ask("And X?", parent.id, earlier)))
    assert answer.label == AnswerLabel.SUPPORTED
    assert answer.paragraphs[0].unmatched == ()


async def test_a_follow_up_does_not_launder_numbers_through_earlier_markers() -> None:
    world = World(FakeLLM(["It takes 3 minutes [1]."]))
    await world.add_ready()
    parent = _stored("How long?", text="It takes a while [3].")
    await world.questions.add(parent)
    earlier = await world.service.earlier(parent.id)
    answer = _verdict(await _collect(world.service.ask("And X?", parent.id, earlier)))
    assert answer.label == AnswerLabel.UNSUPPORTED
    assert answer.paragraphs[0].unmatched == ("3",)


async def test_the_page_label_the_model_saw_counts_for_numbers() -> None:
    world = World(FakeLLM(["It is on page 4 [1]."]))
    doc = Document.from_upload("manual.pdf", "hash-pdf", now=NOW)
    await world.docs.add(doc)
    await world.docs.set_status(doc.id, DocumentStatus.READY)
    chunk = Chunk(0, "X is the answer.", page_start=4, page_end=4)
    await world.chunks.replace(doc.id, [chunk], await world.embedder.embed([chunk.text]))
    answer = _verdict(await _collect(world.service.ask("Where is X?")))
    assert answer.label == AnswerLabel.SUPPORTED
    assert answer.paragraphs[0].unmatched == ()


async def _ask_pieces(pieces: list[str], text: str = "X is the answer.") -> list[AskEvent]:
    world = World(FakeLLM(pieces))
    await world.add_ready(text=text)
    return await _collect(world.service.ask("What is X?"))


def _tokens(events: list[AskEvent]) -> list[TokenEvent]:
    return [e for e in events if isinstance(e, TokenEvent)]


@pytest.mark.parametrize("pieces", [["NOT", "_FO", "UND [1]"], ["[1] ", "NOT_FOUND"]])
async def test_sentinel_refusal_is_stored_as_not_found(pieces: list[str]) -> None:
    events = await _ask_pieces(pieces)
    assert _tokens(events) == [TokenEvent(NOT_FOUND_TEXT)]
    answer = _verdict(events)
    assert answer.label == AnswerLabel.NOT_FOUND
    assert answer.text == NOT_FOUND_TEXT
    assert (answer.paragraphs, answer.citations) == ((), ())
    assert (answer.provider, answer.model) == ("fake", "fake-1")


@pytest.mark.parametrize("pieces", [["No", "te: 90 [1]."], ["Not", " all ", "of it [1]."]])
async def test_text_that_only_starts_like_the_sentinel_streams_unchanged(
    pieces: list[str],
) -> None:
    events = await _ask_pieces(pieces, text="90 and all of it")
    assert "".join(t.text for t in _tokens(events)) == "".join(pieces)


async def test_streaming_starts_once_the_sentinel_is_ruled_out() -> None:
    events = await _ask_pieces(["The", " kettle [1]."])
    assert _tokens(events)[0] == TokenEvent("The")


async def test_empty_pieces_make_no_empty_tokens() -> None:
    events = await _ask_pieces(["", "The", "", " kettle [1]."])
    assert [t.text for t in _tokens(events)] == ["The", " kettle [1]."]


async def test_partial_refusal_streams_the_rest() -> None:
    events = await _ask_pieces(["NOT_FOUND", "\n\nA 90 [1]."], text="It is 90.")
    assert "".join(t.text for t in _tokens(events)) == "A 90 [1]."
    assert _verdict(events).label == AnswerLabel.PARTIALLY_SUPPORTED
