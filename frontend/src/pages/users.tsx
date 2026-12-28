/** User Management: accounts, bulk import, temporary passwords and sessions. */
import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ApiError, api, post, query, saveFile } from '../api';
import { deviceName, fmtDay, fmtFull, fmtWhen, go, plural, useAction, useApp, useLive, useMedia } from '../app';
import type { Account, Session } from '../types';
import { Avatar, Btn, Dialog, Empty, Facts, Field, Head, Icon, IconBtn, Loaded, MenuItem, Notice, Pop, Seg, Select, Stat, TextField, copyText } from '../ui';
import { Overview, ProfileHero, UserCards, rateOf, useProfile } from '../profile';
import { PersonHistory } from './activity';
import { PerformancePage } from './dashboard';

type Role = { key: string; label: string; assignable: boolean };
type List = { users: Account[]; deleted: Account[]; roles: Role[] };
type State = 'active' | 'pending' | 'change' | 'locked' | 'deactivated' | 'deleted';
/** The server enforces this too. An Admin can view a Master Admin but not change one. */
const MASTER = 'master_admin', PROTECTED = 'Only another Master Admin can change this account.';
const ABOUT: Record<string, string> = { employee: 'Sees only their own submissions, orders, exceptions and performance', admin: 'Sees and manages everything, except Master Admin accounts', master_admin: 'Full control, including Admins, other Master Admins and restoring deleted accounts' };
const STATES: Record<State, [string, string, string, string]> = {
  active: ['Active', 'good', 'check', 'Can sign in'], pending: ['Pending', 'run', 'clock', 'Hasn’t finished the first sign-in'], change: ['Password change due', 'run', 'clock', 'Must choose a new password at the next sign-in'],
  locked: ['Locked', 'warn', 'alert', 'Can’t sign in until the lock ends or an admin unlocks the account'], deactivated: ['Deactivated', '', 'ban', 'Can’t sign in for now. Orders and history are kept.'], deleted: ['Deleted', '', 'trash', 'Closed for good. Orders and history are kept.'],
};
const stateOf = (u: Account): State => (u.status === 'active' && u.must_change_password ? 'change' : u.status);
const UserPill = ({ u }: { u: Account }) => { const [label, tone, icon] = STATES[stateOf(u)]; return <span className={'pill ' + tone}><Icon n={icon} s={13} />{label}</span>; };
const suggest = (n: string) => n.trim().toLowerCase().normalize('NFD').replace(/[^a-z0-9 ]/g, '').split(/\s+/).filter(Boolean).join('.').slice(0, 30);

type Open = { form?: Account | null; temp?: { user: Account; password: string; first: boolean }; import?: boolean; remove?: Account } | null;
type Act = { k: string; l: string; icon: string; off?: boolean; danger?: boolean; go: () => void };

