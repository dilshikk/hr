import type {
  Assignee, Branch, Candidate, CandidateDocument, CandidateEvent, Employee, Interview, InterviewListItem, Me, Stage,
  Vacancy,
} from "./types";
import { reportQuery, type ReportFilter } from "./reports";

const BASE = "/api/v1";

// Токен только в памяти: не пишем в localStorage, чтобы его нельзя было украсть после закрытия.
let token: string | null = null;

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Вытаскивает понятное сообщение из ответа FastAPI (detail строкой или списком ошибок валидации). */
function detailMessage(body: unknown): string | null {
  if (!body || typeof body !== "object" || !("detail" in body)) return null;
  const { detail } = body;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail[0] && typeof detail[0] === "object" && "msg" in detail[0]) {
    const msg = detail[0].msg;
    // Pydantic добавляет префикс «Value error, » к нашим сообщениям.
    if (typeof msg === "string") return msg.replace(/^Value error, /, "");
  }
  return null;
}

/** Ответы, которые отдаёт nginx, а не API, приходят без JSON. */
const STATUS_MESSAGES: Record<number, string> = {
  413: "Файл слишком большой",
};

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const headers: Record<string, string> = {};
  // Для FormData браузер сам ставит multipart/form-data с boundary.
  if (!(init.body instanceof FormData)) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(BASE + path, { ...init, headers });
  if (!res.ok) {
    let message = STATUS_MESSAGES[res.status] ?? "Что-то пошло не так. Попробуйте ещё раз";
    try {
      message = detailMessage(await res.json()) ?? message;
    } catch {
      /* тело не JSON — оставляем общее сообщение */
    }
    throw new ApiError(res.status, message);
  }
  return res;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await send(path, init);
  return res.json() as Promise<T>;
}

/** Имя файла из Content-Disposition: attachment; filename="...". */
function fileName(res: Response, fallback: string): string {
  const match = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
  return match?.[1] ?? fallback;
}

export const errorText = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

type SessionResponse = {
  token: string | null;
  role: string;
  twofa: "setup" | "verify" | null;
  challenge: string | null;
  recovery_codes: string[] | null;
};

/** Первый шаг входа. Owner и HR Admin получают не сессию, а задание «введите код». */
export type LoginResult =
  | { status: "ok" }
  | { status: "twofa"; mode: "setup" | "verify"; challenge: string };

export async function login(initData: string): Promise<LoginResult> {
  const res = await request<SessionResponse>("/auth/telegram", {
    method: "POST",
    body: JSON.stringify({ init_data: initData }),
  });
  if (res.twofa && res.challenge) return { status: "twofa", mode: res.twofa, challenge: res.challenge };
  token = res.token;
  return { status: "ok" };
}

const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });
const patch = (body: unknown): RequestInit => ({ method: "PATCH", body: JSON.stringify(body) });

export const twofa = {
  setup: (challenge: string) => request<{ secret: string; uri: string }>("/auth/2fa/setup", post({ challenge })),
  /** Подтверждает первый код; возвращает коды восстановления (показываются один раз). */
  async confirm(challenge: string, code: string): Promise<string[]> {
    const res = await request<SessionResponse>("/auth/2fa/confirm", post({ challenge, code }));
    token = res.token;
    return res.recovery_codes ?? [];
  },
  async verify(challenge: string, code: string): Promise<void> {
    const res = await request<SessionResponse>("/auth/2fa/verify", post({ challenge, code }));
    token = res.token;
  },
};

export type Dashboard = {
  total: number;
  new_last_week: number;
  in_progress: number;
  hired: number;
  open_vacancies: number;
  by_stage: Record<Stage, number>;
};

/** Ответ GET /reports/summary (backend/app/schemas/report.py). */
export type ReportSummary = {
  date_from: string;
  date_to: string;
  branch_id: number | null;
  created: number;
  reached: Record<Stage, number>;
  current: Record<Stage, number>;
  conversions: { from_stage: Stage; to_stage: Stage; rate: number | null }[];
  hired_in_period: number;
  median_days_to_hire: number | null;
  rejection_reasons: { reason: string; count: number }[];
};

export type AuditEntry = {
  id: number;
  actor_id: number | null;
  actor_name: string | null;
  action: string;
  target: string;
  created_at: string;
};

export type ScheduleStatus = "scheduled" | "done" | "cancelled";

export type ScheduledInterview = {
  id: number;
  candidate_id: number;
  candidate_name: string;
  interviewer_id: number;
  interviewer_name: string;
  starts_at: string;
  duration_min: number;
  format: "offline" | "online";
  status: ScheduleStatus;
  score: number | null;
  comment: string;
};

export type NewScheduledInterview = {
  candidate_id: number;
  interviewer_id: number;
  starts_at: string;
  duration_min: number;
  format: "offline" | "online";
};

