import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .routes import admin, auth_routes, connection, data, feedback, groups, medical, patient_link, saved_filters, settings_routes
from .migrate import assert_at_head

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app):
    assert_at_head()  # migrations run before the server starts (python -m app.migrate); never here
    yield


app = FastAPI(title="Wearable clinician summary", version="0.2.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    """400 (not FastAPI's default 422) with one readable message per field, for inline form errors."""
    errors = {}
    for e in exc.errors():
        loc = [str(x) for x in e.get("loc", ()) if x not in ("body", "query", "path")]
        field = loc[0] if loc else "request"
        msg = e.get("msg", "Invalid value.")
        msg = msg.removeprefix("Value error, ")
        if not loc and ": " in msg and msg.split(": ", 1)[0].isidentifier():   # cross-field check naming its field
            field, msg = msg.split(": ", 1)
        if e.get("type") == "missing":
            msg = "Required."
        elif e.get("type") == "extra_forbidden":
            msg = "Unknown field: not accepted."
        errors.setdefault(field, msg)
    message = "; ".join(f"{k}: {v}" for k, v in errors.items())
    return JSONResponse({"detail": {"message": message, "errors": errors}}, status_code=400)


@app.middleware("http")
async def security(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method in UNSAFE:
        # CSRF defence in depth (cookies are also SameSite=Strict): require a custom header, which a
        # cross-site form cannot send, and reject foreign Origins.
        if request.headers.get("x-requested-with") != "wcs":
            return JSONResponse({"detail": "Missing X-Requested-With header."}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-origin request refused."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
        if not request.url.path.startswith("/api/docs") else
        "default-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https://fastapi.tiangolo.com")
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(auth_routes.router)
app.include_router(data.router)
app.include_router(settings_routes.router)
app.include_router(admin.router)
app.include_router(groups.router)
app.include_router(connection.router)
app.include_router(medical.router)
app.include_router(feedback.router)
app.include_router(saved_filters.router)
app.include_router(patient_link.router)  # public patient page: /connect/{token}


@app.get("/api/health")
def health():
    return {"ok": True}


if config.STATIC_DIR and os.path.isdir(config.STATIC_DIR):
    app.mount("/assets", StaticFiles(directory=os.path.join(config.STATIC_DIR, "assets")), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found."}, status_code=404)
        return FileResponse(os.path.join(config.STATIC_DIR, "index.html"))
