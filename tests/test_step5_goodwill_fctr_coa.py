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


def test_retained_earnings_and_capital_reserve_coa_first_and_dynamic_fallback(tmp_path):
    """Verify COA-first RE/CR resolution, zero synthetic omission, and dynamic Excel sync."""
    from pathlib import Path
    import openpyxl
    from fs_conso.core.aggregator import TBAggregator
    from fs_conso.core.coa_resolver import COATargetResolver
    from fs_conso.core.goodwill_engine import GoodwillEngine
    from fs_conso.core.loader import load_coa_for_company
    from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
    from fs_conso.excel.report_writer import ExcelReportWriter
    from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
    from fs_conso.models.entity import EntityHierarchy, LegalEntity
    from fs_conso.models.fx import FXRateEntry, FXRateTable
    from fs_conso.models.goodwill import GoodwillEntityData, GoodwillSchedule
    from fs_conso.models.trial_balance import RawTBRow, RawTrialBalance

    # 1. Real MHEL & C2 COA target checks when workspace files exist
    for cid, expected in [
        ("mhel", {"re": "E21000205", "cr": "E21000204", "gw": "A11000401"}),
        ("c2", {"re": "E210201", "cr": "E210302", "gw": "A110201"}),
    ]:
        coa_real = load_coa_for_company(cid)
        if coa_real and coa_real.items:
            res = COATargetResolver.resolve_consolidation_targets(coa_real, use_ai=False)
            assert res.retained_earnings.code == expected["re"]
            assert res.capital_reserve.code == expected["cr"]
            assert res.goodwill.code == expected["gw"]
            assert res.retained_earnings.is_synthetic is False
            assert res.capital_reserve.is_synthetic is False
            assert res.goodwill.is_synthetic is False

    # 2. Minimal COA lacking Goodwill/CR/RE: zero synthetics omitted, non-zero labeled Dynamically Configured
    min_coa = ChartOfAccounts(items={
        "A120401": COAItem(account_code="A120401", account_name="Cash", level_0_account="Cash", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "A110502": COAItem(account_code="A110502", account_name="Investment in Sub", level_0_account="Investment in Sub", account_type=AccountClassification.ASSET, fs_statement="BS"),
        "E210101": COAItem(account_code="E210101", account_name="Equity Share Capital", level_0_account="Equity Share Capital", account_type=AccountClassification.EQUITY, fs_statement="BS"),
    })
    hier = EntityHierarchy(parent_code="P", reporting_currency="INR", entities={
        "P": LegalEntity(entity_code="P", entity_name="Parent", input_currency="INR", holding_percentage=1.0),
        "S1": LegalEntity(entity_code="S1", entity_name="Sub 1", input_currency="INR", parent_entity_code="P", holding_percentage=1.0),
    })
    tr_p = TranslatedTrialBalance(entity_code="P", period="2025-03-31", reporting_currency="INR", rows=[
        TranslatedRow(account_code="A120401", account_description="Cash", source_currency="INR", source_amount=500.0, rate_applied=1.0, rate_type="Identity", translated_amount=500.0),
        TranslatedRow(account_code="A110502", account_description="Investment in Sub", source_currency="INR", source_amount=1500.0, rate_applied=1.0, rate_type="Identity", translated_amount=1500.0),
        TranslatedRow(account_code="E210101", account_description="Equity Share Capital", source_currency="INR", source_amount=-2000.0, rate_applied=1.0, rate_type="Identity", translated_amount=-2000.0),
    ])
    tr_s = TranslatedTrialBalance(entity_code="S1", period="2025-03-31", reporting_currency="INR", rows=[
        TranslatedRow(account_code="A120401", account_description="Cash", source_currency="INR", source_amount=1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=1000.0),
        TranslatedRow(account_code="E210101", account_description="Equity Share Capital", source_currency="INR", source_amount=-1000.0, rate_applied=1.0, rate_type="Identity", translated_amount=-1000.0),
    ])

    sched = GoodwillSchedule(
        company_id="dyn_test",
        period="2025-03-31",
        parent_entity_code="P",
        entities=["P", "S1"],
        data_by_entity={
            "P": GoodwillEntityData(entity_code="P", entity_name="Parent", is_parent=True, share_capital_l0_code="E210101", share_capital_amount=2000.0),
            "S1": GoodwillEntityData(
                entity_code="S1", entity_name="Sub 1", is_parent=False,
                holding_percentage=1.0, share_capital_l0_code="E210101", share_capital_amount=1000.0,
                retained_earnings_amount=0.0, investment_account_code="A110502", investment_amount=1500.0,
            ),
        },
    )
    GoodwillEngine.sync_coa_targets(sched, min_coa)
    GoodwillEngine.recalculate_schedule(sched)

    ctb = TBAggregator.aggregate(coa=min_coa, translated_tbs=[tr_p, tr_s], period="2025-03-31", currency="INR", entity_hierarchy=hier, goodwill_schedule=sched)
    by_code = {r.account_code: r for r in ctb.rows}
    # Unused zero Capital Reserve and Retained Earnings synthetic rows must be omitted
    assert sched.capital_reserve_l0_code not in by_code
    assert sched.retained_earnings_l0_code not in by_code
    # Non-zero synthetic Goodwill must exist and carry Dynamically Configured label + entity adjustment
    gw_row = by_code[sched.goodwill_l0_code]
    assert "Dynamically Configured — Step 5" in gw_row.account_description
    assert gw_row.is_dynamically_configured is True
    assert gw_row.source_step == 5
    assert gw_row.entity_adjustments.get("S1") == 500.0
    assert gw_row.adjustments == 500.0
    assert abs(ctb.total_consolidated) < 0.01

    # Export Excel and verify live SUMIFS Acq Adj per-entity columns, Provenance col 3, and Net Total at max_column
    raw_p = RawTrialBalance(entity_code="P", period="2025-03-31", currency="INR", rows=[
        RawTBRow(account_code="A120401", account_description="Cash", debit=500.0, credit=0.0, amount=500.0),
        RawTBRow(account_code="A110502", account_description="Investment in Sub", debit=1500.0, credit=0.0, amount=1500.0),
        RawTBRow(account_code="E210101", account_description="Equity Share Capital", debit=0.0, credit=2000.0, amount=-2000.0),
    ])
    raw_s = RawTrialBalance(entity_code="S1", period="2025-03-31", currency="INR", rows=[
        RawTBRow(account_code="A120401", account_description="Cash", debit=1000.0, credit=0.0, amount=1000.0),
        RawTBRow(account_code="E210101", account_description="Equity Share Capital", debit=0.0, credit=1000.0, amount=-1000.0),
    ])
    out_xlsx = Path(tmp_path) / "step5_dyn_prov.xlsx"
    writer = ExcelReportWriter(min_coa, hier, FXRateTable(reporting_currency="INR"), company_name="Dyn Co")
    writer.write_workbook(
        output_path=out_xlsx,
        raw_tbs=[raw_p, raw_s],
        translated_tbs=[tr_p, tr_s],
        elimination_result=None,
        consolidated_tb=ctb,
        goodwill_schedule=sched,
    )
    wb_f = openpyxl.load_workbook(out_xlsx, data_only=False)
    wb_v = openpyxl.load_workbook(out_xlsx, data_only=True)
    ctb_ws_f = wb_f["Consolidated_TB"]
    ctb_ws_v = wb_v["Consolidated_TB"]
    hdrs = [ctb_ws_v.cell(3, c).value for c in range(1, ctb_ws_v.max_column + 1)]
    assert hdrs[2] == "Provenance / Source"
    assert hdrs[-1] == "Net Total"
    assert "S1 Acq Adj" in hdrs and "P Acq Adj" in hdrs and "Acq / GW Adj" in hdrs
    s1_acq_col = hdrs.index("S1 Acq Adj") + 1
    gw_xl_row = next(r for r in range(4, ctb_ws_v.max_row) if ctb_ws_v.cell(r, 1).value == sched.goodwill_l0_code)
    assert "SUMIFS" in str(ctb_ws_f.cell(gw_xl_row, s1_acq_col).value)
    assert ctb_ws_v.cell(gw_xl_row, s1_acq_col).value == 500.0
    assert "Dynamically Configured" in str(ctb_ws_v.cell(gw_xl_row, 3).value)
    assert abs(float(ctb_ws_v.cell(ctb_ws_v.max_row, ctb_ws_v.max_column).value)) < 0.01
    gws_v = wb_v["Goodwill_and_NCI"]
    assert gws_v.cell(15, 5).value == "Provenance / Configuration Source"
    wb_f.close()
    wb_v.close()
