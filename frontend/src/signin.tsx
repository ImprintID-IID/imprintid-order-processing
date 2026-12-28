/** Sign-in steps. The server decides which step comes next; this only shows it. */
import QRCode from 'qrcode';
import { useEffect, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { ApiError, api, post } from './api';
import { errorText } from './app';
import type { AuthState } from './types';
import { Btn, Dialog, Field, Icon, Notice, TextField, copyText } from './ui';
import { Logo } from './logo';

export const PassField = ({ label, id, value, onChange, err, hint, auto }: { label: string; id: string; value: string; onChange: (v: string) => void; err?: string; hint?: string; auto: string }) => {
  const [see, set] = useState(false);
  return <Field label={label} id={id} err={err} hint={hint}><div className="passw"><input id={id} type={see ? 'text' : 'password'} autoComplete={auto} autoCapitalize="none" spellCheck={false} value={value} aria-invalid={!!err} aria-describedby={err || hint ? id + '-e' : undefined} onChange={(e) => onChange(e.target.value)} /><button type="button" aria-pressed={see} aria-label={see ? 'Hide password' : 'Show password'} onClick={() => set(!see)}>{see ? 'Hide' : 'Show'}</button></div></Field>;
};

export function NewPassword({ first, done, back }: { first: boolean; done: (s: AuthState) => void; back: () => void }) {
  const [f, set] = useState({ old: '', a: '', b: '' }), [err, setErr] = useState<Record<string, string>>({}), [busy, setBusy] = useState(false);
  const put = (k: string) => (v: string) => { set({ ...f, [k]: v }); setErr({}); };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!first && !f.old) return setErr({ current_password: 'Enter your current password.' });
    if (f.a !== f.b) return setErr({ repeat: 'The two passwords don’t match.' });
    setBusy(true);
    try { done(await post('/auth/password', { current_password: first ? null : f.old, new_password: f.a })); }
    catch (x) { setErr({ [(x instanceof ApiError && x.body.field) || 'new_password']: errorText(x) }); }
    finally { setBusy(false); }
  };
  return (
    <form className="stackf" onSubmit={submit} noValidate>
      {!first && <PassField label="Current password" id="np-old" value={f.old} err={err.current_password} auto="current-password" onChange={put('old')} />}
      <PassField label="New password" id="np-a" value={f.a} err={err.new_password} hint="At least 12 characters. A few unrelated words work well." auto="new-password" onChange={put('a')} />
      <PassField label="Repeat new password" id="np-b" value={f.b} err={err.repeat} auto="new-password" onChange={put('b')} />
      <p className="mut small">If your browser offers to save this password, choose no. Other people may use the same browser profile.</p>
      <div className="row"><Btn k="primary" type="submit" disabled={busy}>{busy ? 'Saving…' : first ? 'Save and continue' : 'Change password'}</Btn><Btn onClick={back}>{first ? 'Back to sign-in' : 'Go back'}</Btn></div>
    </form>
  );
}

export function RecoveryCodes({ codes, children }: { codes: string[]; children: ReactNode }) {
  const [copied, setCopied] = useState('');
  return <><ul className="rcodes">{codes.map((c) => <li key={c}>{c}</li>)}</ul><Btn icon="copy" onClick={() => copyText(codes.join('\n'), () => setCopied('Copied'), () => setCopied('Copying was blocked. Write the codes down.'))}>Copy codes</Btn><span role="status" className="mut small">{copied}</span>{children}</>;
}

function MfaSetup({ next, back }: { next: (s: AuthState) => void; back: () => void }) {
  const [setup, setSetup] = useState<{ secret: string; qr: string } | null>(null), [code, setCode] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false), [finished, setFinished] = useState<AuthState | null>(null), [kept, setKept] = useState(false);
  useEffect(() => {
    let on = true;
    post<{ secret: string; uri: string }>('/auth/mfa/setup').then(async (r) => { const qr = await QRCode.toDataURL(r.uri, { margin: 2, width: 200 }); if (on) setSetup({ secret: r.secret, qr }); }).catch((e) => on && setErr(errorText(e)));
    return () => { on = false; };
  }, []);
  const confirm = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr('');
    try { setFinished(await post('/auth/mfa/confirm', { code })); } catch (x) { setErr(errorText(x)); } finally { setBusy(false); }
  };
  if (finished) return <div className="gate"><h1>Save your recovery codes</h1><p>If you lose your phone, each code signs you in once. They won’t be shown again. Don’t keep them in a shared drive or mailbox.</p><RecoveryCodes codes={finished.recovery_codes!}><label className="switch"><input type="checkbox" checked={kept} onChange={() => setKept(!kept)} />I’ve saved these codes somewhere private</label><Btn k="primary big" disabled={!kept} onClick={() => next(finished)}>Finish and sign in</Btn></RecoveryCodes></div>;
  return (
    <form className="gate" onSubmit={confirm} noValidate><h1>Set up two-step sign-in</h1><p>A second step keeps your account yours, even if someone learns your password.</p>
      <ol className="numbered"><li>Install an authenticator app on your own phone.</li><li>Scan this QR code with the app.</li><li>Enter the 6-digit code the app shows.</li></ol>
      {setup && <><img src={setup.qr} width="200" height="200" alt="QR code for your authenticator app" /><details><summary>Can’t scan it?</summary><p className="small">Enter this key in the app: <b className="brk">{setup.secret.match(/.{1,4}/g)!.join(' ')}</b></p></details></>}
      <TextField label="6-digit code" id="mf-c" inputMode="numeric" autoComplete="one-time-code" maxLength={7} value={code} err={err} onChange={(v) => { setCode(v); setErr(''); }} />
      <div className="row"><Btn k="primary" type="submit" disabled={busy || !setup}>Confirm code</Btn><Btn onClick={back}>Back to sign-in</Btn></div></form>
  );
}

