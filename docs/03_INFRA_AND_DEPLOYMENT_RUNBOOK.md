# Infrastructure & Deployment Runbook (Render + Vercel)

## 1. Service Topology

```
[Browser / Ops User]
        │
        ▼
[Vercel: kovapay-ops-console]  (frontend/)
   ├── Serves static Ops Console UI
   └── vercel.json rewrite: /api/:path*  ──►  https://<your-render-service>.onrender.com/api/:path*
        │
        ▼
[Render Web Service: kovapay-settlement-api]  (backend/)
   ├── FastAPI + Uvicorn (Python 3.11)
   ├── Health Check Path: /healthz
   └── Connects to Render PostgreSQL (DATABASE_URL)
```

---

## 2. Render Configuration Requirements (`render.yaml`)

1. **Database URL Normalization**:
   - Render PostgreSQL injects `DATABASE_URL` starting with `postgres://...`.
   - SQLAlchemy 2.0 raises `NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:postgres`.
   - `backend/app/database.py` MUST rewrite `postgres://` → `postgresql://` (or `postgresql+psycopg://`) before creating the engine.
2. **Health Check**:
   - `render.yaml` must set `healthCheckPath: /healthz`.
   - `/healthz` must execute `SELECT 1` against the active database and return:
     - `200 OK`: `{"status": "healthy", "database": "connected", "version": "2.0.0"}`
     - `503 Service Unavailable`: `{"status": "unhealthy", "database": "disconnected"}`
3. **Environment Variables on Render**:
   - `DATABASE_URL`: Linked from Render Postgres (defaults to `sqlite:///./kovapay.db` locally).
   - `WEBHOOK_SECRET`: Shared HMAC secret (default for staging/demo: `whsec_kovapay_staging_9f8e7d6c5b4a`).
   - `ALLOWED_ORIGINS`: Comma-separated list of allowed CORS origins (e.g., `https://kovapay-ops.vercel.app,http://localhost:3000`). Also support regex `https://.*\.vercel\.app` for Vercel Preview Deployments.
4. **Cold-Start Resilience**:
   - On Render's free/starter tier, services spin down after 15 minutes of inactivity and may return `502`/`504` or take 15–30s on the first request.
   - The Vercel frontend MUST implement exponential backoff retry (up to 3 retries) on `502`/`503`/`504` responses and display a non-blocking "Waking up Render settlement engine..." banner.

---

## 3. Vercel Configuration Requirements (`frontend/vercel.json`)

1. **Zero-CORS Production Proxy**:
   - Configure `frontend/vercel.json` with a rewrite rule routing `/api/:path*` to the live Render backend URL, while also keeping `ALLOWED_ORIGINS` properly configured on Render for direct API calls.
2. **Cache-Control Headers**:
   - Ensure `/api/*` responses are never edge-cached (`Cache-Control: no-store`).
3. **Cutover Verification**:
   - Deploy a Vercel **Preview** deployment first, verify v2 pagination & webhook live updates against Render, then promote to **Production**.
