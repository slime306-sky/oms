"""In-memory CRM database for OMS tests (OMS calls os_crm.integration in-process)."""

from sqlalchemy import event, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import os_crm.core.database as crm_database
from os_crm.model import Activity, Base, Customer, Inquiry, LookupValue, Product
from os_crm.seed_data import lookup_rows, product_rows


class CRMTestDB:
    def __init__(self) -> None:
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        # pysqlite defers BEGIN, which breaks SAVEPOINTs; take over transaction control.
        @event.listens_for(self.engine.sync_engine, "connect")
        def _no_pysqlite_begin(dbapi_connection, _record):
            dbapi_connection.isolation_level = None

        @event.listens_for(self.engine.sync_engine, "begin")
        def _emit_begin(connection):
            connection.exec_driver_sql("BEGIN")

        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self._previous = crm_database.SessionFactory

    async def start(self) -> "CRMTestDB":
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(insert(LookupValue), lookup_rows())
            await conn.execute(insert(Product), product_rows())
        crm_database.SessionFactory = self.factory
        return self

    async def stop(self) -> None:
        crm_database.SessionFactory = self._previous
        await self.engine.dispose()

    async def count(self, model) -> int:
        async with self.factory() as db:
            return len((await db.scalars(select(model))).all())

    async def activities(self) -> list[Activity]:
        async with self.factory() as db:
            return list((await db.scalars(select(Activity).order_by(Activity.created_at))).all())


__all__ = ["Activity", "CRMTestDB", "Customer", "Inquiry"]
