import os
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from os_oms.routes import (
    dar_router,
    departments_router,
    employees_router,
    work_records_router,
)


def create_app() -> FastAPI:
    """Create the OMS FastAPI application."""
    application = FastAPI(title="OMS Module")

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
    application.include_router(work_records_router)
    return application


app = create_app()
