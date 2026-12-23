"""Dynamic Step Registry and AI Model Cost Accounting Engine.

Provides an extensible, generalized registry for consolidation pipeline steps (1..N),
dynamic completion checks, step title resolution, and model-specific token cost estimation.
"""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class PipelineStep(BaseModel):
    """Specification of an individual consolidation pipeline step."""
    step_number: int
    step_id: str
    name: str
    description: str
    node_id: str
    agent_role: str
    is_terminal: bool = False
    requires_ai: bool = False
    supports_format_preview: bool = False


# Canonical Pipeline Step Registry (Extensible to 8, 9, 10...)
PIPELINE_STEPS: List[PipelineStep] = [
    PipelineStep(
        step_number=1,
        step_id="ingestion",
        name="Ingestion",
        description="Raw Trial Balance Ingestion & Perimeter Verification",
        node_id="validator",
        agent_role="TBValidatorAgent",
        requires_ai=False,
    ),
    PipelineStep(
        step_number=2,
        step_id="mapping",
        name="Mapping",
        description="Chart of Accounts Standardization & AI Mapping",
        node_id="mapper",
        agent_role="COAMappingAgent",
        requires_ai=True,
    ),
    PipelineStep(
        step_number=3,
        step_id="translation",
        name="Translation",
        description="Multi-Currency FX Translation & Ind AS 21 FCTR",
        node_id="translator",
        agent_role="IndAS21FXTranslatorAgent",
        requires_ai=False,
    ),
    PipelineStep(
        step_number=4,
        step_id="eliminations",
        name="Eliminations",
        description="Intercompany Balance Matching & Tolerance Eliminations",
        node_id="elimination",
        agent_role="IntercompanyMatchingAgent",
        requires_ai=False,
    ),
    PipelineStep(
        step_number=5,
        step_id="goodwill",
        name="Adjustments",
        description="Goodwill on Consolidation & Acquisition Accounting",
        node_id="goodwill",
        agent_role="GoodwillEngineAgent",
        requires_ai=True,
    ),
    PipelineStep(
        step_number=6,
        step_id="consolidation",
        name="Consolidation",
        description="Consolidated Trial Balance Matrix Compilation",
        node_id="aggregator",
        agent_role="ConsolidationAggregatorAgent",
        requires_ai=False,
    ),
    PipelineStep(
        step_number=7,
        step_id="statements",
        name="Reporting",
        description="IND AS Financial Statements & 100% Formula Workbook",
        node_id="excel_builder",
        agent_role="DeliverableBuilderAgent",
        is_terminal=True,
        requires_ai=False,
        supports_format_preview=True,
    ),
]

# AI Model Pricing Matrix (Price in USD per 1,000,000 tokens)
MODEL_PRICING: Dict[str, Dict[str, float]] = {
    "gemini-1.5-flash": {"prompt_per_m": 0.075, "completion_per_m": 0.30},
    "gemini-1.5-pro": {"prompt_per_m": 1.25, "completion_per_m": 5.00},
    "gemini-2.0-flash": {"prompt_per_m": 0.10, "completion_per_m": 0.40},
    "gemini-2.5-flash": {"prompt_per_m": 0.10, "completion_per_m": 0.40},
    "gemini-3.8-flash": {"prompt_per_m": 0.10, "completion_per_m": 0.40},
    "default": {"prompt_per_m": 0.075, "completion_per_m": 0.30},
}

# Standard USD to INR Conversion Rate for tentative institutional billing
USD_TO_INR_RATE: float = 86.50


class StepRegistry:
    """Manages pipeline steps, dynamic bounds, and telemetry cost calculations."""

    @classmethod
    def get_all_steps(cls) -> List[PipelineStep]:
        """Returns all registered pipeline steps ordered by step_number."""
        return sorted(PIPELINE_STEPS, key=lambda s: s.step_number)

    @classmethod
    def get_total_steps(cls) -> int:
        """Returns the total number of registered steps in the pipeline."""
        return len(PIPELINE_STEPS)

    @classmethod
    def get_step_by_number(cls, step_num: int) -> Optional[PipelineStep]:
        """Looks up a step definition by its 1-indexed number."""
        for s in PIPELINE_STEPS:
            if s.step_number == step_num:
                return s
        return None

    @classmethod
    def get_step(cls, step_identifier: Any) -> Optional[PipelineStep]:
        """Looks up a step definition by step number or slug ID."""
        if isinstance(step_identifier, int):
            return cls.get_step_by_number(step_identifier)
        return cls.get_step_by_id(str(step_identifier))

    @classmethod
    def register_step(cls, step: PipelineStep) -> None:
        """Registers or replaces a pipeline step dynamically."""
        for idx, s in enumerate(PIPELINE_STEPS):
            if s.step_number == step.step_number or s.step_id == step.step_id:
                PIPELINE_STEPS[idx] = step
                return
        PIPELINE_STEPS.append(step)


    @classmethod
    def get_step_by_id(cls, step_id: str) -> Optional[PipelineStep]:
        """Looks up a step definition by its slug ID."""
        for s in PIPELINE_STEPS:
            if s.step_id.lower() == str(step_id).lower():
                return s
        return None

    @classmethod
    def get_terminal_step(cls) -> PipelineStep:
        """Returns the final/terminal step of the pipeline."""
        terminal = [s for s in PIPELINE_STEPS if s.is_terminal]
        if terminal:
            return terminal[-1]
        return PIPELINE_STEPS[-1]

    @classmethod
    def is_pipeline_complete(cls, completed_steps: List[int]) -> bool:
        """Determines if all registered steps have been successfully completed."""
        req_numbers = {s.step_number for s in PIPELINE_STEPS}
        return req_numbers.issubset(set(completed_steps or []))

    @classmethod
    def get_step_title(cls, step_num: int) -> str:
        """Resolves standard title for step number, gracefully falling back."""
        st = cls.get_step_by_number(step_num)
        return st.name if st else f"Step {step_num}"

    @classmethod
    def get_steps_metadata(cls) -> List[Dict[str, Any]]:
        """Returns serialized step metadata for web consumers."""
        return [
            {
                "step_number": s.step_number,
                "step_id": s.step_id,
                "name": s.name,
                "description": s.description,
                "node_id": s.node_id,
                "agent_role": s.agent_role,
                "is_terminal": s.is_terminal,
                "requires_ai": s.requires_ai,
            }
            for s in cls.get_all_steps()
        ]

    @classmethod
    def calculate_cost(
        cls,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        model_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """Calculates tentative cost in USD and INR for prompt and completion tokens."""
        clean_name = (model_name or "default").lower().strip()
        matched_pricing = None
        for key, p in MODEL_PRICING.items():
            if key in clean_name:
                matched_pricing = p
                break
        if not matched_pricing:
            matched_pricing = MODEL_PRICING["default"]

        cost_prompt_usd = (prompt_tokens / 1_000_000.0) * matched_pricing["prompt_per_m"]
        cost_comp_usd = (completion_tokens / 1_000_000.0) * matched_pricing["completion_per_m"]
        total_cost_usd = cost_prompt_usd + cost_comp_usd
        total_cost_inr = total_cost_usd * USD_TO_INR_RATE

        return {
            "model": model_name or "gemini-1.5-flash",
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "cost_usd": round(total_cost_usd, 6),
            "cost_inr": round(total_cost_inr, 4),
            "cost_usd_formatted": f"${total_cost_usd:.5f}" if total_cost_usd > 0 else "$0.00",
            "cost_inr_formatted": f"₹{total_cost_inr:.4f}" if total_cost_inr > 0 else "₹0.00",
        }


step_registry = StepRegistry()
