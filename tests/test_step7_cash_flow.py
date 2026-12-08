"""Comprehensive tests for Step 7 Cash Flow Statement, Non-TB Multi-Sheet Arithmetic, Gemini AI Analyzer, API & Excel Export."""

import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.cash_flow_engine import (
    analyze_non_tb_with_gemini,
    compute_cash_flow_statement,
    evaluate_workbook_expression,
    parse_non_tb_workbook,
)
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.cash_flow import (
    CashFlowLineItem,
    CashFlowOpeningConfig,
    CashFlowStatementState,
)
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable


def _make_multi_sheet_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Operating Summary"
    ws1["B2"] = "Amounts in Lakhs"
    ws1["A3"] = "Particulars"
    ws1["B3"] = "Amount"
    ws1["A4"] = "Tax Paid"
    ws1["B4"] = -12.5
    ws1["A5"] = "Working Capital"
    ws1["B5"] = 25.0

    ws2 = wb.create_sheet("PPE schedule")
    ws2["A1"] = "PPE Movement (Lakhs)"
    ws2["A2"] = "Opening"
    ws2["B2"] = 100.0
    ws2["A3"] = "Additions"
    ws2["B3"] = 40.0
    ws2["A4"] = "Disposals"
    ws2["B4"] = 10.0

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_sample_conso_tb() -> ConsolidatedTrialBalance:
    rows = [
        ConsolidatedRow(
            account_code="A1204",
            account_description="Cash and cash equivalents",
            classification=AccountClassification.ASSET,
            entity_translated_amounts={"C2": 500.0, "S1": 200.0},
            total_entities=700.0,
            entity_eliminations={"C2": 0.0, "S1": 0.0},
            eliminations=0.0,
            consolidated_total=700.0,
        ),
        ConsolidatedRow(
            account_code="A1101",
            account_description="Property, plant and equipment",
            classification=AccountClassification.ASSET,
            entity_translated_amounts={"C2": 1000.0, "S1": 500.0},
            total_entities=1500.0,
            entity_eliminations={"C2": 0.0, "S1": 0.0},
            eliminations=0.0,
            consolidated_total=1500.0,
        ),
        ConsolidatedRow(
            account_code="4101",
            account_description="Revenue from operations",
            classification=AccountClassification.INCOME,
            entity_translated_amounts={"C2": -2000.0, "S1": -500.0},
            total_entities=-2500.0,
            entity_eliminations={"C2": 0.0, "S1": 0.0},
            eliminations=0.0,
            consolidated_total=-2500.0,
        ),
        ConsolidatedRow(
            account_code="5701",
            account_description="Depreciation and amortization expense",
            classification=AccountClassification.EXPENSE,
            entity_translated_amounts={"C2": 150.0, "S1": 50.0},
            total_entities=200.0,
            entity_eliminations={"C2": 0.0, "S1": 0.0},
            eliminations=0.0,
            consolidated_total=200.0,
        ),
    ]
    return ConsolidatedTrialBalance(
        period="31-Mar-2025",
        currency="INR",
        entity_codes=["C2", "S1"],
        rows=rows,
        net_consolidated_total=0.0,
    )


def test_parse_non_tb_workbook_preserves_exact_coordinates():
    wb = parse_non_tb_workbook(_make_multi_sheet_xlsx_bytes(), "movement.xlsx")
    assert wb.sheet_names == ["Operating Summary", "PPE schedule"]
    op_sheet = wb.sheets["Operating Summary"]
    # B2 must be at row index 1, col index 1 (exact Excel coordinate, untrimmed!)
    assert op_sheet.rows[1][1].value == "Amounts in Lakhs"
    assert op_sheet.rows[3][1].value == -12.5


