from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from fontes.api import health
from fontes.api.ask import router as ask_router
from fontes.api.config import router as config_router
from fontes.api.demo import VisitorLimiter
from fontes.api.documents import router as documents_router
from fontes.api.limits import MULTIPART_OVERHEAD_BYTES, BodySizeLimit, ask_body_max_bytes
from fontes.application.asking import AskService, QuestionNotFoundError
from fontes.application.documents import (
    DocumentNotFoundError,
    DocumentNotRetryableError,
    DocumentService,
    EmptyFileError,
    FileTooLargeError,
)
from fontes.application.ports.health import HealthCheck
from fontes.application.ports.quota import DailyQuota
from fontes.domain.documents import DocumentError, InvalidUrlError, UnsupportedSourceError

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def _utc_today() -> date:
    return datetime.now(UTC).date()


# Most specific first: the first matching class decides the status code.
_ERROR_STATUS: list[tuple[type[Exception], int]] = [
    (DocumentNotFoundError, status.HTTP_404_NOT_FOUND),
    (QuestionNotFoundError, status.HTTP_404_NOT_FOUND),
    (EmptyFileError, status.HTTP_400_BAD_REQUEST),
    (DocumentNotRetryableError, status.HTTP_409_CONFLICT),
    (FileTooLargeError, status.HTTP_413_CONTENT_TOO_LARGE),
    (UnsupportedSourceError, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE),
    (InvalidUrlError, status.HTTP_422_UNPROCESSABLE_CONTENT),
    (DocumentError, status.HTTP_400_BAD_REQUEST),
]


async def _error_response(_: Request, exc: Exception) -> JSONResponse:
    code = next(code for cls, code in _ERROR_STATUS if isinstance(exc, cls))
    return JSONResponse({"detail": str(exc)}, status_code=code)


async def _validation_error_response(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    messages = []
    for error in exc.errors():
        loc = tuple(error["loc"])
        if loc and loc[0] == "body":
            loc = loc[1:]
        where = ".".join(str(part) for part in loc)
        messages.append(f"{where}: {error['msg']}" if where else str(error["msg"]))
    return JSONResponse(
        {"detail": "; ".join(messages)}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
    )


def create_app(
    checks: Sequence[HealthCheck],
    health_timeout: float,
    documents: DocumentService,
    max_upload_bytes: int,
    max_attempts: int,
    ask: AskService,
    question_max_chars: int,
    lifespan: Lifespan | None = None,
    demo: bool = False,
    limiter: VisitorLimiter | None = None,
    quota: DailyQuota | None = None,
    today: Callable[[], date] = _utc_today,
) -> FastAPI:
    app = FastAPI(title="Fontes", lifespan=lifespan)
    app.state.health_checks = list(checks)
    app.state.health_timeout = health_timeout
    app.state.documents = documents
    app.state.max_upload_bytes = max_upload_bytes
    app.state.max_attempts = max_attempts
    app.state.ask = ask
    app.state.question_max_chars = question_max_chars
    app.state.demo = demo
    app.state.limiter = limiter
    app.state.quota = quota
    app.state.today = today
    for exc_class in (DocumentNotFoundError, QuestionNotFoundError, DocumentError):
        app.add_exception_handler(exc_class, _error_response)
    app.add_exception_handler(RequestValidationError, _validation_error_response)
    app.add_middleware(
        BodySizeLimit,
        path="/documents",
        max_bytes=max_upload_bytes + MULTIPART_OVERHEAD_BYTES,
    )
    app.add_middleware(BodySizeLimit, path="/ask", max_bytes=ask_body_max_bytes(question_max_chars))
    app.include_router(health.router)
    app.include_router(config_router)
    app.include_router(documents_router)
    app.include_router(ask_router)
    return app
