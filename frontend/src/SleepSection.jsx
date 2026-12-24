// Sleep stages: one night (hypnogram + stage breakdown) or one bar per night (week, month).
// Our own colours and layout; values are the device's stage data, interruptions are counted by this app.
import { useEffect, useState } from 'react';
import { Bar, CartesianGrid, ComposedChart, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api } from './api.js';
import { fmtDate, fmtHM } from './format.js';
import { CardGroups } from './PeriodView.jsx';

export const STAGES = [
  ['awake', 'Awake', '#f2a600'], ['rem', 'REM', '#6a4ce2'], ['light', 'Light', '#9dc8f7'], ['deep', 'Deep', '#1757ac'],
];
const COLOR = Object.fromEntries(STAGES.map(([k, , c]) => [k, c]));
const LABEL = Object.fromEntries(STAGES.map(([k, l]) => [k, l]));
const clock = (iso) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

export default function SleepSection({ patientId, scope, sum, date, onOpenDay, real }) {
  return (
    <section className="card sleep-section" aria-label="Sleep">
      <div className="card-head">
        <h2>Sleep</h2>
        <span className="small muted">{scope === 'day' ? `night ending ${fmtDate(date, { weekday: 'short', day: 'numeric', month: 'short' })}` : 'one bar per night'}</span>
      </div>
      {scope === 'day' ? <Night patientId={patientId} date={date} sum={sum} real={real} /> : <Nights sum={sum} scope={scope} onOpenDay={onOpenDay} />}
    </section>
  );
}

function Night({ patientId, date, sum, real }) {
  const [d, setD] = useState(null);
  const [focus, setFocus] = useState(null);           // stage emphasised by hovering the list, donut or chart
  useEffect(() => { setD(null); api(`/patients/${patientId}/day?day=${date}`).then(setD).catch(() => setD({ main_sleep: null })); }, [patientId, date]);
  if (!d) return <p className="small muted">Loading sleep…</p>;
  const ms = d.main_sleep;
  if (!ms) return <p className="small muted">No sleep for this night. {sum?.cards?.sleep_min?.why_missing ?? ''}</p>;
  const st = ms.stats;
  const minutes = st?.minutes ?? (ms.stages ? { deep: ms.stages.deep, light: ms.stages.light, rem: ms.stages.rem, awake: ms.stages.awake } : {});
  return (
    <>
      <div className="night-grid">
        <NightStats ms={ms} prev={ms.previous} />
        <div className="night-chart">
          {ms.timeline?.length
            ? <>
                <NightChart ms={ms} focus={focus} setFocus={setFocus} />
                <Hypnogram timeline={ms.timeline} start={ms.start} end={ms.end} focus={focus} setFocus={setFocus} />
              </>
            : <p className="small muted">No stage timeline for this night: only stage totals were received.</p>}
        </div>
        <StagePanel minutes={minutes} inBed={ms.in_bed_minutes} focus={focus} setFocus={setFocus} />
      </div>
      <p className="pv-src">
        Stages and heart rate: {sum?.cards?.sleep_deep?.source ?? `${d.sleep_source ?? 'device'} sleep stages`}
        {!real && ' · stage timeline is synthetic demo data'} · interruptions, time to fall asleep, efficiency and lowest heart rate
        are calculated by this app from the stage timeline and continuous heart rate. Interruptions count every awakening
        between falling asleep and the final awakening (orange ticks).
      </p>
    </>
  );
}

const pctOf = (m, total) => (m != null && total ? Math.round((100 * m) / total) : null);

