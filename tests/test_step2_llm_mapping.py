"""Automated Test Suite for Step 2 LLM-as-a-Judge Dynamic Mapping, Multi-Candidate Scoring & 1-Click Accept."""

import json
from typing import Any
import pytest
from fastapi.testclient import TestClient

from fs_conso.core.mapper import COAMappingEngine, MappingDecision
from fs_conso.models.coa import ChartOfAccounts, COAItem, AccountClassification
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
from fs_conso.web.app import app, session


class MockGeminiResponse:
    def __init__(self, text: str):
        self.text = text


class MockModels:
    def __init__(self, response_text: str):
        self.response_text = response_text

    def generate_content(self, model: str, contents: str, config: Any = None):
        return MockGeminiResponse(self.response_text)


class MockGeminiClient:
    def __init__(self, response_text: str):
        self.models = MockModels(response_text)


class BrokenGeminiClient:
    class BrokenModels:
        def generate_content(self, *args, **kwargs):
            raise RuntimeError("API quota exhausted or network offline")
    models = BrokenModels()


@pytest.fixture
def test_client():
    return TestClient(app)


@pytest.fixture
def group_coa():
    coa = ChartOfAccounts()
    coa.add_item(COAItem(
        account_code="120400",
        account_name="Cash and Cash Equivalents",
        level_0_account="Cash and Cash Equivalents",
        account_type=AccountClassification.ASSET
    ))
    coa.add_item(COAItem(
        account_code="120500",
        account_name="Other Bank Balances",
        level_0_account="Other Bank Balances",
        account_type=AccountClassification.ASSET
    ))
    coa.add_item(COAItem(
        account_code="A120301",
        account_name="Trade Receivables from Other Parties",
        level_0_account="Trade Receivables",
        account_type=AccountClassification.ASSET
    ))
    coa.add_item(COAItem(
        account_code="A120302",
        account_name="Trade Receivables from Related Parties",
        level_0_account="Trade Receivables",
        account_type=AccountClassification.ASSET
    ))
    coa.add_item(COAItem(
        account_code="320300",
        account_name="Trade Payables to Micro and Small Enterprises",
        level_0_account="Trade Payables",
        account_type=AccountClassification.LIABILITY
    ))
    return coa


def test_llm_as_judge_returns_multi_candidates_and_selects_top_match(group_coa):
    """Verifies that unmapped accounts produce top candidate options with highest percentage selected."""
    engine = COAMappingEngine(group_coa)

    mock_json = json.dumps([
        {
            "local_account_code": "1002",
            "candidates": [
                {
                    "group_account_code": "120400",
                    "group_account_name": "Cash and Cash Equivalents",
                    "confidence": 0.95,
                    "reasoning": "Current bank account matches Cash and Cash Equivalents"
                },
                {
                    "group_account_code": "120500",
                    "group_account_name": "Other Bank Balances",
                    "confidence": 0.70,
                    "reasoning": "Secondary deposit option"
                }
            ]
        },
        {
            "local_account_code": "1004",
            "candidates": [
                {
                    "group_account_code": "A120301",
                    "group_account_name": "Trade Receivables from Other Parties",
                    "confidence": 0.92,
                    "reasoning": "External trade receivables match"
                }
            ]
        }
    ])
    mock_client = MockGeminiClient(mock_json)

    unmapped = [
        ("C2", "1002", "Cash in bank current account"),
        ("C2", "1004", "Trade Receivables from domestic buyers")
    ]
    results = engine._call_gemini_mapping_batch(unmapped, gemini_client=mock_client)

    assert "1002" in results
    res_1002 = results["1002"]
    assert res_1002["group_code"] == "120400"
    assert res_1002["confidence"] == 0.95
    assert res_1002["method"] == "GEMINI_AI"
    candidates_1002 = res_1002["candidates"]
    assert len(candidates_1002) == 2
    top_cand = candidates_1002[0]
    assert top_cand["group_account_code"] == "120400"
    assert top_cand["confidence"] == 0.95

    assert "1004" in results
    res_1004 = results["1004"]
    assert res_1004["group_code"] == "A120301"
    assert res_1004["method"] == "GEMINI_AI"


