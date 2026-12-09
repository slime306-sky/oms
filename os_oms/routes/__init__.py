"""OMS API routes."""

from os_oms.routes.dar import router as dar_router
from os_oms.routes.departments import router as departments_router
from os_oms.routes.employees import router as employees_router
from os_oms.routes.work_records import router as work_records_router

__all__ = ["dar_router", "departments_router", "employees_router", "work_records_router"]