/** This night against the previous one (neutral arrows: a change is not judged good or bad). */
function NightStats({ ms, prev }) {
  const st = ms.stats, ps = prev?.stats;
  const rows = [
    ['Time in bed', ms.in_bed_minutes, prev?.in_bed_minutes, fmtHM],
    ['Time asleep', ms.minutes, prev?.minutes, fmtHM],
    ['Interruptions', st?.interruptions, ps?.interruptions, (v) => v,
      st ? `longest ${fmtHM(st.longest_awake_min)} · ${st.long_interruptions} over 5 min` : 'needs the stage timeline'],
    ['Fell asleep after', st?.latency_min, ps?.latency_min, (v) => `${v} min`,
      st?.latency_min === 0 ? 'the device starts the night at sleep onset' : null],
    ['Sleep efficiency', st?.efficiency_pct, ps?.efficiency_pct, (v) => `${v}%`, 'time asleep ÷ time in bed (this app)'],
    ['Lowest HR asleep', ms.lowest_hr?.bpm, prev?.lowest_hr?.bpm, (v) => `${v} bpm`,
      ms.lowest_hr ? `at ${clock(ms.lowest_hr.t)}` : 'no continuous heart rate'],
    ['Breathing rate', ms.breathing_rate, prev?.breathing_rate, (v) => `${v} br/min`, ms.breathing_rate == null ? 'not received for this night' : null],
  ];
  const sorted = [...rows].sort((a, b) => Number(a[1] == null) - Number(b[1] == null));   // no data last
  return (
    <div className="night-stats">
      <div className="small muted">This night{prev ? ' vs the previous night' : ''}</div>
      {sorted.map(([label, v, p, f, note]) => (
        <div key={label} className={`ns-row ${v == null ? 'nodata' : ''}`}>
          <div className="ns-label">{label}</div>
          <div className="ns-val">
            {v != null ? f(v) : <span className="muted small">no data</span>}
            {v != null && p != null && v !== p && <span className="ns-arrow" aria-label={v > p ? 'higher than the previous night' : 'lower than the previous night'}>{v > p ? '▲' : '▼'}</span>}
          </div>
          <div className="small muted">{p != null ? `previous ${f(p)}` : ''}{note ? `${p != null ? ' · ' : ''}${note}` : ''}</div>
        </div>
      ))}
    </div>
  );
}

const STAGE_ORDER = ['awake', 'light', 'rem', 'deep'];
const norm = (stage) => (stage === 'sleeping' ? 'light' : stage);

