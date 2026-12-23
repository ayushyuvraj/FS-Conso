"""Multi-Modal Reference Financial Statement Format Ingestor.

Extracts a company's authoritative Balance Sheet & Profit and Loss format blueprint
(exact row sequence, mixed inline/bottom rollups, unlabeled totals, blank spacers,
custom intermediate subtotals, sign/parentheses conventions, and row-level styles)
from Images (.png/.jpg/.jpeg/.webp), PDFs (.pdf), and Word (.docx) files.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from defusedxml import DefusedXmlException, ElementTree as DefusedET
from PIL import Image

from fs_conso.config import _clean_key_string, config
from fs_conso.core.step_registry import step_registry
from fs_conso.models.statement_format import (
    FormatRowFormulaComponent,
    FormatRowSpec,
    FormatRowStyle,
    StatementFormatBlueprint,
    sanitize_hex_color,
)

MAX_FORMAT_FILE_BYTES = 15 * 1024 * 1024  # 15 MB per file
MAX_FORMAT_TOTAL_BYTES = 30 * 1024 * 1024  # 30 MB combined upload
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024  # ZIP-bomb guard
MAX_PDF_PAGES = 20
MAX_IMAGE_EDGE_PX = 2048

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SUPPORTED_FORMAT_EXTS = SUPPORTED_IMAGE_EXTS | {".pdf", ".docx"}

_FORMAT_CACHE_LOCK = threading.RLock()
_FORMAT_HASH_CACHE: Dict[str, Tuple[float, StatementFormatBlueprint, Dict[str, Any]]] = {}
_FORMAT_CACHE_TTL_SECONDS = 1800
_FORMAT_CACHE_MAX = 32

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _safe_filename(raw: str) -> str:
    base = (raw or "format").replace("\\", "/").split("/")[-1]
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]", "_", base).strip(".")
    return cleaned or "format_ref"


def _compute_files_hash(files: List[Tuple[str, bytes]]) -> str:
    h = hashlib.sha256()
    for fname, raw in files:
        h.update(_safe_filename(fname).encode("utf-8"))
        h.update(b":")
        h.update(hashlib.sha256(raw).digest())
        h.update(b";")
    return h.hexdigest()


def _detect_sign_from_sample(text_vals: List[str]) -> str:
    """Detects parentheses/negative convention from sample numeric cells."""
    for s in text_vals:
        t = (s or "").strip()
        if t.startswith("(") and t.endswith(")"):
            return "parentheses"
        if t.startswith("-") and re.search(r"\d", t):
            return "negated"
    return "positive"


def _looks_numeric_cell(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if t in ("-", "—", "–"):
        return True
    cleaned = re.sub(r"[(),₹$€£¥\s%]", "", t)
    return bool(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", cleaned))


def _is_note_col_header(text: str) -> bool:
    t = re.sub(r"[^a-z]", "", (text or "").lower())
    return t in ("note", "notes", "noteno", "sch", "schedule")


def _extract_json_payload(raw_text: str) -> Dict[str, Any]:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        raise ValueError("Format AI Agent returned malformed JSON output.")


def _infer_nature_from_text(title: str, sec_path: List[str], stmt: str) -> Optional[str]:
    blob = " ".join([*(sec_path or []), title or ""]).lower()
    if stmt == "PL":
        if "comprehensive" in blob or re.search(r"\boci\b", blob):
            return "OCI"
        if "tax" in blob and "before tax" not in blob and "after tax" not in blob:
            return "Tax"
        if any(k in blob for k in ("revenue", "income", "sales", "turnover", "gain")) and "expense" not in blob and "cost" not in blob:
            return "Income"
        return "Expense"
    if ("equity" in blob and "liabilit" not in blob and "equity accounted" not in blob) or "reserve" in blob or "share capital" in blob or "retained" in blob or "nci" in blob:
        return "Equity"
    if "liabilit" in blob or "payable" in blob or "borrowing" in blob or "provision" in blob or "lease" in blob or "debt" in blob:
        return "Liability"
    if "asset" in blob or "receivable" in blob or "cash" in blob or "inventor" in blob or "equipment" in blob or "goodwill" in blob or "intangible" in blob or "investment" in blob:
        return "Asset"
    return None


class StatementFormatIngestor:
    """Multi-modal Format Blueprint extractor for Images, PDFs, and Word (.docx) files."""

    @classmethod
    def _get_cached(cls, files_hash: str) -> Optional[Tuple[StatementFormatBlueprint, Dict[str, Any]]]:
        now = time.time()
        with _FORMAT_CACHE_LOCK:
            hit = _FORMAT_HASH_CACHE.get(files_hash)
            if not hit:
                return None
            ts, bp, tel = hit
            if now - ts > _FORMAT_CACHE_TTL_SECONDS:
                _FORMAT_HASH_CACHE.pop(files_hash, None)
                return None
            return bp.model_copy(deep=True), dict(tel)

    @classmethod
    def _put_cached(cls, files_hash: str, bp: StatementFormatBlueprint, tel: Dict[str, Any]) -> None:
        now = time.time()
        with _FORMAT_CACHE_LOCK:
            if len(_FORMAT_HASH_CACHE) >= _FORMAT_CACHE_MAX:
                oldest_k = min(_FORMAT_HASH_CACHE.keys(), key=lambda k: _FORMAT_HASH_CACHE[k][0])
                _FORMAT_HASH_CACHE.pop(oldest_k, None)
            _FORMAT_HASH_CACHE[files_hash] = (now, bp.model_copy(deep=True), dict(tel))

    @staticmethod
    def validate_and_prepare_file(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
        """Agent 1 Gate: validates extension, size, magic bytes, PDF encryption, and ZIP/XXE safety."""
        if not raw_bytes:
            raise ValueError(f"Uploaded format file '{filename}' is empty.")
        if len(raw_bytes) > MAX_FORMAT_FILE_BYTES:
            raise ValueError(f"Format file '{filename}' exceeds {MAX_FORMAT_FILE_BYTES // (1024 * 1024)}MB limit.")

        safe_name = _safe_filename(filename)
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_FORMAT_EXTS:
            raise ValueError(
                f"Unsupported format file '{safe_name}'. Upload .png, .jpg, .jpeg, .webp, .pdf, or .docx."
            )

        if ext in SUPPORTED_IMAGE_EXTS:
            try:
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    img.verify()
                with Image.open(io.BytesIO(raw_bytes)) as img2:
                    w, h = img2.size
                    prepared = raw_bytes
                    mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
                    if max(w, h) > MAX_IMAGE_EDGE_PX:
                        scale = MAX_IMAGE_EDGE_PX / float(max(w, h))
                        resized = img2.convert("RGB").resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        resized.save(buf, format="JPEG", quality=88, optimize=True)
                        prepared = buf.getvalue()
                        mime = "image/jpeg"
                    return {"filename": safe_name, "ext": ext, "kind": "IMAGE", "mime_type": mime, "bytes": prepared}
            except Exception as exc:
                raise ValueError(f"Invalid or corrupted image '{safe_name}': {exc}")

        if ext == ".pdf":
            if not raw_bytes.lstrip()[:8].startswith(b"%PDF-"):
                raise ValueError(f"Invalid PDF signature in '{safe_name}'.")
            try:
                import pdfplumber
                with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
                    if getattr(pdf, "is_encrypted", False):
                        raise ValueError(f"Encrypted PDF '{safe_name}' is not supported. Please provide an unlocked PDF.")
                    page_count = len(pdf.pages)
                    if page_count == 0:
                        raise ValueError(f"PDF '{safe_name}' has no pages.")
                    if page_count > MAX_PDF_PAGES:
                        raise ValueError(f"PDF '{safe_name}' has {page_count} pages (max {MAX_PDF_PAGES} pages supported for format reference).")
            except ValueError:
                raise
            except Exception as exc:
                low = str(exc).lower()
                if "password" in low or "encrypt" in low:
                    raise ValueError(f"Encrypted PDF '{safe_name}' is not supported.")
                raise ValueError(f"Could not read PDF '{safe_name}': {exc}")
            return {"filename": safe_name, "ext": ext, "kind": "PDF", "mime_type": "application/pdf", "bytes": raw_bytes}

        # .docx validation with ZIP-bomb & XML traversal protection
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                total_uncompressed = 0
                has_doc_xml = False
                for info in zf.infolist():
                    if ".." in info.filename or info.filename.startswith(("/", "\\")):
                        raise ValueError(f"Unsafe path in DOCX archive '{safe_name}'.")
                    total_uncompressed += max(0, int(info.file_size or 0))
                    if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                        raise ValueError(f"DOCX '{safe_name}' exceeds maximum uncompressed safety threshold.")
                    if info.filename == "word/document.xml":
                        has_doc_xml = True
                if not has_doc_xml:
                    raise ValueError(f"DOCX '{safe_name}' is missing word/document.xml.")
                doc_xml = zf.read("word/document.xml")
                DefusedET.fromstring(doc_xml)
        except DefusedXmlException as exc:
            raise ValueError(f"Invalid or corrupted DOCX '{safe_name}': {exc}")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted DOCX '{safe_name}': {exc}")

        return {"filename": safe_name, "ext": ext, "kind": "DOCX", "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "bytes": raw_bytes}

    @classmethod
    def _extract_docx_deterministic(cls, raw_bytes: bytes, filename: str) -> Optional[Tuple[List[FormatRowSpec], List[FormatRowSpec], str, str]]:
        """Deterministically extracts BS and P&L tables + full visual styling from Word .docx XML."""
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = DefusedET.fromstring(xml_bytes)
        body = root.find(f"{_W_NS}body")
        if body is None:
            return None

        def _para_text(el: Any) -> str:
            texts = [t.text or "" for t in el.iter(f"{_W_NS}t")]
            return re.sub(r"\s+", " ", "".join(texts)).strip()

        def _cell_style_and_text(tc: Any) -> Tuple[str, FormatRowStyle]:
            tc_pr = tc.find(f"{_W_NS}tcPr")
            bg_hex: Optional[str] = None
            b_top = "none"
            b_bot = "none"
            if tc_pr is not None:
                shd = tc_pr.find(f"{_W_NS}shd")
                if shd is not None:
                    fill = shd.attrib.get(f"{_W_NS}fill")
                    if fill and fill.lower() not in ("auto", "ffffff"):
                        bg_hex = sanitize_hex_color(fill)
                borders = tc_pr.find(f"{_W_NS}tcBorders")
                if borders is not None:
                    for b_tag, is_top in ((f"{_W_NS}top", True), (f"{_W_NS}bottom", False)):
                        bel = borders.find(b_tag)
                        if bel is not None:
                            bval = (bel.attrib.get(f"{_W_NS}val") or "").lower()
                            mapped = "double" if bval == "double" else ("medium" if bval in ("thick", "medium") else ("thin" if bval in ("single", "thin") else "none"))
                            if is_top:
                                b_top = mapped
                            else:
                                b_bot = mapped

            bold = False
            italic = False
            text_hex: Optional[str] = None
            indent_lvl = 0
            parts: List[str] = []
            for p in tc.findall(f"{_W_NS}p"):
                p_pr = p.find(f"{_W_NS}pPr")
                if p_pr is not None:
                    ind = p_pr.find(f"{_W_NS}ind")
                    if ind is not None:
                        left_twips = int(ind.attrib.get(f"{_W_NS}left") or 0)
                        if left_twips > 0:
                            indent_lvl = max(indent_lvl, min(6, round(left_twips / 240.0)))
                for r in p.findall(f"{_W_NS}r"):
                    r_pr = r.find(f"{_W_NS}rPr")
                    if r_pr is not None:
                        b_el = r_pr.find(f"{_W_NS}b")
                        if b_el is not None and b_el.attrib.get(f"{_W_NS}val", "1") not in ("0", "false"):
                            bold = True
                        i_el = r_pr.find(f"{_W_NS}i")
                        if i_el is not None and i_el.attrib.get(f"{_W_NS}val", "1") not in ("0", "false"):
                            italic = True
                        c_el = r_pr.find(f"{_W_NS}color")
                        if c_el is not None and text_hex is None:
                            cval = c_el.attrib.get(f"{_W_NS}val")
                            if cval and cval.lower() != "auto":
                                text_hex = sanitize_hex_color(cval)
                    txt = "".join(t.text or "" for t in r.findall(f"{_W_NS}t"))
                    if txt:
                        parts.append(txt)
            full_text = re.sub(r"\s+", " ", " ".join(parts)).strip()
            return full_text, FormatRowStyle(
                bold=bold,
                italic=italic,
                text_color=text_hex,
                bg_color=bg_hex,
                indent_level=indent_lvl,
                border_top=b_top,  # type: ignore[arg-type]
                border_bottom=b_bot,  # type: ignore[arg-type]
            )

        bs_rows: List[FormatRowSpec] = []
        pl_rows: List[FormatRowSpec] = []
        bs_title = "Balance Sheet"
        pl_title = "Statement of Profit and Loss"
        cur_stmt: Optional[str] = None
        last_heading = ""
        row_seq = {"BS": 0, "PL": 0}

        for child in list(body):
            tag = child.tag
            if tag == f"{_W_NS}p":
                txt = _para_text(child)
                if txt:
                    last_heading = txt
                    low = txt.lower()
                    if any(k in low for k in ("balance sheet", "financial position")) and "profit" not in low:
                        cur_stmt = "BS"
                        bs_title = txt
                    elif any(k in low for k in ("profit and loss", "profit & loss", "income statement", "statement of profit")):
                        cur_stmt = "PL"
                        pl_title = txt
            elif tag == f"{_W_NS}tbl":
                trs = child.findall(f"{_W_NS}tr")
                if len(trs) < 2:
                    continue
                parsed_rows: List[Tuple[List[str], List[FormatRowStyle]]] = []
                for tr in trs:
                    tcs = tr.findall(f"{_W_NS}tc")
                    vals: List[str] = []
                    stys: List[FormatRowStyle] = []
                    for tc in tcs:
                        v, st = _cell_style_and_text(tc)
                        vals.append(v)
                        stys.append(st)
                    parsed_rows.append((vals, stys))

                # Determine statement type from header/body text or preceding heading
                table_blob = " ".join(" ".join(v) for v, _ in parsed_rows[:12]).lower() + " " + last_heading.lower()
                if any(k in table_blob for k in ("profit and loss", "profit & loss", "income statement", "revenue from operations", "profit before tax")):
                    stmt = "PL"
                elif any(k in table_blob for k in ("balance sheet", "financial position", "non-current assets", "equity and liabilities")):
                    stmt = "BS"
                elif cur_stmt in ("BS", "PL"):
                    stmt = cur_stmt
                else:
                    stmt = "BS"

                # Identify Note column index (to ignore) & numeric value column indices
                hdr_vals = parsed_rows[0][0]
                note_cols = {ci for ci, hv in enumerate(hdr_vals) if _is_note_col_header(hv)}
                num_col_indices = [
                    ci for ci in range(1, len(hdr_vals))
                    if ci not in note_cols
                ]

                # Skip header row(s) that contain column headings like Particulars / Note / FY2025
                data_start = 0
                for ri, (vals, _) in enumerate(parsed_rows[:3]):
                    v0 = (vals[0] if vals else "").lower()
                    if any(k in v0 for k in ("particulars", "line item", "description", "assets and liabilities")) or any(_is_note_col_header(x) for x in vals):
                        data_start = ri + 1

                stack: List[Dict[str, Any]] = []
                stmt_rows = bs_rows if stmt == "BS" else pl_rows

                for vals, stys in parsed_rows[data_start:]:
                    label = (vals[0] if vals else "").strip()
                    style = stys[0] if stys else FormatRowStyle()
                    # Merge numeric cell border/bg hints onto row style if label cell didn't carry border
                    for ci in num_col_indices:
                        if ci < len(stys):
                            if style.border_top == "none" and stys[ci].border_top != "none":
                                style.border_top = stys[ci].border_top
                            if style.border_bottom == "none" and stys[ci].border_bottom != "none":
                                style.border_bottom = stys[ci].border_bottom
                            if not style.bg_color and stys[ci].bg_color:
                                style.bg_color = stys[ci].bg_color
                            if stys[ci].bold:
                                style.bold = True

                    num_texts = [vals[ci] for ci in num_col_indices if ci < len(vals) and vals[ci]]
                    has_numbers = any(_looks_numeric_cell(nt) for nt in num_texts)
                    is_all_blank = (not label) and (not num_texts)

                    row_seq[stmt] += 1
                    rid = f"{stmt.lower()}_r{row_seq[stmt]:03d}"

                    if is_all_blank:
                        stmt_rows.append(FormatRowSpec(
                            row_id=rid,
                            statement_type=stmt,  # type: ignore[arg-type]
                            order=len(stmt_rows),
                            row_kind="spacer",
                            title="",
                            level=1,
                            style=FormatRowStyle(),
                        ))
                        continue

                    lbl_low = label.lower()
                    is_double = style.border_bottom == "double"
                    is_total_style = is_double or (style.border_top != "none" and style.bold) or lbl_low.startswith("total ")
                    sign_pres = _detect_sign_from_sample(num_texts)

                    # Unlabeled bottom total row (blank description + numbers + borders/bold)
                    if not label and has_numbers:
                        children_ids = stack.pop()["children"] if stack else [
                            r.row_id for r in stmt_rows if r.row_kind in ("line_item", "subtotal")
                        ]
                        style.bold = True
                        style.font_size_role = "grand_total" if is_double else "total"
                        stmt_rows.append(FormatRowSpec(
                            row_id=rid,
                            statement_type=stmt,  # type: ignore[arg-type]
                            order=len(stmt_rows),
                            row_kind="grand_total" if is_double else "subtotal",
                            title="",
                            level=max(1, len(stack) + 1),
                            section_path=[s["title"] for s in stack],
                            rollup_children_ids=list(children_ids),
                            formula_components=[FormatRowFormulaComponent(row_id=cid, sign=1) for cid in children_ids],
                            sign_presentation=sign_pres,  # type: ignore[arg-type]
                            style=style,
                        ))
                        if stack:
                            stack[-1]["children"].append(rid)
                        continue

                    # Header row with no numbers -> Section Header
                    if label and not has_numbers and (style.bold or style.bg_color or re.match(r"^(?:[IVX]+|\d+)\.", label)):
                        sec_path = [s["title"] for s in stack]
                        style.bold = True
                        style.font_size_role = "section"
                        spec = FormatRowSpec(
                            row_id=rid,
                            statement_type=stmt,  # type: ignore[arg-type]
                            order=len(stmt_rows),
                            row_kind="section_header",
                            title=label,
                            level=max(1, 3 - len(stack)),
                            section_path=sec_path,
                            account_nature=_infer_nature_from_text(label, sec_path, stmt),  # type: ignore[arg-type]
                            style=style,
                        )
                        stmt_rows.append(spec)
                        stack.append({"row_id": rid, "title": label, "children": []})
                        continue

                    # Explicit Total / Grand Total row
                    if is_total_style:
                        children_ids = stack.pop()["children"] if stack else [
                            r.row_id for r in stmt_rows if r.row_kind in ("line_item", "subtotal")
                        ]
                        sec_path = [s["title"] for s in stack]
                        style.bold = True
                        style.font_size_role = "grand_total" if is_double else "total"
                        spec = FormatRowSpec(
                            row_id=rid,
                            statement_type=stmt,  # type: ignore[arg-type]
                            order=len(stmt_rows),
                            row_kind="grand_total" if is_double else "subtotal",
                            title=label,
                            level=max(1, 3 - len(stack)),
                            section_path=sec_path,
                            account_nature=_infer_nature_from_text(label, sec_path, stmt),  # type: ignore[arg-type]
                            rollup_children_ids=list(children_ids),
                            formula_components=[FormatRowFormulaComponent(row_id=cid, sign=1) for cid in children_ids],
                            sign_presentation=sign_pres,  # type: ignore[arg-type]
                            style=style,
                        )
                        stmt_rows.append(spec)
                        if stack:
                            stack[-1]["children"].append(rid)
                        continue

                    # Regular Line Item
                    sec_path = [s["title"] for s in stack]
                    spec = FormatRowSpec(
                        row_id=rid,
                        statement_type=stmt,  # type: ignore[arg-type]
                        order=len(stmt_rows),
                        row_kind="line_item",
                        title=label,
                        level=1,
                        section_path=sec_path,
                        account_nature=_infer_nature_from_text(label, sec_path, stmt),  # type: ignore[arg-type]
                        sign_presentation=sign_pres,  # type: ignore[arg-type]
                        style=style,
                    )
                    stmt_rows.append(spec)
                    if stack:
                        stack[-1]["children"].append(rid)

        if not bs_rows and not pl_rows:
            return None
        cls._postprocess_rows(bs_rows, "BS")
        cls._postprocess_rows(pl_rows, "PL")
        return bs_rows, pl_rows, bs_title, pl_title

    @staticmethod
    def _repair_empty_bs_totals(rows: List[FormatRowSpec]) -> None:
        """Deterministically populates missing rollup_children_ids/formula_components on empty BS totals without double-counting."""
        covered: Set[str] = set()
        for idx, r in enumerate(rows):
            if r.row_kind in ("inline_rollup_header", "subtotal", "grand_total"):
                existing_kids = list(r.rollup_children_ids or []) or [
                    fc.row_id for fc in (r.formula_components or [])
                ]
                if r.formula_expression or existing_kids:
                    covered.update(existing_kids)
                    continue

                tl = re.sub(r"\s+", " ", (r.title or "").strip().lower())
                is_eq_liab = ("equity" in tl and "liabilit" in tl) or ("liabilities and equity" in tl)
                is_tot_assets = (
                    "asset" in tl
                    and "equity" not in tl
                    and "liabilit" not in tl
                    and "non-current" not in tl
                    and "non current" not in tl
                    and "current" not in tl
                )
                is_tot_liab = (
                    "liabilit" in tl
                    and "equity" not in tl
                    and "non-current" not in tl
                    and "non current" not in tl
                    and "current" not in tl
                )
                is_tot_eq = "equity" in tl and "liabilit" not in tl and "attributable" not in tl

                eligible_kinds = ("line_item", "pat_link", "inline_rollup_header", "subtotal", "calculated")
                targets: List[str] = []
                for cand in rows[:idx]:
                    if cand.row_kind not in eligible_kinds or cand.row_id in covered:
                        continue
                    cnat = (cand.account_nature or "").strip()
                    if is_eq_liab:
                        if cnat in ("Equity", "Liability") or cand.row_kind == "pat_link":
                            targets.append(cand.row_id)
                    elif is_tot_assets:
                        if cnat == "Asset":
                            targets.append(cand.row_id)
                    elif is_tot_liab:
                        if cnat == "Liability":
                            targets.append(cand.row_id)
                    elif is_tot_eq:
                        if cnat == "Equity" or cand.row_kind == "pat_link":
                            targets.append(cand.row_id)
                    else:
                        r_path = list(r.section_path or [])
                        c_path = list(cand.section_path or [])
                        same_scope = (not r_path) or (c_path[: len(r_path)] == r_path)
                        same_nat = (not r.account_nature) or (cnat == r.account_nature)
                        if same_scope and same_nat:
                            targets.append(cand.row_id)

                if targets:
                    r.rollup_children_ids = list(targets)
                    r.formula_components = [FormatRowFormulaComponent(row_id=cid, sign=1) for cid in targets]
                    covered.update(targets)

    @staticmethod
    def _repair_pl_roles(rows: List[FormatRowSpec]) -> None:
        """Detects canonical PAT/PBT/OCI roles and converts unmapped 'attributable to' lines into attribution_row."""
        attr_prefix: Optional[str] = None
        for r in rows:
            tl = re.sub(r"\s+", " ", (r.title or "").strip().lower())
            if r.row_kind in ("section_header", "attribution_header"):
                if "attributable to" in tl:
                    if "total comprehensive" in tl:
                        attr_prefix = "TOTAL_CI"
                    elif "other comprehensive" in tl or re.search(r"\boci\b", tl):
                        attr_prefix = "OCI"
                    else:
                        attr_prefix = "PAT"
                else:
                    attr_prefix = None
                continue

            if r.row_kind in ("subtotal", "grand_total", "calculated"):
                attr_prefix = None
                if not r.pat_role:
                    if (
                        "profit" in tl
                        and ("for the year" in tl or "for the period" in tl or tl in ("net profit", "net profit/(loss)"))
                        and "attributable" not in tl
                        and "before" not in tl
                        and "comprehensive" not in tl
                    ):
                        r.pat_role = "PAT"
                    elif tl in ("profit before tax", "profit / (loss) before tax", "profit/(loss) before tax", "pbt"):
                        r.pat_role = "PBT"
                    elif tl.startswith("other comprehensive income") and "attributable" not in tl:
                        r.pat_role = "OCI_TOTAL"
                    elif tl.startswith("total comprehensive income") and "attributable" not in tl:
                        r.pat_role = "TOTAL_CI"
                continue

            if attr_prefix and r.row_kind in ("line_item", "attribution_row") and not (r.l0_codes or []):
                if any(k in tl for k in ("owner", "equity holder", "parent", "shareholder", "company")):
                    r.row_kind = "attribution_row"
                    r.pat_role = f"{attr_prefix}_OWNERS"
                elif any(k in tl for k in ("non-controlling", "non controlling", "minority")) or re.search(r"\bnci\b", tl):
                    r.row_kind = "attribution_row"
                    r.pat_role = f"{attr_prefix}_NCI"

    @classmethod
    def repair_blueprint_structure(cls, blueprint: StatementFormatBlueprint) -> StatementFormatBlueprint:
        """Non-destructively repairs missing BS totals and P&L PAT/attribution roles on a blueprint copy."""
        bp = blueprint.model_copy(deep=True)
        cls._postprocess_rows(bp.bs_rows, "BS")
        cls._postprocess_rows(bp.pl_rows, "PL")
        return bp

    @classmethod
    def _postprocess_rows(cls, rows: List[FormatRowSpec], stmt: str) -> None:
        """Normalizes orders, levels (N..1), inline_rollup_header bindings, and P&L PAT/PBT links."""
        max_depth = max((len(r.section_path or []) + 1 for r in rows if r.row_kind != "spacer"), default=3)
        max_depth = max(3, min(10, max_depth))
        by_id = {r.row_id: r for r in rows}

        for idx, r in enumerate(rows):
            r.order = idx
            if r.row_kind == "spacer":
                continue
            depth = len(r.section_path or [])
            if r.row_kind == "line_item":
                r.level = 1
            elif r.row_kind in ("section_header", "inline_rollup_header", "subtotal", "grand_total"):
                r.level = max(2, max_depth - depth)
            if not r.account_nature:
                r.account_nature = _infer_nature_from_text(r.title, r.section_path, stmt)  # type: ignore[assignment]

            # Populate inline_rollup_header children if missing
            if r.row_kind == "inline_rollup_header" and not r.rollup_children_ids:
                target_prefix = list(r.section_path or []) + [r.title]
                direct_children = [
                    cand.row_id
                    for cand in rows[idx + 1 :]
                    if cand.row_kind in ("line_item", "inline_rollup_header")
                    and cand.section_path == target_prefix
                ]
                r.rollup_children_ids = direct_children
                if not r.formula_components:
                    r.formula_components = [FormatRowFormulaComponent(row_id=cid, sign=1) for cid in direct_children]

            # Clean dangling formula component IDs
            r.rollup_children_ids = [cid for cid in r.rollup_children_ids if cid in by_id and cid != r.row_id]
            r.formula_components = [fc for fc in r.formula_components if fc.row_id in by_id and fc.row_id != r.row_id]

        if stmt == "BS":
            cls._repair_empty_bs_totals(rows)
        elif stmt == "PL":
            cls._repair_pl_roles(rows)

    @classmethod
    def _extract_via_gemini_multimodal(
        cls,
        prepared_files: List[Dict[str, Any]],
        gemini_client: Optional[Any] = None,
    ) -> Tuple[List[FormatRowSpec], List[FormatRowSpec], str, str, Dict[str, Any]]:
        """Parallel Agent 2: Extracts verbatim BS & P&L structure, mixed rollup semantics, and visual styling."""
        if gemini_client is None:
            if not config.validate_api_key_strict():
                raise ValueError(
                    "Gemini API key is required to analyze Reference Financial Statement Images/PDFs. "
                    "Configure your API key in Settings or upload a structured .docx table."
                )
            from google import genai
            clean_key = _clean_key_string(config.gemini_api_key or "")
            gemini_client = genai.Client(api_key=clean_key)

        from google.genai import types
        model_name = getattr(config, "gemini_model", None) or "gemini-2.5-flash"

        prompt = """You are an expert IND AS / IFRS Financial Reporting & Visual Layout Architect.
