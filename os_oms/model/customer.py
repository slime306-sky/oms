from sqlalchemy import Column, String, Text
from sqlalchemy.orm import relationship

from os_oms.model.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Customer(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "customers"

    name = Column(String(255), nullable=False, index=True)
    contact_person = Column(String(255), nullable=True)
    area = Column(String(255), nullable=True)
    village_city = Column(String(255), nullable=True)
    contact_details = Column(String(255), nullable=True)
    site_address = Column(Text, nullable=True)
    source = Column(String(100), nullable=True)
    category = Column(String(100), nullable=True)
    customer_type = Column(String(100), nullable=True)
    remark = Column(Text, nullable=True)
    requirement = Column(Text, nullable=True)

    sales_entries = relationship("DarSalesEntry", back_populates="customer")
