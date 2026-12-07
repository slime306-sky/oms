from fastapi import FastAPI

from os_oms.routes import departments_router, employees_router


def create_app() -> FastAPI:
    """Create the OMS FastAPI application."""
    application = FastAPI(title="OMS Module")

    @application.get("/oms/health", tags=["oms"])
    async def health() -> dict[str, str]:
        """Return service health status."""
        return {"status": "ok", "module": "oms"}

    application.include_router(employees_router)
    application.include_router(departments_router)
    return application


app = create_app()
