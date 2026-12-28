/** Profile parts shared by My Profile and the admin's account page, and the cards in User Management. */
import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { EventRow } from './activity';
import { api } from './api';
import { calm, fmtDur, fmtNum, fmtPct, fmtWhen, go, isoDay, longDay, openOrders, plural, shift, shortDay, useAction, useApp, useLive, weekday } from './app';
import { Plot, marks, niceMax } from './charts';
import type { Interval } from './charts';
import { change } from './pages/dashboard';
import type { Account, Activity, Me, Profile, Recent, Summary, TrendPoint } from './types';
import { Avatar, Btn, Empty, HUES, Icon, Loaded, MenuItem, Pop, Roll, Seg, Skeleton, hueOf } from './ui';

function Ring({ v }: { v: number | null }) {
  const r = 46, c = 2 * Math.PI * r, [on, set] = useState(calm);
  useEffect(() => { const t = setTimeout(() => set(true), 60); return () => clearTimeout(t); }, []);
  return <div className="ring" role="img" aria-label={'First-pass success, last 30 days: ' + fmtPct(v)}><svg width="112" height="112" viewBox="0 0 112 112" aria-hidden="true"><circle cx="56" cy="56" r={r} fill="none" stroke="#ffffff2b" strokeWidth="9" />{!!v && <circle cx="56" cy="56" r={r} fill="none" stroke="#8dbcf8" strokeWidth="9" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - (on ? v : 0))} transform="rotate(-90 56 56)" />}</svg><div><b><Roll n={v} f={(x) => Math.round(x * 100) + '%'} /></b><span>first pass</span></div></div>;
}

/** Crops the picture and shrinks it before it leaves the browser. This also drops location and camera data. */
async function shrink(file: File): Promise<Blob> {
  const b = await createImageBitmap(file), n = Math.min(b.width, b.height), c = document.createElement('canvas');
  c.width = c.height = 192;
  const x = c.getContext('2d')!;
  x.fillStyle = '#fff';
  x.fillRect(0, 0, 192, 192);
  x.drawImage(b, (b.width - n) / 2, (b.height - n) / 2, n, n, 0, 0, 192, 192);
  return new Promise((resolve, reject) => c.toBlob((out) => (out ? resolve(out) : reject(new Error())), 'image/jpeg', 0.85));
}
function PhotoPick({ me }: { me: Me }) {
  const { toast, refreshMe } = useApp(), { run } = useAction(), pick = useRef<HTMLInputElement>(null), hue = HUES.findIndex((h) => h[1] === hueOf(me));
  const color = (i: number) => run(async () => { await api('/auth/avatar/color', { method: 'PUT', json: { color: i } }); refreshMe(); });
  const photo = (file?: File) => run(async () => {
    if (!file) return;
    if (!/^image\/(png|jpeg|webp)$/.test(file.type) || file.size > 10485760) return toast('bad', 'Choose a JPG, PNG or WebP picture up to 10 MB.');
    const form = new FormData(), small = await shrink(file).catch(() => null);
    if (!small) return toast('bad', 'This picture couldn’t be read. Try another one.');
    form.append('file', small, 'photo.jpg');
    await api('/auth/avatar/photo', { method: 'PUT', form });
    refreshMe();
    toast('good', 'Your picture was updated.');
  });
  return <><Pop role="dialog" label="Profile picture" width={250} button={(p) => <button type="button" className="avpick" ref={p.bref} onClick={p.onClick} aria-expanded={p['aria-expanded']} aria-label="Change your picture or color"><Avatar p={me} size="huge" /><i><Icon n="edit" s={15} /></i></button>}>{(close) => <><MenuItem icon="upload" close={close} onPick={() => pick.current!.click()}>{me.photo ? 'Choose another picture' : 'Upload a picture'}</MenuItem>{me.photo && <MenuItem icon="trash" close={close} onPick={() => color(hue)}>Remove picture</MenuItem>}
    <div className="hues" role="group" aria-label="Color">{HUES.map(([n, c], i) => <button type="button" key={n} aria-label={n} title={n} aria-pressed={i === hue} style={{ background: c }} onClick={() => { close(); void color(i); }}>{i === hue && <Icon n="check" s={15} />}</button>)}</div></>}</Pop>
    <input ref={pick} id="ph-f" type="file" hidden accept="image/png,image/jpeg,image/webp" onChange={(e) => { void photo(e.target.files![0]); e.target.value = ''; }} /></>;
}
export function ProfileHero({ person, own, rate, pill }: { person: Me | Account; own: boolean; rate: number | null; pill?: ReactNode }) {
  return <section className="phero">{own ? <PhotoPick me={person as Me} /> : <Avatar p={person} size="huge" />}<div className="pwho"><h1 tabIndex={-1}>{person.full_name}</h1><p>{person.role_label}, {person.username}</p><div className="dhead">{pill}<span>{person.last_login_at ? 'Last sign-in ' + fmtWhen(person.last_login_at) : 'Never signed in'}</span></div></div><Ring v={rate} /></section>;
}

