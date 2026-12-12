from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime, ForeignKey, Text, Index
from sqlalchemy.orm import relationship
from app.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class Merchant(Base):
    __tablename__ = "merchants"

    id = Column(String(64), primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    balance_cents = Column(Integer, nullable=False, default=0)
    currency = Column(String(3), nullable=False, default="USD")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    payouts = relationship("Payout", back_populates="merchant")


class Payout(Base):
    __tablename__ = "payouts"
    __table_args__ = (
        Index("ix_payouts_merchant_created_id", "merchant_id", "created_at", "id"),
    )

    id = Column(String(64), primary_key=True, index=True)
    merchant_id = Column(String(64), ForeignKey("merchants.id"), nullable=False, index=True)
    amount_cents = Column(Integer, nullable=False)
    currency = Column(String(3), nullable=False, default="USD")
    status = Column(String(32), nullable=False, default="PENDING")
    psp_reference = Column(String(128), nullable=True)
    last_event_timestamp = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    merchant = relationship("Merchant", back_populates="payouts")
    ledger_entries = relationship("LedgerEntry", back_populates="payout")


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    merchant_id = Column(String(64), ForeignKey("merchants.id"), nullable=False, index=True)
    payout_id = Column(String(64), ForeignKey("payouts.id"), nullable=False, index=True)
    delta_cents = Column(Integer, nullable=False)
    entry_type = Column(String(32), nullable=False)  # CREDIT | DEBIT
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    payout = relationship("Payout", back_populates="ledger_entries")


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Enforce atomic idempotency under concurrent webhook deliveries.
    event_id = Column(String(128), nullable=False, unique=True, index=True)
    idempotency_key = Column(String(128), nullable=True, unique=True, index=True)
    event_type = Column(String(64), nullable=False)
    payout_id = Column(String(64), nullable=False)
    raw_payload = Column(Text, nullable=False)
    received_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
