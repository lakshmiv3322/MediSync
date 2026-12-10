"""FastAPI entry point for MediSync."""

from contextlib import asynccontextmanager
import logging
from pathlib import Path
import threading

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.core.config import PROJECT_ROOT, settings
from app.core.database import SessionLocal, init_db
from app.core.errors import register_exception_handlers
from app.services.scenario_service import bootstrap_default_scenario

FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"


def _warm_production_caches() -> None:
    """Warm forecast and OR-Tools proposal caches once on production boot."""
    try:
        from app.services.proposal_workflow import ensure_proposals_generated
        from app.services.risk_engine import compute_network_intelligence

        with SessionLocal() as warm_db:
            compute_network_intelligence(warm_db)
            ensure_proposals_generated(warm_db)
    except Exception as exc:  # pragma: no cover - defensive warmup guard
        logging.getLogger("medisync.startup").warning("Cache warmup skipped: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite schema and bootstrap default scenario on first run."""
    init_db()
    with SessionLocal() as db:
        bootstrap_default_scenario(db)
    if settings.app_env.lower() == "production":
        threading.Thread(
            target=_warm_production_caches,
            name="medisync-cache-warmup",
            daemon=True,
        ).start()
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title="MediSync Supply Intelligence API",
        description=(
            "Last-mile healthcare medicine supply intelligence platform: "
            "stockout prediction, expiry tracking, constrained redistribution, "
            "and procurement planning."
        ),
        version=settings.app_version,
        lifespan=lifespan,
    )

    register_exception_handlers(application)

    cors_origins = settings.cors_origins_list
    allow_wildcard = "*" in cors_origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if allow_wildcard else cors_origins,
        allow_credentials=(False if allow_wildcard else settings.cors_allow_credentials),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
        expose_headers=[
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "Content-Disposition",
        ],
    )

    application.include_router(api_router, prefix="/api")

    if FRONTEND_DIST_DIR.is_dir() and (FRONTEND_DIST_DIR / "index.html").is_file():
        assets_dir = FRONTEND_DIST_DIR / "assets"
        if assets_dir.is_dir():
            application.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )

        dist_root = FRONTEND_DIST_DIR.resolve()
        index_html = dist_root / "index.html"

        @application.get("/", include_in_schema=False)
        def serve_spa_root() -> FileResponse:
            return FileResponse(str(index_html))

        @application.get("/{full_path:path}", include_in_schema=False)
        def serve_spa_fallback(full_path: str) -> FileResponse:
            if (
                full_path == "api"
                or full_path.startswith("api/")
                or full_path in {"docs", "redoc", "openapi.json"}
            ):
                raise HTTPException(status_code=404, detail="Endpoint not found.")

            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(index_html))
    else:

        @application.get("/", tags=["System"])
        def root() -> dict[str, str]:
            return {
                "service": settings.app_name,
                "version": settings.app_version,
                "status": "running",
                "docs": "/docs",
                "health": "/api/health",
            }

    return application


app = create_app()
