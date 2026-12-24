// Overview filter panel. Filters are applied on the server (/api/overview?...), kept in the URL so a
// view can be bookmarked, and can be saved by name per clinician.
import { useEffect, useState } from 'react';
import { api } from './api.js';
import { CONNECTION_LABEL, DEVICE_LABEL, describeRule } from './format.js';
import { SEX_LABEL } from './Medical.jsx';

const RANGES = [
  ['dts', 'Days to surgery'], ['dss', 'Days since surgery'], ['dip', 'Days in program'],
  ['age', 'Age (years)'], ['weight', 'Weight (kg)'], ['bmi', 'BMI'],
];
const LISTS = ['flag', 'sex', 'provider', 'status'];

export function readQuery() {
  const h = window.location.hash;
  return h.includes('?') ? h.slice(h.indexOf('?') + 1) : '';
}

export function writeQuery(q) {
  const base = window.location.hash.split('?')[0] || '#/';
  window.history.replaceState(null, '', `${window.location.pathname}${base}${q ? `?${q}` : ''}`);
}

const toForm = (q) => {
  const p = new URLSearchParams(q);
  const f = { wear_days: p.get('wear_days') || '7', wear_below: p.get('wear_below') || '' };
  LISTS.forEach((k) => { f[k] = (p.get(k) || '').split(',').filter(Boolean); });
  RANGES.forEach(([k]) => { f[`${k}_min`] = p.get(`${k}_min`) ?? ''; f[`${k}_max`] = p.get(`${k}_max`) ?? ''; });
  return f;
};

const toQuery = (f) => {
  const p = new URLSearchParams();
  LISTS.forEach((k) => f[k].length && p.set(k, f[k].join(',')));
  RANGES.forEach(([k]) => ['min', 'max'].forEach((e) => f[`${k}_${e}`] !== '' && p.set(`${k}_${e}`, f[`${k}_${e}`])));
  if (f.wear_below !== '') { p.set('wear_below', f.wear_below); p.set('wear_days', f.wear_days); }
  return p.toString();
};

