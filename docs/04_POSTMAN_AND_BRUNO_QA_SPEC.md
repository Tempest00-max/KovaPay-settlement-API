# QA & API Verification Spec (Postman + Bruno)

## 1. Role Split Between Postman and Bruno

| Tool | Purpose in This Incident |
|---|---|
| **Postman** | Runs the **legacy v1 regression suite** (`postman/KovaPay_v1_Legacy.postman_collection.json`) that enterprise partners depend on. Used to reproduce the original incident AND verify zero breaking changes on `/api/v1/*` after the fix. |
| **Bruno** | Becomes the **new Git-versioned source of truth** (`bruno/`) for v2 contract tests, dynamic HMAC-SHA256 webhook signing scripts, concurrency/idempotency tests, replay-attack tests, and cursor pagination verification across `local` and `render-prod` environments. |

---

## 2. Required Test Matrix

### A. Postman (Legacy v1 Backward Compatibility)
1. `Health Check (GET /healthz)` — asserts `200`, `database == "connected"`.
2. `v1 List Merchant Payouts (GET /api/v1/merchants/mer_9941/payouts?offset=0&limit=5)` — asserts legacy JSON keys (`merchant_id`, `balance`, `total`, `offset`, `limit`, `payouts[]`) remain intact AND `Deprecation: true` header is present.
3. `v1 Repro: Unsigned / Legacy Webhook` — confirms old unsigned requests are now rejected with `401 MISSING_WEBHOOK_SIGNATURE`.

### B. Bruno (v2 Contract + Security + Chaos Suite)
Must include two environments (`local.bru` and `render-prod.bru`) with `base_url`, `webhook_secret`, and `merchant_id`, plus the following requests with automated assertions:

1. **`01-healthz.bru`**: `GET {{base_url}}/healthz` → asserts `status == 200`, `database == "connected"`, `X-Request-ID` header present.
2. **`02-webhook-valid-settled.bru`**: `POST {{base_url}}/api/v2/webhooks/psp-settlement`
   - **Pre-request script** in Bruno computes `t = Math.floor(Date.now() / 1000)` and `v1 = HMAC-SHA256(webhook_secret, t + "." + rawBody)` and sets `X-Kova-Signature: t={{t}},v1={{v1}}`.
   - Asserts `200`, `status == "processed"`, and records merchant balance increase.
3. **`03-webhook-duplicate-idempotency.bru`**: Re-sends the exact same `event_id` (and tests same `Idempotency-Key` with a different `event_id`).
   - Asserts `200`, `status == "duplicate_ignored"`, and verifies balance did **NOT** increase again.
4. **`04-webhook-tampered-signature.bru`**: Sends modified body with invalid HMAC.
   - Asserts `401`, `error.code == "INVALID_WEBHOOK_SIGNATURE"`.
5. **`05-webhook-replay-expired.bru`**: Pre-request script computes a **valid** HMAC signature using a timestamp from 10 minutes ago (`now - 600`).
   - Asserts `401`, `error.code == "WEBHOOK_TIMESTAMP_EXPIRED"`.
6. **`06-webhook-out-of-order-stale.bru`**: Sends `payout.processing` with an older timestamp for an already `SETTLED` payout.
   - Asserts `200`, `status == "ignored_stale_transition"`, `current_status == "SETTLED"`.
7. **`07-v2-payouts-cursor-page-1.bru`**: `GET {{base_url}}/api/v2/merchants/mer_9941/payouts?limit=3`
   - Asserts `amount_cents` is integer (no floats), `pagination.next_cursor` is non-null, saves `next_cursor` to Bruno runtime variable `bru.setVar("next_cursor", ...)`.
8. **`08-v2-payouts-cursor-page-2.bru`**: `GET {{base_url}}/api/v2/merchants/mer_9941/payouts?limit=3&cursor={{next_cursor}}`
   - Asserts zero overlap with Page 1 IDs.
9. **`09-v2-invalid-cursor.bru`**: `GET {{base_url}}/api/v2/merchants/mer_9941/payouts?cursor=not_valid_base64!!!`
   - Asserts `400`, `error.code == "INVALID_CURSOR"`.
