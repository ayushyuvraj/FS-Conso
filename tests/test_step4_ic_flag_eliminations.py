"""Tests for Step 4 IC-Flag (Y/N) + Counterparty Eliminations, Base-Currency Comparison, HITL & Exception Report."""

import io
from unittest.mock import patch
import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.agent.nodes import elimination_node
from fs_conso.agent.state import ConsolidationState
from fs_conso.core.aggregator import TBAggregator
from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.core.translator import FXTranslationEngine, TranslatedRow, TranslatedTrialBalance
from fs_conso.excel.ic_exception_report import ICExceptionReportWriter
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem
from fs_conso.models.elimination import EliminationStatus
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.trial_balance import StandardizedRow, StandardizedTrialBalance
from fs_conso.web.app import app, company_manager, session


def _build_hierarchy() -> EntityHierarchy:
    h = EntityHierarchy(parent_code="Parent", reporting_currency="INR")
    h.add_entity(LegalEntity(entity_code="Parent", entity_name="Parent Corp", input_currency="INR", is_parent=True, holding_percentage=1.0))
    h.add_entity(LegalEntity(entity_code="Sub_1", entity_name="Subsidiary 1", input_currency="USD", is_parent=False, holding_percentage=1.0))
    h.add_entity(LegalEntity(entity_code="Sub_2", entity_name="Subsidiary 2", input_currency="INR", is_parent=False, holding_percentage=1.0))
    return h


def _build_coa() -> ChartOfAccounts:
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A120302", account_name="IC Receivable", level_0_account="IC Receivable", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="L320401", account_name="IC Payable", level_0_account="IC Payable", account_type=AccountClassification.LIABILITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="A120401", account_name="Cash", level_0_account="Cash", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210101", account_name="Share Capital", level_0_account="Share Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="I410101", account_name="IC Revenue", level_0_account="IC Revenue", account_type=AccountClassification.INCOME, fs_statement="PL"))
    coa.add_item(COAItem(account_code="X510101", account_name="IC Expense", level_0_account="IC Expense", account_type=AccountClassification.EXPENSE, fs_statement="PL"))
    return coa


def test_cross_currency_translated_base_comparison_and_downstream_balance():
    """Parent in INR (8,000) vs Sub_1 in USD (100 USD @ 80 = 8,000 INR) -> Step 4 compares in INR and matches 0.00 delta."""
    h = _build_hierarchy()
    coa = _build_coa()
    fx = FXRateTable()
    fx.add_rate(FXRateEntry(from_currency="USD", to_currency="INR", as_on_date="31-Mar-2024", closing_rate=80.0, average_rate=80.0, historical_rate=80.0))

    std_parent = StandardizedTrialBalance(
        entity_code="Parent", period="31-Mar-2024", currency="INR",
        rows=[
            StandardizedRow(account_code="A120302", account_description="IC Receivable", amount=8000.0, local_account_code="1101", local_description="Receivable from Sub 1", entity_code="Parent", currency="INR", ic_flag="Y", ic_counterparty="Subsidiary 1"),
            StandardizedRow(account_code="E210101", account_description="Share Capital", amount=-8000.0, local_account_code="3101", local_description="Share Capital", entity_code="Parent", currency="INR", ic_flag="N"),
        ],
    )
    std_sub1 = StandardizedTrialBalance(
        entity_code="Sub_1", period="31-Mar-2024", currency="USD",
        rows=[
            StandardizedRow(account_code="A120401", account_description="Cash", amount=100.0, local_account_code="1001", local_description="Cash USD", entity_code="Sub_1", currency="USD", ic_flag="N"),
            StandardizedRow(account_code="L320401", account_description="IC Payable", amount=-100.0, local_account_code="2101", local_description="Payable to Parent", entity_code="Sub_1", currency="USD", ic_flag="Y", ic_counterparty="Parent"),
        ],
    )

    translator = FXTranslationEngine(coa, fx)
    trans_parent = translator.translate(std_parent, reporting_currency="INR")
    trans_sub1 = translator.translate(std_sub1, reporting_currency="INR")

    engine = IntercompanyEliminationEngine(abs_tolerance=100.0, pct_tolerance=0.01)
    res = engine.match_from_translated_tbs([trans_parent, trans_sub1], hierarchy=h, coa=coa, reporting_currency="INR", use_ai=False)

    assert res.matched_count == 1
    assert res.exception_count == 0
    assert res.reporting_currency == "INR"
    pair = res.pairs[0]
    assert pair.ic_group_id == "IC Group 1"
    assert pair.entity_code == "Parent"
    assert pair.counterparty_code == "Sub_1"
    assert pair.entity_amount == 8000.0
    assert pair.counterparty_amount == -8000.0
    assert pair.net_variance == 0.0
    assert pair.status == EliminationStatus.MATCHED

    # Downstream Step 6 Consolidated TB remains tallied at 0.00
    ctb = TBAggregator.aggregate(coa, [trans_parent, trans_sub1], elimination_vouchers=res.vouchers, entity_hierarchy=h)
    assert ctb.is_tallied is True


