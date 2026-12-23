from fs_conso.agent.state import ConsolidationState
from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.models.elimination import EliminationStatus
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.core.translator import TranslatedRow, TranslatedTrialBalance
from fs_conso.web.app import _invalidate_downstream_steps


def _build_ambiguous_ic_tbs():
    hierarchy = EntityHierarchy(
        parent_code="P",
        reporting_currency="INR",
        entities={
            "P": LegalEntity(entity_code="P", entity_name="Parent", holding_percentage=1.0, input_currency="INR"),
            "S1": LegalEntity(entity_code="S1", entity_name="Sub 1", parent_entity_code="P", holding_percentage=1.0, input_currency="INR"),
        },
    )
    tb_p = TranslatedTrialBalance(
        entity_code="P",
        period="2025-03-31",
        source_currency="INR",
        reporting_currency="INR",
        rows=[
            TranslatedRow(
                account_code="A100", local_account_code="1100",
                account_description="Intercompany Item", local_description="IC Item Alpha",
                category="Asset", ic_flag="Y", ic_counterparty_code="S1",
                source_currency="INR", source_amount=500.0, rate_applied=1.0, rate_type="Identity", translated_amount=500.0,
            ),
            TranslatedRow(
                account_code="A100", local_account_code="1101",
                account_description="Intercompany Item", local_description="IC Item Beta",
                category="Asset", ic_flag="Y", ic_counterparty_code="S1",
                source_currency="INR", source_amount=500.0, rate_applied=1.0, rate_type="Identity", translated_amount=500.0,
            ),
        ],
    )
    tb_s1 = TranslatedTrialBalance(
        entity_code="S1",
        period="2025-03-31",
        source_currency="INR",
        reporting_currency="INR",
        rows=[
            TranslatedRow(
                account_code="L200", local_account_code="2100",
                account_description="Intercompany Item", local_description="Counter Item One",
                category="Liability", ic_flag="Y", ic_counterparty_code="P",
                source_currency="INR", source_amount=-500.0, rate_applied=1.0, rate_type="Identity", translated_amount=-500.0,
            ),
            TranslatedRow(
                account_code="L200", local_account_code="2101",
                account_description="Intercompany Item", local_description="Counter Item Two",
                category="Liability", ic_flag="Y", ic_counterparty_code="P",
                source_currency="INR", source_amount=-500.0, rate_applied=1.0, rate_type="Identity", translated_amount=-500.0,
            ),
        ],
    )
    return hierarchy, [tb_p, tb_s1]


def test_step4_hitl_selection_remains_editable_and_swappable():
    hierarchy, tbs = _build_ambiguous_ic_tbs()
    engine = IntercompanyEliminationEngine()

    res0 = engine.match_from_translated_tbs(tbs, hierarchy=hierarchy, reporting_currency="INR", use_ai=False)
    p0 = next(p for p in res0.pairs if p.row_id == "P::1::1100")
    assert p0.needs_hitl is True
    assert len(p0.candidates) == 2

    res1 = engine.match_from_translated_tbs(
        tbs, hierarchy=hierarchy, reporting_currency="INR",
        hitl_overrides={"P::1::1100": "S1::1::2100"}, use_ai=False,
    )
    p1 = next(p for p in res1.pairs if p.row_id == "P::1::1100")
    assert p1.match_method == "HITL_SELECTED"
    assert p1.needs_hitl is False
    assert p1.counterparty_row_id == "S1::1::2100"
    assert {c.row_id for c in p1.candidates} == {"S1::1::2100", "S1::2::2101"}

    res2 = engine.match_from_translated_tbs(
        tbs, hierarchy=hierarchy, reporting_currency="INR",
        hitl_overrides={"P::1::1100": "S1::2::2101"}, use_ai=False,
    )
    p2 = next(p for p in res2.pairs if p.row_id == "P::1::1100")
    assert p2.match_method == "HITL_SELECTED"
    assert p2.counterparty_row_id == "S1::2::2101"
    assert {c.row_id for c in p2.candidates} == {"S1::1::2100", "S1::2::2101"}

    res3 = engine.match_from_translated_tbs(
        tbs, hierarchy=hierarchy, reporting_currency="INR",
        hitl_overrides={"P::1::1100": "__UNMATCHED__"}, use_ai=False,
    )
    p3 = next(p for p in res3.pairs if p.row_id == "P::1::1100")
    assert p3.match_method == "HITL_SELECTED"
    assert p3.has_counter_entry is False
    assert p3.status == EliminationStatus.EXCEPTION
    assert {c.row_id for c in p3.candidates} == {"S1::1::2100", "S1::2::2101"}

    res4 = engine.match_from_translated_tbs(
        tbs, hierarchy=hierarchy, reporting_currency="INR",
        hitl_overrides={"P::1::1100": "__CLEAR__"}, use_ai=False,
    )
    p4 = next(p for p in res4.pairs if p.row_id == "P::1::1100")
    assert p4.needs_hitl is True