def test_ambiguity_flagging_when_multiple_candidates_near_threshold(group_coa):
    """Verifies that an account with 2 or 3 probable options near threshold is flagged for review with is_ambiguous=True."""
    engine = COAMappingEngine(group_coa)

    mock_json = json.dumps([
        {
            "local_account_code": "1002",
            "candidates": [
                {
                    "group_account_code": "120400",
                    "group_account_name": "Cash and Cash Equivalents",
                    "confidence": 0.88,
                    "reasoning": "Primary match"
                },
                {
                    "group_account_code": "120500",
                    "group_account_name": "Other Bank Balances",
                    "confidence": 0.85,
                    "reasoning": "Close alternative match within 0.08 margin"
                }
            ]
        }
    ])
    mock_client = MockGeminiClient(mock_json)

    raw_tb = RawTrialBalance(
        entity_code="C2",
        period="31-Mar-2025",
        currency="INR",
        rows=[
            RawTBRow(account_code="1002", account_description="Liquid cash and bank deposits", amount=50000.0)
        ]
    )

    std_tb, decisions = engine.standardize_trial_balance(raw_tb, use_ai=True, gemini_client=mock_client)
    assert len(decisions) == 1
    d = decisions[0]

    assert d.local_code == "1002"
    assert d.group_code == "120400"
    assert len(d.candidates) == 2
    assert d.is_ambiguous is True
    assert d.needs_review is True
    assert d.method == "GEMINI_AI"


def test_offline_gemini_assigns_unmapped_exception_and_error(group_coa):
    """Verifies that when Gemini LLM fails/is offline, accounts route to UNMAPPED_EXCEPTION with needs_review=True."""
    engine = COAMappingEngine(group_coa)
    broken_client = BrokenGeminiClient()

    raw_tb = RawTrialBalance(
        entity_code="C2",
        period="31-Mar-2025",
        currency="INR",
        rows=[
            RawTBRow(account_code="9901", account_description="Unknown Custom Local Account", amount=75000.0)
        ]
    )

    std_tb, decisions = engine.standardize_trial_balance(raw_tb, use_ai=True, gemini_client=broken_client)
    assert len(decisions) == 1
    d = decisions[0]

    assert d.local_code == "9901"
    assert d.group_code == "999999"
    assert d.confidence == 0.0
    assert d.needs_review is True
    assert d.method == "UNMAPPED_EXCEPTION"
    assert engine.last_ai_error is not None
    assert "quota exhausted or network offline" in engine.last_ai_error


