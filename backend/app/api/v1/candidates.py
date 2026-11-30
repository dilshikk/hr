from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require
from app.core.database import get_session
from app.core.permissions import ALL_BRANCHES, Perm, Role, can_access_branch
from app.models import AuditLog, Candidate, PipelineEvent, User, Vacancy
from app.schemas.candidate import (
    AssigneeOut,
    CandidateDetailOut,
    CandidateEventOut,
    CandidateIn,
    CandidateOut,
    CandidateUpdate,
    ReminderIn,
    StageIn,
)
from app.services.candidates import (
    InvalidPhone,
    assigned_text,
    can_be_assignee,
    duplicate_message,
    find_duplicates,
    normalize_phone,
    search_filter,
)
from app.services.notifications import new_candidate_text, notify_branch, notify_user, stage_changed_text
from app.services.pipeline import InvalidTransition, check_transition
from app.services.vacancy import VacancyStatus

router = APIRouter(prefix="/api/v1/candidates", tags=["candidates"])

EVENTS_LIMIT = 100
ASSIGNEES_SCAN_LIMIT = 500


async def _get_allowed(db: AsyncSession, user: User, candidate_id: int) -> Candidate:
    cand = await db.get(Candidate, candidate_id)
    # 404 вместо 403, чтобы не раскрывать существование чужих записей (защита от IDOR).
    if not cand or not can_access_branch(user.role, user.branch_id, cand.branch_id):
        raise HTTPException(404, "Кандидат не найден")
    return cand


async def _detail(db: AsyncSession, cand: Candidate) -> CandidateDetailOut:
    assignee = await db.get(User, cand.assignee_id) if cand.assignee_id else None
    base = CandidateOut.model_validate(cand).model_dump()
    return CandidateDetailOut(**base, assignee_name=assignee.full_name if assignee else None)


def _phone_or_400(raw: str | None) -> str | None:
    try:
        return normalize_phone(raw)
    except InvalidPhone as exc:
        raise HTTPException(400, str(exc))


async def _check_vacancy(db: AsyncSession, vacancy_id: int, branch_id: int) -> None:
    vacancy = await db.get(Vacancy, vacancy_id)
    # Вакансия должна быть из того же филиала, иначе кандидат «утечёт» в чужой филиал.
    if not vacancy or vacancy.branch_id != branch_id:
        raise HTTPException(400, "Вакансия не найдена в этом филиале")
    if vacancy.status != VacancyStatus.OPEN:
        raise HTTPException(400, "Вакансия не открыта")


async def _check_assignee(db: AsyncSession, assignee_id: int, branch_id: int) -> User:
    assignee = await db.get(User, assignee_id)
    if not assignee or not can_be_assignee(assignee, branch_id):
        raise HTTPException(400, "Этот сотрудник не может быть ответственным за кандидата")
    return assignee


