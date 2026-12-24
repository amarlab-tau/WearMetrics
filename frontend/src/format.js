export const DEVICE_LABEL = { whoop: 'Whoop', polar: 'Polar', garmin: 'Garmin', oura: 'Oura', file_import: 'File import' };

export const CONNECTION_LABEL = {
  not_connected: 'Not connected', pending: 'Connection pending', connected: 'Connected', error: 'Connection error',
};

/** Local calendar date as YYYY-MM-DD (not UTC). */
export const todayISO = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

export const fmtDate = (iso, opts = { day: 'numeric', month: 'short' }) =>
  new Date(iso + (iso.length === 10 ? 'T12:00:00Z' : '')).toLocaleDateString('en-GB', { ...opts, timeZone: 'UTC' });

export function fmtHM(min) {
  if (min == null) return '—';
  const sign = min < 0 ? '−' : '';
  const a = Math.abs(min);
  const h = Math.floor(a / 60), m = Math.round(a % 60);
  return `${sign}${h}h ${String(m).padStart(2, '0')}m`;
}

const UNIT_TIGHT = new Set(['%', '°C', 'Δ°C']);

/** Format a value for a catalog metric + resolved provider spec ({unit, decimals}). */
export function fmtValue(metric, spec, v, { unit = true } = {}) {
  if (v == null) return '—';
  if (metric?.format === 'hm') return fmtHM(v);
  const d = spec?.decimals ?? 0;
  let s = Number(v).toLocaleString('en-GB', { minimumFractionDigits: d, maximumFractionDigits: d });
  if (spec?.unit === 'Δ°C' && v > 0) s = '+' + s;
  if (!unit || !spec?.unit || spec.unit.includes('…') || spec.unit.includes('–') || spec.unit === 'load') return s;
  return UNIT_TIGHT.has(spec.unit) ? s + (spec.unit === 'Δ°C' ? ' °C' : spec.unit === '%' ? '%' : ' ' + spec.unit) : `${s} ${spec.unit}`;
}

export function fmtDelta(metric, spec, delta, pct) {
  if (delta == null) return null;
  const arrow = delta > 0 ? '▲' : delta < 0 ? '▼' : '';
  if (metric?.format === 'hm') return `${arrow} ${fmtHM(Math.abs(delta))}`;
  if (pct != null && !(spec?.unit || '').includes('°C') && !(spec?.unit || '').includes('…')) return `${arrow} ${Math.abs(pct).toFixed(0)}%`;
  const d = Math.max(spec?.decimals ?? 0, 1);
  return `${arrow} ${Math.abs(delta).toFixed(d)}`;
}

export function relTime(iso, now = Date.now()) {
  if (!iso) return 'never';
  const s = (now - new Date(iso).getTime()) / 1000;
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400 * 2) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}
export const isStale = (iso, now = Date.now()) => !iso || now - new Date(iso).getTime() > 48 * 3600 * 1000;

/** Human-readable rule text. `metric` is the catalog entry (may be undefined for data-quality rules). */
export function describeRule(r, metric) {
  const name = metric?.short ?? r.metric;
  const unitAbs = metric?.format === 'hm' ? fmtHM(r.amount) : `${r.amount}${metric?.unit ? ' ' + metric.unit : ''}`;
  const streak = r.consecutive > 1 ? `, ${r.consecutive}+ days running` : '';
  switch (r.kind) {
    case 'baseline':
      return `${name} ${r.unit === 'pct' ? `${r.amount}%` : unitAbs} ${r.direction} baseline${streak}`;
    case 'threshold':
      return `${name} ${r.direction === 'below' ? '<' : '>'} ${metric?.format === 'hm' ? fmtHM(r.amount) : r.amount}${streak}`;
    case 'outside_band':
      return `${name} outside baseline band${r.direction !== 'either' ? ` (${r.direction})` : ''}${streak}`;
    case 'missing':
      return `${r.min_days}+ days with no data in ${r.window_days}`;
    case 'low_wear':
      return `${r.min_days}+ low-wear days in ${r.window_days}`;
    default:
      return r.id;
  }
}