def test_tolerance_match_exception_and_missing_counter_entry():
    """Verifies Matched, Tolerance Match, and Exception (variance & one-sided missing counter-entry)."""
    h = _build_hierarchy()
    coa = _build_coa()

    tb_p = TranslatedTrialBalance(
        entity_code="Parent", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
        rows=[
            TranslatedRow(account_code="A120302", account_description="IC Receivable", category="Asset", source_currency="INR", source_amount=1050.0, rate_applied=1.0, rate_type="Identity", translated_amount=1050.0, ic_flag="Y", ic_counterparty="Sub_1"),
            TranslatedRow(account_code="A120302", account_description="IC Loan", category="Asset", source_currency="INR", source_amount=5000.0, rate_applied=1.0, rate_type="Identity", translated_amount=5000.0, ic_flag="Y", ic_counterparty="Sub_2"),
        ],
    )
    tb_s1 = TranslatedTrialBalance(
        entity_code="Sub_1", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
        rows=[
            TranslatedRow(account_code="L320401", account_description="IC Payable", category="Liability", source_currency="INR", source_amount=-1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=-1000.0, ic_flag="Y", ic_counterparty="Parent"),
        ],
    )
    tb_s2 = TranslatedTrialBalance(
        entity_code="Sub_2", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
        rows=[],
    )

    engine = IntercompanyEliminationEngine(abs_tolerance=100.0, pct_tolerance=0.01)
    res = engine.match_from_translated_tbs([tb_p, tb_s1, tb_s2], hierarchy=h, coa=coa, reporting_currency="INR", use_ai=False)

    assert res.tolerance_warning_count == 1  # |1050 - 1000| = 50 <= 100
    assert res.exception_count == 1          # Sub_2 missing counter-entry -> Exception
    p_tol = next(p for p in res.pairs if p.counterparty_code == "Sub_1")
    p_exc = next(p for p in res.pairs if p.counterparty_code == "Sub_2")
    assert p_tol.status == EliminationStatus.TOLERANCE_WARNING
    assert p_exc.status == EliminationStatus.EXCEPTION
    assert p_exc.has_counter_entry is False
    assert p_exc.net_variance == 5000.0


