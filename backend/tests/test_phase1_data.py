"""Phase 1 tests: deterministic generation, canonical scenario values, and REST API."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.core.database import create_engine_for_url, get_db, init_db
from app.data.generator import (
    DEFAULT_REFERENCE_DATE,
    DEFAULT_SEED,
    HISTORY_DAYS,
    generate_demo_canonical,
    generate_full_network,
)


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Provide a FastAPI TestClient backed by an isolated temporary SQLite database."""
    db_file = tmp_path / "test_medisync.db"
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

    test_engine.dispose()


def test_generators_are_deterministic() -> None:
    """Running generators twice with seed=42 produces byte-for-byte identical outputs."""
    can_1 = generate_demo_canonical(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE)
    can_2 = generate_demo_canonical(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE)
    assert can_1 == can_2

    full_1 = generate_full_network(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE)
    full_2 = generate_full_network(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE)
    assert full_1 == full_2


def test_full_network_structure_and_supply_dynamics() -> None:
    """Verify full_network satisfies all facility, medicine, seasonality, and batch specs."""
    dataset = generate_full_network(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE)

    assert len(dataset.facilities) == 8
    facility_types = {f["facility_type"] for f in dataset.facilities}
    assert facility_types == {"district_hospital", "medical_store", "chc", "phc"}
    assert any(not f["cold_chain_capable"] for f in dataset.facilities)
    assert all(18.0 <= f["latitude"] <= 19.5 for f in dataset.facilities)
    assert all(73.0 <= f["longitude"] <= 75.0 for f in dataset.facilities)

    assert len(dataset.medicines) == 15
    assert {m["criticality_tier"] for m in dataset.medicines} == {1, 2, 3}
    assert any(m["cold_chain_required"] for m in dataset.medicines)

    # 8 facilities * 15 medicines * 365 days = 43,800 rows
    assert len(dataset.daily_consumption) == 8 * 15 * HISTORY_DAYS

    # Verify monsoon surge (July-August vs April-May) on ORS at FAC-01
    ors_fac1 = [
        r for r in dataset.daily_consumption
        if r["facility_id"] == "FAC-01" and r["medicine_id"] == "MED-08"
    ]
    monsoon_vals = [r["quantity"] for r in ors_fac1 if r["consumption_date"].month in (7, 8)]
    pre_monsoon_vals = [r["quantity"] for r in ors_fac1 if r["consumption_date"].month in (4, 5)]
    assert sum(monsoon_vals) / len(monsoon_vals) > sum(pre_monsoon_vals) / len(pre_monsoon_vals)

    # Verify weekday pattern (Monday > Sunday) on routine medicine at FAC-01
    para_fac1 = [
        r for r in dataset.daily_consumption
        if r["facility_id"] == "FAC-01" and r["medicine_id"] == "MED-12"
    ]
    mon_vals = [r["quantity"] for r in para_fac1 if r["consumption_date"].weekday() == 0]
    sun_vals = [r["quantity"] for r in para_fac1 if r["consumption_date"].weekday() == 6]
    assert sum(mon_vals) / len(mon_vals) > sum(sun_vals) / len(sun_vals)

    # Verify near-expiry batches and incoming orders & full route matrix exist
    near_cutoff = DEFAULT_REFERENCE_DATE + timedelta(days=30)
    near_batches = [b for b in dataset.inventory_batches if b["expiry_date"] <= near_cutoff]
    assert len(near_batches) >= 8
    assert len(dataset.incoming_orders) >= 5
    assert len(dataset.transport_routes) == 8 * 7


