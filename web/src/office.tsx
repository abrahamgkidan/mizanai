import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import {
  ApiError, ROLES, date, get, moment, money, post, words,
  type AuditCheck, type AuditItem, type Batch, type Report, type Role, type Side, type User,
} from "./api";
import { Fold, Page, Said, Tag, Waiting, useLoad } from "./ui";

export const pct = (v: number | null | undefined) => (v == null ? "No cases" : `${Math.round(+(v * 100).toFixed(6))}%`);

export function Results() {
  const { data, error, reload } = useLoad<Report>("/reports/performance");
  return data ? <ReportPage title="Back-test results" report={data} /> : <NoReport error={error} reload={reload} />;
}

export function NoReport({ error, reload }: { error?: ApiError; reload: () => void }) {
  return <Page title="Back-test results">{error?.status === 404 ? <div className="empty"><h2>No report yet</h2><p>This model was registered without a back-test report.</p></div> : <Waiting error={error} reload={reload} />}</Page>;
}

export function ReportPage({ title, report: r, children }: { title: ReactNode; report: Report; children?: ReactNode }) {
  const sides: Side[] = [r.model, r.rules_same_alerts, r.rules];
  const share = (k: string) => sides.map((s, i) => {
    const ci = s.ci95[k];
    return <td key={i} className="n">{pct(s.metrics[k])}<small>{s.counts[k].numerator} of {s.counts[k].denominator}</small>{ci?.[0] != null && <small>{pct(ci[0])} to {pct(ci[1])}</small>}</td>;
  });
  const days = (k: string) => sides.map((s, i) => <td key={i} className="n">{s.counts[k].numerator ? `${Math.round(s.metrics[k]!)} days` : "None caught"}<small>{s.counts[k].numerator} loans</small></td>);
  const plain = (f: (s: Side) => number) => sides.map((s, i) => <td key={i} className="n">{f(s)}</td>);
  const part = (k: string) => (s: Side) => ({ v: s.metrics[k], said: pct(s.metrics[k]), of: `${s.counts[k].numerator} of ${s.counts[k].denominator}` });
  const early = (s: Side) => { const c = s.counts.median_days_before_miss, v = s.metrics.median_days_before_miss; return { v: c.numerator ? v : null, said: c.numerator ? `${Math.round(v!)} days` : "None", of: `${c.numerator} loans` }; };
  const missed = (s: Side) => ({ v: s.missed_problem_loans, said: String(s.missed_problem_loans), of: `of ${s.counts.recall_before_miss.denominator}` });
  return (
    <Page title={title} name={title === "Back-test results" ? "Back-test" : "Model report"} sub={<><span>Scores {date(r.period.from)} to {date(r.period.to)}</span><span>Outcomes to {date(r.period.outcomes_to)}</span></>}>
      <p className="quiet lead">{r.notes.join(" ")}</p>
      <div className="versus">
        <Versus title="Warning before the first missed payment" note="Median, for the loans caught" sides={sides} of={early} />
        <Versus title="Flags that were right" sides={sides} of={part("precision")} top={1} />
        <Versus title="Problem loans flagged in time" sides={sides} of={part("recall_before_miss")} top={1} />
        <Versus title="Problem loans missed" note="Fewer is better" sides={sides} of={missed} top={r.model.counts.recall_before_miss.denominator} />
      </div>
      <div className="folds">
        <Fold title="All measures">
          <div className="scroll"><table className="compare">
            <thead><tr><th>Measure</th>{SIDES.map((s) => <th key={s} className="n">{s}</th>)}</tr></thead>
            <tbody>
              <tr><td>Median days before the first missed payment</td>{days("median_days_before_miss")}</tr>
              <tr><td>Median days ahead of the watch list</td>{days("median_days_before_watchlist")}</tr>
              <tr><td>Correct flags</td>{share("precision")}</tr>
              <tr><td>Unneeded flags</td>{plain((s) => s.unneeded_flags)}</tr>
              <tr><td>Problem loans flagged before the miss</td>{share("recall_before_miss")}</tr>
              <tr><td>Flagged at least 30 days before</td>{share("recall_30d_before_miss")}</tr>
              <tr><td>Problem loans missed</td>{plain((s) => s.missed_problem_loans)}</tr>
            </tbody>
          </table></div>
          <p className="quiet">Ranges are 95% intervals.</p>
        </Fold>
        {Object.entries(r.segments).map(([name, groups]) => (
          <Fold key={name} title={`By ${name}`}><div className="scroll"><table>
            <thead><tr><th>Group</th><th className="n">Correct flags</th><th className="n">Caught before the miss</th><th className="n">Median days</th></tr></thead>
            <tbody>{groups.map((g) => (
              <tr key={g.group}><td>{words(g.group)}</td><td className="n">{pct(g.precision)}<small>{g.correct} of {g.alerts}</small></td><td className="n">{pct(g.recall_before_miss)}<small>{g.caught} of {g.problem_loans}</small></td><td className="n">{g.median_days_before_miss ?? "None caught"}</td></tr>
            ))}</tbody></table></div></Fold>
        ))}
        <Fold title="Missed problem loans" note={r.missed_problem_loans.length}>
          <div className="scroll"><table><thead><tr><th>Loan</th><th>First missed payment</th><th>Sector</th><th>Likely reason</th></tr></thead>
            <tbody>{r.missed_problem_loans.map((m) => <tr key={m.loan_id}><td>{m.loan_id}</td><td>{date(m.first_missed_payment)}</td><td>{words(m.sector)}</td><td>{m.likely_reason}</td></tr>)}</tbody></table></div>
        </Fold>
      </div>
      {children}
    </Page>
  );
}

