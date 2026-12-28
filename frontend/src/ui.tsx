/** Shared interface parts, ported from the approved prototype. */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { ButtonHTMLAttributes, ReactNode, Ref } from 'react';
import { createPortal } from 'react-dom';
import { FIRST_DAY, PERIODS, PRIORITIES, STATUS, calm, fmtDate, fmtNum, isoDay, range, shift } from './app';
import type { AskOptions } from './app';
import type { Period, Person } from './types';

const PATHS: Record<string, string> = {
  home: 'M3 11l9-8 9 8v10h-6v-6H9v6H3z', upload: 'M12 16V4m0 0L7 9m5-5l5 5M4 16v4h16v-4', list: 'M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01',
  alert: 'M12 9v4m0 4h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z', chart: 'M4 20V10m6 10V4m6 16v-7m5 7H2', bell: 'M6 9a6 6 0 1112 0c0 6 3 7 3 7H3s3-1 3-7m4 11a2 2 0 004 0',
  help: 'M12 21a9 9 0 100-18 9 9 0 000 18zm-2.5-11.5a2.5 2.5 0 114 2c-1 .7-1.5 1-1.5 2m0 3h.01', user: 'M4 21a8 8 0 0116 0M12 11a4 4 0 100-8 4 4 0 000 8z', users: 'M2 20a7 7 0 0114 0M9 11a4 4 0 100-8 4 4 0 000 8zm7-7.5a4 4 0 010 7M18 14a7 7 0 014 6',
  menu: 'M4 6h16M4 12h16M4 18h16', x: 'M6 6l12 12M18 6L6 18', check: 'M5 12.5l4.5 4.5L19 7.5', clock: 'M12 7v5l3 2m6-2a9 9 0 11-18 0 9 9 0 0118 0z', loader: 'M12 3a9 9 0 109 9', inbox: 'M3 13l3-8h12l3 8v6H3zm0 0h5l1.5 3h5L16 13h5',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1', ban: 'M5.6 5.6l12.8 12.8M21 12a9 9 0 11-18 0 9 9 0 0118 0z', search: 'M16.5 16.5L21 21m-3-10a7 7 0 11-14 0 7 7 0 0114 0z', sun: 'M12 17a5 5 0 100-10 5 5 0 000 10zm0-15v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4l1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M20 14.5A8.5 8.5 0 119.5 4 7 7 0 0020 14.5z', left: 'M15 5l-7 7 7 7', right: 'M9 5l7 7-7 7', down: 'M5 9l7 7 7-7', dots: 'M12 5.5h.01M12 12h.01M12 18.5h.01', file: 'M6 2h8l5 5v15H6zM14 2v5h5', eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zm10 3a3 3 0 100-6 3 3 0 000 6z',
  trash: 'M4 7h16M9 7V4h6v3m-9 0l1 14h10l1-14', edit: 'M4 20h4L19 9l-4-4L4 16z', retry: 'M4 12a8 8 0 0113.7-5.7L20 8M20 3v5h-5m5 4a8 8 0 01-13.7 5.7L4 16m0 5v-5h5', link: 'M14 4h6v6m0-6L10 14M18 14v6H4V6h6', columns: 'M3 4h18v16H3zM9 4v16m6-16v16', filter: 'M3 5h18l-7 8v6l-4 2v-8z', save: 'M6 3h12v18l-6-5-6 5z',
  download: 'M12 4v12m0 0l-5-5m5 5l5-5M4 20h16', gear: 'M12 15a3 3 0 100-6 3 3 0 000 6zm8-3l2-1-2-4-2 1-2-1V5h-4v3L8 9 6 8l-2 4 2 1v2l-2 1 2 4 2-1 2 1v2h4v-2l2-1 2 1 2-4-2-1z', log: 'M5 3h14v18H5zm4 5h6m-6 4h6m-6 4h3', out: 'M10 4H4v16h6m5-4l4-4-4-4m4 4H9', shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z', swap: 'M4 8h15m0 0l-4-4m4 4M20 16H5m0 0l4 4m-4-4l4-4', wifi: 'M3 3l18 18M8.5 16.5a5 5 0 017 0M5 13a10 10 0 015-2.7M12 20h.01M2 9a15 15 0 015-3m4-.9A15 15 0 0122 9'
};

