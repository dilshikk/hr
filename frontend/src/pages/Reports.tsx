import { useEffect, useState } from "react";
import { api, errorText, type ReportSummary } from "../api";
import { useLoad } from "../hooks/useLoad";
import { haptic } from "../telegram";
import { STAGE_LABELS, isManager, type Me, type Stage } from "../types";
import {
  FUNNEL_PATH,
  PRESETS,
  activePreset,
  barWidth,
  formatDays,
  formatRate,
  periodError,
  presetPeriod,
  todayTashkent,
  type ReportFilter,
} from "../reports";

// Этапы вне основного пути: показываем, сколько кандидатов периода стоят на них сейчас.
const SIDE_STAGES: Stage[] = ["trial", "reserve", "rejected"];

type Load =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ok"; data: ReportSummary };

/** Сохраняет файл из памяти: создаём временную ссылку и «нажимаем» на неё. */
function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Отчёты: воронка за период, конверсия, наймы, причины отказа и выгрузка в CSV. */
export default function Reports({ me }: { me: Me }) {
  const manager = isManager(me.role);
  const today = todayTashkent();
  const [filter, setFilter] = useState<ReportFilter>({ ...presetPeriod(30, today), branchId: null });
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  // Выбор филиала есть только у тех, кто видит все филиалы; остальным сервер сам подставит их филиал.
  const branches = useLoad(() => (manager ? api.branches() : Promise.resolve([])), "Не удалось загрузить филиалы");

  const invalid = periodError(filter.from, filter.to, today);
  const preset = activePreset(filter.from, filter.to, today);

  useEffect(() => {
    if (invalid) return;
    // Ответ на устаревший фильтр не должен перезаписать свежий.
    let stale = false;
    setLoad({ status: "loading" });
    api.reportSummary(filter)
      .then((data) => !stale && setLoad({ status: "ok", data }))
      .catch((e: unknown) => !stale && setLoad({ status: "error", message: errorText(e, "Не удалось загрузить отчёт") }));
    return () => {
      stale = true;
    };
  }, [filter, invalid, attempt]);

  async function exportCsv() {
    setExporting(true);
    setExportError(null);
    try {
      const { blob, name } = await api.reportCsv(filter);
      saveFile(blob, name);
      haptic("success");
    } catch (e: unknown) {
      haptic("error");
      setExportError(errorText(e, "Не удалось выгрузить файл"));
    } finally {
      setExporting(false);
    }
  }

  return (
    <section>
      <h1>Отчёты</h1>

      <div className="chips">
        {PRESETS.map((p) => (
          <button
            key={p}
            className={p === preset ? "chip active" : "chip"}
            onClick={() => setFilter((f) => ({ ...f, ...presetPeriod(p, today) }))}
          >
            {p} дней
          </button>
        ))}
      </div>

      <div className="row">
        <label className="grow">
          С
          <input type="date" value={filter.from} max={today} onChange={(e) => setFilter((f) => ({ ...f, from: e.target.value }))} />
        </label>
        <label className="grow">
          По
          <input type="date" value={filter.to} max={today} onChange={(e) => setFilter((f) => ({ ...f, to: e.target.value }))} />
        </label>
      </div>

      {manager && (
        <label className="panel">
          Филиал
          <select
            value={filter.branchId ?? ""}
            onChange={(e) => setFilter((f) => ({ ...f, branchId: e.target.value ? Number(e.target.value) : null }))}
          >
            <option value="">Все филиалы</option>
            {branches.data?.map((b) => (
              <option key={b.id} value={b.id}>{b.name}</option>
            ))}
          </select>
        </label>
      )}
      {branches.error && <p className="error small">{branches.error}</p>}

      {invalid && <p className="error">{invalid}</p>}
      {!invalid && load.status === "loading" && <p className="muted center-text">Загрузка…</p>}
      {!invalid && load.status === "error" && (
        <div className="stack panel">
          <p className="error">{load.message}</p>
          <button className="btn ghost" onClick={() => setAttempt((n) => n + 1)}>Повторить</button>
        </div>
      )}
      {!invalid && load.status === "ok" && <Summary data={load.data} />}

      {manager && !invalid && (
        <div className="stack panel">
          <button className="btn full" onClick={exportCsv} disabled={exporting}>
            {exporting ? "Готовим файл…" : "Скачать CSV"}
          </button>
          <p className="muted small">Кандидаты, пришедшие за период. Каждая выгрузка записывается в журнал.</p>
          {exportError && <p className="error small">{exportError}</p>}
        </div>
      )}
    </section>
  );
}

function Summary({ data }: { data: ReportSummary }) {
  const cards = [
    { label: "Пришло за период", value: String(data.created) },
    { label: "Принято за период", value: String(data.hired_in_period) },
    { label: "Среднее время до найма", value: formatDays(data.median_days_to_hire) },
    { label: "Отказов сейчас", value: String(data.current.rejected) },
  ];
  // Конверсия в этап по ключу «куда перешли».
  const rateTo = new Map(data.conversions.map((c) => [c.to_stage, c.rate]));

  return (
    <>
      <div className="stats">
        {cards.map((c) => (
          <div key={c.label} className="stat">
            <span className="stat-value">{c.value}</span>
            <span className="muted small">{c.label}</span>
          </div>
        ))}
      </div>

      <h2>Воронка</h2>
      {data.created === 0 ? (
        <p className="muted">За этот период кандидатов не было. Выберите другой период.</p>
      ) : (
        <>
          <ul className="list">
            {FUNNEL_PATH.map((s) => (
              <li key={s} className="item column static">
                <div className="row between">
                  <span>{STAGE_LABELS[s]}</span>
                  <span className="row">
                    {rateTo.has(s) && <span className="muted small">{formatRate(rateTo.get(s) ?? null)}</span>}
                    <span className="badge">{data.reached[s]}</span>
                  </span>
                </div>
                <div className="bar">
                  <div className="bar-fill" style={{ width: `${barWidth(data.reached[s], data.created)}%` }} />
                </div>
              </li>
            ))}
          </ul>
          <p className="muted small panel">
            Число — сколько кандидатов периода дошли до этапа. Процент — какая доля перешла с предыдущего этапа.
          </p>

          <h2>Сейчас вне основного пути</h2>
          <ul className="list">
            {SIDE_STAGES.map((s) => (
              <li key={s} className="item static">
                <span>{STAGE_LABELS[s]}</span>
                <span className="badge">{data.current[s]}</span>
              </li>
            ))}
          </ul>
        </>
      )}

      <h2>Причины отказа</h2>
      {data.rejection_reasons.length === 0 ? (
        <p className="muted">За период отказов с указанной причиной нет.</p>
      ) : (
        <ul className="list">
          {data.rejection_reasons.map((r) => (
            <li key={r.reason} className="item static">
              <span className="item-name">{r.reason}</span>
              <span className="badge">{r.count}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
