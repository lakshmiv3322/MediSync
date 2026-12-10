"""Phase 2 tests: forecasting bounds, stockout prediction, FEFO expiry, and REST APIs."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.core.database import create_engine_for_url, get_db, init_db
from app.data.generator import DEFAULT_REFERENCE_DATE
from app.models.db_models import Facility, InventoryBatch, Medicine
from app.services.forecasting import DemandForecast, ForecastPoint, forecast_demand_series
from app.services.risk_engine import analyze_batches_fefo, clear_forecast_cache


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Provide an isolated TestClient with fresh SQLite DB and cleared forecast cache."""
    clear_forecast_cache()
    db_file = tmp_path / "test_phase2.db"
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

    clear_forecast_cache()
    test_engine.dispose()


def test_forecasting_returns_sane_bounds_and_handles_short_history() -> None:
    """Verify Holt-Winters 80% bounds on full history and safe fallback on short series."""
    # Weekly pattern over 60 days
    weekly_pattern = [12.0, 11.0, 10.5, 10.0, 11.5, 9.0, 6.0]
    history = (weekly_pattern * 9)[:60]
    fc = forecast_demand_series(
        facility_id="FAC-TEST",
        medicine_id="MED-TEST",
        historical_quantities=history,
        reference_date=DEFAULT_REFERENCE_DATE,
    )

    assert fc.method == "holt_winters"
    assert len(fc.points) == 30
    assert fc.avg_daily_forecast > 0.0
    for pt in fc.points:
        assert 0.0 <= pt.lower_80 <= pt.mean <= pt.upper_80
        assert pt.upper_80 < 30.0

    # Short history (< 14 days) must safely fall back to moving_average
    short_fc = forecast_demand_series(
        facility_id="FAC-SHORT",
        medicine_id="MED-SHORT",
        historical_quantities=[4.0, 5.0, 6.0, 5.0, 4.0],
        reference_date=DEFAULT_REFERENCE_DATE,
    )
    assert short_fc.method == "moving_average"
    assert len(short_fc.points) == 30
    assert 4.0 <= short_fc.avg_daily_forecast <= 5.5
    for pt in short_fc.points:
        assert 0.0 <= pt.lower_80 <= pt.mean <= pt.upper_80

    # Zero-only baseline
    zero_fc = forecast_demand_series(
        facility_id="FAC-ZERO",
        medicine_id="MED-ZERO",
        historical_quantities=[0.0] * 30,
        reference_date=DEFAULT_REFERENCE_DATE,
    )
    assert zero_fc.method == "zero_baseline"
    assert zero_fc.forecast_30d_total == 0.0


def test_expiry_classification_covers_all_statuses_and_actions() -> None:
    """Verify FEFO batch simulation classifies Safe, Watch, At-Risk, and Will-Expire."""
    ref = DEFAULT_REFERENCE_DATE
    fac = Facility(
        id="F1",
        name="Test Clinic",
        facility_type="phc",
        region="Pune",
        latitude=18.5,
        longitude=73.8,
        storage_capacity=1000,
        cold_chain_capable=True,
    )
    med = Medicine(
        id="M1",
        name="Test Med",
        category="Essential",
        criticality_tier=1,
        criticality_weight=3.0,
        unit_cost=100.0,
        unit_volume=1.0,
        cold_chain_required=False,
        shelf_life_days=365,
        supplier_lead_time_days=10,
    )
    fc = DemandForecast(
        facility_id="F1",
        medicine_id="M1",
        method="moving_average",
        residual_std=0.2,
        avg_daily_forecast=2.0,
        forecast_30d_total=60.0,
        points=[
            ForecastPoint(
                forecast_date=ref + timedelta(days=d),
                day_index=d,
                mean=2.0,
                lower_80=1.7,
                upper_80=2.3,
            )
            for d in range(1, 31)
        ],
    )

    batches = [
        # 1) Will-Expire: 20 units expiring in 5 days -> 10 consumed, 10 wasted -> Will-Expire
        InventoryBatch(
            batch_id="B-WILL",
            facility_id="F1",
            medicine_id="M1",
            quantity=20,
            expiry_date=ref + timedelta(days=5),
            received_date=ref - timedelta(days=300),
        ),
        # 2) At-Risk: 50 units expiring in 20 days -> consumes 2*15=30 in days 6..20 -> 20 wasted
        InventoryBatch(
            batch_id="B-RISK",
            facility_id="F1",
            medicine_id="M1",
            quantity=50,
            expiry_date=ref + timedelta(days=20),
            received_date=ref - timedelta(days=250),
        ),
        # 3) Watch: 20 units expiring in 35 days -> consumes 2*10=20 in days 21..30 -> 0 wasted
        InventoryBatch(
            batch_id="B-WATCH",
            facility_id="F1",
            medicine_id="M1",
            quantity=20,
            expiry_date=ref + timedelta(days=35),
            received_date=ref - timedelta(days=200),
        ),
        # 4) Safe: 30 units expiring in 180 days -> 0 wasted
        InventoryBatch(
            batch_id="B-SAFE",
            facility_id="F1",
            medicine_id="M1",
            quantity=30,
            expiry_date=ref + timedelta(days=180),
            received_date=ref - timedelta(days=20),
        ),
    ]

    assessed = {
        item.batch_id: item
        for item in analyze_batches_fefo(fac, med, batches, fc, ref)
    }

    assert assessed["B-WILL"].classification == "Will-Expire"
    assert assessed["B-WILL"].projected_wastage_units == 10.0
    assert assessed["B-WILL"].value_at_risk == 1000.0
    assert assessed["B-WILL"].recommended_action == "discount/redirect"

    assert assessed["B-RISK"].classification == "At-Risk"
    assert assessed["B-RISK"].projected_wastage_units == 20.0
    assert assessed["B-RISK"].recommended_action == "redistribute"

    assert assessed["B-WATCH"].classification == "Watch"
    assert assessed["B-WATCH"].projected_wastage_units == 0.0
    assert assessed["B-WATCH"].recommended_action == "use-first"

    assert assessed["B-SAFE"].classification == "Safe"
    assert assessed["B-SAFE"].projected_wastage_units == 0.0
    assert assessed["B-SAFE"].recommended_action == "use-first"


