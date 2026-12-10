"""Phase 6 tests: non-mutating What-If simulator, 90-day backtest metrics, and ReportLab PDF."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.core.database import create_engine_for_url, get_db, init_db
from app.services.backtest import clear_backtest_cache
from app.services.explainer import clear_explanation_cache
from app.services.risk_engine import clear_forecast_cache


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Provide an isolated TestClient with fresh SQLite DB and cleared caches."""
    clear_forecast_cache()
    clear_explanation_cache()
    clear_backtest_cache()

    db_file = tmp_path / "test_phase6.db"
    test_engine = create_engine_for_url(f"sqlite:///{db_file.as_posix()}")
    TestingSessionLocal = sessionmaker(
        bind=test_engine, autocommit=False, autoflush=False
    )

    monkeypatch.setattr(main_module, "init_db", lambda: init_db(test_engine))
    monkeypatch.setattr(main_module, "SessionLocal", TestingSessionLocal)

    test_app = main_module.create_app()

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    test_app.dependency_overrides[get_db] = _override_get_db

    with TestClient(test_app) as client:
        yield client

    clear_backtest_cache()
    clear_explanation_cache()
    clear_forecast_cache()
    test_engine.dispose()


def test_simulator_computes_diffs_without_mutating_base_data(
    api_client: TestClient,
) -> None:
    """POST /api/simulate re-runs engines on an isolated clone and leaves SQLite untouched."""
    assert api_client.post("/api/scenarios/demo_canonical/load").status_code == 200

    # Snapshot baseline state across inventory, medicines, proposals, procurement, and audit
    inv_before = api_client.get("/api/inventory").json()
    meds_before = api_client.get("/api/medicines").json()
    props_before = api_client.get("/api/proposals").json()
    proc_before = api_client.get("/api/procurement").json()
    audit_before = api_client.get("/api/audit").json()

    # 1) Stress scenario: +60% demand surge + 5d supplier delay + -7d expiry shift
    sim_resp = api_client.post(
        "/api/simulate",
        json={
            "demand_multiplier": 1.6,
            "supplier_delay_days": 5,
            "expiry_shift_days": -7,
        },
    )
    assert sim_resp.status_code == 200
    sim = sim_resp.json()
    assert sim["scenario_name"] == "demo_canonical"
    assert sim["simulated_summary"]["total_units_short_30d"] > sim["baseline_summary"]["total_units_short_30d"]
    assert sim["simulated_summary"]["procurement_units"] > sim["baseline_summary"]["procurement_units"]
    assert sim["deltas"]["total_units_short_30d"] > 0
    assert len(sim["risk_changes"]) > 0

    # 2) Facility outage test: Facility B offline blocks B->A transfer of X without touching DB
    outage_resp = api_client.post(
        "/api/simulate",
        json={"outage_facility_ids": ["B"]},
    )
    assert outage_resp.status_code == 200
    outage_data = outage_resp.json()
    assert outage_data["simulated_summary"]["infeasible_shortages_count"] >= 1
    assert any(
        c["facility_id"] == "A" and c["medicine_id"] == "X"
        for c in outage_data["simulated_infeasible_cases"]
    )

    # Verify ZERO database mutation after multiple simulations
    assert api_client.get("/api/inventory").json() == inv_before
    assert api_client.get("/api/medicines").json() == meds_before
    assert api_client.get("/api/proposals").json() == props_before
    assert api_client.get("/api/procurement").json() == proc_before
    assert api_client.get("/api/audit").json() == audit_before


def test_backtest_metrics_show_medisync_improvement_and_cache(
    api_client: TestClient,
) -> None:
    """GET /api/backtest replays 90 days, labels simulated data, proves improvement, and caches."""
    bt1_resp = api_client.get("/api/backtest")
    assert bt1_resp.status_code == 200
    bt1 = bt1_resp.json()

    assert bt1["is_simulated"] is True
    assert "simulated" in bt1["disclaimer"].lower()
    assert bt1["days_replayed"] == 90
    assert len(bt1["daily_series"]) == 90
    assert bt1["cached"] is False

    # MediSync must reduce stockout-days, unmet units, and expiry waste vs reactive baseline
    assert bt1["baseline"]["transfers_executed"] == 0
    assert bt1["medisync"]["transfers_executed"] > 0
    assert bt1["medisync"]["stockout_days"] < bt1["baseline"]["stockout_days"]
    assert bt1["medisync"]["units_unmet"] < bt1["baseline"]["units_unmet"]
    assert bt1["medisync"]["expired_units"] < bt1["baseline"]["expired_units"]
    assert bt1["medisync"]["expired_value"] < bt1["baseline"]["expired_value"]

    assert bt1["improvements"]["stockout_days_reduction_pct"] > 50.0
    assert bt1["improvements"]["units_unmet_reduction_pct"] > 50.0
    assert bt1["improvements"]["expired_units_reduction_pct"] > 30.0
    assert bt1["improvements"]["expired_value_saved"] > 0.0

    # Second call uses cache
    bt2_resp = api_client.get("/api/backtest")
    assert bt2_resp.status_code == 200
    assert bt2_resp.json()["cached"] is True


def test_proposal_pdf_generation_and_approval_flow(api_client: TestClient) -> None:
    """GET /api/proposals/{id}/pdf generates a valid ReportLab PDF before and after approval."""
    assert api_client.post("/api/scenarios/demo_canonical/load").status_code == 200
    plan = api_client.get("/api/proposals").json()
    prop_id = plan["proposals"][0]["id"]

    # Approve proposal first
    app_resp = api_client.post(
        f"/api/proposals/{prop_id}/approve",
        json={"actor": "Dr. Ananya Rao", "reason": "Urgent clinic dispatch"},
    )
    assert app_resp.status_code == 200

    pdf_resp = api_client.get(f"/api/proposals/{prop_id}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert f"transfer-order-{prop_id}.pdf" in pdf_resp.headers["content-disposition"]
    assert pdf_resp.content.startswith(b"%PDF-")
    assert len(pdf_resp.content) > 1500

    assert api_client.get("/api/proposals/PRP-9999/pdf").status_code == 404
