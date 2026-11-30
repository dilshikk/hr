import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { canWrite, STAGE_LABELS, type Candidate, type Me, type Stage } from "../types";

type Props = { me: Me; onOpen: (id: number) => void; onNew: () => void };

const FILTERS: (Stage | "")[] = ["", "new", "review", "contact", "interview", "trial", "offer", "reserve", "hired", "rejected"];
const SEARCH_DELAY_MS = 300;

export default function CandidateList({ me, onOpen, onNew }: Props) {
  const [stage, setStage] = useState<Stage | "">("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Candidate[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Запрос уходит, когда пользователь перестал печатать, а не на каждую букву.
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    let cancelled = false;
    setItems(null);
    setError(null);
    api.candidates({ stage, q: query })
      .then((list) => !cancelled && setItems(list))
      .catch((e: unknown) => !cancelled && setError(e instanceof ApiError ? e.message : "Не удалось загрузить список"));
    // Устаревший ответ (по старому запросу) не должен перетереть новый.
    return () => {
      cancelled = true;
    };
  }, [stage, query]);

  const noBranch = me.role !== "owner" && me.role !== "hr_admin" && me.branch_id === null;

  return (
    <section>
      <header className="row between">
        <div>
          <h1>Кандидаты</h1>
          <p className="muted small">{me.name}</p>
        </div>
        {canWrite(me.role) && <button className="btn" onClick={onNew}>+ Добавить</button>}
      </header>

      <input
        className="full search"
        type="search"
        value={search}
        maxLength={100}
        placeholder="Поиск по имени или телефону"
        onChange={(e) => setSearch(e.target.value)}
      />

      <div className="chips">
        {FILTERS.map((s) => (
          <button key={s || "all"} className={s === stage ? "chip active" : "chip"} onClick={() => setStage(s)}>
            {s ? STAGE_LABELS[s] : "Все"}
          </button>
        ))}
      </div>

      {error && <p className="error">{error}</p>}
      {!error && items === null && <p className="muted">Загрузка…</p>}
      {items?.length === 0 && (
        <p className="muted center-text">
          {noBranch
            ? "Вам ещё не назначен филиал. Обратитесь к HR-администратору"
            : query
              ? "Ничего не найдено"
              : "Здесь пока никого нет"}
        </p>
      )}

      <ul className="list">
        {items?.map((c) => (
          <li key={c.id}>
            <button className="item" onClick={() => onOpen(c.id)}>
              <span className="item-main">
                <span className="item-name">{c.full_name}</span>
                {c.phone && <span className="muted small">{c.phone}</span>}
              </span>
              <span className={`badge stage-${c.stage}`}>{STAGE_LABELS[c.stage]}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
