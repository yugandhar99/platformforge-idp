from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import os
import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse, Response

from .catalog import SLUG_PATTERN, Service, load_catalog

from .environment_api import initialize, router
from .environment_store import RequestError

from .telemetry import LOGGER, Metrics, RequestTelemetry

# Emit only the JSON message and disable Uvicorn's raw URL access log.
if not LOGGER.handlers:
    LOGGER.addHandler(logging.StreamHandler())
LOGGER.setLevel(logging.INFO)
LOGGER.propagate = False

CATALOG_PATH = Path(__file__).with_name("services.json")


def create_app(catalog_path: Path = CATALOG_PATH) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.catalog = load_catalog(catalog_path)
        try:
            initialize(app)
            yield
        finally:
            app.state.catalog = None
            app.state.environment_store = None

    logging.getLogger("uvicorn.access").disabled = True
    app = FastAPI(
        title="PlatformForge Service Catalog",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.catalog = None
    metrics = Metrics()
    app.add_middleware(RequestTelemetry, metrics=metrics,
                       demo=os.environ.get("PLATFORMFORGE_DEMO_TELEMETRY") == "1")

    @app.get("/metrics", include_in_schema=False)
    def prometheus(request: Request) -> Response:
        try:
            body = metrics.render(request.app)
        except (sqlite3.Error, OSError):
            return Response("Metrics unavailable\n", status_code=503, media_type="text/plain")
        return Response(body, media_type="text/plain; version=0.0.4")

    def require_catalog(request: Request) -> dict[str, Service]:
        catalog = request.app.state.catalog
        if catalog is None:
            raise HTTPException(status_code=503, detail="Catalog is unavailable")
        return catalog

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", responses={503: {"description": "Catalog unavailable"}})
    async def ready(request: Request) -> dict[str, str]:
        require_catalog(request)
        return {"status": "ready"}

    @app.get("/api/v1/services")
    async def list_services(
        request: Request,
        owner: Annotated[str | None, Query(min_length=1, max_length=63, pattern=SLUG_PATTERN)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> list[Service]:
        services = [
            service for service in require_catalog(request).values()
            if owner is None or service.owner == owner
        ]
        return services[offset:offset + limit]

    @app.get("/api/v1/services/{slug}")
    async def get_service(
        request: Request,
        slug: Annotated[str, PathParam(min_length=1, max_length=63, pattern=SLUG_PATTERN)],
    ) -> Service:
        service = require_catalog(request).get(slug)
        if service is None:
            raise HTTPException(status_code=404, detail="Service not found")
        return service

    @app.exception_handler(RequestError)
    async def request_error(request: Request, error: RequestError) -> JSONResponse:
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    app.include_router(router)
    return app


app = create_app()
