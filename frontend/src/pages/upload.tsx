/** PO upload. The draft lives outside React, so it survives moving to another page. It is never written to browser storage. */
import { useRef, useState, useSyncExternalStore } from 'react';
import type { DragEvent } from 'react';
import { api, query, upload } from '../api';
import { EMAIL, PRIORITIES, RUNNING, errorText, fmtSize, go, openOrders, plural, range, useAction, useApp, useLive } from '../app';
import { FileView } from '../document';
import type { OrderRow } from '../types';
import { Btn, Dialog, Facts, Field, Head, Icon, IconBtn, Notice, Pill, Seg, Select, TextField, copyText } from '../ui';

const TYPES = ['pdf', 'docx', 'xlsx', 'csv', 'jpg', 'jpeg', 'png', 'tif', 'tiff', 'eml', 'txt'];
const HINT: Record<string, string> = { doc: 'Save this file as .docx or PDF first', xls: 'Save this file as .xlsx first' };
type Item = { key: string; id: string | null; blob: File; pct: number; err: string; warn: string; email: string; priority: number | null; vendor: string | null; notes: string; open: boolean; stop: AbortController };
type Draft = { mode: 'one' | 'each'; email: string; priority: number; vendor: string; notes: string; files: Item[]; tried: boolean; sendKey: string; done: { batch: string; count: number } | null };
const empty = (): Draft => ({ mode: 'one', email: '', priority: 0, vendor: '', notes: '', files: [], tried: false, sendKey: crypto.randomUUID(), done: null });
let draft = empty(), listeners: (() => void)[] = [], active = 0;
const set = (p: Partial<Draft>) => { draft = { ...draft, ...p }; listeners.forEach((f) => f()); };
/* Any change to the files or details makes a new submission, so it needs a new key. Pressing Submit twice keeps the key. */
const edit = (p: Partial<Draft>) => set({ ...p, sendKey: crypto.randomUUID() });
const setFile = (key: string, p: Partial<Item>) => set({ files: draft.files.map((f) => (f.key === key ? { ...f, ...p } : f)) });
export const clearDraft = () => { draft.files.forEach((f) => f.stop.abort()); set(empty()); };

function pump() {
  while (active < 4) {
    const next = draft.files.find((f) => !f.err && !f.id && f.pct === 0);
    if (!next) return;
    active++;
    setFile(next.key, { pct: 1 });
    upload(next.blob, (pct) => setFile(next.key, { pct: Math.max(1, pct) }), next.stop.signal)
      .then((r) => { if (draft.files.some((f) => f.key === next.key)) setFile(next.key, { id: r.id, pct: 100 }); else api('/uploads/' + r.id, { method: 'DELETE' }).catch(() => {}); })
      .catch((e) => setFile(next.key, { err: errorText(e) }))
      .finally(() => { active--; pump(); });
  }
}
function remove(list: Item[]) {
  const keys = new Set(list.map((f) => f.key));
  edit({ files: draft.files.filter((f) => !keys.has(f.key)) });
  for (const f of list) {
    if (f.id) api('/uploads/' + f.id, { method: 'DELETE' }).catch(() => {});
    else if (f.pct > 0 && !f.err) f.stop.abort();
  }
}
const resolved = (f: Item) => ({ ...f, email: (draft.mode === 'one' ? draft.email : f.email).trim(), priority: f.priority ?? draft.priority, vendor: f.vendor ?? draft.vendor, notes: [draft.notes, f.notes].filter((x) => x.trim()).join('\n') });

