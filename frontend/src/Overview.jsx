import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from './api.js';
import { go } from './App.jsx';
import { CONNECTION_LABEL, DEVICE_LABEL, describeRule, fmtDate, fmtDelta, fmtValue, isStale, relTime } from './format.js';
import { GroupModal, PatientModal, Toast } from './Manage.jsx';
import { InviteLine } from './Connect.jsx';
import FilterPanel, { readQuery, writeQuery } from './FilterPanel.jsx';

const SORTS = {
  flags: { label: 'Flags (most first)', fn: (a, b) => b.flags.length - a.flags.length || a.label.localeCompare(b.label) },
  label: { label: 'Patient', fn: (a, b) => a.label.localeCompare(b.label) },
  sync: { label: 'Last sync (oldest first)', fn: (a, b) => new Date(a.device.last_synced_at) - new Date(b.device.last_synced_at) },
  wear: { label: 'Days with data, last 7 (fewest first)', fn: (a, b) => a.wear7.ok - b.wear7.ok || b.wear7.missing - a.wear7.missing },
};

export default function Overview({ catalog, me }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [q, setQ] = useState('');
  const [device, setDevice] = useState('');
  const [group, setGroup] = useState('');
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [sort, setSort] = useState({ key: 'flags', dir: 1 });

  const [modal, setModal] = useState(null); // {kind: 'group'} | {kind: 'patient', groupId}
  const [toast, setToast] = useState(null);
  const clearToast = useCallback(() => setToast(null), []);
  const canCreate = me?.role === 'clinician';
  const reveal = (gid) => requestAnimationFrame(() =>
    document.getElementById(`group-${gid}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }));

  const [fq, setFq] = useState(readQuery);   // server-side filter query, mirrored in the URL
  const load = useCallback(() => api(`/overview${fq ? `?${fq}` : ''}`).then((d) => { setErr(null); setData(d); })
    .catch((e) => setErr(e.message)), [fq]);
  const applyFilters = (q) => { writeQuery(q); setFq(q); };
  useEffect(() => { load(); }, [load]);

  const metricByKey = useMemo(() => Object.fromEntries(catalog.metrics.map((m) => [m.key, m])), [catalog]);

  if (err && !data) return (
    <div className="card error" role="alert">{err}{' '}
      {fq && <button className="btn small" onClick={() => applyFilters('')}>Clear filters</button>}
    </div>
  );
  if (!data) return <div className="center muted">Loading patients…</div>;
  const modals = (
    <>
      {modal?.kind === 'group' && (
        <GroupModal onClose={() => setModal(null)} onCreated={(g) => {
          setModal(null); setGroup('');
          load().then(() => reveal(g.id));
          setToast(`Group “${g.name}” created.`);
        }} />
      )}
      {modal?.kind === 'patient' && (
        <PatientModal groups={data.groups.map((g) => ({ id: g.id, name: g.name }))} groupId={modal.groupId}
          providers={catalog.patient_providers} onClose={() => setModal(null)} onGroupCreated={() => load()}
          onCreated={(p, g) => {
            setModal(null);
            load().then(() => reveal(p.group_id));
            setToast(`${p.study_code} added to ${g?.name ?? 'the group'}. Device not connected yet.`);
          }} />
      )}
      <Toast text={toast} onDone={clearToast} />
    </>
  );
  const actions = canCreate && (
    <div className="head-actions">
      <button className="btn" onClick={() => setModal({ kind: 'group' })}>New group</button>
      {data.groups.length > 0 && <button className="btn primary" onClick={() => setModal({ kind: 'patient', groupId: group || null })}>Add patient</button>}
    </div>
  );

  if (!data.groups.length)
    return (
      <div>
        <div className="page-head"><div><h1>Patients</h1></div>{actions}</div>
        <div className="card empty">
          {canCreate ? 'You are not a member of any group yet. Create a group to get started, or ask an administrator to add you to one.'
            : 'No treatment groups are assigned to your account. Ask an administrator to assign you to a group.'}
        </div>
        {modals}
      </div>
    );

  const sortFn = (a, b) => {
    if (sort.key.startsWith('m:')) {
      const k = sort.key.slice(2);
      const va = a.metrics[k]?.delta_pct ?? a.metrics[k]?.delta, vb = b.metrics[k]?.delta_pct ?? b.metrics[k]?.delta;
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (va - vb) * sort.dir;
    }
    return SORTS[sort.key].fn(a, b) * sort.dir;
  };
  const header = (key, label, cls = '') => (
    <th className={`sortable ${cls}`} aria-sort={sort.key === key ? (sort.dir > 0 ? 'ascending' : 'descending') : 'none'}>
      <button onClick={() => setSort((s) => ({ key, dir: s.key === key ? -s.dir : 1 }))}>
        {label} {sort.key === key ? (sort.dir > 0 ? '↓' : '↑') : ''}
      </button>
    </th>
  );

  const total = data.groups.reduce((n, g) => n + g.patients.length + g.awaiting.length, 0);
  const awaitingTotal = data.groups.reduce((n, g) => n + g.awaiting.length, 0);
  const flagged = data.groups.reduce((n, g) => n + g.patients.filter((p) => p.flags.length).length, 0);

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Patients</h1>
          <div className="muted small">
            {total} patients in {data.groups.length} group{data.groups.length > 1 ? 's' : ''} · {flagged} with active flags
            {awaitingTotal > 0 && <> · {awaitingTotal} awaiting device connection</>} · data through{' '}
            {new Date(data.as_of + 'T12:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}
          </div>
        </div>
        {actions}
      </div>

      {err && <div className="card error small" role="alert">⚠ {err}</div>}
      <FilterPanel query={fq} onApply={applyFilters} result={data.filter} metricByKey={metricByKey}
        rules={Object.values(Object.fromEntries(data.groups.flatMap((g) => g.settings.flag_rules.filter((r) => r.enabled)).map((r) => [r.id, r])))} />

      <div className="filters" role="toolbar" aria-label="Filters">
        <input type="search" placeholder="Search patient…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search patient" />
        <select value={group} onChange={(e) => setGroup(e.target.value)} aria-label="Group">
          <option value="">All groups</option>
          {data.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
        <select value={device} onChange={(e) => setDevice(e.target.value)} aria-label="Device">
          <option value="">All devices</option>
          {Object.entries(DEVICE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <label className="check"><input type="checkbox" checked={flaggedOnly} onChange={(e) => setFlaggedOnly(e.target.checked)} /> Flagged only</label>
        <select value={sort.key.startsWith('m:') ? '' : sort.key} onChange={(e) => setSort({ key: e.target.value, dir: 1 })} aria-label="Sort">
          {sort.key.startsWith('m:') && <option value="">Sorted by {metricByKey[sort.key.slice(2)]?.short} change</option>}
          {Object.entries(SORTS).map(([k, s]) => <option key={k} value={k}>Sort: {s.label}</option>)}
        </select>
      </div>

      {data.groups.filter((g) => !group || String(g.id) === group).map((g) => {
        const rows = g.patients
          .filter((p) => !q || p.label.toLowerCase().includes(q.toLowerCase()))
          .filter((p) => !device || p.device.provider === device)
          .filter((p) => !flaggedOnly || p.flags.length)
          .sort(sortFn);
        const waiting = flaggedOnly ? [] : g.awaiting
          .filter((p) => !q || p.label.toLowerCase().includes(q.toLowerCase()))
          .filter((p) => !device || p.device_provider === device);
        const nPatients = g.patients.length + g.awaiting.length;
        const nTotal = g.total_patients ?? nPatients;   // before the server-side filters
        const rulesById = Object.fromEntries(g.settings.flag_rules.map((r) => [r.id, r]));
        return (
          <section className="card" key={g.id} id={`group-${g.id}`}>
            <div className="card-head">
              <div>
                <h2>{g.name} <span className="muted small">· {data.filter?.active ? `${nPatients} of ${nTotal}` : nPatients} patient{nTotal === 1 ? '' : 's'}</span></h2>
                <div className="muted small">{g.description}</div>
              </div>
              <div className="head-actions">
                {g.has_override && <span className="tag">Group-specific settings</span>}
                {canCreate && <button className="btn small" onClick={() => setModal({ kind: 'patient', groupId: g.id })}
                  aria-label={`Add patient to ${g.name}`}>+ Add patient</button>}
              </div>
            </div>
            {nPatients === 0 && nTotal > 0 ? (
              <div className="muted small">No patients in this group match the filters.</div>
            ) : nPatients === 0 ? (
              <div className="empty-group">
                <span>No patients yet. Add a patient to get started.</span>
                {canCreate && <button className="btn" onClick={() => setModal({ kind: 'patient', groupId: g.id })}>Add patient</button>}
              </div>
            ) : g.patients.length === 0 ? null : rows.length === 0 ? (
              <div className="muted small">No patients match the filters.</div>
            ) : (
              <div className="table-scroll">
                <table className="overview">
                  <thead>
                    <tr>
                      {header('label', 'Patient')}
                      <th>Device</th>
                      {header('sync', 'Last sync')}
                      {header('wear', 'Last 7 days')}
                      {g.settings.overview_metrics.map((k) => header(`m:${k}`, <>{metricByKey[k]?.short}<span className="th-sub">vs baseline</span></>, 'num'))}
                      {header('flags', 'Flags')}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((p) => (
                      <tr key={p.id} onClick={() => go(`/patients/${p.id}`)} tabIndex={0}
                        onKeyDown={(e) => e.key === 'Enter' && go(`/patients/${p.id}`)}>
                        <td className="strong"><a href={`#/patients/${p.id}`} onClick={(e) => e.stopPropagation()}>{p.label}</a>{p.real && <span className="real-dot" title="Real data via Open Wearables"> ●</span>}</td>
                        <td><DeviceTag device={p.device} /></td>
                        <td className={isStale(p.device.last_synced_at) ? 'stale' : ''}>
                          {isStale(p.device.last_synced_at) && <span aria-hidden>⚠ </span>}
                          {relTime(p.device.last_synced_at)}
                          {isStale(p.device.last_synced_at) && <span className="sr-only"> (stale)</span>}
                        </td>
                        <td><Wear7 w={p.wear7} days={p.wear7_days} /></td>
                        {g.settings.overview_metrics.map((k) => (
                          <td key={k} className="num"><MetricCell m={p.metrics[k]} metric={metricByKey[k]} provider={p.device.provider} /></td>
                        ))}
                        <td>
                          <div className="flag-chips">
                            {p.flags.length === 0 && <span className="muted small">—</span>}
                            {p.flags.map((f) => (
                              <span key={f.rule_id} className="flag-chip" title={`Last matched ${f.last_fired}`}>
                                ⚑ {rulesById[f.rule_id] ? describeRule(rulesById[f.rule_id], metricByKey[rulesById[f.rule_id].metric]) : f.rule_id}
                              </span>
                            ))}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {waiting.length > 0 && <Awaiting list={waiting} />}
            {g.patients.length === 0 && g.awaiting.length > 0 && waiting.length === 0 && <div className="muted small">No patients match the filters.</div>}
          </section>
        );
      })}
      {modals}
      <p className="small muted">
        Values are the latest day with data; "vs baseline" compares with the patient's own 28-day median on the same device.
        Sparklines show the last 30 days with gaps left empty. Flags are active if a rule matched in the last{' '}
        {data.groups[0].settings.flag_lookback_days} days.
      </p>
    </div>
  );
}

