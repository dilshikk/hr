"""Блокировка сотрудников из бота (services/staff_admin) на тестовой базе."""
import pytest
from sqlalchemy import select

from app.models import AuditLog, AuthSession, User
from app.services.staff_admin import StaffError, get_actor, set_active
from conftest import BRANCH_A

pytestmark = pytest.mark.asyncio


async def test_block_and_unblock(client, maker, make_staff):
    hr = await make_staff("hr_admin")
    recruiter = await make_staff("recruiter", BRANCH_A)

    async with maker() as db:
        target = await set_active(db, hr.user, recruiter.id, False)
        assert target.is_active is False
        sessions = (await db.scalars(select(AuthSession).where(AuthSession.user_id == recruiter.id))).all()
        assert sessions and all(s.revoked for s in sessions)
        actions = (await db.scalars(select(AuditLog.target).where(AuditLog.action == "employee.update"))).all()
        assert f"{recruiter.id} active:True->False" in actions
        assert await get_actor(db, recruiter.user.telegram_id) is None

    # Блокировка сразу закрывает доступ и через API.
    assert (await client.get("/api/v1/me", headers=recruiter.headers)).status_code == 401

    async with maker() as db:
        assert (await set_active(db, hr.user, recruiter.id, True)).is_active is True
        assert (await get_actor(db, recruiter.user.telegram_id)) is not None


async def test_cannot_block_self(maker, make_staff):
    owner = await make_staff("owner")
    async with maker() as db:
        with pytest.raises(StaffError):
            await set_active(db, owner.user, owner.id, False)
        assert (await db.get(User, owner.id)).is_active


async def test_hr_admin_cannot_block_owner_or_hr_admin(maker, make_staff):
    hr = await make_staff("hr_admin")
    owner = await make_staff("owner")
    other_hr = await make_staff("hr_admin")
    async with maker() as db:
        for target in (owner, other_hr):
            with pytest.raises(StaffError):
                await set_active(db, hr.user, target.id, False)


@pytest.mark.parametrize("role", ["recruiter", "branch_manager", "viewer"])
async def test_regular_roles_cannot_block(maker, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    other = await make_staff("recruiter", BRANCH_A)
    async with maker() as db:
        with pytest.raises(StaffError):
            await set_active(db, me.user, other.id, False)


async def test_unknown_employee(maker, make_staff):
    owner = await make_staff("owner")
    async with maker() as db:
        with pytest.raises(StaffError):
            await set_active(db, owner.user, 9999, False)
