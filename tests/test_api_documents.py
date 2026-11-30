"""Документы кандидата через HTTP: загрузка, скачивание, удаление, изоляция филиалов (#16)."""
import hashlib

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import AuditLog, Candidate, CandidateDocument
from app.services.documents import MAX_BYTES
from conftest import BRANCH_A, BRANCH_B

pytestmark = pytest.mark.asyncio

PDF = b"%PDF-1.4\n%test\n" + b"0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
FOREIGN_STORED = "f" * 32


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    """Каталог документов на время теста."""
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


async def upload(client, staff, cand_id=1, name="cv.pdf", data=PDF, content_type="application/pdf"):
    return await client.post(
        f"/api/v1/candidates/{cand_id}/documents",
        files={"file": (name, data, content_type)},
        headers=staff.headers,
    )


async def document_actions(maker) -> list[str]:
    async with maker() as db:
        actions = (await db.scalars(select(AuditLog.action).order_by(AuditLog.id))).all()
    return [a for a in actions if a.startswith("document.")]


async def test_upload_list_download_delete(client, maker, seed, make_staff, uploads):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)

    r = await upload(client, me, name="Резюме.pdf")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["filename"] == "Резюме.pdf"
    assert doc["content_type"] == "application/pdf"
    assert doc["size_bytes"] == len(PDF)
    assert doc["sha256"] == hashlib.sha256(PDF).hexdigest()
    assert doc["uploaded_by_name"] == me.user.full_name
    assert "stored_name" not in doc

    # На диске - случайное имя, не исходное.
    stored = list(uploads.iterdir())
    assert len(stored) == 1
    assert stored[0].read_bytes() == PDF
    assert "Резюме" not in stored[0].name

    listed = await client.get("/api/v1/candidates/1/documents", headers=me.headers)
    assert listed.status_code == 200
    assert [d["id"] for d in listed.json()] == [doc["id"]]

    got = await client.get(f"/api/v1/candidates/1/documents/{doc['id']}", headers=me.headers)
    assert got.status_code == 200
    assert got.content == PDF
    assert got.headers["content-type"] == "application/pdf"
    assert got.headers["content-disposition"].startswith("attachment")
    assert got.headers["cache-control"] == "no-store"

    deleted = await client.delete(f"/api/v1/candidates/1/documents/{doc['id']}", headers=me.headers)
    assert deleted.status_code == 204
    assert list(uploads.iterdir()) == []
    assert (await client.get("/api/v1/candidates/1/documents", headers=me.headers)).json() == []

    assert await document_actions(maker) == ["document.upload", "document.download", "document.delete"]


async def test_type_is_checked_by_content_not_extension(client, seed, make_staff, uploads):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)

    fake = await upload(client, me, name="cv.pdf", data=b"MZ\x90\x00 not a pdf", content_type="application/pdf")
    assert fake.status_code == 415
    assert list(uploads.iterdir()) == []

    # PNG с именем .pdf: принимаем как PNG и исправляем расширение.
    png = await upload(client, me, name="scan.pdf", data=PNG, content_type="application/pdf")
    assert png.status_code == 201, png.text
    assert png.json()["content_type"] == "image/png"
    assert png.json()["filename"] == "scan.pdf.png"


async def test_too_big_and_empty_files(client, seed, make_staff, uploads):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)

    big = await upload(client, me, data=b"%PDF-" + b"0" * MAX_BYTES)
    assert big.status_code == 413
    empty = await upload(client, me, data=b"")
    assert empty.status_code == 400
    assert list(uploads.iterdir()) == []


async def test_path_in_filename_is_dropped(client, seed, make_staff, uploads):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)

    r = await upload(client, me, name="../../etc/passwd.png", data=PNG, content_type="image/png")
    assert r.status_code == 201, r.text
    assert r.json()["filename"] == "passwd.png"
    assert [p.parent for p in uploads.iterdir()] == [uploads]


@pytest.mark.parametrize("role", ["recruiter", "branch_manager", "viewer"])
async def test_foreign_branch_documents_are_404(client, seed, make_staff, uploads, role):
    await seed(Candidate(id=2, full_name="Чужой", branch_id=BRANCH_B))
    await seed(CandidateDocument(
        id=10, candidate_id=2, filename="cv.pdf", content_type="application/pdf",
        size_bytes=len(PDF), sha256=hashlib.sha256(PDF).hexdigest(), stored_name=FOREIGN_STORED,
    ))
    (uploads / FOREIGN_STORED).write_bytes(PDF)
    me = await make_staff(role, BRANCH_A)

    assert (await client.get("/api/v1/candidates/2/documents", headers=me.headers)).status_code == 404
    assert (await client.get("/api/v1/candidates/2/documents/10", headers=me.headers)).status_code == 404
    if role != "viewer":
        assert (await upload(client, me, cand_id=2)).status_code == 404
        assert (await client.delete("/api/v1/candidates/2/documents/10", headers=me.headers)).status_code == 404
    assert (uploads / FOREIGN_STORED).exists()


async def test_document_id_cannot_be_used_with_own_candidate(client, seed, make_staff, uploads):
    """Подмена: свой кандидат в пути, id документа - чужого."""
    await seed(
        Candidate(id=1, full_name="Свой", branch_id=BRANCH_A),
        Candidate(id=2, full_name="Чужой", branch_id=BRANCH_B),
    )
    await seed(CandidateDocument(
        id=10, candidate_id=2, filename="cv.pdf", content_type="application/pdf",
        size_bytes=len(PDF), sha256=hashlib.sha256(PDF).hexdigest(), stored_name=FOREIGN_STORED,
    ))
    (uploads / FOREIGN_STORED).write_bytes(PDF)
    me = await make_staff("recruiter", BRANCH_A)

    assert (await client.get("/api/v1/candidates/1/documents/10", headers=me.headers)).status_code == 404
    assert (await client.delete("/api/v1/candidates/1/documents/10", headers=me.headers)).status_code == 404
    assert (uploads / FOREIGN_STORED).exists()


async def test_viewer_reads_but_cannot_change(client, seed, make_staff, uploads):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    writer = await make_staff("recruiter", BRANCH_A)
    viewer = await make_staff("viewer", BRANCH_A)
    doc = (await upload(client, writer)).json()

    assert (await upload(client, viewer)).status_code == 403
    assert (await client.delete(f"/api/v1/candidates/1/documents/{doc['id']}", headers=viewer.headers)).status_code == 403
    got = await client.get(f"/api/v1/candidates/1/documents/{doc['id']}", headers=viewer.headers)
    assert got.status_code == 200 and got.content == PDF


async def test_owner_sees_any_branch(client, seed, make_staff, uploads):
    await seed(Candidate(id=2, full_name="Лола", branch_id=BRANCH_B))
    owner = await make_staff("owner")
    r = await upload(client, owner, cand_id=2)
    assert r.status_code == 201, r.text


async def test_missing_file_on_disk_is_404(client, seed, make_staff, uploads):
    await seed(Candidate(id=1, full_name="Лола", branch_id=BRANCH_A))
    me = await make_staff("recruiter", BRANCH_A)
    doc = (await upload(client, me)).json()
    for path in uploads.iterdir():
        path.unlink()

    r = await client.get(f"/api/v1/candidates/1/documents/{doc['id']}", headers=me.headers)
    assert r.status_code == 404
