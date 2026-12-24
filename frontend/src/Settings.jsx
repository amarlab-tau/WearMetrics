import { useEffect, useMemo, useState } from 'react';
import { api } from './api.js';
import { describeRule } from './format.js';

const FIELDS = ['default_range_days', 'flag_lookback_days', 'overview_metrics', 'patient_metrics', 'flag_rules'];

export default function SettingsPage({ catalog, me }) {
  const [s, setS] = useState(null);
  const [tab, setTab] = useState('mine');
  const [err, setErr] = useState(null);
  const load = () => api('/settings').then(setS).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);

  if (err) return <div className="card error">{err}</div>;
  if (!s) return <div className="center muted">Loading settings…</div>;
  const group = s.groups.find((g) => `g${g.id}` === tab);

  return (
    <div>
      <div className="page-head"><div><h1>Settings</h1><div className="muted small">Saved to your account. Applies to the group overview and patient pages.</div></div></div>
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'mine'} onClick={() => setTab('mine')}>My defaults</button>
        {s.groups.map((g) => (
          <button key={g.id} role="tab" aria-selected={tab === `g${g.id}`} onClick={() => setTab(`g${g.id}`)}>
            {g.name}{g.override ? ' •' : ''}
          </button>
        ))}
        <button role="tab" aria-selected={tab === 'password'} onClick={() => setTab('password')}>Password</button>
      </div>
      {tab === 'mine' && <Editor key="mine" catalog={catalog} initial={s.mine} defaults={s.defaults} mode="full" hasOwn={s.has_own} onSaved={load} />}
      {group && <Editor key={tab} catalog={catalog} initial={{ ...s.mine, ...(group.override || {}) }} inherited={s.mine}
        overridden={new Set(Object.keys(group.override || {}))} mode="group" group={group} onSaved={load} />}
      {tab === 'password' && <PasswordForm me={me} />}
    </div>
  );
}

function Editor({ catalog, initial, defaults, inherited, overridden, mode, group, hasOwn, onSaved }) {
  const [v, setV] = useState(initial);
  const [on, setOn] = useState(overridden || new Set(FIELDS));
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k, val) => setV((x) => ({ ...x, [k]: val }));
  const isOn = (k) => mode === 'full' || on.has(k);
  const toggle = (k) => setOn((s) => {
    const n = new Set(s);
    if (n.has(k)) { n.delete(k); setV((x) => ({ ...x, [k]: inherited[k] })); } else n.add(k);
    return n;
  });

  async function save() {
    setBusy(true); setMsg(null);
    try {
      if (mode === 'full') await api('/settings', { method: 'PUT', body: v });
      else if (on.size === 0) await api(`/settings/groups/${group.id}`, { method: 'DELETE' });
      else await api(`/settings/groups/${group.id}`, { method: 'PUT', body: Object.fromEntries([...on].map((k) => [k, v[k]])) });
      setMsg({ ok: true, text: 'Saved.' });
      onSaved();
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    } finally { setBusy(false); }
  }
  async function reset() {
    if (mode === 'full') {
      if (!confirm('Reset all your settings to the system defaults?')) return;
      await api('/settings', { method: 'DELETE' });
      setV(defaults);
    } else {
      await api(`/settings/groups/${group.id}`, { method: 'DELETE' });
      setOn(new Set()); setV(inherited);
    }
    setMsg({ ok: true, text: 'Reset.' });
    onSaved();
  }

  const Field = ({ k, title, hint, children }) => (
    <section className={`card setting ${isOn(k) ? '' : 'inherited'}`}>
      <div className="card-head">
        <div><h2>{title}</h2>{hint && <div className="small muted">{hint}</div>}</div>
        {mode === 'group' && (
          <label className="check small"><input type="checkbox" checked={on.has(k)} onChange={() => toggle(k)} /> Override for this group</label>
        )}
      </div>
      <fieldset disabled={!isOn(k)}>{children}</fieldset>
      {!isOn(k) && <div className="small muted">Using your defaults.</div>}
    </section>
  );

  const lineMetrics = catalog.metrics.filter((m) => m.kind === 'line');
  return (
    <div>
      {mode === 'group' && <p className="small muted">Settings ticked "Override" apply only to <strong>{group.name}</strong>; everything else follows your defaults.</p>}
      {mode === 'full' && !hasOwn && <p className="small muted">You are using the system defaults. Any change you save becomes your own default.</p>}

      {Field({ k: 'default_range_days', title: 'Default time range', hint: 'Range a patient page opens with.', children: (
        <div className="seg">{[7, 30, 90].map((r) => <button type="button" key={r} aria-pressed={v.default_range_days === r} onClick={() => set('default_range_days', r)}>{r} days</button>)}</div>
      ) })}

      {Field({ k: 'overview_metrics', title: 'Group overview columns', hint: 'Metrics shown for each patient on the overview, left to right.', children: (
        <MetricList value={v.overview_metrics} options={catalog.metrics.filter((m) => m.overview)} onChange={(x) => set('overview_metrics', x)} />
      ) })}

      {Field({ k: 'patient_metrics', title: 'Patient page metrics', hint: 'Measured metrics on the patient page (table and trends), top to bottom. Vendor scores are not shown there. Removed metrics are hidden.', children: (
        <SectionedMetricList value={v.patient_metrics} options={catalog.metrics.filter((m) => m.raw !== false)}
          sections={catalog.sections.filter((s) => catalog.metrics.some((m) => m.section === s.key && m.raw !== false))}
          onChange={(x) => set('patient_metrics', x)} />
      ) })}

      {Field({ k: 'flag_rules', title: 'Flag rules', hint: 'A patient is flagged when a rule matches. Rules on metrics a device does not provide show as "n/a" for that patient.', children: (
        <>
          <RulesEditor rules={v.flag_rules} metrics={lineMetrics} onChange={(x) => set('flag_rules', x)} />
        </>
      ) })}

      {Field({ k: 'flag_lookback_days', title: 'Flag look-back', hint: 'How recently a rule must have matched for the flag to count as active.', children: (
        <div className="row small">
          Active if matched in the last{' '}
          <input type="number" min={1} max={30} className="num-in" value={v.flag_lookback_days}
            onChange={(e) => set('flag_lookback_days', Number(e.target.value))} /> days
        </div>
      ) })}

      <div className="savebar">
        <button className="btn primary" onClick={save} disabled={busy}>Save</button>
        <button className="btn ghost" onClick={reset} disabled={busy}>{mode === 'full' ? 'Reset to system defaults' : 'Remove group overrides'}</button>
        {msg && <span className={`small ${msg.ok ? 'ok' : 'error'}`} role="status">{msg.text}</span>}
      </div>
    </div>
  );
}

