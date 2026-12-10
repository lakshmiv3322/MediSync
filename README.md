# MediSync — Last-Mile Medicine Supply Intelligence Platform

**Preventing Essential Medicine Stockouts and Expiry Wastage Before They Happen**

MediSync is a predictive healthcare supply-chain intelligence and optimization platform built for last-mile clinics, community health centers, and district medical stores. It closes the operational loop from **Predict → Decide → Explain → Approve**, turning fragmented inventory and consumption spreadsheets into actionable, safety-constrained transfers and procurement schedules.

---

## 1. Problem & Solution Overview

### The Last-Mile Healthcare Crisis
Rural and district health networks frequently suffer from **two opposite failures occurring simultaneously**:
1. **Preventable Stockouts:** Clinics (`PHC` / `CHC`) run out of life-saving medicines (e.g., Oxytocin, Anti-Snake Venom, Insulin, Antibiotics) because reactive threshold reorders start only after stock is depleted—and supplier lead times take `7–14` days.
2. **Silent Expiry Wastage:** Just `20–50 km` away in the same district, regional hubs or hospitals hold excess batches that expire unused due to blind allocation and lack of FEFO (First-Expired, First-Out) cross-facility visibility.

### The MediSync Solution
MediSync unifies batch-level inventory, historical daily consumption, incoming supplier shipments, cold-chain constraints, and transport routes into one automated workflow:
- **Predict:** Forecasts 30-day demand with 80% uncertainty bounds (`statsmodels` Holt-Winters) and simulates day-by-day FEFO depletion and expiry wastage.
- **Decide:** Solves a constrained Mixed-Integer Linear Program (`OR-Tools`) balancing shortages, expiry rescue, transport cost, cold-chain rules, vehicle capacity, storage headroom, and donor safety stock—and computes net Reorder-Point (ROP) procurement with **zero double counting**.
- **Explain:** Sends a strictly audited numeric evidence packet to Gemini (with deterministic offline fallback and a numeric/date hallucination guardrail) and supports natural-language queries over engine outputs without ever generating raw SQL.
- **Approve & Verify:** Enables officers to **Approve / Reject / Modify** proposals live, audit every state change, download **ReportLab PDF** dispatch orders, stress-test scenarios non-destructively (**What-If Simulator**), and evaluate historical impact (**90-Day Simulated Backtest**).

---

## 2. Architecture Diagram

```mermaid
flowchart LR
    UI["React SPA (Vite + TypeScript + Tailwind + Recharts + Leaflet)"]
    API["FastAPI Application (/api/* + Static SPA Hosting + Error Envelope)"]
    RL["Sliding-Window Rate Limiter (/api/explain/*, /api/ask)"]
    DB["SQLite Database (SQLAlchemy ORM, Auto-Seeded on First Boot)"]

    subgraph Engines["Intelligence and Optimization Engines"]
        FC["Holt-Winters Forecasting (statsmodels)"]
        RE["Stockout & FEFO Expiry Engine"]
        OPT["Constrained Redistribution MILP (OR-Tools SCIP/CBC)"]
        PROC["Net ROP Procurement Planner"]
        SIM["Non-Mutating What-If Clone Simulator"]
        BT["90-Day Simulated Historical Backtest"]
        PDF["Transfer Order Generator (ReportLab PDF)"]
    end

    subgraph AI["Grounded AI Decision Layer"]
        PKT["Evidence Packet & Safe NLQueryFilter Builder"]
        LLM["Google Gemini API (google-genai)"]
        GRD["Numeric & ISO-Date Verification Guardrail"]
        FB["Deterministic Offline Template Fallback"]
    end

    UI -->|"HTTP/JSON + Vite Proxy"| API
    API --> DB
    API --> Engines
    API --> RL
    RL --> PKT
    PKT --> LLM
    LLM --> GRD
    GRD -->|"Verified JSON"| API
    GRD -->|"Reject Unverified / Missing Key / API Error"| FB
    FB --> API
```

---

## 3. Data Schema

Persisted in SQLite via SQLAlchemy ORM ([db_models.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/models/db_models.py)):

