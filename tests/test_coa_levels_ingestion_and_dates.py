"""Comprehensive regression tests for N-level COA hierarchy, rollup placement,
round-trip COA export/re-import, run COA isolation, non-destructive multi-upload,
header-only dropdown profiles, "(Cr)" denomination safety, and full-date parsing.
"""

import io
import json
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
import openpyxl

from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.coa_parser import COAParser
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.date_parser import (
    evaluate_period_discrepancy,
    parse_full_date,
    reset_date_format_pref,
    set_date_format_pref,
)
from fs_conso.core.file_classifier import FileClassifier
from fs_conso.core.file_parser import FlexibleTBParser
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance
import fs_conso.web.app as web_app


def _build_nlevel_6_workbook_bytes() -> bytes:
    """Builds a 2-sheet Excel workbook with Level 6..Level 0 plus skipped-level NCI breakups & PL OCI."""
    wb = openpyxl.Workbook()
    ws_bs = wb.active
    ws_bs.title = "Balance Sheet"
    bs_headers = [
        "Account Code", "Account Description", "Level 0 Account", "FS Statement",
        "Level 6", "Level 5", "Level 4", "Level 3", "Level 2", "Level 1", "Rollup Operator",
    ]
    ws_bs.append(bs_headers)
    # 7-level hierarchy for PPE and skipped-level NCI breakup directly under Level 2 (no Level 1)
    ws_bs.append(["100000", "Assets", "", "BS", "Statement of Financial Position", "Assets", "Total Assets", "Assets", "", "", "+"])
    ws_bs.append(["110000", "Non-Current Assets", "", "BS", "", "", "", "Assets", "Non-Current Assets", "", "+"])
    ws_bs.append(["110100", "Property, Plant and Equipment", "", "BS", "", "", "", "Assets", "Non-Current Assets", "Property, Plant and Equipment", "+"])
    ws_bs.append(["A110101", "Land & Buildings", "Land & Buildings", "BS", "", "", "", "Assets", "Non-Current Assets", "Property, Plant and Equipment", "+"])
    ws_bs.append(["120400", "Cash and cash equivalents", "", "BS", "", "", "", "Assets", "Current Assets", "Cash and cash equivalents", "+"])
    ws_bs.append(["A120401", "Bank Current Account", "Bank Current Account", "BS", "", "", "", "Assets", "Current Assets", "Cash and cash equivalents", "+"])

    ws_bs.append(["200000", "Equity", "", "BS", "Statement of Financial Position", "Equity & Liabilities", "Equity", "Equity", "", "", "+"])
    ws_bs.append(["210100", "Share Capital", "", "BS", "", "", "", "Equity", "Owners Equity", "Share Capital", "+"])
    ws_bs.append(["E210101", "Equity Share Capital", "Equity Share Capital", "BS", "", "", "", "Equity", "Owners Equity", "Share Capital", "+"])

    # NCI rollup at Level 2 with 7 Level 0 breakup accounts directly attached (NO Level 1!)
    ws_bs.append(["220000", "Non-controlling interest", "", "BS", "", "", "", "Equity", "Non-controlling interest", "", "+"])
    for idx in range(1, 8):
        ws_bs.append([
            f"E2200000{idx}",
            f"NCI Breakup Component {idx}",
            f"NCI Breakup Component {idx}",
            "BS", "", "", "", "Equity", "Non-controlling interest", "", "-" if idx == 2 else "+",
        ])

    ws_pl = wb.create_sheet("Profit and Loss")
    ws_pl.append(bs_headers)
    ws_pl.append(["400000", "Income", "", "PL", "", "", "", "Income", "", "", "+"])
    ws_pl.append(["410100", "Revenue from operations", "", "PL", "", "", "", "Income", "Operating Income", "Revenue from operations", "+"])
    ws_pl.append(["I410101", "Product Sales", "Product Sales", "PL", "", "", "", "Income", "Operating Income", "Revenue from operations", "+"])
    ws_pl.append(["500000", "Expenses", "", "PL", "", "", "", "Expenses", "", "", "+"])
    ws_pl.append(["540100", "Employee benefits expense", "", "PL", "", "", "", "Expenses", "Operating Expenses", "Employee benefits expense", "-"])
    ws_pl.append(["X540101", "Salaries & Wages", "Salaries & Wages", "PL", "", "", "", "Expenses", "Operating Expenses", "Employee benefits expense", "-"])
    ws_pl.append(["600000", "Other Comprehensive Income", "", "PL", "", "", "", "Other Comprehensive Income", "", "", "+"])
    ws_pl.append(["610100", "Items that will not be reclassified", "", "PL", "", "", "", "Other Comprehensive Income", "Revaluation Reserve OCI", "Remeasurement Gains", "+"])
    ws_pl.append(["O610101", "Actuarial Gain OCI", "Actuarial Gain OCI", "PL", "", "", "", "Other Comprehensive Income", "Revaluation Reserve OCI", "Remeasurement Gains", "+"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_nlevel_coa_no_l0_promotion_and_exact_statement_fidelity():
    """Verifies N-level hierarchy, no L0->L1 promotion on skipped NCI breakups, OCI kept in PL, and informational-only Rollup Operator."""
    coa_bytes = _build_nlevel_6_workbook_bytes()
    coa = COAParser.parse_file(coa_bytes, "nlevel_coa.xlsx")

    # Verify levels up to Level 6 captured
    assert coa.max_level() >= 6
    it_assets = coa.get_item("100000")
    assert it_assets is not None
    assert it_assets.get_levels_map().get(6) == "Statement of Financial Position"
    assert it_assets.is_level_0 is False

    # Verify all 7 NCI breakup accounts remain Level 0 and are NOT promoted to Level 1
    for idx in range(1, 8):
        nci_it = coa.get_item(f"E2200000{idx}")
        assert nci_it is not None
        assert nci_it.is_level_0 is True

    # Build format preview: NCI breakup accounts must NOT appear in BS rows; only 220000 Non-controlling interest appears!
    fmts = FinancialStatementBuilder.build_coa_statement_formats(coa)
    bs_titles = [r["title"] for r in fmts["balance_sheet"]["rows"]]
    pl_titles = [r["title"] for r in fmts["profit_and_loss"]["rows"]]

    for idx in range(1, 8):
        assert f"NCI Breakup Component {idx}" not in bs_titles
        assert f"NCI Breakup Component {idx}" not in pl_titles
    assert "Non-controlling interest" in bs_titles
    # OCI uploaded in PL stays in PL and does NOT leak into BS
    assert "Remeasurement Gains" in pl_titles
    assert "Remeasurement Gains" not in bs_titles
    # Level 6..Level 4 headers preserved
    assert "Statement of Financial Position" in bs_titles

    # Verify BS/PL mathematical aggregation ignores Rollup Operator ("-") and uses pure TB signs
    ctb = ConsolidatedTrialBalance(
        period="2025-03-31",
        currency="INR",
        entity_codes=["P1"],
        rows=[
            ConsolidatedRow(account_code="A110101", account_description="Land & Buildings", classification=AccountClassification.ASSET, entity_translated_amounts={"P1": 500.0}, total_entities=500.0, consolidated_total=500.0),
            ConsolidatedRow(account_code="A120401", account_description="Bank Current Account", classification=AccountClassification.ASSET, entity_translated_amounts={"P1": 200.0}, total_entities=200.0, consolidated_total=200.0),
            ConsolidatedRow(account_code="E210101", account_description="Equity Share Capital", classification=AccountClassification.EQUITY, entity_translated_amounts={"P1": -300.0}, total_entities=-300.0, consolidated_total=-300.0),
            ConsolidatedRow(account_code="E22000001", account_description="NCI 1", classification=AccountClassification.EQUITY, entity_translated_amounts={"P1": -50.0}, total_entities=-50.0, consolidated_total=-50.0),
            ConsolidatedRow(account_code="E22000002", account_description="NCI 2", classification=AccountClassification.EQUITY, entity_translated_amounts={"P1": -50.0}, total_entities=-50.0, consolidated_total=-50.0),
            ConsolidatedRow(account_code="I410101", account_description="Product Sales", classification=AccountClassification.INCOME, entity_translated_amounts={"P1": -600.0}, total_entities=-600.0, consolidated_total=-600.0),
            ConsolidatedRow(account_code="X540101", account_description="Salaries & Wages", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 300.0}, total_entities=300.0, consolidated_total=300.0),
        ],
        net_consolidated_total=0.0,
    )
    bs_bottom = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, rollup_total_placement="bottom")
    assert bs_bottom["is_balanced"] is True
    assert bs_bottom["total_assets"] == 700.0
    nci_leaf = next(r for r in bs_bottom["rows"] if r["title"] == "Non-controlling interest" and not r["is_header"])
    assert nci_leaf["values"]["consolidated_net"] == 100.0  # -(-50 + -50) = 100 (ignores Rollup Operator "-")

    pl_bottom = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, rollup_total_placement="bottom")
    sal_row = next(r for r in pl_bottom["rows"] if r["title"] == "Employee benefits expense")
    assert sal_row["values"]["consolidated_net"] == 300.0  # Positive expense, never inverted by "-" operator


