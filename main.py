import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config import get_settings
from database import initialize_database
from exceptions import register_exception_handlers
from routes.hospital_routes import router as hospital_router
from routes.sos_routes import router as sos_router
from routes.system_routes import router as system_router
from routes.ui_routes import router as ui_router
from routes.ws_routes import router as ws_router
from services.simulation_service import simulation_manager

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level, logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncGenerator[None, None]:
    initialize_database()
    browser_host = "127.0.0.1" if settings.host in ("0.0.0.0", "::", "") else settings.host
    logger.info(
        "%s v%s started. Open http://%s:%d (or http://localhost:%d) in your browser.",
        settings.app_name,
        settings.app_version,
        browser_host,
        settings.port,
        settings.port,
    )
    yield
    await simulation_manager.cancel_all()
    logger.info("%s shut down cleanly.", settings.app_name)


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

app.include_router(sos_router)
app.include_router(hospital_router)
app.include_router(system_router)
app.include_router(ui_router)
app.include_router(ws_router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_frontend() -> FileResponse:
    return FileResponse(TEMPLATES_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=True,
    )
