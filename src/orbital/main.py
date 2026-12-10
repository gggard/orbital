import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .api import (
    admin,
    apps,
    auth,
    authz,
    credentials,
    platform_info,
    prometheus,
    repos,
    tokens,
    wake,
    webhooks,
)
from .api.prometheus import http_metrics_middleware
from .api.wake import hibernation_middleware
from .config import get_settings, warn_if_network_policies_disabled, warn_if_privileged_builds
from .db import init_engine
from .logbuffer import handler as log_ring_buffer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger().addHandler(log_ring_buffer)

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_engine()
    settings = get_settings()
    warn_if_privileged_builds(settings)
    warn_if_network_policies_disabled(settings)
    if settings.reconciler_enabled:
        from .k8s.reconciler import start_reconciler, stop_reconciler

        start_reconciler()
        yield
        stop_reconciler()
    else:
        yield


app = FastAPI(title="orbital", version=__version__, lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=get_settings().session_secret,
    same_site="lax",
    max_age=12 * 3600,
    https_only=get_settings().session_cookie_secure,
)
# intercepts requests to hosts/paths that resolve to a sleeping app (traffic
# reaching this process for an app host only happens while it's sleeping,
# since the ingress otherwise points straight at the app's own Service)
app.middleware("http")(hibernation_middleware)
# outermost: counts every request, the wake path's included
app.middleware("http")(http_metrics_middleware)
app.include_router(admin.router)
app.include_router(apps.router)
app.include_router(auth.router)
app.include_router(authz.router)
app.include_router(credentials.router)
app.include_router(platform_info.router)
app.include_router(prometheus.router)
app.include_router(repos.router)
app.include_router(tokens.router)
app.include_router(wake.router)
app.include_router(webhooks.router)


def _openapi() -> dict:
    """The generated schema, corrected where it under-describes responses.

    FastAPI documents every 422 as HTTPValidationError, whose `detail` is a
    list of field errors - true for request-parsing failures, but handlers
    also raise HTTPException(422, "<message>") for business rules (platform
    limits, type-specific fields, invalid TOML...), whose `detail` is a
    string. Clients generated from the schema must accept both. (Found by
    tests/test_api_fuzz.py.)
    """
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi

    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    error = schema.get("components", {}).get("schemas", {}).get("HTTPValidationError")
    if error is not None:
        error["properties"]["detail"] = {
            "title": "Detail",
            "anyOf": [
                {"type": "array", "items": {"$ref": "#/components/schemas/ValidationError"}},
                {"type": "string"},
            ],
        }
    app.openapi_schema = schema
    return schema


app.openapi = _openapi  # type: ignore[method-assign]


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    settings = get_settings()
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"apps_domain": settings.apps_domain, "python_versions": sorted(settings.python_versions)},
    )


@app.get("/healthz")
def healthz():
    return {"status": "ok", "version": __version__}
