import { useEffect, useState } from "react";
import { api, errorText } from "../api";
import { haptic } from "../telegram";
import { ROLE_LABELS, type Assignee, type Candidate, type Vacancy } from "../types";

type Props = { cand: Candidate; onSaved: (c: Candidate) => void; onCancel: () => void };

/** Редактирование карточки: имя, телефон, вакансия, ответственный, заметки. */
export default function CandidateEdit({ cand, onSaved, onCancel }: Props) {
  const [name, setName] = useState(cand.full_name);
  const [phone, setPhone] = useState(cand.phone ?? "");
  const [vacancyId, setVacancyId] = useState<number | null>(cand.vacancy_id);
  const [assigneeId, setAssigneeId] = useState<number | null>(cand.assignee_id);
  const [notes, setNotes] = useState(cand.notes);
  const [vacancies, setVacancies] = useState<Vacancy[]>([]);
  const [assignees, setAssignees] = useState<Assignee[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.vacancies(), api.candidateAssignees(cand.id)])
      .then(([v, a]) => {
        setVacancies(v);
        setAssignees(a);
      })
      .catch((e: unknown) => setError(errorText(e, "Не удалось загрузить списки")));
  }, [cand.id]);

  // Открытые вакансии филиала кандидата и текущая (даже если её уже закрыли).
  const vacancyOptions = vacancies.filter(
    (v) => v.branch_id === cand.branch_id && (v.status === "open" || v.id === cand.vacancy_id),
  );
  const currentAssigneeMissing = cand.assignee_id !== null && !assignees.some((a) => a.id === cand.assignee_id);

  const submit = () => {
    setBusy(true);
    setError(null);
    api.updateCandidate(cand.id, {
      full_name: name.trim(),
      phone: phone.trim() || null,
      vacancy_id: vacancyId,
      assignee_id: assigneeId,
      notes,
    })
      .then((updated) => {
        haptic("success");
        onSaved(updated);
      })
      .catch((e: unknown) => {
        haptic("error");
        setError(errorText(e, "Не удалось сохранить"));
      })
      .finally(() => setBusy(false));
  };

  return (
    <section className="stack">
      <h1>Изменить карточку</h1>
      <label>
        Имя и фамилия
        <input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </label>
      <label>
        Телефон
        <input
          value={phone}
          maxLength={32}
          inputMode="tel"
          placeholder="+998 90 123 45 67"
          onChange={(e) => setPhone(e.target.value)}
        />
      </label>
      <label>
        Вакансия
        <select value={vacancyId ?? ""} onChange={(e) => setVacancyId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Без вакансии</option>
          {vacancyOptions.map((v) => <option key={v.id} value={v.id}>{v.title}</option>)}
        </select>
      </label>
      <label>
        Ответственный
        <select value={assigneeId ?? ""} onChange={(e) => setAssigneeId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Не назначен</option>
          {currentAssigneeMissing && (
            <option value={cand.assignee_id ?? ""}>{cand.assignee_name ?? "Текущий"} (нет доступа)</option>
          )}
          {assignees.map((a) => (
            <option key={a.id} value={a.id}>{a.full_name || `Сотрудник ${a.id}`} ({ROLE_LABELS[a.role] ?? a.role})</option>
          ))}
        </select>
      </label>
      <label>
        Заметки
        <textarea
          value={notes}
          maxLength={5000}
          placeholder="Например: готов выйти с понедельника"
          onChange={(e) => setNotes(e.target.value)}
        />
      </label>
      {error && <p className="error">{error}</p>}
      <div className="row">
        <button className="btn grow" disabled={busy || !name.trim()} onClick={submit}>
          {busy ? "Сохранение…" : "Сохранить"}
        </button>
        <button className="btn ghost" disabled={busy} onClick={onCancel}>Отмена</button>
      </div>
    </section>
  );
}
