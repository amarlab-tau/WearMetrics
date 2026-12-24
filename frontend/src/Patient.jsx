import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Area, Bar, ComposedChart, CartesianGrid, Line, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { api } from './api.js';
import { ConnectionBadge, DeviceTag } from './Overview.jsx';
import { InvitePanel, SyncControl, Workouts } from './Connect.jsx';
import DayView from './DayView.jsx';
import { MedicalCard } from './Medical.jsx';
import SleepSection from './SleepSection.jsx';
import FeedbackPage from './Feedback.jsx';
import { ACTIVITY_KEYS, CardGroups, PeriodCharts, PeriodWorkouts, QuickTiles } from './PeriodView.jsx';
import { DEVICE_LABEL, describeRule, fmtDate, fmtHM, fmtValue, isStale, relTime } from './format.js';

const Y_W = 56;
const M_RIGHT = 12;
const MARGIN = { top: 6, right: M_RIGHT, bottom: 0, left: 0 };
const SERIES = '#257de0';
const STAGE_COLORS = { deep: '#1757ac', rem: '#6a4ce2', light: '#9dc8f7', awake: '#f2a600' };
const STATE_LABEL = {
  within: 'Within baseline band', above: 'Above baseline band', below: 'Below baseline band',
  building: 'Baseline building', not_evaluated: 'Not evaluated (low wear)', withheld: 'No value reported', missing: 'No data this day', no_test: 'No test this day',
};
const ICON = { above: '▲', below: '▼' };

const SCOPES = [['day', 'Day'], ['week', 'Week'], ['month', 'Month']];
const SCOPE_HINT = { day: '1 day', week: 'rolling 7 days', month: 'rolling 30 days' };

