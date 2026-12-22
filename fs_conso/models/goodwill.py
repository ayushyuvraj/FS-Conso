"""Domain models for Step 5: Goodwill & Acquisition Accounting Schedule."""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class TargetMappingEntry(BaseModel):
    """Consolidated TB / Group COA target mapping metadata for a Step 5/3 concept."""
    code: str
    name: str
    classification: str = "Equity"
    statement_type: str = "BS"
    is_custom_new_line: bool = False
    resolution_method: str = "DETERMINISTIC"  # DETERMINISTIC | AI_AGENT | SYNTHETIC
    confidence: float = 1.0
    reasoning: str = ""
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    needs_review: bool = False
    approved: bool = False
    user_overridden: bool = False
    from_prior_run: bool = False


class GoodwillAdjustmentItem(BaseModel):
    """Dynamic adjustment line item (e.g. Fair value adjustment, PPA, deferred tax)."""
    id: str = Field(..., description="Unique client-side ID for the adjustment row")
    name: str = Field("Fair Value Adjustment", description="Display name / particulars for this adjustment")
    amounts_by_entity: Dict[str, float] = Field(default_factory=dict, description="Amount keyed by entity_code")
    remarks: str = Field("", description="Recordkeeping remarks for this adjustment row")
    target_l0_code: Optional[str] = Field(None, description="Replicated Consolidated TB target code for adjustment rows")
    target_l0_name: Optional[str] = Field(None, description="Replicated Consolidated TB target description")


class GoodwillEntityData(BaseModel):
    """Goodwill calculation data and accounting inputs for a single entity (parent or subsidiary)."""
    entity_code: str = Field(..., description="Entity code (e.g., Company_P, Sub_1)")
    entity_name: str = Field("", description="Entity display name")
    is_parent: bool = Field(False, description="Whether this entity is the parent company")
    currency: str = Field("INR", description="Functional currency")

    # Row 1: Share Capital
    share_capital_l0_code: Optional[str] = Field(None, description="Selected Level 0 account code")
    share_capital_l0_name: Optional[str] = Field(None, description="Selected Level 0 account name")
    share_capital_amount: float = Field(0.0, description="Sum of mapped TB balances in reporting currency")
    share_capital_from_prior_run: bool = Field(False, description="True if Share Capital L0 was auto-populated from a prior run")

    # Row 3: Retained earnings and addition
    retained_earnings_l0_code: Optional[str] = Field(None, description="Level 0 code for Pre-Acquisition Retained Earnings")
    retained_earnings_l0_name: Optional[str] = Field(None, description="Level 0 account name for Pre-Acquisition Retained Earnings")
    retained_earnings_amount: float = Field(0.0, description="Manual retained earnings at acquisition input")
    retained_earnings_remarks: str = Field("", description="Remarks for retained earnings")
    retained_earnings_from_prior_run: bool = Field(False, description="True if Retained Earnings L0 was auto-populated from a prior run")

    # Ownership & NCI split
    holding_percentage: float = Field(1.0, description="Parent ownership share (0.0 to 1.0)")
    nci_percentage: float = Field(0.0, description="Non-Controlling Interest share (1.0 - holding_percentage)")

    # Row 4: Net asset acquisition (Row 1 + sum(Row 2 adjustments) + Row 3)
    net_assets_at_acquisition: float = Field(0.0, description="Calculated net assets at acquisition")
    nci_equity_amount: float = Field(0.0, description="NCI Share of Net Assets at acquisition")

    # Row 5: Investment by company
    investment_account_code: Optional[str] = Field(None, description="Account code representing investment in this entity")
    investment_account_name: Optional[str] = Field(None, description="Description of investment account")
    investment_row_key: Optional[str] = Field(None, description="Unique row identifier in Parent TB (idx::code::local_code)")
    investment_local_code: Optional[str] = Field(None, description="Parent local GL code for the investment row")
    investment_local_description: Optional[str] = Field(None, description="Parent local GL description for the investment row")
    investment_amount: float = Field(0.0, description="Investment amount in reporting currency")
    investment_match_method: str = Field("MANUAL", description="'DETERMINISTIC', 'AI_INFERRED', 'HITL', 'MANUAL'")
    investment_confidence: float = Field(1.0, description="Matching confidence score (0.0 to 1.0)")
    investment_remarks: str = Field("", description="Remarks for investment line")
    needs_hitl: bool = Field(False, description="Flagged for user review when auto-matching confidence is low")
    investment_from_prior_run: bool = Field(False, description="True if investment GL selection was auto-populated from a prior run")

    # Row 6: Goodwill (positive difference)
    goodwill_amount: float = Field(0.0, description="Goodwill amount (Investment - Net Assets > 0)")

    # Row 7: Reserves (Capital Reserve / negative difference)
    capital_reserve_amount: float = Field(0.0, description="Capital Reserve amount (Net Assets - Investment > 0)")


