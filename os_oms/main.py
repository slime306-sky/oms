import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

try:
    from os_auth.core.log_redaction import install_notification_log_redaction
except ImportError:
    def install_notification_log_redaction() -> None:
        return None
from os_oms.core.config import settings
from os_oms.core.database import SessionFactory
from os_oms.routes import (
    attendance_router,
    dar_router,
    departments_router,
    employees_router,
    expenses_router,
    field_queries_router,
    work_records_router,
)
from os_oms.services.work_records import process_due_work_record_reminders
from os_oms.utils.limits import BodySizeLimitMiddleware

logger = logging.getLogger(__name__)


async def _work_reminder_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            async with SessionFactory() as session:
                await process_due_work_record_reminders(session)
        except Exception as error:
            # The message or traceback could contain a verification link.
            logger.error(
                "Automated work verification reminders failed: %s", type(error).__name__
            )
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=settings.work_verification_scheduler_poll_seconds,
            )
        except TimeoutError:
            continue


@asynccontextmanager
async def _lifespan(_application: FastAPI):
    stop_event = asyncio.Event()
    task: asyncio.Task[None] | None = None
    if settings.app_env != "test":
        task = asyncio.create_task(_work_reminder_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        if task is not None:
            await task


def create_app() -> FastAPI:
    """Create the OMS FastAPI application."""
    install_notification_log_redaction()
    application = FastAPI(title="OMS Module", lifespan=_lifespan)
    application.add_middleware(
        BodySizeLimitMiddleware,
        max_body_bytes=1024 * 1024,
        # Leave room for the form fields around the files.
        max_upload_bytes=settings.upload_max_total_size_bytes + 1024 * 1024,
    )

    allowed_origins = [
        origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "").split(",") if origin.strip()
    ]

    if not allowed_origins and os.getenv("APP_ENV") != "production":
        allowed_origins = ["http://localhost:3000","http://localhost:5173"]

    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID"],
    )

    @application.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request_id = request.headers.get("x-request-id", str(uuid.uuid4()))
        request.state.request_id = request_id

        response = await call_next(request)
        response.headers["x-request-id"] = request_id

        return response

    @application.get("/oms/health", tags=["oms"])
    async def health() -> dict[str, str]:
        """Return service health status."""
        return {"status": "ok", "module": "oms"}

    application.include_router(employees_router)
    application.include_router(departments_router)
    application.include_router(dar_router)
    application.include_router(expenses_router)
    application.include_router(work_records_router)
    application.include_router(field_queries_router)
    application.include_router(attendance_router)
    return application


app = create_app()
