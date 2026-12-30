import { useState, type FormEvent } from "react";
import {
  DECISIONS, date, moment, money, post, words,
  type Decision, type DecisionEntry, type LoanPage, type LoanRow, type User, type Worklist,
} from "./api";
import { Lateness, ScoreHistory } from "./charts";
import { AlertLine } from "./models";
import { Export, Fold, Language, Link, Page, Said, Tag, Waiting, go, useAmharic, useLoad } from "./ui";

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
    <label><span className="sr">{label}</span>
      <select value={f[k] ?? ""} onChange={(e) => change(k, e.target.value)}>
        <option value="">All {label.toLowerCase()}s</option>
        {[...new Set(source.map((x) => x[k]))].sort().map((v) => <option key={v} value={v}>{k === "district" ? v : words(v)}</option>)}
      </select>
    </label>
  );
  const w = data ?? everything.data;
  if (!w) return <Page title="Weekly list"><Waiting error={error ?? everything.error} reload={reload} /></Page>;
  if (!w.as_of) return (
    <Page title="Weekly list"><div className="empty"><h2>No list yet</h2><p>It appears once data is imported and a model is approved.</p></div></Page>
  );
  const offered = [...w.items, ...(everything.data?.items ?? [])].some((x) => x.main_reason_amharic);
  const am = offered && wanted;
  const filtered = Object.values(f).some(Boolean);
  const all = everything.data ?? (filtered ? undefined : w);
  const listed = all && all.total_flagged - all.left_off - all.hidden.count;
  const shown = filtered ? w.items.length : listed;
  const of = filtered && listed !== undefined ? ` of ${listed}` : "";
  const monies = new Set(w.items.map((x) => x.currency));
  return (
    <Page title="Weekly list"
      sub={<><span>Records as of {date(w.as_of)}</span><span>{shown}{of} {(listed ?? shown) === 1 ? "loan" : "loans"}</span><Capacity w={w} user={user} saved={() => { everything.reload(); if (q) reload(); }} /></>}
      aside={<Export path="/worklist" query={[q, am && "reasons=am"].filter(Boolean).join("&")} loans={w.items.length + w.hidden.items.length + w.insufficient_history.items.length} />}>
      {user.role !== "officer" && <AlertLine />}
      <div className="filters">
        {pick("district", "District")}{pick("sector", "Sector")}{pick("product", "Product")}
        <label><span className="sr">Decision</span>
          <select value={f.decision_status ?? ""} onChange={(e) => change("decision_status", e.target.value)}>
            <option value="">All decisions</option><option value="none">Not reviewed</option>
            {Object.entries(DECISIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {offered && <Language am={am} set={want} />}
        {filtered && <button className="plain" onClick={() => { remembered = {}; setF({}); }}>Clear filters</button>}
      </div>
      {error && <Waiting error={error} reload={reload} />}
      {w.items.length ? (
        <table className="list">
          <thead><tr><th><span className="sr">Rank</span></th><th>Loan</th><th>Main reason</th><th className="n">Outstanding{monies.size === 1 && `, ${[...monies][0]}`}</th><th className="n">Weeks flagged</th><th>Decision</th></tr></thead>
          <tbody>{w.items.map((x) => (
            <tr key={x.loan_id} onClick={(e) => { if (!(e.target as Element).closest("a") && !String(getSelection())) go(`/loans/${encodeURIComponent(x.loan_id)}`); }}>
              <td className="rank">{x.rank}</td>
              <td className="who-what"><Link to={`/loans/${encodeURIComponent(x.loan_id)}`} className="loan">{x.loan_id}</Link><small>{words(x.sector)}, {x.district}</small></td>
              <td className="why">{am && x.main_reason_amharic ? <span lang="am">{x.main_reason_amharic}</span> : x.main_reason}{x.records_set_aside > 0 && <small className="warn">Check first: {x.records_set_aside} defective records left out</small>}</td>
              <td className="n money">{money(x.outstanding)}<span className={monies.size > 1 ? undefined : "unit"}> {x.currency}</span></td>
              <td className="n weeks">{x.weeks_flagged}<span className="unit"> {x.weeks_flagged === 1 ? "week" : "weeks"} flagged</span></td>
              <td className="decision">{x.decision_status === "none" ? <span className="sr">Not reviewed</span> : DECISIONS[x.decision_status]}</td>
            </tr>
          ))}</tbody>
        </table>
      ) : <div className="empty"><h2>{filtered ? "No loans match" : "Nothing to review this week"}</h2>{f.decision_status === "not_a_concern" && w.hidden.count > 0 && <p>Loans marked not a concern are hidden. They are listed below.</p>}</div>}
      <div className="folds">
        {w.hidden.count > 0 && (
          <Fold title="Hidden as not a concern" note={w.hidden.count}>
            <p className="quiet">Each comes back on its date, or sooner if its score rises by 0.15 or someone records another decision.</p>
            <Rows items={w.hidden.items} until={(x) => date(x.hidden_until)} />
          </Fold>
        )}
        {w.insufficient_history.count > 0 && (
          <Fold title="Too little history to score" note={w.insufficient_history.count}>
            <p className="quiet">Fewer than three instalments have fallen due. Their risk is unknown, not low.</p>
            <Rows items={w.insufficient_history.items} />
          </Fold>
        )}
      </div>
      <p className="foot">Rank is an order, not a probability of default.</p>
    </Page>
  );
}

function Rows<T extends LoanRow>({ items, until }: { items: T[]; until?: (x: T) => string }) {
  return (
    <div className="scroll"><table><thead><tr><th>Loan</th><th>Sector</th><th>District</th><th className="n">Outstanding</th>{until && <th>Hidden until</th>}</tr></thead>
      <tbody>{items.map((x) => (
        <tr key={x.loan_id}><td><Link to={`/loans/${encodeURIComponent(x.loan_id)}`}>{x.loan_id}</Link></td><td>{words(x.sector)}</td><td>{x.district}</td><td className="n">{money(x.outstanding)} {x.currency}</td>{until && <td>{until(x)}</td>}</tr>
      ))}</tbody></table></div>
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
      <button className="main">Save</button><button type="button" className="plain" onClick={() => { setOpen(false); setError(""); }}>Cancel</button>
      {error && <p className="bad" role="alert">{error}</p>}
    </form>
  );
  const where = user.role === "officer" ? " in your districts" : "";
  return (
    <span>{w.left_off > 0 ? <strong>{w.left_off} more flagged{where}, left off (bank-wide limit {w.capacity})</strong> : `0 left off (bank-wide limit ${w.capacity})`}
      {user.role === "risk_lead" && <button className="plain" onClick={() => setOpen(true)}>Change limit</button>}</span>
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
  const decides = user.role === "officer" || user.role === "risk_lead";
  const period = (r: LoanPage["reasons"][number]) => am && r.period_amharic ? <small lang="am">{r.period_amharic}</small> : <small>{words(r.period).replace(/\d{4}-\d\d-\d\d/g, date)}</small>;
  const same = new Set(d.reasons.map((r) => r.period)).size === 1;
  return (
    <Page
      title={<><Link to="/" className="back">Weekly list</Link>{l.loan_id} {d.flagged ? <Tag kind="flag">Flagged</Tag> : <Tag kind="calm">{d.status === "scored" ? "Not flagged" : d.status === "insufficient_history" ? "Too little history" : "Not scored"}</Tag>}</>}
      sub={<><span>{words(l.sector)}</span><span>{words(l.product)}</span><span>{l.district}</span><span>Borrower {l.borrower_id}</span></>}
      aside={offered && <Language am={am} set={want} />}
    >
      {d.records_set_aside > 0 && <p className="notice warn">{d.records_set_aside} defective records for this loan were left out, so this page may be wrong. Check the bank's own system before you act.</p>}
      {d.hidden_until && <p className="notice calm">Hidden from the weekly list until {date(d.hidden_until)}, unless its score rises by 0.15 or more. Another decision brings it back now.</p>}
      <div className="split">
        <section aria-labelledby="why">
          <h2 id="why" className="sr">{d.flagged ? "Why this loan is flagged" : "This loan is not flagged"}</h2>
          {d.status === "insufficient_history" && <p>Fewer than three instalments have fallen due, so its risk is unknown.</p>}
          {d.status === "not_eligible" && <p>It is outside early warning on {date(d.as_of)}: 30 or more days past due, already restructured or written off, or finished.</p>}
          <ol className="reasons">{d.reasons.map((r) => <li key={r.code}>{am && r.amharic ? <p lang="am">{r.amharic}</p> : <p>{r.sentence}</p>}{!same && period(r)}</li>)}</ol>
          {same && period(d.reasons[0])}
          <Lateness timeline={d.timeline} />
        </section>
        <section aria-label="Decision">
          {decides && <DecisionForm id={id} run={d.run_id} past={d.decisions} saved={reload} />}
          {d.decisions.length ? (
            <><h2>Decision history</h2><ul className="history">{d.decisions.map((x) => (
              <li key={x.id}><strong>{DECISIONS[x.decision]}</strong>{x.corrects_id && <span className="quiet"> corrects entry {x.corrects_id}</span>}
                {x.note && <p>{x.note}</p>}<small>Entry {x.id}, {x.user}, {moment(x.created_at)}</small></li>
            ))}</ul></>
          ) : !decides && <p className="quiet">No decision yet.</p>}
          <dl className="facts">
            <div><dt>Outstanding</dt><dd>{money(l.outstanding)} {l.currency}</dd></div>
            <div><dt>Principal</dt><dd>{money(l.principal)} {l.currency}</dd></div>
            <div><dt>Instalments</dt><dd>{l.instalment_count} {EVERY[l.frequency_months] ?? `every ${l.frequency_months} months`}</dd></div>
            <div><dt>Disbursed</dt><dd>{date(l.disbursed_at)}</dd></div>
            <div><dt>Records as of</dt><dd>{date(d.as_of)}</dd></div>
          </dl>
        </section>
      </div>
      <div className="folds">
        <Fold title="Payments" note={past.length}>
          <div className="scroll"><table>
            <thead><tr><th className="n">No.</th><th>Due</th><th className="n">Amount due</th><th className="n">Paid so far</th><th>Paid in full</th><th className="n">Days late</th></tr></thead>
            <tbody>{(all ? past : past.slice(0, 12)).map((t) => (
              <tr key={t.instalment_no}><td className="n">{t.instalment_no}</td><td>{date(t.due_date)}</td><td className="n">{money(t.amount_due)}</td><td className="n">{money(t.amount_paid)}</td>
                <td>{t.paid_in_full_at ? date(t.paid_in_full_at) : <Tag kind="open">{words(t.state)}</Tag>}</td><td className="n">{t.days_late ?? 0}</td></tr>
            ))}</tbody>
          </table></div>
          {past.length > 12 && <button className="plain" onClick={() => setAll(!all)}>{all ? "Show the last 12" : `Show all ${past.length}`}</button>}
        </Fold>
        <Fold title="Risk score" note={d.score === null ? "none" : d.score.toFixed(2)}>
          <p className="quiet">The score only ranks loans. It is not a probability of default.</p>
          <ScoreHistory points={d.score_history} />
        </Fold>
      </div>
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
    setState({ busy: true });
    try {
      await post(`/loans/${encodeURIComponent(id)}/decisions`, { decision: choice, note, corrects_id: corrects ? Number(corrects) : null, run_id: run });
      setChoice(""); setNote(""); setCorrects(""); setState({ done: true });
      saved();
    } catch (x) { setState({ error: (x as Error).message }); }
  };
  return (
    <form onSubmit={send} className="decide">
      <h2>Decision</h2>
      <fieldset><legend className="sr">Decision</legend>
        {Object.entries(DECISIONS).map(([k, v]) => (
          <label key={k} className="choice"><input type="radio" name="decision" checked={choice === k} onChange={() => { setChoice(k as Decision); setState({}); }} />{v}</label>
        ))}
      </fieldset>
      {choice && <>
        {choice === "not_a_concern" && <p className="quiet">Hides a flagged loan from everyone's list for 30 days, unless its score rises by 0.15 or more.</p>}
        <label>Note<textarea rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {past.length > 0 && (
          <label>Corrects an earlier entry
            <select value={corrects} onChange={(e) => setCorrects(e.target.value)}><option value="">No</option>{past.map((p) => <option key={p.id} value={p.id}>Entry {p.id}: {DECISIONS[p.decision]}</option>)}</select>
          </label>
        )}
        <button className="main" disabled={state.busy}>{state.busy ? "Saving" : "Save decision"}</button>
      </>}
      {state.error && <p className="bad" role="alert">{state.error}</p>}
      {state.done && <Said good="Decision saved." />}
    </form>
  );
}
