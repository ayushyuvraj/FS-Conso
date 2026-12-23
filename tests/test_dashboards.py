"""Comprehensive Unit, Security, Edge-Case & FastAPI Integration Tests for Enterprise Dashboards."""

from __future__ import annotations

import copy
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.company_manager import company_manager
from fs_conso.core.dashboard_manager import dashboard_manager
from fs_conso.core.dashboard_metrics import dashboard_metrics_engine
from fs_conso.core.step_registry import PIPELINE_STEPS, PipelineStep
from fs_conso.models.dashboard import (
    DashboardThemeConfig,
    MAX_DASHBOARDS_PER_SCOPE,
    compute_wcag_contrast_ratio,
)
from fs_conso.web.app import app


client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolate_portfolio_dir(tmp_path, monkeypatch):
    """Keeps portfolio dashboard writes inside pytest temp dir without touching live files."""
    pdir = tmp_path / "portfolio_dashboards"
    pdir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(dashboard_manager, "_portfolio_dir_override", pdir)
    yield


def _first_company_id() -> str:
    comps = company_manager.list_companies()
    assert comps, "Expected at least one isolated workspace company in pytest fixture."
    return comps[0]["company_id"]


def test_certified_presets_seeded_and_protected():
    cid = _first_company_id()
    res = client.get(f"/api/dashboards?company_id={cid}")
    assert res.status_code == 200
    body = res.json()

    company_ids = {d["dashboard_id"] for d in body["dashboards"]}
    assert {
        "preset_conso_overview",
        "preset_cfo_executive",
        "preset_close_controller",
        "preset_finance_controller",
        "preset_audit_telemetry",
    }.issubset(company_ids)
    ctrl_dash = next(d for d in body["dashboards"] if d["dashboard_id"] == "preset_close_controller")
    assert ctrl_dash["name"] == "Command Center"
    assert ctrl_dash["schema_version"] == 6
    assert body["pinned_dashboard_id"] == "preset_close_controller"
    assert [w["widget_type"] for w in ctrl_dash["widgets"]] == [
        "command_hero_strip",
        "pipeline_stage_funnel",
        "exceptions_alerts_panel",
        "stage_cost_roi_card",
        "audit_deliverables_card",
        "entity_close_matrix",
        "consolidation_adjustments_card",
    ]
    fc_dash = next(d for d in body["dashboards"] if d["dashboard_id"] == "preset_finance_controller")
    assert fc_dash["name"] == "Finance Controller"
    assert fc_dash["is_certified"] is True
    assert fc_dash["is_pinned"] is False

    port_ids = {d["dashboard_id"] for d in body["portfolio_dashboards"]}
    assert "preset_portfolio_overview" in port_ids

    # Certified presets cannot be mutated or deleted directly
    put_res = client.put(
        f"/api/dashboards/preset_cfo_executive?scope=COMPANY&company_id={cid}",
        json={"name": "Hacked Preset"},
    )
    assert put_res.status_code == 403

    del_res = client.delete(f"/api/dashboards/preset_cfo_executive?scope=COMPANY&company_id={cid}")
    assert del_res.status_code == 403

    # Portfolio storage never pollutes CompanyManager.list_companies()
    listed_ids = {c["company_id"] for c in company_manager.list_companies()}
    assert "_portfolio" not in listed_ids
    assert "portfolio_dashboards" not in listed_ids


