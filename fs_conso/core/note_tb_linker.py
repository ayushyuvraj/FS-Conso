"""Trial Balance Linker & Cross-Run Hydration Engine for Step 7 Disclosures.

Links individual Statement Note grid cells and Custom Narrative Disclosure tokens
directly to:
- Consolidated TB (`CTB`): Consolidated_TB account balances (reporting currency, denomination-scaled)
- Translated Entity TB (`TTB`): Entity translated rows (reporting currency, denomination-scaled)
- Step 1 Raw Entity TB (`RTB`): Entity native local-currency uploaded rows (unscaled native currency)

Link metadata (`source_type`, `source_entity_code`, `source_code`, `source_field`, `source_sign`)
persists on Company Profile templates across future consolidation runs and auto-hydrates
whenever run data, JEs, or denomination settings update.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.core.note_ingestor import evaluate_grid_formulas
from fs_conso.models.disclosure import DisclosureCell


def _get_run_denomination_factor(state: Any) -> float:
    if state is None:
        return 1.0
    try:
        df = getattr(state, "denomination_factor", None)
        if df and float(df) > 0:
            return float(df)
        dname = getattr(state, "denomination", None)
        if dname:
            from fs_conso.core.cash_flow_engine import get_denomination_factor
            f = get_denomination_factor(dname)
            if f and float(f) > 0:
                return float(f)
        meta = getattr(state, "run_denomination", None)
        if isinstance(meta, dict) and meta.get("divisor"):
            return max(1e-9, float(meta["divisor"]))
        div = getattr(meta, "divisor", None)
        if div:
            return max(1e-9, float(div))
    except Exception:
        pass
    return 1.0


def _apply_sign_mode(val: float, sign_mode: Optional[str]) -> float:
    mode = (sign_mode or "natural").strip().lower()
    if mode == "negate":
        return -float(val)
    if mode == "abs":
        return abs(float(val))
    return float(val)


def _format_scaled_number(val: float) -> Tuple[float, str]:
    rounded = round(float(val), 2)
    return rounded, f"{rounded:,.2f}"


def _build_tb_lookup_index(state: Any) -> Dict[str, Any]:
    """Builds O(1) lookup dictionaries for CTB, TTB, and RTB once per batch hydration."""
    ctb_by_code: Dict[str, List[Any]] = {}
    ctb = getattr(state, "consolidated_tb", None)
    if ctb and getattr(ctb, "rows", None):
        for r in ctb.rows:
            c_low = (getattr(r, "account_code", "") or "").strip().lower()
            if c_low:
                ctb_by_code.setdefault(c_low, []).append(r)

    ttb_ent_codes: Set[str] = set()
    ttb_by_ent_code: Dict[Tuple[str, str], float] = {}
    ttb_all_by_code: Dict[str, float] = {}
    for tb in (getattr(state, "translated_tbs", None) or []):
        ec = (getattr(tb, "entity_code", "") or "").strip().lower()
        ttb_ent_codes.add(ec)
        for r in (getattr(tb, "rows", None) or []):
            amt = float(getattr(r, "translated_amount", 0.0) or 0.0)
            l_code = (getattr(r, "local_account_code", None) or getattr(r, "account_code", "") or "").strip().lower()
            g_code = (getattr(r, "account_code", "") or "").strip().lower()
            if l_code:
                ttb_by_ent_code[(ec, l_code)] = ttb_by_ent_code.get((ec, l_code), 0.0) + amt
                ttb_all_by_code[l_code] = ttb_all_by_code.get(l_code, 0.0) + amt
            if g_code and g_code != l_code:
                ttb_by_ent_code[(ec, g_code)] = ttb_by_ent_code.get((ec, g_code), 0.0) + amt
                ttb_all_by_code[g_code] = ttb_all_by_code.get(g_code, 0.0) + amt

    rtb_ent_codes: Set[str] = set()
    rtb_by_ent_code: Dict[Tuple[str, str], float] = {}
    rtb_all_by_code: Dict[str, float] = {}
    for tb in (getattr(state, "raw_tbs", None) or []):
        ec = (getattr(tb, "entity_code", "") or "").strip().lower()
        rtb_ent_codes.add(ec)
        for r in (getattr(tb, "rows", None) or []):
            r_code = (getattr(r, "account_code", "") or "").strip().lower()
            if not r_code:
                continue
            amt = float(getattr(r, "amount", 0.0) or 0.0)
            rtb_by_ent_code[(ec, r_code)] = rtb_by_ent_code.get((ec, r_code), 0.0) + amt
            rtb_all_by_code[r_code] = rtb_all_by_code.get(r_code, 0.0) + amt

    return {
        "ctb_by_code": ctb_by_code,
        "ttb_ent_codes": ttb_ent_codes,
        "ttb_by_ent_code": ttb_by_ent_code,
        "ttb_all_by_code": ttb_all_by_code,
        "rtb_ent_codes": rtb_ent_codes,
        "rtb_by_ent_code": rtb_by_ent_code,
        "rtb_all_by_code": rtb_all_by_code,
    }


def resolve_tb_cell_value(
    source_type: str,
    source_code: str,
    state: Any,
    source_entity_code: Optional[str] = None,
    source_field: Optional[str] = None,
    source_sign: str = "natural",
    run_factor: Optional[float] = None,
    use_denomination: bool = True,
    tb_index: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[float], Optional[str]]:
    """Resolves a single TB-linked account balance from `state`."""
    if state is None:
        return None, "No active run state available."
    st = (source_type or "").strip().upper()
    code_target = (source_code or "").strip()
    if not st or not code_target:
        return None, "Missing TB source type or account code."

    factor = float(run_factor) if (run_factor and run_factor > 0) else _get_run_denomination_factor(state)
    code_l = code_target.lower()
    ent_l = (source_entity_code or "").strip().lower()
    field_key = (source_field or "consolidated_total").strip().lower()

    if st == "CTB":
        ctb = getattr(state, "consolidated_tb", None)
        if not ctb or not getattr(ctb, "rows", None):
            return None, "Consolidated Trial Balance is not available."
        if tb_index is not None:
            matches = tb_index["ctb_by_code"].get(code_l, [])
        else:
            matches = [r for r in ctb.rows if (getattr(r, "account_code", "") or "").strip().lower() == code_l]
        if not matches:
            return None, f"Consolidated TB account '{code_target}' not found in current run."
        total = 0.0
        for row in matches:
            if ent_l and field_key in ("entity", "entity_amount", "entity_val"):
                eb = getattr(row, "entity_breakdown", None) or {}
                matched_ent = next((v for k, v in eb.items() if k.strip().lower() == ent_l), 0.0)
                total += float(matched_ent or 0.0)
            elif field_key in ("total_entities", "entities_total"):
                total += float(getattr(row, "total_entities", 0.0) or 0.0)
            elif field_key in ("eliminations", "elim"):
                total += float(getattr(row, "eliminations", 0.0) or 0.0) + float(getattr(row, "adjustments", 0.0) or 0.0)
            elif field_key in ("pre_audit", "pre_audit_consolidated_total"):
                pa = getattr(row, "pre_audit_consolidated_total", None)
                total += float(pa if pa is not None else (getattr(row, "consolidated_total", 0.0) or 0.0))
            else:
                total += float(getattr(row, "consolidated_total", 0.0) or 0.0)

        signed_val = _apply_sign_mode(total, source_sign)
        out = (signed_val / factor) if use_denomination else signed_val
        return round(out, 6), None

    if st == "TTB":
        tbs = getattr(state, "translated_tbs", None) or []
        if not tbs:
            return None, "Translated Entity TBs are not available."
        if tb_index is not None:
            if ent_l:
                if ent_l not in tb_index["ttb_ent_codes"]:
                    return None, f"Translated TB for entity '{source_entity_code}' not found."
                if (ent_l, code_l) not in tb_index["ttb_by_ent_code"]:
                    return None, f"Translated TB account '{code_target}' not found for '{source_entity_code or 'ALL'}'."
                total = tb_index["ttb_by_ent_code"][(ent_l, code_l)]
            else:
                if code_l not in tb_index["ttb_all_by_code"]:
                    return None, f"Translated TB account '{code_target}' not found for 'ALL'."
                total = tb_index["ttb_all_by_code"][code_l]
        else:
            target_tbs = (
                [t for t in tbs if (getattr(t, "entity_code", "") or "").strip().lower() == ent_l]
                if ent_l
                else tbs
            )
            if not target_tbs:
                return None, f"Translated TB for entity '{source_entity_code}' not found."
            total = 0.0
            found = False
            for tb in target_tbs:
                for r in (getattr(tb, "rows", None) or []):
                    l_code = (getattr(r, "local_account_code", None) or getattr(r, "account_code", "") or "").strip().lower()
                    g_code = (getattr(r, "account_code", "") or "").strip().lower()
                    if l_code == code_l or g_code == code_l:
                        found = True
                        total += float(getattr(r, "translated_amount", 0.0) or 0.0)
            if not found:
                return None, f"Translated TB account '{code_target}' not found for '{source_entity_code or 'ALL'}'."
        signed_val = _apply_sign_mode(total, source_sign)
        out = (signed_val / factor) if use_denomination else signed_val
        return round(out, 6), None

    if st == "RTB":
        raw_tbs = getattr(state, "raw_tbs", None) or []
        if not raw_tbs:
            return None, "Step 1 Raw Trial Balances are not available."
        if tb_index is not None:
            if ent_l:
                if ent_l not in tb_index["rtb_ent_codes"]:
                    return None, f"Step 1 Raw TB for entity '{source_entity_code}' not found."
                if (ent_l, code_l) not in tb_index["rtb_by_ent_code"]:
                    return None, f"Step 1 Raw TB account '{code_target}' not found for '{source_entity_code or 'ALL'}'."
                total = tb_index["rtb_by_ent_code"][(ent_l, code_l)]
            else:
                if code_l not in tb_index["rtb_all_by_code"]:
                    return None, f"Step 1 Raw TB account '{code_target}' not found for 'ALL'."
                total = tb_index["rtb_all_by_code"][code_l]
        else:
            target_tbs = (
                [t for t in raw_tbs if (getattr(t, "entity_code", "") or "").strip().lower() == ent_l]
                if ent_l
                else raw_tbs
            )
            if not target_tbs:
                return None, f"Step 1 Raw TB for entity '{source_entity_code}' not found."
            total = 0.0
            found = False
            for tb in target_tbs:
                for r in (getattr(tb, "rows", None) or []):
                    r_code = (getattr(r, "account_code", "") or "").strip().lower()
                    if r_code == code_l:
                        found = True
                        total += float(getattr(r, "amount", 0.0) or 0.0)
            if not found:
                return None, f"Step 1 Raw TB account '{code_target}' not found for '{source_entity_code or 'ALL'}'."
        # Raw Step 1 TB values remain in entity's native functional currency (not reporting denomination-scaled)
        signed_val = _apply_sign_mode(total, source_sign)
        return round(signed_val, 6), None

    return None, f"Unsupported TB source type '{source_type}'."


def hydrate_note_tb_links(
    grid_rows: List[List[DisclosureCell]],
    state: Any,
    run_factor: Optional[float] = None,
    tb_index: Optional[Dict[str, Any]] = None,
    copy_rows: bool = True,
) -> Tuple[List[List[DisclosureCell]], int]:
    """Hydrates all TB-linked cells in `grid_rows` from live state and recalculates intra-note formulas."""
    if not grid_rows:
        return grid_rows, 0

    rows = (
        [[c.model_copy(deep=True) if hasattr(c, "model_copy") else copy.deepcopy(c) for c in r] for r in grid_rows]
        if copy_rows
        else grid_rows
    )
    if state is None:
        return rows, 0

    # Quick check whether any cell actually has a TB link before indexing TBs
    has_any_link = any(
        (getattr(cell, "source_type", None) or "").strip().upper() in ("CTB", "TTB", "RTB")
        and (getattr(cell, "source_code", None) or "").strip()
        and not getattr(cell, "is_overridden", False)
        for row in rows
        for cell in row
    )
    if not has_any_link:
        return rows, 0

    idx = tb_index if tb_index is not None else _build_tb_lookup_index(state)
    updated_count = 0
    for row in rows:
        for cell in row:
            st = (getattr(cell, "source_type", None) or "").strip().upper()
            sc = (getattr(cell, "source_code", None) or "").strip()
            if st not in ("CTB", "TTB", "RTB") or not sc:
                continue
            if getattr(cell, "is_overridden", False):
                continue
            val, err = resolve_tb_cell_value(
                source_type=st,
                source_code=sc,
                state=state,
                source_entity_code=getattr(cell, "source_entity_code", None),
                source_field=getattr(cell, "source_field", None),
                source_sign=getattr(cell, "source_sign", None) or "natural",
                run_factor=run_factor,
                use_denomination=(st in ("CTB", "TTB")),
                tb_index=idx,
            )
            if err is None and val is not None:
                rounded, formatted = _format_scaled_number(val)
                cell.computed_value = rounded
                cell.value = rounded
                cell.data_type = "number"
                cell.align = "right"
                cell.error = None
                updated_count += 1
            elif err:
                cell.computed_value = None
                cell.value = None
                cell.data_type = "blank"
                cell.error = err

    if updated_count > 0:
        rows = evaluate_grid_formulas(rows)
    return rows, updated_count


def hydrate_all_run_notes(company_id: str, state: Any) -> int:
    """Hydrates all existing run notes AND template notes containing TB links into `state.note_disclosures`."""
    if state is None or not company_id:
        return 0
    from fs_conso.core.disclosure_manager import disclosure_manager

    if not isinstance(getattr(state, "note_disclosures", None), dict):
        state.note_disclosures = {}

    factor = _get_run_denomination_factor(state)
    tb_index = _build_tb_lookup_index(state)
    total_hydrated = 0

    for tpl in disclosure_manager.list_company_disclosures(company_id):
        tag = tpl.line_item_tag
        existing = state.note_disclosures.get(tag)
        if isinstance(existing, dict) and existing.get("rows"):
            parsed = [[DisclosureCell(**c) if isinstance(c, dict) else c.model_copy(deep=True) for c in r] for r in existing["rows"]]
            hyd_rows, cnt = hydrate_note_tb_links(parsed, state, run_factor=factor, tb_index=tb_index, copy_rows=False)
            if cnt > 0:
                existing["rows"] = [
                    [c.model_dump(mode="json") if hasattr(c, "model_dump") else c for c in r]
                    for r in hyd_rows
                ]
                total_hydrated += cnt
        elif tpl.rows:
            has_tb_link = any(
                getattr(c, "source_type", None) in ("CTB", "TTB", "RTB") and getattr(c, "source_code", None)
                for r in tpl.rows
                for c in r
            )
            if has_tb_link:
                hyd_rows, cnt = hydrate_note_tb_links(tpl.rows, state, run_factor=factor, tb_index=tb_index, copy_rows=True)
                if cnt > 0:
                    state.note_disclosures[tag] = {
                        "line_item_tag": tag,
                        "line_item_title": tpl.line_item_title,
                        "note_number": tpl.note_number,
                        "col_widths": list(tpl.col_widths or []),
                        "merged_ranges": [m.model_dump(mode="json") if hasattr(m, "model_dump") else m for m in (tpl.merged_ranges or [])],
                        "rows": [
                            [c.model_dump(mode="json") if hasattr(c, "model_dump") else c for c in r]
                            for r in hyd_rows
                        ],
                    }
                    total_hydrated += cnt
    return total_hydrated


def lookup_tb_accounts(
    state: Any,
    tb_kind: str = "CTB",
    entity_code: Optional[str] = None,
    query: str = "",
    run_factor: Optional[float] = None,
    limit: int = 80,
) -> Dict[str, Any]:
    """Returns searchable account catalog from CTB, TTB, or RTB for the Step 7 UI picker."""
    kind = (tb_kind or "CTB").strip().upper()
    q = (query or "").strip().lower()
    factor = float(run_factor) if (run_factor and run_factor > 0) else _get_run_denomination_factor(state)
    ent_l = (entity_code or "").strip().lower()

    entities: List[Dict[str, str]] = []
    seen_e = set()
    if state is not None:
        for tb in (getattr(state, "translated_tbs", None) or getattr(state, "raw_tbs", None) or []):
            ec = getattr(tb, "entity_code", None)
            if ec and ec not in seen_e:
                seen_e.add(ec)
                entities.append(
                    {
                        "entity_code": ec,
                        "entity_name": getattr(tb, "entity_name", None) or ec,
                        "currency": getattr(tb, "currency", None) or getattr(tb, "reporting_currency", None) or "",
                    }
                )

    items: List[Dict[str, Any]] = []
    if state is None:
        return {"kind": kind, "entities": entities, "items": items, "denomination_factor": factor}

    if kind == "CTB":
        ctb = getattr(state, "consolidated_tb", None)
        for r in (getattr(ctb, "rows", None) or []):
            code = getattr(r, "account_code", "") or ""
            desc = getattr(r, "account_description", "") or ""
            if q and q not in code.lower() and q not in desc.lower():
                continue
            raw_amt = float(getattr(r, "consolidated_total", 0.0) or 0.0)
            scaled = round(raw_amt / factor, 2)
            items.append(
                {
                    "source_type": "CTB",
                    "entity_code": "",
                    "code": code,
                    "description": desc,
                    "currency": getattr(ctb, "currency", "") or "INR",
                    "amount_raw": round(raw_amt, 2),
                    "amount_display": scaled,
                    "rollup_hint": "Consolidated TB",
                }
            )
    elif kind == "TTB":
        tbs = getattr(state, "translated_tbs", None) or []
        if ent_l:
            tbs = [t for t in tbs if (getattr(t, "entity_code", "") or "").strip().lower() == ent_l]
        for tb in tbs:
            ec = getattr(tb, "entity_code", "") or ""
            rep_c = getattr(tb, "reporting_currency", "") or "INR"
            for r in (getattr(tb, "rows", None) or []):
                local_c = getattr(r, "local_account_code", None) or getattr(r, "account_code", "") or ""
                grp_c = getattr(r, "account_code", "") or ""
                desc = getattr(r, "account_description", "") or ""
                if q and q not in local_c.lower() and q not in grp_c.lower() and q not in desc.lower() and q not in ec.lower():
                    continue
                raw_amt = float(getattr(r, "translated_amount", 0.0) or 0.0)
                scaled = round(raw_amt / factor, 2)
                items.append(
                    {
                        "source_type": "TTB",
                        "entity_code": ec,
                        "code": local_c,
                        "group_code": grp_c,
                        "description": desc,
                        "currency": rep_c,
                        "amount_raw": round(raw_amt, 2),
                        "amount_display": scaled,
                        "rollup_hint": f"{ec} ({rep_c}) -> L0 {grp_c}",
                    }
                )
    elif kind == "RTB":
        raw_tbs = getattr(state, "raw_tbs", None) or []
        if ent_l:
            raw_tbs = [t for t in raw_tbs if (getattr(t, "entity_code", "") or "").strip().lower() == ent_l]
        for tb in raw_tbs:
            ec = getattr(tb, "entity_code", "") or ""
            nat_c = getattr(tb, "currency", "") or ""
            for r in (getattr(tb, "rows", None) or []):
                code = getattr(r, "account_code", "") or ""
                desc = getattr(r, "account_description", "") or ""
                if q and q not in code.lower() and q not in desc.lower() and q not in ec.lower():
                    continue
                raw_amt = float(getattr(r, "amount", 0.0) or 0.0)
                items.append(
                    {
                        "source_type": "RTB",
                        "entity_code": ec,
                        "code": code,
                        "description": desc,
                        "currency": nat_c,
                        "amount_raw": round(raw_amt, 2),
                        "amount_display": round(raw_amt, 2),
                        "rollup_hint": f"{ec} Raw ({nat_c})",
                    }
                )

    return {
        "kind": kind,
        "entities": entities,
        "items": items[:limit],
        "total_matches": len(items),
        "denomination_factor": factor,
    }
