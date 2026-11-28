from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from swagger_ui_bundle import swagger_ui_path

from app.core.config import settings
from app.core.version import APP_VERSION
from app.infrastructure.database.neo4j.neo4j import neo4j_client
from app.infrastructure.database.seed import (
    seed_initial_permissions,
    seed_initial_roles,
    seed_initial_user,
)
from app.infrastructure.services.security.password_hasher_impl import (
    Argon2PasswordHasher,
)
from app.infrastructure.storage.minio_bootstrap import ensure_minio_buckets
from app.infrastructure.utils.logging import configure_logging
from app.presentation.dependencies import get_uow
from app.presentation.graphql.schema import graphql_router
from app.presentation.mcp.mcp_router import router as mcp_router
from app.presentation.oauth.oauth_router import router as oauth_router
from app.presentation.rest.errors.handlers import app_exception_handler
from app.presentation.rest.routers.auth_router import router as auth_router
from app.presentation.rest.routers.family_tree_router import (
    router as family_tree_router,
)
from app.presentation.rest.routers.kinship_router import router as kinship_router
from app.presentation.rest.routers.marriage_router import router as marriage_router
from app.presentation.rest.routers.mcp_token_router import (
    router as mcp_token_router,
)
from app.presentation.rest.routers.media_router import (
    serve_router as media_serve_router,
)
from app.presentation.rest.routers.media_router import (
    upload_router as media_upload_router,
)
from app.presentation.rest.routers.permission_router import router as permission_router
from app.presentation.rest.routers.person_router import router as person_router
from app.presentation.rest.routers.role_router import router as role_router
from app.presentation.rest.routers.ticket_router import router as ticket_router
from app.presentation.rest.routers.tree_excel_router import router as tree_excel_router
from app.presentation.rest.routers.user_router import router as user_router
from app.presentation.rest.utils.security_headers import SecurityHeadersMiddleware
from app.presentation.rest.utils.trace_id import TraceIDMiddleware
from app.utils.app_exception import AppException


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan context.

    This function runs during application startup and shutdown.
    It is used to initialize required resources and perform startup tasks.

    Startup tasks:
        - Ensure configured MinIO buckets exist.
        - Seed default permissions into the database if they do not exist.
        - Seed built-in Admin (all permissions) and Member (self-serve) roles.
        - Seed the initial administrative user.
    """
    await ensure_minio_buckets()

    uow = get_uow()
    password_hasher = Argon2PasswordHasher()

    await seed_initial_permissions(
        uow=uow,
    )

    await seed_initial_roles(uow=uow)

    await seed_initial_user(uow=uow, password_hasher=password_hasher)

    yield

    await neo4j_client.close()


app = FastAPI(
    lifespan=lifespan,
    title="Family Tree API",
    version=APP_VERSION,
    docs_url=None,
    # Custom /redoc below — absolute "/openapi.json" breaks when the API is
    # reached via the frontend same-origin proxy at /backend/*.
    redoc_url=None,
    openapi_version="3.0.3",
    openapi_url="/openapi.json",
    redirect_slashes=False,
)

# Serve Swagger UI static assets locally instead of using CDN
app.mount("/swagger", StaticFiles(directory=swagger_ui_path), name="swagger")


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )

    openapi_schema["openapi"] = "3.0.3"
    openapi_schema.setdefault("components", {})
    openapi_schema["components"]["securitySchemes"] = {
        "BearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
        }
    }
    openapi_schema["security"] = [{"BearerAuth": []}]

    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi  # type: ignore[method-assign]


# Relative asset/spec URLs so docs work both on the API host and under
# https://family…/backend/… (browser resolves against the current path).
_DOCS_OPENAPI_URL = "openapi.json"
_DOCS_SWAGGER_JS_URL = "swagger/swagger-ui-bundle.js"
_DOCS_SWAGGER_CSS_URL = "swagger/swagger-ui.css"


@app.get("/redoc", include_in_schema=False)
async def redoc_ui():
    """ReDoc with a path-relative OpenAPI URL (proxy-safe)."""
    return get_redoc_html(
        openapi_url=_DOCS_OPENAPI_URL,
        title=f"{app.title} - ReDoc",
    )


@app.get("/api_docs", include_in_schema=False)
async def custom_swagger_ui():
    """
    Custom Swagger UI endpoint.

    Serves the Swagger documentation using locally bundled
    Swagger UI assets instead of relying on external CDNs.

    Returns:
        HTMLResponse: Swagger UI interface for API documentation.
    """
    return get_swagger_ui_html(
        openapi_url=_DOCS_OPENAPI_URL,
        title="API Docs",
        swagger_js_url=_DOCS_SWAGGER_JS_URL,
        swagger_css_url=_DOCS_SWAGGER_CSS_URL,
    )


@app.get("/health/neo4j")
async def neo4j_health():
    """
    Health check endpoint for Neo4j database.

    Executes a minimal read query to verify connectivity with
    the Neo4j database instance.

    Returns:
        dict: Health status indicating whether Neo4j is reachable.
    """
    try:
        await neo4j_client.execute_read("RETURN 1 AS ok", params={})
        return {"status": "ok"}
    except (ConnectionError, TimeoutError, RuntimeError):
        return JSONResponse(
            {"status": "error"},
            status_code=503,
            headers={"Content-Type": "application/json"},
        )


@app.get("/health")
async def health():
    """
    Liveness/readiness probe for Compose HEALTHCHECK and load balancers.

    Returns HTTP 200 only when Postgres and Neo4j both respond.
    Returns HTTP 503 with ``status: degraded`` when any dependency fails so
    ``curl -fsS`` / orchestrators treat the instance as unhealthy.

    Carries ``version`` either way: the frontend reads it to show which API
    build it is talking to, so a screenshot or screen recording names the
    deployed version instead of a hardcoded guess.
    """
    status: dict[str, str] = {}
    healthy = True

    try:
        uow = get_uow()
        async with uow:
            await uow.session.execute(text("SELECT 1"))
        status["postgres"] = "ok"
    except (ConnectionError, TimeoutError, RuntimeError):
        status["postgres"] = "error"
        healthy = False

    try:
        result = await neo4j_client.execute_read("RETURN 1 AS ok", params={})
        status["neo4j"] = "ok" if result and result[0].get("ok") == 1 else "error"
        if status["neo4j"] != "ok":
            healthy = False
    except (ConnectionError, TimeoutError, RuntimeError):
        status["neo4j"] = "error"
        healthy = False

    status["version"] = APP_VERSION
    status["status"] = "ok" if healthy else "degraded"
    return JSONResponse(
        content=status,
        status_code=200 if healthy else 503,
    )


# Middleware for request tracing
app.add_middleware(TraceIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

# Always allow the production frontend, even if CORS_ORIGINS in .env is stale.
PRODUCTION_FRONTEND_ORIGINS = (
    "https://family.arash-alfooneh.ir",
    "http://family.arash-alfooneh.ir",
)

cors_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
for origin in PRODUCTION_FRONTEND_ORIGINS:
    if origin not in cors_origins:
        cors_origins.append(origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global application exception handler
app.add_exception_handler(AppException, app_exception_handler)

# Register API routers
app.include_router(family_tree_router)
app.include_router(person_router, prefix="/family-trees/{tree_id}")
app.include_router(media_upload_router, prefix="/family-trees/{tree_id}")
app.include_router(media_serve_router)
app.include_router(marriage_router, prefix="/family-trees/{tree_id}")
app.include_router(tree_excel_router, prefix="/family-trees/{tree_id}")
app.include_router(user_router)
app.include_router(permission_router)
app.include_router(role_router)
app.include_router(ticket_router)
app.include_router(auth_router)
app.include_router(mcp_token_router)
app.include_router(oauth_router)
app.include_router(mcp_router)
app.include_router(kinship_router)
app.include_router(graphql_router)

# Configure application logging
configure_logging()
