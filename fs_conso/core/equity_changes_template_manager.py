"""Company-Level Reusable Statement of Changes in Equity (SOCIE) Format Persistence Manager."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.models.equity_changes import (
    CompanySocieTemplate,
    EquityChangesState,
    SocieCell,
    SociePartData,
    SociePartId,
    default_part_a,
    default_part_b,
)
from fs_conso.models.statement_checks import StatementCheckRule


def strip_socie_part_for_template(part: SociePartData) -> SociePartData:
    """Strips manual numeric body cells while preserving headers, labels, formulas, merges, and dynamic cell links."""
    stripped_rows: List[List[SocieCell]] = []
    for row in (part.rows or []):
        new_row: List[SocieCell] = []
        row_is_header = all(c.is_header for c in row if c.value not in (None, "")) and any(c.is_header for c in row)
        for cell in row:
            c_copy = cell.model_copy(deep=True)
            c_copy.link_error = None
            c_copy.resolved_from_link = None
            if c_copy.link is not None:
                c_copy.computed_value = None
                if c_copy.link.source_type == "NON_TB":
                    c_copy.link.non_tb_workbook_id = None
            elif c_copy.data_type == "formula" or (isinstance(c_copy.value, str) and c_copy.value.strip().startswith("=")):
                c_copy.computed_value = None
            elif c_copy.data_type == "number" and not c_copy.is_header and not row_is_header:
                c_copy.value = None
                c_copy.computed_value = None
                c_copy.data_type = "blank"
            new_row.append(c_copy)
        stripped_rows.append(new_row)

    p_copy = part.model_copy(deep=True)
    p_copy.rows = stripped_rows
    return p_copy


class EquityChangesTemplateManager:
    """Manages reusable SOCIE (Part A & Part B) formats and company-scoped Check rules."""

    def __init__(self, company_mgr: Optional[CompanyManager] = None):
        self.company_manager = company_mgr or default_company_manager

    def _template_file(self, company_id: str) -> Path:
        prof = self.company_manager.get_company(company_id)
        resolved_id = prof.company_id if prof else company_id
        cdir = self.company_manager._company_dir(resolved_id)
        cdir.mkdir(parents=True, exist_ok=True)
        tfile = (cdir / "socie_template.json").resolve()
        if not tfile.is_relative_to(cdir.resolve()):
            raise ValueError("Directory traversal detected in SOCIE template path.")
        return tfile

    def get_template(self, company_id: str) -> Optional[CompanySocieTemplate]:
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return None
        try:
            tfile = self._template_file(prof.company_id)
            if not tfile.exists():
                return None
            data = json.loads(tfile.read_text(encoding="utf-8"))
            return CompanySocieTemplate(**data)
        except Exception:
            return None

    def save_template(
        self,
        company_id: str,
        socie_state: EquityChangesState,
        source_run_id: Optional[str] = None,
        strip_numbers: bool = True,
    ) -> CompanySocieTemplate:
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        part_a = strip_socie_part_for_template(socie_state.part_a) if strip_numbers else socie_state.part_a.model_copy(deep=True)
        part_b = strip_socie_part_for_template(socie_state.part_b) if strip_numbers else socie_state.part_b.model_copy(deep=True)
        company_checks = [
            c.model_copy(deep=True)
            for c in (socie_state.checks or [])
            if getattr(c, "persist_to_company", True)
        ]

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        existing = self.get_template(prof.company_id)
        created_at = existing.created_at if existing else now_str

        tpl = CompanySocieTemplate(
            company_id=prof.company_id,
            company_code=(prof.company_code or prof.company_id.upper()).strip(),
            part_a=part_a,
            part_b=part_b,
            checks=company_checks,
            source_run_id=source_run_id,
            created_at=created_at,
            updated_at=now_str,
        )
        tfile = self._template_file(prof.company_id)
        tfile.write_text(json.dumps(tpl.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")

        prof.updated_at = now_str
        self.company_manager.save_company(prof)
        return tpl

    def delete_template(self, company_id: str) -> bool:
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return False
        tfile = self._template_file(prof.company_id)
        if tfile.exists():
            tfile.unlink()
            return True
        return False

    def instantiate_run_state(self, company_id: str) -> Optional[EquityChangesState]:
        tpl = self.get_template(company_id)
        if not tpl:
            return None
        return EquityChangesState(
            part_a=tpl.part_a.model_copy(deep=True),
            part_b=tpl.part_b.model_copy(deep=True),
            checks=[c.model_copy(deep=True) for c in (tpl.checks or [])],
            initialized=True,
            loaded_from_template=True,
            updated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    def list_all_socie_catalog(self, exclude_company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists all saved SOCIE Part A / Part B formats across Company Profiles for cloning."""
        catalog: List[Dict[str, Any]] = []
        excl = exclude_company_id.strip().lower() if exclude_company_id else None
        for comp in self.company_manager.list_companies():
            cid = comp.get("company_id", "")
            if excl and cid.lower() == excl:
                continue
            tpl = self.get_template(cid)
            if not tpl:
                continue
            cname = comp.get("company_name", cid)
            ccode = comp.get("company_code", cid.upper())
            for part_key, part in (("PART_A", tpl.part_a), ("PART_B", tpl.part_b)):
                if not part or not part.rows:
                    continue
                row_count = len(part.rows)
                col_count = max((len(r) for r in part.rows), default=0)
                part_checks = [c for c in (tpl.checks or []) if (c.part_id or "PART_A") == part_key]
                catalog.append({
                    "company_id": cid,
                    "company_code": ccode,
                    "company_name": cname,
                    "part_id": part_key,
                    "title": part.title,
                    "source_type": part.source_type,
                    "extraction_method": part.extraction_method,
                    "row_count": row_count,
                    "col_count": col_count,
                    "check_count": len(part_checks),
                    "updated_at": part.updated_at or tpl.updated_at,
                })
        return catalog

    def clone_part_from_company(
        self,
        source_company_id: str,
        source_part_id: SociePartId,
        target_company_id: str,
        target_part_id: SociePartId,
        include_values: bool = False,
        source_rows_override: Optional[List[List[SocieCell]]] = None,
    ) -> Dict[str, Any]:
        src_tpl = self.get_template(source_company_id)
        if not src_tpl:
            raise ValueError(f"Source company '{source_company_id}' has no saved SOCIE format.")
        src_prof = self.company_manager.get_company(source_company_id)
        src_part = src_tpl.part_a if source_part_id == "PART_A" else src_tpl.part_b
        if not src_part or not src_part.rows:
            raise ValueError(f"Source company '{source_company_id}' has no layout for {source_part_id}.")

        cloned_part = src_part.model_copy(deep=True)
        if source_rows_override is not None:
            cloned_part.rows = [[c.model_copy(deep=True) for c in r] for r in source_rows_override]
        if not include_values:
            cloned_part = strip_socie_part_for_template(cloned_part)

        cloned_part.part_id = target_part_id
        cloned_part.title = "A. Equity Share Capital" if target_part_id == "PART_A" else "B. Other Equity"
        cloned_part.source_type = "COPIED"
        src_code = (src_prof.company_code if src_prof else source_company_id).upper()
        cloned_part.copied_from = f"{src_code}_{source_part_id}"
        cloned_part.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Also copy checks bound to source_part_id (retaining target_part_id)
        cloned_checks: List[StatementCheckRule] = []
        for chk in (src_tpl.checks or []):
            if (chk.part_id or "PART_A") == source_part_id:
                c_copy = chk.model_copy(deep=True)
                c_copy.part_id = target_part_id
                cloned_checks.append(c_copy)

        return {
            "part": cloned_part,
            "checks": cloned_checks,
        }


equity_changes_template_manager = EquityChangesTemplateManager()
