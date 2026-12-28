import { useCallback, useEffect, useState, type MouseEvent, type ReactNode } from "react";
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
export function Page({ title, aside, children }: { title: ReactNode; aside?: ReactNode; children: ReactNode }) {
  return <main><header className="page-head"><h1>{title}</h1>{aside}</header>{children}</main>;
}
export function Export({ path, query = "", loans = 0 }: { path: string; query?: string; loans?: number }) {
  return <p className="export">Export{(loans > 2000 ? ["xlsx"] : ["pdf", "xlsx"]).map((f) => <a key={f} href={`/api${path}/export?format=${f}${query && `&${query}`}`} download>{f === "pdf" ? "PDF" : "Excel"}</a>)}</p>;
}
const KEY = "mizan-reasons";
/** Whether the reader wants the reasons in Amharic. Kept in this browser. */
export function useAmharic(): [boolean, (on: boolean) => void] {
  const [on, set] = useState(() => localStorage.getItem(KEY) === "am");
  return [on, (v) => { localStorage.setItem(KEY, v ? "am" : "en"); set(v); }];
}
export function Language({ am, set }: { am: boolean; set: (on: boolean) => void }) {
  return <label>Reasons in<select value={am ? "am" : "en"} onChange={(e) => set(e.target.value === "am")}><option value="en">English</option><option value="am" lang="am">አማርኛ</option></select></label>;
}
export const Tag = ({ kind, children }: { kind: string; children: ReactNode }) => <span className={`tag ${kind}`}>{children}</span>;
