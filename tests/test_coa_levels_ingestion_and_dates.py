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
