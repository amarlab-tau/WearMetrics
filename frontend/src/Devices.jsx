import { useEffect, useMemo, useState } from 'react';
import { api } from './api.js';

const EXTRA = {
  continuous_hr: 'Continuous heart rate', sleep_timeline: 'Sleep stage timeline', workouts: 'Workouts',
  total_energy: 'Total energy (incl. BMR)', day_max_hr: 'Max heart rate (day)', ecg_avg_hr: 'Wrist ECG test: average HR',
};
const VER = { official_docs: 'Official docs', open_wearables: 'Open Wearables', unconfirmed: 'Unconfirmed' };

/** Read-only view of app.provider_capability: what each provider and device model really returns. */
export default function Devices({ catalog }) {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState(null);
  const [provider, setProvider] = useState('');
  useEffect(() => { api('/capabilities').then(setRows).catch((e) => setErr(e.message)); }, []);
  const label = useMemo(() => Object.fromEntries(catalog.metrics.map((m) => [m.key, m.label])), [catalog]);
  if (err) return <div className="card error">{err}</div>;
  if (!rows) return <div className="center muted">Loading…</div>;
  const shown = rows.filter((r) => !provider || r.provider === provider);
  return (
    <div>
      <div className="page-head"><div>
        <h1>Device capabilities</h1>
        <div className="muted small">
          What each provider (and device model, where it matters) really returns. Drives "Not available for this device" and
          what the demo data contains. Model <code>*</code> = all models of that provider; a named model overrides it.
        </div>
      </div></div>
      <div className="filters">
        <select value={provider} onChange={(e) => setProvider(e.target.value)} aria-label="Provider">
          <option value="">All providers</option>
          {[...new Set(rows.map((r) => r.provider))].map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
      </div>
      <section className="card">
        <div className="table-scroll tall">
          <table className="admin caps">
            <thead><tr><th>Provider</th><th>Model</th><th>Metric</th><th>Available</th><th>Vendor field</th><th>Unit</th><th>Granularity</th>
              <th>Algorithm</th><th>Verified</th></tr></thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.id} className={r.available ? '' : 'na-cap'}>
                  <td>{r.provider}</td>
                  <td className="small">{r.device_model}</td>
                  <td>{label[r.metric] ?? EXTRA[r.metric] ?? r.metric}{!label[r.metric] && <div className="small muted">not charted</div>}</td>
                  <td>{r.available ? 'Yes' : <span className="na" title={r.na_reason}>No</span>}
                    {!r.available && <div className="small muted">{r.na_reason}</div>}
                    {r.available && !r.in_demo && <div className="small muted">not in demo data</div>}</td>
                  <td className="small mono">{r.vendor_endpoint && <div>{r.vendor_endpoint}</div>}{r.vendor_field}</td>
                  <td className="small">{r.unit}{r.stored_unit && r.stored_unit !== r.unit ? ` → ${r.stored_unit}` : ''}</td>
                  <td className="small">{r.granularity}</td>
                  <td className="small">{r.algorithm_label}{r.algorithm_owner && <div className="muted">owner: {r.algorithm_owner}</div>}
                    {r.note && <div className="muted">{r.note}</div>}</td>
                  <td className="small nowrap">
                    {r.source_url ? <a href={r.source_url} target="_blank" rel="noreferrer">{VER[r.verification]}</a> : VER[r.verification]}
                    <div className="muted">{r.verified_on}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