export default function FilterPanel({ query, onApply, result, rules, metricByKey }) {
  const [open, setOpen] = useState(!!query);
  const [f, setF] = useState(() => toForm(query));
  const [saved, setSaved] = useState([]);
  const [msg, setMsg] = useState(null);
  useEffect(() => { setF(toForm(query)); }, [query]);
  useEffect(() => { api('/filters').then(setSaved).catch(() => {}); }, []);

  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));
  const toggle = (k, v) => setF((x) => ({ ...x, [k]: x[k].includes(v) ? x[k].filter((y) => y !== v) : [...x[k], v] }));
  const anyFlag = f.flag.includes('any');
  const apply = (e) => { e?.preventDefault(); setMsg(null); onApply(toQuery(f)); };
  const clear = () => { setMsg(null); onApply(''); };

  async function save() {
    const q = toQuery(f);
    if (!q) return setMsg({ error: true, text: 'Set at least one filter first.' });
    const name = window.prompt('Name for this filter set:');
    if (!name) return;
    try {
      await api('/filters', { method: 'POST', body: { name, query: q } });
      setSaved(await api('/filters'));
      onApply(q);
      setMsg({ text: `Saved as “${name.trim()}”.` });
    } catch (ex) { setMsg({ error: true, text: ex.message }); }
  }
  async function remove(id) {
    await api(`/filters/${id}`, { method: 'DELETE' });
    setSaved(await api('/filters'));
  }

  const active = !!query;
  return (
    <section className={`card filter-panel ${active ? 'is-active' : ''}`} aria-label="Patient filters">
      <div className="fp-head">
        <button type="button" className="btn small" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? '▾' : '▸'} Filters{active ? ' (on)' : ''}
        </button>
        <span className="small" role="status">
          {result && (active ? <><strong>{result.matched}</strong> of {result.total} patients match</> : <span className="muted">{result.total} patients · no filters</span>)}
        </span>
        {active && <button type="button" className="btn small ghost" onClick={clear}>Clear filters</button>}
        <span className="spacer" />
        {saved.length > 0 && (
          <select aria-label="Saved filters" value="" onChange={(e) => { const s = saved.find((x) => String(x.id) === e.target.value); if (s) onApply(s.query); }}>
            <option value="">Saved filters…</option>
            {saved.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        )}
      </div>

      {open && (
        <form onSubmit={apply} className="fp-body">
          <fieldset className="fp-group">
            <legend>Flags</legend>
            <label className="check small"><input type="checkbox" checked={anyFlag} onChange={() => set('flag', anyFlag ? [] : ['any'])} /> Any active flag</label>
            {!anyFlag && rules.map((r) => (
              <label key={r.id} className="check small">
                <input type="checkbox" checked={f.flag.includes(r.id)} onChange={() => toggle('flag', r.id)} /> {describeRule(r, metricByKey[r.metric])}
              </label>
            ))}
          </fieldset>

          <fieldset className="fp-group fp-ranges">
            <legend>Ranges (min – max)</legend>
            {RANGES.map(([k, label]) => (
              <div key={k} className="fp-range">
                <span className="small">{label}</span>
                <input type="number" inputMode="decimal" aria-label={`${label} minimum`} value={f[`${k}_min`]} onChange={(e) => set(`${k}_min`, e.target.value)} />
                <span className="muted">–</span>
                <input type="number" inputMode="decimal" aria-label={`${label} maximum`} value={f[`${k}_max`]} onChange={(e) => set(`${k}_max`, e.target.value)} />
              </div>
            ))}
          </fieldset>

          <fieldset className="fp-group">
            <legend>Sex</legend>
            {Object.entries(SEX_LABEL).map(([k, l]) => (
              <label key={k} className="check small"><input type="checkbox" checked={f.sex.includes(k)} onChange={() => toggle('sex', k)} /> {l}</label>
            ))}
            <legend className="fp-sub">Device</legend>
            {Object.entries(DEVICE_LABEL).map(([k, l]) => (
              <label key={k} className="check small"><input type="checkbox" checked={f.provider.includes(k)} onChange={() => toggle('provider', k)} /> {l}</label>
            ))}
          </fieldset>

          <fieldset className="fp-group">
            <legend>Connection</legend>
            {Object.entries(CONNECTION_LABEL).map(([k, l]) => (
              <label key={k} className="check small"><input type="checkbox" checked={f.status.includes(k)} onChange={() => toggle('status', k)} /> {l}</label>
            ))}
            <legend className="fp-sub">Data quality</legend>
            <div className="small fp-wear">
              Wear below <input type="number" min={1} max={100} aria-label="Wear below percent" value={f.wear_below} onChange={(e) => set('wear_below', e.target.value)} /> %
              in the last <select aria-label="Wear period" value={f.wear_days} onChange={(e) => set('wear_days', e.target.value)}>
                <option value="7">7 days</option><option value="30">30 days</option>
              </select>
            </div>
          </fieldset>

          <div className="fp-actions">
            <button className="btn primary">Apply filters</button>
            <button type="button" className="btn" onClick={save}>Save filter set…</button>
            {active && <button type="button" className="btn ghost" onClick={clear}>Clear</button>}
            {msg && <span className={`small ${msg.error ? 'error' : 'ok'}`} role="alert">{msg.text}</span>}
            <span className="small muted">All filters must match (AND); several ticks in one filter mean any of them (OR). Patients with no value for a range are left out.</span>
          </div>
          {saved.length > 0 && (
            <div className="small fp-saved">
              Saved: {saved.map((s) => (
                <span key={s.id} className="tag">
                  <button type="button" className="linklike" onClick={() => onApply(s.query)}>{s.name}</button>
                  <button type="button" className="linklike" aria-label={`Delete saved filter ${s.name}`} onClick={() => remove(s.id)}>✕</button>
                </span>
              ))}
            </div>
          )}
        </form>
      )}
    </section>
  );
}
