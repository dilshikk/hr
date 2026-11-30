"""Карточка кандидата через HTTP (добираем отложенное из #20): дубли, телефон, ответственный, история."""
import pytest

from app.models import Candidate
from conftest import BRANCH_A, BRANCH_B

pytestmark = pytest.mark.asyncio


async def test_duplicate_phone_needs_confirmation(client, seed, make_staff):
    await seed(Candidate(id=1, full_name="Лола", phone="+998901111111", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)
    body = {"full_name": "Лола М.", "phone": "90 111 11 11", "branch_id": BRANCH_A}

    first = await client.post("/api/v1/candidates", json=body, headers=me.headers)
    assert first.status_code == 409
    assert "Лола (№1)" in first.json()["detail"]

    confirmed = await client.post("/api/v1/candidates", json={**body, "confirm_duplicate": True}, headers=me.headers)
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["phone"] == "+998901111111"


async def test_duplicate_in_foreign_branch_is_not_revealed(client, seed, make_staff):
    await seed(Candidate(id=1, full_name="Камола", phone="+998902222222", branch_id=BRANCH_B))
    me = await make_staff("recruiter", BRANCH_A)
    r = await client.post(
        "/api/v1/candidates",
        json={"full_name": "Новая", "phone": "+998902222222", "branch_id": BRANCH_A},
        headers=me.headers,
    )
    assert r.status_code == 201
    assert "Камола" not in r.text


async def test_invalid_phone_is_400(client, make_staff):
    me = await make_staff("recruiter", BRANCH_A)
    r = await client.post(
        "/api/v1/candidates", json={"full_name": "Лола", "phone": "=cmd", "branch_id": BRANCH_A}, headers=me.headers,
    )
    assert r.status_code == 400


async def test_assignee_gets_personal_message(client, env, seed, make_staff):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)
    colleague = await make_staff("branch_manager", BRANCH_A)

    r = await client.patch("/api/v1/candidates/1", json={"assignee_id": colleague.id}, headers=me.headers)
    assert r.status_code == 200, r.text
    assert r.json()["assignee_name"] == colleague.user.full_name
    assert env.personal == [(colleague.user.telegram_id, "Вам назначен кандидат: Лола")]

    # Назначил себя - сообщение не нужно.
    await client.patch("/api/v1/candidates/1", json={"assignee_id": me.id}, headers=me.headers)
    assert len(env.personal) == 1


async def test_assignees_list_has_only_branch_writers(client, seed, make_staff):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)
    owner = await make_staff("owner")
    await make_staff("recruiter", BRANCH_B)
    await make_staff("viewer", BRANCH_A)
    await make_staff("recruiter", BRANCH_A, active=False)

    r = await client.get("/api/v1/candidates/1/assignees", headers=me.headers)
    assert r.status_code == 200
    assert sorted(u["id"] for u in r.json()) == sorted([me.id, owner.id])


async def test_stage_history_and_rejection_reason(client, env, seed, make_staff):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)

    moved = await client.post("/api/v1/candidates/1/stage", json={"stage": "review"}, headers=me.headers)
    assert moved.status_code == 200 and moved.json()["stage"] == "review"
    no_reason = await client.post("/api/v1/candidates/1/stage", json={"stage": "rejected"}, headers=me.headers)
    assert no_reason.status_code == 400
    skip = await client.post("/api/v1/candidates/1/stage", json={"stage": "hired"}, headers=me.headers)
    assert skip.status_code == 400

    events = (await client.get("/api/v1/candidates/1/events", headers=me.headers)).json()
    assert [(e["from_stage"], e["to_stage"], e["actor_id"]) for e in events] == [("new", "review", me.id)]
    assert env.branch and env.branch[0][0] == BRANCH_A
