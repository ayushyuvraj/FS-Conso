"""Automated tests for LangGraph multi-agent orchestration & strict teacher gate."""

import pytest
from pathlib import Path
from fs_conso.agent.graph import build_consolidation_graph
from fs_conso.agent.state import ConsolidationState
from fs_conso.config import config
from fs_conso.core.sample_generator import load_benchmark_raw_tbs

def test_api_key_blocking_gate(monkeypatch):
    monkeypatch.setattr(config.__class__, "validate_api_key_strict", lambda self: False)
    app = build_consolidation_graph()
    state = ConsolidationState(raw_tbs=[])
    res = app.invoke(state)
    assert res["is_blocked"] is True
    assert "MANDATORY GATE ERROR" in res["error_message"]

def test_end_to_end_langgraph_with_strict_teacher_honors(monkeypatch):
    monkeypatch.setattr(config, "gemini_api_key", "AIzaSyActiveTestKeyForAuditing")
    sample_dir = config.project_root / "inputs" / "sample_data"
    tbs = load_benchmark_raw_tbs(sample_dir)

    from fs_conso.agent.nodes import load_coa_for_company
    from fs_conso.core.mapper import COAMappingEngine
    from fs_conso.models.goodwill import GoodwillSchedule, GoodwillEntityData
    coa = load_coa_for_company("test")
    # Pre-approve benchmark trial balance mappings so Step 2 satisfies the completion gate
    for tb in tbs:
        for r in tb.rows:
            target = r.account_code if coa.get_item(r.account_code) else "A110101"
            COAMappingEngine._global_decision_cache[(tb.entity_code, r.account_code)] = (
                target,
                1.0,
                "USER_APPROVED_RULE",
                "Benchmark approved"
            )

    # Pre-approve goodwill schedule so Step 5 has zero blockers
    sched = GoodwillSchedule(
        company_id="test",
        period="2024-03-31",
        reporting_currency="INR",
        parent_entity_code="Company_P",
        entities=["Company_P", "Company_S1", "Company_S2", "Company_S3"],
        is_completed=True,
        data_by_entity={
            "Company_P": GoodwillEntityData(entity_code="Company_P", is_parent=True),
            "Company_S1": GoodwillEntityData(entity_code="Company_S1", is_parent=False, investment_account_code="A110501", needs_hitl=False),
            "Company_S2": GoodwillEntityData(entity_code="Company_S2", is_parent=False, investment_account_code="A110501", needs_hitl=False),
            "Company_S3": GoodwillEntityData(entity_code="Company_S3", is_parent=False, investment_account_code="A110501", needs_hitl=False),
        }
    )

    app = build_consolidation_graph()
    state = ConsolidationState(raw_tbs=tbs, goodwill_schedule=sched)
    res = app.invoke(state)

    assert res["is_blocked"] is False
    assert res["current_step"] == 7
    assert res["completed_steps"] == [1, 2, 3, 4, 5, 6, 7]
    assert res["teacher_score"] >= 95.0, f"Teacher score {res['teacher_score']} was below honors threshold (95.0)"
    assert res["teacher_evaluation"]["passed"] is True


def test_langgraph_halts_at_goodwill_when_investments_unconfirmed(monkeypatch):
    """Verify run-to-blocker halts at Step 5 when subsidiary investments require auditor confirmation."""
    monkeypatch.setattr(config, "gemini_api_key", "AIzaSyActiveTestKeyForAuditing")
    sample_dir = config.project_root / "inputs" / "sample_data"
    tbs = load_benchmark_raw_tbs(sample_dir)

    from fs_conso.agent.nodes import load_coa_for_company
    from fs_conso.core.mapper import COAMappingEngine
    coa = load_coa_for_company("test")
    for tb in tbs:
        for r in tb.rows:
            target = r.account_code if coa.get_item(r.account_code) else "A110101"
            COAMappingEngine._global_decision_cache[(tb.entity_code, r.account_code)] = (
                target, 1.0, "USER_APPROVED_RULE", "Benchmark approved"
            )

    app = build_consolidation_graph()
    state = ConsolidationState(raw_tbs=tbs)
    res = app.invoke(state)

    assert res["is_blocked"] is True
    assert res["current_step"] == 5
    assert res["halted_node"] == "goodwill"
    assert 4 in res["completed_steps"]
    assert 5 not in res["completed_steps"]
