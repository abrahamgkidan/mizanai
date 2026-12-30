import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { date, type LoanPage, type ScorePoint } from "./api";

const L = 28, R = 4, T = 24;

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
    <svg className="spark" viewBox="0 0 132 44" role="img" aria-label={`Days late, oldest first: ${recent.map((r) => r.days_late).join(", ")}`}>
      {recent.map((r, i) => {
        const x = (12 - recent.length + i) * 11 + 3, h = Math.max(2, (r.days_late / top) * 42);
        return r.paid || h < 4 ? <rect key={i} x={x} y={44 - h} width={7} height={h} className={!r.days_late ? "none" : i > last - 3 ? "now" : "then"} />
          : <rect key={i} x={x + 0.75} y={44.75 - h} width={5.5} height={h - 1.5} className="open" />;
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
  const slot = w / rows.length, wide = Math.min(18, slot * 0.6), H = groups.length ? 306 : 230, floor = 200;
  const top = Math.max(10, ...rows.map((r) => r.days_late!));
  const y = (v: number) => floor - (v / top) * (floor - T), x = (i: number) => slot * (i + 0.5);
  const hot = at === null ? null : rows[at];
  const crowded = groups.some(([, from]) => from * slot < 100);
  return (
    <figure>
      <figcaption><strong>Days late</strong> {rows.some((r) => r.state !== "paid" && r.days_late) && "Outlined bars are not yet paid in full."}</figcaption>
      <div className="plot" ref={box}>
        <svg width={w} height={H} viewBox={`0 0 ${w} ${H}`} role="img" aria-label="Days late for each recent instalment. Payments, below, lists every value." {...keys}>
          {rows.map((r, i) => {
            const v = r.days_late!, tone = i >= due - 3 && i < due ? "now" : "then", h = floor - y(v);
            return (
              <g key={r.instalment_no} onPointerEnter={() => set(i)}>
                <rect x={x(i) - slot / 2} y={0} width={slot} height={floor} className={at === i ? "band on" : "band"} />
                {!v ? <rect x={x(i) - wide / 2} y={floor - 2} width={wide} height={2} className="none" />
                  : r.state === "paid" ? <rect x={x(i) - wide / 2} y={y(v)} width={wide} height={h} className={tone} />
                  : <rect x={x(i) - wide / 2 + 1} y={y(v) + 1} width={wide - 2} height={Math.max(1, h - 2)} className={`open ${tone}`} />}
                {v > 0 && slot >= 20 && <text x={v > 99 ? Math.min(x(i), w - 14) : x(i)} y={y(v) - 7} textAnchor="middle" className={`value ${tone}`}>{v}</text>}
              </g>
            );
          })}
          {groups.map(([k, from]) => {
            const a = x(from) - wide / 2, b = x(from + 2) + wide / 2, last = k.endsWith("last3");
            return <g key={k} className={last ? "mean now" : "mean"}><rect x={a} y={floor + 14} width={b - a} height={3} /><text x={a} y={floor + 52} className="figure">{whole(fact[k])}</text><text x={a} y={floor + 74}>average</text></g>;
          })}
          <text x={(slot - wide) / 2} y={crowded ? H - 4 : floor + 24}>{crowded && "From "}{date(rows[0].due_date)}</text>
          {!groups.length && rows.length > 3 && <text x={w - (slot - wide) / 2} y={floor + 24} textAnchor="end">{date(rows[rows.length - 1].due_date)}</text>}
        </svg>
        {hot && <Tip x={x(at!)} y={Math.max(40, y(hot.days_late!))} w={w} lines={[`${hot.days_late} ${DAYS(hot.days_late!)} late`, `Instalment ${hot.instalment_no}, due ${date(hot.due_date)}`, hot.paid_in_full_at ? `Paid ${date(hot.paid_in_full_at)}` : "Not yet paid in full"]} />}
      </div>
    </figure>
  );
}

/** One mark for each problem loan, filled when it was flagged in time, so what was missed is as plain as what was caught. */
export function Units({ rows }: { rows: { name: string; caught: number; of: number }[] }) {
  return (
    <ul className="units">{rows.map((r) => (
      <li key={r.name}>
        <p><strong>{r.name}</strong><span>{r.caught} caught, {r.of - r.caught} missed</span></p>
        {r.of <= 300 ? <div aria-hidden="true">{Array.from({ length: r.of }, (_, i) => <i key={i} className={i < r.caught ? "on" : ""} />)}</div>
          : <div aria-hidden="true" className="long">{r.caught > 0 && <i className="on" style={{ flexGrow: r.caught }} />}{r.of > r.caught && <i style={{ flexGrow: r.of - r.caught }} />}</div>}
      </li>
    ))}</ul>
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
      <figcaption><strong>Score by week</strong> Dots mark the weeks it was flagged.</figcaption>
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
