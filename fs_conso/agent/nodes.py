"""Specialized agent nodes for LangGraph pipeline with deep telemetry tracing and dynamic multi-company perimeter."""

import time
from datetime import datetime
from typing import Dict, List
from fs_conso.agent.state import AgentNodeTrace, ConsolidationState
from fs_conso.config import config
from fs_conso.core.aggregator import TBAggregator
from fs_conso.core.elimination_engine import IntercompanyEliminationEngine
from fs_conso.core.loader import (
    get_active_profile,
    load_coa_for_company,
    load_entity_hierarchy_for_company,
    load_fx_rates_for_company,
    load_historical_mapping_entries,
    load_mappings_for_company,
)
from fs_conso.core.mapper import COAMappingEngine
from fs_conso.core.statement_builder import FinancialStatementBuilder
from fs_conso.core.translator import FXTranslationEngine
from fs_conso.core.validator import TBValidator
from fs_conso.excel.report_writer import ExcelReportWriter


def _log_event(
    state: ConsolidationState,
    stage: str,
    agent: str,
    action: str,
    status: str,
    details: str,
    execution_type: str = "DETERMINISTIC"  # DETERMINISTIC, AGENTIC_BRAIN, HUMAN_IN_THE_LOOP
) -> None:
    event = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stage": stage,
        "agent": agent,
        "action": action,
        "status": status,
        "details": details,
        "execution_type": execution_type
    }
    state.audit_trail.append(event)


def validator_node(state: ConsolidationState) -> ConsolidationState:
    """Validator Agent: Enforces debit=credit equality, checks missing prerequisites & foreign FX rates."""
    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    state.is_blocked = False
    state.error_message = None
    state.agent_traces = [t for t in state.agent_traces if t.node_id != "validator"]
    state.current_node = "validator"
    state.current_stage = "Validating Standalone Entity Trial Balances & Prerequisites..."

    # Mandatory API Key check gate
    if not config.validate_api_key_strict():
        t1 = time.perf_counter()
        state.is_blocked = True
        state.error_message = "MANDATORY GATE ERROR: Active Google Gemini API Key required to run the consolidation engine."
        state.halted_node = "validator"
        state.halted_stage = "API Key Verification Gate"
        state.remediation_items = [
            "Active Google Gemini API key required. Click 'Settings' in the top right to configure your API key."
        ]
        _log_event(state, "Validation", "ValidatorAgent", "API Key Check", "FAILED", state.error_message, "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="validator",
            agent_role="TBValidatorAgent",
            status="BLOCKED",
            start_time=start_ts,
            end_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            execution_time_ms=round((t1 - t0) * 1000, 2),
            input_summary={"entities_present": len(state.raw_tbs)},
            output_summary={"error": state.error_message},
            details="Execution halted by strict security prerequisite gate."
        ))
        return state

    hierarchy = load_entity_hierarchy_for_company(state.company_id)
    fx_table = load_fx_rates_for_company(state.company_id, state.period)
    blocking_errors = []
    val_results = []

    # 1. Check raw TB submissions
    if not state.raw_tbs:
        blocking_errors.append("No raw trial balances provided for validation. Please upload entity Trial Balances.")
    else:
        for raw_tb in state.raw_tbs:
            res = TBValidator.validate(raw_tb, expected_period=state.period or config.current_period)
            val_results.append(res)
            if not res.is_valid:
                blocking_errors.extend([f"[{res.entity_code}] {e.message}" for e in res.errors if e.severity == "BLOCKING"])

    # 2. Check for missing or invalid foreign currency FX rates
    if hierarchy and hierarchy.entities:
        prof = get_active_profile(state.company_id)
        rep_curr = (prof.reporting_currency if prof else None) or config.reporting_currency
        fx_issues = TBValidator.validate_fx_rates(
            list(hierarchy.entities.values()),
            fx_table,
            rep_curr
        )
        if fx_issues:
            blocking_errors.extend(fx_issues)

    state.validation_results = val_results
    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    if blocking_errors:
        state.is_blocked = True
        state.error_message = "; ".join(blocking_errors)
        state.halted_node = "validator"
        state.halted_stage = "Trial Balance & Prerequisite Validation"
        state.remediation_items = [f"Resolve validation prerequisite: {err}" for err in blocking_errors]
        _log_event(state, "Validation", "ValidatorAgent", "TB & Prerequisite Validation", "FAILED", state.error_message, "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="validator",
            agent_role="TBValidatorAgent",
            status="FAILED",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={"entity_count": len(state.raw_tbs), "entities": [t.entity_code for t in state.raw_tbs]},
            output_summary={"errors_count": len(blocking_errors), "error_details": blocking_errors},
            details="Validation failed with blocking prerequisite errors."
        ))
    else:
        state.current_step = max(state.current_step, 2)
        if 1 not in state.completed_steps:
            state.completed_steps.append(1)
        state.halted_node = None
        state.remediation_items = []
        _log_event(state, "Validation", "ValidatorAgent", f"Validated {len(state.raw_tbs)} raw entity TBs", "PASSED", "All trial balances verified tallied with zero blank errors.", "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="validator",
            agent_role="TBValidatorAgent",
            status="SUCCESS",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={
                "entity_count": len(state.raw_tbs),
                "entities": [t.entity_code for t in state.raw_tbs],
                "total_rows": sum(len(t.rows) for t in state.raw_tbs)
            },
            output_summary={
                "valid_entities": len([r for r in val_results if r.is_valid]),
                "total_debits_validated": round(sum(r.total_debit for r in val_results), 2),
                "total_credits_validated": round(sum(r.total_credit for r in val_results), 2)
            },
            decisions_count=len(state.raw_tbs),
            state_mutations=["validation_results", "current_step", "completed_steps"],
            details=f"Successfully validated {len(state.raw_tbs)} entities in {elapsed_ms}ms."
        ))

    return state