def test_cross_sheet_and_intra_sheet_arithmetic_security():
    wb = parse_non_tb_workbook(_make_multi_sheet_xlsx_bytes(), "movement.xlsx")
    sheet_grids = {s: sh.rows for s, sh in wb.sheets.items()}

    # Intra-sheet arithmetic
    val1, err1 = evaluate_workbook_expression(sheet_grids, "=B4 + B5", default_sheet="Operating Summary")
    assert err1 is None and val1 == pytest.approx(12.5)

    # Cross-sheet arithmetic with quoted sheet names
    val2, err2 = evaluate_workbook_expression(
        sheet_grids,
        "='Operating Summary'!B5 - 'PPE schedule'!B3 + 'PPE schedule'!B4",
        default_sheet="Operating Summary",
    )
    assert err2 is None and val2 == pytest.approx(-5.0)

    # Multiplication
    val3, err3 = evaluate_workbook_expression(sheet_grids, "='PPE schedule'!B4 * 3", default_sheet="Operating Summary")
    assert err3 is None and val3 == pytest.approx(30.0)

    # SUM range across sheets
    val4, err4 = evaluate_workbook_expression(sheet_grids, "=SUM('PPE schedule'!B2:B4)", default_sheet="Operating Summary")
    assert err4 is None and val4 == pytest.approx(150.0)

    # Division by zero guard
    _, err_div = evaluate_workbook_expression(sheet_grids, "=B5 / 0", default_sheet="Operating Summary")
    assert err_div is not None

    # Unsafe formula injection blocked
    _, err_unsafe = evaluate_workbook_expression(sheet_grids, "=HYPERLINK(\"http://evil\", B4)", default_sheet="Operating Summary")
    assert err_unsafe is not None


def test_real_cash_flow_excel_file_parses():
    xlsx_path = Path("Cash_flow_from_BS_movements.xlsx")
    if not xlsx_path.exists():
        pytest.skip("Sample Cash_flow_from_BS_movements.xlsx not present")
    wb = parse_non_tb_workbook(xlsx_path.read_bytes(), xlsx_path.name)
    assert "PPE schedule" in wb.sheet_names
    grids = {s: sh.rows for s, sh in wb.sheets.items()}
    val, err = evaluate_workbook_expression(grids, "=B5 + B6", default_sheet="PPE schedule")
    assert err is None
    assert val == pytest.approx(2302.53 - 41.3, abs=0.01)


def test_gemini_non_tb_analyzer_mock_and_offline_fallback():
    wb = parse_non_tb_workbook(_make_multi_sheet_xlsx_bytes(), "movement.xlsx")

    # 1. Mocked Gemini AI response
    mock_resp = MagicMock()
    mock_resp.text = json.dumps({
        "sheet_name": "PPE schedule",
        "cell_formula": "-B3 + B4",
        "denomination": "lakh",
        "reasoning": "Additions and disposals in Lakhs on PPE schedule.",
        "confidence": 0.94,
    })
    mock_resp.usage_metadata = SimpleNamespace(prompt_token_count=120, candidates_token_count=35, total_token_count=155)

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_resp

    with patch("fs_conso.core.cash_flow_engine.config.gemini_api_key", "AIzaFakeKeyForTest123456"), \
         patch("google.genai.Client", return_value=mock_client):
        sug, usage, latency = analyze_non_tb_with_gemini(wb, line_title="Purchase of PPE", section="CFI", default_denomination="units")
        assert sug.ai_available is True
        assert sug.sheet_name == "PPE schedule"
        assert sug.cell_formula == "-B3 + B4"
        assert sug.denomination == "lakh"
        assert usage["total_tokens"] == 155
        assert latency >= 0.0

    # 2. Offline fallback when API key missing
    with patch("fs_conso.core.cash_flow_engine.config.gemini_api_key", ""), \
         patch("fs_conso.config.AppConfig.reload_environment", lambda self: None), \
         patch.dict("os.environ", {"GEMINI_API_KEY": ""}, clear=False):
        sug_off, usage_off, _ = analyze_non_tb_with_gemini(wb, line_title="Purchase of PPE", section="CFI", default_denomination="million")
        assert sug_off.ai_available is False
        assert sug_off.sheet_name == "Operating Summary"
        assert sug_off.cell_formula == ""
        assert sug_off.denomination == "million"
        assert usage_off["total_tokens"] == 0


