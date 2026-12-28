/** Charts: thin marks, one axis, a tooltip on hover and arrow keys, and a table view for each. */
import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react';
import { fmtNum, isoDay, longDay, openOrders, shift, shortDay, useLive, weekday } from './app';
import type { TrendPoint } from './types';
import { Btn, Seg, Skeleton } from './ui';

const COLORS = ['var(--s1)', 'var(--s3)', 'var(--s2)'];
export type Interval = 'day' | 'week' | 'month';
/** One bar or point. `v` holds the stacked parts, or one value for a line. */
export type Mark = { l: string; full: string; v: (number | null)[]; from?: string; to?: string };

type CardProps = { title: string; sub: string; legend?: string[]; tools?: ReactNode; table: { head: string[]; rows: (string | number)[][] }; children: ReactNode };
export function ChartCard({ title, sub, legend, tools, table, children }: CardProps) {
  const [t, set] = useState(false);
  return (
    <section className="card chart"><header><div><h2>{title}</h2><p>{sub}</p></div><div className="tools">{tools}<Btn k="quiet sm" aria-pressed={t} onClick={() => set(!t)}>{t ? 'Show chart' : 'Show table'}</Btn></div></header>
      {legend && !t && <ul className="legend">{legend.map((l, i) => <li key={l}><i style={{ background: COLORS[i] }} />{l}</li>)}</ul>}
      {t ? <div className="scroll"><table className="plain"><thead><tr>{table.head.map((x, i) => <th key={x} className={i ? 'num' : ''}>{x}</th>)}</tr></thead><tbody>{table.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={j ? 'num' : ''}>{c}</td>)}</tr>)}</tbody></table></div> : children}
    </section>
  );
}

export const niceMax = (v: number) => { if (v <= 4) return 4; const e = 10 ** Math.floor(Math.log10(v)); return ([1, 2, 4, 6, 8, 10].find((x) => x >= v / e) ?? 10) * e; };

type PlotProps = { data: Mark[]; names: string[]; label: string; height?: number; max?: number; fmt?: (v: number) => string; line?: boolean; onPick?: (m: Mark) => void };
/** Stacked bars, or a line. */
export function Plot({ data, names, label, height = 220, max: top, fmt = fmtNum, line, onPick }: PlotProps) {
  const ref = useRef<HTMLDivElement>(null), [w, setW] = useState(0), [at, set] = useState(-1);
  useEffect(() => { const o = new ResizeObserver((e) => setW(Math.floor(e[0]!.contentRect.width))); o.observe(ref.current!); return () => o.disconnect(); }, []);
  const max = top ?? niceMax(Math.max(1, ...data.map((d) => d.v.reduce<number>((a, b) => a + (b ?? 0), 0)))), L = 48, T = 14, iw = Math.max(w - L - 6, 10), ih = height - 24 - T, step = iw / Math.max(1, data.length);
  const y = (v: number) => T + ih - (v / max) * ih, x = (i: number) => L + step * (i + 0.5), every = Math.max(1, Math.ceil((data.length * 50) / iw)), tight = step < 46;
  const index = (clientX: number) => { const i = Math.floor((clientX - ref.current!.getBoundingClientRect().left - L) / step); return data[i] ? i : -1; };
  const key = (e: KeyboardEvent) => {
    if (onPick && e.key === 'Enter' && data[at]) onPick(data[at]!);
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); const d = e.key === 'ArrowRight' ? 1 : -1; set((i) => Math.max(0, Math.min(data.length - 1, (i < 0 ? data.length : i) + d))); }
  };
  const points = data.flatMap((d, i) => (d.v[0] == null ? [] : [{ i, x: x(i), y: y(d.v[0]), v: d.v[0] }])), end = points[points.length - 1], here = points.find((p) => p.i === at), d = data[at], bw = Math.min(24, step * 0.62);
  const tip: CSSProperties = x(at) > w / 2 ? { right: w - x(at) + step / 2 + 6 } : { left: x(at) + step / 2 + 6 };
  return (
    <div ref={ref} className={'plot' + (onPick ? ' pick' : '')} style={{ height }} tabIndex={0} role="group" aria-label={`${label}. Use the left and right arrow keys to read values.${onPick ? ' Press Enter to open the orders.' : ''}`} onClick={(e) => { const m = data[index(e.clientX)]; if (m) onPick?.(m); }} onKeyDown={key} onBlur={() => set(-1)} onPointerLeave={() => set(-1)} onPointerMove={(e) => set(index(e.clientX))}>
      {w > 0 && <><svg width={w} height={height} aria-hidden="true">
        {[0, 1, 2, 3, 4].map((i) => { const v = (max * i) / 4; return <g key={i}><line x1={L} x2={w} y1={y(v)} y2={y(v)} stroke={i ? 'var(--grid)' : 'var(--axis)'} /><text x={L - 8} y={y(v) + 4} textAnchor="end">{fmt(v)}</text></g>; })}
        {at >= 0 && <rect x={L + step * at} y={T} width={step} height={ih} fill="var(--hover)" />}
        {line ? <><path d={points.map((p, i) => (i ? 'L' : 'M') + p.x + ' ' + p.y).join('')} fill="none" stroke="var(--s1)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />{end && <><circle cx={end.x} cy={end.y} r={4.5} fill="var(--s1)" stroke="var(--card)" strokeWidth={2} /><text className="val halo" x={end.x} y={end.y - 10} textAnchor="end">{fmt(end.v)}</text></>}{here && <circle cx={here.x} cy={here.y} r={5} fill="var(--s1)" stroke="var(--card)" strokeWidth={2} />}</>
          : data.map((m, i) => { let base = 0; const last = m.v.reduce<number>((a, v, k) => (v ? k : a), 0); return <g key={i}>{m.v.map((v, k) => { if (!v) return null; const y1 = y(base), y0 = y((base += v)), gap = k < last ? 2 : 0, h = Math.max(1, y1 - y0 - gap), r = k === last ? Math.min(4, h) : 0, X = x(i) - bw / 2, t = y0 + gap; return <path key={k} fill={COLORS[k]} d={`M${X} ${t + h}V${t + r}q0 ${-r} ${r} ${-r}H${X + bw - r}q${r} 0 ${r} ${r}V${t + h}z`} />; })}</g>; })}
        {data.map((m, i) => (data.length - 1 - i) % every === 0 && <text key={i} x={i === data.length - 1 && tight ? w : x(i)} y={height - 6} textAnchor={i === data.length - 1 && tight ? 'end' : 'middle'}>{m.l}</text>)}
      </svg>{d && <div className="tip" aria-live="polite" style={tip}><strong>{d.full}</strong>{names.map((n, i) => <span key={n}>{!line && <i style={{ background: COLORS[i] }} />}{n}<b>{d.v[i] == null ? 'No data' : fmt(d.v[i]!)}</b></span>)}</div>}</>}
    </div>
  );
}
export function HBars({ rows, max, unit = '', onPick }: { rows: { l: string; v: number }[]; max?: number; unit?: string; onPick?: (l: string) => void }) {
  const top = max ?? Math.max(1, ...rows.map((r) => r.v));
  return <ul className="hbars">{rows.map((r) => <li key={r.l}>{onPick ? <button type="button" className="lnk" onClick={() => onPick(r.l)}>{r.l}</button> : <span>{r.l}</span>}<div><i style={{ width: (r.v / top) * 100 + '%' }} /><b>{fmtNum(r.v)}{unit}</b></div></li>)}</ul>;
}