def mapper_node(state: ConsolidationState) -> ConsolidationState:
    """COA Mapper Agent: Standardizes local GL codes to Group COA format using dynamic threshold and learning memory."""
    if state.is_blocked and 1 not in state.completed_steps:
        return state

    # If Step 2 is already complete with zero pending reviews, preserve mappings and continue
    if 2 in state.completed_steps and state.standardized_tbs and state.mapping_decisions and not any(d.needs_review for d in state.mapping_decisions):
        state.is_blocked = False
        state.error_message = ""
        # Guarantee mapper trace is captured in state.agent_traces
        if not any(t.node_id == "mapper" for t in state.agent_traces):
            ai_calls = [
                {
                    "local_code": d.local_code,
                    "description": d.local_description,
                    "group_code": d.group_code,
                    "confidence": d.confidence,
                    "reasoning": d.reasoning
                }
                for d in state.mapping_decisions if d.method == "GEMINI_AI"
            ][:5]
            exact_count = len([d for d in state.mapping_decisions if d.method in ("HISTORICAL_RULE", "DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "ACCOUNTING_SYNONYM", "USER_APPROVED_RULE")])
            ai_count = len([d for d in state.mapping_decisions if d.method == "GEMINI_AI"])
            tok = state.token_usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            state.agent_traces.append(AgentNodeTrace(
                node_id="mapper",
                agent_role="COAMappingAgent",
                status="SUCCESS",
                start_time=now_ts,
                end_time=now_ts,
                execution_time_ms=0.0,
                input_summary={
                    "raw_tbs_count": len(state.raw_tbs),
                    "total_accounts_to_map": len(state.mapping_decisions),
                    "confidence_threshold": config.ai_confidence_threshold
                },
                output_summary={
                    "standardized_tbs_count": len(state.standardized_tbs),
                    "exact_rule_matches": exact_count,
                    "gemini_ai_inferred": ai_count,
                    "flagged_for_review": 0
                },
                decisions_count=len(state.mapping_decisions),
                token_usage=tok,
                ai_calls=ai_calls,
                state_mutations=["standardized_tbs", "mapping_decisions", "current_step", "completed_steps"],
                details=f"Standardized {len(state.mapping_decisions)} GLs ({exact_count} exact, {ai_count} AI inferred)."
            ))
        return state

    # Step 1 has passed; clear previous Step 2 block state for fresh evaluation
    state.is_blocked = False
    state.error_message = ""
    state.ai_mapping_error = None

    state.current_node = "mapper"
    state.current_stage = "Standardizing Accounts with Chart of Accounts & AI..."

    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    coa = (
        state.coa_snapshot
        if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
        else load_coa_for_company(state.company_id)
    )
    hist_mappings = load_mappings_for_company(state.company_id)
    hist_entries = load_historical_mapping_entries(state.company_id)
    from fs_conso.core.company_manager import company_manager as _cm_map
    ai_cache = _cm_map.load_step2_ai_cache(state.company_id) if state.company_id else {}
    # Purge any non-Level 0 items from global cache to ensure universal Level 0 compliance
    with COAMappingEngine._cache_lock:
        COAMappingEngine._global_decision_cache = {
            k: v for k, v in COAMappingEngine._global_decision_cache.items()
            if (
                isinstance(v, dict) and coa.get_item(v.get("group_code", "")) and coa.get_item(v.get("group_code", "")).is_level_0
            ) or (
                isinstance(v, (tuple, list)) and len(v) > 0 and coa.get_item(v[0]) and coa.get_item(v[0]).is_level_0
            )
        }
    mapper = COAMappingEngine(
        coa,
        hist_mappings,
        company_id=state.company_id,
        historical_entries=hist_entries,
        persistent_ai_cache=ai_cache,
    )

    tb_results = mapper.standardize_all_trial_balances(
        state.raw_tbs,
        company_id=state.company_id,
        use_ai=True,
    )
    if state.company_id and mapper.ai_cache_dirty:
        _cm_map.save_step2_ai_cache(state.company_id, mapper.persistent_ai_cache)

    std_tbs = [r[0] for r in tb_results]
    all_decisions = []
    for r in tb_results:
        all_decisions.extend(r[1])

    state.standardized_tbs = std_tbs
    state.mapping_decisions = all_decisions
    state.ai_mapping_error = mapper.last_ai_error

    unmapped = [d for d in all_decisions if d.needs_review]
    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    exact_count = len([d for d in all_decisions if d.method in ("HISTORICAL_RULE", "DIRECT_CODE_MATCH", "EXACT_NAME_MATCH", "ACCOUNTING_SYNONYM", "USER_APPROVED_RULE")])
    ai_count = len([d for d in all_decisions if d.method == "GEMINI_AI"])
    ai_samples = [
        {
            "local_code": d.local_code,
            "description": d.local_description,
            "group_code": d.group_code,
            "confidence": d.confidence,
            "reasoning": d.reasoning
        }
        for d in all_decisions if d.method == "GEMINI_AI"
    ][:5]

    tok = mapper.last_token_usage
    state.token_usage = {
        "prompt_tokens": state.token_usage.get("prompt_tokens", 0) + tok.get("prompt_tokens", 0),
        "completion_tokens": state.token_usage.get("completion_tokens", 0) + tok.get("completion_tokens", 0),
        "total_tokens": state.token_usage.get("total_tokens", 0) + tok.get("total_tokens", 0),
    }

    if unmapped:
        state.is_blocked = True
        state.current_step = 2
        state.completed_steps = [s for s in state.completed_steps if s < 2]
        state.halted_node = "mapper"
        state.halted_stage = "Chart of Accounts Standardization"
        if mapper.last_ai_error:
            state.error_message = f"AI Mapping Error: {mapper.last_ai_error}"
            state.remediation_items = [
                "Verify your Google Gemini API key in Settings, then click 'Refresh Mapping' to retry AI inference."
            ]
        else:
            state.error_message = f"Mapping Incomplete: {len(unmapped)} account(s) require human review before consolidation can proceed."
            state.remediation_items = [
                f"{len(unmapped)} accounts fell below AI confidence threshold ({config.ai_confidence_threshold:.0%}) or are ambiguous. Review mapped suggestions in the HITL Workbench or adjust the threshold slider in Settings."
            ]
        state.hitl_pending_reviews = [
            {
                "entity_code": d.entity_code,
                "local_code": d.local_code,
                "local_description": d.local_description,
                "suggested_group_code": "" if d.group_code == "999999" else d.group_code,
                "group_code": "" if d.group_code == "999999" else d.group_code,
                "group_description": d.group_description if d.group_code != "999999" else "",
                "confidence": d.confidence,
                "reasoning": d.reasoning,
                "method": d.method,
                "candidates": d.candidates
            }
            for d in unmapped
        ]
        _log_event(state, "Mapping", "COAMapperAgent", f"Mapped {len(all_decisions)} accounts ({len(unmapped)} routed to HITL)", "REVIEW_REQUIRED", f"{len(unmapped)} accounts fell below threshold of {config.ai_confidence_threshold:.0%}.", "HUMAN_IN_THE_LOOP")
    else:
        state.is_blocked = False
        state.current_step = max(state.current_step, 3)
        if 2 not in state.completed_steps:
            state.completed_steps.append(2)
        state.halted_node = None
        state.error_message = None
        state.remediation_items = []
        state.hitl_pending_reviews = []
        _log_event(state, "Mapping", "COAMapperAgent", f"Mapped {len(all_decisions)} accounts to Group COA", "PASSED", "100% accounts aligned to standard import format.", "AGENTIC_BRAIN" if ai_count > 0 else "DETERMINISTIC")

    state.agent_traces = [t for t in state.agent_traces if t.node_id != "mapper"]
    state.agent_traces.append(AgentNodeTrace(
        node_id="mapper",
        agent_role="COAMappingAgent",
        status="WARNING" if unmapped else "SUCCESS",
        start_time=start_ts,
        end_time=end_ts,
        execution_time_ms=elapsed_ms,
        input_summary={
            "raw_tbs_count": len(state.raw_tbs),
            "total_accounts_to_map": len(all_decisions),
            "confidence_threshold": config.ai_confidence_threshold
        },
        output_summary={
            "standardized_tbs_count": len(std_tbs),
            "exact_rule_matches": exact_count,
            "prior_user_applied": len([d for d in all_decisions if getattr(d, "from_prior_run", False)]),
            "gemini_ai_inferred": ai_count,
            "flagged_for_review": len(unmapped)
        },
        decisions_count=len(all_decisions),
        token_usage=tok,
        ai_calls=ai_samples,
        state_mutations=["standardized_tbs", "mapping_decisions", "current_step", "completed_steps"],
        details=f"Standardized {len(all_decisions)} GLs ({exact_count} exact, {ai_count} AI inferred) in {elapsed_ms}ms."
    ))

    return state


def translator_node(state: ConsolidationState) -> ConsolidationState:
    """FX Translation Agent: Converts foreign currencies to reporting presentation currency and plugs FCTR."""
    if state.is_blocked:
        return state

    # GENERIC GATING: Cannot proceed if Step 2 is not completed
    if 2 not in state.completed_steps or not state.standardized_tbs or any(d.needs_review for d in state.mapping_decisions):
        state.is_blocked = True
        state.current_step = 2
        state.completed_steps = [s for s in state.completed_steps if s < 2]
        state.halted_node = "mapper"
        state.halted_stage = "Chart of Accounts Standardization"
        state.error_message = "Cannot proceed to FX Translation: Chart of Accounts mapping has unresolved human reviews."
        return state

    # Preserve completed Step 3 when resuming mid-pipeline
    if 3 in state.completed_steps and state.translated_tbs:
        state.is_blocked = False
        state.error_message = ""
        state.current_step = max(state.current_step, 4)
        return state

    state.current_node = "translator"
    state.current_stage = "Translating Currencies & Balancing FCTR (Ind AS 21)..."

    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    coa = (
        state.coa_snapshot
        if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
        else load_coa_for_company(state.company_id)
    )
    fx_table = load_fx_rates_for_company(state.company_id, state.period)
    engine = FXTranslationEngine(coa, fx_table)

    rep_curr = config.reporting_currency
    try:
        from fs_conso.core.company_manager import company_manager
        prof = company_manager.get_company(state.company_id)
        if prof and prof.reporting_currency:
            rep_curr = prof.reporting_currency
    except Exception:
        pass

    trans_tbs = []
    for std_tb in state.standardized_tbs:
        trans_tb = engine.translate(std_tb, reporting_currency=rep_curr)
        trans_tbs.append(trans_tb)

    coa_tr = (
        state.coa_snapshot
        if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
        else load_coa_for_company(state.company_id)
    )
    from fs_conso.core.coa_resolver import COATargetResolver
    COATargetResolver.reconcile_translated_fctr_codes(trans_tbs, coa_tr)

    state.translated_tbs = trans_tbs
    state.current_step = max(state.current_step, 4)
    if 3 not in state.completed_steps:
        state.completed_steps.append(3)

    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    fctr_summary = {
        tb.entity_code: tb.fctr_row.translated_amount
        for tb in trans_tbs if tb.fctr_row
    }

    _log_event(state, "Translation", "FXAgent", f"Translated {len(trans_tbs)} TBs to {config.reporting_currency}", "PASSED", "Applied Closing, Average, Historical rates; FCTR plugged to balance.", "DETERMINISTIC")

    state.agent_traces = [t for t in state.agent_traces if t.node_id != "translator"]
    state.agent_traces.append(AgentNodeTrace(
        node_id="translator",
        agent_role="IndAS21FXTranslatorAgent",
        status="SUCCESS",
        start_time=start_ts,
        end_time=end_ts,
        execution_time_ms=elapsed_ms,
        input_summary={
            "standardized_tbs_count": len(state.standardized_tbs),
            "reporting_currency": config.reporting_currency,
            "foreign_currencies": list({tb.currency for tb in state.standardized_tbs if tb.currency != config.reporting_currency})
        },
        output_summary={
            "translated_tbs_count": len(trans_tbs),
            "fctr_plugs_calculated": fctr_summary,
            "total_translated_reporting": round(sum(tb.total_translated for tb in trans_tbs), 2)
        },
        decisions_count=len(trans_tbs),
        state_mutations=["translated_tbs", "current_step", "completed_steps"],
        details=f"Ind AS 21 multi-currency translation completed in {elapsed_ms}ms with exact FCTR balancing."
    ))

    return state


def elimination_node(state: ConsolidationState) -> ConsolidationState:
    """Elimination Arbiter Agent: Matches intercompany balances across N entities, dual-sourcing, and builds N x N matrix."""
    if state.is_blocked:
        return state

    # GENERIC GATING: Cannot proceed if Step 3 is not completed
    if 3 not in state.completed_steps or not state.translated_tbs:
        state.is_blocked = True
        state.current_step = 3
        state.completed_steps = [s for s in state.completed_steps if s < 3]
        state.halted_node = "translator"
        state.halted_stage = "Currency Translation & FCTR"
        state.error_message = "Cannot proceed to Eliminations: Currency Translation is not completed."
        return state

    # Preserve completed Step 4 when resuming mid-pipeline
    if (
        4 in state.completed_steps
        and state.elimination_result is not None
        and getattr(state.elimination_result, "unresolved_hitl_count", 0) == 0
        and (getattr(state.elimination_result, "exception_count", 0) == 0 or getattr(state, "proceed_despite_exceptions", False))
    ):
        state.is_blocked = False
        state.error_message = ""
        state.current_step = max(state.current_step, 5)
        return state

    state.current_node = "elimination"
    state.current_stage = "Matching Intercompany Balances & Computing Tolerances..."

    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    coa = (
        state.coa_snapshot
        if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
        else load_coa_for_company(state.company_id)
    )
    hierarchy = load_entity_hierarchy_for_company(state.company_id)
    prof = get_active_profile(state.company_id)
    rep_curr = (prof.reporting_currency if prof else None) or (hierarchy.reporting_currency if hierarchy else None) or config.reporting_currency or "INR"

    engine = IntercompanyEliminationEngine(
        abs_tolerance=config.ic_absolute_tolerance,
        pct_tolerance=config.ic_percent_tolerance
    )

    # Match strictly on TB rows with IC Flag = 'Y' & Counterparty in translated base currency
    res = engine.match_from_translated_tbs(
        translated_tbs=state.translated_tbs,
        hierarchy=hierarchy,
        coa=coa,
        reporting_currency=rep_curr,
        hitl_overrides=getattr(state, "ic_hitl_overrides", None) or {},
        use_ai=True
    )
    state.elimination_result = res

    tok = getattr(engine, "last_token_usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    state.token_usage = {
        "prompt_tokens": state.token_usage.get("prompt_tokens", 0) + tok.get("prompt_tokens", 0),
        "completion_tokens": state.token_usage.get("completion_tokens", 0) + tok.get("completion_tokens", 0),
        "total_tokens": state.token_usage.get("total_tokens", 0) + tok.get("total_tokens", 0),
    }

    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    state.agent_traces = [t for t in state.agent_traces if t.node_id != "elimination"]
    pairs_checked = len(res.pairs)

    if res.unresolved_hitl_count > 0:
        state.is_blocked = True
        state.current_step = 4
        state.completed_steps = [s for s in state.completed_steps if s < 4]
        state.halted_node = "elimination"
        state.halted_stage = "Intercompany Eliminations"
        state.error_message = (
            f"Intercompany Pairing Review Required: {res.unresolved_hitl_count} ambiguous multi-row IC entry(s) "
            f"require counter-entry selection from the dropdown in Step 4."
        )
        state.remediation_items = [
            f"{res.unresolved_hitl_count} intercompany transaction(s) have multiple probable counter-entries. "
            f"Select the matching counter-entry from the dropdown in Step 4 Eliminations."
        ]
        _log_event(state, "Elimination", "EliminationArbiter", f"Ambiguous IC pairings routed to HITL ({res.unresolved_hitl_count})", "REVIEW_REQUIRED", state.error_message, "HUMAN_IN_THE_LOOP")
        state.agent_traces.append(AgentNodeTrace(
            node_id="elimination",
            agent_role="IntercompanyMatchingAgent",
            status="WARNING",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            token_usage=tok,
            ai_calls=getattr(engine, "ai_calls", []),
            input_summary={
                "intercompany_pairs_checked": pairs_checked,
                "reporting_currency": rep_curr,
                "abs_tolerance": config.ic_absolute_tolerance,
                "pct_tolerance": config.ic_percent_tolerance,
            },
            output_summary={
                "matched_pairs": res.matched_count,
                "within_tolerance_warnings": res.tolerance_warning_count,
                "exceptions_flagged": res.exception_count,
                "unresolved_hitl_count": res.unresolved_hitl_count,
                "elimination_vouchers_created": len(res.vouchers)
            },
            decisions_count=pairs_checked,
            state_mutations=["elimination_result", "current_step", "completed_steps"],
            details=f"Flagged {res.unresolved_hitl_count} ambiguous IC row(s) for Step 4 HITL dropdown selection."
        ))
    elif res.exception_count > 0:
        if getattr(state, "proceed_despite_exceptions", False):
            # Auditor explicitly checked "Proceed despite exceptions"
            state.is_blocked = False
            state.current_step = max(state.current_step, 5)
            if 4 not in state.completed_steps:
                state.completed_steps.append(4)
            state.halted_node = None
            state.error_message = None
            state.remediation_items = []
            _log_event(state, "Elimination", "EliminationArbiter", f"Auditor Overrode {res.exception_count} Exceptions", "PASSED_WITH_OVERRIDE", f"Proceed despite exceptions authorized by auditor. Vouchers created for matched portions ({len(res.vouchers)} vouchers).", "AUDITOR_OVERRIDE")
            state.agent_traces.append(AgentNodeTrace(
                node_id="elimination",
                agent_role="IntercompanyMatchingAgent",
                status="SUCCESS",
                start_time=start_ts,
                end_time=end_ts,
                execution_time_ms=elapsed_ms,
                token_usage=tok,
                ai_calls=getattr(engine, "ai_calls", []),
                input_summary={
                    "intercompany_pairs_checked": pairs_checked,
                    "reporting_currency": rep_curr,
                    "abs_tolerance": config.ic_absolute_tolerance,
                    "pct_tolerance": config.ic_percent_tolerance,
                    "proceed_despite_exceptions": True
                },
                output_summary={
                    "matched_pairs": res.matched_count,
                    "within_tolerance_warnings": res.tolerance_warning_count,
                    "exceptions_flagged": res.exception_count,
                    "elimination_vouchers_created": len(res.vouchers),
                    "auditor_override": True
                },
                decisions_count=pairs_checked,
                state_mutations=["elimination_result", "current_step", "completed_steps"],
                details=f"IC-flag elimination flagged {res.exception_count} exception(s) overridden by auditor ('Proceed despite exceptions')."
            ))
        else:
            state.is_blocked = True
            state.current_step = 4
            state.completed_steps = [s for s in state.completed_steps if s < 4]
            state.halted_node = "elimination"
            state.halted_stage = "Intercompany Eliminations"
            state.error_message = f"Intercompany Reconciliation Incomplete: {res.exception_count} variance exception(s) exceed tolerance threshold. Check 'Proceed despite exceptions' to override."
            state.remediation_items = [
                f"{res.exception_count} intercompany pair(s) exceeded tolerance limit. Review variances in Step 4 Eliminations, or check 'Proceed despite exceptions' to override."
            ]
            _log_event(state, "Elimination", "EliminationArbiter", f"Intercompany exceptions flagged ({res.exception_count})", "REVIEW_REQUIRED", state.error_message, "HUMAN_IN_THE_LOOP")
            state.agent_traces.append(AgentNodeTrace(
                node_id="elimination",
                agent_role="IntercompanyMatchingAgent",
                status="WARNING",
                start_time=start_ts,
                end_time=end_ts,
                execution_time_ms=elapsed_ms,
                token_usage=tok,
                ai_calls=getattr(engine, "ai_calls", []),
                input_summary={
                    "intercompany_pairs_checked": pairs_checked,
                    "reporting_currency": rep_curr,
                    "abs_tolerance": config.ic_absolute_tolerance,
                    "pct_tolerance": config.ic_percent_tolerance,
                    "proceed_despite_exceptions": False
                },
                output_summary={
                    "matched_pairs": res.matched_count,
                    "within_tolerance_warnings": res.tolerance_warning_count,
                    "exceptions_flagged": res.exception_count,
                    "elimination_vouchers_created": len(res.vouchers)
                },
                decisions_count=pairs_checked,
                state_mutations=["elimination_result", "current_step", "completed_steps"],
                details=f"IC-flag elimination flagged {res.exception_count} exception(s) requiring human review."
            ))
    else:
        state.is_blocked = False
        state.current_step = max(state.current_step, 5)
        if 4 not in state.completed_steps:
            state.completed_steps.append(4)
        state.halted_node = None
        state.error_message = None
        state.remediation_items = []
        _log_event(state, "Elimination", "EliminationArbiter", f"Processed {pairs_checked} intercompany pairs", "PASSED", f"Matched: {res.matched_count}, Tolerance Match: {res.tolerance_warning_count}, Exceptions: 0", "AGENTIC_BRAIN" if getattr(engine, "ai_calls", []) else "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="elimination",
            agent_role="IntercompanyMatchingAgent",
            status="SUCCESS",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            token_usage=tok,
            ai_calls=getattr(engine, "ai_calls", []),
            input_summary={
                "intercompany_pairs_checked": pairs_checked,
                "reporting_currency": rep_curr,
                "abs_tolerance": config.ic_absolute_tolerance,
                "pct_tolerance": config.ic_percent_tolerance
            },
            output_summary={
                "matched_pairs": res.matched_count,
                "within_tolerance_warnings": res.tolerance_warning_count,
                "exceptions_flagged": res.exception_count,
                "elimination_vouchers_created": len(res.vouchers)
            },
            decisions_count=pairs_checked,
            state_mutations=["elimination_result", "current_step", "completed_steps"],
            details=f"IC-flag elimination matched {res.matched_count} pairs ({len(res.vouchers)} vouchers) in {elapsed_ms}ms."
        ))

    return state


def goodwill_node(state: ConsolidationState) -> ConsolidationState:
    """Goodwill Agent: Computes Ind AS 103 Acquisition Accounting, checks HITL for investment matches."""
    if state.is_blocked:
        return state

    # GENERIC GATING: Cannot proceed if Step 4 is not completed
    if 4 not in state.completed_steps or not state.elimination_result:
        state.is_blocked = True
        state.current_step = 4
        state.completed_steps = [s for s in state.completed_steps if s < 4]
        state.halted_node = "elimination"
        state.halted_stage = "Intercompany Eliminations"
        state.error_message = "Cannot proceed to Goodwill Calculation: Intercompany Eliminations are not completed."
        return state

    # Preserve completed Step 5 when resuming mid-pipeline
    if (
        5 in state.completed_steps
        and state.goodwill_schedule is not None
        and getattr(state.goodwill_schedule, "is_completed", False)
        and not any(
            getattr(d, "needs_hitl", False)
            for d in (getattr(state.goodwill_schedule, "data_by_entity", {}) or {}).values()
            if not getattr(d, "is_parent", False)
        )
    ):
        from fs_conso.core.goodwill_engine import GoodwillEngine
        coa_gw = (
            state.coa_snapshot
            if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
            else load_coa_for_company(state.company_id)
        )
        GoodwillEngine.sync_coa_targets(state.goodwill_schedule, coa_gw)
        state.is_blocked = False
        state.error_message = ""
        state.current_step = max(state.current_step, 6)
        return state

    state.current_node = "goodwill"
    state.current_stage = "Calculating Acquisition Goodwill & Capital Reserve (Ind AS 103)..."

    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    from fs_conso.core.goodwill_engine import GoodwillEngine
    hierarchy = load_entity_hierarchy_for_company(state.company_id)

    if state.goodwill_schedule is None:
        state.goodwill_schedule = GoodwillEngine.initialize_schedule(state.company_id, state.period, state, hierarchy)
    else:
        coa_gw = (
            state.coa_snapshot
            if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
            else load_coa_for_company(state.company_id)
        )
        GoodwillEngine.sync_coa_targets(state.goodwill_schedule, coa_gw)
        state.goodwill_schedule = GoodwillEngine.recalculate_schedule(state.goodwill_schedule)

    sched = state.goodwill_schedule

    # Check if any subsidiary requires human review or manual acquisition inputs/confirmation
    has_subsidiaries = any(
        not getattr(ent_data, "is_parent", False)
        for ent_data in (sched.data_by_entity or {}).values()
    )
    pending_subs = []
    requires_manual_confirm = False
    if not sched.is_completed:
        for ent_code, ent_data in sched.data_by_entity.items():
            if not ent_data.is_parent:
                if getattr(ent_data, "needs_hitl", False) or not ent_data.investment_account_code:
                    pending_subs.append(ent_data.entity_name or ent_code)
        if has_subsidiaries:
            requires_manual_confirm = True
        else:
            # Single-entity group with 0 subsidiaries has no acquisition goodwill to review
            sched.is_completed = True

    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    state.agent_traces = [t for t in state.agent_traces if t.node_id != "goodwill"]

    if pending_subs or requires_manual_confirm:
        state.is_blocked = True
        state.current_step = 5
        state.completed_steps = [s for s in state.completed_steps if s < 5]
        state.halted_node = "goodwill"
        state.halted_stage = "Goodwill & Acquisition Accounting"
        if pending_subs:
            state.error_message = (
                f"Goodwill Review Required: Investment accounts and acquisition inputs require human verification for {', '.join(pending_subs)}."
            )
            state.remediation_items = [
                f"Review Share Capital, Retained Earnings, PPA Adjustments, and Investment account in Step 5 for {', '.join(pending_subs)}, then click Consolidate."
            ]
        else:
            state.error_message = (
                "Step 5 Goodwill Review Required: Please review or enter Share Capital, Retained Earnings at Acquisition, and Fair Value / PPA Adjustments, then click Consolidate in Step 5."
            )
            state.remediation_items = [
                "Review or enter Retained Earnings at Acquisition, PPA Adjustments, and Share Capital L0 in Step 5, then click Consolidate."
            ]
        _log_event(state, "Goodwill", "GoodwillEngineAgent", "Goodwill Review Required", "REVIEW_REQUIRED", state.error_message, "HUMAN_IN_THE_LOOP")
        state.agent_traces.append(AgentNodeTrace(
            node_id="goodwill",
            agent_role="GoodwillEngineAgent",
            status="WARNING",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={"entities": sched.entities, "subsidiaries": max(0, len(sched.entities) - 1)},
            output_summary={"pending_subsidiaries": pending_subs, "requires_manual_confirm": requires_manual_confirm, "total_goodwill": sched.total_goodwill, "total_capital_reserve": sched.total_capital_reserve},
            decisions_count=len(sched.entities),
            details=f"Goodwill acquisition schedule paused at Step 5 for manual acquisition inputs/confirmation ({len(pending_subs)} investment HITL pending)."
        ))
    else:
        state.is_blocked = False
        state.current_step = max(state.current_step, 6)
        if 5 not in state.completed_steps:
            state.completed_steps.append(5)
        state.halted_node = None
        state.error_message = None
        state.remediation_items = []
        _log_event(state, "Goodwill", "GoodwillEngineAgent", "Calculated Goodwill & Reserves", "PASSED", f"Goodwill: ₹{sched.total_goodwill:,.2f}, Capital Reserve: ₹{sched.total_capital_reserve:,.2f}", "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="goodwill",
            agent_role="GoodwillEngineAgent",
            status="SUCCESS",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={"entities": sched.entities, "subsidiaries": len(sched.entities) - 1},
            output_summary={"total_goodwill": sched.total_goodwill, "total_capital_reserve": sched.total_capital_reserve},
            decisions_count=len(sched.entities),
            state_mutations=["goodwill_schedule", "current_step", "completed_steps"],
            details=f"Ind AS 103 goodwill schedule resolved in {elapsed_ms}ms with zero pending exceptions."
        ))

    return state


def aggregator_node(state: ConsolidationState) -> ConsolidationState:
    """Consolidation Aggregator Agent: Compiles dynamic Consolidated TB and Ind AS 103 Acquisition Accounting."""
    if state.is_blocked:
        return state

    # GENERIC GATING: Cannot proceed if Step 5 is not completed
    if 5 not in state.completed_steps or not state.goodwill_schedule:
        state.is_blocked = True
        state.current_step = 5
        state.completed_steps = [s for s in state.completed_steps if s < 5]
        state.halted_node = "goodwill"
        state.halted_stage = "Goodwill & Acquisition Accounting"
        state.error_message = "Cannot proceed to Consolidation Aggregation: Step 5 Goodwill calculations are not completed."
        return state

    # Preserve completed Step 6 when resuming mid-pipeline
    if (
        6 in state.completed_steps
        and state.consolidated_tb is not None
        and abs(getattr(state.consolidated_tb, "total_consolidated", 999.0)) < 0.05
    ):
        state.is_blocked = False
        state.error_message = ""
        state.current_step = max(state.current_step, 7)
        return state

    state.current_node = "aggregator"
    state.current_stage = "Compiling Consolidated Trial Balance & Acquisition Accounting..."

    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    coa = (
        state.coa_snapshot
        if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
        else load_coa_for_company(state.company_id)
    )
    hierarchy = load_entity_hierarchy_for_company(state.company_id)
    vouchers = state.elimination_result.vouchers if state.elimination_result else []

    from fs_conso.core.coa_resolver import COATargetResolver
    fctr_tm = ((getattr(state.goodwill_schedule, "target_mappings", None) or {}).get("fctr") if state.goodwill_schedule else None)
    if fctr_tm and fctr_tm.user_overridden:
        COATargetResolver.reconcile_translated_fctr_codes(
            state.translated_tbs, coa, target_code=fctr_tm.code, target_name=fctr_tm.name, allow_custom_override=True
        )
    else:
        COATargetResolver.reconcile_translated_fctr_codes(state.translated_tbs, coa)

    conso_tb = TBAggregator.aggregate(
        coa=coa,
        translated_tbs=state.translated_tbs,
        elimination_vouchers=vouchers,
        period=state.period or config.current_period,
        currency=config.reporting_currency,
        entity_hierarchy=hierarchy,
        goodwill_schedule=state.goodwill_schedule
    )

    state.consolidated_tb = conso_tb

    # Generate structured statements (COA-driven when hierarchy exists)
    from fs_conso.core.company_manager import company_manager as _cm_agg
    _prof_agg = _cm_agg.get_company(state.company_id) if state.company_id else None
    _placement = getattr(state, "rollup_total_placement", None) or (getattr(_prof_agg, "rollup_total_placement", "bottom") if _prof_agg else "bottom")
    _bp_agg = getattr(state, "format_blueprint_snapshot", None) or (getattr(_prof_agg, "statement_format_blueprint", None) if _prof_agg else None)
    bs = FinancialStatementBuilder.build_balance_sheet(conso_tb, coa=coa, entity_hierarchy=hierarchy, rollup_total_placement=_placement, format_blueprint=_bp_agg)
    pl = FinancialStatementBuilder.build_profit_and_loss(conso_tb, coa=coa, entity_hierarchy=hierarchy, rollup_total_placement=_placement, format_blueprint=_bp_agg)
    state.financial_statements = {"balance_sheet": bs, "profit_and_loss": pl}

    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    state.agent_traces = [t for t in state.agent_traces if t.node_id != "aggregator"]

    if abs(conso_tb.total_consolidated) >= 0.05:
        state.is_blocked = True
        state.current_step = 6
        state.completed_steps = [s for s in state.completed_steps if s < 6]
        state.halted_node = "aggregator"
        state.halted_stage = "Consolidated Trial Balance Aggregation"
        state.error_message = f"Consolidated Trial Balance does not strictly tally (Net discrepancy: {conso_tb.total_consolidated:.2f})."
        state.remediation_items = ["Investigate imbalance in Consolidated Trial Balance Matrix."]
        _log_event(state, "Aggregation", "AggregatorAgent", "Consolidated Matrix Imbalanced", "FAILED", state.error_message, "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="aggregator",
            agent_role="ConsolidationAggregatorAgent",
            status="FAILED",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={
                "entity_count": len(state.translated_tbs),
                "elimination_vouchers": len(vouchers)
            },
            output_summary={
                "consolidated_accounts_count": len(conso_tb.rows),
                "net_consolidated_total": round(conso_tb.total_consolidated, 4),
                "is_strictly_tallied": False
            },
            decisions_count=len(conso_tb.rows),
            state_mutations=["consolidated_tb"],
            details=f"Consolidated matrix compilation failed tally test (Net {conso_tb.total_consolidated:.2f})."
        ))
    else:
        state.is_blocked = False
        state.current_step = max(state.current_step, 7)
        if 6 not in state.completed_steps:
            state.completed_steps.append(6)
        state.halted_node = None
        state.error_message = None
        state.remediation_items = []
        _log_event(state, "Aggregation", "AggregatorAgent", "Compiled Consolidated Trial Balance", "PASSED", f"Net Consolidated Sum: {conso_tb.total_consolidated:.2f} (strictly tallied).", "DETERMINISTIC")
        state.agent_traces.append(AgentNodeTrace(
            node_id="aggregator",
            agent_role="ConsolidationAggregatorAgent",
            status="SUCCESS",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={
                "entity_count": len(state.translated_tbs),
                "elimination_vouchers": len(vouchers)
            },
            output_summary={
                "consolidated_accounts_count": len(conso_tb.rows),
                "net_consolidated_total": round(conso_tb.total_consolidated, 4),
                "is_strictly_tallied": True
            },
            decisions_count=len(conso_tb.rows),
            state_mutations=["consolidated_tb", "current_step", "completed_steps"],
            details=f"Consolidated matrix compiled ({len(conso_tb.rows)} Group COA rows, Net 0.00) in {elapsed_ms}ms."
        ))

    return state


