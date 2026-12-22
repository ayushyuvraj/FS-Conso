"""Tests for Current Year Profit Routing, Note TB Persistence, Dual Exports, and Step 2 Deduplication."""

import json
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.core.company_manager import company_manager
from fs_conso.core.disclosure_manager import DisclosureManager, strip_numeric_data_cells
from fs_conso.core.mapper import COAMappingEngine
from fs_conso.core.note_tb_linker import hydrate_note_tb_links
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.models.disclosure import DisclosureCell, NoteDisclosureTemplate
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.models.trial_balance import (
    RawTBRow,
    RawTrialBalance,
    StandardizedTrialBalance,
)
from fs_conso.agent.state import ConsolidationState
from fs_conso.web.app import app, session


def _build_mhel_like_hierarchy_coa() -> ChartOfAccounts:
    coa = ChartOfAccounts()
    items = [
        ("A120401", "Cash and bank balances", {"level_3": "Balance Sheet", "level_2": "Assets", "level_1": "Current Assets", "level_0_account": "Cash and bank balances"}, AccountClassification.ASSET, "BS"),
        ("E210101", "Equity share capital", {"level_3": "Balance Sheet", "level_2": "Equity", "level_1": "Share Capital", "level_0_account": "Equity share capital"}, AccountClassification.EQUITY, "BS"),
        ("E210102", "Retained earnings", {"level_3": "Balance Sheet", "level_2": "Equity", "level_1": "Other equity", "level_0_account": "Retained earnings"}, AccountClassification.EQUITY, "BS"),
        ("E21000207", "Foreign currency translation reserve", {"level_3": "Balance Sheet", "level_2": "Equity", "level_1": "Other equity", "level_0_account": "Foreign currency translation reserve"}, AccountClassification.EQUITY, "BS"),
        ("E22000002", "NCI - Share of reserves and retained earnings", {"level_3": "Balance Sheet", "level_2": "Equity", "level_1": "Non-controlling interests"}, AccountClassification.EQUITY, "BS"),
        ("I410101", "Revenue from operations", {"level_3": "Statement of Profit and Loss", "level_2": "Income", "level_1": "Revenue", "level_0_account": "Revenue from operations"}, AccountClassification.INCOME, "PL"),
        ("X510101", "Operating expenses", {"level_3": "Statement of Profit and Loss", "level_2": "Expenses", "level_1": "Operating expenses", "level_0_account": "Operating expenses"}, AccountClassification.EXPENSE, "PL"),
    ]
    for code, name, lvls, cls, stmt in items:
        coa.add_item(COAItem(account_code=code, account_name=name, account_type=cls, fs_statement=stmt, **lvls))
    return coa


def test_current_year_profit_routes_to_other_equity_not_nci():
    coa = _build_mhel_like_hierarchy_coa()
    hier = EntityHierarchy(parent_code="P", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P", entity_name="Parent", parent_entity_code=None, holding_percentage=1.0))
    hier.add_entity(LegalEntity(entity_code="S1", entity_name="Sub 80", parent_entity_code="P", holding_percentage=0.80))

    # P: Cash +1000, SC -800, Revenue -500, Exp +300 -> PAT P = 200 (100% owners)
    # S1: Cash +500, SC -400, Revenue -200, Exp +100 -> PAT S1 = 100 (80 owners, 20 NCI)
    ctb = ConsolidatedTrialBalance(
        period="2025-03-31",
        currency="INR",
        entity_codes=["P", "S1"],
        rows=[
            ConsolidatedTBRow(account_code="A120401", account_description="Cash", entity_balances={"P": 1000.0, "S1": 500.0}, total_entities=1500.0, consolidated_total=1500.0),
            ConsolidatedTBRow(account_code="E210101", account_description="Share Capital", entity_balances={"P": -800.0, "S1": -400.0}, total_entities=-1200.0, consolidated_total=-1200.0),
            ConsolidatedTBRow(account_code="I410101", account_description="Revenue", entity_balances={"P": -500.0, "S1": -200.0}, total_entities=-700.0, consolidated_total=-700.0),
            ConsolidatedTBRow(account_code="X510101", account_description="Expenses", entity_balances={"P": 300.0, "S1": 100.0}, total_entities=400.0, consolidated_total=400.0),
        ],
    )
    bs = FinancialStatementBuilder.build_balance_sheet(ctb, coa=coa, entity_hierarchy=hier)
    pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa, entity_hierarchy=hier)

    assert bs["is_balanced"] is True
    assert bs["variance"] == 0.0

    pat_owners_row = next(r for r in bs["rows"] if r.get("tag") == "CURRENT_YEAR_PAT")
    pat_nci_row = next(r for r in bs["rows"] if r.get("tag") == "CURRENT_YEAR_PAT_NCI")

    assert pat_owners_row["values"]["consolidated_net"] == pytest.approx(280.0)
    assert pat_nci_row["values"]["consolidated_net"] == pytest.approx(20.0)
    # Owners PAT MUST sit inside Equity / Other equity, NOT inside Non-controlling interests
    path_lower = " ".join(pat_owners_row["section_path"]).lower()
    assert "non-controlling" not in path_lower
    assert "non-controlling" in " ".join(pat_nci_row["section_path"]).lower()
    assert next(r for r in pl["rows"] if r.get("tag") == "PAT_OWNERS")["values"]["consolidated_net"] == pytest.approx(280.0)
    assert next(r for r in pl["rows"] if r.get("tag") == "PAT_NCI")["values"]["consolidated_net"] == pytest.approx(20.0)