export function UploadPage() {
  const { config, toast, ask } = useApp(), d = useSyncExternalStore((f) => { listeners.push(f); return () => { listeners = listeners.filter((x) => x !== f); }; }, () => draft);
  const vendors = useLive<{ key: string; enabled: boolean }[]>('/catalog/vendors'), [over, setOver] = useState(false), [peek, setPeek] = useState<Item | null>(null), [sum, setSum] = useState(false), input = useRef<HTMLInputElement>(null), { busy: sending, run } = useAction();
  const ready = d.files.filter((f) => !f.err), busy = ready.some((f) => !f.id), broken = d.files.length - ready.length, badMail = d.mode === 'one' ? !EMAIL.test(d.email.trim()) : ready.some((f) => !EMAIL.test(f.email.trim()));
  const vend: [string, string][] = [['', 'Detect automatically'], ...(vendors.data ?? []).filter((v) => v.enabled).map((v) => [v.key, v.key] as [string, string])], prios = PRIORITIES.map((p, i) => [i, p] as [number, string]);
  const add = (list: File[]) => {
    const files = [...draft.files];
    let skipped = 0;
    for (const blob of list) {
      if (files.length >= config.max_files) { skipped++; continue; }
      const ext = blob.name.split('.').pop()!.toLowerCase();
      const err = !TYPES.includes(ext) ? (HINT[ext] ?? 'This file type isn’t supported') : blob.size > config.max_file_mb * 1048576 ? `Larger than ${config.max_file_mb} MB` : blob.size === 0 ? 'This file is empty' : '';
      const warn = !err && files.some((f) => f.blob.name === blob.name && f.blob.size === blob.size) ? 'Already in this list' : '';
      files.push({ key: crypto.randomUUID(), id: null, blob, pct: 0, err, warn, email: '', priority: null, vendor: null, notes: '', open: false, stop: new AbortController() });
    }
    edit({ files, done: null });
    if (skipped) toast('warn', `${plural(skipped, 'file')} skipped. A submission can hold up to ${config.max_files} POs.`);
    pump();
  };
  const review = () => { set({ tried: true }); if (badMail) setTimeout(() => document.querySelector<HTMLElement>('.field.err input')?.focus(), 30); else setSum(true); };
  const submit = () => run(async () => {
    const items = ready.map(resolved).map((f) => ({ document_id: f.id, customer_email: f.email, priority: f.priority, vendor: f.vendor || null, instructions: f.notes }));
    const r = await api<{ batch: string; orders: OrderRow[] }>('/submissions', { method: 'POST', json: { items }, headers: { 'Idempotency-Key': draft.sendKey } });
    set({ ...empty(), mode: draft.mode, done: { batch: r.batch, count: r.orders.length } });
    setSum(false);
    document.querySelector('.content')?.scrollTo(0, 0);
  });
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); add([...e.dataTransfer.files]); };
  return <><Head title="Upload POs" sub="Add one or many purchase orders. Processing runs in the background." />
    {d.done && <DoneCard key={d.done.batch} done={d.done} />}
    <div className="upgrid"><div className="upmain">
      <section className={'drop' + (over ? ' over' : '') + (d.files.length ? ' slim' : '')} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false); }} onDrop={drop}>
        <Icon n="upload" s={d.files.length ? 24 : 38} /><div><h2>{over ? 'Drop to add these files' : d.files.length ? 'Add more files' : 'Drag purchase orders here'}</h2><p>PDF, Word (.docx), Excel (.xlsx), CSV, JPG, PNG, TIFF or saved email (.eml). Up to {config.max_files} files, {config.max_file_mb} MB each.</p></div>
        <div className="row"><Btn k="primary" onClick={() => input.current!.click()}>Browse files</Btn></div>
        <input ref={input} id="up-file" type="file" multiple hidden accept={TYPES.map((t) => '.' + t).join()} onChange={(e) => { add([...e.target.files!]); e.target.value = ''; }} />
      </section>
      {d.files.length > 0 && <section className="card files"><header><h2>{plural(d.files.length, 'file')}</h2><Btn k="quiet sm" icon="trash" onClick={() => ask({ title: 'Remove all files?', yes: 'Remove all', danger: true, body: <p>The list will be cleared. Nothing has been submitted yet.</p>, go: () => { remove(draft.files); set({ tried: false }); } })}>Remove all</Btn></header>
        <ul>{d.files.map((f) => <li key={f.key} className={f.err ? 'bad' : ''}>
          <div className="frow"><Icon n="file" s={22} /><div className="fname"><b title={f.blob.name}>{f.blob.name}</b><span className={f.err ? 'em' : f.warn ? 'wm' : 'mut'}>{fmtSize(f.blob.size)}, {f.err || f.warn || (f.id ? 'ready' : f.pct ? `uploading ${f.pct}%` : 'waiting')}</span>{!f.err && !f.id && <div className="bar" role="progressbar" aria-label={'Uploading ' + f.blob.name} aria-valuenow={f.pct} aria-valuemin={0} aria-valuemax={100}><i style={{ width: f.pct + '%' }} /></div>}</div>
            {!f.err && <IconBtn icon="eye" label={'Preview ' + f.blob.name} onClick={() => setPeek(f)} />}<IconBtn icon="trash" label={'Remove ' + f.blob.name} onClick={() => remove([f])} /></div>
          {!f.err && <div className="fopts">
            {d.mode === 'each' && <TextField className="grow" label="Customer email" id={'e' + f.key} type="email" placeholder="name@company.com" value={f.email} err={d.tried && !EMAIL.test(f.email.trim()) && 'Enter a full email address'} onChange={(email) => { setFile(f.key, { email }); edit({}); }} />}
            <Select label="Priority" id={'p' + f.key} value={f.priority ?? d.priority} onChange={(v) => { setFile(f.key, { priority: +v }); edit({}); }} options={prios} />
            <Select label="Vendor" id={'v' + f.key} value={f.vendor ?? d.vendor} onChange={(vendor) => { setFile(f.key, { vendor }); edit({}); }} options={vend} />
            {!f.open && <Btn k="quiet sm" onClick={() => setFile(f.key, { open: true })}>{f.notes ? 'Edit instructions' : 'Add instructions'}</Btn>}</div>}
          {!f.err && f.open && <Field label="Instructions for this PO" id={'t' + f.key}><textarea id={'t' + f.key} rows={2} value={f.notes} onChange={(e) => { setFile(f.key, { notes: e.target.value }); edit({}); }} /></Field>}</li>)}</ul></section>}
    </div>
    <aside className="card upside"><h2>Submission details</h2>
      <Seg label="Customer email mode" value={d.mode} onChange={(m) => edit({ mode: m as Draft['mode'], tried: false })} options={[['one', 'One email for all'], ['each', 'Email per file']]} />
      {d.mode === 'one' ? <TextField label="Customer email" id="up-mail" type="email" placeholder="name@company.com" value={d.email} err={d.tried && badMail && 'Enter a full email address, such as name@company.com'} hint="Used to identify the customer on every file" onChange={(email) => edit({ email })} /> : <p className="mut">Enter the customer email next to each file.</p>}
      <Select label="Priority for all files" id="up-prio" value={d.priority} onChange={(v) => edit({ priority: +v, files: d.files.map((f) => ({ ...f, priority: null })) })} options={prios} />
      <Select label="Vendor for all files" id="up-ven" value={d.vendor} onChange={(vendor) => edit({ vendor, files: d.files.map((f) => ({ ...f, vendor: null })) })} options={vend} />
      <Field label="Additional instructions" id="up-notes" hint="Optional. Applies to every file."><textarea id="up-notes" rows={3} maxLength={2000} value={d.notes} onChange={(e) => edit({ notes: e.target.value })} /></Field>
      {broken > 0 && <Notice tone="warn">{plural(broken, 'file')} can’t be processed and will be left out.</Notice>}
      <Btn k="primary big" disabled={!ready.length || busy} onClick={review}>{busy ? 'Uploading files…' : ready.length ? 'Review ' + plural(ready.length, 'PO') : 'Add files to continue'}</Btn>
    </aside></div>
    {peek && <Dialog wide title={peek.blob.name} onClose={() => setPeek(null)}><FileView blob={peek.blob} name={peek.blob.name} /></Dialog>}
    {sum && <Summary files={ready.map(resolved)} left={broken} sending={sending} close={() => setSum(false)} submit={submit} />}</>;
}

