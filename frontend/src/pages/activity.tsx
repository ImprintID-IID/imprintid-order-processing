import { useEffect, useState } from 'react';
import { api, query } from '../api';
import { errorText, personOptions, range, useApp, useLive } from '../app';
import { EventList } from '../activity';
import type { Account, Activity, Period } from '../types';
import { Btn, Head, PeriodPick, Select, Skeleton } from '../ui';

const SIZE = 100;
const TYPES: [string, string][] = [['', 'All'], ['sign', 'Sign-in'], ['mfa', 'Two-step sign-in'], ['session', 'Sessions'], ['user', 'User accounts'], ['orders', 'Submissions and exports'], ['order.', 'Order changes'], ['document', 'Documents opened'], ['mapping', 'Mappings'], ['settings', 'Settings']];

/** A list that loads older events on demand. `path` must end so that &before= can be added. */
function History({ path, named }: { path: string; named?: boolean }) {
  const { toast } = useApp(), [list, setList] = useState<Activity[] | null>(null), [more, setMore] = useState(false);
  const load = async (before?: number) => {
    const page = await api<Activity[]>(path + (before ? '&before=' + before : ''));
    setMore(page.length === SIZE);
    return page;
  };
  useEffect(() => { let on = true; setList(null); load().then((p) => on && setList(p)).catch((e) => { if (on) { setList([]); toast('bad', errorText(e)); } }); return () => { on = false; }; }, [path]);
  if (!list) return <Skeleton />;
  return <><EventList list={list} named={named} />{more && <div className="pad"><Btn onClick={() => load(list[list.length - 1]!.id).then((p) => setList([...list, ...p])).catch((e) => toast('bad', errorText(e)))}>Load older activity</Btn></div>}</>;
}
function OneHistory({ path, named }: { path: string; named?: boolean }) {
  const [per, setPer] = useState<Period>({ k: 'all' });
  return <section className="card tablecard"><div className="filters"><PeriodPick dates all id="h-per" value={per} onChange={setPer} /></div><History path={path + query({ ...range(per), limit: SIZE })} named={named} /></section>;
}
export const PersonHistory = ({ id }: { id: string }) => <OneHistory path={`/users/${id}/activity`} named />;
export const MyHistory = () => <OneHistory path="/activity/mine" />;

export function ActivityPage() {
  const [per, setPer] = useState<Period>({ k: '7d' }), [action, setAction] = useState(''), [who, setWho] = useState(''), { data } = useLive<{ users: Account[]; deleted: Account[] }>('/users');
  return <><Head title="Activity Log" sub="Who did what, and when. Entries can’t be edited or deleted here." />
    <section className="card tablecard"><div className="filters"><PeriodPick dates all id="a-per" value={per} onChange={setPer} /><Select label="Activity" id="a-type" value={action} onChange={setAction} options={TYPES} /><Select label="Person" id="a-who" value={who} onChange={setWho} options={personOptions(data)} /></div>
      <History named path={'/activity' + query({ ...range(per), action, user_id: who, limit: SIZE })} /></section></>;
}