def test_cross_run_note_tb_link_persistence_and_excel_sumifs(tmp_path: Path):
    coa = _build_mhel_like_hierarchy_coa()
    hier = EntityHierarchy(parent_code="P", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P", entity_name="Parent", parent_entity_code=None, holding_percentage=1.0))

    tpl_rows = [
        [
            DisclosureCell(value="Particulars", data_type="text", is_header=True, bold=True),
            DisclosureCell(value="Amount", data_type="text", is_header=True, bold=True, align="right"),
        ],
        [
            DisclosureCell(value="Cash & Bank Balance (CTB)", data_type="text"),
            DisclosureCell(
                value=1500.0, computed_value=1500.0, data_type="number", align="right",
                source_type="CTB", source_code="A120401", source_label="Cash and bank balances",
                source_field="consolidated_total", source_sign="natural", is_overridden=False,
            ),
        ],
        [
            DisclosureCell(value="Share Capital (TTB)", data_type="text"),
            DisclosureCell(
                value=800.0, computed_value=800.0, data_type="number", align="right",
                source_type="TTB", source_entity_code="P", source_code="LOCAL_SC", source_label="Share Cap",
                source_sign="negate", is_overridden=False,
            ),
        ],
        [
            DisclosureCell(value="Manual Reserve", data_type="text"),
            DisclosureCell(value=50.0, computed_value=50.0, data_type="number", align="right", is_overridden=True),
        ],
        [
            DisclosureCell(value="Total Check", data_type="text", is_total=True, bold=True),
            DisclosureCell(value="=SUM(B2:B4)", data_type="formula", is_total=True, bold=True, align="right"),
        ],
    ]

    # Stripping template for Company Profile must keep TB links while clearing cached numbers
    stripped = strip_numeric_data_cells(tpl_rows)
    assert stripped[1][1].value is None
    assert stripped[1][1].source_type == "CTB"
    assert stripped[1][1].source_code == "A120401"
    assert stripped[2][1].source_type == "TTB"
    assert stripped[2][1].source_code == "LOCAL_SC"
    assert stripped[3][1].value is None  # manual value stripped

    # Run #2 arrives with updated balances
    run2_state = ConsolidationState(
        company_id="co-test",
        period="2026-03-31",
        denomination="units",
        denomination_factor=1.0,
        raw_tbs=[RawTrialBalance(entity_code="P", currency="INR", period="2026-03-31", rows=[RawTBRow(account_code="L_CASH", account_description="Cash", amount=2400.0), RawTBRow(account_code="LOCAL_SC", account_description="Share Cap", amount=-1200.0)])],
        translated_tbs=[TranslatedTrialBalance(entity_code="P", period="2026-03-31", reporting_currency="INR", rows=[TranslatedRow(account_code="A120401", local_account_code="L_CASH", account_description="Cash", category="Asset", source_currency="INR", source_amount=2400.0, rate_applied=1.0, rate_type="Closing", translated_amount=2400.0), TranslatedRow(account_code="E210101", local_account_code="LOCAL_SC", account_description="Share Cap", category="Equity", source_currency="INR", source_amount=-1200.0, rate_applied=1.0, rate_type="Historical", translated_amount=-1200.0)])],
        consolidated_tb=ConsolidatedTrialBalance(period="2026-03-31", currency="INR", entity_codes=["P"], rows=[
            ConsolidatedTBRow(account_code="A120401", account_description="Cash", entity_balances={"P": 2400.0}, total_entities=2400.0, consolidated_total=2400.0),
            ConsolidatedTBRow(account_code="E210101", account_description="Share Cap", entity_balances={"P": -1200.0}, total_entities=-1200.0, consolidated_total=-1200.0),
        ]),
    )

    hyd, cnt = hydrate_note_tb_links(stripped, run2_state)
    assert cnt == 2
    assert hyd[1][1].computed_value == pytest.approx(2400.0)
    assert hyd[2][1].computed_value == pytest.approx(1200.0)
    assert hyd[4][1].computed_value == pytest.approx(3600.0)

    # Master Excel export writes live =SUMIFS formulas on TB-linked cells
    fx = FXRateTable()
    fx.add_rate(FXRateEntry(from_currency="INR", to_currency="INR", as_on_date="2026-03-31", closing_rate=1.0, average_rate=1.0, historical_rate=1.0))
    out_xlsx = tmp_path / "master_tb_linked.xlsx"
    writer = ExcelReportWriter(coa, hier, fx, company_name="Test Corp")
    disc_dict = {
        "line_item_tag": "CASH",
        "note_number": "8",
        "nomenclature": "TEST_Cash",
        "rows": [[c.model_dump(mode="json") for c in r] for r in hyd],
        "merges": [],
        "col_widths": [220, 140],
    }
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=run2_state.raw_tbs,
        translated_tbs=run2_state.translated_tbs,
        elimination_result=None,
        consolidated_tb=run2_state.consolidated_tb,
        note_disclosures=[disc_dict],
    )
    wb_f = openpyxl.load_workbook(out_xlsx, data_only=False)
    note_sheet_name = next(s for s in wb_f.sheetnames if s.startswith("Note_8"))
    ws_note = wb_f[note_sheet_name]
    assert "SUMIFS(Consolidated_TB!" in str(ws_note.cell(row=4, column=2).value)
    assert "SUMIFS(Translated_TB!" in str(ws_note.cell(row=5, column=2).value)
    assert str(ws_note.cell(row=7, column=2).value) == "=SUM(B4:B6)"

    wb_v = openpyxl.load_workbook(out_xlsx, data_only=True)
    assert wb_v[note_sheet_name].cell(row=4, column=2).value == pytest.approx(2400.0)
    assert wb_v[note_sheet_name].cell(row=5, column=2).value == pytest.approx(1200.0)
    assert wb_v[note_sheet_name].cell(row=7, column=2).value == pytest.approx(3600.0)


