// Clinician feedback page: the patient's care team (contacts only, no logins) and a log of free-text notes.
import { useEffect, useId, useState } from 'react';
import { api } from './api.js';
import { FieldRow, Modal, describedBy, useSubmit } from './Manage.jsx';

const MAX = 5000;
const when = (iso) => new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
const time = (iso) => new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const pad = (x) => String(x).padStart(2, '0');
/** ISO instant -> value for <input type="datetime-local"> in the browser's time zone. */
const toLocalInput = (iso) => { const d = iso ? new Date(iso) : new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };

/** Who a note is from: a care-team member, or the app user who wrote it for themselves. */
const keyOf = (n) => (n.member ? `m:${n.member.id}` : `a:${n.author_username}`);

function clinicians(v, me) {
  const notesBy = {};
  v.notes.forEach((n) => (notesBy[keyOf(n)] ||= []).push(n));             // newest first, as the API sends them
  const list = [];
  v.care_team.forEach((m) => {
    const k = `m:${m.id}`;
    if (m.removed && !notesBy[k]) return;
    list.push({ key: k, name: m.name, role: m.profession_label, contact: m.contact, member: m, removed: m.removed, notes: notesBy[k] || [] });
  });
  const authors = new Map(v.notes.filter((n) => !n.member).map((n) => [n.author_username, n.author]));
  if (me && !authors.has(me.username)) authors.set(me.username, me.display_name);
  authors.forEach((name, u) => list.push({ key: `a:${u}`, name, role: u === me?.username ? 'You · app user' : 'App user', notes: notesBy[`a:${u}`] || [], self: u === me?.username }));
  const latest = (c) => c.notes[0]?.noted_at ?? '';
  return list.sort((x, y) => Number(x.removed) - Number(y.removed) || latest(y).localeCompare(latest(x)) || x.name.localeCompare(y.name));
}

export default function FeedbackPage({ patientId, me }) {
  const [v, setV] = useState(null);
  const [err, setErr] = useState(null);
  const [sel, setSel] = useState(null);          // clinician key
  const [noteId, setNoteId] = useState(null);    // null = that clinician's most recent note
  const [adding, setAdding] = useState(null);    // null | 'new' | member being edited
  useEffect(() => {
    setV(null); setSel(null); setNoteId(null);
    api(`/patients/${patientId}/feedback`).then(setV).catch((e) => setErr(e.message));
  }, [patientId]);
  if (err) return <div className="card error">{err}</div>;
  if (!v) return <div className="center muted">Loading feedback…</div>;

  const list = clinicians(v, me);
  const cur = list.find((c) => c.key === sel) ?? list.find((c) => c.notes.length) ?? list[0];
  const pick = (k) => { setSel(k); setNoteId(null); };
  async function removeMember(m) {
    if (!window.confirm(`Remove ${m.name} (${m.profession_label}) from the care team? Their earlier feedback stays.`)) return;
    setV(await api(`/patients/${patientId}/care-team/${m.id}`, { method: 'DELETE' }));
  }
  function memberSaved(next) {
    if (adding === 'new') {
      const old = new Set(v.care_team.map((m) => m.id));
      const added = next.care_team.find((m) => !old.has(m.id));
      if (added) pick(`m:${added.id}`);
    }
    setV(next); setAdding(null);
  }
  return (
    <div className="fb-layout">
      <section className="card fb-people" aria-label="Clinicians">
        <div className="card-head">
          <h2>Clinicians</h2>
          <button type="button" className="btn small primary" onClick={() => setAdding('new')}>Add clinician</button>
        </div>
        <ul role="listbox" aria-label="Choose a clinician">
          {list.map((c) => (
            <li key={c.key} role="option" aria-selected={c.key === cur?.key} tabIndex={0} className={c.removed ? 'removed' : ''}
              onClick={() => pick(c.key)} onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), pick(c.key))}>
              <div className="strong">{c.name}{c.removed && <span className="small muted"> (removed)</span>}</div>
              <div className="small muted">{c.role}</div>
              <div className="small">{c.notes.length ? `Latest ${new Date(c.notes[0].noted_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })} · ${c.notes.length} note${c.notes.length > 1 ? 's' : ''}` : <span className="muted">No feedback yet</span>}</div>
            </li>
          ))}
        </ul>
        <p className="small muted">Care-team members are contacts only: listing someone gives them no access to this app.</p>
      </section>
      {cur && <ClinicianPanel key={cur.key} c={cur} noteId={noteId} setNoteId={setNoteId} patientId={patientId} v={v} me={me} setV={setV}
        onEditMember={() => setAdding(cur.member)} onRemoveMember={() => removeMember(cur.member)} />}
      {adding && <MemberModal patientId={patientId} professions={v.professions} m={adding === 'new' ? null : adding}
        onClose={() => setAdding(null)} onSaved={memberSaved} />}
    </div>
  );
}

