/** Frame around every page: navigation, header, notifications, messages. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ComponentType, FormEvent } from 'react';
import { api, post, query } from './api';
import { AppContext, DEFAULT_PREFS, RUNNING, errorText, fmtWhen, go, openOrders, range, useApp, useLive, useMedia } from './app';
import type { AppState, AskOptions } from './app';
import { ActivityPage } from './pages/activity';
import { ConfigurationPage } from './pages/configuration';
import { DashboardPage, PerformancePage } from './pages/dashboard';
import { ExceptionsPage } from './pages/exceptions';
import { HelpPage } from './pages/help';
import { OrderPage } from './pages/order';
import { OrdersPage } from './pages/orders';
import { ProfilePage } from './pages/profile';
import { ReportsPage } from './pages/reports';
import { UploadPage } from './pages/upload';
import { UserPage, UsersPage } from './pages/users';
import type { AuthState, Note, Notes, OrderRow, Prefs } from './types';
import { Avatar, Btn, Confirm, Empty, Head, Icon, IconBtn, MenuItem, Pop, Seg } from './ui';
import { Logo } from './logo';

type Entry = { key: string; label: string; icon: string; page: ComponentType; needs?: string };
const nav = (all: boolean): Entry[] => [
  { key: 'dashboard', label: 'Dashboard', icon: 'home', page: DashboardPage },
  { key: 'upload', label: 'Upload POs', icon: 'upload', page: UploadPage },
  { key: 'orders', label: all ? 'All Orders' : 'My Orders', icon: 'list', page: OrdersPage },
  { key: 'exceptions', label: all ? 'All Exceptions' : 'My Exceptions', icon: 'alert', page: ExceptionsPage },
  { key: 'performance', label: all ? 'Performance' : 'My Performance', icon: 'chart', page: PerformancePage },
  { key: 'users', label: 'User Management', icon: 'users', page: UsersPage, needs: 'users.manage' },
  { key: 'reports', label: 'Reports', icon: 'chart', page: ReportsPage, needs: 'reports.view' },
  { key: 'configuration', label: 'Configuration', icon: 'gear', page: ConfigurationPage, needs: 'settings.manage' },
  { key: 'activity', label: 'Activity Log', icon: 'log', page: ActivityPage, needs: 'activity.all' },
  { key: 'notifications', label: 'Notifications', icon: 'bell', page: NotificationsPage },
  { key: 'help', label: 'Help & Guidelines', icon: 'help', page: HelpPage },
  { key: 'profile', label: 'My Profile', icon: 'user', page: ProfilePage },
];

const TONE: Record<string, [string, string]> = { completed: ['good', 'check'], needs_review: ['warn', 'alert'], failed: ['bad', 'x'] };
export function NoteList({ list, after }: { list: Note[]; after?: () => void }) {
  const { refreshNotes } = useApp();
  const open = (n: Note) => {
    after?.();
    if (!n.read) post('/notifications/read', { ids: [n.id] }).then(refreshNotes).catch(() => {});
    if (n.order_id) go((n.kind === 'needs_review' ? 'exceptions-' : 'order-') + n.order_id);
  };
  return <ul className="notes">{list.map((n) => { const [tone, icon] = TONE[n.kind] ?? ['', 'bell']; return <li key={n.id}><button type="button" className={n.read ? '' : 'new'} onClick={() => open(n)}><i className={'dot ' + tone}><Icon n={icon} s={14} /></i><span><b className="brk">{n.text}</b><small>{fmtWhen(n.at)}{n.read ? '' : ', unread'}</small></span></button></li>; })}</ul>;
}
function NotificationsPage() {
  const { notes, refreshNotes } = useApp(), [k, set] = useState('all');
  const list = notes.items.filter((n) => k === 'all' || (k === 'new' ? !n.read : n.kind === k));
  return <><Head title="Notifications" sub={notes.unread ? `${notes.unread} unread` : 'You’re up to date'}><Btn icon="check" disabled={!notes.unread} onClick={() => post('/notifications/read').then(refreshNotes)}>Mark all as read</Btn></Head>
    <div className="xbar"><Seg label="Show" value={k} onChange={set} options={[['all', 'All'], ['new', 'Unread'], ['needs_review', 'Needs review'], ['failed', 'Failed'], ['completed', 'Completed']]} /></div>
    <section className="card">{list.length ? <NoteList list={list} /> : <Empty icon="bell" title="Nothing to show">Results of your POs will show up here.</Empty>}</section></>;
}

function Tray({ running }: { running: number }) {
  if (!running) return null;
  return <Pop role="dialog" label="POs in progress" width={330} button={(p) => <button type="button" className="tray" ref={p.bref} onClick={p.onClick} aria-expanded={p['aria-expanded']}><Icon n="loader" s={16} spin /><b>{running}</b><span>in progress</span></button>}>{(close) => <TrayList close={close} />}</Pop>;
}
function TrayList({ close }: { close: () => void }) {
  const { data } = useLive<{ orders: OrderRow[] }>('/orders' + query({ ...range({ k: '7d' }), limit: 12, status: RUNNING }), 4000);
  return <><ul className="trayl">{data?.orders.map((o) => <li key={o.id}><button type="button" className="lnk brk" onClick={() => { close(); go('order-' + o.id); }}>{o.filename}</button><span className="mut">{o.status.replace('_', ' ')}</span><div className="bar"><i style={{ width: ((RUNNING.indexOf(o.status) + 1) / 7) * 100 + '%' }} /></div></li>)}</ul><button type="button" className="mi" onClick={() => { close(); openOrders({ status: RUNNING, per: { k: '7d' } }); }}>View in orders</button></>;
}
function Search() {
  const [q, set] = useState('');
  return <form className="gsearch" role="search" onSubmit={(e: FormEvent) => { e.preventDefault(); if (q.trim()) openOrders({ q: q.trim(), per: { k: '30d' } }); set(''); }}><Icon n="search" s={16} /><input id="g-q" type="search" aria-label="Search orders from the last 30 days" placeholder="Find a PO, SO or customer" value={q} onChange={(e) => set(e.target.value)} /></form>;
}
const NoAccess = () => <><Head title="You don’t have access to this page" sub="Only an Admin can open it" /><section className="card"><Empty icon="ban" title="Access not allowed" action={<Btn k="primary" onClick={() => go('dashboard')}>Go to dashboard</Btn>}>If you need this page for your work, ask an Admin to change your role.</Empty></section></>;

type Message = { id: number; tone: string; text: string };
const NO_NOTES: Notes = { items: [], unread: 0, to_review: 0, running: 0 };

export function Shell({ state, leave, refreshMe }: { state: AuthState; leave: () => void; refreshMe: () => void }) {
  const me = state.user!, config = state.config!;
  const [prefs, savePrefs] = useState<Prefs>({ ...DEFAULT_PREFS, ...me.preferences }), [toasts, setToasts] = useState<Message[]>([]), [question, setQuestion] = useState<AskOptions | null>(null), [route, setRoute] = useState(location.hash.slice(1));
  const seq = useRef(0), seen = useRef<Set<string> | null>(null), saving = useRef<ReturnType<typeof setTimeout>>(undefined), latest = useRef(prefs);
  latest.current = prefs;
  const toast = useCallback<AppState['toast']>((tone, text) => {
    const id = ++seq.current;
    setToasts((l) => [...l.slice(-3), { id, tone, text }]);
    setTimeout(() => setToasts((l) => l.filter((x) => x.id !== id)), tone === 'bad' ? 9000 : 5000);
  }, []);
  const setPrefs = useCallback((change: Partial<Prefs>) => {
    const next = { ...latest.current, ...change };
    latest.current = next;
    savePrefs(next);
    clearTimeout(saving.current);
    saving.current = setTimeout(() => api('/preferences', { method: 'PUT', json: next }).catch((e) => toast('bad', errorText(e))), 600);
  }, [toast]);
  const live = useLive<Notes>('/notifications', 5000), notes = live.data ?? NO_NOTES, offline = live.error?.code === 'offline';
  const can = useCallback((p: string) => me.permissions.includes(p), [me]);
  const status = useLive<{ processing_paused: boolean }>(can('settings.manage') ? '/settings' : null, 15000);

  useEffect(() => {
    if (!live.data) return;
    const fresh = live.data.items.filter((n) => !n.read && seen.current && !seen.current.has(n.id));
    seen.current = new Set(live.data.items.map((n) => n.id));
    const wanted = fresh.filter((n) => latest.current.toast[n.kind as keyof Prefs['toast']] ?? true);
    if (wanted.length > 3) toast('info', `${wanted.length} new results. See Notifications.`);
    else wanted.forEach((n) => toast(n.kind === 'completed' ? 'good' : n.kind === 'failed' ? 'bad' : 'warn', n.text));
  }, [live.data, toast]);
  useEffect(() => { const f = () => setRoute(location.hash.slice(1)); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f); }, []);
  const system = useMedia('(prefers-color-scheme:dark)'), dark = prefs.theme === 'dark' || (prefs.theme === 'system' && system);
  useEffect(() => { document.documentElement.dataset.mode = dark ? 'dark' : 'light'; return () => { delete document.documentElement.dataset.mode; }; }, [dark]);

  const signOut = useCallback(() => { api('/auth/sign-out', { method: 'POST' }).then(leave, (e) => toast('bad', errorText(e))); }, [leave, toast]);
  const app = useMemo<AppState>(() => ({ me, config, prefs, notes, offline, setPrefs, toast, ask: setQuestion, refreshNotes: () => { void live.reload(); }, refreshMe, signOut, can }), [me, config, prefs, notes, offline, setPrefs, toast, live.reload, refreshMe, signOut, can]);

  const small = useMedia('(max-width:1023px)'), [open, setOpen] = useState(false), content = useRef<HTMLElement>(null), first = useRef(true);
  const entries = nav(can('orders.all')), sub = route.match(/^(order|user|exceptions)-(.+)$/), key = sub ? { order: 'orders', user: 'users', exceptions: 'exceptions' }[sub[1]!]! : route || 'dashboard';
  const entry = entries.find((e) => e.key === key) ?? entries[0]!, blocked = !!entry.needs && !can(entry.needs), wide = small || prefs.nav;
  const page = blocked ? <NoAccess /> : sub?.[1] === 'order' ? <OrderPage id={sub[2]!} /> : sub?.[1] === 'user' ? <UserPage id={sub[2]!} /> : <entry.page />;
  useEffect(() => { setOpen(false); content.current?.scrollTo(0, 0); if (first.current) first.current = false; else content.current?.querySelector('h1')?.focus({ preventScroll: true }); }, [route]);
  useEffect(() => { if (!open) return; const k = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false); addEventListener('keydown', k); return () => removeEventListener('keydown', k); }, [open]);

  return (
    <AppContext value={app}><div className={'shell' + (wide ? '' : ' mini') + (open ? ' navopen' : '')}><a className="skip" href="#main" onClick={(e) => { e.preventDefault(); content.current?.focus(); }}>Skip to content</a>
      {small && open && <div className="shade" onClick={() => setOpen(false)} />}
      <nav className="side" aria-label="Main" inert={small && !open}><div className="top"><Logo mark={!wide} /></div><ul>{entries.filter((e) => !e.needs || can(e.needs)).map((e) => <li key={e.key}><a href={'#' + e.key} aria-current={e === entry && !blocked ? 'page' : undefined} title={wide ? undefined : e.label} onClick={() => setOpen(false)}><Icon n={e.icon} s={19} /><span>{e.label}</span>{e.key === 'exceptions' && notes.to_review > 0 && <b className="cnt" aria-label={notes.to_review + ' open'}>{notes.to_review}</b>}</a></li>)}</ul>
        {!small && <button type="button" className="fold" onClick={() => setPrefs({ nav: !prefs.nav })} aria-label={wide ? 'Collapse sidebar' : 'Expand sidebar'}><Icon n={wide ? 'left' : 'right'} /><span>Collapse</span></button>}</nav>
      <div className="body"><header className="bar-top">{small && <IconBtn icon="menu" label="Open menu" onClick={() => setOpen(true)} />}<Search /><span className="grow" /><Tray running={notes.running} />
        <Pop role="dialog" label="Notifications" width={360} button={(p) => <IconBtn icon="bell" label={notes.unread ? `Notifications, ${notes.unread} unread` : 'Notifications'} badge={notes.unread} {...p} />}>{(close) => <><div className="nhead"><b>Notifications</b>{notes.unread > 0 && <button type="button" className="lnk" onClick={() => post('/notifications/read').then(app.refreshNotes)}>Mark all as read</button>}</div>{notes.items.length ? <NoteList list={notes.items.slice(0, 7)} after={close} /> : <p className="mut pad">No notifications yet.</p>}<button type="button" className="mi" onClick={() => { close(); go('notifications'); }}>View all notifications</button></>}</Pop>
        <IconBtn icon={dark ? 'sun' : 'moon'} label={dark ? 'Use light mode' : 'Use dark mode'} className="tmode" onClick={() => setPrefs({ theme: dark ? 'light' : 'dark' })} />
        <Pop label="Account" button={(p) => <button type="button" className="acct" ref={p.bref} onClick={p.onClick} aria-expanded={p['aria-expanded']} aria-label={'Account: ' + me.full_name}><Avatar p={me} /><span><b>{me.full_name}</b><small>{me.role_label}</small></span></button>}>{(close) => <><MenuItem icon="user" close={close} onPick={() => go('profile')}>My Profile</MenuItem><MenuItem icon="out" close={close} onPick={signOut}>Sign out</MenuItem></>}</Pop></header>
        {offline && <div className="offline" role="alert"><Icon n="wifi" /><span>Can’t reach the server. POs you already submitted keep processing.</span><Btn k="sm" onClick={() => live.reload()}>Try again</Btn></div>}
        {status.data?.processing_paused && <div className="offline hold" role="status"><Icon n="alert" /><span>Processing is stopped. New POs wait in the queue.</span><Btn k="sm" onClick={() => go('configuration')}>Manage</Btn></div>}
        <main className="content" ref={content} tabIndex={-1} id="main"><div className="page" key={sub?.[1] === 'exceptions' ? 'exceptions' : route}>{page}<p className="foot">{config.simulated ? 'Business Central is simulated in this version. No live Sales Orders are created.' : 'Connected to a Business Central Sandbox. No live Sales Orders are created.'}</p></div></main></div>
      {question && <Confirm a={question} close={() => setQuestion(null)} />}
      <div className="toasts" role="status" aria-live="polite">{toasts.map((t) => <div key={t.id} className={'toast ' + t.tone}><Icon n={t.tone === 'good' ? 'check' : t.tone === 'info' ? 'bell' : 'alert'} /><span>{t.text}</span><button type="button" aria-label="Dismiss" onClick={() => setToasts((l) => l.filter((x) => x.id !== t.id))}><Icon n="x" s={14} /></button></div>)}</div>
    </div></AppContext>
  );
}
