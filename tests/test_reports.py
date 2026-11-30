from datetime import date, datetime, timedelta, timezone

import pytest

from app.services.pipeline import Stage
from app.services.reports import (
    CsvRow,
    InvalidPeriod,
    build_csv,
    conversions,
    median_days_to_hire,
    reached_counts,
    resolve_period,
    safe_cell,
    top_reasons,
)

TODAY = date(2026, 11, 30)


# --- Период ---

def test_default_period_is_last_30_days():
    p = resolve_period(None, None, TODAY)
    assert p.end == TODAY and p.days == 30


def test_period_start_after_end_is_rejected():
    with pytest.raises(InvalidPeriod):
        resolve_period(date(2026, 11, 10), date(2026, 11, 1), TODAY)


def test_period_in_future_is_rejected():
    with pytest.raises(InvalidPeriod):
        resolve_period(None, TODAY + timedelta(days=1), TODAY)


def test_period_longer_than_a_year_is_rejected():
    with pytest.raises(InvalidPeriod):
        resolve_period(date(2025, 1, 1), TODAY, TODAY)


# --- Воронка ---

def test_reached_counts_uses_history_not_only_current_stage():
    current = {1: "rejected", 2: "hired", 3: "new"}
    transitions = [(1, "review"), (1, "contact"), (1, "rejected"),
                   (2, "review"), (2, "contact"), (2, "interview"), (2, "offer"), (2, "hired")]
    r = reached_counts(current, transitions)
    assert r["new"] == 3
    assert r["review"] == 2 and r["contact"] == 2
    assert r["interview"] == 1 and r["hired"] == 1
    assert r["rejected"] == 1


def test_transitions_of_candidates_outside_period_are_ignored():
    r = reached_counts({1: "new"}, [(99, "hired")])
    assert r["hired"] == 0


def test_unknown_stage_is_not_reported():
    r = reached_counts({1: "mystery"}, [])
    assert "mystery" not in r and r["new"] == 1
    assert set(r) == {s.value for s in Stage}


def test_conversions_rate_and_empty_base():
    reached = {"new": 10, "review": 5, "contact": 0, "interview": 0, "offer": 0, "hired": 0}
    steps = conversions(reached)
    assert steps[0] == {"from_stage": "new", "to_stage": "review", "rate": 50.0}
    # Делить на ноль нельзя: конверсия неизвестна, а не 0%.
    assert steps[2]["rate"] is None
    assert [s["to_stage"] for s in steps] == ["review", "contact", "interview", "offer", "hired"]


# --- Причины отказа ---

def test_reasons_are_grouped_case_and_space_insensitive():
    result = top_reasons(["Дорого", " дорого ", "Не вышел   на связь", "не вышел на связь", "дорого", ""])
    assert result[0] == {"reason": "Дорого", "count": 3}
    assert result[1] == {"reason": "Не вышел на связь", "count": 2}


def test_reasons_limit():
    assert len(top_reasons([f"r{i}" for i in range(20)], limit=5)) == 5


# --- Время до найма ---

def test_median_days_to_hire_skips_broken_pairs_and_naive_dates():
    t = datetime(2026, 11, 1, tzinfo=timezone.utc)
    pairs = [
        (t, t + timedelta(days=4)),
        (t.replace(tzinfo=None), t + timedelta(days=10)),  # из SQLite без пояса
        (t, t - timedelta(days=1)),  # найм раньше создания - пропускаем
    ]
    assert median_days_to_hire(pairs) == 7.0
    assert median_days_to_hire([]) is None


# --- CSV ---

@pytest.mark.parametrize("value", ["=HYPERLINK(\"x\")", "+998901234567", "-1", "@SUM(A1)"])
def test_formula_like_cells_are_escaped(value):
    assert safe_cell(value) == "'" + value


def test_plain_and_empty_cells_are_kept():
    assert safe_cell("Иван") == "Иван"
    assert safe_cell(None) == ""


def test_csv_has_bom_header_russian_stage_and_tashkent_time():
    row = CsvRow(7, "Иван Петров", "+998901112233", "Чиланзар", None, "interview",
                 datetime(2026, 11, 1, 20, 30, tzinfo=timezone.utc))
    text = build_csv([row])
    assert text.startswith("\ufeffID;ФИО;")
    line = text.splitlines()[1]
    assert line == "7;Иван Петров;'+998901112233;Чиланзар;;Собеседование;02.11.2026 01:30"