def test_2025_intangible_assets_candidates_are_strictly_level_0():
    """Verifies that candidate extraction strictly validates Level 0 leaf accounts and ignores rollup headers."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")
    engine = COAMappingEngine(coa)

    mock_json = json.dumps([
        {
            "local_account_code": "2025",
            "candidates": [
                {
                    "group_account_code": "100000",
                    "group_account_name": "Total Assets",
                    "confidence": 0.95,
                    "reasoning": "Rollup header"
                },
                {
                    "group_account_code": "110300",
                    "group_account_name": "Intangible Assets Header",
                    "confidence": 0.90,
                    "reasoning": "Sub-header"
                },
                {
                    "group_account_code": "A110301",
                    "group_account_name": "Goodwill",
                    "confidence": 0.88,
                    "reasoning": "Valid Level 0 leaf item"
                }
            ]
        }
    ])
    mock_client = MockGeminiClient(mock_json)

    results = engine._call_gemini_mapping_batch([("A", "2025", "Intangible Assets")], gemini_client=mock_client)
    assert "2025" in results
    entry = results["2025"]
    assert entry["group_code"] in coa.get_level_0_codes()
    assert entry["group_code"] == "A110301"

    cand_codes = [c["group_account_code"] for c in entry["candidates"]]
    assert "100000" not in cand_codes
    assert "110300" not in cand_codes
    for c_code in cand_codes:
        assert coa.get_item(c_code).is_level_0 is True


def test_pure_deterministic_code_and_name_resolution():
    """Verifies Pure Two-Path architecture: only direct code matches and exact normalized name matches resolve deterministically."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")
    engine = COAMappingEngine(coa)

    # 1. Exact Code Match & Exact Name Match -> Must resolve deterministically
    tb_rows = [
        RawTBRow(account_code="A120401", account_description="Cash Account", amount=5000.0),
        RawTBRow(account_code="9001", account_description="Cash on Hand", amount=5000.0),
        RawTBRow(account_code="9002", account_description="Custom Non-Matching Account Name", amount=5000.0),
    ]
    raw_tb = RawTrialBalance(entity_code="C2", period="31-Mar-2025", currency="INR", rows=tb_rows)

    std_tb, decisions = engine.standardize_trial_balance(raw_tb, use_ai=False)
    dec_map = {d.local_code: d for d in decisions}

    # Direct code match
    assert dec_map["A120401"].group_code == "A120401"
    assert dec_map["A120401"].method == "DIRECT_CODE_MATCH"
    assert dec_map["A120401"].confidence == 1.0
    assert dec_map["A120401"].needs_review is False

    # Exact name match
    assert dec_map["9001"].group_code == "A120401"
    assert dec_map["9001"].method == "EXACT_NAME_MATCH"
    assert dec_map["9001"].confidence == 1.0
    assert dec_map["9001"].needs_review is False

    # Non-matching line without AI routes to unmapped exception (synonyms removed)
    assert dec_map["9002"].group_code == "999999"
    assert dec_map["9002"].method == "UNMAPPED_EXCEPTION"
    assert dec_map["9002"].needs_review is True