def test_canonical_scenario_matches_problem_statement() -> None:
    """Verify canonical demo exact stock matrix, ~4-day depletion at A, and B near-expiry."""
    dataset = generate_demo_canonical(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE)

    assert len(dataset.facilities) == 3
    assert len(dataset.medicines) == 3

    stock_matrix: dict[tuple[str, str], int] = defaultdict(int)
    for batch in dataset.inventory_batches:
        stock_matrix[(batch["medicine_id"], batch["facility_id"])] += batch["quantity"]

    expected_matrix = {
        ("X", "A"): 5,
        ("X", "B"): 100,
        ("X", "C"): 20,
        ("Y", "A"): 80,
        ("Y", "B"): 10,
        ("Y", "C"): 15,
        ("Z", "A"): 20,
        ("Z", "B"): 15,
        ("Z", "C"): 120,
    }
    for key, expected_qty in expected_matrix.items():
        assert stock_matrix[key] == expected_qty

    # Check A runs out of X in ~4 days (trailing 30-day demand rate ~1.25/day)
    a_x_records = [
        r for r in dataset.daily_consumption
        if r["facility_id"] == "A" and r["medicine_id"] == "X"
    ]
    a_x_records.sort(key=lambda r: r["consumption_date"])
    trailing_30_avg = sum(r["quantity"] for r in a_x_records[-30:]) / 30.0
    days_of_cover = stock_matrix[("X", "A")] / trailing_30_avg
    assert 3.5 <= days_of_cover <= 4.5

    # Check B holds near-expiry batch of X that exceeds its own consumption before expiry
    b_x_batches = sorted(
        [
            b for b in dataset.inventory_batches
            if b["facility_id"] == "B" and b["medicine_id"] == "X"
        ],
        key=lambda b: b["expiry_date"],
    )
    assert len(b_x_batches) == 2
    earliest_batch = b_x_batches[0]
    days_to_expiry = (earliest_batch["expiry_date"] - DEFAULT_REFERENCE_DATE).days
    assert days_to_expiry <= 25

    b_x_records = [
        r for r in dataset.daily_consumption
        if r["facility_id"] == "B" and r["medicine_id"] == "X"
    ]
    b_x_avg = sum(r["quantity"] for r in b_x_records[-30:]) / 30.0
    assert earliest_batch["quantity"] > b_x_avg * days_to_expiry


def test_api_endpoints_and_scenario_switching(api_client: TestClient) -> None:
    """Verify REST endpoints, SQLite persistence, and switching scenarios via POST."""
    health = api_client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["active_scenario"] == "full_network"

    facilities = api_client.get("/api/facilities")
    assert facilities.status_code == 200
    assert len(facilities.json()) == 8

    medicines = api_client.get("/api/medicines")
    assert medicines.status_code == 200
    assert len(medicines.json()) == 15

    inventory = api_client.get("/api/inventory")
    assert inventory.status_code == 200
    assert len(inventory.json()) > 0

    near_exp = api_client.get("/api/inventory", params={"expiring_within_days": 30})
    assert near_exp.status_code == 200
    assert len(near_exp.json()) >= 8
    assert all(item["days_to_expiry"] <= 30 for item in near_exp.json())

    scenarios = api_client.get("/api/scenarios")
    assert scenarios.status_code == 200
    scenario_map = {s["name"]: s for s in scenarios.json()}
    assert set(scenario_map.keys()) == {"demo_canonical", "full_network"}
    assert scenario_map["full_network"]["is_active"] is True
    assert scenario_map["demo_canonical"]["is_active"] is False

    # Switch to canonical demo scenario
    load_resp = api_client.post("/api/scenarios/demo_canonical/load")
    assert load_resp.status_code == 200
    load_data = load_resp.json()
    assert load_data["scenario"] == "demo_canonical"
    assert load_data["counts"]["facilities"] == 3
    assert load_data["counts"]["medicines"] == 3

    can_facilities = api_client.get("/api/facilities").json()
    assert [f["id"] for f in can_facilities] == ["A", "B", "C"]

    can_inventory = api_client.get("/api/inventory").json()
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for row in can_inventory:
        totals[(row["medicine_id"], row["facility_id"])] += row["quantity"]

    assert totals == {
        ("X", "A"): 5,
        ("X", "B"): 100,
        ("X", "C"): 20,
        ("Y", "A"): 80,
        ("Y", "B"): 10,
        ("Y", "C"): 15,
        ("Z", "A"): 20,
        ("Z", "B"): 15,
        ("Z", "C"): 120,
    }

    summary = api_client.get("/api/inventory/summary", params={"facility_id": "A", "medicine_id": "X"})
    assert summary.status_code == 200
    ax_summary = summary.json()[0]
    assert ax_summary["total_quantity"] == 5
    assert 1.1 <= ax_summary["avg_30d_daily_consumption"] <= 1.4

    # Unknown scenario should return 404
    bad_resp = api_client.post("/api/scenarios/does_not_exist/load")
    assert bad_resp.status_code == 404

    # Switch back to full_network
    reload_resp = api_client.post("/api/scenarios/full_network/load")
    assert reload_resp.status_code == 200
    assert reload_resp.json()["counts"]["facilities"] == 8
