"""Reusable Company Report Format & Note Disclosure Persistence Manager."""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.core.statement_builder import FinancialStatementBuilder, build_disclosure_nomenclature
from fs_conso.models.disclosure import DisclosureCell, MergedRange, NoteDisclosureTemplate


def strip_numeric_data_cells(rows: List[List[DisclosureCell]]) -> List[List[DisclosureCell]]:
    """Returns a deep copy of rows where numeric body input cells are cleared, preserving headers, labels, and formulas."""
    cleaned: List[List[DisclosureCell]] = []
    for row in rows:
        new_row: List[DisclosureCell] = []
        row_is_header = all(c.is_header for c in row if c.value not in (None, "")) and any(c.is_header for c in row)
        for cell in row:
            c_copy = cell.model_copy(deep=True)
            if c_copy.data_type == "formula" or (isinstance(c_copy.value, str) and c_copy.value.strip().startswith("=")):
                c_copy.computed_value = None
            elif c_copy.data_type == "number" and not c_copy.is_header and not row_is_header:
                c_copy.value = None
                c_copy.computed_value = None
                c_copy.data_type = "blank"
            new_row.append(c_copy)
        cleaned.append(new_row)
    return cleaned


class DisclosureManager:
    """Manages reusable Note disclosure templates attached to Company Profiles."""

    def __init__(self, company_mgr: Optional[CompanyManager] = None):
        self.company_manager = company_mgr or default_company_manager

    @property
    def _use_remote(self) -> bool:
        return bool(getattr(self.company_manager, "_use_remote", False))

    @property
    def _storage(self):
        return getattr(self.company_manager, "_storage", None)

    @staticmethod
    def _safe_tag_slug(line_item_tag: str) -> str:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(line_item_tag or "").strip()).strip("_").upper()
        if not slug:
            raise ValueError(f"Invalid line_item_tag '{line_item_tag}'.")
        return slug

    def _disclosures_dir(self, company_id: str) -> Path:
        prof = self.company_manager.get_company(company_id)
        resolved_id = prof.company_id if prof else company_id
        cdir = self.company_manager._company_dir(resolved_id)
        ddir = (cdir / "disclosures").resolve()
        if not ddir.is_relative_to(cdir.resolve()):
            raise ValueError("Directory traversal detected in disclosures path.")
        if not self._use_remote:
            ddir.mkdir(parents=True, exist_ok=True)
        return ddir

    def _disclosure_file(self, company_id: str, line_item_tag: str) -> Path:
        ddir = self._disclosures_dir(company_id)
        slug = self._safe_tag_slug(line_item_tag)
        fpath = (ddir / f"{slug}.json").resolve()
        if not fpath.is_relative_to(ddir.resolve()):
            raise ValueError("Directory traversal detected in disclosure filename.")
        return fpath

    def list_company_disclosures(self, company_id: str) -> List[NoteDisclosureTemplate]:
        """Lists all saved report formats / disclosures for a company profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return []
        if self._use_remote:
            items: List[NoteDisclosureTemplate] = []
            for _, _, data in self._storage.list_docs("disclosure", prof.company_id):
                try:
                    items.append(NoteDisclosureTemplate(**data))
                except Exception:
                    continue
            def _sort_key_remote(tpl: NoteDisclosureTemplate):
                try:
                    return (0, int(tpl.note_number), tpl.line_item_title.lower())
                except Exception:
                    return (1, 9999, tpl.line_item_title.lower())
            return sorted(items, key=_sort_key_remote)

        ddir = self._disclosures_dir(prof.company_id)
        items: List[NoteDisclosureTemplate] = []
        for f in sorted(ddir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                items.append(NoteDisclosureTemplate(**data))
            except Exception:
                continue
        # Sort numerically by note_number if possible
        def _sort_key(tpl: NoteDisclosureTemplate):
            try:
                return (0, int(tpl.note_number), tpl.line_item_title.lower())
            except Exception:
                return (1, 9999, tpl.line_item_title.lower())
        return sorted(items, key=_sort_key)

    def get_disclosure(self, company_id: str, line_item_tag: str) -> Optional[NoteDisclosureTemplate]:
        """Loads a saved disclosure template for the given company and line_item_tag."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return None
        try:
            slug = self._safe_tag_slug(line_item_tag)
            if self._use_remote:
                data = self._storage.get_doc("disclosure", prof.company_id, slug)
                return NoteDisclosureTemplate(**data) if data else None
            fpath = self._disclosure_file(prof.company_id, line_item_tag)
            if not fpath.exists():
                return None
            data = json.loads(fpath.read_text(encoding="utf-8"))
            return NoteDisclosureTemplate(**data)
        except Exception:
            return None

    def save_disclosure(
        self,
        company_id: str,
        template: NoteDisclosureTemplate,
        strip_numbers_in_template: bool = True,
    ) -> NoteDisclosureTemplate:
        """Persists a reusable Note disclosure template to the company's profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        meta = FinancialStatementBuilder.get_note_catalog_map().get(template.line_item_tag)
        section_path = template.section_path or (meta["section_path"] if meta else [template.statement_type])
        line_title = template.line_item_title or (meta["line_item_title"] if meta else template.line_item_tag)
        note_num = template.note_number or (meta["note_number"] if meta else "")
        stmt_type = template.statement_type or (meta["statement_type"] if meta else "BS")

        company_code = prof.company_code or prof.company_id.upper()
        nomenclature = build_disclosure_nomenclature(
            company_code=company_code,
            section_path=section_path,
            line_item_title=line_title,
        )

        rows_to_save = strip_numeric_data_cells(template.rows) if strip_numbers_in_template else template.rows
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        existing = self.get_disclosure(prof.company_id, template.line_item_tag)
        created_at = existing.created_at if existing else (template.created_at or now_str)

        saved_tpl = NoteDisclosureTemplate(
            disclosure_id=f"{prof.company_id}__{self._safe_tag_slug(template.line_item_tag)}",
            nomenclature=nomenclature,
            company_id=prof.company_id,
            company_code=company_code,
            statement_type=stmt_type,
            section_path=section_path,
            line_item_tag=template.line_item_tag,
            line_item_title=line_title,
            note_number=note_num,
            col_widths=template.col_widths,
            rows=rows_to_save,
            merges=template.merges,
            total_cell_ref=template.total_cell_ref,
            source_type=template.source_type,
            source_filename=template.source_filename,
            extraction_method=template.extraction_method,
            copied_from=template.copied_from,
            created_at=created_at,
            updated_at=now_str,
        )

        payload = saved_tpl.model_dump(mode="json")
        if self._use_remote:
            self._storage.put_doc("disclosure", prof.company_id, self._safe_tag_slug(template.line_item_tag), payload)
        else:
            fpath = self._disclosure_file(prof.company_id, template.line_item_tag)
            fpath.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

        # Update profile updated_at
        prof.updated_at = now_str
        self.company_manager.save_company(prof)
        return saved_tpl

    def delete_disclosure(self, company_id: str, line_item_tag: str) -> bool:
        """Deletes a saved disclosure template from a company profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return False
        try:
            if self._use_remote:
                deleted = self._storage.delete_doc("disclosure", prof.company_id, self._safe_tag_slug(line_item_tag))
                if deleted:
                    prof.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.company_manager.save_company(prof)
                    return True
                return False
            fpath = self._disclosure_file(prof.company_id, line_item_tag)
            if fpath.exists():
                fpath.unlink()
                prof.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.company_manager.save_company(prof)
                return True
        except Exception:
            pass
        return False

    def list_all_disclosures_catalog(self, exclude_company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists all saved disclosures across companies for cross-company cloning."""
        catalog: List[Dict[str, Any]] = []
        excl = exclude_company_id.strip().lower() if exclude_company_id else None
        for comp in self.company_manager.list_companies():
            cid = comp.get("company_id", "")
            if excl and cid.lower() == excl:
                continue
            cname = comp.get("company_name", cid)
            ccode = comp.get("company_code", cid.upper())
            for tpl in self.list_company_disclosures(cid):
                row_count = len(tpl.rows)
                col_count = max((len(r) for r in tpl.rows), default=0)
                catalog.append({
                    "disclosure_id": tpl.disclosure_id,
                    "nomenclature": tpl.nomenclature,
                    "company_id": cid,
                    "company_code": ccode,
                    "company_name": cname,
                    "statement_type": tpl.statement_type,
                    "section_path": tpl.section_path,
                    "line_item_tag": tpl.line_item_tag,
                    "line_item_title": tpl.line_item_title,
                    "note_number": tpl.note_number,
                    "source_type": tpl.source_type,
                    "extraction_method": tpl.extraction_method,
                    "row_count": row_count,
                    "col_count": col_count,
                    "updated_at": tpl.updated_at,
                })
        return catalog

    def copy_disclosure(
        self,
        source_company_id: str,
        source_tag: str,
        target_company_id: str,
        target_tag: str,
        source_rows_override: Optional[List[List[DisclosureCell]]] = None,
        include_values: bool = False,
    ) -> NoteDisclosureTemplate:
        """Clones a Note disclosure format from source_company to target_company with regenerated nomenclature."""
        src_tpl = self.get_disclosure(source_company_id, source_tag)
        if not src_tpl:
            raise ValueError(f"Source disclosure '{source_tag}' not found for company '{source_company_id}'.")

        target_prof = self.company_manager.get_company(target_company_id)
        if not target_prof:
            raise ValueError(f"Target company '{target_company_id}' not found.")

        meta = FinancialStatementBuilder.get_note_catalog_map().get(target_tag)
        if not meta:
            raise ValueError(f"Unknown target Note line_item_tag '{target_tag}'.")

        rows_src = source_rows_override if source_rows_override is not None else src_tpl.rows
        cloned_rows = (
            [[c.model_copy(deep=True) for c in r] for r in rows_src]
            if include_values
            else strip_numeric_data_cells(rows_src)
        )
        cloned_merges = [m.model_copy(deep=True) for m in src_tpl.merges]

        new_tpl = NoteDisclosureTemplate(
            disclosure_id="",
            nomenclature="",
            company_id=target_prof.company_id,
            company_code=target_prof.company_code or target_prof.company_id.upper(),
            statement_type=meta["statement_type"],
            section_path=meta["section_path"],
            line_item_tag=target_tag,
            line_item_title=meta["line_item_title"],
            note_number=meta["note_number"],
            col_widths=list(src_tpl.col_widths),
            rows=cloned_rows,
            merges=cloned_merges,
            total_cell_ref=src_tpl.total_cell_ref,
            source_type="COPIED",
            source_filename=src_tpl.source_filename,
            extraction_method=src_tpl.extraction_method,
            copied_from=src_tpl.nomenclature,
        )
        return self.save_disclosure(
            target_prof.company_id,
            new_tpl,
            strip_numbers_in_template=not include_values,
        )


disclosure_manager = DisclosureManager()
