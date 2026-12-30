from tests.integration import database


def test_the_test_database_is_the_configured_name_with_a_suffix() -> None:
    assert (
        database.derive_test_url("postgresql+asyncpg://u:p@h:5432/fontes")
        == "postgresql+asyncpg://u:p@h:5432/fontes_test"
    )


def test_a_name_already_ending_in_test_is_kept() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/fontes_test"
    assert database.derive_test_url(url) == url


def test_the_query_string_and_credentials_survive() -> None:
    assert (
        database.derive_test_url("postgresql+asyncpg://u:p%40ss@h:5432/fontes?ssl=require")
        == "postgresql+asyncpg://u:p%40ss@h:5432/fontes_test?ssl=require"
    )


def test_a_quote_in_the_database_name_is_doubled() -> None:
    assert database.create_database_sql('a"b') == 'CREATE DATABASE "a""b"'
