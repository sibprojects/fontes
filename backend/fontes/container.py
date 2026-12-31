"""Composition root: the only place where adapters are wired to ports."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from fontes.adapters.embeddings.ollama import OllamaEmbedder
from fontes.adapters.llm.claude import ClaudeLLM
from fontes.adapters.llm.ollama import OllamaLLM
from fontes.adapters.loaders.docx import parse_docx
from fontes.adapters.loaders.html import parse_html
from fontes.adapters.loaders.markdown import parse_markdown
from fontes.adapters.loaders.pdf import parse_pdf
from fontes.adapters.loaders.stored import StoredFileLoader
from fontes.adapters.loaders.url import UrlLoader
from fontes.adapters.messaging.connection import AmqpConnection
from fontes.adapters.messaging.consumer import IngestConsumer
from fontes.adapters.messaging.health import RabbitMQHealthCheck
from fontes.adapters.messaging.publisher import AmqpPublisher
from fontes.adapters.messaging.topology import Topology
from fontes.adapters.persistence.chunks import SqlChunkRepository
from fontes.adapters.persistence.documents import SqlDocumentRepository
from fontes.adapters.persistence.errors import database_unavailable
from fontes.adapters.persistence.health import PostgresHealthCheck
from fontes.adapters.persistence.questions import SqlQuestionRepository
from fontes.adapters.persistence.quota import SqlDailyQuota
from fontes.adapters.storage.local import LocalFileStorage
from fontes.api.app import create_app
from fontes.api.demo import VisitorLimiter
from fontes.application.asking import AskService
from fontes.application.chunking import Chunker
from fontes.application.documents import DocumentService
from fontes.application.ingestion import IngestionService
from fontes.application.pipeline import IngestionPipeline
from fontes.application.ports.embeddings import Embedder
from fontes.application.ports.health import HealthCheck
from fontes.application.ports.ingestion import DocumentProcessor
from fontes.application.ports.llm import LLMProvider
from fontes.application.ports.loading import DocumentLoader
from fontes.application.retention import prune as prune_history
from fontes.application.retention import prune_forever
from fontes.config import Settings
from fontes.domain.documents import SourceType
from fontes.worker import Worker, logged


def build_app(
    settings: Settings,
    embedder: Embedder | None = None,
    llm: LLMProvider | None = None,
    prune: Callable[[], Awaitable[int]] | None = None,
) -> FastAPI:
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    # Half the health budget, so a hung broker is reported as "timeout" with a clear logged message.
    amqp = AmqpConnection(settings.rabbitmq_url, connect_timeout=settings.health_check_timeout / 2)
    # Only clients built here are ours to close; passed-in ones belong to the caller.
    own_embedder: OllamaEmbedder | None = None
    own_llm: OllamaLLM | ClaudeLLM | None = None
    if embedder is None:
        embedder = own_embedder = _embedder(settings)
    if llm is None:
        llm = own_llm = build_llm(settings)

    sessions = async_sessionmaker(engine, expire_on_commit=False)
    question_repository = SqlQuestionRepository(sessions)
    daily_quota = SqlDailyQuota(sessions, settings.demo_daily_questions)

    async def prune_old() -> int:
        return await prune_history(
            question_repository, daily_quota, datetime.now(UTC), settings.demo_retention_days
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Only the demo keeps visitors' questions off the server after a while.
        pruning = (
            asyncio.create_task(prune_forever(prune or prune_old)) if settings.demo_mode else None
        )
        yield
        if pruning is not None:
            pruning.cancel()
            await asyncio.gather(pruning, return_exceptions=True)
        await amqp.close()
        if own_embedder is not None:
            await own_embedder.aclose()
        if own_llm is not None:
            await own_llm.aclose()
        await engine.dispose()

    checks: list[HealthCheck] = [
        PostgresHealthCheck(engine),
        RabbitMQHealthCheck(amqp),
    ]
    documents = _document_service(settings, sessions, amqp)
    ask = AskService(
        embedder,
        SqlChunkRepository(sessions),
        llm,
        question_repository,
        top_k=settings.ask_top_k,
        min_score=settings.ask_min_score,
        follow_up_turns=settings.ask_follow_up_turns,
    )
    limiter = quota = None
    if settings.demo_mode:
        limiter = VisitorLimiter(settings.demo_ip_per_minute, settings.demo_ip_per_day)
        quota = daily_quota
    return create_app(
        checks,
        health_timeout=settings.health_check_timeout,
        documents=documents,
        max_attempts=settings.ingest_max_attempts,
        ask=ask,
        question_max_chars=settings.question_max_chars,
        demo=settings.demo_mode,
        limiter=limiter,
        quota=quota,
        lifespan=lifespan,
    )


def build_documents(settings: Settings) -> tuple[DocumentService, Callable[[], Awaitable[None]]]:
    """The document service on its own (for the seed command), and the way to close it."""
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    amqp = AmqpConnection(settings.rabbitmq_url, connect_timeout=settings.health_check_timeout)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def close() -> None:
        await amqp.close()
        await engine.dispose()

    return _document_service(settings, sessions, amqp), close


def _document_service(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    amqp: AmqpConnection,
) -> DocumentService:
    return DocumentService(
        SqlDocumentRepository(sessions),
        LocalFileStorage(settings.storage_dir),
        SqlChunkRepository(sessions),
        AmqpPublisher(amqp, Topology(settings.amqp_prefix, settings.ingest_retry_delay_ms)),
        max_upload_bytes=settings.max_upload_bytes,
        publish_timeout=settings.publish_timeout_seconds,
    )


def build_worker(
    settings: Settings,
    processor: DocumentProcessor | None = None,
    embedder: Embedder | None = None,
) -> Worker:
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    amqp = AmqpConnection(settings.rabbitmq_url, connect_timeout=settings.health_check_timeout)
    topology = Topology(settings.amqp_prefix, settings.ingest_retry_delay_ms)
    # Only an embedder built here is ours to close; a passed-in one belongs to the caller.
    own_embedder: OllamaEmbedder | None = None
    if processor is None:
        if embedder is None:
            embedder = own_embedder = _embedder(settings)
        processor = _pipeline(settings, sessions, embedder)
    service = IngestionService(
        SqlDocumentRepository(sessions),
        processor,
        AmqpPublisher(amqp, topology),
        max_attempts=settings.ingest_max_attempts,
    )
    consumer = IngestConsumer(
        amqp,
        topology,
        logged(service.handle),
        max_crashes=settings.ingest_max_attempts,
        prefetch=settings.worker_prefetch,
        give_back=service.return_attempt,
        transient=database_unavailable,
    )

    async def close() -> None:
        await amqp.close()
        if own_embedder is not None:
            await own_embedder.aclose()
        await engine.dispose()

    return Worker(
        service,
        consumer,
        close,
        relay_interval=settings.worker_relay_interval_seconds,
        stop_grace=settings.worker_stop_grace_seconds,
    )


def build_llm(settings: Settings) -> OllamaLLM | ClaudeLLM:
    if settings.llm_provider == "claude":
        # Settings already refused a missing key.
        assert settings.anthropic_api_key is not None
        return ClaudeLLM(
            settings.anthropic_api_key.get_secret_value(),
            settings.claude_model,
            settings.claude_effort,
            settings.claude_max_tokens,
            settings.llm_timeout_seconds,
        )
    return OllamaLLM(
        settings.ollama_url,
        settings.chat_model,
        num_ctx=settings.llm_num_ctx,
        temperature=settings.llm_temperature,
        max_tokens=settings.llm_max_tokens,
        timeout=settings.llm_timeout_seconds,
    )


def _pipeline(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    embedder: Embedder,
) -> IngestionPipeline:
    storage = LocalFileStorage(settings.storage_dir)
    loaders: dict[SourceType, DocumentLoader] = {
        SourceType.PDF: StoredFileLoader(storage, parse_pdf),
        SourceType.DOCX: StoredFileLoader(storage, parse_docx),
        SourceType.MARKDOWN: StoredFileLoader(storage, parse_markdown),
        SourceType.HTML: StoredFileLoader(storage, parse_html),
        SourceType.URL: UrlLoader(
            max_bytes=settings.max_upload_bytes,
            timeout=settings.url_fetch_timeout_seconds,
            deadline=settings.url_fetch_deadline_seconds,
        ),
    }
    chunker = Chunker(
        max_chars=settings.chunk_max_chars,
        overlap_chars=settings.chunk_overlap_chars,
        min_chars=settings.chunk_min_chars,
    )
    return IngestionPipeline(loaders, chunker, embedder, SqlChunkRepository(sessions))


def _embedder(settings: Settings) -> OllamaEmbedder:
    return OllamaEmbedder(
        settings.ollama_url,
        settings.embedding_model,
        dimension=settings.embedding_dimension,
        batch_size=settings.embed_batch_size,
        timeout=settings.ollama_timeout_seconds,
    )
