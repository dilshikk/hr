import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { haptic } from "../telegram";
import type { Branch, Me, Vacancy } from "../types";

type Props = { me: Me; onDone: (id: number) => void; onCancel: () => void };

export default function CandidateForm({ me, onDone, onCancel }: Props) {
  const [branches, setBranches] = useState<Branch[]>([]);
  const [vacancies, setVacancies] = useState<Vacancy[]>([]);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [branchId, setBranchId] = useState<number | null>(me.branch_id);
  const [vacancyId, setVacancyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Текст предупреждения «похожий кандидат уже есть» от сервера (409).
  const [duplicate, setDuplicate] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    Promise.all([api.branches(), api.vacancies()])
      .then(([b, v]) => {
        setBranches(b);
        setVacancies(v);
        if (me.branch_id === null && b.length > 0) setBranchId(b[0].id);
      })
      .catch(() => setError("Не удалось загрузить филиалы"));
  }, [me.branch_id]);

  // Только открытые вакансии выбранного филиала — остальные сервер всё равно отклонит.
  const branchVacancies = vacancies.filter((v) => v.branch_id === branchId && v.status === "open");

  async function save(confirmDuplicate: boolean) {
    if (!name.trim() || branchId === null) return;
    setBusy(true);
    setError(null);
    try {
      const c = await api.createCandidate({
        full_name: name.trim(),
        phone: phone.trim() || null,
        branch_id: branchId,
        vacancy_id: vacancyId,
        confirm_duplicate: confirmDuplicate,
      });
      haptic("success");
      onDone(c.id);
    } catch (err: unknown) {
      haptic("error");
      if (err instanceof ApiError && err.status === 409) {
        setDuplicate(err.message);
      } else {
        setError(err instanceof ApiError ? err.message : "Не удалось сохранить");
      }
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    save(false);
  }

  const canPickBranch = me.role === "owner" || me.role === "hr_admin";
  // Любая правка полей снимает предупреждение: сервер проверит дубли заново.
  const edit = <T,>(setter: (v: T) => void) => (v: T) => {
    setter(v);
    setDuplicate(null);
  };

  return (
    <form className="stack" onSubmit={submit}>
      <h1>Новый кандидат</h1>

      <label>
        Имя и фамилия
        <input value={name} maxLength={200} required placeholder="Алишер Каримов" onChange={(e) => edit(setName)(e.target.value)} />
      </label>

      <label>
        Телефон
        <input
          value={phone}
          maxLength={32}
          inputMode="tel"
          placeholder="+998 90 123 45 67"
          onChange={(e) => edit(setPhone)(e.target.value)}
        />
      </label>

      {canPickBranch && (
        <label>
          Филиал
          <select
            value={branchId ?? ""}
            onChange={(e) => {
              edit(setBranchId)(Number(e.target.value));
              setVacancyId(null);
            }}
          >
            {branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </label>
      )}

      <label>
        Вакансия
        <select value={vacancyId ?? ""} onChange={(e) => setVacancyId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Без вакансии</option>
          {branchVacancies.map((v) => <option key={v.id} value={v.id}>{v.title}</option>)}
        </select>
      </label>

      {branchId === null && <p className="error">Сначала нужен хотя бы один филиал</p>}
      {error && <p className="error">{error}</p>}

      {duplicate ? (
        <div className="stack">
          <p className="error">{duplicate}</p>
          <button className="btn" type="button" disabled={busy} onClick={() => save(true)}>
            {busy ? "Сохранение…" : "Всё равно сохранить"}
          </button>
        </div>
      ) : (
        <button className="btn" type="submit" disabled={busy || !name.trim() || branchId === null}>
          {busy ? "Сохранение…" : "Сохранить"}
        </button>
      )}
      <button className="btn ghost" type="button" onClick={onCancel}>Отмена</button>
    </form>
  );
}
