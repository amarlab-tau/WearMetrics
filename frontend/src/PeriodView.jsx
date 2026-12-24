// Shared by Day / Week / Month: summary cards, the per-day charts (week, month) and the period's workouts.
import { useState } from 'react';
import {
  Area, Bar, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { fmtDate, fmtHM } from './format.js';

const C = { hr: '#257de0', hrBand: '#9dc3f2', rhr: '#5b5fc7', steps: '#257de0', active: '#8fb8e8', workout: '#0f8f7e', sleep: '#5b5fc7', mark: '#191919' };
const num = (v, d = 0) => (v == null ? '—' : Number(v).toLocaleString('en-GB', { maximumFractionDigits: d, minimumFractionDigits: d }));
const clock = (iso) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
const FMT = {
  steps: (v) => num(v), distance_km: (v) => `${num(v, 2)} km`, active_kcal: (v) => `${num(v)} kcal`, total_kcal: (v) => `${num(v)} kcal`,
  active_min: (v) => fmtHM(v), workout_min: (v) => fmtHM(v), workouts: (v) => num(v),
  hr_mean: (v) => `${num(v)} bpm`, hr_min: (v) => `${num(v)} bpm`, hr_max: (v) => `${num(v)} bpm`, rhr_app: (v) => `${num(v)} bpm`,
  sleep_min: (v) => fmtHM(v), wear_min: (v) => fmtHM(v), hours_pct: (v) => `${num(v)} %`,
  hrv: (v) => `${num(v)} ms`, breathing: (v) => `${num(v, 1)} br/min`,
  sleep_deep: (v) => fmtHM(v), sleep_rem: (v) => fmtHM(v), sleep_light: (v) => fmtHM(v), sleep_awake: (v) => fmtHM(v),
  sleep_interruptions: (v) => num(v, Number.isInteger(v) ? 0 : 1),
};

function Change({ ch, scope }) {
  if (!ch || ch.pct == null) return null;
  const sign = ch.pct > 0 ? '+' : ch.pct < 0 ? '−' : '±';
  return <span className="chg" title="Daily average compared with the previous period of the same length">{sign}{Math.abs(ch.pct)}% vs last {scope}</span>;
}

function cardMain(k, c, single, day) {
  const f = FMT[k] ?? ((v) => num(v, 1));
  let main, sub = [];
  if (single) {
    const v = k === 'hr_min' || k === 'hr_max' || k === 'hr_mean' ? (c.value ?? c.avg) : c.value;
    main = v != null ? f(v) : null;
    if (k === 'sleep_min' && day?.sleep_start) sub.push(`${clock(day.sleep_start)}–${clock(day.sleep_end)}`);
    if (k === 'wear_min' && day?.window_min) sub.push(`of ${fmtHM(day.window_min)}${day.window_min < 1440 ? ' with data so far' : ''}`);
  } else {
    if (k === 'hr_min' && c.lowest != null) { main = f(c.lowest); sub.push(`lowest · avg daily min ${c.avg != null ? f(c.avg) : '—'}`); }
    else if (k === 'hr_max' && c.highest != null) { main = f(c.highest); sub.push(`highest · avg daily max ${c.avg != null ? f(c.avg) : '—'}`); }
    else if (k === 'workouts' && c.total != null) { main = f(c.total); sub.push('total'); }
    else if (c.additive && c.total != null && k !== 'wear_min') { main = f(c.total); sub.push(`total · ${c.avg != null ? `${f(c.avg)}/day avg` : 'no good-wear day to average'}`); }
    else if (c.avg != null) { main = f(c.avg); sub.push('daily average'); }
    else if (c.total != null) main = f(c.total);
    if (k === 'wear_min' && c.avg != null) { main = `${f(c.avg)}/day`; sub = ['daily average']; }
    sub.push(`days with data: ${c.days_with_data} of ${c.days}`);
  }
  return { main, sub };
}

function Card({ k, c, scope, single, day }) {
  const { main, sub } = cardMain(k, c, single, day);
  const hasData = main != null;
  return (
    <div className={`pv-card ${hasData ? '' : 'nodata'}`}>
      <div className="small muted pv-label">{c.label}</div>
      <div className="pv-val">{hasData ? main : <span className="muted small">no data</span>}</div>
      {hasData && sub.map((x) => <div key={x} className="small muted">{x}</div>)}
      {hasData && !single && <Change ch={c.change} scope={scope} />}
      {!hasData && c.why_missing && <div className="small muted">{c.why_missing}</div>}
      {c.note && <div className="small muted">ℹ {c.note}</div>}
      {k === 'rhr_app' && c.device?.available && (
        <div className="small pv-pair">
          {c.device.label}: {single ? (c.device.value != null ? `${num(c.device.value)} bpm` : 'no data') : (c.device.avg != null ? `${num(c.device.avg)} bpm avg` : 'no data')}
        </div>
      )}
      {c.source && <div className="pv-src" title="Data source">{c.source}</div>}
    </div>
  );
}

const hasValue = (k, c, single, day) => c && cardMain(k, c, single, day).main != null;
const byData = (keys, s, single, day) => [...keys].sort((x, y) => Number(!hasValue(x, s.cards[x], single, day)) - Number(!hasValue(y, s.cards[y], single, day)));

/** Card groups ([title, keys]); within each group, metrics without data go last. */
export function CardGroups({ s, scope, groups, rules = false }) {
  if (!s) return <div className="small muted">Loading summary…</div>;
  const single = s.period.days === 1;
  const day = single ? s.days[0] : null;
  return (
    <div className="pv-cards">
      {groups.map(([title, keys]) => (
        <div key={title} className="pv-group">
          {title && <h3>{title}</h3>}
          <div className="pv-grid">{byData(keys, s, single, day).map((k) => <Card key={k} k={k} c={s.cards[k]} scope={scope} single={single} day={day} />)}</div>
        </div>
      ))}
      {rules && !single && <p className="small muted pv-rules">{s.rules}</p>}
    </div>
  );
}

export const ACTIVITY_KEYS = ['steps', 'distance_km', 'active_kcal', 'total_kcal', 'active_min', 'workout_min', 'workouts'];

/** The compact row next to the heart-rate chart: active time, calories, steps + distance, sleep, wear. */
export function QuickTiles({ s }) {
  if (!s) return <div className="dv-summary"><div className="small muted">Loading…</div></div>;
  const single = s.period.days === 1;
  const day = single ? s.days[0] : null;
  const k = s.cards;
  const tile = (key, label, extra) => {
    const { main, sub } = cardMain(key, k[key], single, day);
    return { key, label, main, sub: [...(single ? sub : sub.slice(0, 1)), ...(extra ? [extra] : [])], why: k[key].why_missing || k[key].note };
  };
  const dist = cardMain('distance_km', k.distance_km, single, day).main;
  const activeKcal = cardMain('active_kcal', k.active_kcal, single, day).main;
  const tiles = [
    tile('active_min', 'Active time'),
    tile('total_kcal', 'Calories', activeKcal ? `${activeKcal} active` : null),
    tile('steps', 'Steps', dist ? `${dist}` : null),
    tile('sleep_min', 'Sleep'),
    tile('wear_min', 'Wear time'),
  ].sort((x, y) => Number(x.main == null) - Number(y.main == null));          // no data last
  return (
    <div className="dv-summary">
      {tiles.map((t) => (
        <div key={t.key} className={`dv-tile ${t.main == null ? 'nodata' : ''}`}>
          <div className="small muted">{t.label}</div>
          <div className="dv-val">{t.main ?? <span className="muted small">no data</span>}</div>
          {t.main != null ? t.sub.map((x) => <div key={x} className="small muted">{x}</div>) : t.why && <div className="small muted">{t.why}</div>}
        </div>
      ))}
    </div>
  );
}

const PART_LAYERS = { hrRange: ['hr'], hrMean: ['hr'], rhr: ['hr'], steps: ['steps'], stepsAvg: ['steps'], activity: ['activity'], sleep: ['sleep'], marks: ['hr', 'steps', 'activity', 'sleep'] };
const LAYERS = [
  ['hrRange', 'HR min–max'], ['hrMean', 'Mean HR'], ['rhr', 'Resting HR (app)'], ['steps', 'Steps'], ['stepsAvg', 'Steps average'],
  ['activity', 'Active & workout time'], ['sleep', 'Sleep'], ['marks', 'Surgery & join dates'],
];

/** Week / month: one value per day. No-data and low-wear days are hatched gaps, never zero. */
export function PeriodCharts({ s, marks, onOpenDay, parts = ['hr', 'steps', 'activity', 'sleep'] }) {
  const [show, setShow] = useState(() => Object.fromEntries(LAYERS.map(([k]) => [k, true])));
  if (!s) return null;
  const gap = (d) => d.status !== 'ok';
  const data = s.days.map((d, i) => ({
    i, date: d.date, status: d.status,
    hrRange: !gap(d) && d.hr_min != null ? [d.hr_min, d.hr_max] : null,
    hrMean: gap(d) ? null : d.hr_mean, rhr: gap(d) ? null : d.rhr_app,
    steps: gap(d) ? null : d.steps,
    workout: gap(d) ? null : d.workout_min,
    otherActive: gap(d) || d.active_min == null ? null : Math.max(0, d.active_min - (d.workout_min || 0)),
    sleep: gap(d) ? null : d.sleep_min,
  }));
  const gaps = data.filter((d) => d.status !== 'ok');
  const hasSleep = data.some((d) => d.sleep != null);
  const hasActive = data.some((d) => d.workout || d.otherActive != null);
  const hasHr = data.some((d) => d.hrMean != null || d.hrRange);
  const stepsAvg = s.cards.steps.avg;
  const xIndex = (iso) => data.findIndex((d) => d.date === iso);
  const markLines = (marks || []).map((m) => ({ ...m, x: xIndex(m.date) })).filter((m) => m.x >= 0);
  const tick = (i) => fmtDate(data[i]?.date ?? data[0].date, data.length > 7 ? { day: 'numeric', month: 'short' } : { weekday: 'short', day: 'numeric' });
  const click = (st) => { const r = data[Number(st?.activeTooltipIndex)]; if (r) onOpenDay(r.date); };
  const common = (h) => ({ data, margin: { top: 14, right: 12, bottom: 0, left: 0 }, onClick: click, style: { cursor: 'pointer' }, height: h });
  const decorations = (yMax) => [
    <defs key="defs"><pattern id="pv-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
      <rect width="6" height="6" fill="#f7f7f7" /><line x1="0" y1="0" x2="0" y2="6" stroke="#9a9a9a" strokeWidth="1.5" /></pattern></defs>,
    ...gaps.map((d) => <ReferenceArea key={`g${d.i}`} x1={d.i - 0.5} x2={d.i + 0.5} fill={d.status === 'missing' || d.status === 'outside' ? 'url(#pv-hatch)' : '#f1f1f1'} fillOpacity={1} ifOverflow="hidden" />),
    ...(show.marks ? markLines.map((m) => (
      <ReferenceLine key={m.key} x={m.x} stroke={m.color} strokeDasharray="5 3" strokeWidth={1.5}
        label={{ value: m.label, position: 'insideTopLeft', fontSize: 10, fill: m.color }} />)) : []),
    <CartesianGrid key="grid" vertical={false} stroke="var(--grid)" />,
    <XAxis key="x" type="number" dataKey="i" domain={[-0.5, data.length - 0.5]} ticks={data.map((d) => d.i).filter((i) => data.length <= 7 || i % 5 === (data.length - 1) % 5)}
      tickFormatter={tick} tick={{ fontSize: 11 }} stroke="var(--axis)" allowDataOverflow />,
    <Tooltip key="tip" isAnimationActive={false} content={<Tip data={data} />} cursor={{ fill: 'rgba(0,0,0,0.04)' }} />,
  ];

  return (
    <div className="pv-charts" aria-label="Per-day charts">
      <div className="dv-toggles" role="group" aria-label="Chart layers">
        {LAYERS.filter(([k]) => (PART_LAYERS[k] ?? []).some((x) => parts.includes(x)) && (k !== 'sleep' || hasSleep) && (k !== 'marks' || markLines.length)).map(([k, l]) => (
          <label key={k} className="check small"><input type="checkbox" checked={show[k]} onChange={(e) => setShow((x) => ({ ...x, [k]: e.target.checked }))} /> {l}</label>
        ))}
        <span className="small muted">Hatched: no data · grey: low wear (not plotted, not averaged) · click a day to open it</span>
      </div>

      {parts.includes('hr') && <>
      <h3 className="pv-h">Heart rate <span className="small muted">bpm · {s.cards.hr_mean.source ?? s.cards.hr_mean.why_missing}</span></h3>
      {hasHr ? (
        <ResponsiveContainer width="100%" height={190}>
          <ComposedChart {...common(190)}>
            {decorations()}
            <YAxis width={40} tick={{ fontSize: 11 }} stroke="var(--axis)" domain={['dataMin - 5', 'dataMax + 5']} allowDecimals={false} />
            {show.hrRange && <Area dataKey="hrRange" stroke="none" fill={C.hrBand} fillOpacity={0.45} isAnimationActive={false} connectNulls={false} activeDot={false} />}
            {show.hrMean && <Line dataKey="hrMean" stroke={C.hr} strokeWidth={2} dot={{ r: 2.5 }} connectNulls={false} isAnimationActive={false} />}
            {show.rhr && <Line dataKey="rhr" stroke={C.rhr} strokeWidth={1.5} strokeDasharray="1 0" dot={{ r: 2.5, fill: '#fff' }} connectNulls={false} isAnimationActive={false} />}
          </ComposedChart>
        </ResponsiveContainer>
      ) : <p className="small muted">{s.cards.hr_mean.why_missing ?? 'No heart rate in this period.'}</p>}
      </>}

      {parts.includes('steps') && show.steps && <>
        <h3 className="pv-h">Steps <span className="small muted">per day · {s.cards.steps.source ?? s.cards.steps.why_missing}</span></h3>
        <ResponsiveContainer width="100%" height={150}>
          <ComposedChart {...common(150)}>
            {decorations()}
            <YAxis width={40} tick={{ fontSize: 11 }} stroke="var(--axis)" />
            <Bar dataKey="steps" fill={C.steps} radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
            {show.stepsAvg && stepsAvg != null && <ReferenceLine y={stepsAvg} stroke={C.mark} strokeDasharray="5 4"
              label={{ value: `avg ${Math.round(stepsAvg).toLocaleString('en-GB')}/day`, position: 'insideTopLeft', fontSize: 10, fill: C.mark }} />}
          </ComposedChart>
        </ResponsiveContainer>
      </>}

      {parts.includes('activity') && show.activity && !hasActive && <p className="small muted">Active time: {s.cards.active_min.why_missing ?? 'no active time in this period.'}</p>}
      {parts.includes('activity') && show.activity && hasActive && <>
        <h3 className="pv-h">Active time <span className="small muted">minutes per day · workouts (dark) + other active time (light) · {s.cards.active_min.source ?? s.cards.active_min.why_missing}</span></h3>
        <ResponsiveContainer width="100%" height={150}>
          <ComposedChart {...common(150)}>
            {decorations()}
            <YAxis width={40} tick={{ fontSize: 11 }} stroke="var(--axis)" />
            <Bar dataKey="workout" stackId="a" fill={C.workout} maxBarSize={28} isAnimationActive={false} />
            <Bar dataKey="otherActive" stackId="a" fill={C.active} radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </>}

      {parts.includes('sleep') && show.sleep && hasSleep && <>
        <h3 className="pv-h">Sleep <span className="small muted">hours per night · {s.cards.sleep_min.source}</span></h3>
        <ResponsiveContainer width="100%" height={140}>
          <ComposedChart {...common(140)}>
            {decorations()}
            <YAxis width={40} tick={{ fontSize: 11 }} stroke="var(--axis)" tickFormatter={(m) => `${Math.round(m / 60)}h`} />
            <Bar dataKey="sleep" fill={C.sleep} fillOpacity={0.7} radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </>}
      {parts.includes('sleep') && !hasSleep && <p className="small muted">Sleep: {s.cards.sleep_min.why_missing ?? 'no sleep in this period.'}</p>}
    </div>
  );
}

function Tip({ active, payload, data }) {
  if (!active || !payload?.length) return null;
  const r = data[payload[0].payload.i];
  const st = { missing: 'no data', outside: 'no data', low_wear: 'low wear: not plotted', ok: null }[r.status];
  return (
    <div className="tip small">
      <strong>{fmtDate(r.date, { weekday: 'short', day: 'numeric', month: 'short' })}</strong>{st && <span className="muted"> · {st}</span>}
      {r.hrMean != null && <div>Mean HR {Math.round(r.hrMean)} bpm{r.hrRange && ` (${r.hrRange[0]}–${r.hrRange[1]})`}</div>}
      {r.rhr != null && <div>Resting HR (app) {Math.round(r.rhr)} bpm</div>}
      {r.steps != null && <div>{Math.round(r.steps).toLocaleString('en-GB')} steps</div>}
      {(r.workout != null || r.otherActive != null) && <div>Active {fmtHM((r.workout || 0) + (r.otherActive || 0))}{r.workout ? ` (workouts ${fmtHM(r.workout)})` : ''}</div>}
      {r.sleep != null && <div>Sleep {fmtHM(r.sleep)}</div>}
      <div className="muted">Click to open this day</div>
    </div>
  );
}

export function PeriodWorkouts({ s }) {
  if (!s) return null;
  return (
    <section id="sec-workouts">
      <div className="card-head"><h3 className="pv-h">Workouts</h3>
        <span className="small muted">{s.cards.workouts.source ?? s.cards.workouts.why_missing}</span></div>
      {s.workouts.length === 0 ? <p className="small muted">{s.workouts_known ? 'No workouts in this period.' : s.cards.workouts.why_missing}</p> : (
        <div className="table-scroll">
          <table className="overview">
            <thead><tr><th>Date</th><th>Type</th><th className="num">Duration</th><th className="num">Avg HR</th><th className="num">Max HR</th><th className="num">Calories</th><th className="num">Distance</th></tr></thead>
            <tbody>
              {s.workouts.map((w) => (
                <tr key={w.start}>
                  <td>{fmtDate(w.start.slice(0, 10), { weekday: 'short', day: 'numeric', month: 'short' })} {clock(w.start)}</td>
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
