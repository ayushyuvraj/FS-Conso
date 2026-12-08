"""Company-Level Reusable Cash Flow Statement Format Persistence Manager."""

import json
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.models.cash_flow import (
    CashFlowLineItem,
    CashFlowOpeningConfig,
    CashFlowStatementState,
    CompanyCashFlowTemplate,
)


def strip_cash_flow_for_template(
    cf_state: CashFlowStatementState,
) -> Tuple[List[CashFlowLineItem], CashFlowOpeningConfig]:
    """Strips run-specific figures, uploaded Non-TB workbook IDs, and remarks while preserving format blueprint."""
    stripped_items: List[CashFlowLineItem] = []
    for idx, it in enumerate(cf_state.items or []):
        item_copy = it.model_copy(deep=True)
        item_copy.order = idx
        item_copy.non_tb_workbook_id = None
        item_copy.manual_amount = None
        item_copy.prior_amount = None
        item_copy.current_amount = None
        item_copy.raw_extracted_amount = None
        item_copy.resolved_amount = 0.0
        item_copy.resolution_error = None
        item_copy.remarks = ""
        item_copy.ai_suggestion = None
        stripped_items.append(item_copy)

    op_copy = (cf_state.opening_cash or CashFlowOpeningConfig()).model_copy(deep=True)
    op_copy.non_tb_workbook_id = None
    op_copy.manual_amount = 0.0
    op_copy.prior_amount = None
    op_copy.current_amount = None
    op_copy.raw_extracted_amount = None
    op_copy.resolved_amount = 0.0
    op_copy.resolution_error = None
    op_copy.remarks = ""
    op_copy.ai_suggestion = None
    return stripped_items, op_copy


class CashFlowTemplateManager:
    """Manages reusable Cash Flow Statement format templates per Company Profile."""

    def __init__(self, company_mgr: Optional[CompanyManager] = None):
        self.company_manager = company_mgr or default_company_manager

    def _template_file(self, company_id: str) -> Path:
        prof = self.company_manager.get_company(company_id)
        resolved_id = prof.company_id if prof else company_id
        cdir = self.company_manager._company_dir(resolved_id)
        cdir.mkdir(parents=True, exist_ok=True)
        tfile = (cdir / "cash_flow_template.json").resolve()
        if not tfile.is_relative_to(cdir.resolve()):
            raise ValueError("Directory traversal detected in Cash Flow template path.")
        return tfile

    def get_template(self, company_id: str) -> Optional[CompanyCashFlowTemplate]:
        """Loads the saved Cash Flow format template for a company, if any."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return None
        try:
            tfile = self._template_file(prof.company_id)
            if not tfile.exists():
                return None
            data = json.loads(tfile.read_text(encoding="utf-8"))
            return CompanyCashFlowTemplate(**data)
        except Exception:
            return None

    def save_template(
        self,
        company_id: str,
        cf_state: CashFlowStatementState,
        source_run_id: Optional[str] = None,
    ) -> CompanyCashFlowTemplate:
        """Persists a stripped Cash Flow layout template onto the Company Profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        stripped_items, stripped_opening = strip_cash_flow_for_template(cf_state)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        existing = self.get_template(prof.company_id)
        created_at = existing.created_at if existing else now_str

        tpl = CompanyCashFlowTemplate(
            company_id=prof.company_id,
            company_code=(prof.company_code or prof.company_id.upper()).strip(),
            items=stripped_items,
            opening_cash=stripped_opening,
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
        """Deletes a company's saved Cash Flow format template."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return False
        tfile = self._template_file(prof.company_id)
        if tfile.exists():
            tfile.unlink()
            return True
        return False

    def instantiate_run_state(self, company_id: str) -> Optional[CashFlowStatementState]:
        """Creates a fresh run-level CashFlowStatementState cloned from the company template."""
        tpl = self.get_template(company_id)
        if not tpl:
            return None
        cloned_items = [it.model_copy(deep=True) for it in tpl.items]
        cloned_opening = tpl.opening_cash.model_copy(deep=True)
        return CashFlowStatementState(
            items=cloned_items,
            opening_cash=cloned_opening,
            initialized=True,
            loaded_from_template=True,
            updated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )


cash_flow_template_manager = CashFlowTemplateManager()