def test_ambiguous_multi_row_routes_to_hitl_and_resolves_via_api():
    """Ambiguous multi-row IC transactions route to Step 4 HITL dropdown and resolve via /api/pipeline/eliminations/resolve-hitl."""
    h = _build_hierarchy()
    coa = _build_coa()
    prof = company_manager.create_company(
        company_id="test_step4_hitl",
        company_name="Step 4 HITL Group",
        company_code="Parent",
        reporting_currency="INR",
    )
    prof.entity_hierarchy = h
    prof.group_coa = coa
    company_manager.save_company(prof)

    try:
        client = TestClient(app)
        client.post("/api/companies/switch", json={"company_id": "test_step4_hitl"})

        tb_p = TranslatedTrialBalance(
            entity_code="Parent", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
            rows=[
                TranslatedRow(account_code="A120302", account_description="Item Alpha", local_description="Item Alpha", category="Asset", source_currency="INR", source_amount=1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=1000.0, ic_flag="Y", ic_counterparty="Sub_1"),
                TranslatedRow(account_code="A120302", account_description="Item Beta", local_description="Item Beta", category="Asset", source_currency="INR", source_amount=1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=1000.0, ic_flag="Y", ic_counterparty="Sub_1"),
            ],
        )
        tb_s1 = TranslatedTrialBalance(
            entity_code="Sub_1", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
            rows=[
                TranslatedRow(account_code="L320401", account_description="Balance X", local_description="Balance X", category="Liability", source_currency="INR", source_amount=-1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=-1000.0, ic_flag="Y", ic_counterparty="Parent"),
                TranslatedRow(account_code="L320401", account_description="Balance Y", local_description="Balance Y", category="Liability", source_currency="INR", source_amount=-1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=-1000.0, ic_flag="Y", ic_counterparty="Parent"),
            ],
        )

        session.state = ConsolidationState(
            company_id="test_step4_hitl",
            period="31-Mar-2024",
            current_step=4,
            completed_steps=[1, 2, 3],
            translated_tbs=[tb_p, tb_s1],
        )
        with patch("fs_conso.core.elimination_engine.config.gemini_api_key", ""):
            session.state = elimination_node(session.state)

        assert session.state.is_blocked is True
        assert session.state.elimination_result.unresolved_hitl_count == 2
        hitl_pair_1 = session.state.elimination_result.pairs[0]
        assert hitl_pair_1.needs_hitl is True
        assert len(hitl_pair_1.candidates) == 2

        # Resolve first pair via API
        r_res1 = client.post("/api/pipeline/eliminations/resolve-hitl", json={
            "row_id": hitl_pair_1.row_id,
            "counterparty_row_id": hitl_pair_1.candidates[0].row_id,
        })
        assert r_res1.status_code == 200
        # Resolve second pair (now remaining 1-to-1 auto-matches!)
        assert r_res1.json()["eliminations"]["matched_count"] == 2
        assert r_res1.json()["is_blocked"] is False
        assert 4 in r_res1.json()["completed_steps"]

        # Download Exception Report via API
        dl = client.get("/api/pipeline/eliminations/exception-report")
        assert dl.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in dl.headers["content-type"]
        wb = openpyxl.load_workbook(io.BytesIO(dl.content))
        assert "IC_Exception_Report" in wb.sheetnames
        assert "Exception_Details" in wb.sheetnames
    finally:
        company_manager.delete_company("test_step4_hitl")


def test_ic_exception_report_matrix_shading_and_deltas():
    """Verifies upper half + diagonal are shaded gray (#808080) and lower triangle shows red delta."""
    h = _build_hierarchy()
    coa = _build_coa()
    tb_p = TranslatedTrialBalance(
        entity_code="Parent", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
        rows=[TranslatedRow(account_code="A120302", account_description="IC Receivable", category="Asset", source_currency="INR", source_amount=1500.0, rate_applied=1.0, rate_type="Identity", translated_amount=1500.0, ic_flag="Y", ic_counterparty="Sub_1")],
    )
    tb_s1 = TranslatedTrialBalance(
        entity_code="Sub_1", period="31-Mar-2024", source_currency="INR", reporting_currency="INR",
        rows=[TranslatedRow(account_code="L320401", account_description="IC Payable", category="Liability", source_currency="INR", source_amount=-1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=-1000.0, ic_flag="Y", ic_counterparty="Parent")],
    )
    engine = IntercompanyEliminationEngine(abs_tolerance=100.0, pct_tolerance=0.01)
    res = engine.match_from_translated_tbs([tb_p, tb_s1], hierarchy=h, coa=coa, reporting_currency="INR", use_ai=False)

    xlsx_bytes = ICExceptionReportWriter.build_bytes(res, hierarchy=h, reporting_currency="INR")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb["IC_Exception_Report"]

    assert ws.cell(4, 3).value == "Counter Party"
    assert ws.cell(5, 1).value == "Account codes"
    assert ws.cell(5, 3).value == "Entity"

    # Row 6 corresponds to Sub_1 (index 1) vs Parent (col 4, index 0 -> lower triangle!)
    assert ws.cell(6, 4).value == 500.0
    assert ws.cell(6, 4).font.color.rgb.endswith("C00000")
    # Diagonal & upper triangle (col 5 = Sub_1, col 6 = Sub_2) shaded 808080
    assert ws.cell(6, 5).fill.start_color.rgb.endswith("808080")
    assert ws.cell(6, 6).fill.start_color.rgb.endswith("808080")
