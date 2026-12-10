"""Phase 4 tests: grounded AI explanations, numerical guardrails, fallback, caching, and /api/ask."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.core.config import settings
from app.core.database import create_engine_for_url, get_db, init_db
from app.services.explainer import (
    clear_explanation_cache,
    set_llm_caller,
    verify_numbers_against_packet,
)
from app.services.risk_engine import clear_forecast_cache


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Provide an isolated TestClient with fresh SQLite DB and reset LLM caller/caches."""
    clear_forecast_cache()
    clear_explanation_cache()
    set_llm_caller(None)
    monkeypatch.setattr(settings, "gemini_api_key", "")

    db_file = tmp_path / "test_phase4.db"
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

    set_llm_caller(None)
    clear_explanation_cache()
    clear_forecast_cache()
    test_engine.dispose()


def test_guardrail_function_detects_invented_numbers_and_dates() -> None:
    """Verify verify_numbers_against_packet accepts grounded text and catches hallucinations."""
    packet = {
        "facility": {"id": "A", "name": "Facility A (District Clinic)"},
        "medicine": {"id": "MED-06", "name": "Amoxicillin 500mg", "criticality_tier": 2},
        "stock": {"current_stock": 5},
        "risk": {
            "days_of_cover_expected": 4.1,
            "predicted_stockout_date": "2026-12-15",
            "units_short_30d": 32.56,
        },
    }

    ok, bad = verify_numbers_against_packet(
        [
            "Facility A (District Clinic) has 5 units of Amoxicillin 500mg (Tier 2), "
            "lasting 4.1 days until 2026-12-15 with 32.56 units short."
        ],
        packet,
    )
    assert ok is True
    assert bad == []

    # Invented quantity (500 units instead of dosage 500mg, or 99 days) must fail
    ok_num, bad_num = verify_numbers_against_packet(
        ["Facility A needs 500 units within 99 days."],
        packet,
    )
    assert ok_num is False
    assert "500" in bad_num
    assert "99" in bad_num

    # Invented date not in packet must fail
    ok_date, bad_date = verify_numbers_against_packet(
        ["Stockout occurs on 2026-12-30."],
        packet,
    )
    assert ok_date is False
    assert "2026-12-30" in bad_date


def test_offline_fallback_and_caching_for_risk_and_proposal(api_client: TestClient) -> None:
    """Without GEMINI_API_KEY, deterministic fallback works, stays grounded, and caches results."""
    assert api_client.post("/api/scenarios/demo_canonical/load").status_code == 200

    # 1) Risk explanation offline fallback
    r1 = api_client.get("/api/explain/risk/A/X")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["source"] == "deterministic_fallback"
    assert d1["guardrail_triggered"] is False
    assert d1["cached"] is False
    assert "4.1" in d1["headline"] or "4.1" in " ".join(d1["root_causes"])
    assert len(d1["root_causes"]) >= 2
    assert len(d1["affected_facilities"]) >= 1
    assert d1["recommended_action"]
    assert d1["risk_if_ignored"]
    assert d1["confidence_note"]

    # Every number in the fallback itself must strictly verify against the evidence packet
    all_texts = [
        d1["headline"],
        *d1["root_causes"],
        *d1["affected_facilities"],
        d1["recommended_action"],
        d1["risk_if_ignored"],
        d1["confidence_note"],
    ]
    valid, bad = verify_numbers_against_packet(all_texts, d1["evidence_packet"])
    assert valid is True, f"Unverified tokens in fallback: {bad}"

    # Second call hits cache
    r2 = api_client.get("/api/explain/risk/A/X")
    assert r2.status_code == 200
    assert r2.json()["cached"] is True

    # 2) Proposal explanation offline fallback
    p1 = api_client.get("/api/explain/proposal/PRP-0001")
    assert p1.status_code == 200
    pd1 = p1.json()
    assert pd1["source"] == "deterministic_fallback"
    assert pd1["cached"] is False
    assert "19" in pd1["headline"]
    assert len(pd1["evidence_packet"]["alternatives_considered"]) == 3
    p_texts = [
        pd1["headline"],
        *pd1["root_causes"],
        *pd1["affected_facilities"],
        pd1["recommended_action"],
        pd1["risk_if_ignored"],
        pd1["confidence_note"],
    ]
    p_valid, p_bad = verify_numbers_against_packet(p_texts, pd1["evidence_packet"])
    assert p_valid is True, f"Unverified tokens in proposal fallback: {p_bad}"

    p2 = api_client.get("/api/explain/proposal/PRP-0001")
    assert p2.status_code == 200
    assert p2.json()["cached"] is True

    # 404 on unknown targets
    assert api_client.get("/api/explain/risk/NOPE/X").status_code == 404
    assert api_client.get("/api/explain/proposal/PRP-9999").status_code == 404


