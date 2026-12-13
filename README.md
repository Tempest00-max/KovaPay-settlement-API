# KovaPay Settlement Engine (`kovapay-settlement-engine`)

Production incident & v1→v2 API migration repository for **Ticket `KOVA-4812`**.

## Start Here (Engineering Documents)
1. [01_INCIDENT_TICKET_KOVA-4812.md](docs/01_INCIDENT_TICKET_KOVA-4812.md) — SEV-1 incident details, logs, and all 6 specific bugs to solve.
2. [02_API_SPEC_V1_TO_V2.md](docs/02_API_SPEC_V1_TO_V2.md) — Exact v1 legacy contract, v2 cursor pagination spec, HMAC-SHA256 algorithm, and payout state machine.
3. [03_INFRA_AND_DEPLOYMENT_RUNBOOK.md](docs/03_INFRA_AND_DEPLOYMENT_RUNBOOK.md) — Render (`render.yaml`) & Vercel (`frontend/vercel.json`) deployment specs.
4. [04_POSTMAN_AND_BRUNO_QA_SPEC.md](docs/04_POSTMAN_AND_BRUNO_QA_SPEC.md) — Postman v1 regression & Bruno v2 chaos/security test matrix.
5. [05_RECORDING_AND_ACCEPTANCE_CHECKLIST.md](docs/05_RECORDING_AND_ACCEPTANCE_CHECKLIST.md) — 12 binary acceptance checks + suggested video walkthrough pacing.

## Quick Local Run
```bash
# 1. Start FastAPI backend
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 2. Serve Ops Console locally (in another terminal)
cd frontend
python -m http.server 3000
```

## Tools Used
- **Render**: Hosts `backend/` (FastAPI + PostgreSQL) via `render.yaml`.
- **Vercel**: Hosts `frontend/` (KovaPay Ops Console) via `frontend/vercel.json`.
- **Postman**: Import `postman/KovaPay_v1_Legacy.postman_collection.json` & `postman/KovaPay_Local.postman_environment.json`.
- **Bruno**: Open the `bruno/` folder directly as a Git-versioned API collection.
