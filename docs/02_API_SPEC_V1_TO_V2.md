# KovaPay Payouts API — v1 Legacy & v2 Migration Specification

**Document Version:** 2.1.0  
**Owner:** Platform & Partner API Team  

---

## 1. Migration Context & Reported Symptoms

Partner reconciliation exports consuming `GET /api/v1/merchants/{merchant_id}/payouts` report:
1. Intermittent **missing or duplicated payout rows** when paginating during peak batch-settlement bursts (where multiple payouts share the same second-level `created_at` timestamp).
2. Degrading response times on deep pages due to per-row ledger count lookups.
3. Discrepancies between direct **Render** API responses and requests routed through the **Vercel** `/api/*` rewrite proxy (missing tracing/deprecation headers or unintended edge caching).

Legacy ERP partners remain on `/api/v1/*`, so all v1 response fields must stay backward compatible while `/api/v2/*` rolls out.

---

## 2. Legacy v1 Payouts API (Frozen Contract)

### `GET /api/v1/merchants/{merchant_id}/payouts`
- **Query Params**: `offset` (int, default `0`), `limit` (int, default `20`, max `100`)
- **Required RFC Deprecation Headers**:
  - `Deprecation: true`
  - `Sunset: Wed, 01 Jul 2026 00:00:00 GMT`
  - `Link: </api/v2/merchants/{merchant_id}/payouts>; rel="successor-version"`
  - `X-Request-ID: req_<hex>`
- **Response (`200 OK`)** — exact legacy shape expected by partner integrations:
```json
{
  "merchant_id": "mer_9941",
  "balance": 112400.0,
  "total": 10,
  "offset": 0,
  "limit": 5,
  "payouts": [
    {
      "id": "po_88199",
      "amount": 11100.0,
      "currency": "USD",
      "status": "PROCESSING",
      "ledger_entry_count": 0,
      "created_at": "2026-12-08T16:57:00Z"
    }
  ]
}
```

---

## 3. Target v2 Payouts API (Composite Cursor Pagination)

### `GET /api/v2/merchants/{merchant_id}/payouts`
- **Query Params**:
  - `limit`: int, default `20`, min `1`, max `100`
  - `cursor`: optional opaque Base64url-encoded JSON object `{"created_at": "<iso8601>", "id": "<payout_id>"}`
  - `status`: optional filter (`PENDING`, `PROCESSING`, `SETTLED`, `FAILED`, `REVERSED`)
- **Ordering & Tie-Breaking**:
  - Ordered strictly by `(created_at DESC, id DESC)`.
  - A single-field `created_at` cursor drops or repeats rows whenever batch inserts share the same timestamp; the composite `(created_at, id)` tie-breaker guarantees deterministic page boundaries.
- **Response (`200 OK`)**:
```json
{
  "merchant": {
    "id": "mer_9941",
    "name": "Apex Logistics Ltd",
    "balance_cents": 11240000,
    "currency": "USD"
  },
  "data": [
    {
      "id": "po_88199",
      "amount_cents": 1110000,
      "currency": "USD",
      "status": "PROCESSING",
      "psp_reference": "psp_ref_88199",
      "ledger_entry_count": 0,
      "created_at": "2026-12-08T16:57:00Z",
      "updated_at": "2026-12-08T16:57:00Z"
    }
  ],
  "pagination": {
    "limit": 5,
    "has_more": true,
    "next_cursor": "eyJjcmVhdGVkX2F0IjogIjIwMjYtMTItMDhUMTY6NTc6MDBaIiwgImlkIjogInBvXzg4MTk5In0="
  }
}
```

---

## 4. Cross-Service Proxy Parity (Render Origin vs. Vercel Rewrite)

All requests routed through the Vercel `/api/:path*` proxy MUST preserve:
- `X-Request-ID` header end-to-end for Render log correlation
- `Deprecation`, `Sunset`, and `Link` headers on `/api/v1/*`
- `Cache-Control: no-store, max-age=0` on `/api/*` so dynamic payout pages are never edge-cached
- Identical status codes and JSON payloads between direct Render and Vercel proxy URLs

---

## 5. Standardized Error Envelope

All `4xx`/`5xx` responses MUST return:
```json
{
  "error": {
    "code": "INVALID_CURSOR",
    "message": "Malformed or invalid pagination cursor.",
    "request_id": "req_7f8a9b10c2d3"
  }
}
```

| HTTP Status | `error.code` | Trigger |
|---|---|---|
| `400` | `INVALID_CURSOR` | Malformed or non-Base64 cursor parameter in v2 |
| `404` | `MERCHANT_NOT_FOUND` | Unknown `merchant_id` |
| `422` | `VALIDATION_ERROR` | Invalid query parameter or status filter |
| `503` | `DATABASE_UNAVAILABLE` | `/healthz` DB connectivity check failed |
