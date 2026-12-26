import { useEffect, useState, type FormEvent } from "react";
import {
  ApiError, ROLES, date, get, moment, money, post, words,
  type AuditCheck, type AuditItem, type Batch, type Model, type Report, type Role, type Side, type User,
} from "./api";
import { Page, Tag, Waiting, useLoad } from "./ui";

const pct = (v: number | null | undefined) => (v == null ? "No cases" : `${Math.round(v * 100)}%`);

export function Results() {
  const { data: r, error, reload } = useLoad<Report>("/reports/performance");
  if (!r) return (
    <Page title="Back-test results">{error?.status === 404 ? <div className="empty"><h2>No report yet</h2><p>The active model was registered without a back-test report.</p></div> : <Waiting error={error} reload={reload} />}</Page>
  );
  const sides: Side[] = [r.model, r.rules_same_alerts, r.rules];
  const share = (k: string) => sides.map((s, i) => {
    const ci = s.ci95[k];
    return <td key={i} className="n"><b>{pct(s.metrics[k])}</b><small>{s.counts[k].numerator} of {s.counts[k].denominator}</small>{ci?.[0] != null && <small>95% interval {pct(ci[0])} to {pct(ci[1])}</small>}</td>;
  });
  const days = (k: string) => sides.map((s, i) => <td key={i} className="n"><b>{s.counts[k].numerator ? `${Math.round(s.metrics[k]!)} days` : "None caught"}</b><small>{s.counts[k].numerator} loans</small></td>);
  const plain = (f: (s: Side) => number) => sides.map((s, i) => <td key={i} className="n"><b>{f(s)}</b></td>);
  return (
    <Page title="Back-test results" aside={<p className="quiet">Weekly scores {date(r.period.from)} to {date(r.period.to)}, outcomes to {date(r.period.outcomes_to)}</p>}>
      <ul className="notes">{r.notes.map((n) => <li key={n}>{n}</li>)}</ul>
      <div className="scroll"><table className="compare">
        <thead><tr><th>Measure</th><th className="n">MizanAI</th><th className="n">Simple rules, same number of flags</th><th className="n">Simple rules, standard setting</th></tr></thead>
        <tbody>
          <tr><td>Median days flagged before the first missed payment</td>{days("median_days_before_miss")}</tr>
          <tr><td>Median days ahead of the bank's watch list</td>{days("median_days_before_watchlist")}</tr>
          <tr><td>Correct flags</td>{share("precision")}</tr>
          <tr><td>Unneeded flags</td>{plain((s) => s.unneeded_flags)}</tr>
          <tr><td>Problem loans flagged before the miss</td>{share("recall_before_miss")}</tr>
          <tr><td>Flagged at least 30 days before</td>{share("recall_30d_before_miss")}</tr>
          <tr><td>Problem loans missed</td>{plain((s) => s.missed_problem_loans)}</tr>
        </tbody>
      </table></div>
      {Object.entries(r.segments).map(([name, groups]) => (
        <section key={name}><h2>By {name}</h2><div className="scroll"><table>
          <thead><tr><th>Group</th><th className="n">Correct flags</th><th className="n">Caught before the miss</th><th className="n">Median days</th></tr></thead>
          <tbody>{groups.map((g) => (
            <tr key={g.group}><td>{words(g.group)}</td><td className="n">{pct(g.precision)}<small>{g.correct} of {g.alerts}</small></td><td className="n">{pct(g.recall_before_miss)}<small>{g.caught} of {g.problem_loans}</small></td><td className="n">{g.median_days_before_miss ?? "None caught"}</td></tr>
          ))}</tbody></table></div></section>
      ))}
      <details><summary>{r.missed_problem_loans.length} problem loans were missed</summary>
        <div className="scroll"><table><thead><tr><th>Loan</th><th>First missed payment</th><th>Sector</th><th>Likely reason</th></tr></thead>
          <tbody>{r.missed_problem_loans.map((m) => <tr key={m.loan_id}><td>{m.loan_id}</td><td>{date(m.first_missed_payment)}</td><td>{words(m.sector)}</td><td>{m.likely_reason}</td></tr>)}</tbody></table></div>
      </details>
    </Page>
  );
}

