# MediSync — 2-Minute Live Demo Script

**Total Duration:** ~2 minutes (`0:00` – `2:00`)  
**Setup:** Server running at `http://127.0.0.1:8000` (with built frontend + seeded SQLite database). Ensure browser window is open to the **Command Center** tab.

---

## `0:00 – 0:20` | The Problem & Command Center Overview
- **Action:** Point to the top KPI cards and the interactive network map on **Command Center**.
- **Narration:**
  > "Last-mile clinics face two simultaneous failures: **stockouts** of life-saving medicines and **silent expiry wastage** elsewhere in the same district. MediSync turns inventory, batch expiry, and daily consumption data into a closed loop: **Predict → Decide → Explain → Approve**."
- **Action:** Click the **Scenario Switcher** dropdown in the top header and switch from `full_network` (8 Pune District facilities, 15 medicines) to **`demo_canonical`** (`Facilities A/B/C & Medicines X/Y/Z`), OR click **"Run demo walkthrough"** in the header to follow the guided A/B/C story.

---

## `0:20 – 0:50` | Canonical Story: Predicting Stockout & Expiry Before Crisis (Features 1 & 2)
- **Action:** Point out Facility `A` glowing **Critical** on the network map and click **`Facility A (District Clinic) — Medicine X`** in **"Top Critical Stockout Risks"** (or jump there via Step 2 of the Walkthrough Modal) to open the drill-down drawer.
- **Narration:**
  > "Facility A only has **5 units** of Medicine X left. Our `statsmodels` Holt-Winters forecast projects ~1.25 units/day with 80% confidence bands, so **A stocks out in 4.1 days**—faster than the 10-day supplier lead time.
  > Meanwhile, Facility B holds **100 units** of X, including batch `CAN-X-B-01` expiring in **18 days**, which B cannot finish before expiry."
- **Action:** Switch briefly to **Expiry Intelligence** (or highlight the **AI Decision Brief** card inside the drawer).
- **Narration:**
  > "Every number in the AI explanation comes strictly from an audited evidence packet—our numerical guardrail verifies every figure and date, falling back deterministically if an LLM invents a number or is offline."

---

## `0:50 – 1:25` | OR-Tools Optimization, Human Approval & PDF Order (Features 3, 4 & 5)
- **Action:** Navigate to the **Redistribution** tab. Locate the pending proposal transferring **`B → A` for Medicine X** (19 units from near-expiry batch `CAN-X-B-01`). Click **"Show 'Why this plan' & alternatives"**.
- **Narration:**
  > "OR-Tools compares three options—transfer, emergency supplier procurement, and hybrid—and selects inter-facility transfer because transit takes ~1.2 hours while donor B stays well above its safety stock. Near-expiry batch `CAN-X-B-01` is picked first via FEFO."
- **Action:** Click **"Approve Transfer"**. Notice the live status update to **Approved**, the physical inventory update, and the new **"Download Order PDF"** button (click briefly or note the generated ReportLab dispatch slip + Audit Log tab).
- **Action (Optional Quick Mention):** Click **Procurement** tab (or **Ask AI** chip *"Which facilities may run out of antibiotics this week?"*) to show procurement automatically nets out approved/planned transfers with **zero double counting**.

---

## `1:25 – 1:45` | What-If Stress Simulator (Differentiator 1)
- **Action:** Switch the header scenario back to `full_network` (optional, or stay in `demo_canonical`), then click the **Simulator** tab.
- **Action:** Drag **Global Demand Multiplier** to **`1.5x`**, **Supplier Delay** to **`+5 days`** (or toggle a facility outage / click the **"Monsoon Surge"** preset), and click **Run What-If Simulation**.
- **Narration:**
  > "What happens during a dengue/monsoon surge or a hub outage? Without touching our saved database, MediSync re-runs forecasting, risk scoring, OR-Tools routing, and procurement on an isolated clone—immediately showing before-and-after risk shifts and new transfer/infeasibility alerts."

---

## `1:45 – 2:00` | 90-Day Simulated Impact Backtest (Differentiator 2 & Close)
- **Action:** Click the **Impact** tab. Point to the explicit **Simulated 90-Day Historical Backtest** disclosure banner, the % reduction KPI cards, and the dual Recharts cumulative unmet demand / expiry loss charts.
- **Narration:**
  > "To quantify value, our 90-day simulated replay compares a reactive reorder-only baseline against MediSync's predictive transfers—cutting stockout-days and unmet demand by over **98%** and expired stock wastage by **>75%** on simulated district demand. Thank you!"
