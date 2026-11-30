"""Права ролей через HTTP: viewer только читает, выгрузка и сотрудники — только руководству."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import AuditLog, AuthSession, Candidate, User, utcnow
from conftest import BRANCH_A, BRANCH_B

pytestmark = pytest.mark.asyncio


async def test_viewer_can_read_but_not_write(client, seed, make_staff):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    viewer = await make_staff("viewer", BRANCH_A)
    assert (await client.get("/api/v1/candidates/1", headers=viewer.headers)).status_code == 200

    writes = [
        ("POST", "/api/v1/candidates", {"full_name": "Новый", "branch_id": BRANCH_A}),
        ("PATCH", "/api/v1/candidates/1", {"notes": "x"}),
        ("POST", "/api/v1/candidates/1/stage", {"stage": "review"}),
        ("POST", "/api/v1/candidates/1/reminder", {"next_contact_at": None}),
        ("POST", "/api/v1/vacancies", {"title": "Повар", "branch_id": BRANCH_A}),
        ("POST", "/api/v1/schedule", {
            "candidate_id": 1, "interviewer_id": viewer.id,
            "starts_at": (utcnow() + timedelta(days=1)).isoformat(),
        }),
    ]
    for method, url, body in writes:
        r = await client.request(method, url, json=body, headers=viewer.headers)
        assert r.status_code == 403, (method, url, r.text)


@pytest.mark.parametrize("role", ["recruiter", "branch_manager"])
async def test_branch_roles_cannot_manage_vacancies(client, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    r = await client.post("/api/v1/vacancies", json={"title": "Повар", "branch_id": BRANCH_A}, headers=me.headers)
    assert r.status_code == 403


# --- выгрузка CSV ---

@pytest.mark.parametrize("role", ["recruiter", "branch_manager", "viewer"])
async def test_export_is_forbidden_without_permission(client, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    assert (await client.get("/api/v1/reports/candidates.csv", headers=me.headers)).status_code == 403


@pytest.mark.parametrize("role", ["owner", "hr_admin"])
async def test_export_is_allowed_and_audited(client, seed, make_staff, maker, role):
    await seed(Candidate(id=1, full_name="=HYPERLINK()", branch_id=BRANCH_A))
    me = await make_staff(role)
    r = await client.get("/api/v1/reports/candidates.csv", headers=me.headers)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "'=HYPERLINK()" in r.text  # формула экранирована
    async with maker() as db:
        actions = (await db.scalars(select(AuditLog.action).where(AuditLog.actor_id == me.id))).all()
    assert "report.export" in actions


# --- сотрудники ---

@pytest.mark.parametrize("role", ["recruiter", "branch_manager", "viewer"])
async def test_employees_closed_for_regular_roles(client, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    other = await make_staff("recruiter", BRANCH_A)
    assert (await client.get("/api/v1/employees", headers=me.headers)).status_code == 403
    patch = await client.patch(f"/api/v1/employees/{other.id}", json={"is_active": False}, headers=me.headers)
    assert patch.status_code == 403


async def test_hr_admin_cannot_touch_owner_or_grant_admin_roles(client, make_staff):
    hr = await make_staff("hr_admin")
    owner = await make_staff("owner")
    other_hr = await make_staff("hr_admin")
    recruiter = await make_staff("recruiter", BRANCH_A)

    forbidden = [
        (owner.id, {"is_active": False}),
        (owner.id, {"role": "viewer"}),
        (other_hr.id, {"branch_id": BRANCH_A}),
        (recruiter.id, {"role": "hr_admin"}),
        (recruiter.id, {"role": "owner"}),
        (hr.id, {"role": "owner"}),  # себя повысить нельзя
    ]
    for target_id, body in forbidden:
        r = await client.patch(f"/api/v1/employees/{target_id}", json=body, headers=hr.headers)
        assert r.status_code == 403, (target_id, body, r.text)

    reset = await client.post(f"/api/v1/employees/{owner.id}/reset-2fa", headers=hr.headers)
    assert reset.status_code == 403


async def test_hr_admin_moves_recruiter_and_old_session_stops_working(client, make_staff, maker):
    hr = await make_staff("hr_admin")
    recruiter = await make_staff("recruiter", BRANCH_A)
    assert (await client.get("/api/v1/me", headers=recruiter.headers)).status_code == 200

    r = await client.patch(f"/api/v1/employees/{recruiter.id}", json={"branch_id": BRANCH_B}, headers=hr.headers)
    assert r.status_code == 200, r.text
    assert r.json()["branch_id"] == BRANCH_B

    # Старая сессия отозвана: сотрудник заходит заново уже с новыми правами.
    assert (await client.get("/api/v1/me", headers=recruiter.headers)).status_code == 401
    async with maker() as db:
        actions = (await db.scalars(select(AuditLog.action).where(AuditLog.actor_id == hr.id))).all()
    assert "employee.update" in actions


async def test_owner_manages_anyone_except_self(client, make_staff, maker):
    owner = await make_staff("owner")
    recruiter = await make_staff("recruiter", BRANCH_A)
    r = await client.patch(f"/api/v1/employees/{recruiter.id}", json={"role": "hr_admin"}, headers=owner.headers)
    assert r.status_code == 200 and r.json()["role"] == "hr_admin"

    me = await client.patch(f"/api/v1/employees/{owner.id}", json={"is_active": False}, headers=owner.headers)
    assert me.status_code == 403
    async with maker() as db:
        assert (await db.get(User, owner.id)).is_active


async def test_unknown_branch_is_rejected(client, make_staff):
    owner = await make_staff("owner")
    recruiter = await make_staff("recruiter", BRANCH_A)
    r = await client.patch(f"/api/v1/employees/{recruiter.id}", json={"branch_id": 999}, headers=owner.headers)
    assert r.status_code == 400


async def test_only_owner_creates_branches(client, make_staff):
    hr = await make_staff("hr_admin")
    owner = await make_staff("owner")
    assert (await client.post("/api/v1/branches", json={"name": "Сергели"}, headers=hr.headers)).status_code == 403
    assert (await client.post("/api/v1/branches", json={"name": "Сергели"}, headers=owner.headers)).status_code == 201
    assert (await client.post("/api/v1/branches", json={"name": "Сергели"}, headers=owner.headers)).status_code == 409


async def test_revoked_sessions_are_not_counted_by_accident(maker, make_staff):
    """Фабрика создаёт ровно одну активную сессию: на это опираются проверки отзыва выше."""
    staff = await make_staff("recruiter", BRANCH_A)
    async with maker() as db:
        rows = (await db.scalars(select(AuthSession).where(AuthSession.user_id == staff.id))).all()
    assert len(rows) == 1 and not rows[0].revoked
