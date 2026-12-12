import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
import uvicorn
from utils.loggers import setup_logger
import logging
from fastapi import FastAPI, Request, status, Depends, HTTPException
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from settings import get_settings
from routers import api_v1_router
import asyncio
from services.permission_service import seed_roles_permissions
from services.plan_service import seed_plans
from utils.db_setup import get_database
from fastapi.staticfiles import StaticFiles
from utils.redis_client import redis_client
from middlewares.cors import setup_cors
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from slowapi.errors import RateLimitExceeded
from middlewares.limiter import limiter

import helpers.date_helper
import helpers.file_helper
import helpers.string_helper
import helpers.validation_helper

# from utils import cloudinary

from sqlalchemy.ext.asyncio import AsyncSession

settings = get_settings()

log_level = logging.INFO
logger = setup_logger(__name__, log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting Oysterbuild API...")
    try:
        logger.info("Starting Oysterbuild API...")

        # load permission on app start.......
        logger.info("Loading Permission on App starts")
        # asyncio.create_task(seed_roles_permissions())

        # asyncio.create_task(seed_plans())

    except Exception as e:
        logger.error(f"Error during startup: {str(e)}")
        raise

    yield
    # Shutdown
    logger.info("Shutting down Oysterbuild API...")


_is_production = settings.environment.lower() == "production"

# Fail fast: a blank/whitespace JWT secret would make tokens forgeable.
if not settings.jwt_secret.strip() or not settings.jwt_algorithm.strip():
    raise RuntimeError("JWT_SECRET_KEY and JWT_ALGORITHM must be set")

app = FastAPI(
    title=settings.app_name,
    description="API for Oysterbuild",
    version="1.0.0",
    lifespan=lifespan,
    # docs_url=None if _is_production else "/docs",
    # redoc_url=None if _is_production else "/redoc",
    # openapi_url=None if _is_production else "/openapi.json",
)

# Restrict which hosts can hit your API at all
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=[
        "oysterbuild.pm",
        "www.oysterbuild.pm",
        "periscopebyoysterbuild.com",
        "www.periscopebyoysterbuild.com",
        "app",  # Caddy health checks / internal calls
        "localhost",  # Docker healthcheck (curl localhost:8000)
    ],
)

# Only trust X-Forwarded-* from the internal Docker network (where Caddy lives).
# The subnet is pinned in docker-compose.yml; override with TRUSTED_PROXY_CIDR.
app.add_middleware(
    ProxyHeadersMiddleware,
    trusted_hosts=os.getenv("TRUSTED_PROXY_CIDR", "172.28.0.0/16"),
)


app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_exception_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={
            "success": False,
            "statusCode": status.HTTP_429_TOO_MANY_REQUESTS,
            "message": f"Too many requests. Limit is {exc.detail}. Please try again later.",
        },
    )


app.include_router(api_v1_router)

# setup cors
setup_cors(app)

app.mount("/assets", StaticFiles(directory="assets"), name="assets")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []

    for err in exc.errors():
        errors.append(
            {
                "field": ".".join(map(str, err.get("loc", []))),
                "message": err.get("msg"),
            }
        )

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "success": False,
            "message": "Invalid request payload",
            "errors": errors,
        },
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail

    # Defaults
    response_payload = {
        "success": False,
        "statusCode": exc.status_code,
        "message": "An unexpected error occurred",
    }

    if isinstance(detail, dict):
        # Preserve message, status_code, provider if present
        response_payload["message"] = detail.get("message", response_payload["message"])
        response_payload["statusCode"] = detail.get("statusCode", exc.status_code)
        if "provider" in detail:
            response_payload["provider"] = detail.get("provider")

    elif isinstance(detail, str):
        response_payload["message"] = detail

    return JSONResponse(status_code=exc.status_code, content=response_payload)


@app.get("/health")
def health_check():
    return {"status": "ok"}


if not _is_production:

    @app.get("/debug/ip")
    async def get_ip(req: Request):
        # After ProxyHeadersMiddleware, req.client.host is the real client IP.
        return {
            "client_host": req.client.host if req.client else None,
            "cf_connecting_ip": req.headers.get("CF-Connecting-IP"),
            "x_real_ip": req.headers.get("X-Real-IP"),
            "x_forwarded_for": req.headers.get("X-Forwarded-For"),
        }


@app.get("/redis_health")
async def redis_health_check():
    try:
        await redis_client.ping()
    except Exception:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=80, reload=True)
