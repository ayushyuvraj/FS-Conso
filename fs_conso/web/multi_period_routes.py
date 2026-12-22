"""FastAPI Router for Multi-Period Financial Statements (Method 1 Upload + Method 2 Run Combining).

Strictly read-only toward source Consolidation Runs; all comparisons, uploaded periods,
and HITL classification decisions persist inside inputs/workspaces/<company_id>/comparisons/.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from fs_conso.config import config
from fs_conso.core.company_manager import company_manager
from fs_conso.core.multi_period_builder import MultiPeriodBuilder
from fs_conso.core.multi_period_ingestor import MultiPeriodIngestor
from fs_conso.core.multi_period_manager import MultiPeriodManager, multi_period_manager
from fs_conso.web.rbac_deps import assert_company_access, get_current_auth_ctx_var
from fs_conso.excel.multi_period_writer import MultiPeriodExcelWriter
from fs_conso.models.denomination import get_denomination_factor, get_denomination_label, normalize_denomination
from fs_conso.models.multi_period import (
    PeriodColumn,
    UploadedStatementData,
    UploadedStatementLine,
)

router = APIRouter(prefix="/api/multi-period", tags=["multi-period"])


def _redact_secrets(msg: str) -> str:
    return re.sub(r"AIza[A-Za-z0-9_-]{15,60}", "[REDACTED_KEY]", str(msg or ""))


class CreateComparisonRequest(BaseModel):
    company_id: str
    title: Optional[str] = None
    run_ids: List[str] = Field(default_factory=list)
    denomination: str = "units"
    sort_order: str = "DESC"


class UpdateComparisonRequest(BaseModel):
    company_id: Optional[str] = None
    title: Optional[str] = None
    sort_order: Optional[str] = None
    variance_mode: Optional[str] = None
    variance_base_col_id: Optional[str] = None
    variance_target_col_id: Optional[str] = None
    entity_scope: Optional[str] = None
    denomination: Optional[str] = None
    hide_zero_rows: Optional[bool] = None
    show_trend_sparklines: Optional[bool] = None
    add_run_ids: Optional[List[str]] = None
    remove_column_id: Optional[str] = None
    move_column_id: Optional[str] = None
    move_direction: Optional[str] = None  # "LEFT" | "RIGHT"
    column_order: Optional[List[str]] = None
    section_overrides: Optional[Dict[str, str]] = None


class CommitStatementItem(BaseModel):
    statement_type: str
    period_label: str
    cutoff_date: str = ""
    target_column_id: Optional[str] = None
    source_filename: str = "upload"
    source_type: str = "EXCEL"
    extraction_method: str = "DETERMINISTIC"
    source_scale: str = "units"
    reported_totals: Dict[str, float] = Field(default_factory=dict)
    reported_totals_raw: Dict[str, float] = Field(default_factory=dict)
    lines: List[Dict[str, Any]] = Field(default_factory=list)
    token_usage: Dict[str, int] = Field(default_factory=dict)


class CommitUploadRequest(BaseModel):
    company_id: Optional[str] = None
    statements: List[CommitStatementItem] = Field(default_factory=list)


@router.get("/runs")
async def list_eligible_runs_endpoint(company_id: Optional[str] = None):
    ctx = get_current_auth_ctx_var()
    if not company_id:
        companies = company_manager.list_companies()
        if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
            allowed = set(ctx.allowed_company_ids or [])
            companies = [c for c in companies if c.get("company_id") in allowed]
        if not companies:
            return {"success": True, "runs": [], "company_id": None}
        company_id = companies[0]["company_id"]
    elif ctx is not None:
        assert_company_access(ctx, company_id)
    prof = company_manager.get_company(company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{company_id}' not found.")
    runs = multi_period_manager.list_eligible_runs(prof.company_id)
    return {"success": True, "company_id": prof.company_id, "runs": runs}


@router.get("/comparisons")
async def list_comparisons_endpoint(company_id: Optional[str] = None):
    ctx = get_current_auth_ctx_var()
    if company_id and ctx is not None:
        assert_company_access(ctx, company_id)
    items = multi_period_manager.list_comparisons(company_id)
    if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
        allowed = set(ctx.allowed_company_ids or [])
        items = [it for it in items if it.get("company_id") in allowed]
    return {"success": True, "comparisons": items}


@router.post("/comparisons")
async def create_comparison_endpoint(req: CreateComparisonRequest):
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        assert_company_access(ctx, req.company_id)
    prof = company_manager.get_company(req.company_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Company profile '{req.company_id}' not found.")
    try:
        comp = multi_period_manager.create_comparison(
            company_id=prof.company_id,
            title=req.title,
            run_ids=req.run_ids,
            denomination=req.denomination,
            sort_order=req.sort_order,
        )
        built = MultiPeriodBuilder.build_comparison_matrices(comp)
        return {"success": True, "comparison_id": comp.comparison_id, **built}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create comparison: {_redact_secrets(str(exc))}")


@router.get("/comparisons/{comparison_id}")
async def get_comparison_endpoint(comparison_id: str, company_id: Optional[str] = None):
    try:
        comp = multi_period_manager.get_comparison(comparison_id, company_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not comp:
        raise HTTPException(status_code=404, detail=f"Comparison '{comparison_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        if not comp.company_id:
            raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
        assert_company_access(ctx, comp.company_id)

    built = MultiPeriodBuilder.build_comparison_matrices(comp)
    built["catalogs"] = {
        "BS": MultiPeriodIngestor.get_canonical_catalog("BS"),
        "PL": MultiPeriodIngestor.get_canonical_catalog("PL"),
    }
    return {"success": True, **built}


@router.put("/comparisons/{comparison_id}")
async def update_comparison_endpoint(comparison_id: str, req: UpdateComparisonRequest):
    try:
        comp = multi_period_manager.get_comparison(comparison_id, req.company_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not comp:
        raise HTTPException(status_code=404, detail=f"Comparison '{comparison_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        if not comp.company_id:
            raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
        assert_company_access(ctx, comp.company_id)

    if req.title is not None and req.title.strip():
        comp.title = req.title.strip()
    if req.sort_order in ("ASC", "DESC"):
        comp.sort_order = req.sort_order  # type: ignore[assignment]
    if req.variance_mode in ("NONE", "PAIRWISE", "ADJACENT"):
        comp.variance_mode = req.variance_mode  # type: ignore[assignment]
    if req.variance_base_col_id is not None:
        comp.variance_base_col_id = req.variance_base_col_id or None
    if req.variance_target_col_id is not None:
        comp.variance_target_col_id = req.variance_target_col_id or None
    if req.entity_scope is not None:
        comp.entity_scope = req.entity_scope.strip() or "CONSOLIDATED_NET"
    if req.denomination is not None:
        comp.denomination = normalize_denomination(req.denomination)
    if req.hide_zero_rows is not None:
        comp.hide_zero_rows = bool(req.hide_zero_rows)
    if req.show_trend_sparklines is not None:
        comp.show_trend_sparklines = bool(req.show_trend_sparklines)
    if req.section_overrides is not None:
        comp.section_overrides = dict(req.section_overrides)

    # Add Consolidation Runs cleanly (never modifying run files)
    if req.add_run_ids:
        eligible_map = {r["run_id"]: r for r in multi_period_manager.list_eligible_runs(comp.company_id)}
        existing_run_ids = {p.run_id for p in comp.periods if p.run_id}
        max_order = max((p.display_order for p in comp.periods), default=-1)
        for rid in req.add_run_ids:
            if rid in existing_run_ids:
                continue
            r_meta = eligible_map.get(rid)
            if not r_meta:
                rec = multi_period_manager.run_manager.get_run(rid, comp.company_id)
                if not rec or str(rec.get("company_id", "")).strip().lower() != comp.company_id.lower():
                    raise HTTPException(status_code=404, detail=f"Run '{rid}' not found in this company workspace.")
                r_meta = {
                    "run_id": rec["run_id"],
                    "run_name": rec.get("run_name", rid),
                    "run_date": rec.get("run_date", ""),
                    "version": rec.get("version", 1),
                    "status": rec.get("status", "COMPLETED"),
                }
            max_order += 1
            base_lbl = MultiPeriodManager.format_period_label(r_meta.get("run_date", ""), fallback=r_meta.get("run_name", rid))
            ver = int(r_meta.get("version") or 1)
            label = f"{base_lbl} (v{ver})" if ver > 1 else base_lbl
            col_id = f"col_run_{len(comp.periods) + 1}_{re.sub(r'[^a-zA-Z0-9]+', '_', rid)}"
            while any(p.column_id == col_id for p in comp.periods):
                col_id += "_x"
            comp.periods.append(
                PeriodColumn(
                    column_id=col_id,
                    source_type="RUN",
                    label=label,
                    cutoff_date=MultiPeriodManager.normalize_cutoff_date(r_meta.get("run_date", "")),
                    display_order=max_order,
                    run_id=rid,
                    run_name=r_meta.get("run_name"),
                    run_version=ver,
                    run_status=r_meta.get("status"),
                )
            )
            existing_run_ids.add(rid)
        MultiPeriodManager._disambiguate_labels(comp.periods)

    if req.remove_column_id:
        comp.periods = [p for p in comp.periods if p.column_id != req.remove_column_id]
        if comp.variance_base_col_id == req.remove_column_id:
            comp.variance_base_col_id = None
        if comp.variance_target_col_id == req.remove_column_id:
            comp.variance_target_col_id = None

    if req.column_order:
        order_map = {cid: idx for idx, cid in enumerate(req.column_order)}
        for p in comp.periods:
            if p.column_id in order_map:
                p.display_order = order_map[p.column_id]

    if req.move_column_id and req.move_direction in ("LEFT", "RIGHT"):
        ordered = sorted(
            comp.periods,
            key=lambda c: (
                c.cutoff_date or ("0000-00-00" if comp.sort_order == "DESC" else "9999-99-99"),
                -c.display_order if comp.sort_order == "DESC" else c.display_order,
            ),
            reverse=(comp.sort_order == "DESC"),
        )
        idx = next((i for i, p in enumerate(ordered) if p.column_id == req.move_column_id), -1)
        swap_idx = idx - 1 if req.move_direction == "LEFT" else idx + 1
        if 0 <= idx < len(ordered) and 0 <= swap_idx < len(ordered):
            ordered[idx], ordered[swap_idx] = ordered[swap_idx], ordered[idx]
            for new_i, p in enumerate(ordered):
                p.display_order = new_i

    multi_period_manager.save_comparison(comp)
    built = MultiPeriodBuilder.build_comparison_matrices(comp)
    built["catalogs"] = {
        "BS": MultiPeriodIngestor.get_canonical_catalog("BS"),
        "PL": MultiPeriodIngestor.get_canonical_catalog("PL"),
    }
    return {"success": True, **built}


@router.delete("/comparisons/{comparison_id}")
async def delete_comparison_endpoint(comparison_id: str, company_id: Optional[str] = None):
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        comp = multi_period_manager.get_comparison(comparison_id, company_id)
        if comp:
            if not comp.company_id:
                raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
            assert_company_access(ctx, comp.company_id)
    try:
        deleted = multi_period_manager.delete_comparison(comparison_id, company_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Comparison '{comparison_id}' not found.")
    return {"success": True}


@router.post("/comparisons/{comparison_id}/upload-preview")
async def upload_preview_endpoint(
    comparison_id: str,
    file: UploadFile = File(...),
    company_id: Optional[str] = Form(None),
    statement_type_hint: str = Form("AUTO"),
    sheet_name: Optional[str] = Form(None),
    source_scale: str = Form("auto"),
    period_label: Optional[str] = Form(None),
    cutoff_date: Optional[str] = Form(None),
    use_ai: bool = Form(True),
):
    comp = multi_period_manager.get_comparison(comparison_id, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail=f"Comparison '{comparison_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        if not comp.company_id:
            raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
        assert_company_access(ctx, comp.company_id)

    built_existing = MultiPeriodBuilder.build_comparison_matrices(comp)
    custom_catalog = built_existing.get("custom_lines_catalog") or []

    raw_bytes = await file.read()
    try:
        preview = await asyncio.to_thread(
            MultiPeriodIngestor.preview_upload,
            file_bytes=raw_bytes,
            filename=file.filename or "upload",
            statement_type_hint=statement_type_hint,
            sheet_name=sheet_name,
            source_scale=source_scale,
            period_label_override=period_label,
            cutoff_date_override=cutoff_date,
            existing_custom_lines=custom_catalog,
            use_ai=use_ai,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Upload preview failed: {_redact_secrets(str(exc))}")

    preview["catalogs"] = {
        "BS": MultiPeriodIngestor.get_canonical_catalog("BS"),
        "PL": MultiPeriodIngestor.get_canonical_catalog("PL"),
    }
    preview["existing_custom_lines"] = custom_catalog
    return preview


@router.post("/comparisons/{comparison_id}/commit-upload")
async def commit_upload_endpoint(comparison_id: str, req: CommitUploadRequest):
    comp = multi_period_manager.get_comparison(comparison_id, req.company_id)
    if not comp:
        raise HTTPException(status_code=404, detail=f"Comparison '{comparison_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        if not comp.company_id:
            raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
        assert_company_access(ctx, comp.company_id)
    if not req.statements:
        raise HTTPException(status_code=400, detail="No statement data provided to commit.")

    # Group BS and PL statements sharing the same target_column_id or (cutoff_date, period_label)
    max_order = max((p.display_order for p in comp.periods), default=-1)
    grouped_cols: Dict[str, PeriodColumn] = {}

    for stmt_item in req.statements:
        st_kind = "PL" if str(stmt_item.statement_type).upper() == "PL" else "BS"
        norm_scale = normalize_denomination(stmt_item.source_scale)
        scale_factor = get_denomination_factor(norm_scale)

        parsed_lines: List[UploadedStatementLine] = []
        for raw_ln in stmt_item.lines:
            ln = UploadedStatementLine(**raw_ln)
            # Re-normalize from amount_raw if source scale was adjusted in HITL
            ln.amount_normalized = round(float(ln.amount_raw or 0.0) * scale_factor, 2)
            parsed_lines.append(ln)

            # Apply comparison-scoped section override if conflict aligned to uploaded section
            if ln.status == "SECTION_CONFLICT" and (ln.target_line_tag or ln.matched_tag):
                c_tag = ln.target_line_tag or ln.matched_tag or ""
                override_key = f"{st_kind}:{c_tag}"
                if ln.resolution_action == "ALIGN_UPLOADED_SECTION":
                    comp.section_overrides[override_key] = ln.target_section_key or ln.uploaded_section_key or ""
                elif ln.resolution_action in ("ALIGN_CANONICAL_SECTION", "DISPLAY_SEPARATELY", "IGNORE"):
                    comp.section_overrides.pop(override_key, None)

        reported_totals_raw = {k: float(v) for k, v in (stmt_item.reported_totals_raw or {}).items()}
        if reported_totals_raw:
            reported_totals = {k: round(v * scale_factor, 2) for k, v in reported_totals_raw.items()}
        else:
            reported_totals = {k: float(v) for k, v in (stmt_item.reported_totals or {}).items()}
            reported_totals_raw = {k: round(v / scale_factor, 4) for k, v in reported_totals.items()} if scale_factor else dict(reported_totals)
        recon = MultiPeriodIngestor.compute_reconciliation_check(
            lines=parsed_lines,
            reported_totals=reported_totals,
            statement_type=st_kind,
        )
        rec_var = float(recon.get("bs_variance", 0.0) if st_kind == "BS" else recon.get("max_printed_variance", 0.0))
        if st_kind == "BS":
            rec_var = max(rec_var, float(recon.get("max_printed_variance", 0.0)))

        norm_date = MultiPeriodManager.normalize_cutoff_date(stmt_item.cutoff_date or stmt_item.period_label)
        clean_label = MultiPeriodManager.format_period_label(
            stmt_item.period_label or norm_date,
            fallback=stmt_item.period_label or "Custom Period",
        )

        stmt_data = UploadedStatementData(
            statement_type=st_kind,
            period_label=clean_label,
            cutoff_date=norm_date,
            source_filename=stmt_item.source_filename,
            source_type=stmt_item.source_type,
            extraction_method=stmt_item.extraction_method,
            source_scale=norm_scale,
            scale_factor=scale_factor,
            reported_totals=reported_totals,
            reported_totals_raw=reported_totals_raw,
            lines=parsed_lines,
            token_usage=stmt_item.token_usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            has_reconciliation_warning=bool(recon.get("has_warning", False)),
            reconciliation_variance=round(rec_var, 2),
        )

        # Attach to an existing target column or group BS+PL of same upload together
        if stmt_item.target_column_id:
            target_col = next((p for p in comp.periods if p.column_id == stmt_item.target_column_id), None)
            if not target_col:
                raise HTTPException(status_code=404, detail=f"Target period column '{stmt_item.target_column_id}' not found.")
            if st_kind == "BS":
                target_col.bs_data = stmt_data
            else:
                target_col.pl_data = stmt_data
            if clean_label:
                target_col.label = clean_label
            if norm_date:
                target_col.cutoff_date = norm_date
        else:
            grp_key = f"{norm_date}__{clean_label.lower()}"
            if grp_key not in grouped_cols:
                max_order += 1
                col_slug = re.sub(r"[^a-zA-Z0-9]+", "_", clean_label).strip("_")[:24] or "period"
                col_id = f"col_up_{len(comp.periods) + len(grouped_cols) + 1}_{col_slug}"
                while any(p.column_id == col_id for p in comp.periods) or any(c.column_id == col_id for c in grouped_cols.values()):
                    col_id += "_x"
                grouped_cols[grp_key] = PeriodColumn(
                    column_id=col_id,
                    source_type="UPLOADED",
                    label=clean_label,
                    cutoff_date=norm_date,
                    display_order=max_order,
                )
            if st_kind == "BS":
                grouped_cols[grp_key].bs_data = stmt_data
            else:
                grouped_cols[grp_key].pl_data = stmt_data

    for new_col in grouped_cols.values():
        comp.periods.append(new_col)

    MultiPeriodManager._disambiguate_labels(comp.periods)
    multi_period_manager.save_comparison(comp)
    built = MultiPeriodBuilder.build_comparison_matrices(comp)
    built["catalogs"] = {
        "BS": MultiPeriodIngestor.get_canonical_catalog("BS"),
        "PL": MultiPeriodIngestor.get_canonical_catalog("PL"),
    }
    return {"success": True, **built}


@router.get("/comparisons/{comparison_id}/period/{column_id}/reconcile")
async def get_period_reconciliation_endpoint(
    comparison_id: str,
    column_id: str,
    company_id: Optional[str] = None,
):
    comp = multi_period_manager.get_comparison(comparison_id, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Comparison not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        if not comp.company_id:
            raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
        assert_company_access(ctx, comp.company_id)
    col = next((p for p in comp.periods if p.column_id == column_id), None)
    if not col or col.source_type != "UPLOADED":
        raise HTTPException(status_code=404, detail="Uploaded period column not found.")

    built_existing = MultiPeriodBuilder.build_comparison_matrices(comp)
    custom_catalog = built_existing.get("custom_lines_catalog") or []

    stmts = []
    for st_kind, d_obj in (("BS", col.bs_data), ("PL", col.pl_data)):
        if d_obj is None:
            continue
        recon = MultiPeriodIngestor.compute_reconciliation_check(
            lines=d_obj.lines,
            reported_totals=d_obj.reported_totals,
            statement_type=st_kind,  # type: ignore[arg-type]
        )
        stmts.append({
            "preview_id": f"{st_kind}_{col.column_id}",
            "statement_type": st_kind,
            "target_column_id": col.column_id,
            "period_label": col.label,
            "cutoff_date": col.cutoff_date,
            "source_filename": d_obj.source_filename,
            "source_type": d_obj.source_type,
            "extraction_method": d_obj.extraction_method,
            "source_scale": d_obj.source_scale,
            "scale_factor": d_obj.scale_factor,
            "scale_label": get_denomination_label(d_obj.source_scale),
            "reported_totals": d_obj.reported_totals,
            "reported_totals_raw": d_obj.reported_totals_raw or (
                {k: round(v / d_obj.scale_factor, 4) for k, v in d_obj.reported_totals.items()} if d_obj.scale_factor else d_obj.reported_totals
            ),
            "lines": [ln.model_dump(mode="json") for ln in d_obj.lines],
            "reconciliation": recon,
        })

    return {
        "success": True,
        "column_id": col.column_id,
        "period_label": col.label,
        "statements": stmts,
        "catalogs": {
            "BS": MultiPeriodIngestor.get_canonical_catalog("BS"),
            "PL": MultiPeriodIngestor.get_canonical_catalog("PL"),
        },
        "existing_custom_lines": custom_catalog,
    }


@router.get("/comparisons/{comparison_id}/export-excel")
async def export_multi_period_excel_endpoint(comparison_id: str, company_id: Optional[str] = None):
    try:
        comp = multi_period_manager.get_comparison(comparison_id, company_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not comp:
        raise HTTPException(status_code=404, detail=f"Comparison '{comparison_id}' not found.")
    ctx = get_current_auth_ctx_var()
    if ctx is not None:
        if not comp.company_id:
            raise HTTPException(status_code=403, detail="Access denied: Missing company ownership on comparison.")
        assert_company_access(ctx, comp.company_id)

    built = MultiPeriodBuilder.build_comparison_matrices(comp)
    safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", comp.comparison_id)
    fname = f"Multi_Period_Financial_Statements_{safe_id}.xlsx"
    out_dir = config.outputs_dir.resolve()
    out_path = (out_dir / fname).resolve()
    if not out_path.is_relative_to(out_dir):
        raise HTTPException(status_code=403, detail="Access denied: Path traversal detected.")

    from fs_conso.core.company_manager import company_manager
    prof = company_manager.get_company(comp.company_id) if comp.company_id else None
    logo_path = company_manager.get_logo_path(comp.company_id) if comp.company_id else None
    writer = MultiPeriodExcelWriter(
        company_name=prof.company_name if prof else comp.company_name,
        logo_path=logo_path,
    )
    await asyncio.to_thread(writer.write_workbook, out_path, built)

    return FileResponse(
        path=str(out_path),
        filename=fname,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
