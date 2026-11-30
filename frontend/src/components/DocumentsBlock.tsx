import { useRef, useState } from "react";
import { api, errorText } from "../api";
import { formatSize, saveFile } from "../files";
import { useLoad } from "../hooks/useLoad";
import { haptic } from "../telegram";
import { formatTashkent, type CandidateDocument } from "../types";

// Должно совпадать с backend/app/services/documents.py; сервер всё равно проверяет файл сам.
const MAX_BYTES = 5 * 1024 * 1024;
const ACCEPT = "application/pdf,image/jpeg,image/png,.pdf,.jpg,.jpeg,.png";

type Props = { candidateId: number; writable: boolean };

/** Блок «Документы» в карточке кандидата: PDF, JPG, PNG до 5 МБ. */
export default function DocumentsBlock({ candidateId, writable }: Props) {
  const docs = useLoad(() => api.documents(candidateId), "Не удалось загрузить документы");
  const input = useRef<HTMLInputElement>(null);
  const [busyId, setBusyId] = useState<number | "upload" | null>(null);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(id: number | "upload", action: () => Promise<void>, fallback: string) {
    setBusyId(id);
    setError(null);
    try {
      await action();
      haptic("success");
    } catch (e: unknown) {
      haptic("error");
      setError(errorText(e, fallback));
    } finally {
      setBusyId(null);
    }
  }

  function onPick(file: File | undefined) {
    if (input.current) input.current.value = "";
    if (!file) return;
    if (file.size > MAX_BYTES) {
      setError("Файл больше 5 МБ");
      return;
    }
    void run("upload", async () => {
      const doc = await api.uploadDocument(candidateId, file);
      docs.setData((list) => [doc, ...(list ?? [])]);
    }, "Не удалось загрузить файл");
  }

  const download = (doc: CandidateDocument) =>
    run(doc.id, async () => {
      saveFile(await api.downloadDocument(candidateId, doc.id), doc.filename);
    }, "Не удалось скачать файл");

  const remove = (doc: CandidateDocument) =>
    run(doc.id, async () => {
      await api.deleteDocument(candidateId, doc.id);
      setConfirmId(null);
      docs.setData((list) => (list ?? []).filter((d) => d.id !== doc.id));
    }, "Не удалось удалить файл");

  return (
    <div className="stack">
      <h2>Документы</h2>
      {docs.error && <p className="error">{docs.error}</p>}
      {!docs.error && !docs.data && <p className="muted small">Загрузка…</p>}
      {docs.data?.length === 0 && <p className="muted small">Файлов пока нет</p>}

      {docs.data && docs.data.length > 0 && (
        <ul className="list">
          {docs.data.map((d) => (
            <li key={d.id} className="item static column">
              <div className="item-main">
                <span className="item-name">{d.filename}</span>
                <span className="muted small">
                  {formatSize(d.size_bytes)} · {formatTashkent(d.created_at)}
                  {d.uploaded_by_name ? ` · ${d.uploaded_by_name}` : ""}
                </span>
              </div>
              {confirmId === d.id ? (
                <div className="row">
                  <button className="btn danger grow" disabled={busyId !== null} onClick={() => remove(d)}>
                    Удалить навсегда
                  </button>
                  <button className="btn ghost" onClick={() => setConfirmId(null)}>Отмена</button>
                </div>
              ) : (
                <div className="row">
                  <button className="btn grow" disabled={busyId !== null} onClick={() => download(d)}>
                    {busyId === d.id ? "Скачиваем…" : "Скачать"}
                  </button>
                  {writable && (
                    <button className="btn ghost" disabled={busyId !== null} onClick={() => setConfirmId(d.id)}>
                      Удалить
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {error && <p className="error small">{error}</p>}

      {writable && (
        <>
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            hidden
            onChange={(e) => onPick(e.target.files?.[0])}
          />
          <button className="btn ghost" disabled={busyId !== null} onClick={() => input.current?.click()}>
            {busyId === "upload" ? "Загружаем…" : "Добавить файл"}
          </button>
          <p className="muted small">PDF, JPG или PNG, до 5 МБ</p>
        </>
      )}
    </div>
  );
}
