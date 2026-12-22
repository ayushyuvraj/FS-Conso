"""Multi-Company workspace and profile domain models."""

from datetime import datetime
from enum import Enum
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from fs_conso.models.coa import ChartOfAccounts
from fs_conso.models.entity import EntityHierarchy
from fs_conso.models.fx import FXRateTable
from fs_conso.models.statement_format import StatementFormatBlueprint


def normalize_mapping_description(desc: str) -> str:
    """Normalizes an account description for deterministic cross-run lookup."""
    s = (desc or "").strip().lower()
    s = s.replace("&", " and ")
    return re.sub(r"\s+", " ", s).strip()


def resolve_user_mapping_entry(
    entries: List[Dict[str, str]],
    entity_code: str,
    local_code: str,
    local_description: str = "",
    group_coa: Optional[ChartOfAccounts] = None,
) -> Optional[Dict[str, str]]:
    """Resolves a prior user-approved mapping with description-guard and changed-code fallback."""
    if not entries:
        return None
    ent_up = (entity_code or "").strip().upper()
    loc = (local_code or "").strip()
    in_norm = normalize_mapping_description(local_description)

    def _is_valid_l0(grp_code: str) -> bool:
        if not grp_code:
            return False
        if group_coa and getattr(group_coa, "items", None):
            it = group_coa.get_item(grp_code)
            return bool(it and it.is_level_0)
        return True

    # 1. Exact (entity, local_code) match guarded by normalized_description
    code_matches = [
        m for m in entries
        if isinstance(m, dict)
        and (m.get("entity") or "").strip().upper() == ent_up
        and (m.get("local_code") or "").strip() == loc
    ]
    if code_matches:
        m = code_matches[-1]
        stored_norm = (m.get("normalized_description") or normalize_mapping_description(m.get("local_description", ""))).strip()
        if stored_norm and in_norm and stored_norm != in_norm:
            return None
        grp = (m.get("group_code") or "").strip()
        if _is_valid_l0(grp):
            return dict(m)
        return None

    if not in_norm:
        return None

    # 2. Changed-code fallback within same entity on exact normalized description
    ent_desc_matches = [
        m for m in entries
        if isinstance(m, dict)
        and (m.get("entity") or "").strip().upper() == ent_up
        and (m.get("normalized_description") or normalize_mapping_description(m.get("local_description", ""))).strip() == in_norm
        and _is_valid_l0((m.get("group_code") or "").strip())
    ]
    if ent_desc_matches:
        unique_grps = {(m.get("group_code") or "").strip() for m in ent_desc_matches}
        if len(unique_grps) == 1:
            return dict(ent_desc_matches[-1])

    # 3. Unambiguous company-wide normalized description fallback
    comp_desc_matches = [
        m for m in entries
        if isinstance(m, dict)
        and (m.get("normalized_description") or normalize_mapping_description(m.get("local_description", ""))).strip() == in_norm
        and _is_valid_l0((m.get("group_code") or "").strip())
    ]
    if comp_desc_matches:
        unique_grps = {(m.get("group_code") or "").strip() for m in comp_desc_matches}
        if len(unique_grps) == 1:
            return dict(comp_desc_matches[-1])

    return None


class PeriodStatus(str, Enum):
    OPEN = "OPEN"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    LOCKED = "LOCKED"