export const Icon = ({ n, s = 18, spin }: { n: string; s?: number; spin?: boolean }) => (
  <svg className={'ic' + (spin ? ' spin' : '')} width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={n === 'dots' ? 3 : 1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={PATHS[n]} /></svg>
);

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { bref?: Ref<HTMLButtonElement> };
export const Btn = ({ k = '', icon, children, bref, type = 'button', ...p }: ButtonProps & { k?: string; icon?: string }) => (
  <button type={type} ref={bref} {...p} className={'btn ' + k}>{icon && <Icon n={icon} s={16} />}{children}</button>
);
export const IconBtn = ({ icon, label, badge, className = '', bref, ...p }: ButtonProps & { icon: string; label: string; badge?: number }) => (
  <button type="button" ref={bref} {...p} className={'ibtn ' + className} aria-label={label} title={label}><Icon n={icon} />{badge ? <b className="cnt">{badge > 99 ? '99+' : badge}</b> : null}</button>
);
export const Pill = ({ s }: { s: string }) => { const x = STATUS[s]!; return <span className={'pill ' + x.tone}><Icon n={x.icon} s={13} spin={x.tone === 'run'} />{x.label}</span>; };
export const Prio = ({ p }: { p: number }) => <span className={'prio p' + p}>{PRIORITIES[p]}</span>;
export const Empty = ({ icon = 'inbox', title, children, action }: { icon?: string; title: string; children?: ReactNode; action?: ReactNode }) => <div className="empty"><Icon n={icon} s={30} /><h3>{title}</h3><p>{children}</p>{action}</div>;
export const Notice = ({ tone = 'info', children, action }: { tone?: 'info' | 'warn' | 'bad' | 'good'; children: ReactNode; action?: ReactNode }) => <div className={'notice ' + tone} role={tone === 'bad' ? 'alert' : 'note'}><Icon n={tone === 'info' ? 'help' : tone === 'good' ? 'check' : 'alert'} /><div>{children}</div>{action}</div>;
export const Skeleton = ({ rows = 8 }: { rows?: number }) => <div className="skel" role="status" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <i key={i} style={{ width: 96 - ((i * 13) % 34) + '%' }} />)}</div>;
export const Head = ({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) => <div className="phead"><div><h1 tabIndex={-1}>{title}</h1><p>{sub}</p></div><div className="row">{children}</div></div>;
type StatProps = { l: string; v: ReactNode; tip?: string; act?: () => void; on?: boolean; d?: { text: string; tone: string } | null };
export const Stat = ({ l, v, tip, act, on, d }: StatProps) => {
  const body = <><span>{l}</span><b>{v}</b>{d && <small className={d.tone}>{d.text}</small>}</>;
  return act ? <button type="button" className="stat" title={tip} aria-pressed={on} onClick={act}>{body}</button> : <div className="stat" title={tip}>{body}</div>;
};
export const Facts = ({ rows, kind = '' }: { rows: [string, ReactNode][]; kind?: string }) => <dl className={'facts ' + kind}>{rows.map(([l, v]) => <div key={l}><dt>{l}</dt><dd>{v}</dd></div>)}</dl>;
export const HUES: [string, string][] = [['Navy', '#14376b'], ['Blue', '#1f5fb8'], ['Teal', '#0b6e5f'], ['Plum', '#7a3b78'], ['Rust', '#a5451f'], ['Slate', '#4a5568']];
/** The chosen color, or one that stays the same for this person. */
export const hueOf = (p: Person) => HUES[p.color ?? parseInt(p.id.slice(-4), 16) % HUES.length]![1];
export const Avatar = ({ p, size = '' }: { p: Person; size?: '' | 'mid' | 'huge' }) => (
  <span className={('av ' + size).trim()} style={{ background: hueOf(p) }} aria-hidden="true">{p.photo ? <img src={`/api/v1/users/${p.id}/photo?v=${p.photo}`} alt="" /> : p.full_name.split(/\s+/).filter(Boolean).map((x) => x[0]).slice(0, 2).join('').toUpperCase()}</span>
);
/** A number that counts to its new value. */
export function Roll({ n, f = (x) => fmtNum(Math.round(x)) }: { n: number | null; f?: (n: number) => string }) {
  const [v, set] = useState(() => (calm() || n == null ? n : 0)), at = useRef(v);
  useEffect(() => {
    const from = at.current;
    if (n == null || from == null || from === n || calm()) { at.current = n; set(n); return; }
    const t0 = performance.now();
    let id = 0;
    const step = (t: number) => { const k = Math.min(1, Math.max(0, (t - t0) / 450)); at.current = k < 1 ? from + (n - from) * (1 - (1 - k) ** 3) : n; set(at.current); if (k < 1) id = requestAnimationFrame(step); };
    id = requestAnimationFrame(step);
    const end = setTimeout(() => { cancelAnimationFrame(id); at.current = n; set(n); }, 600);
    return () => { cancelAnimationFrame(id); clearTimeout(end); };
  }, [n]);
  return <>{v == null ? '–' : f(v)}</>;
}

/** Loading and error states for a page section. */
export const Loaded = ({ data, error, retry, rows, children }: { data: unknown; error: Error | null; retry: () => void; rows?: number; children: ReactNode }) =>
  data ? <>{children}</> : <section className="card">{error ? <Empty icon="alert" title="This couldn’t be loaded" action={<Btn onClick={retry}>Try again</Btn>}>{error.message}</Empty> : <Skeleton rows={rows} />}</section>;

/** Native dialog: it traps focus, closes on Escape and returns focus. */
export function Dialog({ title, onClose, children, foot, wide }: { title: string; onClose: () => void; children: ReactNode; foot?: ReactNode; wide?: boolean }) {
  const r = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const last = document.activeElement as HTMLElement | null;
    if (!r.current!.open) r.current!.showModal();
    return () => { if (last?.isConnected) last.focus(); };
  }, []);
  return (
    <dialog ref={r} className={'dlg' + (wide ? ' wide' : '')} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <div className="dbox"><header><h2>{title}</h2><IconBtn icon="x" label="Close" onClick={onClose} /></header><div className="dbody">{children}</div>{foot && <footer>{foot}</footer>}</div>
    </dialog>
  );
}
export const Confirm = ({ a, close }: { a: AskOptions; close: () => void }) => (
  <Dialog title={a.title} onClose={close} foot={<><Btn onClick={close}>{a.no ?? 'Go back'}</Btn><Btn k={a.danger ? 'danger' : 'primary'} onClick={() => { close(); void a.go(); }}>{a.yes}</Btn></>}>{a.body}</Dialog>
);

