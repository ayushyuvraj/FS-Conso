"""Reusable Company-Level Custom Narrative & Dynamic-Linked Disclosure Manager."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import uuid

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.models.custom_disclosure import (
    CustomDisclosureNote,
    DisclosureBlock,
    DisclosureTableCell,
    InlineSegment,
)


def strip_resolved_segments(segments: List[InlineSegment]) -> List[InlineSegment]:
    """Deep-copies segments and clears transient run-resolved fields so Company Profile templates stay dynamic."""
    out: List[InlineSegment] = []
    for seg in (segments or []):
        s_copy = seg.model_copy(deep=True)
        if s_copy.type == "token":
            s_copy.resolved_text = None
            s_copy.resolved_value = None
            s_copy.is_preview = False
            s_copy.resolve_error = None
        out.append(s_copy)
    return out


def strip_note_for_template(note: CustomDisclosureNote) -> CustomDisclosureNote:
    """Returns a deep copy of a CustomDisclosureNote stripped of run-specific resolved token values."""
    n_copy = note.model_copy(deep=True)
    n_copy.header_segments = strip_resolved_segments(n_copy.header_segments)
    clean_blocks: List[DisclosureBlock] = []
    for blk in (n_copy.blocks or []):
        b_copy = blk.model_copy(deep=True)
        b_copy.segments = strip_resolved_segments(b_copy.segments)
        if b_copy.block_type == "table":
            clean_rows: List[List[DisclosureTableCell]] = []
            for row in (b_copy.rows or []):
                clean_row: List[DisclosureTableCell] = []
                for cell in row:
                    c_copy = cell.model_copy(deep=True)
                    c_copy.segments = strip_resolved_segments(c_copy.segments)
                    clean_row.append(c_copy)
                clean_rows.append(clean_row)
            b_copy.rows = clean_rows
        clean_blocks.append(b_copy)
    n_copy.blocks = clean_blocks
    return n_copy


def derive_plain_header(segments: List[InlineSegment]) -> str:
    """Derives a clean fallback plain-text title from header segments."""
    parts: List[str] = []
    for seg in (segments or []):
        if seg.type == "text":
            if seg.text:
                parts.append(seg.text)
        elif seg.type == "token":
            if seg.resolved_text and not seg.is_preview:
                parts.append(seg.resolved_text)
            elif seg.token and seg.token.label:
                parts.append(f"[{seg.token.label}]")
            elif seg.token:
                parts.append(f"[/{seg.token.kind.lower()}]")
    title = re.sub(r"\s+", " ", "".join(parts)).strip()
    return title or "Untitled Disclosure Note"


class CustomDisclosureManager:
    """Manages reusable custom Disclosure Notes attached to Company Profiles."""

    def __init__(self, company_mgr: Optional[CompanyManager] = None):
        self.company_manager = company_mgr or default_company_manager

    def _storage_file(self, company_id: str) -> Path:
        prof = self.company_manager.get_company(company_id)
        resolved_id = prof.company_id if prof else company_id
        cdir = self.company_manager._company_dir(resolved_id)
        fpath = (cdir / "custom_disclosures.json").resolve()
        if not fpath.is_relative_to(cdir.resolve()):
            raise ValueError("Directory traversal detected in custom disclosures path.")
        cdir.mkdir(parents=True, exist_ok=True)
        return fpath

    @staticmethod
    def _sort_notes(notes: List[CustomDisclosureNote]) -> List[CustomDisclosureNote]:
        def _key(n: CustomDisclosureNote):
            num_val = 999999
            m = re.match(r"^\s*(\d+)", str(n.note_number or ""))
            if m:
                try:
                    num_val = int(m.group(1))
                except ValueError:
                    pass
            return (int(n.order_index or 0), num_val, (n.note_number or "").lower(), (n.title_plain or "").lower())
        return sorted(notes, key=_key)

    def _write_notes_list(self, company_id: str, notes: List[CustomDisclosureNote]) -> List[CustomDisclosureNote]:
        fpath = self._storage_file(company_id)
        ordered = self._sort_notes(notes)
        for idx, n in enumerate(ordered):
            n.order_index = idx
        payload = [strip_note_for_template(n).model_dump(mode="json") for n in ordered]
        fpath.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return ordered

    def list_notes(self, company_id: str) -> List[CustomDisclosureNote]:
        """Lists all custom disclosure note templates for a company profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return []
        fpath = self._storage_file(prof.company_id)
        if not fpath.exists():
            return []
        try:
            raw = json.loads(fpath.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            notes = [CustomDisclosureNote(**item) for item in raw]
            return self._sort_notes(notes)
        except Exception:
            return []

    def get_note(self, company_id: str, note_id: str) -> Optional[CustomDisclosureNote]:
        """Fetches a single custom disclosure note template by note_id."""
        nid = str(note_id or "").strip()
        if not nid:
            return None
        for note in self.list_notes(company_id):
            if note.note_id == nid:
                return note
        return None

    def save_note(self, company_id: str, note: CustomDisclosureNote) -> CustomDisclosureNote:
        """Creates or updates a custom disclosure note template in the company profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        existing_notes = self.list_notes(prof.company_id)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        clean_note = strip_note_for_template(note)
        clean_note.company_id = prof.company_id
        clean_note.note_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(clean_note.note_id or "").strip()).strip("_") or f"disc_{uuid.uuid4().hex[:10]}"
        clean_note.title_plain = derive_plain_header(clean_note.header_segments)
        clean_note.updated_at = now_str

        found_idx = next((i for i, n in enumerate(existing_notes) if n.note_id == clean_note.note_id), -1)
        if found_idx >= 0:
            clean_note.created_at = existing_notes[found_idx].created_at or now_str
            if note.order_index == 0 and existing_notes[found_idx].order_index != 0:
                clean_note.order_index = existing_notes[found_idx].order_index
            existing_notes[found_idx] = clean_note
        else:
            clean_note.created_at = clean_note.created_at or now_str
            max_order = max((n.order_index for n in existing_notes), default=-1)
            if clean_note.order_index <= max_order:
                clean_note.order_index = max_order + 1
            if not str(clean_note.note_number or "").strip():
                clean_note.note_number = str(len(existing_notes) + 1)
            existing_notes.append(clean_note)

        self._write_notes_list(prof.company_id, existing_notes)
        prof.updated_at = now_str
        self.company_manager.save_company(prof)
        return self.get_note(prof.company_id, clean_note.note_id) or clean_note

    def delete_note(self, company_id: str, note_id: str) -> bool:
        """Deletes a custom disclosure note from a company profile."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return False
        existing = self.list_notes(prof.company_id)
        filtered = [n for n in existing if n.note_id != str(note_id or "").strip()]
        if len(filtered) == len(existing):
            return False
        self._write_notes_list(prof.company_id, filtered)
        prof.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.company_manager.save_company(prof)
        return True

    def reorder_notes(self, company_id: str, ordered_note_ids: List[str]) -> List[CustomDisclosureNote]:
        """Reorders company custom disclosure notes according to ordered_note_ids."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")
        existing = {n.note_id: n for n in self.list_notes(prof.company_id)}
        reordered: List[CustomDisclosureNote] = []
        seen = set()
        idx = 0
        for nid in (ordered_note_ids or []):
            if nid in existing and nid not in seen:
                n = existing[nid]
                n.order_index = idx
                reordered.append(n)
                seen.add(nid)
                idx += 1
        for nid, n in existing.items():
            if nid not in seen:
                n.order_index = idx
                reordered.append(n)
                idx += 1
        saved = self._write_notes_list(prof.company_id, reordered)
        prof.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.company_manager.save_company(prof)
        return saved

    def list_catalog(self, exclude_company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists custom disclosure notes across other companies for cloning."""
        excl = exclude_company_id.strip().lower() if exclude_company_id else None
        catalog: List[Dict[str, Any]] = []
        for comp in self.company_manager.list_companies():
            cid = comp.get("company_id", "")
            if excl and cid.lower() == excl:
                continue
            cname = comp.get("company_name", cid)
            ccode = comp.get("company_code", cid.upper())
            for note in self.list_notes(cid):
                catalog.append({
                    "note_id": note.note_id,
                    "note_number": note.note_number,
                    "title_plain": note.title_plain or derive_plain_header(note.header_segments),
                    "company_id": cid,
                    "company_code": ccode,
                    "company_name": cname,
                    "block_count": len(note.blocks or []),
                    "updated_at": note.updated_at,
                })
        return catalog

    def copy_note(
        self,
        source_company_id: str,
        source_note_id: str,
        target_company_id: str,
    ) -> CustomDisclosureNote:
        """Clones a custom disclosure note template from source_company to target_company."""
        src = self.get_note(source_company_id, source_note_id)
        if not src:
            raise ValueError(f"Source disclosure '{source_note_id}' not found for company '{source_company_id}'.")
        src_prof = self.company_manager.get_company(source_company_id)
        target_prof = self.company_manager.get_company(target_company_id)
        if not target_prof:
            raise ValueError(f"Target company '{target_company_id}' not found.")

        cloned = strip_note_for_template(src)
        cloned.note_id = f"disc_{uuid.uuid4().hex[:10]}"
        cloned.company_id = target_prof.company_id
        cloned.note_number = ""  # auto-assign next number in target company
        cloned.order_index = len(self.list_notes(target_prof.company_id))
        src_label = (src_prof.company_code if src_prof else source_company_id) or source_company_id
        cloned.copied_from = f"{src_label} — {src.title_plain or src.note_id}"
        cloned.created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return self.save_note(target_prof.company_id, cloned)


custom_disclosure_manager = CustomDisclosureManager()