class CompanyProfile(BaseModel):
    """Encapsulates a client company/group workspace (e.g. Company P, Company X, Company Y).

    Maintains isolated master data:
    - Group Chart of Accounts (COA)
    - Entity Hierarchy & Ownership tree (1 to 1,000 entities)
    - Date-effective FX rate tables (keyed by period/date, e.g. "31-Mar-2024", "31-May-2026")
    - Approved historical account mappings memory (learning cache)
    - Active period configurations
    """
    company_id: str = Field(..., description="Unique slug/ID for workspace (e.g., 'acme-corp')")
    company_code: str = Field("", description="Normalized company code (e.g., 'ACME')")
    company_name: str = Field(..., description="Display name of enterprise/group")
    reporting_currency: str = Field("INR", description="Group reporting currency")
    current_period: Optional[str] = Field(None, description="Optional active reporting period")
    number_of_subsidiaries: int = Field(0, ge=0, description="Declared count of subsidiaries")
    website_domain: Optional[str] = Field(None, description="Optional official company domain for logo lookup")
    logo_filename: Optional[str] = Field(None, description="Stored company logo filename (e.g., 'logo.png')")
    logo_source: Optional[str] = Field(None, description="Origin of stored logo ('upload' | 'online')")
    logo_updated_at: Optional[str] = Field(None, description="Timestamp when company logo was last updated")
    coa_filename: Optional[str] = Field(None, description="Uploaded base Chart of Accounts filename")
    coa_uploaded_at: Optional[str] = Field(None, description="Timestamp when base COA was uploaded")
    coa_extraction_method: Optional[str] = Field(None, description="Provenance of base COA ingestion ('DETERMINISTIC' | 'GEMINI_AI')")
    coa_telemetry: Optional[Dict[str, Any]] = Field(None, description="Stepwise telemetry from Dual-Engine COA ingestion")
    rollup_total_placement: str = Field("bottom", description="Rollup total placement in financial statements ('bottom' | 'top_inline')")
    format_source_files: List[str] = Field(default_factory=list, description="Uploaded Reference Statement Format filenames (Image/PDF/DOCX)")
    format_uploaded_at: Optional[str] = Field(None, description="Timestamp when Reference Statement Format was last uploaded")
    format_extraction_method: Optional[str] = Field(None, description="Provenance of Reference Format ingestion ('DETERMINISTIC' | 'GEMINI_AI' | 'HYBRID')")
    format_telemetry: Optional[Dict[str, Any]] = Field(None, description="Stepwise telemetry from Format & L0 Reconciliation")
    statement_format_blueprint: Optional[StatementFormatBlueprint] = None
    
    # Master data structures
    group_coa: Optional[ChartOfAccounts] = None
    entity_hierarchy: Optional[EntityHierarchy] = None
    
    # Date-effective FX rates: { "31-Mar-2024": FXRateTable, "31-May-2026": FXRateTable }
    fx_tables_by_date: Dict[str, FXRateTable] = Field(default_factory=dict)
    
    # Learning Memory: (entity_code, local_code, normalized_description) -> group_code
    # Serialized as list of dicts for clean JSON persistence
    historical_mappings: List[Dict[str, str]] = Field(default_factory=list)

    # Step 5 Goodwill & Target Mapping Memory (dropdowns & targets only; never manual numbers)
    step5_mapping_memory: Dict[str, Any] = Field(default_factory=dict)
    
    # Period states: { "31-Mar-2024": "LOCKED", "31-May-2026": "OPEN" }
    period_statuses: Dict[str, PeriodStatus] = Field(default_factory=dict)
    
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def get_fx_table_for_period(self, period: Optional[str] = None) -> Optional[FXRateTable]:
        """Resolves the FXRateTable for the given period or active current period."""
        p = period or self.current_period
        if not p:
            return None
        return self.fx_tables_by_date.get(p)

    def set_fx_table_for_period(self, period: str, table: FXRateTable) -> None:
        self.fx_tables_by_date[period] = table
        self.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def get_mappings_dict(self) -> Dict[Tuple[str, str], str]:
        """Returns in-memory dictionary lookup for mapper engine: (entity, local_code) -> group_code.
        Strictly excludes any higher-level rollup headers to enforce universal Level 0 compliance.
        """
        result: Dict[Tuple[str, str], str] = {}
        for m in self.historical_mappings:
            ent = m.get("entity", "").strip()
            loc = m.get("local_code", "").strip()
            grp = m.get("group_code", "").strip()
            if ent and loc and grp:
                if self.group_coa:
                    it = self.group_coa.get_item(grp)
                    if it and not it.is_level_0:
                        continue
                result[(ent, loc)] = grp
        return result

    def add_mapping(
        self,
        entity_code: str,
        local_code: str,
        group_code: str,
        local_description: str = "",
        provenance_origin: Optional[str] = None,
    ) -> None:
        """Adds or updates a user-approved mapping in company memory, requiring Level 0 accounts."""
        ent = entity_code.strip()
        loc = local_code.strip()
        grp = group_code.strip()
        desc = (local_description or "").strip()
        norm_desc = normalize_mapping_description(desc)
        if self.group_coa:
            it = self.group_coa.get_item(grp)
            if it and not it.is_level_0:
                raise ValueError(f"Cannot add mapping to '{grp}': only Level 0 leaf accounts are permitted.")

        ent_up = ent.upper()
        # Preserve prior provenance/description if updating same (entity, local_code) without new values
        prev_entry = next(
            (
                m for m in self.historical_mappings
                if (m.get("entity") or "").strip().upper() == ent_up and (m.get("local_code") or "").strip() == loc
            ),
            None,
        )
        if not desc and prev_entry:
            desc = (prev_entry.get("local_description") or "").strip()
            norm_desc = normalize_mapping_description(desc)
        eff_origin = provenance_origin or (prev_entry.get("provenance_origin") if prev_entry else None) or "MANUAL"

        # Remove existing if present (case-insensitive entity match)
        self.historical_mappings = [
            m for m in self.historical_mappings
            if not ((m.get("entity") or "").strip().upper() == ent_up and (m.get("local_code") or "").strip() == loc)
        ]
        entry: Dict[str, str] = {
            "entity": ent,
            "local_code": loc,
            "group_code": grp,
            "provenance_origin": eff_origin,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        if desc:
            entry["local_description"] = desc
            entry["normalized_description"] = norm_desc
        self.historical_mappings.append(entry)
        self.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def find_user_mapping(
        self,
        entity_code: str,
        local_code: str,
        local_description: str = "",
    ) -> Optional[Dict[str, str]]:
        """Resolves a prior user-approved mapping with description-guard and changed-code fallback."""
        return resolve_user_mapping_entry(
            self.historical_mappings,
            entity_code=entity_code,
            local_code=local_code,
            local_description=local_description,
            group_coa=self.group_coa,
        )

    def get_mapping(self, entity_code: str, local_code: str) -> Optional[str]:
        """Looks up a specific approved mapping for an entity code and local GL code (Level 0 only)."""
        ent_up = entity_code.strip().upper()
        loc = local_code.strip()
        for m in self.historical_mappings:
            if (m.get("entity") or "").strip().upper() == ent_up and (m.get("local_code") or "").strip() == loc:
                grp = m.get("group_code")
                if self.group_coa and grp:
                    it = self.group_coa.get_item(grp)
                    if it and not it.is_level_0:
                        return None
                return grp
        return None
