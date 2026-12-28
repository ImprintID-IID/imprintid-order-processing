import { useState } from 'react';
import { STATUS, useApp } from '../app';
import { Empty, Head, Pill, TextField } from '../ui';

const FAQ: [string, string][] = [
  ['How do I change or reset my password?', 'Open My Profile and choose Change password. If you forgot it, ask an Admin. They’ll confirm who you are and give you a temporary password in person or by phone. Reset links are never sent by email.'],
  ['Why do I need a code when I sign in?', 'The code from your authenticator app protects your account if someone learns your password. If you lose your phone, use a recovery code or ask an Admin to reset two-step sign-in.'],
  ['Can we share one account?', 'No. Everyone needs their own account, so orders and activity are recorded under the right name.'],
  ['Can I leave the page while POs are processing?', 'Yes. Once a batch is submitted you can upload more, work on something else, or close the browser. You’ll get a notification for each result.'],
  ['Which files can I upload?', 'PDF, Word (.docx), Excel (.xlsx), CSV, JPG, PNG, TIFF, text files and saved emails (.eml). Save older .doc and .xls files in the newer format first. Scans and photos are read when text recognition is connected. Otherwise a person enters the values.'],
  ['When should I enter a separate email for each file?', 'Use “Email per file” when the POs come from different customers. The email address is one of the ways the customer is identified.'],
  ['Which priority should I choose?', 'Higher priorities are processed first. The rules for when to use Urgent and Super Urgent still need to be agreed.'],
  ['What happens after I resolve an exception?', 'Processing picks up where it stopped. You don’t need to upload the document again.'],
  ['Why can’t I cancel some submissions?', 'Cancelling is possible until the Sales Order starts being created. After that, changes are made in Business Central.'],
  ['Is a Sales Order released automatically?', 'No. New Sales Orders stay Open in Business Central until someone reviews them.'],
  ['When can I retry a failed PO?', 'When the cause was temporary, such as a timeout. Damaged or password-protected files need a new upload.'],
];
const ISSUES: [string, string][] = [
  ['Customer not identified', 'The sender email isn’t linked to one customer. Choose the customer who sent the PO.'], ['Item not identified', 'The customer’s item code isn’t in Business Central or the approved mappings. Choose the item.'], ['Color or size not matched', 'The color or size on the PO isn’t a valid variant of the item. Choose a valid one.'], ['Reading needs checking', 'Part of a scan was hard to read, or the numbers don’t add up. Compare the values with the document, correct them if needed, and confirm.'], ['Sales Order needs checking', 'The Sales Order in Business Central differs from the PO. Correct it there, or delete it so a new one is created.'], ['Quantity missing', 'Enter the quantity. Check with the customer if the PO doesn’t say.'], ['Shipping address missing', 'Enter the full address from the customer.'], ['Conflicting imprint instructions', 'The PO asks for different imprints. Choose the right one.'], ['Price difference', 'Choose the PO price or the Business Central price. Using the PO price needs a reason.'], ['Vendor needs a decision', 'The items belong to more than one vendor, or to a different vendor than the one selected.'], ['Possible duplicate', 'The same file or PO number was submitted before. Confirm it, or explain why it’s a new order.'], ['Document can’t be read', 'The file is damaged, protected, or a scan that couldn’t be recognized. Enter the order from the document.'],
];
export function HelpPage() {
  const { config } = useApp(), [q, set] = useState(''), has = (t: string) => t.toLowerCase().includes(q.trim().toLowerCase());
  const faq = [...FAQ, ['How big can my files be?', `Up to ${config.max_file_mb} MB each, and up to ${config.max_files} files in one submission.`] as [string, string]].filter((x) => has(x.join(' '))), statuses = Object.entries(STATUS).filter(([, s]) => has(s.label + ' ' + s.help)), issues = ISSUES.filter((x) => has(x.join(' ')));
  return <><Head title="Help & Guidelines" sub="Short answers for everyday order entry" /><TextField className="hsearch" label="Search help" id="h-q" type="search" placeholder="Try: retry, cancel, priority" value={q} onChange={set} />
    {!faq.length && !statuses.length && !issues.length && <section className="card"><Empty icon="search" title="No results">Try another word.</Empty></section>}
    <div className="two">{faq.length > 0 && <section className="card"><header><h2>Questions</h2></header><div className="faq">{faq.map(([a, b], i) => <details key={a} open={!!q || i === 0}><summary>{a}</summary><p>{b}</p></details>)}</div></section>}
      {statuses.length > 0 && <section className="card"><header><h2>What each status means</h2></header><dl className="sdef">{statuses.map(([k, s]) => <div key={k}><dt><Pill s={k} /></dt><dd>{s.help}</dd></div>)}</dl></section>}</div>
    {issues.length > 0 && <section className="card"><header><h2>Common exceptions</h2></header><dl className="edef">{issues.map(([a, b]) => <div key={a}><dt>{a}</dt><dd>{b}</dd></div>)}</dl></section>}</>;
}