type Trigger = { bref: Ref<HTMLButtonElement>; onClick: () => void; 'aria-expanded': boolean; 'aria-haspopup': 'menu' | 'dialog' };
/** A button with a floating panel, drawn at page level so tables can't clip it. */
export function Pop({ button, children, label, role = 'menu', width = 220 }: { button: (p: Trigger) => ReactNode; children: (close: () => void) => ReactNode; label: string; role?: 'menu' | 'dialog'; width?: number }) {
  const [at, set] = useState<React.CSSProperties | null>(null), b = useRef<HTMLButtonElement>(null), p = useRef<HTMLDivElement>(null);
  const close = useCallback(() => set(null), []);
  const open = () => {
    if (at) return close();
    const r = b.current!.getBoundingClientRect(), w = Math.min(width, innerWidth - 16), up = r.bottom > innerHeight * 0.62;
    set({ left: Math.max(8, Math.min(r.right - w, innerWidth - w - 8)), width: w, ...(up ? { bottom: innerHeight - r.top + 4, maxHeight: r.top - 12 } : { top: r.bottom + 4, maxHeight: innerHeight - r.bottom - 12 }) });
  };
  useEffect(() => {
    if (!at) return;
    p.current!.querySelector<HTMLElement>('button,input,select,a')?.focus({ preventScroll: true });
    const down = (e: PointerEvent) => { const t = e.target as Node; if (!p.current?.contains(t) && !b.current?.contains(t)) close(); };
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(); b.current?.focus(); }
      if (role === 'menu' && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        const items = [...p.current!.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')], i = items.indexOf(document.activeElement as HTMLButtonElement);
        items[(i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus();
      }
    };
    const scroll = (e: Event) => { if (!p.current?.contains(e.target as Node)) close(); };
    addEventListener('pointerdown', down); addEventListener('keydown', key); addEventListener('scroll', scroll, true); addEventListener('resize', close);
    return () => { removeEventListener('pointerdown', down); removeEventListener('keydown', key); removeEventListener('scroll', scroll, true); removeEventListener('resize', close); };
  }, [at, close, role]);
  return <>{button({ bref: b, onClick: open, 'aria-expanded': !!at, 'aria-haspopup': role })}{at && createPortal(<div ref={p} className="pop" style={at} role={role} aria-label={label}>{children(close)}</div>, document.body)}</>;
}
export const MenuItem = ({ icon, children, onPick, close, danger, disabled }: { icon?: string; children: ReactNode; onPick: () => void; close?: () => void; danger?: boolean; disabled?: boolean }) => (
  <button type="button" role="menuitem" className={'mi' + (danger ? ' danger' : '')} disabled={disabled} onClick={() => { close?.(); onPick(); }}>{icon && <Icon n={icon} s={16} />}<span>{children}</span></button>
);

export const Field = ({ label, id, children, err, hint, className = '' }: { label: string; id: string; children: ReactNode; err?: string | false; hint?: string; className?: string }) => (
  <div className={`field ${className}${err ? ' err' : ''}`}><label htmlFor={id}>{label}</label>{children}{err ? <small id={id + '-e'} className="em" role="alert">{err}</small> : hint && <small id={id + '-e'}>{hint}</small>}</div>
);
type TextProps = Omit<React.InputHTMLAttributes<HTMLInputElement>, 'onChange'> & { label: string; id: string; value: string | number; onChange: (v: string) => void; err?: string | false; hint?: string; className?: string };
export const TextField = ({ label, id, value, onChange, err, hint, className, ...p }: TextProps) => (
  <Field label={label} id={id} err={err} hint={hint} className={className}><input id={id} autoComplete="off" value={value} aria-invalid={!!err} aria-describedby={err || hint ? id + '-e' : undefined} {...p} onChange={(e) => onChange(e.target.value)} /></Field>
);
export const Select = ({ label, id, value, onChange, options, disabled, hint }: { label: string; id: string; value: string | number; onChange: (v: string) => void; options: (string | [string | number, string])[]; disabled?: boolean; hint?: string }) => (
  <Field label={label} id={id} hint={hint}><select id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>{options.map((o) => { const [v, l] = Array.isArray(o) ? o : [o, o]; return <option key={v} value={v}>{l}</option>; })}</select></Field>
);
export const Seg = ({ label, options, value, onChange }: { label: string; options: [string, string][]; value: string; onChange: (v: string) => void }) => (
  <div className="seg" role="group" aria-label={label}>{options.map(([v, l]) => <button type="button" key={v} aria-pressed={v === value} onClick={() => onChange(v)}>{l}</button>)}</div>
);
export function MultiPick({ label, options, value, onChange, id }: { label: string; options: [string, string][]; value: string[]; onChange: (v: string[]) => void; id: string }) {
  const text = !value.length ? 'All' : value.length === 1 ? options.find((o) => o[0] === value[0])?.[1] : value.length + ' selected';
  return (
    <div className="field"><span id={id + '-l'}>{label}</span>
      <Pop role="dialog" label={label} button={(p) => <button type="button" ref={p.bref} className={'sel' + (value.length ? ' set' : '')} aria-labelledby={`${id}-l ${id}`} id={id} onClick={p.onClick} aria-expanded={p['aria-expanded']}><span>{text}</span><Icon n="down" s={14} /></button>}>
        {() => <><div className="checks">{options.map(([k, l]) => <label key={k}><input type="checkbox" checked={value.includes(k)} onChange={() => onChange(value.includes(k) ? value.filter((x) => x !== k) : [...value, k])} />{l}</label>)}</div>{value.length > 0 && <button type="button" className="mi" onClick={() => onChange([])}>Clear</button>}</>}
      </Pop></div>
  );
}
/**
 * Quick periods plus From and To dates. With `dates` the two dates always show, and changing one makes a custom range.
 * Half-typed or impossible dates stay here with a message, so the page keeps showing the last valid range.
 */
export function PeriodPick({ value, onChange, id, dates, all }: { value: Period; onChange: (p: Period) => void; id: string; dates?: boolean; all?: boolean }) {
  const today = isoDay(new Date()), own = value.k === 'custom', now = range(value);
  const a = own ? (value.a ?? '') : value.k === 'all' ? '' : now.start, b = own ? (value.b ?? '') : now.end;
  const [draft, setDraft] = useState<{ a: string; b: string } | null>(null), d = draft ?? { a, b };
  useEffect(() => setDraft(null), [value.k, value.a, value.b]);
  const outside = (x: string) => !!x && (x < FIRST_DAY || x > today), problem = (x: string) => (outside(x) ? `Use a date from ${fmtDate(FIRST_DAY)} to today` : '');
  const put = (p: Partial<{ a: string; b: string }>) => { const n = { ...d, ...p }; if (outside(n.a) || outside(n.b) || (n.a && n.b && n.a > n.b)) setDraft(n); else { setDraft(null); onChange({ k: 'custom', ...n }); } };
  const order = !!d.a && !!d.b && d.a > d.b && !outside(d.a) && !outside(d.b) ? 'Must be before the end date' : '';
  return (
    <><Select label="Date" id={id} value={value.k} onChange={(k) => { setDraft(null); onChange(k === 'custom' ? { k, a: a || shift(today, -13), b: b || today } : { k }); }} options={all ? [['all', 'All dates'], ...PERIODS] : PERIODS} />
      {(own || dates) && <><TextField label="From" id={id + '-a'} type="date" min={FIRST_DAY} max={today} value={d.a} err={problem(d.a) || order} onChange={(x) => put({ a: x })} /><TextField label="To" id={id + '-b'} type="date" min={FIRST_DAY} max={today} value={d.b} err={problem(d.b)} onChange={(x) => put({ b: x })} /></>}</>
  );
}
export async function copyText(text: string, done: () => void, failed: () => void) {
  try { await navigator.clipboard.writeText(text); done(); } catch { failed(); }
}
