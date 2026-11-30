import { useState } from "react";
import { api, errorText } from "../api";
import { haptic } from "../telegram";
import { formatTashkent, tashkentInputToIso, type Candidate } from "../types";

type Props = { cand: Candidate; editable: boolean; onSaved: (c: Candidate) => void };

/** Блок «Напомнить связаться» в карточке кандидата. Сообщение придёт в Telegram в указанное время. */
export default function ReminderBlock({ cand, editable, onSaved }: Props) {
  const [editing, setEditing] = useState(false);
  const [when, setWhen] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = (nextContactAt: string | null, text: string) => {
    setBusy(true);
    setError(null);
    api.setReminder(cand.id, nextContactAt, text)
      .then((updated) => {
        onSaved(updated);
        setEditing(false);
        setWhen("");
        setNote("");
        haptic("success");
      })
      .catch((e: unknown) => {
        haptic("error");
        setError(errorText(e, "Не удалось сохранить напоминание"));
      })
      .finally(() => setBusy(false));
  };

  if (editing) {
    return (
      <div className="stack">
        <h2>Напомнить связаться</h2>
        <label>
          Дата и время (Ташкент)
          <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
        </label>
        <textarea
          value={note}
          maxLength={300}
          placeholder="Например: уточнить график"
          onChange={(e) => setNote(e.target.value)}
        />
        {error && <p className="error">{error}</p>}
        <div className="row">
          <button className="btn grow" disabled={busy || !when} onClick={() => save(tashkentInputToIso(when), note)}>
            Сохранить
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => setEditing(false)}>Отмена</button>
        </div>
      </div>
    );
  }

  return (
    <div className="stack">
      <dl className="details">
        <dt>Связаться</dt>
        <dd>
          {cand.next_contact_at ? formatTashkent(cand.next_contact_at) : "—"}
          {cand.next_contact_note && <div className="muted">{cand.next_contact_note}</div>}
        </dd>
      </dl>
      {error && <p className="error">{error}</p>}
      {editable && (
        <div className="row">
          <button className="btn ghost grow" disabled={busy} onClick={() => setEditing(true)}>
            {cand.next_contact_at ? "Изменить напоминание" : "Напомнить связаться"}
          </button>
          {cand.next_contact_at && (
            <button className="btn ghost" disabled={busy} onClick={() => save(null, "")}>Снять</button>
          )}
        </div>
      )}
    </div>
  );
}
