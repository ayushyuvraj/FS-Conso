"""Regression tests guaranteeing Balance Sheet, P&L, and Excel tally invariants across Blueprint & COA modes."""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import pytest

from fs_conso.agent.nodes import excel_builder_node
from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.cash_flow_engine import _lookup_statement_value
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateTable
from fs_conso.models.statement_format import (
    FormatRowFormulaComponent,
    FormatRowSpec,
    StatementFormatBlueprint,
)


def _load_mhel_workspace():
    ws_dir = Path("inputs/workspaces/mhel")
    coa = ChartOfAccounts(**json.loads((ws_dir / "coa.json").read_text(encoding="utf-8")))
    bp = StatementFormatBlueprint(**json.loads((ws_dir / "format_blueprint.json").read_text(encoding="utf-8")))
    hier = EntityHierarchy(**json.loads((ws_dir / "entities.json").read_text(encoding="utf-8")))
    return coa, bp, hier


def test_mhel_run7_blueprint_bs_and_pl_tally_to_dot(tmp_path: Path):
    """Verifies MHEL Run 7 Blueprint BS (with missing PAT row, empty grand totals, and parentheses on pl_r007) tallies 0.00 in UI and Excel."""
    run_path = Path("inputs/workspaces/mhel/runs/mhel_run_7_20250331.json")
    if not run_path.exists():
        pytest.skip("MHEL Run 7 fixture not present")
    coa, bp, hier = _load_mhel_workspace()
    run_data = json.loads(run_path.read_text(encoding="utf-8"))
    ctb = ConsolidatedTrialBalance(**run_data["state"]["consolidated_tb"])

    pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, entity_hierarchy=hier, format_blueprint=bp)
    bs = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, entity_hierarchy=hier, format_blueprint=bp)

    assert bs["is_balanced"] is True
    assert bs["variance"] == 0.0
    assert bs["total_assets"] == 176326120000.0
    assert bs["total_equity_and_liabilities"] == 176326120000.0

    # P&L PAT must equal exact TB PAT (5,992,412,000), not 8,434,084,000
    pat_val = _lookup_statement_value(pl, "PAT")
    assert pat_val == 5992412000.0
    assert _lookup_statement_value(pl, "PAT_OWNERS") == 5992412000.0
    assert _lookup_statement_value(pl, "PAT_NCI") == 0.0
    assert _lookup_statement_value(bs, "TOTAL_ASSETS") == 176326120000.0
    assert _lookup_statement_value(bs, "TOTAL_EQUITY_LIAB") == 176326120000.0

    # Other equity must carry the folded PAT provenance indicator
    oe_row = next(r for r in bs["rows"] if "Other equity" in (r.get("title") or ""))
    assert oe_row["pat_folded_into_row"] is True
    assert oe_row["pat_folded_role"] == "PAT_OWNERS"
    assert oe_row["pat_folded_l0_code"] == "E21000205"

    # Export Excel and verify Balance Check formula row exists & Profit_and_Loss link is present
    out_xlsx = tmp_path / "mhel_run7_tallied.xlsx"
    writer = ExcelReportWriter(
        coa=coa,
        hierarchy=hier,
        fx_table=FXRateTable(reporting_currency="INR"),
        company_name="MHEL",
        format_blueprint=bp,
    )
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[],
        elimination_result=EliminationResult(),
        consolidated_tb=ctb,
        precomputed_bs=bs,
        precomputed_pl=pl,
    )
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws_bs = wb["Balance_Sheet"]
    chk_row = next(
        (r for r in range(1, ws_bs.max_row + 1) if "Balance Check" in str(ws_bs.cell(r, 1).value or "")),
        None,
    )
    assert chk_row is not None
    assert str(ws_bs.cell(chk_row, ws_bs.max_column).value).startswith("=")

    oe_excel_r = next(r for r in range(4, ws_bs.max_row + 1) if ws_bs.cell(r, 1).value == "Other equity")
    assert "Profit_and_Loss!" in str(ws_bs.cell(oe_excel_r, 3).value or "")
    tot_a_r = next(r for r in range(4, ws_bs.max_row + 1) if ws_bs.cell(r, 1).value == "Total assets")
    tot_el_r = next(r for r in range(4, ws_bs.max_row + 1) if ws_bs.cell(r, 1).value == "Total equity and liabilities")
    assert str(ws_bs.cell(tot_a_r, ws_bs.max_column).value) != "=0.00"
    assert str(ws_bs.cell(tot_el_r, ws_bs.max_column).value) != "=0.00"
    wb.close()