class GoodwillSchedule(BaseModel):
    """Complete multi-entity Goodwill calculation matrix for Step 5."""
    company_id: str
    period: str
    reporting_currency: str = "INR"
    parent_entity_code: str = "Parent"
    entities: List[str] = Field(default_factory=list, description="Ordered list of entity codes: [Parent, Sub1, Sub2, ...]")
    adjustments: List[GoodwillAdjustmentItem] = Field(default_factory=list, description="Dynamic adjustment rows (up to 100)")
    data_by_entity: Dict[str, GoodwillEntityData] = Field(default_factory=dict, description="Entity data keyed by entity_code")
    is_completed: bool = Field(False, description="Whether Step 5 has been confirmed and verified")
    total_goodwill: float = Field(0.0, description="Group aggregate Goodwill")
    total_capital_reserve: float = Field(0.0, description="Group aggregate Capital Reserve")
    total_nci_equity: float = Field(0.0, description="Group aggregate NCI Pre-Acquisition Equity")
    goodwill_l0_code: str = Field("A110301", description="Resolved Group COA code for Goodwill")
    goodwill_l0_name: str = Field("Goodwill on Consolidation", description="Resolved Group COA name for Goodwill")
    goodwill_l0_is_synthetic: bool = Field(False, description="True if Goodwill line was synthesized")
    goodwill_resolution_method: str = Field("DETERMINISTIC", description="DETERMINISTIC, AI_AGENT, or SYNTHETIC")
    capital_reserve_l0_code: str = Field("E210103", description="Resolved Group COA code for Capital Reserve")
    capital_reserve_l0_name: str = Field("Capital Reserve on Consolidation", description="Resolved Group COA name for Capital Reserve")
    capital_reserve_l0_is_synthetic: bool = Field(False, description="True if Capital Reserve line was synthesized")
    capital_reserve_resolution_method: str = Field("DETERMINISTIC", description="DETERMINISTIC, AI_AGENT, or SYNTHETIC")
    retained_earnings_l0_code: str = Field("E210102", description="Resolved Group COA code for Pre-Acquisition Retained Earnings")
    retained_earnings_l0_name: str = Field("Pre-Acquisition Retained Earnings", description="Resolved Group COA name for Pre-Acquisition Retained Earnings")
    retained_earnings_l0_is_synthetic: bool = Field(False, description="True if Retained Earnings line was synthesized")
    retained_earnings_resolution_method: str = Field("DETERMINISTIC", description="DETERMINISTIC, AI_AGENT, or SYNTHETIC")
    adjustment_l0_code: str = Field("A119902", description="Resolved Group COA / new line code for Fair Value & PPA Adjustments")
    adjustment_l0_name: str = Field("Fair Value & PPA Adjustments", description="Resolved description for Fair Value & PPA Adjustments")
    adjustment_l0_is_synthetic: bool = Field(True, description="True if Adjustment line was synthesized")
    adjustment_resolution_method: str = Field("SYNTHETIC", description="DETERMINISTIC, AI_AGENT, or SYNTHETIC")
    nci_equity_l0_code: str = Field("E210301", description="Resolved Group COA code for NCI Equity")
    nci_equity_l0_name: str = Field("Non-Controlling Interests (NCI)", description="Resolved Group COA name for NCI Equity")
    nci_equity_l0_is_synthetic: bool = Field(False, description="True if NCI Equity line was synthesized")
    nci_equity_resolution_method: str = Field("DETERMINISTIC", description="DETERMINISTIC, AI_AGENT, or SYNTHETIC")
    fctr_l0_code: str = Field("O620102", description="Resolved Group COA code for FCTR")
    fctr_l0_name: str = Field("Foreign Currency Translation Reserve (FCTR)", description="Resolved Group COA name for FCTR")
    fctr_l0_is_synthetic: bool = Field(False, description="True if FCTR line was synthesized")
    fctr_resolution_method: str = Field("DETERMINISTIC", description="DETERMINISTIC, AI_AGENT, or SYNTHETIC")
    target_mappings: Dict[str, TargetMappingEntry] = Field(
        default_factory=dict,
        description="Per-concept Consolidated TB target mappings with confidence, HITL approval, and custom line edits",
    )