```mermaid
erDiagram
    SCENARIOS {
        string name PK
        string display_name
        int seed
        date reference_date
        int vehicle_default_capacity
        bool is_active
        datetime loaded_at
    }
    FACILITIES {
        string id PK
        string name
        string facility_type
        string region
        float latitude
        float longitude
        int storage_capacity
        bool cold_chain_capable
    }
    MEDICINES {
        string id PK
        string name
        string category
        int criticality_tier
        float criticality_weight
        float unit_cost
        bool cold_chain_required
        int shelf_life_days
        int supplier_lead_time_days
    }
    INVENTORY_BATCHES {
        string batch_id PK
        string facility_id FK
        string medicine_id FK
        int quantity
        date expiry_date
        date received_date
    }
    DAILY_CONSUMPTION {
        int id PK
        string facility_id FK
        string medicine_id FK
        date consumption_date
        float quantity
    }
    INCOMING_ORDERS {
        string id PK
        string facility_id FK
        string medicine_id FK
        int quantity
        date order_date
        date expected_arrival_date
        string status
    }
    TRANSPORT_ROUTES {
        string id PK
        string from_facility_id FK
        string to_facility_id FK
        float distance_km
        float transit_time_hours
        int vehicle_capacity_units
        bool cold_chain_vehicle
        float transport_cost_per_unit
    }
    TRANSFER_PROPOSALS {
        string id PK
        string from_facility_id FK
        string to_facility_id FK
        string medicine_id FK
        int quantity
        float transit_time_hours
        float cost
        string status
        string batches_json
        string reasoning_json
    }
    PROCUREMENT_RECOMMENDATIONS {
        string id PK
        string facility_id FK
        string medicine_id FK
        int effective_inventory
        float reorder_point
        float safety_stock
        date recommended_order_date
        int recommended_qty
        string urgency
    }
    AUDIT_LOGS {
        int id PK
        datetime timestamp
        string actor
        string action
        string entity_type
        string entity_id
        string previous_status
        string new_status
        string details_json
    }

    FACILITIES ||--o{ INVENTORY_BATCHES : holds
    MEDICINES ||--o{ INVENTORY_BATCHES : classifies
    FACILITIES ||--o{ DAILY_CONSUMPTION : consumes
    MEDICINES ||--o{ DAILY_CONSUMPTION : tracked_in
    FACILITIES ||--o{ INCOMING_ORDERS : receives
    MEDICINES ||--o{ INCOMING_ORDERS : replenishes
    FACILITIES ||--o{ TRANSFER_PROPOSALS : ships_or_receives
    MEDICINES ||--o{ TRANSFER_PROPOSALS : transferred
    FACILITIES ||--o{ PROCUREMENT_RECOMMENDATIONS : orders_for
    MEDICINES ||--o{ PROCUREMENT_RECOMMENDATIONS : ordered
```

An additional `optimization_runs` table stores latest run timestamps and JSON diagnostics for infeasible shortage cases.

---

## 4. Implementation Mapping (Features → Files & Endpoints)

| Feature | Key Backend & Frontend Files | REST Endpoints |
| --- | --- | --- |
| **1. Predictive Stockout Intelligence** | [forecasting.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/forecasting.py), [risk_engine.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/risk_engine.py), [StockoutRiskPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/StockoutRiskPage.tsx), [RiskDetailDrawer.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/components/RiskDetailDrawer.tsx) | `GET /api/risk`, `GET /api/risk/{facility}/{medicine}`, `GET /api/summary` |
| **2. Expiry Intelligence (FEFO)** | [risk_engine.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/risk_engine.py), [ExpiryIntelligencePage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/ExpiryIntelligencePage.tsx) | `GET /api/expiry`, `GET /api/inventory` |
| **3. Smart Redistribution Optimizer** | [optimizer.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/optimizer.py), [policy.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/policy.py), [proposal_workflow.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/proposal_workflow.py), [RedistributionPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/RedistributionPage.tsx), [NetworkMap.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/components/NetworkMap.tsx) | `GET /api/proposals`, `POST /api/proposals/generate`, `POST /api/proposals/{id}/approve`, `POST /api/proposals/{id}/reject`, `POST /api/proposals/{id}/modify`, `GET /api/audit` |
| **4. Procurement Planning** | [procurement.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/procurement.py), [policy.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/policy.py), [ProcurementPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/ProcurementPage.tsx) | `GET /api/procurement` |
| **5. AI Decision Intelligence & NL Q&A** | [explainer.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/explainer.py), [nl_query.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/nl_query.py), [rate_limit.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/core/rate_limit.py), [AskAIPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/AskAIPage.tsx) | `GET /api/explain/risk/{facility}/{medicine}`, `GET /api/explain/proposal/{id}`, `POST /api/ask` |
| **Differentiator A: What-If Simulator** | [simulator.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/simulator.py), [SimulatorPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/SimulatorPage.tsx) | `POST /api/simulate` |
| **Differentiator B: 90-Day Simulated Backtest** | [backtest.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/backtest.py), [ImpactPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/ImpactPage.tsx) | `GET /api/backtest` |
| **Differentiator C: PDF Transfer Orders** | [pdf_generator.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/pdf_generator.py), [RedistributionPage.tsx](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/src/pages/RedistributionPage.tsx) | `GET /api/proposals/{id}/pdf` |
| **Platform / System / Scenarios** | [main.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/main.py), [routes.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/api/routes.py), [errors.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/core/errors.py), [scenario_service.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/scenario_service.py), [generator.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/data/generator.py) | `GET /api/health`, `GET /api/facilities`, `GET /api/medicines`, `GET /api/routes`, `GET /api/incoming-orders`, `GET /api/scenarios`, `POST /api/scenarios/{name}/load` |