def test_mocked_llm_accepts_grounded_and_rejects_invented_numbers(
    api_client: TestClient,
) -> None:
    """Mocked LLM is accepted when grounded and overridden by guardrail when inventing numbers."""
    assert api_client.post("/api/scenarios/demo_canonical/load").status_code == 200

    # A) Grounded LLM response (uses only numbers present in A/X evidence packet)
    call_counter = {"count": 0}

    def grounded_mock_llm(_sys: str, prompt: str, _schema: dict) -> str:
        call_counter["count"] += 1
        pkt = json.loads(prompt.split("EVIDENCE_PACKET:\n", 1)[1])
        r = pkt["risk"]
        fc = pkt["forecast"]
        p0 = pkt["related_proposals"][0]
        return json.dumps(
            {
                "headline": f"Critical Medicine X deficit at Facility A ({r['days_of_cover_expected']} days left)",
                "root_causes": [
                    f"Stock is only {pkt['stock']['current_stock']} units against {fc['avg_daily_forecast']} units/day forecast and {pkt['medicine']['supplier_lead_time_days']}-day supplier lead time."
                ],
                "affected_facilities": ["Facility A (District Clinic)", "Facility B (Regional Hub)"],
                "recommended_action": f"Approve {p0['proposal_id']} to transfer {p0['quantity']} units from Facility B in {p0['transit_time_hours']} hours.",
                "risk_if_ignored": f"Stockout on {r['predicted_stockout_date']} leaves {r['units_short_30d']} units short over 30 days.",
                "confidence_note": f"Based on 80% forecast interval ({r['days_of_cover_pessimistic']} to {r['days_of_cover_optimistic']} days cover).",
            }
        )

    set_llm_caller(grounded_mock_llm)
    res_ok = api_client.get("/api/explain/risk/A/X")
    assert res_ok.status_code == 200
    data_ok = res_ok.json()
    assert data_ok["source"] == "gemini"
    assert data_ok["guardrail_triggered"] is False
    assert data_ok["cached"] is False
    assert call_counter["count"] == 1

    # Cached response must not call LLM again
    res_cached = api_client.get("/api/explain/risk/A/X")
    assert res_cached.json()["cached"] is True
    assert call_counter["count"] == 1

    # B) Hallucinating LLM response (invents 999 units and 42% surge) -> guardrail must reject!
    clear_explanation_cache()

    def hallucinating_mock_llm(_sys: str, _prompt: str, _schema: dict) -> str:
        return json.dumps(
            {
                "headline": "Critical Medicine X deficit requiring 999 emergency units",
                "root_causes": ["Demand jumped 42% unexpectedly."],
                "affected_facilities": ["Facility A (District Clinic)"],
                "recommended_action": "Transfer 999 units immediately.",
                "risk_if_ignored": "Massive stockout.",
                "confidence_note": "80% interval.",
            }
        )

    set_llm_caller(hallucinating_mock_llm)
    res_guard = api_client.get("/api/explain/proposal/PRP-0001")
    assert res_guard.status_code == 200
    data_guard = res_guard.json()
    assert data_guard["guardrail_triggered"] is True
    assert data_guard["source"] == "deterministic_fallback"
    assert "999" in data_guard["fallback_reason"]
    assert "999" not in data_guard["headline"]

    # C) Failing LLM call also falls back gracefully without 500
    clear_explanation_cache()

    def broken_mock_llm(_sys: str, _prompt: str, _schema: dict) -> str:
        raise RuntimeError("Upstream 503 timeout")

    set_llm_caller(broken_mock_llm)
    res_err = api_client.get("/api/explain/risk/A/X")
    assert res_err.status_code == 200
    assert res_err.json()["source"] == "deterministic_fallback"


