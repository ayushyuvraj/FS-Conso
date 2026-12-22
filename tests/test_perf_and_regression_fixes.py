"""Regression and performance-parity tests for COA caching, statement tag counters, RBAC routes, Gemini retries, and RunManager summary cache."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from fs_conso.core.mapper import COAMappingEngine
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.models.coa import AccountClassification, COAItem, ChartOfAccounts
from fs_conso.core.aggregator import ConsolidatedTBRow, ConsolidatedTrialBalance
from fs_conso.web.rbac_deps import resolve_route_permissions


def test_coa_tree_and_name_caches_invalidate_on_mutation():
    coa = ChartOfAccounts()
    coa.add_item(
        COAItem(
            account_code="A100",
            account_name="Cash & Cash Equivalents",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Cash and bank balances",
            level_0_account="Cash & Cash Equivalents",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        )
    )
    t1 = coa.get_hierarchy_tree()
    assert coa.get_effective_classification("A100") == AccountClassification.ASSET
    assert coa.find_by_name("Cash & Cash Equivalents").account_code == "A100"

    # Mutate via add_item and verify cache invalidation
    coa.add_item(
        COAItem(
            account_code="I100",
            account_name="Revenue from Operations",
            level_3="Income",
            level_1="Revenue from operations",
            level_0_account="Revenue from Operations",
            account_type=AccountClassification.INCOME,
            fs_statement="PL",
        )
    )
    t2 = coa.get_hierarchy_tree()
    assert t2 is not t1
    assert coa.get_effective_classification("I100") == AccountClassification.INCOME
    assert coa.find_by_name("revenue from operations").account_code == "I100"


def test_statement_builder_duplicate_pl_and_format_tags_do_not_raise_keyerror():
    coa = ChartOfAccounts()
    # Two P&L leaf rows with empty coa_code and colliding titles/tags
    coa.add_item(
        COAItem(
            account_code="X9001",
            account_name="Misc Expense A",
            level_3="Expenses",
            level_1="Other Expenses",
            level_0_account="Misc Expense A",
            account_type=AccountClassification.EXPENSE,
            fs_statement="PL",
        )
    )
    coa.add_item(
        COAItem(
            account_code="X9002",
            account_name="Misc Expense B",
            level_3="Expenses",
            level_1="Other Expenses",
            level_0_account="Misc Expense B",
            account_type=AccountClassification.EXPENSE,
            fs_statement="PL",
        )
    )
    # Manually simulate two distinct L1 headers sharing no coa_code by adding a second rollup item
    coa2 = ChartOfAccounts()
    for idx, code in enumerate(("X101", "X102"), start=1):
        coa2.add_item(
            COAItem(
                account_code=f"H{idx}",
                account_name="Other Expenses",
                level_3="Expenses",
                level_1="Other Expenses",
                account_type=AccountClassification.EXPENSE,
                fs_statement="PL",
            )
        )
        coa2.add_item(
            COAItem(
                account_code=code,
                account_name=f"Sub Expense {idx}",
                level_0_account=f"Sub Expense {idx}",
                account_type=AccountClassification.EXPENSE,
                fs_statement="PL",
            )
        )

    ctb = ConsolidatedTrialBalance(
        period="2025-03-31",
        currency="INR",
        entity_codes=["P"],
        rows=[
            ConsolidatedTBRow(
                account_code="X101",
                account_description="Sub Expense 1",
                entity_balances={"P": 100.0},
                total_entities=100.0,
                consolidated_total=100.0,
            ),
            ConsolidatedTBRow(
                account_code="X102",
                account_description="Sub Expense 2",
                entity_balances={"P": 200.0},
                total_entities=200.0,
                consolidated_total=200.0,
            ),
        ],
    )
    # Also test direct _unique_row_tag with list counter and full build_profit_and_loss / build_coa_statement_formats
    used_can = set()
    used_out = set()
    counter = [0]
    t_a = FinancialStatementBuilder._unique_row_tag("OTHER_EXP", "", used_can, used_out, counter)
    t_b = FinancialStatementBuilder._unique_row_tag("OTHER_EXP", "", used_can, used_out, counter)
    assert t_a != t_b

    pl = FinancialStatementBuilder.build_profit_and_loss(ctb, coa=coa2)
    assert pl and isinstance(pl.get("rows"), list)
    fmts = FinancialStatementBuilder.build_coa_statement_formats(coa2)
    assert fmts["has_coa"] is True


def test_step7_new_routes_have_explicit_rbac_mappings():
    assert resolve_route_permissions("GET", "/api/step7/tb-lookup") == ("pipeline.step_7.view", "pipeline.step_7.edit_statements")
    assert resolve_route_permissions("GET", "/api/step7/baseline") == ("pipeline.step_7.view", "pipeline.step_7.edit_statements")
    assert resolve_route_permissions("POST", "/api/step7/baseline") == ("pipeline.step_7.edit_statements",)
    assert resolve_route_permissions("POST", "/api/step7/custom-disclosures/generate-formula") == ("pipeline.step_7.edit_statements",)


def test_mapper_chunk_retries_on_empty_or_json_error():
    coa = ChartOfAccounts()
    coa.add_item(
        COAItem(
            account_code="A120401",
            account_name="Cash in hand",
            level_3="Assets",
            level_2="Current Assets",
            level_1="Cash and cash equivalents",
            level_0_account="Cash in hand",
            account_type=AccountClassification.ASSET,
            fs_statement="BS",
        )
    )
    engine = COAMappingEngine(coa)
    fake_client = MagicMock()
    # First call returns empty text; second call returns valid JSON
    fake_client.models.generate_content.side_effect = [
        SimpleNamespace(text="", usage_metadata=None),
        SimpleNamespace(
            text='[{"item_id": "U1", "local_code": "1001", "top_matches": [{"group_account_code": "A120401", "group_account_name": "Cash in hand", "level_0_account": "Cash in hand", "confidence": 0.96, "reasoning": "Cash match"}]}]',
            usage_metadata=None,
        ),
    ]
    parsed, err = engine._call_gemini_chunk([("U1", "P", "1001", "Petty Cash")], fake_client, engine._format_complete_coa_candidates())
    assert err is None
    assert "U1" in parsed
    assert parsed["U1"]["group_code"] == "A120401"
    assert fake_client.models.generate_content.call_count == 2