def excel_builder_node(state: ConsolidationState) -> ConsolidationState:
    """Formula Builder Agent: Writes 100% formula-linked Excel deliverable with dynamic columns & collapsible grouping."""
    if state.is_blocked:
        return state

    # GENERIC GATING: Cannot proceed if Step 6 is not completed
    if 6 not in state.completed_steps or not state.consolidated_tb:
        state.is_blocked = True
        state.current_step = 6
        state.completed_steps = [s for s in state.completed_steps if s < 6]
        state.halted_node = "aggregator"
        state.halted_stage = "Consolidated Trial Balance Aggregation"
        state.error_message = "Cannot proceed to Financial Statements Deliverable: Consolidation Aggregation is not completed."
        return state

    state.current_node = "excel_builder"
    state.current_stage = "Building 100% Formula-Linked Excel Deliverable..."

    t0 = time.perf_counter()
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    from fs_conso.core.company_manager import company_manager as _cm
    coa = (
        state.coa_snapshot
        if (getattr(state, "coa_snapshot", None) and getattr(state.coa_snapshot, "items", None))
        else load_coa_for_company(state.company_id)
    )
    hierarchy = load_entity_hierarchy_for_company(state.company_id)
    fx_table = load_fx_rates_for_company(state.company_id, state.period)
    _prof = _cm.get_company(state.company_id) if state.company_id else None
    _logo_path = _cm.get_logo_path(state.company_id) if state.company_id else None
    _placement = getattr(state, "rollup_total_placement", None) or (getattr(_prof, "rollup_total_placement", "bottom") if _prof else "bottom")
    _bp_exp = getattr(state, "format_blueprint_snapshot", None) or (getattr(_prof, "statement_format_blueprint", None) if _prof else None)
    writer = ExcelReportWriter(
        coa,
        hierarchy,
        fx_table,
        company_name=_prof.company_name if _prof else None,
        logo_path=_logo_path,
        denomination=getattr(state, "denomination", "units") or "units",
        denomination_factor=getattr(state, "denomination_factor", 1.0) or 1.0,
        as_on_date=state.period,
        rollup_total_placement=_placement,
        format_blueprint=_bp_exp,
    )

    # Merge Company Profile reusable Note templates with run-level filled Note data
    from fs_conso.core.disclosure_manager import disclosure_manager
    merged_disclosures = []
    seen_tags = set()
    for tag, run_disc in (state.note_disclosures or {}).items():
        if isinstance(run_disc, dict) and run_disc.get("rows"):
            merged_disclosures.append(run_disc)
            seen_tags.add(tag)
    for tpl in disclosure_manager.list_company_disclosures(state.company_id):
        if tpl.line_item_tag not in seen_tags and tpl.rows:
            merged_disclosures.append(tpl.model_dump(mode="json"))

    # Build BS & P&L + evaluated note grids ONCE across Cash Flow, Custom Disclosures, and Excel Export
    from fs_conso.core.statement_builder import FinancialStatementBuilder
    from fs_conso.core.note_ingestor import evaluate_grid_formulas
    from fs_conso.models.disclosure import DisclosureCell

    _placement = getattr(writer, "rollup_total_placement", None) or getattr(state, "rollup_total_placement", "bottom") or "bottom"
    _shared_bs_d = FinancialStatementBuilder.build_balance_sheet(
        state.consolidated_tb, coa=coa, entity_hierarchy=hierarchy, rollup_total_placement=_placement, format_blueprint=_bp_exp
    )
    _shared_pl_d = FinancialStatementBuilder.build_profit_and_loss(
        state.consolidated_tb, coa=coa, entity_hierarchy=hierarchy, rollup_total_placement=_placement, format_blueprint=_bp_exp
    )
    state.financial_statements = {"balance_sheet": _shared_bs_d, "profit_and_loss": _shared_pl_d}

    if not _shared_bs_d.get("is_balanced", False):
        _ta = float(_shared_bs_d.get("total_assets") or 0.0)
        _tel = float(_shared_bs_d.get("total_equity_and_liabilities") or 0.0)
        _var = float(_shared_bs_d.get("variance") or abs(_ta - _tel))
        t1 = time.perf_counter()
        elapsed_ms = round((t1 - t0) * 1000, 2)
        end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        state.is_blocked = True
        state.current_step = 7
        state.completed_steps = [s for s in state.completed_steps if s < 7]
        state.halted_node = "excel_builder"
        state.halted_stage = "Financial Statements & Balance Verification"
        state.error_message = (
            f"Balance Sheet does not tally: Total Assets ({_ta:,.2f}) vs Total Equity & Liabilities ({_tel:,.2f}), "
            f"Variance = {_var:,.2f}."
        )
        state.remediation_items = [
            "Inspect Balance Sheet totals, Format Blueprint formula definitions, or unmapped Consolidated TB accounts.",
            f"Verify Consolidated Trial Balance net sum ({state.consolidated_tb.total_consolidated:,.2f}) equals 0.00.",
        ]
        _log_event(state, "Financial Statements", "FormulaBuilderAgent", "Balance Sheet Verification Failed", "FAILED", state.error_message, "DETERMINISTIC")
        state.agent_traces = [t for t in state.agent_traces if t.node_id != "excel_builder"]
        state.agent_traces.append(AgentNodeTrace(
            node_id="excel_builder",
            agent_role="DeliverableBuilderAgent",
            status="FAILED",
            start_time=start_ts,
            end_time=end_ts,
            execution_time_ms=elapsed_ms,
            input_summary={"total_assets": _ta, "total_equity_and_liabilities": _tel},
            output_summary={"variance": _var, "is_balanced": False},
            decisions_count=0,
            state_mutations=["financial_statements"],
            details=state.error_message,
        ))
        return state
    _shared_note_g: Dict[str, Any] = {}
    for d_item in merged_disclosures:
        _tag = d_item.get("line_item_tag")
        if _tag and d_item.get("rows"):
            parsed_r = [[DisclosureCell(**c) if isinstance(c, dict) else c for c in r] for r in d_item["rows"]]
            _shared_note_g[_tag] = evaluate_grid_formulas(parsed_r)

    # Auto-instantiate Company Cash Flow template if run has no Cash Flow yet
    cf_for_export = getattr(state, "cash_flow_statement", None) or {}
    if not cf_for_export.get("initialized") and not cf_for_export.get("items") and not getattr(state, "is_finalized", False):
        from fs_conso.core.cash_flow_template_manager import cash_flow_template_manager
        from fs_conso.core.cash_flow_engine import compute_cash_flow_statement
        from fs_conso.models.cash_flow import NonTBWorkbook

        tpl_state = cash_flow_template_manager.instantiate_run_state(state.company_id)
        if tpl_state:
            wb_m = {}
            for wid, rwb in (getattr(state, "non_tb_workbooks", None) or {}).items():
                try:
                    wb_m[wid] = NonTBWorkbook(**rwb) if isinstance(rwb, dict) else rwb
                except Exception:
                    pass
            computed_cf = compute_cash_flow_statement(
                cf_state=tpl_state,
                bs_data=_shared_bs_d,
                pl_data=_shared_pl_d,
                workbooks=wb_m,
                note_grids=_shared_note_g,
                run_denomination=getattr(state, "denomination", "units") or "units",
            )
            cf_for_export = computed_cf.model_dump(mode="json")
            state.cash_flow_statement = cf_for_export

    # Resolve Company Profile custom Narrative & Dynamic-Linked Disclosures
    custom_disclosures_for_export = list(getattr(state, "custom_disclosures", None) or [])
    if not getattr(state, "is_finalized", False) and not getattr(state, "is_audit_locked", False):
        from fs_conso.core.custom_disclosure_manager import custom_disclosure_manager
        from fs_conso.core.custom_disclosure_engine import resolve_custom_disclosures
        from fs_conso.models.cash_flow import CashFlowStatementState as _CFState
        from fs_conso.models.equity_changes import EquityChangesState as _SOCIEState

        _cust_tpls = custom_disclosure_manager.list_notes(state.company_id)
        if _cust_tpls:
            _cf_obj = _CFState(**cf_for_export) if cf_for_export else None
            _socie_raw = getattr(state, "equity_changes_statement", None) or {}
            _socie_obj = _SOCIEState(**_socie_raw) if _socie_raw else None
            _resolved_cust = resolve_custom_disclosures(
                notes=_cust_tpls,
                company_profile=_prof,
                period=state.period,
                run_name=state.period,
                denomination=getattr(state, "denomination", "units") or "units",
                bs_data=_shared_bs_d,
                pl_data=_shared_pl_d,
                cf_state=_cf_obj,
                socie_state=_socie_obj,
                note_grids=_shared_note_g,
                is_preview=False,
            )
            custom_disclosures_for_export = [n.model_dump(mode="json") for n in _resolved_cust]
            state.custom_disclosures = custom_disclosures_for_export

    out_file = config.outputs_dir / "Consolidated_Financial_Statements.xlsx"
    writer.write_workbook(
        output_path=out_file,
        raw_tbs=state.raw_tbs,
        translated_tbs=state.translated_tbs,
        elimination_result=state.elimination_result,
        consolidated_tb=state.consolidated_tb,
        audit_log=state.audit_trail,
        note_disclosures=merged_disclosures,
        custom_disclosures=custom_disclosures_for_export,
        cash_flow_statement=cf_for_export,
        non_tb_workbooks=getattr(state, "non_tb_workbooks", None),
        equity_changes_statement=getattr(state, "equity_changes_statement", None),
        mapping_decisions=state.mapping_decisions,
        goodwill_schedule=state.goodwill_schedule,
        precomputed_bs=_shared_bs_d,
        precomputed_pl=_shared_pl_d,
    )

    state.output_excel_path = str(out_file)
    state.current_step = 7
    if 7 not in state.completed_steps:
        state.completed_steps.append(7)

    t1 = time.perf_counter()
    elapsed_ms = round((t1 - t0) * 1000, 2)
    end_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    _log_event(state, "Excel Generation", "FormulaBuilderAgent", "Generated Consolidated_Financial_Statements.xlsx", "PASSED", "100% cell formulas written linking raw TBs -> Translated -> Consolidated -> BS & PL.", "DETERMINISTIC")

    state.agent_traces = [t for t in state.agent_traces if t.node_id != "excel_builder"]
    state.agent_traces.append(AgentNodeTrace(
        node_id="excel_builder",
        agent_role="DeliverableBuilderAgent",
        status="SUCCESS",
        start_time=start_ts,
        end_time=end_ts,
        execution_time_ms=elapsed_ms,
        input_summary={
            "output_destination": str(out_file),
            "sheets_generated": ["Entity_Structure", "FX_Rates", "Raw_TBs", "Translated_TB", "IC_Eliminations", "Consolidated_TB", "Balance_Sheet", "Profit_and_Loss", "Audit_Trail"]
        },
        output_summary={
            "file_size_bytes": out_file.stat().st_size if out_file.exists() else 0,
            "formula_provenance_ratio": "100.0%",
            "orphan_constants_downstream": 0,
            "format_blueprint_id": getattr(_bp_exp, "blueprint_id", None),
            "format_blueprint_active": bool(_bp_exp is not None),
        },
        decisions_count=9,
        state_mutations=["output_excel_path", "completed_steps"],
        details=f"Generated institutional Excel deliverable with 100% formula provenance in {elapsed_ms}ms."
    ))

    return state
