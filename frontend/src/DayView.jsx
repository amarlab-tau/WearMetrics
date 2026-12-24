// One day at a glance: measured totals plus a 24-hour timeline (local time of the patient).
import { useEffect, useMemo, useState } from 'react';
import {
  CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { api } from './api.js';
import { fmtDate, fmtHM } from './format.js';

const C = { hr: '#257de0', sleep: '#5b5fc7', workout: '#0f8f7e', notWorn: '#8c8c8c', noData: '#efefef', mark: '#191919' };
const LAYERS = [
  ['hr', 'Heart rate'], ['sleep', 'Sleep'], ['workouts', 'Workouts'], ['notWorn', 'Not worn'], ['sync', 'Last synced'], ['labels', 'Min / max HR'],
];
const hhmm = (min) => {
  const m = ((Math.round(min) % 1440) + 1440) % 1440; // a sleep that began yesterday evening wraps, e.g. -60 -> 23:00
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
};

export default function DayView({ patientId, data, days, sel, setSel, metricByKey, nav = true, showSummary = true, bare = false }) {
  const day = days[sel];
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [show, setShow] = useState(() => Object.fromEntries(LAYERS.map(([k]) => [k, true])));

  useEffect(() => {
    if (!day) return;
    setD(null); setErr(null);
    api(`/patients/${patientId}/day?day=${day.date}`).then(setD).catch((e) => setErr(e.message));
  }, [patientId, day?.date, data]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!day) return null;
  const val = (k) => {
    const m = data.metrics[k];
    if (!m || !m.available) return { na: true, reason: m?.na_reason };
    const pt = m.series[day.i];
    return { v: pt?.value, m, meta: metricByKey[k] };
  };
  const isLast = sel === days.length - 1;

  return (
    <section className={bare ? 'dayview' : 'card dayview'} aria-label="Day view">
      <div className="dv-head">
        {nav && <button type="button" className="icon" aria-label="Previous day" disabled={sel === 0} onClick={() => setSel(sel - 1)}>◀</button>}
        <h2>{fmtDate(day.date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</h2>
        {nav && <button type="button" className="icon" aria-label="Next day" disabled={isLast} onClick={() => setSel(sel + 1)}>▶</button>}
        {nav && <button type="button" className="btn small" disabled={isLast} onClick={() => setSel(days.length - 1)}>Today</button>}
        {d && <span className="small muted">Times are local (UTC{d.utc_offset})</span>}
      </div>

      {showSummary && <Summary day={day} val={val} d={d} real={data.real} />}

      {err && <p className="small error">{err}</p>}
      {!d && !err && <p className="small muted">Loading the day…</p>}
      {d && !d.intraday && (
        <p className="small muted note">
          No intraday data for this patient{data.real ? '' : ' (the synthetic demo data has daily values only)'}: the 24-hour timeline needs
          continuous heart rate.
        </p>
      )}
      {d && d.intraday && (
        <>
          <div className="dv-toggles" role="group" aria-label="Timeline layers">
            {LAYERS.map(([k, label]) => (
              <label key={k} className="check small">
                <input type="checkbox" checked={show[k]} onChange={(e) => setShow((s) => ({ ...s, [k]: e.target.checked }))} />
                <i className={`sw-dv sw-${k}`} aria-hidden /> {label}
              </label>
            ))}
          </div>
          <Timeline d={d} show={show} />
          <p className="small muted">
            Not worn (hatched): gaps in continuous heart rate longer than the device's regular interval. Grey: after the last
            data received (or before the first), so not known. {d.min_hr?.basis === 'night' && 'No sleep session from the device for this night: the minimum is for 00:00–07:00.'}
          </p>
        </>
      )}
    </section>
  );
}

function Tile({ label, children, sub }) {
  return (
    <div className="dv-tile">
      <div className="small muted">{label}</div>
      <div className="dv-val">{children}</div>
      {sub && <div className="small muted">{sub}</div>}
    </div>
  );
}

function shown(x, fmt) {
  if (x.na) return <span className="na small" title={x.reason}>{/demo/i.test(x.reason ?? '') ? 'not in demo data' : 'not provided by device'}</span>;
  if (x.v == null) return <span className="muted small">no data</span>;
  return fmt(x.v);
}

function Summary({ day, val, d, real }) {
  const active = val('active_minutes'), total = val('total_energy'), activeKcal = val('active_energy');
  const steps = val('steps'), dist = val('distance'), sleep = val('sleep_duration');
  const ms = d?.main_sleep;
  const clock = (iso) => (d ? hhmm((Date.parse(iso) - Date.parse(d.start)) / 60000) : '');
  return (
    <div className="dv-summary">
      <Tile label="Active time">{shown(active, (v) => fmtHM(v))}</Tile>
      <Tile label="Calories" sub={!activeKcal.na && activeKcal.v != null ? `${Math.round(activeKcal.v).toLocaleString('en-GB')} active` : null}>
        {shown(total, (v) => `${Math.round(v).toLocaleString('en-GB')} kcal`)}
      </Tile>
      <Tile label="Steps" sub={dist.na ? null : dist.v != null ? `${dist.v.toFixed(2)} km` : 'distance: no data'}>
        {shown(steps, (v) => Math.round(v).toLocaleString('en-GB'))}
      </Tile>
      <Tile label="Sleep" sub={ms ? `${clock(ms.start)}–${clock(ms.end)}` : null}>{shown(sleep, (v) => fmtHM(v))}</Tile>
      <Tile label="Wear time" sub={!day.window_minutes ? null : !real ? `of ${fmtHM(day.window_minutes)} sleep window`
        : day.window_minutes < 1440 ? `of ${fmtHM(day.window_minutes)} with data so far` : 'of 24 h'}>
        {day.status === 'missing' ? <span className="muted small">no data</span> : fmtHM(day.wear_minutes)}
      </Tile>
    </div>
  );
}

function Timeline({ d, show }) {
  const t0 = Date.parse(d.start);
  const x = (iso) => Math.max(0, Math.min(1440, (Date.parse(iso) - t0) / 60000));
  const { pts, lo, hi } = useMemo(() => {
    // Break the line where the device was not worn.
    const breaks = d.not_worn.map((n) => x(n.start));
    const out = [];
    let bi = 0;
    for (const s of d.samples) {
      const xm = x(s.t);
      while (bi < breaks.length && breaks[bi] <= xm) { out.push({ x: breaks[bi], hr: null }); bi += 1; }
      out.push({ x: xm, hr: s.bpm });
    }
    const v = d.samples.map((s) => s.bpm);
    return { pts: out, lo: Math.floor((Math.min(...v) - 8) / 10) * 10, hi: Math.ceil((Math.max(...v) + 12) / 10) * 10 };
  }, [d]); // eslint-disable-line react-hooks/exhaustive-deps
  const dataEnd = d.data_until ? x(d.data_until) : 0;
  const dataStart = d.data_from ? x(d.data_from) : 0;
  const syncX = d.last_synced_at && x(d.last_synced_at) > 0 && x(d.last_synced_at) < 1440 ? x(d.last_synced_at) : null;
  const top = hi, strip = (hi - lo) * 0.08;

  return (
    <div className="dv-chart" role="img" aria-label={`Heart rate over the day, ${lo + 8} to ${hi - 12} bpm range, with sleep, workouts and not-worn periods`}>
      <ResponsiveContainer width="100%" height={260}>
        <ComposedChart data={pts} margin={{ top: 24, right: 16, bottom: 0, left: 0 }}>
          <defs>
            <pattern id="dv-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="#f7f7f7" />
              <line x1="0" y1="0" x2="0" y2="6" stroke={C.notWorn} strokeWidth="1.5" />
            </pattern>
          </defs>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="x" type="number" domain={[0, 1440]} ticks={[0, 180, 360, 540, 720, 900, 1080, 1260, 1440]}
            tickFormatter={(m) => String(m / 60).padStart(2, '0')} tick={{ fontSize: 11 }} stroke="var(--axis)" />
          <YAxis domain={[lo, hi]} width={40} tick={{ fontSize: 11 }} stroke="var(--axis)" unit="" allowDataOverflow />

          {dataEnd < 1440 && <ReferenceArea x1={dataEnd} x2={1440} fill={C.noData} fillOpacity={1} ifOverflow="extendDomain"
            label={{ value: 'no data yet', position: 'insideTop', fontSize: 11, fill: '#8a8a8a' }} />}
          {dataStart > 0 && <ReferenceArea x1={0} x2={dataStart} fill={C.noData} fillOpacity={1}
            label={{ value: 'before first data', position: 'insideTop', fontSize: 11, fill: '#8a8a8a' }} />}
          {show.notWorn && d.not_worn.map((n) => (
            <ReferenceArea key={n.start} x1={x(n.start)} x2={x(n.end)} fill="url(#dv-hatch)" fillOpacity={1} />
          ))}
          {show.sleep && d.sleeps.map((s) => (
            <ReferenceArea key={s.start} x1={x(s.start)} x2={x(s.end)} fill={C.sleep} fillOpacity={s.nap ? 0.08 : 0.14}
              label={{ value: s.nap ? 'nap' : 'sleep', position: 'insideTopLeft', fontSize: 11, fill: C.sleep }} />
          ))}
          {show.workouts && d.workouts.map((w) => (
            <ReferenceArea key={w.start} x1={x(w.start)} x2={Math.max(x(w.end), x(w.start) + 4)} y1={top - strip} y2={top}
              fill={C.workout} fillOpacity={0.85}
              label={{ value: `▼ ${(w.type || 'workout').replace(/_/g, ' ')}`, position: 'top', fontSize: 11, fill: C.workout }} />
          ))}
          {show.hr && <Line dataKey="hr" stroke={C.hr} strokeWidth={1.4} dot={false} activeDot={{ r: 3 }} connectNulls={false} isAnimationActive={false} />}
          {show.sync && syncX != null && (
            <ReferenceLine x={syncX} stroke={C.mark} strokeDasharray="4 3"
              label={{ value: `synced ${hhmm(syncX)}`, position: 'insideTopRight', fontSize: 11, fill: C.mark }} />
          )}
          {show.labels && d.min_hr && (
            <ReferenceDot x={x(d.min_hr.t)} y={d.min_hr.bpm} r={4} fill="#fff" stroke={C.mark} strokeWidth={1.5}
              label={{ value: `min ${d.min_hr.bpm} (${d.min_hr.basis === 'sleep' ? 'sleep' : 'night'})`, position: 'bottom', fontSize: 11, fill: C.mark }} />
          )}
          {show.labels && d.max_hr && (
            <ReferenceDot x={x(d.max_hr.t)} y={d.max_hr.bpm} r={4} fill={C.mark} stroke="#fff"
              label={{ value: `max ${d.max_hr.bpm}`, position: 'top', fontSize: 11, fill: C.mark }} />
          )}
          <Tooltip isAnimationActive={false} cursor={{ stroke: 'var(--axis)' }}
            content={({ active, payload }) => (active && payload?.[0]?.payload?.hr != null
              ? <div className="tip small"><strong>{hhmm(payload[0].payload.x)}</strong> · {payload[0].payload.hr} bpm</div> : null)} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
