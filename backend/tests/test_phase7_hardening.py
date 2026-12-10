"""Phase 7 hardening tests: validation, error envelope, CORS, LLM rate limiting, health, and SPA serving."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app.core.config import settings
from app.core.database import create_engine_for_url, get_db, init_db
from app.core.rate_limit import reset_rate_limiter
from app.services.backtest import clear_backtest_cache
from app.services.explainer import clear_explanation_cache, set_llm_caller
from app.services.risk_engine import clear_forecast_cache


@pytest.fixture()
def hardened_client(tmp_path, monkeypatch):
    """Provide an isolated TestClient with fresh DB and reset caches/rate-limiter."""
    reset_rate_limiter()
    clear_forecast_cache()
    clear_explanation_cache()
    clear_backtest_cache()
    set_llm_caller(None)

    db_file = tmp_path / "test_phase7.db"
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

    with TestClient(test_app, raise_server_exceptions=False) as client:
        yield client, test_app

    reset_rate_limiter()
    set_llm_caller(None)
    clear_backtest_cache()
    clear_explanation_cache()
    clear_forecast_cache()
    test_engine.dispose()


def test_health_and_first_boot_auto_seeding(hardened_client) -> None:
    """App auto-seeds scenarios on first boot and /api/health reports full readiness."""
    client, _ = hardened_client

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    h = health_resp.json()
    assert h["status"] == "ok"
    assert h["database_ok"] is True
    assert h["version"] == settings.app_version
    assert h["active_scenario"] == "full_network"
    assert h["counts"]["facilities"] == 8
    assert h["counts"]["medicines"] == 15
    assert "requests" in h["rate_limit"]

    # Both scenarios must be registered in catalog on first boot
    scen_resp = client.get("/api/scenarios")
    assert scen_resp.status_code == 200
    names = {item["name"] for item in scen_resp.json()}
    assert names == {"demo_canonical", "full_network"}


def test_input_validation_and_consistent_error_envelope(hardened_client, monkeypatch) -> None:
    """Validation errors, bad queries, 404s, and 500s return the canonical JSON error structure."""
    client, _ = hardened_client

    # 1) Invalid query filters return 400 with canonical error + string detail
    for path in (
        "/api/risk?level=InvalidLevel",
        "/api/expiry?classification=BogusClass",
        "/api/proposals?status=UnknownStatus",
    ):
        resp = client.get(path)
        assert resp.status_code == 400
        body = resp.json()
        assert body["error"]["code"] == "BAD_REQUEST"
        assert body["error"]["status_code"] == 400
        assert isinstance(body["detail"], str) and body["detail"]

    # 2) Blank/invalid Ask payload returns 422 VALIDATION_ERROR with string detail
    bad_ask = client.post("/api/ask", json={"question": "   "})
    assert bad_ask.status_code == 422
    ask_body = bad_ask.json()
    assert ask_body["error"]["code"] == "VALIDATION_ERROR"
    assert ask_body["error"]["status_code"] == 422
    assert isinstance(ask_body["detail"], str)
    assert isinstance(ask_body["error"]["details"], list)

    # 3) Proposal modify rejects zero/negative quantity via Pydantic (422)
    bad_mod = client.post("/api/proposals/PRP-0001/modify", json={"quantity": 0})
    assert bad_mod.status_code == 422
    assert bad_mod.json()["error"]["code"] == "VALIDATION_ERROR"

    # 4) Simulator rejects out-of-range multipliers and unknown facility/category IDs (422)
    assert (
        client.post("/api/simulate", json={"demand_multiplier": 12.0}).status_code == 422
    )
    assert (
        client.post(
            "/api/simulate", json={"category_multipliers": {"Antibiotic": 0.05}}
        ).status_code
        == 422
    )
    bad_outage = client.post(
        "/api/simulate", json={"outage_facility_ids": ["UNKNOWN_FAC"]}
    )
    assert bad_outage.status_code == 422
    assert bad_outage.json()["error"]["code"] == "UNPROCESSABLE_ENTITY"

    # 5) Unknown API route returns JSON 404 (not SPA HTML)
    not_found = client.get("/api/nonexistent-endpoint")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "NOT_FOUND"

    # 6) Unhandled internal error returns sanitized 500 JSON envelope without stack trace
    def _boom(**_kwargs):
        raise RuntimeError("secret internal failure")

    monkeypatch.setattr("app.api.routes.get_proposal_plan", _boom)
    boom_resp = client.get("/api/proposals")
    assert boom_resp.status_code == 500
    boom_body = boom_resp.json()
    assert boom_body["error"]["code"] == "INTERNAL_ERROR"
    assert "secret internal failure" not in boom_body["detail"]


def test_cors_allows_configured_origins_and_blocks_unknown(hardened_client) -> None:
    """Configured dev/prod origins pass preflight; untrusted origins do not receive CORS allow header."""
    client, _ = hardened_client

    allowed_preflight = client.options(
        "/api/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed_preflight.status_code == 200
    assert (
        allowed_preflight.headers.get("access-control-allow-origin")
        == "http://localhost:5173"
    )

    blocked_preflight = client.options(
        "/api/health",
        headers={
            "Origin": "https://untrusted.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in blocked_preflight.headers


def test_llm_endpoints_rate_limited_with_headers(hardened_client, monkeypatch) -> None:
    """LLM endpoints enforce sliding-window rate limits returning 429 and Retry-After."""
    client, _ = hardened_client
    reset_rate_limiter()
    monkeypatch.setattr(settings, "llm_rate_limit_enabled", True)
    monkeypatch.setattr(settings, "llm_rate_limit_requests", 3)
    monkeypatch.setattr(settings, "llm_rate_limit_window_seconds", 60)

    assert client.post("/api/scenarios/demo_canonical/load").status_code == 200

    # Requests 1..3 succeed with X-RateLimit headers
    for expected_rem in ("2", "1", "0"):
        r = client.get("/api/explain/risk/A/X")
        assert r.status_code == 200
        assert r.headers.get("x-ratelimit-limit") == "3"
        assert r.headers.get("x-ratelimit-remaining") == expected_rem

    # 4th request across any LLM endpoint from same IP triggers 429
    r4 = client.post("/api/ask", json={"question": "What is expiring in 30 days?"})
    assert r4.status_code == 429
    body4 = r4.json()
    assert body4["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(r4.headers["retry-after"]) >= 1

    # Different client IP (via X-Forwarded-For) keeps independent bucket
    r_other_ip = client.post(
        "/api/ask",
        json={"question": "What is expiring in 30 days?"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert r_other_ip.status_code == 200


def test_spa_static_serving_and_traversal_safety(hardened_client) -> None:
    """FastAPI serves built Vite index.html at / and rejects traversal or unknown /api paths."""
    client, _ = hardened_client
    if not (main_module.FRONTEND_DIST_DIR / "index.html").is_file():
        pytest.skip("frontend/dist not built in environment")

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "text/html" in root_resp.headers["content-type"]

    traversal = client.get("/..%2Fbackend/app/main.py")
    assert traversal.status_code == 200
    assert "FastAPI entry point" not in traversal.text
