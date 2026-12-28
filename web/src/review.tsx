import { useState, type FormEvent } from "react";
import {
  DECISIONS, date, moment, money, post, words,
  type Decision, type DecisionEntry, type LoanPage, type User, type Worklist,
} from "./api";
import { Lateness, ScoreHistory } from "./charts";
import { AlertLine } from "./models";
import { Export, Language, Link, Page, Tag, Waiting, useAmharic, useLoad } from "./ui";

// Filters outlive a visit to a loan page, so an officer returns to the same list.
let remembered: Record<string, string> = {};

export function List({ user }: { user: User }) {
  const [f, setF] = useState(remembered);
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const [wanted, want] = useAmharic();
  const everything = useLoad<Worklist>("/worklist");
  const some = useLoad<Worklist>(q ? `/worklist?${q}` : null);
  const { data, error, reload } = q ? some : everything;
  const change = (k: string, v: string) => { remembered = { ...f, [k]: v }; setF(remembered); };
  const source = [...(everything.data?.items ?? []), ...(everything.data?.hidden.items ?? []), ...(everything.data?.insufficient_history.items ?? [])];
  const pick = (k: "district" | "sector" | "product", label: string) => (
    <label>{label}
      <select value={f[k] ?? ""} onChange={(e) => change(k, e.target.value)}>
        <option value="">All</option>
        {[...new Set(source.map((x) => x[k]))].sort().map((v) => <option key={v} value={v}>{k === "district" ? v : words(v)}</option>)}
      </select>
    </label>
  );
  const w = data ?? everything.data;
  if (!w) return <Page title="Weekly list"><Waiting error={error ?? everything.error} reload={reload} /></Page>;
  if (!w.as_of) return (
    <Page title="Weekly list"><div className="empty"><h2>No loans have been scored yet</h2><p>The list appears once an administrator has imported a batch and a credit-risk lead has approved a model.</p></div></Page>
  );
  const offered = [...w.items, ...(everything.data?.items ?? [])].some((x) => x.main_reason_amharic);
  const am = offered && wanted;
  const filtered = Object.values(f).some(Boolean);
  const all = everything.data ?? (filtered ? undefined : w);
  const listed = all && all.total_flagged - all.left_off - all.hidden.count;
  return (
    <Page title="Weekly list" aside={<div><p className="quiet">Records as of {date(w.as_of)}</p><Export path="/worklist" query={[q, am && "reasons=am"].filter(Boolean).join("&")} loans={w.items.length + w.hidden.items.length + w.insufficient_history.items.length} /></div>}>
      {user.role !== "officer" && <AlertLine />}
      <div className="filters">
        {pick("district", "District")}{pick("sector", "Sector")}{pick("product", "Product")}
        <label>Decision
          <select value={f.decision_status ?? ""} onChange={(e) => change("decision_status", e.target.value)}>
            <option value="">All</option><option value="none">Not reviewed</option>
            {Object.entries(DECISIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {offered && <Language am={am} set={want} />}
        {filtered && <button className="plain" onClick={() => { remembered = {}; setF({}); }}>Clear filters</button>}
        <p className="count">{filtered ? `${w.items.length}${listed === undefined ? "" : ` of ${listed}`} loans on the list` : `${listed} loans on the list`}</p>
      </div>
      <Capacity w={w} user={user} saved={() => { everything.reload(); if (q) reload(); }} />
      {error && <Waiting error={error} reload={reload} />}
      {w.items.length ? (
        <div className="scroll"><table className="list">
          <thead><tr><th className="n">Rank</th><th>Loan</th><th>Main reason</th><th>Sector</th><th>District</th><th className="n">Outstanding</th><th className="n">Weeks flagged</th><th>Decision</th></tr></thead>
          <tbody>{w.items.map((x) => (
            <tr key={x.loan_id}>
              <td className="n rank">{x.rank}</td>
              <td><Link to={`/loans/${encodeURIComponent(x.loan_id)}`} className="loan">{x.loan_id}</Link><small>{words(x.product)}</small></td>
              <td className="why">{am && x.main_reason_amharic ? <span lang="am">{x.main_reason_amharic}</span> : x.main_reason}{x.records_set_aside > 0 && <small className="warn">Check first: {x.records_set_aside} defective records for this loan were left out.</small>}</td>
              <td>{words(x.sector)}</td><td>{x.district}</td>
              <td className="n">{money(x.outstanding)}<small>{x.currency}</small></td>
              <td className="n">{x.weeks_flagged}</td>
              <td>{x.decision_status === "none" ? <span className="quiet">Not reviewed</span> : DECISIONS[x.decision_status]}</td>
            </tr>
          ))}</tbody>
        </table></div>
      ) : <div className="empty"><h2>{filtered ? "No loans match these filters" : "No loans to review this week"}</h2>{f.decision_status === "not_a_concern" && w.hidden.count > 0 && <p>Loans marked not a concern are hidden. They are listed below.</p>}</div>}
      {w.hidden.count > 0 && (
        <details>
          <summary>{w.hidden.count} {w.hidden.count === 1 ? "loan is" : "loans are"} hidden as not a concern</summary>
          <p>Each comes back on its date, or sooner if its score rises by 0.15 or more or someone records another decision.</p>
          <div className="scroll"><table><thead><tr><th>Loan</th><th>Sector</th><th>District</th><th className="n">Outstanding</th><th>Hidden until</th></tr></thead>
            <tbody>{w.hidden.items.map((x) => (
              <tr key={x.loan_id}><td><Link to={`/loans/${encodeURIComponent(x.loan_id)}`}>{x.loan_id}</Link></td><td>{words(x.sector)}</td><td>{x.district}</td><td className="n">{money(x.outstanding)} {x.currency}</td><td>{date(x.hidden_until)}</td></tr>
            ))}</tbody></table></div>
        </details>
      )}
      {w.insufficient_history.count > 0 && (
        <details>
          <summary>{w.insufficient_history.count} loans have too little history to score</summary>
          <p>Fewer than three instalments have fallen due. These loans are not low risk; their risk is unknown.</p>
          <div className="scroll"><table><thead><tr><th>Loan</th><th>Sector</th><th>District</th><th className="n">Outstanding</th></tr></thead>
            <tbody>{w.insufficient_history.items.map((x) => (
              <tr key={x.loan_id}><td><Link to={`/loans/${encodeURIComponent(x.loan_id)}`}>{x.loan_id}</Link></td><td>{words(x.sector)}</td><td>{x.district}</td><td className="n">{money(x.outstanding)} {x.currency}</td></tr>
            ))}</tbody></table></div>
        </details>
      )}
      <p className="foot">Rank orders loans by how closely their repayments resemble earlier loans that ran into trouble. It is not a probability of default.</p>
    </Page>
  );
}

function Capacity({ w, user, saved }: { w: Worklist; user: User; saved: () => void }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    try {
      await post("/capacity", { capacity: Number(new FormData(e.currentTarget).get("capacity")) });
      setOpen(false); setError(""); saved();
    } catch (x) { setError((x as Error).message); }
  };
  if (open) return (
    <form onSubmit={send} className="limit">
      <label>Loans the team can review each week<input name="capacity" type="number" min={1} max={10000} step={1} defaultValue={w.capacity} required autoFocus /></label>
      <button className="main">Save limit</button><button type="button" className="plain" onClick={() => { setOpen(false); setError(""); }}>Cancel</button>
      {error && <p className="bad" role="alert">{error}</p>}
    </form>
  );
  return (
    <p className="limit">
      {w.left_off > 0 ? <strong>{w.left_off} more flagged {w.left_off === 1 ? "loan was" : "loans were"} left off.</strong> : "No flagged loan was left off."}{" "}
      {user.role === "officer" ? "This counts your districts. " : ""}The list holds up to {w.capacity} loans across the bank, highest-ranked first.
      {user.role === "risk_lead" && <button className="plain" onClick={() => setOpen(true)}>Change limit</button>}
    </p>
  );
}

const EVERY: Record<number, string> = { 1: "monthly", 3: "quarterly", 6: "half-yearly", 12: "yearly" };

export function Loan({ id, user }: { id: string; user: User }) {
  const { data: d, error, reload } = useLoad<LoanPage>(`/loans/${encodeURIComponent(id)}`);
  const [all, setAll] = useState(false);
  const [wanted, want] = useAmharic();
  if (!d) return <Page title={id}><Waiting error={error} reload={reload} /></Page>;
  const past = d.timeline.filter((t) => t.state !== "upcoming").reverse();
  const l = d.loan;
  const offered = d.reasons.some((r) => r.amharic);
  const am = offered && wanted;
  return (
    <Page
      title={<><Link to="/" className="back">Weekly list</Link>{l.loan_id}</>}
      aside={d.flagged ? <Tag kind="flag">Flagged</Tag> : <Tag kind="calm">{d.status === "scored" ? "Not flagged" : d.status === "insufficient_history" ? "Too little history" : "Not scored"}</Tag>}
    >
      {d.records_set_aside > 0 && <p className="notice warn">Records left out: {d.records_set_aside} defective records for this loan were not used, so what you see here may be wrong. Check the bank's own system before you act.</p>}
      {d.hidden_until && <p className="notice calm">Hidden from the weekly list as not a concern until {date(d.hidden_until)}, unless its score rises by 0.15 or more. Another decision brings it back now.</p>}
      <dl className="facts">
        <div><dt>Outstanding</dt><dd>{money(l.outstanding)} {l.currency}</dd></div>
        <div><dt>Principal</dt><dd>{money(l.principal)} {l.currency}</dd></div>
        <div><dt>Schedule</dt><dd>{l.instalment_count} {EVERY[l.frequency_months] ?? `${l.frequency_months}-month`} instalments</dd></div>
        <div><dt>Disbursed</dt><dd>{date(l.disbursed_at)}</dd></div>
        <div><dt>Sector</dt><dd>{words(l.sector)}, {l.product}</dd></div>
        <div><dt>District</dt><dd>{l.district}</dd></div>
        <div><dt>Borrower</dt><dd>{l.borrower_id}</dd></div>
      </dl>
      <div className="split">
        <section aria-labelledby="why">
          <h2 id="why">{d.flagged ? "Why this loan is flagged" : "This loan is not flagged"}</h2>
          {d.status === "insufficient_history" && <p>Fewer than three instalments have fallen due, so its risk is unknown.</p>}
          {d.status === "not_eligible" && <p>It is outside early warning on {date(d.as_of)}: 30 or more days past due, already restructured or written off, or finished.</p>}
          {offered && <div className="filters"><Language am={am} set={want} /></div>}
          <ol className="reasons">{d.reasons.map((r) => (
            <li key={r.code}>{am && r.amharic ? <p lang="am">{r.amharic}</p> : <p>{r.sentence}</p>}
              {am && r.period_amharic ? <small lang="am">{r.period_amharic}</small> : <small>{words(r.period).replace(/\d{4}-\d\d-\d\d/g, date)}</small>}</li>
          ))}</ol>
          <p className="quiet">Records as of {date(d.as_of)}{d.score !== null && `. Risk score ${d.score.toFixed(2)}, used for ranking only`}.</p>
          <Lateness timeline={d.timeline} />
          <ScoreHistory points={d.score_history} />
        </section>
        <section aria-labelledby="decide">
          {(user.role === "officer" || user.role === "risk_lead") && <DecisionForm id={id} run={d.run_id} past={d.decisions} saved={reload} />}
          <h2 id="decide">Decision history</h2>
          {d.decisions.length ? (
            <ul className="history">{d.decisions.map((x) => (
              <li key={x.id}><strong>{DECISIONS[x.decision]}</strong>{x.corrects_id && <span className="quiet"> corrects entry {x.corrects_id}</span>}
                {x.note && <p>{x.note}</p>}<small>Entry {x.id}, {x.user}, {moment(x.created_at)}</small></li>
            ))}</ul>
          ) : <p className="quiet">No decision recorded yet.</p>}
        </section>
      </div>
      <h2>Schedule and payments</h2>
      <div className="scroll"><table>
        <thead><tr><th className="n">No.</th><th>Due</th><th className="n">Amount due</th><th className="n">Paid so far</th><th>Paid in full</th><th className="n">Days late</th><th>State</th></tr></thead>
        <tbody>{(all ? past : past.slice(0, 12)).map((t) => (
          <tr key={t.instalment_no}><td className="n">{t.instalment_no}</td><td>{date(t.due_date)}</td><td className="n">{money(t.amount_due)}</td><td className="n">{money(t.amount_paid)}</td>
            <td>{t.paid_in_full_at ? date(t.paid_in_full_at) : "Not yet"}</td><td className="n">{t.days_late ?? 0}</td>
            <td>{t.state === "paid" ? "Paid" : <Tag kind="open">{words(t.state)}</Tag>}</td></tr>
        ))}</tbody>
      </table></div>
      {past.length > 12 && <button className="plain" onClick={() => setAll(!all)}>{all ? "Show the last 12" : `Show all ${past.length} instalments`}</button>}
    </Page>
  );
}

function DecisionForm({ id, run, past, saved }: { id: string; run: number; past: DecisionEntry[]; saved: () => void }) {
  const [choice, setChoice] = useState<Decision | "">("");
  const [note, setNote] = useState("");
  const [corrects, setCorrects] = useState("");
  const [state, setState] = useState<{ busy?: boolean; error?: string; done?: boolean }>({});
  const send = async (e: FormEvent) => {
    e.preventDefault();
    if (!choice) return setState({ error: "Choose a decision first." });
    setState({ busy: true });
    try {
      await post(`/loans/${encodeURIComponent(id)}/decisions`, { decision: choice, note, corrects_id: corrects ? Number(corrects) : null, run_id: run });
      setChoice(""); setNote(""); setCorrects(""); setState({ done: true });
      saved();
    } catch (x) { setState({ error: (x as Error).message }); }
  };
  return (
    <form onSubmit={send} className="decide">
      <h2>Record a decision</h2>
      <fieldset><legend className="sr">Decision</legend>
        {Object.entries(DECISIONS).map(([k, v]) => (
          <label key={k} className="choice"><input type="radio" name="decision" checked={choice === k} onChange={() => { setChoice(k as Decision); setState({}); }} />{v}</label>
        ))}
      </fieldset>
      {choice === "not_a_concern" && <p className="quiet">If the loan is flagged, this hides it from everyone's list for 30 days from now, unless its score rises by 0.15 or more.</p>}
      <label>Note<textarea rows={3} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
      {past.length > 0 && (
        <label>Corrects an earlier entry
          <select value={corrects} onChange={(e) => setCorrects(e.target.value)}><option value="">No</option>{past.map((p) => <option key={p.id} value={p.id}>Entry {p.id}: {DECISIONS[p.decision]}</option>)}</select>
        </label>
      )}
      <button className="main" disabled={state.busy}>{state.busy ? "Saving" : "Save decision"}</button>
      {state.error && <p className="bad" role="alert">{state.error}</p>}
      {state.done && <p className="good" role="status">Decision saved.</p>}
    </form>
  );
}