export function Models({ user }: { user: User }) {
  const { data, error, reload } = useLoad<Model[]>("/models");
  const [ask, setAsk] = useState<{ id: number; act: "approve" | "rollback" } | null>(null);
  const [fail, setFail] = useState("");
  const act = async () => {
    try { await post(`/models/${ask!.id}/${ask!.act}`); setFail(""); reload(); } catch (e) { setFail((e as Error).message); }
    setAsk(null);
  };
  return (
    <Page title="Models">
      {fail && <p className="bad" role="alert">{fail}</p>}
      {!data ? <Waiting error={error} reload={reload} /> : !data.length ? <div className="empty"><h2>No models yet</h2><p>Register a trained model on the server with <code>mizan model register</code>.</p></div> : (
        <div className="scroll"><table>
          <thead><tr><th>Model</th><th>Type</th><th>Status</th><th className="n">Correct flags</th><th className="n">Caught before the miss</th><th>Approved by</th>{user.role === "risk_lead" && <th><span className="sr">Action</span></th>}</tr></thead>
          <tbody>{data.map((m) => (
            <tr key={m.id}><td>{m.id}<small>Data to {m.metrics.cutoff ? date(m.metrics.cutoff) : "unknown"}</small></td><td>{m.kind === "rules" ? "Rules" : "Trained"}</td>
              <td><Tag kind={m.status === "active" ? "good" : m.status === "candidate" ? "open" : "calm"}>{words(m.status)}</Tag></td>
              <td className="n">{m.backtest ? pct(m.backtest.precision) : "No report"}</td><td className="n">{m.backtest ? pct(m.backtest.recall_before_miss) : "No report"}</td><td>{m.approved_by}</td>
              {user.role === "risk_lead" && <td>{ask?.id === m.id ? (
                <span className="confirm">{ask.act === "approve" ? "Make this model live?" : "Return to the earlier model?"}<button className="main" onClick={act}>{ask.act === "approve" ? "Approve model" : "Roll back"}</button><button className="plain" onClick={() => setAsk(null)}>Cancel</button></span>
              ) : m.status === "candidate" ? <button onClick={() => setAsk({ id: m.id, act: "approve" })}>Approve</button> : m.status === "active" ? <button onClick={() => setAsk({ id: m.id, act: "rollback" })}>Roll back</button> : null}</td>}
            </tr>
          ))}</tbody></table></div>
      )}
    </Page>
  );
}

const FILES = ["loans", "schedule", "payments", "events", "watchlist"] as const;