def test_top_inline_rollup_placement_and_excel_formulas(tmp_path: Path):
    """Verifies top_inline placement suppresses child Total footer rows & emits Excel SUM formulas on section headers."""
    coa_bytes = _build_nlevel_6_workbook_bytes()
    coa = COAParser.parse_file(coa_bytes, "nlevel_coa.xlsx")
    fmts_inline = FinancialStatementBuilder.build_coa_statement_formats(coa, rollup_total_placement="top_inline")
    bs_rows = fmts_inline["balance_sheet"]["rows"]
    assert not any(r.get("is_total") for r in bs_rows)
    assert any(r.get("is_inline_total") for r in bs_rows)

    ctb = ConsolidatedTrialBalance(
        period="2025-03-31",
        currency="INR",
        entity_codes=["P1"],
        rows=[
            ConsolidatedRow(account_code="A110101", account_description="Land & Buildings", classification=AccountClassification.ASSET, entity_translated_amounts={"P1": 400.0}, total_entities=400.0, consolidated_total=400.0),
            ConsolidatedRow(account_code="E210101", account_description="Equity Share Capital", classification=AccountClassification.EQUITY, entity_translated_amounts={"P1": -400.0}, total_entities=-400.0, consolidated_total=-400.0),
        ],
        net_consolidated_total=0.0,
    )
    hier = EntityHierarchy(parent_code="P1", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P1", entity_name="Parent", input_currency="INR", is_parent=True))
    out_xlsx = tmp_path / "top_inline.xlsx"
    writer = ExcelReportWriter(coa, hier, FXRateTable(), rollup_total_placement="top_inline")
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=None,
        consolidated_tb=ctb,
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws_bs = wb["Balance_Sheet"]
    formulas = [ws_bs.cell(row=r, column=5).value for r in range(4, ws_bs.max_row + 1)]
    wb.close()
    assert any(isinstance(f, str) and ("=SUM(" in f or "+" in f) for f in formulas)


def test_template_existing_coa_download_roundtrip_and_run_snapshot_isolation(tmp_path: Path, monkeypatch):
    """Tests onboarding template download, existing COA download -> edit -> re-upload, and run coa_snapshot isolation."""
    cm = CompanyManager(workspaces_dir=tmp_path / "ws")
    monkeypatch.setattr(web_app, "company_manager", cm)
    monkeypatch.setattr(web_app.run_manager, "company_manager", cm)
    web_app.session.initialize_company(None)
    client = TestClient(web_app.app)

    # 1. Onboarding blank template contains 2 sheets and Level 6..Level 0
    tpl_res = client.get("/api/companies/coa-template")
    assert tpl_res.status_code == 200
    wb_tpl = openpyxl.load_workbook(io.BytesIO(tpl_res.content))
    assert "Balance Sheet" in wb_tpl.sheetnames
    assert "Profit and Loss" in wb_tpl.sheetnames
    hdrs = [str(wb_tpl["Balance Sheet"].cell(row=1, column=c).value or "") for c in range(1, 15)]
    assert "Level 6" in hdrs and "Level 0" in hdrs and "Rollup Operator" in hdrs
    wb_tpl.close()

    # 2. Create company profile
    nlevel_bytes = _build_nlevel_6_workbook_bytes()
    create_res = client.post(
        "/api/companies/create",
        data={
            "profile_json": json.dumps({
                "company_name": "NLevel Group Ltd",
                "company_code": "NLVL",
                "reporting_currency": "INR",
                "number_of_subsidiaries": 0,
                "subsidiaries": [],
                "auto_fetch_logo": False,
                "rollup_total_placement": "top_inline",
            })
        },
        files={"coa_file": ("nlevel.xlsx", nlevel_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert create_res.status_code == 200
    comp_id = create_res.json()["company"]["company_id"]
    assert create_res.json()["company"]["rollup_total_placement"] == "top_inline"

    # 3. Create Run 1 BEFORE editing COA (captures coa_snapshot #1)
    r1 = client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2025-03-31", "run_name": "Run One"}).json()["run"]

    # 4. Download existing COA, introduce small edit, and re-upload to company profile
    dl_res = client.get(f"/api/companies/{comp_id}/coa/download")
    assert dl_res.status_code == 200
    wb_dl = openpyxl.load_workbook(io.BytesIO(dl_res.content))
    ws_bs = wb_dl["Balance Sheet"]
    ws_bs.append(["A120499", "Newly Added Term Deposit", "Newly Added Term Deposit", "BS", "", "", "", "Assets", "Current Assets", "Cash and cash equivalents", "+"])
    edit_buf = io.BytesIO()
    wb_dl.save(edit_buf)
    wb_dl.close()

    upd_res = client.put(
        f"/api/companies/{comp_id}",
        data={
            "profile_json": json.dumps({
                "company_name": "NLevel Group Ltd",
                "company_code": "NLVL",
                "reporting_currency": "INR",
                "number_of_subsidiaries": 0,
                "subsidiaries": [],
                "auto_fetch_logo": False,
                "rollup_total_placement": "top_inline",
            })
        },
        files={"coa_file": ("edited_coa.xlsx", edit_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert upd_res.status_code == 200
    prof_after = cm.get_company(comp_id)
    assert prof_after.group_coa.get_item("A120499") is not None

    # 5. Verify Run 1 kept original snapshot WITHOUT A120499, while new Run 2 inherits A120499
    r1_loaded = web_app.run_manager.get_run(r1["run_id"], comp_id)
    assert r1_loaded["state"]["coa_snapshot"]["items"].get("A120499") is None

    r2 = client.post("/api/runs/create", json={"company_id": comp_id, "run_date": "2025-03-31", "run_name": "Run Two"}).json()["run"]
    r2_loaded = web_app.run_manager.get_run(r2["run_id"], comp_id)
    assert r2_loaded["state"]["coa_snapshot"]["items"].get("A120499") is not None


def test_full_date_parsing_mmdd_preference_and_cr_header_fix():
    """Verifies 2025-03-31 never becomes FY 2002-2003, MM/DD vs DD/MM disambiguation, and Balance (Cr) != Crores."""
    # Bug fix 1: ISO 2025-03-31 vs 2025-03-31 must MATCH (never FY 2002-2003!)
    st1, det1 = evaluate_period_discrepancy("Trial_Balance_2025-03-31.xlsx 2025-03-31", "2025-03-31")
    assert st1 == "MATCH"
    assert "2002" not in (det1 or "") and "2003" not in (det1 or "")

    # Bug fix 2: Explicit calendar date 31 December 2025 is NEVER coerced to 31-Mar-2025
    st2, det2 = evaluate_period_discrepancy("Trial Balance as of 31 December 2025", "31-Mar-2025")
    assert st2 == "MISMATCH"
    assert "2025-12-31" in (det2 or "")

    # Bug fix 3: FY 2024-25 matches 31-Mar-2025 cutoff
    st3, _ = evaluate_period_discrepancy("Annual TB FY 2024-25", "31-Mar-2025")
    assert st3 == "MATCH"

    # Bug fix 4: Settings MM/DD vs DD/MM disambiguation
    assert parse_full_date("03/04/2025", "DD/MM") == date(2025, 4, 3)
    tok = set_date_format_pref("MM/DD/YYYY hh:mm A")
    try:
        assert parse_full_date("03/04/2025") == date(2025, 3, 4)
    finally:
        reset_date_format_pref(tok)

    # Bug fix 5: "(Cr)" means Credit, NOT Crores (10,000,000x)
    denom, mult, _ = FileClassifier._detect_denomination(
        sample_rows=[["GL Code", "Description", "Debit", "Balance (Cr)"], ["1001", "Cash", "100", "0"]],
        sheet_name="TB",
        filename="tb.xlsx",
        entity_currency="INR",
        reporting_currency="INR",
    )
    assert denom == "UNITS" and mult == 1.0

    # Genuine "(INR Cr)" still detects CRORES
    denom_cr, mult_cr, _ = FileClassifier._detect_denomination(
        sample_rows=[["GL Code", "Description", "Amount (INR Cr)"], ["1001", "Cash", "10"]],
        sheet_name="TB",
        filename="tb.xlsx",
        entity_currency="INR",
        reporting_currency="INR",
    )
    assert denom_cr == "CRORES" and mult_cr == 10000000.0


def test_incremental_fx_upload_preserves_prior_entities_and_clean_headers(tmp_path: Path, monkeypatch):
    """Uploading TBs then FX separately must never nullify prior entities, and dropdown headers must contain zero data rows."""
    cm = CompanyManager(workspaces_dir=tmp_path / "ws")
    monkeypatch.setattr(web_app, "company_manager", cm)
    monkeypatch.setattr(web_app.run_manager, "company_manager", cm)
    web_app.session.initialize_company(None)
    client = TestClient(web_app.app)

    hier = EntityHierarchy(parent_code="P1", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P1", entity_name="Parent India", input_currency="INR", is_parent=True, consolidation_method="Parent"))
    hier.add_entity(LegalEntity(entity_code="S1", entity_name="US Sub", input_currency="USD", parent_entity_code="P1", holding_percentage=1.0))

    prof = cm.create_company("inc_test", "Incremental Corp", reporting_currency="INR", company_code="P1", current_period="2025-03-31")
    prof.entity_hierarchy = hier
    prof.group_coa = COAParser.parse_file(_build_nlevel_6_workbook_bytes(), "coa.xlsx")
    cm.save_company(prof)
    web_app.session.initialize_company("inc_test", load_samples=False)
    web_app.session.state.period = "2025-03-31"

    def _tb_bytes(sheet_title: str, cash_amt: float) -> bytes:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_title
        ws.append(["GL Code", "Particulars", "Closing Balance", "IC_Tag", "Counterparty"])
        ws.append(["A120401", "Cash in hand", cash_amt, "N", ""])
        ws.append(["E210101", "Share Capital", -cash_amt, "N", ""])
        b = io.BytesIO()
        wb.save(b)
        wb.close()
        return b.getvalue()

    fx_wb = openpyxl.Workbook()
    ws_fx = fx_wb.active
    ws_fx.title = "FX_Rates"
    ws_fx.append(["Currency Pair", "As On Date", "Closing Rate", "Average Rate", "Historical Rate"])
    ws_fx.append(["USD/INR", "2025-03-31", 85.0, 84.0, 82.0])
    fx_buf = io.BytesIO()
    fx_wb.save(fx_buf)
    fx_wb.close()

    # Step A: Upload Parent & Sub 1 TBs first
    r_b1 = client.post(
        "/api/upload-batch",
        files=[
            ("files", ("P1_TB_2025-03-31.xlsx", _tb_bytes("P1", 1000.0), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("files", ("S1_TB_2025-03-31.xlsx", _tb_bytes("S1", 200.0), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
        data={"period": "2025-03-31", "use_deterministic": "true", "use_ai": "false", "mode": "append"},
    )
    assert r_b1.status_code == 200
    st1 = r_b1.json()["approval_state"]
    assert st1["parent"]["filename"] == "P1_TB_2025-03-31.xlsx"
    assert st1["subsidiaries"][0]["filename"] == "S1_TB_2025-03-31.xlsx"
    assert st1["parent"]["date_status"] == "MATCH"

    # Genuine headers only — data row values like "Cash in hand" must NEVER be in available_columns!
    p_cols = st1["parent"]["available_columns"]
    assert "IC_Tag" in p_cols
    assert "Cash in hand" not in p_cols
    assert "A120401" not in p_cols

    # Step B: Upload FX Rates separately via single-entity upload -> MUST NOT nullify P1 or S1!
    r_fx = client.post(
        "/api/pipeline/single-entity-upload",
        files={"file": ("FX_2025-03-31.xlsx", fx_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"entity_code": "FX_RATES", "period": "2025-03-31", "use_deterministic": "true", "use_ai": "false"},
    )
    assert r_fx.status_code == 200
    st2 = r_fx.json()["approval_state"]
    assert st2["parent"]["filename"] == "P1_TB_2025-03-31.xlsx"
    assert st2["subsidiaries"][0]["filename"] == "S1_TB_2025-03-31.xlsx"
    assert st2["fx_rates"]["matched"] is True

    # Step C: Also test single_entity_upload with 'parent' replacement preserves S1 & FX
    r_par = client.post(
        "/api/pipeline/single-entity-upload",
        files={"file": ("P1_New.xlsx", _tb_bytes("P1", 1200.0), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"entity_code": "parent", "period": "2025-03-31", "use_deterministic": "true", "use_ai": "false"},
    )
    assert r_par.status_code == 200
    st3 = r_par.json()["approval_state"]
    assert st3["parent"]["filename"] == "P1_New.xlsx"
    assert st3["subsidiaries"][0]["filename"] == "S1_TB_2025-03-31.xlsx"
    assert st3["fx_rates"]["matched"] is True


def test_missing_header_dynamic_ai_completeness_no_l0_fabrication_and_pnl_sequencing(tmp_path: Path):
    """Tests MHEL-style V2 COA: missing Col D header soft warning, AI completeness recovery,
    L0==L1 recognition, strict no-L0-fabrication for L1-only rows, OCI sub-group retention,
    and Bottom Total vs Top Headline Inline P&L/BS sequencing + Excel formulas."""
    from fs_conso.core.coa_ingestor import DualEngineCOAIngestor

    wb = openpyxl.Workbook()
    ws_bs = wb.active
    ws_bs.title = "Balance Sheet"
    ws_bs.append(["Account Code", "Level 4", "Level 3", "Level 2", "Level 1", "Level 0", "Account Type"])
    ws_bs.append(["BS", "Balance Sheet", None, None, None, None, None])
    ws_bs.append(["Total Assets", "Total Assets", None, None, None, None, "Asset"])
    ws_bs.append(["100000", None, "ASSETS", None, None, None, "Asset"])
    ws_bs.append(["110000", None, None, "Non-current assets", None, None, "Asset"])
    ws_bs.append(["110002", None, None, None, "Capital work-in-progress", None, "Asset"])
    ws_bs.append(["A11000201", None, None, None, None, "Capital work-in-progress", "Asset"])
    ws_bs.append(["Equity and Liabilities", "Total Equity and Liabilities", None, None, None, None, "Equity"])
    ws_bs.append(["200000", None, "Equity", None, None, None, "Equity"])
    ws_bs.append(["210001", None, None, "Owners Equity", "Equity share capital", None, "Equity"])
    ws_bs.append(["E21000101", None, None, None, None, "Equity share capital", "Equity"])
    ws_bs.append(["300000", None, "Liabilities", None, None, None, "Liability"])
    ws_bs.append(["310002", None, None, "Non-current liabilities", "Lease liabilities", None, "Liability"])
    ws_bs.append(["L31000201", None, None, None, None, "Lease Liabilities", "Liability"])

    ws_pl = wb.create_sheet("Profit and Loss")
    # Intentional missing header in Column D (None between Level 5 and Level 3)
    ws_pl.append(["Account Code", "Level 5", "Level 4", None, "Level 2", "Level 1", "Level 0", "Account Type"])
    ws_pl.append(["IS", "Income Statement", None, None, None, None, None, None])
    ws_pl.append(["P&L", None, "Profit for the Year", None, None, None, None, "Income"])
    ws_pl.append(["PBT", None, None, "Profit Before Tax", None, None, None, "Income"])
    ws_pl.append(["PL600000", None, None, None, "Profit before share of loss of equity accounted investee, exceptional", None, None, "Income"])
    ws_pl.append(["400000", None, None, None, None, "Income", None, "Income"])  # intentionally test nested Income/Expenses
    # Actually place Income & Expenses beneath PL600000 as L2->L1 or L3->L1
    ws_pl.delete_rows(6, 1)
    ws_pl.append(["PL600000", None, None, "Profit before share of loss of equity accounted investee, exceptional", None, None, None, "Income"])
    ws_pl.delete_rows(6, 1)
    # Clean 6-level P&L hierarchy: L5=Profit for the Year, L4=Profit Before Tax, L3(Col D missing)=Profit before..., L2=Income/Expenses, L1=Lines, L0=GLs
    ws_pl.delete_rows(2, ws_pl.max_row)
    ws_pl.append(["IS", "Income Statement", None, None, None, None, None, None])
    ws_pl.append(["P&L", "Profit for the Year", None, None, None, None, None, "Income"])
    ws_pl.append(["PBT", None, "Profit Before Tax", None, None, None, None, "Income"])
    ws_pl.append(["PL600000", None, None, "Profit before share of loss of equity accounted investee, exceptional", None, None, None, "Income"])
    ws_pl.append(["400000", None, None, None, "Income", None, None, "Income"])
    ws_pl.append(["410001", None, None, None, None, "Revenue from operations", None, "Income"])
    ws_pl.append(["I41000101", None, None, None, None, None, "Hospital Services", "Income"])
    ws_pl.append(["I41000102", None, None, None, None, None, "Pharmacy Sales", "Income"])
    ws_pl.append(["500000", None, None, None, "Expenses", None, None, "Expense"])
    ws_pl.append(["510001", None, None, None, None, "Operating supplies", None, "Expense"])
    ws_pl.append(["X51000101", None, None, None, None, None, "Pharmacy Items - exp", "Expense"])
    ws_pl.append(["510007", None, None, "Share of loss of equity accounted investee", None, None, None, "Expense"])
    ws_pl.append(["X51000701", None, None, None, None, None, "Share of profit/(loss) of equity accounted investee", "Expense"])
    ws_pl.append(["R86", None, "Total Tax expense", None, None, None, None, "Expense"])
    ws_pl.append(["510009", None, None, None, None, "Current tax", None, "Expense"])
    ws_pl.append(["X51000901", None, None, None, None, None, "Current Income Tax", "Expense"])
    ws_pl.append(["OCI", "Other comprehensive income", None, None, None, None, None, "Equity"])
    ws_pl.append(["610001", None, None, None, "Items that will not be reclassified subsequently to profit and loss:", None, None, "Equity"])
    ws_pl.append(["O61000101", None, None, None, None, "Remeasurement of defined benefit plans", None, "Equity"])
    ws_pl.append(["610002", None, None, None, "Items that will be reclassified subsequently to profit and loss:", None, None, "Equity"])
    ws_pl.append(["O61000201", None, None, None, None, "Exchange differences on translation of foreign operations", None, "Equity"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    bs_accounts = [
        {"account_code": "BS", "account_name": "Balance Sheet", "is_divider": True, "fs_statement": "BS", "is_level_0": False},
        {"account_code": "Total Assets", "account_name": "Total Assets", "levels": {"4": "Total Assets"}, "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "100000", "account_name": "ASSETS", "levels": {"3": "ASSETS"}, "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110000", "account_name": "Non-current assets", "levels": {"2": "Non-current assets"}, "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110002", "account_name": "Capital work-in-progress", "levels": {"1": "Capital work-in-progress"}, "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "A11000201", "account_name": "Capital work-in-progress", "level_0_account": "Capital work-in-progress", "account_type": "Asset", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "Equity and Liabilities", "account_name": "Total Equity and Liabilities", "levels": {"4": "Total Equity and Liabilities"}, "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "200000", "account_name": "Equity", "levels": {"3": "Equity"}, "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "210001", "account_name": "Equity share capital", "levels": {"2": "Owners Equity", "1": "Equity share capital"}, "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "E21000101", "account_name": "Equity share capital", "level_0_account": "Equity share capital", "account_type": "Equity", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "300000", "account_name": "Liabilities", "levels": {"3": "Liabilities"}, "account_type": "Liability", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "310002", "account_name": "Lease liabilities", "levels": {"2": "Non-current liabilities", "1": "Lease liabilities"}, "account_type": "Liability", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "L31000201", "account_name": "Lease Liabilities", "level_0_account": "Lease Liabilities", "account_type": "Liability", "fs_statement": "BS", "is_level_0": True},
    ]
    pl_accounts_pass1 = [
        {"account_code": "IS", "account_name": "Income Statement", "is_divider": True, "fs_statement": "PL", "is_level_0": False},
        {"account_code": "P&L", "account_name": "Profit for the Year", "levels": {"5": "Profit for the Year"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "PBT", "account_name": "Profit Before Tax", "levels": {"4": "Profit Before Tax"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "PL600000", "account_name": "Profit before share of loss of equity accounted investee, exceptional", "levels": {"3": "Profit before share of loss of equity accounted investee, exceptional"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "400000", "account_name": "Income", "levels": {"2": "Income"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "410001", "account_name": "Revenue from operations", "levels": {"1": "Revenue from operations"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "I41000101", "account_name": "Hospital Services", "level_0_account": "Hospital Services", "account_type": "Income", "fs_statement": "PL", "is_level_0": True},
        # Intentionally omit I41000102 in pass 1 to verify completeness audit recovery!
        {"account_code": "500000", "account_name": "Expenses", "levels": {"2": "Expenses"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510001", "account_name": "Operating supplies", "levels": {"1": "Operating supplies"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000101", "account_name": "Pharmacy Items - exp", "level_0_account": "Pharmacy Items - exp", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "510007", "account_name": "Share of loss of equity accounted investee", "levels": {"3": "Share of loss of equity accounted investee"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000701", "account_name": "Share of profit/(loss) of equity accounted investee", "level_0_account": "Share of profit/(loss) of equity accounted investee", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "R86", "account_name": "Total Tax expense", "levels": {"4": "Total Tax expense"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510009", "account_name": "Current tax", "levels": {"1": "Current tax"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000901", "account_name": "Current Income Tax", "level_0_account": "Current Income Tax", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "OCI", "account_name": "Other comprehensive income", "levels": {"5": "Other comprehensive income"}, "account_type": "Equity", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "610001", "account_name": "Items that will not be reclassified subsequently to profit and loss:", "levels": {"2": "Items that will not be reclassified subsequently to profit and loss:"}, "account_type": "Equity", "fs_statement": "PL", "is_level_0": False},
        # Even if AI mistakenly sets is_level_0=True on O61000101, ingestor must enforce strict no-L0-fabrication because Excel Level 0 is blank!
        {"account_code": "O61000101", "account_name": "Remeasurement of defined benefit plans", "levels": {"1": "Remeasurement of defined benefit plans"}, "account_type": "Equity", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "610002", "account_name": "Items that will be reclassified subsequently to profit and loss:", "levels": {"2": "Items that will be reclassified subsequently to profit and loss:"}, "account_type": "Equity", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "O61000201", "account_name": "Exchange differences on translation of foreign operations", "levels": {"1": "Exchange differences on translation of foreign operations"}, "account_type": "Equity", "fs_statement": "PL", "is_level_0": True},
    ]

    class _FakeResp:
        def __init__(self, payload):
            self.text = json.dumps(payload)
            self.usage_metadata = None

    class _FakeModels:
        def generate_content(self, model: str, contents: str, config=None):
            if "MISSED ROWS" in contents:
                return _FakeResp({"accounts": [{"account_code": "I41000102", "account_name": "Pharmacy Sales", "level_0_account": "Pharmacy Sales", "account_type": "Income", "fs_statement": "PL", "is_level_0": True}]})
            if "Worksheet: 'Balance Sheet'" in contents:
                return _FakeResp({"accounts": bs_accounts})
            return _FakeResp({"accounts": pl_accounts_pass1})

    class _FakeClient:
        models = _FakeModels()

    coa, tel = DualEngineCOAIngestor.ingest(buf.getvalue(), "mhel_v2.xlsx", gemini_client=_FakeClient())

    # 1. Resolved Col D header stays out of noisy warnings banner and appears in concise 3-bullet summary
    assert tel.get("soft_warnings", []) == []
    assert len(tel.get("summary_bullets", [])) == 3
    assert any("L3" in b for b in tel.get("summary_bullets", []))
    # 2. Completeness audit recovered missed row I41000102 across BS & P&L
    assert coa.get_item("I41000102") is not None
    assert tel["verification"]["has_discrepancy"] is False

    # 3. L0 == L1 recognition & strict no-L0-fabrication for L1-only OCI rows
    l0_codes = coa.get_level_0_codes()
    assert "A11000201" in l0_codes
    assert "L31000201" in l0_codes
    assert "O61000101" not in l0_codes
    assert "O61000201" not in l0_codes
    assert coa.get_item("O61000101").is_level_0 is False

    # 4. Empty L0 COA returns [] from get_level_0_items (never promotes L1/L2)
    no_l0_coa = ChartOfAccounts()
    no_l0_coa.add_item(COAItem(account_code="110001", account_name="PPE", level_1="PPE", fs_statement="BS"))
    assert no_l0_coa.get_level_0_items() == []

    # 5. OCI sub-groups preserved in nlevel_PL and Bottom vs Top Inline P&L/BS math & ordering
    ctb = ConsolidatedTrialBalance(
        period="2026-03-31",
        currency="INR",
        entity_codes=["P1"],
        rows=[
            ConsolidatedRow(account_code="A11000201", account_description="CWIP", classification=AccountClassification.ASSET, entity_translated_amounts={"P1": 550.0}, total_entities=550.0, consolidated_total=550.0),
            ConsolidatedRow(account_code="E21000101", account_description="Share Capital", classification=AccountClassification.EQUITY, entity_translated_amounts={"P1": 0.0}, total_entities=0.0, consolidated_total=0.0),
            ConsolidatedRow(account_code="L31000201", account_description="Lease Liabilities", classification=AccountClassification.LIABILITY, entity_translated_amounts={"P1": -100.0}, total_entities=-100.0, consolidated_total=-100.0),
            ConsolidatedRow(account_code="I41000101", account_description="Hospital Services", classification=AccountClassification.INCOME, entity_translated_amounts={"P1": -700.0}, total_entities=-700.0, consolidated_total=-700.0),
            ConsolidatedRow(account_code="I41000102", account_description="Pharmacy Sales", classification=AccountClassification.INCOME, entity_translated_amounts={"P1": -300.0}, total_entities=-300.0, consolidated_total=-300.0),
            ConsolidatedRow(account_code="X51000101", account_description="Pharmacy Items - exp", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 400.0}, total_entities=400.0, consolidated_total=400.0),
            ConsolidatedRow(account_code="X51000701", account_description="Share of loss", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 50.0}, total_entities=50.0, consolidated_total=50.0),
            ConsolidatedRow(account_code="X51000901", account_description="Current Income Tax", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 100.0}, total_entities=100.0, consolidated_total=100.0),
        ],
        net_consolidated_total=0.0,
    )

    bs_b = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, rollup_total_placement="bottom")
    assert bs_b["is_balanced"] is True
    bs_titles_b = [r["title"] for r in bs_b["rows"]]
    assert not any("TOTAL TOTAL" in t.upper() for t in bs_titles_b)

    pl_b = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, rollup_total_placement="bottom")
    pl_titles_b = [r["title"] for r in pl_b["rows"]]
    assert not any("TOTAL TOTAL" in t.upper() for t in pl_titles_b)
    # In bottom mode, Income comes BEFORE Profit Before Tax, and Profit for the Year comes AFTER Tax!
    assert pl_titles_b.index("Income") < pl_titles_b.index("Profit Before Tax") < pl_titles_b.index("Profit for the Year")
    assert "Items that will not be reclassified subsequently to profit and loss:" in pl_titles_b
    assert "Items that will be reclassified subsequently to profit and loss:" in pl_titles_b
    assert next(r for r in pl_b["rows"] if r.get("tag") == "PBT")["values"]["consolidated_net"] == 550.0
    assert next(r for r in pl_b["rows"] if r.get("tag") == "PAT")["values"]["consolidated_net"] == 450.0

    pl_t = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, rollup_total_placement="top_inline")
    pl_titles_t = [r["title"] for r in pl_t["rows"]]
    # In top_inline mode, Profit for the Year -> Profit Before Tax -> Income -> Revenue from operations
    assert pl_titles_t.index("Profit for the Year") < pl_titles_t.index("Profit Before Tax") < pl_titles_t.index("Income") < pl_titles_t.index("Revenue from operations")
    assert next(r for r in pl_t["rows"] if r.get("tag") == "PAT")["is_inline_total"] is True
    assert next(r for r in pl_t["rows"] if r.get("tag") == "PAT")["values"]["consolidated_net"] == 450.0
    assert next(r for r in pl_t["rows"] if r.get("tag") == "PBT")["values"]["consolidated_net"] == 550.0

    # 6. Verify Excel formulas in both bottom and top_inline modes
    hier = EntityHierarchy(parent_code="P1", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P1", entity_name="Parent", input_currency="INR", is_parent=True))
    for mode in ("bottom", "top_inline"):
        out_p = tmp_path / f"mhel_{mode}.xlsx"
        writer = ExcelReportWriter(coa, hier, FXRateTable(), rollup_total_placement=mode)
        writer.write_workbook(out_p, [], [], None, ctb)
        wb_out = openpyxl.load_workbook(out_p, data_only=False)
        ws_p = wb_out["Profit_and_Loss"]
        pbt_f = [ws_p.cell(r, 5).value for r in range(4, ws_p.max_row + 1) if ws_p.cell(r, 1).value == "Profit Before Tax"]
        pat_f = [ws_p.cell(r, 5).value for r in range(4, ws_p.max_row + 1) if ws_p.cell(r, 1).value == "Profit for the Year"]
        wb_out.close()
        assert pbt_f and isinstance(pbt_f[0], str) and pbt_f[0].startswith("=")
        assert pat_f and isinstance(pat_f[0], str) and pat_f[0].startswith("=")


def test_mhel_shifted_pnl_schema_architect_trailing_cols_and_pre_exceptional_subtotal(tmp_path: Path):
    """Verifies exact MHEL COA shape:
    - Trailing scratchpad cols M/N/O ignored cleanly (no 78 unmapped cell false warnings)
    - Col B ('Level 4' banner 'Income Statement') -> L5 divider
    - Col C ('Level 3' 'Profit for the Year') -> L4
    - Col D (blank header 'Profit Before Tax' / 'Tax Expense') -> L3 even if chunk LLM shifts it to L1
    - Col E ('Income', 'Expenses', 'Profit before share of loss of equity accounted investee, exceptional') -> L2
    - Pre-exceptional running subtotal math exact in both bottom and top_inline modes + Excel formulas.
    """
    from fs_conso.core.coa_ingestor import DualEngineCOAIngestor

    wb = openpyxl.Workbook()
    ws_bs = wb.active
    ws_bs.title = "Balance Sheet"
    ws_bs.append(["Account Code", "Level 4", "Level 3", "Level 2", "Level 1", "Level 0", "Account Type"])
    ws_bs.append(["BS", "Balance Sheet", None, None, None, None, None])
    ws_bs.append(["100000", None, "ASSETS", None, None, None, "Asset"])
    ws_bs.append(["110000", None, None, "Non-current assets", "Property, plant and equipment", None, "Asset"])
    ws_bs.append(["A11000101", None, None, None, None, "Freehold Land", "Asset"])
    ws_bs.append(["200000", None, "Equity", "Owners Equity", "Equity share capital", None, "Equity"])
    ws_bs.append(["E21000101", None, None, None, None, "Equity share capital", "Equity"])

    ws_pl = wb.create_sheet("Profit and Loss")
    # Replicate exact MHEL sheet: blank Col D header + trailing scratchpad cols M, N, O!
    hdr = ["Account Code", "Level 4", "Level 3", None, "Level 2", "Level 1", "Level 0", "Account Type", None, None, None, None, None, None, None]
    ws_pl.append(hdr)
    ws_pl.cell(row=2, column=1, value="IS"); ws_pl.cell(row=2, column=2, value="Income Statement")
    ws_pl.cell(row=3, column=1, value="P&L"); ws_pl.cell(row=3, column=3, value="Profit for the Year"); ws_pl.cell(row=3, column=8, value="Income")
    ws_pl.cell(row=4, column=1, value="PBT"); ws_pl.cell(row=4, column=4, value="Profit Before Tax"); ws_pl.cell(row=4, column=8, value="Income")
    ws_pl.cell(row=5, column=1, value="400000"); ws_pl.cell(row=5, column=5, value="Income"); ws_pl.cell(row=5, column=8, value="Income")
    ws_pl.cell(row=6, column=1, value="410001"); ws_pl.cell(row=6, column=6, value="Revenue from operations"); ws_pl.cell(row=6, column=8, value="Income")
    ws_pl.cell(row=7, column=1, value="I41000101"); ws_pl.cell(row=7, column=7, value="Hospital Services"); ws_pl.cell(row=7, column=8, value="Income")
    ws_pl.cell(row=8, column=1, value="500000"); ws_pl.cell(row=8, column=5, value="Expenses"); ws_pl.cell(row=8, column=8, value="Expense")
    ws_pl.cell(row=9, column=1, value="510001"); ws_pl.cell(row=9, column=6, value="Operating supplies"); ws_pl.cell(row=9, column=8, value="Expense")
    ws_pl.cell(row=10, column=1, value="X51000101"); ws_pl.cell(row=10, column=7, value="Medical Consumables"); ws_pl.cell(row=10, column=8, value="Expense")
    ws_pl.cell(row=11, column=1, value="PL600000"); ws_pl.cell(row=11, column=5, value="Profit before share of loss of equity accounted investee, exceptional"); ws_pl.cell(row=11, column=8, value="Expense")
    ws_pl.cell(row=12, column=1, value="510007"); ws_pl.cell(row=12, column=6, value="Share of loss of equity accounted investee"); ws_pl.cell(row=12, column=8, value="Expense")
    ws_pl.cell(row=13, column=1, value="X51000701"); ws_pl.cell(row=13, column=7, value="Share of profit/(loss) of equity accounted investee"); ws_pl.cell(row=13, column=8, value="Expense")
    ws_pl.cell(row=14, column=1, value="510008"); ws_pl.cell(row=14, column=6, value="Exceptional items"); ws_pl.cell(row=14, column=8, value="Expense")
    ws_pl.cell(row=15, column=1, value="X51000801"); ws_pl.cell(row=15, column=7, value="Impairment Reversal"); ws_pl.cell(row=15, column=8, value="Expense")
    ws_pl.cell(row=16, column=1, value="R86"); ws_pl.cell(row=16, column=4, value="Tax Expense"); ws_pl.cell(row=16, column=8, value="Expense")
    ws_pl.cell(row=17, column=1, value="510009"); ws_pl.cell(row=17, column=6, value="Current tax"); ws_pl.cell(row=17, column=8, value="Expense")
    ws_pl.cell(row=18, column=1, value="X51000901"); ws_pl.cell(row=18, column=7, value="Current Income Tax"); ws_pl.cell(row=18, column=8, value="Expense")
    # Populate trailing scratchpad notes in columns M (13), N (14), O (15) across multiple rows!
    for r_i in range(2, 19):
        ws_pl.cell(row=r_i, column=13, value=f"Scratchpad note {r_i}")
        ws_pl.cell(row=r_i, column=14, value="Internal Check")
        ws_pl.cell(row=r_i, column=15, value="v2")

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    bs_accounts = [
        {"account_code": "BS", "account_name": "Balance Sheet", "is_divider": True, "fs_statement": "BS", "is_level_0": False},
        {"account_code": "100000", "account_name": "ASSETS", "levels": {"3": "ASSETS"}, "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "110000", "account_name": "Non-current assets", "levels": {"2": "Non-current assets", "1": "Property, plant and equipment"}, "account_type": "Asset", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "A11000101", "account_name": "Freehold Land", "level_0_account": "Freehold Land", "account_type": "Asset", "fs_statement": "BS", "is_level_0": True},
        {"account_code": "200000", "account_name": "Equity", "levels": {"3": "Equity", "2": "Owners Equity", "1": "Equity share capital"}, "account_type": "Equity", "fs_statement": "BS", "is_level_0": False},
        {"account_code": "E21000101", "account_name": "Equity share capital", "level_0_account": "Equity share capital", "account_type": "Equity", "fs_statement": "BS", "is_level_0": True},
    ]
    # Intentionally scramble LLM chunk level numbers (e.g. putting PBT at L1!) to prove Schema Architect overrides them cleanly!
    pl_accounts = [
        {"account_code": "IS", "account_name": "Income Statement", "is_divider": True, "fs_statement": "PL", "is_level_0": False},
        {"account_code": "P&L", "account_name": "Profit for the Year", "levels": {"3": "Profit for the Year"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "PBT", "account_name": "Profit Before Tax", "levels": {"1": "Profit Before Tax"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "400000", "account_name": "Income", "levels": {"3": "Income"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "410001", "account_name": "Revenue from operations", "levels": {"1": "Revenue from operations"}, "account_type": "Income", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "I41000101", "account_name": "Hospital Services", "level_0_account": "Hospital Services", "account_type": "Income", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "500000", "account_name": "Expenses", "levels": {"3": "Expenses"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510001", "account_name": "Operating supplies", "levels": {"1": "Operating supplies"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000101", "account_name": "Medical Consumables", "level_0_account": "Medical Consumables", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "PL600000", "account_name": "Profit before share of loss of equity accounted investee, exceptional", "levels": {"2": "Profit before share of loss of equity accounted investee, exceptional"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510007", "account_name": "Share of loss of equity accounted investee", "levels": {"1": "Share of loss of equity accounted investee"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000701", "account_name": "Share of profit/(loss) of equity accounted investee", "level_0_account": "Share of profit/(loss) of equity accounted investee", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "510008", "account_name": "Exceptional items", "levels": {"1": "Exceptional items"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000801", "account_name": "Impairment Reversal", "level_0_account": "Impairment Reversal", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
        {"account_code": "R86", "account_name": "Tax Expense", "levels": {"1": "Tax Expense"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "510009", "account_name": "Current tax", "levels": {"1": "Current tax"}, "account_type": "Expense", "fs_statement": "PL", "is_level_0": False},
        {"account_code": "X51000901", "account_name": "Current Income Tax", "level_0_account": "Current Income Tax", "account_type": "Expense", "fs_statement": "PL", "is_level_0": True},
    ]

    class _FakeResp:
        def __init__(self, payload):
            self.text = json.dumps(payload)
            self.usage_metadata = None

    class _FakeModels:
        def generate_content(self, model: str, contents: str, config=None):
            if "Chart of Accounts Schema Architect" in contents:
                return _FakeResp({
                    "columns": {
                        "A": {"role": "account_code", "level": None, "is_divider_only": False},
                        "B": {"role": "divider_level", "level": 5, "is_divider_only": True},
                        "C": {"role": "level_4", "level": 4, "is_divider_only": False},
                        "D": {"role": "level_3", "level": 3, "is_divider_only": False},
                        "E": {"role": "level_2", "level": 2, "is_divider_only": False},
                        "F": {"role": "level_1", "level": 1, "is_divider_only": False},
                        "G": {"role": "level_0_account", "level": 0, "is_divider_only": False},
                        "H": {"role": "account_type", "level": None, "is_divider_only": False},
                    },
                    "resolution_note": "Mapped Profit and Loss Col D->L3, shifted C->L4 and B->L5 (IS divider).",
                })
            if "Worksheet: 'Balance Sheet'" in contents:
                return _FakeResp({"accounts": bs_accounts})
            return _FakeResp({"accounts": pl_accounts})

    class _FakeClient:
        models = _FakeModels()

    coa, tel = DualEngineCOAIngestor.ingest(buf.getvalue(), "MHEL_COA.xlsx", gemini_client=_FakeClient())

    # 1. Trailing cols M, N, O ignored -> ZERO missed_data_cells, ZERO noisy soft warnings
    assert tel["soft_warnings"] == []
    assert tel["verification"]["has_discrepancy"] is False
    pl_rep = next(r for r in tel["verification"]["sheets"] if r["sheet"] == "Profit and Loss")
    assert pl_rep["missed_data_cells"] == 0
    assert len(tel["summary_bullets"]) == 3
    assert any("M" in b for b in tel["summary_bullets"])

    # 2. Enforced AI Schema Architect levels: P&L=L4, PBT=L3, Income=L2 (never PBT=L1!)
    assert coa.get_item("P&L").get_levels_map() == {4: "Profit for the Year"}
    assert coa.get_item("PBT").get_levels_map() == {3: "Profit Before Tax"}
    assert coa.get_item("400000").get_levels_map() == {2: "Income"}
    assert coa.get_item("PL600000").get_levels_map() == {2: "Profit before share of loss of equity accounted investee, exceptional"}
    assert coa.get_item("R86").get_levels_map() == {3: "Tax Expense"}
    assert coa.get_item("IS") is None  # IS banner skipped as L5 divider

    # 3. Verify pre-exceptional subtotal math & ordering in BOTH bottom and top_inline modes!
    ctb = ConsolidatedTrialBalance(
        period="2026-03-31",
        currency="INR",
        entity_codes=["P1"],
        rows=[
            ConsolidatedRow(account_code="A11000101", account_description="Land", classification=AccountClassification.ASSET, entity_translated_amounts={"P1": 420.0}, total_entities=420.0, consolidated_total=420.0),
            ConsolidatedRow(account_code="E21000101", account_description="Capital", classification=AccountClassification.EQUITY, entity_translated_amounts={"P1": 0.0}, total_entities=0.0, consolidated_total=0.0),
            ConsolidatedRow(account_code="I41000101", account_description="Hospital Services", classification=AccountClassification.INCOME, entity_translated_amounts={"P1": -1000.0}, total_entities=-1000.0, consolidated_total=-1000.0),
            ConsolidatedRow(account_code="X51000101", account_description="Medical Consumables", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 400.0}, total_entities=400.0, consolidated_total=400.0),
            ConsolidatedRow(account_code="X51000701", account_description="Share of profit/(loss)", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 50.0}, total_entities=50.0, consolidated_total=50.0),
            ConsolidatedRow(account_code="X51000801", account_description="Impairment Reversal", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 30.0}, total_entities=30.0, consolidated_total=30.0),
            ConsolidatedRow(account_code="X51000901", account_description="Current Income Tax", classification=AccountClassification.EXPENSE, entity_translated_amounts={"P1": 100.0}, total_entities=100.0, consolidated_total=100.0),
        ],
        net_consolidated_total=0.0,
    )

    for mode in ("bottom", "top_inline"):
        pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, rollup_total_placement=mode)
        titles = [r["title"] for r in pl["rows"]]
        pre_exc_row = next(r for r in pl["rows"] if "Profit before share of loss" in r["title"])
        pbt_row = next(r for r in pl["rows"] if r.get("tag") == "PBT")
        pat_row = next(r for r in pl["rows"] if r.get("tag") == "PAT")
        # Income (1000) - Operating Expenses (400) = 600; PBT = 600 - 50 - 30 = 520; PAT = 520 - 100 = 420
        assert pre_exc_row["values"]["consolidated_net"] == 600.0
        assert pbt_row["values"]["consolidated_net"] == 520.0
        assert pat_row["values"]["consolidated_net"] == 420.0
        if mode == "top_inline":
            assert titles.index("Profit for the Year") < titles.index("Profit Before Tax") < titles.index("Income") < titles.index("Revenue from operations")
        else:
            assert titles.index("Income") < titles.index("Profit before share of loss of equity accounted investee, exceptional") < titles.index("Share of loss of equity accounted investee") < titles.index("Profit Before Tax") < titles.index("Profit for the Year")


