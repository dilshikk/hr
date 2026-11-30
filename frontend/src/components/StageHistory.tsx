import { api } from "../api";
import { useLoad } from "../hooks/useLoad";
import { formatTashkent, STAGE_LABELS } from "../types";

type Props = { candidateId: number; version: number };

/** История переходов по этапам. version меняется после смены этапа, чтобы перезагрузить список. */
export default function StageHistory({ candidateId, version }: Props) {
  // key на родителе не нужен: передаём version в key внутреннего блока.
  return <HistoryList key={`${candidateId}-${version}`} candidateId={candidateId} />;
}

function HistoryList({ candidateId }: { candidateId: number }) {
  const events = useLoad(() => api.candidateEvents(candidateId), "Не удалось загрузить историю");

  return (
    <div className="stack">
      <h2>История этапов</h2>
      {events.error && <p className="error">{events.error}</p>}
      {!events.error && !events.data && <p className="muted small">Загрузка…</p>}
      {events.data?.length === 0 && <p className="muted small">Этап ещё не меняли</p>}
      {events.data && events.data.length > 0 && (
        <ul className="list">
          {events.data.map((e) => (
            <li key={e.id} className="item static column">
              <span>
                {STAGE_LABELS[e.from_stage] ?? e.from_stage} {"→"} {STAGE_LABELS[e.to_stage] ?? e.to_stage}
              </span>
              {e.reason && <span className="small">Причина: {e.reason}</span>}
              <span className="muted small">
                {formatTashkent(e.created_at)} · {e.actor_name || "Система"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
