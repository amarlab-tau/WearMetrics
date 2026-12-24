// Creating groups and patients: the two modals and a short confirmation toast.
import { useEffect, useId, useRef, useState } from 'react';
import { api } from './api.js';
import { todayISO } from './format.js';
import { MedicalFields, checkMedical } from './Medical.jsx';

/** Native <dialog>: focus is trapped, Esc closes, the page behind is inert. */
export function Modal({ title, onClose, children }) {
  const ref = useRef(null);
  const hid = useId();
  useEffect(() => {
    const d = ref.current;
    d.showModal();
    return () => d.open && d.close();
  }, []);
  return (
    <dialog ref={ref} className="modal" aria-labelledby={hid} onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <div className="modal-head">
        <h2 id={hid}>{title}</h2>
        <button type="button" className="icon" aria-label="Close" onClick={onClose}>✕</button>
      </div>
      {children}
    </dialog>
  );
}

export function FieldRow({ label, hint, error, children, id }) {
  return (
    <div className={`field ${error ? 'has-error' : ''}`}>
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && !error && <div className="small muted" id={`${id}-hint`}>{hint}</div>}
      {error && <div className="small field-error" id={`${id}-err`} role="alert">{error}</div>}
    </div>
  );
}

export const describedBy = (id, error, hint) => (error ? `${id}-err` : hint ? `${id}-hint` : undefined);

export function useSubmit() {
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);
  async function run(fn) {
    setBusy(true); setFormError(null);
    try {
      return await fn();
    } catch (e) {
      const fe = e.errors || {};
      setErrors(fe);
      if (!Object.keys(fe).length) setFormError(e.message);
      return null;
    } finally { setBusy(false); }
  }
  return { errors, setErrors, formError, busy, run };
}

export function GroupModal({ onClose, onCreated }) {
  const id = useId();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const { errors, setErrors, formError, busy, run } = useSubmit();

  async function submit(e) {
    e.preventDefault();
    if (!name.trim()) return setErrors({ name: 'Enter a group name.' });
    const g = await run(() => api('/groups', { method: 'POST', body: { name, description } }));
    if (g) onCreated(g);
  }
  return (
    <Modal title="New group" onClose={onClose}>
      <form onSubmit={submit} noValidate>
        <FieldRow id={`${id}-name`} label="Name" error={errors.name}>
          <input id={`${id}-name`} value={name} maxLength={120} autoFocus required aria-invalid={!!errors.name}
            aria-describedby={describedBy(`${id}-name`, errors.name)}
            onChange={(e) => { setName(e.target.value); setErrors((x) => ({ ...x, name: undefined })); }} />
        </FieldRow>
        <FieldRow id={`${id}-desc`} label="Description (optional)" hint="For example the treatment or programme." error={errors.description}>
          <textarea id={`${id}-desc`} rows={3} value={description} maxLength={500} aria-invalid={!!errors.description}
            aria-describedby={describedBy(`${id}-desc`, errors.description, true)}
            onChange={(e) => setDescription(e.target.value)} />
        </FieldRow>
        <p className="small muted">You become a member of the group you create. An administrator can add other clinicians.</p>
        {formError && <div className="small error" role="alert">{formError}</div>}
        <div className="modal-actions">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy}>Create group</button>
        </div>
      </form>
    </Modal>
  );
}

const NEW_GROUP = '__new';