function Summary({ files, left, sending, close, submit }: { files: ReturnType<typeof resolved>[]; left: number; sending: boolean; close: () => void; submit: () => void }) {
  const by = (k: 'email' | 'priority' | 'vendor') => [...files.reduce((m, f) => m.set(f[k], (m.get(f[k]) ?? 0) + 1), new Map<string | number, number>())], warn = files.filter((f) => f.warn).length;
  return <Dialog wide title={`Submit ${plural(files.length, 'PO')}?`} onClose={close} foot={<><Btn onClick={close}>Keep editing</Btn><Btn k="primary" disabled={sending} onClick={submit}>{sending ? 'Submitting…' : 'Submit ' + plural(files.length, 'PO')}</Btn></>}>
    <Facts rows={[['Files', `${files.length}, ${fmtSize(files.reduce((s, f) => s + f.blob.size, 0))}`], ['Customer emails', by('email').length === 1 ? files[0]!.email : by('email').length + ' different'], ['Priority', by('priority').map(([p, n]) => `${n} ${PRIORITIES[+p]}`).join(', ')], ['Vendor', by('vendor').map(([v, n]) => `${n} ${v || 'detected automatically'}`).join(', ')]]} />
    {warn > 0 && <Notice tone="warn">{plural(warn, 'file')} may be in this list twice. Check before you continue.</Notice>}{left > 0 && <Notice tone="warn">{plural(left, 'unsupported file')} will be left out.</Notice>}
    <div className="scroll"><table className="plain"><thead><tr><th>File</th><th>Customer email</th><th>Priority</th><th>Vendor</th></tr></thead><tbody>{files.map((f) => <tr key={f.key}><td><b className="brk">{f.blob.name}</b>{f.notes && <><br /><span className="mut">{f.notes}</span></>}</td><td>{f.email}</td><td>{PRIORITIES[f.priority]}</td><td>{f.vendor || 'Automatic'}</td></tr>)}</tbody></table></div></Dialog>;
}

