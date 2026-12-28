/** Shared state and helpers: the signed-in person, preferences, messages, dates and live data. */
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ApiError, api } from './api';
import type { Account, Config, Me, Notes, OrderFilters, Period, Prefs } from './types';

export type AskOptions = { title: string; body: ReactNode; yes: string; no?: string; danger?: boolean; go: () => void | Promise<void> };
export type AppState = {
  me: Me; config: Config; prefs: Prefs; notes: Notes; offline: boolean;
  setPrefs: (p: Partial<Prefs>) => void; toast: (tone: 'good' | 'bad' | 'warn' | 'info', text: string) => void;
  ask: (o: AskOptions) => void; refreshNotes: () => void; refreshMe: () => void; signOut: () => void; can: (permission: string) => boolean;
};
export const AppContext = createContext<AppState | null>(null);
export const useApp = () => useContext(AppContext)!;

export const DEFAULT_PREFS: Prefs = {
  theme: 'system', nav: true, density: 'compact', pageSize: 25, hide: [], views: [], dflt: null, users: 'cards',
  toast: { completed: true, needs_review: true, failed: true },
};
export const go = (page: string) => { location.hash = page; };
export const errorText = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong. Try again.');

/** Load data and keep it fresh. Repeat loads are marked as background, so they don't keep a session alive. */
export function useLive<T>(path: string | null, every = 0) {
  const [data, setData] = useState<T | null>(null), [error, setError] = useState<ApiError | null>(null), turn = useRef(0);
  const load = useCallback(async (background = false) => {
    if (!path) return;
    const mine = ++turn.current;
    try {
      const next = await api<T>(path, { background });
      if (mine === turn.current) { setData(next); setError(null); }
    } catch (e) {
      if (mine === turn.current) setError(e as ApiError);
    }
  }, [path]);
  useEffect(() => {
    setError(null);
    load();
    if (!every) return;
    const t = setInterval(() => { if (!document.hidden) load(true); }, every);
    return () => clearInterval(t);
  }, [load, every]);
  useEffect(() => () => { turn.current++; }, []);
  return { data, error, reload: load };
}

/** Run an action once at a time, and show what went wrong. */
export function useAction() {
  const { toast } = useApp(), [busy, setBusy] = useState(false), running = useRef(false);
  const run = useCallback(async (work: () => Promise<void>, onError?: (e: ApiError) => boolean) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    try { await work(); } catch (e) {
      if (!(e instanceof ApiError && onError?.(e))) toast('bad', errorText(e));
    } finally { running.current = false; setBusy(false); }
  }, [toast]);
  return { busy, run };
}

export function useMedia(q: string) {
  const [v, set] = useState(() => matchMedia(q).matches);
  useEffect(() => { const m = matchMedia(q), f = () => set(m.matches); f(); m.addEventListener('change', f); return () => m.removeEventListener('change', f); }, [q]);
  return v;
}

/* ---- Statuses ---- */
export const STATUS: Record<string, { label: string; tone: string; icon: string; help: string }> = {
  submitted: { label: 'Submitted', tone: 'idle', icon: 'inbox', help: 'The PO was received and saved. It has a submission ID.' },
  queued: { label: 'Queued', tone: 'idle', icon: 'clock', help: 'Waiting for a free processing slot. Higher priorities go first.' },
  processing: { label: 'Processing', tone: 'run', icon: 'loader', help: 'Work has started on this PO.' },
  extracting: { label: 'Extracting', tone: 'run', icon: 'loader', help: 'Text, tables and quantities are being read from the document.' },
  validating: { label: 'Validating', tone: 'run', icon: 'loader', help: 'Customer, items, variants and prices are being checked against Business Central.' },
  needs_review: { label: 'Needs Review', tone: 'warn', icon: 'alert', help: 'Something needs your decision before a Sales Order can be created.' },
  creating_so: { label: 'Creating SO', tone: 'run', icon: 'loader', help: 'The Sales Order is being created. It can no longer be cancelled here.' },
  completed: { label: 'Completed', tone: 'good', icon: 'check', help: 'The Sales Order exists in Business Central with status Open.' },
  failed: { label: 'Failed', tone: 'bad', icon: 'x', help: 'Processing stopped. Temporary problems can be retried.' },
  duplicate: { label: 'Duplicate', tone: 'mute', icon: 'copy', help: 'Confirmed as a repeat of a PO already processed. No Sales Order was created.' },
  cancelled: { label: 'Cancelled', tone: 'mute', icon: 'ban', help: 'Stopped by an employee before a Sales Order was created.' },
};
export const STATUS_KEYS = Object.keys(STATUS);
export const RUNNING = ['submitted', 'queued', 'processing', 'extracting', 'validating', 'creating_so'];
export const PRIORITIES = ['Regular', 'Urgent', 'Super Urgent'];
export const VENDORS = ['IID', 'USPP', 'XBRANDS', 'China', 'Mango'];

