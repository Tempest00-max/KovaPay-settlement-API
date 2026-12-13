# Acceptance Criteria & Video Walkthrough Checklist (KOVA-4812)

Use this checklist to verify every requirement live on camera before wrapping your recording.

## Binary Acceptance Criteria (All 12 Must Pass)

- [ ] **AC-1 (Repro on Camera):** Before fixing, demonstrate the duplicate-credit bug and broken signature/v1 issues locally or via Postman so the "before" state is undeniable.
- [ ] **AC-2 (HMAC Raw-Body Security):** `POST /api/v2/webhooks/psp-settlement` validates `X-Kova-Signature` against raw request bytes with `hmac.compare_digest` and rejects tampered payloads (`401 INVALID_WEBHOOK_SIGNATURE`).
- [ ] **AC-3 (Replay Protection):** Validly signed webhooks with timestamp older than 300s are rejected (`401 WEBHOOK_TIMESTAMP_EXPIRED`).
- [ ] **AC-4 (Atomic Idempotency):** Sending duplicate `event_id` or duplicate `Idempotency-Key` (including concurrent requests) returns `200 {"status": "duplicate_ignored"}` and credits the merchant **only once**.
- [ ] **AC-5 (State Machine Guard):** Sending `payout.processing` after `payout.settled` returns `200 {"status": "ignored_stale_transition"}` and leaves status as `SETTLED`.
- [ ] **AC-6 (Reversal Debit):** Sending `payout.reversed` on a `SETTLED` payout transitions it to `REVERSED` and debits `-amount_cents` exactly once.
- [ ] **AC-7 (v1 Backward Compatibility in Postman):** The legacy Postman collection (`KovaPay_v1_Legacy.postman_collection.json`) passes against the live Render URL, and v1 responses include `Deprecation: true` and `Sunset` headers.
- [ ] **AC-8 (v2 Cursor Pagination & Integer Cents):** `GET /api/v2/merchants/{id}/payouts` returns integer `amount_cents`, opaque `next_cursor`, zero duplicate/skipped rows across pages, and `400 INVALID_CURSOR` on bad cursors.
- [ ] **AC-9 (N+1 Eliminated):** Payout listing fetches `ledger_entry_count` via a single SQL query/subquery instead of N+1 queries.
- [ ] **AC-10 (Render Production Deploy):** Backend is live on **Render** with Postgres URL normalization, working `/healthz` DB check, `X-Request-ID` headers, and clean deploy logs.
- [ ] **AC-11 (Vercel Ops Console Live):** Frontend is live on **Vercel**, talks to Render via v2 API (no CORS errors), renders exact currency from `amount_cents`, and paginates with cursors.
- [ ] **AC-12 (Bruno Suite Passing Against Prod):** Full **Bruno** collection runs green against the live **Render** environment (`render-prod`), including dynamic HMAC pre-request scripts.

---

## Suggested Video Pacing (45–60 Min Recording)

1. **00:00–05:00 — Read Incident Ticket & Reproduce Bugs:** Walk through `KOVA-4812`, run the legacy Postman collection, trigger a duplicate webhook to show the double-credit balance bug.
2. **05:00–25:00 — Backend Fixes (FastAPI + SQLAlchemy):** Fix `database.py` (Render Postgres URL), atomic idempotency + unique constraints, raw-body HMAC + replay window, strict state machine, v1 deprecation/N+1 fix, and v2 cursor pagination.
3. **25:00–35:00 — Deploy & Debug on Render:** Push to GitHub, deploy on Render (Postgres + Web Service), inspect live Render logs & `/healthz`, verify `X-Request-ID`.
4. **35:00–45:00 — Cut Over Ops Console & Deploy on Vercel:** Update `frontend/vercel.json` and `frontend/app.js` to v2 + cursor pagination + cold-start retry, deploy to Vercel, test live in browser DevTools.
5. **45:00–55:00 — Postman v1 Regression + Bruno v2 Chaos Suite:** Run Postman v1 suite against Render (all green), then run the full Bruno v2 suite (HMAC signing, replay attack, duplicate idempotency, stale transition, cursor pagination) against Render Prod.
