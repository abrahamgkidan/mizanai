import { useState } from "react";
import { date, post, type Template, type User } from "./api";
import { Fold, Page, Tag, Waiting, useLoad } from "./ui";

type Who = { by: string; on: string };

/** The Amharic wording of every reason, and who approved it (EXP-06). */
export function Amharic({ user }: { user: User }) {
  const { data, error, reload } = useLoad<{ items: Template[] }>("/templates");
  const [who, setWho] = useState({ by: "", on: "" }); // kept from one wording to the next
  if (!data) return <Page title="Amharic reasons"><Waiting error={error} reload={reload} /></Page>;
  const done = data.items.filter((t) => t.amharic).length;
  const lead = user.role === "risk_lead";
  return (
    <Page title="Amharic reasons" sub={`${done} of ${data.items.length} approved`}>
      <p className="quiet lead">These are drafts until a fluent credit professional approves them. Officers never see a draft.</p>
      <div className="folds">{data.items.map((t) => <Item key={`${t.code} ${t.amharic} ${t.approved_by} ${t.approved_on}`} t={t} lead={lead} who={who} setWho={setWho} saved={reload} />)}</div>
    </Page>
  );
}

function Item({ t, lead, who, setWho, saved }: { t: Template; lead: boolean; who: Who; setWho: (w: Who) => void; saved: () => void }) {
  const { by, on } = who;
  const [text, setText] = useState(t.amharic ?? t.draft);
  const [error, setError] = useState("");
  const send = async (path: string, body?: object) => {
    setError("");
    try { await post(path, body); saved(); } catch (x) { setError((x as Error).message); }
  };
  const approve = () => {
    if (!by.trim() || !on) return setError("Enter who approved the wording, and when.");
    void send(`/templates/${t.code}`, { amharic: text, approved_by: by, approved_on: on, english: t.english });
  };
  return (
    <Fold title={<>{t.example.english} {t.amharic ? <Tag kind="good">Approved</Tag> : <Tag kind="calm">Draft</Tag>}</>}>
      <div className="wording">
        <p lang="am">{t.example.amharic ?? t.example.draft}</p>
        {t.amharic && <small>Approved by {t.approved_by} on {date(t.approved_on!)}</small>}
        {lead && <>
          <label>Wording. Keep the words in braces; they become numbers and dates. Write no other digits.<textarea lang="am" rows={3} maxLength={500} value={text} onChange={(e) => setText(e.target.value)} /></label>
          <div className="approver">
            <label>Approved by<input value={by} maxLength={200} onChange={(e) => setWho({ by: e.target.value, on })} /></label>
            <label>Approved on<input type="date" value={on} onChange={(e) => setWho({ by, on: e.target.value })} /></label>
          </div>
          <div>
            <button className="main" onClick={approve} disabled={text.trim() === t.amharic && [t.approved_by, ""].includes(by.trim()) && [t.approved_on, ""].includes(on)}>Approve wording</button>{" "}
            {t.amharic && <button className="plain" onClick={() => send(`/templates/${t.code}/withdraw`)}>Withdraw</button>}
          </div>
        </>}
        {error && <p className="bad" role="alert">{error}</p>}
      </div>
    </Fold>
  );
}
