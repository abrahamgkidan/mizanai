import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { date, type LoanPage, type ScorePoint } from "./api";

const L = 28, R = 4, T = 14;

/** The chart is drawn at its real width, so its text keeps its size on every screen. */
function useWidth() {
  const box = useRef<HTMLDivElement>(null);
  const [w, set] = useState(640);
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => { if (e.contentRect.width) set(Math.round(e.contentRect.width)); });
    ro.observe(box.current!);
    return () => ro.disconnect();
  }, []);
  return { box, w };
}
function Tip({ x, y, w, lines }: { x: number; y: number; w: number; lines: string[] }) {
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const own = box.current!.offsetWidth, beside = x > w * 0.6 ? x - own - 12 : x + 12;
    box.current!.style.left = `${Math.max(0, Math.min(w - own, beside))}px`;
  });
  return <div className="tip" ref={box} style={{ top: y }}>{lines.map((l, i) => (i ? <span key={i}>{l}</span> : <strong key={i}>{l}</strong>))}</div>;
}
/** Arrow keys walk through the points, so the values are not reserved for a mouse. */
function useCursor(n: number) {
  const [at, set] = useState<number | null>(null);
  const onKeyDown = (e: KeyboardEvent) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    set((i) => Math.max(0, Math.min(n - 1, i === null ? n - 1 : i + step)));
  };
  return { at, set, keys: { tabIndex: 0, onKeyDown, onBlur: () => set(null), onPointerLeave: () => set(null) } };
}

/** The shape of a loan's recent lateness, small enough for a row of the list. The page has the exact figures. */
export function Spark({ recent }: { recent: { days_late: number; paid: boolean }[] }) {
  const top = Math.max(15, ...recent.map((r) => r.days_late)), last = recent.length - 1;
  return (
    <svg className="spark" viewBox="0 0 96 28" role="img" aria-label={`Days late, oldest first: ${recent.map((r) => r.days_late).join(", ")}`}>
      {recent.map((r, i) => {
        const h = r.days_late ? Math.max(3, (r.days_late / top) * 27) : 1.5;
        return <rect key={i} x={(12 - recent.length + i) * 8 + 1} y={28 - h} width={6} height={h} rx={r.days_late ? 1.5 : 0.75} className={!r.days_late ? "none" : i > last - 3 ? "now" : "then"} />;
      })}
    </svg>
  );
}

/** Halves go to the even number, as in the sentences, so that both show the same. */
const whole = (v: number) => { const n = Math.floor(v); return v - n > 0.5 || (v - n === 0.5 && n % 2) ? n + 1 : n; };
const DAYS = (v: number) => (v === 1 ? "day" : "days");

