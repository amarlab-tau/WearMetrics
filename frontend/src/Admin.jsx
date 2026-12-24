import { useEffect, useState } from 'react';
import { api } from './api.js';

export default function Admin() {
  const [tab, setTab] = useState('accounts');
  return (
    <div>
      <div className="page-head"><div><h1>Administration</h1>
        <div className="muted small">Administrator rights do not include patient data. To see a group's patients, assign the group to your own account.</div></div></div>
      <div className="tabs" role="tablist">
        {[['accounts', 'Accounts'], ['groups', 'Groups'], ['audit', 'Audit log']].map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      {tab === 'accounts' && <Accounts />}
      {tab === 'groups' && <Groups />}
      {tab === 'audit' && <Audit />}
    </div>
  );
}

function useLoad(path) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const load = () => api(path).then(setD).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [path]);
  return [d, load, err];
}

function Accounts() {
  const [accounts, reload, err] = useLoad('/admin/accounts');
  const [groups] = useLoad('/admin/groups');
  const [msg, setMsg] = useState(null);
  const [form, setForm] = useState({ username: '', display_name: '', role: 'clinician', password: '', group_ids: [] });

  if (err) return <div className="card error">{err}</div>;
  if (!accounts || !groups) return <div className="center muted">Loading…</div>;
  const gname = Object.fromEntries(groups.map((g) => [g.id, g.name]));

  const run = async (fn, ok) => {
    setMsg(null);
    try { await fn(); setMsg({ ok: true, text: ok }); reload(); return true; } catch (e) { setMsg({ ok: false, text: e.message }); return false; }
  };
  const patch = (a, body, ok) => run(() => api(`/admin/accounts/${a.id}`, { method: 'PATCH', body }), ok);

  return (
    <>
      <section className="card">
        <div className="card-head"><h2>Accounts</h2>{msg && <span className={`small ${msg.ok ? 'ok' : 'error'}`} role="status">{msg.text}</span>}</div>
        <div className="table-scroll">
          <table className="admin">
            <thead><tr><th>Username</th><th>Name</th><th>Role</th><th>Status</th><th>Groups</th><th>Last sign-in</th><th>Actions</th></tr></thead>
            <tbody>
              {accounts.map((a) => (
                <tr key={a.id} className={a.is_active ? '' : 'inactive'}>
                  <td className="mono">{a.username}</td>
                  <td>{a.display_name}</td>
                  <td>
                    <select value={a.role} onChange={(e) => patch(a, { role: e.target.value }, `Role of ${a.username} changed.`)} aria-label="Role">
                      <option value="clinician">clinician</option><option value="admin">admin</option>
                    </select>
                  </td>
                  <td>{a.is_active ? 'active' : 'deactivated'}</td>
                  <td>
                    <div className="group-checks">
                      {groups.map((g) => (
                        <label key={g.id} className="check small">
                          <input type="checkbox" checked={a.group_ids.includes(g.id)}
                            onChange={(e) => patch(a, { group_ids: e.target.checked ? [...a.group_ids, g.id] : a.group_ids.filter((x) => x !== g.id) },
                              `${e.target.checked ? 'Assigned' : 'Removed'} ${g.name} ${e.target.checked ? 'to' : 'from'} ${a.username}.`)} />
                          {g.name}
                        </label>
                      ))}
                    </div>
                  </td>
                  <td className="small">{a.last_login_at ? new Date(a.last_login_at).toLocaleString('en-GB') : 'never'}</td>
                  <td className="actions">
                    <button className="btn ghost small" onClick={() => patch(a, { is_active: !a.is_active }, `${a.username} ${a.is_active ? 'deactivated' : 'reactivated'}.`)}>
                      {a.is_active ? 'Deactivate' : 'Reactivate'}
                    </button>
                    <button className="btn ghost small" onClick={() => {
                      const pw = prompt(`New password for ${a.username} (12+ characters). The user will be signed out.`);
                      if (pw) patch(a, { password: pw }, `Password reset for ${a.username}.`);
                    }}>Reset password</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <form className="card narrow" onSubmit={(e) => {
        e.preventDefault();
        run(() => api('/admin/accounts', { method: 'POST', body: form }), `Account ${form.username} created.`)
          .then((ok) => ok && setForm({ username: '', display_name: '', role: 'clinician', password: '', group_ids: [] }));
      }}>
        <h2>Create account</h2>
        <label>Username<input value={form.username} pattern="[A-Za-z0-9._\-]{3,80}" onChange={(e) => setForm({ ...form, username: e.target.value })} required /></label>
        <label>Display name<input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} required /></label>
        <label>Role
          <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            <option value="clinician">clinician</option><option value="admin">admin</option>
          </select>
        </label>
        <label>Initial password (12+ characters; share it securely)
          <input type="password" autoComplete="new-password" minLength={12} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required />
        </label>
        <fieldset className="group-checks"><legend className="small">Groups</legend>
          {groups.map((g) => (
            <label key={g.id} className="check small">
              <input type="checkbox" checked={form.group_ids.includes(g.id)}
                onChange={(e) => setForm({ ...form, group_ids: e.target.checked ? [...form.group_ids, g.id] : form.group_ids.filter((x) => x !== g.id) })} />
              {gname[g.id]}
            </label>
          ))}
        </fieldset>
        <button className="btn primary">Create account</button>
      </form>
    </>
  );
}

function Groups() {
  const [groups, reload, err] = useLoad('/admin/groups');
  const [form, setForm] = useState({ name: '', description: '' });
  const [msg, setMsg] = useState(null);
  if (err) return <div className="card error">{err}</div>;
  if (!groups) return <div className="center muted">Loading…</div>;
  return (
    <>
      <section className="card">
        <h2>Treatment / program groups</h2>
        <table className="admin">
          <thead><tr><th>Name</th><th>Description</th><th className="num">Patients</th></tr></thead>
          <tbody>{groups.map((g) => <tr key={g.id}><td className="strong">{g.name}</td><td>{g.description}</td><td className="num">{g.patient_count}</td></tr>)}</tbody>
        </table>
      </section>
      <form className="card narrow" onSubmit={async (e) => {
        e.preventDefault();
        try { await api('/admin/groups', { method: 'POST', body: form }); setForm({ name: '', description: '' }); setMsg({ ok: true, text: 'Group created.' }); reload(); }
        catch (ex) { setMsg({ ok: false, text: ex.message }); }
      }}>
        <h2>Create group</h2>
        <label>Name<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required /></label>
        <label>Description<input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
        <button className="btn primary">Create group</button>
        {msg && <div className={`small ${msg.ok ? 'ok' : 'error'}`}>{msg.text}</div>}
      </form>
    </>
  );
}

const ACTIONS = ['', 'view_patient', 'view_overview', 'patient_access_denied', 'login', 'login_failed', 'login_blocked', 'logout',
  'session_expired', 'settings_updated', 'group_settings_updated', 'admin_account_created', 'admin_account_updated', 'admin_group_created',
  'group_created', 'patient_created', 'patient_create_denied'];

function Audit() {
  const [action, setAction] = useState('view_patient');
  const [username, setUsername] = useState('');
  const qs = new URLSearchParams({ ...(action && { action }), ...(username && { username }), limit: '300' }).toString();
  const [rows, , err] = useLoad(`/admin/audit?${qs}`);
  return (
    <section className="card">
      <div className="filters">
        <select value={action} onChange={(e) => setAction(e.target.value)} aria-label="Action">
          {ACTIONS.map((a) => <option key={a} value={a}>{a || 'All actions'}</option>)}
        </select>
        <input type="search" placeholder="Username" value={username} onChange={(e) => setUsername(e.target.value)} aria-label="Username" />
      </div>
      {err && <div className="error">{err}</div>}
      {!rows ? <div className="muted">Loading…</div> : (
        <div className="table-scroll tall">
          <table className="admin audit">
            <thead><tr><th>When</th><th>User</th><th>Action</th><th>Patient</th><th>Detail</th><th>IP</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="small nowrap">{new Date(r.at).toLocaleString('en-GB')}</td>
                  <td className="mono">{r.username || '—'}</td>
                  <td>{r.action}</td>
                  <td>{r.patient_label || (r.patient_id ? <span className="mono small">{r.patient_id.slice(0, 8)}…</span> : '')}</td>
                  <td className="small mono detail-cell">{r.detail ? summarise(r.detail) : ''}</td>
                  <td className="small mono">{r.ip}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <div className="muted small">No entries.</div>}
        </div>
      )}
    </section>
  );
}

function summarise(d) {
  if (d.patient_ids) return `${d.patient_ids.length} patients shown`;
  return JSON.stringify(d);
}