function ClinicianPanel({ c, noteId, setNoteId, patientId, v, me, setV, onEditMember, onRemoveMember }) {
  const [writing, setWriting] = useState(false);
  const [history, setHistory] = useState(false);
  const idx = Math.max(0, c.notes.findIndex((n) => n.id === noteId));
  const note = c.notes[idx];
  const canWrite = !c.removed && (c.member || c.self);
  const show = (i) => setNoteId(c.notes[i].id);
  return (
    <section className="card fb-panel" aria-label={`Feedback from ${c.name}`}>
      <div className="card-head">
        <div>
          <h2>{c.name}</h2>
          <div className="small muted">{c.role}{c.contact ? ` · ${c.contact}` : ''}</div>
        </div>
        <div className="head-actions">
          {c.member && !c.removed && <button type="button" className="btn small ghost" onClick={onEditMember}>Edit details</button>}
          {c.member && !c.removed && <button type="button" className="btn small ghost" onClick={onRemoveMember}>Remove</button>}
          {canWrite && !writing && <button type="button" className="btn small primary" onClick={() => setWriting(true)}>Add feedback</button>}
        </div>
      </div>

      {writing && (
        <NoteForm patientId={patientId} memberId={c.member?.id ?? null} who={c.self ? null : c.name}
          onSaved={(next) => { setV(next); setWriting(false); setNoteId(null); }} onCancel={() => setWriting(false)} />
      )}

      {!note ? (
        <p className="muted">No feedback from {c.self ? 'you' : c.name} yet.</p>
      ) : (
        <>
          <div className="fb-nav" role="toolbar" aria-label="Choose a note">
            <button type="button" className="icon" aria-label="Older note" disabled={idx >= c.notes.length - 1} onClick={() => show(idx + 1)}>◀</button>
            <label className="small">
              <span className="sr-only">Note date</span>
              <select value={note.id} onChange={(e) => setNoteId(Number(e.target.value))}>
                {c.notes.map((n, i) => <option key={n.id} value={n.id}>{when(n.noted_at)}{i === 0 ? ' (most recent)' : ''}</option>)}
              </select>
            </label>
            <button type="button" className="icon" aria-label="Newer note" disabled={idx === 0} onClick={() => show(idx - 1)}>▶</button>
            {idx > 0 && <button type="button" className="btn small" onClick={() => setNoteId(null)}>Most recent</button>}
            <span className="spacer" />
            {c.notes.length > 1 && (
              <button type="button" className="btn small ghost" aria-expanded={history} onClick={() => setHistory((x) => !x)}>
                {history ? 'Hide history' : `History (${c.notes.length})`}
              </button>
            )}
          </div>
          {history && (
            <ol className="fb-history">
              {c.notes.map((n) => (
                <li key={n.id}>
                  <button type="button" className={`linklike ${n.id === note.id ? 'current' : ''}`} aria-current={n.id === note.id || undefined}
                    onClick={() => setNoteId(n.id)}>
                    <span className="fb-hdate">{when(n.noted_at)}</span>
                    <span className="fb-hfirst">{n.body.split('\n')[0]}</span>
                  </button>
                </li>
              ))}
            </ol>
          )}
          <Note key={note.id} n={note} patientId={patientId} setV={setV} onDeleted={() => setNoteId(null)} />
        </>
      )}
    </section>
  );
}

