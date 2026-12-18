"""Ask: retrieve the closest chunks, let the model answer from them, verify, store."""

import builtins
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fontes.application.ports.chunks import ChunkRepository, SearchHit
from fontes.application.ports.embeddings import Embedder
from fontes.application.ports.llm import LLMProvider
from fontes.application.ports.questions import QuestionRepository
from fontes.application.prompting import build_prompt, source_label
from fontes.application.verification import is_sentinel_prefix, strip_markers, verify
from fontes.domain.answers import Answer, AnswerLabel, Citation, Paragraph

NOT_FOUND_TEXT = "I could not find anything about this in your documents."


class QuestionNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class TokenEvent:
    """Provisional answer text, not verified yet."""

    text: str


@dataclass(frozen=True)
class VerdictEvent:
    """The verified, stored answer."""

    answer: Answer


AskEvent = TokenEvent | VerdictEvent


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AskService:
    def __init__(
        self,
        embedder: Embedder,
        chunks: ChunkRepository,
        llm: LLMProvider,
        questions: QuestionRepository,
        top_k: int,
        min_score: float,
        clock: Callable[[], datetime] = _utc_now,
        timer: Callable[[], float] = time.monotonic,
        follow_up_turns: int = 2,
    ) -> None:
        self._embedder = embedder
        self._chunks = chunks
        self._llm = llm
        self._questions = questions
        self._top_k = top_k
        self._min_score = min_score
        self._clock = clock
        self._timer = timer
        self._follow_up_turns = follow_up_turns

    @property
    def provider(self) -> str:
        return self._llm.provider

    @property
    def model(self) -> str:
        return self._llm.model

    async def earlier(self, follow_up_of: UUID) -> builtins.list[Answer]:
        """The turns a follow-up continues, oldest first: at most `follow_up_turns` lookups,
        whatever the stored links hold. Raises QuestionNotFoundError for an unknown parent."""
        parent = await self._questions.get(follow_up_of)
        if parent is None:
            raise QuestionNotFoundError("The earlier question was not found")
        chain: builtins.list[Answer] = []
        current: Answer | None = parent
        while current is not None and len(chain) < self._follow_up_turns:
            chain.append(current)
            if current.follow_up_of is None or len(chain) == self._follow_up_turns:
                break
            current = await self._questions.get(current.follow_up_of)
        return chain[::-1]

    async def ask(
        self,
        question: str,
        follow_up_of: UUID | None = None,
        earlier: Sequence[Answer] = (),
    ) -> AsyncIterator[AskEvent]:
        """Stream the answer, then its verdict. Nothing is stored if any step fails.

        A follow-up's earlier turns (from `earlier()`) steer retrieval and go into the prompt;
        the answer must still cite the sources retrieved for this turn."""
        started = self._timer()
        question = question.strip()
        query = "\n".join([*(a.question for a in earlier), question])
        (vector,) = await self._embedder.embed([query])
        hits = [
            h for h in await self._chunks.search(vector, self._top_k) if h.score >= self._min_score
        ]
        if not hits:
            # Nothing relevant: say so, and never let the model answer without sources.
            yield TokenEvent(NOT_FOUND_TEXT)
            answer = self._answer(
                question, NOT_FOUND_TEXT, AnswerLabel.NOT_FOUND, started, follow_up_of
            )
        else:
            prompt = build_prompt(question, hits, earlier)
            pieces: list[str] = []
            # The answer may be a bare refusal (NOT_FOUND): hold the text back while it could
            # still be one, so the sentinel is never shown. Once ruled out, stream as it comes.
            held = ""
            holding = True
            async for piece in self._llm.stream(prompt.system, prompt.user):
                pieces.append(piece)
                if not piece:
                    continue
                if not holding:
                    yield TokenEvent(piece)
                    continue
                held += piece
                if not is_sentinel_prefix(held):
                    holding = False
                    yield TokenEvent(held)
            # The source's label is part of what the model saw; so are the earlier turns (without
            # their markers, whose numbers meant other sources) and the question.
            sources = [f"{source_label(h)}\n{h.chunk.text}" for h in hits]
            context = "\n".join(
                [
                    *(a.question for a in earlier),
                    *(strip_markers(a.text) for a in earlier),
                    question,
                ]
            )
            verification = verify("".join(pieces), sources, context)
            refused = verification.label == AnswerLabel.NOT_FOUND
            if holding and held:
                # The verdict's text has no sentinel; a bare refusal shows NOT_FOUND_TEXT.
                yield TokenEvent(NOT_FOUND_TEXT if refused else verification.text)
            cited = sorted({n for p in verification.paragraphs for n in p.citations})
            answer = self._answer(
                question,
                NOT_FOUND_TEXT if refused else verification.text,
                verification.label,
                started,
                follow_up_of,
                paragraphs=verification.paragraphs,
                citations=tuple(_citation(n, hits[n - 1]) for n in cited),
                generated=True,
            )
        await self._questions.add(answer)
        yield VerdictEvent(answer)

    async def history(self, limit: int = 50) -> builtins.list[Answer]:
        return await self._questions.list(limit)

    async def get(self, id: UUID) -> Answer:
        answer = await self._questions.get(id)
        if answer is None:
            raise QuestionNotFoundError(f"Question {id} not found")
        return answer

    def _answer(
        self,
        question: str,
        text: str,
        label: AnswerLabel,
        started: float,
        follow_up_of: UUID | None,
        paragraphs: tuple[Paragraph, ...] = (),
        citations: tuple[Citation, ...] = (),
        generated: bool = False,
    ) -> Answer:
        return Answer(
            id=uuid4(),
            question=question,
            text=text,
            paragraphs=paragraphs,
            label=label,
            citations=citations,
            provider=self._llm.provider if generated else None,
            model=self._llm.model if generated else None,
            duration_ms=round((self._timer() - started) * 1000),
            created_at=self._clock(),
            follow_up_of=follow_up_of,
        )


def _citation(n: int, hit: SearchHit) -> Citation:
    return Citation(
        n=n,
        document_id=hit.document_id,
        document_title=hit.document_title,
        location=hit.chunk.location_label(hit.total_chunks),
        url=hit.document_url,
        excerpt=hit.chunk.text,
    )
