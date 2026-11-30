"""Общая обвязка для тестов эндпоинтов (#18).

- SQLite в памяти с одним общим соединением (StaticPool): сессии теста и запроса видят одни данные.
- `get_session` подменяется через `app.dependency_overrides`, рабочая база не трогается.
- HTTP-клиент `httpx.AsyncClient` поверх ASGI: сервер не запускается, фоновые циклы (lifespan) не стартуют.
- Уведомления в Telegram заменены заглушкой, лимитеры частоты сбрасываются на каждый тест.

Фикстуры не autouse: старые тесты чистой логики работают как раньше.
"""
import hashlib
import hmac
import itertools
import json
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlencode

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.v1 import auth as auth_api
from app.api.v1 import candidates as candidates_api
from app.core.config import get_settings
from app.core.database import get_session
from app.core.rate_limit import RateLimiter
from app.core.security import hash_token
from app.main import app
from app.models import AuthSession, Base, Branch, User, utcnow

BOT_TOKEN = "123456:TEST-TOKEN"
SESSION_SECRET = "test-session-secret"
TOTP_KEY = "test-totp-key"
BRANCH_A, BRANCH_B = 1, 2


@dataclass
class Staff:
    """Сотрудник с готовой сессией: headers можно сразу передавать в запрос."""
    user: User
    token: str
    headers: dict[str, str]

    @property
    def id(self) -> int:
        return self.user.id


@dataclass
class Sent:
    """Что ушло бы в Telegram: (кому, текст)."""
    branch: list[tuple[int, str]] = field(default_factory=list)
    personal: list[tuple[int, str]] = field(default_factory=list)


@pytest_asyncio.fixture
async def maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as db:
        db.add_all([Branch(id=BRANCH_A, name="Чиланзар"), Branch(id=BRANCH_B, name="Юнусабад")])
        await db.commit()
    yield session_maker
    await engine.dispose()


@pytest.fixture
def seed(maker: async_sessionmaker[AsyncSession]) -> Callable[..., Awaitable[list]]:
    """Сохраняет объекты в своей сессии и коммитит: так данные не смешиваются с транзакцией запроса."""
    async def add(*objects: object) -> list:
        async with maker() as db:
            db.add_all(objects)
            await db.commit()
        return list(objects)

    return add


@pytest.fixture
def make_staff(maker: async_sessionmaker[AsyncSession]) -> Callable[..., Awaitable[Staff]]:
    counter = itertools.count(1)

    async def make(
        role: str,
        branch_id: int | None = None,
        *,
        active: bool = True,
        session_ttl: timedelta = timedelta(hours=1),
    ) -> Staff:
        n = next(counter)
        token = secrets.token_urlsafe(16)
        async with maker() as db:
            user = User(
                telegram_id=100_000 + n, full_name=f"{role} {n}",
                role=role, branch_id=branch_id, is_active=active,
            )
            db.add(user)
            await db.flush()
            db.add(AuthSession(
                user_id=user.id, token_hash=hash_token(token), expires_at=utcnow() + session_ttl,
            ))
            await db.commit()
        return Staff(user=user, token=token, headers={"Authorization": f"Bearer {token}"})

    return make


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Sent:
    """Тестовые настройки, свежие лимитеры и заглушки уведомлений."""
    settings = get_settings()
    for name, value in {
        "bot_token": BOT_TOKEN,
        "session_secret": SESSION_SECRET,
        "totp_encryption_key": TOTP_KEY,
        "admin_ids": "",
        "init_data_max_age_seconds": 3600,
        "twofa_challenge_ttl_seconds": 300,
    }.items():
        monkeypatch.setattr(settings, name, value)

    # Лимитеры живут в памяти процесса: без сброса тесты влияли бы друг на друга.
    monkeypatch.setattr(auth_api, "login_limiter", RateLimiter(max_hits=10, window_seconds=60))
    monkeypatch.setattr(auth_api, "twofa_limiter", RateLimiter(max_hits=5, window_seconds=300))

    sent = Sent()

    async def fake_notify_branch(branch_id: int, text: str, exclude_user_id: int | None = None) -> int:
        sent.branch.append((branch_id, text))
        return 0

    async def fake_notify_user(telegram_id: int, text: str) -> bool:
        sent.personal.append((telegram_id, text))
        return True

    monkeypatch.setattr(candidates_api, "notify_branch", fake_notify_branch)
    monkeypatch.setattr(candidates_api, "notify_user", fake_notify_user)
    return sent


@pytest_asyncio.fixture
async def client(maker: async_sessionmaker[AsyncSession], env: Sent) -> AsyncIterator[AsyncClient]:
    async def test_session() -> AsyncIterator[AsyncSession]:
        async with maker() as db:
            yield db

    app.dependency_overrides[get_session] = test_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_session, None)


def make_init_data(
    telegram_id: int,
    *,
    token: str = BOT_TOKEN,
    auth_date: int | None = None,
    first_name: str = "Ali",
) -> str:
    """initData, подписанная так же, как это делает Telegram."""
    fields = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "user": json.dumps({"id": telegram_id, "first_name": first_name}),
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


@pytest.fixture
def init_data() -> Callable[..., str]:
    return make_init_data