export default function Patient({ id, catalog, me, tab = 'data' }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [scope, setScope] = useState('day');   // day | week | month
  const [end, setEnd] = useState(null);        // last day of the period (ISO); null = the latest day
  const [tick, setTick] = useState(0);         // reload after sync / connection change
  const [marks, setMarks] = useState(true);    // surgery / program-join overlays

  useEffect(() => {
    api(`/patients/${id}?${new URLSearchParams({ scope, ...(end ? { end } : {}) })}`)
      .then(setData)
      .catch((e) => setErr(e.status === 404 ? 'Patient not found, or not in one of your groups.' : e.message));
  }, [id, scope, end, tick]);
  const [sum, setSum] = useState(null);      // cards, per-day values and workouts for the period
  useEffect(() => {
    setSum(null);
    api(`/patients/${id}/summary?${new URLSearchParams({ scope, ...(end ? { end } : {}) })}`).then(setSum).catch(() => setSum(null));
  }, [id, scope, end, tick]);
  useEffect(() => { setData(null); setEnd(null); }, [id]);
  const reload = () => setTick((t) => t + 1);

  const metricByKey = useMemo(() => Object.fromEntries(catalog.metrics.map((m) => [m.key, m])), [catalog]);

  if (err) return <div className="card error">{err} <a href="#/">Back to patients</a></div>;
  if (!data) return <div className="center muted">Loading patient…</div>;
  const tabs = <PatientTabs id={id} tab={tab} />;
  if (tab === 'feedback') {
    const p0 = data.patient;
    return (
      <div>
        <div className="page-head">
          <div>
            <div className="small"><a href="#/">← Patients</a> · {p0.group_name}</div>
            <h1>{p0.label} <span className="muted">{[p0.sex, p0.age != null && `${p0.age} y`].filter(Boolean).join(', ')}</span></h1>
          </div>
        </div>
        {tabs}
        <FeedbackPage patientId={id} me={me} />
      </div>
    );
  }
  if (!data.connected) return <NotConnected data={data} onChange={reload} tabs={tabs} />;

  const days = data.days.map((d, i) => ({ ...d, i }));
  const per = data.period;
  const view = days.filter((d) => d.date >= per.start && d.date <= per.end);
  const sel = days.findIndex((d) => d.date === per.end);
  const domain = [view[0].i - 0.5, view.at(-1).i + 0.5];
  const range = view.length;
  // Measured data only: vendor scores (sleep score, Nightly Recharge status, cardio load, ...) are not shown.
  const enabled = data.settings.patient_metrics.filter((k) => metricByKey[k] && metricByKey[k].raw !== false);
  const rulesById = Object.fromEntries(data.settings.flag_rules.map((r) => [r.id, r]));
  const p = data.patient, dev = data.device;
  const counts = view.reduce((a, d) => ((a[d.status] = (a[d.status] || 0) + 1), a), {});
  const med = data.medical.summary;
  const dayIndex = (iso) => days.findIndex((d) => d.date === iso);
  const chartMarks = !marks ? [] : [
    med.surgery_date && dayIndex(med.surgery_date) >= 0 && { key: 'surgery', i: dayIndex(med.surgery_date), label: 'Surgery', color: '#b3261e' },
    med.program_join_date && dayIndex(med.program_join_date) >= 0 && { key: 'join', i: dayIndex(med.program_join_date), label: 'Joined program', color: '#5b5fc7' },
  ].filter(Boolean);
  const go = (iso) => setEnd(iso >= per.last_available ? null : iso);
  const openDayIso = (iso) => { setScope('day'); go(iso); };
  const markList = marks ? [
    med.surgery_date && { key: 'surgery', date: med.surgery_date, label: 'Surgery', color: '#b3261e' },
    med.program_join_date && { key: 'join', date: med.program_join_date, label: 'Joined program', color: '#5b5fc7' },
  ].filter(Boolean) : [];
  const openDay = (i) => { setScope('day'); go(days[i].date); };
  const periodLabel = per.start === per.end
    ? fmtDate(per.end, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
    : `${fmtDate(per.start, { day: 'numeric', month: 'short' })} – ${fmtDate(per.end, { day: 'numeric', month: 'short', year: 'numeric' })}`;

  return (
    <div>
      <div className="page-head">
        <div>
          <div className="small"><a href="#/">← Patients</a> · {p.group_name}</div>
          <h1>{p.label} <span className="muted">{[p.sex, p.age != null && `${p.age} y`].filter(Boolean).join(', ')}</span></h1>
          <div className="muted small">Joined program {fmtDate(p.enrolled_on, { day: 'numeric', month: 'short', year: 'numeric' })} · data through {fmtDate(data.as_of)}</div>
        </div>
        <div className="device-card">
          <DeviceTag device={dev} />
          <div>
            <div className="strong">{dev.device_model} {dev.device_id && <span className="muted small">({dev.device_id}{dev.software_version ? `, fw ${dev.software_version}` : ''})</span>}</div>
            <div className="small muted">{dev.connector}</div>
            <div className={`small ${isStale(dev.last_synced_at) ? 'stale' : 'muted'}`}>
              {isStale(dev.last_synced_at) && '⚠ '}Last sync {relTime(dev.last_synced_at)}
              {isStale(dev.last_synced_at) && ' (stale: recent days show as no data)'}
            </div>
            <div className="small"><a href="#/devices">What each device provides</a></div>
            {data.real && <div className="small real-badge">● Real data via Open Wearables</div>}
            {data.real && <SyncControl patientId={p.id} initialJob={data.connection?.latest_job} onDone={reload} />}
          </div>
        </div>
      </div>

      {tabs}
      <MedicalCard key={p.id} patientId={p.id} medical={data.medical} onChange={reload} />

      <div className="scope-bar" role="toolbar" aria-label="Time period">
        <div className="seg" role="group" aria-label="Period length">
          {SCOPES.map(([k, l]) => <button key={k} aria-pressed={scope === k} onClick={() => setScope(k)}>{l}</button>)}
        </div>
        <button type="button" className="icon" aria-label={`Previous ${scope}`} disabled={per.prev_end < per.first_available} onClick={() => go(per.prev_end)}>◀</button>
        <strong className="period-label" aria-live="polite">{periodLabel}</strong>
        <button type="button" className="icon" aria-label={`Next ${scope}`} disabled={per.end >= per.last_available} onClick={() => go(per.next_end)}>▶</button>
        <button type="button" className="btn small" disabled={per.end >= per.last_available} onClick={() => setEnd(null)}>Today</button>
        <span className="small muted">{SCOPE_HINT[scope]} · flags for this period · baselines from the 28 good days before each day</span>
        <span className="spacer" />
      </div>

      <Flags data={data} metricByKey={metricByKey} rulesById={rulesById} periodLabel={periodLabel} />

      {/* 1 medical summary (above) · 2 date · flags · 3 continuous heart rate with the day's tiles · 4 sleep · 5 activity · 6 everything else */}
      <section className="card" aria-label="Continuous heart rate">
        <div className="card-head"><h2>Continuous heart rate</h2><span className="small muted">{periodLabel}</span></div>
        <QuickTiles s={sum} />
        {scope === 'day'
          ? <DayView patientId={p.id} data={data} days={days} sel={sel} setSel={(i) => go(days[i].date)} metricByKey={metricByKey} nav={false} showSummary={false} bare />
          : <PeriodCharts s={sum} parts={['hr']} onOpenDay={openDayIso} marks={markList} />}
      </section>

      <SleepSection patientId={p.id} scope={scope} sum={sum} date={per.end} onOpenDay={openDayIso} real={data.real} />

      <section className="card" aria-label="Activity">
        <div className="card-head"><h2>Activity</h2><span className="small muted">{periodLabel}</span></div>
        <CardGroups s={sum} scope={scope} groups={[['', ACTIVITY_KEYS]]} />
        {scope !== 'day' && <PeriodCharts s={sum} parts={['steps', 'activity']} onOpenDay={openDayIso} marks={markList} />}
        <PeriodWorkouts s={sum} />
      </section>

      <section className="card" aria-label="Other metrics">
        <div className="card-head"><h2>Heart and data quality</h2><span className="small muted">{periodLabel}</span></div>
        <CardGroups s={sum} scope={scope} rules
          groups={[['Heart', ['hr_mean', 'hr_min', 'hr_max', 'rhr_app', 'hrv', 'breathing']], ['Data quality', ['wear_min', 'hours_pct']]]} />
      </section>


      {scope !== 'day' && (
        <details className="card trends-more">
          <summary><strong>Trends with baseline bands</strong> <span className="small muted">every measured metric, one point per day</span></summary>
          <QualityStrip view={view} sel={null} onSel={openDay} range={range} />
          {catalog.sections.map((sec) => {
            const keys = enabled.filter((k) => metricByKey[k].section === sec.key && data.metrics[k].available);
            if (!keys.length) return null;
            return (
              <section key={sec.key} id={`sec-${sec.key}`}>
                <h3 className="pv-h">{sec.label}</h3>
                {keys.map((k, idx) => (metricByKey[k].kind === 'stages'
                  ? <StagesChart key={k} m={data.metrics[k]} meta={metricByKey[k]} provider={dev.provider} view={view} domain={domain} sel={null} onSel={openDay} range={range} />
                  : <MetricChart key={k} m={data.metrics[k]} meta={metricByKey[k]} provider={dev.provider} view={view} domain={domain} sel={null} onSel={openDay}
                      range={range} rulesById={rulesById} metricByKey={metricByKey} showAxis={idx === keys.length - 1} marks={chartMarks} />))}
              </section>
            );
          })}
          <ChartLegend />
        </details>
      )}
    </div>
  );
}

function PatientTabs({ id, tab }) {
  return (
    <nav className="ptabs" aria-label="Patient pages">
      <a href={`#/patients/${id}`} aria-current={tab === 'data' ? 'page' : undefined}>Wearable data</a>
      <a href={`#/patients/${id}/feedback`} aria-current={tab === 'feedback' ? 'page' : undefined}>Clinician feedback</a>
    </nav>
  );
}

function ChartLegend() {
  return (
    <div className="legend small">
      <span><i className="ln" /> Daily value</span>
      <span><i className="band" /> Baseline band</span>
      <span><svg width="18" height="18" aria-hidden><circle cx="9" cy="9" r="6.5" fill="#fff" stroke="#191919" strokeWidth="1.5" /><circle cx="9" cy="9" r="3" fill={SERIES} /></svg> Outside band</span>
      <span><svg width="18" height="18" aria-hidden><circle cx="9" cy="9" r="6.5" fill="#fff" stroke="#191919" strokeWidth="1.5" /><circle cx="9" cy="9" r="3.5" fill="#191919" /></svg> Your flag rule matched</span>
      <span><svg width="12" height="12" aria-hidden><circle cx="6" cy="6" r="3.5" fill="#fff" stroke={SERIES} strokeWidth="1.5" /></svg> Low wear</span>
      <span><i className="sw sw-gap" /> No data</span>
    </div>
  );
}

/** Registered patient with no device data. Deliberately not the chart view with empty days: nothing is "missing". */
function NotConnected({ data, onChange, tabs }) {
  const p = data.patient;
  const c = data.connection;
  const waitingForData = p.connection_status === 'connected';
  return (
    <div>
      <div className="page-head">
        <div>
          <div className="small"><a href="#/">← Patients</a> · {p.group_name}</div>
          <h1>{p.label}</h1>
          <div className="muted small">Enrolled {fmtDate(p.enrolled_on, { day: 'numeric', month: 'short', year: 'numeric' })}</div>
        </div>
        <div className="device-card">
          <span className={`device-tag d-${p.device_provider}`}>{p.device_label}</span>
          <div>
            <div className="small muted">Device model known once connected</div>
            <div className="small"><ConnectionBadge status={p.connection_status} /></div>
          </div>
        </div>
      </div>
      {tabs}
      {data.medical && <MedicalCard key={p.id} patientId={p.id} medical={data.medical} />}
      <section className="card not-connected">
        <h2>{waitingForData ? 'No data yet: waiting for the first sync' : 'No data yet: device not connected'}</h2>
        {waitingForData ? (
          <p>
            Open Wearables reports the <strong>{p.device_label}</strong> as connected. Nothing has been copied into this app yet.
            Sync the device in the vendor's app (for Polar: the Polar Flow app), then press <strong>Sync now</strong>.
          </p>
        ) : (
          <p>
            This patient is registered with a <strong>{p.device_label}</strong> device, but it has not been connected through Open
            Wearables. Data will appear here after the patient connects it and the first sync completes.
          </p>
        )}
        {c && <InvitePanel patientId={p.id} connection={c} deviceLabel={p.device_label} onChange={onChange} />}
        {c && waitingForData && <SyncControl patientId={p.id} initialJob={c.latest_job} onDone={onChange} />}
        <p className="small muted">
          This is different from missing data. Missing data means a connected device sent nothing for a day (for example, it was
          not worn). Here no device is linked yet, so no days are shown, no baseline is built and no flags are checked.
        </p>
      </section>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------
/** Only flags your rules matched in this period; inactive rules are listed in Settings, not here. */
function Flags({ data, metricByKey, rulesById, periodLabel }) {
  const active = data.rules.filter((r) => r.period_dates?.length && rulesById[r.rule_id]);
  return (
    <section className="card flags-box" aria-label="Active flags">
      <div className="strong small">Active flags · {periodLabel}</div>
      {active.length === 0 ? (
        <div className="small muted">No active flags</div>
      ) : (
        <ul className="rule-list">
          {active.map((r) => {
            const rule = rulesById[r.rule_id];
            return (
              <li key={r.rule_id} className="active">
                <span className="rule-state">⚑ {r.period_dates.length} day{r.period_dates.length > 1 ? 's' : ''}</span>
                <span>{describeRule(rule, metricByKey[rule.metric])}</span>
                <span className="small muted">on {r.period_dates.map((x) => fmtDate(x)).join(', ')}</span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

const VERIFY = {
  official_docs: null,
  open_wearables: { text: 'via Open Wearables', title: "Verified against Open Wearables' integration; the vendor's official field spec is not publicly readable." },
  this_app: { text: 'calculated by this app', title: 'Not a device value: calculated by this application from the raw data.' },
  unconfirmed: { text: 'unconfirmed', title: 'Not confirmed by the vendor docs or Open Wearables (e.g. which device model has this sensor).' },
};
const GRAN = { per_cycle: 'per Whoop cycle', per_night: 'per night', per_day: 'per day', per_sleep: 'per sleep', spot_test: 'spot tests' };

function Provenance({ m, provider, compact }) {
  const v = VERIFY[m.verification];
  return (
    <span className="prov" title={`${m.endpoint ?? ''} ${m.field}\nVendor unit: ${m.vendor_unit ?? '—'} · ${GRAN[m.granularity] ?? m.granularity}${m.note ? `\n${m.note}` : ''}\nVerified ${m.verified_on}`}>
      <i className={`dot d-${provider}`} /> {compact ? m.label : `${DEVICE_LABEL[provider]} · ${m.label}`}
      {m.granularity === 'spot_test' && <span className="unverified">spot test</span>}
      {v && <a className="unverified" href={m.source_url} target="_blank" rel="noreferrer" title={v.title} onClick={(e) => e.stopPropagation()}>{v.text}</a>}
    </span>
  );
}

// ------------------------------------------------------------------------------------------------
function ticksFor(view, range) {
  if (range <= 7) return view.map((d) => d.i);
  const mondays = view.filter((d) => new Date(d.date + 'T12:00:00Z').getUTCDay() === 1);
  return (range > 30 ? mondays.filter((_, k) => k % 2 === 0) : mondays).map((d) => d.i);
}

function QualityStrip({ view, sel, onSel, range }) {
  const first = view[0].i, span = view.length;
  const pct = (i) => ((i - first + 0.5) / span) * 100;
  return (
    <div className="strip" style={{ paddingLeft: Y_W, paddingRight: M_RIGHT }}>
      <div className="strip-label muted small" style={{ width: Y_W }}>Wear</div>
      <div className="cells" role="list">
        {view.map((d) => (
          <button key={d.i} role="listitem" className={`cell ${d.status} ${d.i === sel ? 'sel' : ''}`} onClick={() => onSel(d.i)}
            title={`${fmtDate(d.date, { weekday: 'short', day: 'numeric', month: 'short' })} · ${d.status === 'missing' ? 'no data' : `${Math.round(d.wear_coverage * 100)}% worn`}`}
            aria-label={`${d.date}: ${d.status === 'missing' ? 'no data' : `${Math.round(d.wear_coverage * 100)}% wear`}`}>
            <span style={{ height: d.status === 'missing' ? '100%' : `${Math.max(d.wear_coverage * 100, 4)}%` }} />
          </button>
        ))}
      </div>
      <div className="strip-dates muted small">
        {ticksFor(view, range).map((i) => <span key={i} style={{ left: pct(i) + '%' }}>{fmtDate(view[i - first].date)}</span>)}
      </div>
    </div>
  );
}

function niceTicks([lo, hi], unit) {
  const raw = (hi - lo) / 3;
  let step;
  if (unit) step = unit * Math.max(1, Math.round(raw / unit));
  else {
    const p = 10 ** Math.floor(Math.log10(raw || 1));
    step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw * 0.75);
  }
  const out = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) out.push(Math.round(t * 1000) / 1000);
  return out;
}

function MetricChart({ m, meta, provider, view, domain, sel, onSel, range, rulesById, showAxis, marks = [] }) {
  const series = m.series;
  // Low-wear days are gaps, like days with no data: a partial day's value is not plotted (never a zero).
  const rows = view.map((d) => {
    const pt = series[d.i];
    const v = d.status === 'low_wear' ? null : pt.value;
    return { i: d.i, v, band: pt.baseline ? [pt.baseline.lo, pt.baseline.hi] : null, pt, day: d };
  });
  const vals = rows.flatMap((r) => [r.v, ...(r.band || [])]).filter((v) => v != null);
  if (!vals.length)
    return (
      <div className="metric" id={`m-${meta.key}`}>
        <MetricHead m={m} meta={meta} provider={provider} />
        <div className="na-row"><span className="muted small">No data in this period.</span></div>
      </div>
    );
  const lo = Math.min(...vals), hi = Math.max(...vals), pad = (hi - lo) * 0.12 || 1;
  const yDomain = [lo - pad, hi + pad];
  const yTicks = niceTicks(yDomain, meta.format === 'hm' ? 60 : null);
  // Spot tests: days without a test are normal, only real no-data days are shaded
  const gaps = rows.filter((r) => r.v == null && (r.pt.state !== 'no_test'));
  const dotR = range <= 7 ? 1.6 : range <= 30 ? 1.2 : 1;

  const dot = (props) => {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || payload.v == null) return null;
    const st = payload.pt.state;
    const key = `d${payload.i}`;
    if (payload.pt.rules?.length)
      return <g key={key}><circle cx={cx} cy={cy} r={7} fill="#fff" stroke="#191919" strokeWidth={1.5} /><circle cx={cx} cy={cy} r={3.5} fill="#191919" /></g>;
    if (st === 'above' || st === 'below')
      return <g key={key}><circle cx={cx} cy={cy} r={6.5} fill="#fff" stroke="#191919" strokeWidth={1.5} /><circle cx={cx} cy={cy} r={3} fill={SERIES} /></g>;
    if (st === 'not_evaluated') return <circle key={key} cx={cx} cy={cy} r={3.5} fill="#fff" stroke={SERIES} strokeWidth={1.5} />;
    return <circle key={key} cx={cx} cy={cy} r={2.25 * dotR} fill={SERIES} stroke="#fff" strokeWidth={1} />;
  };

  return (
    <div className="metric" id={`m-${meta.key}`}>
      <MetricHead m={m} meta={meta} provider={provider} />
      <div style={{ height: showAxis ? 132 : 108 }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={MARGIN} syncId="days" style={{ cursor: 'pointer' }}
            onClick={(s) => { const r = rows[Number(s?.activeTooltipIndex)]; if (r) onSel(r.i); }}>
            <CartesianGrid vertical={false} stroke="var(--grid)" />
            {gaps.map((r) => (
              <ReferenceArea key={r.i} x1={r.i - 0.5} x2={r.i + 0.5} y1={yDomain[0]} y2={yDomain[1]} ifOverflow="hidden"
                fill={r.day.status === 'missing' ? 'var(--gap)' : 'var(--gap-soft)'} fillOpacity={1} />
            ))}
            <XAxis type="number" dataKey="i" domain={domain} ticks={ticksFor(view, range)} allowDataOverflow hide={!showAxis}
              tickFormatter={(i) => fmtDate(view[i - view[0].i]?.date ?? view[0].date)} tick={{ fontSize: 11, fill: 'var(--text-secondary)' }}
              stroke="var(--axis)" tickLine={false} />
            <YAxis width={Y_W} domain={yDomain} ticks={yTicks} allowDataOverflow axisLine={false} tickLine={false}
              tick={{ fontSize: 11, fill: 'var(--text-secondary)' }}
              tickFormatter={(v) => (meta.format === 'hm' ? `${Math.round(v / 60)}h` : fmtValue(meta, m, v, { unit: false }))} />
            <Area dataKey="band" stroke="none" fill="var(--band)" fillOpacity={1} isAnimationActive={false} connectNulls={false} activeDot={false} />
            {sel != null && sel >= view[0].i && <ReferenceLine x={sel} stroke="#191919" strokeOpacity={0.5} />}
            {marks.map((mk) => (
              <ReferenceLine key={mk.key} x={mk.i} stroke={mk.color} strokeDasharray="5 3" strokeWidth={1.5} ifOverflow="hidden"
                label={showAxis || mk.labelAlways ? { value: mk.label, position: 'insideTopLeft', fontSize: 10, fill: mk.color } : undefined} />
            ))}
            <Line dataKey="v" stroke={SERIES} strokeWidth={1.5} dot={dot} activeDot={false} connectNulls={false} isAnimationActive={false} />
            <Tooltip content={<Tip meta={meta} m={m} rulesById={rulesById} />} cursor={{ stroke: 'var(--axis)' }} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function MetricHead({ m, meta, provider }) {
  return (
    <div className="metric-head">
      <div><span className="strong">{meta.label}</span> <span className="muted small">{m.unit && !meta.format ? m.unit : meta.format === 'hm' ? 'hours' : ''}</span></div>
      <Provenance m={m} provider={provider} compact />
    </div>
  );
}

function Tip({ active, payload, meta, m, rulesById }) {
  if (!active || !payload?.length) return null;
  const { pt, day } = payload[0].payload;
  return (
    <div className="tip">
      <div className="strong">{fmtDate(day.date, { weekday: 'short', day: 'numeric', month: 'short' })}</div>
      {day.status === 'missing' ? <div className="small muted">No data for this day</div> : (
        <>
          <div className="tip-val">{pt.value != null ? fmtValue(meta, m, pt.value) : 'No value reported'}</div>
          {pt.state && <div className="small">{ICON[pt.state]} {STATE_LABEL[pt.state]}</div>}
          {pt.baseline && <div className="small muted">Baseline {fmtValue(meta, m, pt.baseline.median)} · band {fmtValue(meta, m, pt.baseline.lo, { unit: false })}–{fmtValue(meta, m, pt.baseline.hi, { unit: false })} (n={pt.baseline.n})</div>}
          {pt.rules?.map((id) => <div key={id} className="small strong">⚑ {describeRule(rulesById[id], meta)}</div>)}
          <div className="small muted">Wear {Math.round(day.wear_coverage * 100)}% · {m.label}</div>
        </>
      )}
    </div>
  );
}

function StagesChart({ m, meta, provider, view, domain, sel, onSel, range }) {
  const rows = view.map((d) => ({ i: d.i, day: d, ...(m.series[d.i].value || {}) }));
  const gaps = rows.filter((r) => r.deep == null);
  return (
    <div className="metric" id={`m-${meta.key}`}>
      <div className="metric-head">
        <div>
          <span className="strong">{meta.label}</span>{' '}
          <span className="legend small inline">
            {Object.entries(STAGE_COLORS).map(([k, c]) => <span key={k}><i className="sw" style={{ background: c }} /> {k === 'rem' ? 'REM' : k[0].toUpperCase() + k.slice(1)}</span>)}
          </span>
        </div>
        <Provenance m={m} provider={provider} compact />
      </div>
      <div style={{ height: 120 }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={MARGIN} syncId="days" barCategoryGap={1} style={{ cursor: 'pointer' }}
            onClick={(s) => { const r = rows[Number(s?.activeTooltipIndex)]; if (r) onSel(r.i); }}>
            <CartesianGrid vertical={false} stroke="var(--grid)" />
            {gaps.map((r) => <ReferenceArea key={r.i} x1={r.i - 0.5} x2={r.i + 0.5} fill="var(--gap)" fillOpacity={1} ifOverflow="hidden" />)}
            <XAxis type="number" dataKey="i" domain={domain} ticks={ticksFor(view, range)} hide allowDataOverflow />
            <YAxis width={Y_W} axisLine={false} tickLine={false} tick={{ fontSize: 11, fill: 'var(--text-secondary)' }}
              tickFormatter={(v) => `${Math.round(v / 60)}h`} ticks={[0, 120, 240, 360, 480, 600]} domain={[0, 'dataMax']} />
            {sel != null && <ReferenceLine x={sel} stroke="#191919" strokeOpacity={0.5} />}
            {['deep', 'rem', 'light', 'awake'].map((k) => (
              <Bar key={k} dataKey={k} stackId="s" fill={STAGE_COLORS[k]} isAnimationActive={false} stroke="#fff" strokeWidth={range > 30 ? 0.5 : 1} />
            ))}
            <Tooltip cursor={{ fill: 'rgba(0,0,0,0.04)' }} isAnimationActive={false} content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const r = payload[0].payload;
              return (
                <div className="tip">
                  <div className="strong">{fmtDate(r.day.date, { weekday: 'short', day: 'numeric', month: 'short' })}</div>
                  {r.deep == null ? <div className="small muted">No data</div> :
                    ['deep', 'rem', 'light', 'awake'].map((k) => <div key={k} className="small">{k === 'rem' ? 'REM' : k}: {fmtHM(r[k])}</div>)}
                </div>
              );
            }} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------
