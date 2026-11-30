"""Проверка файлов документов без HTTP: тип по содержимому, имя, лимиты (#16)."""
import hashlib

import pytest

from app.services.documents import (
    MAX_BYTES,
    MAX_NAME,
    DocumentError,
    check_file,
    detect_type,
    new_stored_name,
    safe_filename,
    stored_path,
)

PDF = b"%PDF-1.4\n" + b"0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"0" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (PDF, "application/pdf"),
        (JPG, "image/jpeg"),
        (PNG, "image/png"),
        (b"MZ\x90\x00", None),  # exe
        (b"<html>", None),
        (b"PK\x03\x04", None),  # docx/zip
    ],
)
def test_detect_type_by_content(data, expected):
    assert detect_type(data) == expected


@pytest.mark.parametrize(
    ("raw", "content_type", "expected"),
    [
        ("cv.pdf", "application/pdf", "cv.pdf"),
        ("Резюме Лолы.pdf", "application/pdf", "Резюме Лолы.pdf"),
        ("photo.JPEG", "image/jpeg", "photo.JPEG"),
        ("photo.jpg", "image/png", "photo.jpg.png"),  # расширение врёт - добавляем настоящее
        ("virus.exe", "application/pdf", "virus.exe.pdf"),
        ("../../etc/passwd.png", "image/png", "passwd.png"),
        ("..\\..\\evil.pdf", "application/pdf", "evil.pdf"),
        ('a"b\r\nc.pdf', "application/pdf", "abc.pdf"),
        ("", "application/pdf", "document.pdf"),
        (None, "image/png", "document.png"),
        ("...", "image/jpeg", "document.jpg"),
    ],
)
def test_safe_filename(raw, content_type, expected):
    assert safe_filename(raw, content_type) == expected


def test_long_filename_is_trimmed_with_extension():
    name = safe_filename("я" * 500 + ".pdf", "application/pdf")
    assert len(name) == MAX_NAME
    assert name.endswith(".pdf")


def test_check_file_ok():
    checked = check_file(PDF, "cv.pdf")
    assert checked.content_type == "application/pdf"
    assert checked.size == len(PDF)
    assert checked.sha256 == hashlib.sha256(PDF).hexdigest()


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (b"", 400),
        (b"%PDF-" + b"0" * MAX_BYTES, 413),
        (b"hello world", 415),
    ],
)
def test_check_file_errors(data, status):
    with pytest.raises(DocumentError) as exc:
        check_file(data, "cv.pdf")
    assert exc.value.status == status


def test_file_of_exact_limit_is_allowed():
    data = b"%PDF-" + b"0" * (MAX_BYTES - 5)
    assert check_file(data, "cv.pdf").size == MAX_BYTES


def test_stored_path_rejects_anything_but_random_name(tmp_path):
    name = new_stored_name()
    assert stored_path(str(tmp_path), name) == tmp_path / name
    for bad in ("../secret", "a" * 32, "/etc/passwd", ""):
        with pytest.raises(ValueError):
            stored_path(str(tmp_path), bad)
