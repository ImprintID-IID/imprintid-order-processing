/** Turns recorded events into plain sentences. */
import { dayName, fmtWhen, plural } from './app';
import type { Activity } from './types';
import { Empty, Icon } from './ui';

const REASONS: Record<string, string> = {
  signed_out: 'signed out', password_changed: 'password changed', reset: 'password reset', role_changed: 'role changed', lock: 'account locked',
  deactivate: 'account deactivated', mfa_reset: 'two-step sign-in reset', ended_by_admin: 'ended by an Admin', ended_by_user: 'ended by the user',
  delete: 'account deleted', session_limit: 'too many sessions', recovery: 'recovered on the server',
  locked: 'account locked', wrong_password: 'wrong password', unknown_account: 'unknown username', wrong_code: 'wrong code',
  deactivated: 'account deactivated', locked_by_admin: 'locked by an Admin', temporary_expired: 'temporary password expired',
};
/** What an Admin tried to do to a Master Admin. */
const ATTEMPTS: Record<string, string> = { edit: 'edit details or role', make_master_admin: 'give the Master Admin role', create_master_admin: 'create a Master Admin', reset_password: 'reset the password', reset_authenticator: 'reset two-step sign-in', lock: 'lock', unlock: 'unlock', activate: 'reactivate', deactivate: 'deactivate', delete: 'delete the account', end_sessions: 'end sessions' };
const SETTINGS: Record<string, string> = { processing_paused: 'emergency stop', price_tolerance_percent: 'price tolerance', vendors_off: 'vendor categories' };

export function describe(e: Activity): string {
  const d = e.details, who = e.target ?? 'an account', why = d.reason ? (REASONS[d.reason] ?? d.reason) : '';
  switch (e.action) {
    case 'sign_in.success': return 'Signed in';
    case 'sign_in.failed': return `Failed sign-in${e.target ? ' for ' + who : ''}: ${why}`;
    case 'sign_in.refused': return `Sign-in refused for ${who}: ${why}`;
    case 'sign_out': return 'Signed out';
    case 'session.ended': return `${plural(d.count ?? 1, 'session')} of ${who} ended: ${why}`;
    case 'account.credentials_changed': return 'Changed own password';
    case 'mfa.enabled': return 'Set up two-step sign-in';
    case 'mfa.failed': return `Sign-in code refused for ${who}: ${why}`;
    case 'mfa.backup_used': return 'Used a recovery code';
    case 'mfa.backup_codes_replaced': return 'Replaced recovery codes';
    case 'mfa.reset': return `Reset two-step sign-in for ${who}`;
    case 'user.created': return `Created the account of ${who}${d.via === 'import' ? ' by import' : ''}`;
    case 'user.temporary_issued': return `Issued a temporary password to ${who}`;
    case 'user.credentials_reset': return `Reset the password of ${who}`;
    case 'user.role_changed': return `Changed the role of ${who} to ${d.changes?.role?.[1]?.replace('_', ' ')}`;
    case 'user.edited': return `Edited ${who}: ${Object.keys(d.changes ?? {}).join(', ').replace('_', ' ')}`;
    case 'user.activate': return `Reactivated ${who}`;
    case 'user.deactivate': return `Deactivated ${who}`;
    case 'user.lock': return `Locked ${who}`;
    case 'user.unlock': return `Unlocked ${who}`;
    case 'user.deleted': return `Deleted the account of ${who}. Reason: ${d.reason}`;
    case 'user.restored': return `Restored the account of ${who}`;
    case 'user.refused': return `Was refused: ${ATTEMPTS[d.attempted] ?? d.attempted}${e.target ? ' for ' + who : ''}`;
    case 'user.recovered_on_server': return `Recovered the account of ${who} on the server`;
    case 'orders.submitted': return `Submitted ${plural(d.count, 'PO')} as ${d.reference}`;
    case 'orders.exported': return `Exported ${plural(d.count, 'order')} to ${String(d.format).toUpperCase()}`;
    case 'order.corrected': return `Resolved a review of ${d.reference}`;
    case 'order.retried': return `Retried ${d.reference}`;
    case 'order.cancelled': return `Cancelled ${d.reference}`;
    case 'order.duplicate': return `Confirmed ${d.reference} as a duplicate`;
    case 'order.duplicate_reopened': return `Reopened duplicate ${d.reference}`;
    case 'order.note_added': return `Added a note to ${d.reference}`;
    case 'order.reassigned': return `Assigned ${d.reference} from ${d.before} to ${d.after}`;
    case 'document.opened': return `Opened the original PO of ${d.reference}`;
    case 'settings.changed': return `Changed ${SETTINGS[e.target ?? ''] ?? 'a setting'} from ${text(d.before)} to ${text(d.after)}`;
    default: return e.action.startsWith('mapping.') ? `Mapping “${d.source}” to ${d.code}: ${e.action.slice(8)}` : e.action;
  }
}
const text = (v: unknown) => (v === true ? 'on' : v === false ? 'off' : Array.isArray(v) ? v.join(', ') || 'none' : String(v));
const ICONS: Record<string, string> = { sign_in: 'user', sign_out: 'out', session: 'out', mfa: 'shield', account: 'shield', user: 'users', orders: 'file', order: 'check', document: 'eye', settings: 'gear', mapping: 'swap' };

export function EventList({ list, named }: { list: Activity[]; named?: boolean }) {
  if (!list.length) return <Empty icon="log" title="No activity found">Try a longer period or another filter.</Empty>;
  const days = [...new Set(list.map((e) => dayName(e.at)))];
  return <>{days.map((day) => <div key={day} className="nday"><h2>{day}</h2><ul className="events">{list.filter((e) => dayName(e.at) === day).map((e) => <EventRow key={e.id} e={e} named={named} />)}</ul></div>)}</>;
}
export const EventRow = ({ e, named }: { e: Activity; named?: boolean }) => <li><i className={'dot' + (/failed|refused|reset|lock|deactivate/.test(e.action) ? ' warn' : '')}><Icon n={ICONS[e.action.split('.')[0]!] ?? 'log'} s={14} /></i><div><span className="brk">{named && <><b>{e.actor ?? 'Not signed in'}</b> · </>}{describe(e)}</span><small>{fmtWhen(e.at)}{e.ip ? ', ' + e.ip : ''}</small></div></li>;