/* ---- Dates and numbers. Days follow the business time zone, like the server's reports. ---- */
const p2 = (n: number) => String(n).padStart(2, '0');
let zone: string | undefined;
export const setZone = (z: string) => { zone = z; };
type When = string | Date;
const show = (t: When, o: Intl.DateTimeFormatOptions) => new Date(t).toLocaleString('en-US', { timeZone: zone, ...o });
/** YYYY-MM-DD in the business time zone. */
export const isoDay = (d: When) => new Date(d).toLocaleDateString('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' });
export const shift = (day: string, days: number) => { const d = new Date(day + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); };
const back = (days: number) => shift(isoDay(new Date()), -days);
export const hourNow = () => +show(new Date(), { hour: 'numeric', hourCycle: 'h23' });
export const fmtTime = (t: When) => show(t, { hour: 'numeric', minute: '2-digit' });
export const fmtDay = (t: When) => show(t, { month: 'short', day: 'numeric' });
export const fmtFull = (t: When) => show(t, { month: 'short', day: 'numeric', year: 'numeric' }) + ', ' + fmtTime(t);
export const fmtDate = (day: string) => new Date(day + 'T12:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' });
export const longDay = (day: string) => new Date(day + 'T12:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric' });
export const shortDay = (day: string) => new Date(day + 'T12:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' });
export const weekday = (day: string) => new Date(day + 'T12:00:00Z').getUTCDay();
export const calm = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
export const fmtWhen = (t: When) => (isoDay(t) === isoDay(new Date()) ? fmtTime(t) : fmtDay(t) + ', ' + fmtTime(t));
export const dayName = (t: When) => (isoDay(t) === isoDay(new Date()) ? 'Today' : isoDay(t) === back(1) ? 'Yesterday' : fmtDay(t));
export const fmtDur = (ms: number | null) => { if (ms == null) return '–'; const s = Math.max(0, Math.round(ms / 1000)); return s < 60 ? s + 's' : s < 3600 ? `${Math.floor(s / 60)}m ${p2(s % 60)}s` : `${Math.floor(s / 3600)}h ${p2(Math.floor((s % 3600) / 60))}m`; };
export const fmtMoney = (v: number | null) => (v == null ? '–' : Number(v).toLocaleString('en-US', { style: 'currency', currency: 'USD' }));
export const fmtNum = (v: number) => Number(v).toLocaleString('en-US');
export const fmtPct = (v: number | null) => (v == null ? '–' : (v * 100).toFixed(1).replace(/\.0$/, '') + '%');
export const fmtSize = (b: number) => (b < 1048576 ? Math.max(1, Math.round(b / 1024)) + ' KB' : (b / 1048576).toFixed(1) + ' MB');
export const plural = (n: number, one: string, many = one + 's') => `${fmtNum(n)} ${n === 1 ? one : many}`;

/** Earlier than any order. Also the start of "All dates". */
export const FIRST_DAY = '2020-01-01';
export const PERIODS: [string, string][] = [['today', 'Today'], ['yesterday', 'Yesterday'], ['7d', 'Last 7 days'], ['30d', 'Last 30 days'], ['month', 'This month'], ['lastmonth', 'Last month'], ['custom', 'Choose dates']];
export function range(p: Period): { start: string; end: string } {
  const today = isoDay(new Date()), first = today.slice(0, 8) + '01';
  switch (p.k) {
    case 'yesterday': return { start: back(1), end: back(1) };
    case '7d': return { start: back(6), end: today };
    case '30d': return { start: back(29), end: today };
    case 'month': return { start: first, end: today };
    case 'lastmonth': return { start: shift(first, -1).slice(0, 8) + '01', end: shift(first, -1) };
    case 'all': return { start: FIRST_DAY, end: today };
    case 'custom': return { start: p.a || FIRST_DAY, end: p.b || today };
    default: return { start: today, end: today };
  }
}

/** A period in words, to follow "POs submitted". */
export const periodName = (p: Period) => {
  if (p.k !== 'custom') return p.k === 'all' ? 'all dates' : PERIODS.find((x) => x[0] === p.k)![1].toLowerCase();
  const { start, end } = range(p);
  const name = (day: string) => (day.slice(0, 4) === isoDay(new Date()).slice(0, 4) ? shortDay(day) : fmtDate(day));
  return start === end ? name(start) : `${p.a ? name(start) : 'start'} to ${name(end)}`;
};

/** Choices for a person filter. Deleted accounts stay, so their history can still be found. */
export const personOptions = (d: { users: Account[]; deleted: Account[] } | null): [string, string][] => [['', 'Everyone'], ...[...(d?.users ?? []).map((u): [string, string] => [u.id, u.full_name]), ...(d?.deleted ?? []).map((u): [string, string] => [u.id, u.full_name + ' (deleted)'])].sort((a, b) => a[1].localeCompare(b[1]))];

export const deviceName = (a: string | null) => {
  if (!a) return 'Unknown device';
  const b = /Edg\//.test(a) ? 'Edge' : /Firefox\//.test(a) ? 'Firefox' : /Chrome\//.test(a) ? 'Chrome' : /Safari\//.test(a) ? 'Safari' : 'Browser';
  return b + ' on ' + (/iPhone|iPad/.test(a) ? 'iPhone or iPad' : /Android/.test(a) ? 'Android' : /Mac/.test(a) ? 'Mac' : /Windows/.test(a) ? 'Windows' : 'Linux');
};
export const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
/** Filters for the orders page, handed over by another page. */
export const EMPTY_FILTERS: OrderFilters = { per: { k: 'today' }, q: '', status: [], vendor: [], priority: [], source: '', customer: '', po: '', so: '', batch: '', who: '' };
let handed: OrderFilters | null = null;
export const openOrders = (f: Partial<OrderFilters>) => { handed = { ...EMPTY_FILTERS, ...f }; if (location.hash === '#orders') dispatchEvent(new Event('orderfilters')); else go('orders'); };
export const takeFilters = () => { const f = handed; handed = null; return f; };