def test_invalidate_downstream_steps_clears_ic_hitl_overrides_on_upstream_changes():
    state = ConsolidationState(
        ic_hitl_overrides={"P::0::1100": "S1::0::2100"},
        proceed_despite_exceptions=True,
        completed_steps=[1, 2, 3, 4, 5],
    )
    _invalidate_downstream_steps(state, 5)
    assert state.ic_hitl_overrides == {"P::0::1100": "S1::0::2100"}
    assert state.proceed_despite_exceptions is True

    _invalidate_downstream_steps(state, 2)
    assert state.ic_hitl_overrides == {}
    assert state.proceed_despite_exceptions is False


def test_coa_only_pl_attributable_to_and_empty_pbt_wrapper_do_not_zero_pat():
    assert FinancialStatementBuilder._is_pl_profit_subtotal_title("Profit for the year attributable to:") is False

    items = {
        "R100": COAItem(
            account_code="R100", account_name="Revenue from operations",
            account_type=AccountClassification.INCOME, fs_statement="PL",
            levels={6: "INCOME", 1: "Revenue from operations"},
        ),
        "E100": COAItem(
            account_code="E100", account_name="Employee benefits expense",
            account_type=AccountClassification.EXPENSE, fs_statement="PL",
            levels={6: "EXPENSES", 1: "Employee benefits expense"},
        ),
        "E200": COAItem(
            account_code="E200", account_name="Share of loss of equity accounted investee",
            account_type=AccountClassification.EXPENSE, fs_statement="PL",
            levels={3: "Profit Before Tax", 2: "Profit before share", 1: "Share of loss of equity accounted investee"},
        ),
        "T100": COAItem(
            account_code="T100", account_name="Current tax",
            account_type=AccountClassification.EXPENSE, fs_statement="PL",
            levels={6: "Tax expense", 1: "Current tax"},
        ),
        "ATTR1": COAItem(
            account_code="ATTR1", account_name="Owners of the Company",
            account_type=AccountClassification.INCOME, fs_statement="PL",
            levels={6: "Profit for the year attributable to:", 1: "Owners of the Company"},
        ),
    }
    coa = ChartOfAccounts(items=items)
    tb = ConsolidatedTrialBalance(
        period="2025-03-31",
        reporting_currency="INR",
        entity_codes=["P"],
        rows=[
            ConsolidatedTBRow(
                account_code="R100", account_description="Revenue", account_category="Income",
                entity_values={"P": -1000.0}, entity_eliminations={"P": 0.0}, pre_audit_total=-1000.0, consolidated_net=-1000.0,
            ),
            ConsolidatedTBRow(
                account_code="E100", account_description="Emp", account_category="Expense",
                entity_values={"P": 400.0}, entity_eliminations={"P": 0.0}, pre_audit_total=400.0, consolidated_net=400.0,
            ),
            ConsolidatedTBRow(
                account_code="E200", account_description="Share of loss", account_category="Expense",
                entity_values={"P": 50.0}, entity_eliminations={"P": 0.0}, pre_audit_total=50.0, consolidated_net=50.0,
            ),
            ConsolidatedTBRow(
                account_code="T100", account_description="Tax", account_category="Expense",
                entity_values={"P": 100.0}, entity_eliminations={"P": 0.0}, pre_audit_total=100.0, consolidated_net=100.0,
            ),
        ],
    )
    pl = FinancialStatementBuilder.build_profit_and_loss(tb, coa, format_blueprint=None)
    pat_row = next(r for r in pl["rows"] if r.get("tag") == "PAT")
    assert pat_row["values"]["consolidated_net"] == 450.0
