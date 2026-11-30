"""Отчёты по найму. Чистая логика без БД - легко тестировать.

Воронка считается по кандидатам, созданным за период: для каждого этапа -
сколько из них хоть раз до него дошли (по истории переходов `pipeline_events`),
а не только сколько стоят на нём сейчас. Так видно, где кандидаты «отваливаются».
"""
import csv
import io
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median

from app.core.timezone import as_utc, to_tashkent
from app.services.notifications import STAGE_LABELS_RU
from app.services.pipeline import Stage

# Основной путь кандидата. Стажировка необязательна, поэтому в цепочку конверсий не входит.
FUNNEL_PATH = (Stage.NEW, Stage.REVIEW, Stage.CONTACT, Stage.INTERVIEW, Stage.OFFER, Stage.HIRED)

MAX_PERIOD_DAYS = 366
DEFAULT_PERIOD_DAYS = 30
TOP_REASONS = 10


class InvalidPeriod(ValueError):
    pass


@dataclass(frozen=True)
class Period:
    start: date
    end: date  # включительно

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def resolve_period(date_from: date | None, date_to: date | None, today: date) -> Period:
    """Период отчёта. По умолчанию - последние 30 дней, не длиннее года и не в будущем."""
    end = date_to or today
    start = date_from or end - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
    if start > end:
        raise InvalidPeriod("Начало периода позже конца")
    if end > today:
        raise InvalidPeriod("Конец периода в будущем")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise InvalidPeriod(f"Период не длиннее {MAX_PERIOD_DAYS} дней")
    return Period(start, end)


def reached_counts(current: dict[int, str], transitions: Iterable[tuple[int, str]]) -> dict[str, int]:
    """Сколько кандидатов дошли до каждого этапа.

    current - текущий этап каждого кандидата периода; transitions - (кандидат, этап, куда перешёл).
    Каждый кандидат прошёл «Новый»; переходы чужих кандидатов и неизвестные этапы не считаются.
    """
    reached: dict[int, set[str]] = {cid: {Stage.NEW.value, stage} for cid, stage in current.items()}
    for cid, to_stage in transitions:
        if cid in reached:
            reached[cid].add(to_stage)
    counts = Counter(stage for stages in reached.values() for stage in stages)
    return {s.value: counts.get(s.value, 0) for s in Stage}


def conversions(reached: dict[str, int]) -> list[dict]:
    """Конверсия между соседними этапами основного пути, в процентах (одна цифра после запятой)."""
    steps = []
    for prev, nxt in zip(FUNNEL_PATH, FUNNEL_PATH[1:]):
        base = reached.get(prev.value, 0)
        passed = reached.get(nxt.value, 0)
        steps.append({
            "from_stage": prev.value,
            "to_stage": nxt.value,
            "rate": round(passed * 100 / base, 1) if base else None,
        })
    return steps


def top_reasons(reasons: Iterable[str], limit: int = TOP_REASONS) -> list[dict]:
    """Частые причины отказа. Одинаковые по смыслу записи («Дорого », «дорого») объединяются."""
    counts: Counter[str] = Counter()
    labels: dict[str, str] = {}
    for raw in reasons:
        text = " ".join(raw.split())
        if not text:
            continue
        key = text.casefold()
        counts[key] += 1
        labels.setdefault(key, text)
    return [{"reason": labels[key], "count": n} for key, n in counts.most_common(limit)]


def median_days_to_hire(pairs: Iterable[tuple[datetime, datetime]]) -> float | None:
    """Медиана дней от создания кандидата до найма. Ошибочные пары (найм раньше создания) пропускаются."""
    days = [
        (as_utc(hired) - as_utc(created)).total_seconds() / 86400
        for created, hired in pairs
        if as_utc(hired) >= as_utc(created)
    ]
    return round(median(days), 1) if days else None


# --- CSV ---

CSV_HEADER = ("ID", "ФИО", "Телефон", "Филиал", "Вакансия", "Этап", "Создан (Ташкент)")
# Excel и Google Таблицы исполняют ячейки, начинающиеся с этих символов, как формулы.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: object) -> str:
    """Защита от CSV-инъекций: текст, похожий на формулу, экранируется апострофом."""
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


@dataclass(frozen=True)
class CsvRow:
    id: int
    full_name: str
    phone: str | None
    branch: str
    vacancy: str | None
    stage: str
    created_at: datetime


def build_csv(rows: Iterable[CsvRow]) -> str:
    """CSV с разделителем «;» и BOM - так файл сразу открывается в Excel с кириллицей."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for r in rows:
        writer.writerow([
            r.id,
            safe_cell(r.full_name),
            safe_cell(r.phone),
            safe_cell(r.branch),
            safe_cell(r.vacancy),
            STAGE_LABELS_RU.get(r.stage, r.stage),
            to_tashkent(r.created_at).strftime("%d.%m.%Y %H:%M"),
        ])
    return buf.getvalue()
