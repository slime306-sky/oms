"""OMS API routes."""

from os_oms.routes.departments import router as departments_router
from os_oms.routes.employees import router as employees_router

__all__ = ["departments_router", "employees_router"]