function DoneCard({ done }: { done: { batch: string; count: number } }) {
  const { toast } = useApp(), { data } = useLive<{ orders: OrderRow[] }>('/orders' + query({ ...range({ k: '7d' }), batch: done.batch, sort: 'reference', down: false, limit: 200 }), 3000);
  const list = data?.orders ?? [], end = list.filter((o) => !RUNNING.includes(o.status)).length;
  return <section className="card done"><header><div><h2>{plural(done.count, 'PO')} submitted as {done.batch}</h2><p>{end < done.count ? 'Processing continues in the background. You can leave this page or upload more.' : 'This batch has finished processing.'}</p></div><div className="tools"><Btn icon="copy" k="quiet sm" onClick={() => copyText(done.batch, () => toast('good', 'Batch ID copied.'), () => toast('bad', 'Copying was blocked by the browser.'))}>Copy batch ID</Btn><Btn k="primary" onClick={() => openOrders({ batch: done.batch, per: { k: '7d' } })}>Track this batch</Btn><IconBtn icon="x" label="Dismiss" onClick={() => set({ done: null })} /></div></header>
    <div className="bar" role="progressbar" aria-label="Batch progress" aria-valuenow={end} aria-valuemin={0} aria-valuemax={done.count}><i style={{ width: (end / done.count) * 100 + '%' }} /></div>
    <ul>{list.map((o) => <li key={o.id}><button type="button" className="lnk" onClick={() => go('order-' + o.id)}>{o.reference}</button><span className="brk">{o.filename}</span><Pill s={o.status} /></li>)}</ul></section>;
}
