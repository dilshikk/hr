export type Stage =
  | "new" | "review" | "contact" | "interview" | "trial"
  | "offer" | "hired" | "rejected" | "reserve";

export type Candidate = {
  id: number;
  full_name: string;
  phone: string | null;
  branch_id: number;
  vacancy_id: number | null;
  stage: Stage;
  assignee_id: number | null;
  /** Есть только в карточке (GET /candidates/{id}), в списке не приходит. */
  assignee_name?: string | null;
  notes: string;
  next_contact_at: string | null;
  next_contact_note: string;
};

export type CandidateEvent = {
  id: number;
  from_stage: Stage;
  to_stage: Stage;
  reason: string;
  actor_id: number | null;
  actor_name: string | null;
  created_at: string;
};

/** Ответ GET /candidates/{id}/documents (backend/app/schemas/document.py). */
export type CandidateDocument = {
  id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  uploaded_by: number | null;
  uploaded_by_name: string | null;
  created_at: string;
};

export type Assignee = { id: number; full_name: string; role: string };

export type Vacancy = { id: number; title: string; branch_id: number; status: string };
export type Branch = { id: number; name: string };
export type Me = { id: number; name: string; role: string; branch_id: number | null };
export type Employee = {
  id: number;
  telegram_id: number;
  full_name: string;
  role: string;
  branch_id: number | null;
  is_active: boolean;
};

export type InterviewListItem = {
  id: number;
  user_id: number;
  name: string;
  status: string;
  q_count: number;
};

export type Interview = InterviewListItem & {
  qa_log: { q: string; a: string }[];
  report_resume: unknown;
  report_skills: unknown;
  report_personality: unknown;
};

export const STAGE_LABELS: Record<Stage, string> = {
  new: "Новый",
  review: "Рассмотрение",
  contact: "Связались",
  interview: "Собеседование",
  trial: "Стажировка",
  offer: "Оффер",
  hired: "Принят",
  rejected: "Отказ",
  reserve: "Резерв",
};

export const ROLE_LABELS: Record<string, string> = {
  owner: "Владелец",
  hr_admin: "HR-администратор",
  recruiter: "Рекрутер",
  branch_manager: "Управляющий филиалом",
  viewer: "Только просмотр",
};

// Должно совпадать с backend/app/services/pipeline.py; сервер всё равно проверяет переход сам.
export const TRANSITIONS: Record<Stage, Stage[]> = {
  new: ["review", "rejected", "reserve"],
  review: ["contact", "rejected", "reserve"],
  contact: ["interview", "rejected", "reserve"],
  interview: ["trial", "offer", "rejected", "reserve"],
  trial: ["offer", "rejected", "reserve"],
  offer: ["hired", "rejected", "reserve"],
  reserve: ["review", "contact", "rejected"],
  hired: [],
  rejected: [],
};

const WRITE_ROLES = new Set(["owner", "hr_admin", "recruiter", "branch_manager"]);
export const canWrite = (role: string) => WRITE_ROLES.has(role);
// Права ниже совпадают с backend/app/core/permissions.py (сервер проверяет сам, здесь только для показа UI).
export const isManager = (role: string) => role === "owner" || role === "hr_admin";
export const isOwner = (role: string) => role === "owner";

/** Какие роли текущий пользователь может выдавать (HR Admin не выдаёт Owner/HR Admin). */
export function assignableRoles(actorRole: string): string[] {
  if (actorRole === "owner") return Object.keys(ROLE_LABELS);
  if (actorRole === "hr_admin") return ["recruiter", "branch_manager", "viewer"];
  return [];
}

/** Может ли текущий пользователь менять этого сотрудника. */
export function canEditEmployee(me: Me, target: Employee): boolean {
  if (me.id === target.id) return false;
  if (me.role === "owner") return true;
  return me.role === "hr_admin" && !isManager(target.role);
}

/** Сброс 2FA: только Owner, только другому сотруднику с обязательной 2FA (как can_reset_2fa на сервере). */
export function canResetTwoFactor(me: Me, target: Employee): boolean {
  return isOwner(me.role) && me.id !== target.id && isManager(target.role);
}

// Время в интерфейсе всегда по Ташкенту (UTC+5, без перехода на летнее время),
// независимо от часового пояса телефона.
const TASHKENT_OFFSET_MS = 5 * 60 * 60 * 1000;

/** Значение поля datetime-local («2026-12-01T14:00») по Ташкенту -> ISO в UTC. */
export const tashkentInputToIso = (local: string) => new Date(`${local}:00+05:00`).toISOString();

/** ISO-время -> «01.12.2026 14:00» по Ташкенту. */
export function formatTashkent(iso: string): string {
  const d = new Date(new Date(iso).getTime() + TASHKENT_OFFSET_MS);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getUTCDate())}.${pad(d.getUTCMonth() + 1)}.${d.getUTCFullYear()} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
