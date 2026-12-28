import { useState } from "react";
import { date, post, type Template, type User } from "./api";
import { Page, Tag, Waiting, useLoad } from "./ui";

/** The Amharic wording of every reason, and who approved it (EXP-06). */
export function Amharic({ user }: { user: User }) {
  const { data, error, reload } = useLoad<{ items: Template[] }>("/templates");
  const [by, setBy] = useState("");
  const [on, setOn] = useState("");
  if (!data) return <Page title="Amharic reasons"><Waiting error={error} reload={reload} /></Page>;
  const done = data.items.filter((t) => t.amharic).length;
  const lead = user.role === "risk_lead";
  return (
    <Page title="Amharic reasons" aside={<p className="quiet">{done} of {data.items.length} approved</p>}>
      <p>The drafts have not been checked by a fluent speaker. Officers see a wording only after a fluent credit professional has approved it.</p>
      {lead && <>
        <p>Words in braces, such as {"{last3}"}, are replaced by a number or a date. Keep each of them, and write no other digits.</p>
        <div className="approver">
          <label>Approved by<input value={by} maxLength={200} onChange={(e) => setBy(e.target.value)} /></label>
          <label>Approved on<input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
        </div>
      </>}
      <ul className="wordings">{data.items.map((t) => <Item key={`${t.code} ${t.amharic} ${t.approved_by} ${t.approved_on}`} t={t} lead={lead} by={by} on={on} saved={reload} />)}</ul>
    </Page>
  );
}

function Item({ t, lead, by, on, saved }: { t: Template; lead: boolean; by: string; on: string; saved: () => void }) {
  const [text, setText] = useState(t.amharic ?? t.draft);
  const [error, setError] = useState("");
  const send = async (path: string, body?: object) => {
    setError("");
    try { await post(path, body); saved(); } catch (x) { setError((x as Error).message); }
  };
  const approve = () => {
    if (!by.trim() || !on) return setError("Enter who approved the wording, and when, at the top of the page.");
    void send(`/templates/${t.code}`, { amharic: text, approved_by: by, approved_on: on, english: t.english });
  };
  return (
    <li>
      <p>{t.example.english}</p>
      <p lang="am">{t.example.amharic ?? t.example.draft}</p>
      <div>{t.amharic ? <Tag kind="good">Approved</Tag> : <Tag kind="open">Draft</Tag>}{t.amharic && <span className="quiet"> by {t.approved_by} on {date(t.approved_on!)}</span>}</div>
      {lead && <>
        <label>Wording<textarea lang="am" rows={3} maxLength={500} value={text} onChange={(e) => setText(e.target.value)} /></label>
        <div>
          <button className="main" onClick={approve} disabled={text.trim() === t.amharic && [t.approved_by, ""].includes(by.trim()) && [t.approved_on, ""].includes(on)}>Approve wording</button>{" "}
          {t.amharic && <button className="plain" onClick={() => send(`/templates/${t.code}/withdraw`)}>Withdraw</button>}
        </div>
      </>}
      {error && <p className="bad" role="alert">{error}</p>}
    </li>
  );
}
