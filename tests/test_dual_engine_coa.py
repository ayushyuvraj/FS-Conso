"""Tests for 2-sheet COA standard, Deterministic Quality Gate, COA AI Agent fallback, telemetry, and live BS/P&L preview."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import openpyxl

from fs_conso.config import config
from fs_conso.core.coa_ingestor import DualEngineCOAIngestor
from fs_conso.core.coa_parser import COAParser
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.web import app as web_app


def _make_nonstandard_level4_xlsx() -> bytes:
    """Builds a Manipal-style multi-sheet COA with Level 4, Line IS ('Income Statement'), and 'Profit for the Year'."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Chart of Accounts"
    ws.append(["Account Code", "Level 4", "Level 3", "Level 2", "Level 1", "Level 0"])
    ws.append(["BS", "Balance Sheet", None, None, None, None])
    ws.append(["100000", None, "ASSETS", None, None, None])
    ws.append(["110000", None, None, "Non-current assets", None, None])
    ws.append(["110001", None, None, None, "Property, plant and equipment", None])
    ws.append(["A11000101", None, None, None, None, "Land"])
    ws.append(["200000", None, "Equity", None, None, None])
    ws.append(["210001", None, None, None, "Equity share capital", None])
    ws.append(["E21000101", None, None, None, None, "Equity Share Capital"])
    ws.append(["IS", "Income Statement", None, None, None, None])
    ws.append(["P&L", None, "Profit for the Year", None, None, None])
    ws.append(["400000", None, None, "Income", None, None])
    ws.append(["410001", None, None, None, "Revenue from operations", None])
    ws.append(["I41000101", None, None, None, None, "Hospital Services"])
    ws.append(["500000", None, None, "Expenses", None, None])
    ws.append(["510001", None, None, None, "Employee benefits expense", None])
    ws.append(["X51000101", None, None, None, None, "Salaries and wages"])

    ws2 = wb.create_sheet("Naming of Subsidiaries")
    ws2.append(["Entity", "Code"])
    ws2.append(["Sub 1", "SUB1"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class _FakeGeminiClient:
    def __init__(self, accounts_payload):
        self.calls = 0
        self.payload = accounts_payload
        self.models = self

    def generate_content(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            text=json.dumps({"accounts": self.payload}),
            usage_metadata=SimpleNamespace(prompt_token_count=420, candidates_token_count=180),
        )


def test_standard_two_sheet_template_deterministic_and_preview():
    tpl_bytes = COAParser.generate_template_bytes()
    is_std, reasons, meta = COAParser.inspect_standard_two_sheet_format(tpl_bytes, "Base_Chart_of_Accounts_Template.xlsx")
    assert is_std is True
    assert reasons == []
    assert meta["sheet_names"] == ["Balance Sheet", "Profit and Loss"]

    coa, telemetry = DualEngineCOAIngestor.ingest(tpl_bytes, "standard.xlsx")
    assert telemetry["provenance"] == "DETERMINISTIC"
    assert telemetry["provenance_label"] == "Deterministic Match"
    assert telemetry["rerouted_to_agent"] is False
    assert telemetry["token_usage"]["total_tokens"] == 0
    assert telemetry["cost_usd"] == 0.0
    assert len(telemetry["stages"]) == 1
    assert telemetry["stages"][0]["node_id"] == "coa_ingestor_code"
    assert telemetry["stages"][0]["status"] == "PASSED"

    formats = FinancialStatementBuilder.build_coa_statement_formats(coa)
    assert formats["has_coa"] is True
    assert formats["balance_sheet"]["l1_count"] == 5
    assert formats["profit_and_loss"]["l1_count"] == 2
    assert formats["warnings"] == []


def test_nonstandard_level4_workbook_routes_to_coa_ai_agent_with_telemetry():
    nonstd_bytes = _make_nonstandard_level4_xlsx()
    is_std, reasons, _meta = COAParser.inspect_standard_two_sheet_format(nonstd_bytes, "custom_coa.xlsx")
    assert is_std is False
    assert len(reasons) >= 1

    fake_ai_rows = [
        {"account_code": "BS", "account_name": "Balance Sheet", "level_4": "Balance Sheet", "is_divider": True, "is_level_0": False, "fs_statement": "BS"},
        {"account_code": "100000", "account_name": "ASSETS", "level_3": "ASSETS", "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110000", "account_name": "Non-current assets", "level_2": "Non-current assets", "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110001", "account_name": "Property, plant and equipment", "level_1": "Property, plant and equipment", "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "A11000101", "account_name": "Land", "level_0_account": "Land", "account_type": "Asset", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "200000", "account_name": "Equity", "level_3": "Equity", "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "210001", "account_name": "Equity share capital", "level_1": "Equity share capital", "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "E21000101", "account_name": "Equity Share Capital", "level_0_account": "Equity Share Capital", "account_type": "Equity", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "IS", "account_name": "Income Statement", "level_4": "Income Statement", "is_divider": True, "is_level_0": False, "fs_statement": "PL"},
        {"account_code": "P&L", "account_name": "Profit for the Year", "level_3": "Profit for the Year", "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "400000", "account_name": "Income", "level_2": "Income", "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "410001", "account_name": "Revenue from operations", "level_1": "Revenue from operations", "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "I41000101", "account_name": "Hospital Services", "level_0_account": "Hospital Services", "account_type": "Income", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "500000", "account_name": "Expenses", "level_2": "Expenses", "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510001", "account_name": "Employee benefits expense", "level_1": "Employee benefits expense", "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000101", "account_name": "Salaries and wages", "level_0_account": "Salaries and wages", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
    ]
    fake_client = _FakeGeminiClient(fake_ai_rows)
    coa, telemetry = DualEngineCOAIngestor.ingest(nonstd_bytes, "custom_coa.xlsx", gemini_client=fake_client)

    assert fake_client.calls == 1
    assert "BS" not in coa.items and "IS" not in coa.items
    assert coa.get_item("I41000101").fs_statement == "PL"
    assert coa.get_item("X51000101").fs_statement == "PL"
    assert telemetry["provenance"] == "GEMINI_AI"
    assert telemetry["provenance_label"] == "AI Agent"
    assert telemetry["rerouted_to_agent"] is True
    assert telemetry["token_usage"]["total_tokens"] == 600
    assert telemetry["cost_usd"] > 0
    assert [s["node_id"] for s in telemetry["stages"]] == ["coa_ingestor_code", "coa_ingestor_agent"]

    formats = FinancialStatementBuilder.build_coa_statement_formats(coa)
    assert formats["balance_sheet"]["l1_count"] == 2
    assert formats["profit_and_loss"]["l1_count"] == 2
    assert formats["warnings"] == []


def test_nonstandard_coa_offline_raises_clean_actionable_error(monkeypatch):
    monkeypatch.setattr(type(config), "validate_api_key_strict", lambda self: False)
    nonstd_bytes = _make_nonstandard_level4_xlsx()
    try:
        DualEngineCOAIngestor.ingest(nonstd_bytes, "custom_coa.xlsx")
        assert False, "Expected ValueError when non-standard COA is ingested with AI offline"
    except ValueError as exc:
        msg = str(exc)
        assert "2-sheet" in msg and "API key" in msg


def test_hierarchy_tree_promotes_income_and_expenses_under_profit_for_year():
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="100000", account_name="ASSETS", level_3="ASSETS", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="110001", account_name="PPE", level_1="PPE", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="A11000101", account_name="Land", level_0_account="Land", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="P&L", account_name="Profit for the Year", level_3="Profit for the Year", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="400000", account_name="Income", level_2="Income", account_type=AccountClassification.INCOME, fs_statement="PL"))
    coa.add_item(COAItem(account_code="410001", account_name="Revenue", level_1="Revenue", account_type=AccountClassification.INCOME, fs_statement="PL"))
    coa.add_item(COAItem(account_code="I41000101", account_name="Sales", level_0_account="Sales", account_type=AccountClassification.INCOME, fs_statement="PL"))
    coa.add_item(COAItem(account_code="500000", account_name="Expenses", level_2="Expenses", account_type=AccountClassification.EXPENSE, fs_statement="PL"))
    coa.add_item(COAItem(account_code="510001", account_name="Staff Cost", level_1="Staff Cost", account_type=AccountClassification.EXPENSE, fs_statement="PL"))
    coa.add_item(COAItem(account_code="X51000101", account_name="Wages", level_0_account="Wages", account_type=AccountClassification.EXPENSE, fs_statement="PL"))

    tree = coa.get_hierarchy_tree()
    assert len(tree["BS"]) == 1
    assert len(tree["PL"]) == 2
    assert [n["title"] for n in tree["PL"]] == ["Income", "Expenses"]


def test_api_coa_preview_and_profile_create_reuse(tmp_path, monkeypatch):
    isolated_mgr = CompanyManager(workspaces_root=tmp_path / "workspaces")
    monkeypatch.setattr(web_app, "company_manager", isolated_mgr)
    web_app.session.initialize_company(None)
    client = TestClient(web_app.app)

    tpl_bytes = COAParser.generate_template_bytes()

    res_prev = client.post(
        "/api/companies/coa/preview",
        files={"coa_file": ("std_coa.xlsx", tpl_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_prev.status_code == 200
    pdata = res_prev.json()
    assert pdata["success"] is True
    assert pdata["preview_id"]
    assert pdata["provenance"] == "DETERMINISTIC"
    assert pdata["balance_sheet_format"]["l1_count"] == 5
    assert pdata["profit_and_loss_format"]["l1_count"] == 2

    profile_payload = {
        "company_name": "Preview Test Healthcare Ltd",
        "company_code": "PTHL",
        "reporting_currency": "INR",
        "number_of_subsidiaries": 0,
        "subsidiaries": [],
        "auto_fetch_logo": False,
    }
    res_create = client.post(
        "/api/companies/create",
        data={"profile_json": json.dumps(profile_payload), "coa_preview_id": pdata["preview_id"]},
    )
    assert res_create.status_code == 200
    cdata = res_create.json()
    assert cdata["company"]["coa_extraction_method"] == "DETERMINISTIC"
    assert cdata["company"]["coa_account_count"] == 7

    res_edit_prev = client.get(f"/api/companies/{cdata['company']['company_id']}/coa/preview")
    assert res_edit_prev.status_code == 200
    ep = res_edit_prev.json()
    assert ep["balance_sheet_format"]["l1_count"] == 5
    assert ep["profit_and_loss_format"]["l1_count"] == 2

    # Verify Company Profile Creation Audit Event captured
    res_ev = client.get("/api/audit/company-events")
    assert res_ev.status_code == 200
    events = res_ev.json()["events"]
    assert len(events) == 1
    ev0 = events[0]
    assert ev0["action"] == "COMPANY_CREATED"
    assert ev0["company_code"] == "PTHL"
    assert ev0["provenance"] == "DETERMINISTIC"
    assert ev0["token_usage"]["total_tokens"] == 0

    # Edit company metadata without replacing COA -> captures COMPANY_UPDATED audit event
    profile_payload["company_name"] = "Preview Test Healthcare Group"
    res_upd = client.put(
        f"/api/companies/{cdata['company']['company_id']}",
        data={"profile_json": json.dumps(profile_payload)},
    )
    assert res_upd.status_code == 200
    events_after = client.get("/api/audit/company-events").json()["events"]
    assert len(events_after) == 2
    assert events_after[0]["action"] == "COMPANY_UPDATED"
    assert events_after[0]["provenance"] == "METADATA_ONLY"
    assert any("Renamed company" in ch for ch in events_after[0]["changes"])

    # Drill-down detail endpoint for audit event
    res_det = client.get(f"/api/audit/company-events/{ev0['event_id']}")
    assert res_det.status_code == 200
    assert res_det.json()["event"]["stages"][0]["node_id"] == "coa_ingestor_code"


def test_audit_captures_coa_ai_agent_usage_on_company_create(tmp_path, monkeypatch):
    isolated_mgr = CompanyManager(workspaces_root=tmp_path / "workspaces")
    monkeypatch.setattr(web_app, "company_manager", isolated_mgr)
    web_app.session.initialize_company(None)
    client = TestClient(web_app.app)

    fake_ai_rows = [
        {"account_code": "BS", "account_name": "Balance Sheet", "level_4": "Balance Sheet", "is_divider": True, "is_level_0": False, "fs_statement": "BS"},
        {"account_code": "100000", "account_name": "ASSETS", "level_3": "ASSETS", "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110000", "account_name": "Non-current assets", "level_2": "Non-current assets", "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110001", "account_name": "Property, plant and equipment", "level_1": "Property, plant and equipment", "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "A11000101", "account_name": "Land", "level_0_account": "Land", "account_type": "Asset", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "200000", "account_name": "Equity", "level_3": "Equity", "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "210001", "account_name": "Equity share capital", "level_1": "Equity share capital", "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "E21000101", "account_name": "Equity Share Capital", "level_0_account": "Equity Share Capital", "account_type": "Equity", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "IS", "account_name": "Income Statement", "level_4": "Income Statement", "is_divider": True, "is_level_0": False, "fs_statement": "PL"},
        {"account_code": "P&L", "account_name": "Profit for the Year", "level_3": "Profit for the Year", "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "400000", "account_name": "Income", "level_2": "Income", "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "410001", "account_name": "Revenue from operations", "level_1": "Revenue from operations", "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "I41000101", "account_name": "Hospital Services", "level_0_account": "Hospital Services", "account_type": "Income", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "500000", "account_name": "Expenses", "level_2": "Expenses", "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510001", "account_name": "Employee benefits expense", "level_1": "Employee benefits expense", "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000101", "account_name": "Salaries and wages", "level_0_account": "Salaries and wages", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
    ]
    fake_client = _FakeGeminiClient(fake_ai_rows)
    orig_agent_fn = DualEngineCOAIngestor._run_gemini_agent_on_sheets.__func__
    monkeypatch.setattr(
        DualEngineCOAIngestor,
        "_run_gemini_agent_on_sheets",
        classmethod(lambda cls, sheets, filename, gate_reasons, gemini_client=None: orig_agent_fn(cls, sheets, filename, gate_reasons, gemini_client=fake_client)),
    )

    nonstd_bytes = _make_nonstandard_level4_xlsx()
    res_prev = client.post(
        "/api/companies/coa/preview",
        files={"coa_file": ("custom_mhel.xlsx", nonstd_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_prev.status_code == 200
    pdata = res_prev.json()
    assert pdata["provenance"] == "GEMINI_AI"

    profile_payload = {
        "company_name": "AI Audit Entity Ltd",
        "company_code": "AIAE",
        "reporting_currency": "INR",
        "number_of_subsidiaries": 0,
        "subsidiaries": [],
        "auto_fetch_logo": False,
    }
    res_create = client.post(
        "/api/companies/create",
        data={"profile_json": json.dumps(profile_payload), "coa_preview_id": pdata["preview_id"]},
    )
    assert res_create.status_code == 200

    res_ev = client.get("/api/audit/company-events?company_id=aiae")
    assert res_ev.status_code == 200
    ev = res_ev.json()["events"][0]
    assert ev["action"] == "COMPANY_CREATED"
    assert ev["provenance"] == "GEMINI_AI"
    assert ev["token_usage"]["total_tokens"] == 600
    assert ev["cost_usd"] > 0
    assert [s["node_id"] for s in ev["stages"]] == ["coa_ingestor_code", "coa_ingestor_agent"]

    # 1) Unapplied AI preview while editing still captures AI token & cost in Audit
    res_unapplied_prev = client.post(
        "/api/companies/coa/preview",
        data={"company_id": "aiae"},
        files={"coa_file": ("aborted_coa.xlsx", nonstd_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_unapplied_prev.status_code == 200
    events_after_unapplied = client.get("/api/audit/company-events?company_id=aiae").json()["events"]
    assert events_after_unapplied[0]["action"] == "COA_AI_PREVIEW"
    assert events_after_unapplied[0]["token_usage"]["total_tokens"] == 600

    # 2) Applied COA preview on update promotes pending preview cleanly and stores COA diff
    res_apply_prev = client.post(
        "/api/companies/coa/preview",
        data={"company_id": "aiae"},
        files={"coa_file": ("new_replaced_coa.xlsx", COAParser.generate_template_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_apply_prev.status_code == 200
    res_upd = client.put(
        "/api/companies/aiae",
        data={"profile_json": json.dumps(profile_payload), "coa_preview_id": res_apply_prev.json()["preview_id"]},
    )
    assert res_upd.status_code == 200
    events_after_upd = client.get("/api/audit/company-events?company_id=aiae").json()["events"]
    top_ev = events_after_upd[0]
    assert top_ev["action"] == "COMPANY_UPDATED"
    assert top_ev["action_label"] == "Company & COA Updated"
    assert top_ev["coa_changed"] is True
    assert top_ev["coa_diff"]["previous_filename"] == "custom_mhel.xlsx"
    assert top_ev["coa_diff"]["new_filename"] == "new_replaced_coa.xlsx"
    assert top_ev["coa_diff"]["added_count"] >= 1
    assert any("Replaced Base COA" in c for c in top_ev["changes"])

    # 3) Applied AI preview promotes matching COA_AI_PREVIEW in-place (no duplicate cost row)
    count_before = len(events_after_upd)
    res_ai_prev = client.post(
        "/api/companies/coa/preview",
        data={"company_id": "aiae"},
        files={"coa_file": ("replaced_ai_coa.xlsx", nonstd_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_ai_prev.status_code == 200
    ai_prev_id = res_ai_prev.json()["preview_id"]
    res_upd2 = client.put(
        "/api/companies/aiae",
        data={"profile_json": json.dumps(profile_payload), "coa_preview_id": ai_prev_id},
    )
    assert res_upd2.status_code == 200
    events_after_upd2 = client.get("/api/audit/company-events?company_id=aiae").json()["events"]
    assert len(events_after_upd2) == count_before + 1
    assert events_after_upd2[0]["action"] == "COMPANY_UPDATED"
    assert events_after_upd2[0]["provenance"] == "GEMINI_AI"
    assert events_after_upd2[0]["token_usage"]["total_tokens"] == 600
    assert events_after_upd2[0]["coa_diff"]["previous_filename"] == "new_replaced_coa.xlsx"
    assert events_after_upd2[0]["coa_diff"]["new_filename"] == "replaced_ai_coa.xlsx"


