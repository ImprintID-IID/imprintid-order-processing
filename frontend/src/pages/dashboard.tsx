import { useState } from 'react';
import { ChartCard, HBars, Plot, TrendCard, marks } from '../charts';
import { RUNNING, fmtDur, fmtMoney, fmtNum, fmtPct, fmtWhen, go, hourNow, openOrders, periodName, plural, range, shortDay, useApp, useLive } from '../app';
import { query } from '../api';
import { NoteList } from '../shell';
import type { Insight, OrderRow, Performance, Period, Summary } from '../types';
import { Btn, Empty, Head, Icon, Loaded, PeriodPick, Pill, Roll, Stat } from '../ui';

const WAITING = ['submitted', 'queued'];
type Change = { text: string; tone: string } | null;
/** The difference from the earlier period. `up` says whether a rise is good news. */
export function change(now: number | null, was: number | null | undefined, format: (v: number) => string, up?: boolean): Change {
  if (now == null || was == null) return null;
  const d = now - was;
  if (format(Math.abs(d)) === format(0)) return { text: 'Same as before', tone: '' };
  return { text: (d > 0 ? '+' : '−') + format(Math.abs(d)), tone: up == null ? '' : d > 0 === up ? 'ok' : 'worse' };
}
const points = (v: number) => (v * 100).toFixed(1) + ' pts';

export function Results({ s, was, first, open }: { s: Summary; was: Summary | null; first?: boolean; open?: boolean }) {
  return <><section className="card stats" aria-label="Results">
    {first && <Stat l="POs submitted" v={<Roll n={s.submitted} />} d={change(s.submitted, was?.submitted, fmtNum)} />}
    <Stat l="Sales Orders created" v={<Roll n={s.completed} />} d={change(s.completed, was?.completed, fmtNum, true)} />
    <Stat l="First-pass success" v={<Roll n={s.first_pass_rate} f={fmtPct} />} act={open ? () => go('performance') : undefined} tip="Completed with no review or retry, out of all completed, failed and waiting POs" d={change(s.first_pass_rate, was?.first_pass_rate, points, true)} />
    <Stat l="Exceptions resolved" v={<Roll n={s.resolved} />} act={open ? () => go('exceptions') : undefined} d={change(s.resolved, was?.resolved, fmtNum)} />
    <Stat l="Average processing time" v={fmtDur(s.average_ms)} tip="Queue and processing time. Time waiting for a person is not counted." d={change(s.average_ms, was?.average_ms, fmtDur, false)} />
    <Stat l="Total order value" v={fmtMoney(s.value)} tip="Completed Sales Orders only" d={change(s.value, was?.value, fmtMoney, true)} />
  </section>{was && <p className="mut small cmp">Changes are against the same weekdays before this period.</p>}</>;
}

export function DashboardPage() {
  const { me, notes, can } = useApp(), [per, setPer] = useState<Period>({ k: 'today' }), r = range(per);
  const live = useLive<Insight>('/dashboard' + query(r), 8000), recent = useLive<{ orders: OrderRow[] }>('/orders' + query({ ...r, limit: 7 }), 8000);
  const hr = hourNow(), s = live.data?.summary;
  const blocks: [string, number, string[], string, string][] = s ? [['Queued', s.queued, WAITING, 'idle', 'clock'], ['Processing', s.processing, RUNNING.filter((x) => !WAITING.includes(x)), 'run', 'loader'], ['Needs review', s.needs_review, ['needs_review'], 'warn', 'alert'], ['Failed', s.failed, ['failed'], 'bad', 'x'], ['Completed', s.completed, ['completed'], 'good', 'check']] : [];
  return <><Head title={(hr < 12 ? 'Good morning, ' : hr < 18 ? 'Good afternoon, ' : 'Good evening, ') + me.full_name.split(' ')[0]} sub={can('orders.all') ? 'All employees, all orders' : 'Your orders and results'}><div className="inlinef"><PeriodPick id="d-per" value={per} onChange={setPer} /></div>{notes.to_review > 0 && <Btn icon="alert" k="warn" onClick={() => go('exceptions')}>Resolve {plural(notes.to_review, 'exception')}</Btn>}<Btn k="primary" icon="upload" onClick={() => go('upload')}>Upload POs</Btn></Head>
    <Loaded data={live.data} error={live.error} retry={live.reload}>{s && <>
      <section className="card hero"><div className="lead"><span>{per.k === 'today' ? 'POs submitted today' : 'POs submitted, ' + periodName(per)}</span><b><Roll n={s.submitted} /></b>{live.data!.previous && <small>{fmtNum(live.data!.previous.submitted)} in the earlier period</small>}</div>
        <div className="pipe">{blocks.map(([l, n, status, tone, icon]) => <button type="button" key={l} className={tone + (n ? '' : ' zero')} onClick={() => openOrders({ status, per })}><Icon n={icon} s={18} spin={tone === 'run' && n > 0} /><b>{fmtNum(n)}</b><span>{l}</span></button>)}</div></section>
      <Results open s={s} was={live.data!.previous} /><TrendCard /></>}</Loaded>
    <div className="two"><section className="card"><header><h2>Recent submissions</h2><Btn k="quiet sm" onClick={() => openOrders({ per })}>View all</Btn></header>
      {recent.data?.orders.length ? <ul className="rows">{recent.data.orders.map((o) => <li key={o.id}><div><button type="button" className="lnk brk" onClick={() => go('order-' + o.id)}>{o.filename}</button><span className="mut">{o.customer_name ?? o.customer_email}, {fmtWhen(o.created_at)}</span></div><Pill s={o.status} /></li>)}</ul> : <Empty title="No submissions in this period">Choose another date or upload a PO.</Empty>}</section>
      <section className="card"><header><h2>Recent notifications</h2><Btn k="quiet sm" onClick={() => go('notifications')}>View all</Btn></header>{notes.items.length ? <NoteList list={notes.items.slice(0, 6)} /> : <Empty icon="bell" title="No notifications">Results of your POs will show up here.</Empty>}</section></div></>;
}

