from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from fontes.adapters.persistence.documents import SqlDocumentRepository
from fontes.adapters.persistence.questions import SqlQuestionRepository
from fontes.config import Settings
from fontes.domain.answers import Citation, Paragraph
from fontes.domain.documents import Document
from tests.question_repository_contract import (  # noqa: F401
    T0,
    make_answer,
    test_add_then_get_round_trips,
    test_delete_before_removes_only_older,
    test_follow_up_round_trips,
    test_get_unknown_is_none,
    test_list_newest_first_with_limit,
    test_not_found_answer_round_trips,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def engine(migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(Settings().database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE documents, questions CASCADE"))
    yield engine
    await engine.dispose()


@pytest.fixture
def questions(engine: AsyncEngine) -> SqlQuestionRepository:
    return SqlQuestionRepository(async_sessionmaker(engine, expire_on_commit=False))


@pytest.fixture
def docs(engine: AsyncEngine) -> SqlDocumentRepository:
    return SqlDocumentRepository(async_sessionmaker(engine, expire_on_commit=False))


async def test_history_survives_document_delete(
    questions: SqlQuestionRepository, docs: SqlDocumentRepository
) -> None:
    doc = Document.from_upload("report.pdf", "hash-report", now=T0)
    await docs.add(doc)
    citation = Citation(1, doc.id, doc.title, "p. 2", None, "Revenue grew.")
    answer = make_answer(citations=(citation,))
    await questions.add(answer)
    assert await docs.delete(doc.id)
    stored = await questions.get(answer.id)
    assert stored is not None
    assert stored.citations == (citation,)


async def test_delete_before_unlinks_follow_ups(questions: SqlQuestionRepository) -> None:
    parent = make_answer(T0 - timedelta(days=8))
    child = replace(make_answer(T0), follow_up_of=parent.id)
    await questions.add(parent)
    await questions.add(child)
    assert await questions.delete_before(T0 - timedelta(days=7)) == 1
    stored = await questions.get(child.id)
    assert stored is not None and stored.follow_up_of is None


async def test_deleting_the_parent_unlinks_the_follow_up(
    questions: SqlQuestionRepository, engine: AsyncEngine
) -> None:
    parent = make_answer()
    child = replace(make_answer(T0 + timedelta(seconds=1)), follow_up_of=parent.id)
    await questions.add(parent)
    await questions.add(child)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM questions WHERE id = :id"), {"id": parent.id})
    stored = await questions.get(child.id)
    assert stored is not None and stored.follow_up_of is None


async def test_paragraph_without_unmatched_key_reads_as_empty(
    questions: SqlQuestionRepository, engine: AsyncEngine
) -> None:
    answer = make_answer()
    await questions.add(answer)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE questions SET paragraphs = CAST(:p AS jsonb) WHERE id = :id"),
            {"p": '[{"text": "A [1].", "citations": [1]}]', "id": answer.id},
        )
    stored = await questions.get(answer.id)
    assert stored is not None
    assert stored.paragraphs == (Paragraph("A [1].", (1,), ()),)
    assert stored.paragraphs[0].supported
