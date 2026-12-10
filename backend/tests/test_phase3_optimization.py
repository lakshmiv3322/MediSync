"""Phase 3 tests: OR-Tools optimizer, constraints, infeasible handling, workflow, and procurement."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.core.database import create_engine_for_url, get_db, init_db
from app.data.generator import DEFAULT_REFERENCE_DATE
from app.models.db_models import Facility, InventoryBatch, Medicine, TransportRoute
from app.services.optimizer import solve_medicine_redistribution
from app.services.risk_engine import (
    BatchExpiryAssessment,
    StockoutAssessment,
    clear_forecast_cache,
)


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Provide an isolated TestClient with fresh SQLite DB and cleared forecast cache."""
    clear_forecast_cache()
    db_file = tmp_path / "test_phase3.db"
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


def _make_facility(fid: str, cold_chain: bool = True, capacity: int = 1000) -> Facility:
    return Facility(
        id=fid,
        name=f"Facility {fid}",
        facility_type="phc",
        region="Test",
        latitude=18.5,
        longitude=73.8,
        storage_capacity=capacity,
        cold_chain_capable=cold_chain,
    )


def _make_medicine(mid: str = "M1", cold_chain: bool = False, lead_time: int = 10) -> Medicine:
    return Medicine(
        id=mid,
        name=f"Medicine {mid}",
        category="Essential",
        criticality_tier=1,
        criticality_weight=3.0,
        unit_cost=50.0,
        unit_volume=1.0,
        cold_chain_required=cold_chain,
        shelf_life_days=365,
        supplier_lead_time_days=lead_time,
    )


def _make_risk(fid: str, mid: str, stock: int, rate: float, doc: float) -> StockoutAssessment:
    short_30 = round(max(0.0, 30.0 * rate - stock), 2)
    return StockoutAssessment(
        facility_id=fid,
        facility_name=f"Facility {fid}",
        facility_type="phc",
        medicine_id=mid,
        medicine_name=f"Medicine {mid}",
        category="Essential",
        criticality_tier=1,
        criticality_weight=3.0,
        cold_chain_required=False,
        supplier_lead_time_days=10,
        current_stock=stock,
        incoming_stock_30d=0,
        forecast_method="moving_average",
        avg_daily_forecast=rate,
        forecast_30d_total=round(30.0 * rate, 2),
        days_of_cover_expected=doc,
        days_of_cover_optimistic=round(doc * 1.1, 1),
        days_of_cover_pessimistic=round(doc * 0.9, 1),
        predicted_stockout_date=DEFAULT_REFERENCE_DATE + timedelta(days=int(round(doc))) if doc <= 30 else None,
        stockout_date_earliest=None,
        stockout_date_latest=None,
        units_short_30d=short_30,
        risk_score=90.0 if doc <= 5 else 0.0,
        risk_level="Critical" if doc <= 5 else "Low",
        transfer_recommended_over_procure=doc < 10.0,
    )


def test_canonical_redistribution_uses_near_expiry_fefo_and_preserves_donor_safety(
    api_client: TestClient,
) -> None:
    """Canonical scenario routes B -> A for Medicine X using near-expiry batch first."""
    assert api_client.post("/api/scenarios/demo_canonical/load").status_code == 200

    plan_resp = api_client.get("/api/proposals")
    assert plan_resp.status_code == 200
    plan = plan_resp.json()
    assert plan["summary"]["infeasible_shortages_count"] == 0

    b_to_a_x = [
        p
        for p in plan["proposals"]
        if p["from_facility_id"] == "B"
        and p["to_facility_id"] == "A"
        and p["medicine_id"] == "X"
    ]
    assert len(b_to_a_x) == 1
    prop = b_to_a_x[0]
    assert prop["status"] == "Pending"
    assert prop["quantity"] >= 15
    assert prop["batches"][0]["batch_id"] == "CAN-X-B-01"  # 18-day batch picked first (FEFO)
    assert prop["expiry_waste_avoided"] > 15.0
    assert prop["expected_stockout_avoided_days"] >= 12.0

    # Donor B must retain >= horizon + safety stock after all outgoing X transfers
    assert prop["reasoning"]["donor_stock_after_transfer"] > prop["reasoning"]["donor_safety_stock"]
    assert prop["reasoning"]["donor_stock_after_transfer"] >= 60

    # Decision alternatives compare all 3 options with Option 1 selected
    alts = prop["reasoning"]["alternatives_considered"]
    assert len(alts) == 3
    assert any(a["selected"] and "Transfer" in a["option"] for a in alts)
    assert any((not a["selected"]) and "Procurement" in a["option"] for a in alts)


