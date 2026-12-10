"""FastAPI entry point for MediSync."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.core.config import PROJECT_ROOT, settings
from app.core.database import SessionLocal, init_db
from app.services.scenario_service import bootstrap_default_scenario

FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite schema and bootstrap default scenario on first run."""
    init_db()
    with SessionLocal() as db:
        bootstrap_default_scenario(db)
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
        version="0.1.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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

        @application.get("/", include_in_schema=False)
        def serve_spa() -> FileResponse:
            return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))
    else:

        @application.get("/", tags=["System"])
        def root() -> dict[str, str]:
            return {
                "service": settings.app_name,
                "status": "running",
                "docs": "/docs",
                "health": "/api/health",
            }

    return application


app = create_app()
