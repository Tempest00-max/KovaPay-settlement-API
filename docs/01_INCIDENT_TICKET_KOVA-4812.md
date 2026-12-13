# INCIDENT TICKET: KOVA-4812 (SEV-1 / P1)

| Field | Value |
|---|---|
| **Ticket ID** | `KOVA-4812` |
| **Title** | Duplicate merchant payout credits ($48,250.00), broken HMAC webhook validation, and Ops Console v1 pagination drift on Render/Vercel |
| **Severity** | SEV-1 (Financial Discrepancy + Production API Degradation) |
| **Status** | Open — Assigned to Staff Backend / Platform Engineer |
| **Reported By** | Treasury Ops (`ops-alerts@kovapay.internal`) & Merchant `mer_9941` (Apex Logistics Ltd) |
| **Affected Services** | `kovapay-settlement-api` (Render Web Service + Render Postgres), `kovapay-ops-console` (Vercel) |
| **Target SLA** | Hotfix + v2 Cutover verified in Production with zero v1 breaking changes |

---

## 1. Executive Summary

At **04:12 UTC**, our upstream Payment Service Provider (PSP) experienced a 9-second network jitter window and retried 14 settlement webhooks against `POST /api/v1/webhooks/psp-settlement` on Render.

Because the FastAPI backend lacks atomic idempotency, proper raw-body HMAC verification, and monotonic state transitions:
1. Merchant `mer_9941` (`Apex Logistics Ltd`) had payout `po_88201` (`$48,250.00`) credited **twice**, pushing their ledger balance from `$112,400.00` to `$208,900.00` instead of `$160,650.00`.
2. When the PSP sent an out-of-order `payout.processing` event 14 seconds after `payout.settled`, payout `po_88204` regressed from `SETTLED` back to `PROCESSING` in the database.
3. Security audit flagged that `POST /api/v1/webhooks/psp-settlement` accepts replayed webhooks from 48 hours ago and fails valid signatures whenever JSON keys are not alphabetically sorted.
4. During the incident, Treasury Ops opened the **KovaPay Ops Console on Vercel** to audit `mer_9941`'s payouts and hit:
   - CORS preflight `403/502` errors against the Render backend.
   - Missing/duplicated rows while paginating through `/api/v1/merchants/mer_9941/payouts?offset=20&limit=20` as new webhooks arrived.
   - Floating-point rounding errors (`48250.00000000001`) in the Ops Console total.

---

## 2. Observed Production Logs (Render Web Service)

```text
2026-12-08T04:12:03.114Z [WARNING] uvicorn.access: POST /api/v1/webhooks/psp-settlement 200 OK (1842ms)
2026-12-08T04:12:03.139Z [WARNING] uvicorn.access: POST /api/v1/webhooks/psp-settlement 200 OK (1811ms)
2026-12-08T04:12:03.140Z [ERROR]   kovapay.ledger: Balance mismatch detected for mer_9941: expected=16065000 actual=20890000 diff=+4825000 (payout=po_88201)
2026-12-08T04:12:17.402Z [WARNING] kovapay.webhooks: Status overwritten po_88204: SETTLED -> PROCESSING (evt_99104_delayed)
2026-12-08T04:14:22.881Z [ERROR]   sqlalchemy.engine: sqlalchemy.exc.NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:postgres
2026-12-08T04:16:05.019Z [ERROR]   kovapay.api: GET /api/v1/merchants/mer_9941/payouts?offset=0&limit=50 executed 51 SQL queries in 912ms (N+1 detected)
```

---

## 3. Specific Problems to Solve (Exact Scope)

### Problem 1: Non-Atomic Webhook Idempotency & Double-Credit Race Condition
- **Current behavior**: `app/routers/webhooks.py` checks `db.query(WebhookEvent).filter_by(event_id=...)` in Python, updates the merchant balance, and commits at the end. Two concurrent requests with the same `event_id` or `Idempotency-Key` both pass the `if` check and both credit the merchant.
- **Required fix**:
  - Enforce database-level uniqueness on `webhook_events.event_id` AND `webhook_events.idempotency_key` (if provided).
  - Wrap webhook ingestion, state transition, and ledger mutation in a single atomic transaction.
  - Handle concurrent duplicate inserts (`IntegrityError` / `ON CONFLICT DO NOTHING`) gracefully and return HTTP `200 OK` with `{"status": "duplicate_ignored", "event_id": "..."}` without mutating the balance.