def test_step2_cross_entity_dedup_ai_standardization():
    coa = _build_mhel_like_hierarchy_coa()
    mapper = COAMappingEngine(coa)

    tb1 = RawTrialBalance(entity_code="S1", currency="INR", period="2025-03-31", rows=[
        RawTBRow(account_code="L_1001", account_description="Bank Balances In Current Accounts", amount=100.0)
    ])
    tb2 = RawTrialBalance(entity_code="S2", currency="INR", period="2025-03-31", rows=[
        RawTBRow(account_code="99123", account_description="bank balances in current accounts", amount=250.0)
    ])

    call_count = {"n": 0}

    class _FakeResp:
        text = '[{"item_id": "ITEM_1", "local_code": "L_1001", "top_matches": [{"group_account_code": "A120401", "confidence": 0.85}, {"group_account_code": "E210102", "confidence": 0.15}]}]'
        usage_metadata = None

    class _FakeModels:
        def generate_content(self, **kwargs):
            call_count["n"] += 1
            return _FakeResp()

    class _FakeClient:
        models = _FakeModels()

    with patch("fs_conso.core.mapper.config.gemini_api_key", "AIzaSyFakeKeyForUnitTest1234567890"):
        with patch("google.genai.Client", return_value=_FakeClient()):
            results = mapper.standardize_all_trial_balances([tb1, tb2], company_id="dedup-test", use_ai=True)
    decisions = results[0][1] + results[1][1]

    # Identical descriptions across S1 & S2 must deduplicate into ONE AI request & produce IDENTICAL candidates
    assert call_count["n"] == 1
    assert len(decisions) == 2
    assert decisions[0].group_code == "A120401"
    assert decisions[1].group_code == "A120401"
    # Balance Sheet nature gating strips Equity candidate E210102 from Asset "Bank Balances"
    assert [c["group_account_code"] for c in decisions[0].candidates] == ["A120401"]
    assert [c["group_account_code"] for c in decisions[1].candidates] == ["A120401"]
    assert decisions[0].provenance_origin == "GEMINI_AI"
    assert decisions[1].provenance_origin == "GEMINI_AI"


