from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class CandidateIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    branch_id: int
    vacancy_id: int | None = None


class CandidateOut(BaseModel):
    id: int
    full_name: str
    phone: str | None
    branch_id: int
    vacancy_id: int | None
    stage: str
    next_contact_at: datetime | None = None
    next_contact_note: str = ""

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
