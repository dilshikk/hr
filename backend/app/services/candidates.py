"""Карточка кандидата: телефон, поиск, дубли, ответственный.

Чистая логика вынесена из HTTP-слоя, чтобы её можно было тестировать без сервера.
"""
import re
from collections.abc import Sequence

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import ALL_BRANCHES, Perm, Role, can_access_branch, has_perm
from app.models import Candidate, User

UZ_COUNTRY_CODE = "998"
UZ_LOCAL_LEN = 9  # 90 123 45 67
MIN_PHONE_DIGITS = 8
MAX_PHONE_DIGITS = 15  # предел E.164
DUPLICATES_LIMIT = 3
_PHONE_CHARS = re.compile(r"[\d\s()+\-.]+")


class InvalidPhone(ValueError):
    pass


def normalize_phone(raw: str | None) -> str | None:
    """Приводит телефон к виду +998901234567. Пустое значение -> None.

    Понимает «90 123 45 67», «8 90 123 45 67», «998901234567», «+998 (90) 123-45-67»
    и «00998...». Номера других стран с «+» сохраняются как есть, только цифры.
    """
    if raw is None:
        return None
    raw = raw.strip()
    if not raw:
        return None
    if not _PHONE_CHARS.fullmatch(raw):
        raise InvalidPhone("Телефон может содержать только цифры, пробелы, +, -, ( )")
    digits = re.sub(r"\D", "", raw)
    if not raw.startswith("+"):
        if digits.startswith("00"):
            digits = digits[2:]
        elif len(digits) == UZ_LOCAL_LEN:
            digits = UZ_COUNTRY_CODE + digits
        elif len(digits) == UZ_LOCAL_LEN + 1 and digits.startswith("8"):
            # Старый внутренний формат: 8 90 123 45 67.
            digits = UZ_COUNTRY_CODE + digits[1:]
    if not MIN_PHONE_DIGITS <= len(digits) <= MAX_PHONE_DIGITS:
        raise InvalidPhone("Проверьте номер телефона")
    return "+" + digits


def escape_like(text: str) -> str:
    """Экранирует спецсимволы LIKE, чтобы «%» в поиске не находил всех подряд."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_filter(query: str) -> ColumnElement[bool]:
    """Поиск по ФИО (без учёта регистра) и по цифрам телефона."""
    term = query.strip()
    conditions: list[ColumnElement[bool]] = [
        Candidate.full_name.ilike(f"%{escape_like(term)}%", escape="\\"),
    ]
    digits = re.sub(r"\D", "", term)
    if len(digits) >= 3:
        # Телефоны хранятся нормализованными (+998...), поэтому достаточно искать цифры.
        conditions.append(Candidate.phone.like(f"%{digits}%"))
    return or_(*conditions)


def can_be_assignee(user: User, branch_id: int) -> bool:
    """Ответственным может быть активный сотрудник с правом работать с кандидатами этого филиала."""
    return (
        user.is_active
        and has_perm(user.role, Perm.WRITE_CANDIDATES)
        and can_access_branch(user.role, user.branch_id, branch_id)
    )


async def find_duplicates(
    db: AsyncSession,
    *,
    viewer: User,
    phone: str | None,
    telegram_id: int | None = None,
    exclude_id: int | None = None,
) -> Sequence[Candidate]:
    """Кандидаты с тем же телефоном или Telegram ID.

    Ищем только в филиалах, которые видит сотрудник: иначе предупреждение о дубле
    раскрывало бы данные чужого филиала.
    """
    matches: list[ColumnElement[bool]] = []
    if phone:
        matches.append(Candidate.phone == phone)
    if telegram_id is not None:
        matches.append(Candidate.telegram_id == telegram_id)
    if not matches:
        return []
    q = select(Candidate).where(or_(*matches)).order_by(Candidate.id.desc()).limit(DUPLICATES_LIMIT)
    try:
        sees_all = Role(viewer.role) in ALL_BRANCHES
    except ValueError:
        return []
    if not sees_all:
        if viewer.branch_id is None:
            return []
        q = q.where(Candidate.branch_id == viewer.branch_id)
    if exclude_id is not None:
        q = q.where(Candidate.id != exclude_id)
    return (await db.scalars(q)).all()


def duplicate_message(duplicates: Sequence[Candidate]) -> str:
    names = ", ".join(f"{c.full_name} (№{c.id})" for c in duplicates)
    return f"Похожий кандидат уже есть: {names}. Проверьте и подтвердите сохранение"


def assigned_text(full_name: str) -> str:
    return f"Вам назначен кандидат: {full_name}"
