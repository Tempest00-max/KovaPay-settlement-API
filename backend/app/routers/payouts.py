from typing import Optional
import base64
import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, and_
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import ApiError
from app.models import Merchant, Payout, LedgerEntry

router = APIRouter(tags=["payouts"])

VALID_STATUSES = {"PENDING", "PROCESSING", "SETTLED", "FAILED", "REVERSED"}


def _format_iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _encode_cursor(created_at: datetime, payout_id: str) -> str:
    payload = json.dumps({"created_at": _format_iso_utc(created_at), "id": payout_id}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str, is_sqlite: bool) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict) or "created_at" not in obj or "id" not in obj:
            raise ValueError("Missing cursor keys")
        dt = datetime.fromisoformat(str(obj["created_at"]).replace("Z", "+00:00"))
        if is_sqlite:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, str(obj["id"])
    except Exception:
        raise ApiError(
            status_code=400,
            code="INVALID_CURSOR",
            message="Malformed or invalid pagination cursor.",
        )


def _ledger_count_subquery(db: Session):
    return (
        db.query(
            LedgerEntry.payout_id.label("payout_id"),
            func.count(LedgerEntry.id).label("entry_count"),
        )
        .group_by(LedgerEntry.payout_id)
        .subquery()
    )


@router.get("/api/v1/merchants/{merchant_id}/payouts")
def list_merchant_payouts_v1(
    merchant_id: str,
    response: Response,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """
    Legacy v1 endpoint — preserved 100% backward compatible for partner integrations.
    Fixed:
    - Single aggregated SQL query (eliminated N+1 query).
    - Added Deprecation, Sunset, and Link successor-version headers.
    """
    merchant = db.query(Merchant).filter(Merchant.id == merchant_id).first()
    if not merchant:
        raise ApiError(
            status_code=404,
            code="MERCHANT_NOT_FOUND",
            message=f"Merchant '{merchant_id}' not found.",
        )

    response.headers["Deprecation"] = "true"
    response.headers["Sunset"] = "Wed, 01 Jul 2026 00:00:00 GMT"
    response.headers["Link"] = f'</api/v2/merchants/{merchant_id}/payouts>; rel="successor-version"'

    total = db.query(func.count(Payout.id)).filter(Payout.merchant_id == merchant_id).scalar() or 0

    ledger_counts = _ledger_count_subquery(db)
    rows = (
        db.query(Payout, func.coalesce(ledger_counts.c.entry_count, 0).label("entry_count"))
        .outerjoin(ledger_counts, Payout.id == ledger_counts.c.payout_id)
        .filter(Payout.merchant_id == merchant_id)
        .order_by(Payout.created_at.desc(), Payout.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items = [
        {
            "id": p.id,
            "amount": p.amount_cents / 100.0,
            "currency": p.currency,
            "status": p.status,
            "ledger_entry_count": int(entry_count),
            "created_at": _format_iso_utc(p.created_at),
        }
        for p, entry_count in rows
    ]

    return {
        "merchant_id": merchant.id,
        "balance": merchant.balance_cents / 100.0,
        "total": total,
        "offset": offset,
        "limit": limit,
        "payouts": items,
    }


@router.get("/api/v2/merchants/{merchant_id}/payouts")
def list_merchant_payouts_v2(
    merchant_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """
    Target v2 endpoint:
    - Keyset (cursor) pagination ordered by (created_at DESC, id DESC).
    - Exact integer amount_cents & balance_cents (zero floats).
    - Single aggregated query for ledger_entry_count (no N+1).
    """
    merchant = db.query(Merchant).filter(Merchant.id == merchant_id).first()
    if not merchant:
        raise ApiError(
            status_code=404,
            code="MERCHANT_NOT_FOUND",
            message=f"Merchant '{merchant_id}' not found.",
        )

    if status is not None and status not in VALID_STATUSES:
        raise ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message=f"Invalid status filter '{status}'.",
        )

    is_sqlite = db.bind.dialect.name == "sqlite" if db.bind is not None else True

    ledger_counts = _ledger_count_subquery(db)
    query = (
        db.query(Payout, func.coalesce(ledger_counts.c.entry_count, 0).label("entry_count"))
        .outerjoin(ledger_counts, Payout.id == ledger_counts.c.payout_id)
        .filter(Payout.merchant_id == merchant_id)
    )

    if status is not None:
        query = query.filter(Payout.status == status)

    if cursor is not None:
        cursor_dt, cursor_id = _decode_cursor(cursor, is_sqlite=is_sqlite)
        query = query.filter(
            or_(
                Payout.created_at < cursor_dt,
                and_(Payout.created_at == cursor_dt, Payout.id < cursor_id),
            )
        )

    rows = (
        query.order_by(Payout.created_at.desc(), Payout.id.desc())
        .limit(limit + 1)
        .all()
    )

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        _encode_cursor(page_rows[-1][0].created_at, page_rows[-1][0].id)
        if has_more and page_rows
        else None
    )

    return {
        "merchant": {
            "id": merchant.id,
            "name": merchant.name,
            "balance_cents": merchant.balance_cents,
            "currency": merchant.currency,
        },
        "data": [
            {
                "id": p.id,
                "amount_cents": p.amount_cents,
                "currency": p.currency,
                "status": p.status,
                "psp_reference": p.psp_reference,
                "ledger_entry_count": int(entry_count),
                "created_at": _format_iso_utc(p.created_at),
                "updated_at": _format_iso_utc(p.updated_at),
            }
            for p, entry_count in page_rows
        ],
        "pagination": {
            "limit": limit,
            "has_more": has_more,
            "next_cursor": next_cursor,
        },
    }
