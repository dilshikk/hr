from datetime import datetime

from pydantic import BaseModel


class DocumentOut(BaseModel):
    """Метаданные документа. Имя файла на диске (stored_name) наружу не отдаётся."""
    id: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    uploaded_by: int | None
    uploaded_by_name: str | None
    created_at: datetime
