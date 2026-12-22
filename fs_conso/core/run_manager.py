"""Consolidation Run persistence and lifecycle manager."""

import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from fs_conso.agent.state import ConsolidationState, RunComment
from fs_conso.config import config
from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.core.step_registry import step_registry
from fs_conso.models.denomination import (
    normalize_denomination,
    get_denomination_factor,
    get_denomination_label,
    Denomination,
)


class RunSummary(BaseModel):
    """Lightweight metadata summary of a consolidation run for table listings."""
    run_id: str
    run_name: str
    company_id: str
    company_name: str
    company_code: str
    run_date: str
    reporting_currency: str
    denomination: str = "units"
    denomination_factor: float = 1.0
    denomination_label: str = "Units"
    current_step: int = 1
    completed_steps: List[int] = Field(default_factory=list)
    status: str = "IN_PROGRESS"  # "IN_PROGRESS", "HALTED", "COMPLETED", "FINALIZED"
    is_completed: bool = False
    is_finalized: bool = False
    is_audit_locked: bool = False
    audit_locked_by: Optional[str] = None
    audit_locked_at: Optional[str] = None
    audit_lock_comment: Optional[str] = None
    comment_count: int = 0
    version: int = 1
    parent_run_id: Optional[str] = None
    entity_count: int = 0
    created_at: str
    updated_at: str