function MemberModal({ patientId, professions, m, onClose, onSaved }) {
  const id = useId();
  const [f, setF] = useState({ profession: m?.profession ?? '', profession_other: m?.profession_other ?? '', name: m?.name ?? '', contact: m?.contact ?? '' });
  const { errors, setErrors, formError, busy, run } = useSubmit();
  const set = (k) => (e) => { setF((x) => ({ ...x, [k]: e.target.value })); setErrors((x) => ({ ...x, [k]: undefined })); };
  async function submit(e) {
    e.preventDefault();
    const local = {};
    if (!f.profession) local.profession = 'Choose a profession.';
    if (f.profession === 'other' && !f.profession_other.trim()) local.profession_other = 'Name the profession.';
    if (!f.name.trim()) local.name = 'Enter a name.';
    if (Object.keys(local).length) return setErrors(local);
    const next = await run(() => api(`/patients/${patientId}/care-team${m ? `/${m.id}` : ''}`, { method: m ? 'PUT' : 'POST', body: f }));
    if (next) onSaved(next);
  }
  return (
    <Modal title={m ? 'Edit care-team member' : 'Add care-team member'} onClose={onClose}>
      <form onSubmit={submit} noValidate>
        <FieldRow id={`${id}-p`} label="Profession" error={errors.profession}>
          <select id={`${id}-p`} value={f.profession} onChange={set('profession')} autoFocus aria-invalid={!!errors.profession}
            aria-describedby={describedBy(`${id}-p`, errors.profession)}>
            <option value="" disabled>Choose…</option>
            {professions.map((p) => <option key={p.key} value={p.key}>{p.key === 'other' ? 'Other (specify)' : p.label}</option>)}
          </select>
        </FieldRow>
        {f.profession === 'other' && (
          <FieldRow id={`${id}-o`} label="Which profession" error={errors.profession_other}>
            <input id={`${id}-o`} value={f.profession_other} maxLength={80} onChange={set('profession_other')} aria-invalid={!!errors.profession_other}
              aria-describedby={describedBy(`${id}-o`, errors.profession_other)} />
          </FieldRow>
        )}
        <FieldRow id={`${id}-n`} label="Name" error={errors.name}>
          <input id={`${id}-n`} value={f.name} maxLength={120} onChange={set('name')} aria-invalid={!!errors.name}
            aria-describedby={describedBy(`${id}-n`, errors.name)} />
        </FieldRow>
        <FieldRow id={`${id}-c`} label="Contact (optional)" hint="The clinician's work phone, extension or email. Not the patient's." error={errors.contact}>
          <input id={`${id}-c`} value={f.contact} maxLength={200} onChange={set('contact')} aria-invalid={!!errors.contact}
            aria-describedby={describedBy(`${id}-c`, errors.contact, true)} />
        </FieldRow>
        {formError && <div className="small error" role="alert">{formError}</div>}
        <div className="modal-actions">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy}>{m ? 'Save' : 'Add'}</button>
        </div>
      </form>
    </Modal>
  );
}