def test_nl_ask_endpoint_offline_and_with_mocked_llm(api_client: TestClient) -> None:
    """Verify POST /api/ask converts questions to safe filters and guardrails answers."""
    # 1) Offline natural language queries on full_network
    q1 = api_client.post(
        "/api/ask",
        json={"question": "Which facilities may run out of antibiotics this week?"},
    )
    assert q1.status_code == 200
    d1 = q1.json()
    assert d1["applied_filter"]["domain"] == "risk"
    assert d1["applied_filter"]["category_contains"] == "Antibiotic"
    assert d1["applied_filter"]["max_days_of_cover"] == 7.0
    assert d1["matched_count"] >= 1
    assert all(
        "Antibiotic" in row["category"] and row["days_of_cover"] <= 7.0
        for row in d1["results"]
    )
    assert d1["source"] == "deterministic_fallback"

    q2 = api_client.post(
        "/api/ask",
        json={"question": "What is expiring in the next 30 days?"},
    )
    assert q2.status_code == 200
    d2 = q2.json()
    assert d2["applied_filter"]["domain"] == "expiry"
    assert d2["applied_filter"]["max_days_to_expiry"] == 30
    assert d2["matched_count"] >= 5
    assert all(row["days_to_expiry"] <= 30 for row in d2["results"])

    # 2) Mocked LLM: safe filter + invented number in answer -> guardrail rejects invented answer!
    def mocked_ask_llm(sys_prompt: str, _user_prompt: str, _schema: dict) -> str:
        if "safe JSON filter" in sys_prompt:
            return json.dumps(
                {
                    "domain": "expiry",
                    "max_days_to_expiry": 30,
                    "expiry_classifications": ["At-Risk"],
                    "limit": 10,
                }
            )
        return json.dumps(
            {"answer": "There are 88888 batches expiring with 77777 units wasted."}
        )

    set_llm_caller(mocked_ask_llm)
    q3 = api_client.post(
        "/api/ask",
        json={"question": "Show me at-risk stock expiring within 30 days"},
    )
    assert q3.status_code == 200
    d3 = q3.json()
    assert d3["applied_filter"]["expiry_classifications"] == ["At-Risk"]
    assert d3["guardrail_triggered"] is True
    assert d3["source"] == "deterministic_fallback"
    assert "88888" not in d3["answer"]

    # 3) Mocked LLM returning grounded answer -> accepted as gemini
    def mocked_ask_llm_clean(sys_prompt: str, user_prompt: str, _schema: dict) -> str:
        if "safe JSON filter" in sys_prompt:
            return json.dumps({"domain": "expiry", "max_days_to_expiry": 30, "limit": 10})
        return json.dumps({"answer": "Found 10 batches expiring within 30 days across the network."})

    set_llm_caller(mocked_ask_llm_clean)
    q4 = api_client.post(
        "/api/ask",
        json={"question": "How many batches expire within 30 days?"},
    )
    assert q4.status_code == 200
    d4 = q4.json()
    assert d4["guardrail_triggered"] is False
    assert d4["source"] == "gemini"
    assert "10" in d4["answer"]
