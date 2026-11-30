from datetime import date

from pydantic import BaseModel


class ConversionOut(BaseModel):
    from_stage: str
    to_stage: str
    rate: float | None  # проценты; None - не с чего считать


class ReasonOut(BaseModel):
    reason: str
    count: int


class ReportSummaryOut(BaseModel):
    date_from: date
    date_to: date
    branch_id: int | None
    created: int  # кандидатов создано за период
    reached: dict[str, int]  # сколько из них дошли до каждого этапа
    current: dict[str, int]  # где они сейчас
    conversions: list[ConversionOut]
    hired_in_period: int  # наймы, оформленные в периоде (кандидат мог прийти раньше)
    median_days_to_hire: float | None
    rejection_reasons: list[ReasonOut]
