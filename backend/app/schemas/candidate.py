from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class CandidateIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    branch_id: int
    vacancy_id: int | None = None
    assignee_id: int | None = None
    notes: str = Field(default="", max_length=5000)
    # Повторная отправка после предупреждения «похожий кандидат уже есть».
    confirm_duplicate: bool = False

    @field_validator("full_name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Укажите имя")
        return value


class CandidateUpdate(BaseModel):
    """Частичное изменение. Для phone, vacancy_id и assignee_id null означает «очистить»."""
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    vacancy_id: int | None = None
    assignee_id: int | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("full_name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Укажите имя")
        return value


class CandidateOut(BaseModel):
    id: int
    full_name: str
    phone: str | None
    branch_id: int
    vacancy_id: int | None
    stage: str
    assignee_id: int | None = None
    notes: str = ""
    next_contact_at: datetime | None = None
    next_contact_note: str = ""

    model_config = {"from_attributes": True}


class CandidateDetailOut(CandidateOut):
    """Карточка: дополнительно имя ответственного, чтобы его видели и роли без доступа к сотрудникам."""
    assignee_name: str | None = None


class CandidateEventOut(BaseModel):
    id: int
    from_stage: str
    to_stage: str
    reason: str
    actor_id: int | None
    actor_name: str | None
    created_at: datetime


class AssigneeOut(BaseModel):
    id: int
    full_name: str
    role: str

    model_config = {"from_attributes": True}


class StageIn(BaseModel):
    stage: str
    reason: str = Field(default="", max_length=300)


class ReminderIn(BaseModel):
    """Когда связаться с кандидатом. null снимает напоминание."""
    next_contact_at: datetime | None
    note: str = Field(default="", max_length=300)

    @field_validator("next_contact_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        # Без часового пояса непонятно, Ташкент это или UTC: такое время не принимаем.
        if value is not None and value.tzinfo is None:
            raise ValueError("Укажите время с часовым поясом")
        return value
