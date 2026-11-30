"""Документы кандидата: загрузка, список, скачивание, удаление (#16)."""
import asyncio
import logging
import os
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require
# Та же проверка доступа к кандидату, что и в карточке: чужой филиал -> 404.
from app.api.v1.candidates import _get_allowed
from app.core.config import get_settings
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import AuditLog, Candidate, CandidateDocument, User
from app.schemas.document import DocumentOut
from app.services.documents import (
    MAX_BYTES,
    MAX_PER_CANDIDATE,
    DocumentError,
    check_file,
    new_stored_name,
    stored_path,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/candidates", tags=["documents"])


def _out(doc: CandidateDocument, uploader_name: str | None) -> DocumentOut:
    return DocumentOut(
        id=doc.id, filename=doc.filename, content_type=doc.content_type, size_bytes=doc.size_bytes,
        sha256=doc.sha256, uploaded_by=doc.uploaded_by, uploaded_by_name=uploader_name,
        created_at=doc.created_at,
    )


def _write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL: никогда не перезаписываем существующий файл; 0o600 - читать может только сервис.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


async def _get_doc(db: AsyncSession, cand: Candidate, doc_id: int) -> CandidateDocument:
    doc = await db.get(CandidateDocument, doc_id)
    # Документ другого кандидата тоже 404: id документа нельзя подставить в чужую карточку.
    if not doc or doc.candidate_id != cand.id:
        raise HTTPException(404, "Документ не найден")
    return doc


@router.get("/{candidate_id}/documents", response_model=list[DocumentOut])
async def list_documents(
    candidate_id: int,
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> list[DocumentOut]:
    cand = await _get_allowed(db, user, candidate_id)
    rows = await db.execute(
        select(CandidateDocument, User.full_name)
        .outerjoin(User, User.id == CandidateDocument.uploaded_by)
        .where(CandidateDocument.candidate_id == cand.id)
        .order_by(CandidateDocument.id.desc())
        .limit(MAX_PER_CANDIDATE)
    )
    return [_out(doc, name) for doc, name in rows.all()]


@router.post("/{candidate_id}/documents", response_model=DocumentOut, status_code=201)
async def upload_document(
    candidate_id: int,
    file: UploadFile = File(...),
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> DocumentOut:
    cand = await _get_allowed(db, user, candidate_id)
    count = await db.scalar(
        select(func.count()).select_from(CandidateDocument).where(CandidateDocument.candidate_id == cand.id)
    )
    if (count or 0) >= MAX_PER_CANDIDATE:
        raise HTTPException(400, f"У кандидата уже {MAX_PER_CANDIDATE} документов. Удалите ненужные")

    # Читаем на байт больше лимита: так узнаём, что файл слишком большой, не читая его целиком.
    data = await file.read(MAX_BYTES + 1)
    try:
        checked = check_file(data, file.filename)
    except DocumentError as exc:
        raise HTTPException(exc.status, exc.message)

    stored_name = new_stored_name()
    path = stored_path(get_settings().upload_dir, stored_name)
    await asyncio.to_thread(_write_new, path, data)

    doc = CandidateDocument(
        candidate_id=cand.id, filename=checked.filename, content_type=checked.content_type,
        size_bytes=checked.size, sha256=checked.sha256, stored_name=stored_name, uploaded_by=user.id,
    )
    try:
        db.add(doc)
        await db.flush()
        db.add(AuditLog(actor_id=user.id, action="document.upload", target=f"{cand.id}/{doc.id}"))
        await db.commit()
    except Exception:
        # Запись в базу не удалась - файл без записи никому не нужен.
        path.unlink(missing_ok=True)
        raise
    return _out(doc, user.full_name)


@router.get("/{candidate_id}/documents/{doc_id}")
async def download_document(
    candidate_id: int,
    doc_id: int,
    user: User = Depends(require(Perm.READ)),
    db: AsyncSession = Depends(get_session),
) -> FileResponse:
    cand = await _get_allowed(db, user, candidate_id)
    doc = await _get_doc(db, cand, doc_id)
    path = stored_path(get_settings().upload_dir, doc.stored_name)
    if not path.is_file():
        log.error("Файл документа %s отсутствует на диске", doc.id)
        raise HTTPException(404, "Файл не найден на сервере")
    db.add(AuditLog(actor_id=user.id, action="document.download", target=f"{cand.id}/{doc.id}"))
    await db.commit()
    # filename -> Content-Disposition: attachment (браузер скачивает файл, а не открывает его на странице).
    return FileResponse(
        path,
        media_type=doc.content_type,
        filename=doc.filename,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/{candidate_id}/documents/{doc_id}", status_code=204)
async def delete_document(
    candidate_id: int,
    doc_id: int,
    user: User = Depends(require(Perm.WRITE_CANDIDATES)),
    db: AsyncSession = Depends(get_session),
) -> Response:
    cand = await _get_allowed(db, user, candidate_id)
    doc = await _get_doc(db, cand, doc_id)
    path = stored_path(get_settings().upload_dir, doc.stored_name)
    await db.delete(doc)
    db.add(AuditLog(actor_id=user.id, action="document.delete", target=f"{cand.id}/{doc_id}"))
    await db.commit()
    # Файл удаляем после записи в базу: если удаление файла упадёт, в списке документа уже не будет.
    try:
        path.unlink(missing_ok=True)
    except OSError:
        log.warning("Не удалось удалить файл документа %s", doc_id, exc_info=True)
    return Response(status_code=204)
