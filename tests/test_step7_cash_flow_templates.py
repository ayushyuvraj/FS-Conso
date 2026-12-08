"""Tests for Company-Level Reusable Cash Flow Formats, Run-Isolated Hydration & Excel Export Auto-Hydration."""

import io
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.cash_flow_template_manager import (
    CashFlowTemplateManager,
    strip_cash_flow_for_template,
)
from fs_conso.core.company_manager import CompanyManager
from fs_conso.models.cash_flow import (
    CashFlowAISuggestion,
    CashFlowLineItem,
    CashFlowOpeningConfig,
    CashFlowStatementState,
)
from fs_conso.models.coa import AccountClassification
from fs_conso.models.company import CompanyProfile
from fs_conso.models.disclosure import DisclosureCell


def _make_conso_tb(period: str, dep_amt: float, cash_amt: float) -> ConsolidatedTrialBalance:
    return ConsolidatedTrialBalance(
        period=period,
        currency="INR",
        entity_codes=["P1"],
        rows=[
            ConsolidatedRow(
                account_code="A1204",
                account_description="Cash and cash equivalents",
                classification=AccountClassification.ASSET,
                entity_translated_amounts={"P1": cash_amt},
                total_entities=cash_amt,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=cash_amt,
            ),
            ConsolidatedRow(
                account_code="5701",
                account_description="Depreciation and amortization expense",
                classification=AccountClassification.EXPENSE,
                entity_translated_amounts={"P1": dep_amt},
                total_entities=dep_amt,
                entity_eliminations={"P1": 0.0},
                eliminations=0.0,
                consolidated_total=dep_amt,
            ),
        ],
        net_consolidated_total=0.0,
    )


def _make_nontb_xlsx(val_b5: float) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PPE schedule"
    ws["A4"] = "Item"
    ws["B4"] = "Amount"
    ws["A5"] = "Additions"
    ws["B5"] = val_b5
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_strip_cash_flow_preserves_structure_and_clears_run_data(tmp_path: Path):
    cm = CompanyManager(workspaces_dir=tmp_path)
    cm.save_company(CompanyProfile(company_id="acme", company_code="ACME", company_name="Acme Ltd"))
    tm = CashFlowTemplateManager(company_mgr=cm)

    cf = CashFlowStatementState(
        items=[
            CashFlowLineItem(id="p1", section="CFO", order=0, title="Operating", source_type="PL", has_children=True, resolved_amount=999.0, remarks="Run 1 note"),
            CashFlowLineItem(id="c1", section="CFO", parent_id="p1", order=1, title="Dep", source_type="PL", statement_tag="DEP_EXP", resolved_amount=200.0, remarks="Dep remark"),
            CashFlowLineItem(
                id="p2",
                section="CFI",
                order=2,
                title="Capex",
                source_type="NON_TB",
                non_tb_workbook_id="wb_old_123",
                non_tb_sheet="PPE schedule",
                cell_formula="=-B5",
                source_denomination="lakh",
                raw_extracted_amount=-50.0,
                resolved_amount=-5000000.0,
                remarks="Q1 capex",
                ai_suggestion=CashFlowAISuggestion(sheet_name="PPE schedule", cell_formula="=-B5", denomination="lakh"),
            ),
        ],
        opening_cash=CashFlowOpeningConfig(source_type="MANUAL", manual_amount=500.0, resolved_amount=500.0, remarks="Q1 open"),
        initialized=True,
    )

    tpl = tm.save_template("acme", cf, source_run_id="acme_run_1")
    assert len(tpl.items) == 3
    assert tpl.items[0].resolved_amount == 0.0
    assert tpl.items[0].remarks == ""
    assert tpl.items[1].statement_tag == "DEP_EXP"
    assert tpl.items[1].parent_id == "p1"
    assert tpl.items[2].non_tb_workbook_id is None
    assert tpl.items[2].non_tb_sheet == "PPE schedule"
    assert tpl.items[2].cell_formula == "=-B5"
    assert tpl.items[2].source_denomination == "lakh"
    assert tpl.items[2].resolved_amount == 0.0
    assert tpl.items[2].ai_suggestion is None
    assert tpl.opening_cash.manual_amount == 0.0
    assert tpl.opening_cash.remarks == ""

    summaries = cm.list_companies()
    summary = next(s for s in summaries if s["company_id"] == "acme")
    assert summary["has_cash_flow_template"] is True


