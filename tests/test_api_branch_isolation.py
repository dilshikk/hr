"""Изоляция филиалов через HTTP: подмена ID или параметра не даёт чужих данных (ТЗ, критерий RBAC)."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models import Candidate, ScheduledInterview, Vacancy, utcnow
from conftest import BRANCH_A, BRANCH_B

pytestmark = pytest.mark.asyncio

# Роли, которые видят только свой филиал и могут работать с кандидатами.
LOCAL_ROLES = ["recruiter", "branch_manager"]
OWN, FOREIGN = 1, 2  # ID записей филиалов A и B


@pytest_asyncio.fixture
async def world(seed, make_staff) -> SimpleNamespace:
    interviewer_a = await make_staff("recruiter", BRANCH_A)
    interviewer_b = await make_staff("recruiter", BRANCH_B)
    await seed(
        Vacancy(id=OWN, title="Официант", branch_id=BRANCH_A, status="open"),
        Vacancy(id=FOREIGN, title="Повар", branch_id=BRANCH_B, status="open"),
    )
    await seed(
        Candidate(id=OWN, full_name="Лола", phone="+998901111111", branch_id=BRANCH_A),
        Candidate(id=FOREIGN, full_name="Камола", phone="+998902222222", branch_id=BRANCH_B),
    )
    start = utcnow() + timedelta(days=1)
    await seed(
        ScheduledInterview(id=OWN, candidate_id=OWN, branch_id=BRANCH_A,
                           interviewer_id=interviewer_a.id, starts_at=start),
        ScheduledInterview(id=FOREIGN, candidate_id=FOREIGN, branch_id=BRANCH_B,
                           interviewer_id=interviewer_b.id, starts_at=start),
    )
    return SimpleNamespace(interviewer_a=interviewer_a, interviewer_b=interviewer_b)


def ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return sorted(item["id"] for item in response.json())


@pytest.mark.parametrize("role", LOCAL_ROLES)
async def test_foreign_candidate_returns_404_everywhere(client, world, make_staff, maker, role):
    me = await make_staff(role, BRANCH_A)
    attempts = [
        ("GET", f"/api/v1/candidates/{FOREIGN}", None),
        ("PATCH", f"/api/v1/candidates/{FOREIGN}", {"notes": "взлом"}),
        ("POST", f"/api/v1/candidates/{FOREIGN}/stage", {"stage": "review"}),
        ("GET", f"/api/v1/candidates/{FOREIGN}/events", None),
        ("GET", f"/api/v1/candidates/{FOREIGN}/assignees", None),
        ("POST", f"/api/v1/candidates/{FOREIGN}/reminder", {"next_contact_at": None}),
    ]
    for method, url, body in attempts:
        r = await client.request(method, url, json=body, headers=me.headers)
        # 404, а не 403: по ответу нельзя узнать, что запись с таким ID существует.
        assert r.status_code == 404, (method, url, r.text)

    assert (await client.get(f"/api/v1/candidates/{OWN}", headers=me.headers)).status_code == 200
    async with maker() as db:
        foreign = await db.get(Candidate, FOREIGN)
    assert foreign.stage == "new" and foreign.notes == ""


@pytest.mark.parametrize("role", LOCAL_ROLES)
async def test_lists_contain_only_own_branch(client, world, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    assert ids(await client.get("/api/v1/candidates", headers=me.headers)) == [OWN]
    assert ids(await client.get("/api/v1/vacancies", headers=me.headers)) == [OWN]
    assert ids(await client.get("/api/v1/schedule", headers=me.headers)) == [OWN]
    # Поиск по телефону чужого кандидата ничего не находит.
    found = await client.get("/api/v1/candidates", params={"q": "902222222"}, headers=me.headers)
    assert ids(found) == []


@pytest.mark.parametrize("role", LOCAL_ROLES)
async def test_cannot_write_into_foreign_branch(client, world, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    into_b = await client.post(
        "/api/v1/candidates", json={"full_name": "Новый", "branch_id": BRANCH_B}, headers=me.headers,
    )
    assert into_b.status_code == 403

    foreign_vacancy = await client.post(
        "/api/v1/candidates",
        json={"full_name": "Новый", "branch_id": BRANCH_A, "vacancy_id": FOREIGN},
        headers=me.headers,
    )
    assert foreign_vacancy.status_code == 400

    foreign_assignee = await client.post(
        "/api/v1/candidates",
        json={"full_name": "Новый", "branch_id": BRANCH_A, "assignee_id": world.interviewer_b.id},
        headers=me.headers,
    )
    assert foreign_assignee.status_code == 400

    move_to_foreign_vacancy = await client.patch(
        f"/api/v1/candidates/{OWN}", json={"vacancy_id": FOREIGN}, headers=me.headers,
    )
    assert move_to_foreign_vacancy.status_code == 400


@pytest.mark.parametrize("role", LOCAL_ROLES)
async def test_foreign_interview_is_hidden(client, world, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    assert (await client.post(f"/api/v1/schedule/{FOREIGN}/cancel", headers=me.headers)).status_code == 404
    score = await client.post(f"/api/v1/schedule/{FOREIGN}/score", json={"score": 5}, headers=me.headers)
    assert score.status_code == 404
    create = await client.post(
        "/api/v1/schedule",
        json={
            "candidate_id": FOREIGN,
            "interviewer_id": me.id,
            "starts_at": (utcnow() + timedelta(days=2)).isoformat(),
        },
        headers=me.headers,
    )
    assert create.status_code == 404


@pytest.mark.parametrize("role", LOCAL_ROLES)
async def test_bot_interviews_are_closed_for_branch_roles(client, make_staff, role):
    # У интервью из бота нет филиала, поэтому их видят только Owner и HR Admin.
    me = await make_staff(role, BRANCH_A)
    assert (await client.get("/api/v1/interviews", headers=me.headers)).status_code == 403
    assert (await client.get("/api/v1/interviews/1", headers=me.headers)).status_code == 403


@pytest.mark.parametrize("role", LOCAL_ROLES)
async def test_report_ignores_foreign_branch_parameter(client, world, make_staff, role):
    me = await make_staff(role, BRANCH_A)
    r = await client.get("/api/v1/reports/summary", params={"branch_id": BRANCH_B}, headers=me.headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["branch_id"] == BRANCH_A
    assert body["created"] == 1  # только кандидат филиала A


async def test_employee_without_branch_sees_nothing(client, world, make_staff):
    me = await make_staff("recruiter", None)
    for url in ("/api/v1/candidates", "/api/v1/vacancies", "/api/v1/schedule"):
        assert ids(await client.get(url, headers=me.headers)) == [], url
    assert (await client.get(f"/api/v1/candidates/{OWN}", headers=me.headers)).status_code == 404
    report = await client.get("/api/v1/reports/summary", headers=me.headers)
    assert report.status_code == 200 and report.json()["created"] == 0


@pytest.mark.parametrize("role", ["owner", "hr_admin"])
async def test_owner_and_hr_admin_see_all_branches(client, world, make_staff, role):
    me = await make_staff(role)
    assert ids(await client.get("/api/v1/candidates", headers=me.headers)) == [OWN, FOREIGN]
    assert (await client.get(f"/api/v1/candidates/{FOREIGN}", headers=me.headers)).status_code == 200
    one = await client.get("/api/v1/reports/summary", params={"branch_id": BRANCH_B}, headers=me.headers)
    assert one.json()["branch_id"] == BRANCH_B and one.json()["created"] == 1