def test_two_layer_hierarchy_denomination_scaling_and_reconciliation():
    conso_tb = _make_sample_conso_tb()
    bs = FinancialStatementBuilder.build_balance_sheet(conso_tb)
    pl = FinancialStatementBuilder.build_profit_and_loss(conso_tb)
    wb = parse_non_tb_workbook(_make_multi_sheet_xlsx_bytes(), "movement.xlsx")

    note_grids = {
        "PPE": [
            [DisclosureCell(value="Item", data_type="text", is_header=True), DisclosureCell(value="Amt", data_type="text", is_header=True)],
            [DisclosureCell(value="Addition", data_type="text"), DisclosureCell(value=3.0, computed_value=3.0, data_type="number")],
            [DisclosureCell(value="Sale", data_type="text"), DisclosureCell(value=1.0, computed_value=1.0, data_type="number")],
        ]
    }

    cf_state = CashFlowStatementState(
        items=[
            # Parent with children -> must sum children automatically
            CashFlowLineItem(id="p1", section="CFO", title="Operating Adjustments", source_type="BS", statement_tag="PPE"),
            CashFlowLineItem(id="c1", section="CFO", parent_id="p1", title="Depreciation", source_type="PL", statement_tag="DEP_EXP"),
            CashFlowLineItem(id="c2", section="CFO", parent_id="p1", title="Tax Paid (Lakhs)", source_type="NON_TB", non_tb_workbook_id=wb.workbook_id, non_tb_sheet="Operating Summary", cell_formula="B4", source_denomination="lakh"),
            # Childless parent using Schedule in thousands: (1 - 3) * 1000 = -2000
            CashFlowLineItem(id="p2", section="CFI", title="Net PPE Capex", source_type="SCHEDULE", schedule_tag="PPE", cell_formula="B3-B2", source_denomination="thousand"),
            # Financing manual
            CashFlowLineItem(id="p3", section="CFF", title="Proceeds from Debt", source_type="MANUAL", manual_amount=500.0),
        ],
        opening_cash=CashFlowOpeningConfig(source_type="MANUAL", manual_amount=100.0),
    )

    computed = compute_cash_flow_statement(
        cf_state=cf_state,
        bs_data=bs,
        pl_data=pl,
        workbooks={wb.workbook_id: wb},
        note_grids=note_grids,
        run_denomination="units",
    )

    p1 = next(i for i in computed.items if i.id == "p1")
    assert p1.has_children is True
    # c1 = 200.0 (Depreciation), c2 = -12.5 * 100,000 = -1,250,000.0
    assert p1.resolved_amount == pytest.approx(200.0 - 1250000.0)
    assert computed.section_totals["CFO"] == pytest.approx(-1249800.0)
    assert computed.section_totals["CFI"] == pytest.approx(-2000.0)
    assert computed.section_totals["CFF"] == pytest.approx(500.0)
    assert computed.net_cash_flow == pytest.approx(-1251300.0)
    assert computed.closing_cash == pytest.approx(-1251200.0)
    assert computed.bs_cash_balance == pytest.approx(700.0)
    assert computed.cash_variance == pytest.approx(-1251900.0)


