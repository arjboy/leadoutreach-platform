"""FastAPI app for the reference license server (test double; NOT for production)."""
from __future__ import annotations

import json
import logging
import re
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import Settings
from .service import ApiError, Service
from .storage import Storage

_KEY_RE = re.compile(r"(LGEN|LOUT)(?:-[0-9A-Za-z]{4}){4,5}")
MAX_BODY = 16 * 1024


class RedactFilter(logging.Filter):
    """Never let a raw license key reach the logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _KEY_RE.sub(lambda m: m.group(1) + "-****", str(record.getMessage()))
        record.args = ()
        return True


logging.getLogger("licensing").addFilter(RedactFilter())


def _err(e: ApiError) -> JSONResponse:
    return JSONResponse({"error": {"code": e.code, "message": e.message}}, status_code=e.status, headers=e.headers)


def create_app(settings: Settings, clock=time.time) -> FastAPI:
    storage = Storage(settings.db_path)
    svc = Service(storage, settings, clock)
    app = FastAPI(title="LeadGen license reference server", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = svc
    app.state.storage = storage

    def client_ip(request: Request) -> str:
        if settings.trust_proxy:
            xff = request.headers.get("x-forwarded-for")
            if xff:
                return xff.split(",")[-1].strip()[:64]
        return (request.client.host if request.client else "unknown")[:64]

    async def body_of(request: Request):
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise ApiError("bad_request")
        try:
            return json.loads(raw)
        except ValueError:
            raise ApiError("bad_request")

    @app.post("/v1/activate")
    async def activate(request: Request):
        try:
            return svc.activate(await body_of(request), client_ip(request))
        except ApiError as e:
            return _err(e)
        except Exception:
            logging.getLogger("licensing").exception("activate failed")
            return _err(ApiError("server_error"))

    @app.post("/v1/validate")
    async def validate(request: Request):
        try:
            return svc.validate(await body_of(request), client_ip(request))
        except ApiError as e:
            return _err(e)
        except Exception:
            logging.getLogger("licensing").exception("validate failed")
            return _err(ApiError("server_error"))

    @app.post("/v1/deactivate")
    async def deactivate(request: Request):
        try:
            return svc.deactivate(await body_of(request), client_ip(request))
        except ApiError as e:
            return _err(e)
        except Exception:
            logging.getLogger("licensing").exception("deactivate failed")
            return _err(ApiError("server_error"))

    @app.get("/healthz")
    def health():
        return {"ok": True}

    return app
