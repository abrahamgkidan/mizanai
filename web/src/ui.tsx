import { createContext, useCallback, useContext, useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { ApiError, get, recall } from "./api";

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

/** With `keep`, the last answer stays while the server cannot be reached. The page must then show the error beside it. */
export function useLoad<T>(path: string | null, keep = false) {
  const [state, set] = useState<{ path: string | null; data?: T; error?: ApiError }>({ path });
  const load = useCallback(() => {
    if (path === null) return;
    let live = true;
    get<T>(path).then((data) => live && set({ path, data }), (error: ApiError) => live && set((s) => ({ path, error, data: keep && !(error.status >= 400 && error.status < 500) ? (s.path === path ? s.data : undefined) ?? recall<T>(path) : undefined })));
    return () => { live = false; };
  }, [path]);
  useEffect(load, [load]);
  const mine = state.path === path;
  return { data: (mine && state.data) || (mine && state.error ? undefined : recall<T>(path)), error: mine ? state.error : undefined, reload: load };
}

export function Waiting({ error, reload }: { error?: ApiError; reload?: () => void }) {
  if (!error) return <div className="waiting" role="status"><span className="sr">Loading</span><i /><i /><i /></div>;
  return (
    <div className="notice bad" role="alert">
      <p>{error.message}</p>
      {reload && <button onClick={reload}>Try again</button>}
    </div>
  );
}
const SHAPES = {
  back: "M10 3 5 8l5 5", next: "m6 3 5 5-5 5", down: "m4 6 4 4 4-4", check: "m3 8.5 3.2 3.2L13 5", close: "m4 4 8 8m0-8-8 8",
  filter: "M2.5 4.5h11M4.5 8h7M6.5 11.5h3", save: "M8 2.5v8m0 0L4.8 7.4M8 10.5l3.2-3.1M3 13.5h10",
};
export const Icon = ({ is }: { is: keyof typeof SHAPES }) => <svg className="icon" viewBox="0 0 16 16" aria-hidden="true"><path d={SHAPES[is]} /></svg>;

/** A button that opens a small panel. Escape, or a click elsewhere, closes it. */
export function Menu({ icon, label, children }: { icon: keyof typeof SHAPES; label: string; children: ReactNode }) {
  const box = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const shut = (e: Event) => {
      const d = box.current;
      if (!d?.open) return;
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !d.contains(e.target as Node)) { d.open = false; if (e instanceof KeyboardEvent) d.querySelector("summary")!.focus(); }
    };
    const d = box.current!;
    const left = (e: FocusEvent) => { if (e.relatedTarget && !d.contains(e.relatedTarget as Node)) d.open = false; };
    addEventListener("pointerdown", shut); addEventListener("keydown", shut); d.addEventListener("focusout", left);
    return () => { removeEventListener("pointerdown", shut); removeEventListener("keydown", shut); d.removeEventListener("focusout", left); };
  }, []);
  /** Keeps the panel on the screen, wherever its button has wrapped to. */
  const place = () => {
    const sheet = box.current!.querySelector<HTMLElement>(".sheet")!;
    sheet.style.left = "0";
    const over = sheet.getBoundingClientRect().right - document.documentElement.clientWidth + 16;
    if (box.current!.open && over > 0) sheet.style.left = `${-over}px`;
  };
  return <details className="menu" ref={box} onToggle={place}><summary className="button"><Icon is={icon} />{label}</summary><div className="sheet">{children}</div></details>;
}
/** The pages next to this one. They stand in for its heading, which stays for screen readers. */
export const Tabs = createContext<ReactNode>(null);
/** Names the browser tab. */
export function Titled({ name }: { name: string }) {
  useEffect(() => { document.title = name ? `${name} - MizanAI` : "MizanAI"; }, [name]);
  useEffect(() => { document.getElementById("where")!.textContent = name; }, [name]);
  return null;
}
export function Page({ title, name, sub, aside, children }: { title: ReactNode; name?: string; sub?: ReactNode; aside?: ReactNode; children: ReactNode }) {
  const tabs = useContext(Tabs);
  return <main><Titled name={name ?? (typeof title === "string" ? title : "")} /><header className="page-head"><div>{tabs}<h1 className={tabs ? "sr" : undefined}>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>{aside}</header>{children}</main>;
}
const focus = (e: HTMLElement | null) => { e?.focus(); };
/** What came of a form. Success takes the focus, because the form it came from is gone. */
export function Said({ bad, good }: { bad?: string; good?: string }) {
  if (bad) return <p className="bad said" role="alert">{bad}</p>;
  return good ? <p className="good said" role="status" tabIndex={-1} ref={focus} key={good}>{good}</p> : null;
}
/** Detail that is one click away. */
export function Fold({ title, note, open, children }: { title: ReactNode; note?: ReactNode; open?: boolean; children: ReactNode }) {
  return <details className="line" open={open}><summary>{title}{note !== undefined && <span className="quiet"> {note}</span>}<Icon is="down" /></summary><div className="fold">{children}</div></details>;
}
export function Export({ path, query = "", loans = 0 }: { path: string; query?: string; loans?: number }) {
  return (
    <Menu icon="save" label="Export">
      {(loans > 2000 ? ["xlsx"] : ["pdf", "xlsx"]).map((f) => <a key={f} href={`/api${path}/export?format=${f}${query && `&${query}`}`} download>{f === "pdf" ? "PDF" : "Excel"}</a>)}
    </Menu>
  );
}
const KEYS = "mizan-number-keys";
/** Whether 1 to 4 choose a decision. Someone who dictates or uses a switch may need them off (WCAG 2.1.4). */
export const numberKeys = { on: () => localStorage.getItem(KEYS) !== "off", set: (on: boolean) => localStorage.setItem(KEYS, on ? "on" : "off") };
const KEY = "mizan-reasons";
/** Whether the reader wants the reasons in Amharic. Kept in this browser. */
export function useAmharic(): [boolean, (on: boolean) => void] {
  const [on, set] = useState(() => localStorage.getItem(KEY) === "am");
  return [on, (v) => { localStorage.setItem(KEY, v ? "am" : "en"); set(v); }];
}
export function Language({ am, set }: { am: boolean; set: (on: boolean) => void }) {
  return <label className="compact"><span className="sr">Reasons in</span><select value={am ? "am" : "en"} onChange={(e) => set(e.target.value === "am")}><option value="en">English</option><option value="am" lang="am">አማርኛ</option></select></label>;
}
export const Tag = ({ kind, children }: { kind: string; children: ReactNode }) => <span className={`tag ${kind}`}>{children}</span>;
