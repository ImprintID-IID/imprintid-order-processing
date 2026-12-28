/** Shows an original PO. Files are treated as untrusted: only PDF and images are displayed, never HTML. */
import { useEffect, useState } from 'react';
import { getBlob, saveFile } from './api';
import { errorText } from './app';
import { Btn, Notice, Skeleton } from './ui';

const TYPES: Record<string, string> = { pdf: 'application/pdf', png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg' };
export function FileView({ blob, name, text }: { blob: Blob; name: string; text?: string }) {
  const ext = name.split('.').pop()!.toLowerCase(), type = TYPES[ext], [url, setUrl] = useState(''), [plain, setPlain] = useState(text ?? '');
  useEffect(() => {
    if (type) { const u = URL.createObjectURL(new Blob([blob], { type })); setUrl(u); return () => URL.revokeObjectURL(u); }
    if (!text && (ext === 'txt' || ext === 'csv')) void blob.slice(0, 100_000).text().then(setPlain);
  }, [blob, type, ext, text]);
  if (type === 'application/pdf') return url ? <iframe className="docframe" title={name} src={url} /> : <Skeleton rows={6} />;
  if (type) return url ? <img className="page" src={url} alt={'Original document ' + name} /> : <Skeleton rows={6} />;
  return plain ? <><p className="mut small">This is the text of the file. Download it to see the original layout.</p><pre className="page txt">{plain}</pre></> : <Notice>A preview isn’t available for this file type. The system can still read it.</Notice>;
}
export function Original({ order }: { order: { id: string; filename: string; text: string } }) {
  const [blob, setBlob] = useState<Blob | null>(null), [err, setErr] = useState('');
  useEffect(() => { let on = true; setBlob(null); setErr(''); getBlob(`/orders/${order.id}/document`).then((b) => on && setBlob(b)).catch((e) => on && setErr(errorText(e))); return () => { on = false; }; }, [order.id]);
  if (err) return <Notice tone="bad">{err}</Notice>;
  if (!blob) return <Skeleton rows={8} />;
  return <div className="stackf"><FileView blob={blob} name={order.filename} text={order.text} /><Btn icon="download" className="start" onClick={() => saveFile(blob, order.filename)}>Download original</Btn></div>;
}
