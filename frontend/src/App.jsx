import { useCallback, useEffect, useRef, useState } from 'react';
import { api, setUnauthorizedHandler } from './api.js';
import Login from './Login.jsx';
import Overview from './Overview.jsx';
import Patient from './Patient.jsx';
import SettingsPage from './Settings.jsx';
import Admin from './Admin.jsx';
import Devices from './Devices.jsx';

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash || '#/');
  useEffect(() => {
    const f = () => setHash(window.location.hash || '#/');
    window.addEventListener('hashchange', f);
    return () => window.removeEventListener('hashchange', f);
  }, []);
  return hash.slice(1);
}

export const go = (path) => (window.location.hash = path);

export default function App() {
  const [me, setMe] = useState(undefined); // undefined = loading, null = signed out
  const [catalog, setCatalog] = useState(null);
  const [notice, setNotice] = useState(null);
  const route = useHashRoute().split('?')[0];  // the query part holds the overview filters

  const signedOut = useCallback((msg) => {
    setMe(null);
    setCatalog(null);
    if (msg) setNotice(msg);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => signedOut('Your session has ended. Please sign in again.'));
    api('/auth/me', { quiet401: true }).then(setMe).catch(() => setMe(null));
  }, [signedOut]);

  useEffect(() => {
    if (me) api('/catalog').then(setCatalog).catch(() => {});
  }, [me]);

  const logout = useCallback(async (reason = 'user') => {
    try {
      await api('/auth/logout', { method: 'POST', headers: { 'X-Logout-Reason': reason }, quiet401: true });
    } catch { /* already gone */ }
    signedOut(reason === 'idle' ? `Signed out after ${me?.idle_minutes ?? 15} minutes of inactivity.` : null);
  }, [me, signedOut]);

  if (me === undefined) return <div className="center muted">Loading…</div>;
  if (!me)
    return <Login notice={notice} onLogin={(m) => { setNotice(null); setMe(m); go('/'); }} />;

  let page;
  const m = route.match(/^\/patients\/([0-9a-f-]{36})(\/feedback)?$/);
  if (!catalog) page = <div className="center muted">Loading…</div>;
  else if (m) page = <Patient id={m[1]} catalog={catalog} me={me} tab={m[2] ? 'feedback' : 'data'} />;
  else if (route === '/settings') page = <SettingsPage catalog={catalog} me={me} />;
  else if (route === '/devices') page = <Devices catalog={catalog} />;
  else if (route.startsWith('/admin') && me.role === 'admin') page = <Admin />;
  else page = <Overview catalog={catalog} me={me} />;

  return (
    <div className="viz-root">
      <IdleGuard minutes={me.idle_minutes} onTimeout={() => logout('idle')} />
      <nav className="topnav">
        <a className="brand" href="#/">Wearable summary</a>
        <a href="#/" aria-current={route === '/' || route.startsWith('/patients') ? 'page' : undefined}>Patients</a>
        <a href="#/devices" aria-current={route === '/devices' ? 'page' : undefined}>Devices</a>
        <a href="#/settings" aria-current={route === '/settings' ? 'page' : undefined}>Settings</a>
        {me.role === 'admin' && <a href="#/admin" aria-current={route.startsWith('/admin') ? 'page' : undefined}>Admin</a>}
        <span className="spacer" />
        <span className="small muted">{me.display_name} · {me.role}</span>
        <button className="btn ghost" onClick={() => logout('user')}>Sign out</button>
      </nav>
      <div className="banner small" role="note">
        <strong>Demo patients use synthetic data;</strong> patients connected through Open Wearables show real device data. Research use only; not for diagnosis. Flags mark where your own rules matched; they
        are not clinical interpretations. Gaps are shown as gaps, never filled in.
      </div>
      {page}
    </div>
  );
}

/** Client-side inactivity timer (the server enforces the same limit independently). */
function IdleGuard({ minutes, onTimeout }) {
  const last = useRef(Date.now());
  const [warn, setWarn] = useState(false);
  useEffect(() => {
    const bump = () => { last.current = Date.now(); setWarn(false); };
    const evs = ['pointerdown', 'keydown', 'wheel', 'touchstart', 'mousemove'];
    evs.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const t = setInterval(() => {
      const idle = (Date.now() - last.current) / 60000;
      if (idle >= minutes) onTimeout();
      else setWarn(idle >= minutes - 1);
    }, 5000);
    return () => { evs.forEach((e) => window.removeEventListener(e, bump)); clearInterval(t); };
  }, [minutes, onTimeout]);
  return warn ? <div className="idle-warn" role="alert">You will be signed out in under a minute due to inactivity. Move the mouse or press a key to stay signed in.</div> : null;
}
