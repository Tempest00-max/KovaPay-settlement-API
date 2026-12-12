import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Point to isolated test SQLite DB before importing app
TEST_DB = Path(__file__).parent / "test_kovapay.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["WEBHOOK_SECRET"] = "whsec_kovapay_staging_9f8e7d6c5b4a"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import engine  # noqa: E402
from app.main import app  # noqa: E402


def sign_payload(raw_bytes: bytes, ts: int | None = None, secret: str = "whsec_kovapay_staging_9f8e7d6c5b4a") -> str:
    t = int(time.time()) if ts is None else ts
    sig = hmac.new(secret.encode("utf-8"), f"{t}.".encode("utf-8") + raw_bytes, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


@pytest.fixture(scope="module")
def client():
    if TEST_DB.exists():
        TEST_DB.unlink()
    with TestClient(app) as c:
        yield c
    engine.dispose()
    if TEST_DB.exists():
        TEST_DB.unlink()


def test_healthz_and_request_id(client: TestClient):
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json()["database"] == "connected"
    assert res.headers.get("X-Request-ID", "").startswith("req_")


def test_webhook_missing_signature_rejected(client: TestClient):
    res = client.post("/api/v2/webhooks/psp-settlement", json={"event_id": "evt_no_sig"})
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "MISSING_WEBHOOK_SIGNATURE"


def test_webhook_tampered_signature_rejected(client: TestClient):
    raw = b'{"event_id":"evt_tamper","event_type":"payout.settled","data":{"payout_id":"po_1","merchant_id":"mer_9941","amount_cents":100}}'
    res = client.post(
        "/api/v2/webhooks/psp-settlement",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Kova-Signature": f"t={int(time.time())},v1={'0' * 64}",
        },
    )
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "INVALID_WEBHOOK_SIGNATURE"


def test_webhook_replay_expired_rejected(client: TestClient):
    raw = b'{"event_id":"evt_old","event_type":"payout.settled","data":{"payout_id":"po_1","merchant_id":"mer_9941","amount_cents":100}}'
    expired_ts = int(time.time()) - 600
    res = client.post(
        "/api/v2/webhooks/psp-settlement",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Kova-Signature": sign_payload(raw, ts=expired_ts),
        },
    )
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "WEBHOOK_TIMESTAMP_EXPIRED"


def test_webhook_raw_body_hmac_idempotency_and_state_machine(client: TestClient):
    # Intentionally unsorted keys & custom spacing to verify raw-body HMAC verification
    raw_settled = (
        b'{  "data": { "currency": "USD", "amount_cents": 4825000, "merchant_id": "mer_9941", '
        b'"payout_id": "po_88201", "psp_reference": "psp_ref_90012" }, '
        b'"event_timestamp": "2026-12-08T04:12:01Z", "event_type": "payout.settled", "event_id": "evt_88201_settled" }'
    )
    headers = {
        "Content-Type": "application/json",
        "X-Kova-Signature": sign_payload(raw_settled),
        "Idempotency-Key": "idem_po_88201_settled",
    }

    # 1. Valid settlement credits merchant once ($112,400.00 + $48,250.00 = $160,650.00)
    r1 = client.post("/api/v2/webhooks/psp-settlement", content=raw_settled, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["status"] == "processed"
    assert r1.json()["merchant_balance_cents"] == 16065000

    # 2. Duplicate event_id ignored (no double credit)
    r2 = client.post("/api/v2/webhooks/psp-settlement", content=raw_settled, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate_ignored"

    # 3. Different event_id with same Idempotency-Key also ignored
    raw_same_idem = raw_settled.replace(b"evt_88201_settled", b"evt_88201_retry_2")
    r3 = client.post(
        "/api/v2/webhooks/psp-settlement",
        content=raw_same_idem,
        headers={
            "Content-Type": "application/json",
            "X-Kova-Signature": sign_payload(raw_same_idem),
            "Idempotency-Key": "idem_po_88201_settled",
        },
    )
    assert r3.status_code == 200
    assert r3.json()["status"] == "duplicate_ignored"

    # 4. Out-of-order stale transition (SETTLED -> PROCESSING) ignored
    stale_payload = json.dumps(
        {
            "event_id": "evt_88201_stale_proc",
            "event_type": "payout.processing",
            "event_timestamp": "2026-12-08T04:11:50Z",
            "data": {
                "payout_id": "po_88201",
                "merchant_id": "mer_9941",
                "amount_cents": 4825000,
                "currency": "USD",
            },
        }
    ).encode("utf-8")
    r4 = client.post(
        "/api/v2/webhooks/psp-settlement",
        content=stale_payload,
        headers={"Content-Type": "application/json", "X-Kova-Signature": sign_payload(stale_payload)},
    )
    assert r4.status_code == 200
    assert r4.json()["status"] == "ignored_stale_transition"
    assert r4.json()["current_status"] == "SETTLED"

    # 5. Reversal (SETTLED -> REVERSED) debits once back to $112,400.00
    rev_payload = json.dumps(
        {
            "event_id": "evt_88201_reversed",
            "event_type": "payout.reversed",
            "event_timestamp": "2026-12-08T05:00:00Z",
            "data": {
                "payout_id": "po_88201",
                "merchant_id": "mer_9941",
                "amount_cents": 4825000,
                "currency": "USD",
            },
        }
    ).encode("utf-8")
    r5 = client.post(
        "/api/v2/webhooks/psp-settlement",
        content=rev_payload,
        headers={"Content-Type": "application/json", "X-Kova-Signature": sign_payload(rev_payload)},
    )
    assert r5.status_code == 200
    assert r5.json()["status"] == "processed"
    assert r5.json()["merchant_balance_cents"] == 11240000


def test_v1_backward_compat_and_deprecation_headers(client: TestClient):
    res = client.get("/api/v1/merchants/mer_9941/payouts?offset=0&limit=5")
    assert res.status_code == 200
    assert res.headers.get("Deprecation") == "true"
    assert "Sunset" in res.headers
    assert "successor-version" in res.headers.get("Link", "")
    body = res.json()
    assert body["merchant_id"] == "mer_9941"
    assert len(body["payouts"]) == 5


def test_v2_cursor_pagination_and_invalid_cursor(client: TestClient):
    p1 = client.get("/api/v2/merchants/mer_9941/payouts?limit=4")
    assert p1.status_code == 200
    b1 = p1.json()
    assert isinstance(b1["merchant"]["balance_cents"], int)
    assert isinstance(b1["data"][0]["amount_cents"], int)
    assert b1["pagination"]["has_more"] is True
    cursor = b1["pagination"]["next_cursor"]
    assert cursor is not None

    p2 = client.get(f"/api/v2/merchants/mer_9941/payouts?limit=4&cursor={cursor}")
    assert p2.status_code == 200
    b2 = p2.json()
    ids_1 = {item["id"] for item in b1["data"]}
    ids_2 = {item["id"] for item in b2["data"]}
    assert ids_1.isdisjoint(ids_2)

    bad = client.get("/api/v2/merchants/mer_9941/payouts?cursor=not_valid!!!")
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_CURSOR"
