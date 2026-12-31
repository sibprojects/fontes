import asyncpg  # type: ignore[import-untyped]
import sqlalchemy.exc as sa_exc

_MAX_DEPTH = 5

_UNAVAILABLE = (
    OSError,
    TimeoutError,
    sa_exc.TimeoutError,
    asyncpg.exceptions.PostgresConnectionError,
    asyncpg.exceptions.CannotConnectNowError,
    asyncpg.exceptions.ConnectionDoesNotExistError,
    asyncpg.exceptions.InterfaceError,
)

# asyncpg's client-side errors (bad query arguments, bad configuration) subclass
# InterfaceError but say nothing about reachability, so such a link is skipped.
_CLIENT_MISUSE = (
    ValueError,
    asyncpg.exceptions._base.ClientConfigurationError,
    asyncpg.exceptions._base.UnsupportedClientFeatureError,
)


def database_unavailable(exc: BaseException) -> bool:
    """True when `exc` (or something it wraps) means the database cannot be reached.

    Query, data and integrity errors are not connection problems and return False.

    A link that is a client-side asyncpg misuse error (ValueError, which covers
    asyncpg's DataError, ClientConfigurationError, UnsupportedClientFeatureError)
    does not match, but the walk continues past it. A suppressed `__context__`
    (`raise ... from None`) is not followed.

    OSError is treated as unavailable only because this is applied to errors
    escaping the repository calls (processor errors are caught in
    IngestionService.handle); do not reuse it around file or HTTP work. A pool
    TimeoutError may also mean a connection leak; it is accepted as transient.
    """
    seen: set[int] = set()
    level: list[BaseException] = [exc]
    for _ in range(_MAX_DEPTH):
        following: list[BaseException] = []
        for err in level:
            if id(err) in seen:
                continue
            seen.add(id(err))
            if isinstance(err, _UNAVAILABLE) and not isinstance(err, _CLIENT_MISUSE):
                return True
            if isinstance(err, sa_exc.DBAPIError):
                if err.connection_invalidated:
                    return True
                if isinstance(err.orig, BaseException):
                    following.append(err.orig)
            context = None if err.__suppress_context__ else err.__context__
            for link in (err.__cause__, context):
                if link is not None:
                    following.append(link)
        level = following
    return False
