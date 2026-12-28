/** My Orders, or All Orders for an Admin. */
import { useDeferredValue, useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { getBlob, post, query, saveFile } from '../api';
import { EMPTY_FILTERS, PRIORITIES, STATUS, STATUS_KEYS, VENDORS, errorText, fmtDur, fmtFull, fmtMoney, fmtNum, fmtTime, fmtWhen, go, isoDay, personOptions, plural, range, takeFilters, useAction, useApp, useLive, useMedia } from '../app';
import type { Account, OrderFilters, OrderRow } from '../types';
import { Btn, Dialog, Empty, Head, IconBtn, MenuItem, MultiPick, Notice, Pill, Pop, PeriodPick, Prio, Select, Skeleton, TextField } from '../ui';

type Column = { k: string; l: string; lock?: boolean; num?: boolean; admin?: boolean; css?: string; cell: (o: OrderRow) => ReactNode };
const time = (t: string) => <time title={fmtFull(t)}>{fmtWhen(t)}</time>;
const COLUMNS: Column[] = [
  { k: 'reference', l: 'Submission ID', lock: true, css: 'id', cell: (o) => <a className="lnk" href={'#order-' + o.id}>{o.reference}</a> },
  { k: 'status', l: 'Status', cell: (o) => <Pill s={o.status} /> },
  { k: 'po_number', l: 'PO number', cell: (o) => o.po_number ?? '–' },
  { k: 'customer_name', l: 'Customer', cell: (o) => o.customer_name ?? <span className="mut">Not identified</span> },
  { k: 'vendor', l: 'Vendor', cell: (o) => o.vendor ?? '–' },
  { k: 'priority', l: 'Priority', cell: (o) => <Prio p={o.priority} /> },
  { k: 'so_number', l: 'BC SO number', cell: (o) => (o.so_url ? <a className="lnk" href={o.so_url} target="_blank" rel="noreferrer">{o.so_number}</a> : (o.so_number ?? '–')) },
  { k: 'order_value', l: 'Order value', num: true, cell: (o) => fmtMoney(o.order_value) },
  { k: 'created_at', l: 'Submitted', cell: (o) => time(o.created_at) },
  { k: 'processing_ms', l: 'Duration', num: true, cell: (o) => fmtDur(o.processing_ms) },
  { k: 'updated_at', l: 'Last updated', cell: (o) => time(o.updated_at) },
  { k: 'submitted_by', l: 'Submitted by', admin: true, cell: (o) => o.submitted_by },
  { k: 'filename', l: 'Original file', cell: (o) => <span title={o.filename}>{o.filename}</span> },
  { k: 'customer_email', l: 'Customer email', cell: (o) => <span title={o.customer_email}>{o.customer_email}</span> },
  { k: 'batch', l: 'Batch ID', cell: (o) => o.batch },
];
export const SOURCES: [string, string][] = [['', 'All'], ['web', 'Manual upload'], ['email', 'Email'], ['power_automate', 'Power Automate']];

/** What can be done with an order right now. */
export function useOrderActions(changed: () => void) {
  const { ask, toast } = useApp(), { run, busy } = useAction();
  return {
    busy,
    retry: (o: OrderRow) => run(async () => { await post(`/orders/${o.id}/retry`); toast('good', o.filename + ' is back in the queue.'); changed(); }),
    cancel: (o: OrderRow, after?: () => void) => ask({ title: 'Cancel this submission?', danger: true, yes: 'Cancel submission', no: 'Keep it', body: <p>{o.filename} won’t become a Sales Order. Its history is kept.</p>, go: () => run(async () => { await post(`/orders/${o.id}/cancel`, { reason: '' }); toast('good', 'The submission was cancelled.'); changed(); after?.(); }) }),
    download: (o: OrderRow) => run(async () => saveFile(await getBlob(`/orders/${o.id}/document`), o.filename)),
  };
}
export function Actions({ o, act }: { o: OrderRow; act: ReturnType<typeof useOrderActions> }) {
  return <div className="acts">{o.status === 'needs_review' ? <Btn k="warn sm" aria-label={'Review ' + o.reference} onClick={() => go('exceptions-' + o.id)}>Review</Btn> : o.can_retry && <Btn k="sm" disabled={act.busy} aria-label={'Retry ' + o.reference} onClick={() => act.retry(o)}>Retry</Btn>}
    <Pop label={'Actions for ' + o.reference} width={230} button={(p) => <IconBtn icon="dots" label={'Actions for ' + o.reference} {...p} />}>{(close) => <>
      <MenuItem icon="eye" close={close} onPick={() => go('order-' + o.id)}>View order</MenuItem><MenuItem icon="download" close={close} onPick={() => act.download(o)}>Download original PO</MenuItem>
      <MenuItem icon="ban" danger disabled={!o.can_cancel} close={close} onPick={() => act.cancel(o)}>Cancel submission</MenuItem></>}</Pop></div>;
}

export function OrdersPage() {
  const { can, prefs, setPrefs, toast, offline } = useApp(), admin = can('orders.all'), phone = useMedia('(max-width:760px)');
  const [f, setF] = useState<OrderFilters>(() => takeFilters() ?? prefs.dflt ?? EMPTY_FILTERS), [more, setMore] = useState(() => !!(f.customer || f.po || f.so || f.batch || f.source || f.who));
  const [sort, setSort] = useState({ k: 'created_at', down: true }), [page, setPage] = useState(0), [auto, setAuto] = useState(true), [naming, setNaming] = useState(false), [at, setAt] = useState(new Date());
  useEffect(() => { const g = () => { const n = takeFilters(); if (n) { setF(n); setPage(0); if (n.batch || n.who || n.customer) setMore(true); } }; addEventListener('orderfilters', g); return () => removeEventListener('orderfilters', g); }, []);
  const size = prefs.pageSize, late = useDeferredValue(f), wanted = { ...range(late.per), q: late.q, customer: late.customer, po: late.po, so: late.so, batch: late.batch, status: late.status, vendor: late.vendor, priority: late.priority, source: late.source, submitted_by: late.who, sort: sort.k, down: sort.down };
  const path = '/orders' + query({ ...wanted, offset: page * size, limit: size }), [slow, setSlow] = useState(path);
  useEffect(() => { const t = setTimeout(() => setSlow(path), 200); return () => clearTimeout(t); }, [path]);
  const { data, error, reload } = useLive<{ orders: OrderRow[]; total: number }>(slow, auto ? 4000 : 0), act = useOrderActions(reload), { run, busy } = useAction();
  const people = useLive<{ users: Account[]; deleted: Account[] }>(can('users.manage') ? '/users' : null);
  useEffect(() => { if (data) setAt(new Date()); }, [data]);
  const set = (p: Partial<OrderFilters>) => { setF({ ...f, ...p }); setPage(0); }, reset = () => { setF(EMPTY_FILTERS); setPage(0); };
  const avail = COLUMNS.filter((c) => admin || !c.admin), shown = avail.filter((c) => c.lock || !prefs.hide.includes(c.k)), total = data?.total ?? 0, last = Math.max(0, Math.ceil(total / size) - 1);
  useEffect(() => { if (data && page > last) setPage(last); }, [data, page, last]);
  const active = JSON.stringify(f) !== JSON.stringify(EMPTY_FILTERS);
  const exportAs = (kind: string) => run(async () => { saveFile(await getBlob('/orders/export' + query({ ...wanted, kind, columns: shown.map((c) => c.k).join(',') })), `orders-${isoDay(new Date())}.${kind}`); toast('good', 'Export ready.'); });
  const flip = (k: string) => setPrefs({ hide: prefs.hide.includes(k) ? prefs.hide.filter((x) => x !== k) : [...prefs.hide, k] });
  return <><Head title={admin ? 'All Orders' : 'My Orders'} sub={admin ? 'Every submission from every employee' : 'Purchase orders you submitted or were given'}><Btn k="primary" icon="upload" onClick={() => go('upload')}>Upload POs</Btn></Head>
    <section className="card tablecard">
      <div className="filters"><TextField className="grow" label="Search" id="f-q" type="search" placeholder="Customer, PO, SO, file or submission" value={f.q} onChange={(q) => set({ q })} />
        <PeriodPick dates id="f-per" value={f.per} onChange={(per) => set({ per })} />
        <MultiPick id="f-st" label="Status" options={STATUS_KEYS.map((k) => [k, STATUS[k]!.label])} value={f.status} onChange={(status) => set({ status })} />
        <MultiPick id="f-ven" label="Vendor" options={[...VENDORS, 'Mixed'].map((v) => [v, v])} value={f.vendor} onChange={(vendor) => set({ vendor })} />
        <MultiPick id="f-pri" label="Priority" options={PRIORITIES.map((p, i) => [String(i), p])} value={f.priority} onChange={(priority) => set({ priority })} />
        <Btn icon="filter" aria-expanded={more} onClick={() => setMore(!more)}>{more ? 'Fewer filters' : 'More filters'}</Btn></div>
      {more && <div className="filters sub"><TextField label="Customer name, number or email" id="f-cust" value={f.customer} onChange={(customer) => set({ customer })} /><TextField label="PO number" id="f-po" value={f.po} onChange={(po) => set({ po })} /><TextField label="SO number" id="f-so" value={f.so} onChange={(so) => set({ so })} /><TextField label="Batch ID" id="f-bat" value={f.batch} onChange={(batch) => set({ batch })} /><Select label="Submission source" id="f-src" value={f.source} onChange={(source) => set({ source })} options={SOURCES} />{admin && <Select label="Submitted by" id="f-who" value={f.who} onChange={(who) => set({ who })} options={personOptions(people.data)} />}</div>}
      <div className="tbar"><p role="status"><b>{plural(total, 'order')}</b>{offline || !auto ? ', last updated ' + fmtTime(at) : ''}</p>{active && <Btn k="quiet sm" onClick={reset}>Reset filters</Btn>}
        <Pop label="Saved filters" width={260} button={(p) => <Btn k="quiet sm" icon="save" {...p}>Saved filters</Btn>}>{(close) => <>{prefs.views.map((w) => <div className="viewrow" key={w.n}><MenuItem close={close} onPick={() => { setF({ ...EMPTY_FILTERS, ...w.f }); setPage(0); }}>{w.n}</MenuItem><IconBtn icon="trash" label={'Delete ' + w.n} onClick={() => setPrefs({ views: prefs.views.filter((x) => x !== w) })} /></div>)}{!prefs.views.length && <p className="mut pad">Nothing saved yet.</p>}<hr /><MenuItem icon="save" close={close} onPick={() => setNaming(true)}>Save current filters</MenuItem><MenuItem icon="check" close={close} onPick={() => { setPrefs({ dflt: f }); toast('good', 'These filters will load each time you open this page.'); }}>Use as my default</MenuItem>{prefs.dflt && <MenuItem icon="x" close={close} onPick={() => { setPrefs({ dflt: null }); toast('good', 'Default view is today’s submissions again.'); }}>Clear my default</MenuItem>}</>}</Pop>
        <span className="grow" /><label className="switch"><input type="checkbox" checked={auto} onChange={() => setAuto(!auto)} />Auto-refresh</label>{!auto && <Btn k="quiet sm" icon="retry" onClick={() => reload()}>Refresh</Btn>}
        <Pop role="dialog" label="Show or hide columns" button={(p) => <Btn k="quiet sm" icon="columns" {...p}>Columns</Btn>}>{() => <><div className="checks">{avail.map((c) => <label key={c.k}><input type="checkbox" checked={shown.includes(c)} disabled={c.lock} onChange={() => flip(c.k)} />{c.l}</label>)}</div><button type="button" className="mi" onClick={() => setPrefs({ hide: [] })}>Show all columns</button></>}</Pop>
        <Pop label="Export" button={(p) => <Btn k="quiet sm" icon="download" disabled={busy} {...p}>Export</Btn>}>{(close) => <><MenuItem close={close} disabled={!total} onPick={() => exportAs('xlsx')}>Excel (.xlsx)</MenuItem><MenuItem close={close} disabled={!total} onPick={() => exportAs('csv')}>CSV (.csv)</MenuItem></>}</Pop></div>
      {error && data && <Notice tone="bad" action={<Btn k="sm" onClick={() => reload()}>Try again</Btn>}>{error.message} You’re seeing the last known results.</Notice>}
      {!data ? (error ? <Empty icon="alert" title="Orders couldn’t be loaded" action={<Btn onClick={() => reload()}>Try again</Btn>}>{errorText(error)}</Empty> : <Skeleton rows={10} />)
        : !total ? <Empty icon="search" title={active ? 'No orders match these filters' : 'No submissions today'} action={active ? <Btn onClick={reset}>Reset filters</Btn> : <Btn k="primary" onClick={() => go('upload')}>Upload POs</Btn>}>{f.source === 'email' || f.source === 'power_automate' ? 'Email and Power Automate intake belong to a later phase, so there are no orders from them yet.' : active ? 'Try a wider date range or remove a filter.' : 'POs you upload will show up here right away.'}</Empty>
        : phone ? <ul className="ocards">{data.orders.map((o) => <li key={o.id}><div><a className="lnk brk" href={'#order-' + o.id}>{o.po_number ?? o.filename}</a><Pill s={o.status} /></div><p>{o.customer_name ?? o.customer_email}</p><p className="mut">{[o.so_number, o.order_value != null && fmtMoney(o.order_value), o.vendor, o.priority ? PRIORITIES[o.priority] : '', fmtWhen(o.created_at)].filter(Boolean).join(' · ')}</p><Actions o={o} act={act} /></li>)}</ul>
        : <div className="scroll otable" tabIndex={0} role="region" aria-label="Orders table"><table className={prefs.density}><thead><tr>{shown.map((c) => <th key={c.k} className={(c.num ? 'num ' : '') + 'c-' + (c.css ?? c.k)} aria-sort={sort.k === c.k ? (sort.down ? 'descending' : 'ascending') : 'none'}><button type="button" onClick={() => { setSort({ k: c.k, down: sort.k === c.k ? !sort.down : !!c.num || c.k.endsWith('_at') }); setPage(0); }}>{c.l}<span aria-hidden="true">{sort.k === c.k ? (sort.down ? '↓' : '↑') : ''}</span></button></th>)}<th className="c-act">Actions</th></tr></thead>
          <tbody>{data.orders.map((o) => <tr key={o.id}>{shown.map((c) => <td key={c.k} className={(c.num ? 'num ' : '') + 'c-' + (c.css ?? c.k)}>{c.cell(o)}</td>)}<td className="c-act"><Actions o={o} act={act} /></td></tr>)}</tbody></table></div>}
      {total > 0 && <div className="pager"><label>Rows per page <select aria-label="Rows per page" id="f-size" value={size} onChange={(e) => { setPrefs({ pageSize: +e.target.value }); setPage(0); }}>{[10, 25, 50, 100].map((n) => <option key={n}>{n}</option>)}</select></label><span>{fmtNum(page * size + 1)}–{fmtNum(Math.min(total, (page + 1) * size))} of {fmtNum(total)}</span><IconBtn icon="left" label="Previous page" disabled={!page} onClick={() => setPage(page - 1)} /><IconBtn icon="right" label="Next page" disabled={page >= last} onClick={() => setPage(page + 1)} /></div>}
    </section>
    {naming && <SaveView f={f} close={() => setNaming(false)} />}</>;
}
function SaveView({ f, close }: { f: OrderFilters; close: () => void }) {
  const { prefs, setPrefs, toast } = useApp(), [n, set] = useState(''), [err, setErr] = useState('');
  const ok = () => { const t = n.trim(); if (!t) return setErr('Enter a name.'); setPrefs({ views: [...prefs.views.filter((w) => w.n !== t), { n: t, f }] }); toast('good', `Saved as “${t}”.`); close(); };
  return <Dialog title="Save current filters" onClose={close} foot={<><Btn onClick={close}>Go back</Btn><Btn k="primary" onClick={ok}>Save filters</Btn></>}><TextField label="Name" id="sv-n" maxLength={40} value={n} err={err} hint="For example: Urgent Mango orders" onChange={(v) => { set(v); setErr(''); }} onKeyDown={(e) => e.key === 'Enter' && ok()} /></Dialog>;
}