export type NewCandidate = {
  full_name: string;
  phone: string | null;
  branch_id: number;
  vacancy_id: number | null;
  /** true — сохранить, даже если сервер нашёл кандидата с тем же телефоном (ответ 409). */
  confirm_duplicate?: boolean;
};

/** Частичное изменение карточки. null для phone, vacancy_id, assignee_id очищает поле. */
export type CandidatePatch = Partial<{
  full_name: string;
  phone: string | null;
  vacancy_id: number | null;
  assignee_id: number | null;
  notes: string;
}>;

export type CandidateFilter = { stage?: Stage | ""; q?: string };

function candidatesQuery({ stage, q }: CandidateFilter): string {
  const params = new URLSearchParams({ limit: "100" });
  if (stage) params.set("stage", stage);
  if (q?.trim()) params.set("q", q.trim());
  return params.toString();
}

function uploadBody(file: File): RequestInit {
  const form = new FormData();
  form.append("file", file);
  return { method: "POST", body: form };
}

export const api = {
  me: () => request<Me>("/me"),
  dashboard: () => request<Dashboard>("/dashboard/summary"),
  reportSummary: (filter: ReportFilter) => request<ReportSummary>(`/reports/summary?${reportQuery(filter)}`),
  async reportCsv(filter: ReportFilter): Promise<{ blob: Blob; name: string }> {
    const res = await send(`/reports/candidates.csv?${reportQuery(filter)}`);
    return { blob: await res.blob(), name: fileName(res, `candidates_${filter.from}_${filter.to}.csv`) };
  },
  audit: (action: string, offset: number, limit: number) =>
    request<AuditEntry[]>(
      `/audit?limit=${limit}&offset=${offset}${action ? `&action=${encodeURIComponent(action)}` : ""}`,
    ),
  schedule: (status: ScheduleStatus) => request<ScheduledInterview[]>(`/schedule?limit=100&status=${status}`),
  createInterview: (body: NewScheduledInterview) => request<ScheduledInterview>("/schedule", post(body)),
  cancelInterview: (id: number) => request<ScheduledInterview>(`/schedule/${id}/cancel`, { method: "POST" }),
  scoreInterview: (id: number, score: number, comment: string) =>
    request<ScheduledInterview>(`/schedule/${id}/score`, post({ score, comment })),
  candidates: (filter: CandidateFilter = {}) => request<Candidate[]>(`/candidates?${candidatesQuery(filter)}`),
  candidate: (id: number) => request<Candidate>(`/candidates/${id}`),
  createCandidate: (body: NewCandidate) => request<Candidate>("/candidates", post(body)),
  updateCandidate: (id: number, body: CandidatePatch) => request<Candidate>(`/candidates/${id}`, patch(body)),
  candidateEvents: (id: number) => request<CandidateEvent[]>(`/candidates/${id}/events`),
  candidateAssignees: (id: number) => request<Assignee[]>(`/candidates/${id}/assignees`),
  moveStage: (id: number, stage: Stage, reason: string) =>
    request<Candidate>(`/candidates/${id}/stage`, post({ stage, reason })),
  /** nextContactAt = null снимает напоминание. */
  setReminder: (id: number, nextContactAt: string | null, note: string) =>
    request<Candidate>(`/candidates/${id}/reminder`, post({ next_contact_at: nextContactAt, note })),
  documents: (candidateId: number) => request<CandidateDocument[]>(`/candidates/${candidateId}/documents`),
  uploadDocument: (candidateId: number, file: File) =>
    request<CandidateDocument>(`/candidates/${candidateId}/documents`, uploadBody(file)),
  async downloadDocument(candidateId: number, docId: number): Promise<Blob> {
    const res = await send(`/candidates/${candidateId}/documents/${docId}`);
    return res.blob();
  },
  async deleteDocument(candidateId: number, docId: number): Promise<void> {
    await send(`/candidates/${candidateId}/documents/${docId}`, { method: "DELETE" });
  },
  vacancies: () => request<Vacancy[]>("/vacancies?limit=100"),
  createVacancy: (body: { title: string; branch_id: number; description: string }) =>
    request<Vacancy>("/vacancies", post(body)),
  setVacancyStatus: (id: number, status: string) => request<Vacancy>(`/vacancies/${id}/status`, post({ status })),
  branches: () => request<Branch[]>("/branches"),
  createBranch: (name: string) => request<Branch>("/branches", post({ name })),
  employees: () => request<Employee[]>("/employees?limit=100"),
  updateEmployee: (id: number, body: { role?: string; branch_id?: number; is_active?: boolean }) =>
    request<Employee>(`/employees/${id}`, patch(body)),
  resetEmployeeTwoFactor: (id: number) => request<Employee>(`/employees/${id}/reset-2fa`, { method: "POST" }),
  interviews: () => request<InterviewListItem[]>("/interviews?limit=100"),
  interview: (id: number) => request<Interview>(`/interviews/${id}`),
};
