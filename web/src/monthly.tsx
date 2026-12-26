import { useState, type FormEvent } from "react";
import { date, moment, post, type Goal, type Monthly, type User } from "./api";
import { pct } from "./office";
import { Export, Page, Tag, Waiting, useLoad } from "./ui";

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
  const row = (label: string, g: Goal) => (
    <tr><td>{label}</td><td className="n"><b>{known(g.share)}</b><small>{g.done} of {g.of}</small></td><td className="n">{g.waiting}</td><td className="n">{pct(g.target)}</td>
      <td><Tag kind={g.status === "met" ? "good" : g.status === "below" ? "flag" : ""}>{g.status === "met" ? "Met" : g.status === "below" ? "Below" : "Not known yet"}</Tag></td></tr>
  );
  return (
    <Page title="Monthly report" aside={<div className="pick"><label>Month<select value={r.month} onChange={(e) => setMonth(e.target.value)}>{r.months.map((m) => <option key={m} value={m}>{name(m)}</option>)}</select></label><Export path="/reports/monthly" query={`month=${r.month}`} /></div>}>
      <p><strong>{r.flags} new {r.flags === 1 ? "flag" : "flags"}</strong> in {name(r.month)}. A loan that stays on the list counts once.</p>
      <div className="scroll"><table>
        <thead><tr><th>Measure</th><th className="n">Share</th><th className="n">Waiting</th><th className="n">Target{r.targets.signed_by ? "" : " (not signed)"}</th><th>Status</th></tr></thead>
        <tbody>{row(`Flags reviewed within ${r.reviewed.days} days`, r.reviewed)}{row(`Flags acted on within ${r.acted.days} days`, r.acted)}</tbody>
      </table></div>
      <p className="quiet">Acted on: someone decided to contact the borrower or prepare a restructuring. Waiting: flags still within their time. They are not in the share.</p>
      <ul className="notes">{r.notes.map((n) => <li key={n}>{n}</li>)}</ul>
      <Targets r={r} user={user} saved={reload} />
      <h2>By district</h2>
      {r.districts.length ? <div className="scroll"><table>
        <thead><tr><th>District</th><th className="n">Flags</th><th className="n">Reviewed</th><th className="n">Acted on</th></tr></thead>
        <tbody>{r.districts.map((d) => <tr key={d.district}><td>{d.district}</td><td className="n">{d.flags}</td>
          {[d.reviewed, d.acted].map((s, i) => <td key={i} className="n">{known(s.share)}<small>{s.done} of {s.of}</small></td>)}</tr>)}</tbody>
      </table></div> : <p>No new flags this month.</p>}
      <h2>Lists</h2>
      {r.lists.length ? <div className="scroll"><table>
        <thead><tr><th>Records as of</th><th>Made at</th><th className="n">Loans</th></tr></thead>
        <tbody>{r.lists.map((l) => <tr key={l.made_at}><td>{date(l.as_of)}</td><td>{moment(l.made_at)}</td><td className="n">{l.listed}</td></tr>)}</tbody>
      </table></div> : <p>No list was made this month.</p>}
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
    <p>{t.signed_by ? `Targets signed by ${t.signed_by} on ${date(t.signed_on!)}.` : "No signed targets."}
      {user.role === "risk_lead" && <button className="plain" onClick={() => setOpen(true)}>Enter signed targets</button>}</p>
  );
  const whole = (v: number) => Math.round(v * 100);
  return (
    <form onSubmit={send} className="panel narrow"><h2>Signed targets</h2>
      <p>Enter what the bank has signed. The new targets apply to every month, and your name goes in the audit log.</p>
      <label>Flags reviewed in time, %<input name="reviewed" type="number" min={1} max={100} step={1} defaultValue={whole(t.reviewed)} required /></label>
      <label>Flags acted on in time, %<input name="acted" type="number" min={1} max={100} step={1} defaultValue={whole(t.acted)} required /></label>
      <label>Signed by<input name="signed_by" maxLength={200} defaultValue={t.signed_by ?? ""} required /></label>
      <label>Signed on<input name="signed_on" type="date" defaultValue={t.signed_on ?? ""} required /></label>
      <div><button className="main">Save targets</button> <button type="button" className="plain" onClick={() => { setOpen(false); setError(""); }}>Cancel</button></div>
      {error && <p className="bad" role="alert">{error}</p>}
    </form>
  );
}
