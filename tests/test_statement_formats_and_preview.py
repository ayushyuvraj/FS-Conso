"""Tests for Company Statement Formats (COA-derived BS/PL & Cash Flow) and Step 7 Pre-Consolidation Format Preview."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedRow, ConsolidatedTrialBalance
from fs_conso.core.cash_flow_template_manager import CashFlowTemplateManager
from fs_conso.core.company_manager import CompanyManager
from fs_conso.core.disclosure_manager import DisclosureManager
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.step_registry import StepRegistry
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.models.company import CompanyProfile


def _make_c2_style_coa() -> ChartOfAccounts:
    """Sparse-rollup style COA (level_0_account is None on L3/L2/L1 rows, plus L0 TB leaf rows and a mislabeled child)."""
    rows = [
        COAItem(
            account_code="100000",
            account_name="Assets",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Assets",
        ),
        COAItem(
            account_code="110000",
            account_name="Non-Current Assets",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Assets",
            level_2="Non-Current Assets",
        ),
        COAItem(
            account_code="110100",
            account_name="Property, Plant and Equipment",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Assets",
            level_2="Non-Current Assets",
            level_1="Property, Plant and Equipment",
        ),
        COAItem(
            account_code="120400",
            account_name="Cash and cash equivalents",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Cash and cash equivalents",
        ),
        # L0 TB account MUST be excluded from BS/P&L format extraction
        COAItem(
            account_code="120401",
            account_name="HDFC Current Account - TB Leaf",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Cash and cash equivalents",
            level_0_account="HDFC Current Account - TB Leaf",
        ),
        # L3 -> L2 -> L1 under Equity & Liabilities
        COAItem(
            account_code="200000",
            account_name="Equity & Liabilities",
            account_type=AccountClassification.LIABILITY,
            fs_statement="BS",
            level_3="Equity & Liabilities",
        ),
        COAItem(
            account_code="210100",
            account_name="Share capital",
            account_type=AccountClassification.EQUITY,
            fs_statement="BS",
            level_3="Equity & Liabilities",
            level_2="Equity",
            level_1="Share capital",
        ),
        # P&L including mixed child fs_statement="BS" under an Expenses L3 group ("620000")
        COAItem(
            account_code="500000",
            account_name="Revenue from operations",
            account_type=AccountClassification.INCOME,
            fs_statement="PL",
            level_3="Income",
            level_2="Operating Income",
            level_1="Revenue from operations",
        ),
        COAItem(
            account_code="620000",
            account_name="Finance & Other Costs",
            account_type=AccountClassification.EXPENSE,
            fs_statement="PL",
            level_3="Expenses",
            level_2="Expenses",
        ),
        COAItem(
            account_code="620100",
            account_name="Depreciation and amortization expense",
            account_type=AccountClassification.EXPENSE,
            fs_statement="BS",  # Intentionally mislabeled as BS like real c2 620100; parent is PL/EXPENSE
            level_3="Expenses",
            level_2="Expenses",
            level_1="Depreciation and amortization expense",
        ),
    ]
    return ChartOfAccounts(items={r.account_code: r for r in rows})


def _make_c1_style_coa() -> ChartOfAccounts:
    """c1-style COA where rollup rows duplicate level_0_account == level_1/level_2/level_3 while is_level_0=False."""
    rows = [
        COAItem(
            account_code="1000",
            account_name="Total Assets",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Total Assets",
            level_0_account="Total Assets",
        ),
        COAItem(
            account_code="1100",
            account_name="Current Assets",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Total Assets",
            level_2="Current Assets",
            level_0_account="Current Assets",
        ),
        COAItem(
            account_code="1110",
            account_name="Trade receivables",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Total Assets",
            level_2="Current Assets",
            level_1="Trade receivables",
            level_0_account="Trade receivables",
        ),
        COAItem(
            account_code="1110-01",
            account_name="AR Domestic Customers",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
            level_3="Total Assets",
            level_2="Current Assets",
            level_1="Trade receivables",
            level_0_account="AR Domestic Customers",
        ),
        COAItem(
            account_code="4000",
            account_name="Revenue",
            account_type=AccountClassification.INCOME,
            fs_statement="PL",
            level_3="Income",
            level_2="Operating Revenue",
            level_1="Revenue from operations",
            level_0_account="Revenue from operations",
        ),
    ]
    return ChartOfAccounts(items={r.account_code: r for r in rows})


def test_step_registry_supports_format_preview_generalized():
    steps = StepRegistry.get_all_steps()
    assert len(steps) >= 7
    assert StepRegistry.get_step_by_number(7).supports_format_preview is True
    for s in range(1, 7):
        assert StepRegistry.get_step_by_number(s).supports_format_preview is False


def test_coa_statement_format_extraction_c2_c1_and_empty():
    # Empty COA
    empty_fmt = FinancialStatementBuilder.build_coa_statement_formats(None)
    assert empty_fmt["has_coa"] is False
    assert empty_fmt["balance_sheet"]["rows"] == []
    assert empty_fmt["profit_and_loss"]["rows"] == []

    # c2 sparse-rollup COA (excludes L0 TB leaf rows & groups mislabeled 620100 under P&L)
    c2_fmt = FinancialStatementBuilder.build_coa_statement_formats(_make_c2_style_coa())
    assert c2_fmt["has_coa"] is True

    bs_titles = [r["title"] for r in c2_fmt["balance_sheet"]["rows"]]
    assert "HDFC Current Account - TB Leaf" not in bs_titles
    assert "Assets" in bs_titles
    assert "Non-Current Assets" in bs_titles
    assert "Property, Plant and Equipment" in bs_titles
    assert "Cash and cash equivalents" in bs_titles
    assert "TOTAL ASSETS" in bs_titles
    assert "Share capital" in bs_titles

    # Canonical note tags attached where L1 matches nomenclature
    ppe_row = next(r for r in c2_fmt["balance_sheet"]["rows"] if r["title"] == "Property, Plant and Equipment")
    assert ppe_row["tag"] == "PPE"
    assert ppe_row["note"] == "1"
    assert ppe_row["coa_code"] == "110100"

    # Mislabeled child 620100 follows its Expense/PL tree into P&L instead of polluting BS
    pl_titles = [r["title"] for r in c2_fmt["profit_and_loss"]["rows"]]
    assert "Depreciation and amortization expense" in pl_titles
    assert "Depreciation and amortization expense" not in bs_titles
    assert "Revenue from operations" in pl_titles

    # c1 copied-label COA (is_level_0=False rows retained, AR Domestic Customers L0 excluded)
    c1_fmt = FinancialStatementBuilder.build_coa_statement_formats(_make_c1_style_coa())
    assert c1_fmt["has_coa"] is True
    c1_bs_titles = [r["title"] for r in c1_fmt["balance_sheet"]["rows"]]
    assert "Trade receivables" in c1_bs_titles
    assert "AR Domestic Customers" not in c1_bs_titles
    c1_pl_titles = [r["title"] for r in c1_fmt["profit_and_loss"]["rows"]]
    assert "Revenue from operations" in c1_pl_titles


def test_company_statement_formats_endpoints_and_step7_preview(tmp_path: Path):
    import fs_conso.web.app as web_app

    cm = CompanyManager(workspaces_dir=tmp_path)
    prof = CompanyProfile(
        company_id="comp_fmt",
        company_code="CFMT",
        company_name="Format Corp",
        group_coa=_make_c2_style_coa(),
    )
    cm.save_company(prof)

    dm = DisclosureManager(company_mgr=cm)
    tm = CashFlowTemplateManager(company_mgr=cm)

    orig_state = web_app.session.state
    orig_run_id = web_app.session.active_run_id
    orig_comp_id = web_app.session.active_company_id
    orig_cm = web_app.company_manager
    orig_dm = web_app.disclosure_manager
    orig_tm = web_app.cash_flow_template_manager

    try:
        web_app.company_manager = cm
        web_app.disclosure_manager = dm
        web_app.cash_flow_template_manager = tm
        web_app.session.active_company_id = "comp_fmt"
        web_app.session.active_run_id = "comp_fmt_run_pre"
        web_app.session.state = ConsolidationState(
            company_id="comp_fmt",
            company_name="Format Corp",
            reporting_currency="INR",
            denomination="units",
            current_step=1,
            completed_steps=[],
            consolidated_tb=None,
        )

        client = TestClient(web_app.app)

        # 1. Unknown company returns 404
        res_404 = client.get("/api/companies/does_not_exist/statement-formats")
        assert res_404.status_code == 404

        # 2. Company Statement Formats returns COA-derived BS/P&L + unconfigured Cash Flow initially
        res_fmt = client.get("/api/companies/comp_fmt/statement-formats")
        assert res_fmt.status_code == 200
        fmt_data = res_fmt.json()
        assert fmt_data["success"] is True
        assert fmt_data["has_coa"] is True
        assert fmt_data["has_cash_flow_template"] is False
        bs_titles = [r["title"] for r in fmt_data["balance_sheet"]["rows"]]
        assert "Property, Plant and Equipment" in bs_titles
        assert "HDFC Current Account - TB Leaf" not in bs_titles
        assert any(it["tag"] == "PPE" for it in fmt_data["bs_items"])

        # 3. Edit & save Cash Flow format directly from Company Profile Statement Formats modal
        put_cf = client.put(
            "/api/companies/comp_fmt/statement-formats/cash-flow",
            json={
                "items": [
                    {
                        "id": "cf_dep",
                        "section": "CFO",
                        "order": 0,
                        "title": "Depreciation & Amortisation",
                        "source_type": "PL",
                        "statement_tag": "DEP_EXP",
                    },
                    {
                        "id": "cf_capex",
                        "section": "CFI",
                        "order": 1,
                        "title": "Additions to PPE",
                        "source_type": "NON_TB",
                        "non_tb_sheet": "PPE Schedule",
                        "cell_formula": "=-B5",
                        "source_denomination": "lakh",
                    },
                ],
                "opening_cash": {"source_type": "BS", "statement_tag": "CASH"},
            },
        )
        assert put_cf.status_code == 200
        put_data = put_cf.json()
        assert put_data["has_cash_flow_template"] is True
        assert len(put_data["cash_flow"]["items"]) == 2
        assert put_data["cash_flow"]["items"][0]["resolved_amount"] == 0.0

        # 4. Unlocked Step 7 Format Preview BEFORE consolidation (consolidated_tb=None)
        res_prev = client.get("/api/financial-statements")
        assert res_prev.status_code == 200
        prev_data = res_prev.json()
        assert prev_data["success"] is True
        assert prev_data["is_format_preview"] is True
        assert prev_data["has_coa"] is True
        assert prev_data["has_cash_flow"] is True
        assert any(r["title"] == "Cash and cash equivalents" for r in prev_data["balance_sheet"]["rows"])

        # Step 7 Cash Flow auto-hydrates the Company Profile template even in Format Preview!
        res_cf_prev = client.get("/api/step7/cash-flow")
        assert res_cf_prev.status_code == 200
        cf_prev = res_cf_prev.json()
        assert cf_prev["success"] is True
        assert cf_prev["is_format_preview"] is True
        assert cf_prev["auto_hydrated_now"] is True
        assert len(cf_prev["cash_flow"]["items"]) == 2
        assert cf_prev["cash_flow"]["items"][0]["statement_tag"] == "DEP_EXP"
        assert cf_prev["cash_flow"]["items"][1]["non_tb_sheet"] == "PPE Schedule"

        # 5. Once consolidated_tb completes, Step 7 transitions seamlessly to live numbers (is_format_preview=False)
        web_app.session.state.consolidated_tb = ConsolidatedTrialBalance(
            period="FY26",
            currency="INR",
            entity_codes=["P1"],
            rows=[
                ConsolidatedRow(
                    account_code="A1204",
                    account_description="Cash and cash equivalents",
                    classification=AccountClassification.ASSET,
                    entity_translated_amounts={"P1": 500000.0},
                    total_entities=500000.0,
                    consolidated_total=500000.0,
                ),
                ConsolidatedRow(
                    account_code="5701",
                    account_description="Depreciation expense",
                    classification=AccountClassification.EXPENSE,
                    entity_translated_amounts={"P1": 75000.0},
                    total_entities=75000.0,
                    consolidated_total=75000.0,
                ),
            ],
            net_consolidated_total=0.0,
        )

        res_live = client.get("/api/financial-statements")
        assert res_live.status_code == 200
        live_data = res_live.json()
        assert live_data["is_format_preview"] is False

        res_cf_live = client.get("/api/step7/cash-flow")
        assert res_cf_live.status_code == 200
        cf_live = res_cf_live.json()
        assert cf_live["is_format_preview"] is False
        assert cf_live["cash_flow"]["items"][0]["resolved_amount"] == 75000.0
    finally:
        web_app.session.state = orig_state
        web_app.session.active_run_id = orig_run_id
        web_app.session.active_company_id = orig_comp_id
        web_app.company_manager = orig_cm
        web_app.disclosure_manager = orig_dm
        web_app.cash_flow_template_manager = orig_tm
