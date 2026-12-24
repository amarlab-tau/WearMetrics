import { useState } from 'react';
import { api } from './api.js';

export default function Login({ onLogin, notice }) {
  const [username, setU] = useState('');
  const [password, setP] = useState('');
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api('/auth/login', { method: 'POST', body: { username, password }, quiet401: true });
      onLogin(await api('/auth/me'));
    } catch (ex) {
      setErr(ex.message);
      setP('');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="card login" onSubmit={submit}>
        <div className="eyebrow">Wearable summary</div>
        <h1>Sign in</h1>
        {notice && <div className="note small">{notice}</div>}
        <label>Username<input autoFocus autoComplete="username" value={username} onChange={(e) => setU(e.target.value)} required /></label>
        <label>Password<input type="password" autoComplete="current-password" value={password} onChange={(e) => setP(e.target.value)} required /></label>
        {err && <div className="error small" role="alert">{err}</div>}
        <button className="btn primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        <p className="small muted">Clinician accounts are created by an administrator. Hospital single sign-on is planned but not yet available.</p>
      </form>
    </div>
  );
}