/** Heart rate through the night over stage-coloured bands; awakenings as ticks on top. */
function NightChart({ ms, focus, setFocus }) {
  const [hover, setHover] = useState(null);
  const W = 900, H = 300, L = 86, R = 10, T = 46, B = 26;
  const t0 = Date.parse(ms.start), t1 = Date.parse(ms.end), span = t1 - t0;
  const x = (iso) => L + ((Date.parse(iso) - t0) / span) * (W - L - R);
  const hr = ms.hr || [];
  const vals = hr.map((p) => p.bpm);
  const lo = vals.length ? Math.floor((Math.min(...vals) - 5) / 10) * 10 : 40;
  const hi = vals.length ? Math.ceil((Math.max(...vals) + 5) / 10) * 10 : 100;
  const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const stageAt = (ms0) => ms.timeline.find((s) => Date.parse(s.start) <= ms0 && ms0 < Date.parse(s.end));
  const segs = ms.timeline.filter((s) => COLOR[norm(s.stage)]);
  // HR path, broken at gaps over 10 min
  const paths = [];
  let cur = [];
  hr.forEach((p, i) => {
    if (i && Date.parse(p.t) - Date.parse(hr[i - 1].t) > 600000) { paths.push(cur); cur = []; }
    cur.push(p);
  });
  if (cur.length) paths.push(cur);
  const hours = [];
  for (let h = Math.ceil(t0 / 3600000) * 3600000; h <= t1; h += 3600000) hours.push(h);
  const ticks = [];
  for (let v = lo; v <= hi; v += 10) ticks.push(v);
  const onMove = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    if (px < L || px > W - R) return setHover(null);
    const tms = t0 + ((px - L) / (W - L - R)) * span;
    const s = stageAt(tms);
    const near = hr.reduce((best, p) => (Math.abs(Date.parse(p.t) - tms) < Math.abs(Date.parse(best?.t ?? 0) - tms) ? p : best), null);
    setHover({ px, t: new Date(tms).toISOString(), stage: s ? norm(s.stage) : null, bpm: near && Math.abs(Date.parse(near.t) - tms) < 300000 ? near.bpm : null });
  };
  const band = (s) => (focus ? (norm(s.stage) === focus ? 0.42 : 0.06) : 0.2);
  return (
    <div className="nc-wrap">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" onMouseMove={onMove} onMouseLeave={() => { setHover(null); setFocus(null); }}
        aria-label={`Heart rate and sleep stages from ${clock(ms.start)} to ${clock(ms.end)}`}>
        {/* stage strip + interruption ticks */}
        <text x={L - 6} y={14} textAnchor="end" fontSize="11" fill="#c77700">Interruptions</text>
        <text x={L - 6} y={34} textAnchor="end" fontSize="11" fill="var(--text-secondary)">Stage</text>
        {segs.map((s) => (
          <rect key={`s${s.start}`} x={x(s.start)} y={28} width={Math.max(1, x(s.end) - x(s.start))} height={8}
            fill={COLOR[norm(s.stage)]} opacity={focus && norm(s.stage) !== focus ? 0.25 : 1}
            onMouseEnter={() => setFocus(norm(s.stage))} />
        ))}
        {(ms.stats?.awakenings || []).map((a) => (
          <g key={`a${a.start}`}>
            <rect x={x(a.start) - 1} y={4} width={Math.max(3, x(a.end) - x(a.start))} height={16} fill="#f2a600" rx="1">
              <title>{`Awake ${clock(a.start)}–${clock(a.end)} (${fmtHM(a.minutes)})`}</title>
            </rect>
            <line x1={x(a.start) + 0.5} x2={x(a.start) + 0.5} y1={20} y2={H - B} stroke="#f2a600" strokeOpacity="0.45" />
          </g>
        ))}
        {/* stage bands */}
        {segs.map((s) => (
          <rect key={`b${s.start}`} x={x(s.start)} y={T} width={Math.max(1, x(s.end) - x(s.start))} height={H - T - B}
            fill={COLOR[norm(s.stage)]} opacity={band(s)} />
        ))}
        {ticks.map((v) => (
          <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--grid)" />
            <text x={L - 6} y={y(v) + 4} textAnchor="end" fontSize="11" fill="var(--text-secondary)">{v}</text></g>
        ))}
        {paths.map((pp, i) => (
          <polyline key={i} points={pp.map((p) => `${x(p.t).toFixed(1)},${y(p.bpm).toFixed(1)}`).join(' ')} fill="none"
            stroke="#3a3a3a" strokeWidth="1.2" strokeOpacity={focus ? 0.5 : 0.9} />
        ))}
        {focus && paths.flatMap((pp) => {                 // the emphasised stage's heart rate, one line per stretch of that stage
          const runs = [];
          let run = [];
          pp.forEach((p) => {
            if (norm(stageAt(Date.parse(p.t))?.stage ?? '') === focus) run.push(p);
            else if (run.length) { runs.push(run); run = []; }
          });
          if (run.length) runs.push(run);
          return runs;
        }).map((run, i) => (run.length > 1
          ? <polyline key={`f${i}`} fill="none" stroke={COLOR[focus]} strokeWidth="2"
              points={run.map((p) => `${x(p.t).toFixed(1)},${y(p.bpm).toFixed(1)}`).join(' ')} />
          : <circle key={`f${i}`} cx={x(run[0].t)} cy={y(run[0].bpm)} r="2.5" fill={COLOR[focus]} />))}
        {ms.lowest_hr && <g><circle cx={x(ms.lowest_hr.t)} cy={y(ms.lowest_hr.bpm)} r="4" fill="#fff" stroke="#191919" strokeWidth="1.5" />
          <text x={x(ms.lowest_hr.t)} y={y(ms.lowest_hr.bpm) + 16} textAnchor="middle" fontSize="11">{`lowest ${ms.lowest_hr.bpm}`}</text></g>}
        {hours.map((h) => (
          <text key={h} x={x(new Date(h).toISOString())} y={H - 8} textAnchor="middle" fontSize="11" fill="var(--text-secondary)">
            {new Date(h).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}
          </text>
        ))}
        {hover && <line x1={hover.px} x2={hover.px} y1={T} y2={H - B} stroke="#191919" strokeOpacity="0.4" />}
        {!hr.length && <text x={(L + W) / 2} y={(T + H) / 2} textAnchor="middle" fontSize="12" fill="var(--text-secondary)">No continuous heart rate for this night</text>}
      </svg>
      {hover && (
        <div className="tip small nc-tip" style={{ left: `${(hover.px / W) * 100}%` }}>
          <strong>{clock(hover.t)}</strong> · {hover.stage ? LABEL[hover.stage] : '—'}{hover.bpm != null && ` · ${Math.round(hover.bpm)} bpm`}
        </div>
      )}
    </div>
  );
}