type Key = 'submitted' | 'completed' | 'first_pass_rate' | 'resolved' | 'average_ms';
const round = (x: number) => fmtNum(Math.round(x)), tenth = (x: number) => fmtNum(Math.round(x * 10) / 10);
const METRICS: [Key, string, (v: number) => string, boolean | undefined][] = [['submitted', 'POs submitted', round, undefined], ['completed', 'Sales Orders created', round, true], ['first_pass_rate', 'First-pass success', fmtPct, true], ['resolved', 'Exceptions resolved', round, undefined], ['average_ms', 'Average processing time', fmtDur, false]];
function Results({ data, who }: { data: Profile; who: string }) {
  const [k, setK] = useState<Key>('submitted'), [days, setDays] = useState<'week' | 'month'>('month'), [mode, setMode] = useState<Interval>('day'), { summary: s, previous, team } = data[days];
  const [, name] = METRICS.find((m) => m[0] === k)!, line = k === 'first_pass_rate' || k === 'average_ms';
  const value = (p: TrendPoint) => [k === 'first_pass_rate' ? (p.first_pass_rate == null ? null : Math.round(p.first_pass_rate * 1000) / 10) : k === 'average_ms' ? (p.average_ms == null ? null : p.average_ms / 1000) : p[k]];
  const list = marks(mode === 'day' ? data.days.slice(-21) : data.weeks, mode, value);
  return <section className="card results"><header><div><h2>Results</h2><p>Choose a result to see it over time</p></div><Seg label="Results period" value={days} onChange={(d) => setDays(d as 'week' | 'month')} options={[['week', '7 days'], ['month', '30 days']]} /></header>
    <div className="mtiles" role="group" aria-label="Result shown in the chart">{METRICS.map(([key, l, f, up]) => { const d = change(s[key], previous?.[key], key === 'first_pass_rate' ? (x) => (x * 100).toFixed(1) + ' pts' : f, up), t = team?.[key]; return <button type="button" key={key} className="mtile" aria-pressed={k === key} onClick={() => setK(key)}><span>{l}</span><b><Roll n={s[key]} f={f} /></b><small className={d?.tone}>{d?.text ?? '\u00a0'}</small>{team && <small>Team {key === 'first_pass_rate' ? 'rate' : 'average'} {t == null ? '–' : (f === round ? tenth : f)(t)}</small>}</button>; })}</div>
    <div className="mhead"><h3>{name}</h3><Seg label="Chart interval" value={mode} onChange={(m) => setMode(m as Interval)} options={[['day', 'Daily'], ['week', 'Weekly']]} /></div>
    <Plot key={k + mode} data={list} names={[name]} label={name} height={200} line={line} max={k === 'first_pass_rate' ? 100 : line ? niceMax(Math.max(4, ...list.map((m) => m.v[0] ?? 0))) : undefined} fmt={k === 'first_pass_rate' ? (v) => fmtNum(v) + '%' : k === 'average_ms' ? (v) => fmtDur(v * 1000) : fmtNum} onPick={(m) => openOrders({ who, per: { k: 'custom', a: m.from, b: m.to } })} />
    <p className="mut small pad">Changes compare with the same weekdays before this period. Select a {mode} in the chart to open its orders.</p></section>;
}

