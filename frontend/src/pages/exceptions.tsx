/** Exceptions: the open questions on one side, the original document on the other. */
import { useEffect, useMemo, useState } from 'react';
import { api, post, query } from '../api';
import { errorText, fmtNum, fmtWhen, go, plural, range, useAction, useApp, useLive, useMedia } from '../app';
import { Original } from '../document';
import type { Choice, Issue, Line, OrderDetail, OrderRow, Period } from '../types';
import { Btn, Empty, Field, Head, Loaded, Notice, PeriodPick, Pill, Prio, Seg, Select, Skeleton, TextField } from '../ui';
import { Actions, useOrderActions } from './orders';

const KINDS: [string, string][] = [['', 'All types'], ['customer', 'Customer not identified'], ['item', 'Item not identified'], ['variant', 'Color or size not matched'], ['quantity', 'Quantity missing'], ['po_number', 'PO number missing'], ['shipping', 'Shipping address missing'], ['customization', 'Conflicting imprint instructions'], ['price', 'Price difference'], ['vendor', 'Vendor needs a decision'], ['duplicate', 'Possible duplicate'], ['lines', 'No order lines found'], ['document', 'Document can’t be read'], ['check', 'Reading needs checking'], ['so_check', 'Sales Order needs checking'], ['rejected', 'Refused by Business Central']];

/** Search Business Central when none of the suggestions fit. Only codes that exist there can be chosen. */
function Find({ what, id, onPick }: { what: 'customers' | 'items'; id: string; onPick: (c: Choice) => void }) {
  const [q, setQ] = useState(''), [list, setList] = useState<Choice[] | null>(null), [err, setErr] = useState('');
  useEffect(() => {
    if (q.trim().length < 2) { setList(null); return; }
    let on = true;
    const t = setTimeout(() => api<Choice[]>(`/catalog/${what}` + query({ q })).then((r) => { if (on) { setList(r); setErr(''); } }).catch((e) => on && setErr(errorText(e))), 300);
    return () => { on = false; clearTimeout(t); };
  }, [q, what]);
  return <><TextField label={what === 'items' ? 'Search all items' : 'Search all customers'} id={id} type="search" value={q} err={err} placeholder="Name or number" onChange={setQ} />{list && <ul className="found">{list.map((c) => <li key={c.code}><button type="button" className="mi" onClick={() => { onPick(c); setQ(''); }}><span>{c.label}<br /><small className="mut">{c.detail}</small></span></button></li>)}{!list.length && <li className="mut">Nothing found.</li>}</ul>}</>;
}
function Options({ name, list, value, onChange, label }: { name: string; list: Choice[]; value: string; onChange: (code: string) => void; label: string }) {
  return <div className="opts" role="radiogroup" aria-label={label}>{list.map((c) => <label key={c.code} className={value === c.code ? 'on' : ''}><input type="radio" name={name} checked={value === c.code} onChange={() => onChange(c.code)} /><span><b>{c.label}</b><small>{c.detail}</small></span></label>)}</div>;
}
/** Suggestions plus a search. Something found by searching joins the list, already chosen. */
function Chooser({ issue, what, value, onChange }: { issue: Pick0; what: 'customers' | 'items'; value: string; onChange: (code: string) => void }) {
  const [extra, setExtra] = useState<Choice[]>([]), list = [...issue.choices, ...extra.filter((e) => !issue.choices.some((c) => c.code === e.code))];
  return <>{list.length > 0 && <Options name={issue.id} label={issue.title} list={list} value={value} onChange={onChange} />}<Find what={what} id={'find-' + issue.id} onPick={(c) => { setExtra([c]); onChange(c.code); }} /></>;
}
type Pick0 = Pick<Issue, 'id' | 'title' | 'choices'>;
function VariantPick({ id, item, value, onChange }: { id: string; item: string; value: string; onChange: (code: string) => void }) {
  const { data } = useLive<Choice[]>(`/catalog/items/${encodeURIComponent(item)}/variants`);
  return data?.length ? <Select label="Color or size" id={id} value={value} onChange={onChange} options={[['', 'Choose one'], ...data.map((v) => [v.code, v.label] as [string, string])]} /> : null;
}

