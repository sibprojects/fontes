import socket

import asyncpg  # type: ignore[import-untyped]
import sqlalchemy.exc as sa_exc

from fontes.adapters.persistence.errors import database_unavailable


def _gaierror() -> socket.gaierror:
    return socket.gaierror(-2, "Name or service not known")


def test_connection_level_errors_are_unavailable() -> None:
    assert database_unavailable(ConnectionRefusedError())
    assert database_unavailable(_gaierror())
    assert database_unavailable(TimeoutError())
    assert database_unavailable(sa_exc.TimeoutError())


def test_asyncpg_connection_errors_are_unavailable() -> None:
    exc = asyncpg.exceptions
    assert database_unavailable(exc.CannotConnectNowError("the database system is starting up"))
    assert database_unavailable(exc.ConnectionDoesNotExistError())
    assert database_unavailable(exc.ConnectionFailureError())
    assert database_unavailable(exc.InterfaceError("connection is closed"))


def test_wrapped_errors_are_unavailable() -> None:
    assert database_unavailable(sa_exc.DBAPIError("SELECT 1", None, _gaierror()))
    invalidated = sa_exc.DBAPIError("SELECT 1", None, Exception("x"), connection_invalidated=True)
    assert database_unavailable(invalidated)
    try:
        try:
            raise ConnectionRefusedError()
        except ConnectionRefusedError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as wrapped:
        assert database_unavailable(wrapped)


def test_query_and_data_errors_are_not() -> None:
    assert not database_unavailable(sa_exc.IntegrityError("x", None, Exception()))
    assert not database_unavailable(sa_exc.ProgrammingError("x", None, Exception()))
    assert not database_unavailable(asyncpg.exceptions.UndefinedTableError())
    assert not database_unavailable(ValueError())
    assert not database_unavailable(RuntimeError("bug"))


def test_cause_chains_are_bounded() -> None:
    a = RuntimeError("a")
    b = RuntimeError("b")
    a.__cause__ = b
    b.__cause__ = a
    assert not database_unavailable(a)


def _client_data_error() -> Exception:
    err: Exception = asyncpg.exceptions._base.DataError("invalid input for query argument $1")
    return err


def test_client_side_asyncpg_misuse_is_not_unavailable() -> None:
    base = asyncpg.exceptions._base
    assert not database_unavailable(_client_data_error())
    assert not database_unavailable(base.ClientConfigurationError("bad config"))
    assert not database_unavailable(base.UnsupportedClientFeatureError("nope"))


def test_wrapped_client_side_data_error_is_not_unavailable() -> None:
    assert not database_unavailable(sa_exc.DBAPIError("SELECT 1", None, _client_data_error()))
    adapter = RuntimeError("adapter")
    adapter.__cause__ = _client_data_error()
    assert not database_unavailable(sa_exc.DBAPIError("SELECT 1", None, adapter))


def test_connection_error_behind_client_misuse_link_still_counts() -> None:
    err = _client_data_error()
    err.__cause__ = ConnectionRefusedError()
    assert database_unavailable(err)


def test_suppressed_context_is_not_followed() -> None:
    try:
        try:
            raise ConnectionRefusedError()
        except ConnectionRefusedError:
            raise RuntimeError("bug") from None
    except RuntimeError as bug:
        assert not database_unavailable(bug)


def test_implicit_context_is_followed() -> None:
    try:
        try:
            raise ConnectionRefusedError()
        except ConnectionRefusedError:
            raise RuntimeError("implicit")  # noqa: B904
    except RuntimeError as implicit:
        assert database_unavailable(implicit)
