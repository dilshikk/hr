"""Проверка готовности: API отвечает 200, только если доступна база данных."""
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)


async def database_ok(db: AsyncSession) -> bool:
    """True, если база отвечает на простой запрос. Ошибка логируется, наружу детали не уходят."""
    try:
        await db.execute(text("SELECT 1"))
        return True
    except Exception:
        log.exception("База данных недоступна")
        return False
