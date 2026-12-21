"""Unified Step 7 Notes & Disclosures Sequencing Registry.

Provides a single ordered hierarchical numbering engine (e.g. "1", "1.1", "2")
shared across Custom Disclosures and Balance Sheet / P&L Line-Item Notes,
plus Company Sequence Template persistence for automatic inheritance across future runs.
"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager


_HIERARCHICAL_NUM_RE = re.compile(r"^\d+[A-Za-z]?(?:\.\d+[A-Za-z]?)*$")


def normalize_note_number(raw: Any) -> str:
    """Normalizes and validates a hierarchical note number ('1', '1A', '1.1', '2.1.3')."""
    txt = str(raw if raw is not None else "").strip()
    if txt.lower().startswith("note "):
        txt = txt[5:].strip()
    if not txt or not _HIERARCHICAL_NUM_RE.match(txt):
        raise ValueError(
            f"Invalid note number '{raw}'. Use hierarchical numbers like 1, 1A, 1.1, 2."
        )
    parts = []
    for p in txt.split("."):
        m = re.match(r"^(\d+)([A-Za-z]?)$", p)
        parts.append(f"{int(m.group(1))}{m.group(2).upper()}" if m else p)
    return ".".join(parts)


def parse_note_number_tuple(raw: Any) -> Tuple[Any, ...]:
    """Converts a hierarchical note number string to a comparable tuple for natural sorting."""
    txt = str(raw if raw is not None else "").strip()
    if txt.lower().startswith("note "):
        txt = txt[5:].strip()
    if not txt or not _HIERARCHICAL_NUM_RE.match(txt):
        return ((999999, ""),)
    out = []
    for p in txt.split("."):
        m = re.match(r"^(\d+)([A-Za-z]?)$", p)
        if m:
            out.append((int(m.group(1)), m.group(2).upper()))
        else:
            out.append((999999, p))
    return tuple(out)


class UnifiedSequenceEntry(BaseModel):
    """Single item in the unified Disclosures & Statement Notes registry."""
    entry_id: str
    item_kind: Literal["DISCLOSURE", "STATEMENT_NOTE"]
    note_number: str
    order_index: int = 0
    note_id: Optional[str] = None
    line_item_tag: Optional[str] = None
    statement_type: Optional[Literal["BS", "PL"]] = None
    coa_code: Optional[str] = None
    title: str = ""
    section_path: List[str] = Field(default_factory=list)
    status: str = ""
    has_template: bool = False


class UnifiedDisclosureRegistry:
    """Manages unified hierarchical numbering, reordering, and Company Template persistence."""

    def __init__(self, company_mgr: Optional[CompanyManager] = None):
        self.company_manager = company_mgr or default_company_manager

    def _template_file(self, company_id: str) -> Path:
        prof = self.company_manager.get_company(company_id)
        resolved_id = prof.company_id if prof else company_id
        cdir = self.company_manager._company_dir(resolved_id).resolve()
        tpath = (cdir / "unified_disclosure_template.json").resolve()
        if not tpath.is_relative_to(cdir):
            raise ValueError("Directory traversal detected in unified disclosure template path.")
        return tpath

    def load_company_template(self, company_id: str) -> Optional[Dict[str, Any]]:
        """Loads saved Company Sequence Template if one has been saved."""
        try:
            tpath = self._template_file(company_id)
            if not tpath.exists():
                return None
            data = json.loads(tpath.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return data
            return None
        except Exception:
            return None

    def save_company_template(
        self,
        company_id: str,
        entries: List[UnifiedSequenceEntry],
        saved_by: str = "",
    ) -> Dict[str, Any]:
        """Persists the unified sequence layout as the Company's default for future runs."""
        tpath = self._template_file(company_id)
        tpath.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "company_id": company_id,
            "updated_at": datetime.utcnow().isoformat() + "Z",
            "saved_by": saved_by,
            "entries": [e.model_dump(mode="json") for e in self.sort_entries(entries)],
        }
        tmp = tpath.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(tpath)
        return payload

    @staticmethod
    def sort_entries(entries: Sequence[UnifiedSequenceEntry]) -> List[UnifiedSequenceEntry]:
        """Sorts unified sequence entries cleanly by hierarchical number tuple."""
        sorted_list = sorted(
            (e.model_copy(deep=True) for e in entries),
            key=lambda e: (parse_note_number_tuple(e.note_number), e.order_index, (e.title or "").lower()),
        )
        for idx, e in enumerate(sorted_list):
            e.order_index = idx
        return sorted_list

    @staticmethod
    def validate_unique_number(
        entries: Sequence[UnifiedSequenceEntry],
        target_entry_id: str,
        candidate_number: str,
        ignore_entry_ids: Optional[set] = None,
    ) -> str:
        """Validates format and enforces strict uniqueness across all Disclosures & Statement Notes."""
        norm = normalize_note_number(candidate_number)
        ignored = set(ignore_entry_ids or set())
        ignored.add(target_entry_id)
        for e in entries:
            if e.entry_id in ignored:
                continue
            try:
                existing_norm = normalize_note_number(e.note_number)
            except ValueError:
                existing_norm = str(e.note_number or "").strip()
            if existing_norm == norm:
                kind_label = "Disclosure" if e.item_kind == "DISCLOSURE" else f"{e.statement_type or 'FS'} Note"
                raise ValueError(
                    f"Number '{norm}' is already assigned to {kind_label} '{e.title or e.entry_id}'. Every disclosure and note must have a unique number."
                )
        return norm

    @staticmethod
    def next_top_level_number(entries: Sequence[UnifiedSequenceEntry]) -> str:
        """Returns the next unused top-level integer string across all entries."""
        max_top = 0
        used_top: set = set()
        for e in entries:
            tup = parse_note_number_tuple(e.note_number)
            top_num = tup[0][0] if (tup and isinstance(tup[0], tuple)) else (tup[0] if tup else 999999)
            if top_num != 999999:
                used_top.add(top_num)
                if top_num > max_top:
                    max_top = top_num
        candidate = max_top + 1
        while candidate in used_top:
            candidate += 1
        return str(candidate)

    @classmethod
    def renumber_entry(
        cls,
        entries: Sequence[UnifiedSequenceEntry],
        target_entry_id: str,
        new_number: str,
        cascade_children: bool = True,
    ) -> List[UnifiedSequenceEntry]:
        """Assigns a custom number (e.g. '1.1', '3') with strict duplicate blocking and optional child cascade."""
        working = cls.sort_entries(entries)
        target = next((e for e in working if e.entry_id == target_entry_id), None)
        if not target:
            raise ValueError(f"Sequence entry '{target_entry_id}' not found.")

        old_norm = normalize_note_number(target.note_number)
        old_prefix = f"{old_norm}."
        descendants = [
            e for e in working
            if cascade_children and normalize_note_number(e.note_number).startswith(old_prefix)
        ] if cascade_children else []
        desc_ids = {d.entry_id for d in descendants}

        new_norm = cls.validate_unique_number(working, target_entry_id, new_number, ignore_entry_ids=desc_ids)

        # Ensure cascaded children will also be unique against remaining items
        existing_others = {normalize_note_number(e.note_number): e for e in working if e.entry_id != target_entry_id and e.entry_id not in desc_ids}
        for d in descendants:
            d_norm = normalize_note_number(d.note_number)
            suffix = d_norm[len(old_prefix):]
            proposed_child = f"{new_norm}.{suffix}"
            if proposed_child in existing_others:
                other = existing_others[proposed_child]
                raise ValueError(
                    f"Cannot renumber '{old_norm}' to '{new_norm}' because child '{proposed_child}' collides with '{other.title}'."
                )

        target.note_number = new_norm
        for d in descendants:
            d_norm = normalize_note_number(d.note_number)
            suffix = d_norm[len(old_prefix):]
            d.note_number = f"{new_norm}.{suffix}"

        return cls.sort_entries(working)

    @classmethod
    def move_entry(
        cls,
        entries: Sequence[UnifiedSequenceEntry],
        target_entry_id: str,
        direction: int,
    ) -> List[UnifiedSequenceEntry]:
        """Moves an item (and its sub-notes, if any) up (-1) or down (+1) and auto-renumbers cleanly.

        - Top-level moves swap sibling root subtrees and renumber top-level roots sequentially (1, 2, 3...),
          cascading updated parent prefixes to sub-notes (e.g. moving 1 -> 2 turns 1.1 -> 2.1).
        - Sub-note moves swap adjacent sibling sub-notes under the same parent (e.g. 1.1 <-> 1.2),
          cascading any nested grandchildren cleanly.
        """
        if direction not in (-1, 1):
            raise ValueError("Move direction must be -1 (up) or 1 (down).")

        working = cls.sort_entries(entries)
        target = next((e for e in working if e.entry_id == target_entry_id), None)
        if not target:
            raise ValueError(f"Sequence entry '{target_entry_id}' not found.")

        target_num = normalize_note_number(target.note_number)
        parts = target_num.split(".")
        parent_prefix = ".".join(parts[:-1])

        def _direct_siblings_and_subtrees(par_prefix: str) -> List[Tuple[UnifiedSequenceEntry, List[UnifiedSequenceEntry]]]:
            depth = len(par_prefix.split(".")) + 1 if par_prefix else 1
            roots: List[UnifiedSequenceEntry] = []
            for e in working:
                en = normalize_note_number(e.note_number)
                ep = en.split(".")
                if len(ep) == depth and (not par_prefix or en.startswith(f"{par_prefix}.")):
                    roots.append(e)
            groups: List[Tuple[UnifiedSequenceEntry, List[UnifiedSequenceEntry]]] = []
            for r in roots:
                rn = normalize_note_number(r.note_number)
                children = [c for c in working if normalize_note_number(c.note_number).startswith(f"{rn}.")]
                groups.append((r, children))
            return groups

        sibling_groups = _direct_siblings_and_subtrees(parent_prefix)
        pos = next((i for i, (r, _) in enumerate(sibling_groups) if r.entry_id == target_entry_id), -1)
        if pos < 0:
            return working
        swap_pos = pos + direction
        if swap_pos < 0 or swap_pos >= len(sibling_groups):
            return working

        sibling_groups[pos], sibling_groups[swap_pos] = sibling_groups[swap_pos], sibling_groups[pos]

        # Renumber all sibling groups cleanly 1..K at this level, cascading prefixes into descendants
        for idx, (root_entry, descendants) in enumerate(sibling_groups, start=1):
            old_root_num = normalize_note_number(root_entry.note_number)
            new_root_num = f"{parent_prefix}.{idx}" if parent_prefix else str(idx)
            root_entry.note_number = new_root_num
            old_dot = f"{old_root_num}."
            for desc in descendants:
                dn = normalize_note_number(desc.note_number)
                if dn.startswith(old_dot):
                    desc.note_number = f"{new_root_num}.{dn[len(old_dot):]}"

        return cls.sort_entries(working)

    @classmethod
    def move_to_target(
        cls,
        entries: Sequence[UnifiedSequenceEntry],
        source_entry_id: str,
        target_entry_id: str,
        position: str = "after",
    ) -> List[UnifiedSequenceEntry]:
        """Moves source_entry_id (and any descendant sub-notes) directly before/after target_entry_id."""
        if source_entry_id == target_entry_id:
            return cls.sort_entries(entries)
        pos_norm = "before" if str(position or "").strip().lower() == "before" else "after"

        working = cls.sort_entries(entries)
        src = next((e for e in working if e.entry_id == source_entry_id), None)
        tgt = next((e for e in working if e.entry_id == target_entry_id), None)
        if not src:
            raise ValueError(f"Sequence entry '{source_entry_id}' not found.")
        if not tgt:
            raise ValueError(f"Target entry '{target_entry_id}' not found.")

        src_num = normalize_note_number(src.note_number)
        tgt_num = normalize_note_number(tgt.note_number)
        # Disallow dropping a parent onto one of its own descendants
        if tgt_num.startswith(f"{src_num}."):
            return working

        src_prefix = ".".join(src_num.split(".")[:-1])
        tgt_prefix = ".".join(tgt_num.split(".")[:-1])

        # If a top-level item is dropped onto a child inside another top-level group, snap target to that top-level root
        if not src_prefix and tgt_prefix:
            tgt_root_num = tgt_num.split(".")[0]
            tgt_root = next((e for e in working if normalize_note_number(e.note_number) == tgt_root_num), None)
            if tgt_root:
                tgt = tgt_root
                tgt_num = tgt_root_num
                tgt_prefix = ""
            if tgt.entry_id == source_entry_id:
                return working

        def _siblings_and_subtrees(par_prefix: str) -> List[Tuple[UnifiedSequenceEntry, List[UnifiedSequenceEntry]]]:
            depth = len(par_prefix.split(".")) + 1 if par_prefix else 1
            roots = [
                e for e in working
                if len(normalize_note_number(e.note_number).split(".")) == depth
                and (not par_prefix or normalize_note_number(e.note_number).startswith(f"{par_prefix}."))
            ]
            out: List[Tuple[UnifiedSequenceEntry, List[UnifiedSequenceEntry]]] = []
            for r in roots:
                rn = normalize_note_number(r.note_number)
                ch = [c for c in working if normalize_note_number(c.note_number).startswith(f"{rn}.")]
                out.append((r, ch))
            return out

        def _renumber_siblings(par_prefix: str, groups: List[Tuple[UnifiedSequenceEntry, List[UnifiedSequenceEntry]]]) -> None:
            for idx, (root_e, ch_list) in enumerate(groups, start=1):
                old_rn = normalize_note_number(root_e.note_number)
                new_rn = f"{par_prefix}.{idx}" if par_prefix else str(idx)
                root_e.note_number = new_rn
                old_dot = f"{old_rn}."
                for ch in ch_list:
                    cn = normalize_note_number(ch.note_number)
                    if cn.startswith(old_dot):
                        ch.note_number = f"{new_rn}.{cn[len(old_dot):]}"

        if src_prefix == tgt_prefix:
            groups = _siblings_and_subtrees(src_prefix)
            s_idx = next((i for i, (r, _) in enumerate(groups) if r.entry_id == src.entry_id), -1)
            if s_idx < 0:
                return working
            moving_group = groups.pop(s_idx)
            t_idx = next((i for i, (r, _) in enumerate(groups) if r.entry_id == tgt.entry_id), len(groups) - 1)
            insert_idx = t_idx if pos_norm == "before" else t_idx + 1
            groups.insert(insert_idx, moving_group)
            _renumber_siblings(src_prefix, groups)
            return cls.sort_entries(working)

        # Cross-parent move (e.g. sub-note moved to top level or another parent's sub-notes)
        old_groups = _siblings_and_subtrees(src_prefix)
        s_idx = next((i for i, (r, _) in enumerate(old_groups) if r.entry_id == src.entry_id), -1)
        if s_idx < 0:
            return working
        moving_group = old_groups.pop(s_idx)
        _renumber_siblings(src_prefix, old_groups)

        new_groups = _siblings_and_subtrees(tgt_prefix)
        t_idx = next((i for i, (r, _) in enumerate(new_groups) if r.entry_id == tgt.entry_id), len(new_groups) - 1)
        insert_idx = t_idx if pos_norm == "before" else t_idx + 1
        new_groups.insert(insert_idx, moving_group)
        _renumber_siblings(tgt_prefix, new_groups)
        return cls.sort_entries(working)

    @classmethod
    def reorder_all_top_level(
        cls,
        entries: Sequence[UnifiedSequenceEntry],
        ordered_entry_ids: List[str],
    ) -> List[UnifiedSequenceEntry]:
        """Reorders entries explicitly by ID list while preserving parent-child attachment and renumbering top-level."""
        working = cls.sort_entries(entries)
        by_id = {e.entry_id: e for e in working}
        seen: set = set()
        rebuilt: List[UnifiedSequenceEntry] = []
        top_counter = 1

        # Group descendants by their top-level ancestor number
        roots_by_id: Dict[str, List[UnifiedSequenceEntry]] = {}
        root_ids_by_top: Dict[str, str] = {}
        for e in working:
            top = normalize_note_number(e.note_number).split(".")[0]
            if e.note_number == top:
                root_ids_by_top[top] = e.entry_id
                roots_by_id.setdefault(e.entry_id, [])
        for e in working:
            top = normalize_note_number(e.note_number).split(".")[0]
            rid = root_ids_by_top.get(top)
            if rid and e.entry_id != rid:
                roots_by_id.setdefault(rid, []).append(e)

        ordered_clean = [eid for eid in ordered_entry_ids if eid in by_id]
        for e in working:
            if e.entry_id not in ordered_clean:
                ordered_clean.append(e.entry_id)

        for eid in ordered_clean:
            if eid in seen:
                continue
            entry = by_id[eid]
            old_num = normalize_note_number(entry.note_number)
            # Only renumber root entries at top level; descendants remain nested under their root
            if "." in old_num:
                seen.add(eid)
                continue
            new_top = str(top_counter)
            top_counter += 1
            entry.note_number = new_top
            rebuilt.append(entry)
            seen.add(eid)
            old_dot = f"{old_num}."
            for ch in roots_by_id.get(eid, []):
                if ch.entry_id in seen:
                    continue
                cn = normalize_note_number(ch.note_number)
                ch.note_number = f"{new_top}.{cn[len(old_dot):]}" if cn.startswith(old_dot) else f"{new_top}.{len(rebuilt)}"
                rebuilt.append(ch)
                seen.add(ch.entry_id)

        # Fallback for any orphan sub-entries whose root didn't exist
        for eid in ordered_clean:
            if eid not in seen:
                entry = by_id[eid]
                rebuilt.append(entry)
                seen.add(eid)

        return cls.sort_entries(rebuilt)

    @classmethod
    def bootstrap_sequence(
        cls,
        custom_notes: Sequence[Any],
        note_catalog: Sequence[Dict[str, Any]],
        existing_templates_map: Optional[Dict[str, Any]] = None,
        saved_company_template: Optional[Dict[str, Any]] = None,
        existing_run_sequence: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> List[UnifiedSequenceEntry]:
        """Builds or reconciles the unified sequence cleanly with zero duplicate numbers.

        Priority:
        1. Reconcile existing run sequence (if already initialized) against live custom notes & COA catalog.
        2. Else inherit from saved Company Sequence Template (if available), appending any brand-new items.
        3. Else build cleanly from scratch: existing custom disclosures (preserving leading corporate notes)
           interleaved cleanly with every distinct BS & P&L COA L1 Note without collisions.
        """
        templates_map = existing_templates_map or {}

        # Index live custom disclosures
        custom_by_id: Dict[str, Any] = {}
        custom_list: List[Any] = []
        for n in custom_notes or []:
            nid = getattr(n, "note_id", None) if not isinstance(n, dict) else n.get("note_id")
            if nid:
                custom_by_id[str(nid)] = n
                custom_list.append(n)

        # Index live statement line-item notes
        stmt_by_tag: Dict[str, Dict[str, Any]] = {}
        stmt_by_coa: Dict[str, Dict[str, Any]] = {}
        stmt_list: List[Dict[str, Any]] = []
        for meta in note_catalog or []:
            tag = str(meta.get("line_item_tag") or "").strip()
            if not tag or tag in stmt_by_tag:
                continue
            stmt_by_tag[tag] = meta
            if meta.get("coa_code"):
                stmt_by_coa[str(meta["coa_code"]).strip()] = meta
            stmt_list.append(meta)

        seed_entries_raw = None
        if existing_run_sequence:
            seed_entries_raw = list(existing_run_sequence)
        elif saved_company_template and isinstance(saved_company_template.get("entries"), list):
            seed_entries_raw = list(saved_company_template["entries"])

        result: List[UnifiedSequenceEntry] = []
        used_numbers: set = set()
        seen_custom_ids: set = set()
        seen_stmt_tags: set = set()

        def _claim_unique_num(preferred: Any) -> str:
            try:
                cand = normalize_note_number(preferred)
                if cand not in used_numbers:
                    used_numbers.add(cand)
                    return cand
            except ValueError:
                pass
            nxt = cls.next_top_level_number(result)
            while nxt in used_numbers:
                nxt = str(int(nxt) + 1)
            used_numbers.add(nxt)
            return nxt

        if seed_entries_raw:
            for raw in seed_entries_raw:
                kind = raw.get("item_kind")
                if kind == "DISCLOSURE":
                    nid = str(raw.get("note_id") or "").strip()
                    n_obj = custom_by_id.get(nid)
                    if not n_obj or nid in seen_custom_ids:
                        continue
                    title = (
                        n_obj.get("title_plain") if isinstance(n_obj, dict) else getattr(n_obj, "title_plain", "")
                    ) or raw.get("title") or "Untitled Disclosure Note"
                    num = _claim_unique_num(raw.get("note_number"))
                    seen_custom_ids.add(nid)
                    result.append(UnifiedSequenceEntry(
                        entry_id=f"disc:{nid}",
                        item_kind="DISCLOSURE",
                        note_number=num,
                        note_id=nid,
                        title=title,
                        status="CUSTOM",
                        has_template=True,
                    ))
                elif kind == "STATEMENT_NOTE":
                    tag = str(raw.get("line_item_tag") or "").strip()
                    meta = stmt_by_tag.get(tag)
                    if not meta and raw.get("coa_code"):
                        meta = stmt_by_coa.get(str(raw["coa_code"]).strip())
                    if not meta:
                        continue
                    actual_tag = str(meta["line_item_tag"]).strip()
                    if actual_tag in seen_stmt_tags:
                        continue
                    num = _claim_unique_num(raw.get("note_number"))
                    seen_stmt_tags.add(actual_tag)
                    has_tpl = actual_tag in templates_map
                    result.append(UnifiedSequenceEntry(
                        entry_id=f"note:{actual_tag}",
                        item_kind="STATEMENT_NOTE",
                        note_number=num,
                        line_item_tag=actual_tag,
                        statement_type="PL" if meta.get("statement_type") == "PL" else "BS",
                        coa_code=meta.get("coa_code") or "",
                        title=meta.get("line_item_title") or actual_tag,
                        section_path=list(meta.get("section_path") or []),
                        status="TEMPLATE_ATTACHED" if has_tpl else "UNCONFIGURED",
                        has_template=has_tpl,
                    ))

        # Add any custom disclosures & statement notes not yet in seed (or full bootstrap if no seed)
        def _custom_sort_tuple(n_obj: Any) -> Tuple[int, Tuple[int, ...], str]:
            idx = n_obj.get("order_index", 9999) if isinstance(n_obj, dict) else getattr(n_obj, "order_index", 9999)
            num_s = n_obj.get("note_number", "") if isinstance(n_obj, dict) else getattr(n_obj, "note_number", "")
            ttl = (n_obj.get("title_plain", "") if isinstance(n_obj, dict) else getattr(n_obj, "title_plain", "")) or ""
            return (int(idx or 0), parse_note_number_tuple(num_s), ttl.lower())

        sorted_customs = sorted(custom_list, key=_custom_sort_tuple)

        # When bootstrapping from scratch with no prior seed:
        # place early corporate/basis disclosures (initial integer < 10) first,
        # then BS & PL statement line-item notes sequentially, then trailing disclosures (>= 10).
        if not seed_entries_raw:
            early_customs: List[Any] = []
            trailing_customs: List[Any] = []
            for n_obj in sorted_customs:
                nid = str(n_obj.get("note_id") if isinstance(n_obj, dict) else n_obj.note_id)
                if nid in seen_custom_ids:
                    continue
                num_s = n_obj.get("note_number", "") if isinstance(n_obj, dict) else getattr(n_obj, "note_number", "")
                tup = parse_note_number_tuple(num_s)
                top_num = tup[0][0] if (tup and isinstance(tup[0], tuple)) else (tup[0] if tup else 999999)
                if top_num < 10:
                    early_customs.append(n_obj)
                else:
                    trailing_customs.append(n_obj)

            seq_counter = 1

            def _next_seq_str() -> str:
                nonlocal seq_counter
                while str(seq_counter) in used_numbers:
                    seq_counter += 1
                s = str(seq_counter)
                used_numbers.add(s)
                seq_counter += 1
                return s

            for n_obj in early_customs:
                nid = str(n_obj.get("note_id") if isinstance(n_obj, dict) else n_obj.note_id)
                title = (n_obj.get("title_plain") if isinstance(n_obj, dict) else getattr(n_obj, "title_plain", "")) or "Untitled Disclosure Note"
                seen_custom_ids.add(nid)
                result.append(UnifiedSequenceEntry(
                    entry_id=f"disc:{nid}",
                    item_kind="DISCLOSURE",
                    note_number=_next_seq_str(),
                    note_id=nid,
                    title=title,
                    status="CUSTOM",
                    has_template=True,
                ))

            for meta in stmt_list:
                tag = str(meta["line_item_tag"]).strip()
                if tag in seen_stmt_tags:
                    continue
                seen_stmt_tags.add(tag)
                has_tpl = tag in templates_map
                result.append(UnifiedSequenceEntry(
                    entry_id=f"note:{tag}",
                    item_kind="STATEMENT_NOTE",
                    note_number=_next_seq_str(),
                    line_item_tag=tag,
                    statement_type="PL" if meta.get("statement_type") == "PL" else "BS",
                    coa_code=meta.get("coa_code") or "",
                    title=meta.get("line_item_title") or tag,
                    section_path=list(meta.get("section_path") or []),
                    status="TEMPLATE_ATTACHED" if has_tpl else "UNCONFIGURED",
                    has_template=has_tpl,
                ))

            for n_obj in trailing_customs:
                nid = str(n_obj.get("note_id") if isinstance(n_obj, dict) else n_obj.note_id)
                title = (n_obj.get("title_plain") if isinstance(n_obj, dict) else getattr(n_obj, "title_plain", "")) or "Untitled Disclosure Note"
                seen_custom_ids.add(nid)
                result.append(UnifiedSequenceEntry(
                    entry_id=f"disc:{nid}",
                    item_kind="DISCLOSURE",
                    note_number=_next_seq_str(),
                    note_id=nid,
                    title=title,
                    status="CUSTOM",
                    has_template=True,
                ))
        else:
            for meta in stmt_list:
                tag = str(meta["line_item_tag"]).strip()
                if tag in seen_stmt_tags:
                    continue
                seen_stmt_tags.add(tag)
                has_tpl = tag in templates_map
                result.append(UnifiedSequenceEntry(
                    entry_id=f"note:{tag}",
                    item_kind="STATEMENT_NOTE",
                    note_number=_claim_unique_num(None),
                    line_item_tag=tag,
                    statement_type="PL" if meta.get("statement_type") == "PL" else "BS",
                    coa_code=meta.get("coa_code") or "",
                    title=meta.get("line_item_title") or tag,
                    section_path=list(meta.get("section_path") or []),
                    status="TEMPLATE_ATTACHED" if has_tpl else "UNCONFIGURED",
                    has_template=has_tpl,
                ))
            for n_obj in sorted_customs:
                nid = str(n_obj.get("note_id") if isinstance(n_obj, dict) else n_obj.note_id)
                if nid in seen_custom_ids:
                    continue
                title = (n_obj.get("title_plain") if isinstance(n_obj, dict) else getattr(n_obj, "title_plain", "")) or "Untitled Disclosure Note"
                pref = n_obj.get("note_number") if isinstance(n_obj, dict) else getattr(n_obj, "note_number", None)
                seen_custom_ids.add(nid)
                result.append(UnifiedSequenceEntry(
                    entry_id=f"disc:{nid}",
                    item_kind="DISCLOSURE",
                    note_number=_claim_unique_num(pref),
                    note_id=nid,
                    title=title,
                    status="CUSTOM",
                    has_template=True,
                ))

        return cls.sort_entries(result)


unified_disclosure_registry = UnifiedDisclosureRegistry()
