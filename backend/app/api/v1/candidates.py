from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require
from app.core.database import get_session
from app.core.permissions import ALL_BRANCHES, Perm, Role, can_access_branch
from app.models import AuditLog, Candidate, PipelineEvent, User, Vacancy
from app.schemas.candidate import CandidateIn, CandidateOut, ReminderIn, StageIn
from app.services.notifications import new_candidate_text, notify_branch, stage_changed_text
from app.services.pipeline import InvalidTransition, check_transition
from app.services.vacancy import VacancyStatus

router = APIRouter(prefix="/api/v1/candidates", tags=["candidates"])


async def _get_allowed(db: AsyncSession, user: User, candidate_id: int) -> Candidate:
    cand = await db.get(Candidate, candidate_id)
    # 404 вместо 403, чтобы не раскрывать существование чужих записей (защита от IDOR).
    if not cand or not can_access_branch(user.role, user.branch_id, cand.branch_id):
        raise HTTPException(404, "Кандидат не найден")
    return cand


@router.get("", response_model=list[CandidateOut])
async def list_candidates(
    stage: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> list[Candidate]:
    q = select(Candidate).order_by(Candidate.id.desc()).limit(limit).offset(offset)
    if Role(user.role) not in ALL_BRANCHES:
        if user.branch_id is None:
            return []
        q = q.where(Candidate.branch_id == user.branch_id)
    if stage:
        q = q.where(Candidate.stage == stage)
    return list((await db.scalars(q)).all())


@router.post("", response_model=CandidateOut, status_code=201)
async def create_candidate(
    body: CandidateIn,
    background: BackgroundTasks,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> Candidate:
    if not can_access_branch(user.role, user.branch_id, body.branch_id):
        raise HTTPException(403, "Нет доступа к филиалу")
    if body.vacancy_id is not None:
        vacancy = await db.get(Vacancy, body.vacancy_id)
        # Вакансия должна быть из того же филиала, иначе кандидат «утечёт» в чужой филиал.
        if not vacancy or vacancy.branch_id != body.branch_id:
            raise HTTPException(400, "Вакансия не найдена в этом филиале")
        if vacancy.status != VacancyStatus.OPEN:
            raise HTTPException(400, "Вакансия не открыта")
    cand = Candidate(**body.model_dump())
    db.add(cand)
    await db.flush()
    db.add(AuditLog(actor_id=user.id, action="candidate.create", target=str(cand.id)))
    await db.commit()
    # Уведомление уходит уже после сохранения и не влияет на ответ API.
    background.add_task(notify_branch, cand.branch_id, new_candidate_text(cand.full_name), user.id)
    return cand


@router.get("/{candidate_id}", response_model=CandidateOut)
async def get_candidate(
    candidate_id: int,
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> Candidate:
    return await _get_allowed(db, user, candidate_id)


@router.post("/{candidate_id}/stage", response_model=CandidateOut)
async def move_stage(
    candidate_id: int,
    body: StageIn,
    background: BackgroundTasks,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> Candidate:
    cand = await _get_allowed(db, user, candidate_id)
    old_stage = cand.stage
    try:
        new_stage = check_transition(old_stage, body.stage, body.reason)
    except InvalidTransition as exc:
        raise HTTPException(400, str(exc))

    # Условное обновление: применится, только если этап не успели изменить параллельно.
    result = await db.execute(
        update(Candidate)
        .where(Candidate.id == cand.id, Candidate.stage == old_stage)
        .values(stage=new_stage.value)
    )
    if result.rowcount != 1:
        await db.rollback()
        raise HTTPException(409, "Этап уже изменён другим сотрудником. Обновите карточку")

    db.add(PipelineEvent(
        candidate_id=cand.id, actor_id=user.id,
        from_stage=old_stage, to_stage=new_stage.value, reason=body.reason,
    ))
    db.add(AuditLog(
        actor_id=user.id, action="candidate.stage",
        target=f"{cand.id} {old_stage}->{new_stage.value}"[:64],
    ))
    await db.commit()
    await db.refresh(cand)
    text = stage_changed_text(cand.full_name, old_stage, new_stage.value, body.reason)
    background.add_task(notify_branch, cand.branch_id, text, user.id)
    return cand


@router.post("/{candidate_id}/reminder", response_model=CandidateOut)
async def set_reminder(
    candidate_id: int,
    body: ReminderIn,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> Candidate:
    """Ставит или снимает напоминание «связаться с кандидатом»."""
    cand = await _get_allowed(db, user, candidate_id)
    cand.next_contact_at = body.next_contact_at
    cand.next_contact_note = body.note.strip() if body.next_contact_at else ""
    # Новая дата - новое напоминание, даже если по старой уже отправили.
    cand.reminder_sent = False
    db.add(AuditLog(
        actor_id=user.id, action="candidate.reminder",
        target=f"{cand.id} {body.next_contact_at.isoformat() if body.next_contact_at else 'off'}"[:64],
    ))
    await db.commit()
    await db.refresh(cand)
    return cand
