import { useState, type KeyboardEvent } from "react";
import { date, type Instalment, type ScorePoint } from "./api";

const W = 640, H = 190, L = 40, R = 14, T = 14, B = 26;

function Tip({ x, y, lines }: { x: number; y: number; lines: string[] }) {
  return (
    <div className={`tip${x > W * 0.6 ? " left" : ""}`} style={{ left: `${(x / W) * 100}%`, top: `${(y / H) * 100}%` }}>
      {lines.map((l, i) => (i ? <span key={i}>{l}</span> : <strong key={i}>{l}</strong>))}
    </div>
  );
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

export function Lateness({ timeline }: { timeline: Instalment[] }) {
  const rows = timeline.filter((r) => r.state !== "upcoming" && r.days_late !== null).slice(-24);
  const { at, set, keys } = useCursor(rows.length);
  if (!rows.length) return <p className="quiet">No instalment has fallen due yet.</p>;
  const top = Math.max(10, Math.ceil(Math.max(...rows.map((r) => r.days_late!)) / 10) * 10);
  const slot = (W - L - R) / rows.length, wide = Math.min(24, Math.max(4, slot - 4));
  const y = (v: number) => H - B - (v / top) * (H - T - B);
  const x = (i: number) => L + slot * (i + 0.5);
  const hot = at === null ? null : rows[at];
  const column = (i: number, v: number) => {
    const h = H - B - y(v), r = Math.min(4, h, wide / 2), a = x(i) - wide / 2, b = a + wide;
    return `M${a} ${H - B}V${y(v) + r}Q${a} ${y(v)} ${a + r} ${y(v)}H${b - r}Q${b} ${y(v)} ${b} ${y(v) + r}V${H - B}Z`;
  };
  return (
    <figure>
      <figcaption>
        <strong>Days late, by instalment</strong>
        {rows.some((r) => r.state !== "paid") && <span className="legend"><i className="k-paid" />Paid in full<i className="k-open" />Not yet paid in full</span>}
      </figcaption>
      <div className="plot">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Days late for each recent instalment. Payments, below, lists every value." {...keys}>
          {[0, top / 2, top].map((v) => (
            <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className={v ? "grid" : "axis"} /><text x={L - 8} y={y(v) + 4} textAnchor="end">{v}</text></g>
          ))}
          {rows.map((r, i) => (
            <g key={r.instalment_no} onPointerEnter={() => set(i)}>
              <rect x={x(i) - slot / 2} y={T} width={slot} height={H - T - B} className={at === i ? "band on" : "band"} />
              {r.days_late! > 0 && <path d={column(i, r.days_late!)} className={r.state === "paid" ? "c-paid" : "c-open"} />}
            </g>
          ))}
          <text x={x(0)} y={H - 8} textAnchor="start">{date(rows[0].due_date)}</text>
          {rows.length > 3 && <text x={W - R} y={H - 8} textAnchor="end">{date(rows[rows.length - 1].due_date)}</text>}
        </svg>
        {hot && <Tip x={x(at!)} y={y(hot.days_late!)} lines={[`${hot.days_late} days late`, `Instalment ${hot.instalment_no}, due ${date(hot.due_date)}`, hot.paid_in_full_at ? `Paid ${date(hot.paid_in_full_at)}` : "Not yet paid in full"]} />}
      </div>
    </figure>
  );
}

export function ScoreHistory({ points }: { points: ScorePoint[] }) {
  const rows = points.filter((p) => p.score !== null).slice(-52);
  const { at, set, keys } = useCursor(rows.length);
  if (rows.length < 2) return <p className="quiet">Score history appears after the second weekly run.</p>;
  const x = (i: number) => L + 6 + (i / (rows.length - 1)) * (W - L - R - 12), y = (v: number) => H - B - v * (H - T - B);
  const hot = at === null ? null : rows[at];
  const nearest = (e: { clientX: number; currentTarget: SVGSVGElement }) => {
    const box = e.currentTarget.getBoundingClientRect(), px = ((e.clientX - box.left) / box.width) * W;
    set(Math.max(0, Math.min(rows.length - 1, Math.round(((px - L - 6) / (W - L - R - 12)) * (rows.length - 1)))));
  };
  return (
    <figure>
      <figcaption><strong>Risk score, by week</strong><span className="legend"><i className="k-flag" />Flagged that week</span></figcaption>
      <div className="plot">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Risk score each week, from ${rows[0].score} to ${rows[rows.length - 1].score}`} {...keys} onPointerMove={nearest}>
          {[0, 0.5, 1].map((v) => (
            <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className={v ? "grid" : "axis"} /><text x={L - 8} y={y(v) + 4} textAnchor="end">{v}</text></g>
          ))}
          {at !== null && <line x1={x(at)} x2={x(at)} y1={T} y2={H - B} className="cross" />}
          <polyline points={rows.map((p, i) => `${x(i)},${y(p.score!)}`).join(" ")} className="line" />
          {rows.map((p, i) => p.flagged && <circle key={p.as_of} cx={x(i)} cy={y(p.score!)} r={4} className="dot" />)}
          <text x={L} y={H - 8}>{date(rows[0].as_of)}</text>
          <text x={W - R} y={H - 8} textAnchor="end">{date(rows[rows.length - 1].as_of)}</text>
        </svg>
        {hot && <Tip x={x(at!)} y={y(hot.score!)} lines={[hot.score!.toFixed(2), date(hot.as_of), hot.flagged ? "Flagged" : "Not flagged"]} />}
      </div>
    </figure>
  );
}
