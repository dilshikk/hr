"""Документы кандидатов: проверка файла и хранение на диске.

Правила:
- тип определяется по первым байтам файла, а не по расширению и не по Content-Type клиента;
- разрешены только PDF, JPG и PNG, не больше 5 МБ;
- на диске файл лежит под случайным именем (32 hex-символа), исходное имя хранится только в базе;
- исходное имя очищается от путей и служебных символов и получает расширение по реальному типу.
"""
import hashlib
import re
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

MAX_BYTES = 5 * 1024 * 1024
MAX_PER_CANDIDATE = 20
MAX_NAME = 200

# (сигнатура, MIME-тип). Порядок не важен: сигнатуры не пересекаются.
SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", "application/pdf"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
)

# Допустимые расширения для каждого типа; первое подставляется, если у имени неподходящее.
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "application/pdf": (".pdf",),
    "image/jpeg": (".jpg", ".jpeg"),
    "image/png": (".png",),
}

_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f"*:<>?|/\\]')
_STORED_NAME = re.compile(r"[0-9a-f]{32}")


class DocumentError(Exception):
    """Файл не прошёл проверку. status - HTTP-код ответа."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class CheckedFile:
    content_type: str
    filename: str
    sha256: str
    size: int


def detect_type(data: bytes) -> str | None:
    for signature, content_type in SIGNATURES:
        if data.startswith(signature):
            return content_type
    return None


def safe_filename(raw: str | None, content_type: str) -> str:
    """Имя для показа и для Content-Disposition: без путей, служебных символов, с верным расширением."""
    # PureWindowsPath отрезает путь и по «/», и по «\».
    name = unicodedata.normalize("NFC", PureWindowsPath(raw or "").name)
    name = _FORBIDDEN.sub("", name).strip(" .")
    exts = EXTENSIONS[content_type]
    stem, dot, suffix = name.rpartition(".")
    if not dot or f".{suffix.lower()}" not in exts:
        stem, suffix = name, exts[0][1:]
    stem = stem.strip(" .") or "document"
    ext = f".{suffix}"
    return stem[: MAX_NAME - len(ext)] + ext


def check_file(data: bytes, raw_name: str | None) -> CheckedFile:
    if not data:
        raise DocumentError(400, "Файл пустой")
    if len(data) > MAX_BYTES:
        raise DocumentError(413, "Файл больше 5 МБ")
    content_type = detect_type(data)
    if content_type is None:
        raise DocumentError(415, "Можно загрузить только PDF, JPG или PNG")
    return CheckedFile(
        content_type=content_type,
        filename=safe_filename(raw_name, content_type),
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )


def new_stored_name() -> str:
    return secrets.token_hex(16)


def stored_path(upload_dir: str, stored_name: str) -> Path:
    """Путь к файлу на диске. Имя проверяется, чтобы из базы нельзя было выйти за пределы каталога."""
    if not _STORED_NAME.fullmatch(stored_name):
        raise ValueError("Недопустимое имя файла в хранилище")
    return Path(upload_dir) / stored_name
