"""
Main FastAPI application for SRE Alert Dashboard.
"""

import logging
import os
from contextlib import asynccontextmanager

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.server.apis_v1.alerts import router as v1_alerts_router
from src.server.apis_v1.alert_groups import router as v1_alert_groups_router
# Scheduled jobs are now handled by the job-scheduler pod
from src.server.apis_v1.auth import router as v1_auth_router
from src.server.apis_v1.config import router as v1_config_router
from src.server.apis_v1.dependencies import db_engine, validate_async_connection
from src.server.apis_v1.fault_ledger import router as v1_fault_ledger
from src.server.apis_v1.incidents import router as v1_incidents_router
from src.server.apis_v1.knowledge_base import router as v1_knowledge_base_router
from src.server.apis_v1.runbook_proposals import router as v1_runbook_proposals_router
from src.server.apis_v1.runbooks import router as v1_runbooks_router
from src.server.apis_v1.stats import router as v1_stats_router
from src.server.apis_v1.users import router as v1_users_router
from src.server.apis_v1.webhooks import router as v1_webhooks_router

# Configure logging
logging.basicConfig(
    level=getattr(logging, os.getenv('LOG_LEVEL', 'INFO').upper()),
    format='%(asctime)s %(levelname)s [%(filename)s:%(lineno)d] %(message)s'
)

logger = logging.getLogger(__name__)


def _sanitize_error_detail(detail):
    """
    Return a safe client-facing error message for an HTTPException's `detail`.

    This only guards against *structured* detail payloads (dict/list), which
    can accidentally carry internal objects (e.g. raw validation error
    structures, exception args) that were never meant to reach the client.

    Plain string details are intentionally passed through unchanged: raising
    `HTTPException(status_code=400, detail="...")` across the codebase is how
    every endpoint already communicates specific, non-sensitive validation
    errors to the frontend (e.g. "Email already registered", "At least one
    file must be provided", "Runbook with ID '{id}' not found"). An
    allowlist-based keyword filter here would silently replace all of those
    with a generic "Request failed", breaking both the UI's error messages
    and any tests asserting on them. Genuine internal-detail leakage (stack
    traces, DB errors, etc.) is handled separately below for status >= 500.
    """
    if isinstance(detail, (dict, list)):
        return "Request failed"
    return detail if isinstance(detail, str) else "Request failed"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup
    logger.info("Starting SRE Alert Dashboard API...")

    # Load environment variables
    load_dotenv()

    # Note: Runbook indexing is now handled automatically on startup
    logger.info("Runbook auto-indexing will be performed after database initialization")

    # Validate async database connection
    try:
        is_async = await validate_async_connection()
        if is_async:
            logger.info("Async PostgreSQL connection validated successfully")
        else:
            logger.warning("Database connection validation failed - may not be using async driver")
    except Exception:
        logger.exception(f"Database connection validation error")

    # Auto-configure mTLS for diagnostic MCP server if certificates exist
    try:
        from src.server.startup_mtls_config import configure_mtls_on_startup
        await configure_mtls_on_startup()
    except Exception as e:
        logger.warning(f"mTLS auto-configuration skipped: {e}")

    # Periodic job scheduling is now handled by the dedicated job-scheduler pod
    # No need to register jobs from web server instances
    logger.info("Web server started - periodic jobs handled by job-scheduler pod")

    ## DONOT USE moved to alembic migrations
    # Initialize DB tables
    # try:
    #     async with db_engine.begin() as conn:
    #         await conn.run_sync(Base.metadata.create_all)
    #     logger.info("Database tables initialized")
    # except Exception:
    #     logger.exception(f"Database initialization failed")

    yield

    # Shutdown
    logger.info("Shutting down SRE Alert Dashboard API...")

    # Shutdown Confluence ThreadPoolExecutor
    try:
        from src.server.services.confluence.constants import confluence_executor
        confluence_executor.shutdown(wait=True, cancel_futures=True)
        logger.info("Confluence ThreadPoolExecutor shutdown successfully")
    except Exception as e:
        logger.warning(f"Error shutting down Confluence executor: {e}")

    # Gracefully close database connections
    try:
        await db_engine.dispose()
        logger.info("Database connections closed successfully")
    except Exception as e:
        logger.warning(f"Error closing database connections: {e}")