/** Days late by instalment, with the last three to fall due in full colour, as on the list, and the averages the reasons quote below them. */
export function Lateness({ page }: { page: LoanPage }) {
  const { box, w } = useWidth();
  const known = page.timeline.filter((r) => r.state !== "upcoming" && r.days_late !== null);
  const fallen = known.filter((r) => r.due_date <= page.as_of).slice(w < 480 ? -12 : -24);
  const rows = [...fallen, ...known.filter((r) => r.due_date > page.as_of).slice(0, 2)];
  const { at, set, keys } = useCursor(rows.length);
  if (!rows.length) return <p className="quiet" ref={box as never}>No instalment has fallen due yet.</p>;
  const fact = Object.fromEntries(page.reasons.flatMap((r) => r.evidence).map((e) => [e.metric, e.value]));
  const due = fallen.length; // an instalment paid ahead of its date is not in the averages
  const groups = ([["avg_days_late_prev3", due - 6], ["avg_days_late_last3", due - 3]] as const).filter(([k, from]) => fact[k] !== undefined && from >= 0);
  const crowded = groups.some(([, from]) => (from * (w - L - R)) / rows.length < 90);
  const H = crowded ? 280 : groups.length ? 262 : 210, floor = groups.length ? 186 : 182;
  const top = Math.max(10, Math.ceil(Math.max(...rows.map((r) => r.days_late!)) / 10) * 10);
  const slot = (w - L - R) / rows.length, wide = Math.min(28, slot * 0.72);
  const y = (v: number) => floor - (v / top) * (floor - T), x = (i: number) => L + slot * (i + 0.5);
  const hot = at === null ? null : rows[at];
  const column = (i: number, v: number) => {
    const h = floor - y(v), r = Math.min(4, h, wide / 2), a = x(i) - wide / 2, b = a + wide;
    return `M${a} ${floor}V${y(v) + r}Q${a} ${y(v)} ${a + r} ${y(v)}H${b - r}Q${b} ${y(v)} ${b} ${y(v) + r}V${floor}Z`;
  };
  return (
    <figure>
      <figcaption><strong>Days late</strong>{rows.some((r) => r.state !== "paid") && <span className="legend"><i />Not yet paid in full</span>}</figcaption>
      <div className="plot" ref={box}>
        <svg width={w} height={H} viewBox={`0 0 ${w} ${H}`} role="img" aria-label="Days late for each recent instalment. Payments, below, lists every value." {...keys}>
          <defs><pattern id="open" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" className="paper" /><rect width="3" height="6" className="ink" /></pattern></defs>
          {[top / 2, top].map((v) => <g key={v}><line x1={L} x2={w - R} y1={y(v)} y2={y(v)} className="grid" /><text x={0} y={y(v) + 4}>{v}</text></g>)}
          <line x1={L} x2={w - R} y1={floor} y2={floor} className="axis" />
          {rows.map((r, i) => (
            <g key={r.instalment_no} onPointerEnter={() => set(i)}>
              <rect x={x(i) - slot / 2} y={T} width={slot} height={floor - T} className={at === i ? "band on" : "band"} />
              {r.days_late! > 0 && <path d={column(i, r.days_late!)} className={r.state !== "paid" ? "open" : i >= due - 3 && i < due ? "now" : "then"} />}
            </g>
          ))}
          {groups.map(([k, from]) => {
            const a = x(from) - slot / 2 + 3, b = x(from + 2) + slot / 2 - 3, m = (a + b) / 2;
            return <g key={k} className={k.endsWith("last3") ? "mean now" : "mean"}><path d={`M${a} ${floor + 8}v5H${b}v-5`} /><text x={m} y={floor + 40} textAnchor="middle" className="value">{whole(fact[k])}</text><text x={m} y={floor + 57} textAnchor="middle">average</text></g>;
          })}
          <text x={L} y={crowded ? H - 6 : floor + 20}>{crowded && "From "}{date(rows[0].due_date)}</text>
          {!groups.length && rows.length > 3 && <text x={w - R} y={floor + 20} textAnchor="end">{date(rows[rows.length - 1].due_date)}</text>}
        </svg>
        {hot && <Tip x={x(at!)} y={y(hot.days_late!)} w={w} lines={[`${hot.days_late} ${DAYS(hot.days_late!)} late`, `Instalment ${hot.instalment_no}, due ${date(hot.due_date)}`, hot.paid_in_full_at ? `Paid ${date(hot.paid_in_full_at)}` : "Not yet paid in full"]} />}
      </div>
    </figure>
  );
}

export function ScoreHistory({ points }: { points: ScorePoint[] }) {
  const { box, w } = useWidth();
  const rows = points.filter((p) => p.score !== null).slice(-52);
  const { at, set, keys } = useCursor(rows.length);
  if (rows.length < 2) return <p className="quiet" ref={box as never}>The history appears after the second weekly run.</p>;
  const H = 190, floor = 162, wide = w - L - R - 12;
  const x = (i: number) => L + 6 + (i / (rows.length - 1)) * wide, y = (v: number) => floor - v * (floor - T);
  const hot = at === null ? null : rows[at];
  return (
    <figure>
      <figcaption><strong>Score by week</strong><span className="legend"><i className="dot" />Flagged that week</span></figcaption>
      <div className="plot" ref={box}>
        <svg width={w} height={H} viewBox={`0 0 ${w} ${H}`} role="img" aria-label={`Risk score each week, from ${rows[0].score} to ${rows[rows.length - 1].score}`} {...keys}
          onPointerMove={(e) => set(Math.max(0, Math.min(rows.length - 1, Math.round(((e.clientX - e.currentTarget.getBoundingClientRect().left - L - 6) / wide) * (rows.length - 1)))))}>
          {[0, 0.5, 1].map((v) => <g key={v}><line x1={L} x2={w - R} y1={y(v)} y2={y(v)} className={v ? "grid" : "axis"} /><text x={0} y={y(v) + 4}>{v}</text></g>)}
          {at !== null && <line x1={x(at)} x2={x(at)} y1={T} y2={floor} className="axis" />}
          <polyline points={rows.map((p, i) => `${x(i)},${y(p.score!)}`).join(" ")} className="trace" />
          {rows.map((p, i) => p.flagged && <circle key={p.as_of} cx={x(i)} cy={y(p.score!)} r={4.5} className="dot" />)}
          <text x={L} y={H - 6}>{date(rows[0].as_of)}</text><text x={w - R} y={H - 6} textAnchor="end">{date(rows[rows.length - 1].as_of)}</text>
        </svg>
        {hot && <Tip x={x(at!)} y={y(hot.score!)} w={w} lines={[hot.score!.toFixed(2), date(hot.as_of), hot.flagged ? "Flagged" : "Not flagged"]} />}
      </div>
    </figure>
  );
}
