"""A failed health check reports the inner error's type, not the wrapper's."""

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from fontes.adapters.messaging.connection import AmqpConnection
from fontes.adapters.messaging.health import RabbitMQHealthCheck
from fontes.adapters.persistence.health import PostgresHealthCheck


async def test_refused_postgres_reports_the_inner_type() -> None:
    engine = create_async_engine("postgresql+asyncpg://fontes:s3cret@127.0.0.1:5999/fontes")
    try:
        with pytest.raises(RuntimeError) as exc:
            await PostgresHealthCheck(engine).check()
    finally:
        await engine.dispose()
    kind = getattr(exc.value, "kind", None)
    assert kind in {"ConnectionRefusedError", "OSError", "OperationalError", "InterfaceError"}
    assert kind != "RuntimeError"
    assert "s3cret" not in str(exc.value)


async def test_refused_broker_reports_the_inner_type() -> None:
    connection = AmqpConnection("amqp://fontes:s3cret@127.0.0.1:5999/", connect_timeout=3.0)
    with pytest.raises(RuntimeError) as exc:
        await RabbitMQHealthCheck(connection).check()
    kind = getattr(exc.value, "kind", None)
    assert kind in {"ConnectionRefusedError", "OSError", "AMQPConnectionError"}
    assert "s3cret" not in str(exc.value)


async def test_hung_broker_reports_timeout() -> None:
    connection = AmqpConnection("amqp://fontes:fontes@10.255.255.1:5672/", connect_timeout=0.3)
    with pytest.raises(RuntimeError) as exc:
        await RabbitMQHealthCheck(connection).check()
    assert getattr(exc.value, "kind", None) == "timeout"
