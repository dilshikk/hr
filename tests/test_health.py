import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.health import database_ok


async def _check(url: str) -> bool:
    engine = create_async_engine(url)
    Session = async_sessionmaker(engine)
    try:
        async with Session() as db:
            return await database_ok(db)
    finally:
        await engine.dispose()


def test_ok_when_database_answers():
    assert asyncio.run(_check("sqlite+aiosqlite:///:memory:")) is True


def test_false_when_database_unreachable():
    # Каталога не существует: SQLite не сможет открыть файл.
    assert asyncio.run(_check("sqlite+aiosqlite:////nonexistent-dir/x/db.sqlite")) is False
