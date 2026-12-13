import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.batch import router as batch_router
from src.batch.worker import run_worker
from src.config import settings
from src.database import AsyncSessionLocal
from src.ingestion import router as ingestion_router
from src.ops import RequestIdMiddleware, SecurityHeadersMiddleware, configure_logging
from src.ops import router as ops_router
from src.review.router import router as review_router
from src.screening.router import router as screening_router

configure_logging()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the batch worker alongside the API (ADR 0005 — no external queue)."""
    stop = asyncio.Event()
    worker = (
        asyncio.create_task(run_worker(AsyncSessionLocal, stop))
        if settings.batch_worker_enabled
        else None
    )
    app.state.worker = worker  # readiness reports whether it still runs
    yield
    stop.set()
    if worker is not None:
        await worker


app = FastAPI(
    title="PADROM Sanctions Screening API",
    version="0.1.0",
    description="Screens insurance counterparties against the EU and UN sanctions lists.",
    lifespan=lifespan,
    # The interactive docs describe every endpoint; not published in production
    docs_url=None if settings.environment == "production" else "/docs",
    redoc_url=None if settings.environment == "production" else "/redoc",
    openapi_url=None if settings.environment == "production" else "/openapi.json",
)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestIdMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

app.include_router(ingestion_router, prefix="/v1/ingest")
app.include_router(screening_router, prefix="/v1/screen")
app.include_router(batch_router, prefix="/v1/batch")
app.include_router(review_router, prefix="/v1/review")

app.include_router(ops_router)