/** Stage list and time-in-bed donut; hovering a stage emphasises it everywhere. */
function StagePanel({ minutes, inBed, focus, setFocus }) {
  const total = inBed || STAGE_ORDER.reduce((a, k) => a + (minutes[k] || 0), 0);
  const R = 52, C = 2 * Math.PI * R;
  let acc = 0;
  const arcs = STAGE_ORDER.map((k) => {
    const frac = total ? (minutes[k] || 0) / total : 0;
    const arc = { k, len: frac * C, off: acc * C };
    acc += frac;
    return arc;
  });
  return (
    <div className="stage-panel" onMouseLeave={() => setFocus(null)}>
      <div className="small muted">Sleep stages · time in each</div>
      <div className="sp-body">
        <ul className="sp-list">
          {STAGE_ORDER.map((k) => (
            <li key={k} tabIndex={0} className={focus === k ? 'on' : focus ? 'off' : ''}
              onMouseEnter={() => setFocus(k)} onFocus={() => setFocus(k)} onBlur={() => setFocus(null)}>
              <i style={{ background: COLOR[k] }} /> <span className="sp-name">{LABEL[k]}</span>
              <span className="sp-val">{minutes[k] != null ? fmtHM(minutes[k]) : '—'}</span>
              <span className="sp-pct muted">{pctOf(minutes[k], total) != null ? `${pctOf(minutes[k], total)}%` : ''}</span>
            </li>
          ))}
        </ul>
        <svg viewBox="0 0 140 140" width="140" height="140" role="img" aria-label={`Time in bed ${fmtHM(total)}`}>
          {arcs.map((a) => (
            <circle key={a.k} cx="70" cy="70" r={R} fill="none" stroke={COLOR[a.k]} strokeWidth={focus === a.k ? 18 : 13}
              strokeDasharray={`${a.len} ${C - a.len}`} strokeDashoffset={-a.off} transform="rotate(-90 70 70)"
              opacity={focus && focus !== a.k ? 0.3 : 1} onMouseEnter={() => setFocus(a.k)} style={{ cursor: 'pointer' }} />
          ))}
          <text x="70" y="64" textAnchor="middle" fontSize="11" fill="var(--text-secondary)">{focus ? LABEL[focus] : 'Time in bed'}</text>
          <text x="70" y="84" textAnchor="middle" fontSize="18" fontWeight="600">{focus ? fmtHM(minutes[focus] ?? 0) : fmtHM(total)}</text>
        </svg>
      </div>
    </div>
  );
}

/** Stage rows over the night: Awake at the top, Deep at the bottom. */
function Hypnogram({ timeline, start, end, focus, setFocus }) {
  const W = 900, rowH = 30, top = 6, left = 86, H = top + rowH * 4 + 26;
  const t0 = Date.parse(start), t1 = Date.parse(end), span = t1 - t0;
  const x = (iso) => left + ((Date.parse(iso) - t0) / span) * (W - left - 10);
  const order = ['awake', 'rem', 'light', 'deep'];
  const y = (stage) => top + Math.max(0, order.indexOf(norm(stage))) * rowH;
  const hours = [];
  for (let h = Math.ceil(t0 / 3600000) * 3600000; h <= t1; h += 3600000) hours.push(h);
  const segs = timeline.filter((s) => COLOR[norm(s.stage)]);
  return (
    <svg className="hypnogram" viewBox={`0 0 ${W} ${H}`} width="100%" role="img" onMouseLeave={() => setFocus(null)}
      aria-label={`Sleep stages from ${clock(start)} to ${clock(end)}`}>
      {order.map((k, i) => (
        <g key={k} onMouseEnter={() => setFocus(k)}>
          <rect x={left} y={top + i * rowH} width={W - left - 10} height={rowH} fill={focus === k ? '#ececec' : i % 2 ? '#fafafa' : '#f4f4f4'} />
          <text x={left - 8} y={top + i * rowH + rowH / 2 + 4} textAnchor="end" fontSize="13"
            fontWeight={focus === k ? 700 : 400} fill="var(--text-secondary)">{LABEL[k]}</text>
        </g>
      ))}
      {segs.slice(1).map((s, i) => (
        <line key={`c${i}`} x1={x(s.start)} x2={x(s.start)} y1={y(segs[i].stage) + rowH / 2} y2={y(s.stage) + rowH / 2} stroke="#c9c9c9" strokeWidth="1" />
      ))}
      {segs.map((s) => (
        <rect key={s.start} x={x(s.start)} y={y(s.stage) + 5} width={Math.max(1.5, x(s.end) - x(s.start))} height={rowH - 10} rx="3"
          fill={COLOR[norm(s.stage)]} opacity={focus && norm(s.stage) !== focus ? 0.2 : 1} onMouseEnter={() => setFocus(norm(s.stage))}>
          <title>{`${LABEL[norm(s.stage)]}: ${clock(s.start)}–${clock(s.end)} (${fmtHM((Date.parse(s.end) - Date.parse(s.start)) / 60000)})`}</title>
        </rect>
      ))}
      {hours.map((h) => (
        <text key={h} x={x(new Date(h).toISOString())} y={H - 6} textAnchor="middle" fontSize="12" fill="var(--text-secondary)">
          {new Date(h).toLocaleTimeString('en-GB', { hour: '2-digit' })}
        </text>
      ))}
    </svg>
  );
}

