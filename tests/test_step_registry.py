"""Unit tests for StepRegistry, Dynamic Pipeline Steps, and Telemetry Cost Calculations."""

import copy
import pytest
from fs_conso.core.step_registry import (
    PipelineStep,
    StepRegistry,
    PIPELINE_STEPS,
    MODEL_PRICING,
    USD_TO_INR_RATE,
    step_registry,
)


def test_default_pipeline_steps():
    """Verify default registered steps (1..7) and terminal step properties."""
    steps = step_registry.get_all_steps()
    assert len(steps) == 7
    assert step_registry.get_total_steps() == 7

    term_step = step_registry.get_terminal_step()
    assert term_step.step_number == 7
    assert term_step.name == "Reporting"

    # Verify order and continuous sequence
    for idx, s in enumerate(steps, start=1):
        assert s.step_number == idx
        assert s.step_id != ""
        assert s.name != ""


def test_step_lookup():
    """Verify lookup by step number and slug."""
    s1 = step_registry.get_step(1)
    assert s1 is not None
    assert s1.name == "Ingestion"

    s5 = step_registry.get_step(5)
    assert s5 is not None
    assert s5.name == "Adjustments"

    s_slug = step_registry.get_step("statements")
    assert s_slug is not None
    assert s_slug.step_number == 7

    s_none = step_registry.get_step(99)
    assert s_none is None


def test_is_pipeline_complete_invariant():
    """Verify pipeline completion requires all registered steps."""
    # Incomplete runs
    assert step_registry.is_pipeline_complete([]) is False
    assert step_registry.is_pipeline_complete([1, 2, 3]) is False
    assert step_registry.is_pipeline_complete([1, 2, 3, 4, 5, 6]) is False

    # Complete run
    assert step_registry.is_pipeline_complete([1, 2, 3, 4, 5, 6, 7]) is True
    # Extra or unordered step numbers should still satisfy if all registered are present
    assert step_registry.is_pipeline_complete([7, 6, 5, 4, 3, 2, 1, 99]) is True


def test_dynamic_extensibility_for_future_steps():
    """Verify that adding future steps (e.g. 8, 9, 10) dynamically updates terminal and completion logic."""
    backup_steps = copy.deepcopy(PIPELINE_STEPS)
    try:
        registry = StepRegistry()
        step8 = PipelineStep(
            step_number=8,
            step_id="regulatory_reporting",
            name="XBRL & Regulatory Export",
            description="Autonomous ESEF/XBRL tagging and filing package assembly.",
            node_id="xbrl_node",
            agent_role="RegulatoryFilingAgent",
            is_terminal=True,
            requires_ai=False,
        )
        registry.register_step(step8)

        assert registry.get_total_steps() == 8
        assert registry.get_terminal_step().step_number == 8
        assert registry.get_terminal_step().name == "XBRL & Regulatory Export"

        # 1..7 is no longer complete
        assert registry.is_pipeline_complete([1, 2, 3, 4, 5, 6, 7]) is False
        # 1..8 is complete
        assert registry.is_pipeline_complete([1, 2, 3, 4, 5, 6, 7, 8]) is True
    finally:
        PIPELINE_STEPS.clear()
        PIPELINE_STEPS.extend(backup_steps)


def test_calculate_cost_accuracy():
    """Verify token pricing and USD to INR conversion accuracy."""
    # Flash pricing: prompt $0.075/1M, completion $0.30/1M
    cost = step_registry.calculate_cost(
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        model_name="gemini-1.5-flash"
    )
    expected_usd = 0.075 + 0.30  # 0.375
    assert abs(cost["cost_usd"] - expected_usd) < 1e-6
    assert abs(cost["cost_inr"] - (expected_usd * USD_TO_INR_RATE)) < 1e-4

    # Pro pricing: prompt $1.25/1M, completion $5.00/1M
    cost_pro = step_registry.calculate_cost(
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        model_name="gemini-1.5-pro"
    )
    expected_pro_usd = 1.25 + 5.00  # 6.25
    assert abs(cost_pro["cost_usd"] - expected_pro_usd) < 1e-6
    assert abs(cost_pro["cost_inr"] - (expected_pro_usd * USD_TO_INR_RATE)) < 1e-4

    # Zero tokens
    cost_zero = step_registry.calculate_cost(
        prompt_tokens=0,
        completion_tokens=0,
        model_name="gemini-1.5-flash"
    )
    assert cost_zero["cost_usd"] == 0.0
    assert cost_zero["cost_inr"] == 0.0