def test_step7_dual_note_download_and_baseline_sync_api(tmp_path: Path):
    client = TestClient(app)
    orig_state = session.state
    orig_comp = session.active_company_id
    try:
        comp_id = "c2"
        prof = company_manager.get_company(comp_id)
        if not prof:
            pytest.skip("Company c2 not present")
        session.active_company_id = comp_id
        session.state = ConsolidationState(
            company_id=comp_id,
            period="2025-03-31",
            note_disclosures={
                "CASH": {
                    "line_item_tag": "CASH",
                    "note_number": "8",
                    "nomenclature": "C2_Cash",
                    "rows": [
                        [{"value": "Particulars", "data_type": "text", "is_header": True}, {"value": "Amount", "data_type": "text", "is_header": True}],
                        [{"value": "Cash in hand", "data_type": "text"}, {"value": 420.5, "computed_value": 420.5, "data_type": "number", "align": "right"}],
                    ],
                    "merges": [],
                    "col_widths": [200, 120],
                }
            },
        )

        # Export WITH numbers (even with ?company_id= passed!)
        r_num = client.get(f"/api/step7/notes/CASH/export-xlsx?company_id={comp_id}&mode=with_numbers")
        assert r_num.status_code == 200
        p_num = tmp_path / "note_num.xlsx"
        p_num.write_bytes(r_num.content)
        wb_num = openpyxl.load_workbook(p_num, data_only=True)
        assert wb_num.active.cell(row=2, column=2).value == pytest.approx(420.5)

        # Export FORMAT ONLY -> numbers stripped!
        r_fmt = client.get(f"/api/step7/notes/CASH/export-xlsx?company_id={comp_id}&mode=format_only")
        assert r_fmt.status_code == 200
        p_fmt = tmp_path / "note_fmt.xlsx"
        p_fmt.write_bytes(r_fmt.content)
        wb_fmt = openpyxl.load_workbook(p_fmt, data_only=True)
        assert wb_fmt.active.cell(row=2, column=2).value in (None, "")

        # Baseline clear honors explicit '-- None --'
        r_clr = client.post("/api/step7/baseline", json={"prior_run_id": "__NONE__", "explicit_none": True})
        assert r_clr.status_code == 200
        assert r_clr.json()["prior_baseline"]["has_baseline"] is False

        # /api/financial-statements baseline stays strictly in sync with Cash Flow prior_run_id
        session.state.step7_baseline_explicit_none = False
        session.state.step7_prior_run_id = None
        session.state.consolidated_tb = ConsolidatedTrialBalance(
            period="2025-03-31",
            currency="INR",
            entity_codes=["P"],
            rows=[ConsolidatedTBRow(account_code="A1", account_description="Cash", entity_balances={"P": 100.0}, total_entities=100.0, consolidated_total=100.0)],
            net_consolidated_total=0.0,
        )
        session.state.cash_flow_statement = {"initialized": True, "items": [], "prior_run_id": None}
        r_fs_none = client.get("/api/financial-statements")
        assert r_fs_none.status_code == 200
        assert r_fs_none.json()["prior_baseline"]["has_baseline"] is False
        assert r_fs_none.json()["prior_baseline"]["prior_run_id"] is None

        runs = r_fs_none.json().get("baseline_runs") or []
        if runs:
            session.state.cash_flow_statement = {"initialized": True, "items": [], "prior_run_id": runs[0]["run_id"]}
            r_fs_set = client.get("/api/financial-statements")
            assert r_fs_set.status_code == 200
            assert r_fs_set.json()["prior_baseline"]["has_baseline"] is True
            assert r_fs_set.json()["prior_baseline"]["prior_run_id"] == runs[0]["run_id"]
    finally:
        session.state = orig_state
        session.active_company_id = orig_comp