export function Imports({ user }: { user: User }) {
  const { data, error, reload } = useLoad<{ items: Batch[] }>("/imports");
  const [state, setState] = useState<{ busy?: boolean; bad?: string; good?: string }>({});
  const waiting = data?.items.some((b) => b.scoring?.status === "queued");
  useEffect(() => { if (!waiting) return; const t = setInterval(reload, 4000); return () => clearInterval(t); }, [waiting, reload]);
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    setState({ busy: true });
    try {
      const b = await post<Batch>("/imports", new FormData(form));
      form.reset();
      setState({ good: `Batch ${b.id}: ${money(b.rows_total)} rows read, ${money(b.rows_defective)} set aside.` });
    } catch (x) {
      const b = (x as ApiError).body as Partial<Batch> | null;
      setState({ bad: b?.status === "rejected" ? `Batch ${b.id} was rejected: ${money(b.rows_defective!)} of ${money(b.rows_total!)} rows are defective. The last good batch stays in use.` : (x as Error).message });
    }
    reload();
  };
  return (
    <Page title="Imports">
      {user.role === "admin" && (
        <form onSubmit={send} className="panel">
          <h2>Import a weekly export</h2>
          <div className="grid">
            {FILES.map((f) => <label key={f}>{f}.csv<input type="file" name={f} accept=".csv,text/csv" required /></label>)}
            <label>Score as of<input type="date" name="as_of" required /></label>
          </div>
          <button className="main" disabled={state.busy}>{state.busy ? "Checking files" : "Import batch"}</button>
          {state.bad && <p className="bad" role="alert">{state.bad}</p>}{state.good && <p className="good" role="status">{state.good}</p>}
        </form>
      )}
      {!data ? <Waiting error={error} reload={reload} /> : !data.items.length ? <div className="empty"><h2>Nothing imported yet</h2></div> : (
        <div className="scroll"><table>
          <thead><tr><th>Batch</th><th>Status</th><th className="n">Rows</th><th className="n">Set aside</th><th>Defects</th><th>Scoring</th></tr></thead>
          <tbody>{data.items.map((b) => (
            <tr key={b.id}><td>{b.id}<small>{moment(b.created_at)}</small></td>
              <td><Tag kind={b.is_current ? "good" : b.status === "rejected" ? "flag" : "calm"}>{b.is_current ? "In use" : words(b.status)}</Tag></td>
              <td className="n">{money(b.rows_total)}</td><td className="n">{money(b.rows_defective)}</td>
              <td>{Object.entries(b.defects).filter(([, n]) => n).map(([k, n]) => <div key={k}>{words(k.toLowerCase())}: {money(n)}</div>)}
                {b.rows_defective > 0 && user.role === "admin" && <a href={`/api/imports/${b.id}/defects.csv`} download>Download defect list</a>}</td>
              <td>{b.scoring && <>{b.scoring.status === "done" ? "Scored" : words(b.scoring.status)} as of {date(b.scoring.as_of)}{b.scoring.error && <p className="bad">{b.scoring.error}</p>}</>}</td></tr>
          ))}</tbody></table></div>
      )}
    </Page>
  );
}

export function Users({ user }: { user: User }) {
  const { data, error, reload } = useLoad<{ items: User[] }>("/users");
  const [role, setRole] = useState<Role>("officer");
  const [state, setState] = useState<{ bad?: string; good?: string }>({});
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget, v = Object.fromEntries(new FormData(form)) as Record<string, string>;
    try {
      await post("/users", { username: v.username, password: v.password, role, districts: (v.districts ?? "").split(/[\s,]+/).filter(Boolean) });
      form.reset(); setState({ good: `${v.username} can now sign in.` }); reload();
    } catch (x) { setState({ bad: (x as Error).message }); }
  };
  return (
    <Page title="Users">
      {user.role === "admin" && (
        <form onSubmit={send} className="panel" autoComplete="off"><h2>Add a user</h2>
          <div className="grid">
            <label>Username<input name="username" required maxLength={100} /></label>
            <label>First password, 12 characters or more<input name="password" type="password" required minLength={12} autoComplete="new-password" /></label>
            <label>Role<select value={role} onChange={(e) => setRole(e.target.value as Role)}>{Object.entries(ROLES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            {role === "officer" && <label>Districts, separated by commas<input name="districts" placeholder="D01, D02" required /></label>}
          </div>
          <button className="main">Add user</button>
          {state.bad && <p className="bad" role="alert">{state.bad}</p>}{state.good && <p className="good" role="status">{state.good}</p>}
        </form>
      )}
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
    <Page title="Audit log" aside={<p className="quiet">Latest 500 events</p>}>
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
    <form onSubmit={send} className="panel">
      <h2>Check that nobody altered the log</h2>
      <div className="grid"><label>Seal you noted last time, if you have one<input name="seal" autoComplete="off" spellCheck={false} maxLength={100} pattern="\s*[0-9]+-[0-9a-f]{16}\s*" title="A seal looks like 1204-9f3a5c0e77b1d2aa" /></label></div>
      <button className="main" disabled={state.busy}>{state.busy ? "Checking" : "Check the log"}</button>
      {state.bad && <p className="bad" role="alert">{state.bad}</p>}
      {state.good && <div role="status"><p className="good">All {money(state.good.events)} events are as they were written.</p><p>Seal: <code>{state.good.seal}</code>. Write it down somewhere outside this server and enter it at the next check. It protects the events up to now, not later ones.</p></div>}
    </form>
  );
}
