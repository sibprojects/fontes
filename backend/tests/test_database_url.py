from tests.integration import database


def test_the_test_database_is_the_configured_name_with_a_suffix() -> None:
    assert (
        database.test_database_url("postgresql+asyncpg://u:p@h:5432/fontes")
        == "postgresql+asyncpg://u:p@h:5432/fontes_test"
    )


def test_a_name_already_ending_in_test_is_kept() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/fontes_test"
    assert database.test_database_url(url) == url


def test_the_query_string_and_credentials_survive() -> None:
    assert (
        database.test_database_url("postgresql+asyncpg://u:p%40ss@h:5432/fontes?ssl=require")
        == "postgresql+asyncpg://u:p%40ss@h:5432/fontes_test?ssl=require"
    )
