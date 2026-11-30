"""Фоновая отправка напоминаний сотрудникам в Telegram.

Два вида напоминаний:
- «связаться с кандидатом»: наступило время Candidate.next_contact_at. Получает ответственный
  (assignee), а если его нет или у него больше нет доступа - сотрудники филиала;
- «интервью через час»: до начала ScheduledInterview осталось не больше часа. Получает интервьюер.

Каждое напоминание отправляется не больше одного раза: перед отправкой запись помечается
условным UPDATE ... WHERE reminder_sent = false. Если два процесса возьмут одну запись,
пометит её только один, и только он отправит сообщение. Если Telegram недоступен,
напоминание теряется (лучше пропустить, чем засыпать сотрудника повторами).
"""
import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import Candidate, ScheduledInterview, User, utcnow
from app.services.notifications import select_recipients

log = logging.getLogger(__name__)

BATCH_SIZE = 100  # сколько записей каждого вида обрабатывать за один проход
MIN_INTERVAL_SECONDS = 60
INTERVIEW_LEAD = timedelta(hours=1)
FINAL_STAGES = ("hired", "rejected")  # по завершённым кандидатам напоминать незачем
TASHKENT = timezone(timedelta(hours=5))  # без перехода на летнее время
FORMAT_LABELS_RU = {"offline": "в офисе", "online": "онлайн"}

# Отправка одного сообщения: (telegram_id, текст) -> доставлено ли. В тестах подменяется.
Sender = Callable[[int, str], Awaitable[bool]]


def _as_utc(value: datetime) -> datetime:
    # SQLite возвращает время без часового пояса; в базе всегда хранится UTC.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def candidate_reminder_text(full_name: str, note: str) -> str:
    text = f"Напоминание: связаться с кандидатом {full_name}"
    return f"{text}\n{note}" if note else text


def interview_reminder_text(candidate_name: str, starts_at: datetime, fmt: str, now: datetime) -> str:
    starts_at = _as_utc(starts_at)
    minutes = max(1, round((starts_at - _as_utc(now)).total_seconds() / 60))
    local = starts_at.astimezone(TASHKENT).strftime("%H:%M")
    place = FORMAT_LABELS_RU.get(fmt, fmt)
    return f"Через {minutes} мин интервью: {candidate_name}, {local} (Ташкент), {place}"


def candidate_reminder_recipients(candidate: Candidate, users: Iterable[User]) -> list[User]:
    """Ответственный, если он активен и видит филиал кандидата; иначе сотрудники филиала."""
    users = list(users)
    assignee = next((u for u in users if u.id == candidate.assignee_id), None)
    if assignee is not None:
        chosen = select_recipients([assignee], candidate.branch_id, exclude_user_id=None)
        if chosen:
            return chosen
    return select_recipients(users, candidate.branch_id, exclude_user_id=None)


async def _claim(db: AsyncSession, model: type[Candidate] | type[ScheduledInterview], row_id: int) -> bool:
    """Помечает напоминание отправленным. False, если его уже взял другой проход."""
    result = await db.execute(
        update(model).where(model.id == row_id, model.reminder_sent.is_(False)).values(reminder_sent=True)
    )
    await db.commit()
    return result.rowcount == 1


async def _send_all(send: Sender, recipients: Iterable[User], text: str) -> int:
    sent = 0
    for user in recipients:
        if await send(user.telegram_id, text):
            sent += 1
    return sent


async def process_reminders(db: AsyncSession, send: Sender, now: datetime | None = None) -> int:
    """Один проход: находит наступившие напоминания и отправляет их. Возвращает число сообщений."""
    now = now or utcnow()
    users = list((await db.scalars(select(User).where(User.is_active.is_(True)))).all())
    users_by_id = {u.id: u for u in users}
    sent = 0

    candidates = (await db.scalars(
        select(Candidate)
        .where(
            Candidate.next_contact_at.is_not(None),
            Candidate.next_contact_at <= now,
            Candidate.reminder_sent.is_(False),
            Candidate.stage.not_in(FINAL_STAGES),
        )
        .order_by(Candidate.next_contact_at)
        .limit(BATCH_SIZE)
    )).all()
    # Сохраняем нужные поля до commit в _claim, чтобы не перечитывать объекты.
    due_candidates = [(c.id, c.full_name, c.next_contact_note, candidate_reminder_recipients(c, users))
                      for c in candidates]
    for cand_id, full_name, note, recipients in due_candidates:
        if await _claim(db, Candidate, cand_id):
            sent += await _send_all(send, recipients, candidate_reminder_text(full_name, note))

    rows = (await db.execute(
        select(ScheduledInterview, Candidate.full_name)
        .join(Candidate, Candidate.id == ScheduledInterview.candidate_id)
        .where(
            ScheduledInterview.status == "scheduled",
            ScheduledInterview.reminder_sent.is_(False),
            ScheduledInterview.starts_at > now,  # прошедшие интервью не напоминаем
            ScheduledInterview.starts_at <= now + INTERVIEW_LEAD,
        )
        .order_by(ScheduledInterview.starts_at)
        .limit(BATCH_SIZE)
    )).all()
    due_interviews = [(iv.id, iv.interviewer_id, name, iv.starts_at, iv.format) for iv, name in rows]
    for iv_id, interviewer_id, name, starts_at, fmt in due_interviews:
        interviewer = users_by_id.get(interviewer_id)
        if not await _claim(db, ScheduledInterview, iv_id) or interviewer is None:
            continue
        sent += await _send_all(send, [interviewer], interview_reminder_text(name, starts_at, fmt, now))

    return sent


def telegram_sender(bot: Bot) -> Sender:
    async def send(telegram_id: int, text: str) -> bool:
        try:
            await bot.send_message(telegram_id, text)
            return True
        except Exception:
            # Например, сотрудник заблокировал бота: остальным всё равно отправляем.
            log.warning("Напоминание для %s не доставлено", telegram_id, exc_info=True)
            return False
    return send


async def run_reminder_loop() -> None:
    """Бесконечный цикл в процессе API. Ошибки логируются и не останавливают цикл."""
    settings = get_settings()
    if not settings.bot_token:
        # Без бота отправлять некуда; записи не помечаем, чтобы напоминания не потерялись.
        log.warning("BOT_TOKEN не задан: напоминания отключены")
        return
    interval = max(MIN_INTERVAL_SECONDS, settings.reminder_interval_seconds)
    bot = Bot(settings.bot_token)
    send = telegram_sender(bot)
    try:
        while True:
            try:
                async with SessionLocal() as db:
                    sent = await process_reminders(db, send)
                if sent:
                    log.info("Отправлено напоминаний: %s", sent)
            except Exception:
                log.exception("Ошибка отправки напоминаний")
            await asyncio.sleep(interval)
    finally:
        await bot.session.close()
