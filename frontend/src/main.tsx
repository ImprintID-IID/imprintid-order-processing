import '@fontsource/ibm-plex-sans/400.css';
import '@fontsource/ibm-plex-sans/500.css';
import '@fontsource/ibm-plex-sans/600.css';
import { useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, setSignedOut } from './api';
import './app.css';
import { setZone } from './app';
import { clearDraft } from './pages/upload';
import { Shell } from './shell';
import { SignIn } from './signin';
import type { AuthState } from './types';
import { Skeleton } from './ui';

function App() {
  const [state, setState] = useState<AuthState | null | undefined>(undefined), [notice, setNotice] = useState('');
  const next = useCallback((s: AuthState | null) => {
    if (s?.config) setZone(s.config.time_zone);
    if (s) setNotice('');
    setState(s);
  }, []);
  const refreshMe = useCallback(() => { api<AuthState>('/auth/me').then(next).catch(() => {}); }, [next]);
  useEffect(() => {
    setSignedOut(() => { setNotice('You were signed out. Sign in again to continue.'); clearDraft(); setState(null); });
    api<AuthState>('/auth/me').then(next).catch(() => next(null));
  }, [next]);
  if (state === undefined) return <main className="login"><section className="formside"><Skeleton rows={4} /></section></main>;
  if (state?.step === 'done') return <Shell key={state.user!.id} state={state} refreshMe={refreshMe} leave={() => { location.hash = ''; clearDraft(); next(null); }} />;
  return <SignIn state={state} next={next} notice={notice} />;
}
createRoot(document.getElementById('root')!).render(<App />);
