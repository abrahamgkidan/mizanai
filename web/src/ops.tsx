import { useEffect, useState } from "react";
import { moment, post } from "./api";
import { useLoad } from "./ui";

type Alert = { kind: "job" | "queue" | "backup"; message: string; job_id: number | null; since: string | null };

/** What an administrator must look at, on every page. */
export function Attention() {
  const { data, error: unknown, reload } = useLoad<{ items: Alert[] }>("/alerts");
  const [error, setError] = useState("");
  useEffect(() => { const t = setInterval(reload, 30000); return () => clearInterval(t); }, [reload]);
  const again = async (id: number) => {
    setError("");
    try { await post(`/jobs/${id}/retry`); } catch (e) { setError((e as Error).message); }
    reload();
  };
  if (!data?.items.length && !error && !unknown) return null;
  return (
    <aside className="notice attention" role="alert" aria-label="Needs attention">
      {unknown && <p>Cannot tell whether jobs and backups are in order. {unknown.message}</p>}
      {data?.items.map((a) => (
        <div key={`${a.kind}${a.job_id}`}>
          <p>{a.message} {a.since && <small>{a.kind === "backup" ? "Last good backup" : "Since"} {moment(a.since)}</small>}</p>
          {a.job_id !== null && <button onClick={() => again(a.job_id!)}>Run again</button>}
        </div>
      ))}
      {error && <p className="bad">{error}</p>}
    </aside>
  );
}