def test_step7_cash_flow_api_and_excel_export(tmp_path: Path):
    import fs_conso.web.app as web_app

    conso_tb = _make_sample_conso_tb()
    orig_state = web_app.session.state
    orig_run_id = web_app.session.active_run_id
    orig_comp_id = web_app.session.active_company_id

    try:
        web_app.session.active_company_id = "company-p"
        web_app.session.active_run_id = None
        web_app.session.state = ConsolidationState(
            company_id="company-p",
            period="31-Mar-2025",
            consolidated_tb=conso_tb,
            current_step=7,
            completed_steps=[1, 2, 3, 4, 5, 6, 7],
            denomination="units",
            denomination_factor=1.0,
        )

        client = TestClient(web_app.app)

        # 1. GET initial empty Cash Flow
        res_get = client.get("/api/step7/cash-flow")
        assert res_get.status_code == 200
        d0 = res_get.json()
        assert d0["success"] is True
        assert d0["cash_flow"]["items"] == []
        assert any(b["tag"] == "CASH" for b in d0["bs_items"])
        assert any(p["tag"] == "DEP_EXP" for p in d0["pl_items"])

        # 2. Upload Non-TB Excel workbook
        with patch("fs_conso.core.cash_flow_engine.config.gemini_api_key", ""), \
             patch("fs_conso.config.AppConfig.reload_environment", lambda self: None), \
             patch.dict("os.environ", {"GEMINI_API_KEY": ""}, clear=False):
            res_up = client.post(
                "/api/step7/cash-flow/non-tb/upload",
                files={"file": ("movement.xlsx", _make_multi_sheet_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                data={"line_title": "Capex", "section": "CFI"},
            )
        assert res_up.status_code == 200
        up_json = res_up.json()
        wb_id = up_json["workbook"]["workbook_id"]
        assert "PPE schedule" in up_json["workbook"]["sheet_names"]

        # 3. Evaluate cross-sheet formula
        res_eval = client.post(
            "/api/step7/cash-flow/evaluate-formula",
            json={
                "mode": "NON_TB",
                "workbook_id": wb_id,
                "sheet_name": "Operating Summary",
                "formula": "='Operating Summary'!B5 - 'PPE schedule'!B3",
                "source_denomination": "units",
            },
        )
        assert res_eval.status_code == 200
        ev_json = res_eval.json()
        assert ev_json["success"] is True
        assert ev_json["raw_value"] == pytest.approx(-15.0)

        # 4. PUT Cash Flow hierarchy (CFO parent + child, CFI item, Opening Cash)
        res_put = client.put(
            "/api/step7/cash-flow",
            json={
                "items": [
                    {"id": "p1", "section": "CFO", "parent_id": None, "order": 0, "title": "Operating Block", "source_type": "PL"},
                    {"id": "c1", "section": "CFO", "parent_id": "p1", "order": 1, "title": "Depreciation Add-back", "source_type": "PL", "statement_tag": "DEP_EXP", "remarks": "From P&L"},
                    {"id": "p2", "section": "CFI", "parent_id": None, "order": 2, "title": "Capex Outflow", "source_type": "NON_TB", "non_tb_workbook_id": wb_id, "non_tb_sheet": "PPE schedule", "cell_formula": "=-B3", "source_denomination": "units", "remarks": "PPE Additions"},
                ],
                "opening_cash": {"source_type": "MANUAL", "manual_amount": 540.0, "remarks": "Opening Bank"},
            },
        )
        assert res_put.status_code == 200
        put_json = res_put.json()
        assert put_json["cash_flow"]["section_totals"]["CFO"] == pytest.approx(200.0)
        assert put_json["cash_flow"]["section_totals"]["CFI"] == pytest.approx(-40.0)
        assert put_json["cash_flow"]["net_cash_flow"] == pytest.approx(160.0)
        assert put_json["cash_flow"]["closing_cash"] == pytest.approx(700.0)
        assert put_json["cash_flow"]["cash_variance"] == pytest.approx(0.0)

        # 5. Finalize lock enforcement (403 on PUT / Upload)
        web_app.session.state.is_finalized = True
        res_locked = client.put("/api/step7/cash-flow", json={"items": [], "opening_cash": {}})
        assert res_locked.status_code == 403

        # 6. Excel Workbook Export contains formula-linked Cash_Flow_Statement sheet
        coa = ChartOfAccounts(items={"A1204": COAItem(account_code="A1204", account_name="Cash", account_type=AccountClassification.ASSET)})
        hierarchy = EntityHierarchy(entities={
            "C2": LegalEntity(entity_code="C2", entity_name="Parent", input_currency="INR", is_parent=True, holding_percentage=1.0),
            "S1": LegalEntity(entity_code="S1", entity_name="Sub 1", input_currency="INR", is_parent=False, holding_percentage=1.0),
        })
        writer = ExcelReportWriter(coa, hierarchy, FXRateTable(period="31-Mar-2025", reporting_currency="INR"))
        out_xlsx = tmp_path / "test_cfs_export.xlsx"
        writer.write_workbook(
            output_path=out_xlsx,
            raw_tbs=[],
            translated_tbs=[],
            elimination_result=EliminationResult(),
            consolidated_tb=conso_tb,
            audit_log=[],
            note_disclosures=[],
            cash_flow_statement=put_json["cash_flow"],
            non_tb_workbooks=web_app.session.state.non_tb_workbooks,
        )
        assert out_xlsx.exists()
        exported_wb = openpyxl.load_workbook(out_xlsx, data_only=False)
        assert "Cash_Flow_Statement" in exported_wb.sheetnames
        cfs_ws = exported_wb["Cash_Flow_Statement"]
        formulas = [str(cfs_ws.cell(r, 5).value or "") for r in range(1, cfs_ws.max_row + 1)]
        assert any(f.startswith("=SUM(") for f in formulas)
        assert any("Profit_and_Loss!" in f for f in formulas)
        assert any("Balance_Sheet!" in f for f in formulas)
        exported_wb.close()
    finally:
        web_app.session.state = orig_state
        web_app.session.active_run_id = orig_run_id
        web_app.session.active_company_id = orig_comp_id
