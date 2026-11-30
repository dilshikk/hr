import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base, Candidate, ScheduledInterview, User
from app.tasks.reminders import (
    candidate_reminder_recipients,
    candidate_reminder_text,
    interview_reminder_text,
    process_reminders,
)

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)  # 14:00 по Ташкенту


def make_user(user_id: int, role: str, branch_id: int | None, active: bool = True) -> User:
    return User(id=user_id, telegram_id=1000 + user_id, role=role, branch_id=branch_id, is_active=active)


STAFF = [
    make_user(1, "owner", None),
    make_user(3, "recruiter", 1),
    make_user(4, "branch_manager", 1),
    make_user(5, "recruiter", 2),
]


def ids(users: list[User]) -> set[int]:
    return {u.id for u in users}


# --- кому отправлять ---

def test_assignee_gets_reminder_alone():
    cand = Candidate(full_name="Лола", branch_id=1, assignee_id=3)
    assert ids(candidate_reminder_recipients(cand, STAFF)) == {3}


def test_without_assignee_branch_staff_gets_reminder():
    cand = Candidate(full_name="Лола", branch_id=1, assignee_id=None)
    assert ids(candidate_reminder_recipients(cand, STAFF)) == {1, 3, 4}


def test_assignee_from_other_branch_is_replaced_by_branch_staff():
    # Ответственного перевели в другой филиал: данные кандидата ему больше не показываем.
    cand = Candidate(full_name="Лола", branch_id=1, assignee_id=5)
    assert ids(candidate_reminder_recipients(cand, STAFF)) == {1, 3, 4}


def test_inactive_assignee_is_replaced_by_branch_staff():
    users = [*STAFF, make_user(6, "recruiter", 1, active=False)]
    cand = Candidate(full_name="Лола", branch_id=1, assignee_id=6)
    assert ids(candidate_reminder_recipients(cand, users)) == {1, 3, 4}


# --- тексты ---

def test_candidate_text_with_and_without_note():
    assert candidate_reminder_text("Лола", "") == "Напоминание: связаться с кандидатом Лола"
    assert candidate_reminder_text("Лола", "уточнить график").endswith("\nуточнить график")


def test_interview_text_uses_tashkent_time():
    text = interview_reminder_text("Лола", NOW + timedelta(minutes=45), "online", NOW)
    assert text == "Через 45 мин интервью: Лола, 14:45 (Ташкент), онлайн"


# --- полный проход по базе ---

async def _run_scenario() -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async with Session() as db:
        db.add_all([make_user(3, "recruiter", 1), make_user(7, "recruiter", 1)])
        db.add_all([
            Candidate(id=1, full_name="Пора", branch_id=1, assignee_id=3,
                      next_contact_at=NOW - timedelta(minutes=5), next_contact_note="перезвонить"),
            Candidate(id=2, full_name="Завтра", branch_id=1, assignee_id=3,
                      next_contact_at=NOW + timedelta(days=1)),
            Candidate(id=3, full_name="Уже отправили", branch_id=1, assignee_id=3,
                      next_contact_at=NOW - timedelta(hours=1), reminder_sent=True),
            Candidate(id=4, full_name="Принят", branch_id=1, assignee_id=3, stage="hired",
                      next_contact_at=NOW - timedelta(minutes=5)),
            Candidate(id=5, full_name="Без даты", branch_id=1, assignee_id=3),
        ])
        db.add_all([
            ScheduledInterview(id=1, candidate_id=1, branch_id=1, interviewer_id=7,
                               starts_at=NOW + timedelta(minutes=30), format="offline"),
            ScheduledInterview(id=2, candidate_id=2, branch_id=1, interviewer_id=7,
                               starts_at=NOW + timedelta(hours=3)),
            ScheduledInterview(id=3, candidate_id=2, branch_id=1, interviewer_id=7,
                               starts_at=NOW - timedelta(minutes=10)),
            ScheduledInterview(id=4, candidate_id=2, branch_id=1, interviewer_id=7,
                               starts_at=NOW + timedelta(minutes=20), status="cancelled"),
        ])
        await db.commit()

    first: list[tuple[int, str]] = []
    second: list[tuple[int, str]] = []

    def collector(target: list[tuple[int, str]]):
        async def send(telegram_id: int, text: str) -> bool:
            target.append((telegram_id, text))
            return True
        return send

    async with Session() as db:
        await process_reminders(db, collector(first), now=NOW)
    async with Session() as db:
        await process_reminders(db, collector(second), now=NOW + timedelta(minutes=5))
    await engine.dispose()
    return first, second


def test_due_reminders_are_sent_exactly_once():
    first, second = asyncio.run(_run_scenario())
    assert sorted(first) == [
        (1003, "Напоминание: связаться с кандидатом Пора\nперезвонить"),
        (1007, "Через 30 мин интервью: Пора, 14:30 (Ташкент), в офисе"),
    ]
    # Повторный проход ничего не отправляет: оба напоминания уже помечены.
    assert second == []
