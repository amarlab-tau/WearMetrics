// Device connection and sync through Open Wearables, plus the real-data extras (workouts, day heart rate).
import { useEffect, useRef, useState } from 'react';
import { api } from './api.js';
import { ConnectionBadge } from './Overview.jsx';
import { fmtDate, fmtHM, relTime } from './format.js';

const fmtTime = (iso) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

/** Poll fn every ms while active and the tab is visible. */
function usePoll(active, ms, fn) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    if (!active) return undefined;
    const tick = () => document.visibilityState === 'visible' && ref.current();
    const t = setInterval(tick, ms);
    window.addEventListener('focus', tick);
    return () => { clearInterval(t); window.removeEventListener('focus', tick); };
  }, [active, ms]);
}

const INVITE_TEXT = {
  sent: 'Link sent, not opened yet', opened: 'Patient opened the link', expired: 'Link expired',
  replaced: 'Link replaced by a newer one', connected: 'Connected through this link',
};
const fmtDT = (iso) => new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

/** One line about the latest invite: when it was sent and what happened to it. */
export function InviteLine({ invite }) {
  if (!invite) return null;
  const t = invite.state;
  return (
    <span className={`small ${t === 'expired' ? 'error' : 'muted'}`}>
      {INVITE_TEXT[t] ?? t} · sent {fmtDT(invite.sent_at)}
      {t === 'opened' && invite.opened_at && ` · opened ${fmtDT(invite.opened_at)}`}
      {(t === 'sent' || t === 'opened') && ` · valid until ${fmtDate(invite.expires_at.slice(0, 10))}`}
      {t === 'expired' && ` · expired ${fmtDate(invite.expires_at.slice(0, 10))}`}
    </span>
  );
}

/** Invite the patient to connect their own account: a link (copy / QR) for the patient's own device.
 *  The clinician never signs in to the vendor. Status changes only when Open Wearables confirms it. */