const SIDES = ["MizanAI", "Simple rules, same number of flags", "Simple rules, standard setting"];

/** One measure, with MizanAI beside the simple rules (RPT-02). */
function Versus({ title, note, sides, of, top }: { title: string; note?: string; sides: Side[]; of: (s: Side) => { v: number | null; said: string; of: string }; top?: number }) {
  const rows = sides.map(of), most = top ?? Math.max(1, ...rows.map((r) => r.v ?? 0));
  return (
    <section><h2>{title}</h2><p className="big">{rows[0].said}</p>
      <ul>{rows.map((r, i) => <li key={i}><span>{SIDES[i]}</span><span className="n">{r.said} <small>{r.of}</small></span><i style={{ width: `${((r.v ?? 0) / most) * 100}%` }} /></li>)}</ul>
      {note && <small>{note}</small>}
    </section>
  );
}

const FILES = ["loans", "schedule", "payments", "events", "watchlist"] as const;

export function Imports({ user }: { user: User }) {
  const { data, error, reload } = useLoad<{ items: Batch[] }>("/imports");
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<{ busy?: boolean; bad?: string; good?: string }>({});
  const waiting = data?.items.some((b) => b.scoring?.status === "queued");
  useEffect(() => { if (!waiting) return; const end = Date.now() + 15 * 60000; const t = setInterval(() => { if (Date.now() < end) reload(); }, 4000); return () => clearInterval(t); }, [waiting, reload]);
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setState({ busy: true });
    try {
      const b = await post<Batch>("/imports", new FormData(e.currentTarget));
      setOpen(false);
      setState({ good: `Batch ${b.id}: ${money(b.rows_total)} rows read, ${money(b.rows_defective)} set aside.` });
    } catch (x) {
      const b = (x as ApiError).body as Partial<Batch> | null;
      setState({ bad: b?.status === "rejected" ? `Batch ${b.id} was rejected: ${money(b.rows_defective!)} of ${money(b.rows_total!)} rows are defective. The last good batch stays in use.` : (x as Error).message });
    }
    reload();
  };
  return (
    <Page title="Imports" aside={user.role === "admin" && !open && <button className="main" onClick={() => { setOpen(true); setState({}); }}>Import files</button>}>
      {open && (
        <form onSubmit={send} className="panel">
          <div className="grid">
            {FILES.map((f) => <label key={f}>{f}.csv<input type="file" name={f} accept=".csv,text/csv" required autoFocus={f === "loans"} /></label>)}
            <label>Score as of<input type="date" name="as_of" required /></label>
          </div>
          <button className="main" disabled={state.busy}>{state.busy ? "Checking files" : "Import batch"}</button> <button type="button" className="plain" disabled={state.busy} onClick={() => { setOpen(false); setState({}); }}>Cancel</button>
        </form>
      )}
      <Said {...state} />
      {!data ? <Waiting error={error} reload={reload} /> : !data.items.length ? <div className="empty"><h2>Nothing imported yet</h2></div> : (
        <div className="scroll"><table>
          <thead><tr><th>Batch</th><th>Status</th><th className="n">Rows</th><th className="n">Set aside</th><th>Scoring</th></tr></thead>
          <tbody>{data.items.map((b) => (
            <tr key={b.id}><td>{b.id}<small>{moment(b.created_at)}</small></td>
              <td><Tag kind={b.is_current ? "good" : b.status === "rejected" ? "flag" : "calm"}>{b.is_current ? "In use" : words(b.status)}</Tag></td>
              <td className="n">{money(b.rows_total)}</td><td className="n">{money(b.rows_defective)}{Object.entries(b.defects).filter(([, n]) => n).map(([k, n]) => <small key={k}>{words(k.toLowerCase())}: {money(n)}</small>)}
                {b.rows_defective > 0 && user.role === "admin" && <a href={`/api/imports/${b.id}/defects.csv`} download>Defect list</a>}</td>
              <td>{b.scoring && <>{b.scoring.status === "done" ? "Scored" : words(b.scoring.status)} as of {date(b.scoring.as_of)}{b.scoring.error && <p className="bad">{b.scoring.error}</p>}</>}</td></tr>
          ))}</tbody></table></div>
      )}
    </Page>
  );
}

