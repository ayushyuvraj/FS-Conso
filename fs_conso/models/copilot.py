"""Strict Pydantic v2 schemas for the purely additive Ambient AI Copilot layer."""

from __future__ import annotations

import re
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FORMULA_DANGEROUS_PREFIXES = ("=", "+", "@", "\t", "\r")


def strip_control_chars(value: Optional[str], max_len: int = 500) -> str:
    """Removes ASCII control characters, normalizes whitespace, and caps length."""
    if value is None:
        return ""
    cleaned = _CONTROL_CHAR_RE.sub("", str(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def neutralize_formula_text(value: str) -> str:
    """Neutralizes spreadsheet formula prefixes in exported/rendered text while preserving negative numbers."""
    text = strip_control_chars(value, max_len=1200)
    if not text:
        return text
    if text[0] in _FORMULA_DANGEROUS_PREFIXES:
        return "'" + text
    if text.startswith("-") and len(text) > 1 and not (text[1].isdigit() or text[1] in (" ", "₹", "$", "€", "£")):
        return "'" + text
    return text


CopilotScreen = Literal["DASHBOARDS", "COMPANIES", "PIPELINE", "AUDIT", "MULTI_PERIOD"]
CopilotRecentEvent = Literal[
    "nav_switch",
    "step_switch",
    "tab_switch",
    "entity_switch",
    "denomination_change",
    "audit_version_change",
    "pipeline_running",
    "pipeline_settled",
    "settings_saved",
    "manual_refresh",
    "drawer_closed",
    "dwell_nudge",
    "hitl_dismissed",
]
CopilotDeltaKind = Literal[
    "denomination_changed",
    "blocker_cleared",
    "step_unlocked",
    "je_posted",
    "audit_version_changed",
    "pipeline_settled",
    "hitl_dismissed",
    "dwell_nudge",
    "subtab_oscillation",
]
CopilotDetailLevel = Literal["concise", "guided"]
CopilotStakeholderLens = Literal["unified"]
CopilotActionType = Literal[
    "NAVIGATE_STEP",
    "NAVIGATE_NAV",
    "OPEN_HITL",
    "SWITCH_STEP6_TAB",
    "SWITCH_STMT_TAB",
    "OPEN_SETTINGS",
]
CopilotAIStatus = Literal["READY", "PENDING", "CACHED", "OFFLINE", "RUNNING", "DISABLED"]
CopilotSeverity = Literal["nominal", "attention", "blocker"]
CopilotProvenanceBadge = Literal["Verified Figures", "AI + Verified Figures", "Verified State"]


class CopilotSettings(BaseModel):
    """Persistent user preferences for the Ambient AI Copilot (zero secrets stored here)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    detail_level: CopilotDetailLevel = "guided"
    client_safe_mode: bool = False
    auto_client_safe: bool = True


class CopilotSettingsUpdate(BaseModel):
    """Validated settings update payload."""

    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    detail_level: Optional[CopilotDetailLevel] = None
    client_safe_mode: Optional[bool] = None
    auto_client_safe: Optional[bool] = None


class CopilotStateDelta(BaseModel):
    """Deterministic client-observed delta between consecutive UI snapshots."""

    model_config = ConfigDict(extra="forbid")

    kind: CopilotDeltaKind
    summary: str = Field(min_length=1, max_length=140)

    @field_validator("summary", mode="before")
    @classmethod
    def _clean_summary(cls, v):
        cleaned = strip_control_chars(v, max_len=140)
        if not cleaned:
            raise ValueError("Delta summary cannot be empty.")
        if cleaned[0] in _FORMULA_DANGEROUS_PREFIXES:
            raise ValueError("Delta summary cannot start with a formula prefix.")
        return cleaned


class CopilotSessionMove(BaseModel):
    """Bounded semantic transition in the user's recent session arc."""

    model_config = ConfigDict(extra="forbid")

    from_location: str = Field(min_length=1, max_length=64)
    to_location: str = Field(min_length=1, max_length=64)
    seconds_ago: int = Field(ge=0, le=86400)
    summary: str = Field(min_length=1, max_length=100)

    @field_validator("from_location", "to_location", "summary", mode="before")
    @classmethod
    def _clean_move_fields(cls, v):
        cleaned = strip_control_chars(v, max_len=100)
        if not cleaned:
            raise ValueError("Session move field cannot be empty.")
        if cleaned[0] in _FORMULA_DANGEROUS_PREFIXES:
            raise ValueError("Session move field cannot start with a formula prefix.")
        return cleaned


class CopilotConversationTurn(BaseModel):
    """Single validated turn inside the active Q&A conversation thread."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=700)

    @field_validator("text", mode="before")
    @classmethod
    def _clean_turn_text(cls, v):
        raw = _CONTROL_CHAR_RE.sub("", str(v or "")).strip()
        if not raw:
            raise ValueError("Conversation turn cannot be blank.")
        if len(raw) > 700:
            raw = raw[:700].rstrip()
        return raw

    def model_post_init(self, __context) -> None:
        if self.role == "user" and self.text and self.text[0] in _FORMULA_DANGEROUS_PREFIXES:
            raise ValueError("User turn cannot start with a formula prefix (=, +, @).")


class CopilotContextRequest(BaseModel):
    """Read-only context snapshot observed from the active UI screen."""

    model_config = ConfigDict(extra="forbid")

    screen: CopilotScreen = "DASHBOARDS"
    step: Optional[int] = Field(default=None, ge=1, le=50)
    subtab: Optional[str] = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.\-]*$")
    run_id: Optional[str] = Field(default=None, max_length=120, pattern=r"^[A-Za-z0-9_.\-]*$")
    company_id: Optional[str] = Field(default=None, max_length=120, pattern=r"^[A-Za-z0-9_.\-]*$")
    active_entity: Optional[str] = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.\- ]*$")
    audit_version: Optional[int] = Field(default=None, ge=0, le=999)
    entity_scope: str = Field(default="ALL", max_length=64, pattern=r"^[A-Za-z0-9_.\- ]*$")
    is_format_preview: bool = False
    launcher_active: bool = False
    client_safe_mode: bool = False
    denomination: str = Field(default="units", max_length=32, pattern=r"^[A-Za-z0-9_.\- ]+$")
    recent_event: Optional[CopilotRecentEvent] = None
    stakeholder_lens: CopilotStakeholderLens = "unified"
    state_delta: Optional[CopilotStateDelta] = None
    session_arc: List[CopilotSessionMove] = Field(default_factory=list, max_length=5)

    @field_validator("subtab", "run_id", "company_id", "active_entity", "entity_scope", "denomination", mode="before")
    @classmethod
    def _clean_identifiers(cls, v):
        if v is None:
            return v
        cleaned = strip_control_chars(str(v), max_len=120)
        return cleaned or None


class CopilotQuickAction(BaseModel):
    """Strict allowlisted navigation/inspection action rendered in the whisper or sheet."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=64)
    action_type: CopilotActionType
    target: str = Field(min_length=1, max_length=64)


class CopilotResponse(BaseModel):
    """Response emitted by /api/copilot/observe and /api/copilot/narrate."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    ai_status: CopilotAIStatus
    severity: CopilotSeverity
    context_signature: str
    location_label: str
    strip_text: str = ""
    ticker_text: str
    headline: str
    bullets: List[str] = Field(default_factory=list)
    provenance_badge: CopilotProvenanceBadge
    cross_screen_note: Optional[str] = None
    quick_actions: List[CopilotQuickAction] = Field(default_factory=list)
    suggested_prompts: List[str] = Field(default_factory=list)
    model: Optional[str] = None
    effective_client_safe: bool = False
    detail_level: CopilotDetailLevel = "guided"
    active_company_id: Optional[str] = None
    active_run_id: Optional[str] = None
    is_running: bool = False


class CopilotAskRequest(BaseModel):
    """Scoped multi-turn contextual Q&A request grounded strictly in current screen + run state."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    context: CopilotContextRequest
    history: List[CopilotConversationTurn] = Field(default_factory=list, max_length=6)

    @field_validator("question", mode="before")
    @classmethod
    def _validate_question(cls, v):
        if v is None:
            raise ValueError("Question is required.")
        raw = _CONTROL_CHAR_RE.sub("", str(v)).strip()
        if not raw:
            raise ValueError("Question cannot be blank.")
        if raw[0] in _FORMULA_DANGEROUS_PREFIXES:
            raise ValueError("Question cannot start with a formula or control prefix (=, +, @).")
        if len(raw) > 500:
            raw = raw[:500].rstrip()
        return raw


class CopilotAskResponse(BaseModel):
    """Grounded Q&A answer returned to the Liquid Glass Companion Sheet."""

    model_config = ConfigDict(extra="forbid")

    ai_status: CopilotAIStatus
    context_signature: str
    answer: str
    cited_facts: List[str] = Field(default_factory=list)
    provenance_badge: CopilotProvenanceBadge
    model: Optional[str] = None
    effective_client_safe: bool = False