def test_create_clone_resize_pin_delete_and_limit():
    cid = _first_company_id()

    # Clone a certified preset
    clone_res = client.post(
        f"/api/dashboards/preset_cfo_executive/clone?scope=COMPANY&company_id={cid}",
        json={"company_id": cid, "name": "CFO Custom Q4"},
    )
    assert clone_res.status_code == 200
    cloned = clone_res.json()["dashboard"]
    assert cloned["is_certified"] is False
    assert cloned["name"] == "CFO Custom Q4"
    cloned_id = cloned["dashboard_id"]

    # Resize widget & apply dark theme
    widgets = copy.deepcopy(cloned["widgets"])
    widgets[0]["w"] = 6
    widgets[0]["h"] = 3
    dark_theme = {
        "preset_id": "custom",
        "mode": "dark",
        "canvas_bg": "#0B0F17",
        "card_bg": "#111827",
        "text_primary": "#F8FAFC",
        "text_muted": "#94A3B8",
        "primary_accent": "#38BDF8",
        "secondary_accent": "#D4AF37",
        "border_color": "#1F2937",
        "chart_palette": "patina_gold",
    }
    upd_res = client.put(
        f"/api/dashboards/{cloned_id}?scope=COMPANY&company_id={cid}",
        json={"company_id": cid, "widgets": widgets, "theme": dark_theme},
    )
    assert upd_res.status_code == 200
    updated = upd_res.json()["dashboard"]
    assert updated["widgets"][0]["w"] == 6
    assert updated["widgets"][0]["h"] == 3
    assert updated["theme"]["canvas_bg"] == "#0B0F17"

    # Pin custom dashboard
    pin_res = client.post(
        f"/api/dashboards/{cloned_id}/pin",
        json={"scope": "COMPANY", "company_id": cid},
    )
    assert pin_res.status_code == 200
    assert pin_res.json()["dashboard"]["is_pinned"] is True

    # Delete custom dashboard -> pin restores cleanly
    del_res = client.delete(f"/api/dashboards/{cloned_id}?scope=COMPANY&company_id={cid}")
    assert del_res.status_code == 200

    list_after = client.get(f"/api/dashboards?company_id={cid}").json()
    assert any(d["is_pinned"] for d in list_after["dashboards"])

    # Enforce MAX_DASHBOARDS_PER_SCOPE cap (accounting for any existing custom dashboards)
    existing_custom = sum(1 for d in list_after["dashboards"] if not d.get("is_certified"))
    remaining_slots = max(0, MAX_DASHBOARDS_PER_SCOPE - existing_custom)
    created_ids = []
    try:
        for i in range(remaining_slots):
            r = client.post(
                "/api/dashboards",
                json={"scope": "COMPANY", "company_id": cid, "name": f"Extra Dash {i}"},
            )
            assert r.status_code == 200
            created_ids.append(r.json()["dashboard"]["dashboard_id"])

        over = client.post(
            "/api/dashboards",
            json={"scope": "COMPANY", "company_id": cid, "name": "One Too Many"},
        )
        assert over.status_code == 400
    finally:
        for did in created_ids:
            client.delete(f"/api/dashboards/{did}?scope=COMPANY&company_id={cid}")


def test_security_css_injection_prototype_pollution_traversal_and_wcag():
    cid = _first_company_id()

    # 1. CSS injection in hex field rejected (422)
    bad_theme = client.post(
        "/api/dashboards",
        json={
            "scope": "COMPANY",
            "company_id": cid,
            "name": "CSS Attack",
            "theme": {
                "preset_id": "custom",
                "mode": "light",
                "canvas_bg": "#FFFFFF; background:url(https://evil.com)",
                "card_bg": "#FFFFFF",
                "text_primary": "#0F172A",
                "text_muted": "#475569",
                "primary_accent": "#00338D",
                "secondary_accent": "#0091DA",
                "border_color": "#E2E8F0",
                "chart_palette": "corporate_blue",
            },
        },
    )
    assert bad_theme.status_code == 422

    # 2. WCAG AA contrast failure rejected (white text on white card)
    low_contrast = client.post(
        "/api/dashboards",
        json={
            "scope": "COMPANY",
            "company_id": cid,
            "name": "Low Contrast",
            "theme": {
                "preset_id": "custom",
                "mode": "light",
                "canvas_bg": "#FFFFFF",
                "card_bg": "#FFFFFF",
                "text_primary": "#E2E8F0",
                "text_muted": "#94A3B8",
                "primary_accent": "#00338D",
                "secondary_accent": "#0091DA",
                "border_color": "#E2E8F0",
                "chart_palette": "corporate_blue",
            },
        },
    )
    assert low_contrast.status_code == 422
    assert compute_wcag_contrast_ratio("#FFFFFF", "#0F172A") >= 4.5
    assert compute_wcag_contrast_ratio("#FFFFFF", "#E2E8F0") < 4.5

    # 3. Formula injection in dashboard name rejected
    formula_name = client.post(
        "/api/dashboards",
        json={"scope": "COMPANY", "company_id": cid, "name": "=CMD|'/C calc'!A0"},
    )
    assert formula_name.status_code == 422

    # 4. Prototype-pollution extra key rejected (extra="forbid")
    proto_res = client.post(
        "/api/dashboards",
        json={"scope": "COMPANY", "company_id": cid, "name": "Proto Test", "__proto__": {"admin": True}},
    )
    assert proto_res.status_code == 422

    # 5. Path traversal rejected
    trav_res = client.delete(f"/api/dashboards/..%2F..%2Fprofile?scope=COMPANY&company_id={cid}")
    assert trav_res.status_code in (400, 404, 422)