function Calendar({ data, day, setDay, history, who }: { data: Profile; day: string; setDay: (d: string) => void; history: string; who: string }) {
  const box = useRef<HTMLDivElement>(null), today = isoDay(new Date()), start = shift(today, -((weekday(today) + 6) % 7) - 56), cells = data.days.filter((d) => d.day >= start), top = Math.max(1, ...cells.map((c) => c.submitted)), chosen = data.days.find((d) => d.day === day);
  const { data: events } = useLive<Activity[]>(`${history}?start=${day}&end=${day}&limit=40`);
  const key = (e: KeyboardEvent) => { const s = { ArrowRight: 7, ArrowLeft: -7, ArrowDown: 1, ArrowUp: -1 }[e.key]; if (!s) return; e.preventDefault(); const i = cells.findIndex((c) => c.day === day) + s; if (cells[i]) { setDay(cells[i]!.day); box.current!.querySelector<HTMLElement>(`[data-i="${i}"]`)?.focus(); } };
  return <section className="card" id="p-cal"><header><div><h2>Activity calendar</h2><p>Choose a day to see what happened</p></div><div className="lvls" aria-hidden="true">Fewer{[0, 1, 2, 3, 4].map((i) => <i key={i} className={'l' + i} />)}More</div></header>
    <div className="calwrap"><div className="cal" ref={box} role="group" aria-label="POs per day. Use the arrow keys to move between days." onKeyDown={key}>{['Mon', '', 'Wed', '', 'Fri', '', ''].map((x, i) => <span key={'w' + i} style={{ gridArea: `${i + 2}/1` }}>{x}</span>)}
      {cells.map((c, i) => i % 7 === 0 && (i === 0 || c.day.slice(0, 7) !== shift(c.day, -7).slice(0, 7)) && <span key={'m' + i} style={{ gridArea: `1/${i / 7 + 2}` }}>{shortDay(c.day).slice(0, 3)}</span>)}
      {cells.map((c, i) => <button type="button" key={c.day} data-i={i} className={'l' + Math.ceil((c.submitted / top) * 4)} style={{ gridArea: `${(i % 7) + 2}/${Math.floor(i / 7) + 2}` }} tabIndex={c.day === day ? 0 : -1} aria-pressed={c.day === day} aria-label={`${longDay(c.day)}, ${plural(c.submitted, 'PO')}`} title={`${shortDay(c.day)}: ${plural(c.submitted, 'PO')}`} onClick={() => setDay(c.day)} />)}</div>
      <div className="dayp" key={day}><h3>{longDay(day)}</h3><p className="mut">{chosen?.submitted || chosen?.resolved ? `${plural(chosen.submitted, 'PO')}, ${plural(chosen.completed, 'Sales Order')}, ${plural(chosen.resolved, 'exception')} resolved` : 'No POs submitted'}</p>{!!chosen?.submitted && <Btn k="sm" icon="list" onClick={() => openOrders({ who, per: { k: 'custom', a: day, b: day } })}>Open these orders</Btn>}
        {!events ? <Skeleton rows={3} /> : events.length ? <ul className="events">{events.map((e) => <EventRow key={e.id} e={e} />)}</ul> : <p className="mut">Nothing was recorded on this day.</p>}</div></div></section>;
}
function Highlights({ h, setDay, who }: { h: NonNullable<Profile['highlights']>; setDay: (d: string) => void; who: string }) {
  const show = (d: string) => { setDay(d); document.getElementById('p-cal')!.scrollIntoView({ block: 'nearest', behavior: calm() ? 'auto' : 'smooth' }); }, today = isoDay(new Date());
  const rows: [string, string, string, () => void][] = [['chart', 'Busiest day', `${shortDay(h.busiest.day)}, ${plural(h.busiest.count, 'PO')}`, () => show(h.busiest.day)]];
  if (h.streak) rows.push(['check', 'Longest run without a correction', `${plural(h.streak.count, 'PO')}, to ${shortDay(h.streak.day)}`, () => show(h.streak!.day)]);
  if (h.fastest) rows.push(['clock', 'Fastest Sales Order', `${fmtDur(h.fastest.ms)}, ${h.fastest.so_number}`, () => go('order-' + h.fastest!.id)]);
  if (h.customer) rows.push(['users', 'Most frequent customer', `${h.customer.name}, ${plural(h.customer.count, 'order')}`, () => openOrders({ who, customer: h.customer!.name, per: { k: 'custom', a: shift(today, -62), b: today } })]);
  return <section className="hilite" aria-label="Highlights from the last two months">{rows.map(([i, l, t, act]) => <button type="button" key={l} className="lift" onClick={act}><i className="dot"><Icon n={i} s={16} /></i><span><small>{l}</small><b>{t}</b></span><Icon n="right" s={15} /></button>)}</section>;
}
export const useProfile = (id: string | null) => useLive<Profile>(`/profile/${id ?? 'mine'}`, 20000);
export function Overview({ profile, person, own }: { profile: ReturnType<typeof useProfile>; person: { id: string; full_name: string }; own: boolean }) {
  const { can } = useApp(), { data, error, reload } = profile, [picked, setDay] = useState(''), who = can('orders.all') ? person.id : '';
  const day = picked || [...(data?.days ?? [])].reverse().find((d) => d.submitted)?.day || isoDay(new Date());
  return <Loaded data={data} error={error} retry={reload}>{data && (!data.highlights ? <section className="card"><Empty icon="chart" title={own ? 'Your results will show here' : 'No results yet'} action={own && <Btn k="primary" icon="upload" onClick={() => go('upload')}>Upload POs</Btn>}>{own ? 'Upload your first PO to start.' : person.full_name + ' hasn’t submitted a PO in the last nine weeks.'}</Empty></section>
    : <><Highlights h={data.highlights} setDay={setDay} who={who} /><Results data={data} who={who} /><Calendar data={data} day={day} setDay={setDay} who={who} history={own ? '/activity/mine' : `/users/${person.id}/activity`} /></>)}</Loaded>;
}
export const rateOf = (p: { data: Profile | null }): Summary['first_pass_rate'] => p.data?.month.summary.first_pass_rate ?? null;

export function UserCards({ list, menu, pill }: { list: Account[]; menu: (u: Account) => ReactNode; pill: (u: Account) => ReactNode }) {
  const { data } = useLive<Recent[]>('/people/recent', 30000), recent = new Map(data?.map((r) => [r.id, r]));
  return <ul className="ucards">{list.map((u) => { const r = recent.get(u.id), bars = r?.bars ?? Array<number>(10).fill(0), top = Math.max(1, ...bars); return <li key={u.id} className="lift"><div className="uc-top"><Avatar p={u} size="mid" /><div><button type="button" className="lnk cover" onClick={() => go('user-' + u.id)}>{u.full_name}</button><span className="mut">{u.role_label}</span></div>{menu(u)}</div>{pill(u)}{r?.submitted ? <><div className="spark" role="img" aria-label={'POs per day over the last 10 days: ' + bars.join(', ')}>{bars.map((n, i) => <i key={i} style={{ height: Math.max(6, (n / top) * 100) + '%' }} />)}</div><p className="uc-nums"><span><b>{fmtNum(r.submitted)}</b> POs</span><span><b>{fmtPct(r.first_pass_rate)}</b> first pass</span></p></> : <p className="mut">No POs in the last 30 days</p>}</li>; })}</ul>;
}
