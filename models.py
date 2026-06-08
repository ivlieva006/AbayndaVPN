from sqlalchemy import Column, Integer, String, Float, TIMESTAMP, ForeignKey, Boolean
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.sql import func

Base = declarative_base()

class ServerDB(Base):
    __tablename__ = "servers"
    id = Column(Integer, primary_key=True, index=True)
    country = Column(String, index=True)
    ip = Column(String, unique=True, index=True)
    port = Column(Integer)
    load = Column(Float)
    payments = relationship("PaymentDB", back_populates="server")

class PaymentDB(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    label = Column(String, unique=True, index=True)
    tariff_key = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    status = Column(String, default="pending")
    created_at = Column(TIMESTAMP, server_default=func.now())
    server_id = Column(Integer, ForeignKey("servers.id"))
    start_at = Column(TIMESTAMP, nullable=True)
    end_at = Column(TIMESTAMP, nullable=True)
    user = relationship("UserDB", back_populates="payments")
    server = relationship("ServerDB", back_populates="payments")

class UserDB(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    vpn_key = Column(String)
    password = Column(String, nullable=True)
    server_id = Column(Integer, ForeignKey("servers.id"))
    tariff_key = Column(String)
    expires_at = Column(TIMESTAMP, nullable=True)
    device_limit = Column(Integer, default=1)
    status = Column(String, default="inactive", nullable=False)
    email = Column(String, unique=True, index=True)
    payments = relationship("PaymentDB", back_populates="user")