// ----------------------------------------------------------------------------------------- notes
function NoteForm({ patientId, memberId, who, note, onSaved, onCancel }) {
  const id = useId();
  const [f, setF] = useState({ body: note?.body ?? '', at: toLocalInput(note?.noted_at) });   // new note: now
  const { errors, setErrors, formError, busy, run } = useSubmit();
  const set = (k) => (e) => { setF((x) => ({ ...x, [k]: e.target.value })); setErrors((x) => ({ ...x, [k]: undefined, noted_at: undefined })); };
  async function submit(e) {
    e.preventDefault();
    if (!f.body.trim()) return setErrors({ body: 'Write the feedback.' });
    if (!f.at) return setErrors({ noted_at: 'Enter the date and time.' });
    const at = new Date(f.at);
    if (at > new Date(Date.now() + 5 * 60000)) return setErrors({ noted_at: 'The date and time cannot be in the future.' });
    const body = { body: f.body, member_id: note ? note.member?.id ?? null : memberId, noted_at: at.toISOString() };
    const next = await run(() => api(`/patients/${patientId}/feedback${note ? `/${note.id}` : ''}`, { method: note ? 'PUT' : 'POST', body }));
    if (next) onSaved(next);
  }
  return (
    <form className={`fb-form ${note ? 'editing' : ''}`} onSubmit={submit} noValidate>
      <FieldRow id={`${id}-b`} label={note ? 'Edit note' : who ? `New feedback from ${who}` : 'New feedback'} error={errors.body} hint={`${f.body.length} / ${MAX} characters`}>
        <textarea id={`${id}-b`} rows={5} value={f.body} maxLength={MAX} onChange={set('body')} aria-invalid={!!errors.body} autoFocus
          aria-describedby={describedBy(`${id}-b`, errors.body, true)} placeholder="Observations, advice given, plan…" />
      </FieldRow>
      <div className="fb-meta">
        <FieldRow id={`${id}-d`} label="Date and time" hint={note ? undefined : 'Filled in automatically; change it if the feedback was given earlier.'} error={errors.noted_at}>
          <input id={`${id}-d`} type="datetime-local" value={f.at} max={toLocalInput()} onChange={set('at')} aria-invalid={!!errors.noted_at}
            aria-describedby={describedBy(`${id}-d`, errors.noted_at, !note)} />
        </FieldRow>
        <span className="spacer" />
        <div className="actions">
          <button type="button" className="btn ghost" onClick={onCancel}>Cancel</button>
          <button className="btn primary" disabled={busy}>{note ? 'Save changes' : 'Save feedback'}</button>
        </div>
      </div>
      {formError && <div className="small error" role="alert">{formError}</div>}
    </form>
  );
}

function Note({ n, patientId, setV, onDeleted }) {
  const [edit, setEdit] = useState(false);
  const [hist, setHist] = useState(false);
  async function del() {
    if (!window.confirm('Delete this note? It will no longer be shown.')) return;
    setV(await api(`/patients/${patientId}/feedback/${n.id}`, { method: 'DELETE' }));
    onDeleted?.();
  }
  return (
    <article className="fb-note">
      <div className="fb-head">
        <strong>{when(n.noted_at)}</strong>
        <span className="spacer" />
        {n.can_change && !edit && (
          <span className="actions">
            <span className="small muted">editable until {time(n.change_until)}</span>
            <button type="button" className="btn small ghost" onClick={() => setEdit(true)}>Edit</button>
            <button type="button" className="btn small ghost" onClick={del}>Delete</button>
          </span>
        )}
      </div>
      {edit
        ? <NoteForm patientId={patientId} note={n} onSaved={(next) => { setV(next); setEdit(false); }} onCancel={() => setEdit(false)} />
        : <p className="fb-body">{n.body}</p>}
      {n.revisions.length > 0 && (
        <div className="small">
          <button type="button" className="linklike muted" aria-expanded={hist} onClick={() => setHist((x) => !x)}>
            Edited {when(n.updated_at)} · {hist ? 'hide' : 'show'} earlier version{n.revisions.length > 1 ? 's' : ''} ({n.revisions.length})
          </button>
          {hist && (
            <ol className="fb-revs">
              {n.revisions.map((r, i) => (
                <li key={i}><div className="small muted">Before {when(r.replaced_at)}{r.replaced_by ? ` (changed by ${r.replaced_by})` : ''}</div><p className="fb-body">{r.body}</p></li>
              ))}
            </ol>
          )}
        </div>
      )}
    </article>
  );
}
