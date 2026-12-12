from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session
from app.models import Merchant, Payout, LedgerEntry


def seed_database(db: Session) -> None:
    """Seed realistic KovaPay merchants and historical payouts if DB is empty."""
    if db.query(Merchant).first() is not None:
        return

    now = datetime.now(timezone.utc)

    mer_apex = Merchant(
        id="mer_9941",
        name="Apex Logistics Ltd",
        balance_cents=11240000,  # $112,400.00
        currency="USD",
        created_at=now - timedelta(days=90),
    )
    mer_northstar = Merchant(
        id="mer_4410",
        name="Northstar Freight Co",
        balance_cents=3450050,  # $34,500.50
        currency="USD",
        created_at=now - timedelta(days=60),
    )
    db.add_all([mer_apex, mer_northstar])
    db.flush()

    sample_payouts = [
        ("po_88190", "mer_9941", 1250000, "SETTLED", "psp_ref_88190", 48),
        ("po_88191", "mer_9941", 875050, "SETTLED", "psp_ref_88191", 44),
        ("po_88192", "mer_9941", 2140000, "SETTLED", "psp_ref_88192", 39),
        ("po_88193", "mer_9941", 630025, "FAILED", "psp_ref_88193", 35),
        ("po_88194", "mer_9941", 1980000, "SETTLED", "psp_ref_88194", 30),
        ("po_88195", "mer_9941", 412575, "PROCESSING", "psp_ref_88195", 24),
        ("po_88196", "mer_9941", 1590000, "SETTLED", "psp_ref_88196", 18),
        ("po_88197", "mer_9941", 3404950, "SETTLED", "psp_ref_88197", 12),
        ("po_88198", "mer_9941", 920000, "PENDING", "psp_ref_88198", 6),
        ("po_88199", "mer_9941", 1110000, "PROCESSING", "psp_ref_88199", 2),
        ("po_44001", "mer_4410", 1450050, "SETTLED", "psp_ref_44001", 20),
        ("po_44002", "mer_4410", 2000000, "SETTLED", "psp_ref_44002", 8),
    ]

    for pid, mid, cents, status, ref, hours_ago in sample_payouts:
        ts = now - timedelta(hours=hours_ago)
        payout = Payout(
            id=pid,
            merchant_id=mid,
            amount_cents=cents,
            currency="USD",
            status=status,
            psp_reference=ref,
            last_event_timestamp=ts,
            created_at=ts,
            updated_at=ts,
        )
        db.add(payout)
        if status == "SETTLED":
            db.add(
                LedgerEntry(
                    merchant_id=mid,
                    payout_id=pid,
                    delta_cents=cents,
                    entry_type="CREDIT",
                    created_at=ts,
                )
            )

    db.commit()
