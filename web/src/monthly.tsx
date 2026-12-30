import { useState, type FormEvent } from "react";
import { date, moment, post, type Goal, type Monthly, type User } from "./api";
import { pct } from "./office";
import { Export, Fold, Page, Waiting, useLoad } from "./ui";

const name = (month: string) => new Date(`${month}-01T00:00:00`).toLocaleDateString("en-GB", { month: "long", year: "numeric" });
const known = (v: number | null) => (v === null ? "Not known yet" : pct(v));

/** How the weekly list was used (RPT-04). */
export function MonthlyReport({ user }: { user: User }) {
  const [month, setMonth] = useState("");
  const q = month && `month=${month}`;
  const { data: r, error, reload } = useLoad<Monthly>(`/reports/monthly${q && `?${q}`}`);
  if (!r) return <Page title="Monthly report"><Waiting error={error} reload={reload} /></Page>;
  if (!r.counted_since) return (
    <Page title="Monthly report"><div className="empty"><h2>Nothing to report yet</h2><p>Counting starts with the next weekly list.</p></div><Targets r={r} user={user} saved={reload} /></Page>
  );
  const goal = (label: string, g: Goal) => (
    <div><h2>{label}</h2>
      <p className={g.share === null ? "result none" : g.status === "below" ? "result below" : "result"}>{known(g.share)}</p>
      <div className="meter" role="img" aria-label={`Target ${pct(g.target)}`}><i style={{ width: `${(g.share ?? 0) * 100}%` }} /><b style={{ left: `${g.target * 100}%` }} /></div>
      <small>{g.status === "met" ? "Met the target of" : g.status === "below" ? "Below the target of" : "Target"} {pct(g.target)}{r.targets.signed_by ? "" : ", not signed"}</small><small>{g.done} of {g.of}, {g.waiting} still waiting</small></div>
  );
  return (
    <Page title="Monthly report" sub={<p>{r.flags} new {r.flags === 1 ? "flag" : "flags"}</p>}
      aside={<div className="pick"><label><span className="sr">Month</span><select value={r.month} onChange={(e) => setMonth(e.target.value)}>{r.months.map((m) => <option key={m} value={m}>{name(m)}</option>)}</select></label><Export path="/reports/monthly" query={`month=${r.month}`} /></div>}>
      <div className="stats">{goal(`Reviewed within ${r.reviewed.days} days`, r.reviewed)}{goal(`Acted on within ${r.acted.days} days`, r.acted)}</div>
      <Targets r={r} user={user} saved={reload} />
      <div className="folds">
        <Fold title="About these figures"><ul className="notes">
          <li>A loan that stays on the list counts once.</li>
          <li>Acted on: someone decided to contact the borrower or prepare a restructuring.</li>
          <li>Waiting: flags still within their time. They are not in the share.</li>
          {r.notes.map((n) => <li key={n}>{n}</li>)}</ul></Fold>
        <Fold title="Districts" note={r.districts.length}>
          {r.districts.length ? <div className="scroll"><table>
            <thead><tr><th>District</th><th className="n">Flags</th><th className="n">Reviewed</th><th className="n">Acted on</th></tr></thead>
            <tbody>{r.districts.map((d) => <tr key={d.district}><td>{d.district}</td><td className="n">{d.flags}</td>
              {[d.reviewed, d.acted].map((s, i) => <td key={i} className="n">{known(s.share)}<small>{s.done} of {s.of}</small></td>)}</tr>)}</tbody>
          </table></div> : <p>No new flags this month.</p>}
        </Fold>
        <Fold title="Lists" note={r.lists.length}>
          {r.lists.length ? <div className="scroll"><table>
            <thead><tr><th>Records as of</th><th>Made at</th><th className="n">Loans</th></tr></thead>
            <tbody>{r.lists.map((l) => <tr key={l.made_at}><td>{date(l.as_of)}</td><td>{moment(l.made_at)}</td><td className="n">{l.listed}</td></tr>)}</tbody>
          </table></div> : <p>No list was made this month.</p>}
        </Fold>
      </div>
    </Page>
  );
}

function Targets({ r, user, saved }: { r: Monthly; user: User; saved: () => void }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const t = r.targets;
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    try {
      await post("/targets", { reviewed: Number(v.reviewed) / 100, acted: Number(v.acted) / 100, signed_by: v.signed_by, signed_on: v.signed_on });
      setOpen(false); setError(""); saved();
    } catch (x) { setError((x as Error).message); }
  };
  if (!open) return (
    <p className="quiet">{t.signed_by && `Targets signed by ${t.signed_by} on ${date(t.signed_on!)}. `}
      {user.role === "risk_lead" && <button className="plain" onClick={() => setOpen(true)}>Enter signed targets</button>}</p>
  );
  const whole = (v: number) => Math.round(v * 100);
  return (
    <form onSubmit={send} className="panel narrow"><h2>Signed targets</h2>
      <p className="quiet">They apply to every month. Your name goes in the audit log.</p>
      <label>Flags reviewed in time, %<input name="reviewed" type="number" min={1} max={100} step={1} defaultValue={whole(t.reviewed)} required /></label>
      <label>Flags acted on in time, %<input name="acted" type="number" min={1} max={100} step={1} defaultValue={whole(t.acted)} required /></label>
      <label>Signed by<input name="signed_by" maxLength={200} defaultValue={t.signed_by ?? ""} required /></label>
      <label>Signed on<input name="signed_on" type="date" defaultValue={t.signed_on ?? ""} required /></label>
      <div><button className="main">Save targets</button> <button type="button" className="plain" onClick={() => { setOpen(false); setError(""); }}>Cancel</button></div>
      {error && <p className="bad" role="alert">{error}</p>}
    </form>
  );
}
