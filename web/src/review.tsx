import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  DECISIONS, date, moment, money, post, words,
  type Decision, type DecisionEntry, type LoanPage, type LoanRow, type User, type Worklist,
} from "./api";
import { Lateness, ScoreHistory, Spark } from "./charts";
import { AlertLine } from "./models";
import { Export, Fold, Language, Link, Page, Said, Tag, Titled, Waiting, go, numberKeys, useAmharic, useLoad } from "./ui";

// Filters outlive a visit to a loan page, so an officer returns to the same list. So does its order, to go on to the next loan.
let remembered: Record<string, string> = {};
let queue: { id: string; done: boolean }[] = [];
export const startAfresh = () => { remembered = {}; queue = []; };
const at = (id: string) => `/loans/${encodeURIComponent(id)}`;

export function List({ user }: { user: User }) {
  const [f, setF] = useState(remembered);
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const [wanted, want] = useAmharic();
  const everything = useLoad<Worklist>("/worklist");
  const some = useLoad<Worklist>(q ? `/worklist?${q}` : null);
  const { data, error, reload } = q ? some : everything;
  const change = (k: string, v: string) => { remembered = { ...f, [k]: v }; setF(remembered); };
  const source = [...(everything.data?.items ?? []), ...(everything.data?.hidden.items ?? []), ...(everything.data?.insufficient_history.items ?? [])];
  const pick = (k: "district" | "sector" | "product", all: string) => (
    <select key={k} aria-label={all.replace("All ", "").replace(/^./, (c) => c.toUpperCase())} value={f[k] ?? ""} className={f[k] ? "on" : ""} onChange={(e) => change(k, e.target.value)}>
      <option value="">{all}</option>
      {[...new Set(source.map((x) => x[k]))].sort().map((v) => <option key={v} value={v}>{k === "district" ? v : words(v)}</option>)}
    </select>
  );
  const w = data ?? everything.data;
  useEffect(() => { if (data) queue = data.items.map((x) => ({ id: x.loan_id, done: x.reviewed })); }, [data]);
  if (!w) return <Page title="Weekly list"><Waiting error={error ?? everything.error} reload={reload} /></Page>;
  if (!w.as_of) return (
    <Page title="Weekly list"><div className="empty"><h2>No list yet</h2><p>It appears once data is imported and a model is approved.</p></div></Page>
  );
  const offered = [...w.items, ...(everything.data?.items ?? [])].some((x) => x.main_reason_amharic);
  const am = offered && wanted;
  const filtered = Object.values(f).some(Boolean);
  const all = everything.data ?? (filtered ? undefined : w);
  const decides = user.role !== "auditor";
  const listed = all && all.items.length;
  const { reviewed: done, of } = w.progress;
  const left = of - done;
  const loans = (n: number) => `${n} ${n === 1 ? "loan" : "loans"}`;
  const next = w.items.find((x) => !x.reviewed);
  return (
    <Page name="Weekly list"
      title={!of ? "Nothing to review this week" : !decides ? `${loans(w.total_flagged)} flagged` : left ? `${loans(left)} to review` : "All loans reviewed"}
      sub={<><p>Records as of {date(w.as_of)}</p>{done > 0 && <p>{done} of {of} reviewed</p>}<Capacity w={w} user={user} saved={() => { everything.reload(); if (q) reload(); }} /></>}
      aside={decides && next && <button className="main" onClick={() => go(at(next.loan_id))}>{done ? "Continue" : "Start review"}</button>}>
      {user.role !== "officer" && <AlertLine />}
      <div className="filters">
        {pick("district", "All districts")}{pick("sector", "All sectors")}{pick("product", "All products")}
        <select aria-label="Decision" value={f.decision_status ?? ""} className={f.decision_status ? "on" : ""} onChange={(e) => change("decision_status", e.target.value)}>
          <option value="">Any decision</option><option value="none">No decision</option>
          {Object.entries(DECISIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {filtered && <button className="plain" onClick={() => { remembered = {}; setF({}); document.querySelector<HTMLElement>(".filters select")?.focus(); }}>Clear</button>}
        {offered && <Language am={am} set={want} />}
        <p className="count" role="status">{filtered && listed !== undefined ? `${w.items.length} of ${loans(listed)}` : ""}</p>
        <Export path="/worklist" query={[q, am && "reasons=am"].filter(Boolean).join("&")} loans={w.items.length + w.hidden.items.length + w.insufficient_history.items.length} />
      </div>
      {error && <Waiting error={error} reload={reload} />}
      {w.items.length ? (
        <table className="list">
          <thead className="sr"><tr><th>Rank</th><th>Main reason and loan</th><th>Days late</th></tr></thead>
          <tbody>{w.items.map((x) => (
            <tr key={x.loan_id} className={x.reviewed ? "done" : ""} onClick={(e) => { if (!(e.target as Element).closest("a") && !String(getSelection())) go(at(x.loan_id)); }}>
              <td className="rank">{x.rank}</td>
              <td className="what">
                <div className="why">{am && x.main_reason_amharic ? <span lang="am">{x.main_reason_amharic}</span> : x.main_reason}</div>
                <div className="meta"><Link to={at(x.loan_id)}>{x.loan_id}</Link><span>{words(x.sector)}, {x.district}</span><span>{money(x.outstanding)} {x.currency}</span><span>Flagged {x.weeks_flagged} {x.weeks_flagged === 1 ? "week" : "weeks"}</span>
                  {x.decision_status !== "none" && <strong>{x.reviewed ? DECISIONS[x.decision_status as Decision] : `Earlier: ${DECISIONS[x.decision_status as Decision].toLowerCase()}`}</strong>}</div>
                {x.records_set_aside > 0 && <p className="bad">Check first: {x.records_set_aside} defective records left out</p>}</td>
              <td className="shape"><Spark recent={x.recent} /></td>
            </tr>
          ))}</tbody>
        </table>
      ) : <div className="empty"><h2>{filtered ? "No loans match" : "The list is empty"}</h2>{f.decision_status === "not_a_concern" && w.hidden.count > 0 && <p>Loans marked not a concern are hidden. They are listed below.</p>}</div>}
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
  const [open, setOpen] = useState<boolean | null>(null); // null until it is first opened, so the button takes the focus only on the way back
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
    <p>{w.left_off > 0 ? <strong>{w.left_off} more flagged{where}, left off (bank-wide limit {w.capacity})</strong> : `None left off (bank-wide limit ${w.capacity})`}
      {user.role === "risk_lead" && <> <button className="plain" autoFocus={open === false} onClick={() => setOpen(true)}>Change limit</button></>}</p>
  );
}

const EVERY: Record<number, string> = { 1: "monthly", 3: "quarterly", 6: "half-yearly", 12: "yearly" };

export function Loan({ id, user }: { id: string; user: User }) {
  const { data: d, error, reload } = useLoad<LoanPage>(`/loans/${encodeURIComponent(id)}`, true);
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
  const here = queue.findIndex((x) => x.id === id);
  const step = (n: number, label: string) => queue[here + n] ? <Link to={at(queue[here + n].id)}>{label}<span className="sr"> loan</span></Link> : <span>{label}</span>;
  const after = [...queue.slice(here + 1), ...queue.slice(0, Math.max(here, 0))].find((x) => !x.done);
  return (
    <>
      <main className="page loan-page">
        <Titled name={l.loan_id} />
        <header className="rail">
          <Link to="/" className="back">Weekly list</Link>
          {here >= 0 && queue.length > 1 && <nav className="steps" aria-label="Loans on the list"><span>{here + 1} of {queue.length}</span>{step(-1, "Previous")}{step(1, "Next")}</nav>}
          <h1>{l.loan_id}</h1>
          <div className="sub">
            <p>{words(l.sector)}, {l.district}</p>
            <p>{d.flagged ? "Flagged" : d.status === "scored" ? "Not flagged" : d.status === "insufficient_history" ? "Too little history" : "Not scored"}</p>
            <p>Records as of {date(d.as_of)}</p>
          </div>
          <dl className="facts">
            <div><dt>Outstanding</dt><dd>{money(l.outstanding)} {l.currency}</dd></div>
            <div><dt>Principal</dt><dd>{money(l.principal)} {l.currency}</dd></div>
            <div><dt>Instalments</dt><dd>{l.instalment_count} {EVERY[l.frequency_months] ?? `every ${l.frequency_months} months`}</dd></div>
            <div><dt>Disbursed</dt><dd>{date(l.disbursed_at)}</dd></div>
            <div><dt>Product</dt><dd>{words(l.product)}</dd></div>
            <div><dt>Borrower</dt><dd>{l.borrower_id}</dd></div>
          </dl>
          {offered && <Language am={am} set={want} />}
        </header>
        <div className="body">
          {error && <Waiting error={error} reload={reload} />}
          {d.records_set_aside > 0 && <p className="notice">{d.records_set_aside} defective records for this loan were left out, so this page may be wrong. Check the bank's own system before you act.</p>}
          {d.hidden_until && <p className="notice">Hidden from the weekly list until {date(d.hidden_until)}, unless its score rises by 0.15 or more. Another decision brings it back now.</p>}
          {d.status === "insufficient_history" && <p className="headline">Fewer than three instalments have fallen due, so its risk is unknown.</p>}
          {d.status === "not_eligible" && <p className="headline">Outside early warning on {date(d.as_of)}: 30 or more days past due, already restructured or written off, or finished.</p>}
          {d.status === "scored" && !d.reasons.length && <p className="headline">Nothing in its repayments stands out this week.</p>}
          <ol className="reasons">{d.reasons.map((r) => <li key={r.code}>{am && r.amharic ? <p lang="am">{r.amharic}</p> : <p>{r.sentence}</p>}{!same && period(r)}</li>)}</ol>
          {same && period(d.reasons[0])}
          <Lateness page={d} />
          {d.decisions.length > 0 ? (
            <section className="history"><h2>Decisions</h2><ul>{d.decisions.map((x) => (
              <li key={x.id}><strong>{DECISIONS[x.decision]}</strong>{x.corrects_id && <span className="quiet"> corrects entry {x.corrects_id}</span>}
                {x.note && <p>{x.note}</p>}<small>Entry {x.id}, {x.user}, {moment(x.created_at)}</small></li>
            ))}</ul></section>
          ) : !decides && <p className="quiet">No decision yet.</p>}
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
        </div>
      </main>
      {decides && <DecisionForm id={id} run={d.run_id} past={d.decisions} next={after?.id} saved={reload} />}
    </>
  );
}

function DecisionForm({ id, run, past, next, saved }: { id: string; run: number; past: DecisionEntry[]; next?: string; saved: () => void }) {
  const [choice, setChoice] = useState<Decision | "">("");
  const [note, setNote] = useState("");
  const [corrects, setCorrects] = useState("");
  const [state, setState] = useState<{ busy?: boolean; error?: string; done?: boolean }>({});
  const busy = useRef(false);
  const pick = (k: Decision) => { if (!busy.current) { setChoice(k); setState({}); } };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const k = Object.keys(DECISIONS)[Number(e.key) - 1] as Decision | undefined;
      if (k && numberKeys.on() && !e.ctrlKey && !e.metaKey && !e.altKey && !(e.target as Element).closest("input:not([type=radio]), textarea, select")) pick(k);
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, []);
  // Keeps what has the keyboard's focus clear of the bar.
  const bar = useRef<HTMLFormElement>(null);
  useEffect(() => {
    const root = document.documentElement, fit = new ResizeObserver(() => { root.style.scrollPaddingBottom = `${bar.current!.offsetHeight + 24}px`; });
    fit.observe(bar.current!);
    return () => { fit.disconnect(); root.style.scrollPaddingBottom = ""; };
  }, []);
  useEffect(() => { if (choice) bar.current!.scrollIntoView({ block: "nearest" }); }, [choice]); // on small screens the open form is not held at the foot
  const send = async (e: FormEvent) => {
    e.preventDefault();
    if (busy.current) return;
    busy.current = true; setState({ busy: true });
    try {
      await post(`/loans/${encodeURIComponent(id)}/decisions`, { decision: choice, note, corrects_id: corrects ? Number(corrects) : null, run_id: run });
      queue = queue.map((x) => (x.id === id ? { ...x, done: true } : x));
      setChoice(""); setNote(""); setCorrects(""); setState({ done: true });
      saved();
    } catch (x) { setState({ error: (x as Error).message }); } finally { busy.current = false; }
  };
  return (
    <form onSubmit={send} className="decide" aria-label="Decision" ref={bar}><div>
      <fieldset disabled={state.busy}><legend>Your decision</legend>
        {Object.entries(DECISIONS).map(([k, v], i) => (
          <label key={k} className="choice"><input type="radio" name="decision" aria-keyshortcuts={numberKeys.on() ? String(i + 1) : undefined} checked={choice === k} onChange={() => pick(k as Decision)} />{v}</label>
        ))}
      </fieldset>
      {choice && <div className="more">
        <label className="note">Note<textarea rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {past.length > 0 && (
          <label>Corrects an earlier entry
            <select value={corrects} onChange={(e) => setCorrects(e.target.value)}><option value="">No</option>{past.map((p) => <option key={p.id} value={p.id}>Entry {p.id}: {DECISIONS[p.decision]}</option>)}</select>
          </label>
        )}
        <button className="main" disabled={state.busy}>{state.busy ? "Saving" : "Save decision"}</button>
        {choice === "not_a_concern" && <p>Hides a flagged loan from everyone's list for 30 days, unless its score rises by 0.15 or more.</p>}
      </div>}
      {state.error && <p className="bad" role="alert">{state.error}</p>}
      {state.done && <div className="saved"><Said good="Decision saved." />{next ? <Link to={at(next)} className="button main">Next loan</Link> : <Link to="/" className="button main">Back to the list</Link>}</div>}
    </div></form>
  );
}
