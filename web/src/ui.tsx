import { createContext, useCallback, useContext, useEffect, useState, type MouseEvent, type ReactNode } from "react";
import { ApiError, get } from "./api";

export function go(path: string) {
  history.pushState(null, "", path);
  dispatchEvent(new PopStateEvent("popstate"));
  scrollTo(0, 0);
}
export function Link({ to, children, className, current }: { to: string; children: ReactNode; className?: string; current?: boolean }) {
  const click = (e: MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    go(to);
  };
  return <a href={to} className={className} onClick={click} aria-current={current ? "page" : undefined}>{children}</a>;
}
export function usePath() {
  const [path, set] = useState(location.pathname);
  useEffect(() => {
    const f = () => set(location.pathname);
    addEventListener("popstate", f);
    return () => removeEventListener("popstate", f);
  }, []);
  return path;
}

export function useLoad<T>(path: string | null) {
  const [state, set] = useState<{ path: string | null; data?: T; error?: ApiError }>({ path });
  const load = useCallback(() => {
    if (path === null) return;
    let live = true;
    get<T>(path).then((data) => live && set({ path, data }), (error: ApiError) => live && set({ path, error }));
    return () => { live = false; };
  }, [path]);
  useEffect(load, [load]);
  return state.path === path ? { data: state.data, error: state.error, reload: load } : { data: undefined, error: undefined, reload: load };
}

export function Waiting({ error, reload }: { error?: ApiError; reload?: () => void }) {
  if (!error) return <p className="quiet" role="status">Loading</p>;
  return (
    <div className="notice bad" role="alert">
      <p>{error.message}</p>
      {reload && <button onClick={reload}>Try again</button>}
    </div>
  );
}
/** The pages next to this one. They stand in for its heading, which stays for screen readers. */
export const Tabs = createContext<ReactNode>(null);
export function Page({ title, sub, aside, children }: { title: ReactNode; sub?: ReactNode; aside?: ReactNode; children: ReactNode }) {
  const tabs = useContext(Tabs);
  return <main><header className="page-head"><div>{tabs}<h1 className={tabs ? "sr" : undefined}>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>{aside}</header>{children}</main>;
}
const focus = (e: HTMLElement | null) => { e?.focus(); };
/** What came of a form. Success takes the focus, because the form it came from is gone. */
export function Said({ bad, good }: { bad?: string; good?: string }) {
  if (bad) return <p className="bad said" role="alert">{bad}</p>;
  return good ? <p className="good said" role="status" tabIndex={-1} ref={focus} key={good}>{good}</p> : null;
}
/** Detail that is one click away. */
export function Fold({ title, note, open, children }: { title: ReactNode; note?: ReactNode; open?: boolean; children: ReactNode }) {
  return <details open={open}><summary>{title}{note !== undefined && <span className="quiet"> {note}</span>}</summary><div className="fold">{children}</div></details>;
}
export function Export({ path, query = "", loans = 0 }: { path: string; query?: string; loans?: number }) {
  return <div className="export">{(loans > 2000 ? ["xlsx"] : ["pdf", "xlsx"]).map((f) => <a key={f} className="button" href={`/api${path}/export?format=${f}${query && `&${query}`}`} download><span className="sr">Export as </span>{f === "pdf" ? "PDF" : "Excel"}</a>)}</div>;
}
const KEY = "mizan-reasons";
/** Whether the reader wants the reasons in Amharic. Kept in this browser. */
export function useAmharic(): [boolean, (on: boolean) => void] {
  const [on, set] = useState(() => localStorage.getItem(KEY) === "am");
  return [on, (v) => { localStorage.setItem(KEY, v ? "am" : "en"); set(v); }];
}
export function Language({ am, set }: { am: boolean; set: (on: boolean) => void }) {
  return <label><span className="sr">Reasons in</span><select value={am ? "am" : "en"} onChange={(e) => set(e.target.value === "am")}><option value="en">English</option><option value="am" lang="am">አማርኛ</option></select></label>;
}
export const Tag = ({ kind, children }: { kind: string; children: ReactNode }) => <span className={`tag ${kind}`}>{children}</span>;
