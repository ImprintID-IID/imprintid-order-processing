import { useState } from 'react';
import type { FormEvent } from 'react';
import { ApiError, api, post } from '../api';
import { useAction, useApp, useLive } from '../app';
import { Overview, ProfileHero, rateOf, useProfile } from '../profile';
import { NewPassword, RecoveryCodes } from '../signin';
import type { AuthState, Prefs, Session } from '../types';
import { Btn, Dialog, Facts, Icon, Seg, Select, TextField } from '../ui';
import { MyHistory } from './activity';
import { SessionList } from './users';

function NewCodes({ close }: { close: () => void }) {
  const [code, set] = useState(''), [err, setErr] = useState(''), [codes, setCodes] = useState<string[] | null>(null), { run, busy } = useAction();
  const submit = (e: FormEvent) => { e.preventDefault(); void run(async () => setCodes((await post<AuthState>('/auth/mfa/recovery-codes', { code })).recovery_codes!), (x: ApiError) => { setErr(x.message); return true; }); };
  return <Dialog title="New recovery codes" onClose={close} foot={codes && <Btn k="primary" onClick={close}>I’ve saved them</Btn>}>{codes ? <><p>Your old codes no longer work. These won’t be shown again.</p><RecoveryCodes codes={codes}>{null}</RecoveryCodes></> : <form className="stackf" onSubmit={submit} noValidate><p>Your current codes stop working and you get ten new ones.</p><TextField label="Code from your authenticator app" id="nc-c" inputMode="numeric" autoComplete="one-time-code" value={code} err={err} onChange={(v) => { set(v); setErr(''); }} /><Btn k="primary" type="submit" className="start" disabled={busy || !code.trim()}>Get new codes</Btn></form>}</Dialog>;
}

export function ProfilePage() {
  const { me, prefs, setPrefs, toast, signOut, can } = useApp(), [tab, setTab] = useState('overview'), [open, setOpen] = useState<'password' | 'codes' | null>(null), sessions = useLive<Session[]>(tab === 'security' ? '/auth/sessions' : null, 30000), { run } = useAction(), profile = useProfile(null);
  const toggle = (k: keyof Prefs['toast'], label: string) => <label className="switch"><input type="checkbox" checked={prefs.toast[k]} onChange={() => setPrefs({ toast: { ...prefs.toast, [k]: !prefs.toast[k] } })} />{label}</label>;
  const access = can('orders.all') ? ['All submissions, orders and exceptions', 'Every employee’s performance and history', 'Users, reports, configuration and the activity log', can('master_admins.manage') ? 'Every account, including Admins and Master Admins' : 'Every account except Master Admins'] : ['Your own submissions and orders', 'Your own exceptions', 'Your own performance and history'];
  return <><ProfileHero person={me} own rate={rateOf(profile)} />
    <div className="xbar"><Seg label="Profile section" value={tab} onChange={setTab} options={[['overview', 'Overview'], ['activity', 'Activity'], ['security', 'Security'], ['preferences', 'Preferences']]} /></div>
    {tab === 'overview' && <Overview profile={profile} person={me} own />}{tab === 'activity' && <MyHistory />}
    {tab === 'security' && <><div className="two even"><section className="card pad"><h2>Sign-in</h2><Facts rows={[['Username', me.username], ['Contact email', me.email ?? 'None'], ['Two-step sign-in', 'On']]} /><p className="mut">An Admin can change your name, username, email and role.</p><div className="row"><Btn icon="edit" onClick={() => setOpen('password')}>Change password</Btn><Btn icon="shield" onClick={() => setOpen('codes')}>New recovery codes</Btn><Btn icon="out" onClick={signOut}>Sign out</Btn></div></section>
      <section className="card pad"><h2>What you can access</h2><ul className="checkl">{access.map((x) => <li key={x}><i className="dot good"><Icon n="check" s={14} /></i><b>{x}</b></li>)}</ul></section></div>
      <SessionList name="you" list={sessions.data ?? []} end={(id) => run(async () => { await api('/auth/sessions/' + id, { method: 'DELETE' }); toast('good', 'The session was ended.'); await sessions.reload(); })} /></>}
    {tab === 'preferences' && <section className="card pad stackf"><h2>Preferences</h2>
      <div className="field"><span>Appearance</span><Seg label="Appearance" value={prefs.theme} onChange={(theme) => setPrefs({ theme: theme as Prefs['theme'] })} options={[['light', 'Light'], ['dark', 'Dark'], ['system', 'Match device']]} /></div>
      <div className="field"><span>Table spacing</span><Seg label="Table spacing" value={prefs.density} onChange={(d) => setPrefs({ density: d as Prefs['density'] })} options={[['compact', 'Compact'], ['roomy', 'Roomy']]} /></div>
      <Select label="Rows per page in orders" id="pr-size" value={prefs.pageSize} onChange={(n) => setPrefs({ pageSize: +n })} options={['10', '25', '50', '100']} />
      <div className="field"><span>Show a pop-up message when</span>{toggle('needs_review', 'A PO needs review')}{toggle('failed', 'A PO fails')}{toggle('completed', 'A Sales Order is created')}</div></section>}
    {open === 'password' && <Dialog title="Change password" onClose={() => setOpen(null)}><NewPassword first={false} back={() => setOpen(null)} done={() => { setOpen(null); toast('good', 'Your password was changed. Your other sessions were ended.'); void sessions.reload(); }} /></Dialog>}
    {open === 'codes' && <NewCodes close={() => setOpen(null)} />}</>;
}
