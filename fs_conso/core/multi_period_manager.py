"""Persistence & read-only run discovery manager for Multi-Period Comparisons."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fs_conso.core.company_manager import CompanyManager, company_manager as default_company_manager
from fs_conso.core.run_manager import RunManager, run_manager as default_run_manager
from fs_conso.models.denomination import normalize_denomination
from fs_conso.models.multi_period import MultiPeriodComparison, PeriodColumn


_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


class MultiPeriodManager:
    """Manages saved Multi-Period Comparisons per company with strict read-only run access."""

    def __init__(
        self,
        company_mgr: Optional[CompanyManager] = None,
        run_mgr: Optional[RunManager] = None,
    ):
        self.company_manager = company_mgr or default_company_manager
        self.run_manager = run_mgr or default_run_manager
        self.workspaces_dir = self.company_manager.workspaces_dir

    @property
    def _use_remote(self) -> bool:
        return bool(getattr(self.company_manager, "_use_remote", False))

    @property
    def _storage(self):
        return getattr(self.company_manager, "_storage", None)

    @staticmethod
    def _validate_comparison_id(comparison_id: str) -> str:
        clean = str(comparison_id or "").strip()
        if not clean or ".." in clean or not _SAFE_ID_RE.match(clean):
            raise ValueError(f"Invalid comparison_id '{comparison_id}'.")
        return clean

    def _comparisons_dir(self, company_id: str) -> Path:
        prof = self.company_manager.get_company(company_id)
        resolved_id = prof.company_id if prof else company_id
        cdir = self.company_manager._company_dir(resolved_id)
        comp_dir = (cdir / "comparisons").resolve()
        if not comp_dir.is_relative_to(cdir.resolve()):
            raise ValueError("Directory traversal detected in comparisons path.")
        if not self._use_remote:
            comp_dir.mkdir(parents=True, exist_ok=True)
        return comp_dir

    def _comparison_file(self, company_id: str, comparison_id: str) -> Path:
        comp_dir = self._comparisons_dir(company_id)
        safe_id = self._validate_comparison_id(comparison_id)
        fpath = (comp_dir / f"{safe_id}.json").resolve()
        if not fpath.is_relative_to(comp_dir.resolve()):
            raise ValueError("Directory traversal detected in comparison filename.")
        return fpath

    def list_eligible_runs(self, company_id: str) -> List[Dict[str, Any]]:
        """Lists all completed/finalized runs (read-only) that contain statement or consolidated TB data."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            return []

        summaries = self.run_manager.list_runs(prof.company_id)
        eligible: List[Dict[str, Any]] = []
        for s in summaries:
            run_id = s.get("run_id")
            if not run_id:
                continue
            rec = self.run_manager.get_run(run_id, prof.company_id)
            if not rec:
                continue
            run_status = str(rec.get("status") or "").upper()
            if run_status not in ("COMPLETED", "FINALIZED") and not (rec.get("is_completed") or rec.get("is_finalized")):
                continue
            state_dict = rec.get("state") or {}
            fs = state_dict.get("financial_statements") or {}
            has_ctb = bool(state_dict.get("consolidated_tb"))
            has_bs = bool(fs.get("balance_sheet")) or has_ctb
            has_pl = bool(fs.get("profit_and_loss")) or has_ctb
            if not (has_bs or has_pl):
                continue

            entity_codes: List[str] = []
            if fs.get("balance_sheet") and isinstance(fs["balance_sheet"].get("columns"), list):
                cols = fs["balance_sheet"]["columns"]
                if "Total Entities" in cols:
                    entity_codes = [str(c) for c in cols[2 : cols.index("Total Entities")]]
            elif has_ctb and isinstance(state_dict["consolidated_tb"], dict):
                entity_codes = [str(c) for c in (state_dict["consolidated_tb"].get("entity_codes") or [])]

            eligible.append({
                "run_id": rec.get("run_id", run_id),
                "run_name": rec.get("run_name", run_id),
                "run_date": rec.get("run_date", ""),
                "version": rec.get("version", 1),
                "parent_run_id": rec.get("parent_run_id"),
                "status": rec.get("status", "COMPLETED"),
                "is_finalized": bool(rec.get("is_finalized", False)),
                "reporting_currency": rec.get("reporting_currency", prof.reporting_currency),
                "denomination": rec.get("denomination", "units"),
                "entity_codes": entity_codes,
                "entity_count": len(entity_codes) or rec.get("entity_count", 1),
                "has_bs": has_bs,
                "has_pl": has_pl,
                "created_at": rec.get("created_at", ""),
                "updated_at": rec.get("updated_at", ""),
            })

        return eligible

    def _next_comparison_id(self, company_id: str) -> str:
        prof = self.company_manager.get_company(company_id)
        prefix = re.sub(r"[^a-zA-Z0-9_-]+", "_", (prof.company_id if prof else company_id)).strip("_") or "comp"
        max_num = 0
        if self._use_remote:
            for _, doc_key, _ in self._storage.list_docs("comparison", prof.company_id if prof else company_id):
                m = re.search(r"_cmp_(\d+)$", doc_key)
                if m:
                    max_num = max(max_num, int(m.group(1)))
            return f"{prefix}_cmp_{max_num + 1}"

        comp_dir = self._comparisons_dir(company_id)
        for f in comp_dir.glob("*.json"):
            m = re.search(r"_cmp_(\d+)$", f.stem)
            if m:
                max_num = max(max_num, int(m.group(1)))
        return f"{prefix}_cmp_{max_num + 1}"

    @staticmethod
    def format_period_label(cutoff_date: str, fallback: str = "Period") -> str:
        raw = str(cutoff_date or "").strip()
        if not raw:
            return fallback
        if re.match(r"^\d{4}-\d{2}-\d{2}\s+00:00:00$", raw):
            raw = raw.split()[0]
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y"):
            try:
                dt = datetime.strptime(raw, fmt)
                return dt.strftime("%d %b %Y")
            except ValueError:
                continue
        return raw

    @staticmethod
    def normalize_cutoff_date(raw_date: str) -> str:
        raw = str(raw_date or "").strip()
        if not raw:
            return ""
        if re.match(r"^\d{4}-\d{2}-\d{2}\s+00:00:00$", raw):
            raw = raw.split()[0]
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y", "%b %Y", "%B %Y"):
            try:
                dt = datetime.strptime(raw, fmt)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue
        m_fy = re.search(r"(?:FY|fy)?\s*(\d{2,4})", raw)
        if m_fy and len(m_fy.group(1)) == 4:
            return f"{m_fy.group(1)}-03-31"
        return raw

    def create_comparison(
        self,
        company_id: str,
        title: Optional[str] = None,
        run_ids: Optional[List[str]] = None,
        denomination: str = "units",
        sort_order: str = "DESC",
    ) -> MultiPeriodComparison:
        """Creates and saves a new isolated Multi-Period Comparison record."""
        prof = self.company_manager.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        comp_id = self._next_comparison_id(prof.company_id)
        periods: List[PeriodColumn] = []
        eligible_map = {r["run_id"]: r for r in self.list_eligible_runs(prof.company_id)}

        for idx, rid in enumerate(run_ids or []):
            r_meta = eligible_map.get(rid)
            if not r_meta:
                rec = self.run_manager.get_run(rid, prof.company_id)
                if not rec:
                    raise ValueError(f"Consolidation run '{rid}' not found for '{prof.company_name}'.")
                r_meta = {
                    "run_id": rec["run_id"],
                    "run_name": rec.get("run_name", rid),
                    "run_date": rec.get("run_date", ""),
                    "version": rec.get("version", 1),
                    "status": rec.get("status", "COMPLETED"),
                }

            base_lbl = self.format_period_label(r_meta.get("run_date", ""), fallback=r_meta.get("run_name", rid))
            ver = int(r_meta.get("version") or 1)
            label = f"{base_lbl} (v{ver})" if ver > 1 else base_lbl
            periods.append(
                PeriodColumn(
                    column_id=f"col_run_{idx + 1}_{re.sub(r'[^a-zA-Z0-9]+', '_', rid)}",
                    source_type="RUN",
                    label=label,
                    cutoff_date=self.normalize_cutoff_date(r_meta.get("run_date", "")),
                    display_order=idx,
                    run_id=rid,
                    run_name=r_meta.get("run_name"),
                    run_version=ver,
                    run_status=r_meta.get("status"),
                )
            )

        # Disambiguate identical labels (e.g., two runs on same cutoff date)
        self._disambiguate_labels(periods)

        clean_title = str(title or "").strip()
        if not clean_title:
            if len(periods) >= 2:
                clean_title = f"{prof.company_code or prof.company_name} Comparative Statements"
            else:
                clean_title = f"{prof.company_code or prof.company_name} Multi-Period Analysis"

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        comp = MultiPeriodComparison(
            comparison_id=comp_id,
            company_id=prof.company_id,
            company_name=prof.company_name,
            company_code=prof.company_code,
            reporting_currency=prof.reporting_currency or "INR",
            title=clean_title,
            sort_order="ASC" if str(sort_order).upper() == "ASC" else "DESC",
            denomination=normalize_denomination(denomination),
            periods=periods,
            created_at=now_str,
            updated_at=now_str,
        )
        self.save_comparison(comp)
        return comp

    @staticmethod
    def _disambiguate_labels(periods: List[PeriodColumn]) -> None:
        counts: Dict[str, int] = {}
        for p in periods:
            counts[p.label] = counts.get(p.label, 0) + 1
        seen: Dict[str, int] = {}
        for p in periods:
            if counts.get(p.label, 0) > 1:
                seen[p.label] = seen.get(p.label, 0) + 1
                if p.source_type == "RUN" and p.run_id:
                    m = re.search(r"_run_(\d+)", p.run_id)
                    tag = f"Run {m.group(1)}" if m else f"#{seen[p.label]}"
                    p.label = f"{p.label} · {tag}"
                else:
                    p.label = f"{p.label} · #{seen[p.label]}"

    def save_comparison(self, comparison: MultiPeriodComparison) -> MultiPeriodComparison:
        comparison.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload = comparison.model_dump(mode="json")
        if self._use_remote:
            safe_id = self._validate_comparison_id(comparison.comparison_id)
            self._storage.put_doc("comparison", comparison.company_id, safe_id, payload)
            return comparison
        fpath = self._comparison_file(comparison.company_id, comparison.comparison_id)
        fpath.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return comparison

    def get_comparison(
        self,
        comparison_id: str,
        company_id: Optional[str] = None,
    ) -> Optional[MultiPeriodComparison]:
        safe_id = self._validate_comparison_id(comparison_id)
        if self._use_remote:
            if company_id:
                data = self._storage.get_doc("comparison", company_id, safe_id)
                if data:
                    try:
                        return MultiPeriodComparison(**data)
                    except Exception:
                        return None
            for _, doc_key, data in self._storage.list_docs("comparison"):
                if doc_key == safe_id:
                    try:
                        return MultiPeriodComparison(**data)
                    except Exception:
                        return None
            return None

        if company_id:
            try:
                fpath = self._comparison_file(company_id, safe_id)
                if fpath.exists():
                    data = json.loads(fpath.read_text(encoding="utf-8"))
                    return MultiPeriodComparison(**data)
            except Exception:
                return None

        if self.workspaces_dir.exists():
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir():
                    cand = (cdir / "comparisons" / f"{safe_id}.json").resolve()
                    if cand.exists() and cand.is_relative_to(cdir.resolve()):
                        try:
                            data = json.loads(cand.read_text(encoding="utf-8"))
                            return MultiPeriodComparison(**data)
                        except Exception:
                            return None
        return None

    def list_comparisons(self, company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if self._use_remote:
            items: List[Dict[str, Any]] = []
            target_cid = None
            if company_id:
                prof = self.company_manager.get_company(company_id)
                target_cid = prof.company_id if prof else company_id
            for cid, doc_key, data in self._storage.list_docs("comparison", target_cid):
                try:
                    periods = data.get("periods") or []
                    run_count = sum(1 for p in periods if p.get("source_type") == "RUN")
                    upload_count = sum(1 for p in periods if p.get("source_type") == "UPLOADED")
                    has_warning = any(
                        bool((p.get("bs_data") or {}).get("has_reconciliation_warning"))
                        or bool((p.get("pl_data") or {}).get("has_reconciliation_warning"))
                        for p in periods
                    )
                    items.append({
                        "comparison_id": data.get("comparison_id", doc_key),
                        "company_id": data.get("company_id", cid),
                        "company_name": data.get("company_name", ""),
                        "company_code": data.get("company_code", ""),
                        "reporting_currency": data.get("reporting_currency", "INR"),
                        "title": data.get("title", doc_key),
                        "period_count": len(periods),
                        "run_count": run_count,
                        "upload_count": upload_count,
                        "period_labels": [p.get("label", "") for p in periods],
                        "denomination": data.get("denomination", "units"),
                        "has_reconciliation_warning": has_warning,
                        "created_at": data.get("created_at", ""),
                        "updated_at": data.get("updated_at", ""),
                    })
                except Exception:
                    continue
            return sorted(items, key=lambda x: (x.get("updated_at") or "", x.get("title") or ""), reverse=True)

        dirs: List[Path] = []
        if company_id:
            prof = self.company_manager.get_company(company_id)
            target_id = prof.company_id if prof else company_id
            try:
                dirs.append(self._comparisons_dir(target_id))
            except Exception:
                pass
        elif self.workspaces_dir.exists():
            for cdir in self.workspaces_dir.iterdir():
                if cdir.is_dir() and (cdir / "comparisons").is_dir():
                    dirs.append(cdir / "comparisons")

        items: List[Dict[str, Any]] = []
        for d in dirs:
            for f in d.glob("*.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    periods = data.get("periods") or []
                    run_count = sum(1 for p in periods if p.get("source_type") == "RUN")
                    upload_count = sum(1 for p in periods if p.get("source_type") == "UPLOADED")
                    has_warning = any(
                        bool((p.get("bs_data") or {}).get("has_reconciliation_warning"))
                        or bool((p.get("pl_data") or {}).get("has_reconciliation_warning"))
                        for p in periods
                    )
                    items.append({
                        "comparison_id": data.get("comparison_id", f.stem),
                        "company_id": data.get("company_id", ""),
                        "company_name": data.get("company_name", ""),
                        "company_code": data.get("company_code", ""),
                        "reporting_currency": data.get("reporting_currency", "INR"),
                        "title": data.get("title", f.stem),
                        "period_count": len(periods),
                        "run_count": run_count,
                        "upload_count": upload_count,
                        "period_labels": [p.get("label", "") for p in periods],
                        "denomination": data.get("denomination", "units"),
                        "has_reconciliation_warning": has_warning,
                        "created_at": data.get("created_at", ""),
                        "updated_at": data.get("updated_at", ""),
                    })
                except Exception:
                    continue

        return sorted(items, key=lambda x: (x.get("updated_at") or "", x.get("title") or ""), reverse=True)

    def delete_comparison(self, comparison_id: str, company_id: Optional[str] = None) -> bool:
        safe_id = self._validate_comparison_id(comparison_id)
        comp = self.get_comparison(safe_id, company_id)
        if not comp:
            return False
        if self._use_remote:
            return self._storage.delete_doc("comparison", comp.company_id, safe_id)
        fpath = self._comparison_file(comp.company_id, safe_id)
        if fpath.exists():
            fpath.unlink()
            return True
        return False


multi_period_manager = MultiPeriodManager()