/** Registered patients with no device data yet. Kept apart from the data table: "not connected" is not "missing data". */
function Awaiting({ list }) {
  return (
    <div className="awaiting">
      <h3>Awaiting device connection or first data <span className="muted small">({list.length})</span></h3>
      <p className="small muted">Registered, but nothing has been synced from a device yet, so there is no data to show. This is not missing or unworn data.</p>
      <table className="overview awaiting-table">
        <thead><tr><th>Patient</th><th>Device</th><th>Status</th><th>Enrolled</th></tr></thead>
        <tbody>
          {list.map((p) => (
            <tr key={p.id} onClick={() => go(`/patients/${p.id}`)} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && go(`/patients/${p.id}`)}>
              <td className="strong"><a href={`#/patients/${p.id}`} onClick={(e) => e.stopPropagation()}>{p.label}</a></td>
              <td><span className={`device-tag d-${p.device_provider}`}>{p.device_label}</span></td>
              <td><ConnectionBadge status={p.connection_status} />{p.invite && <div><InviteLine invite={p.invite} /></div>}</td>
              <td className="small">{fmtDate(p.enrolled_on, { day: 'numeric', month: 'short', year: 'numeric' })}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ConnectionBadge({ status }) {
  return <span className={`conn-badge conn-${status}`}><span aria-hidden>{status === 'error' ? '⚠' : '○'}</span> {CONNECTION_LABEL[status] ?? status}</span>;
}

export function DeviceTag({ device }) {
  return (
    <span className={`device-tag d-${device.provider}`} title={`${device.device_model} · ${device.connector}`}>
      {device.vendor}
    </span>
  );
}

function Wear7({ w, days }) {
  return (
    <span className="wear7" title={`${w.ok} good · ${w.low_wear} low wear · ${w.missing} no data (oldest → newest)`}>
      <span className="wear7-cells" aria-hidden>{days.map((d) => <i key={d.date} className={d.status} />)}</span>
      <span className="small">{w.ok + w.low_wear}/7{w.missing ? <span className="muted"> · {w.missing} missing</span> : ''}</span>
    </span>
  );
}

function MetricCell({ m, metric, provider }) {
  if (!m) return null;
  if (!m.available) return <span className="na small" title={m.na_reason}>n/a for {DEVICE_LABEL[provider]}</span>;
  if (m.value == null) return <span className="muted small">no data</span>;
  const spec = { unit: m.unit, decimals: m.decimals };
  const delta = fmtDelta(metric, spec, m.delta, m.delta_pct);
  return (
    <div className="mcell" title={`${m.label}${m.days_ago > 0 ? ` · ${m.date}` : ''}`}>
      <div>
        <span className={m.state === 'above' || m.state === 'below' ? 'strong' : ''}>{fmtValue(metric, spec, m.value)}</span>
        {m.days_ago > 0 && <span className="muted small"> · {m.days_ago}d ago</span>}
      </div>
      <div className="mcell-sub">
        <Spark values={m.spark} />
        <span className={`small ${m.state === 'above' || m.state === 'below' ? 'out' : 'muted'}`}>{delta ?? 'baseline building'}</span>
      </div>
    </div>
  );
}

export function Spark({ values, w = 64, h = 18 }) {
  const vals = values.filter((v) => v != null);
  if (vals.length < 2) return <svg width={w} height={h} aria-hidden />;
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const x = (i) => (i / (values.length - 1)) * (w - 2) + 1;
  const y = (v) => h - 2 - ((v - lo) / span) * (h - 4);
  const segs = [];
  let cur = [];
  values.forEach((v, i) => {
    if (v == null) { if (cur.length) segs.push(cur); cur = []; } else cur.push(`${x(i).toFixed(1)},${y(v).toFixed(1)}`);
  });
  if (cur.length) segs.push(cur);
  return (
    <svg width={w} height={h} aria-hidden className="spark">
      {segs.map((s, i) => s.length > 1
        ? <polyline key={i} points={s.join(' ')} fill="none" stroke="var(--series-1)" strokeWidth="1.25" />
        : <circle key={i} cx={s[0].split(',')[0]} cy={s[0].split(',')[1]} r="1.2" fill="var(--series-1)" />)}
    </svg>
  );
}
