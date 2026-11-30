"""Отчёты по найму: сводка за период и выгрузка кандидатов в CSV.

Изоляция филиалов как везде: Owner и HR Admin видят все филиалы (и могут выбрать один),
остальные роли - только свой, параметр branch_id для них игнорируется.
"""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require
from app.core.database import get_session
from app.core.permissions import ALL_BRANCHES, Perm, Role
from app.core.timezone import TASHKENT, to_tashkent
from app.models import AuditLog, Branch, Candidate, PipelineEvent, User, Vacancy, utcnow
from app.schemas.report import ReportSummaryOut
from app.services.pipeline import Stage
from app.services.reports import (
    CsvRow,
    InvalidPeriod,
    Period,
    build_csv,
    conversions,
    median_days_to_hire,
    reached_counts,
    resolve_period,
    top_reasons,
)

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

CSV_MAX_ROWS = 10_000


def _period(date_from: date | None, date_to: date | None) -> Period:
    try:
        return resolve_period(date_from, date_to, to_tashkent(utcnow()).date())
    except InvalidPeriod as exc:
        raise HTTPException(400, str(exc))


def _bounds(period: Period) -> tuple[datetime, datetime]:
    """Границы периода в UTC: дни считаются по Ташкенту, конец - исключительно."""
    start = datetime.combine(period.start, time.min, TASHKENT)
    end = datetime.combine(period.end + timedelta(days=1), time.min, TASHKENT)
    return start, end


def _branch_scope(user: User, branch_id: int | None) -> int | None | bool:
    """Филиал для отчёта: число, None (все филиалы) или False (смотреть нечего)."""
    if Role(user.role) in ALL_BRANCHES:
        return branch_id
    return user.branch_id if user.branch_id is not None else False


def _branch_label(branch: int | None | bool) -> str:
    if branch is False:
        return "none"
    return "all" if branch is None else str(branch)


def _scoped(q: Select, branch: int | None) -> Select:
    return q if branch is None else q.where(Candidate.branch_id == branch)


def _empty(period: Period, branch: int | None) -> dict:
    zero = {s.value: 0 for s in Stage}
    return {
        "date_from": period.start, "date_to": period.end, "branch_id": branch,
        "created": 0, "reached": zero, "current": zero, "conversions": conversions(zero),
        "hired_in_period": 0, "median_days_to_hire": None, "rejection_reasons": [],
    }


@router.get("/summary", response_model=ReportSummaryOut)
async def summary(
    date_from: date | None = None,
    date_to: date | None = None,
    branch_id: int | None = Query(None, ge=1),
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> dict:
    period = _period(date_from, date_to)
    branch = _branch_scope(user, branch_id)
    if branch is False:
        return _empty(period, None)
    start, end = _bounds(period)
    in_period = (Candidate.created_at >= start, Candidate.created_at < end)

    # Кандидаты периода и их путь по воронке.
    current = dict((await db.execute(_scoped(select(Candidate.id, Candidate.stage).where(*in_period), branch))).all())
    transitions = (await db.execute(_scoped(
        select(PipelineEvent.candidate_id, PipelineEvent.to_stage)
        .join(Candidate, Candidate.id == PipelineEvent.candidate_id)
        .where(*in_period), branch,
    ))).all()
    reached = reached_counts(current, transitions)
    current_counts = {s.value: 0 for s in Stage}
    for stage in current.values():
        if stage in current_counts:
            current_counts[stage] += 1

    # События периода: наймы и отказы, независимо от того, когда пришёл кандидат.
    event_in_period = (PipelineEvent.created_at >= start, PipelineEvent.created_at < end)
    hires = (await db.execute(_scoped(
        select(Candidate.created_at, PipelineEvent.created_at)
        .join(Candidate, Candidate.id == PipelineEvent.candidate_id)
        .where(PipelineEvent.to_stage == Stage.HIRED.value, *event_in_period), branch,
    ))).all()
    reasons = (await db.scalars(_scoped(
        select(PipelineEvent.reason)
        .join(Candidate, Candidate.id == PipelineEvent.candidate_id)
        .where(PipelineEvent.to_stage == Stage.REJECTED.value, *event_in_period), branch,
    ))).all()

    return {
        "date_from": period.start, "date_to": period.end, "branch_id": branch,
        "created": len(current), "reached": reached, "current": current_counts,
        "conversions": conversions(reached),
        "hired_in_period": len(hires), "median_days_to_hire": median_days_to_hire(hires),
        "rejection_reasons": top_reasons(reasons),
    }


@router.get("/candidates.csv")
async def export_candidates(
    date_from: date | None = None,
    date_to: date | None = None,
    branch_id: int | None = Query(None, ge=1),
    user: User = Depends(require(Perm.EXPORT)),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Выгрузка кандидатов, созданных за период. Каждая выгрузка пишется в журнал."""
    period = _period(date_from, date_to)
    branch = _branch_scope(user, branch_id)
    rows: list[CsvRow] = []
    if branch is not False:
        start, end = _bounds(period)
        q = _scoped(
            select(Candidate, Branch.name, Vacancy.title)
            .join(Branch, Branch.id == Candidate.branch_id)
            .outerjoin(Vacancy, Vacancy.id == Candidate.vacancy_id)
            .where(Candidate.created_at >= start, Candidate.created_at < end)
            .order_by(Candidate.id)
            .limit(CSV_MAX_ROWS + 1),
            branch,
        )
        result = (await db.execute(q)).all()
        if len(result) > CSV_MAX_ROWS:
            raise HTTPException(400, f"Слишком много строк (больше {CSV_MAX_ROWS}). Сократите период")
        rows = [
            CsvRow(c.id, c.full_name, c.phone, branch_name, vacancy_title, c.stage, c.created_at)
            for c, branch_name, vacancy_title in result
        ]

    db.add(AuditLog(
        actor_id=user.id, action="report.export",
        target=f"{period.start}..{period.end} b={_branch_label(branch)} n={len(rows)}"[:64],
    ))
    await db.commit()
    filename = f"candidates_{period.start}_{period.end}.csv"
    return Response(
        content=build_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )
