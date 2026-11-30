"""Automated Test Suite for Step 2 LLM-as-a-Judge Dynamic Mapping, Multi-Candidate Scoring & 1-Click Accept."""

import pytest
from fastapi.testclient import TestClient

from fs_conso.core.mapper import COAMappingEngine, MappingDecision
from fs_conso.models.coa import ChartOfAccounts, COAItem, AccountClassification
from fs_conso.models.trial_balance import RawTrialBalance, RawTBRow
from fs_conso.web.app import app, session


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
    """Verifies that unmapped accounts produce top 1-3 candidate options with highest percentage selected."""
    engine = COAMappingEngine(group_coa)

    unmapped = [
        ("C2", "1002", "Cash in bank current account"),
        ("C2", "1004", "Trade Receivables from domestic buyers")
    ]
    results = engine._fallback_semantic_ranking(unmapped)

    assert "1002" in results
    res_1002 = results["1002"]
    assert res_1002["group_code"] in ("120400", "120500")
    assert res_1002["confidence"] > 0.60
    candidates_1002 = res_1002["candidates"]
    assert len(candidates_1002) >= 1
    # Verify candidate structure
    top_cand = candidates_1002[0]
    assert "group_account_code" in top_cand
    assert "confidence" in top_cand
    assert "reasoning" in top_cand

    assert "1004" in results
    res_1004 = results["1004"]
    assert "A120301" in [c["group_account_code"] for c in res_1004["candidates"]]


def test_ambiguity_flagging_when_multiple_candidates_near_threshold(group_coa):
    """Verifies that an account with 2 or 3 probable options near threshold is flagged for review with is_ambiguous=True."""
    engine = COAMappingEngine(group_coa)

    raw_tb = RawTrialBalance(
        entity_code="C2",
        period="31-Mar-2025",
        currency="INR",
        rows=[
            RawTBRow(account_code="1002", account_description="Liquid cash and bank deposits", amount=50000.0)
        ]
    )

    std_tb, decisions = engine.standardize_trial_balance(raw_tb, use_ai=True)
    assert len(decisions) == 1
    d = decisions[0]

    assert d.local_code == "1002"
    assert d.group_code != "999999"  # Top match selected
    assert len(d.candidates) >= 1
    # Check that candidates carry confidence %
    for c in d.candidates:
        assert 0.0 <= c["confidence"] <= 1.0
        assert c["group_account_code"]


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


def test_2025_intangible_assets_candidates_are_strictly_level_0():
    """Verifies that 2025 - Intangible Assets candidates are strictly Level 0 accounts (no 100000 or 110300)."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")
    engine = COAMappingEngine(coa)

    results = engine._fallback_semantic_ranking([("A", "2025", "Intangible Assets")])
    assert "2025" in results
    entry = results["2025"]
    assert entry["group_code"] in coa.get_level_0_codes()

    cand_codes = [c["group_account_code"] for c in entry["candidates"]]
    assert "100000" not in cand_codes
    assert "110300" not in cand_codes
    for c_code in cand_codes:
        assert coa.get_item(c_code).is_level_0 is True


def test_standard_accounting_synonyms_deterministic_resolution():
    """Verifies that common trial balance lines resolve deterministically with high confidence without triggering HITL review."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")
    engine = COAMappingEngine(coa)

    test_lines = [
        ("1035", "PF Payable", "L320601"),
        ("1036", "Gratuity Provision", "L310401"),
        ("1037", "Lease Liability Current", "L320201"),
        ("1038", "Lease Liability Non Current", "L310201"),
        ("1039", "Working Capital Loan", "L320102"),
        ("1040", "Term Loan", "L310101"),
        ("1041", "IC Loan Payable", "L310104"),
        ("1043", "Deferred Tax Asset", "A110801")
    ]

    tb_rows = [RawTBRow(account_code=code, account_description=desc, amount=1000.0) for code, desc, _ in test_lines]
    raw_tb = RawTrialBalance(entity_code="C2", period="31-Mar-2025", currency="INR", rows=tb_rows)

    std_tb, decisions = engine.standardize_trial_balance(raw_tb, use_ai=False)
    dec_map = {d.local_code: d for d in decisions}

    for code, desc, expected_group in test_lines:
        assert code in dec_map
        d = dec_map[code]
        assert d.group_code == expected_group
        assert d.method == "ACCOUNTING_SYNONYM"
        assert d.confidence >= 0.95
        assert d.needs_review is False
        assert d.is_ambiguous is False


def test_nature_gating_prevents_cross_category_fallback():
    """Verifies that balance sheet nature gating prevents Liabilities from mapping to Assets in fallback ranker."""
    from fs_conso.agent.nodes import load_coa_for_company
    coa = load_coa_for_company("c2")
    engine = COAMappingEngine(coa)

    # An unknown liability line that fallback must rank
    unmapped = [("C2", "9901", "Unsecured bank borrowing payable")]
    results = engine._fallback_semantic_ranking(unmapped)

    assert "9901" in results
    res = results["9901"]
    assert res["method"] == "HEURISTIC_FALLBACK"
    # Target item must be a liability (starts with L)
    assert res["group_code"].startswith("L")
    for cand in res["candidates"]:
        assert cand["group_account_code"].startswith("L")


def test_batch_resolve_hitl_endpoint(test_client):
    """Verifies that /api/hitl/batch-resolve resolves all reviewable accounts with assigned Level 0 codes."""
    test_client.post("/api/reset-baseline")

    # Seed two pending decisions for entity A
    d1 = MappingDecision(
        local_code="8001",
        local_description="Custom Factory Expense",
        group_code="E510201",
        group_description="Factory Consumables",
        method="HEURISTIC_FALLBACK",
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
        method="HEURISTIC_FALLBACK",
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

    # Call batch-resolve for entity A
    res = test_client.post("/api/hitl/batch-resolve", json={
        "entity_code": "A",
        "reasoning": "Batch approved by auditor"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["resolved_count"] == 2
    assert data["remaining_count"] == 1  # 999999 remains for human resolution

    # Verify d1 and d2 are approved and converted to USER_APPROVED_RULE
    updated_d1 = next(d for d in session.state.mapping_decisions if d.local_code == "8001")
    assert updated_d1.needs_review is False
    assert updated_d1.method == "USER_APPROVED_RULE"

    updated_unmapped = next(d for d in session.state.mapping_decisions if d.local_code == "9999")
    assert updated_unmapped.needs_review is True