def test_canonical_scenario_risk_and_expiry_endpoints(api_client: TestClient) -> None:
    """Verify canonical scenario flags A/X Critical (~4 days) and B near-expiry X At-Risk."""
    load_resp = api_client.post("/api/scenarios/demo_canonical/load")
    assert load_resp.status_code == 200

    # Check GET /api/risk filterable by facility, medicine, level
    ax_risk_resp = api_client.get(
        "/api/risk", params={"facility": "A", "medicine": "X", "level": "Critical"}
    )
    assert ax_risk_resp.status_code == 200
    ax_list = ax_risk_resp.json()
    assert len(ax_list) == 1
    ax = ax_list[0]
    assert ax["risk_level"] == "Critical"
    assert ax["risk_score"] >= 70.0
    assert 3.5 <= ax["days_of_cover_expected"] <= 4.5
    assert ax["days_of_cover_pessimistic"] <= ax["days_of_cover_expected"] <= ax["days_of_cover_optimistic"]
    assert ax["predicted_stockout_date"] is not None
    assert ax["stockout_date_earliest"] <= ax["predicted_stockout_date"] <= ax["stockout_date_latest"]
    assert ax["units_short_30d"] > 25.0
    assert ax["transfer_recommended_over_procure"] is True

    # Check drill-down endpoint GET /api/risk/{facility}/{medicine}
    detail_resp = api_client.get("/api/risk/A/X")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["risk"]["facility_id"] == "A"
    assert detail["risk"]["medicine_id"] == "X"
    assert len(detail["history_30d"]) == 30
    assert len(detail["forecast_series"]) == 30
    assert len(detail["depletion_curve"]) == 30
    assert detail["depletion_curve"][0]["opening_stock"] == 5.0
    assert detail["depletion_curve"][-1]["closing_stock_expected"] == 0.0

    # Check Facility B near-expiry Medicine X is flagged At-Risk
    bx_expiry_resp = api_client.get("/api/expiry", params={"facility": "B", "medicine": "X"})
    assert bx_expiry_resp.status_code == 200
    bx_batches = {b["batch_id"]: b for b in bx_expiry_resp.json()}
    assert bx_batches["CAN-X-B-01"]["classification"] == "At-Risk"
    assert bx_batches["CAN-X-B-01"]["projected_wastage_units"] > 10.0
    assert bx_batches["CAN-X-B-01"]["value_at_risk"] > 400.0
    assert bx_batches["CAN-X-B-01"]["recommended_action"] == "redistribute"
    assert bx_batches["CAN-X-B-02"]["classification"] == "Safe"

    # Check KPI summary endpoint
    summary_resp = api_client.get("/api/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["active_scenario"] == "demo_canonical"
    assert summary["critical_stockouts"] >= 1
    assert summary["units_at_risk"] > 15.0
    assert summary["value_of_expiring_stock"] > 500.0
    assert summary["at_risk_batches_count"] >= 2

    # Invalid filter / missing entity checks
    assert api_client.get("/api/risk", params={"level": "Unknown"}).status_code == 400
    assert api_client.get("/api/expiry", params={"classification": "Bad"}).status_code == 400
    assert api_client.get("/api/risk/MISSING/X").status_code == 404


def test_full_network_intelligence_endpoints(api_client: TestClient) -> None:
    """Verify full_network risk, expiry, and KPI summary endpoints return coherent figures."""
    summary_resp = api_client.get("/api/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["active_scenario"] == "full_network"
    assert summary["total_facilities"] == 8
    assert summary["total_medicines"] == 15
    assert summary["critical_stockouts"] >= 8
    assert summary["units_at_risk"] > 100.0
    assert summary["value_of_expiring_stock"] > 5000.0
    assert len(summary["top_critical_risks"]) == 5
    assert len(summary["top_expiry_risks"]) >= 5

    critical_risks = api_client.get("/api/risk", params={"level": "Critical"}).json()
    assert len(critical_risks) == summary["critical_stockouts"]
    assert all(r["risk_level"] == "Critical" for r in critical_risks)

    at_risk_expiry = api_client.get("/api/expiry", params={"classification": "At-Risk"}).json()
    assert len(at_risk_expiry) == summary["at_risk_batches_count"]
    assert all(e["classification"] == "At-Risk" for e in at_risk_expiry)