function useUserActions(changed: () => void, open: (o: Open) => void) {
  const { me, can, ask, toast } = useApp(), { run } = useAction();
  return (u: Account): Act[] => {
    if (u.role === MASTER && !can('master_admins.manage')) return [];
    const self = u.id === me.id, name = u.full_name, first = !u.has_password || u.status === 'pending';
    const send = (path: string, message: string) => () => run(async () => { await post(`/users/${u.id}/${path}`); toast('good', message); changed(); });
    const issue = () => run(async () => { const r = await post<{ user: Account; temporary_password: string }>(`/users/${u.id}/temporary-password`); open({ temp: { user: r.user, password: r.temporary_password, first } }); changed(); });
    if (u.status === 'deleted') return can('users.restore') ? [{ k: 'restore', l: 'Restore account', icon: 'retry', go: () => ask({ title: `Restore the account of ${name}?`, yes: 'Restore account', body: <p>The account becomes Pending. Issue a new temporary password, and {name} sets up the authenticator app again.</p>, go: send('restore', name + ' was restored. Issue a temporary password next.') }) }] : [];
    return [
      { k: 'edit', l: 'Edit details and role', icon: 'edit', go: () => open({ form: u }) },
      { k: 'reset', l: first ? 'Issue temporary password' : 'Reset password', icon: 'retry', off: self || u.status === 'deactivated', go: () => ask({ title: `${first ? 'Issue a temporary password to' : 'Reset the password for'} ${name}?`, yes: first ? 'Issue password' : 'Reset password', body: <p>Confirm in person or by phone that you’re dealing with {name}. {first ? 'Any earlier temporary password stops working.' : 'The current password stops working and every session ends.'}</p>, go: issue }) },
      { k: 'mfa', l: 'Reset two-step sign-in', icon: 'shield', off: self || !u.mfa_enabled, go: () => ask({ title: `Reset two-step sign-in for ${name}?`, yes: 'Reset two-step sign-in', body: <p>{name} sets up the authenticator app again at the next sign-in. Old recovery codes stop working and every session ends.</p>, go: send('reset-mfa', 'Two-step sign-in was reset.') }) },
      u.status === 'locked' ? { k: 'unlock', l: 'Unlock account', icon: 'check', go: send('unlock', name + ' was unlocked.') }
        : { k: 'lock', l: 'Lock account', icon: 'alert', off: self || u.status === 'deactivated', go: () => ask({ title: `Lock the account of ${name}?`, danger: true, yes: 'Lock account', body: <p>{name} is signed out everywhere and can’t sign in until an Admin unlocks the account.</p>, go: send('lock', name + ' was locked.') }) },
      { k: 'ends', l: 'End all sessions', icon: 'out', off: self || !u.sessions, go: () => ask({ title: `End all sessions of ${name}?`, yes: 'End sessions', body: <p>{name} is signed out on every device and can sign in again right away.</p>, go: () => run(async () => { const r = await api<{ ended: number }>(`/users/${u.id}/sessions`, { method: 'DELETE' }); toast('good', plural(r.ended, 'session') + ' ended.'); changed(); }) }) },
      u.status === 'deactivated' ? { k: 'on', l: 'Reactivate', icon: 'check', go: send('activate', name + ' can sign in again.') }
        : { k: 'off', l: 'Deactivate', icon: 'ban', danger: true, off: self, go: () => ask({ title: `Deactivate ${name}?`, danger: true, yes: 'Deactivate', no: 'Keep active', body: <p>{name} will be signed out and can’t sign in again until the account is reactivated. Their orders and history are kept.</p>, go: send('deactivate', name + ' was deactivated.') }) },
      { k: 'delete', l: 'Delete account', icon: 'trash', danger: true, off: self, go: () => open({ remove: u }) },
    ];
  };
}

function UserForm({ user: u, roles, close, saved, made }: { user: Account | null; roles: Role[]; close: () => void; saved: () => void; made: (u: Account, p: string) => void }) {
  const { me, toast } = useApp(), { run, busy } = useAction(), [f, set] = useState({ full_name: u?.full_name ?? '', username: u?.username ?? '', email: u?.email ?? '', role: u?.role ?? 'employee' }), [own, setOwn] = useState(!!u), [err, setErr] = useState<Record<string, string>>({});
  const put = (p: Partial<typeof f>) => { set({ ...f, ...p }); setErr({}); }, self = u?.id === me.id;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      if (!u) { const r = await post<{ user: Account; temporary_password: string }>('/users', f); return made(r.user, r.temporary_password); }
      const now: Record<string, string> = { ...f }, changes = Object.fromEntries(Object.entries(now).filter(([k, v]) => v !== ((u as any)[k] ?? '')));
      if (Object.keys(changes).length) { await api('/users/' + u.id, { method: 'PATCH', json: changes }); toast('good', changes.role ? `${f.full_name} has a new role and must sign in again.` : `Changes to ${f.full_name} were saved.`); }
      saved();
    }, (x: ApiError) => { const all = x.body.fields ?? (x.body.field ? { [x.body.field]: x.message } : { form: x.message }); setErr(all); return true; });
  };
  return <Dialog title={u ? 'Edit ' + u.full_name : 'Create user'} onClose={close} foot={<><Btn onClick={close}>Go back</Btn><Btn k="primary" type="submit" form="us-form" disabled={busy}>{u ? 'Save changes' : 'Create user'}</Btn></>}><form id="us-form" className="stackf" onSubmit={submit} noValidate>
    <TextField label="Full name" id="us-name" value={f.full_name} err={err.full_name} onChange={(full_name) => put({ full_name, ...(own ? {} : { username: suggest(full_name) }) })} />
    <TextField label="Username" id="us-user" autoCapitalize="none" spellCheck={false} value={f.username} err={err.username} hint="Used to sign in. Can’t be reused for someone else." onChange={(username) => { setOwn(true); put({ username }); }} />
    <TextField label="Contact email (optional)" id="us-mail" type="email" value={f.email} err={err.email} hint="Never used to sign in or to reset a password" onChange={(email) => put({ email })} />
    <Select label="Role" id="us-role" disabled={self} value={f.role} onChange={(role) => put({ role })} options={roles.filter((r) => r.assignable || r.key === f.role).map((r) => [r.key, r.label])} hint={self ? 'You can’t change your own role.' : ABOUT[f.role]} />
    {err.role && <Notice tone="bad">{err.role}</Notice>}{err.form && <Notice tone="bad">{err.form}</Notice>}{!u && <p className="mut">A temporary password is created for you to pass on. The user replaces it at first sign-in.</p>}</form></Dialog>;
}
function TempDialog({ t, close }: { t: { user: Account; password: string; first: boolean }; close: () => void }) {
  const { toast } = useApp();
  return <Dialog title={(t.first ? 'Sign-in details for ' : 'Temporary password for ') + t.user.full_name} onClose={close} foot={<><Btn icon="copy" onClick={() => copyText(`Username: ${t.user.username}\nTemporary password: ${t.password}`, () => toast('good', 'Sign-in details copied.'), () => toast('bad', 'Copying was blocked by the browser.'))}>Copy both</Btn><Btn k="primary" onClick={close}>Done</Btn></>}>
    <Facts kind="one cred" rows={[['Username', t.user.username], ['Temporary password', <span id="temp-pass">{t.password}</span>]]} /><Notice tone="warn">This password is shown only once{t.user.temporary_expires_at ? ` and expires ${fmtFull(t.user.temporary_expires_at)}` : ''}. Give it to {t.user.full_name} in person or by phone, never by email or shared chat.</Notice></Dialog>;
}