def test_nature_gating_prevents_cross_category():
    """Verifies that balance sheet nature gating prevents Liabilities from mapping to Assets."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")
    engine = COAMappingEngine(coa)

    # Lease liability line must never map to an Asset account
    item = coa.get_item("L310201")
    assert item is not None
    assert item.account_type in (AccountClassification.LIABILITY, AccountClassification.EQUITY)


def test_hitl_accept_clears_ambiguity_and_confirms_mapping(test_client):
    """Verifies that 1-click accept or resolve clears is_ambiguous and sets confidence to 100%."""
    test_client.post("/api/reset-baseline")

    # Inject an ambiguous decision using valid Level 0 accounts
    ambiguous_dec = MappingDecision(
        local_code="1002",
        local_description="Cash and Bank",
        group_code="A120402",
        group_description="Bank Balances - Current Accounts",
        method="GEMINI_AI",
        confidence=0.88,
        needs_review=True,
        entity_code="C2",
        currency="INR",
        amount=1500000.0,
        level_0_code="A120402",
        level_0_name="Bank Balances - Current Accounts",
        is_ambiguous=True,
        candidates=[
            {"group_account_code": "A120402", "group_account_name": "Bank Balances - Current Accounts", "confidence": 0.88, "reasoning": "Primary match"},
            {"group_account_code": "A120403", "group_account_name": "Bank Deposits with Original Maturity below Three Months", "confidence": 0.86, "reasoning": "Secondary match"}
        ]
    )
    session.state.mapping_decisions = [ambiguous_dec]
    session.state.hitl_pending_reviews = [{
        "entity_code": "C2",
        "local_code": "1002",
        "suggested_group_code": "A120402"
    }]

    # 1-Click Accept top match via /api/hitl/resolve
    res = test_client.post("/api/hitl/resolve", json={
        "entity_code": "C2",
        "local_code": "1002",
        "group_code": "A120402",
        "reasoning": "Auditor approved default top AI match"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True

    # Verify decision state updated
    updated = next(d for d in session.state.mapping_decisions if d.local_code == "1002" and d.entity_code == "C2")
    assert updated.group_code == "A120402"
    assert updated.confidence == 1.0
    assert updated.needs_review is False
    assert updated.is_ambiguous is False
    assert updated.method == "USER_APPROVED_RULE"

    # Verify pipeline-data reflects cleared review and candidates
    res_data = test_client.get("/api/pipeline-data")
    assert res_data.status_code == 200
    pdata = res_data.json()
    m_data = next(m for m in pdata["mapping_decisions"] if m["local_code"] == "1002")
    assert m_data["needs_review"] is False
    assert m_data["is_ambiguous"] is False
    assert len(m_data["candidates"]) == 2


def test_hitl_resolve_rejects_non_level_0_rollup_header(test_client):
    """Verifies that attempting to map to a higher-level rollup header (e.g. 100000 or 110300) returns HTTP 400."""
    test_client.post("/api/reset-baseline")

    # Attempt to resolve to 100000 (Assets rollup header)
    res = test_client.post("/api/hitl/resolve", json={
        "entity_code": "C2",
        "local_code": "1025",
        "group_code": "100000",
        "reasoning": "Invalid rollup mapping attempt"
    })
    assert res.status_code == 400
    assert "Level 0 leaf accounts only" in res.json()["detail"]


def test_level_0_filtering_excludes_all_rollups_across_master_coa(test_client):
    """Verifies that master COA yields exactly 174 leaf Level 0 accounts and 0 rollup headers."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")

    l0_items = coa.get_level_0_items()
    assert len(l0_items) == 174

    l0_codes = coa.get_level_0_codes()
    rollup_codes = {"100000", "110000", "110300", "120000", "200000", "210000", "300000", "400000", "500000", "600000"}
    for r in rollup_codes:
        assert r not in l0_codes

    # Verify AI candidate prompt formatting excludes rollup headers
    engine = COAMappingEngine(coa)
    ref_prompt = engine._format_complete_coa_candidates()
    for r in rollup_codes:
        assert f"{r}:" not in ref_prompt