def test_company_cash_flow_template_lifecycle_across_runs(tmp_path: Path):
    import fs_conso.web.app as web_app
    from fs_conso.core.cash_flow_template_manager import CashFlowTemplateManager

    cm = CompanyManager(workspaces_dir=tmp_path)
    cm.save_company(CompanyProfile(company_id="comp_cf", company_code="CCF", company_name="CashFlow Corp"))
    tm = CashFlowTemplateManager(company_mgr=cm)

    orig_state = web_app.session.state
    orig_run_id = web_app.session.active_run_id
    orig_comp_id = web_app.session.active_company_id
    orig_cm = web_app.company_manager
    orig_tm = web_app.cash_flow_template_manager

    try:
        web_app.company_manager = cm
        web_app.cash_flow_template_manager = tm
        web_app.session.active_company_id = "comp_cf"
        web_app.session.active_run_id = None

        client = TestClient(web_app.app)

        # --- RUN 1: Creates initial Cash Flow format -> auto-saves Company Template ---
        web_app.session.state = ConsolidationState(
            company_id="comp_cf",
            period="31-Mar-2025",
            consolidated_tb=_make_conso_tb("31-Mar-2025", dep_amt=200.0, cash_amt=700.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
            note_disclosures={
                "PPE": {
                    "line_item_tag": "PPE",
                    "rows": [
                        [DisclosureCell(value="Item", data_type="text", is_header=True).model_dump(), DisclosureCell(value="Amt", data_type="text", is_header=True).model_dump()],
                        [DisclosureCell(value="Sale", data_type="text").model_dump(), DisclosureCell(value=50.0, computed_value=50.0, data_type="number").model_dump()],
                    ],
                }
            },
        )

        res_put1 = client.put(
            "/api/step7/cash-flow",
            json={
                "items": [
                    {"id": "p1", "section": "CFO", "parent_id": None, "order": 0, "title": "Operating Block", "source_type": "PL"},
                    {"id": "c1", "section": "CFO", "parent_id": "p1", "order": 1, "title": "Depreciation", "source_type": "PL", "statement_tag": "DEP_EXP", "remarks": "Run 1 dep"},
                    {"id": "p2", "section": "CFI", "parent_id": None, "order": 2, "title": "PPE Additions", "source_type": "NON_TB", "non_tb_sheet": "PPE schedule", "cell_formula": "=-B5", "source_denomination": "units", "remarks": "Run 1 capex"},
                    {"id": "p3", "section": "CFI", "parent_id": None, "order": 3, "title": "PPE Sale", "source_type": "SCHEDULE", "schedule_tag": "PPE", "cell_formula": "B2", "source_denomination": "units"},
                ],
                "opening_cash": {"source_type": "MANUAL", "manual_amount": 450.0, "remarks": "Run 1 opening"},
            },
        )
        assert res_put1.status_code == 200
        j1 = res_put1.json()
        assert j1["auto_saved_company_template"] is True
        assert j1["has_company_template"] is True
        assert j1["cash_flow"]["section_totals"]["CFO"] == pytest.approx(200.0)
        assert j1["cash_flow"]["section_totals"]["CFI"] == pytest.approx(50.0)

        # --- RUN 2: Fresh run with DIFFERENT numbers auto-loads Run 1's format & resolves Run 2's numbers ---
        web_app.session.state = ConsolidationState(
            company_id="comp_cf",
            period="31-Mar-2026",
            consolidated_tb=_make_conso_tb("31-Mar-2026", dep_amt=350.0, cash_amt=950.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
            note_disclosures={
                "PPE": {
                    "line_item_tag": "PPE",
                    "rows": [
                        [DisclosureCell(value="Item", data_type="text", is_header=True).model_dump(), DisclosureCell(value="Amt", data_type="text", is_header=True).model_dump()],
                        [DisclosureCell(value="Sale", data_type="text").model_dump(), DisclosureCell(value=90.0, computed_value=90.0, data_type="number").model_dump()],
                    ],
                }
            },
        )

        res_get2 = client.get("/api/step7/cash-flow")
        assert res_get2.status_code == 200
        j2 = res_get2.json()
        assert j2["auto_hydrated_now"] is True
        assert j2["cash_flow"]["loaded_from_template"] is True
        assert len(j2["cash_flow"]["items"]) == 4
        # Run 2's numbers only!
        assert j2["cash_flow"]["section_totals"]["CFO"] == pytest.approx(350.0)
        assert j2["cash_flow"]["section_totals"]["CFI"] == pytest.approx(90.0)
        assert j2["cash_flow"]["opening_cash"]["manual_amount"] == 0.0
        assert j2["cash_flow"]["opening_cash"]["remarks"] == ""
        p2_run2 = next(i for i in j2["cash_flow"]["items"] if i["id"] == "p2")
        assert p2_run2["non_tb_workbook_id"] is None
        assert p2_run2["non_tb_sheet"] == "PPE schedule"
        assert p2_run2["cell_formula"] == "=-B5"
        assert p2_run2["remarks"] == ""

        # Upload Run 2's Non-TB Excel using template hint -> hint matches cleanly
        with patch("fs_conso.core.cash_flow_engine.config.gemini_api_key", ""), \
             patch("fs_conso.config.AppConfig.reload_environment", lambda self: None), \
             patch.dict("os.environ", {"GEMINI_API_KEY": ""}, clear=False):
            res_up2 = client.post(
                "/api/step7/cash-flow/non-tb/upload",
                files={"file": ("q2_ppe.xlsx", _make_nontb_xlsx(120.0), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                data={"line_title": "PPE Additions", "section": "CFI", "hint_sheet": "PPE schedule", "hint_formula": "=-B5"},
            )
        assert res_up2.status_code == 200
        up2 = res_up2.json()
        assert up2["template_hint_matched"] is True
        assert up2["matched_sheet"] == "PPE schedule"
        assert up2["matched_formula"] == "=-B5"

        # Routine edit on Run 2 (add one-off item) MUST NOT overwrite Company Template
        run2_items = list(j2["cash_flow"]["items"]) + [
            {"id": "p_oneoff", "section": "CFF", "parent_id": None, "order": 4, "title": "One-off Debt", "source_type": "MANUAL", "manual_amount": 100.0}
        ]
        res_put2 = client.put("/api/step7/cash-flow", json={"items": run2_items, "opening_cash": j2["cash_flow"]["opening_cash"]})
        assert res_put2.status_code == 200
        assert res_put2.json()["auto_saved_company_template"] is False
        assert len(tm.get_template("comp_cf").items) == 4  # Still Run 1's 4-item template!

        # Explicit update saves Run 2's 5-item layout to Company Template
        res_tpl_save = client.post("/api/step7/cash-flow/template/save")
        assert res_tpl_save.status_code == 200
        assert res_tpl_save.json()["item_count"] == 5

        # Run 2 deletes all items -> initialized=True prevents resurrecting template on GET
        res_empty = client.put("/api/step7/cash-flow", json={"items": [], "opening_cash": {"source_type": "MANUAL", "manual_amount": 0.0}})
        assert res_empty.status_code == 200
        res_get2_empty = client.get("/api/step7/cash-flow")
        assert res_get2_empty.json()["auto_hydrated_now"] is False
        assert res_get2_empty.json()["cash_flow"]["items"] == []

        # Explicit Reload brings back the 5-item Company Template with Run 2's numbers
        res_reload = client.post("/api/step7/cash-flow/template/reload")
        assert res_reload.status_code == 200
        assert len(res_reload.json()["cash_flow"]["items"]) == 5
        assert res_reload.json()["cash_flow"]["section_totals"]["CFO"] == pytest.approx(350.0)

        # Finalized empty run MUST NOT auto-hydrate company template retroactively
        web_app.session.state = ConsolidationState(
            company_id="comp_cf",
            period="31-Mar-2024",
            consolidated_tb=_make_conso_tb("31-Mar-2024", dep_amt=100.0, cash_amt=500.0),
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
            is_finalized=True,
        )
        res_fin = client.get("/api/step7/cash-flow")
        assert res_fin.json()["auto_hydrated_now"] is False
        assert res_fin.json()["cash_flow"]["items"] == []
    finally:
        web_app.session.state = orig_state
        web_app.session.active_run_id = orig_run_id
        web_app.session.active_company_id = orig_comp_id
        web_app.company_manager = orig_cm
        web_app.cash_flow_template_manager = orig_tm