### Problem 2: Broken HMAC-SHA256 Verification & Missing Replay Protection
- **Current behavior**: The handler reads `await request.json()`, dumps it back to JSON (`json.dumps(body)`), compares signatures with `!=` (timing attack), and never checks the timestamp `t` in `X-Kova-Signature`.
- **Required fix**:
  - Read raw request bytes (`raw_body = await request.body()`) before JSON parsing.
  - Parse `X-Kova-Signature: t=<unix_seconds>,v1=<hex_hmac_sha256>`.
  - Reject requests where `|current_unix_time - t| > 300` seconds with HTTP `401` and error code `WEBHOOK_TIMESTAMP_EXPIRED`.
  - Compute `HMAC-SHA256(WEBHOOK_SECRET, f"{t}.".encode() + raw_body)` and compare using `hmac.compare_digest`. Reject mismatches with HTTP `401` and error code `INVALID_WEBHOOK_SIGNATURE`.

### Problem 3: Out-of-Order Webhook State Regression
- **Current behavior**: Any incoming webhook overwrites `payout.status` regardless of current state or `event_timestamp`.
- **Required fix**:
  - Enforce the strict payout state machine defined in `docs/02_API_SPEC_V1_TO_V2.md`.
  - Reject/ignore stale or invalid transitions (e.g., `SETTLED -> PROCESSING`, `FAILED -> PROCESSING`) by returning HTTP `200 OK` with `{"status": "ignored_stale_transition", "current_status": "...", "incoming_status": "..."}` and **zero** ledger mutations.
  - Only credit the merchant ledger once on the valid transition into `SETTLED`, and debit once on `SETTLED -> REVERSED`.

### Problem 4: Zero-Downtime v1 → v2 API Migration & N+1 Fix
- **Current behavior**:
  - `GET /api/v1/merchants/{merchant_id}/payouts` uses `OFFSET/LIMIT`, returns float `amount`, and triggers an N+1 query for ledger entries.
  - Legacy enterprise clients still consume `/api/v1/...` (verified via our **Postman** collection `postman/KovaPay_v1_Legacy.postman_collection.json`).
- **Required fix**:
  - Keep `/api/v1/merchants/{merchant_id}/payouts` **100% backward compatible** (do not break the Postman v1 test suite), while fixing the N+1 query and adding `Deprecation: true` and `Sunset: Wed, 01 Jul 2026 00:00:00 GMT` response headers.
  - Implement `GET /api/v2/merchants/{merchant_id}/payouts` with:
    - Opaque Base64 **cursor pagination** (`cursor`, `limit`, `next_cursor`, `has_more`) ordered by `(created_at DESC, id DESC)`.
    - Exact integer money fields (`amount_cents`, `currency`) — zero floats.
    - Single-query eager loading / aggregation (no N+1).
    - Standardized error envelope (`{"error": {"code": "...", "message": "...", "request_id": "..."}}`).

### Problem 5: Render Production Readiness (`render.yaml`, Postgres URL, Health Check, Observability)
- **Current behavior**:
  - `app/database.py` fails on Render Postgres because Render injects `postgres://...` instead of `postgresql://...`.
  - `/healthz` returns static `{"ok": true}` without verifying DB connectivity.
  - CORS is misconfigured (`allow_origins=["http://localhost:3000"]` only), blocking Vercel production and preview URLs.
  - No `X-Request-ID` middleware for correlating Vercel/Bruno requests with Render logs.
- **Required fix**:
  - Normalize `postgres://` → `postgresql://` in `app/database.py`.
  - Make `/healthz` run `SELECT 1` against the DB and return `503` if unreachable.
  - Configure CORS dynamically via `ALLOWED_ORIGINS` env var (supporting Vercel prod + preview domains).
  - Add `X-Request-ID` middleware + structured request logging.

### Problem 6: Vercel Ops Console Cutover & QA Suite Migration (Postman → Bruno)
- **Current behavior**:
  - `frontend/vercel.json` has no API proxy rewrite and `frontend/app.js` is hardcoded to `http://localhost:8000/api/v1/...` with float math and broken offset pagination.
  - QA tests only exist in a stale Postman v1 collection with no automated HMAC signing or chaos tests.
- **Required fix**:
  - Update `frontend/` to use `/api/v2/...`, integer-cent currency formatting, cursor pagination ("Load More"), and Render cold-start retry handling. Configure `frontend/vercel.json` and deploy to **Vercel**.
  - Verify legacy v1 compatibility in **Postman**.
  - Build the complete Git-versioned **Bruno** collection (`bruno/`) with dynamic HMAC-SHA256 pre-request scripts, v2 contract assertions, replay/tampered signature checks, out-of-order transition tests, and duplicate-webhook idempotency tests.
