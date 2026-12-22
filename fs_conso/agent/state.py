"""LangGraph state schema for consolidation pipeline with deep agent tracing."""

from typing import Annotated, Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from fs_conso.core.aggregator import ConsolidatedTrialBalance
from fs_conso.core.elimination_engine import EliminationResult
from fs_conso.core.mapper import MappingDecision
from fs_conso.core.translator import TranslatedTrialBalance
from fs_conso.core.validator import ValidationResult
from fs_conso.models.coa import ChartOfAccounts
from fs_conso.models.goodwill import GoodwillSchedule
from fs_conso.models.journal_entry import ConsolidationVersionSnapshot, JournalEntry
from fs_conso.models.statement_format import StatementFormatBlueprint
from fs_conso.models.trial_balance import RawTrialBalance, StandardizedTrialBalance


class AgentNodeTrace(BaseModel):
    """Deep execution telemetry captured for a LangGraph agent node run."""
    node_id: str
    agent_role: str
    status: str = "SUCCESS"  # "SUCCESS", "BLOCKED", "FAILED", "WARNING"
    start_time: str
    end_time: str
    execution_time_ms: float
    input_summary: Dict[str, Any] = Field(default_factory=dict)
    output_summary: Dict[str, Any] = Field(default_factory=dict)
    decisions_count: int = 0
    token_usage: Dict[str, int] = Field(default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    ai_calls: List[Dict[str, Any]] = Field(default_factory=list)
    state_mutations: List[str] = Field(default_factory=list)
    details: Optional[str] = None


class RunComment(BaseModel):
    """Append-only review or auditor sign-off comment attached to a consolidation run."""
    id: str
    author: str = "Auditor"
    message: str
    created_at: str
    context: Literal["AUDIT", "AUDIT_LOCK", "CASH_FLOW", "SOCIE"] = "AUDIT"


class ConsolidationState(BaseModel):
    """Execution state passed through the LangGraph consolidation graph."""
    # Active workspace context
    company_id: str = "company-p"
    period: str = "31-Mar-2024"
    uploaded_ic_pairs: List[Any] = Field(default_factory=list)
    ic_hitl_overrides: Dict[str, str] = Field(default_factory=dict)
    hitl_pending_reviews: List[Dict[str, Any]] = Field(default_factory=list)
    missing_prerequisites: List[str] = Field(default_factory=list)

    # Pipeline data
    coa_snapshot: Optional[ChartOfAccounts] = None
    format_blueprint_snapshot: Optional[StatementFormatBlueprint] = None
    rollup_total_placement: Optional[str] = None
    raw_tbs: List[RawTrialBalance] = Field(default_factory=list)
    validation_results: List[ValidationResult] = Field(default_factory=list)
    standardized_tbs: List[StandardizedTrialBalance] = Field(default_factory=list)
    mapping_decisions: List[MappingDecision] = Field(default_factory=list)
    translated_tbs: List[TranslatedTrialBalance] = Field(default_factory=list)
    elimination_result: Optional[EliminationResult] = None
    goodwill_schedule: Optional[GoodwillSchedule] = None
    consolidated_tb: Optional[ConsolidatedTrialBalance] = None
    financial_statements: Dict[str, Any] = Field(default_factory=dict)
    note_disclosures: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    custom_disclosures: List[Dict[str, Any]] = Field(default_factory=list)
    unified_note_sequence: List[Dict[str, Any]] = Field(default_factory=list)
    unified_sequence_initialized: bool = False
    cash_flow_statement: Dict[str, Any] = Field(default_factory=dict)
    equity_changes_statement: Dict[str, Any] = Field(default_factory=dict)
    step7_prior_run_id: Optional[str] = None
    step7_baseline_explicit_none: bool = False
    non_tb_workbooks: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    output_excel_path: Optional[str] = None

    # Step 6B Audit Journal Entries & Pre-Audit / Post-Audit Version Control (additive only)
    journal_entries: List[JournalEntry] = Field(default_factory=list)
    audit_versions: Dict[str, ConsolidationVersionSnapshot] = Field(default_factory=dict)
    active_audit_version: int = 0  # 0 = Pre-Audit, 1+ = Post-Audit v1.0, v2.0...
    current_draft_version: Optional[int] = None

    # Stepper and gating state
    current_step: int = 1  # 1: Ingestion, 2: Mapping, 3: Translation, 4: Eliminations, 5: Goodwill, 6: Consolidation, 7: Statements
    completed_steps: List[int] = Field(default_factory=list)
    is_blocked: bool = False
    is_finalized: bool = False
    is_audit_locked: bool = False
    audit_locked_by: Optional[str] = None
    audit_locked_at: Optional[str] = None
    audit_lock_comment: Optional[str] = None
    audit_comments: List[RunComment] = Field(default_factory=list)
    proceed_despite_exceptions: bool = False
    denomination: str = "units"
    denomination_factor: float = 1.0
    ai_mapping_error: Optional[str] = None
    error_message: Optional[str] = None
    current_stage: Optional[str] = None
    current_node: Optional[str] = None
    halted_node: Optional[str] = None
    halted_stage: Optional[str] = None
    remediation_items: List[str] = Field(default_factory=list)
    token_usage: Dict[str, int] = Field(default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})

    # Telemetry & model tracking
    active_model: Optional[str] = None
    teacher_score: float = 0.0
    teacher_evaluation: Dict[str, Any] = Field(default_factory=dict)
    audit_trail: List[Dict[str, Any]] = Field(default_factory=list)
    agent_traces: List[AgentNodeTrace] = Field(default_factory=list)
