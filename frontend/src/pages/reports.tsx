import { useState } from 'react';
import { query, saveFile } from '../api';
import { HBars, TrendCard } from '../charts';
import { fmtDur, fmtMoney, fmtNum, fmtPct, go, range, useLive } from '../app';
import type { Period, Report, Summary } from '../types';
import { Btn, Empty, Head, Loaded, PeriodPick, Stat } from '../ui';

const COLS: [string, (s: Summary) => number | null, (v: number | null) => string][] = [
  ['POs', (s) => s.submitted, (v) => fmtNum(v!)], ['SOs created', (s) => s.completed, (v) => fmtNum(v!)], ['First pass', (s) => s.first_pass_rate, fmtPct], ['Failed', (s) => s.failed, (v) => fmtNum(v!)], ['Average time', (s) => s.average_ms, fmtDur], ['Order value', (s) => s.value, fmtMoney],
];
type Row = { key: string; name: string; s: Summary; open?: () => void };
function SortTable({ rows, first }: { rows: Row[]; first: string }) {
  const [sort, set] = useState({ i: 0, d: -1 }), get = (r: Row) => (sort.i < 0 ? r.name : COLS[sort.i]![1](r.s));
  const list = [...rows].sort((a, b) => { const x = get(a), y = get(b); return (x === y ? 0 : x == null ? 1 : y == null ? -1 : x < y ? -1 : 1) * sort.d; });
  const head = (label: string, i: number) => <th key={label} className={i < 0 ? '' : 'num'} aria-sort={sort.i === i ? (sort.d > 0 ? 'ascending' : 'descending') : 'none'}><button type="button" onClick={() => set({ i, d: sort.i === i ? -sort.d : i < 0 ? 1 : -1 })}>{label}<span aria-hidden="true">{sort.i === i ? (sort.d > 0 ? ' ↑' : ' ↓') : ''}</span></button></th>;
  return <div className="scroll"><table className="plain sortt"><thead><tr>{head(first, -1)}{COLS.map((c, i) => head(c[0], i))}</tr></thead><tbody>{list.map((r) => <tr key={r.key}><td>{r.open ? <button type="button" className="lnk" onClick={r.open}>{r.name}</button> : r.name}</td>{COLS.map((c) => <td key={c[0]} className="num">{c[2](c[1](r.s))}</td>)}</tr>)}</tbody></table></div>;
}

export function ReportsPage() {
  const [per, setPer] = useState<Period>({ k: '30d' }), r = range(per), { data, error, reload } = useLive<Report>('/reports' + query(r), 30000), s = data?.summary;
  const people: Row[] = (data?.people ?? []).map((p) => ({ key: p.id, name: p.full_name, s: p, open: () => go('user-' + p.id) })), vendors: Row[] = (data?.vendors ?? []).map((v) => ({ key: v.vendor, name: v.vendor, s: v }));
  const download = () => {
    const safe = (v: unknown) => { const t = v == null ? '' : String(v); return '"' + (/^[=+\-@\t\r]/.test(t) ? "'" + t : t).replace(/"/g, '""') + '"'; };
    const rows = [['Group', 'Name', ...COLS.map((c) => (c[0] === 'Average time' ? 'Average time (ms)' : c[0]))], ...people.map((p) => ['Employee', p.name, ...COLS.map((c) => c[1](p.s))]), ...vendors.map((v) => ['Vendor', v.name, ...COLS.map((c) => c[1](v.s))])];
    saveFile(new Blob(['\ufeff' + rows.map((x) => x.map(safe).join(',')).join('\r\n')], { type: 'text/csv' }), `report-${r.start}-to-${r.end}.csv`);
  };
  return <><Head title="Reports" sub="Results for every employee and vendor"><div className="inlinef"><PeriodPick id="r-per" value={per} onChange={setPer} /></div><Btn icon="download" disabled={!data} onClick={download}>Export CSV</Btn></Head>
    <Loaded data={data} error={error} retry={reload}>{s && data && <>
      <section className="card stats four"><Stat l="POs submitted" v={fmtNum(s.submitted)} /><Stat l="Sales Orders created" v={fmtNum(s.completed)} /><Stat l="First-pass success" v={fmtPct(s.first_pass_rate)} /><Stat l="Duplicates stopped" v={fmtNum(s.duplicates)} /><Stat l="Failed" v={fmtNum(s.failed)} /><Stat l="Automatic retries" v={fmtNum(data.retries)} tip="Times a temporary problem sent a PO back to the queue" /><Stat l="Average processing time" v={fmtDur(s.average_ms)} /><Stat l="Total order value" v={fmtMoney(s.value)} /></section>
      <TrendCard title="Order volume" months />
      <section className="card"><header><div><h2>Employees</h2><p>Choose a name to see that person’s performance and history</p></div></header><SortTable first="Name" rows={people} /></section>
      <section className="card"><header><h2>Vendor categories</h2></header>{vendors.length ? <SortTable first="Vendor" rows={vendors} /> : <Empty title="No POs in this period">Choose another date.</Empty>}</section>
      <section className="card"><header><div><h2>Why POs needed review</h2><p>POs with each type of question</p></div></header>{data.issues.length ? <HBars rows={data.issues.map((i) => ({ l: i.title, v: i.orders }))} /> : <Empty icon="check" title="No reviews">Every PO in this period went through without a question.</Empty>}</section></>}</Loaded></>;
}
