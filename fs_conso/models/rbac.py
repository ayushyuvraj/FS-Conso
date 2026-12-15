"""Pydantic v2 data models for Enterprise Role-Based Access Control (RBAC)."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


PermissionCategory = Literal["PAGE", "STEP", "FACILITY", "SETTINGS"]


class PermissionNode(BaseModel):
    """Recursive node in the hierarchical Page -> Step -> Facility permission tree."""
    key: str
    label: str
    description: str = ""
    category: PermissionCategory = "FACILITY"
    parent_key: Optional[str] = None
    children: List["PermissionNode"] = Field(default_factory=list)


PermissionNode.model_rebuild()


class CompanyPersona(BaseModel):
    """A named permission profile scoped to a specific company workspace."""
    persona_id: str
    company_id: str
    name: str
    description: str = ""
    preset_id: Optional[str] = None
    permissions: Dict[str, bool] = Field(default_factory=dict)
    created_by: str = "system"
    created_at: str = ""
    updated_at: str = ""

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Persona name is required.")
        if len(cleaned) > 80:
            raise ValueError("Persona name must be 80 characters or fewer.")
        return cleaned


class UserCompanyBinding(BaseModel):
    """Maps a user account to a specific Company + Persona pair."""
    company_id: str
    persona_id: str


class UserAccount(BaseModel):
    """Authenticated user record persisted in inputs/_rbac/users.json."""
    user_id: str
    username: str
    email: str = ""
    display_name: str
    password_hash: str = Field(repr=False)
    is_master_controller: bool = False
    is_active: bool = True
    assignments: List[UserCompanyBinding] = Field(default_factory=list)
    avatar_updated_at: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""
    last_login_at: Optional[str] = None

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        cleaned = (v or "").strip().lower()
        if not cleaned or len(cleaned) < 2 or len(cleaned) > 64:
            raise ValueError("Username must be between 2 and 64 characters.")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned or len(cleaned) > 80:
            raise ValueError("Display name must be between 1 and 80 characters.")
        return cleaned


class AuthSessionRecord(BaseModel):
    """Server-side session record bound to an HttpOnly signed cookie."""
    session_id: str
    user_id: str
    csrf_token: str
    created_at: str
    expires_at: str
    preview_company_id: Optional[str] = None
    preview_persona_id: Optional[str] = None


class RBACAuditEvent(BaseModel):
    """Immutable security & RBAC governance audit entry."""
    event_id: str
    timestamp: str
    actor_user_id: str
    actor_username: str
    action: str
    target: str = ""
    company_id: Optional[str] = None
    details: str = ""


class AuthContext(BaseModel):
    """Resolved request-scoped authorization context."""
    user_id: str
    username: str
    email: str = ""
    display_name: str
    is_master_controller: bool = False
    is_preview_active: bool = False
    session_id: str
    csrf_token: str
    active_company_id: Optional[str] = None
    active_persona_id: Optional[str] = None
    active_persona_name: str = "Product Controller (CFO)"
    allowed_company_ids: List[str] = Field(default_factory=list)
    assignments: List[UserCompanyBinding] = Field(default_factory=list)
    avatar_updated_at: Optional[str] = None
    effective_permissions: Dict[str, bool] = Field(default_factory=dict)
