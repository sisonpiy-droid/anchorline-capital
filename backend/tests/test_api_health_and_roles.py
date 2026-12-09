"""API health, pilot rules, and 3-audience role isolation tests."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_and_pilot_rules_endpoints(api_client: TestClient) -> None:
    r = api_client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["paper_trading_only"] is True
    assert body["alpaca_base_url"] == "https://paper-api.alpaca.markets"
    assert body["seeded_families"] == 14
    assert body["seeded_sources"] >= 10
    assert body["audit_chain_verified"] is True

    rules_resp = api_client.get("/api/pilot/rules")
    assert rules_resp.status_code == 200
    assert rules_resp.json()["active"]["max_position_pct"] == "10.0"
    assert rules_resp.json()["active"]["max_holding_trading_days"] == 3


def test_three_audience_dashboards_and_family_isolation(api_client: TestClient) -> None:
    # 1. Karthik (Investment Head) gets full telemetry
    rk = api_client.get("/api/dashboards/karthik")
    assert rk.status_code == 200
    kb = rk.json()
    assert kb["audience"] == "KARTHIK_INVESTMENT_HEAD"
    assert "daily_operating_costs" in kb
    assert "sources" in kb and len(kb["sources"]) >= 10
    assert "audit_trail" in kb

    # 2. Mr Anand (Owner) gets executive summary
    ra = api_client.get("/api/dashboards/anand")
    assert ra.status_code == 200
    ab = ra.json()
    assert ab["audience"] == "MR_ANAND_OWNER"
    assert ab["summary"]["initial_capital_usd"] == 100_000.0
    assert ab["risk_indicators"]["paper_trading_locked"] is True

    # 3. Representative Family (FAM-01) works and NEVER exposes other families or internal costs
    rf1 = api_client.get("/api/dashboards/family")
    assert rf1.status_code == 200
    f1 = rf1.json()
    assert f1["audience"] == "CLIENT_FAMILY_REPRESENTATIVE"
    assert f1["family"]["family_code"] == "FAM-01"
    assert f1["family"]["pool_share_pct"] == 8.5
    assert f1["summary"]["invested_capital_usd"] == 8500.0
    assert "daily_operating_costs" not in f1
    assert "FAM-02" not in str(f1)

    # 4. Accessing another family (FAM-02) WITHOUT token is strictly forbidden (403)
    rf2_denied = api_client.get("/api/dashboards/family?family_code=FAM-02")
    assert rf2_denied.status_code == 403

    # 5. Accessing FAM-02 WITH wrong token is forbidden (403)
    rf2_bad = api_client.get(
        "/api/dashboards/family?family_code=FAM-02",
        headers={"X-Family-Token": "wrong-token"},
    )
    assert rf2_bad.status_code == 403

    # 6. Accessing FAM-02 WITH valid private token succeeds and isolates to FAM-02 only
    rf2_ok = api_client.get(
        "/api/dashboards/family?family_code=FAM-02",
        headers={"X-Family-Token": "anchorline-family-fam-02"},
    )
    assert rf2_ok.status_code == 200
    assert rf2_ok.json()["family"]["family_code"] == "FAM-02"
    assert rf2_ok.json()["summary"]["invested_capital_usd"] == 8000.0