def test_infeasible_cases_reported_without_crashing() -> None:
    """Slow transit, missing cold chain, and zero surplus yield infeasible diagnostics, never errors."""
    ref = DEFAULT_REFERENCE_DATE
    med_cold = _make_medicine("M-COLD", cold_chain=True)
    fac_donor = _make_facility("D", cold_chain=True, capacity=1000)
    fac_no_cold = _make_facility("R_NOCOLD", cold_chain=False, capacity=1000)
    fac_slow = _make_facility("R_SLOW", cold_chain=True, capacity=1000)

    facilities = {"D": fac_donor, "R_NOCOLD": fac_no_cold, "R_SLOW": fac_slow}
    routes = {
        ("D", "R_NOCOLD"): TransportRoute(
            id="R1",
            from_facility_id="D",
            to_facility_id="R_NOCOLD",
            distance_km=20.0,
            transit_time_hours=1.0,
            vehicle_capacity_units=100,
            cold_chain_vehicle=False,
            transport_cost_per_unit=1.0,
        ),
        ("D", "R_SLOW"): TransportRoute(
            id="R2",
            from_facility_id="D",
            to_facility_id="R_SLOW",
            distance_km=2500.0,
            transit_time_hours=120.0,  # 5 days > 3 days cover!
            vehicle_capacity_units=100,
            cold_chain_vehicle=True,
            transport_cost_per_unit=10.0,
        ),
    }
    batches = {
        "D": [
            InventoryBatch(
                batch_id="BD-1",
                facility_id="D",
                medicine_id="M-COLD",
                quantity=200,
                expiry_date=ref + timedelta(days=90),
                received_date=ref - timedelta(days=10),
            )
        ],
        "R_NOCOLD": [
            InventoryBatch(
                batch_id="BN-1",
                facility_id="R_NOCOLD",
                medicine_id="M-COLD",
                quantity=3,
                expiry_date=ref + timedelta(days=60),
                received_date=ref - timedelta(days=10),
            )
        ],
        "R_SLOW": [
            InventoryBatch(
                batch_id="BS-1",
                facility_id="R_SLOW",
                medicine_id="M-COLD",
                quantity=6,
                expiry_date=ref + timedelta(days=60),
                received_date=ref - timedelta(days=10),
            )
        ],
    }
    risks = {
        "D": _make_risk("D", "M-COLD", 200, 2.0, 100.0),
        "R_NOCOLD": _make_risk("R_NOCOLD", "M-COLD", 3, 2.0, 1.5),
        "R_SLOW": _make_risk("R_SLOW", "M-COLD", 6, 2.0, 3.0),
    }

    res = solve_medicine_redistribution(
        medicine=med_cold,
        facilities=facilities,
        routes=routes,
        batches_by_facility=batches,
        orders_by_facility={"D": [], "R_NOCOLD": [], "R_SLOW": []},
        risks_by_facility=risks,
        expiry_by_batch={},
        residual_std_by_facility={"D": 0.2, "R_NOCOLD": 0.2, "R_SLOW": 0.2},
        vehicle_headroom={k: r.vehicle_capacity_units for k, r in routes.items()},
        storage_headroom={"D": 800, "R_NOCOLD": 997, "R_SLOW": 994},
        reference_date=ref,
    )

    assert res.proposals == []
    inf_by_fac = {item["facility_id"]: item for item in res.infeasible_cases}
    assert set(inf_by_fac.keys()) == {"R_NOCOLD", "R_SLOW"}
    assert "cold-chain" in inf_by_fac["R_NOCOLD"]["blocking_reasons"][0].lower()
    assert "transit time" in inf_by_fac["R_SLOW"]["blocking_reasons"][0].lower()
    assert inf_by_fac["R_SLOW"]["fallback_decision"] == "Option 2: Emergency Procurement"