class RunManager:
    """Manages creation, execution logging, persistence, and resumption of multi-company consolidation runs."""

    def __init__(self, company_mgr: Optional[CompanyManager] = None):
        self.company_manager = company_mgr or default_company_manager
        self.workspaces_dir = self.company_manager.workspaces_dir
        self._cache_lock = threading.RLock()
        self._summary_cache: Dict[Tuple[str, str], Tuple[int, Dict[str, Any]]] = {}

    @staticmethod
    def _file_mtime_ns(p: Path) -> int:
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return 0

    @staticmethod
    def _atomic_write_text(path: Path, content: str) -> None:
        tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(str(tmp), str(path))

    @staticmethod
    def _build_run_summary_dict(data: Dict[str, Any], f_stem: str) -> Dict[str, Any]:
        comp_steps = data.get("completed_steps", []) or []
        strictly_done = step_registry.is_pipeline_complete(comp_steps)
        raw_finalized = bool(data.get("is_finalized", False))
        st = data.get("state") or {}
        raw_audit_locked = bool(data.get("is_audit_locked", False) or st.get("is_audit_locked", False))
        effective_finalized = (raw_finalized or raw_audit_locked) and strictly_done
        effective_audit_locked = raw_audit_locked and strictly_done
        raw_status = data.get("status", "IN_PROGRESS")
        if effective_finalized:
            effective_status = "FINALIZED"
        elif strictly_done:
            effective_status = "COMPLETED"
        elif raw_status in ("FINALIZED", "COMPLETED"):
            effective_status = "HALTED" if st.get("is_blocked") else "IN_PROGRESS"
        else:
            effective_status = raw_status
        return {
            "run_id": data.get("run_id", f_stem),
            "run_name": data.get("run_name", f_stem),
            "company_id": data.get("company_id", ""),
            "company_name": data.get("company_name", ""),
            "company_code": data.get("company_code", ""),
            "run_date": data.get("run_date", ""),
            "reporting_currency": data.get("reporting_currency", "INR"),
            "denomination": data.get("denomination", "units"),
            "denomination_factor": data.get("denomination_factor", 1.0),
            "denomination_label": data.get("denomination_label", "Units"),
            "current_step": data.get("current_step", 1),
            "completed_steps": list(comp_steps),
            "status": effective_status,
            "is_completed": strictly_done,
            "is_finalized": effective_finalized,
            "is_audit_locked": effective_audit_locked,
            "audit_locked_by": data.get("audit_locked_by") or st.get("audit_locked_by"),
            "audit_locked_at": data.get("audit_locked_at") or st.get("audit_locked_at"),
            "audit_lock_comment": data.get("audit_lock_comment") or st.get("audit_lock_comment"),
            "comment_count": int(data.get("comment_count", len(st.get("audit_comments", []) or []))),
            "version": data.get("version", 1),
            "parent_run_id": data.get("parent_run_id", None),
            "entity_count": data.get("entity_count", 0),
            "created_at": data.get("created_at", ""),
            "updated_at": data.get("updated_at", ""),
        }

    def _get_or_load_summary(self, f: Path) -> Optional[Dict[str, Any]]:
        ws_key = str(self.workspaces_dir)
        f_key = (ws_key, str(f))
        mt = self._file_mtime_ns(f)
        with self._cache_lock:
            cached = self._summary_cache.get(f_key)
            if cached is not None and cached[0] == mt and mt > 0:
                return dict(cached[1])
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            summary = self._build_run_summary_dict(data, f.stem)
            with self._cache_lock:
                self._summary_cache[f_key] = (self._file_mtime_ns(f), summary)
            return dict(summary)
        except Exception:
            return None

    def _runs_dir(self, company_id: str) -> Path:
        cdir = self.company_manager._company_dir(company_id)
        runs_dir = cdir / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        return runs_dir

    RUN_NAME_MIN_LEN = 3
    RUN_NAME_MAX_LEN = 80
    RUN_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-&/()]*$")
    DISALLOWED_RUN_NAME_CHARS = set('<>:"\\|?*\t\r\n')

    @classmethod
    def normalize_run_name(cls, raw_name: Optional[str]) -> str:
        """Trims leading/trailing whitespace and collapses internal runs of spaces."""
        return re.sub(r"\s+", " ", str(raw_name or "").strip())

    def validate_and_normalize_run_name(self, company_id: str, raw_name: Optional[str]) -> str:
        """Validates user-defined Run Name rules and enforces per-company uniqueness."""
        raw_str = str(raw_name or "")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_str):
            raise ValueError("Run name cannot contain control characters or line breaks.")

        normalized = self.normalize_run_name(raw_str)
        if not normalized:
            raise ValueError("Run name is required.")
        if len(normalized) < self.RUN_NAME_MIN_LEN:
            raise ValueError(f"Run name must be at least {self.RUN_NAME_MIN_LEN} characters long.")
        if len(normalized) > self.RUN_NAME_MAX_LEN:
            raise ValueError(f"Run name cannot exceed {self.RUN_NAME_MAX_LEN} characters.")

        if normalized[0] in ("=", "+", "@", "-"):
            raise ValueError("Run name cannot start with a formula or symbol character (=, +, @, -).")

        if any(ch in self.DISALLOWED_RUN_NAME_CHARS for ch in normalized):
            raise ValueError('Run name cannot contain < > : " \\ | ? * characters.')

        if not self.RUN_NAME_PATTERN.fullmatch(normalized):
            raise ValueError(
                "Run name must start with a letter or number and may only contain letters, numbers, spaces, and - _ . & / ( )."
            )

        runs_dir = self._runs_dir(company_id)
        norm_lower = normalized.lower()
        for f in runs_dir.glob("*.json"):
            try:
                summary = self._get_or_load_summary(f)
                if not summary:
                    continue
                existing = self.normalize_run_name(summary.get("run_name", ""))
                if existing and existing.lower() == norm_lower:
                    raise ValueError(
                        f"A consolidation run named '{normalized}' already exists for this company. Run names must be unique."
                    )
            except ValueError:
                raise
            except Exception:
                continue

        return normalized

    def _get_next_run_number(self, company_id: str) -> int:
        runs_dir = self._runs_dir(company_id)
        max_num = 0
        for f in runs_dir.glob("*.json"):
            try:
                summary = self._get_or_load_summary(f)
                if not summary:
                    continue
                rid = str(summary.get("run_id") or f.stem)
                id_match = re.search(r"_run_(\d+)_", rid, re.IGNORECASE)
                if id_match:
                    max_num = max(max_num, int(id_match.group(1)))
                name = summary.get("run_name", "")
                name_match = re.search(r"-\s*Run\s+(\d+)\s*-", name, re.IGNORECASE)
                if name_match:
                    max_num = max(max_num, int(name_match.group(1)))
            except Exception:
                continue
        return max_num + 1

    def create_run(
        self,
        company_id: str,
        run_date: str,
        denomination: Optional[str] = "units",
        run_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates a fresh consolidation run record with a user-defined immutable name and unique run_id code."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        validated_run_name = self.validate_and_normalize_run_name(prof.company_id, run_name)

        clean_date = str(run_date).strip()
        if not clean_date:
            clean_date = datetime.now().strftime("%Y-%m-%d")

        norm_denom = normalize_denomination(denomination)
        denom_factor = get_denomination_factor(norm_denom)
        denom_label = get_denomination_label(norm_denom)

        runs_dir = self._runs_dir(prof.company_id)
        run_num = self._get_next_run_number(prof.company_id)
        date_slug = re.sub(r"[^0-9a-zA-Z]+", "", clean_date) or datetime.now().strftime("%Y%m%d")
        run_id = f"{prof.company_id}_run_{run_num}_{date_slug}"
        while (runs_dir / f"{run_id}.json").exists():
            run_num += 1
            run_id = f"{prof.company_id}_run_{run_num}_{date_slug}"

        run_name = validated_run_name

        hierarchy = prof.entity_hierarchy
        entity_count = len(hierarchy.entities) if (hierarchy and hierarchy.entities) else 1

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        coa_snap = prof.group_coa.model_copy(deep=True) if (prof.group_coa and prof.group_coa.items) else None
        bp_snap = (
            prof.statement_format_blueprint.model_copy(deep=True)
            if getattr(prof, "statement_format_blueprint", None) is not None
            else None
        )
        initial_state = ConsolidationState(
            company_id=prof.company_id,
            period=clean_date,
            coa_snapshot=coa_snap,
            format_blueprint_snapshot=bp_snap,
            rollup_total_placement=getattr(prof, "rollup_total_placement", "bottom") or "bottom",
            raw_tbs=[],
            current_step=1,
            completed_steps=[],
            is_blocked=False,
            error_message=None,
            denomination=norm_denom,
            denomination_factor=denom_factor
        )

        record = {
            "run_id": run_id,
            "run_name": run_name,
            "company_id": prof.company_id,
            "company_name": prof.company_name,
            "company_code": prof.company_code,
            "run_date": clean_date,
            "reporting_currency": prof.reporting_currency,
            "denomination": norm_denom,
            "denomination_factor": denom_factor,
            "denomination_label": denom_label,
            "current_step": 1,
            "completed_steps": [],
            "status": "IN_PROGRESS",
            "is_completed": False,
            "is_finalized": False,
            "is_audit_locked": False,
            "audit_locked_by": None,
            "audit_locked_at": None,
            "audit_lock_comment": None,
            "comment_count": 0,
            "version": 1,
            "parent_run_id": None,
            "entity_count": entity_count,
            "created_at": now_str,
            "updated_at": now_str,
            "state": initial_state.model_dump(),
        }

        runs_dir = self._runs_dir(prof.company_id)
        run_file = runs_dir / f"{run_id}.json"
        self._atomic_write_text(run_file, json.dumps(record, indent=2, ensure_ascii=False))
        with self._cache_lock:
            self._summary_cache[(str(self.workspaces_dir), str(run_file))] = (
                self._file_mtime_ns(run_file),
                self._build_run_summary_dict(record, run_file.stem),
            )
        return record

    def _resolve_run_file(self, run_id: str, company_id: Optional[str] = None) -> Optional[Path]:
        """Safely locates a run JSON file on disk while enforcing workspace containment."""
        safe_id = str(run_id or "").strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id or ".." in safe_id:
            return None
        if company_id:
            runs_dir = self._runs_dir(company_id)
            candidate = (runs_dir / f"{safe_id}.json").resolve()
            if not candidate.is_relative_to(runs_dir.resolve()):
                return None
            return candidate if candidate.exists() else None
        if self.workspaces_dir.exists():
            root_resolved = self.workspaces_dir.resolve()
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir():
                    rdir = (cdir / "runs").resolve()
                    candidate = (rdir / f"{safe_id}.json").resolve()
                    if candidate.is_relative_to(root_resolved) and candidate.exists():
                        return candidate
        return None

    def save_run_state(self, company_id: str, run_id: str, state: ConsolidationState) -> None:
        """Saves current state and updates execution status for a run."""
        run_file = self._resolve_run_file(run_id, company_id)
        if not run_file or not run_file.exists():
            return

        try:
            data = json.loads(run_file.read_text(encoding="utf-8"))
            data["current_step"] = state.current_step
            data["completed_steps"] = state.completed_steps
            if getattr(state, "denomination", None):
                data["denomination"] = state.denomination
                data["denomination_factor"] = getattr(state, "denomination_factor", 1.0)
                data["denomination_label"] = get_denomination_label(state.denomination)
            is_finalized = bool(getattr(state, "is_finalized", False))
            is_audit_locked = bool(getattr(state, "is_audit_locked", False))
            is_done = step_registry.is_pipeline_complete(state.completed_steps)
            if not is_done:
                if is_finalized:
                    is_finalized = False
                    state.is_finalized = False
                if is_audit_locked:
                    is_audit_locked = False
                    state.is_audit_locked = False
            if is_audit_locked and not is_finalized:
                is_finalized = True
                state.is_finalized = True
            data["is_finalized"] = is_finalized
            data["is_audit_locked"] = is_audit_locked
            data["audit_locked_by"] = getattr(state, "audit_locked_by", None)
            data["audit_locked_at"] = getattr(state, "audit_locked_at", None)
            data["audit_lock_comment"] = getattr(state, "audit_lock_comment", None)
            data["comment_count"] = len(getattr(state, "audit_comments", None) or [])
            data["is_completed"] = is_done
            if is_audit_locked and is_done:
                data["status"] = "FINALIZED"
            elif is_finalized and is_done:
                data["status"] = "FINALIZED"
            elif is_done:
                data["status"] = "COMPLETED"
            elif state.is_blocked:
                data["status"] = "HALTED"
            else:
                data["status"] = "IN_PROGRESS"
            data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            data["state"] = state.model_dump()
            self._atomic_write_text(run_file, json.dumps(data, indent=2, ensure_ascii=False))
            with self._cache_lock:
                self._summary_cache[(str(self.workspaces_dir), str(run_file))] = (
                    self._file_mtime_ns(run_file),
                    self._build_run_summary_dict(data, run_file.stem),
                )
        except Exception:
            pass

    def update_run_denomination(self, company_id: str, run_id: str, denomination: str) -> Optional[Dict[str, Any]]:
        """Updates the active run's presentation denomination and scales run metadata."""
        run_file = self._resolve_run_file(run_id, company_id)
        if not run_file or not run_file.exists():
            return None
        try:
            data = json.loads(run_file.read_text(encoding="utf-8"))
            norm_denom = normalize_denomination(denomination)
            denom_factor = get_denomination_factor(norm_denom)
            denom_label = get_denomination_label(norm_denom)
            data["denomination"] = norm_denom
            data["denomination_factor"] = denom_factor
            data["denomination_label"] = denom_label
            if "state" in data and isinstance(data["state"], dict):
                data["state"]["denomination"] = norm_denom
                data["state"]["denomination_factor"] = denom_factor
            data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._atomic_write_text(run_file, json.dumps(data, indent=2, ensure_ascii=False))
            with self._cache_lock:
                self._summary_cache[(str(self.workspaces_dir), str(run_file))] = (
                    self._file_mtime_ns(run_file),
                    self._build_run_summary_dict(data, run_file.stem),
                )
            return data
        except Exception:
            return None

    def create_revision(self, parent_run_id: str, company_id: Optional[str] = None) -> Dict[str, Any]:
        """Creates a versioned child revision of a finalized consolidation run for audit adjustments."""
        parent_rec = self.get_run(parent_run_id, company_id)
        if not parent_rec:
            raise ValueError(f"Parent run '{parent_run_id}' not found.")

        comp_id = parent_rec["company_id"]
        runs_dir = self._runs_dir(comp_id)

        # The root parent run_id is either parent_rec.get("parent_run_id") or parent_rec["run_id"]
        root_parent_id = parent_rec.get("parent_run_id") or parent_rec["run_id"]

        # Count all existing revisions derived from this root
        max_ver = max(1, int(parent_rec.get("version", 1)))
        for f in runs_dir.glob("*.json"):
            try:
                summary = self._get_or_load_summary(f)
                if summary and (summary.get("parent_run_id") == root_parent_id or summary.get("run_id") == root_parent_id):
                    max_ver = max(max_ver, int(summary.get("version", 1)))
            except Exception:
                continue

        next_ver = max_ver + 1

        # Generate new revision id and name
        base_name = re.sub(r"\s*\(v\d+\)$", "", parent_rec.get("run_name", root_parent_id))
        new_run_name = f"{base_name} (v{next_ver})"
        new_run_id = f"{root_parent_id}_v{next_ver}"

        # Copy state and unlock
        state_dict = dict(parent_rec.get("state", {}))
        if state_dict:
            state_dict["is_finalized"] = False
            state_dict["is_audit_locked"] = False
            state_dict["audit_locked_by"] = None
            state_dict["audit_locked_at"] = None
            state_dict["audit_lock_comment"] = None
            audit = list(state_dict.get("audit_trail", []))
            now_iso = datetime.now().isoformat()
            audit.append({
                "timestamp": now_iso,
                "action": "BRANCH_REVISION",
                "details": f"Unlocked and branched from finalized run '{parent_run_id}' as revision version {next_ver}."
            })
            state_dict["audit_trail"] = audit

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        total_steps = step_registry.get_total_steps()
        all_step_nums = list(range(1, total_steps + 1))
        child_record = {
            "run_id": new_run_id,
            "run_name": new_run_name,
            "company_id": comp_id,
            "company_name": parent_rec.get("company_name", ""),
            "company_code": parent_rec.get("company_code", ""),
            "run_date": parent_rec.get("run_date", ""),
            "reporting_currency": parent_rec.get("reporting_currency", "INR"),
            "denomination": parent_rec.get("denomination", "units"),
            "denomination_factor": parent_rec.get("denomination_factor", 1.0),
            "denomination_label": parent_rec.get("denomination_label", "Units"),
            "current_step": parent_rec.get("current_step", total_steps),
            "completed_steps": parent_rec.get("completed_steps", all_step_nums),
            "status": "IN_PROGRESS",
            "is_completed": False,
            "is_finalized": False,
            "is_audit_locked": False,
            "audit_locked_by": None,
            "audit_locked_at": None,
            "audit_lock_comment": None,
            "comment_count": len(state_dict.get("audit_comments", []) or []),
            "version": next_ver,
            "parent_run_id": root_parent_id,
            "entity_count": parent_rec.get("entity_count", 1),
            "created_at": now_str,
            "updated_at": now_str,
            "state": state_dict,
        }

        # Write child revision to disk
        run_file = runs_dir / f"{new_run_id}.json"
        run_file.write_text(json.dumps(child_record, indent=2, ensure_ascii=False), encoding="utf-8")

        # Ensure parent remains marked finalized on disk
        if not parent_rec.get("is_finalized"):
            parent_rec["is_finalized"] = True
            parent_rec["status"] = "FINALIZED"
            parent_file = runs_dir / f"{parent_run_id}.json"
            if parent_file.exists():
                try:
                    parent_file.write_text(json.dumps(parent_rec, indent=2, ensure_ascii=False), encoding="utf-8")
                except Exception:
                    pass

        return child_record

    def audit_lock_run(
        self,
        run_id: str,
        auditor_name: str,
        comment: str,
        company_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Applies an official Audit Lock seal to a completed run, permanently freezing numbers as a period baseline."""
        run_file = self._resolve_run_file(run_id, company_id)
        if not run_file or not run_file.exists():
            raise ValueError(f"Consolidation run '{run_id}' not found.")

        data = json.loads(run_file.read_text(encoding="utf-8"))
        state_dict = dict(data.get("state") or {})
        comp_steps = data.get("completed_steps", []) or state_dict.get("completed_steps", []) or []
        if not step_registry.is_pipeline_complete(comp_steps) or not state_dict.get("consolidated_tb"):
            raise ValueError(
                "Only a completed consolidation run with generated financial statements can receive the Audit Lock seal."
            )
        if data.get("is_audit_locked") or state_dict.get("is_audit_locked"):
            raise ValueError(f"Run '{run_id}' is already Audit-Locked.")

        clean_auditor = str(auditor_name or "").strip()
        clean_comment = str(comment or "").strip()
        if not clean_auditor:
            raise ValueError("Auditor / Sign-off name is required to apply the Audit Lock seal.")
        if not clean_comment:
            raise ValueError("Sign-off note is required to apply the Audit Lock seal.")

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        now_iso = datetime.now().isoformat()

        data["is_finalized"] = True
        data["is_completed"] = True
        data["is_audit_locked"] = True
        data["audit_locked_by"] = clean_auditor
        data["audit_locked_at"] = now_str
        data["audit_lock_comment"] = clean_comment
        data["status"] = "FINALIZED"
        data["updated_at"] = now_str

        comments_list = list(state_dict.get("audit_comments") or [])
        seal_comment = RunComment(
            id=f"cmt_{uuid.uuid4().hex[:10]}",
            author=clean_auditor,
            message=f"[Audit Lock Seal] {clean_comment}",
            created_at=now_str,
            context="AUDIT_LOCK",
        ).model_dump()
        comments_list.append(seal_comment)

        audit_trail = list(state_dict.get("audit_trail") or [])
        audit_trail.append({
            "timestamp": now_iso,
            "action": "AUDIT_LOCK_RUN",
            "details": f"Run permanently Audit-Locked by {clean_auditor}: {clean_comment}",
        })

        state_dict["is_finalized"] = True
        state_dict["is_audit_locked"] = True
        state_dict["audit_locked_by"] = clean_auditor
        state_dict["audit_locked_at"] = now_str
        state_dict["audit_lock_comment"] = clean_comment
        state_dict["audit_comments"] = comments_list
        state_dict["audit_trail"] = audit_trail
        data["comment_count"] = len(comments_list)
        data["state"] = state_dict

        run_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return data

    def add_run_comment(
        self,
        run_id: str,
        author: str,
        message: str,
        context: str = "AUDIT",
        company_id: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Appends a non-mutating review comment to any run (including finalized & Audit-Locked runs)."""
        run_file = self._resolve_run_file(run_id, company_id)
        if not run_file or not run_file.exists():
            raise ValueError(f"Consolidation run '{run_id}' not found.")

        clean_author = str(author or "").strip() or "Reviewer"
        clean_msg = str(message or "").strip()
        if not clean_msg:
            raise ValueError("Comment message cannot be empty.")

        data = json.loads(run_file.read_text(encoding="utf-8"))
        state_dict = dict(data.get("state") or {})
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        valid_ctx = context if context in ("AUDIT", "AUDIT_LOCK", "CASH_FLOW") else "AUDIT"
        comment_obj = RunComment(
            id=f"cmt_{uuid.uuid4().hex[:10]}",
            author=clean_author,
            message=clean_msg,
            created_at=now_str,
            context=valid_ctx,
        ).model_dump()

        comments_list = list(state_dict.get("audit_comments") or [])
        comments_list.append(comment_obj)
        state_dict["audit_comments"] = comments_list
        data["comment_count"] = len(comments_list)
        data["state"] = state_dict
        run_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return comment_obj, data

    @staticmethod
    def _remap_dict_keys(mapping: Any, map_code) -> Tuple[Any, bool]:
        if not isinstance(mapping, dict):
            return mapping, False
        changed = False
        out: Dict[str, Any] = {}
        for k, v in mapping.items():
            nk = map_code(k)
            if nk != k:
                changed = True
            if nk in out and isinstance(v, (int, float)) and isinstance(out[nk], (int, float)) and v == 0.0:
                continue
            out[nk] = v
        return out, changed

    @staticmethod
    def _remap_list_codes(items: Any, map_code) -> Tuple[Any, bool]:
        if not isinstance(items, list):
            return items, False
        changed = False
        out: List[str] = []
        seen = set()
        for item in items:
            ni = map_code(item)
            if ni != item:
                changed = True
            if ni not in seen:
                seen.add(ni)
                out.append(ni)
        return out, changed

    def reconcile_run_with_company(
        self,
        record: Dict[str, Any],
        profile: Any,
        code_rename_map: Optional[Dict[str, str]] = None,
        persist: bool = True,
    ) -> Tuple[Dict[str, Any], bool]:
        """Reconciles a run's entity codes and names against the active CompanyProfile without altering numbers or run_name."""
        if not record or not profile:
            return record, False

        hierarchy = getattr(profile, "entity_hierarchy", None)
        parent_code = (
            (hierarchy.parent_code if hierarchy and getattr(hierarchy, "parent_code", None) else None)
            or getattr(profile, "company_code", None)
            or getattr(profile, "company_id", None)
            or ""
        ).strip()
        parent_name = (getattr(profile, "company_name", None) or parent_code).strip()

        hierarchy_codes: List[str] = []
        name_map: Dict[str, str] = {}
        if hierarchy and getattr(hierarchy, "entities", None):
            for ent in hierarchy.entities.values():
                ec = str(ent.entity_code).strip()
                hierarchy_codes.append(ec)
                is_parent = getattr(ent, "consolidation_method", "") == "Parent" or getattr(ent, "parent_entity_code", None) is None
                name_map[ec.upper()] = parent_name if is_parent else (ent.entity_name or ec)
        if parent_code:
            name_map[parent_code.upper()] = parent_name
            if parent_code not in hierarchy_codes:
                hierarchy_codes.insert(0, parent_code)

        hierarchy_upper = {c.upper() for c in hierarchy_codes}
        canonical_by_upper = {c.upper(): c for c in hierarchy_codes}

        state = record.get("state")
        if not isinstance(state, dict):
            state = {}

        raw_tbs = state.get("raw_tbs") or []
        tb_codes = [str(tb.get("entity_code") or "").strip() for tb in raw_tbs if isinstance(tb, dict) and tb.get("entity_code")]
        tb_codes_upper = {c.upper() for c in tb_codes}

        # Build effective upper->target rename map
        upper_map: Dict[str, str] = {}
        if code_rename_map:
            for old_c, new_c in code_rename_map.items():
                oc = str(old_c or "").strip()
                nc = str(new_c or "").strip()
                if oc and nc and oc.upper() != nc.upper():
                    upper_map[oc.upper()] = nc

        # Auto-detect drifted legacy parent code when no explicit map covers it
        if parent_code and parent_code.upper() not in tb_codes_upper:
            gw_parent = str((state.get("goodwill_schedule") or {}).get("parent_entity_code") or "").strip()
            ctb_parent = str((state.get("consolidated_tb") or {}).get("parent_entity_code") or "").strip()
            run_cc = str(record.get("company_code") or "").strip()
            for cand in (run_cc, gw_parent, ctb_parent):
                if cand and cand.upper() != parent_code.upper() and cand.upper() not in hierarchy_upper:
                    if cand.upper() not in upper_map:
                        upper_map[cand.upper()] = parent_code

            if not upper_map and tb_codes:
                orphans = [c for c in tb_codes if c.upper() not in hierarchy_upper]
                if len(orphans) == 1:
                    upper_map[orphans[0].upper()] = parent_code

        def map_code(val: Any) -> Any:
            if val is None:
                return None
            s = str(val).strip()
            if not s:
                return val
            u = s.upper()
            if u in upper_map:
                return upper_map[u]
            if u in canonical_by_upper:
                return canonical_by_upper[u]
            return s

        changed = False

        # 1. Top-level metadata (preserve run_name strictly!)
        if parent_name and record.get("company_name") != parent_name:
            record["company_name"] = parent_name
            changed = True
        if parent_code and record.get("company_code") != parent_code:
            record["company_code"] = parent_code
            changed = True
        expected_ent_count = len(hierarchy.entities) if (hierarchy and getattr(hierarchy, "entities", None)) else 1
        if record.get("entity_count") != expected_ent_count:
            record["entity_count"] = expected_ent_count
            changed = True

        # 2. Raw TBs, Validation Results, Standardized TBs, Mapping Decisions, Translated TBs
        for tb in raw_tbs:
            if not isinstance(tb, dict):
                continue
            new_ec = map_code(tb.get("entity_code"))
            if new_ec != tb.get("entity_code"):
                tb["entity_code"] = new_ec
                changed = True
            target_name = name_map.get(str(new_ec or "").upper())
            if target_name and tb.get("entity_name") != target_name:
                tb["entity_name"] = target_name
                changed = True
            for row in (tb.get("rows") or []):
                if not isinstance(row, dict):
                    continue
                for cp_field in ("ic_counterparty_code", "ic_counterparty"):
                    cp_val = row.get(cp_field)
                    if cp_val and str(cp_val).strip().upper() in upper_map:
                        row[cp_field] = upper_map[str(cp_val).strip().upper()]
                        changed = True

        for lst_key in ("validation_results", "standardized_tbs", "mapping_decisions", "translated_tbs", "hitl_pending_reviews"):
            for item in (state.get(lst_key) or []):
                if not isinstance(item, dict):
                    continue
                if "entity_code" in item:
                    new_ec = map_code(item.get("entity_code"))
                    if new_ec != item.get("entity_code"):
                        item["entity_code"] = new_ec
                        changed = True
                    if "entity_name" in item and new_ec:
                        target_name = name_map.get(str(new_ec).upper())
                        if target_name and item.get("entity_name") != target_name:
                            item["entity_name"] = target_name
                            changed = True
                for sub_row in (item.get("rows") or []):
                    if not isinstance(sub_row, dict):
                        continue
                    if "entity_code" in sub_row:
                        nr_ec = map_code(sub_row.get("entity_code"))
                        if nr_ec != sub_row.get("entity_code"):
                            sub_row["entity_code"] = nr_ec
                            changed = True
                    for cp_field in ("ic_counterparty_code", "ic_counterparty"):
                        cp_val = sub_row.get(cp_field)
                        if cp_val and str(cp_val).strip().upper() in upper_map:
                            sub_row[cp_field] = upper_map[str(cp_val).strip().upper()]
                            changed = True

        # 3. Elimination Result
        elim = state.get("elimination_result")
        if isinstance(elim, dict):
            for p in (elim.get("pairs") or []):
                if isinstance(p, dict):
                    for k in ("entity_code", "counterparty_code"):
                        nv = map_code(p.get(k))
                        if nv != p.get(k):
                            p[k] = nv
                            changed = True
                    for cand in (p.get("candidates") or []):
                        if isinstance(cand, dict) and "entity_code" in cand:
                            nv = map_code(cand.get("entity_code"))
                            if nv != cand.get("entity_code"):
                                cand["entity_code"] = nv
                                changed = True
            for v in (elim.get("vouchers") or []):
                if isinstance(v, dict):
                    for k in ("entity_code", "counterparty_code"):
                        nv = map_code(v.get(k))
                        if nv != v.get(k):
                            v[k] = nv
                            changed = True
                    if isinstance(v.get("entity_allocations"), dict):
                        new_alloc, c1 = self._remap_dict_keys(v["entity_allocations"], map_code)
                        if c1:
                            v["entity_allocations"] = new_alloc
                            changed = True
            if isinstance(elim.get("matrix"), dict):
                new_mat: Dict[str, Any] = {}
                mat_changed = False
                for ok, inner in elim["matrix"].items():
                    nok = map_code(ok)
                    if nok != ok:
                        mat_changed = True
                    if isinstance(inner, dict):
                        n_inner, c_in = self._remap_dict_keys(inner, map_code)
                        if c_in:
                            mat_changed = True
                        new_mat[nok] = n_inner
                    else:
                        new_mat[nok] = inner
                if mat_changed:
                    elim["matrix"] = new_mat
                    changed = True
            for emr in (elim.get("exception_matrix_rows") or []):
                if isinstance(emr, dict):
                    for k in ("entity_code", "counterparty_code"):
                        nv = map_code(emr.get(k))
                        if nv != emr.get(k):
                            emr[k] = nv
                            changed = True

        for uic in (state.get("uploaded_ic_pairs") or []):
            if isinstance(uic, dict):
                for k in ("entity_code", "counterparty_code"):
                    if k in uic:
                        nv = map_code(uic.get(k))
                        if nv != uic.get(k):
                            uic[k] = nv
                            changed = True

        # 4. Goodwill Schedule
        gw = state.get("goodwill_schedule")
        if isinstance(gw, dict):
            if "parent_entity_code" in gw:
                np = map_code(gw.get("parent_entity_code"))
                if np != gw.get("parent_entity_code"):
                    gw["parent_entity_code"] = np
                    changed = True
            if isinstance(gw.get("entities"), list):
                n_ents, c_e = self._remap_list_codes(gw["entities"], map_code)
                if c_e:
                    gw["entities"] = n_ents
                    changed = True
            for adj in (gw.get("adjustments") or []):
                if isinstance(adj, dict) and isinstance(adj.get("amounts_by_entity"), dict):
                    n_amt, c_a = self._remap_dict_keys(adj["amounts_by_entity"], map_code)
                    if c_a:
                        adj["amounts_by_entity"] = n_amt
                        changed = True
            if isinstance(gw.get("data_by_entity"), dict):
                new_dbe: Dict[str, Any] = {}
                dbe_changed = False
                for ek, edata in gw["data_by_entity"].items():
                    nek = map_code(ek)
                    if nek != ek:
                        dbe_changed = True
                    if isinstance(edata, dict):
                        if edata.get("entity_code") != nek:
                            edata["entity_code"] = nek
                            dbe_changed = True
                        target_name = name_map.get(str(nek).upper())
                        if target_name and edata.get("entity_name") != target_name:
                            edata["entity_name"] = target_name
                            dbe_changed = True
                    new_dbe[nek] = edata
                if dbe_changed:
                    gw["data_by_entity"] = new_dbe
                    changed = True

        # 5 & 6. Helper to remap Consolidated TB + Financial Statements dicts (top-level + audit_versions)
        def _remap_ctb_dict(ctb_obj: Any) -> bool:
            if not isinstance(ctb_obj, dict):
                return False
            loc_changed = False
            if ctb_obj.get("parent_entity_code"):
                np = map_code(ctb_obj.get("parent_entity_code"))
                if np != ctb_obj.get("parent_entity_code"):
                    ctb_obj["parent_entity_code"] = np
                    loc_changed = True
            elif parent_code:
                ctb_obj["parent_entity_code"] = parent_code
                loc_changed = True
            for lk in ("entity_codes", "subsidiary_codes"):
                if isinstance(ctb_obj.get(lk), list):
                    nl, cl = self._remap_list_codes(ctb_obj[lk], map_code)
                    if cl:
                        ctb_obj[lk] = nl
                        loc_changed = True
            for row in (ctb_obj.get("rows") or []):
                if not isinstance(row, dict):
                    continue
                for dk in ("entity_balances", "entity_eliminations", "entity_translated_amounts", "eliminations_by_entity", "entity_journal_adjustments"):
                    if isinstance(row.get(dk), dict):
                        nd, cd = self._remap_dict_keys(row[dk], map_code)
                        if cd:
                            row[dk] = nd
                            loc_changed = True
                for jref in (row.get("journal_entry_refs") or []):
                    if isinstance(jref, dict) and jref.get("entity_scope") and str(jref["entity_scope"]).upper() != "GROUP":
                        nsc = map_code(jref["entity_scope"])
                        if nsc != jref["entity_scope"]:
                            jref["entity_scope"] = nsc
                            loc_changed = True
            return loc_changed

        def _remap_fs_dict(fs_obj: Any) -> bool:
            if not isinstance(fs_obj, dict) or not upper_map:
                return False
            loc_changed = False
            def _map_fs_val_key(k: Any) -> Any:
                ks = str(k)
                for old_u, new_c in upper_map.items():
                    if ks.upper() == old_u:
                        return new_c
                    if ks.upper() == f"{old_u} ELIM":
                        return f"{new_c} Elim"
                    if ks.upper() == f"{old_u}_ELIM":
                        return f"{new_c}_elim"
                    if ks.upper() == f"{old_u}_NET":
                        return f"{new_c}_net"
                return k
            for stmt_key in ("balance_sheet", "profit_and_loss"):
                stmt = fs_obj.get(stmt_key)
                if isinstance(stmt, dict):
                    if isinstance(stmt.get("columns"), list):
                        new_cols = []
                        col_chg = False
                        for c_hdr in stmt["columns"]:
                            nc_hdr = _map_fs_val_key(c_hdr)
                            if nc_hdr != c_hdr:
                                col_chg = True
                            new_cols.append(nc_hdr)
                        if col_chg:
                            stmt["columns"] = new_cols
                            loc_changed = True
                    for r in (stmt.get("rows") or []):
                        if isinstance(r, dict) and isinstance(r.get("values"), dict):
                            nv, cv = self._remap_dict_keys(r["values"], _map_fs_val_key)
                            if cv:
                                r["values"] = nv
                                loc_changed = True
            return loc_changed

        if _remap_ctb_dict(state.get("consolidated_tb")):
            changed = True
        if _remap_fs_dict(state.get("financial_statements")):
            changed = True

        # 6b. Step 6B Journal Entries & Audit Version Snapshots
        for je in (state.get("journal_entries") or []):
            if isinstance(je, dict) and je.get("entity_scope") and str(je["entity_scope"]).upper() != "GROUP":
                nsc = map_code(je["entity_scope"])
                if nsc != je["entity_scope"]:
                    je["entity_scope"] = nsc
                    changed = True
        audit_vers = state.get("audit_versions")
        if isinstance(audit_vers, dict):
            for snap in audit_vers.values():
                if not isinstance(snap, dict):
                    continue
                if _remap_ctb_dict(snap.get("consolidated_tb")):
                    changed = True
                if _remap_fs_dict(snap.get("financial_statements")):
                    changed = True

        # 7. Recompute missing_prerequisites & clear stale missing-TB blockers when resolved
        updated_tb_upper = {str(tb.get("entity_code") or "").strip().upper() for tb in raw_tbs if isinstance(tb, dict) and tb.get("entity_code")}
        missing_ents = [c for c in hierarchy_codes if c.upper() not in updated_tb_upper]
        if not missing_ents:
            old_mp = state.get("missing_prerequisites") or []
            new_mp = [m for m in old_mp if not str(m).startswith("Missing Trial Balance for")]
            if new_mp != old_mp:
                state["missing_prerequisites"] = new_mp
                changed = True
            old_rem = state.get("remediation_items") or []
            new_rem = [r for r in old_rem if "missing trial balance" not in str(r).lower()]
            if new_rem != old_rem:
                state["remediation_items"] = new_rem
                changed = True
            if state.get("halted_node") == "validator" and state.get("error_message") and "missing" in str(state.get("error_message")).lower():
                state["is_blocked"] = False
                state["halted_node"] = None
                state["error_message"] = None
                changed = True

        if changed:
            record["state"] = state
            if persist and record.get("run_id"):
                run_file = self._resolve_run_file(record["run_id"], profile.company_id)
                if run_file and run_file.exists():
                    try:
                        run_file.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
                    except Exception:
                        pass

        return record, changed

    def propagate_company_changes(self, profile: Any, code_rename_map: Optional[Dict[str, str]] = None) -> int:
        """Propagates CompanyProfile entity code and name updates across all persisted runs for that company."""
        if not profile:
            return 0
        runs_dir = self._runs_dir(profile.company_id)
        updated_count = 0
        for f in runs_dir.glob("*.json"):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
                _, changed = self.reconcile_run_with_company(
                    rec,
                    profile,
                    code_rename_map=code_rename_map,
                    persist=True,
                )
                if changed:
                    updated_count += 1
            except Exception:
                continue
        return updated_count

    def get_run(self, run_id: str, company_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Retrieves a full run record by run_id."""
        run_file = self._resolve_run_file(run_id, company_id)
        if run_file and run_file.exists():
            try:
                return json.loads(run_file.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def list_runs(self, company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists all consolidation runs sorted chronologically (newest first), reconciling drifted profiles."""
        runs: List[Dict[str, Any]] = []

        dirs_to_scan = []
        if company_id:
            try:
                dirs_to_scan.append(self._runs_dir(company_id))
            except Exception:
                pass
        elif self.workspaces_dir.exists():
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir() and (cdir / "runs").is_dir():
                    dirs_to_scan.append(cdir / "runs")

        prof_cache: Dict[str, Any] = {}
        for rdir in dirs_to_scan:
            for f in rdir.glob("*.json"):
                try:
                    summary = self._get_or_load_summary(f)
                    if not summary:
                        continue
                    cid = str(summary.get("company_id") or rdir.parent.name).strip()
                    if cid and cid not in prof_cache:
                        prof_cache[cid] = self.company_manager.get_company(cid)
                    prof = prof_cache.get(cid)
                    if prof and (
                        summary.get("company_code") != prof.company_code
                        or summary.get("company_name") != prof.company_name
                    ):
                        data = json.loads(f.read_text(encoding="utf-8"))
                        data, _ = self.reconcile_run_with_company(data, prof, persist=True)
                        summary = self._build_run_summary_dict(data, f.stem)
                        with self._cache_lock:
                            self._summary_cache[(str(self.workspaces_dir), str(f))] = (
                                self._file_mtime_ns(f),
                                summary,
                            )
                    runs.append(summary)
                except Exception:
                    continue

        return sorted(runs, key=lambda x: (x.get("created_at") or "", x.get("run_name") or ""), reverse=True)


run_manager = RunManager()
