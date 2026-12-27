"""FastAPI application entrypoint."""
import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import engine, session_scope
from app.routers import (
    admin,
    auth,
    bookings,
    gear,
    leads,
    payments,
    stories,
    trips,
    webhooks,
)
from app.services.booking_expiry import expire_stale_bookings

logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

_EXPIRY_INTERVAL_SECONDS = 300  # every 5 min
_EXPIRY_TTL_MINUTES = 30  # release unpaid PENDING bookings older than 30 min


async def _booking_expiry_loop() -> None:
    """Periodically release reserved seats on abandoned PENDING bookings."""
    await asyncio.sleep(60)
    while True:
        try:
            async with session_scope() as db:
                await expire_stale_bookings(db, ttl_minutes=_EXPIRY_TTL_MINUTES)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Stale booking expiry tick failed")
        await asyncio.sleep(_EXPIRY_INTERVAL_SECONDS)


def _resolve_cors_origins() -> list[str]:
    origins = [o.strip() for o in settings.allowed_origins_list if o.strip()]
    is_prod = (settings.APP_ENV or "").strip().lower() == "production"
    if is_prod and (not origins or "*" in origins):
        raise RuntimeError(
            "ALLOWED_ORIGINS must explicitly list production origins and cannot use '*'."
        )
    return origins or ["http://localhost:3000"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s in %s mode", settings.APP_NAME, settings.APP_ENV)
    _resolve_cors_origins()
    expiry_task = asyncio.create_task(_booking_expiry_loop())
    try:
        yield
    finally:
        expiry_task.cancel()
        with suppress(asyncio.CancelledError):
            await expiry_task
        await engine.dispose()
        logger.info("Shutting down")


is_prod_env = (settings.APP_ENV or "").strip().lower() == "production"
docs_enabled = settings.DEBUG and not is_prod_env

app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Symphony of Summits — booking, payments (UPI QR), WhatsApp notifications.",
    docs_url="/docs" if docs_enabled else None,
    redoc_url="/redoc" if docs_enabled else None,
    openapi_url=f"{settings.API_V1_PREFIX}/openapi.json" if docs_enabled else None,
    lifespan=lifespan,
)

cors_origins = _resolve_cors_origins()
allow_wildcard = "*" in cors_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=not allow_wildcard,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Idempotency-Key"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error" if not settings.DEBUG else str(exc)},
    )


api = settings.API_V1_PREFIX
app.include_router(auth.router, prefix=api)
app.include_router(trips.router, prefix=api)
app.include_router(bookings.router, prefix=api)
app.include_router(payments.router, prefix=api)
app.include_router(leads.router, prefix=api)
app.include_router(stories.router, prefix=api)
app.include_router(webhooks.router, prefix=api)
app.include_router(admin.router, prefix=api)
app.include_router(gear.router, prefix=api)
app.include_router(gear.admin_router, prefix=api)


@app.get("/", include_in_schema=False)
async def root():
    return {
        "app": settings.APP_NAME,
        "status": "ok",
        "env": settings.APP_ENV,
    }


@app.get("/health")
async def health():
    return {"status": "healthy"}