# Create FastAPI application
app = FastAPI(
    title="SRE Alert Dashboard API",
    description="FastAPI backend for SRE Alert Dashboard with observability and triage capabilities",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS origins are environment-driven so each deployment (local dev, demo VM,
# or a production domain) can declare exactly which origins it trusts, instead
# of hardcoding a single domain or falling back to a wildcard "*".
#
# CORS_ALLOWED_ORIGINS: comma-separated exact-match origin list.
# CORS_ALLOWED_ORIGIN_REGEX: optional regex for origins that vary per deploy
#   (e.g. demo VMs reachable by IP, or a wildcard subdomain pattern). Leave
#   unset to disable regex matching entirely.
cors_allowed_origins = os.getenv(
    "CORS_ALLOWED_ORIGINS",
    "https://cloudmax.xoriant.com,https://localhost,https://localhost:3101,http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000,http://127.0.0.1:5173",
).split(",")

cors_allowed_origin_regex = os.getenv(
    "CORS_ALLOWED_ORIGIN_REGEX",
    r"https://.*\.xoriant\.com",
) or None

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in cors_allowed_origins if origin.strip()],
    allow_origin_regex=cors_allowed_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    logger.warning(f"[REQUEST-VALIDATION] Invalid request payload | path={request.url.path} | detail={exc.errors()}")
    return JSONResponse(status_code=422, content={"detail": "Invalid request payload"})


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code >= 500:
        # Only 5xx responses risk leaking internal details (stack traces, DB
        # errors, etc.), so only these get replaced with a generic message.
        logger.exception(f"[HTTP-ERROR] Server error | path={request.url.path}")
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})
    safe_detail = _sanitize_error_detail(exc.detail)
    return JSONResponse(status_code=exc.status_code, content={"detail": safe_detail})


@app.exception_handler(Exception)
async def internal_exception_handler(request: Request, exc: Exception):
    logger.exception(f"[UNHANDLED-ERROR] Unexpected server error | path={request.url.path}")
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/")
async def root():
    """Root endpoint for health check."""
    return {
        "message": "SRE Alert Dashboard API",
        "status": "running",
        "docs": "/docs"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy"
    }


# Include new API routers from apis directory
app.include_router(v1_runbooks_router, prefix="/v1/runbooks", tags=["runbooks"])
app.include_router(v1_alerts_router, prefix="/v1/alerts", tags=["alerts"])
app.include_router(v1_alert_groups_router, prefix="/v1/alert-groups", tags=["alert-groups"])
app.include_router(v1_webhooks_router, prefix="/v1/webhooks", tags=["webhooks"])
app.include_router(v1_stats_router, prefix="/v1/stats", tags=["stats"])
app.include_router(v1_config_router, prefix="/v1/config", tags=["config"])
app.include_router(v1_knowledge_base_router, prefix="/v1/knowledge-base", tags=["knowledge-base"])
app.include_router(v1_auth_router, prefix="/v1/auth", tags=["auth"])
app.include_router(v1_users_router, prefix="/v1/users", tags=["users"])
app.include_router(v1_fault_ledger, prefix="/v1/fault-ledger", tags=["Fault Ledger"])
app.include_router(v1_incidents_router, prefix="/v1/incidents", tags=["incidents"])
app.include_router(
    v1_runbook_proposals_router,
    prefix="/v1",
    tags=["runbook-proposals", "runbook-versions"],
)

if __name__ == "__main__":
    uvicorn.run(
        "src.server.web:app", host="0.0.0.0", port=8000, reload=True, log_level="info"
    )
