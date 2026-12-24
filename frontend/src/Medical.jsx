// Medical summary card, its edit form, weight history and change log.
import { useId, useState } from 'react';
import { api } from './api.js';
import { fmtDate, todayISO } from './format.js';
import { FieldRow, Modal, describedBy } from './Manage.jsx';

export const SEX_LABEL = { female: 'Female', male: 'Male', other: 'Other', unknown: 'Unknown' };
const FIELD_LABEL = {
  birth_year: 'Birth year', sex: 'Sex', height_cm: 'Height', weight_kg: 'Weight', surgery_type: 'Surgery',
  surgery_date: 'Surgery date', clinical_notes: 'Notes', program_join_date: 'Program join date',
};
const d = (iso) => (iso ? fmtDate(iso, { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

export function MedicalCard({ patientId, medical, onChange }) {
  const [m, setM] = useState(medical);
  const [edit, setEdit] = useState(false);
  const [showLog, setShowLog] = useState(false);
  const s = m.summary;
  const update = (next) => { setM(next); onChange?.(next); };
  const surgery = s.surgery_date
    ? s.days_to_surgery != null
      ? (s.days_to_surgery === 0 ? 'today' : `in ${plural(s.days_to_surgery, 'day')}`)
      : `${plural(s.days_since_surgery, 'day')} ago`
    : null;
  return (
    <section className="card medical" aria-label="Medical summary">
      <div className="card-head">
        <h2>Medical summary</h2>
        <div className="head-actions">
          <button type="button" className="btn small" onClick={() => setShowLog((x) => !x)} aria-expanded={showLog}>
            History ({m.changes.length})
          </button>
          <button type="button" className="btn small primary" onClick={() => setEdit(true)}>Edit</button>
        </div>
      </div>
      <div className="med-grid">
        <Item label="Age">{s.age != null ? <>{s.age} <span className="muted small">(born {s.birth_year})</span></> : '—'}</Item>
        <Item label="Sex">{SEX_LABEL[s.sex] ?? '—'}</Item>
        <Item label="Weight">{s.weight_kg != null ? <>{s.weight_kg} kg <span className="muted small">{d(s.weight_measured_on)}</span></> : '—'}</Item>
        <Item label="BMI">{s.bmi ?? '—'}{s.bmi != null && <span className="muted small"> · height {s.height_cm} cm</span>}{s.bmi == null && s.height_cm != null && <span className="muted small"> (height {s.height_cm} cm, no weight)</span>}</Item>
        <Item label={s.days_since_surgery != null ? 'Days since surgery' : 'Days to surgery'} strong>
          {s.surgery_date ? (s.days_to_surgery ?? s.days_since_surgery) : '—'}
          {surgery && <span className="muted small"> · {d(s.surgery_date)}{s.surgery_type ? ` · ${s.surgery_type}` : ''}</span>}
        </Item>
        <Item label="Days in program" strong>{s.days_in_program ?? '—'}<span className="muted small"> · joined {d(s.program_join_date)}</span></Item>
      </div>
      {s.clinical_notes && <p className="med-notes small"><strong>Notes:</strong> {s.clinical_notes}</p>}
      {showLog && <ChangeLog changes={m.changes} weights={m.weights} />}
      {edit && <MedicalForm patientId={patientId} m={m} onClose={() => setEdit(false)} onSaved={(next) => { update(next); setEdit(false); }} />}
    </section>
  );
}

function Item({ label, children, strong }) {
  return <div className="med-item"><div className="small muted">{label}</div><div className={strong ? 'med-big' : ''}>{children}</div></div>;
}

function ChangeLog({ changes, weights }) {
  return (
    <div className="med-log">
      {weights.length > 0 && (
        <p className="small"><strong>Weight history:</strong> {weights.map((w) => `${w.weight_kg} kg (${d(w.measured_on)})`).join(' · ')}</p>
      )}
      <table className="small">
        <thead><tr><th>When</th><th>Who</th><th>Field</th><th>Before</th><th>After</th></tr></thead>
        <tbody>
          {changes.length === 0 && <tr><td colSpan={5} className="muted">No changes recorded.</td></tr>}
          {changes.map((c, i) => (
            <tr key={i}>
              <td>{new Date(c.at).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })}</td>
              <td>{c.by ?? 'system'}</td><td>{FIELD_LABEL[c.field] ?? c.field}</td>
              <td className="muted">{c.old ?? '—'}</td><td>{c.new ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const THIS_YEAR = new Date().getFullYear();

/** Client-side checks mirror the server's (app/medical.py); the server's answer is final. */
export function checkMedical(v) {
  const e = {};
  const num = (x) => (x === '' || x == null ? null : Number(x));
  const by = num(v.birth_year), h = num(v.height_cm), w = num(v.weight_kg);
  if (by != null && !(by >= THIS_YEAR - 120 && by <= THIS_YEAR - 1)) e.birth_year = `Birth year must be between ${THIS_YEAR - 120} and ${THIS_YEAR - 1}.`;
  if (h != null && !(h >= 100 && h <= 230)) e.height_cm = 'Height must be 100–230 cm.';
  if (w != null && !(w >= 25 && w <= 350)) e.weight_kg = 'Weight must be 25–350 kg.';
  const today = todayISO();
  if (v.weight_measured_on && v.weight_measured_on > today) e.weight_measured_on = 'Measurement date cannot be in the future.';
  if (v.program_join_date && v.program_join_date > today) e.program_join_date = 'Program join date cannot be in the future.';
  if (v.surgery_date) {
    const y = Number(v.surgery_date.slice(0, 4));
    if (y < THIS_YEAR - 20 || y > THIS_YEAR + 3) e.surgery_date = 'Surgery date must be within the last 20 years or the next 3 years.';
  }
  if ((v.clinical_notes ?? '').length > 1000) e.clinical_notes = 'Notes must be at most 1000 characters.';
  return e;
}

/** The medical fields, shared by the edit form and the Add patient form. */
export function MedicalFields({ v, set, errors, withWeight = true, withJoin = true }) {
  const id = useId();
  const field = (k, label, input, hint) => (
    <FieldRow id={`${id}-${k}`} label={label} error={errors[k]} hint={hint}>
      {input({ id: `${id}-${k}`, 'aria-invalid': !!errors[k], 'aria-describedby': describedBy(`${id}-${k}`, errors[k], hint) })}
    </FieldRow>
  );
  const onv = (k) => (e) => set(k, e.target.value);
  return (
    <div className="med-fields">
      <div className="grid2">
        {field('birth_year', 'Birth year', (a) => <input {...a} type="number" inputMode="numeric" min={THIS_YEAR - 120} max={THIS_YEAR - 1} value={v.birth_year ?? ''} onChange={onv('birth_year')} />, 'Year only, no full date of birth.')}
        {field('sex', 'Sex', (a) => (
          <select {...a} value={v.sex ?? ''} onChange={onv('sex')}>
            <option value="">Not recorded</option>
            {Object.entries(SEX_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        ))}
        {field('height_cm', 'Height (cm)', (a) => <input {...a} type="number" step="0.1" min={100} max={230} value={v.height_cm ?? ''} onChange={onv('height_cm')} />)}
        {withWeight && field('weight_kg', 'Weight (kg)', (a) => <input {...a} type="number" step="0.1" min={25} max={350} value={v.weight_kg ?? ''} onChange={onv('weight_kg')} />,
          'A new weight is added to the history.')}
        {withWeight && field('weight_measured_on', 'Weight measured on', (a) => <input {...a} type="date" max={todayISO()} value={v.weight_measured_on ?? ''} onChange={onv('weight_measured_on')} />)}
        {field('surgery_type', 'Surgery', (a) => <input {...a} maxLength={120} value={v.surgery_type ?? ''} onChange={onv('surgery_type')} placeholder="e.g. CABG" />)}
        {field('surgery_date', 'Surgery date (planned or done)', (a) => <input {...a} type="date" value={v.surgery_date ?? ''} onChange={onv('surgery_date')} />)}
        {withJoin && field('program_join_date', 'Program join date', (a) => <input {...a} type="date" max={todayISO()} value={v.program_join_date ?? ''} onChange={onv('program_join_date')} />)}
      </div>
      {field('clinical_notes', 'Clinical notes', (a) => <textarea {...a} rows={3} maxLength={1000} value={v.clinical_notes ?? ''} onChange={onv('clinical_notes')} />,
        'Short notes. No names, ID numbers or contact details.')}
    </div>
  );
}

function MedicalForm({ patientId, m, onClose, onSaved }) {
  const s = m.summary;
  const initial = {
    birth_year: s.birth_year ?? '', sex: s.sex ?? '', height_cm: s.height_cm ?? '', surgery_type: s.surgery_type ?? '',
    surgery_date: s.surgery_date ?? '', program_join_date: s.program_join_date ?? '', clinical_notes: s.clinical_notes ?? '',
    weight_kg: '', weight_measured_on: todayISO(),
  };
  const [v, setV] = useState(initial);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k, x) => { setV((o) => ({ ...o, [k]: x })); setErrors((o) => ({ ...o, [k]: undefined })); };

  async function save(e) {
    e.preventDefault();
    const errs = checkMedical(v);
    setErrors(errs);
    if (Object.keys(errs).length) return;
    // Send only what changed; an emptied field is sent as null (cleared).
    const body = {};
    for (const k of ['birth_year', 'sex', 'height_cm', 'surgery_type', 'surgery_date', 'program_join_date', 'clinical_notes']) {
      if (String(v[k] ?? '') !== String(initial[k] ?? '')) {
        body[k] = v[k] === '' ? null : ['birth_year'].includes(k) ? Number(v[k]) : k === 'height_cm' ? Number(v[k]) : v[k];
      }
    }
    setBusy(true); setFormError(null);
    try {
      let next = m;
      if (Object.keys(body).length) next = await api(`/patients/${patientId}/medical`, { method: 'PUT', body });
      if (v.weight_kg !== '') {
        next = await api(`/patients/${patientId}/weights`, { method: 'POST', body: { weight_kg: Number(v.weight_kg), measured_on: v.weight_measured_on || null } });
      }
      onSaved(next);
    } catch (ex) {
      setErrors(ex.errors || {});
      if (!Object.keys(ex.errors || {}).length) setFormError(ex.message);
    } finally { setBusy(false); }
  }
  return (
    <Modal title="Edit medical summary" onClose={onClose}>
      <form onSubmit={save} noValidate>
        <MedicalFields v={v} set={set} errors={errors} />
        <p className="small muted">Every change is recorded with your name and the time.</p>
        {formError && <div className="small error" role="alert">{formError}</div>}
        <div className="modal-actions">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy}>Save</button>
        </div>
      </form>
    </Modal>
  );
}
