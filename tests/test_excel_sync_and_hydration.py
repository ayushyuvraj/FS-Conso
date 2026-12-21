"""End-to-end tests for Steps 1-7 calculation sync, COA-driven statements, and 100% formula + cached-value Excel export."""

import json
from pathlib import Path
import openpyxl
import pytest

from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance, TBAggregator
from fs_conso.core.coa_parser import COAParser
from fs_conso.core.elimination_engine import EliminationPair, EliminationResult, EliminationStatus
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.translator import FXTranslationEngine, TranslatedRow, TranslatedTrialBalance
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.goodwill import GoodwillEntityData, GoodwillSchedule
from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance


def test_coa_classification_precedence_fixes():
    """Verify interest on bank, income tax, liabilities written back, and FCTR classify accurately."""
    template_bytes = COAParser.generate_template_bytes()
    wb = openpyxl.load_workbook(filename=__import__("io").BytesIO(template_bytes))
    ws = wb.active
    ws.append(["X560101", "Interest on Bank/Financial Institution Facilities", "", "PL", "", "", "", "Expenses", "Finance Costs", "Finance Costs", "Addition"])
    ws.append(["X595101", "Current Income Tax", "", "PL", "", "", "", "Expenses", "Tax", "Income Tax Expense", "Addition"])
    ws.append(["I420203", "Liabilities No Longer Required Written Back", "", "PL", "", "", "", "Income", "Other Income", "Other Non-Operating Income", "Addition"])
    ws.append(["O620102", "Foreign Currency Translation Differences", "", "BS", "", "", "", "Other Comprehensive", "OCI", "Cash Flow Hedges and Translation", "Addition"])
    buf = __import__("io").BytesIO()
    wb.save(buf)
    wb.close()

    coa = COAParser.parse_file(buf.getvalue(), "test_coa.xlsx")
    assert coa.get_item("X560101").account_type == AccountClassification.EXPENSE
    assert coa.get_item("X595101").account_type == AccountClassification.EXPENSE
    assert coa.get_item("I420203").account_type == AccountClassification.INCOME
    assert coa.get_item("O620102").account_type == AccountClassification.EQUITY


