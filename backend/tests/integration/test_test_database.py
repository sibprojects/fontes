import pytest

from fontes.config import Settings, get_settings

pytestmark = pytest.mark.integration


def test_settings_in_the_integration_session_name_the_test_database() -> None:
    assert Settings().database_url.split("?")[0].endswith("/fontes_test")
    assert get_settings().database_url == Settings().database_url