def test_cross_company_isolation():
    comps = company_manager.list_companies()
    if len(comps) < 2:
        pytest.skip("Need >= 2 companies to verify cross-company dashboard isolation.")
    cid_a = comps[0]["company_id"]
    cid_b = comps[1]["company_id"]

    res_a = client.post(
        "/api/dashboards",
        json={"scope": "COMPANY", "company_id": cid_a, "name": "Secret Alpha Board"},
    )
    assert res_a.status_code == 200
    dash_a_id = res_a.json()["dashboard"]["dashboard_id"]

    # Company B cannot update or delete Company A's dashboard
    upd_b = client.put(
        f"/api/dashboards/{dash_a_id}?scope=COMPANY&company_id={cid_b}",
        json={"company_id": cid_b, "name": "Hijacked"},
    )
    assert upd_b.status_code == 404

    del_b = client.delete(f"/api/dashboards/{dash_a_id}?scope=COMPANY&company_id={cid_b}")
    assert del_b.status_code == 404

    # Cleanup
    client.delete(f"/api/dashboards/{dash_a_id}?scope=COMPANY&company_id={cid_a}")


def test_data_hydration_client_safe_denomination_missing_refs_and_dynamic_steps(monkeypatch):
    cid = _first_company_id()

    # Standard hydration + denomination + client_safe_mode masking
    r_full = client.get(f"/api/dashboards/data?scope=COMPANY&company_id={cid}&denomination=million&client_safe_mode=false")
    assert r_full.status_code == 200
    full_data = r_full.json()
    assert full_data["company_found"] is True
    assert full_data["denomination"] == "million"
    assert full_data["provenance"] is not None
    assert full_data["telemetry"] is not None
    assert "deliverables" in full_data
    assert "total_nci_equity" in full_data["goodwill_summary"]
    assert "total_monetary_exposure" in full_data["exceptions"]
    assert full_data["close_automation"]["stage_modes"]
    assert len(full_data["telemetry"]["step_latencies"]) >= len(PIPELINE_STEPS)
    first_stage_tel = full_data["telemetry"]["step_latencies"][0]
    assert "cost_usd" in first_stage_tel and "cost_inr" in first_stage_tel and "execution_mode" in first_stage_tel

    r_safe = client.get(f"/api/dashboards/data?scope=COMPANY&company_id={cid}&client_safe_mode=true")
    assert r_safe.status_code == 200
    safe_data = r_safe.json()
    assert safe_data["provenance"] is None
    assert safe_data["telemetry"] is None
    assert safe_data["close_automation"]["stage_modes"]

    # Defensive fallback for deleted/renamed entity & run without 500
    r_missing = client.get(
        f"/api/dashboards/data?scope=COMPANY&company_id={cid}&run_id=non_existent_run_999&entity_scope=OLD_ENT"
    )
    assert r_missing.status_code == 200
    assert r_missing.json()["entity_scope"] == "ALL"
    assert r_missing.json()["notice"]

    # Dynamic StepRegistry 8th-step adaptation
    extra_step = PipelineStep(
        step_number=8,
        step_id="xbrl_filing",
        name="XBRL Filing",
        description="Regulatory tagging",
        node_id="xbrl",
        agent_role="XBRLAgent",
    )
    monkeypatch.setattr("fs_conso.core.step_registry.PIPELINE_STEPS", [*PIPELINE_STEPS, extra_step])
    r_8 = client.get(f"/api/dashboards/data?scope=COMPANY&company_id={cid}")
    assert r_8.status_code == 200
    assert len(r_8.json()["stages"]) == len(PIPELINE_STEPS) + 1

    # Portfolio scope
    r_port = client.get("/api/dashboards/data?scope=PORTFOLIO&client_safe_mode=false")
    assert r_port.status_code == 200
    assert r_port.json()["portfolio_kpis"]["total_clients"] >= 1


def test_ai_brief_honest_offline_never_fabricates_deterministic(monkeypatch):
    from fs_conso.config import AppConfig

    cid = _first_company_id()
    monkeypatch.setattr(AppConfig, "validate_api_key_strict", lambda self: False)

    res = client.post(
        "/api/dashboards/ai-brief",
        json={"scope": "COMPANY", "company_id": cid},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "OFFLINE"
    assert body["bullets"] == []
    assert "offline" in body["error"].lower()