@router.get("", response_model=list[CandidateOut])
async def list_candidates(
    stage: str | None = None,
    q: str | None = Query(None, max_length=100),
    vacancy_id: int | None = None,
    assignee_id: int | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> list[Candidate]:
    query = select(Candidate).order_by(Candidate.id.desc()).limit(limit).offset(offset)
    if Role(user.role) not in ALL_BRANCHES:
        if user.branch_id is None:
            return []
        query = query.where(Candidate.branch_id == user.branch_id)
    if stage:
        query = query.where(Candidate.stage == stage)
    if q and q.strip():
        query = query.where(search_filter(q))
    if vacancy_id is not None:
        query = query.where(Candidate.vacancy_id == vacancy_id)
    if assignee_id is not None:
        query = query.where(Candidate.assignee_id == assignee_id)
    return list((await db.scalars(query)).all())


@router.post("", response_model=CandidateDetailOut, status_code=201)
async def create_candidate(
    body: CandidateIn,
    background: BackgroundTasks,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> CandidateDetailOut:
    if not can_access_branch(user.role, user.branch_id, body.branch_id):
        raise HTTPException(403, "Нет доступа к филиалу")
    phone = _phone_or_400(body.phone)
    if body.vacancy_id is not None:
        await _check_vacancy(db, body.vacancy_id, body.branch_id)
    assignee = await _check_assignee(db, body.assignee_id, body.branch_id) if body.assignee_id else None
    if not body.confirm_duplicate:
        duplicates = await find_duplicates(db, viewer=user, phone=phone)
        if duplicates:
            raise HTTPException(409, duplicate_message(duplicates))

    cand = Candidate(
        full_name=body.full_name, phone=phone, branch_id=body.branch_id,
        vacancy_id=body.vacancy_id, assignee_id=body.assignee_id, notes=body.notes,
    )
    db.add(cand)
    await db.flush()
    db.add(AuditLog(actor_id=user.id, action="candidate.create", target=str(cand.id)))
    await db.commit()
    # Уведомления уходят уже после сохранения и не влияют на ответ API.
    background.add_task(notify_branch, cand.branch_id, new_candidate_text(cand.full_name), user.id)
    if assignee and assignee.id != user.id:
        background.add_task(notify_user, assignee.telegram_id, assigned_text(cand.full_name))
    return await _detail(db, cand)


@router.get("/{candidate_id}", response_model=CandidateDetailOut)
async def get_candidate(
    candidate_id: int,
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> CandidateDetailOut:
    return await _detail(db, await _get_allowed(db, user, candidate_id))


@router.patch("/{candidate_id}", response_model=CandidateDetailOut)
async def update_candidate(
    candidate_id: int,
    body: CandidateUpdate,
    background: BackgroundTasks,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> CandidateDetailOut:
    cand = await _get_allowed(db, user, candidate_id)
    sent = body.model_fields_set
    changes: list[str] = []

    if body.full_name is not None and body.full_name != cand.full_name:
        cand.full_name = body.full_name
        changes.append("name")
    if "phone" in sent:
        phone = _phone_or_400(body.phone)
        if phone != cand.phone:
            cand.phone = phone
            changes.append("phone")
    if "vacancy_id" in sent and body.vacancy_id != cand.vacancy_id:
        if body.vacancy_id is not None:
            await _check_vacancy(db, body.vacancy_id, cand.branch_id)
        cand.vacancy_id = body.vacancy_id
        changes.append("vacancy")
    new_assignee: User | None = None
    if "assignee_id" in sent and body.assignee_id != cand.assignee_id:
        if body.assignee_id is not None:
            new_assignee = await _check_assignee(db, body.assignee_id, cand.branch_id)
        cand.assignee_id = body.assignee_id
        changes.append(f"assignee:{body.assignee_id}")
    if body.notes is not None and body.notes != cand.notes:
        cand.notes = body.notes
        changes.append("notes")

    if changes:
        db.add(AuditLog(
            actor_id=user.id, action="candidate.update", target=f"{cand.id} {','.join(changes)}"[:64],
        ))
        await db.commit()
        await db.refresh(cand)
    if new_assignee and new_assignee.id != user.id:
        background.add_task(notify_user, new_assignee.telegram_id, assigned_text(cand.full_name))
    return await _detail(db, cand)


@router.get("/{candidate_id}/events", response_model=list[CandidateEventOut])
async def candidate_events(
    candidate_id: int,
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> list[CandidateEventOut]:
    """История переходов по этапам, новые сверху."""
    cand = await _get_allowed(db, user, candidate_id)
    rows = await db.execute(
        select(PipelineEvent, User.full_name)
        .outerjoin(User, User.id == PipelineEvent.actor_id)
        .where(PipelineEvent.candidate_id == cand.id)
        .order_by(PipelineEvent.created_at.desc(), PipelineEvent.id.desc())
        .limit(EVENTS_LIMIT)
    )
    return [
        CandidateEventOut(
            id=event.id, from_stage=event.from_stage, to_stage=event.to_stage, reason=event.reason,
            actor_id=event.actor_id, actor_name=actor_name, created_at=event.created_at,
        )
        for event, actor_name in rows.all()
    ]


@router.get("/{candidate_id}/assignees", response_model=list[AssigneeOut])
async def candidate_assignees(
    candidate_id: int,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> list[User]:
    """Кого можно назначить ответственным. Рекрутерам список сотрудников (/employees) недоступен."""
    cand = await _get_allowed(db, user, candidate_id)
    users = (await db.scalars(
        select(User).where(User.is_active.is_(True)).order_by(User.full_name).limit(ASSIGNEES_SCAN_LIMIT)
    )).all()
    return [u for u in users if can_be_assignee(u, cand.branch_id)]


@router.post("/{candidate_id}/stage", response_model=CandidateDetailOut)
async def move_stage(
    candidate_id: int,
    body: StageIn,
    background: BackgroundTasks,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> CandidateDetailOut:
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
    return await _detail(db, cand)


@router.post("/{candidate_id}/reminder", response_model=CandidateDetailOut)
async def set_reminder(
    candidate_id: int,
    body: ReminderIn,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> CandidateDetailOut:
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
    return await _detail(db, cand)
