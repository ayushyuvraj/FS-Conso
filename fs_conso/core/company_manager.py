"""Multi-Company workspace and master data persistence manager."""

import json
import os
import re
import shutil
import threading
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import openpyxl

from fs_conso.config import config
from fs_conso.models.coa import AccountClassification, ChartOfAccounts, COAItem, RollUpOperator
from fs_conso.models.company import CompanyProfile, PeriodStatus
from fs_conso.models.entity import EntityHierarchy, LegalEntity
from fs_conso.models.fx import FXRateEntry, FXRateTable
from fs_conso.models.statement_format import StatementFormatBlueprint


class CompanyManager:
    """Manages isolated multi-company workspaces and master data persistence."""

    def __init__(self, workspaces_dir: Optional[Path] = None, workspaces_root: Optional[Path] = None):
        self.workspaces_dir = workspaces_dir or workspaces_root or (config.project_root / "inputs" / "workspaces")
        self.workspaces_dir.mkdir(parents=True, exist_ok=True)
        self._cache_lock = threading.RLock()
        self._profile_cache: Dict[Tuple[str, str], Tuple[Tuple[int, int, int, int], CompanyProfile]] = {}
        self._alias_cache: Dict[Tuple[str, str], Path] = {}
        self._list_cache: Dict[str, Tuple[Tuple[Any, ...], List[Dict[str, Any]]]] = {}

    @staticmethod
    def _stat_mtime_ns(p: Path) -> int:
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return 0

    def _dir_mtimes(self, cdir: Path) -> Tuple[int, int, int, int, int]:
        return (
            self._stat_mtime_ns(cdir / "profile.json"),
            self._stat_mtime_ns(cdir / "coa.json"),
            self._stat_mtime_ns(cdir / "entities.json"),
            self._stat_mtime_ns(cdir / "fx_rates.json"),
            self._stat_mtime_ns(cdir / "format_blueprint.json"),
        )

    def _invalidate_cache(self, company_id: Optional[str] = None) -> None:
        ws_key = str(self.workspaces_dir)
        with self._cache_lock:
            self._list_cache.pop(ws_key, None)
            if company_id:
                cid_low = str(company_id).strip().lower()
                for k in [k for k in self._profile_cache if k[0] == ws_key and (k[1].endswith(cid_low) or cid_low in k[1])]:
                    self._profile_cache.pop(k, None)
                for k in [k for k in self._alias_cache if k[0] == ws_key]:
                    self._alias_cache.pop(k, None)
            else:
                self._profile_cache.clear()
                self._alias_cache.clear()

    @staticmethod
    def slugify_code(code: str) -> str:
        slug = re.sub(r"[^a-z0-9_-]+", "-", str(code).strip().lower()).strip("-_")
        if not slug:
            raise ValueError(f"Invalid company code '{code}': must contain alphanumeric characters.")
        return slug

    def _company_dir(self, company_id: str) -> Path:
        slug = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(company_id).lower()).strip("-")
        if not slug:
            raise ValueError(f"Invalid company_id '{company_id}': results in an empty directory slug.")
        target_dir = (self.workspaces_dir / slug).resolve()
        if not target_dir.is_relative_to(self.workspaces_dir.resolve()):
            raise ValueError(f"Directory traversal detected in company_id '{company_id}'.")
        return target_dir

    def _build_company_summary(self, cdir: Path, pdata: Dict[str, Any]) -> Dict[str, Any]:
        """Builds a complete snapshot summary dictionary for UI and API responses."""
        entities_dict: Dict[str, Any] = {}
        if (cdir / "entities.json").exists():
            edata = json.loads((cdir / "entities.json").read_text(encoding="utf-8"))
            entities_dict = edata.get("entities", {}) or {}

        subsidiaries: List[Dict[str, Any]] = []
        for ent_code, ent in entities_dict.items():
            if ent.get("consolidation_method") == "Parent" or ent.get("parent_entity_code") is None:
                continue
            holding = float(ent.get("holding_percentage", 1.0))
            ownership_pct = round(holding * 100.0, 2)
            nci_pct = round(max(0.0, 100.0 - ownership_pct), 2)
            subsidiaries.append({
                "entity_code": ent.get("entity_code", ent_code),
                "entity_name": ent.get("entity_name", ent_code),
                "company_reg_number": ent.get("company_reg_number") or "",
                "country_of_inc": ent.get("country_of_inc") or "",
                "date_of_inc": ent.get("date_of_inc") or "",
                "input_currency": ent.get("input_currency", pdata.get("reporting_currency", "INR")),
                "ownership_pct": ownership_pct,
                "nci_pct": nci_pct,
                "acquisition_date": ent.get("acquisition_date") or "",
                "consolidation_method": ent.get("consolidation_method", "Full Consolidation"),
            })

        coa_count = 0
        if (cdir / "coa.json").exists():
            cdata = json.loads((cdir / "coa.json").read_text(encoding="utf-8"))
            coa_count = len(cdata.get("items", {}))

        disclosure_count = 0
        ddir = cdir / "disclosures"
        if ddir.exists() and ddir.is_dir():
            disclosure_count = len(list(ddir.glob("*.json")))

        logo_fn = pdata.get("logo_filename")
        logo_exists = bool(logo_fn and (cdir / logo_fn).exists()) or (cdir / "logo.png").exists()
        if not logo_fn and (cdir / "logo.png").exists():
            logo_fn = "logo.png"

        comp_id = str(pdata.get("company_id", cdir.name)).strip().lower()
        return {
            "company_id": comp_id,
            "company_code": pdata.get("company_code") or str(comp_id).upper(),
            "company_name": pdata.get("company_name"),
            "reporting_currency": pdata.get("reporting_currency", "INR"),
            "current_period": pdata.get("current_period"),
            "website_domain": pdata.get("website_domain"),
            "has_logo": logo_exists,
            "logo_filename": logo_fn if logo_exists else None,
            "logo_source": pdata.get("logo_source") if logo_exists else None,
            "logo_updated_at": pdata.get("logo_updated_at") if logo_exists else None,
            "number_of_subsidiaries": pdata.get("number_of_subsidiaries", len(subsidiaries)),
            "entity_count": len(entities_dict) if entities_dict else (1 + len(subsidiaries)),
            "coa_account_count": coa_count,
            "disclosure_count": disclosure_count,
            "has_cash_flow_template": (cdir / "cash_flow_template.json").exists(),
            "has_format_blueprint": (cdir / "format_blueprint.json").exists(),
            "format_source_files": pdata.get("format_source_files") or [],
            "format_uploaded_at": pdata.get("format_uploaded_at"),
            "format_extraction_method": pdata.get("format_extraction_method"),
            "coa_filename": pdata.get("coa_filename"),
            "coa_uploaded_at": pdata.get("coa_uploaded_at"),
            "coa_extraction_method": pdata.get("coa_extraction_method"),
            "coa_telemetry": pdata.get("coa_telemetry"),
            "rollup_total_placement": pdata.get("rollup_total_placement", "bottom"),
            "subsidiaries": subsidiaries,
            "created_at": pdata.get("created_at"),
            "updated_at": pdata.get("updated_at"),
        }

    def _load_profile_from_dir(self, cdir: Path) -> Optional[CompanyProfile]:
        """Safely loads a CompanyProfile and its master data from a workspace directory (mtime-cached)."""
        pfile = cdir / "profile.json"
        if not pfile.exists():
            return None
        ws_key = str(self.workspaces_dir)
        cache_k = (ws_key, str(cdir))
        mtimes = self._dir_mtimes(cdir)
        with self._cache_lock:
            cached = self._profile_cache.get(cache_k)
            if cached is not None and cached[0] == mtimes:
                return cached[1].model_copy(deep=False)
        try:
            pdata = json.loads(pfile.read_text(encoding="utf-8"))
            profile = CompanyProfile(**pdata)

            # Load Group COA
            coa_file = cdir / "coa.json"
            if coa_file.exists():
                try:
                    coa_data = json.loads(coa_file.read_text(encoding="utf-8"))
                    profile.group_coa = ChartOfAccounts(**coa_data)
                except Exception:
                    pass

            # Load Entity Hierarchy
            ent_file = cdir / "entities.json"
            if ent_file.exists():
                try:
                    ent_data = json.loads(ent_file.read_text(encoding="utf-8"))
                    profile.entity_hierarchy = EntityHierarchy(**ent_data)
                except Exception:
                    pass

            # Load FX Tables
            fx_file = cdir / "fx_rates.json"
            if fx_file.exists():
                try:
                    fx_data = json.loads(fx_file.read_text(encoding="utf-8"))
                    profile.fx_tables_by_date = {
                        period: FXRateTable(**tbl) for period, tbl in fx_data.items()
                    }
                except Exception:
                    pass

            # Load Statement Format Blueprint
            fmt_file = cdir / "format_blueprint.json"
            if fmt_file.exists():
                try:
                    fmt_data = json.loads(fmt_file.read_text(encoding="utf-8"))
                    profile.statement_format_blueprint = StatementFormatBlueprint(**fmt_data)
                except Exception:
                    pass

            with self._cache_lock:
                self._profile_cache[cache_k] = (self._dir_mtimes(cdir), profile)
            return profile.model_copy(deep=False)
        except Exception:
            return None

    def list_companies(self) -> List[Dict[str, Any]]:
        """Lists all stored company profiles with high-level summaries and subsidiary snapshots."""
        if not self.workspaces_dir.exists():
            return []
        ws_key = str(self.workspaces_dir)
        sig_parts: List[Any] = []
        cdirs: List[Path] = []
        for cdir in sorted(self.workspaces_dir.iterdir(), key=lambda p: p.name):
            if cdir.is_dir() and (cdir / "profile.json").exists():
                cdirs.append(cdir)
                sig_parts.append((
                    cdir.name,
                    self._stat_mtime_ns(cdir / "profile.json"),
                    self._stat_mtime_ns(cdir / "entities.json"),
                    self._stat_mtime_ns(cdir / "coa.json"),
                    self._stat_mtime_ns(cdir / "disclosures"),
                    self._stat_mtime_ns(cdir / "cash_flow_template.json"),
                    self._stat_mtime_ns(cdir / "format_blueprint.json"),
                    self._stat_mtime_ns(cdir / "logo.png"),
                ))
        sig = tuple(sig_parts)
        with self._cache_lock:
            cached = self._list_cache.get(ws_key)
            if cached is not None and cached[0] == sig:
                return [dict(item) for item in cached[1]]

        companies = []
        for cdir in cdirs:
            try:
                pdata = json.loads((cdir / "profile.json").read_text(encoding="utf-8"))
                companies.append(self._build_company_summary(cdir, pdata))
            except Exception:
                continue
        sorted_out = sorted(companies, key=lambda x: (x.get("company_name") or "").lower())
        with self._cache_lock:
            self._list_cache[ws_key] = (sig, sorted_out)
        return [dict(item) for item in sorted_out]

    def get_company(self, company_id: str) -> Optional[CompanyProfile]:
        """Loads complete CompanyProfile from its isolated workspace directory.
        Performs multi-layered resolution:
        1. Direct directory slug match
        2. Case-insensitive directory name match
        3. Match by stored company_id, company_code, or company_name across all workspace profiles.
        """
        if not company_id:
            return None
        clean_id = str(company_id).strip()
        if not clean_id:
            return None

        # 1. Direct directory slug match
        try:
            cdir = self._company_dir(clean_id)
            if cdir.exists():
                prof = self._load_profile_from_dir(cdir)
                if prof:
                    return prof
        except Exception:
            pass

        clean_lower = clean_id.lower()
        ws_key = str(self.workspaces_dir)
        with self._cache_lock:
            aliased = self._alias_cache.get((ws_key, clean_lower))
        if aliased and aliased.exists():
            prof = self._load_profile_from_dir(aliased)
            if prof:
                return prof

        # 2 & 3. Scan workspaces for case-insensitive match by ID, code, directory slug, or name
        if not self.workspaces_dir.exists():
            return None

        clean_lower = clean_id.lower()
        clean_upper = clean_id.upper()
        try:
            slug_candidate = self.slugify_code(clean_id)
        except Exception:
            slug_candidate = clean_lower

        # First pass: match by stored company_code or company_id or dir name
        for cdir in self.workspaces_dir.iterdir():
            if not cdir.is_dir():
                continue
            pfile = cdir / "profile.json"
            if not pfile.exists():
                continue
            try:
                pdata = json.loads(pfile.read_text(encoding="utf-8"))
                stored_id = str(pdata.get("company_id") or cdir.name).strip().lower()
                stored_code = str(pdata.get("company_code") or "").strip().upper()
                dir_slug = cdir.name.lower()

                if (
                    stored_id == clean_lower
                    or stored_code == clean_upper
                    or dir_slug == clean_lower
                    or dir_slug == slug_candidate
                    or (stored_code and self.slugify_code(stored_code) == slug_candidate)
                ):
                    prof = self._load_profile_from_dir(cdir)
                    if prof:
                        with self._cache_lock:
                            self._alias_cache[(ws_key, clean_lower)] = cdir
                        return prof
            except Exception:
                continue

        # Second pass: match by company_name (case-insensitive)
        for cdir in self.workspaces_dir.iterdir():
            if not cdir.is_dir():
                continue
            pfile = cdir / "profile.json"
            if not pfile.exists():
                continue
            try:
                pdata = json.loads(pfile.read_text(encoding="utf-8"))
                stored_name = str(pdata.get("company_name") or "").strip().lower()
                if stored_name and stored_name == clean_lower:
                    prof = self._load_profile_from_dir(cdir)
                    if prof:
                        with self._cache_lock:
                            self._alias_cache[(ws_key, clean_lower)] = cdir
                        return prof
            except Exception:
                continue

        return None

    def save_company(self, profile: CompanyProfile) -> None:
        """Saves company profile and master data structures."""
        cdir = self._company_dir(profile.company_id)
        cdir.mkdir(parents=True, exist_ok=True)

        def _atomic_write_json(path: Path, obj: Any) -> None:
            tmp_path = path.with_suffix(path.suffix + ".tmp")
            tmp_path.write_text(json.dumps(obj, indent=2), encoding="utf-8")
            os.replace(tmp_path, path)

        # Save main profile
        pdata = profile.model_dump(
            mode="json",
            exclude={"group_coa", "entity_hierarchy", "fx_tables_by_date", "statement_format_blueprint"},
        )
        _atomic_write_json(cdir / "profile.json", pdata)

        # Save COA
        if profile.group_coa:
            _atomic_write_json(cdir / "coa.json", profile.group_coa.model_dump(mode="json"))

        # Save Statement Format Blueprint
        if profile.statement_format_blueprint is not None:
            fmt_path = (cdir / "format_blueprint.json").resolve()
            if not fmt_path.is_relative_to(cdir.resolve()):
                raise ValueError("Directory traversal detected in format blueprint path.")
            _atomic_write_json(fmt_path, profile.statement_format_blueprint.model_dump(mode="json"))

        # Save Entities
        if profile.entity_hierarchy:
            _atomic_write_json(cdir / "entities.json", profile.entity_hierarchy.model_dump(mode="json"))

        # Save FX Tables
        if profile.fx_tables_by_date:
            fx_data = {p: tbl.model_dump(mode="json") for p, tbl in profile.fx_tables_by_date.items()}
            _atomic_write_json(cdir / "fx_rates.json", fx_data)

        self._invalidate_cache(profile.company_id)

    def touch_updated_at(self, company_id: str) -> None:
        """Lightweight metadata timestamp update without rewriting COA/Entities/FX JSON files."""
        prof = self.get_company(company_id)
        if not prof:
            return
        cdir = self._company_dir(prof.company_id)
        pfile = cdir / "profile.json"
        if not pfile.exists():
            return
        try:
            pdata = json.loads(pfile.read_text(encoding="utf-8"))
            pdata["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tmp_path = pfile.with_suffix(pfile.suffix + ".tmp")
            tmp_path.write_text(json.dumps(pdata, indent=2), encoding="utf-8")
            os.replace(tmp_path, pfile)
            self._invalidate_cache(prof.company_id)
        except Exception:
            pass

    def create_company(
        self,
        company_id: str,
        company_name: str,
        reporting_currency: str = "INR",
        current_period: Optional[str] = None,
        company_code: Optional[str] = None,
    ) -> CompanyProfile:
        """Creates a fresh, empty company profile."""
        norm_code = (company_code or company_id).strip().upper()
        profile = CompanyProfile(
            company_id=company_id,
            company_code=norm_code,
            company_name=company_name,
            reporting_currency=reporting_currency,
            current_period=current_period,
            group_coa=ChartOfAccounts(),
            entity_hierarchy=EntityHierarchy(parent_code=norm_code, reporting_currency=reporting_currency),
            fx_tables_by_date={},
            historical_mappings=[]
        )
        self.save_company(profile)
        return profile

    @staticmethod
    def _parse_flexible_date(val: Any) -> Optional[date]:
        if val is None:
            return None
        if isinstance(val, datetime):
            return val.date()
        if isinstance(val, date):
            return val
        s = str(val).strip()
        if not s or s.lower() in ("none", "null", "nan", "dd-mm-yyyy", "yyyy-mm-dd", "optional"):
            return None
        # Strip optional time portion for ISO timestamps
        s_date_part = re.sub(r"[T ]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?.*$", "", s).strip()
        m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", s_date_part)
        if m_iso:
            try:
                return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            except Exception:
                pass
        # Excel serial number
        if re.match(r"^\d{5}(?:\.0+)?$", s):
            try:
                from datetime import timedelta
                serial = int(float(s))
                if 20000 <= serial <= 80000:
                    return date(1899, 12, 30) + timedelta(days=serial)
            except Exception:
                pass
        # Try DD-MM-YYYY / MM-DD-YYYY cleanly (default DMY unless month > 12)
        m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s_date_part)
        if m:
            p1, p2, py = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if py < 100:
                py += 2000
            if p2 > 12 and p1 <= 12:
                return date(py, p1, p2)
            try:
                return date(py, p2, p1)
            except Exception:
                try:
                    return date(py, p1, p2)
                except Exception:
                    pass
        # Named-month formats
        s_clean = re.sub(r"\s+", " ", s_date_part).replace(",", "")
        for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y", "%d/%b/%Y", "%d/%B/%Y"):
            try:
                return datetime.strptime(s_clean, fmt).date()
            except Exception:
                continue
        raise ValueError(f"Could not parse date '{val}'. Expected format: YYYY-MM-DD or DD-MM-YYYY.")

    @staticmethod
    def _generate_entity_code(entity_name: str, index: int, used_codes: set) -> str:
        base = re.sub(r"[^A-Z0-9]+", "_", entity_name.strip().upper()).strip("_")
        if not base:
            base = f"SUB_{index}"
        base = base[:20].strip("_") or f"SUB_{index}"
        candidate = base
        suffix = 2
        while candidate in used_codes:
            candidate = f"{base[:16]}_{suffix}"
            suffix += 1
        used_codes.add(candidate)
        return candidate

    def create_or_update_profile(
        self,
        company_name: str,
        company_code: str,
        reporting_currency: str,
        subsidiaries: List[Dict[str, Any]],
        coa: Optional[ChartOfAccounts] = None,
        coa_filename: Optional[str] = None,
        existing_company_id: Optional[str] = None,
        website_domain: Optional[str] = None,
        coa_extraction_method: Optional[str] = None,
        coa_telemetry: Optional[Dict[str, Any]] = None,
        rollup_total_placement: Optional[str] = None,
        format_blueprint: Optional[StatementFormatBlueprint] = None,
        format_source_files: Optional[List[str]] = None,
        format_extraction_method: Optional[str] = None,
        format_telemetry: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Creates a new CompanyProfile or updates an existing one with parent, N subsidiaries, and Base COA."""
        clean_name = company_name.strip()
        clean_code = company_code.strip().upper()
        clean_curr = reporting_currency.strip().upper()
        if not clean_name:
            raise ValueError("Company name is required.")
        if not clean_code:
            raise ValueError("Company code is required.")
        if not clean_curr:
            raise ValueError("Reporting currency is required.")

        existing: Optional[CompanyProfile] = None
        if existing_company_id:
            # Multi-tier resolution for existing profile (ID, code, name, or slug)
            existing = self.get_company(existing_company_id)
            if existing is None:
                existing = self.get_company(clean_code) or self.get_company(clean_name)

        if existing is not None:
            # Updating an existing profile
            target_id = existing.company_id
        else:
            if existing_company_id is not None and coa is None and format_blueprint is None:
                raise ValueError(
                    f"Company profile '{existing_company_id}' not found. Please attach a Base Chart of Accounts or Reference Statement Format to create a new profile."
                )
            # Check if clean_code is already in use by another profile
            existing_by_code = self.get_company(clean_code)
            if existing_by_code is not None:
                raise ValueError(f"A company profile with code '{clean_code}' already exists.")
            target_id = self.slugify_code(clean_code)

        # Check duplicate company_code against other profiles (case-insensitive ID check)
        target_lower = str(target_id).strip().lower()
        for other in self.list_companies():
            other_id = str(other.get("company_id") or "").strip().lower()
            if other_id != target_lower and (other.get("company_code") or "").strip().upper() == clean_code:
                raise ValueError(f"Company code '{clean_code}' is already used by '{other.get('company_name')}'.")

        hierarchy = EntityHierarchy(parent_code=clean_code, reporting_currency=clean_curr)
        used_codes = {clean_code}
        hierarchy.add_entity(
            LegalEntity(
                entity_code=clean_code,
                entity_name=clean_name,
                entity_short_name=clean_code,
                input_currency=clean_curr,
                holding_percentage=1.0,
                consolidation_method="Parent",
            )
        )

        for idx, sub in enumerate(subsidiaries, start=1):
            ent_name = str(sub.get("entity_name") or "").strip()
            ent_curr = str(sub.get("input_currency") or "").strip().upper()
            reg_num = str(sub.get("company_reg_number") or "").strip() or None
            country = str(sub.get("country_of_inc") or "").strip() or None
            inc_date = self._parse_flexible_date(sub.get("date_of_inc"))
            acq_date = self._parse_flexible_date(sub.get("acquisition_date"))
            raw_pct = sub.get("ownership_pct")

            if not ent_name:
                raise ValueError(f"Subsidiary #{idx}: Entity name is mandatory.")
            if not ent_curr:
                raise ValueError(f"Subsidiary #{idx}: Entity currency is mandatory.")
            if raw_pct is None or str(raw_pct).strip() == "":
                raise ValueError(f"Subsidiary #{idx}: Ownership percentage is mandatory.")
            try:
                pct_val = round(float(raw_pct), 2)
            except (TypeError, ValueError):
                raise ValueError(f"Subsidiary #{idx}: Ownership percentage must be a valid number.")
            if pct_val <= 0.0 or pct_val > 100.0:
                raise ValueError(f"Subsidiary #{idx}: Ownership percentage must be between 0.01% and 100.00%.")
            if acq_date is None:
                raise ValueError(f"Subsidiary #{idx}: Acquisition date is mandatory.")

            existing_code = str(sub.get("entity_code") or "").strip().upper()
            if existing_code and existing_code not in used_codes:
                ent_code = existing_code
                used_codes.add(ent_code)
            else:
                ent_code = self._generate_entity_code(ent_name, idx, used_codes)

            holding_ratio = round(pct_val / 100.0, 4)
            hierarchy.add_entity(
                LegalEntity(
                    entity_code=ent_code,
                    entity_name=ent_name,
                    entity_short_name=ent_code,
                    company_reg_number=reg_num,
                    country_of_inc=country,
                    date_of_inc=inc_date,
                    input_currency=ent_curr,
                    parent_entity_code=clean_code,
                    immediate_parent=clean_code,
                    ultimate_parent=clean_code,
                    holding_percentage=holding_ratio,
                    acquisition_date=acq_date,
                    consolidation_method="Full Consolidation" if holding_ratio > 0.5 else "Equity Method",
                )
            )

        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        clean_domain: Optional[str] = None
        if website_domain is not None:
            dom_raw = str(website_domain).strip()
            if dom_raw:
                from fs_conso.core.logo_manager import normalize_domain
                clean_domain = normalize_domain(dom_raw)
        elif existing is not None:
            clean_domain = existing.website_domain

        code_rename_map: Dict[str, str] = {}
        if existing:
            old_parent_code = (
                (existing.entity_hierarchy.parent_code if existing.entity_hierarchy and existing.entity_hierarchy.parent_code else None)
                or existing.company_code
            )
            if old_parent_code and old_parent_code.strip().upper() != clean_code.upper():
                code_rename_map[old_parent_code.strip()] = clean_code

            old_sub_codes = []
            if existing.entity_hierarchy and existing.entity_hierarchy.entities:
                for ec, ent in existing.entity_hierarchy.entities.items():
                    if getattr(ent, "consolidation_method", "") != "Parent" and getattr(ent, "parent_entity_code", None) is not None:
                        old_sub_codes.append(str(ent.entity_code or ec).strip())
            new_sub_codes = [
                str(ent.entity_code).strip()
                for ent in hierarchy.entities.values()
                if ent.consolidation_method != "Parent" and ent.parent_entity_code is not None
            ]
            for idx_s, sub_payload in enumerate(subsidiaries):
                prev_code = str(sub_payload.get("entity_code") or "").strip().upper()
                if prev_code and idx_s < len(new_sub_codes) and new_sub_codes[idx_s].upper() != prev_code:
                    code_rename_map[prev_code] = new_sub_codes[idx_s]

            resolved_mappings = self._rewrite_historical_mappings(existing.historical_mappings, code_rename_map)
            resolved_step5_mem = self._rewrite_step5_mapping_memory(
                getattr(existing, "step5_mapping_memory", None) or {}, code_rename_map
            )
            resolved_coa = coa if coa is not None else existing.group_coa
            resolved_coa_fn = coa_filename if coa is not None else existing.coa_filename
            resolved_coa_ts = now_ts if coa is not None else existing.coa_uploaded_at
            resolved_coa_method = coa_extraction_method if coa is not None else existing.coa_extraction_method
            resolved_coa_tel = coa_telemetry if coa is not None else existing.coa_telemetry
            resolved_bp = format_blueprint if format_blueprint is not None else getattr(existing, "statement_format_blueprint", None)
            resolved_fmt_files = (
                list(format_source_files)
                if format_source_files is not None
                else list(getattr(existing, "format_source_files", None) or [])
            )
            resolved_fmt_ts = now_ts if format_blueprint is not None else getattr(existing, "format_uploaded_at", None)
            resolved_fmt_method = format_extraction_method if format_blueprint is not None else getattr(existing, "format_extraction_method", None)
            resolved_fmt_tel = format_telemetry if format_blueprint is not None else getattr(existing, "format_telemetry", None)
            resolved_placement = (
                rollup_total_placement.strip().lower()
                if rollup_total_placement and rollup_total_placement.strip().lower() in ("bottom", "top_inline")
                else getattr(existing, "rollup_total_placement", "bottom")
            )
            profile = CompanyProfile(
                company_id=target_id,
                company_code=clean_code,
                company_name=clean_name,
                reporting_currency=clean_curr,
                current_period=existing.current_period,
                number_of_subsidiaries=len(subsidiaries),
                website_domain=clean_domain,
                logo_filename=existing.logo_filename,
                logo_source=existing.logo_source,
                logo_updated_at=existing.logo_updated_at,
                coa_filename=resolved_coa_fn,
                coa_uploaded_at=resolved_coa_ts,
                coa_extraction_method=resolved_coa_method,
                coa_telemetry=resolved_coa_tel,
                rollup_total_placement=resolved_placement,
                format_source_files=resolved_fmt_files,
                format_uploaded_at=resolved_fmt_ts,
                format_extraction_method=resolved_fmt_method,
                format_telemetry=resolved_fmt_tel,
                statement_format_blueprint=resolved_bp,
                group_coa=resolved_coa,
                entity_hierarchy=hierarchy,
                fx_tables_by_date=existing.fx_tables_by_date,
                historical_mappings=resolved_mappings,
                step5_mapping_memory=resolved_step5_mem,
                period_statuses=existing.period_statuses,
                created_at=existing.created_at,
                updated_at=now_ts,
            )
        else:
            if coa is None and format_blueprint is None:
                raise ValueError("Upload either a Base Chart of Accounts or a Reference Statement Format to create a profile.")
            resolved_placement = (
                rollup_total_placement.strip().lower()
                if rollup_total_placement and rollup_total_placement.strip().lower() in ("bottom", "top_inline")
                else "bottom"
            )
            profile = CompanyProfile(
                company_id=target_id,
                company_code=clean_code,
                company_name=clean_name,
                reporting_currency=clean_curr,
                current_period=None,
                number_of_subsidiaries=len(subsidiaries),
                website_domain=clean_domain,
                coa_filename=coa_filename or (format_source_files[0] if format_source_files else None),
                coa_uploaded_at=now_ts,
                coa_extraction_method=coa_extraction_method or format_extraction_method,
                coa_telemetry=coa_telemetry,
                rollup_total_placement=resolved_placement,
                format_source_files=list(format_source_files or []),
                format_uploaded_at=now_ts if format_blueprint is not None else None,
                format_extraction_method=format_extraction_method if format_blueprint is not None else None,
                format_telemetry=format_telemetry if format_blueprint is not None else None,
                statement_format_blueprint=format_blueprint,
                group_coa=coa or ChartOfAccounts(),
                entity_hierarchy=hierarchy,
                fx_tables_by_date={},
                historical_mappings=[],
                created_at=now_ts,
                updated_at=now_ts,
            )

        self.save_company(profile)
        cdir = self._company_dir(target_id)
        if existing:
            try:
                from fs_conso.core.run_manager import RunManager
                RunManager(company_mgr=self).propagate_company_changes(
                    profile,
                    code_rename_map=code_rename_map or None,
                )
            except Exception:
                pass
            self._propagate_multi_period_changes(cdir, profile, code_rename_map)

        pdata = json.loads((cdir / "profile.json").read_text(encoding="utf-8"))
        return self._build_company_summary(cdir, pdata)

    @staticmethod
    def _rewrite_step5_mapping_memory(
        memory: Dict[str, Any],
        code_rename_map: Dict[str, str],
    ) -> Dict[str, Any]:
        if not memory or not isinstance(memory, dict):
            return {}
        out = dict(memory)
        entities = out.get("entities")
        if isinstance(entities, dict) and code_rename_map:
            upper_map = {k.strip().upper(): v.strip() for k, v in code_rename_map.items() if k and v}
            new_entities: Dict[str, Any] = {}
            for k, v in entities.items():
                if not isinstance(v, dict):
                    continue
                item = dict(v)
                k_up = str(k or "").strip().upper()
                ent_code = str(item.get("entity_code") or k or "").strip()
                new_code = upper_map.get(ent_code.upper()) or upper_map.get(k_up)
                if new_code:
                    item["entity_code"] = new_code
                    new_entities[new_code.upper()] = item
                else:
                    new_entities[k_up or ent_code.upper()] = item
            out["entities"] = new_entities
        return out

    def load_step2_ai_cache(self, company_id: str) -> Dict[str, Dict[str, Any]]:
        """Loads company-scoped Step 2 AI contender cache from step2_ai_cache.json."""
        prof = self.get_company(company_id)
        cid = prof.company_id if prof else company_id
        if not cid:
            return {}
        try:
            cdir = self._company_dir(cid).resolve()
            fpath = (cdir / "step2_ai_cache.json").resolve()
            if not fpath.is_relative_to(cdir) or not fpath.exists():
                return {}
            data = json.loads(fpath.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save_step2_ai_cache(self, company_id: str, cache: Dict[str, Dict[str, Any]]) -> None:
        """Atomically persists company-scoped Step 2 AI contender cache to step2_ai_cache.json."""
        prof = self.get_company(company_id)
        cid = prof.company_id if prof else company_id
        if not cid or not isinstance(cache, dict):
            return
        try:
            cdir = self._company_dir(cid).resolve()
            cdir.mkdir(parents=True, exist_ok=True)
            fpath = (cdir / "step2_ai_cache.json").resolve()
            if not fpath.is_relative_to(cdir):
                return
            tmp_path = fpath.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
            os.replace(tmp_path, fpath)
        except Exception:
            pass

    @staticmethod
    def _rewrite_historical_mappings(
        mappings: List[Dict[str, str]],
        code_rename_map: Dict[str, str],
    ) -> List[Dict[str, str]]:
        if not mappings or not code_rename_map:
            return mappings
        upper_map = {k.strip().upper(): v.strip() for k, v in code_rename_map.items() if k and v}
        out: List[Dict[str, str]] = []
        seen = set()
        for m in mappings:
            if not isinstance(m, dict):
                continue
            item = dict(m)
            ent = str(item.get("entity") or "").strip()
            if ent.upper() in upper_map:
                item["entity"] = upper_map[ent.upper()]
            key = ((item.get("entity", "") or "").strip().upper(), item.get("local_code", ""))
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
        return out

    def reconcile_historical_mappings(self, company_id: str, code_rename_map: Optional[Dict[str, str]] = None) -> bool:
        """Aligns historical_mappings entity codes with the current CompanyProfile hierarchy."""
        prof = self.get_company(company_id)
        if not prof or not prof.historical_mappings:
            return False
        hierarchy = prof.entity_hierarchy
        parent_code = (
            (hierarchy.parent_code if hierarchy and hierarchy.parent_code else None)
            or prof.company_code
            or prof.company_id
        ).strip()
        hierarchy_upper = {c.upper() for c in (hierarchy.entities.keys() if hierarchy else [])}
        effective_map = dict(code_rename_map or {})
        if not effective_map and parent_code:
            mapped_entities = {str(m.get("entity") or "").strip() for m in prof.historical_mappings if m.get("entity")}
            orphans = [e for e in mapped_entities if e and e.upper() not in hierarchy_upper]
            if parent_code.upper() not in {e.upper() for e in mapped_entities} and len(orphans) == 1:
                effective_map[orphans[0]] = parent_code
        if not effective_map:
            return False
        rewritten = self._rewrite_historical_mappings(prof.historical_mappings, effective_map)
        if rewritten != prof.historical_mappings:
            prof.historical_mappings = rewritten
            self.save_company(prof)
            return True
        return False

    @staticmethod
    def _propagate_multi_period_changes(
        cdir: Path,
        profile: CompanyProfile,
        code_rename_map: Dict[str, str],
    ) -> None:
        mp_dir = cdir / "multi_period"
        if not mp_dir.exists() or not mp_dir.is_dir():
            return
        upper_map = {k.strip().upper(): v.strip() for k, v in (code_rename_map or {}).items() if k and v}
        for f in mp_dir.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                changed = False
                if profile.company_name and data.get("company_name") != profile.company_name:
                    data["company_name"] = profile.company_name
                    changed = True
                if profile.company_code and data.get("company_code") != profile.company_code:
                    data["company_code"] = profile.company_code
                    changed = True
                if upper_map:
                    for p in (data.get("periods") or []):
                        if isinstance(p, dict) and p.get("entity_scope"):
                            sc = str(p["entity_scope"]).strip()
                            if sc.upper() in upper_map:
                                p["entity_scope"] = upper_map[sc.upper()]
                                changed = True
                if changed:
                    f.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                continue

    def delete_company(self, company_id: str) -> bool:
        """Deletes a company workspace directory cleanly with case-insensitive and code-aware lookup."""
        prof = self.get_company(company_id)
        target_dir = None
        if prof is not None:
            target_dir = self._company_dir(prof.company_id)
        else:
            try:
                cand = self._company_dir(company_id)
                if cand.exists():
                    target_dir = cand
            except Exception:
                pass

        if target_dir is None or not target_dir.exists():
            return False
        shutil.rmtree(target_dir, ignore_errors=True)
        self._invalidate_cache(company_id)
        return True

    def get_logo_path(self, company_id: str) -> Optional[Path]:
        """Resolves the stored company logo PNG path with strict workspace containment without parsing full COA/FX."""
        if not company_id:
            return None
        try:
            cdir = self._company_dir(company_id)
            pfile = cdir / "profile.json"
            if pfile.exists():
                pdata = json.loads(pfile.read_text(encoding="utf-8"))
                fn = pdata.get("logo_filename") or "logo.png"
                if "/" in fn or "\\" in fn or ".." in fn:
                    return None
                candidate = (cdir / fn).resolve()
                if candidate.is_relative_to(cdir.resolve()) and candidate.exists() and candidate.is_file():
                    return candidate
        except Exception:
            pass
        prof = self.get_company(company_id)
        if not prof:
            return None
        cdir = self._company_dir(prof.company_id)
        fn = prof.logo_filename or "logo.png"
        if "/" in fn or "\\" in fn or ".." in fn:
            return None
        candidate = (cdir / fn).resolve()
        if not candidate.is_relative_to(cdir.resolve()):
            return None
        return candidate if candidate.exists() and candidate.is_file() else None

    def save_company_logo(
        self,
        company_id: str,
        raw_bytes: bytes,
        source: str = "upload",
        website_domain: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validates, canonicalizes to PNG, and saves a company logo inside its workspace."""
        from fs_conso.core.logo_manager import normalize_domain, process_logo_bytes

        prof = self.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")

        png_bytes, _, _ = process_logo_bytes(raw_bytes)
        cdir = self._company_dir(prof.company_id)
        cdir.mkdir(parents=True, exist_ok=True)
        logo_path = (cdir / "logo.png").resolve()
        if not logo_path.is_relative_to(cdir.resolve()):
            raise ValueError("Invalid logo destination path.")
        logo_path.write_bytes(png_bytes)

        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
        prof.logo_filename = "logo.png"
        prof.logo_source = source if source in ("upload", "online") else "upload"
        prof.logo_updated_at = now_ts
        if website_domain is not None:
            dom_raw = str(website_domain).strip()
            prof.website_domain = normalize_domain(dom_raw) if dom_raw else None
        prof.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.save_company(prof)
        pdata = json.loads((cdir / "profile.json").read_text(encoding="utf-8"))
        return self._build_company_summary(cdir, pdata)

    def delete_company_logo(self, company_id: str) -> Dict[str, Any]:
        """Deletes a company's stored logo and clears logo metadata."""
        prof = self.get_company(company_id)
        if not prof:
            raise ValueError(f"Company profile '{company_id}' not found.")
        cdir = self._company_dir(prof.company_id)
        for fname in {prof.logo_filename, "logo.png"}:
            if not fname or "/" in fname or "\\" in fname or ".." in fname:
                continue
            cand = (cdir / fname).resolve()
            if cand.is_relative_to(cdir.resolve()) and cand.exists() and cand.is_file():
                try:
                    cand.unlink()
                except Exception:
                    pass
        prof.logo_filename = None
        prof.logo_source = None
        prof.logo_updated_at = None
        prof.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.save_company(prof)
        pdata = json.loads((cdir / "profile.json").read_text(encoding="utf-8"))
        return self._build_company_summary(cdir, pdata)

    def import_master_workbook(
        self,
        conso_path: Path,
        company_id: str,
        company_name: str,
        reporting_currency: str = "INR",
        current_period: str = "31-Mar-2024"
    ) -> CompanyProfile:
        """Ingests master setup from an Excel file (like Conso.xlsx) to create a populated profile."""
        wb = openpyxl.load_workbook(conso_path, data_only=True)
        
        # 1. Parse Group COA
        coa = ChartOfAccounts()
        if "Chart of Accounts" in wb.sheetnames:
            ws = wb["Chart of Accounts"]
            for r in range(2, ws.max_row + 1):
                code_val = ws.cell(r, 1).value
                if code_val is None:
                    continue
                code = str(code_val).strip()
                l3 = ws.cell(r, 2).value
                l2 = ws.cell(r, 3).value
                l1 = ws.cell(r, 4).value
                l0 = ws.cell(r, 5).value
                acc_type_val = ws.cell(r, 6).value or "Asset"
                rollup_val = ws.cell(r, 7).value
                name = l0 or l1 or l2 or l3 or code

                t_str = str(acc_type_val).strip().capitalize()
                if "Asset" in t_str:
                    acc_type = AccountClassification.ASSET
                elif "Liab" in t_str:
                    acc_type = AccountClassification.LIABILITY
                elif "Equity" in t_str:
                    acc_type = AccountClassification.EQUITY
                elif "Inc" in t_str or "Rev" in t_str:
                    acc_type = AccountClassification.INCOME
                elif "Exp" in t_str:
                    acc_type = AccountClassification.EXPENSE
                else:
                    acc_type = AccountClassification.ASSET

                rollup = RollUpOperator.SUBTRACTION if rollup_val and "Sub" in str(rollup_val) else RollUpOperator.ADDITION
                stmt = "PL" if acc_type in (AccountClassification.INCOME, AccountClassification.EXPENSE) else "BS"

                coa.add_item(COAItem(
                    account_code=code,
                    account_name=str(name).strip(),
                    level_3=str(l3).strip() if l3 else None,
                    level_2=str(l2).strip() if l2 else None,
                    level_1=str(l1).strip() if l1 else None,
                    level_0_account=str(l0).strip() if l0 else None,
                    account_type=acc_type,
                    rollup_operator=rollup,
                    fs_statement=stmt
                ))

        # 2. Parse Entity Hierarchy
        hierarchy = EntityHierarchy(parent_code="Company_P", reporting_currency=reporting_currency)
        if "Entity Structure" in wb.sheetnames:
            ws = wb["Entity Structure"]
            # Look for Parent in row 4/5
            hierarchy.add_entity(LegalEntity(
                entity_code="Company_P",
                entity_name=f"{company_name} (Parent)",
                entity_short_name="Parent",
                input_currency=reporting_currency,
                holding_percentage=1.0,
                consolidation_method="Parent"
            ))
            # Dynamic subsidiaries scanning
            for r in range(5, ws.max_row + 1):
                col2 = ws.cell(r, 2).value
                col3 = ws.cell(r, 3).value
                if col2:
                    sub_code = str(col2).strip()
                    pct = 1.0
                    if col3 is not None:
                        try:
                            pct = float(col3)
                        except Exception:
                            pct = 1.0
                    curr = "USD" if "S2" in sub_code else ("SGD" if "S3" in sub_code else reporting_currency)
                    hierarchy.add_entity(LegalEntity(
                        entity_code=sub_code,
                        entity_name=f"{sub_code} Operating Subsidiary",
                        entity_short_name=sub_code,
                        input_currency=curr,
                        parent_entity_code="Company_P",
                        immediate_parent="Company_P",
                        ultimate_parent="Company_P",
                        holding_percentage=pct,
                        consolidation_method="Full Consolidation"
                    ))

        # 3. Parse FX Rates
        fx_table = FXRateTable()
        fx_table.add_rate(FXRateEntry(
            from_currency="USD",
            to_currency=reporting_currency,
            as_on_date=current_period,
            closing_rate=83.50,
            average_rate=83.00,
            historical_rate=80.00
        ))
        fx_table.add_rate(FXRateEntry(
            from_currency="SGD",
            to_currency=reporting_currency,
            as_on_date=current_period,
            closing_rate=62.00,
            average_rate=61.50,
            historical_rate=60.00
        ))

        # 4. Parse Historical Mappings
        hist_mappings: List[Dict[str, str]] = []
        if "1_COA_Mapping" in wb.sheetnames:
            ws = wb["1_COA_Mapping"]
            for r in range(25, ws.max_row + 1):
                ent = ws.cell(r, 1).value
                loc = ws.cell(r, 2).value
                grp = ws.cell(r, 4).value
                if ent and loc and grp:
                    hist_mappings.append({
                        "entity": str(ent).strip(),
                        "local_code": str(loc).strip(),
                        "group_code": str(grp).strip()
                    })

        # Baseline known rules
        baseline_rules = [
            ("Company_S1", "11001", "120400"),
            ("Company_S1", "21001", "320300"),
            ("Company_S2", "CASH01", "120400"),
            ("Company_S2", "PAY01", "320300"),
            ("Company_S3", "CASH01", "120400"),
        ]
        for ent, loc, grp in baseline_rules:
            if not any(m["entity"] == ent and m["local_code"] == loc for m in hist_mappings):
                hist_mappings.append({"entity": ent, "local_code": loc, "group_code": grp})

        wb.close()

        profile = CompanyProfile(
            company_id=company_id,
            company_name=company_name,
            reporting_currency=reporting_currency,
            current_period=current_period,
            group_coa=coa,
            entity_hierarchy=hierarchy,
            fx_tables_by_date={current_period: fx_table},
            historical_mappings=hist_mappings
        )
        self.save_company(profile)
        return profile

    def _profile_audit_file(self, company_id: str) -> Path:
        cdir = self._company_dir(company_id)
        fpath = (cdir / "profile_audit_events.json").resolve()
        if not fpath.is_relative_to(cdir.resolve()):
            raise ValueError("Invalid audit path detected.")
        return fpath

    def record_profile_audit_event(
        self,
        company_id: str,
        event: Dict[str, Any],
        replace_preview_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Appends (or promotes a matching AI preview entry into) a Company Profile & COA Audit event."""
        cdir = self._company_dir(company_id)
        cdir.mkdir(parents=True, exist_ok=True)
        fpath = self._profile_audit_file(company_id)
        events: List[Dict[str, Any]] = []
        if fpath.exists():
            try:
                loaded = json.loads(fpath.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    events = loaded
            except Exception:
                events = []
        if replace_preview_id:
            events = [
                ev
                for ev in events
                if not (
                    isinstance(ev, dict)
                    and ev.get("action") == "COA_AI_PREVIEW"
                    and ev.get("preview_id") == replace_preview_id
                )
            ]
        entry = {
            "event_id": event.get("event_id") or f"prof_evt_{uuid.uuid4().hex[:10]}",
            "timestamp": event.get("timestamp") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "company_id": company_id,
            **{k: v for k, v in event.items() if k not in ("event_id", "timestamp", "company_id")},
        }
        events.insert(0, entry)
        fpath.write_text(json.dumps(events[:500], indent=2, ensure_ascii=False), encoding="utf-8")
        return entry

    def list_profile_audit_events(self, company_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists Company Profile audit events across one or all companies, newest first."""
        out: List[Dict[str, Any]] = []
        dirs: List[Path] = []
        if company_id:
            prof = self.get_company(company_id)
            target_id = prof.company_id if prof else company_id
            dirs = [self._company_dir(target_id)]
        elif self.workspaces_dir.exists():
            dirs = [d for d in self.workspaces_dir.iterdir() if d.is_dir()]

        for cdir in dirs:
            fpath = cdir / "profile_audit_events.json"
            if not fpath.exists():
                continue
            try:
                loaded = json.loads(fpath.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    for ev in loaded:
                        if isinstance(ev, dict):
                            out.append(ev)
            except Exception:
                continue
        out.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)
        return out

    def get_profile_audit_event(self, event_id: str, company_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Finds a specific Company Profile audit event by event_id."""
        for ev in self.list_profile_audit_events(company_id=company_id):
            if str(ev.get("event_id") or "") == str(event_id):
                return ev
        return None

    def ensure_default_demo_company(self) -> CompanyProfile:
        """Initializes or returns the standard 'Company P Healthcare' demo benchmark profile."""
        existing = self.get_company("company-p")
        if existing:
            return existing

        conso_path = config.project_root / "Conso.xlsx"
        if conso_path.exists():
            return self.import_master_workbook(
                conso_path=conso_path,
                company_id="company-p",
                company_name="Company P Healthcare Corp",
                reporting_currency="INR",
                current_period="31-Mar-2024"
            )

        return self.create_company("company-p", "Company P Healthcare Corp")


# Global company manager singleton
company_manager = CompanyManager()
