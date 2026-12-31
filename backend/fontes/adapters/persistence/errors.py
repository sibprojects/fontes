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


def database_unavailable(exc: BaseException) -> bool:
    """True when `exc` (or something it wraps) means the database cannot be reached.

    Query, data and integrity errors are not connection problems and return False.
    """
    seen: set[int] = set()
    level: list[BaseException] = [exc]
    for _ in range(_MAX_DEPTH):
        following: list[BaseException] = []
        for err in level:
            if id(err) in seen:
                continue
            seen.add(id(err))
            if isinstance(err, _UNAVAILABLE):
                return True
            if isinstance(err, sa_exc.DBAPIError):
                if err.connection_invalidated:
                    return True
                if isinstance(err.orig, BaseException):
                    following.append(err.orig)
            for link in (err.__cause__, err.__context__):
                if link is not None:
                    following.append(link)
        level = following
    return False