Inspect the attached company financial statement file(s) (images, PDF pages, or document extracts) and extract the EXACT Balance Sheet and Statement of Profit & Loss presentation blueprint.

CRITICAL RULES:
1. AUTO-DETECT STATEMENTS: Separate rows into `balance_sheet` ("BS") and `profit_and_loss` ("PL"). Ignore Cash Flow, SOCIE, or narrative notes unless they are BS/PL.
2. IGNORE NOTE NUMBERS: Completely exclude/ignore the Note column and note reference numbers. Focus 100% on the exact COA line-item hierarchy, sequence, summation structure, and look & feel.
3. VERBATIM LABELS & BLANK ROWS:
   - Copy every visible title verbatim (including numbering like "I. ASSETS", "1. Non-current assets", "(a) Property, plant and equipment").
   - If the statement has an UNLABELED bottom summation row (description cell blank, numbers populated with top/bottom borders), emit it with `title: ""` and `row_kind: "subtotal"` or `"grand_total"`.
   - If there are intentional blank separator rows between major sections, emit `row_kind: "spacer"` with `title: ""`.
4. MIXED ROLLUP & SUMMATION SEMANTICS (CRITICAL):
   - If a header row shows numbers rolled up inline (top rollup), set `row_kind: "inline_rollup_header"` and list its child `row_id`s in `rollup_children_ids`.
   - If a header row has blank numbers and sums at the bottom, set `row_kind: "section_header"` for the header, and `row_kind: "subtotal"` or `"grand_total"` for the bottom total row with `rollup_children_ids` or `formula_components`.
   - For custom intermediate subtotals (e.g. Gross Profit, EBITDA, Profit before exceptional items and tax, PBT, PAT, Total OCI, Total Comprehensive Income, Total Equity & Liabilities), set `formula_components: [{"row_id": "...", "sign": 1 | -1}]` referencing the exact constituent `row_id`s!
