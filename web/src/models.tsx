import { useState } from "react";
import { date, post, words, type Model, type Monitoring, type Report, type User } from "./api";
import { NoReport, ReportPage, pct } from "./office";
import { Link, Page, Tag, Waiting, useLoad } from "./ui";

export function Models({ user }: { user: User }) {
  const { data, error, reload } = useLoad<Model[]>("/models");
  const [ask, setAsk] = useState(false);
  const [said, setSaid] = useState<{ bad?: string; good?: string }>({});
  const back = async (id: number) => {
    try {
      const r = await post<{ rescoring: string | null }>(`/models/${id}/rollback`);
      setSaid({ good: r.rescoring ? `The earlier model is live again. The list of ${date(r.rescoring)} is being scored with it; reload it in a minute.` : "The earlier model is live again." });
      reload();
    } catch (e) { setSaid({ bad: (e as Error).message }); }
    setAsk(false);
  };
  return (
    <Page title="Models">
      {said.bad && <p className="bad" role="alert">{said.bad}</p>}{said.good && <p className="good" role="status">{said.good}</p>}
      {!data ? <Waiting error={error} reload={reload} /> : !data.length ? <div className="empty"><h2>No models yet</h2><p>Register a trained model on the server with <code>mizan model register</code>.</p></div> : (
        <div className="scroll"><table>
          <thead><tr><th>Model</th><th>Type</th><th>Status</th><th className="n">Correct flags</th><th className="n">Caught before the miss</th><th>Approved by</th><th><span className="sr">Report and action</span></th></tr></thead>
          <tbody>{data.map((m) => (
            <tr key={m.id}><td>{m.id}<small>Data to {m.metrics.cutoff ? date(m.metrics.cutoff) : "unknown"}</small></td><td>{m.kind === "rules" ? "Rules" : "Trained"}</td>
              <td><Tag kind={m.status === "active" ? "good" : m.status === "candidate" ? "open" : "calm"}>{words(m.status)}</Tag></td>
              <td className="n">{m.backtest ? pct(m.backtest.precision) : "No report"}</td><td className="n">{m.backtest ? pct(m.backtest.recall_before_miss) : "No report"}</td><td>{m.approved_by}</td>
              <td>{user.role === "risk_lead" && m.status === "active" && ask ? (
                <span className="confirm">Return to the earlier model?<button className="main" onClick={() => back(m.id)}>Roll back</button><button className="plain" onClick={() => setAsk(false)}>Cancel</button></span>
              ) : <span className="confirm">
                {m.backtest ? <Link to={`/models/${m.id}`}>{user.role === "risk_lead" && m.status === "candidate" ? "Read report and approve" : "Read report"}</Link> : m.status === "candidate" && "Needs a report before approval"}
                {user.role === "risk_lead" && m.status === "active" && <button onClick={() => setAsk(true)}>Roll back</button>}</span>}</td>
            </tr>
          ))}</tbody></table></div>
      )}
    </Page>
  );
}

export function ModelReport({ id, user }: { id: number; user: User }) {
  const { data: report, error, reload } = useLoad<Report>(`/models/${id}/report`);
  const models = useLoad<Model[]>("/models");
  const [said, setSaid] = useState<{ bad?: string; good?: string }>({});
  const model = models.data?.find((m) => m.id === id);
  const approve = async () => {
    try { await post(`/models/${id}/approve`); setSaid({ good: `Model ${id} is live. The next scoring run uses it.` }); models.reload(); } catch (e) { setSaid({ bad: (e as Error).message }); }
  };
  if (!report) return <NoReport error={error} reload={reload} />;
  return (
    <ReportPage title={`Back-test of model ${id}`} report={report}>
      {said.good && <p className="good" role="status">{said.good}</p>}{said.bad && <p className="bad" role="alert">{said.bad}</p>}
      {model?.status === "candidate" && user.role === "risk_lead" && (
        <section className="panel"><h2>Make this model live?</h2><p>It replaces the current model from the next scoring run. Your name goes in the audit log.</p><button className="main" onClick={approve}>Approve model</button></section>
      )}
      <p><Link to="/models">All models</Link></p>
    </ReportPage>
  );
}

