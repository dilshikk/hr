"""Вход через HTTP: initData, сессии и второй шаг (2FA) для Owner и HR Admin."""
import time
from datetime import timedelta

import pyotp
import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.totp import STEP_SECONDS, encrypt_secret, hash_recovery_code, make_challenge, new_secret
from app.models import AuditLog, RecoveryCode, User, UserTotp
from conftest import BOT_TOKEN, BRANCH_A, SESSION_SECRET, TOTP_KEY

pytestmark = pytest.mark.asyncio

RECOVERY = "abcd1234-ef567890"


async def login(client, init_data: str):
    return await client.post("/api/v1/auth/telegram", json={"init_data": init_data})


# --- initData ---

async def test_valid_init_data_gives_working_session(client, init_data, make_staff):
    recruiter = await make_staff("recruiter", BRANCH_A)
    r = await login(client, init_data(recruiter.user.telegram_id))
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    me = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["id"] == recruiter.id


async def test_new_telegram_user_becomes_viewer(client, init_data):
    r = await login(client, init_data(777))
    assert r.status_code == 200 and r.json()["role"] == "viewer"


async def test_admin_ids_become_owner_and_need_2fa_setup(client, init_data, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_ids", "888")
    r = await login(client, init_data(888))
    body = r.json()
    assert r.status_code == 200 and body["role"] == "owner"
    # Без второго шага сессия не выдаётся.
    assert body["token"] is None and body["twofa"] == "setup" and body["challenge"]


@pytest.mark.parametrize("case", ["forged", "tampered", "expired", "no_hash", "garbage"])
async def test_bad_init_data_is_rejected(client, init_data, maker, case):
    data = {
        "forged": lambda: init_data(42, token="999:OTHER"),
        "tampered": lambda: init_data(42).replace("Ali", "Eve"),
        "expired": lambda: init_data(42, auth_date=int(time.time()) - 7200),
        "no_hash": lambda: init_data(42).split("&hash=")[0],
        "garbage": lambda: "hello",
    }[case]()
    r = await login(client, data)
    assert r.status_code == 401
    async with maker() as db:
        # Отклонённая попытка не создаёт сотрудника.
        assert await db.scalar(select(func.count()).select_from(User)) == 0


async def test_blocked_employee_cannot_log_in(client, init_data, make_staff):
    blocked = await make_staff("recruiter", BRANCH_A, active=False)
    assert (await login(client, init_data(blocked.user.telegram_id))).status_code == 403


async def test_login_rate_limit(client, init_data):
    bad = init_data(42, token="999:OTHER")
    for _ in range(10):
        assert (await login(client, bad)).status_code == 401
    assert (await login(client, bad)).status_code == 429


# --- сессии ---

async def test_session_checks(client, make_staff):
    assert (await client.get("/api/v1/me")).status_code == 401
    assert (await client.get("/api/v1/me", headers={"Authorization": "Bearer nope"})).status_code == 401

    expired = await make_staff("recruiter", BRANCH_A, session_ttl=timedelta(minutes=-1))
    assert (await client.get("/api/v1/me", headers=expired.headers)).status_code == 401

    blocked = await make_staff("recruiter", BRANCH_A, active=False)
    assert (await client.get("/api/v1/me", headers=blocked.headers)).status_code == 403


async def test_logout_revokes_session(client, make_staff):
    me = await make_staff("recruiter", BRANCH_A)
    assert (await client.post("/api/v1/auth/logout", headers=me.headers)).status_code == 200
    assert (await client.get("/api/v1/me", headers=me.headers)).status_code == 401


# --- 2FA ---

async def owner_with_2fa(maker, make_staff):
    owner = await make_staff("owner")
    secret = new_secret()
    async with maker() as db:
        db.add(UserTotp(user_id=owner.id, secret_enc=encrypt_secret(secret, TOTP_KEY), confirmed=True))
        db.add(RecoveryCode(user_id=owner.id, code_hash=hash_recovery_code(RECOVERY)))
        await db.commit()
    return owner, secret


def wrong_code(secret: str) -> str:
    """Код, который точно не подходит ни к одному шагу из допустимого окна."""
    totp = pyotp.TOTP(secret, interval=STEP_SECONDS)
    step = int(time.time() // STEP_SECONDS)
    valid = {totp.generate_otp(s) for s in range(step - 2, step + 3)}
    return next(c for c in ("000000", "111111", "222222", "333333", "444444", "555555") if c not in valid)


async def start_2fa(client, init_data, owner) -> str:
    r = await login(client, init_data(owner.user.telegram_id))
    body = r.json()
    assert r.status_code == 200 and body["twofa"] == "verify" and body["token"] is None
    return body["challenge"]


async def verify(client, challenge: str, code: str):
    return await client.post("/api/v1/auth/2fa/verify", json={"challenge": challenge, "code": code})


async def test_correct_code_gives_session_and_replay_is_rejected(client, init_data, maker, make_staff):
    owner, secret = await owner_with_2fa(maker, make_staff)
    challenge = await start_2fa(client, init_data, owner)
    code = pyotp.TOTP(secret, interval=STEP_SECONDS).now()

    ok = await verify(client, challenge, code)
    assert ok.status_code == 200, ok.text
    assert ok.json()["token"]
    # Перехваченный код второй раз не срабатывает.
    assert (await verify(client, challenge, code)).status_code == 401


async def test_wrong_code_is_rejected_and_audited(client, init_data, maker, make_staff):
    owner, secret = await owner_with_2fa(maker, make_staff)
    challenge = await start_2fa(client, init_data, owner)
    r = await verify(client, challenge, wrong_code(secret))
    assert r.status_code == 401 and r.json().get("token") is None
    async with maker() as db:
        actions = (await db.scalars(select(AuditLog.action).where(AuditLog.actor_id == owner.id))).all()
    assert "login.2fa_failed" in actions


async def test_sixth_attempt_is_blocked_even_with_correct_code(client, init_data, maker, make_staff):
    owner, secret = await owner_with_2fa(maker, make_staff)
    challenge = await start_2fa(client, init_data, owner)
    bad = wrong_code(secret)
    for _ in range(5):
        assert (await verify(client, challenge, bad)).status_code == 401
    right = pyotp.TOTP(secret, interval=STEP_SECONDS).now()
    assert (await verify(client, challenge, right)).status_code == 429


async def test_recovery_code_works_once(client, init_data, maker, make_staff):
    owner, _ = await owner_with_2fa(maker, make_staff)
    challenge = await start_2fa(client, init_data, owner)
    assert (await verify(client, challenge, RECOVERY.upper())).status_code == 200
    assert (await verify(client, challenge, RECOVERY)).status_code == 401


async def test_forged_and_expired_challenge(client, maker, make_staff):
    owner, secret = await owner_with_2fa(maker, make_staff)
    code = pyotp.TOTP(secret, interval=STEP_SECONDS).now()
    forged = f"{owner.id}.{int(time.time()) + 300}.{'0' * 64}"
    assert (await verify(client, forged, code)).status_code == 401
    expired = make_challenge(owner.id, SESSION_SECRET, 60, now=time.time() - 600)
    assert (await verify(client, expired, code)).status_code == 401


async def test_demoted_after_first_step_is_refused(client, init_data, maker, make_staff):
    owner, secret = await owner_with_2fa(maker, make_staff)
    challenge = await start_2fa(client, init_data, owner)
    async with maker() as db:
        (await db.get(User, owner.id)).role = "recruiter"
        await db.commit()
    code = pyotp.TOTP(secret, interval=STEP_SECONDS).now()
    assert (await verify(client, challenge, code)).status_code == 403


@pytest.mark.parametrize("missing", ["totp_encryption_key", "session_secret"])
async def test_without_server_keys_admins_are_not_let_in(client, init_data, maker, make_staff, monkeypatch, missing):
    owner, _ = await owner_with_2fa(maker, make_staff)
    challenge = make_challenge(owner.id, SESSION_SECRET, 300)
    monkeypatch.setattr(get_settings(), missing, "")
    # Лучше не пустить Owner, чем пустить без второго шага.
    assert (await login(client, init_data(owner.user.telegram_id))).status_code == 503
    assert (await verify(client, challenge, "123456")).status_code == 503


async def test_bot_token_is_required_for_any_login(client, init_data, monkeypatch):
    monkeypatch.setattr(get_settings(), "bot_token", "")
    assert (await login(client, init_data(42, token=BOT_TOKEN))).status_code == 401
