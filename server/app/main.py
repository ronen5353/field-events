import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.deps import Container
from app.api.routers import auth, events, ingest, push, technicians, ws
from app.application.errors import ConflictError, NotFoundError
from app.application.ports import PushSender
from app.config import Settings, get_settings
from app.domain.errors import DomainError, InvalidTransitionError, PermissionDeniedError, ValidationError
from app.infrastructure.db.repositories import SqlUnitOfWork
from app.infrastructure.db.session import build_engine, build_session_factory
from app.infrastructure.notification_hub import NotificationHub
from app.infrastructure.push.webpush_sender import NullPushSender, WebPushSender
from app.infrastructure.realtime.connection_manager import ConnectionManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")

_ERROR_STATUS: list[tuple[type[DomainError], int]] = [
    (NotFoundError, status.HTTP_404_NOT_FOUND),
    (PermissionDeniedError, status.HTTP_403_FORBIDDEN),
    (InvalidTransitionError, status.HTTP_409_CONFLICT),
    (ConflictError, status.HTTP_409_CONFLICT),
    (ValidationError, status.HTTP_422_UNPROCESSABLE_CONTENT),
]


def create_app(settings: Settings | None = None, *, push_sender: PushSender | None = None) -> FastAPI:
    settings = settings or get_settings()
    if not settings.jwt_secret.get_secret_value():
        raise RuntimeError("JWT_SECRET is not set - run tools/dev_setup.py")

    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    if push_sender is None:
        key = settings.vapid_private_key.get_secret_value()
        push_sender = WebPushSender(private_key=key, subject=settings.vapid_subject) if key else NullPushSender()
    connections = ConnectionManager()
    # The hub reads/marks the outbox with a plain unit of work; request-scoped units of work wake the hub
    # after every commit so staged notifications go out immediately.
    hub = NotificationHub(connections, lambda: SqlUnitOfWork(session_factory), push_sender)
    uow_factory = lambda: SqlUnitOfWork(session_factory, after_commit=hub.wake)  # noqa: E731

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        hub.start()
        yield
        await hub.stop()
        engine.dispose()

    app = FastAPI(
        title="Field Event Management - Server",
        version="0.1.0",
        lifespan=lifespan,
        description="Central server: ingest from the agent, event lifecycle, realtime + push notifications.",
    )
    app.state.container = Container(settings=settings, uow_factory=uow_factory, hub=hub, connections=connections)
    app.state.engine = engine

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        code = next((s for t, s in _ERROR_STATUS if isinstance(exc, t)), status.HTTP_400_BAD_REQUEST)
        return JSONResponse(status_code=code, content={"detail": str(exc), "error": type(exc).__name__})

    for r in (auth.router, ingest.router, events.router, technicians.router, push.router, ws.router):
        app.include_router(r)

    @app.get("/health", tags=["ops"])
    def health() -> dict:
        return {"status": "ok"}

    return app
