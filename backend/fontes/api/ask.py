import logging
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from fontes.api import sse
from fontes.api.demo import DAILY_CAP, client_ip, refuse_shared_history
from fontes.api.schemas import AnswerOut, AskIn, CitationOut, ParagraphOut, QuestionSummaryOut
from fontes.application.asking import AskService, QuestionNotFoundError, TokenEvent
from fontes.domain.answers import Answer

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ask"])

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _service(request: Request) -> AskService:
    service: AskService = request.app.state.ask
    return service


@router.post(
    "/ask",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "token* → verdict"}},
)
async def ask(body: AskIn, request: Request) -> StreamingResponse:
    question = body.question.strip()
    limit: int = request.app.state.question_max_chars
    if not question:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The question is empty")
    if len(question) > limit:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The question is longer than {limit} characters",
        )
    demo: bool = request.app.state.demo
    if demo:
        refusal = request.app.state.limiter.check(client_ip(request))
        if refusal is not None:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, refusal)
    service = _service(request)
    earlier: list[Answer] = []
    if body.follow_up_of is not None:
        # Checked before the stream starts, so an unknown id is a plain 422.
        try:
            earlier = await service.earlier(body.follow_up_of)
        except QuestionNotFoundError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if demo and not await request.app.state.quota.reserve(request.app.state.today()):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, DAILY_CAP)
    return StreamingResponse(
        _events(service, question, body.follow_up_of, earlier),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


async def _events(
    service: AskService, question: str, follow_up_of: UUID | None, earlier: list[Answer]
) -> AsyncIterator[str]:
    # The response has already started, so a failure can only be reported as an event.
    try:
        async for item in service.ask(question, follow_up_of, earlier):
            if isinstance(item, TokenEvent):
                yield sse.event("token", {"text": item.text})
            else:
                answer = item.answer
                yield sse.event(
                    "verdict",
                    {
                        "question_id": str(answer.id),
                        "label": answer.label.value,
                        "paragraphs": [
                            ParagraphOut.from_domain(p).model_dump(mode="json")
                            for p in answer.paragraphs
                        ],
                        "citations": [
                            CitationOut.from_domain(c).model_dump(mode="json")
                            for c in answer.citations
                        ],
                    },
                )
    except Exception as exc:
        logger.exception("Answering a question failed")
        yield sse.event("error", {"detail": str(exc) or type(exc).__name__})


@router.get("/questions", dependencies=[Depends(refuse_shared_history)])
async def list_questions(request: Request) -> list[QuestionSummaryOut]:
    return [QuestionSummaryOut.from_domain(a) for a in await _service(request).history()]


@router.get("/questions/{question_id}")
async def get_question(question_id: UUID, request: Request) -> AnswerOut:
    return AnswerOut.from_domain(await _service(request).get(question_id))
