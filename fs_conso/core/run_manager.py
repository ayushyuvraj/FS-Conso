"""Consolidation Run persistence and lifecycle manager."""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from fs_conso.agent.state import ConsolidationState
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

    def _runs_dir(self, company_id: str) -> Path:
        cdir = self.company_manager._company_dir(company_id)
        runs_dir = cdir / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        return runs_dir

    def _get_next_run_number(self, company_id: str) -> int:
        runs_dir = self._runs_dir(company_id)
        max_num = 0
        for f in runs_dir.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                name = data.get("run_name", "")
                match = re.search(r"-\s*Run\s+(\d+)\s*-", name, re.IGNORECASE)
                if match:
                    max_num = max(max_num, int(match.group(1)))
            except Exception:
                continue
        return max_num + 1

    def create_run(self, company_id: str, run_date: str, denomination: Optional[str] = "units") -> Dict[str, Any]:
        """Creates a fresh consolidation run record with sequential naming and initialized state."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        clean_date = str(run_date).strip()
        if not clean_date:
            clean_date = datetime.now().strftime("%Y-%m-%d")

        norm_denom = normalize_denomination(denomination)
        denom_factor = get_denomination_factor(norm_denom)
        denom_label = get_denomination_label(norm_denom)

        run_num = self._get_next_run_number(prof.company_id)
        run_name = f"{prof.company_name} - Run {run_num} - {clean_date}"
        
        # Clean slug for filename
        date_slug = re.sub(r"[^0-9a-zA-Z]+", "", clean_date)
        run_id = f"{prof.company_id}_run_{run_num}_{date_slug}"

        hierarchy = prof.entity_hierarchy
        entity_count = len(hierarchy.entities) if (hierarchy and hierarchy.entities) else 1

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        initial_state = ConsolidationState(
            company_id=prof.company_id,
            period=clean_date,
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
            "version": 1,
            "parent_run_id": None,
            "entity_count": entity_count,
            "created_at": now_str,
            "updated_at": now_str,
            "state": initial_state.model_dump(),
        }

        runs_dir = self._runs_dir(prof.company_id)
        run_file = runs_dir / f"{run_id}.json"
        run_file.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        return record

    def save_run_state(self, company_id: str, run_id: str, state: ConsolidationState) -> None:
        """Saves current state and updates execution status for a run."""
        runs_dir = self._runs_dir(company_id)
        run_file = runs_dir / f"{run_id}.json"
        if not run_file.exists():
            # If not found directly, attempt search across workspaces
            found = False
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir() and (cdir / "runs" / f"{run_id}.json").exists():
                    run_file = cdir / "runs" / f"{run_id}.json"
                    found = True
                    break
            if not found:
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
            is_done = step_registry.is_pipeline_complete(state.completed_steps)
            if is_finalized and not is_done:
                is_finalized = False
                state.is_finalized = False
            data["is_finalized"] = is_finalized
            data["is_completed"] = is_done
            if is_finalized and is_done:
                data["status"] = "FINALIZED"
            elif is_done:
                data["status"] = "COMPLETED"
            elif state.is_blocked:
                data["status"] = "HALTED"
            else:
                data["status"] = "IN_PROGRESS"
            data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            data["state"] = state.model_dump()
            run_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def update_run_denomination(self, company_id: str, run_id: str, denomination: str) -> Optional[Dict[str, Any]]:
        """Updates the active run's presentation denomination and scales run metadata."""
        runs_dir = self._runs_dir(company_id)
        run_file = runs_dir / f"{run_id}.json"
        if not run_file.exists():
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir() and (cdir / "runs" / f"{run_id}.json").exists():
                    run_file = cdir / "runs" / f"{run_id}.json"
                    break
        if not run_file.exists():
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
            run_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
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
                rec_data = json.loads(f.read_text(encoding="utf-8"))
                if rec_data.get("parent_run_id") == root_parent_id or rec_data.get("run_id") == root_parent_id:
                    max_ver = max(max_ver, int(rec_data.get("version", 1)))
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

    def get_run(self, run_id: str, company_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Retrieves a full run record by run_id."""
        if company_id:
            runs_dir = self._runs_dir(company_id)
            run_file = runs_dir / f"{run_id}.json"
            if run_file.exists():
                try:
                    return json.loads(run_file.read_text(encoding="utf-8"))
                except Exception:
                    return None

        # Search all workspaces if company_id is omitted or not found
        if self.workspaces_dir.exists():
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir():
                    candidate = cdir / "runs" / f"{run_id}.json"
                    if candidate.exists():
                        try:
                            return json.loads(candidate.read_text(encoding="utf-8"))
                        except Exception:
                            return None
        return None

    def list_runs(self, company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists all consolidation runs sorted chronologically (newest first)."""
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

        for rdir in dirs_to_scan:
            for f in rdir.glob("*.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    comp_steps = data.get("completed_steps", []) or []
                    strictly_done = step_registry.is_pipeline_complete(comp_steps)
                    raw_finalized = bool(data.get("is_finalized", False))
                    effective_finalized = raw_finalized and strictly_done
                    raw_status = data.get("status", "IN_PROGRESS")
                    if effective_finalized:
                        effective_status = "FINALIZED"
                    elif strictly_done:
                        effective_status = "COMPLETED"
                    elif raw_status in ("FINALIZED", "COMPLETED"):
                        effective_status = "HALTED" if (data.get("state") or {}).get("is_blocked") else "IN_PROGRESS"
                    else:
                        effective_status = raw_status
                    runs.append({
                        "run_id": data.get("run_id", f.stem),
                        "run_name": data.get("run_name", f.stem),
                        "company_id": data.get("company_id", ""),
                        "company_name": data.get("company_name", ""),
                        "company_code": data.get("company_code", ""),
                        "run_date": data.get("run_date", ""),
                        "reporting_currency": data.get("reporting_currency", "INR"),
                        "denomination": data.get("denomination", "units"),
                        "denomination_factor": data.get("denomination_factor", 1.0),
                        "denomination_label": data.get("denomination_label", "Units"),
                        "current_step": data.get("current_step", 1),
                        "completed_steps": comp_steps,
                        "status": effective_status,
                        "is_completed": strictly_done,
                        "is_finalized": effective_finalized,
                        "version": data.get("version", 1),
                        "parent_run_id": data.get("parent_run_id", None),
                        "entity_count": data.get("entity_count", 0),
                        "created_at": data.get("created_at", ""),
                        "updated_at": data.get("updated_at", ""),
                    })
                except Exception:
                    continue

        return sorted(runs, key=lambda x: (x.get("created_at") or "", x.get("run_name") or ""), reverse=True)


run_manager = RunManager()
