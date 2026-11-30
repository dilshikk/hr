// Логика экрана «Отчёты» без React: периоды, даты по Ташкенту, параметры запроса.
import type { Stage } from "./types";

// Совпадает с FUNNEL_PATH в backend/app/services/reports.py (стажировка необязательна и в цепочку не входит).
export const FUNNEL_PATH: Stage[] = ["new", "review", "contact", "interview", "offer", "hired"];

export const PRESETS = [7, 30, 90] as const;
export type Preset = (typeof PRESETS)[number];

// Сервер считает дни по Ташкенту и не принимает период длиннее года.
export const MAX_PERIOD_DAYS = 366;
const TZ = "Asia/Tashkent";
const DAY_MS = 86_400_000;

export type ReportFilter = { from: string; to: string; branchId: number | null };

/** Сегодняшняя дата по Ташкенту в формате YYYY-MM-DD (формат en-CA даёт именно его). */
export function todayTashkent(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(now);
}

/** Сдвиг календарной даты YYYY-MM-DD на n дней. Считаем в UTC, чтобы не мешал переход на летнее время. */
export function shiftDate(iso: string, days: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d) + days * DAY_MS).toISOString().slice(0, 10);
}

/** Период «последние n дней», включая сегодня. */
export function presetPeriod(days: Preset, today: string): { from: string; to: string } {
  return { from: shiftDate(today, -(days - 1)), to: today };
}

/** Какой пресет совпадает с периодом (для подсветки кнопки), или null для своего периода. */
export function activePreset(from: string, to: string, today: string): Preset | null {
  return PRESETS.find((p) => to === today && from === shiftDate(today, -(p - 1))) ?? null;
}

/** Проверка периода до запроса - те же правила, что на сервере. null, если всё в порядке. */
export function periodError(from: string, to: string, today: string): string | null {
  if (!from || !to) return "Укажите обе даты";
  if (from > to) return "Начало периода позже конца";
  if (to > today) return "Конец периода в будущем";
  const days = (Date.parse(to) - Date.parse(from)) / DAY_MS + 1;
  if (days > MAX_PERIOD_DAYS) return `Период не длиннее ${MAX_PERIOD_DAYS} дней`;
  return null;
}

export function reportQuery({ from, to, branchId }: ReportFilter): string {
  const params = new URLSearchParams({ date_from: from, date_to: to });
  if (branchId !== null) params.set("branch_id", String(branchId));
  return params.toString();
}

/** Доля от числа кандидатов периода для ширины полосы воронки, 0-100. */
export function barWidth(count: number, total: number): number {
  return total > 0 ? Math.min(100, Math.round((count * 100) / total)) : 0;
}

export const formatRate = (rate: number | null) => (rate === null ? "—" : `${rate.toLocaleString("ru-RU")}%`);

export const formatDays = (days: number | null) =>
  days === null ? "—" : `${days.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} дн.`;
