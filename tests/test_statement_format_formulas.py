"""Tests for StatementFormulaEngine, BS/PL row mutations, COA auto-promotion, and Step 7/Excel arithmetic formulas."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.coa_format_reconciler import COAFormatReconciler, FormatCompletenessVerifier
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.statement_formula import StatementFormulaEngine
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable
from fs_conso.models.statement_format import (
    FormatRowSpec,
    FormatRowStyle,
    StatementFormatBlueprint,
)


def _sample_coa() -> ChartOfAccounts:
    coa = ChartOfAccounts()
    items = [
        COAItem(
            account_code="A101",
            account_name="Land",
            levels={3: "Assets", 2: "Non-current assets", 1: "Property, plant and equipment"},
            level_0_account="Land",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        ),
        COAItem(
            account_code="A102",
            account_name="Cash at bank",
            levels={3: "Assets", 2: "Current assets", 1: "Cash and cash equivalents"},
            level_0_account="Cash at bank",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        ),
        COAItem(
            account_code="L101",
            account_name="Share capital",
            levels={3: "Equity and Liabilities", 2: "Equity", 1: "Equity share capital"},
            level_0_account="Share capital",
            account_type=AccountClassification.EQUITY,
            fs_statement="BS",
        ),
        COAItem(
            account_code="L201",
            account_name="Trade payables",
            levels={3: "Equity and Liabilities", 2: "Current liabilities", 1: "Trade payables"},
            level_0_account="Trade payables",
            account_type=AccountClassification.LIABILITY,
            fs_statement="BS",
        ),
        COAItem(
            account_code="I101",
            account_name="Product sales",
            levels={3: "Income", 2: "Revenue", 1: "Revenue from operations"},
            level_0_account="Product sales",
            account_type=AccountClassification.INCOME,
            fs_statement="PL",
        ),
        COAItem(
            account_code="E101",
            account_name="Direct materials",
            levels={3: "Expenses", 2: "Operating expenses", 1: "Cost of materials consumed"},
            level_0_account="Direct materials",
            account_type=AccountClassification.EXPENSE,
            fs_statement="PL",
        ),
        COAItem(
            account_code="E102",
            account_name="Employee salaries",
            levels={3: "Expenses", 2: "Operating expenses", 1: "Employee benefits expense"},
            level_0_account="Employee salaries",
            account_type=AccountClassification.EXPENSE,
            fs_statement="PL",
        ),
    ]
    for it in items:
        coa.add_item(it)
    return coa


def test_formula_engine_parse_format_and_security():
    rows = [
        FormatRowSpec(row_id="r_hdr", statement_type="PL", order=0, row_kind="section_header", title="P&L"),
        FormatRowSpec(row_id="r_rev", statement_type="PL", order=1, row_kind="line_item", title="Revenue", account_nature="Income"),
        FormatRowSpec(row_id="r_cogs", statement_type="PL", order=2, row_kind="line_item", title="COGS", account_nature="Expense"),
        FormatRowSpec(row_id="r_opex", statement_type="PL", order=3, row_kind="line_item", title="Opex", account_nature="Expense"),
        FormatRowSpec(row_id="r_gp", statement_type="PL", order=4, row_kind="subtotal", title="Gross Profit", account_nature="Income"),
        FormatRowSpec(row_id="r_margin", statement_type="PL", order=5, row_kind="calculated", title="Gross Margin %", account_nature="Income"),
    ]

    canon_sum, fcs = StatementFormulaEngine.parse_display_formula("=SUM(R2:R4)", rows, target_row_id="r_gp")
    assert canon_sum == "SUM(@{r_rev}:@{r_opex})"
    assert len(fcs) == 3

    canon_arith, fcs_arith = StatementFormulaEngine.parse_display_formula("=(R2 - R3) / R2 * 100", rows, target_row_id="r_margin")
    assert "@{r_rev}" in canon_arith and "@{r_cogs}" in canon_arith
    assert fcs_arith == []

    rows[4].formula_expression = canon_sum
    rows[5].formula_expression = canon_arith
    disp_sum, err1 = StatementFormulaEngine.format_display_formula(rows[4], rows)
    disp_arith, err2 = StatementFormulaEngine.format_display_formula(rows[5], rows)
    assert disp_sum == "=SUM(R2:R4)" and err1 is None
    assert disp_arith == "=(R2 - R3) / R2 * 100" and err2 is None

    # Insert a spacer at position 1: display references automatically shift R2->R3, R3->R4, R4->R5!
    spacer = FormatRowSpec(row_id="r_sp", statement_type="PL", order=1, row_kind="spacer", title="")
    shifted_rows = [rows[0], spacer, *rows[1:]]
    disp_sum_shifted, _ = StatementFormulaEngine.format_display_formula(rows[4], shifted_rows)
    disp_arith_shifted, _ = StatementFormulaEngine.format_display_formula(rows[5], shifted_rows)
    assert disp_sum_shifted == "=SUM(R3:R5)"
    assert disp_arith_shifted == "=(R3 - R4) / R3 * 100"

    # Security & validation guards
    with pytest.raises(ValueError):
        StatementFormulaEngine.parse_display_formula("=__import__('os').system('echo x')", rows, target_row_id="r_margin")
    with pytest.raises(ValueError):
        StatementFormulaEngine.parse_display_formula("=R1 + R2", rows, target_row_id="r_margin")  # R1 is section_header
    with pytest.raises(ValueError):
        StatementFormulaEngine.parse_display_formula("=R6 + 1", rows, target_row_id="r_margin")  # self-ref


def test_promote_coa_and_row_mutations_with_cycle_guard():
    coa = _sample_coa()

    # 1. Auto-promote COA-only on first BS insert_statement_row
    bp, synced, _ = COAFormatReconciler.mutate(
        None,
        coa,
        "insert_statement_row",
        {
            "statement_type": "PL",
            "row_kind": "calculated",
            "title": "Gross Margin %",
            "anchor_index": 2,
            "position": "below",
        },
    )
    assert bp is not None
    assert len(synced.get_level_0_items()) == len(coa.get_level_0_items())
    calc_row = next(r for r in bp.pl_rows if r.row_kind == "calculated")
    assert calc_row.title == "Gross Margin %"

    # 2. Attach arithmetic formula using current R# indices
    rev_idx = next(i for i, r in enumerate(bp.pl_rows) if "Revenue" in r.title and r.row_kind == "line_item") + 1
    cogs_idx = next(i for i, r in enumerate(bp.pl_rows) if "Cost of materials" in r.title and r.row_kind == "line_item") + 1
    bp, synced, _ = COAFormatReconciler.mutate(
        bp,
        synced,
        "update_statement_row",
        {
            "row_id": calc_row.row_id,
            "formula": f"=(R{rev_idx} - R{cogs_idx}) / R{rev_idx} * 100",
            "sign_presentation": "parentheses",
        },
    )
    calc_row = next(r for r in bp.pl_rows if r.row_id == calc_row.row_id)
    assert calc_row.sign_presentation == "parentheses"
    assert calc_row.formula_expression is not None

    # 3. Move calculated row down; formula remains bound by row_id
    old_idx = next(i for i, r in enumerate(bp.pl_rows) if r.row_id == calc_row.row_id)
    bp, synced, _ = COAFormatReconciler.mutate(
        bp, synced, "move_statement_row", {"row_id": calc_row.row_id, "direction": "down"}
    )
    new_idx = next(i for i, r in enumerate(bp.pl_rows) if r.row_id == calc_row.row_id)
    assert new_idx == old_idx + 1

    # 4. Circular reference between two calculated/subtotal rows must be blocked
    bp, synced, _ = COAFormatReconciler.mutate(
        bp, synced, "insert_statement_row", {"statement_type": "PL", "row_kind": "subtotal", "title": "Custom Sub"}
    )
    sub_row = next(r for r in bp.pl_rows if r.title == "Custom Sub")
    calc_r_num = next(i for i, r in enumerate(bp.pl_rows) if r.row_id == calc_row.row_id) + 1
    sub_r_num = next(i for i, r in enumerate(bp.pl_rows) if r.row_id == sub_row.row_id) + 1

    bp, synced, _ = COAFormatReconciler.mutate(
        bp, synced, "update_statement_row", {"row_id": sub_row.row_id, "formula": f"=R{calc_r_num} * 2"}
    )
    with pytest.raises(ValueError, match="Circular"):
        COAFormatReconciler.mutate(
            bp, synced, "update_statement_row", {"row_id": calc_row.row_id, "formula": f"=R{sub_r_num} + 1"}
        )

    ver = FormatCompletenessVerifier.verify(bp, synced, [])
    assert ver["cycle_errors"] == []


def test_step7_statement_and_excel_arithmetic_evaluation(tmp_path: Path):
    coa = _sample_coa()
    bp = COAFormatReconciler.promote_coa_to_blueprint(coa, blueprint_id="bp_test")

    # Insert Gross Profit = R_rev - R_cogs and Gross Margin % = (R_gp / R_rev) * 100
    rev_idx = next(i for i, r in enumerate(bp.pl_rows) if r.row_kind == "line_item" and "Revenue" in r.title) + 1
    cogs_idx = next(i for i, r in enumerate(bp.pl_rows) if r.row_kind == "line_item" and "Cost of materials" in r.title) + 1

    bp, coa, _ = COAFormatReconciler.mutate(
        bp,
        coa,
        "insert_statement_row",
        {
            "statement_type": "PL",
            "row_kind": "subtotal",
            "title": "Gross Profit",
            "anchor_index": cogs_idx - 1,
            "position": "below",
            "formula": f"=R{rev_idx} - R{cogs_idx}",
        },
    )
    gp_idx = next(i for i, r in enumerate(bp.pl_rows) if r.title == "Gross Profit") + 1
    bp, coa, _ = COAFormatReconciler.mutate(
        bp,
        coa,
        "insert_statement_row",
        {
            "statement_type": "PL",
            "row_kind": "calculated",
            "title": "Gross Margin %",
            "anchor_index": gp_idx - 1,
            "position": "below",
            "formula": f"=R{gp_idx} / R{rev_idx} * 100",
        },
    )

    hierarchy = EntityHierarchy(
        parent_entity="P",
        entities={
            "P": LegalEntity(entity_code="P", entity_name="Parent", functional_currency="INR", ownership_pct=100.0, is_parent=True),
            "S1": LegalEntity(entity_code="S1", entity_name="Sub 1", functional_currency="INR", ownership_pct=100.0, is_parent=False),
        },
    )
    conso_tb = ConsolidatedTrialBalance(
        period="2026-03-31",
        currency="INR",
        entity_codes=["P", "S1"],
        rows=[
            ConsolidatedTBRow(account_code="A101", account_description="Land", account_type=AccountClassification.ASSET, entity_balances={"P": 1000.0, "S1": 0.0}, total_entities=1000.0, consolidated_net=1000.0),
            ConsolidatedTBRow(account_code="A102", account_description="Cash at bank", account_type=AccountClassification.ASSET, entity_balances={"P": 500.0, "S1": 0.0}, total_entities=500.0, consolidated_net=500.0),
            ConsolidatedTBRow(account_code="L101", account_description="Share capital", account_type=AccountClassification.EQUITY, entity_balances={"P": -1000.0, "S1": 0.0}, total_entities=-1000.0, consolidated_net=-1000.0),
            ConsolidatedTBRow(account_code="L201", account_description="Trade payables", account_type=AccountClassification.LIABILITY, entity_balances={"P": -500.0, "S1": 0.0}, total_entities=-500.0, consolidated_net=-500.0),
            ConsolidatedTBRow(account_code="I101", account_description="Product sales", account_type=AccountClassification.INCOME, entity_balances={"P": -1000.0, "S1": 0.0}, total_entities=-1000.0, consolidated_net=-1000.0),
            ConsolidatedTBRow(account_code="E101", account_description="Direct materials", account_type=AccountClassification.EXPENSE, entity_balances={"P": 350.0, "S1": 0.0}, total_entities=350.0, consolidated_net=350.0),
            ConsolidatedTBRow(account_code="E102", account_description="Employee salaries", account_type=AccountClassification.EXPENSE, entity_balances={"P": 150.0, "S1": 0.0}, total_entities=150.0, consolidated_net=150.0),
        ],
    )

    pl_stmt = FinancialStatementBuilder._build_blueprint_driven_statement(
        conso_tb, coa, bp, "PL", entity_hierarchy=hierarchy
    )
    bs_stmt = FinancialStatementBuilder._build_blueprint_driven_statement(
        conso_tb, coa, bp, "BS", entity_hierarchy=hierarchy
    )
    gp_row = next(r for r in pl_stmt["rows"] if r["title"] == "Gross Profit")
    gm_row = next(r for r in pl_stmt["rows"] if r["title"] == "Gross Margin %")
    assert gp_row["values"]["consolidated_net"] == 650.0
    assert gm_row["values"]["consolidated_net"] == 65.0
    # Zero denominator in S1 (Revenue=0) must evaluate safely to 0.0
    assert gm_row["values"]["S1"] == 0.0

    # Export Excel workbook and verify live Excel formulas on Profit_and_Loss
    out_xlsx = tmp_path / "conso_formulas.xlsx"
    writer = ExcelReportWriter(
        coa=coa,
        hierarchy=hierarchy,
        fx_table=FXRateTable(reporting_currency="INR"),
        format_blueprint=bp,
    )
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=EliminationResult(),
        consolidated_tb=conso_tb,
        precomputed_bs=bs_stmt,
        precomputed_pl=pl_stmt,
    )

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws_pl = wb["Profit_and_Loss"]
    gp_excel_row = next(r for r in range(1, ws_pl.max_row + 1) if ws_pl.cell(r, 1).value == "Gross Profit")
    gm_excel_row = next(r for r in range(1, ws_pl.max_row + 1) if ws_pl.cell(r, 1).value == "Gross Margin %")
    gp_formula = str(ws_pl.cell(gp_excel_row, 3).value or "")
    gm_formula = str(ws_pl.cell(gm_excel_row, 3).value or "")
    assert gp_formula.startswith("=") and "-" in gp_formula
    assert gm_formula.startswith("=IFERROR(") and "*100" in gm_formula


def test_api_statement_format_mutations_undo_redo_and_errors(monkeypatch):
    import io
    from fastapi.testclient import TestClient
    from fs_conso.core.rbac_catalog import get_all_permission_keys
    from fs_conso.core.rbac_manager import rbac_manager
    from fs_conso.models.rbac import AuthContext
    from fs_conso.web import app as web_app

    cfo_ctx = AuthContext(
        session_id="sess_stmt_fmt",
        user_id="usr_cfo_stmt_fmt",
        username="cfo_stmt_fmt",
        display_name="CFO Format",
        active_persona_id="cfo",
        active_persona_name="Product Controller (CFO)",
        is_master_controller=True,
        is_preview_active=False,
        allowed_company_ids=[],
        effective_permissions={k: True for k in get_all_permission_keys()},
        csrf_token="tok",
    )
    monkeypatch.setattr(rbac_manager, "resolve_auth_context", lambda *a, **kw: cfo_ctx)
    client = TestClient(web_app.app)

    wb = openpyxl.Workbook()
    ws_bs = wb.active
    ws_bs.title = "Balance Sheet"
    ws_bs.append(["Level 3", "Level 2", "Level 1", "Level 0 Account", "Account Code", "Type"])
    ws_bs.append(["Assets", "Non-current assets", "Property, plant and equipment", "Land", "A101", "Asset"])
    ws_bs.append(["Assets", "Current assets", "Cash and cash equivalents", "Cash at bank", "A102", "Asset"])
    ws_pl = wb.create_sheet("Profit and Loss")
    ws_pl.append(["Level 3", "Level 2", "Level 1", "Level 0 Account", "Account Code", "Type"])
    ws_pl.append(["Income", "Revenue", "Revenue from operations", "Product sales", "I101", "Income"])
    ws_pl.append(["Expenses", "Operating expenses", "Cost of materials consumed", "Direct materials", "E101", "Expense"])
    buf = io.BytesIO()
    wb.save(buf)

    r_prev = client.post(
        "/api/companies/coa/preview",
        files=[("coa_file", ("base_coa.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert r_prev.status_code == 200
    prev_data = r_prev.json()
    pid = prev_data["preview_id"]
    assert prev_data["has_format_blueprint"] is False

    # Insert calculated row on COA-only preview -> auto-promotes to blueprint
    r_ins = client.post(
        f"/api/companies/coa/preview/{pid}/mutate",
        json={
            "action": "insert_statement_row",
            "statement_type": "BS",
            "row_kind": "calculated",
            "title": "Total Cash & PPE Ratio",
            "anchor_index": 2,
            "position": "below",
            "formula": "=R3 / R6 * 100",
        },
    )
    assert r_ins.status_code == 200, r_ins.text
    d_ins = r_ins.json()
    assert d_ins["has_format_blueprint"] is True
    bs_rows = d_ins["balance_sheet_format"]["rows"]
    calc_r = next(r for r in bs_rows if r["title"] == "Total Cash & PPE Ratio")
    assert calc_r["is_calculated"] is True
    # Inserting below R3 shifts old R6 down to R7 while keeping row_id binding intact
    assert calc_r["display_formula"] == "=R3 / R7 * 100"

    # Invalid formula returns HTTP 400
    r_bad = client.post(
        f"/api/companies/coa/preview/{pid}/mutate",
        json={
            "action": "update_statement_row",
            "row_id": calc_r["row_id"],
            "formula": "=R999 + 1",
        },
    )
    assert r_bad.status_code == 400

    # Undo -> reverts auto-promotion cleanly
    r_undo = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "undo"})
    assert r_undo.status_code == 200
    assert r_undo.json()["has_format_blueprint"] is False

    # Redo -> restores calculated row
    r_redo = client.post(f"/api/companies/coa/preview/{pid}/mutate", json={"action": "redo"})
    assert r_redo.status_code == 200
    assert r_redo.json()["has_format_blueprint"] is True
    assert any(r["title"] == "Total Cash & PPE Ratio" for r in r_redo.json()["balance_sheet_format"]["rows"])