/** Week / month: one stacked bar per night; nights without data are hatched, never zero. */
function Nights({ sum, scope, onOpenDay }) {
  if (!sum) return <p className="small muted">Loading sleep…</p>;
  const data = sum.days.map((d, i) => ({
    i, date: d.date, status: d.status,
    deep: d.sleep_deep, rem: d.sleep_rem, light: d.sleep_light, awake: d.sleep_awake, asleep: d.sleep_min,
    interruptions: d.sleep_interruptions,
  }));
  const any = data.some((d) => d.asleep != null);
  const gaps = data.filter((d) => d.asleep == null);
  return (
    <>
      <CardGroups s={sum} scope={scope} groups={[['', ['sleep_min', 'sleep_deep', 'sleep_rem', 'sleep_light', 'sleep_awake', 'sleep_interruptions']]]} />
      {!any ? <p className="small muted">{sum.cards.sleep_min.why_missing ?? 'No sleep in this period.'}</p> : (
        <>
          <div className="legend small">{STAGES.slice().reverse().map(([k, l, c]) => <span key={k}><i className="sw" style={{ background: c }} /> {l}</span>)}
            <span className="muted">Hatched: no sleep that night · click a night to open it</span></div>
          <ResponsiveContainer width="100%" height={200}>
            <ComposedChart data={data} margin={{ top: 10, right: 12, bottom: 0, left: 0 }} style={{ cursor: 'pointer' }}
              onClick={(s) => { const r = data[Number(s?.activeTooltipIndex)]; if (r) onOpenDay(r.date); }}>
              <defs><pattern id="sl-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <rect width="6" height="6" fill="#f7f7f7" /><line x1="0" y1="0" x2="0" y2="6" stroke="#9a9a9a" strokeWidth="1.5" /></pattern></defs>
              {gaps.map((g) => <ReferenceArea key={g.i} x1={g.i - 0.5} x2={g.i + 0.5} fill="url(#sl-hatch)" fillOpacity={1} ifOverflow="hidden" />)}
              <CartesianGrid vertical={false} stroke="var(--grid)" />
              <XAxis type="number" dataKey="i" domain={[-0.5, data.length - 0.5]} allowDataOverflow tick={{ fontSize: 11 }} stroke="var(--axis)"
                ticks={data.map((d) => d.i).filter((i) => data.length <= 7 || i % 5 === (data.length - 1) % 5)}
                tickFormatter={(i) => fmtDate(data[i]?.date ?? data[0].date, data.length > 7 ? { day: 'numeric', month: 'short' } : { weekday: 'short', day: 'numeric' })} />
              <YAxis width={40} tick={{ fontSize: 11 }} stroke="var(--axis)" tickFormatter={(m) => `${Math.round(m / 60)}h`} />
              {['deep', 'light', 'rem', 'awake'].map((k, idx) => (
                <Bar key={k} dataKey={k} stackId="s" fill={COLOR[k]} maxBarSize={28} isAnimationActive={false} radius={idx === 3 ? [3, 3, 0, 0] : 0} />
              ))}
              <Tooltip isAnimationActive={false} cursor={{ fill: 'rgba(0,0,0,0.04)' }} content={({ active, payload }) => {
                if (!active || !payload?.length) return null;
                const r = payload[0].payload;
                return (
                  <div className="tip small">
                    <strong>Night ending {fmtDate(r.date, { weekday: 'short', day: 'numeric', month: 'short' })}</strong>
                    {r.asleep == null ? <div className="muted">no sleep</div> : <>
                      <div>Asleep {fmtHM(r.asleep)}</div>
                      {STAGES.map(([k, l]) => r[k] != null && <div key={k}>{l} {fmtHM(r[k])}</div>)}
                      {r.interruptions != null && <div>Interruptions {r.interruptions}</div>}
                    </>}
                  </div>
                );
              }} />
            </ComposedChart>
          </ResponsiveContainer>
        </>
      )}
    </>
  );
}