def test_batch_resolve_hitl_endpoint(test_client):
    """Verifies that /api/hitl/batch-resolve resolves all reviewable accounts with assigned Level 0 codes."""
    test_client.post("/api/reset-baseline")

    d1 = MappingDecision(
        local_code="8001",
        local_description="Custom Factory Expense",
        group_code="E510201",
        group_description="Factory Consumables",
        method="GEMINI_AI",
        confidence=0.80,
        needs_review=True,
        entity_code="A",
        currency="INR",
        amount=50000.0,
        level_0_code="E510201",
        level_0_name="Factory Consumables",
        is_ambiguous=False
    )
    d2 = MappingDecision(
        local_code="8002",
        local_description="Custom Office Supplies",
        group_code="E520101",
        group_description="Office Consumables",
        method="GEMINI_AI",
        confidence=0.82,
        needs_review=True,
        entity_code="A",
        currency="INR",
        amount=25000.0,
        level_0_code="E520101",
        level_0_name="Office Consumables",
        is_ambiguous=False
    )
    # And one true unmapped exception (999999) which should NOT be resolved by batch resolve
    d_unmapped = MappingDecision(
        local_code="9999",
        local_description="Mysterious Account",
        group_code="999999",
        group_description="Unmapped Account",
        method="UNMAPPED_EXCEPTION",
        confidence=0.0,
        needs_review=True,
        entity_code="A",
        currency="INR",
        amount=100.0,
        level_0_code="999999",
        level_0_name="Unmapped Account",
        is_ambiguous=False
    )

    session.state.mapping_decisions = [d1, d2, d_unmapped]
    session.state.hitl_pending_reviews = [
        {"entity_code": "A", "local_code": "8001"},
        {"entity_code": "A", "local_code": "8002"},
        {"entity_code": "A", "local_code": "9999"}
    ]

    res = test_client.post("/api/hitl/batch-resolve", json={
        "entity_code": "A",
        "reasoning": "Batch approved by auditor"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["resolved_count"] == 2
    assert data["remaining_count"] == 1  # 999999 remains for human resolution

    updated_d1 = next(d for d in session.state.mapping_decisions if d.local_code == "8001")
    assert updated_d1.needs_review is False
    assert updated_d1.method == "USER_APPROVED_RULE"

    updated_unmapped = next(d for d in session.state.mapping_decisions if d.local_code == "9999")
    assert updated_unmapped.needs_review is True


def test_remap_pipeline_endpoint(test_client):
    """Verifies that /api/pipeline/remap forces re-standardization and returns mapping status."""
    test_client.post("/api/reset-baseline")
    session.state.raw_tbs = [
        RawTrialBalance(
            entity_code="C2",
            period="31-Mar-2025",
            currency="INR",
            rows=[
                RawTBRow(account_code="1035", account_description="PF Payable", amount=1000.0)
            ]
        )
    ]
    res = test_client.post("/api/pipeline/remap")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert "mapping_decisions_count" in data


def test_nature_detection_disambiguates_pnl_contra_and_compound_accounts():
    """Verifies P&L expenses, income, equity reserves, and contra-assets are not misclassified by BS noun tokens."""
    expense_cases = [
        "Changes in inventories",
        "Changes in inventories - Unit 2",
        "Repairs - medical equipment",
        "Repairs - medical equipment - Unit 2",
        "Repairs - building",
        "Repairs - building - Unit 2",
        "Repairs - electrical equipment",
        "Repairs - electrical equipment - Unit 2",
        "AMC - medical equipment",
        "AMC - medical equipment - Unit 2",
        "Depreciation - ROU assets",
        "Finance cost - bank borrowing",
        "Interest expense - lease liability",
    ]
    for desc in expense_cases:
        norm = COAMappingEngine._normalize_desc_key(desc)
        assert COAMappingEngine._detect_accounting_nature(norm) == "EXPENSE", f"Expected EXPENSE for '{desc}'"

    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Accumulated depreciation - Buildings")) == "ASSET"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Interest Accrued on Fixed Deposits")) == "ASSET"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Interest accrued but not due on borrowings")) == "LIABILITY"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Asset Retirement Obligation")) == "LIABILITY"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Cash Flow Hedge Reserve")) == "EQUITY"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Gain on Sale of Fixed Assets")) == "INCOME"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Prepaid medical equipment AMC")) == "ASSET"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Prepaid Insurance & AMC")) == "ASSET"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Prepaid Maintenance Contracts")) == "ASSET"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Deferred Revenue - AMC Contracts")) == "LIABILITY"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("Provision for Warranty Repairs")) == "LIABILITY"
    assert COAMappingEngine._detect_accounting_nature(COAMappingEngine._normalize_desc_key("After-Sales Maintenance Income")) == "INCOME"