### Core Feature Mechanics
1. **Forecasting & Risk ([forecasting.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/forecasting.py), [risk_engine.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/risk_engine.py)):**
   - Fits additive `ExponentialSmoothing(..., trend="add", damped_trend=True, seasonal="add", seasonal_periods=7)` for 30 days whenever `>= 14` non-constant history days exist; falls back cleanly to a 14-day moving average (`zero_baseline` when all-zero).
   - 80% bounds use `± 1.28155 * residual_std * horizon_scale`.
   - Risk score `0–100` weights time-to-stockout urgency (`60%`), 30-day shortage ratio (`40%`), WHO criticality weight (`0.70`–`1.00`), plus an `+8` point penalty when stockout happens sooner than `supplier_lead_time_days`.
2. **FEFO Expiry ([risk_engine.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/risk_engine.py)):**
   - Simulates day-by-day consumption strictly from earliest-expiring usable batches first (`Will-Expire`, `At-Risk`, `Watch`, `Safe`) and assigns actions (`return to supplier`, `discount/redirect`, `redistribute`, `use-first`).

---

## 5. Decision Logic: Transfer vs. Emergency Procurement

Implemented in [optimizer.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/optimizer.py) and [procurement.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/procurement.py):

1. **Per-Medicine Constrained MILP (`SCIP` / `CBC`):**
   - **Demand nodes:** facilities whose `days_of_cover` or 14-day + safety-stock requirement leaves a deficit.
   - **Supply nodes:** facilities holding stock above `horizon_demand (14d) + donor_safety_stock`, where `donor_safety_stock = max(z * sigma * sqrt(lead_time), min_days_by_tier * avg_daily)` (`5d` Tier 1, `4d` Tier 2, `3d` Tier 3).
   - **Hard Constraints:** Donor safety preservation, FEFO batch consumability (`days_to_expiry` minus transit and earlier destination batches > 0), `transit_days < days_of_cover_expected`, end-to-end `cold_chain_required` compatibility, directed `vehicle_capacity_units`, destination `storage_capacity`, and optional 2-hop relay routes (`+1.0h` cross-dock).
   - **Objective:** Minimizes `1000 * criticality_weight * unmet_demand + unit_cost * unrescued_expiry_wastage + transport_cost + fefo_age_tiebreaker`.
2. **Option Comparison (`_evaluate_decision_alternatives`):**
   - **Option 1 (Inter-Facility Transfer):** Selected when feasible network surplus covers `>= 95%` of the shortage faster than stockout.
   - **Option 3 (Combination):** Selected when transfers can partially bridge (`0 < qty < 95%`), pairing immediate transfer with expedited procurement for the remainder.
   - **Option 2 (Emergency Procurement Fallback):** Selected when zero feasible transfer paths exist (e.g., cold-chain gap, slow transit, zero donor surplus), recording explicit blocking reasons without crashing.