def test_multi_donor_and_multi_hop_split_supported() -> None:
    """Optimizer combines multiple donors and splits via 2-hop relay when direct capacity is tight."""
    ref = DEFAULT_REFERENCE_DATE
    med = _make_medicine("M-SPLIT", cold_chain=False)
    facilities = {
        "D1": _make_facility("D1", capacity=1000),
        "D2": _make_facility("D2", capacity=1000),
        "H": _make_facility("H", capacity=1000),
        "R": _make_facility("R", capacity=1000),
    }
    # Direct D1->R has tight vehicle cap of 15, while D1->H->R allows extra 20, plus D2->R supplies rest
    routes = {
        ("D1", "R"): TransportRoute(
            id="D1-R", from_facility_id="D1", to_facility_id="R",
            distance_km=30.0, transit_time_hours=1.2, vehicle_capacity_units=15,
            cold_chain_vehicle=True, transport_cost_per_unit=1.0,
        ),
        ("D1", "H"): TransportRoute(
            id="D1-H", from_facility_id="D1", to_facility_id="H",
            distance_km=20.0, transit_time_hours=1.0, vehicle_capacity_units=50,
            cold_chain_vehicle=True, transport_cost_per_unit=0.9,
        ),
        ("H", "R"): TransportRoute(
            id="H-R", from_facility_id="H", to_facility_id="R",
            distance_km=20.0, transit_time_hours=1.0, vehicle_capacity_units=50,
            cold_chain_vehicle=True, transport_cost_per_unit=0.9,
        ),
        ("D2", "R"): TransportRoute(
            id="D2-R", from_facility_id="D2", to_facility_id="R",
            distance_km=35.0, transit_time_hours=1.5, vehicle_capacity_units=15,
            cold_chain_vehicle=True, transport_cost_per_unit=1.2,
        ),
    }
    batches = {
        "D1": [InventoryBatch(batch_id="BD1", facility_id="D1", medicine_id="M-SPLIT", quantity=90, expiry_date=ref + timedelta(days=120), received_date=ref - timedelta(days=10))],
        "D2": [InventoryBatch(batch_id="BD2", facility_id="D2", medicine_id="M-SPLIT", quantity=60, expiry_date=ref + timedelta(days=120), received_date=ref - timedelta(days=10))],
        "H": [InventoryBatch(batch_id="BH", facility_id="H", medicine_id="M-SPLIT", quantity=38, expiry_date=ref + timedelta(days=120), received_date=ref - timedelta(days=10))],
        "R": [InventoryBatch(batch_id="BR", facility_id="R", medicine_id="M-SPLIT", quantity=6, expiry_date=ref + timedelta(days=120), received_date=ref - timedelta(days=10))],
    }
    risks = {
        "D1": _make_risk("D1", "M-SPLIT", 90, 2.0, 45.0),  # surplus = 90 - 38 = 52
        "D2": _make_risk("D2", "M-SPLIT", 60, 2.0, 30.0),  # surplus = 60 - 38 = 22
        "H": _make_risk("H", "M-SPLIT", 38, 2.0, 19.0),    # neutral hub (surplus 0, need 0)
        "R": _make_risk("R", "M-SPLIT", 6, 2.5, 2.4),      # need = ceil(19*2.5 - 6) = 42
    }

    res = solve_medicine_redistribution(
        medicine=med,
        facilities=facilities,
        routes=routes,
        batches_by_facility=batches,
        orders_by_facility={"D1": [], "D2": [], "H": [], "R": []},
        risks_by_facility=risks,
        expiry_by_batch={},
        residual_std_by_facility={k: 0.2 for k in facilities},
        vehicle_headroom={k: r.vehicle_capacity_units for k, r in routes.items()},
        storage_headroom={"D1": 900, "D2": 900, "H": 900, "R": 994},
        reference_date=ref,
        allow_multi_hop=True,
    )

    assert res.infeasible_cases == []
    # R needs 42 units: 15 direct D1->R + 15 direct D2->R + 12 via 2-hop D1->H->R
    delivered_to_r = sum(p["quantity"] for p in res.proposals if p["to_facility_id"] == "R")
    assert delivered_to_r == 42
    assert any(p["hop_group_id"] is not None for p in res.proposals)


