# MediSync — Last-Mile Medicine Supply Intelligence Platform

**MediSync** prevents essential medicine stockouts and expiry wastage across regional healthcare networks through a closed loop: **Predict → Decide → Explain → Approve**.

---

## Project Structure

```text
medisync/
├── .env.example
├── .gitignore
├── Dockerfile
├── pyproject.toml
├── requirements.txt
├── README.md
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI REST endpoints
│   │   ├── core/           # Configuration & SQLite/SQLAlchemy setup
│   │   ├── data/           # Deterministic seeded supply-chain data generator
│   │   ├── models/         # SQLAlchemy ORM models & Pydantic schemas
│   │   ├── services/       # Scenario persistence & orchestration services
│   │   └── main.py         # FastAPI entry point + startup seeding
│   └── tests/              # pytest verification suite
└── frontend/
    └── src/
        ├── components/
        ├── pages/
        └── lib/
```

---

## Current Status: Phase 1 — Scaffold & Simulated Supply-Chain Data

### Implemented in Phase 1
- Clean backend/frontend directory scaffold, `requirements.txt`, `.env.example`, `.gitignore`, `pyproject.toml`, and `Dockerfile`.
- Deterministic simulated data generator (`seed=42`, fixed reference date `2026-12-10`) supporting two scenarios:
  - **`demo_canonical`**: Exact problem-statement scenario across Facilities `A`, `B`, `C` and Medicines `X`, `Y`, `Z` (`X: A=5, B=100, C=20`; `Y: A=80, B=10, C=15`; `Z: A=20, B=15, C=120`), where Facility A depletes Medicine X in ~4 days and Facility B holds surplus + near-expiry batches.
  - **`full_network`**: 8 Indian healthcare facilities across Pune District (District Hospital, Regional Medical Store, CHCs, PHCs), 15 WHO-style essential medicines across Criticality Tiers 1–3, 365 days of daily consumption with weekday patterns, monsoon/winter seasonality, and localized demand spikes, batch-level inventory with engineered shortages & near-expiry surplus, supplier lead times, incoming orders, and directed distance/transit/capacity routes.
- SQLite persistence via SQLAlchemy 2.x.
- REST API endpoints:
  - `GET /api/health`
  - `GET /api/facilities`
  - `GET /api/medicines`
  - `GET /api/inventory` (with optional `facility_id`, `medicine_id`, `expiring_within_days`)
  - `GET /api/inventory/summary`
  - `GET /api/routes`
  - `GET /api/incoming-orders`
  - `GET /api/scenarios`
  - `POST /api/scenarios/{name}/load`

---

## How to Run (Phase 1)

From the project root (`medisync/`):

1. (Optional) Copy environment template:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Install dependencies if needed (Python 3.11+):
   ```powershell
   pip install -r requirements.txt
   ```
3. Start the FastAPI server (auto-creates `backend/medisync.db` and seeds `full_network`):
   ```powershell
   uvicorn app.main:app --app-dir backend --reload --port 8000
   ```
4. Explore interactive API docs at `http://127.0.0.1:8000/docs`, or load the canonical demo scenario:
   ```powershell
   Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/scenarios/demo_canonical/load"
   ```

---

## How to Test (Phase 1)

Run the unit and API integration tests with `pytest` from the project root (`medisync/`):

```powershell
pytest
```