export function PatientModal({ groups: initialGroups, groupId, providers, onClose, onCreated, onGroupCreated }) {
  const id = useId();
  const [groups, setGroups] = useState(initialGroups);
  const [studyCode, setStudyCode] = useState('');
  const [group, setGroup] = useState(groupId ? String(groupId) : initialGroups.length === 1 ? String(initialGroups[0].id) : '');
  const [provider, setProvider] = useState('');
  const [enrolled, setEnrolled] = useState(todayISO());
  const [newGroup, setNewGroup] = useState(false);
  const [med, setMed] = useState({ weight_measured_on: todayISO() });
  const setMedField = (k, x) => { setMed((o) => ({ ...o, [k]: x })); setErrors((o) => ({ ...o, [k]: undefined })); };
  const { errors, setErrors, formError, busy, run } = useSubmit();
  const clear = (k) => setErrors((x) => ({ ...x, [k]: undefined }));

  function check() {
    const e = {};
    if (!studyCode.trim()) e.study_code = 'Enter a study code.';
    else if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$/.test(studyCode.trim()))
      e.study_code = "Use 1–40 letters, digits, '.', '_' or '-', starting with a letter or digit (a pseudonymous code, not a name).";
    if (!group) e.group_id = 'Choose a group.';
    if (!provider) e.device_provider = 'Choose a device provider.';
    if (enrolled && enrolled > todayISO()) e.enrolled_on = 'Program join date cannot be in the future.';
    Object.assign(e, checkMedical(med));
    setErrors(e);
    return !Object.keys(e).length;
  }
  async function submit(e) {
    e.preventDefault();
    if (!check()) return;
    const p = await run(() => api('/patients', {
      method: 'POST',
      body: {
        study_code: studyCode.trim(), group_id: Number(group), device_provider: provider, enrolled_on: enrolled || null,
        // Optional medical details: only the ones filled in.
        ...Object.fromEntries(Object.entries(med)
          .filter(([k, x]) => x !== '' && x != null && !(k === 'weight_measured_on' && !med.weight_kg))
          .map(([k, x]) => [k, ['birth_year', 'height_cm', 'weight_kg'].includes(k) ? Number(x) : x])),
      },
    }));
    if (p) onCreated(p, groups.find((g) => g.id === p.group_id));
  }

  return (
    <>
      <Modal title="Add patient" onClose={onClose}>
        <form onSubmit={submit} noValidate>
          <FieldRow id={`${id}-code`} label="Study code" error={errors.study_code}
            hint="Pseudonymous, e.g. CR-12. Do not enter names, ID numbers or contact details.">
            <input id={`${id}-code`} value={studyCode} maxLength={40} autoFocus autoComplete="off" spellCheck={false}
              aria-invalid={!!errors.study_code} aria-describedby={describedBy(`${id}-code`, errors.study_code, true)}
              onChange={(e) => { setStudyCode(e.target.value); clear('study_code'); }} />
          </FieldRow>
          <FieldRow id={`${id}-group`} label="Group" error={errors.group_id}>
            <select id={`${id}-group`} value={group} aria-invalid={!!errors.group_id}
              aria-describedby={describedBy(`${id}-group`, errors.group_id)}
              onChange={(e) => {
                clear('group_id');
                if (e.target.value === NEW_GROUP) setNewGroup(true);
                else setGroup(e.target.value);
              }}>
              <option value="">Choose a group…</option>
              {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
              <option value={NEW_GROUP}>+ New group…</option>
            </select>
          </FieldRow>
          <FieldRow id={`${id}-prov`} label="Device provider" error={errors.device_provider}
            hint="The patient's one wearable. It is connected later, through Open Wearables.">
            <select id={`${id}-prov`} value={provider} aria-invalid={!!errors.device_provider}
              aria-describedby={describedBy(`${id}-prov`, errors.device_provider, true)}
              onChange={(e) => { setProvider(e.target.value); clear('device_provider'); }}>
              <option value="">Choose a provider…</option>
              {providers.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
            </select>
          </FieldRow>
          <FieldRow id={`${id}-enr`} label="Program join date" error={errors.enrolled_on}>
            <input id={`${id}-enr`} type="date" value={enrolled} max={todayISO()} aria-invalid={!!errors.enrolled_on}
              aria-describedby={describedBy(`${id}-enr`, errors.enrolled_on)}
              onChange={(e) => { setEnrolled(e.target.value); clear('enrolled_on'); }} />
          </FieldRow>
          <details className="med-details" open={Object.keys(errors).some((k) => k in med || ['birth_year', 'sex', 'height_cm', 'weight_kg', 'surgery_date', 'surgery_type', 'clinical_notes'].includes(k))}>
            <summary>Medical details (optional)</summary>
            <MedicalFields v={med} set={setMedField} errors={errors} withJoin={false} />
          </details>
          {formError && <div className="small error" role="alert">{formError}</div>}
          <div className="modal-actions">
            <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
            <button className="btn primary" disabled={busy}>Add patient</button>
          </div>
        </form>
      </Modal>
      {newGroup && (
        <GroupModal onClose={() => setNewGroup(false)} onCreated={(g) => {
          setGroups((gs) => [...gs, g].sort((a, b) => a.name.localeCompare(b.name)));
          setGroup(String(g.id));
          setNewGroup(false);
          onGroupCreated?.(g);
        }} />
      )}
    </>
  );
}

export function Toast({ text, onDone }) {
  useEffect(() => {
    if (!text) return undefined;
    const t = setTimeout(onDone, 6000);
    return () => clearTimeout(t);
  }, [text, onDone]);
  return <div className="toast-region" role="status" aria-live="polite">{text && <div className="toast">✓ {text}</div>}</div>;
}