/** Patient page: one ordered list per section; stored as one flat list in section order. */
function SectionedMetricList({ value, options, sections, onChange }) {
  const sectionOf = Object.fromEntries(options.map((m) => [m.key, m.section]));
  const inSection = (key) => value.filter((k) => sectionOf[k] === key);
  const setSection = (key, list) => onChange(sections.flatMap((s) => (s.key === key ? list : inSection(s.key))));
  return (
    <div className="msections">
      {sections.map((sec) => {
        const opts = options.filter((m) => m.section === sec.key);
        const sel = inSection(sec.key);
        return (
          <div key={sec.key} className="msection">
            <h3>{sec.label} <span className="muted small">{sel.length} of {opts.length} shown</span></h3>
            <MetricList value={sel} options={opts} onChange={(list) => setSection(sec.key, list)}
              empty="Nothing selected: this section is hidden on the patient page." />
          </div>
        );
      })}
    </div>
  );
}

function MetricList({ value, options, onChange, empty = 'No metrics selected.' }) {
  const byKey = Object.fromEntries(options.map((m) => [m.key, m]));
  const list = value.filter((k) => byKey[k]);
  const remaining = options.filter((m) => !list.includes(m.key));
  const move = (i, d) => { const a = [...list]; [a[i], a[i + d]] = [a[i + d], a[i]]; onChange(a); };
  return (
    <div>
      {list.length === 0 ? <p className="small muted">{empty}</p> : (
        <ol className="mlist">
          {list.map((k, i) => (
            <li key={k}>
              <span className="grow">{byKey[k].label}</span>
              <button type="button" className="icon" aria-label={`Move ${byKey[k].label} up`} disabled={i === 0} onClick={() => move(i, -1)}>↑</button>
              <button type="button" className="icon" aria-label={`Move ${byKey[k].label} down`} disabled={i === list.length - 1} onClick={() => move(i, 1)}>↓</button>
              <button type="button" className="icon" aria-label={`Remove ${byKey[k].label}`} onClick={() => onChange(list.filter((x) => x !== k))}>✕</button>
            </li>
          ))}
        </ol>
      )}
      {remaining.length > 0 && (
        <select value="" onChange={(e) => e.target.value && onChange([...list, e.target.value])} aria-label="Add metric">
          <option value="">+ Add metric…</option>
          {remaining.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
        </select>
      )}
    </div>
  );
}

const KIND_LABEL = {
  baseline: 'Change vs baseline', threshold: 'Fixed threshold', outside_band: 'Outside baseline band',
  missing: 'Days with no data', low_wear: 'Low-wear days',
};

function RulesEditor({ rules, metrics, onChange }) {
  const byKey = useMemo(() => Object.fromEntries(metrics.map((m) => [m.key, m])), [metrics]);
  const upd = (i, patch) => onChange(rules.map((r, j) => (j === i ? normalise({ ...r, ...patch }) : r)));
  const add = () => {
    let n = rules.length + 1;
    while (rules.some((r) => r.id === `rule_${n}`)) n++;
    onChange([...rules, normalise({ id: `rule_${n}`, enabled: true, kind: 'baseline', metric: 'hrv', direction: 'below', amount: 20, unit: 'pct', consecutive: 1 })]);
  };
  return (
    <div className="table-scroll">
      <table className="rules">
        <thead><tr><th>On</th><th>Type</th><th>Metric</th><th>Condition</th><th>Days</th><th>Reads as</th><th /></tr></thead>
        <tbody>
          {rules.map((r, i) => (
            <tr key={r.id}>
              <td><input type="checkbox" checked={r.enabled} onChange={(e) => upd(i, { enabled: e.target.checked })} aria-label="Enabled" /></td>
              <td>
                <select value={r.kind} onChange={(e) => upd(i, { kind: e.target.value })}>
                  {Object.entries(KIND_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </td>
              <td>
                {['missing', 'low_wear'].includes(r.kind) ? <span className="muted small">any</span> : (
                  <select value={r.metric} onChange={(e) => upd(i, { metric: e.target.value })}>
                    {metrics.map((m) => <option key={m.key} value={m.key}>{m.short}</option>)}
                  </select>
                )}
              </td>
              <td className="cond">
                {r.kind === 'baseline' && (<>
                  <input type="number" className="num-in" min={0} step="any" value={r.amount ?? ''} onChange={(e) => upd(i, { amount: num(e.target.value) })} />
                  <select value={r.unit} onChange={(e) => upd(i, { unit: e.target.value })}>
                    <option value="pct">%</option><option value="abs">{byKey[r.metric]?.format === 'hm' ? 'min' : byKey[r.metric]?.unit || 'units'}</option>
                  </select>
                  <DirSel r={r} upd={(p) => upd(i, p)} /> <span className="small">baseline</span>
                </>)}
                {r.kind === 'threshold' && (<>
                  <DirSel r={r} upd={(p) => upd(i, p)} />
                  <input type="number" className="num-in" step="any" value={r.amount ?? ''} onChange={(e) => upd(i, { amount: num(e.target.value) })} />
                  <span className="small muted">{byKey[r.metric]?.format === 'hm' ? 'min' : byKey[r.metric]?.unit}</span>
                </>)}
                {r.kind === 'outside_band' && <DirSel r={r} upd={(p) => upd(i, p)} either />}
                {['missing', 'low_wear'].includes(r.kind) && (<>
                  <input type="number" className="num-in" min={1} max={30} value={r.min_days ?? ''} onChange={(e) => upd(i, { min_days: num(e.target.value) })} />
                  <span className="small">or more in</span>
                  <input type="number" className="num-in" min={1} max={30} value={r.window_days ?? ''} onChange={(e) => upd(i, { window_days: num(e.target.value) })} />
                  <span className="small">days</span>
                </>)}
              </td>
              <td>
                {['missing', 'low_wear'].includes(r.kind) ? <span className="muted small">—</span> : (<>
                  <input type="number" className="num-in" min={1} max={14} value={r.consecutive} onChange={(e) => upd(i, { consecutive: num(e.target.value) || 1 })} />
                  <span className="small"> in a row</span>
                </>)}
              </td>
              <td className="small">{describeRule(r, byKey[r.metric])}</td>
              <td><button type="button" className="icon" aria-label="Delete rule" onClick={() => onChange(rules.filter((_, j) => j !== i))}>✕</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="btn ghost" onClick={add}>+ Add rule</button>
    </div>
  );
}

const num = (s) => (s === '' ? null : Number(s));

function DirSel({ r, upd, either }) {
  return (
    <select value={r.direction} onChange={(e) => upd({ direction: e.target.value })}>
      {either && <option value="either">either side</option>}
      <option value="below">{r.kind === 'threshold' ? 'below' : 'below'}</option>
      <option value="above">above</option>
    </select>
  );
}

/** Keep a rule internally consistent when its type changes. */
function normalise(r) {
  const base = { id: r.id, enabled: r.enabled, kind: r.kind, consecutive: r.consecutive || 1 };
  if (r.kind === 'missing' || r.kind === 'low_wear') return { ...base, min_days: r.min_days || 3, window_days: r.window_days || 7 };
  const metric = r.metric || 'hrv';
  if (r.kind === 'outside_band') return { ...base, metric, direction: r.direction || 'either' };
  const direction = r.direction === 'either' || !r.direction ? 'below' : r.direction;
  if (r.kind === 'threshold') return { ...base, metric, direction, amount: r.amount ?? 0 };
  return { ...base, metric, direction, amount: r.amount ?? 10, unit: r.unit || 'pct' };
}

function PasswordForm() {
  const [cur, setCur] = useState('');
  const [nw, setNw] = useState('');
  const [msg, setMsg] = useState(null);
  async function submit(e) {
    e.preventDefault();
    try {
      await api('/auth/password', { method: 'POST', body: { current_password: cur, new_password: nw } });
      setMsg({ ok: true, text: 'Password changed.' }); setCur(''); setNw('');
    } catch (ex) { setMsg({ ok: false, text: ex.message }); }
  }
  return (
    <form className="card narrow" onSubmit={submit}>
      <h2>Change password</h2>
      <label>Current password<input type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} required /></label>
      <label>New password (12+ characters)<input type="password" autoComplete="new-password" minLength={12} value={nw} onChange={(e) => setNw(e.target.value)} required /></label>
      <button className="btn primary">Change password</button>
      {msg && <div className={`small ${msg.ok ? 'ok' : 'error'}`} role="status">{msg.text}</div>}
    </form>
  );
}
