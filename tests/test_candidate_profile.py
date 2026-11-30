import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base, Candidate, User
from app.services.candidates import (
    InvalidPhone,
    assigned_text,
    can_be_assignee,
    duplicate_message,
    escape_like,
    find_duplicates,
    normalize_phone,
    search_filter,
)


# --- телефон ---

@pytest.mark.parametrize("raw", [
    "+998 90 123 45 67",
    "+998 (90) 123-45-67",
    "998901234567",
    "90 123 45 67",
    "8 90 123 45 67",
    "00998901234567",
])
def test_uzbek_formats_are_normalized(raw: str):
    assert normalize_phone(raw) == "+998901234567"


def test_foreign_number_with_plus_is_kept():
    assert normalize_phone("+7 (912) 345-67-89") == "+79123456789"


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_empty_phone_becomes_none(raw: str | None):
    assert normalize_phone(raw) is None


@pytest.mark.parametrize("raw", ["12345", "+1234567890123456", "90 123 abc", "=cmd"])
def test_invalid_phone_is_rejected(raw: str):
    with pytest.raises(InvalidPhone):
        normalize_phone(raw)


# --- поиск ---

def test_like_wildcards_are_escaped():
    assert escape_like("100%_a\\b") == "100\\%\\_a\\\\b"


# --- ответственный ---

def make_user(user_id: int, role: str, branch_id: int | None, active: bool = True) -> User:
    return User(id=user_id, telegram_id=1000 + user_id, full_name=f"user{user_id}",
                role=role, branch_id=branch_id, is_active=active)


def test_assignee_rules():
    assert can_be_assignee(make_user(1, "owner", None), branch_id=1)
    assert can_be_assignee(make_user(2, "recruiter", 1), branch_id=1)
    assert not can_be_assignee(make_user(3, "recruiter", 2), branch_id=1)  # чужой филиал
    assert not can_be_assignee(make_user(4, "viewer", 1), branch_id=1)  # без права записи
    assert not can_be_assignee(make_user(5, "recruiter", 1, active=False), branch_id=1)
    assert not can_be_assignee(make_user(6, "hacker", 1), branch_id=1)


def test_texts():
    assert assigned_text("Лола") == "Вам назначен кандидат: Лола"
    dup = Candidate(id=12, full_name="Лола", branch_id=1)
    assert duplicate_message([dup]).startswith("Похожий кандидат уже есть: Лола (№12)")


# --- база: дубли и поиск ---

async def _scenario() -> dict[str, list[int]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    phone = "+998901234567"
    async with Session() as db:
        db.add_all([
            Candidate(id=1, full_name="Лола Мурадова", phone=phone, branch_id=1),
            Candidate(id=2, full_name="Лола Каримова", phone=phone, branch_id=2),
            Candidate(id=3, full_name="Алишер 100%", phone="+998977777777", branch_id=1, telegram_id=555),
        ])
        await db.commit()

    owner = make_user(10, "owner", None)
    recruiter = make_user(11, "recruiter", 1)
    no_branch = make_user(12, "recruiter", None)
    result: dict[str, list[int]] = {}
    async with Session() as db:
        async def dup_ids(**kwargs) -> list[int]:
            return sorted(c.id for c in await find_duplicates(db, **kwargs))

        result["owner"] = await dup_ids(viewer=owner, phone=phone)
        result["recruiter"] = await dup_ids(viewer=recruiter, phone=phone)
        result["no_branch"] = await dup_ids(viewer=no_branch, phone=phone)
        result["exclude_self"] = await dup_ids(viewer=owner, phone=phone, exclude_id=1)
        result["telegram"] = await dup_ids(viewer=owner, phone=None, telegram_id=555)
        result["nothing"] = await dup_ids(viewer=owner, phone=None)

        async def search(term: str) -> list[int]:
            return sorted((await db.scalars(select(Candidate.id).where(search_filter(term)))).all())

        result["search_name"] = await search("лола")
        result["search_phone"] = await search("90 123")
        result["search_percent"] = await search("%")
    await engine.dispose()
    return result


def test_duplicates_and_search():
    r = asyncio.run(_scenario())
    assert r["owner"] == [1, 2]
    # Рекрутер не узнаёт о дубле из чужого филиала.
    assert r["recruiter"] == [1]
    assert r["no_branch"] == []
    assert r["exclude_self"] == [2]
    assert r["telegram"] == [3]
    assert r["nothing"] == []
    assert r["search_phone"] == [1, 2]
    # «%» ищется как символ, а не как «что угодно».
    assert r["search_percent"] == [3]