const hourLabel = (h: number) => (h % 12 || 12) + (h < 12 ? ' AM' : ' PM');
export function PerformancePage({ who }: { who?: string }) {
  const { can } = useApp(), all = !who && can('orders.all'), [per, setPer] = useState<Period>({ k: '30d' });
  const { data, error, reload } = useLive<Performance>(`/performance/${who ?? (all ? 'all' : 'mine')}` + query(range(per)), 20000);
  const by = new Map(data?.hours.map((h) => [h.hour, h.orders])), known = [...by.keys()], from = Math.min(8, ...known), to = Math.max(17, ...known);
  const hours = Array.from({ length: to - from + 1 }, (_, i) => ({ l: hourLabel(from + i), full: `${hourLabel(from + i)} to ${hourLabel((from + i + 1) % 24)}`, v: [by.get(from + i) ?? 0] }));
  const pick = <div className="inlinef"><PeriodPick id="p-per" value={per} onChange={setPer} /></div>;
  return <>{who ? pick : <Head title={all ? 'Performance' : 'My Performance'} sub={all ? 'Results across all employees' : 'Only you and administrators can see these results'}>{pick}</Head>}
    <Loaded data={data} error={error} retry={reload}>{data && <><Results first s={data.summary} was={data.previous} />
      <div className="two even"><ChartCard title="First-pass success by week" sub="Share of POs completed with no review or retry, last 8 weeks" table={{ head: ['Week', 'First-pass success', 'POs'], rows: data.weeks.map((w) => ['Week of ' + shortDay(w.day), fmtPct(w.first_pass_rate), w.submitted]) }}><Plot line max={100} height={200} fmt={(v) => fmtNum(v) + '%'} names={['First-pass success']} label="First-pass success by week" data={marks(data.weeks, 'week', (w) => [w.first_pass_rate == null ? null : Math.round(w.first_pass_rate * 1000) / 10])} /></ChartCard>
        <ChartCard title="When POs are submitted" sub="POs by hour of the day, for the selected dates" table={{ head: ['Hour', 'POs'], rows: hours.map((h) => [h.full, h.v[0]!]) }}><Plot height={200} names={['POs submitted']} label="POs by hour" data={hours} /></ChartCard></div>
      <div className="two even"><section className="card"><header><h2>Exceptions by type</h2></header>{data.issues.length ? <HBars rows={data.issues.map((i) => ({ l: i.title, v: i.orders }))} /> : <Empty icon="check" title="No exceptions">Every PO in this period went through without a review.</Empty>}</section>
        <section className="card"><header><h2>POs by vendor</h2></header>{data.vendors.length ? <HBars rows={data.vendors.map((v) => ({ l: v.vendor, v: v.submitted }))} onPick={(v) => openOrders({ per, who: who ?? '', ...(v === 'Not identified' ? {} : { vendor: [v] }) })} /> : <Empty title="No POs in this period">Choose another date.</Empty>}</section></div></>}</Loaded></>;
}