def test_mhel_run6_coa_equity_accounted_investee_not_misclassified():
    """Verifies COA-driven BS keeps 'Investment in equity accounted investees' under Assets as Asset (negate=False) and balances."""
    run_path = Path("inputs/workspaces/mhel/runs/mhel_run_6_20250331.json")
    if not run_path.exists():
        pytest.skip("MHEL Run 6 fixture not present")
    coa, _, hier = _load_mhel_workspace()
    run_data = json.loads(run_path.read_text(encoding="utf-8"))
    ctb = ConsolidatedTrialBalance(**run_data["state"]["consolidated_tb"])

    bs = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, entity_hierarchy=hier, format_blueprint=None)
    inv_row = next(r for r in bs["rows"] if "equity accounted investees" in (r.get("title") or "").lower())
    assert inv_row["negate_presentation"] is False
    ta_row = next(r for r in bs["rows"] if r.get("tag") == "TOTAL_ASSETS")
    tel_row = next(r for r in bs["rows"] if r.get("tag") == "TOTAL_EQUITY_LIAB")
    assert ta_row["values"]["consolidated_net"] == tel_row["values"]["consolidated_net"]
    assert bs["is_balanced"] is True
    assert bs["variance"] == 0.0


def test_partial_nci_blueprint_and_visual_brackets_invariance():
    """Verifies partial NCI folds PAT_OWNERS into Other equity & PAT_NCI into NCI, and visual parentheses never alter totals."""
    coa = ChartOfAccounts()
    for code, name, l1, cls, stmt in [
        ("A1", "Cash", "Cash", AccountClassification.ASSET, "BS"),
        ("E1", "Share Capital", "Equity share capital", AccountClassification.EQUITY, "BS"),
        ("E2", "Retained Earnings", "Other equity", AccountClassification.EQUITY, "BS"),
        ("E3", "NCI", "Non-controlling interest", AccountClassification.EQUITY, "BS"),
        ("I1", "Revenue", "Revenue", AccountClassification.INCOME, "PL"),
        ("X1", "Expenses", "Operating expenses", AccountClassification.EXPENSE, "PL"),
    ]:
        coa.add_item(COAItem(
            account_code=code,
            account_name=name,
            levels={1: l1},
            level_0_account=name,
            account_type=cls,
            fs_statement=stmt,
        ))
    hier = EntityHierarchy(parent_code="P", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P", entity_name="Parent", entity_short_name="P", input_currency="INR", holding_percentage=1.0, consolidation_method="Parent"))
    hier.add_entity(LegalEntity(entity_code="S1", entity_name="Sub 1", entity_short_name="S1", input_currency="INR", parent_entity_code="P", holding_percentage=0.8, nci_percentage=0.2, consolidation_method="Full Consolidation"))

    bp = StatementFormatBlueprint(
        blueprint_id="bp_nci_test",
        bs_rows=[
            FormatRowSpec(row_id="b1", statement_type="BS", order=0, row_kind="line_item", title="Cash", account_nature="Asset", l0_codes=["A1"], sign_presentation="parentheses"),
            FormatRowSpec(row_id="b2", statement_type="BS", order=1, row_kind="grand_total", title="Total assets", account_nature="Asset"),
            FormatRowSpec(row_id="b3", statement_type="BS", order=2, row_kind="line_item", title="Equity share capital", account_nature="Equity", l0_codes=["E1"]),
            FormatRowSpec(row_id="b4", statement_type="BS", order=3, row_kind="line_item", title="Other equity", account_nature="Equity", l0_codes=["E2"]),
            FormatRowSpec(row_id="b5", statement_type="BS", order=4, row_kind="line_item", title="Non-controlling interest", account_nature="Equity", l0_codes=["E3"]),
            FormatRowSpec(row_id="b6", statement_type="BS", order=5, row_kind="grand_total", title="Total equity and liabilities", account_nature="Liability"),
        ],
        pl_rows=[
            FormatRowSpec(row_id="p1", statement_type="PL", order=0, row_kind="line_item", title="Revenue", account_nature="Income", l0_codes=["I1"]),
            FormatRowSpec(row_id="p2", statement_type="PL", order=1, row_kind="line_item", title="Expenses", account_nature="Expense", l0_codes=["X1"], sign_presentation="parentheses"),
            FormatRowSpec(row_id="p3", statement_type="PL", order=2, row_kind="grand_total", title="Profit for the year", account_nature="Income", formula_components=[FormatRowFormulaComponent(row_id="p1", sign=1), FormatRowFormulaComponent(row_id="p2", sign=-1)]),
        ],
    )
    # Parent cash 1000, cap -1000; Sub cash 500, rev -800, exp 300 -> PAT=500 (Owners 400, NCI 100)
    ctb = ConsolidatedTrialBalance(
        period="31-Mar-2026",
        currency="INR",
        entity_codes=["P", "S1"],
        rows=[
            ConsolidatedTBRow(account_code="A1", account_description="Cash", entity_balances={"P": 1000.0, "S1": 500.0}, total_entities=1500.0, consolidated_total=1500.0),
            ConsolidatedTBRow(account_code="E1", account_description="Share Capital", entity_balances={"P": -1000.0, "S1": 0.0}, total_entities=-1000.0, consolidated_total=-1000.0),
            ConsolidatedTBRow(account_code="E2", account_description="Retained Earnings", entity_balances={"P": 0.0, "S1": 0.0}, total_entities=0.0, consolidated_total=0.0),
            ConsolidatedTBRow(account_code="E3", account_description="NCI", entity_balances={"P": 0.0, "S1": 0.0}, total_entities=0.0, consolidated_total=0.0),
            ConsolidatedTBRow(account_code="I1", account_description="Revenue", entity_balances={"P": 0.0, "S1": -800.0}, total_entities=-800.0, consolidated_total=-800.0),
            ConsolidatedTBRow(account_code="X1", account_description="Expenses", entity_balances={"P": 0.0, "S1": 300.0}, total_entities=300.0, consolidated_total=300.0),
        ],
    )
    pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, entity_hierarchy=hier, format_blueprint=bp)
    bs = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, entity_hierarchy=hier, format_blueprint=bp)

    assert _lookup_statement_value(pl, "PAT") == 500.0
    assert bs["total_assets"] == 1500.0
    assert bs["total_equity_and_liabilities"] == 1500.0
    assert bs["is_balanced"] is True
    oe = next(r for r in bs["rows"] if r["title"] == "Other equity")
    nci = next(r for r in bs["rows"] if r["title"] == "Non-controlling interest")
    assert oe["values"]["consolidated_net"] == 400.0
    assert nci["values"]["consolidated_net"] == 100.0


