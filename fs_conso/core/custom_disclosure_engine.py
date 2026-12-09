"""Dynamic Token Resolution & Slash-Catalog Builder for Step 7 Custom Disclosures."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.core.cash_flow_engine import evaluate_workbook_expression
from fs_conso.core.custom_disclosure_manager import derive_plain_header
from fs_conso.core.equity_changes_engine import (
    _read_cell_numeric_from_part,
    lookup_cash_flow_value,
    lookup_statement_value_with_entity,
)
from fs_conso.models.cash_flow import CashFlowStatementState
from fs_conso.models.company import CompanyProfile
from fs_conso.models.custom_disclosure import (
    CustomDisclosureNote,
    DisclosureBlock,
    DisclosureTableCell,
    DisclosureTokenOperand,
    DisclosureTokenSpec,
    InlineSegment,
)
from fs_conso.models.denomination import (
    get_denomination_factor,
    get_denomination_label,
    normalize_denomination,
)
from fs_conso.models.disclosure import DisclosureCell
from fs_conso.models.equity_changes import EquityChangesState


def _format_indian_or_standard_number(val: float, decimals: int = 2) -> str:
    """Formats a float with comma grouping and exact decimal places."""
    fmt = f"{{:,.{max(0, min(6, int(decimals)))}f}}"
    return fmt.format(float(val))


def _resolve_statement_operand(
    source_type: str,
    statement_tag: Optional[str],
    entity_code: Optional[str],
    cell_ref: Optional[str],
    socie_part: Optional[str],
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]],
    run_factor: float,
    use_denomination: bool,
) -> Tuple[Optional[float], Optional[str]]:
    """Resolves a single statement/schedule numeric reference into presentation units."""
    st = (source_type or "BS").upper()
    tag = (statement_tag or "").strip()

    if st in ("BS", "PL"):
        if not tag:
            return None, f"Missing {st} line tag."
        target_stmt = bs_data if st == "BS" else pl_data
        raw_base = lookup_statement_value_with_entity(target_stmt, tag, entity_code)
        if raw_base is None:
            return None, f"{st} line '{tag}' unavailable."
        scaled = (float(raw_base) / run_factor) if use_denomination else float(raw_base)
        return round(scaled, 6), None

    if st == "CFS":
        if not tag:
            return None, "Missing Cash Flow tag."
        raw_base = lookup_cash_flow_value(cf_state, tag)
        if raw_base is None:
            return None, f"Cash Flow line '{tag}' unavailable."
        scaled = (float(raw_base) / run_factor) if use_denomination else float(raw_base)
        return round(scaled, 6), None

    if st == "SOCIE":
        if not socie_state:
            return None, "Statement of Changes in Equity not initialized."
        part_id = (socie_part or "PART_A").upper()
        part_obj = socie_state.part_a if part_id == "PART_A" else socie_state.part_b
        cref = (cell_ref or "").strip().upper()
        if not cref:
            return None, "Missing SOCIE cell reference."
        display_val = _read_cell_numeric_from_part(part_obj, cref)
        if display_val is None:
            return None, f"SOCIE {part_id}!{cref} has no numeric value."
        val = float(display_val) if use_denomination else float(display_val) * run_factor
        return round(val, 6), None

    if st == "NOTE":
        if not tag:
            return None, "Missing Note schedule tag."
        grids = note_grids or {}
        rows = grids.get(tag)
        if not rows:
            return None, f"Note schedule '{tag}' has no saved grid."
        cref = (cell_ref or "").strip()
        if not cref:
            return None, f"Missing cell reference for Note '{tag}'."
        val, err = evaluate_workbook_expression({tag: rows}, cref, default_sheet=tag)
        if err or val is None:
            return None, err or f"Unable to evaluate Note '{tag}!{cref}'."
        out_val = float(val) if use_denomination else float(val) * run_factor
        return round(out_val, 6), None

    return None, f"Unsupported source type '{st}'."


def resolve_token_spec(
    token: DisclosureTokenSpec,
    company_profile: Optional[CompanyProfile],
    period: Optional[str],
    run_name: Optional[str],
    denomination: str,
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]],
    is_preview: bool = False,
) -> Tuple[str, Optional[float], bool, Optional[str]]:
    """Resolves a DisclosureTokenSpec into (resolved_text, resolved_value, is_preview, error)."""
    norm_denom = normalize_denomination(denomination)
    run_factor = get_denomination_factor(norm_denom) or 1.0
    currency = (company_profile.reporting_currency if company_profile else None) or "INR"
    kind = (token.kind or "DATE").upper()

    if kind == "DATE":
        txt = str(period or (company_profile.current_period if company_profile else "") or "").strip()
        return (txt or "Reporting Date"), None, False, None

    if kind == "CURRENCY":
        return str(currency), None, False, None

    if kind == "COMPANY_NAME":
        cname = (company_profile.company_name if company_profile else "") or "Company"
        return str(cname), None, False, None

    if kind == "COMPANY_CODE":
        ccode = (company_profile.company_code if company_profile else "") or ""
        return str(ccode or (company_profile.company_id.upper() if company_profile else "")), None, False, None

    if kind == "RUN_NAME":
        return str(run_name or period or "Consolidation Run"), None, False, None

    if kind == "DENOMINATION":
        return get_denomination_label(norm_denom), None, False, None

    if kind == "SUBSIDIARY_COUNT":
        cnt = 0
        if company_profile and company_profile.entity_hierarchy:
            cnt = sum(1 for e in company_profile.entity_hierarchy.entities.values() if not e.is_parent)
        elif company_profile:
            cnt = int(company_profile.number_of_subsidiaries or 0)
        return str(cnt), float(cnt), False, None

    if kind == "ENTITY_INFO":
        ec = (token.entity_code or "").strip()
        field = (token.entity_field or "name").lower()
        ent = None
        if company_profile and company_profile.entity_hierarchy and ec:
            ent = company_profile.entity_hierarchy.entities.get(ec)
            if not ent:
                for k, v in company_profile.entity_hierarchy.entities.items():
                    if k.lower() == ec.lower():
                        ent = v
                        break
        if not ent:
            return f"[{token.label or ec or 'Entity'}]", None, False, f"Entity '{ec}' not found."
        if field == "currency":
            return str(ent.input_currency or currency), None, False, None
        if field == "ownership_pct":
            pct = round(float(ent.holding_percentage or 0.0) * 100.0, 2)
            return f"{pct:g}%", pct, False, None
        if field == "nci_pct":
            nci = round((1.0 - float(ent.holding_percentage or 0.0)) * 100.0, 2)
            return f"{nci:g}%", nci, False, None
        if field == "code":
            return str(ent.entity_code), None, False, None
        return str(ent.entity_name or ent.entity_code), None, False, None

    if kind == "STMT_LINE":
        if is_preview and (token.source_type or "BS").upper() in ("BS", "PL", "CFS", "SOCIE"):
            lbl = token.label or token.statement_tag or "Line Item"
            prefix = f"{currency} " if token.show_currency else ""
            return f"{prefix}— ({lbl})", None, True, None

        val, err = _resolve_statement_operand(
            source_type=token.source_type or "BS",
            statement_tag=token.statement_tag,
            entity_code=token.entity_code,
            cell_ref=token.cell_ref,
            socie_part=token.socie_part,
            bs_data=bs_data,
            pl_data=pl_data,
            cf_state=cf_state,
            socie_state=socie_state,
            note_grids=note_grids,
            run_factor=run_factor,
            use_denomination=bool(token.use_denomination),
        )
        if err or val is None:
            return f"[{token.label or token.statement_tag or 'Unresolved'}]", None, is_preview, err
        formatted = _format_indian_or_standard_number(val, token.decimals)
        if token.show_currency:
            formatted = f"{currency} {formatted}"
        return formatted, round(val, token.decimals), False, None

    if kind == "SUM_FORMULA":
        operands = list(token.operands or [])
        if not operands:
            return "[Empty Sum]", None, is_preview, "No operands configured."
        if is_preview:
            lbl = token.label or f"Sum ({len(operands)} items)"
            prefix = f"{currency} " if token.show_currency else ""
            return f"{prefix}— ({lbl})", None, True, None

        total_val = 0.0
        errors: List[str] = []
        for op in operands:
            op_val, err = _resolve_statement_operand(
                source_type=op.source_type,
                statement_tag=op.statement_tag,
                entity_code=op.entity_code,
                cell_ref=op.cell_ref,
                socie_part=op.socie_part,
                bs_data=bs_data,
                pl_data=pl_data,
                cf_state=cf_state,
                socie_state=socie_state,
                note_grids=note_grids,
                run_factor=run_factor,
                use_denomination=bool(token.use_denomination),
            )
            if err or op_val is None:
                errors.append(err or op.statement_tag)
            else:
                total_val += (-op_val if op.operator == "-" else op_val)

        if errors:
            return f"[{token.label or 'Formula'}]", None, False, "; ".join(errors)
        formatted = _format_indian_or_standard_number(total_val, token.decimals)
        if token.show_currency:
            formatted = f"{currency} {formatted}"
        return formatted, round(total_val, token.decimals), False, None

    return f"[{token.label or kind}]", None, False, f"Unknown token kind '{kind}'."


def resolve_segments(
    segments: List[InlineSegment],
    **kwargs: Any,
) -> List[InlineSegment]:
    """Resolves every token segment in a segment list while preserving text segments."""
    out: List[InlineSegment] = []
    for seg in (segments or []):
        s_copy = seg.model_copy(deep=True)
        if s_copy.type == "token" and s_copy.token is not None:
            r_text, r_val, is_prev, err = resolve_token_spec(s_copy.token, **kwargs)
            s_copy.resolved_text = r_text
            s_copy.resolved_value = r_val
            s_copy.is_preview = is_prev
            s_copy.resolve_error = err
        out.append(s_copy)
    return out


def resolve_custom_disclosures(
    notes: List[CustomDisclosureNote],
    company_profile: Optional[CompanyProfile],
    period: Optional[str] = None,
    run_name: Optional[str] = None,
    denomination: str = "units",
    bs_data: Optional[Dict[str, Any]] = None,
    pl_data: Optional[Dict[str, Any]] = None,
    cf_state: Optional[CashFlowStatementState] = None,
    socie_state: Optional[EquityChangesState] = None,
    note_grids: Optional[Dict[str, List[List[DisclosureCell]]]] = None,
    is_preview: bool = False,
) -> List[CustomDisclosureNote]:
    """Resolves all tokens in a list of CustomDisclosureNote templates against live run data."""
    ctx = dict(
        company_profile=company_profile,
        period=period,
        run_name=run_name,
        denomination=denomination,
        bs_data=bs_data,
        pl_data=pl_data,
        cf_state=cf_state,
        socie_state=socie_state,
        note_grids=note_grids,
        is_preview=is_preview,
    )
    resolved_notes: List[CustomDisclosureNote] = []
    for note in (notes or []):
        n_copy = note.model_copy(deep=True)
        n_copy.header_segments = resolve_segments(n_copy.header_segments, **ctx)
        n_copy.title_plain = derive_plain_header(n_copy.header_segments)
        res_blocks: List[DisclosureBlock] = []
        for blk in (n_copy.blocks or []):
            b_copy = blk.model_copy(deep=True)
            b_copy.segments = resolve_segments(b_copy.segments, **ctx)
            if b_copy.block_type == "table":
                res_rows: List[List[DisclosureTableCell]] = []
                for row in (b_copy.rows or []):
                    res_row: List[DisclosureTableCell] = []
                    for cell in row:
                        c_copy = cell.model_copy(deep=True)
                        c_copy.segments = resolve_segments(c_copy.segments, **ctx)
                        res_row.append(c_copy)
                    res_rows.append(res_row)
                b_copy.rows = res_rows
            res_blocks.append(b_copy)
        n_copy.blocks = res_blocks
        resolved_notes.append(n_copy)
    return resolved_notes


def build_slash_token_catalog(
    company_profile: Optional[CompanyProfile],
    period: Optional[str],
    run_name: Optional[str],
    denomination: str,
    bs_data: Optional[Dict[str, Any]],
    pl_data: Optional[Dict[str, Any]],
    cf_state: Optional[CashFlowStatementState],
    socie_state: Optional[EquityChangesState],
    note_catalog: List[Dict[str, Any]],
    is_preview: bool = False,
) -> Dict[str, Any]:
    """Builds the searchable Notion-style `/` command catalog for the Step 7 Disclosures editor."""
    norm_denom = normalize_denomination(denomination)
    run_factor = get_denomination_factor(norm_denom) or 1.0
    currency = (company_profile.reporting_currency if company_profile else None) or "INR"

    run_inputs = [
        {"kind": "DATE", "command": "/date", "label": "Reporting Date", "preview": str(period or (company_profile.current_period if company_profile else "") or "Reporting Date")},
        {"kind": "CURRENCY", "command": "/currency", "label": "Base Currency", "preview": currency},
        {"kind": "COMPANY_NAME", "command": "/company", "label": "Company Name", "preview": (company_profile.company_name if company_profile else "") or "Company"},
        {"kind": "COMPANY_CODE", "command": "/code", "label": "Company Code", "preview": (company_profile.company_code if company_profile else "") or ""},
        {"kind": "DENOMINATION", "command": "/denomination", "label": "Report Scale / Denomination", "preview": get_denomination_label(norm_denom)},
        {"kind": "RUN_NAME", "command": "/run", "label": "Run Name", "preview": str(run_name or period or "Active Run")},
        {"kind": "SUBSIDIARY_COUNT", "command": "/subsidiaries", "label": "Number of Subsidiaries", "preview": str(company_profile.number_of_subsidiaries if company_profile else 0)},
    ]

    entities: List[Dict[str, Any]] = []
    entity_codes: List[str] = []
    if company_profile and company_profile.entity_hierarchy:
        for ent in company_profile.entity_hierarchy.entities.values():
            entity_codes.append(ent.entity_code)
            entities.append({
                "entity_code": ent.entity_code,
                "entity_name": ent.entity_name,
                "input_currency": ent.input_currency,
                "holding_percentage": ent.holding_percentage,
                "nci_pct": round((1.0 - float(ent.holding_percentage or 0.0)) * 100.0, 2),
                "is_parent": ent.is_parent,
            })

    def _extract_stmt_items(stmt_data: Optional[Dict[str, Any]], stmt_code: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not stmt_data:
            return out
        for row in (stmt_data.get("rows") or []):
            if row.get("is_header") and not row.get("is_total"):
                continue
            tag = row.get("tag") or row.get("coa_tag") or (f"COA_{row.get('coa_code')}" if row.get("coa_code") else None)
            if not tag:
                continue
            vals = row.get("values") or {}
            net_base = None
            if not is_preview:
                net_base = lookup_statement_value_with_entity(stmt_data, tag, None)
            out.append({
                "source_type": stmt_code,
                "tag": tag,
                "title": row.get("title") or tag,
                "note": row.get("note") or "",
                "is_total": bool(row.get("is_total", False)),
                "preview_value": round(net_base / run_factor, 2) if (net_base is not None) else None,
            })
        return out

    bs_items = _extract_stmt_items(bs_data, "BS")
    pl_items = _extract_stmt_items(pl_data, "PL")

    cfs_items: List[Dict[str, Any]] = [
        {"source_type": "CFS", "tag": "CFO", "title": "Net Cash Flow from Operating Activities (CFO)", "is_total": True, "preview_value": round(float(cf_state.section_totals.get("CFO", 0.0)) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "CFI", "title": "Net Cash Flow from Investing Activities (CFI)", "is_total": True, "preview_value": round(float(cf_state.section_totals.get("CFI", 0.0)) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "CFF", "title": "Net Cash Flow from Financing Activities (CFF)", "is_total": True, "preview_value": round(float(cf_state.section_totals.get("CFF", 0.0)) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "NET_CASH_FLOW", "title": "Net Increase / (Decrease) in Cash & Cash Equivalents", "is_total": True, "preview_value": round(float(cf_state.net_cash_flow or 0.0) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "OPENING_CASH", "title": "Cash & Cash Equivalents at Beginning of Period", "is_total": True, "preview_value": round(float(cf_state.opening_cash.resolved_amount or 0.0) / run_factor, 2) if (cf_state and not is_preview) else None},
        {"source_type": "CFS", "tag": "CLOSING_CASH", "title": "Cash & Cash Equivalents at End of Period", "is_total": True, "preview_value": round(float(cf_state.closing_cash or 0.0) / run_factor, 2) if (cf_state and not is_preview) else None},
    ]
    if cf_state:
        for it in (cf_state.items or []):
            cfs_items.append({
                "source_type": "CFS",
                "tag": it.id,
                "title": it.title,
                "is_total": False,
                "preview_value": round(float(it.resolved_amount or 0.0) / run_factor, 2) if not is_preview else None,
            })

    socie_cells: List[Dict[str, Any]] = []
    if socie_state:
        from openpyxl.utils import get_column_letter
        for part_id, part_obj in [("PART_A", socie_state.part_a), ("PART_B", socie_state.part_b)]:
            rows = part_obj.rows or []
            for r_idx, row in enumerate(rows):
                row_label = ""
                for cell in row:
                    if cell.data_type == "text" and cell.value and not cell.is_header:
                        row_label = str(cell.value).strip()
                        break
                for c_idx, cell in enumerate(row):
                    if cell.is_header:
                        continue
                    val = cell.computed_value if cell.computed_value is not None else cell.resolved_from_link
                    if val is None and cell.data_type == "number":
                        try:
                            val = float(cell.value)
                        except (TypeError, ValueError):
                            val = None
                    if val is not None:
                        cref = f"{get_column_letter(c_idx + 1)}{r_idx + 1}"
                        col_hdr = ""
                        if rows and c_idx < len(rows[0]) and rows[0][c_idx].value:
                            col_hdr = str(rows[0][c_idx].value).strip()
                        label_parts = [p for p in [row_label, col_hdr] if p]
                        socie_cells.append({
                            "source_type": "SOCIE",
                            "socie_part": part_id,
                            "cell_ref": cref,
                            "title": f"{'Part A' if part_id == 'PART_A' else 'Part B'} ! {cref}" + (f" — {' | '.join(label_parts)}" if label_parts else ""),
                            "is_total": bool(cell.is_total),
                            "preview_value": round(float(val), 2) if not is_preview else None,
                        })

    notes_list = [
        {
            "source_type": "NOTE",
            "tag": n.get("line_item_tag"),
            "note_number": n.get("note_number", ""),
            "title": n.get("line_item_title") or n.get("line_item_tag"),
            "total_cell_ref": n.get("total_cell_ref") or "",
            "status": n.get("status", "UNCONFIGURED"),
        }
        for n in (note_catalog or [])
        if n.get("line_item_tag")
    ]

    return {
        "currency": currency,
        "denomination": norm_denom,
        "denomination_label": get_denomination_label(norm_denom),
        "run_inputs": run_inputs,
        "entities": entities,
        "entity_codes": entity_codes,
        "bs_items": bs_items,
        "pl_items": pl_items,
        "cfs_items": cfs_items,
        "socie_cells": socie_cells,
        "note_schedules": notes_list,
    }