3. **Zero Double-Counting in Procurement:**
   - Statistical Reorder Point: `ROP = mean_daily * lead_time_days + z * effective_sigma * sqrt(lead_time_days)` using tier service levels (`99%` Tier 1, `95%` Tier 2, `90%` Tier 3).
   - `effective_inventory = on_hand + incoming_orders + planned_transfer_in - planned_transfer_out`.
   - Crucially, **only `Pending` and `Modified` transfer proposals** are included in `planned_transfer_in/out`; once a proposal is **`Approved`**, physical `InventoryBatch` quantities are immediately updated so transferred units are never counted twice. Rejecting a proposal drops its credit and re-escalates procurement urgency automatically.

---

## 6. How the AI Guardrail Works

Implemented in [explainer.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/explainer.py), [nl_query.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/services/nl_query.py), and [rate_limit.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/core/rate_limit.py):

1. **Structured Evidence Packets:** Both risk items and transfer proposals assemble a self-contained JSON packet containing forecasts, `trend_change_pct` vs prior 30-day average, `days_of_cover`, incoming orders, FEFO batch expiries, checked constraints, alternatives considered, and cost/inaction impact.
2. **Strict Schema Output:** Gemini (`google-genai`, `temperature=0.1`) receives ONLY the packet and must emit a structured `StructuredExplanationSchema` JSON response.
3. **Zero-Hallucination Numeric & Date Verification (`verify_numbers_against_packet`):**
   - Extracts all ISO dates (`YYYY-MM-DD`) and numeric tokens (after masking verbatim packet IDs like `PRP-0001`, dosages like `500mg`, and labels like `Option 1` / `Tier 2`) from every sentence returned by the LLM.
   - Verifies each number and date matches a number/date present in the evidence packet (within `1e-4` tolerance on rounded values).
   - **Automatic Fallback:** If ANY unverified number/date appears, or `GEMINI_API_KEY` is blank, or the API raises an exception, MediSync transparently switches to a pre-verified deterministic template (`guardrail_triggered: true` or `source: "deterministic_fallback"`).
4. **Safe Natural-Language Querying (`POST /api/ask`):** Never asks the LLM to write SQL. Instead, the LLM (or deterministic parser offline) populates a strict Pydantic `NLQueryFilter` (`domain`, `facility_id`, `medicine_id`, `category_contains`, `max_days_of_cover`, etc.), queries in-memory engine outputs safely in Python, and passes the synthesized answer through `verify_numbers_against_packet`.
5. **Sliding-Window Rate Limiter:** `/api/explain/*` and `/api/ask` enforce configurable per-IP limits (`LLM_RATE_LIMIT_REQUESTS` / `LLM_RATE_LIMIT_WINDOW_SECONDS`), emitting `X-RateLimit-*` headers and structured `429 RATE_LIMIT_EXCEEDED` + `Retry-After` responses when exceeded.

---

## 7. Assumptions & Limitations

- **Synthetic Demand & Initial Balances:** Facility profiles (`full_network` Pune District network & `demo_canonical`), 365-day consumption histories, batch expiries, and road routes are generated deterministically (`seed=42`, reference date `2026-12-10`) to simulate realistic crisis scenarios without PHI.
- **Unit-Level Volume Abstraction:** Facility `storage_capacity` and route `vehicle_capacity_units` operate in inventory units (`unit_volume = 1.0` default) rather than three-dimensional pallet/cold-box bin packing.
- **Per-Medicine Decomposition:** The OR-Tools MILP optimizes each medicine sequentially while decrementing shared edge `vehicle_headroom` and destination `storage_headroom` sorted by criticality tier rather than solving one global multi-commodity network program.
- **Single-Process Persistence & Caches:** SQLite (`medisync.db`), `_FORECAST_CACHE`, `_EXPLANATION_CACHE`, `_BACKTEST_CACHE`, and the sliding-window rate limiter assume a single worker process (`--workers 1`) in containerized deployments unless backed by external Postgres/Redis.
- **Backtest Simulation:** The 90-day impact comparison replays the trailing 90 days of generated demand starting from deterministically seeded day-0 hub-surplus/near-expiry inventory; all backtest metrics carry `is_simulated: true` and an explicit UI disclosure banner.

---

## 8. Environment Variables & Deployment

### Environment Variables ([.env.example](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/.env.example))

