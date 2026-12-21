"""Tests for Step 5 COA Target Resolution, FCTR/Goodwill Deduplication, and Partial Ownership NCI."""

from pathlib import Path
from unittest.mock import patch

import openpyxl

from fs_conso.core.aggregator import TBAggregator
from fs_conso.core.coa_resolver import COATargetResolver
from fs_conso.core.goodwill_engine import GoodwillEngine
from fs_conso.core.loader import load_coa_for_company
from fs_conso.core.translator import FXTranslationEngine
from fs_conso.excel.report_writer import ExcelReportWriter
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.goodwill import GoodwillEntityData, GoodwillSchedule
from fs_conso.models.trial_balance import StandardizedRow, StandardizedTrialBalance


def test_legal_entity_is_parent_ignores_100pct_subsidiary():
    parent = LegalEntity(entity_code="P", entity_name="Parent Corp", parent_entity_code=None, holding_percentage=1.0)
    sub_100 = LegalEntity(entity_code="S1", entity_name="Wholly Owned Sub", parent_entity_code="P", holding_percentage=1.0)
    sub_80 = LegalEntity(entity_code="S2", entity_name="Partial Sub", parent_entity_code="P", holding_percentage=0.8)

    assert parent.is_parent is True
    assert sub_100.is_parent is False
    assert sub_80.is_parent is False


def test_coa_target_resolver_real_c2_and_mhel_coas():
    COATargetResolver.clear_cache()

    c2_coa = load_coa_for_company("c2")
    if c2_coa and c2_coa.items:
        t_c2 = COATargetResolver.resolve_consolidation_targets(c2_coa, use_ai=False)
        # c2 has A110301 as Computer Software; real Goodwill is A110201
        assert t_c2.goodwill.code != "A110301"
        assert "goodwill" in t_c2.goodwill.name.lower()
        assert t_c2.goodwill.is_synthetic is False

    mhel_coa = load_coa_for_company("mhel")
    if mhel_coa and mhel_coa.items:
        t_mhel = COATargetResolver.resolve_consolidation_targets(mhel_coa, use_ai=False)
        # Must pick Goodwill on acquisition and NEVER Goodwill impairment
        assert t_mhel.goodwill.code == "A11000401"
        assert "impairment" not in t_mhel.goodwill.name.lower()
        assert t_mhel.goodwill.is_synthetic is False
        # Must pick BS Equity FCTR reserve line instead of synthesizing duplicate O620102
        assert t_mhel.fctr.code == "E21000207"
        assert t_mhel.fctr.is_synthetic is False
        assert t_mhel.nci_equity.code.startswith("E22")


def test_coa_target_resolver_ai_disambiguates_fcta_and_synthetic_no_collision():
    COATargetResolver.clear_cache()

    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A110301", account_name="Computer Software", level_0_account="Computer Software", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210301", account_name="Securities Premium", level_0_account="Securities Premium", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E219001", account_name="Foreign Currency Adj Reserve (Non-INR)", level_0_account="Foreign Currency Adj Reserve (Non-INR)", account_type=AccountClassification.EQUITY, fs_statement="BS"))

    class _FakeResp:
        text = '{"fctr": {"account_code": "E219001", "confidence": 0.96, "reasoning": "Foreign Currency Adj Reserve is FCTR"}}'

    class _FakeModels:
        def generate_content(self, **kwargs):
            assert kwargs.get("config", {}).get("temperature") == 0.0
            return _FakeResp()

    class _FakeClient:
        models = _FakeModels()

    with patch("fs_conso.core.coa_resolver.settings.gemini_api_key", "AIzaSyFakeKeyForUnitTest1234567890"):
        with patch("google.genai.Client", return_value=_FakeClient()):
            targets = COATargetResolver.resolve_consolidation_targets(coa, use_ai=True)

    assert targets.fctr.code == "E219001"
    assert targets.fctr.resolution_method == "AI_AGENT"
    assert targets.fctr.is_synthetic is False
    # Goodwill absent -> synthetic, MUST NOT collide with existing A110301 Computer Software
    assert targets.goodwill.is_synthetic is True
    assert targets.goodwill.code != "A110301"
    # NCI absent -> synthetic, MUST NOT collide with existing E210301 Securities Premium
    assert targets.nci_equity.is_synthetic is True
    assert targets.nci_equity.code != "E210301"


