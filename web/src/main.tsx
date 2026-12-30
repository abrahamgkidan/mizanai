import { StrictMode, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { ROLES, forget, get, post, whenSignedOut, type Role, type User } from "./api";
import icon from "./icon.svg";
import { Amharic } from "./amharic";
import { MonthlyReport } from "./monthly";
import { ModelReport, Models, Monitor } from "./models";
import { Attention } from "./ops";
import { Audit, Imports, Results, Users } from "./office";
import { List, Loan, startAfresh } from "./review";
import { Link, Page, Tabs, Titled, Waiting, numberKeys, usePath } from "./ui";
import "./style.css";

// What to show. The server decides what is allowed. Pages of one group are tabs of each other.
interface Item { path: string; label: string; group: string; roles: Role[]; view: (u: User) => ReactNode }
const MENU: Item[] = [
  { path: "/", label: "Weekly list", group: "Weekly list", roles: ["officer", "risk_lead", "auditor"], view: (u) => <List user={u} /> },
  { path: "/monthly", label: "Monthly report", group: "Reports", roles: ["risk_lead", "auditor"], view: (u) => <MonthlyReport user={u} /> },
  { path: "/results", label: "Back-test", group: "Reports", roles: ["risk_lead", "auditor"], view: () => <Results /> },
  { path: "/models", label: "Models", group: "Models", roles: ["risk_lead", "auditor"], view: (u) => <Models user={u} /> },
  { path: "/monitoring", label: "Monitoring", group: "Models", roles: ["risk_lead", "auditor"], view: () => <Monitor /> },
  { path: "/imports", label: "Imports", group: "System", roles: ["admin", "risk_lead", "auditor"], view: (u) => <Imports user={u} /> },
  { path: "/amharic", label: "Amharic", group: "System", roles: ["risk_lead", "auditor"], view: (u) => <Amharic user={u} /> },
  { path: "/users", label: "Users", group: "System", roles: ["admin", "auditor"], view: (u) => <Users user={u} /> },
  { path: "/audit", label: "Audit log", group: "System", roles: ["auditor"], view: () => <Audit /> },
];

function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const path = usePath();
  const leave = () => { forget(); startAfresh(); setUser(null); };
  useEffect(() => {
    whenSignedOut(leave);
    get<User>("/auth/me").then(setUser, () => setUser(null));
  }, []);
  // After a click on a link, the keyboard goes on from the top of the new page.
  const page = useRef<HTMLDivElement>(null), came = useRef(path);
  useEffect(() => { if (came.current !== path) { came.current = path; page.current?.focus({ preventScroll: true }); } }, [path]);
  if (user === undefined) return <main><Waiting /></main>;
  if (user === null) return <SignIn done={setUser} />;
  const menu = MENU.filter((m) => m.roles.includes(user.role));
  const loan = path.match(/^\/loans\/([^/]+)$/);
  const model = path.match(/^\/models\/(\d+)$/);
  const here = path === "/" && user.role === "admin" ? menu[0] : menu.find((m) => m.path === path);
  const flat = menu.length < 4;
  const top = flat ? menu : menu.filter((m, i) => menu.findIndex((x) => x.group === m.group) === i);
  const at = here ?? menu.find((m) => m.path === (loan ? "/" : model ? "/models" : null));
  const beside = flat ? [] : menu.filter((m) => m.group === here?.group);
  const tabs = beside.length > 1 && <nav className="tabs" aria-label={here!.group}>{beside.map((m) => <Link key={m.path} to={m.path} current={m === here}>{m.label}</Link>)}</nav>;
  return (
    <>
      <header className="bar">
        <Link to="/" className="brand"><img src={icon} alt="" width={22} height={22} />MizanAI</Link>
        {top.length > 1 && <nav className="links" aria-label="Main">{top.map((m) => <Link key={m.path} to={m.path} current={flat ? m === at : m.group === at?.group}>{flat ? m.label : m.group}</Link>)}</nav>}
        <Link to="/account" className="who" current={path === "/account"}>{user.username}</Link>
      </header>
      {user.role === "admin" && <Attention />}
      <div id="page" tabIndex={-1} ref={page}><Tabs value={tabs}>
        {loan && user.role !== "admin" ? <Loan key={loan[1]} id={decodeURIComponent(loan[1])} user={user} />
          : model && menu.some((m) => m.path === "/models") ? <ModelReport key={model[1]} id={Number(model[1])} user={user} />
          : path === "/account" ? <Account user={user} out={leave} />
          : here ? here.view(user) : <Page title="Page not found"><Link to="/">Go to the start page</Link></Page>}
      </Tabs></div>
    </>
  );
}

function SignIn({ done }: { done: (u: User) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true); setError("");
    const v = Object.fromEntries(new FormData(e.currentTarget));
    try { done(await post<User>("/auth/login", v)); } catch (x) { setError((x as Error).message); setBusy(false); }
  };
  return (
    <main className="signin">
      <Titled name="Sign in" />
      <Drift />
      <form onSubmit={send}>
        <h1>MizanAI</h1><p className="quiet">Early warning of repayment trouble</p>
        <label>Username<input name="username" autoComplete="username" required autoFocus /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        <button className="main" disabled={busy}>{busy ? "Signing in" : "Sign in"}</button>
        {error && <p className="bad" role="alert">{error}</p>}
      </form>
    </main>
  );
}

/** Payments that arrive a little later each time: what MizanAI looks for. */
function Drift() {
  const late = [4, 2, 6, 3, 5, 4, 8, 6, 11, 9, 16, 21, 30, 42, 58, 78];
  return <svg className="drift" viewBox="0 0 320 200" preserveAspectRatio="xMaxYMax slice" aria-hidden="true">{late.map((h, i) => <rect key={i} x={i * 20 + 3} y={200 - h * 1.75} width={14} height={h * 1.75 + 4} rx={3} className={i > 12 ? "now" : ""} />)}</svg>;
}

function Account({ user, out }: { user: User; out: () => void }) {
  const [state, setState] = useState<{ bad?: string; good?: boolean }>({});
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    try { await post("/auth/password", Object.fromEntries(new FormData(form))); form.reset(); setState({ good: true }); } catch (x) { setState({ bad: (x as Error).message }); }
  };
  return (
    <Page title={user.username} sub={ROLES[user.role]} aside={<button onClick={() => post("/auth/logout").then(out, (x: Error) => setState({ bad: `You are still signed in. ${x.message}` }))}>Sign out</button>}>
      <form onSubmit={send} className="narrow"><h2>Change password</h2>
        <label>Current password<input name="current" type="password" autoComplete="current-password" required /></label>
        <label>New password, 12 characters or more<input name="new" type="password" autoComplete="new-password" minLength={12} required /></label>
        <button className="main">Change password</button>
        {state.bad && <p className="bad" role="alert">{state.bad}</p>}{state.good && <p className="good" role="status">Password changed. Other sessions were signed out.</p>}
      </form>
      {(user.role === "officer" || user.role === "risk_lead") && <label className="tick"><input type="checkbox" defaultChecked={numberKeys.on()} onChange={(e) => numberKeys.set(e.target.checked)} />Keys 1 to 4 choose a decision on a loan</label>}
    </Page>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><p id="where" className="sr" role="status" /><App /></StrictMode>);
