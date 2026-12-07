"""Dedicated platform memory MCP worker sharing the platform databases."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.error_handlers import register_exception_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.v1.knowledge.memory_mcp import router
from app.core.config import settings


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not settings.auth_enabled:
        raise RuntimeError("The dedicated memory MCP server requires AUTH_ENABLED=true")
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(RequestContextMiddleware)
register_exception_handlers(app)
app.include_router(router)