type LineAnswer = { item_no?: string; variant_code?: string; quantity?: string; price_choice?: string };
type Answers = { po_number: string; customer_no: string; ship_to: string; imprint: string; vendor: boolean; reading: boolean; so: boolean; duplicate: '' | 'yes' | 'no'; lines: Record<number, LineAnswer>; extra: number[]; remember: boolean; reason: string };
const blank = (o: OrderDetail): Answers => ({ po_number: '', customer_no: '', ship_to: '', imprint: '', vendor: false, reading: false, so: false, duplicate: '', lines: {}, extra: o.issues.some((i) => i.kind === 'lines' || i.kind === 'document') ? [Math.max(0, ...o.lines.map((l) => l.line_no)) + 1] : [], remember: false, reason: '' });

function ReviewForm({ o, done, act }: { o: OrderDetail; done: () => void; act: ReturnType<typeof useOrderActions> }) {
  const { toast } = useApp(), { run, busy } = useAction(), [a, setA] = useState(() => blank(o)), [err, setErr] = useState('');
  const put = (p: Partial<Answers>) => { setA({ ...a, ...p }); setErr(''); }, line = (n: number, p: LineAnswer) => put({ lines: { ...a.lines, [n]: { ...a.lines[n], ...p } } });
  const kinds = new Set(o.issues.map((i) => i.kind)), unread = kinds.has('document'), can_remember = !!(a.customer_no || Object.values(a.lines).some((l) => l.item_no || l.variant_code)) && !unread;
  const reasonNeeded = a.vendor || a.duplicate === 'no' || Object.values(a.lines).some((l) => l.price_choice === 'po');
  const raw = (n: number | null): Line | undefined => o.lines.find((l) => l.line_no === n);
  const submit = () => run(async () => {
    if (a.duplicate === 'yes') { await post(`/orders/${o.id}/confirm-duplicate`); toast('good', 'Closed as a duplicate.'); return done(); }
    if (reasonNeeded && !a.reason.trim()) return setErr('Enter a reason for this decision.');
    if (kinds.has('check') && !a.reading) return setErr('Confirm that you compared the values with the document.');
    if (kinds.has('so_check') && !a.so) return setErr('Confirm that the Sales Order is correct in Business Central, or that you deleted it.');
    const lines = Object.entries(a.lines).map(([n, l]) => ({ line_no: +n, ...Object.fromEntries(Object.entries(l).filter(([, v]) => v !== '')) })).filter((l) => Object.keys(l).length > 1);
    if (lines.some((l: any) => l.quantity !== undefined && !(Number(l.quantity) > 0))) return setErr('Quantities must be numbers above zero.');
    await post(`/orders/${o.id}/resume`, { po_number: a.po_number.trim() || null, customer_no: a.customer_no || null, ship_to: a.ship_to.trim() || null, imprint: a.imprint || null, lines, accept_vendor: a.vendor, not_duplicate: a.duplicate === 'no', reading_checked: a.reading, so_checked: a.so, remember: a.remember && can_remember, reason: a.reason.trim() });
    toast('good', `Saved. Processing has resumed for ${o.filename}.`);
    done();
  }, (e) => { setErr(e.message); return true; });
  const newLine = (n: number) => <fieldset key={n} className="nline"><legend>Line {n}</legend><Chooser what="items" issue={{ id: 'l' + n, title: 'Item', choices: [] }} value={a.lines[n]?.item_no ?? ''} onChange={(item_no) => line(n, { item_no, variant_code: '' })} />{a.lines[n]?.item_no && <VariantPick key={a.lines[n]!.item_no} id={'nv' + n} item={a.lines[n]!.item_no!} value={a.lines[n]!.variant_code ?? ''} onChange={(variant_code) => line(n, { variant_code })} />}<TextField label="Quantity" id={'nq' + n} inputMode="decimal" value={a.lines[n]?.quantity ?? ''} onChange={(quantity) => line(n, { quantity })} /></fieldset>;
  const body = (i: Issue) => {
    const n = i.line_no ?? 0, l = raw(i.line_no), ans = a.lines[n] ?? {};
    switch (i.kind) {
      case 'customer': return <Chooser what="customers" issue={i} value={a.customer_no} onChange={(customer_no) => put({ customer_no })} />;
      case 'item': return <><Chooser what="items" issue={i} value={ans.item_no ?? ''} onChange={(item_no) => line(n, { item_no, variant_code: '' })} />{ans.item_no && <VariantPick key={ans.item_no} id={'v' + i.id} item={ans.item_no} value={ans.variant_code ?? ''} onChange={(variant_code) => line(n, { variant_code })} />}</>;
      case 'variant': return <Options name={i.id} label={i.title} list={i.choices} value={ans.variant_code ?? ''} onChange={(variant_code) => line(n, { variant_code })} />;
      case 'quantity': return <TextField label={'Quantity for ' + (l?.item_description || l?.raw_description || 'line ' + n)} id={'q' + i.id} inputMode="decimal" hint="Check with the customer if the PO doesn’t say" value={ans.quantity ?? ''} onChange={(quantity) => line(n, { quantity })} />;
      case 'price': return <Options name={i.id} label={i.title} list={i.choices} value={ans.price_choice ?? ''} onChange={(price_choice) => line(n, { price_choice })} />;
      case 'po_number': return <TextField label="Customer PO number" id="x-po" value={a.po_number} onChange={(po_number) => put({ po_number })} />;
      case 'shipping': return <Field label="Full shipping address" id="x-ship"><textarea id="x-ship" rows={3} maxLength={400} value={a.ship_to} onChange={(e) => put({ ship_to: e.target.value })} /></Field>;
      case 'customization': return <Options name={i.id} label={i.title} list={i.choices} value={a.imprint} onChange={(imprint) => put({ imprint })} />;
      case 'vendor': return <label className="switch"><input type="checkbox" checked={a.vendor} onChange={() => put({ vendor: !a.vendor })} />Continue with these items as they are</label>;
      case 'check': return <>{i.choices.map((c) => {
        if (c.code === 'po_number') return <TextField key="po" label="Customer PO number" id="k-po" value={a.po_number} placeholder={o.po_number ?? ''} hint="Leave empty if it’s right" onChange={(po_number) => put({ po_number })} />;
        const m = Number(c.code), now = raw(m), mine = a.lines[m] ?? {}, name = `line ${m}${c.detail && ', ' + c.detail}`;
        return c.label === 'quantity' ? <TextField key={m + 'q'} label={'Quantity for ' + name} id={'k-q' + m} inputMode="decimal" value={mine.quantity ?? ''} placeholder={now?.quantity == null ? '' : String(Number(now.quantity))} hint="Leave empty if it’s right" onChange={(quantity) => line(m, { quantity })} />
          : <details key={m + 'i'}><summary>Change the item for {name}</summary><Chooser what="items" issue={{ id: 'k-i' + m, title: 'Item for line ' + m, choices: [] }} value={mine.item_no ?? ''} onChange={(item_no) => line(m, { item_no, variant_code: '' })} />{mine.item_no && <VariantPick key={mine.item_no} id={'k-v' + m} item={mine.item_no} value={mine.variant_code ?? ''} onChange={(variant_code) => line(m, { variant_code })} />}</details>;
      })}<label className="switch"><input type="checkbox" checked={a.reading} onChange={() => put({ reading: !a.reading })} />I compared these values with the document</label></>;
      case 'so_check': return <label className="switch"><input type="checkbox" checked={a.so} onChange={() => put({ so: !a.so })} />I corrected this Sales Order in Business Central, or deleted it so a new one is created</label>;
      case 'duplicate': return <Options name={i.id} label={i.title} value={a.duplicate} onChange={(v) => put({ duplicate: v as 'yes' | 'no' })} list={[{ code: 'yes', label: 'Yes, it’s a duplicate', detail: 'Closes this submission. No Sales Order is created.' }, { code: 'no', label: 'No, it’s a new order', detail: 'Continues and creates a Sales Order. A reason is required.' }]} />;
      case 'document': return <><TextField label="Customer PO number" id="x-po" value={a.po_number} onChange={(po_number) => put({ po_number })} /><Field label="Full shipping address" id="x-ship"><textarea id="x-ship" rows={2} value={a.ship_to} onChange={(e) => put({ ship_to: e.target.value })} /></Field></>;
      default: return null;
    }
  };
  return <div className="xform">{o.issues.map((i) => <section key={i.id} className="question"><h3>{i.title}</h3><p>{i.message}</p>{body(i)}</section>)}
    {a.extra.length > 0 && <section className="question"><h3>Order lines</h3>{a.extra.map(newLine)}<Btn k="sm" onClick={() => put({ extra: [...a.extra, a.extra[a.extra.length - 1]! + 1] })}>Add another line</Btn></section>}
    {a.duplicate !== 'yes' && <Field label={reasonNeeded ? 'Reason (required)' : 'Note (optional)'} id="x-why"><textarea id="x-why" rows={2} maxLength={400} value={a.reason} onChange={(e) => put({ reason: e.target.value })} /></Field>}
    {can_remember && <><label className="switch"><input type="checkbox" checked={a.remember} onChange={() => put({ remember: !a.remember })} />Suggest saving this match for next time</label><p className="mut small">Suggestions are only used after a Master Admin approves them.</p></>}
    {err && <Notice tone="bad">{err}</Notice>}
    <div className="row"><Btn k="primary" disabled={busy} onClick={submit}>{busy ? 'Saving…' : a.duplicate === 'yes' ? 'Close as duplicate' : 'Save and resume'}</Btn><Btn k="danger-o" onClick={() => act.cancel(o, done)}>Cancel submission</Btn></div></div>;
}

