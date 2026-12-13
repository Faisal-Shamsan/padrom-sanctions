"""
Operations: structured logs, request IDs, liveness and readiness.

- Every request gets an ID (the caller's X-Request-ID if it is sane, else a new
  one). It is returned in the response header and added to every log record
  written while the request runs, so one request can be followed in the logs.
- Logs are one JSON object per line in production (LOG_FORMAT=json), plain
  text in development.
- /health is liveness: the process answers. /health/ready is readiness: the
  database answers and the batch worker runs. List freshness is reported
  there too, as "degraded" rather than not-ready: an old list is a compliance
  warning, not a reason to stop serving.
"""

import asyncio
import contextvars
import json
import logging
import re
import time
import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from src.config import settings
from src.database import get_db
from src.screening.service import current_list_sync_ids, list_versions

request_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)
_SANE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
access_log = logging.getLogger("padrom.access")


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line; extra fields given with `extra=` are kept."""

    # uvicorn adds "color_message", the same text with terminal colour codes
    _STANDARD = frozenset(vars(logging.makeLogRecord({}))) | {
        "message",
        "asctime",
        "color_message",
    }

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in self._STANDARD:
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)


def configure_logging() -> None:
    """Route the app's and uvicorn's loggers through one handler."""
    handler = logging.StreamHandler()
    handler.addFilter(_RequestIdFilter())
    if settings.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
            )
        )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    # The request log below replaces uvicorn's access log (it adds the ID and
    # leaves out query strings, which could carry personal data)
    logging.getLogger("uvicorn.access").disabled = True


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        given = request.headers.get("x-request-id", "")
        rid = given if _SANE_ID.match(given) else uuid.uuid4().hex
        token = request_id.set(rid)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            access_log.info(
                "%s %s %s",
                request.method,
                request.url.path,
                status,
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id.reset(token)


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------

# The API serves JSON and files, never pages: nothing may be framed, sniffed,
# run as script or cached by a shared proxy (responses hold personal data).
# HSTS is set by the TLS proxy, which knows whether HTTPS is in use.
_API_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-site",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
}
# Swagger UI loads scripts from a CDN; it is only served outside production
_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        docs = request.url.path.startswith(_DOCS_PATHS)
        for name, value in _API_HEADERS.items():
            if docs and name == "Content-Security-Policy":
                continue
            response.headers.setdefault(name, value)
        return response


def attachment(filename: str) -> str:
    """A Content-Disposition value that cannot break the header: an ASCII
    fallback name plus the exact name percent-encoded (RFC 6266 / 5987)."""
    printable = "".join(c for c in filename if unicodedata.category(c)[0] != "C")
    ascii_name = unicodedata.normalize("NFKD", printable).encode("ascii", "ignore")
    fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", ascii_name.decode()).strip("._")
    return (
        f'attachment; filename="{fallback or "download"}"; '
        f"filename*=UTF-8''{quote(printable, safe='')}"
    )


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

router = APIRouter(tags=["ops"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe — returns 200 as long as the process is running."""
    return {"status": "ok"}


def _worker_state(request: Request) -> str:
    if not settings.batch_worker_enabled:
        return "disabled"
    task: asyncio.Task[None] | None = getattr(request.app.state, "worker", None)
    if task is None:
        return "not started"
    return "stopped" if task.done() else "running"


@router.get("/health/ready")
async def ready(
    request: Request,
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> JSONResponse:
    """
    503 when the API cannot do its job (database down, worker stopped).
    200 with status "degraded" when a list is missing or older than
    LIST_MAX_AGE_DAYS, so monitoring can alert without taking the API down.
    """
    checks: dict[str, Any] = {}
    try:
        await session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # the message may contain connection details
        logging.getLogger(__name__).exception("Readiness: database check failed")
        checks["database"] = "unavailable"

    worker = _worker_state(request)
    checks["worker"] = worker

    lists: dict[str, Any] = {}
    if checks["database"] == "ok":
        versions = await list_versions(
            session, await current_list_sync_ids(session), reference=datetime.now(UTC)
        )
        lists = {
            v.source_list: {"synced_at": v.synced_at.isoformat(), "stale": v.stale}
            for v in versions
        }
    checks["lists"] = lists

    if checks["database"] != "ok" or worker in ("stopped", "not started"):
        status, code = "not ready", 503
    elif not lists or any(v["stale"] for v in lists.values()):
        status, code = "degraded", 200
    else:
        status, code = "ready", 200
    return JSONResponse({"status": status, "checks": checks}, status_code=code)
