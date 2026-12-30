export type Role = "officer" | "risk_lead" | "auditor" | "admin";
export type Decision = "keep_watching" | "contact_borrower" | "prepare_restructuring" | "not_a_concern";
export interface User { username: string; role: Role; districts: string[]; active?: boolean }
export interface LoanRow {
  loan_id: string; sector: string; district: string; product: string; outstanding: number; currency: string;
}
export interface ListItem extends LoanRow {
  rank: number; score: number; main_reason: string; main_reason_amharic: string | null; records_set_aside: number; weeks_flagged: number; decision_status: Decision | "none"; reviewed: boolean; recent: { days_late: number; paid: boolean }[];
}
export interface Worklist {
  as_of: string | null; total_flagged: number; capacity: number; left_off: number; items: ListItem[];
  hidden: { count: number; items: (LoanRow & { score: number; hidden_until: string })[] };
  insufficient_history: { count: number; items: LoanRow[] }; progress: { reviewed: number; of: number };
}
export interface Template {
  code: string; english: string; draft: string; amharic: string | null; approved_by: string | null; approved_on: string | null; set_by: string | null;
  example: { english: string; draft: string; amharic: string | null };
}
export interface Instalment {
  instalment_no: number; due_date: string; amount_due: number; paid_in_full_at: string | null; amount_paid: number;
  days_late: number | null; state: "paid" | "part_paid" | "unpaid" | "upcoming";
}
export interface ScorePoint { as_of: string; score: number | null; status: string; flagged: boolean }
export interface DecisionEntry {
  id: number; decision: Decision; note: string; user: string; created_at: string; corrects_id: number | null;
}
export interface LoanPage {
  loan: LoanRow & {
    borrower_id: string; disbursed_at: string; principal: number; frequency_months: number; instalment_count: number;
  };
  as_of: string; run_id: number; status: "scored" | "insufficient_history" | "not_eligible"; score: number | null; flagged: boolean;
  reasons: { code: string; sentence: string; period: string; amharic: string | null; period_amharic: string | null; evidence: { metric: string; value: number }[] }[];
  records_set_aside: number; hidden_until: string | null; timeline: Instalment[]; score_history: ScorePoint[]; decisions: DecisionEntry[];
}
export interface Side {
  metrics: Record<string, number | null>; counts: Record<string, { numerator: number; denominator: number }>;
  unneeded_flags: number; missed_problem_loans: number; ci95: Record<string, [number | null, number | null]>;
}
export interface Report {
  period: { from: string; to: string; outcomes_to: string }; model: Side; rules: Side; rules_same_alerts: Side;
  segments: Record<string, {
    group: string; alerts: number; correct: number; problem_loans: number; caught: number;
    precision: number | null; recall_before_miss: number | null; median_days_before_miss: number | null;
  }[]>;
  missed_problem_loans: { loan_id: string; first_missed_payment: string; sector: string; likely_reason: string }[];
  notes: string[];
}
export interface Model {
  id: number; kind: string; status: "candidate" | "active" | "retired"; created_at: string; approved_by: string | null;
  metrics: { choice?: string; cutoff?: string }; backtest: Record<string, number> | null;
}
export interface Alert { check: string; message: string }
interface Check { status: "ok" | "alert" | "not_measured"; note: string | null }
export interface Monitoring {
  as_of: string | null; run_id: number; model_id: number; alerts: Alert[];
  inputs: Check & { loans?: number; limit?: number; items?: { name: string; shift: number; status: string }[] };
  scores: Check & { shift?: number | null; limit?: number; flagged?: number; expected_flagged?: number | null };
  freshness: Check & { last_record?: string | null; days_behind?: number | null; list_age_days: number };
  accuracy: Check & {
    from?: string | null; to?: string | null; flags?: number; correct_flags?: number; expected_precision?: number | null;
    problem_loans?: number; caught?: number; expected_recall?: number | null;
  };
  model: Check & { active_id: number };
  history: { as_of: string; run_id: number; alerts: number | null; score_shift: number | null }[];
}
interface Share { done: number; of: number; share: number | null; waiting: number }
export interface Goal extends Share { days: number; target: number; status: "met" | "below" | "not_known" }
export interface Monthly {
  month: string; counted_since: string | null; months: string[]; flags: number; reviewed: Goal; acted: Goal; notes: string[];
  lists: { as_of: string; made_at: string; listed: number }[];
  districts: { district: string; flags: number; reviewed: Share; acted: Share }[];
  targets: { reviewed: number; acted: number; signed_by: string | null; signed_on: string | null; set_by: string | null };
}
export interface Batch {
  id: number; status: "accepted" | "rejected"; created_at: string; rows_total: number; rows_defective: number;
  defects: Record<string, number>; is_current: boolean;
  scoring: { as_of: string; status: "queued" | "done" | "failed"; error: string | null } | null;
}
export interface AuditCheck { ok: boolean; events: number; seal: string | null; problem: string | null }
export interface AuditItem { id: number; at: string; actor: string; action: string; object: string; detail: object }

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly body: unknown) { super(message); }
}

/** Answers already seen, so that going back is instant. They are asked for again each time, and dropped when anything changes. */
const seen = new Map<string, unknown>();
let age = 0;
export const forget = () => { seen.clear(); age++; };
export const recall = <T,>(path: string | null) => (path === null ? undefined : seen.get(path) as T | undefined);

let onSignedOut = () => {};
export const whenSignedOut = (f: () => void) => { onSignedOut = f; };

async function call<T>(method: string, path: string, body?: object): Promise<T> {
  const form = body instanceof FormData;
  let r: Response;
  if (method === "POST") forget();
  const asked = age;
  try {
    r = await fetch(`/api${path}`, {
      method,
      headers: { ...(method === "POST" ? { "X-Mizan-Request": "1" } : {}), ...(body && !form ? { "Content-Type": "application/json" } : {}) },
      body: form ? body : body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "The server did not answer. Check your connection and try again.", null);
  }
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (method === "POST") forget();
  if (!r.ok) {
    if (r.status < 500) seen.delete(path);
    if (r.status === 401 && path !== "/auth/login") { forget(); onSignedOut(); }
    const d = data?.detail;
    throw new ApiError(r.status, typeof d === "string" ? sentence(d) : "That request was not accepted. Check the values and try again.", data);
  }
  if (method === "GET" && asked === age) seen.set(path, data);
  return data as T;
}
const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1) + (/[.!?]$/.test(s) ? "" : ".");
export const get = <T,>(path: string) => call<T>("GET", path);
export const post = <T,>(path: string, body?: object) => call<T>("POST", path, body);

export const DECISIONS: Record<Decision, string> = {
  keep_watching: "Keep watching", contact_borrower: "Contact borrower",
  prepare_restructuring: "Prepare restructuring", not_a_concern: "Not a concern",
};
export const ROLES: Record<Role, string> = {
  officer: "Credit officer", risk_lead: "Credit-risk lead", auditor: "Auditor", admin: "Administrator",
};
export const words = (code: string) => { if (code === "sme") return "SME"; const s = code.replace(/_/g, " "); return s.charAt(0).toUpperCase() + s.slice(1); };
export const money = (n: number) => n.toLocaleString("en-GB", { maximumFractionDigits: 0 });
export const date = (iso: string) =>
  new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
export const moment = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
