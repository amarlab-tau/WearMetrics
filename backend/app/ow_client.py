"""Small client for an external Open Wearables (OW) server.

Only the endpoints this app needs, with paths and fields as published in OW's own
/openapi.json (Open Wearables API 1.0.0, checked 2026-12-15):

  POST /api/v1/users                                          create a user
  POST /api/v1/users/{user_id}/connect-token                  token for the patient's own sign-in (expires_at)
  GET  /api/v1/users/{user_id}                                read a user
  GET  /api/v1/oauth/{provider}/authorize                     provider sign-in link, called with the patient's
                                                              connect token (never the API key) and redirect_uri
  GET  /api/v1/users/{user_id}/connections                    connection status per provider
  GET  /api/v1/users/{user_id}/data-sources                   devices (provenance)
  POST /api/v1/providers/{provider}/users/{user_id}/sync      ask OW to pull new data from the vendor (async)
  POST /api/v1/providers/{provider}/users/{user_id}/sync/historical?days=
  GET  /api/v1/users/{user_id}/sync/runs                      progress of OW's own pulls
  GET  /api/v1/users/{user_id}/timeseries                     samples (continuous HR, nightly HRV, ...)
  GET  /api/v1/users/{user_id}/events/sleep                   sleep sessions
  GET  /api/v1/users/{user_id}/events/workouts                workouts
  GET  /api/v1/users/{user_id}/summaries/activity             daily steps / energy / active minutes
  GET  /api/v1/users/{user_id}/health-scores                  vendor scores (Polar Nightly Recharge, sleep score, ...)

The API key goes in the X-Open-Wearables-API-Key header. It is read from the environment and is
never logged, put in an exception message or returned to a browser.
"""
import json
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Iterator, List, Optional

from . import config

log = logging.getLogger("wcs.ow")

PAGE = 1000  # OW's maximum page size for timeseries / events


