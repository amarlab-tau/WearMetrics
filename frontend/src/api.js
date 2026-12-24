// Same-origin JSON client. The session lives in an HttpOnly cookie the browser sends automatically;
// unsafe methods carry X-Requested-With, which the server requires as a CSRF defence.
let onUnauthorized = () => {};
export const setUnauthorizedHandler = (fn) => (onUnauthorized = fn);

export class ApiError extends Error {
  constructor(status, detail) {
    const structured = detail && typeof detail === 'object' && !Array.isArray(detail);
    super(structured ? detail.message : typeof detail === 'string' ? detail : JSON.stringify(detail));
    this.status = status;
    this.detail = detail;
    this.errors = structured ? detail.errors || {} : {}; // per-field messages, for inline form errors
  }
}

export async function api(path, { method = 'GET', body, headers = {}, quiet401 = false } = {}) {
  const res = await fetch(`/api${path}`, {
    method,
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(method !== 'GET' ? { 'X-Requested-With': 'wcs' } : {}),
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && !quiet401) onUnauthorized();
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null;
  if (!res.ok) throw new ApiError(res.status, formatDetail(data?.detail) ?? res.statusText);
  return data;
}

function formatDetail(d) {
  if (!d) return null;
  if (typeof d === 'object' && !Array.isArray(d)) return d;
  if (Array.isArray(d)) return d.map((e) => `${(e.loc || []).slice(1).join('.')}: ${e.msg}`).join('; ');
  return d;
}