def test_partial_ownership_goodwill_and_excel_formulas_balance(tmp_path: Path):
    COATargetResolver.clear_cache()

    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A11000401", account_name="Goodwill on acquisition", level_0_account="Goodwill on acquisition", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="A110502", account_name="Investment in Subsidiary", level_0_account="Investment in Subsidiary", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="A120401", account_name="Cash & Bank", level_0_account="Cash & Bank", account_type=AccountClassification.ASSET, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210101", account_name="Equity Share Capital", level_0_account="Equity Share Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210102", account_name="Retained Earnings", level_0_account="Retained Earnings", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E210103", account_name="Capital Reserve on Consolidation", level_0_account="Capital Reserve on Consolidation", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E22000001", account_name="Non-Controlling Interests", level_0_account="Non-Controlling Interests", account_type=AccountClassification.EQUITY, fs_statement="BS"))
    coa.add_item(COAItem(account_code="E21000207", account_name="Foreign currency translation reserve", level_0_account="Foreign currency translation reserve", account_type=AccountClassification.EQUITY, fs_statement="BS"))

    hier = EntityHierarchy(parent_code="P", reporting_currency="INR")
    hier.add_entity(LegalEntity(entity_code="P", entity_name="Parent Ltd", input_currency="INR", parent_entity_code=None, holding_percentage=1.0))
    hier.add_entity(LegalEntity(entity_code="S1", entity_name="Sub 80% GmbH", input_currency="EUR", parent_entity_code="P", holding_percentage=0.80))

    sched = GoodwillSchedule(
        company_id="partial-co",
        period="2025-03-31",
        reporting_currency="INR",
        parent_entity_code="P",
        entities=["P", "S1"],
        data_by_entity={
            "P": GoodwillEntityData(entity_code="P", is_parent=True, share_capital_amount=5000.0, holding_percentage=1.0),
            "S1": GoodwillEntityData(
                entity_code="S1",
                is_parent=False,
                share_capital_l0_code="E210101",
                share_capital_amount=1000.0,
                retained_earnings_amount=0.0,
                investment_account_code="A110502",
                investment_amount=900.0,
                holding_percentage=0.80,
            ),
        },
    )
    GoodwillEngine.sync_coa_targets(sched, coa)
    sched = GoodwillEngine.recalculate_schedule(sched)
    s1 = sched.data_by_entity["S1"]
    # Parent Share = 80% * 1000 = 800 -> Goodwill = 900 - 800 = 100, NCI Equity = 200
    assert s1.goodwill_amount == 100.0
    assert s1.nci_equity_amount == 200.0
    assert sched.goodwill_l0_code == "A11000401"
    assert sched.nci_equity_l0_code == "E22000001"
    assert sched.fctr_l0_code == "E21000207"

    fx = FXRateTable()
    fx.add_rate(FXRateEntry(from_currency="INR", to_currency="INR", as_on_date="2025-03-31", closing_rate=1.0, average_rate=1.0, historical_rate=1.0))
    fx.add_rate(FXRateEntry(from_currency="EUR", to_currency="INR", as_on_date="2025-03-31", closing_rate=90.0, average_rate=88.0, historical_rate=85.0))

    std_p = StandardizedTrialBalance(entity_code="P", period="2025-03-31", currency="INR", rows=[
        StandardizedRow(account_code="A110502", account_description="Inv S1", local_account_code="A110502", local_description="Inv S1", entity_code="P", currency="INR", amount=900.0),
        StandardizedRow(account_code="A120401", account_description="Cash", local_account_code="A120401", local_description="Cash", entity_code="P", currency="INR", amount=4100.0),
        StandardizedRow(account_code="E210101", account_description="Equity Share Capital", local_account_code="E210101", local_description="Share Capital", entity_code="P", currency="INR", amount=-5000.0),
    ])
    # S1 in EUR translated with Equity Historical 1000/85 EUR -> INR, Cash = 10/90 -> unbalanced rate difference plugs FCTR
    std_s1 = StandardizedTrialBalance(entity_code="S1", period="2025-03-31", currency="EUR", rows=[
        StandardizedRow(account_code="A120401", account_description="Cash & Bank", local_account_code="L_CASH", local_description="Cash EUR", entity_code="S1", currency="EUR", amount=10.0),
        StandardizedRow(account_code="E210101", account_description="Equity Share Capital", local_account_code="L_SC", local_description="SC EUR", entity_code="S1", currency="EUR", amount=-10.0),
    ])
    tr_eng = FXTranslationEngine(coa, fx)
    t_p = tr_eng.translate(std_p, "INR")
    t_s1 = tr_eng.translate(std_s1, "INR")
    # FCTR plug uses resolved COA code E21000207 instead of creating duplicate O620102
    assert t_s1.fctr_row is not None
    assert t_s1.fctr_row.account_code == "E21000207"

    ctb = TBAggregator.aggregate(coa=coa, translated_tbs=[t_p, t_s1], entity_hierarchy=hier, goodwill_schedule=sched)
    assert abs(ctb.total_consolidated) < 0.01
    assert next(r for r in ctb.rows if r.account_code == "A11000401").consolidated_total == 100.0
    assert next(r for r in ctb.rows if r.account_code == "E22000001").consolidated_total == -200.0
    assert all(r.account_code != "A110301" for r in ctb.rows)

    out_xlsx = tmp_path / "partial_ownership.xlsx"
    writer = ExcelReportWriter(coa, hier, fx, company_name="Partial Group")
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[],
        translated_tbs=[t_p, t_s1],
        elimination_result=None,
        consolidated_tb=ctb,
        goodwill_schedule=sched,
    )
    wb_v = openpyxl.load_workbook(out_xlsx, data_only=True)
    ws_t = wb_v["Translated_TB"]
    assert ws_t.cell(row=3, column=8).value == "Local GL Code"
    wb_f = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws_gw = wb_f["Goodwill_and_NCI"]
    sc_total_formula = str(ws_gw.cell(row=4, column=4).value or "")
    assert "SUM(" in sc_total_formula
    assert "ABS(SUMIFS(Translated_TB))" not in sc_total_formula
