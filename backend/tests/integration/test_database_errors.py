from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from fontes.adapters.persistence.documents import SqlDocumentRepository
from fontes.adapters.persistence.errors import database_unavailable

pytestmark = pytest.mark.integration


async def test_refused_connection_is_recognised() -> None:
    engine = create_async_engine("postgresql+asyncpg://fontes:fontes@127.0.0.1:5999/fontes")
    try:
        repo = SqlDocumentRepository(async_sessionmaker(engine, expire_on_commit=False))
        with pytest.raises(BaseException) as caught:  # noqa: PT011
            await repo.get(uuid4())
        print(f"closed-port exception: {type(caught.value)!r}")
        assert database_unavailable(caught.value)
    finally:
        await engine.dispose()