function MfaCode({ next, back }: { next: (s: AuthState) => void; back: () => void }) {
  const [code, setCode] = useState(''), [err, setErr] = useState(''), [rec, setRec] = useState(false), [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); if (!code.trim()) return setErr('Enter a code.');
    setBusy(true);
    try { next(await post('/auth/mfa/verify', { code })); } catch (x) { setErr(errorText(x)); setCode(''); } finally { setBusy(false); }
  };
  return (
    <form className="gate" onSubmit={submit} noValidate><h1>{rec ? 'Use a recovery code' : 'Enter your sign-in code'}</h1><p>{rec ? 'Enter one of the codes you saved when you set up two-step sign-in.' : 'Open the authenticator app on your phone and enter the code for ImprintID Orders.'}</p>
      <TextField key={String(rec)} label={rec ? 'Recovery code' : '6-digit code'} id="mf-c" autoFocus inputMode={rec ? 'text' : 'numeric'} autoComplete="one-time-code" value={code} err={err} onChange={(v) => { setCode(v); setErr(''); }} />
      <Btn k="primary big" type="submit" disabled={busy}>Continue</Btn><button type="button" className="lnk" onClick={() => { setRec(!rec); setCode(''); setErr(''); }}>{rec ? 'Use the authenticator app instead' : 'Use a recovery code'}</button><button type="button" className="lnk" onClick={back}>Back to sign-in</button><p className="small">Lost your phone and your codes? An Admin can reset two-step sign-in for you.</p></form>
  );
}

export function SignIn({ state, next, notice }: { state: AuthState | null; next: (s: AuthState | null) => void; notice: string }) {
  const [f, set] = useState({ n: '', p: '' }), [err, setErr] = useState(''), [off, setOff] = useState(''), [busy, setBusy] = useState(false), [help, setHelp] = useState(false);
  const back = () => { api('/auth/sign-out', { method: 'POST' }).catch(() => {}); set({ n: '', p: '' }); setErr(''); next(null); };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!f.n.trim() || !f.p) return setErr('Enter your username and password.');
    setBusy(true); setErr('');
    try { const s = await post('/auth/sign-in', { username: f.n, password: f.p }); set({ n: '', p: '' }); next(s); }
    catch (x) { set({ ...f, p: '' }); if (x instanceof ApiError && x.code === 'deactivated') setOff(x.message); else setErr(errorText(x)); }
    finally { setBusy(false); }
  };
  let form: ReactNode;
  if (off) form = <div className="gate" role="alert"><Icon n="user" s={34} /><h1>Your account is deactivated</h1><p>You can’t open Automated Order Processing with this account. If you think this is a mistake, contact an Admin.</p><Btn k="primary big" onClick={() => setOff('')}>Back to sign-in</Btn></div>;
  else if (state?.step === 'change_password') form = <div className="gate"><h1>Choose your own password</h1><p>{state.full_name}, your account has a temporary password. Replace it to continue. Nobody else, including the admin, will see the new one.</p><NewPassword first done={next} back={back} /></div>;
  else if (state?.step === 'mfa_setup') form = <MfaSetup next={next} back={back} />;
  else if (state?.step === 'mfa_code') form = <MfaCode next={next} back={back} />;
  else form = (
    <form className="gate" onSubmit={submit} noValidate><h1>Automated Order Processing</h1><p>Sign in with the account your administrator created for you.</p>
      {notice && !err && <Notice tone="warn">{notice}</Notice>}{err && <Notice tone="bad">{err}</Notice>}
      <TextField label="Username" id="li-n" autoComplete="username" autoCapitalize="none" spellCheck={false} value={f.n} onChange={(n) => set({ ...f, n })} />
      <PassField label="Password" id="li-p" auto="current-password" value={f.p} onChange={(p) => set({ ...f, p })} />
      <Btn k="primary big" type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</Btn><button type="button" className="lnk" onClick={() => setHelp(true)}>Forgot your password?</button>
      <p className="secure"><Icon n="shield" /><span>For authorized employees only. Activity in this system is recorded.</span></p></form>
  );
  return (
    <main className="login"><section className="brandside"><Logo /><div><h2>Purchase orders in.<br />Sales Orders out.</h2><div className="lpic" aria-hidden="true"><div className="sheet"><i /><i /><i className="q" /><i /><i className="q" /></div><Icon n="right" s={28} /><div className="ticket"><Icon n="check" s={22} /><b>Sales Order created</b><span>Status: Open</span></div></div></div><p>Automated Order Processing</p></section>
      <section className="formside">{form}</section>
      {help && <Dialog title="Forgot your password?" onClose={() => setHelp(false)} foot={<Btn k="primary" onClick={() => setHelp(false)}>Close</Btn>}><p>Ask an Admin to reset it. They’ll confirm who you are and give you a temporary password in person or by phone. You’ll choose a new one when you sign in.</p><p className="mut">Reset links aren’t sent by email, because mailboxes here are shared.</p></Dialog>}</main>
  );
}