5. SIGN & BRACKET CONVENTIONS:
   - Set `sign_presentation`: `"parentheses"` if the company prints values in brackets `(1,234)` (e.g. expenses, tax, or contra-items), `"negated"` if printed with `-1,234`, or `"positive"` otherwise.
6. EXACT VISUAL STYLING:
   - Extract `style` per row: `bold` (bool), `italic` (bool), `bg_color` (6-digit hex `#RRGGBB` if highlighted/shaded, else null), `text_color` (6-digit hex if colored font, else null), `indent_level` (0..6 based on visual left indentation), `border_top` ("none"|"thin"|"medium"|"double"), `border_bottom` ("none"|"thin"|"medium"|"double"), `font_size_role` ("title"|"section"|"normal"|"total"|"grand_total").

Return strictly valid JSON (no markdown fences) matching:
{
  "bs_title": "Balance Sheet",
  "pl_title": "Statement of Profit and Loss",
  "bs_rows": [
    {
      "row_id": "bs_r001",
      "row_kind": "section_header|inline_rollup_header|line_item|subtotal|grand_total|spacer|pat_link",
      "title": "I. ASSETS",
      "section_path": [],
      "account_nature": "Asset|Liability|Equity|null",
      "rollup_children_ids": [],
      "formula_components": [{"row_id": "bs_r002", "sign": 1}],
      "sign_presentation": "positive|parentheses|negated",
      "style": {"bold": true, "italic": false, "bg_color": "#EEF2F6", "text_color": "#001D48", "indent_level": 0, "border_top": "none", "border_bottom": "thin", "font_size_role": "section"}
    }
  ],
  "pl_rows": [ ... ]
}"""

        def _invoke_group(batch: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], int, int]:
            contents: List[Any] = []
            file_notes: List[str] = []
            for pf in batch:
                file_notes.append(pf["filename"])
                if pf["kind"] == "DOCX":
                    # Extract raw text paragraphs/tables if DOCX fell back to Gemini
                    with zipfile.ZipFile(io.BytesIO(pf["bytes"]), "r") as zf:
                        x = DefusedET.fromstring(zf.read("word/document.xml"))
                    lines = ["".join(t.text or "" for t in p.iter(f"{_W_NS}t")).strip() for p in x.iter(f"{_W_NS}p")]
                    contents.append(f"DOCX '{pf['filename']}' text:\n" + "\n".join(ln for ln in lines if ln)[:25000])
                else:
                    contents.append(types.Part.from_bytes(data=pf["bytes"], mime_type=pf["mime_type"]))
            contents.append(f"Attached files: {', '.join(file_notes)}\n\n{prompt}")

            cfg_kw: Dict[str, Any] = {
                "temperature": 0.0,
                "response_mime_type": "application/json",
            }
            if hasattr(types, "ThinkingConfig"):
                cfg_kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)

            resp = gemini_client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(**cfg_kw),
            )
            um = getattr(resp, "usage_metadata", None)
            p_tok = int(getattr(um, "prompt_token_count", 0) or 0) if um is not None else 0
            c_tok = int(getattr(um, "candidates_token_count", 0) or 0) if um is not None else 0
            return _extract_json_payload(getattr(resp, "text", "") or "{}"), p_tok, c_tok

        # Run single combined multimodal pass if <=3 files & <=12MB (preserves cross-page context fastest);
        # otherwise parallelize per-file via ThreadPoolExecutor and merge.
        total_bytes = sum(len(pf["bytes"]) for pf in prepared_files)
        total_p_tok = 0
        total_c_tok = 0
        t0 = time.perf_counter()
        merged_bs_raw: List[Dict[str, Any]] = []
        merged_pl_raw: List[Dict[str, Any]] = []
        bs_title = "Balance Sheet"
        pl_title = "Statement of Profit and Loss"

        if len(prepared_files) <= 3 and total_bytes <= 12 * 1024 * 1024:
            payload, pt, ct = _invoke_group(prepared_files)
            total_p_tok += pt
            total_c_tok += ct
            bs_title = str(payload.get("bs_title") or bs_title).strip()
            pl_title = str(payload.get("pl_title") or pl_title).strip()
            merged_bs_raw = list(payload.get("bs_rows") or [])
            merged_pl_raw = list(payload.get("pl_rows") or [])
        else:
            batches = [[pf] for pf in prepared_files]
            results_by_idx: Dict[int, Dict[str, Any]] = {}
            with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
                fut_map = {pool.submit(_invoke_group, b): i for i, b in enumerate(batches)}
                for fut in as_completed(fut_map):
                    idx = fut_map[fut]
                    payload, pt, ct = fut.result()
                    total_p_tok += pt
                    total_c_tok += ct
                    results_by_idx[idx] = payload
            for idx in sorted(results_by_idx.keys()):
                pl = results_by_idx[idx]
                if pl.get("bs_title"):
                    bs_title = str(pl["bs_title"]).strip()
                if pl.get("pl_title"):
                    pl_title = str(pl["pl_title"]).strip()
                prefix = f"f{idx}_"
                for r in (pl.get("bs_rows") or []):
                    if isinstance(r, dict):
                        rc = dict(r)
                        rc["row_id"] = prefix + str(rc.get("row_id") or uuid.uuid4().hex[:6])
                        rc["rollup_children_ids"] = [prefix + str(x) for x in (rc.get("rollup_children_ids") or [])]
                        rc["formula_components"] = [
                            {"row_id": prefix + str(fc.get("row_id")), "sign": fc.get("sign", 1)}
                            for fc in (rc.get("formula_components") or [])
                            if isinstance(fc, dict) and fc.get("row_id")
                        ]
                        merged_bs_raw.append(rc)
                for r in (pl.get("pl_rows") or []):
                    if isinstance(r, dict):
                        rc = dict(r)
                        rc["row_id"] = prefix + str(rc.get("row_id") or uuid.uuid4().hex[:6])
                        rc["rollup_children_ids"] = [prefix + str(x) for x in (rc.get("rollup_children_ids") or [])]
                        rc["formula_components"] = [
                            {"row_id": prefix + str(fc.get("row_id")), "sign": fc.get("sign", 1)}
                            for fc in (rc.get("formula_components") or [])
                            if isinstance(fc, dict) and fc.get("row_id")
                        ]
                        merged_pl_raw.append(rc)

        def _hydrate(raw_list: List[Dict[str, Any]], stmt: str) -> List[FormatRowSpec]:
            out: List[FormatRowSpec] = []
            seen_ids: set = set()
            for idx, r in enumerate(raw_list):
                if not isinstance(r, dict):
                    continue
                rid = str(r.get("row_id") or f"{stmt.lower()}_r{idx + 1:03d}").strip()
                if rid in seen_ids:
                    rid = f"{rid}_{idx}"
                seen_ids.add(rid)
                raw_style = r.get("style") if isinstance(r.get("style"), dict) else {}
                style = FormatRowStyle(
                    bold=bool(raw_style.get("bold", False)),
                    italic=bool(raw_style.get("italic", False)),
                    text_color=raw_style.get("text_color"),
                    bg_color=raw_style.get("bg_color"),
                    indent_level=max(0, min(8, int(raw_style.get("indent_level") or 0))),
                    border_top=raw_style.get("border_top") if raw_style.get("border_top") in ("none", "thin", "medium", "double") else "none",
                    border_bottom=raw_style.get("border_bottom") if raw_style.get("border_bottom") in ("none", "thin", "medium", "double") else "none",
                    font_size_role=raw_style.get("font_size_role") if raw_style.get("font_size_role") in ("title", "section", "normal", "total", "grand_total") else "normal",
                )
                rkind = r.get("row_kind")
                valid_kinds = {
                    "statement_title", "section_header", "inline_rollup_header",
                    "line_item", "subtotal", "grand_total", "spacer",
                    "pat_link", "attribution_header", "attribution_row",
                }
                if rkind not in valid_kinds:
                    rkind = "line_item"
                sp = r.get("sign_presentation")
                if sp not in ("positive", "parentheses", "negated"):
                    sp = "positive"
                sec_path = [str(x).strip() for x in (r.get("section_path") or []) if str(x).strip()]
                nat = r.get("account_nature")
                if nat not in ("Asset", "Liability", "Equity", "Income", "Expense", "OCI", "Tax"):
                    nat = _infer_nature_from_text(str(r.get("title") or ""), sec_path, stmt)
                fcs = []
                for fc in (r.get("formula_components") or []):
                    if isinstance(fc, dict) and fc.get("row_id"):
                        sgn = -1 if int(fc.get("sign") or 1) < 0 else 1
                        fcs.append(FormatRowFormulaComponent(row_id=str(fc["row_id"]), sign=sgn))  # type: ignore[arg-type]
                out.append(FormatRowSpec(
                    row_id=rid,
                    statement_type=stmt,  # type: ignore[arg-type]
                    order=idx,
                    row_kind=rkind,  # type: ignore[arg-type]
                    title=str(r.get("title") or "").strip(),
                    section_path=sec_path,
                    account_nature=nat,  # type: ignore[arg-type]
                    rollup_children_ids=[str(x) for x in (r.get("rollup_children_ids") or []) if x],
                    formula_components=fcs,
                    sign_presentation=sp,  # type: ignore[arg-type]
                    style=style,
                    is_custom_subtotal=bool(r.get("is_custom_subtotal", False)),
                ))
            if stmt == "PL":
                pos_exp = sum(
                    1 for x in out
                    if x.row_kind == "line_item" and x.account_nature == "Expense" and x.sign_presentation == "positive"
                )
                par_exp = [
                    x for x in out
                    if x.row_kind == "line_item" and x.account_nature == "Expense" and x.sign_presentation == "parentheses"
                ]
                if pos_exp >= 2 and len(par_exp) == 1:
                    par_exp[0].sign_presentation = "positive"
            cls._postprocess_rows(out, stmt)
            return out

        bs_rows = _hydrate(merged_bs_raw, "BS")
        pl_rows = _hydrate(merged_pl_raw, "PL")
        if not bs_rows and not pl_rows:
            raise ValueError("Format AI Agent could not detect any Balance Sheet or Profit & Loss rows from the uploaded file(s).")

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return bs_rows, pl_rows, bs_title, pl_title, {
            "model": model_name,
            "execution_time_ms": elapsed_ms,
            "prompt_tokens": total_p_tok,
            "completion_tokens": total_c_tok,
        }

    @classmethod
    def ingest_files(
        cls,
        files: List[Tuple[str, bytes]],
        gemini_client: Optional[Any] = None,
    ) -> Tuple[StatementFormatBlueprint, Dict[str, Any]]:
        """Runs Agent 1 (FormatQualityGate) and optional Agent 2 (FormatArchitectAgent) with SHA-256 caching."""
        if not files:
            raise ValueError("No reference format files provided.")

        total_sz = sum(len(b) for _, b in files)
        if total_sz > MAX_FORMAT_TOTAL_BYTES:
            raise ValueError(f"Combined format files exceed {MAX_FORMAT_TOTAL_BYTES // (1024 * 1024)}MB limit.")

        t_gate0 = time.perf_counter()
        prepared: List[Dict[str, Any]] = []
        for fname, raw in files:
            prepared.append(cls.validate_and_prepare_file(fname, raw))

        files_hash = _compute_files_hash([(p["filename"], p["bytes"]) for p in prepared])
        cached = cls._get_cached(files_hash)
        if cached is not None:
            bp_c, tel_c = cached
            tel_c = dict(tel_c)
            tel_c["cache_hit"] = True
            return bp_c, tel_c

        active_model = getattr(config, "gemini_model", None) or "gemini-2.5-flash"

        # Fast deterministic path when all uploads are structured .docx files
        all_docx = all(p["kind"] == "DOCX" for p in prepared)
        if all_docx:
            det_bs: List[FormatRowSpec] = []
            det_pl: List[FormatRowSpec] = []
            det_bs_title = "Balance Sheet"
            det_pl_title = "Statement of Profit and Loss"
            all_ok = True
            for p in prepared:
                res = cls._extract_docx_deterministic(p["bytes"], p["filename"])
                if res is None:
                    all_ok = False
                    break
                b_rows, p_rows, bt, pt = res
                det_bs.extend(b_rows)
                det_pl.extend(p_rows)
                if bt:
                    det_bs_title = bt
                if pt:
                    det_pl_title = pt
            if all_ok and (det_bs or det_pl):
                gate_ms = (time.perf_counter() - t_gate0) * 1000.0
                cls._postprocess_rows(det_bs, "BS")
                cls._postprocess_rows(det_pl, "PL")
                bp = StatementFormatBlueprint(
                    blueprint_id=f"fmt_{uuid.uuid4().hex[:10]}",
                    source_files=[p["filename"] for p in prepared],
                    extraction_method="DETERMINISTIC",
                    bs_title=det_bs_title,
                    pl_title=det_pl_title,
                    bs_rows=det_bs,
                    pl_rows=det_pl,
                )
                tel = {
                    "provenance": "DETERMINISTIC",
                    "provenance_label": "Deterministic Match",
                    "model": "Deterministic Rule Engine",
                    "rerouted_to_agent": False,
                    "execution_time_ms": round(gate_ms, 2),
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "cost_usd": 0.0,
                    "cost_inr": 0.0,
                    "cost_usd_formatted": "$0.00",
                    "cost_inr_formatted": "₹0.00",
                    "stages": [
                        {
                            "node_id": "format_ingestor_gate",
                            "agent_role": "FormatQualityGate",
                            "engine": "Deterministic Code",
                            "status": "PASSED",
                            "execution_time_ms": round(gate_ms, 2),
                            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                            "cost_usd": 0.0,
                            "cost_inr": 0.0,
                            "cost_usd_formatted": "$0.00",
                            "cost_inr_formatted": "₹0.00",
                            "details": f"Extracted {len(det_bs)} BS rows & {len(det_pl)} P&L rows with exact Word XML styles deterministically.",
                        }
                    ],
                }
                bp.telemetry = tel
                cls._put_cached(files_hash, bp, tel)
                return bp, tel

        gate_ms = (time.perf_counter() - t_gate0) * 1000.0
        bs_rows, pl_rows, bs_title, pl_title, ai_meta = cls._extract_via_gemini_multimodal(
            prepared, gemini_client=gemini_client
        )
        p_tok = int(ai_meta["prompt_tokens"])
        c_tok = int(ai_meta["completion_tokens"])
        tot_tok = p_tok + c_tok
        ai_ms = float(ai_meta["execution_time_ms"])
        model_used = str(ai_meta["model"] or active_model)
        cost_info = step_registry.calculate_cost(prompt_tokens=p_tok, completion_tokens=c_tok, model_name=model_used)

        stages = [
            {
                "node_id": "format_ingestor_gate",
                "agent_role": "FormatQualityGate",
                "engine": "Deterministic Code",
                "status": "REROUTED",
                "execution_time_ms": round(gate_ms, 2),
                "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "cost_usd": 0.0,
                "cost_inr": 0.0,
                "cost_usd_formatted": "$0.00",
                "cost_inr_formatted": "₹0.00",
                "details": f"Validated {len(prepared)} reference format file(s) ({', '.join(p['filename'] for p in prepared)}) -> routed to Multimodal Vision Format Agent.",
            },
            {
                "node_id": "format_ingestor_agent",
                "agent_role": "FormatArchitectAgent",
                "engine": f"AI Agent ({model_used})",
                "status": "SUCCESS",
                "execution_time_ms": round(ai_ms, 2),
                "token_usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": tot_tok},
                "cost_usd": cost_info["cost_usd"],
                "cost_inr": cost_info["cost_inr"],
                "cost_usd_formatted": cost_info["cost_usd_formatted"],
                "cost_inr_formatted": cost_info["cost_inr_formatted"],
                "details": f"Extracted {len(bs_rows)} BS rows & {len(pl_rows)} P&L rows with visual styles, rollup semantics, and sign conventions.",
            },
        ]
        tel = {
            "provenance": "GEMINI_AI",
            "provenance_label": "AI Agent",
            "model": model_used,
            "rerouted_to_agent": True,
            "execution_time_ms": round(gate_ms + ai_ms, 2),
            "token_usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": tot_tok},
            "cost_usd": cost_info["cost_usd"],
            "cost_inr": cost_info["cost_inr"],
            "cost_usd_formatted": cost_info["cost_usd_formatted"],
            "cost_inr_formatted": cost_info["cost_inr_formatted"],
            "stages": stages,
        }
        bp = StatementFormatBlueprint(
            blueprint_id=f"fmt_{uuid.uuid4().hex[:10]}",
            source_files=[p["filename"] for p in prepared],
            extraction_method="GEMINI_AI",
            bs_title=bs_title,
            pl_title=pl_title,
            bs_rows=bs_rows,
            pl_rows=pl_rows,
            telemetry=tel,
        )
        cls._put_cached(files_hash, bp, tel)
        return bp, tel