export function InvitePanel({ patientId, connection, deviceLabel, onChange }) {
  const [c, setC] = useState(connection);
  const [fresh, setFresh] = useState(null); // {link, qr_svg, local_only}: shown once, right after creating
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [copied, setCopied] = useState(false);
  const status = c?.connection_status;

  async function check() {
    try {
      const next = await api(`/patients/${patientId}/connection`);
      setErr(null);
      setC(next);
      if (next.connection_status !== status) onChange?.(next);
    } catch (e) { setErr(e.message); }
  }
  usePoll(status === 'pending', 5000, check);

  async function invite() {
    if (c.invite && ['sent', 'opened'].includes(c.invite.state) &&
        !confirm('Send a new link? The link sent earlier will stop working.')) return;
    setBusy(true); setErr(null); setCopied(false);
    try {
      const r = await api(`/patients/${patientId}/invite`, { method: 'POST' });
      setFresh(r);
      setC((x) => ({ ...x, connection_status: r.connection_status, invite: r.invite, message: null }));
      onChange?.({ ...c, connection_status: r.connection_status });
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  async function copy() {
    try { await navigator.clipboard.writeText(fresh.link); setCopied(true); } catch {
      document.getElementById(`invite-link-${patientId}`)?.select();
    }
  }

  if (!c) return null;
  const hasInvite = !!c.invite;
  return (
    <div className="connect-panel">
      <div className="row">
        <ConnectionBadge status={status} />
        <InviteLine invite={c.invite} />
      </div>
      {status === 'pending' && c.invite?.state !== 'expired' && (
        <p className="small">
          Waiting for the patient to sign in to their own {deviceLabel} account. This page asks Open Wearables every few
          seconds and updates by itself. <button type="button" className="btn small" onClick={check}>Check now</button>
        </p>
      )}
      {c.message && <p className="small error">⚠ {c.message}</p>}
      {err && <p className="small error" role="alert">⚠ {err}</p>}

      {fresh && (
        <div className="invite-box">
          <label htmlFor={`invite-link-${patientId}`} className="small strong">Connection link for the patient</label>
          <div className="row">
            <input id={`invite-link-${patientId}`} className="invite-link" readOnly value={fresh.link} onFocus={(e) => e.target.select()} />
            <button type="button" className="btn" onClick={copy}>{copied ? '✓ Copied' : 'Copy link'}</button>
          </div>
          <img className="qr" alt="QR code of the connection link" width="180" height="180"
            src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(fresh.qr_svg)}`} />
          <p className="small muted">
            Give this to the patient (copy, or let them scan the code). They open it on their own phone or computer and sign in to
            their own {deviceLabel} account. Valid until {fmtDate(fresh.invite.expires_at.slice(0, 10))}. The link is shown only now:
            if it gets lost, send a new one.
          </p>
          {fresh.local_only && (
            <p className="small warn">
              ⚠ This link points to <code>localhost</code>, so it only works on this computer (a phone cannot open it). For a real
              patient, run this app and Open Wearables on public HTTPS addresses.
            </p>
          )}
        </div>
      )}

      {c.can_connect && status !== 'connected' && (
        <button type="button" className={`btn ${hasInvite ? '' : 'primary'}`} onClick={invite} disabled={busy}>
          {hasInvite ? 'Send a new link' : 'Invite patient to connect'}
        </button>
      )}
      {!c.can_connect && <p className="small muted">File import has no device sign-in.</p>}
      <div className="small muted">Open Wearables user: <code>{c.open_wearables_user_id ?? 'created with the first link'}</code></div>
    </div>
  );
}

const JOB_TRIGGER = { manual: 'Sync now', connected: 'first sync after connecting', scheduled: 'scheduled sync' };

/** Sync now + the latest job's progress. Calls onDone when a job finishes so the page reloads its data. */
export function SyncControl({ patientId, initialJob, onDone }) {
  const [job, setJob] = useState(initialJob);
  const [err, setErr] = useState(null);
  const running = job && (job.status === 'queued' || job.status === 'running');
  usePoll(running, 2500, async () => {
    try {
      const { latest_job: j } = await api(`/patients/${patientId}/sync`);
      setJob(j);
      if (j && (j.status === 'done' || j.status === 'error')) onDone?.(j);
    } catch (e) { setErr(e.message); }
  });
  async function syncNow() {
    setErr(null);
    try { setJob(await api(`/patients/${patientId}/sync`, { method: 'POST' })); } catch (e) { setErr(e.message); }
  }
  const counts = job?.counts;
  return (
    <div className="sync-control">
      <button type="button" className="btn primary small" onClick={syncNow} disabled={running}>{running ? 'Syncing…' : 'Sync now'}</button>
      {job && (
        <div className="small" role="status">
          {running && <><span className="spinner" aria-hidden /> {job.stage}</>}
          {job.status === 'done' && (
            <span className="ok">✓ Synced {relTime(job.finished_at)} ({JOB_TRIGGER[job.trigger] ?? job.trigger})</span>
          )}
          {job.status === 'error' && <span className="error">⚠ Sync failed {relTime(job.finished_at)}: {job.error}</span>}
          {job.status === 'done' && counts && (
            <div className="muted">
              {counts.heart_rate_samples} HR samples · {counts.sleep_sessions} sleeps · {counts.nightly_values} nightly values ·{' '}
              {counts.daily_activity_values} activity values · {counts.workouts} workouts · {counts.scores} scores
            </div>
          )}
          {counts?.note && <div className="muted">ℹ {counts.note}</div>}
        </div>
      )}
      {err && <div className="small error" role="alert">⚠ {err}</div>}
    </div>
  );
}

export function Workouts({ list }) {
  if (!list) return null;
  return (
    <section className="card" id="sec-workouts">
      <div className="card-head"><h2>Workouts</h2><span className="small muted">From Open Wearables · newest first</span></div>
      {list.length === 0 ? <p className="small muted">No workouts recorded in this period.</p> : (
        <div className="table-scroll">
          <table className="overview">
            <thead><tr><th>Date</th><th>Type</th><th className="num">Duration</th><th className="num">Avg HR</th><th className="num">Max HR</th><th className="num">Energy</th><th className="num">Distance</th></tr></thead>
            <tbody>
              {list.map((w) => (
                <tr key={w.start}>
                  <td>{fmtDate(w.start.slice(0, 10), { weekday: 'short', day: 'numeric', month: 'short' })} {fmtTime(w.start)}</td>
                  <td>{(w.type || 'workout').replace(/_/g, ' ')}</td>
                  <td className="num">{w.duration_seconds != null ? fmtHM(w.duration_seconds / 60) : '—'}</td>
                  <td className="num">{w.heart_rate_avg != null ? `${Math.round(w.heart_rate_avg)} bpm` : '—'}</td>
                  <td className="num">{w.heart_rate_max != null ? `${Math.round(w.heart_rate_max)} bpm` : '—'}</td>
                  <td className="num">{w.energy_burned != null ? `${Math.round(w.energy_burned)} kcal` : '—'}</td>
                  <td className="num">{w.distance != null ? `${(w.distance / 1000).toFixed(2)} km` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** One day's continuous heart rate (UTC), with the gaps read as "not worn" shaded. */
export function DayHeartRate({ patientId, date }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    setD(null); setErr(null);
    api(`/patients/${patientId}/heart-rate?day=${date}`).then(setD).catch((e) => setErr(e.message));
  }, [patientId, date]);
  if (err) return <div className="small error">{err}</div>;
  if (!d) return <div className="small muted">Loading heart rate…</div>;
  if (!d.samples.length) return <div className="small muted">No continuous heart rate this day.</div>;
  const W = 300, H = 64, t0 = Date.parse(`${date}T00:00:00Z`), span = 86400000;
  const x = (iso) => ((Date.parse(iso) - t0) / span) * W;
  const vals = d.samples.map((s) => s.bpm);
  const lo = Math.min(...vals) - 3, hi = Math.max(...vals) + 3;
  const y = (v) => H - 4 - ((v - lo) / (hi - lo)) * (H - 8);
  // break the line wherever the device was not worn
  const worn = d.worn.map((w) => [Date.parse(w.start), Date.parse(w.end)]);
  const segs = [];
  let cur = [];
  d.samples.forEach((s, i) => {
    const prev = d.samples[i - 1];
    const a = prev && Date.parse(prev.t), b = Date.parse(s.t);
    if (prev && !worn.some(([ws, we]) => ws <= a && b <= we)) { if (cur.length) segs.push(cur); cur = []; }
    cur.push(`${x(s.t).toFixed(1)},${y(s.bpm).toFixed(1)}`);
  });
  if (cur.length) segs.push(cur);
  return (
    <div className="day-hr">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img"
        aria-label={`Heart rate ${Math.min(...vals)} to ${Math.max(...vals)} bpm; worn ${fmtHM(d.worn_minutes)} of 24 h`}>
        <rect x="0" y="0" width={W} height={H} className="hr-notworn" />
        {d.worn.map((w) => <rect key={w.start} x={x(w.start)} y="0" width={Math.max(0.5, x(w.end) - x(w.start))} height={H} className="hr-worn" />)}
        {segs.map((s, i) => <polyline key={i} points={s.join(' ')} fill="none" stroke="var(--series-1)" strokeWidth="1" />)}
        {[6, 12, 18].map((h) => <line key={h} x1={(h / 24) * W} x2={(h / 24) * W} y1={H - 3} y2={H} stroke="var(--axis)" />)}
      </svg>
      <div className="small muted">
        00–24 h UTC · {Math.round(Math.min(...vals))}–{Math.round(Math.max(...vals))} bpm · worn {fmtHM(d.worn_minutes)} (white),
        not worn (grey) where samples stop for longer than the device's usual interval
      </div>
    </div>
  );
}
