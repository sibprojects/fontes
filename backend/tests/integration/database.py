import asyncio

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy.engine import make_url


def derive_test_url(url: str) -> str:
    """The database integration tests use: the configured one with `_test` appended."""
    parsed = make_url(url)
    name = parsed.database or ""
    if not name.endswith("_test"):
        parsed = parsed.set(database=f"{name}_test")
    return parsed.render_as_string(hide_password=False)


def create_database_sql(name: str) -> str:
    return 'CREATE DATABASE "{}"'.format(name.replace('"', '""'))


def create_if_missing(url: str) -> None:
    """Create the database named by `url` on its server, via the `postgres` database."""
    parsed = make_url(url)
    name = parsed.database
    assert name is not None

    async def create() -> None:
        conn = await asyncpg.connect(
            host=parsed.host,
            port=parsed.port,
            user=parsed.username,
            password=parsed.password,
            database="postgres",
        )
        try:
            exists = await conn.fetchval(
                "SELECT 1 FROM pg_database WHERE datname = $1", parsed.database
            )
            if not exists:
                await conn.execute(create_database_sql(name))
        finally:
            await conn.close()

    asyncio.run(create())