type Row = { row: number; full_name: string; username: string; email: string | null; role: string; errors: Record<string, string> };
function ImportDialog({ roles, close, saved }: { roles: Role[]; close: () => void; saved: () => void }) {
  const { toast } = useApp(), { run, busy } = useAction(), [file, setFile] = useState<File | null>(null), [rows, setRows] = useState<Row[] | null>(null), [text, setText] = useState(''), [err, setErr] = useState(''), pick = useRef<HTMLInputElement>(null);
  const bad = rows?.filter((r) => Object.keys(r.errors).length).length ?? 0, admins = ['admin', MASTER].map((k) => [rows?.filter((r) => r.role === k).length ?? 0, roles.find((r) => r.key === k)?.label] as const).filter(([n]) => n);
  const send = (f: File, save: boolean) => { const form = new FormData(); form.append('file', f); return api<{ rows?: Row[]; created?: Account[] }>('/users/import' + query({ save }), { method: 'POST', form }); };
  const check = (f: File) => run(async () => { setErr(''); setFile(f); setRows((await send(f, false)).rows!); }, (e) => { setErr(e.message); return true; });
  /* Rows copied from Excel are separated by tabs. */
  const pasted = () => new File([text.includes('\t') ? text.split(/\r?\n/).map((l) => l.split('\t').map((c) => '"' + c.replace(/"/g, '""') + '"').join(',')).join('\n') : text], 'pasted.csv');
  const create = () => run(async () => { const r = await send(file!, true); toast('good', plural(r.created!.length, 'account') + ' created. Issue each temporary password when you meet the person.'); saved(); }, (e) => { if (e.body.rows) setRows(e.body.rows); else setErr(e.message); return true; });
  return <Dialog wide title="Import users" onClose={close} foot={rows ? <><Btn onClick={() => { setRows(null); setErr(''); }}>Choose another list</Btn><Btn k="primary" disabled={bad > 0 || busy} onClick={create}>Create {plural(rows.length, 'account')}</Btn></> : <><Btn onClick={close}>Go back</Btn><Btn k="primary" disabled={!text.trim() || busy} onClick={() => check(pasted())}>Check list</Btn></>}>
    {err && <Notice tone="bad">{err}</Notice>}
    {rows ? <><p role="status">{bad ? <><b className="em">{plural(bad, 'row')} must be fixed.</b> Nothing is created until every row is right.</> : <><b>{plural(rows.length, 'person', 'people')} ready.</b> {admins.map(([n, label]) => `${plural(n, 'account')} will be ${label}.`).join(' ')}</>}</p><div className="scroll"><table className="plain"><thead><tr><th>Row</th><th>Name</th><th>Username</th><th>Role</th><th>Email</th><th>Result</th></tr></thead><tbody>{rows.map((r) => { const e = Object.values(r.errors); return <tr key={r.row}><td>{r.row}</td><td>{r.full_name || '–'}</td><td>{r.username || '–'}</td><td>{roles.find((x) => x.key === r.role)?.label ?? r.role}</td><td className="brk">{r.email || '–'}</td><td className={e.length ? 'em' : ''}>{e.join(' ') || 'Ready'}</td></tr>; })}</tbody></table></div></>
      : <div className="stackf"><p>Use the columns Full name, Username, Role and Email. Only Full name is required. Don’t include passwords: imported accounts stay Pending until you issue each person a temporary password.</p><div className="row"><Btn icon="upload" disabled={busy} onClick={() => pick.current!.click()}>{busy ? 'Checking…' : 'Choose Excel or CSV file'}</Btn><Btn k="quiet" icon="download" onClick={() => saveFile(new Blob(['Full name,Username,Role,Email\r\nSample Person,sample.person,Employee,\r\n'], { type: 'text/csv' }), 'user-import-template.csv')}>Get template</Btn><input ref={pick} id="im-f" type="file" hidden accept=".csv,.xlsx" onChange={(e) => { const f = e.target.files![0]; if (f) void check(f); e.target.value = ''; }} /></div>
        <Field label="Or paste rows from Excel, with the column names" id="im-x"><textarea id="im-x" rows={7} value={text} placeholder={'Full name,Username,Role,Email\nSample Person,sample.person,Employee,'} onChange={(e) => { setText(e.target.value); setErr(''); }} /></Field></div>}</Dialog>;
}
type Person = Pick<Account, 'id' | 'full_name' | 'status'>;
function DeleteDialog({ u, people, close, done }: { u: Account; people: Person[]; close: () => void; done: () => void }) {
  const { toast } = useApp(), { run, busy } = useAction(), [reason, setReason] = useState(''), [to, setTo] = useState(''), [count, setCount] = useState(0), [err, setErr] = useState<Record<string, string>>({});
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!reason.trim()) return setErr({ reason: 'Enter a reason.' });
    if (count && !to) return setErr({ to: 'Choose who takes over the orders.' });
    void run(async () => { await post(`/users/${u.id}/delete`, { reason, hand_to: to || null }); toast('good', u.full_name + ' was deleted. Orders and history are kept.'); done(); },
      (x: ApiError) => { if (x.body.code === 'unfinished_orders') { setCount(x.body.count); setErr({}); } else setErr({ form: x.message }); return true; });
  };
  return <Dialog title={`Delete ${u.full_name}?`} onClose={close} foot={<><Btn onClick={close}>Keep account</Btn><Btn k="danger" type="submit" form="del-form" disabled={busy}>Delete account</Btn></>}><form id="del-form" className="stackf" onSubmit={submit} noValidate>
    <p>The account closes for good and {u.full_name} is signed out. Their name, orders and history stay, and the username can’t be used again. Only a Master Admin can restore it.</p><p className="mut">If they may come back, deactivate the account instead.</p>
    <TextField label="Reason" id="del-why" maxLength={300} value={reason} err={err.reason} onChange={(x) => { setReason(x); setErr({}); }} />
    {count > 0 && <><Notice tone="warn">{u.full_name} has {plural(count, 'unfinished order')}. Choose who takes over.</Notice><Select label="New owner of the orders" id="del-to" value={to} onChange={(x) => { setTo(x); setErr({}); }} options={[['', 'Choose a person'], ...people.filter((p) => p.status === 'active' && p.id !== u.id).map((p) => [p.id, p.full_name] as [string, string])]} /></>}
    {(err.to || err.form) && <Notice tone="bad">{err.to || err.form}</Notice>}</form></Dialog>;
}
function Dialogs({ open, setOpen, roles, people, changed }: { open: Open; setOpen: (o: Open) => void; roles: Role[]; people: Person[]; changed: () => void }) {
  const close = () => setOpen(null), saved = () => { close(); changed(); };
  if (!open) return null;
  if (open.temp) return <TempDialog t={open.temp} close={close} />;
  if (open.remove) return <DeleteDialog u={open.remove} people={people} close={close} done={saved} />;
  if (open.import) return <ImportDialog roles={roles} close={close} saved={saved} />;
  return <UserForm user={open.form ?? null} roles={roles} close={close} saved={saved} made={(user, password) => { setOpen({ temp: { user, password, first: true } }); changed(); }} />;
}

export function UsersPage() {
  const { me, can, prefs, setPrefs } = useApp(), { data, error, reload } = useLive<List>('/users', 15000), [open, setOpen] = useState<Open>(null), actions = useUserActions(reload, setOpen), phone = useMedia('(max-width:760px)');
  const [q, setQ] = useState(''), [role, setRole] = useState(''), [state, setState] = useState(''), users = data?.users ?? [], on = users.filter((u) => u.status !== 'deactivated').length, admins = users.filter((u) => u.role === 'master_admin' && (u.status === 'active' || u.status === 'pending')).length;
  const list = (state === 'deleted' ? (data?.deleted ?? []) : users).filter((u) => (!q || [u.full_name, u.username, u.email ?? ''].some((x) => x.toLowerCase().includes(q.trim().toLowerCase()))) && (!role || u.role === role) && (!state || stateOf(u) === state));
  const menu = (u: Account) => <Pop label={'Actions for ' + u.full_name} width={240} button={(p) => <IconBtn icon="dots" label={'Actions for ' + u.full_name} {...p} />}>{(close) => <><MenuItem icon="user" close={close} onPick={() => go('user-' + u.id)}>View account</MenuItem>{actions(u).map((a) => <MenuItem key={a.k} icon={a.icon} danger={a.danger} disabled={a.off} close={close} onPick={a.go}>{a.l}</MenuItem>)}</>}</Pop>;
  const name = (u: Account) => <><a className="lnk" href={'#user-' + u.id}>{u.full_name}</a>{u.id === me.id ? ' (you)' : ''}</>;
  return <><Head title="User Management" sub={data ? `${plural(on, 'account')} in use, ${users.length - on} deactivated, ${plural(users.reduce((n, u) => n + u.sessions, 0), 'open session')}` : ''}><Btn icon="upload" onClick={() => setOpen({ import: true })}>Import users</Btn><Btn k="primary" icon="users" onClick={() => setOpen({ form: null })}>Create user</Btn></Head>
    {data && admins < 2 && can('master_admins.manage') && <Notice tone="warn">There is only one Master Admin. Add a second, so someone can help if this person loses access.</Notice>}
    <Loaded data={data} error={error} retry={reload}><section className="card stats" aria-label="Accounts by status">{(Object.keys(STATES) as State[]).filter((k) => k !== 'deleted').map((k) => <Stat key={k} l={STATES[k][0]} tip={STATES[k][3]} v={users.filter((u) => stateOf(u) === k).length} on={state === k} act={() => setState(state === k ? '' : k)} />)}</section><section className="card tablecard"><div className="filters"><TextField className="grow" label="Search" id="us-q" type="search" placeholder="Name, username or email" value={q} onChange={setQ} /><Select label="Role" id="us-fr" value={role} onChange={setRole} options={[['', 'All'], ...(data?.roles ?? []).map((r) => [r.key, r.label] as [string, string])]} /><Select label="Status" id="us-fs" value={state} onChange={setState} options={[['', 'All'], ...Object.entries(STATES).map(([k, v]) => [k, v[0]] as [string, string])]} /><Seg label="Layout" value={prefs.users} onChange={(v) => setPrefs({ users: v as 'cards' | 'list' })} options={[['cards', 'Cards'], ['list', 'List']]} /></div>
      {!list.length ? <Empty icon="users" title="No users match" action={<Btn onClick={() => { setQ(''); setRole(''); setState(''); }}>Clear filters</Btn>}>Try another name or status.</Empty>
        : prefs.users === 'cards' ? <UserCards list={list} menu={menu} pill={(u) => <UserPill u={u} />} />
        : phone ? <ul className="ocards">{list.map((u) => <li key={u.id}><div><b>{name(u)}</b><UserPill u={u} /></div><p className="brk">{u.username}</p><p className="mut">{u.role_label}, {u.last_login_at ? 'last sign-in ' + fmtWhen(u.last_login_at) : 'never signed in'}</p><div>{menu(u)}</div></li>)}</ul>
        : <div className="scroll"><table className="plain users"><thead><tr><th>Name</th><th>Username</th><th>Role</th><th>Status</th><th>Last sign-in</th><th>Sessions</th><th>Actions</th></tr></thead><tbody>{list.map((u) => <tr key={u.id}><td><div className="uname"><Avatar p={u} /><span>{name(u)}</span></div></td><td>{u.username}</td><td>{u.role_label}</td><td><UserPill u={u} /></td><td>{u.last_login_at ? fmtWhen(u.last_login_at) : 'Never'}</td><td>{u.sessions ? plural(u.sessions, 'session') : 'Signed out'}</td><td>{menu(u)}</td></tr>)}</tbody></table></div>}</section></Loaded>
    <Dialogs open={open} setOpen={setOpen} roles={data?.roles ?? []} people={users} changed={reload} /></>;
}

export function SessionList({ list, name, end }: { list: Session[]; name: string; end?: (id: string) => void }) {
  return <section className="card"><header><div><h2>Open sessions</h2><p>Where {name === 'you' ? 'you are' : name + ' is'} signed in now</p></div></header>{list.length ? <ul className="rows">{list.map((s) => <li key={s.id}><div><b>{deviceName(s.user_agent)}</b><span className="mut">Signed in {fmtWhen(s.created_at)}, last active {s.current ? 'now' : fmtWhen(s.last_seen_at)}{s.ip ? ', ' + s.ip : ''}</span></div>{s.current ? <span className="mut">This session</span> : end && <Btn k="sm" onClick={() => end(s.id)}>End session</Btn>}</li>)}</ul> : <p className="mut pad">No open sessions.</p>}</section>;
}
/* The open tab stays when moving to the next person. */
let lastTab = 'overview';
export function UserPage({ id }: { id: string }) {
  const { me, toast } = useApp(), { data: u, error, reload } = useLive<Account>('/users/' + id, 15000), list = useLive<List>('/users').data, roles = list?.roles ?? [], profile = useProfile(id), [tab, setTab] = useState(lastTab), [open, setOpen] = useState<Open>(null), actions = useUserActions(reload, setOpen), { run } = useAction();
  if (!u) return error ? <><Head title="Account not found" /><section className="card"><Empty icon="users" title="This account can’t be opened" action={<Btn k="primary" onClick={() => go('users')}>Back to users</Btn>}>{error.message}</Empty></section></> : <Loaded data={null} error={null} retry={reload}>{null}</Loaded>;
  const todo = actions(u), expires = u.temporary_expires_at, all = list?.users ?? [], at = all.findIndex((x) => x.id === id), prev = all[at - 1], next = at < 0 ? undefined : all[at + 1];
  return <><div className="pnav"><a className="lnk" href="#users">Back to User Management</a><span className="grow" /><Btn k="sm" icon="left" disabled={!prev} onClick={() => go('user-' + prev!.id)}>{prev?.full_name ?? 'Previous'}</Btn><Btn k="sm nx" icon="right" disabled={!next} onClick={() => go('user-' + next!.id)}>{next?.full_name ?? 'Next'}</Btn></div>
    <ProfileHero person={u} own={false} rate={rateOf(profile)} pill={<UserPill u={u} />} />
    <div className="xbar"><Seg label="Account view" value={tab} onChange={(t) => { lastTab = t; setTab(t); }} options={[['overview', 'Overview'], ['performance', 'Performance'], ['activity', 'Activity'], ['account', 'Account and access']]} /></div>
    {tab === 'overview' && <Overview profile={profile} person={u} own={false} />}
    {tab === 'account' && <><div className="two even"><section className="card pad"><h2>Details</h2><Facts rows={[['Status', STATES[stateOf(u)][3]], ['Role', u.role_label], ['Contact email', u.email ?? 'None'], ['Two-step sign-in', u.mfa_enabled ? 'Set up' : 'Not set up yet'], ['Last sign-in', u.last_login_at ? fmtFull(u.last_login_at) : 'Never'], ['Created', fmtDay(u.created_at)], ['Temporary password', !u.has_password ? 'Not issued yet' : expires ? (new Date(expires) < new Date() ? 'Expired' : 'Expires ' + fmtWhen(expires)) : 'None']]} /></section>
      <section className="card"><header><h2>Manage account</h2></header><div className="ulist">{todo.map((a) => <MenuItem key={a.k} icon={a.icon} danger={a.danger} disabled={a.off} onPick={a.go}>{a.l}</MenuItem>)}</div>{!todo.length ? <p className="mut pad">{u.status === 'deleted' ? 'This account was deleted. Only a Master Admin can restore it.' : PROTECTED}</p> : u.id === me.id && <p className="mut pad small">Some actions are unavailable on your own account. Another {me.role_label} can do them.</p>}</section></div>
      <SessionList name={u.full_name} list={u.live_sessions ?? []} end={!todo.length ? undefined : (s) => run(async () => { await api(`/users/${id}/sessions` + query({ session_id: s }), { method: 'DELETE' }); toast('good', 'The session was ended.'); await reload(); })} /></>}
    {tab === 'performance' && <PerformancePage who={id} />}{tab === 'activity' && <PersonHistory id={id} />}
    <Dialogs open={open} setOpen={setOpen} roles={roles} people={all} changed={reload} /></>;
}