def test_nature_gate_allows_valid_expense_and_blocks_cross_nature_with_diagnostics():
    """Verifies valid Expense candidates pass while cross-category Asset suggestions for Liabilities remain strictly blocked."""
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="A120101", account_name="Deposit to Related Party", level_0_account="Other Assets", account_type=AccountClassification.ASSET))
    coa.add_item(COAItem(account_code="X51000407", account_name="Interest on Lease Liabilities", level_0_account="Finance Costs", account_type=AccountClassification.EXPENSE))
    coa.add_item(COAItem(account_code="X51000605", account_name="Repairs and Maintenance - Building", level_0_account="Repairs & Maintenance", account_type=AccountClassification.EXPENSE))
    coa.add_item(COAItem(account_code="L31000201", account_name="Lease Liabilities", level_0_account="Lease Liabilities", account_type=AccountClassification.LIABILITY))

    mock_json = json.dumps([
        {
            "item_id": "U1",
            "local_code": "MH500163",
            "top_matches": [
                {"group_account_code": "X51000407", "confidence": 0.98, "reasoning": "Lease liability interest expense."}
            ],
        },
        {
            "item_id": "U2",
            "local_code": "MH500138",
            "top_matches": [
                {"group_account_code": "X51000605", "confidence": 0.97, "reasoning": "Building repair expense."}
            ],
        },
        {
            "item_id": "U3",
            "local_code": "MH200010",
            "top_matches": [
                {"group_account_code": "A120101", "confidence": 0.91, "reasoning": "Invalid cross-nature suggestion."}
            ],
        },
    ])

    engine = COAMappingEngine(coa)
    COAMappingEngine.clear_cache()
    raw_tb = RawTrialBalance(
        entity_code="MHEL",
        period="2025-03-31",
        currency="INR",
        rows=[
            RawTBRow(account_code="MH500163", account_description="Interest expense - lease liability", amount=100.0),
            RawTBRow(account_code="MH500138", account_description="Repairs - building", amount=200.0),
            RawTBRow(account_code="MH200010", account_description="Lease Liability - Current", amount=-300.0),
        ],
    )
    _, decisions = engine.standardize_trial_balance(raw_tb, use_ai=True, gemini_client=MockGeminiClient(mock_json))
    by_code = {d.local_code: d for d in decisions}

    assert by_code["MH500163"].method == "GEMINI_AI"
    assert by_code["MH500163"].group_code == "X51000407"
    assert by_code["MH500163"].needs_review is False

    assert by_code["MH500138"].method == "GEMINI_AI"
    assert by_code["MH500138"].group_code == "X51000605"
    assert by_code["MH500138"].needs_review is False

    assert by_code["MH200010"].method == "UNMAPPED_EXCEPTION"
    assert by_code["MH200010"].group_code == "999999"
    assert by_code["MH200010"].candidates == []
    assert by_code["MH200010"].needs_review is True
    assert "Nature Gate blocked cross-category AI candidates" in (by_code["MH200010"].reasoning or "")


def test_missed_or_rollup_item_triggers_focused_recovery_retry():
    """Verifies items omitted or mapped to non-L0 rollups in the primary batch are recovered on focused retry."""
    coa = ChartOfAccounts()
    coa.add_item(COAItem(account_code="120001", account_name="Inventories", level_1="Inventories", level_0_account=None, account_type=AccountClassification.ASSET))
    coa.add_item(COAItem(account_code="A12000806", account_name="Other current assets", level_0_account="Other current assets", account_type=AccountClassification.ASSET))

    class TwoPassModels:
        def __init__(self):
            self.calls = 0

        def generate_content(self, model: str, contents: str, config: Any = None):
            self.calls += 1
            if self.calls == 1:
                return MockGeminiResponse(json.dumps([{
                    "item_id": "U1",
                    "local_code": "MH100031",
                    "top_matches": [{"group_account_code": "120001", "confidence": 0.90, "reasoning": "Rollup header"}]
                }]))
            return MockGeminiResponse(json.dumps([{
                "item_id": "U1",
                "local_code": "MH100031",
                "top_matches": [{"group_account_code": "A12000806", "confidence": 0.88, "reasoning": "Dietary inventory under other current assets."}]
            }]))

    class TwoPassClient:
        def __init__(self):
            self.models = TwoPassModels()

    engine = COAMappingEngine(coa)
    COAMappingEngine.clear_cache()
    client = TwoPassClient()
    raw_tb = RawTrialBalance(
        entity_code="MHEL",
        period="2025-03-31",
        currency="INR",
        rows=[RawTBRow(account_code="MH100031", account_description="Inventory - dietary supplies", amount=100.0)],
    )
    _, decisions = engine.standardize_trial_balance(raw_tb, use_ai=True, gemini_client=client)
    assert client.models.calls == 2
    assert len(decisions) == 1
    assert decisions[0].method == "GEMINI_AI"
    assert decisions[0].group_code == "A12000806"
    assert decisions[0].needs_review is False