def test_step7_excel_builder_blocks_when_bs_imbalanced(monkeypatch):
    """Verifies hard Step 7 Balance Sheet Verification Gate blocks completion when Assets != Equity & Liabilities."""
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A1", account_name="Cash", levels={1: "Cash"}, level_0_account="Cash", account_type=AccountClassification.ASSET, fs_statement="BS"))
    bp = StatementFormatBlueprint(
        blueprint_id="bp_unbal",
        bs_rows=[
            FormatRowSpec(row_id="b1", statement_type="BS", order=0, row_kind="line_item", title="Cash", account_nature="Asset", l0_codes=["A1"]),
            FormatRowSpec(row_id="b2", statement_type="BS", order=1, row_kind="grand_total", title="Total assets", account_nature="Asset"),
            FormatRowSpec(row_id="b3", statement_type="BS", order=2, row_kind="grand_total", title="Total equity and liabilities", account_nature="Liability"),
        ],
        pl_rows=[],
    )
    ctb = ConsolidatedTrialBalance(
        period="31-Mar-2026",
        currency="INR",
        entity_codes=["P"],
        rows=[ConsolidatedTBRow(account_code="A1", account_description="Cash", entity_balances={"P": 500.0}, total_entities=500.0, consolidated_total=500.0)],
    )
    state = ConsolidationState(
        company_id="test_unbal",
        period="31-Mar-2026",
        completed_steps=[1, 2, 3, 4, 5, 6],
        current_step=7,
        consolidated_tb=ctb,
        coa_snapshot=coa,
        format_blueprint_snapshot=bp,
    )
    res = excel_builder_node(state)
    assert res.is_blocked is True
    assert 7 not in res.completed_steps
    assert "does not tally" in (res.error_message or "")