def test_no_double_counting_and_proposal_workflow_audit(api_client: TestClient) -> None:
    """Verify modify validation, approve stock mutation, reject procurement bump, and audit log."""
    assert api_client.post("/api/scenarios/demo_canonical/load").status_code == 200

    proposals = api_client.get("/api/proposals").json()["proposals"]
    prp_bx = next(
        p for p in proposals if p["from_facility_id"] == "B" and p["to_facility_id"] == "A" and p["medicine_id"] == "X"
    )
    prp_cz = next(
        p for p in proposals if p["from_facility_id"] == "C" and p["to_facility_id"] == "B" and p["medicine_id"] == "Z"
    )

    # 1) Procurement before approval: A/X already includes planned_transfer_in_qty == 19
    proc_before = api_client.get("/api/procurement").json()["recommendations"]
    ax_before = next(r for r in proc_before if r["facility_id"] == "A" and r["medicine_id"] == "X")
    assert ax_before["current_stock"] == 5
    assert ax_before["planned_transfer_in_qty"] == prp_bx["quantity"]
    assert ax_before["effective_inventory"] == 5 + prp_bx["quantity"]
    assert ax_before["urgency"] == "Low"

    # 2) Modify validation rejects excessive quantity violating donor safety / FEFO cap (422)
    bad_mod = api_client.post(f"/api/proposals/{prp_bx['id']}/modify", json={"quantity": 95})
    assert bad_mod.status_code == 422

    # Valid modification updates quantity & recalculates cost and waste avoided
    mod_resp = api_client.post(
        f"/api/proposals/{prp_bx['id']}/modify",
        json={"quantity": 16, "actor": "Dr. Mehta", "reason": "Keep extra buffer at hub"},
    )
    assert mod_resp.status_code == 200
    assert mod_resp.json()["status"] == "Modified"
    assert mod_resp.json()["quantity"] == 16

    # 3) Approve modified proposal -> moves physical SQLite inventory; no double counting in procurement
    app_resp = api_client.post(
        f"/api/proposals/{prp_bx['id']}/approve",
        json={"actor": "Dr. Mehta"},
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["status"] == "Approved"

    # Physical stock at A for X must now be 5 + 16 = 21
    inv_ax = api_client.get("/api/inventory", params={"facility_id": "A", "medicine_id": "X"}).json()
    assert sum(b["quantity"] for b in inv_ax) == 21

    # Re-approving an already Approved proposal returns 409 Conflict
    assert api_client.post(f"/api/proposals/{prp_bx['id']}/approve").status_code == 409

    # Procurement after approval: current_stock=21, planned_transfer_in_qty=0, effective_inventory=21 (no double count!)
    proc_after = api_client.get("/api/procurement").json()["recommendations"]
    ax_after = next(r for r in proc_after if r["facility_id"] == "A" and r["medicine_id"] == "X")
    assert ax_after["current_stock"] == 21
    assert ax_after["planned_transfer_in_qty"] == 0
    assert ax_after["effective_inventory"] == 21

    # 4) Rejecting C->B Medicine Z removes its transfer credit and escalates B/Z procurement urgency
    rej_resp = api_client.post(
        f"/api/proposals/{prp_cz['id']}/reject",
        json={"actor": "Ops Lead", "reason": "Truck unavailable"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "Rejected"

    proc_after_rej = api_client.get("/api/procurement").json()["recommendations"]
    bz_after = next(r for r in proc_after_rej if r["facility_id"] == "B" and r["medicine_id"] == "Z")
    assert bz_after["planned_transfer_in_qty"] == 0
    assert bz_after["effective_inventory"] == 15
    assert bz_after["urgency"] == "Critical"

    # 5) Audit log captures every action newest-first
    audit_resp = api_client.get("/api/audit")
    assert audit_resp.status_code == 200
    actions = [entry["action"] for entry in audit_resp.json()]
    assert "PROPOSAL_REJECTED" in actions
    assert "PROPOSAL_APPROVED" in actions
    assert "PROPOSAL_MODIFIED" in actions
    assert "PROPOSALS_GENERATED" in actions
    assert "SCENARIO_LOADED" in actions