export function Users({ user }: { user: User }) {
  const { data, error, reload } = useLoad<{ items: User[] }>("/users");
  const [open, setOpen] = useState(false);
  const [role, setRole] = useState<Role>("officer");
  const [state, setState] = useState<{ bad?: string; good?: string }>({});
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    try {
      await post("/users", { username: v.username, password: v.password, role, districts: (v.districts ?? "").split(/[\s,]+/).filter(Boolean) });
      setOpen(false); setState({ good: `${v.username} can now sign in.` }); reload();
    } catch (x) { setState({ bad: (x as Error).message }); }
  };
  return (
    <Page title="Users" aside={user.role === "admin" && !open && <button className="main" onClick={() => { setOpen(true); setState({}); }}>Add user</button>}>
      {open && (
        <form onSubmit={send} className="panel" autoComplete="off">
          <div className="grid">
            <label>Username<input name="username" required maxLength={100} autoFocus /></label>
            <label>First password, 12 or more characters<input name="password" type="password" required minLength={12} autoComplete="new-password" /></label>
            <label>Role<select value={role} onChange={(e) => setRole(e.target.value as Role)}>{Object.entries(ROLES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            {role === "officer" && <label>Districts, separated by commas<input name="districts" placeholder="D01, D02" required /></label>}
          </div>
          <button className="main">Add user</button> <button type="button" className="plain" onClick={() => { setOpen(false); setState({}); }}>Cancel</button>
        </form>
      )}
      <Said {...state} />
      {!data ? <Waiting error={error} reload={reload} /> : (
        <div className="scroll"><table><thead><tr><th>Username</th><th>Role</th><th>Districts</th></tr></thead>
          <tbody>{data.items.map((u) => <tr key={u.username}><td>{u.username}</td><td>{ROLES[u.role]}</td><td>{u.role === "officer" ? u.districts.join(", ") || "None assigned" : ""}</td></tr>)}</tbody></table></div>
      )}
    </Page>
  );
}

export function Audit() {
  const { data, error, reload } = useLoad<{ items: AuditItem[] }>("/audit?limit=500");
  return (
    <Page title="Audit log" sub="Latest 500 events">
      <SealCheck />
      {!data ? <Waiting error={error} reload={reload} /> : (
        <div className="scroll"><table><thead><tr><th>Time</th><th>User</th><th>Event</th><th>Item</th><th>Detail</th></tr></thead>
          <tbody>{data.items.map((a) => <tr key={a.id}><td className="nowrap">{moment(a.at)}</td><td>{a.actor}</td><td>{words(a.action)}</td><td>{a.object}</td><td className="detail">{Object.entries(a.detail).filter(([, v]) => v !== null).map(([k, v]) => `${words(k)}: ${Array.isArray(v) ? v.join(", ") : v}`).join("; ")}</td></tr>)}</tbody></table></div>
      )}
    </Page>
  );
}

function SealCheck() {
  const [state, setState] = useState<{ busy?: boolean; bad?: string; good?: AuditCheck }>({});
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const seal = String(new FormData(e.currentTarget).get("seal")).trim();
    setState({ busy: true });
    try {
      const r = await get<AuditCheck>(`/audit/check${seal ? `?seal=${encodeURIComponent(seal)}` : ""}`);
      setState(r.ok ? { good: r } : { bad: `The check failed: ${r.problem}. Tell the bank's security team.` });
    } catch (x) { setState({ bad: (x as Error).message }); }
  };
  return (
    <form onSubmit={send} className="inline">
      <label>Last seal you noted, if any<input name="seal" autoComplete="off" spellCheck={false} maxLength={100} pattern="\s*[0-9]+-[0-9a-f]{16}\s*" title="A seal looks like 1204-9f3a5c0e77b1d2aa" /></label>
      <button className="main" disabled={state.busy}>{state.busy ? "Checking" : "Check the log"}</button>
      {state.bad && <p className="bad" role="alert">{state.bad}</p>}
      {state.good && <div role="status"><p className="good">All {money(state.good.events)} events are as they were written.</p><p>Seal: <code>{state.good.seal}</code>. Write it down outside this server and enter it at the next check. It protects the events up to now.</p></div>}
    </form>
  );
}