/** Turns server results into marks. Weekends without orders are left out of daily charts. */
export function marks(points: TrendPoint[], interval: Interval, value: (p: TrendPoint) => (number | null)[]): Mark[] {
  const today = isoDay(new Date()), kept = interval === 'day' ? points.filter((p) => p.submitted || p.day === today || ![0, 6].includes(weekday(p.day))).slice(-14) : points;
  return kept.map((p) => {
    const end = interval === 'day' ? p.day : interval === 'week' ? shift(p.day, 6) : shift(shift(p.day.slice(0, 8) + '28', 4).slice(0, 8) + '01', -1);
    const month = new Date(p.day + 'T12:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', month: 'long', year: 'numeric' });
    return { l: interval === 'month' ? month.slice(0, 3) : shortDay(p.day), full: interval === 'day' ? longDay(p.day) : interval === 'week' ? 'Week of ' + shortDay(p.day) : month, v: value(p), from: p.day, to: end < today ? end : today };
  });
}
const PARTS = ['Created on first pass', 'Created after review or retry', 'Not completed'];
const WINDOW: Record<Interval, [number, string]> = { day: [21, 'POs submitted per business day'], week: [8, 'POs submitted per week, last 8 weeks'], month: [12, 'POs submitted per month, last 12 months'] };
export function TrendCard({ title = 'Processing trend', months }: { title?: string; months?: boolean }) {
  const [mode, set] = useState<Interval>('day'), { data } = useLive<TrendPoint[]>(`/trend?interval=${mode}&count=${WINDOW[mode][0]}`, 15000);
  const list = marks(data ?? [], mode, (p) => [p.first_pass, p.completed - p.first_pass, p.submitted - p.completed]);
  const options: [string, string][] = [['day', 'Daily'], ['week', 'Weekly'], ...(months ? [['month', 'Monthly'] as [string, string]] : [])];
  return (
    <ChartCard title={title} sub={WINDOW[mode][1]} legend={PARTS} tools={<Seg label="Trend interval" value={mode} onChange={(m) => set(m as Interval)} options={options} />} table={{ head: ['Period', ...PARTS, 'Total'], rows: list.map((m) => [m.full, ...(m.v as number[]), m.v.reduce<number>((a, b) => a + b!, 0)]) }}>
      {data ? <Plot data={list} names={PARTS} label={title} onPick={(m) => openOrders({ per: { k: 'custom', a: m.from, b: m.to } })} /> : <Skeleton rows={4} />}<p className="mut small padx">Select a bar to open its orders.</p>
    </ChartCard>
  );
}