def test_bilateral_ic_eliminations_eur_fx_and_nci_hydration(tmp_path: Path):
    """Verify EUR INDEX/MATCH FX lookup, bilateral IC eliminations, Goodwill/NCI formulas, and <v> hydration."""
    coa = ChartOfAccounts(items={
        "100000": COAItem(account_code="100000", account_name="Assets", level_3="Assets", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "120000": COAItem(account_code="120000", account_name="Current Assets", level_2="Current Assets", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "120300": COAItem(account_code="120300", account_name="Trade Receivables", level_1="Trade Receivables", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "A120302": COAItem(account_code="A120302", account_name="Trade Receivables IC", level_0_account="Trade Receivables IC", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "A120401": COAItem(account_code="A120401", account_name="Cash", level_0_account="Cash", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "110500": COAItem(account_code="110500", account_name="Investments", level_1="Investments", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "A110502": COAItem(account_code="A110502", account_name="Investment in Sub", level_0_account="Investment in Sub", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "200000": COAItem(account_code="200000", account_name="Equity", level_3="Equity", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        "210000": COAItem(account_code="210000", account_name="Owners Equity", level_2="Owners Equity", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        "210100": COAItem(account_code="210100", account_name="Share Capital", level_1="Share Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        "E210101": COAItem(account_code="E210101", account_name="Equity Share Capital", level_0_account="Equity Share Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        "210300": COAItem(account_code="210300", account_name="Other Reserves", level_1="Other Reserves", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        "O620102": COAItem(account_code="O620102", account_name="FCTR", level_0_account="FCTR", account_type=AccountClassification.EQUITY, fs_statement="BS"),
        "300000": COAItem(account_code="300000", account_name="Liabilities", level_3="Liabilities", account_type=AccountClassification.LIABILITY, fs_statement="BS"),
        "320000": COAItem(account_code="320000", account_name="Current Liabilities", level_2="Current Liabilities", account_type=AccountClassification.LIABILITY, fs_statement="BS"),
        "320300": COAItem(account_code="320300", account_name="Trade Payables", level_1="Trade Payables", account_type=AccountClassification.LIABILITY, fs_statement="BS"),
        "L320401": COAItem(account_code="L320401", account_name="Payables to Related Parties", level_0_account="Payables to Related Parties", account_type=AccountClassification.LIABILITY, fs_statement="BS"),
        "400000": COAItem(account_code="400000", account_name="Income", level_3="Income", account_type=AccountClassification.INCOME, fs_statement="PL"),
        "410100": COAItem(account_code="410100", account_name="Revenue from Operations", level_1="Revenue from Operations", account_type=AccountClassification.INCOME, fs_statement="PL"),
        "I410101": COAItem(account_code="I410101", account_name="Hospital Services", level_0_account="Hospital Services", account_type=AccountClassification.INCOME, fs_statement="PL"),
        "500000": COAItem(account_code="500000", account_name="Expenses", level_3="Expenses", account_type=AccountClassification.EXPENSE, fs_statement="PL"),
        "580000": COAItem(account_code="580000", account_name="Other Expenses", level_1="Other Expenses", account_type=AccountClassification.EXPENSE, fs_statement="PL"),
        "X580101": COAItem(account_code="X580101", account_name="Rent", level_0_account="Rent", account_type=AccountClassification.EXPENSE, fs_statement="PL"),
    })

    hierarchy = EntityHierarchy(parent_code="P", reporting_currency="INR", entities={
        "P": LegalEntity(entity_code="P", entity_name="Parent Ltd", input_currency="INR", holding_percentage=1.0, parent_entity_code=None),
        "S_EUR": LegalEntity(entity_code="S_EUR", entity_name="Euro Sub GmbH", input_currency="EUR", holding_percentage=0.80, parent_entity_code="P"),
    })

    fx_table = FXRateTable(entries=[
        FXRateEntry(from_currency="USD", to_currency="INR", as_on_date="2025-03-31", closing_rate=95.0, average_rate=98.0, historical_rate=90.0),
        FXRateEntry(from_currency="EUR", to_currency="INR", as_on_date="2025-03-31", closing_rate=105.0, average_rate=103.0, historical_rate=100.0),
    ])

    raw_p = RawTrialBalance(entity_code="P", currency="INR", period="2025-03-31", rows=[
        RawTBRow(account_code="A120401", account_description="Cash", debit=10000000.0, credit=0.0, amount=10000000.0),
        RawTBRow(account_code="A120302", account_description="IC Rec", debit=1050000.0, credit=0.0, amount=1050000.0),
        RawTBRow(account_code="A110502", account_description="Inv in Sub", debit=2500000.0, credit=0.0, amount=2500000.0),
        RawTBRow(account_code="E210101", account_description="Share Cap", debit=0.0, credit=10000000.0, amount=-10000000.0),
        RawTBRow(account_code="I410101", account_description="Revenue", debit=0.0, credit=5000000.0, amount=-5000000.0),
        RawTBRow(account_code="X580101", account_description="Rent", debit=1450000.0, credit=0.0, amount=1450000.0),
    ])
    raw_s = RawTrialBalance(entity_code="S_EUR", currency="EUR", period="2025-03-31", rows=[
        RawTBRow(account_code="A120401", account_description="Cash", debit=40000.0, credit=0.0, amount=40000.0),
        RawTBRow(account_code="L320401", account_description="IC Pay", debit=0.0, credit=10000.0, amount=-10000.0),
        RawTBRow(account_code="E210101", account_description="Share Cap", debit=0.0, credit=20000.0, amount=-20000.0),
        RawTBRow(account_code="I410101", account_description="Revenue", debit=0.0, credit=20000.0, amount=-20000.0),
        RawTBRow(account_code="X580101", account_description="Rent", debit=10000.0, credit=0.0, amount=10000.0),
    ])

    tr_p = TranslatedTrialBalance(entity_code="P", period="2025-03-31", source_currency="INR", reporting_currency="INR", rows=[
        TranslatedRow(account_code=r.account_code, account_description=r.account_description, source_currency="INR", source_amount=r.amount, rate_applied=1.0, rate_type="Identity", translated_amount=r.amount, local_account_code=r.account_code, source_row_index=i)
        for i, r in enumerate(raw_p.rows, start=1)
    ])
    # S_EUR: Closing=105, Average=103, Historical=100, plus FCTR plug
    tr_s = TranslatedTrialBalance(entity_code="S_EUR", period="2025-03-31", source_currency="EUR", reporting_currency="INR", rows=[
        TranslatedRow(account_code="A120401", account_description="Cash", source_currency="EUR", source_amount=40000.0, rate_applied=105.0, rate_type="Closing", translated_amount=4200000.0, local_account_code="A120401", source_row_index=1),
        TranslatedRow(account_code="L320401", account_description="IC Pay", source_currency="EUR", source_amount=-10000.0, rate_applied=105.0, rate_type="Closing", translated_amount=-1050000.0, local_account_code="L320401", source_row_index=2),
        TranslatedRow(account_code="E210101", account_description="Share Cap", source_currency="EUR", source_amount=-20000.0, rate_applied=100.0, rate_type="Historical", translated_amount=-2000000.0, local_account_code="E210101", source_row_index=3),
        TranslatedRow(account_code="I410101", account_description="Revenue", source_currency="EUR", source_amount=-20000.0, rate_applied=103.0, rate_type="Average", translated_amount=-2060000.0, local_account_code="I410101", source_row_index=4),
        TranslatedRow(account_code="X580101", account_description="Rent", source_currency="EUR", source_amount=10000.0, rate_applied=103.0, rate_type="Average", translated_amount=1030000.0, local_account_code="X580101", source_row_index=5),
        TranslatedRow(account_code="O620102", account_description="FCTR Plug", source_currency="EUR", source_amount=0.0, rate_applied=1.0, rate_type="FCTR_Plug", translated_amount=-120000.0, is_fctr_plug=True),
    ])

    elim_res = EliminationResult(
        pairs=[
            EliminationPair(
                entity_code="P", account_code="A120302", account_description="IC Rec",
                counterparty_code="S_EUR", counterparty_account_code="L320401", counterparty_account_description="IC Pay",
                entity_amount=1050000.0, counterparty_amount=-1050000.0, status=EliminationStatus.MATCHED,
            )
        ],
        vouchers=[],
    )
    gw_sched = GoodwillSchedule(
        company_id="test", period="2025-03-31", parent_entity_code="P", entities=["P", "S_EUR"],
        data_by_entity={
            "P": GoodwillEntityData(entity_code="P", entity_name="Parent Ltd", is_parent=True, share_capital_l0_code="E210101", share_capital_amount=10000000.0, net_assets_at_acquisition=10000000.0),
            "S_EUR": GoodwillEntityData(entity_code="S_EUR", entity_name="Euro Sub GmbH", is_parent=False, share_capital_l0_code="E210101", share_capital_amount=2000000.0, net_assets_at_acquisition=2000000.0, investment_account_code="A110502", investment_amount=2500000.0, goodwill_amount=500000.0),
        },
        total_goodwill=500000.0, total_capital_reserve=0.0, is_completed=True,
    )

    conso_tb = TBAggregator.aggregate(coa=coa, translated_tbs=[tr_p, tr_s], period="2025-03-31", currency="INR", entity_hierarchy=hierarchy, goodwill_schedule=gw_sched)
    out_xlsx = tmp_path / "test_hydrated.xlsx"
    writer = ExcelReportWriter(coa, hierarchy, fx_table, company_name="Test Group", denomination="million", denomination_factor=1_000_000.0)
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[raw_p, raw_s],
        translated_tbs=[tr_p, tr_s],
        elimination_result=elim_res,
        consolidated_tb=conso_tb,
        goodwill_schedule=gw_sched,
    )

    wb_f = openpyxl.load_workbook(out_xlsx, data_only=False)
    wb_v = openpyxl.load_workbook(out_xlsx, data_only=True)

    assert "Goodwill_and_NCI" in wb_f.sheetnames
    # Verify EUR FX rate lookup hydrated 105.0 (not hardcoded 95.0)
    tr_ws = wb_v["Translated_TB"]
    eur_cash_rate = next(tr_ws.cell(r, 6).value for r in range(4, tr_ws.max_row + 1) if tr_ws.cell(r, 1).value == "S_EUR" and tr_ws.cell(r, 2).value == "A120401")
    assert eur_cash_rate == pytest.approx(105.0)

    # Verify bilateral elimination zeroed IC Rec & IC Pay in Consolidated_TB
    ctb_ws = wb_v["Consolidated_TB"]
    net_col = ctb_ws.max_column
    ic_rec_net = next(ctb_ws.cell(r, net_col).value for r in range(4, ctb_ws.max_row) if ctb_ws.cell(r, 1).value == "A120302")
    ic_pay_net = next(ctb_ws.cell(r, net_col).value for r in range(4, ctb_ws.max_row) if ctb_ws.cell(r, 1).value == "L320401")
    assert ic_rec_net == pytest.approx(0.0)
    assert ic_pay_net == pytest.approx(0.0)
    assert ctb_ws.cell(ctb_ws.max_row, net_col).value == pytest.approx(0.0)

    # Verify Balance Sheet balances in Millions and PAT/NCI (20% of S_EUR PAT = 0.20 * 1.03M = 0.206M)
    bs_ws = wb_v["Balance_Sheet"]
    bs_net_col = bs_ws.max_column
    chk_val = bs_ws.cell(bs_ws.max_row, bs_net_col).value
    assert chk_val == pytest.approx(0.0, abs=1e-4)

    pl_ws = wb_v["Profit_and_Loss"]
    pl_net_col = pl_ws.max_column
    nci_val = next(pl_ws.cell(r, pl_net_col).value for r in range(4, pl_ws.max_row + 1) if pl_ws.cell(r, 1).value == "Non-controlling interests")
    assert nci_val == pytest.approx(0.206, abs=1e-4)

    wb_f.close()
    wb_v.close()


def test_real_c2_run_122_excel_sync_if_present(tmp_path: Path):
    """If Apollo Hospitals c2_run_122_20250331 exists on disk, verify BS balances to 0.00 and Excel hydrates 100%."""
    run_path = Path(r"D:\Projects\FS Conso\inputs\workspaces\c2\runs\c2_run_122_20250331.json")
    if not run_path.exists():
        pytest.skip("Workspace run c2_run_122_20250331 not present.")

    from fs_conso.core.loader import load_coa_for_company, load_entity_hierarchy_for_company, load_fx_rates_for_company
    from fs_conso.core.company_manager import company_manager

    raw = json.loads(run_path.read_text(encoding="utf-8"))
    st = ConsolidationState(**raw["state"])
    coa = load_coa_for_company("c2")
    hierarchy = load_entity_hierarchy_for_company("c2")
    fx_table = load_fx_rates_for_company("c2", st.period)
    prof = company_manager.get_company("c2")

    bs = FinancialStatementBuilder.build_balance_sheet(st.consolidated_tb, coa=coa, entity_hierarchy=hierarchy)
    pl = FinancialStatementBuilder.build_profit_and_loss(st.consolidated_tb, coa=coa, entity_hierarchy=hierarchy)
    assert bs["is_balanced"] is True, f"BS variance was {bs['variance']}"
    assert bs["total_assets"] == pytest.approx(2485124000000.0)
    nci_row = next(r for r in pl["rows"] if r.get("tag") == "PAT_NCI")
    assert nci_row["values"]["consolidated_net"] == pytest.approx(0.0)

    out_xlsx = tmp_path / "c2_run_122_verified.xlsx"
    writer = ExcelReportWriter(
        coa, hierarchy, fx_table,
        company_name=prof.company_name if prof else "Apollo Hospitals",
        logo_path=company_manager.get_logo_path("c2"),
        denomination=st.denomination,
        denomination_factor=st.denomination_factor,
    )
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=st.raw_tbs,
        translated_tbs=st.translated_tbs,
        elimination_result=st.elimination_result,
        consolidated_tb=st.consolidated_tb,
        audit_log=st.audit_trail,
        cash_flow_statement=st.cash_flow_statement,
        equity_changes_statement=st.equity_changes_statement,
        mapping_decisions=st.mapping_decisions,
        goodwill_schedule=st.goodwill_schedule,
    )

    wb_f = openpyxl.load_workbook(out_xlsx, data_only=False)
    wb_v = openpyxl.load_workbook(out_xlsx, data_only=True)

    # Confirm zero None cached values for formula cells on Balance_Sheet & Profit_and_Loss
    for sname in ("Balance_Sheet", "Profit_and_Loss", "Consolidated_TB", "Goodwill_and_NCI"):
        ws_f = wb_f[sname]
        ws_v = wb_v[sname]
        for r in range(4, ws_f.max_row + 1):
            for c in range(3, ws_f.max_column + 1):
                fv = ws_f.cell(r, c).value
                if isinstance(fv, str) and fv.startswith("="):
                    cv = ws_v.cell(r, c).value
                    assert cv is not None, f"Formula {sname}!R{r}C{c} ({fv}) had None cached value"
                    assert not (isinstance(cv, str) and cv.startswith("#")), f"Formula error {cv} at {sname}!R{r}C{c}"

    bs_v = wb_v["Balance_Sheet"]
    bs_net_col = bs_v.max_column
    assert bs_v.cell(bs_v.max_row, bs_net_col).value == pytest.approx(0.0, abs=0.05)

    pl_v = wb_v["Profit_and_Loss"]
    pl_net_col = pl_v.max_column
    rev_val = next(pl_v.cell(r, pl_net_col).value for r in range(4, pl_v.max_row + 1) if "Revenue from Operations" in str(pl_v.cell(r, 1).value))
    assert rev_val == pytest.approx(1002691.0, abs=0.05)

    wb_f.close()
    wb_v.close()