class OWError(Exception):
    """A failed call to Open Wearables. `message` is safe to show to a clinician (no secrets)."""

    def __init__(self, message: str, *, status: Optional[int] = None, kind: str = "error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.kind = kind  # not_configured | unreachable | timeout | auth | not_found | bad_request | server | error


def _iso(dt) -> str:
    return dt.isoformat() if isinstance(dt, datetime) else str(dt)


class OpenWearables:
    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None, timeout: Optional[float] = None):
        self.base_url = (base_url if base_url is not None else config.OPEN_WEARABLES_BASE_URL).rstrip("/")
        self._key = api_key if api_key is not None else config.OPEN_WEARABLES_API_KEY
        self.timeout = timeout or config.OPEN_WEARABLES_TIMEOUT_SECONDS

    def __repr__(self):  # never show the key
        return f"OpenWearables(base_url={self.base_url!r})"

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self._key)

    # ------------------------------------------------------------------ transport
    def _request(self, method: str, path: str, params: Optional[dict] = None, body: Any = None,
                 connect_token: Optional[str] = None) -> Any:
        if not self.configured:
            raise OWError("Open Wearables is not configured (set OPEN_WEARABLES_BASE_URL and OPEN_WEARABLES_API_KEY).",
                          kind="not_configured")
        q = urllib.parse.urlencode([(k, v) for k, v in (params or {}).items() if v is not None], doseq=True)
        url = f"{self.base_url}{path}" + (f"?{q}" if q else "")
        data = json.dumps(body).encode() if body is not None else (b"" if method in ("POST", "PUT") else None)
        # A patient-initiated call carries only their connect token, never the API key.
        auth = {"X-Open-Wearables-Connect-Token": connect_token} if connect_token else {"X-Open-Wearables-API-Key": self._key}
        req = urllib.request.Request(url, data=data, method=method, headers={
            **auth, "Accept": "application/json",
            **({"Content-Type": "application/json"} if body is not None else {}),
        })
        log.debug("OW %s %s", method, path)  # path only: no key, no query values
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            detail = _detail(e)
            kind = {401: "auth", 403: "auth", 404: "not_found", 400: "bad_request", 422: "bad_request"}.get(
                e.code, "server" if e.code >= 500 else "error")
            msg = {
                "auth": ("Open Wearables refused the connect token (expired or invalid)." if connect_token else
                         "Open Wearables refused the API key (check OPEN_WEARABLES_API_KEY)."),
                "not_found": f"Open Wearables: not found ({detail})" if detail else "Open Wearables: not found.",
                "server": f"Open Wearables had an internal error (HTTP {e.code}).",
            }.get(kind, f"Open Wearables rejected the request (HTTP {e.code}): {detail}")
            log.warning("OW %s %s -> HTTP %s", method, path, e.code)
            raise OWError(msg, status=e.code, kind=kind) from None
        except (socket.timeout, TimeoutError):
            log.warning("OW %s %s -> timeout", method, path)
            raise OWError(f"Open Wearables did not answer within {self.timeout:.0f} s.", kind="timeout") from None
        except urllib.error.URLError as e:
            log.warning("OW %s %s -> unreachable (%s)", method, path, type(e.reason).__name__)
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise OWError(f"Open Wearables did not answer within {self.timeout:.0f} s.", kind="timeout") from None
            raise OWError(f"Cannot reach Open Wearables at {self.base_url}. Is it running?", kind="unreachable") from None

    def _cursor_pages(self, path: str, params: dict) -> Iterator[dict]:
        params = {**params, "limit": PAGE}
        for _ in range(500):  # hard stop against a cursor that never ends
            page = self._request("GET", path, params)
            yield from page.get("data") or []
            pg = page.get("pagination") or {}
            if not pg.get("has_more") or not pg.get("next_cursor"):
                return
            params["cursor"] = pg["next_cursor"]

    # ------------------------------------------------------------------ users and connections
    def create_user(self, external_user_id: str) -> dict:
        # Pseudonymous: no first_name / last_name / email are sent, only this app's internal id.
        return self._request("POST", "/api/v1/users", body={"external_user_id": external_user_id})

    def get_user(self, user_id: str) -> dict:
        return self._request("GET", f"/api/v1/users/{user_id}")

    def mint_connect_token(self, user_id: str) -> dict:
        """{token, expires_at, pair_url}. The token only lets its holder start a provider sign-in for this user."""
        return self._request("POST", f"/api/v1/users/{user_id}/connect-token")

    def authorization_url_for_patient(self, provider: str, user_id: str, connect_token: str, redirect_uri: str) -> str:
        r = self._request("GET", f"/api/v1/oauth/{provider}/authorize",
                          {"user_id": user_id, "redirect_uri": redirect_uri}, connect_token=connect_token)
        url = (r or {}).get("authorization_url")
        if not url:
            raise OWError("Open Wearables did not return a sign-in link.")
        return url

    def connections(self, user_id: str) -> List[dict]:
        return self._request("GET", f"/api/v1/users/{user_id}/connections") or []

    def data_sources(self, user_id: str) -> List[dict]:
        return (self._request("GET", f"/api/v1/users/{user_id}/data-sources") or {}).get("items") or []

    # ------------------------------------------------------------------ OW's pull from the vendor
    def request_sync(self, provider: str, user_id: str) -> dict:
        return self._request("POST", f"/api/v1/providers/{provider}/users/{user_id}/sync") or {}

    def request_historical_sync(self, provider: str, user_id: str, days: int) -> dict:
        return self._request("POST", f"/api/v1/providers/{provider}/users/{user_id}/sync/historical", {"days": days}) or {}

    def sync_runs(self, user_id: str, limit: int = 20) -> List[dict]:
        return self._request("GET", f"/api/v1/users/{user_id}/sync/runs", {"limit": limit}) or []

    # ------------------------------------------------------------------ data
    def timeseries(self, user_id: str, start, end, types: List[str], provider: Optional[str] = None) -> List[dict]:
        return list(self._cursor_pages(f"/api/v1/users/{user_id}/timeseries", {
            "start_time": _iso(start), "end_time": _iso(end), "types": types, "resolution": "raw", "provider": provider}))

    def sleep_sessions(self, user_id: str, start, end, provider: Optional[str] = None) -> List[dict]:
        return list(self._cursor_pages(f"/api/v1/users/{user_id}/events/sleep", {
            "start_date": _iso(start), "end_date": _iso(end), "include": ["stages"], "provider": provider}))

    def workouts(self, user_id: str, start, end, provider: Optional[str] = None) -> List[dict]:
        return list(self._cursor_pages(f"/api/v1/users/{user_id}/events/workouts", {
            "start_date": _iso(start), "end_date": _iso(end), "provider": provider}))

    def activity_summaries(self, user_id: str, start, end) -> List[dict]:
        return list(self._cursor_pages(f"/api/v1/users/{user_id}/summaries/activity", {
            "start_date": _iso(start), "end_date": _iso(end)}))

    def health_scores(self, user_id: str, start, end, provider: Optional[str] = None) -> List[dict]:
        out, offset = [], 0
        while True:
            page = self._request("GET", f"/api/v1/users/{user_id}/health-scores", {
                "start_date": _iso(start), "end_date": _iso(end), "provider": provider, "limit": PAGE, "offset": offset})
            data = (page or {}).get("data") or []
            out.extend(data)
            if len(data) < PAGE or offset > 100_000:
                return out
            offset += PAGE


def _detail(e: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(e.read() or b"null")
        d = body.get("detail") if isinstance(body, dict) else body
        s = d if isinstance(d, str) else json.dumps(d)
    except Exception:
        s = ""
    return (s or "")[:300]


_client: Optional[OpenWearables] = None


def client() -> OpenWearables:
    """The process-wide client. Tests replace it with set_client()."""
    global _client
    if _client is None:
        _client = OpenWearables()
    return _client


def set_client(c) -> None:
    global _client
    _client = c
