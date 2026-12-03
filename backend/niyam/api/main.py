"""Application factory, lifespan and middleware. `app` is what uvicorn serves."""

from __future__ import annotations

import re
import time
import uuid
from contextlib import asynccontextmanager
from importlib import metadata

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from niyam.config import get_settings
from niyam.db import close_pool, open_pool
from niyam.generation.llm import get_llm
from niyam.retrieval.pipeline import init_retrieval

from .logs import configure_logging
from .ratelimit import TokenBucketLimiter
from .routes import reset_caches, router

log = structlog.get_logger(__name__)
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def _version() -> str:
    try:
        return metadata.version("niyam")
    except metadata.PackageNotFoundError:  # pragma: no cover
        return "0.0.0"


class RequestContextMiddleware:
    """Request id (accepted from X-Request-ID when well-formed, else generated), bound to every log
    line of the request and echoed on the response; one access-log line per request. Pure ASGI, so
    streaming responses are not buffered. No client address is logged."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _REQUEST_ID.match(incoming) else uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log.info(
                "request",
                method=scope["method"],
                path=scope["path"],
                status=status,
                ms=round((time.perf_counter() - started) * 1000.0, 1),
            )
            structlog.contextvars.clear_contextvars()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    started = time.perf_counter()
    reset_caches()
    await open_pool()
    await init_retrieval(warm=True)  # models loaded once and warmed; BM25 index loaded or rebuilt if stale
    app.state.llm = get_llm()
    app.state.rate_limiter = TokenBucketLimiter(settings.rate_limit_per_minute)
    log.info(
        "startup",
        seconds=round(time.perf_counter() - started, 2),
        llm_provider=settings.llm_provider,
        llm_model=app.state.llm.model,
        llm_available=app.state.llm.available,
        lexical_backend=settings.lexical_backend,
    )
    try:
        yield
    finally:
        await close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Niyam API",
        description="Evaluated retrieval-augmented question answering over Reserve Bank of India regulations.",
        version=_version(),
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)  # outermost: also covers CORS preflights and errors
    app.include_router(router)
    return app


app = create_app()
