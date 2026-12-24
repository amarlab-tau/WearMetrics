"""The page a patient opens from an invite link: no login, no clinician interface, no patient details.

GET  /connect/{token}   explains what happens, one button
POST /connect/{token}   starts the vendor sign-in for the patient's own account (303 to the vendor)

After the sign-in the patient lands on Open Wearables' page "<Provider> is connected".
"""
import html
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import db
from ..auth import audit
from ..catalog import PATIENT_PROVIDER_LABELS
from ..ow_client import OWError
from ..ow_sync import invite_by_token, invite_state, patient_signin_url

router = APIRouter(tags=["patient link"], include_in_schema=False)

_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}
_hits = defaultdict(deque)  # token-hash prefix -> recent POST times (in-process rate limit)


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{html.escape(title)}</title>
<style>
  body {{ font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0; background: #f6f6f4; color: #191919; }}
  main {{ max-width: 30rem; margin: 8vh auto; background: #fff; border: 1px solid #e2e2dc; border-radius: 14px; padding: 28px 24px; }}
  h1 {{ font-size: 1.35rem; margin: 0 0 12px; }}
  p, li {{ color: #3d3d3a; }} ul {{ padding-left: 1.2rem; }}
  button {{ font: inherit; font-weight: 600; width: 100%; padding: 14px; border-radius: 10px; border: 0; background: #191919; color: #fff; cursor: pointer; margin-top: 8px; }}
  button:focus-visible {{ outline: 3px solid #257de0; outline-offset: 2px; }}
  .small {{ font-size: .875rem; color: #6b6b66; }} .icon {{ font-size: 2.2rem; }}
</style></head>
<body><main>{body}</main></body></html>"""
    return HTMLResponse(doc, status_code=status, headers=_HEADERS)


def _invalid() -> HTMLResponse:
    return _page("Link no longer valid", """<div class="icon" aria-hidden="true">⌛</div>
<h1>This link is no longer valid</h1>
<p>It has expired or a newer link has been sent. Ask your care team for a new link.</p>""", 410)


def _connected(label: str) -> HTMLResponse:
    return _page("Device connected", f"""<div class="icon" aria-hidden="true">✓</div>
<h1>Device connected</h1>
<p>Your {html.escape(label)} is connected. You can close this page.</p>""")


def _load(token: str):
    with db.engine.connect() as conn:
        inv = invite_by_token(conn, token)
    return inv, invite_state(inv)


@router.get("/connect/{token}", response_class=HTMLResponse)
def show(token: str):
    inv, state = _load(token)
    if state == "connected":
        return _connected(PATIENT_PROVIDER_LABELS.get(inv["provider"], "device"))
    if state not in ("sent", "opened"):
        return _invalid()
    label = html.escape(PATIENT_PROVIDER_LABELS.get(inv["provider"], inv["provider"]))
    until = f"{inv['expires_at']:%d %B %Y}"
    return _page(f"Connect your {label}", f"""<h1>Connect your {label}</h1>
<p>Your care team has asked you to share data from your {label} device.</p>
<ul>
  <li>You sign in to <strong>your own</strong> {label} account and approve access. Your care team never sees your password.</li>
  <li>Shared: sleep, heart rate (including continuous heart rate through the day), heart-rate variability, activity and workouts.</li>
  <li>You can remove the access at any time in your {label} account settings.</li>
</ul>
<form method="post" action="/connect/{html.escape(token)}">
  <button type="submit">Connect {label}</button>
</form>
<p class="small">This link works until {until}. Please do not forward it.</p>""")


@router.post("/connect/{token}")
def start(token: str, request: Request):
    key = token[:16]
    q, t = _hits[key], time.monotonic()
    while q and t - q[0] > 600:
        q.popleft()
    if len(q) >= 10:
        return _page("Please wait", "<h1>Please wait a few minutes</h1><p>Too many attempts with this link. Try again later.</p>", 429)
    q.append(t)
    inv, state = _load(token)
    if state == "connected":
        return _connected(PATIENT_PROVIDER_LABELS.get(inv["provider"], "device"))
    if state not in ("sent", "opened"):
        return _invalid()
    label = html.escape(PATIENT_PROVIDER_LABELS.get(inv["provider"], inv["provider"]))
    try:
        with db.engine.begin() as conn:
            url = patient_signin_url(conn, inv)
    except OWError as e:
        audit("device_invite_failed", request, None, username="patient-link", patient_id=inv["patient_id"],
              detail={"error": e.message})
        return _page("Please try again", f"""<h1>We couldn't start the {label} sign-in</h1>
<p>Please try again in a few minutes. If it keeps failing, tell your care team.</p>
<form method="post" action="/connect/{html.escape(token)}"><button type="submit">Try again</button></form>""", 502)
    audit("device_invite_opened", request, None, username="patient-link", patient_id=inv["patient_id"],
          detail={"provider": inv["provider"]})
    return RedirectResponse(url, status_code=303, headers=_HEADERS)