const NAMES: Record<string, string> = {
  avg_days_late_last3: "Days late, last 3 instalments", avg_days_late_prev3: "Days late, 3 before those",
  lateness_change: "Change in days late", max_days_late_last6: "Most days late in last 6", split_count_last6: "Part payments in last 6",
  days_past_due: "Days past due", avg_days_late_all: "Days late, all instalments", share_late_last6: "Share paid late in last 6",
  sector: "Sector", product: "Product", frequency_months: "Payment frequency",
};
const named = (text: string) => { const [first, ...rest] = text.split(" "); return NAMES[first] ? `${NAMES[first]} ${rest.join(" ")}` : text; };
const State = ({ is }: { is: string }) => <Tag kind={is === "alert" ? "flag" : is === "ok" ? "good" : "calm"}>{is === "ok" ? "No alert" : words(is)}</Tag>;

export function Monitor() {
  const { data: m, error, reload } = useLoad<Monitoring>("/monitoring");
  if (!m) return <Page title="Monitoring"><Waiting error={error} reload={reload} /></Page>;
  if (!m.as_of) return <Page title="Monitoring"><div className="empty"><h2>Nothing scored yet</h2><p>The checks run with every weekly list.</p></div></Page>;
  const { inputs, scores, freshness: f, accuracy: a } = m;
  return (
    <Page title="Monitoring" aside={<p className="quiet">List of {date(m.as_of)}, model {m.model_id}</p>}>
      {m.alerts.length ? <div className="notice bad" role="alert"><h2>{m.alerts.length === 1 ? "1 alert" : `${m.alerts.length} alerts`}</h2><ul>{m.alerts.map((x) => <li key={x.message}>{named(x.message)}</li>)}</ul></div>
        : <p className="good" role="status">No alerts.</p>}
      <div className="scroll"><table>
        <thead><tr><th>Check</th><th>Result</th><th>Details</th></tr></thead>
        <tbody>
          <tr><td>Are the loans like those the model learned from?</td><td><State is={inputs.status} /></td><td>{inputs.note ?? `${inputs.items!.filter((i) => i.status === "ok").length} of ${inputs.items!.length} inputs are within the limit`}</td></tr>
          <tr><td>Are the scores spread as before?</td><td><State is={scores.status} /></td><td>{scores.note ?? `Shift ${scores.shift!.toFixed(2)}, limit ${scores.limit}. ${scores.flagged} loans flagged, about ${Math.round(scores.expected_flagged!)} expected`}</td></tr>
          <tr><td>Is the data up to date?</td><td><State is={f.status} /></td><td>{f.last_record && `Newest payment record ${date(f.last_record)}. `}The list is {f.list_age_days} days old.{f.note && ` ${f.note}`}</td></tr>
          <tr><td>Were past flags right?</td><td><State is={a.status} /></td><td>{a.note ?? <>{a.correct_flags} of {a.flags} flags were right; the model's report says {pct(a.expected_precision)}. {a.caught} of {a.problem_loans} problem loans were flagged before the miss; the report says {pct(a.expected_recall)}.<small>Lists of {date(a.from!)} to {date(a.to!)}</small></>}</td></tr>
          <tr><td>Is the list from the model in use?</td><td><State is={m.model.status} /></td><td>List: model {m.model_id}. In use: model {m.model.active_id}.</td></tr>
        </tbody></table></div>
      {!!inputs.items?.length && <section><h2>Inputs</h2><p>Shift compares this list with the model's validation period. Below 0.1 is little change; {inputs.limit} or more raises an alert.</p>
        <div className="scroll"><table><thead><tr><th>Input</th><th className="n">Shift</th><th>Result</th></tr></thead>
          <tbody>{inputs.items.map((i) => <tr key={i.name}><td>{NAMES[i.name] ?? words(i.name)}</td><td className="n">{i.shift.toFixed(2)}</td><td><State is={i.status} /></td></tr>)}</tbody></table></div></section>}
      <section><h2>Earlier lists</h2><div className="scroll"><table><thead><tr><th>List</th><th className="n">Alerts when made</th><th className="n">Score shift</th></tr></thead>
        <tbody>{m.history.map((h) => <tr key={h.as_of}><td>{date(h.as_of)}</td><td className="n">{h.alerts ?? "Not checked"}</td><td className="n">{h.score_shift?.toFixed(2) ?? "Not measured"}</td></tr>)}</tbody></table></div></section>
    </Page>
  );
}

/** One line on the weekly list, so an alert is not missed by someone who never opens Monitoring. */
export function AlertLine() {
  const { data } = useLoad<Monitoring>("/monitoring");
  if (!data?.alerts.length) return null;
  return <p className="bad" role="status">{data.alerts.length === 1 ? "Monitoring raised an alert" : `Monitoring raised ${data.alerts.length} alerts`} about this list. <Link to="/monitoring">See what it found</Link></p>;
}