| Variable | Default | Description |
| --- | --- | --- |
| `APP_NAME` | `MediSync` | Service display name |
| `APP_VERSION` | `0.1.0` | API / health version string |
| `APP_ENV` | `development` | Environment label (`development` / `production`) |
| `SIMULATION_SEED` | `42` | Deterministic seed for scenario generation |
| `DEFAULT_SCENARIO` | `full_network` | Auto-seeded scenario on first boot (`full_network` or `demo_canonical`) |
| `DATABASE_URL` | `sqlite:///.../backend/medisync.db` | SQLAlchemy database URL |
| `GEMINI_API_KEY` | *(empty)* | Optional Gemini API key; offline deterministic fallback runs cleanly when blank |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model ID for explanations and `/api/ask` |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000` | Comma-separated origins (or `*`) allowed by `CORSMiddleware` |
| `CORS_ALLOW_CREDENTIALS` | `false` | Automatically forced `false` if `*` is in `CORS_ORIGINS` |
| `LLM_RATE_LIMIT_ENABLED` | `true` | Enable sliding-window rate limit on `/api/explain/*` & `/api/ask` |
| `LLM_RATE_LIMIT_REQUESTS` | `30` | Max AI requests allowed per window per client IP |
| `LLM_RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding rate-limit window duration in seconds |

### Production Build & First-Boot Auto-Seeding
- **Single Deployable Server:** [main.py](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/backend/app/main.py) initializes SQLite tables and runs `bootstrap_default_scenario(db)` during FastAPI startup (`lifespan`), registering both `demo_canonical` and `full_network` and loading `DEFAULT_SCENARIO` automatically on first boot. When [frontend/dist](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/frontend/dist) exists, FastAPI serves `/assets/*` and the React SPA at `/` (while keeping `/api/*` returning canonical JSON errors).
- **Multi-Stage Container ([Dockerfile](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/Dockerfile)):** Stage 1 (`node:20-slim`) builds `frontend/dist`; Stage 2 (`python:3.11-slim`) installs [requirements.txt](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/requirements.txt), runs as non-root `appuser`, honors `${PORT:-8000}`, and includes a `/api/health` check.

### One-Click Deploy: Render
A ready-to-use Blueprint is provided in [render.yaml](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/render.yaml):
1. Push this repository to GitHub/GitLab.
2. In Render Dashboard, select **New → Blueprint**, point to the repo (Render detects [render.yaml](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/render.yaml)), optionally set `GEMINI_API_KEY` (leave blank for offline mode), and click **Apply**.
3. Render builds the multi-stage Docker image and monitors `/api/health`.

### One-Command Deploy: Google Cloud Run
```bash
gcloud run deploy medisync \
  --source . \
  --platform managed \
  --region asia-south1 \
  --allow-unauthenticated \
  --port 8080 \
  --memory 1Gi \
  --set-env-vars "APP_ENV=production,DEFAULT_SCENARIO=full_network,CORS_ORIGINS=*,LLM_RATE_LIMIT_REQUESTS=30"
```
*(Optionally add `--set-secrets="GEMINI_API_KEY=..."` or append `GEMINI_API_KEY=...` to enable live Gemini narratives.)*

---

## 9. How to Run Locally & Run Tests

### Option A — Single Production Unit (FastAPI + Built Vite SPA on Port 8000)
```powershell
# 1. Install Python & Node dependencies and build frontend bundle
pip install -r requirements.txt
Set-Location frontend; npm install; npm run build; Set-Location ..

# 2. Launch FastAPI (auto-seeds SQLite on first boot)
uvicorn app.main:app --app-dir backend --reload --port 8000
```
Open `http://127.0.0.1:8000` (API Swagger docs: `http://127.0.0.1:8000/docs`, Health: `http://127.0.0.1:8000/api/health`).

### Option B — Local Development Mode (Vite HMR + API Proxy on Port 5173)
```powershell
# Terminal 1: FastAPI backend
uvicorn app.main:app --app-dir backend --reload --port 8000

# Terminal 2: Vite dev server (proxies /api -> http://127.0.0.1:8000)
Set-Location frontend; npm run dev
```
Open `http://127.0.0.1:5173`.

### Running Tests
```powershell
# Run full backend pytest suite (Phases 1-7)
pytest -v

# Typecheck & verify production frontend build
Set-Location frontend; npx tsc -b; npm run build; Set-Location ..
```

---

## 10. Screenshots & Walkthrough

Follow the timed presenter walkthrough in [docs/DEMO_SCRIPT.md](file:///C:/Users/a_ven/.gemini/antigravity/scratch/medisync/docs/DEMO_SCRIPT.md).

| View | Screenshot Placeholder |
| --- | --- |
| Command Center & Transfer Map | `![Command Center Screenshot](docs/screenshots/command-center.png)` |
| Stockout Risk & Forecast Drawer | `![Stockout Risk Drawer Screenshot](docs/screenshots/stockout-drawer.png)` |
| Expiry Intelligence & Value-at-Risk | `![Expiry Intelligence Screenshot](docs/screenshots/expiry-intelligence.png)` |
| Redistribution Proposals & Why-This-Plan | `![Redistribution Screenshot](docs/screenshots/redistribution.png)` |
| Procurement Schedule (Zero Double Count) | `![Procurement Screenshot](docs/screenshots/procurement.png)` |
| Ask AI Grounded Q&A | `![Ask AI Screenshot](docs/screenshots/ask-ai.png)` |
| What-If Stress Simulator | `![Simulator Screenshot](docs/screenshots/simulator.png)` |
| 90-Day Impact Backtest | `![Impact Backtest Screenshot](docs/screenshots/impact-backtest.png)` |

---

## 11. Evaluation Notes

- **Implemented Scope (Phases 1–7):** Deterministic scenario seeding (`demo_canonical` A/B/C & `full_network` 8-facility district), Holt-Winters 30-day forecasting (`80%` PIs) + FEFO expiry classification, OR-Tools MILP redistribution (cold chain, donor safety, transit time, capacities, multi-donor, 2-hop relay), statistical ROP procurement without double counting, Gemini evidence-packet explainer + numeric guardrail + rate-limited `/api/ask`, React/TS/Tailwind UI (Command Center map, Sortable Risk Table + Forecast Drawer, Expiry Intelligence, Redistribution + PDF Orders + Audit Log, Procurement, Ask AI, Simulator, Impact), multi-stage Docker/Render/Cloud Run deployment support, and Phase 7 hardening (`/api/health`, strict validation, uniform JSON error envelope, configurable CORS, LLM rate limiting).
- **Automated Verification (`pytest -v`):** **24 tests passing across all 7 phases** (`test_phase1_data.py`, `test_phase2_intelligence.py`, `test_phase3_optimization.py`, `test_phase4_ai.py`, `test_phase6_differentiators.py`, `test_phase7_hardening.py`), alongside clean `tsc -b && vite build`.
- **90-Day Simulated Backtest Results (`full_network`, `2026-09-12` to `2026-12-10`, `is_simulated=true`):**
  - **Stockout-Days:** `1,524` (Reactive Baseline) → `23` (MediSync) — **`1,501` days prevented (`98.5%` reduction)**
  - **Unmet Units:** `11,974.37` → `75.66` — **`11,898.71` units prevented (`99.4%` reduction)**
  - **Expired Units:** `8,406.91` → `1,360.50` — **`7,046.41` units saved (`83.8%` reduction)**
  - **Expired Value Lost:** `INR 221,448.04` → `INR 50,873.03` — **`INR 170,575.01` saved (`77.0%` reduction)**

---

## 12. Transparency Audit (Simulated, Mocked & Simplified Components)

- **Supply-Chain Dataset:** All facilities, geo-coordinates, 365-day consumption time series, batches, incoming orders, and transport lanes are deterministically generated synthetic data (`seed=42`) rather than live hospital ERP/eVIN feeds.
- **90-Day Historical Backtest:** Evaluated by replaying simulated daily consumption rather than clinical outcome logs; tagged `is_simulated: true` in both API JSON and the Impact UI banner.
- **LLM Integration & Tests:** Works 100% offline via deterministic template fallback (`GEMINI_API_KEY=""`); automated CI tests (`test_phase4_ai.py`) use a mocked `LLMJsonCaller` (`set_llm_caller`) so offline tests verify prompt contracts and numeric guardrails deterministically without live Gemini network calls.
- **Capacity & Routing Granularity:** Transport lanes use synthetic road-distance estimates (`1.25x` haversine distance, fixed average speed) and scalar unit counts (`unit_volume = 1.0`), without live traffic feeds or custom packaging dimensions.
- **PDF & Single-Node Auth:** PDF dispatch orders generate real ReportLab documents containing a manual officer signature block and latest actor/timestamp rather than cryptographic PKI digital signatures; rate limiting and caches are in-memory for single-instance hosting.