function Review({ id, back, done }: { id: string; back?: () => void; done: () => void }) {
  const { data: o, error, reload } = useLive<OrderDetail>('/orders/' + id), act = useOrderActions(reload);
  return <section className="card xmain">{!o ? (error ? <Empty icon="search" title="This order can’t be opened">{error.message}</Empty> : <Skeleton rows={10} />) : <><header>{back && <Btn k="quiet sm" icon="left" onClick={back}>All exceptions</Btn>}<div><h2>{o.issues.length === 1 ? o.issues[0]!.title : plural(o.issues.length, 'question')}</h2><p className="mut brk">{o.reference}, {o.filename}</p></div><Btn k="quiet sm" onClick={() => go('order-' + id)}>Processing details</Btn></header>
    {o.status !== 'needs_review' ? <Empty icon="check" title="This order no longer needs review" action={<Btn onClick={done}>Next exception</Btn>}>Its status is shown on the order page.</Empty> : <div className="xsplit"><ReviewForm o={o} done={done} act={act} /><div className="xdoc"><p className="mut small">Original PO</p><Original order={o} /></div></div>}</>}</section>;
}

type Total = { total: number };
const STATES: Record<string, { status: string[]; reviewed?: string }> = { open: { status: ['needs_review'] }, failed: { status: ['failed'] }, done: { status: [], reviewed: 'true' } };
export function ExceptionsPage() {
  const { can, notes, refreshNotes } = useApp(), admin = can('orders.all'), narrow = useMedia('(max-width:980px)'), [tab, setTab] = useState('open'), [type, setType] = useState(''), [hash, setHash] = useState(location.hash);
  useEffect(() => { const f = () => setHash(location.hash); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f); }, []);
  const picked = hash.startsWith('#exceptions-') ? hash.slice(12) : '';
  useEffect(() => { if (picked) setTab('open'); }, [picked]);
  // Open questions start with all dates, so an old one is never hidden by default.
  const [pers, setPers] = useState<Record<string, Period>>({ open: { k: 'all' }, failed: { k: '7d' }, done: { k: '7d' } }), from = range(pers[tab]!);
  const count = (t: string) => '/orders' + query({ ...range(pers[t]!), ...STATES[t], limit: 1 }), open = useLive<Total>(count('open'), 15000), failed = useLive<Total>(count('failed'), 15000), reviewed = useLive<Total>(count('done'), 15000);
  const total = (name: string, t: string, n?: Total | null) => { const v = tab === t && !type && data ? data.total : n?.total; return v == null ? name : `${name} (${fmtNum(v)})`; };
  const path = useMemo(() => '/orders' + query({ ...from, ...STATES[tab], issue: type, limit: 100, sort: tab === 'open' ? 'priority' : 'updated_at' }), [from.start, from.end, tab, type]);
  const { data, error, reload } = useLive<{ orders: OrderRow[]; total: number }>(path, 6000), act = useOrderActions(reload);
  const list = data?.orders ?? [], current = tab === 'open' ? picked || (narrow ? '' : (list[0]?.id ?? '')) : '';
  const next = () => { history.replaceState(null, '', '#exceptions'); setHash('#exceptions'); void reload(); refreshNotes(); };
  return <><Head title={admin ? 'All Exceptions' : 'My Exceptions'} sub={notes.to_review ? plural(notes.to_review, 'PO') + ' waiting for a decision. Highest priority first.' : 'Nothing is waiting for you.'} />
    <div className="xbar"><Seg label="Exception state" value={tab} onChange={(t) => { setTab(t); setType(''); next(); }} options={[['open', total('Needs review', 'open', open.data)], ['failed', total('Failed', 'failed', failed.data)], ['done', total('Reviewed', 'done', reviewed.data)]]} /><div className="row dfil"><PeriodPick dates all id="x-per" value={pers[tab]!} onChange={(p) => setPers({ ...pers, [tab]: p })} />{tab !== 'failed' && <Select label="Type" id="x-type" value={type} onChange={setType} options={KINDS} />}</div></div>
    {!!data && data.total > list.length && <p className="mut small">Showing the first {list.length} of {fmtNum(data.total)}. Choose fewer days to see the rest.</p>}
    <Loaded data={data} error={error} retry={reload}>{!list.length && !current ? <section className="card"><Empty icon="check" title={tab === 'open' && !notes.to_review ? 'All caught up' : 'Nothing here'}>{type ? 'No exceptions of this type.' : tab === 'open' && !notes.to_review ? 'POs that need a decision will show up here.' : 'Nothing was submitted on these dates. Try other dates.'}</Empty></section>
      : tab === 'open' ? <div className="xgrid">{(!narrow || !current) && <ul className="card xlist" aria-label="Exceptions">{list.map((q) => <li key={q.id}><button type="button" aria-current={q.id === current ? 'true' : undefined} onClick={() => go('exceptions-' + q.id)}><b>{q.questions.join(', ')}</b><span className="brk">{q.filename}</span><span className="mut">{fmtWhen(q.created_at)}{admin ? ', ' + q.owner : ''}</span>{q.priority > 0 && <Prio p={q.priority} />}</button></li>)}</ul>}{current && <Review key={current} id={current} back={narrow ? next : undefined} done={next} />}</div>
      : <section className="card"><ul className="rows">{list.map((q) => <li key={q.id}><div><b className="brk">{q.filename}</b>{q.failure_message && tab === 'failed' && <span>{q.failure_message}</span>}<span className="mut">{fmtWhen(q.updated_at)}{admin ? ', ' + q.owner : ''}</span></div><Pill s={q.status} /><Actions o={q} act={act} /></li>)}</ul></section>}</Loaded></>;
}
