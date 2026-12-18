"""OMS API routes."""

from os_oms.routes.attendance import router as attendance_router
from os_oms.routes.dar import router as dar_router
from os_oms.routes.departments import router as departments_router
from os_oms.routes.employees import router as employees_router
from os_oms.routes.expenses import router as expenses_router
from os_oms.routes.field_queries import router as field_queries_router
from os_oms.routes.work_records import router as work_records_router

__all__ = [
    "attendance_router",
    "dar_router",
    "departments_router",
    "employees_router",
    "expenses_router",
    "field_queries_router",
    "work_records_router",
]
