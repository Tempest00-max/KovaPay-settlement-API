from typing import Optional
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import ApiError
from app.models import Merchant, Payout, LedgerEntry, WebhookEvent

router = APIRouter(tags=["webhooks"])

REPLAY_WINDOW_SECONDS = 300

EVENT_TYPE_TO_STATUS = {
    "payout.created": "PENDING",
    "payout.processing": "PROCESSING",
    "payout.settled": "SETTLED",
    "payout.failed": "FAILED",
    "payout.reversed": "REVERSED",
}

ALLOWED_TRANSITIONS = {
    "PENDING": {"PROCESSING", "SETTLED", "FAILED"},
    "PROCESSING": {"SETTLED", "FAILED"},
    "SETTLED": {"REVERSED"},
    "FAILED": set(),
    "REVERSED": set(),
}


def _get_webhook_secret() -> str:
    return os.getenv("WEBHOOK_SECRET", "whsec_kovapay_staging_9f8e7d6c5b4a")


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def verify_webhook_signature(signature_header: Optional[str], raw_body: bytes) -> None:
    if not signature_header:
        raise ApiError(
            status_code=401,
            code="MISSING_WEBHOOK_SIGNATURE",
            message="Missing X-Kova-Signature header.",
        )

    parts: dict[str, str] = {}
    for segment in signature_header.split(","):
        if "=" in segment:
            k, v = segment.strip().split("=", 1)
            parts[k.strip()] = v.strip()

    ts_raw = parts.get("t")
    v1_sig = parts.get("v1")
    if not ts_raw or not v1_sig:
        raise ApiError(
            status_code=401,
            code="INVALID_WEBHOOK_SIGNATURE",
            message="Malformed X-Kova-Signature header.",
        )

    try:
        ts_int = int(ts_raw)
    except ValueError:
        raise ApiError(
            status_code=401,
            code="INVALID_WEBHOOK_SIGNATURE",
            message="Invalid timestamp in X-Kova-Signature header.",
        )

    now_unix = int(time.time())
    if abs(now_unix - ts_int) > REPLAY_WINDOW_SECONDS:
        raise ApiError(
            status_code=401,
            code="WEBHOOK_TIMESTAMP_EXPIRED",
            message="Webhook timestamp is outside the allowed 300-second replay window.",
        )

    signed_payload = f"{ts_int}.".encode("utf-8") + raw_body
    expected = hmac.new(
        _get_webhook_secret().encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected, v1_sig):
        raise ApiError(
            status_code=401,
            code="INVALID_WEBHOOK_SIGNATURE",
            message="HMAC-SHA256 signature verification failed.",
        )


async def _handle_psp_webhook(request: Request, db: Session):
    raw_body = await request.body()
    sig_header = request.headers.get("X-Kova-Signature")
    idem_key = request.headers.get("Idempotency-Key") or None

    # 1. Verify raw-body HMAC-SHA256 & replay window BEFORE JSON parsing.
    verify_webhook_signature(sig_header, raw_body)

    try:
        body = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message="Invalid JSON payload.")

    event_id = body.get("event_id")
    event_type = body.get("event_type")
    event_ts_raw = body.get("event_timestamp")
    data = body.get("data") or {}

    required_data_fields = ("payout_id", "merchant_id", "amount_cents")
    if (
        not event_id
        or event_type not in EVENT_TYPE_TO_STATUS
        or any(k not in data for k in required_data_fields)
    ):
        raise ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Missing required webhook fields or unknown event_type.",
        )

    payout_id = str(data["payout_id"])
    merchant_id = str(data["merchant_id"])
    amount_cents = int(data["amount_cents"])
    currency = str(data.get("currency", "USD"))
    psp_reference = data.get("psp_reference")
    new_status = EVENT_TYPE_TO_STATUS[event_type]

    event_ts = (
        _normalize_utc(datetime.fromisoformat(event_ts_raw.replace("Z", "+00:00")))
        if event_ts_raw
        else datetime.now(timezone.utc)
    )

    merchant = db.query(Merchant).filter(Merchant.id == merchant_id).first()
    if not merchant:
        raise ApiError(
            status_code=404,
            code="MERCHANT_NOT_FOUND",
            message=f"Merchant '{merchant_id}' not found.",
        )

    # 2. Atomic DB-level idempotency: insert WebhookEvent first and flush inside the transaction.
    # Unique constraints on event_id and idempotency_key prevent concurrent double-credits.
    webhook_record = WebhookEvent(
        event_id=event_id,
        idempotency_key=idem_key,
        event_type=event_type,
        payout_id=payout_id,
        raw_payload=raw_body.decode("utf-8"),
    )
    db.add(webhook_record)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {
            "status": "duplicate_ignored",
            "event_id": event_id,
            "payout_id": payout_id,
        }

    # 3. Enforce strict payout state machine & monotonic event timestamps.
    payout = db.query(Payout).filter(Payout.id == payout_id).first()

    if payout is None:
        if new_status == "REVERSED":
            db.commit()
            return {
                "status": "ignored_stale_transition",
                "payout_id": payout_id,
                "current_status": None,
                "incoming_status": new_status,
            }
        payout = Payout(
            id=payout_id,
            merchant_id=merchant_id,
            amount_cents=amount_cents,
            currency=currency,
            status=new_status,
            psp_reference=psp_reference,
            last_event_timestamp=event_ts,
            created_at=event_ts,
            updated_at=datetime.now(timezone.utc),
        )
        db.add(payout)
        if new_status == "SETTLED":
            merchant.balance_cents += amount_cents
            db.add(
                LedgerEntry(
                    merchant_id=merchant_id,
                    payout_id=payout_id,
                    delta_cents=amount_cents,
                    entry_type="CREDIT",
                )
            )
    else:
        current_status = payout.status
        last_ts = _normalize_utc(payout.last_event_timestamp) if payout.last_event_timestamp else None

        is_stale_ts = last_ts is not None and event_ts < last_ts
        is_allowed_next = new_status in ALLOWED_TRANSITIONS.get(current_status, set())

        if is_stale_ts or not is_allowed_next:
            db.commit()  # Keep webhook_events audit record; do NOT mutate payout or ledger.
            return {
                "status": "ignored_stale_transition",
                "payout_id": payout_id,
                "current_status": current_status,
                "incoming_status": new_status,
            }

        payout.status = new_status
        payout.last_event_timestamp = event_ts
        payout.updated_at = datetime.now(timezone.utc)

        if new_status == "SETTLED":
            merchant.balance_cents += payout.amount_cents
            db.add(
                LedgerEntry(
                    merchant_id=merchant_id,
                    payout_id=payout_id,
                    delta_cents=payout.amount_cents,
                    entry_type="CREDIT",
                )
            )
        elif new_status == "REVERSED":
            merchant.balance_cents -= payout.amount_cents
            db.add(
                LedgerEntry(
                    merchant_id=merchant_id,
                    payout_id=payout_id,
                    delta_cents=-payout.amount_cents,
                    entry_type="DEBIT",
                )
            )

    db.commit()
    return {
        "status": "processed",
        "event_id": event_id,
        "payout_id": payout_id,
        "new_status": new_status,
        "merchant_balance_cents": merchant.balance_cents,
    }


@router.post("/api/v1/webhooks/psp-settlement")
async def ingest_psp_webhook_v1(request: Request, db: Session = Depends(get_db)):
    return await _handle_psp_webhook(request, db)


@router.post("/api/v2/webhooks/psp-settlement")
async def ingest_psp_webhook_v2(request: Request, db: Session = Depends(get_db)):
    return await _handle_psp_webhook(request, db)
