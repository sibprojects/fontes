import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from fontes.adapters.persistence.models import Base
from fontes.config import Settings

pytestmark = pytest.mark.integration

BACKEND = Path(__file__).resolve().parents[2]


def _diff(conn: Connection) -> list[object]:
    context = MigrationContext.configure(conn, opts={"compare_type": False})
    return list(compare_metadata(context, Base.metadata))


async def test_models_match_migrations(migrated: None) -> None:
    engine = create_async_engine(Settings().database_url)
    try:
        async with engine.connect() as conn:
            assert await conn.run_sync(_diff) == []
    finally:
        await engine.dispose()


async def test_follow_ups_migration_downgrades_and_upgrades(migrated: None) -> None:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))

    def columns(conn: Connection) -> set[str]:
        return {c["name"] for c in inspect(conn).get_columns("questions")}

    engine = create_async_engine(Settings().database_url)
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0003_questions")
        async with engine.connect() as conn:
            assert "follow_up_of" not in await conn.run_sync(columns)
        await asyncio.to_thread(command.upgrade, cfg, "head")
        async with engine.connect() as conn:
            assert "follow_up_of" in await conn.run_sync(columns)
    finally:
        await engine.dispose()


async def test_published_at_migration_backfills_and_downgrades(migrated: None) -> None:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))

    def columns(conn: Connection) -> set[str]:
        return {c["name"] for c in inspect(conn).get_columns("documents")}

    insert = text(
        "INSERT INTO documents (id, title, source_type, status, created_at)"
        " VALUES (:id, 't', 'pdf', :status, :at)"
    )
    created = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    queued_id, ready_id = uuid4(), uuid4()
    engine = create_async_engine(Settings().database_url)
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0005_demo_usage")
        async with engine.begin() as conn:
            assert "published_at" not in await conn.run_sync(columns)
            await conn.execute(text("TRUNCATE documents CASCADE"))
            await conn.execute(insert, {"id": queued_id, "status": "queued", "at": created})
            await conn.execute(insert, {"id": ready_id, "status": "ready", "at": created})
        await asyncio.to_thread(command.upgrade, cfg, "head")
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT id, published_at FROM documents"))
            rows = {row[0]: row[1] for row in result}
        assert rows == {queued_id: None, ready_id: created}
        await asyncio.to_thread(command.downgrade, cfg, "0005_demo_usage")
        async with engine.connect() as conn:
            assert "published_at" not in await conn.run_sync(columns)
        await asyncio.to_thread(command.upgrade, cfg, "head")
    finally:
        await engine.dispose()
