/**
 * Shared Native Excel Grid Interaction Engine (SOCIE, Step 7 Notes, Cash Flow Picker)
 *
 * Provides authentic Excel-grade interactions across every inbuilt spreadsheet:
 * - Single-click select + direct type-to-edit (no double-click required), F2 to edit existing
 * - Arrow / Tab / Enter / Home / End / Escape keyboard navigation
 * - Shift+Arrow, Shift+Click, and mouse-drag multi-cell range selection + selection stats
 * - Ctrl+C / Ctrl+X / Ctrl+V (TSV multi-cell copy/paste compatible with Excel & Google Sheets)
 * - Ctrl+Z / Ctrl+Y (Ctrl+Shift+Z) Undo/Redo history stack (50 levels)
 * - Delete / Backspace range clear, Ctrl+B bold toggle (instantaneous, zero animation)
 * - Alt+= / AutoSum (Σ) + Point-and-Click / Drag-Range cell insertion while typing `=` formulas
 */

(function (global) {
    "use strict";

    const adapters = new Map();
    const histories = new Map(); // gridId -> { undo: [], redo: [] }
    let internalClipboardTsv = "";
    let activeFormulaSession = null; // { gridId, inputEl, replaceStart, replaceEnd, anchorCell }
    let dragState = null; // { gridId, anchorR, anchorC, isFormulaDrag }

    function colToLetter(idx) {
        let n = idx + 1;
        let s = "";
        while (n > 0) {
            const rem = (n - 1) % 26;
            s = String.fromCharCode(65 + rem) + s;
            n = Math.floor((n - 1) / 26);
        }
        return s;
    }

    function toRef(r, c) {
        return `${colToLetter(c)}${r + 1}`;
    }

    function toRangeRef(r1, c1, r2, c2) {
        const sr = Math.min(r1, r2), sc = Math.min(c1, c2);
        const er = Math.max(r1, r2), ec = Math.max(c1, c2);
        if (sr === er && sc === ec) return toRef(sr, sc);
        return `${toRef(sr, sc)}:${toRef(er, ec)}`;
    }

    function cloneRows(rows) {
        return JSON.parse(JSON.stringify(rows || []));
    }

    function ensureHistory(gridId) {
        if (!histories.has(gridId)) {
            histories.set(gridId, { undo: [], redo: [] });
        }
        return histories.get(gridId);
    }

    function pushUndo(gridId) {
        const ad = adapters.get(gridId);
        if (!ad) return;
        const h = ensureHistory(gridId);
        h.undo.push(cloneRows(ad.getRows()));
        if (h.undo.length > 50) h.undo.shift();
        h.redo = [];
    }

    function getNormalizedRange(ad) {
        const sel = ad.getSelection() || { r: 0, c: 0 };
        const anchor = { r: sel.r || 0, c: sel.c || 0 };
        const end = sel.end ? { r: sel.end.r ?? anchor.r, c: sel.end.c ?? anchor.c } : anchor;
        return {
            r1: Math.min(anchor.r, end.r),
            c1: Math.min(anchor.c, end.c),
            r2: Math.max(anchor.r, end.r),
            c2: Math.max(anchor.c, end.c),
            active: anchor,
            end,
        };
    }

    function isCellInRange(ad, r, c) {
        const rng = getNormalizedRange(ad);
        return r >= rng.r1 && r <= rng.r2 && c >= rng.c1 && c <= rng.c2;
    }

    function getRangeSelectionStats(ad) {
        const rows = ad.getRows() || [];
        const rng = getNormalizedRange(ad);
        let count = 0;
        let numCount = 0;
        let sum = 0;
        for (let r = rng.r1; r <= rng.r2 && r < rows.length; r++) {
            for (let c = rng.c1; c <= rng.c2 && c < (rows[r] || []).length; c++) {
                const cell = rows[r][c];
                if (!cell || cell.data_type === "blank" || cell.value === null || cell.value === "") continue;
                count++;
                const n = cell.computed_value !== null && cell.computed_value !== undefined
                    ? Number(cell.computed_value)
                    : (cell.data_type === "number" ? Number(cell.value) : NaN);
                if (!Number.isNaN(n)) {
                    numCount++;
                    sum += n;
                }
            }
        }
        return {
            ref: toRangeRef(rng.r1, rng.c1, rng.r2, rng.c2),
            isMulti: (rng.r2 > rng.r1 || rng.c2 > rng.c1),
            count,
            numCount,
            sum: Math.round(sum * 100) / 100,
        };
    }

    function focusGridHost(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || !ad.getHostEl) return;
        const host = ad.getHostEl();
        if (host) {
            if (!host.hasAttribute("tabindex")) host.setAttribute("tabindex", "0");
            host.focus({ preventScroll: true });
        }
    }

    function _scrollCellIntoView(ad, r, c) {
        if (!ad.getHostEl) return;
        const host = ad.getHostEl();
        if (!host) return;
        const td = host.querySelector(`[data-excel-r="${r}"][data-excel-c="${c}"]`);
        if (td && typeof td.scrollIntoView === "function") {
            td.scrollIntoView({ block: "nearest", inline: "nearest" });
        }
    }

    function registerGrid(gridId, config) {
        adapters.set(gridId, { id: gridId, ...config });
        ensureHistory(gridId);
    }

    function unregisterGrid(gridId) {
        adapters.delete(gridId);
    }

    // --- Point-and-Click Formula Insertion ---

    function beginFormulaSession(gridId, inputEl) {
        if (!inputEl) return;
        activeFormulaSession = {
            gridId,
            inputEl,
            replaceStart: null,
            replaceEnd: null,
            anchorCell: null,
        };
    }

    function clearFormulaSession() {
        activeFormulaSession = null;
    }

    function isInFormulaEditMode(gridId) {
        const activeEl = document.activeElement;
        if (activeEl && (activeEl.tagName === "INPUT" || activeEl.tagName === "TEXTAREA")) {
            const val = String(activeEl.value || "");
            if (val.trim().startsWith("=")) {
                const ownerGrid = activeEl.dataset.excelGridId || (activeFormulaSession && activeFormulaSession.gridId);
                if (ownerGrid === gridId) {
                    if (!activeFormulaSession || activeFormulaSession.inputEl !== activeEl) {
                        beginFormulaSession(gridId, activeEl);
                    }
                    return activeEl;
                }
            }
        }
        return null;
    }

    function _insertRefIntoFormulaInput(refStr, isDragExtend) {
        if (!activeFormulaSession || !activeFormulaSession.inputEl) return;
        const inp = activeFormulaSession.inputEl;
        const curVal = String(inp.value || "");
        if (!curVal.trim().startsWith("=")) return;

        let start = activeFormulaSession.replaceStart;
        let end = activeFormulaSession.replaceEnd;
        if (!isDragExtend || start === null || end === null) {
            const sPos = typeof inp.selectionStart === "number" ? inp.selectionStart : curVal.length;
            const ePos = typeof inp.selectionEnd === "number" ? inp.selectionEnd : sPos;
            // Only replace existing inserted token if user immediately clicks another cell after inserting one without typing an operator
            const charBefore = curVal.slice(0, sPos);
            const atOperatorBoundary = sPos === curVal.length || /[=+\-*/,(:\s]$/.test(charBefore);
            if (!atOperatorBoundary && activeFormulaSession.replaceEnd === sPos && activeFormulaSession.replaceStart !== null) {
                start = activeFormulaSession.replaceStart;
                end = activeFormulaSession.replaceEnd;
            } else {
                start = sPos;
                end = ePos;
            }
        }

        const nextVal = curVal.slice(0, start) + refStr + curVal.slice(end);
        inp.value = nextVal;
        const newEnd = start + refStr.length;
        activeFormulaSession.replaceStart = start;
        activeFormulaSession.replaceEnd = newEnd;
        inp.focus({ preventScroll: true });
        if (typeof inp.setSelectionRange === "function") {
            inp.setSelectionRange(newEnd, newEnd);
        }
        // Trigger oninput handlers (e.g., formula bar sync)
        inp.dispatchEvent(new Event("input", { bubbles: true }));
    }

    // --- Mouse Handlers for Cells ---

    function handleCellMouseDown(evt, gridId, r, c) {
        if (evt.button !== 0) return;
        const ad = adapters.get(gridId);
        if (!ad) return;

        // If user is actively typing a `=` formula in this grid's inline editor or fx bar:
        // Do NOT blur the input; insert/extend cell reference instead!
        const fInput = isInFormulaEditMode(gridId);
        if (fInput) {
            evt.preventDefault();
            evt.stopPropagation();
            activeFormulaSession.anchorCell = { r, c };
            dragState = { gridId, anchorR: r, anchorC: c, isFormulaDrag: true };
            _insertRefIntoFormulaInput(toRef(r, c), false);
            return;
        }

        // If currently editing a non-formula inline cell, let blur commit or commit cleanly first
        const editing = ad.getEditing ? ad.getEditing() : null;
        if (editing && editing.r === r && editing.c === c) {
            return; // Clicking inside the active inline input itself
        }
        if (editing && ad.commitActiveEdit) {
            ad.commitActiveEdit();
        }

        // Prevent browser's post-mousedown default focus transfer (which drops focus to BODY
        // when onRender() replaces table DOM nodes) and avoid accidental text selection during drag.
        evt.preventDefault();

        const curSel = ad.getSelection() || { r: 0, c: 0 };
        if (evt.shiftKey) {
            ad.setSelection({ r: curSel.r, c: curSel.c, end: { r, c } });
        } else {
            ad.setSelection({ r, c, end: { r, c } });
        }
        dragState = { gridId, anchorR: evt.shiftKey ? curSel.r : r, anchorC: evt.shiftKey ? curSel.c : c, isFormulaDrag: false };
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    function handleCellMouseEnter(evt, gridId, r, c) {
        if (!dragState || dragState.gridId !== gridId) return;
        const ad = adapters.get(gridId);
        if (!ad) return;

        if (dragState.isFormulaDrag) {
            const rangeStr = toRangeRef(dragState.anchorR, dragState.anchorC, r, c);
            _insertRefIntoFormulaInput(rangeStr, true);
            return;
        }

        const sel = ad.getSelection() || { r: dragState.anchorR, c: dragState.anchorC };
        if (sel.end && sel.end.r === r && sel.end.c === c) return;
        const nextSel = { r: dragState.anchorR, c: dragState.anchorC, end: { r, c } };
        ad.setSelection(nextSel);
        if (ad.applySelectionClasses) {
            ad.applySelectionClasses(getNormalizedRange(ad), nextSel);
        } else if (ad.onRender) {
            ad.onRender();
        }
    }

    document.addEventListener("mouseup", () => {
        if (dragState) {
            const gid = dragState.gridId;
            const wasFormula = dragState.isFormulaDrag;
            dragState = null;
            if (!wasFormula) {
                const ad = adapters.get(gid);
                if (ad && ad.onSelectionChange) ad.onSelectionChange();
                const editing = ad && ad.getEditing ? ad.getEditing() : null;
                if (!editing && !isInFormulaEditMode(gid)) {
                    focusGridHost(gid);
                }
            }
        }
    });

    // --- Clipboard & Mutation Helpers ---

    function _cellDisplayForCopy(cell) {
        if (!cell) return "";
        if (cell.data_type === "formula" && typeof cell.value === "string" && cell.value.trim().startsWith("=")) {
            return cell.value.trim();
        }
        return cell.value !== null && cell.value !== undefined ? String(cell.value) : "";
    }

    async function copySelection(gridId) {
        const ad = adapters.get(gridId);
        if (!ad) return;
        const rows = ad.getRows() || [];
        const rng = getNormalizedRange(ad);
        const lines = [];
        for (let r = rng.r1; r <= rng.r2 && r < rows.length; r++) {
            const cols = [];
            for (let c = rng.c1; c <= rng.c2 && c < (rows[r] || []).length; c++) {
                cols.push(_cellDisplayForCopy(rows[r][c]));
            }
            lines.push(cols.join("\t"));
        }
        const tsv = lines.join("\n");
        internalClipboardTsv = tsv;
        if (navigator.clipboard && navigator.clipboard.writeText) {
            try { await navigator.clipboard.writeText(tsv); } catch (_) {}
        }
    }

    function clearSelection(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        pushUndo(gridId);
        const rows = ad.getRows() || [];
        const rng = getNormalizedRange(ad);
        for (let r = rng.r1; r <= rng.r2 && r < rows.length; r++) {
            for (let c = rng.c1; c <= rng.c2 && c < (rows[r] || []).length; c++) {
                ad.applyCellRaw(r, c, "", { silent: true });
            }
        }
        if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    async function cutSelection(gridId) {
        await copySelection(gridId);
        clearSelection(gridId);
    }

    function _applyPasteTsv(gridId, tsvText) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly()) || !tsvText) return;
        const rawLines = tsvText.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
        if (rawLines.length > 1 && rawLines[rawLines.length - 1] === "") rawLines.pop();
        const matrix = rawLines.map(ln => ln.split("\t"));
        if (!matrix.length) return;

        pushUndo(gridId);
        const rows = ad.getRows() || [];
        const rng = getNormalizedRange(ad);
        const startR = rng.r1;
        const startC = rng.c1;

        // Auto-expand rows/cols cleanly up to safe bounds (250x35) if paste overflows
        const neededR = Math.min(250, startR + matrix.length);
        const neededC = Math.min(35, startC + Math.max(...matrix.map(m => m.length), 1));
        while (rows.length < neededR) {
            const colCnt = Math.max(rows[0] ? rows[0].length : 0, neededC);
            rows.push(Array.from({ length: colCnt }, () => ({ value: null, computed_value: null, data_type: "blank", is_header: false, is_total: false, bold: false, align: "left" })));
        }
        rows.forEach(row => {
            while (row.length < neededC) {
                row.push({ value: null, computed_value: null, data_type: "blank", is_header: false, is_total: false, bold: false, align: "right" });
            }
        });

        for (let dr = 0; dr < matrix.length && (startR + dr) < rows.length; dr++) {
            for (let dc = 0; dc < matrix[dr].length && (startC + dc) < rows[startR + dr].length; dc++) {
                ad.applyCellRaw(startR + dr, startC + dc, matrix[dr][dc], { silent: true });
            }
        }
        ad.setSelection({
            r: startR,
            c: startC,
            end: { r: Math.min(rows.length - 1, startR + matrix.length - 1), c: Math.min(rows[0].length - 1, startC + matrix[0].length - 1) },
        });
        if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    async function pasteIntoSelection(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        let txt = "";
        if (navigator.clipboard && navigator.clipboard.readText) {
            try { txt = await navigator.clipboard.readText(); } catch (_) {}
        }
        if (!txt) txt = internalClipboardTsv;
        if (txt) _applyPasteTsv(gridId, txt);
    }

    function toggleBoldSelection(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        const rows = ad.getRows() || [];
        if (!rows.length) return;
        pushUndo(gridId);
        const rng = getNormalizedRange(ad);
        const anchorCell = (rows[rng.r1] && rows[rng.r1][rng.c1]) || {};
        const nextBold = !Boolean(anchorCell.bold);
        for (let r = rng.r1; r <= rng.r2 && r < rows.length; r++) {
            for (let c = rng.c1; c <= rng.c2 && c < (rows[r] || []).length; c++) {
                if (rows[r][c]) rows[r][c].bold = nextBold;
            }
        }
        if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    function undo(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        const h = ensureHistory(gridId);
        if (!h.undo.length) return;
        h.redo.push(cloneRows(ad.getRows()));
        const prev = h.undo.pop();
        ad.setRows(prev);
        if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    function redo(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        const h = ensureHistory(gridId);
        if (!h.redo.length) return;
        h.undo.push(cloneRows(ad.getRows()));
        const next = h.redo.pop();
        ad.setRows(next);
        if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    function autoSum(gridId) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        const rows = ad.getRows() || [];
        if (!rows.length) return;
        const rng = getNormalizedRange(ad);
        const r = rng.active.r;
        const c = rng.active.c;

        const isNumCell = (cell) => {
            if (!cell || cell.is_header) return false;
            if (cell.data_type === "number" || cell.data_type === "formula") return true;
            return cell.computed_value !== null && cell.computed_value !== undefined;
        };

        // Scan contiguous numeric cells directly above
        let top = r - 1;
        while (top >= 0 && isNumCell((rows[top] || [])[c])) {
            top--;
        }
        top++;
        let formula = "";
        if (top <= r - 1) {
            formula = `=SUM(${toRef(top, c)}:${toRef(r - 1, c)})`;
        } else {
            // Fallback: scan contiguous numeric cells to the left
            let left = c - 1;
            while (left >= 0 && isNumCell((rows[r] || [])[left])) {
                left--;
            }
            left++;
            if (left <= c - 1) {
                formula = `=SUM(${toRef(r, left)}:${toRef(r, c - 1)})`;
            } else {
                // Open interactive =SUM() in edit mode
                startEditWithSeed(gridId, r, c, "=SUM(");
                return;
            }
        }
        pushUndo(gridId);
        ad.applyCellRaw(r, c, formula);
        if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
        if (ad.onRender) ad.onRender();
        focusGridHost(gridId);
    }

    function insertFormulaSnippet(gridId, snippet) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        const rng = getNormalizedRange(ad);
        startEditWithSeed(gridId, rng.active.r, rng.active.c, snippet);
    }

    function startEditWithSeed(gridId, r, c, seedText) {
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        ad.setSelection({ r, c, end: { r, c } });
        ad.setEditing({ r, c, seed: seedText });
        if (ad.onRender) ad.onRender();
        setTimeout(() => {
            const host = ad.getHostEl ? ad.getHostEl() : document;
            const inp = (host && host.querySelector("input[data-excel-inline='true']")) || document.getElementById("excel-inline-editor") || document.getElementById("socie-inline-editor");
            if (inp) {
                inp.dataset.excelGridId = gridId;
                if (seedText !== null && seedText !== undefined) {
                    inp.value = seedText;
                }
                inp.focus({ preventScroll: true });
                if (seedText !== null && seedText !== undefined && typeof inp.setSelectionRange === "function") {
                    const pos = inp.value.length;
                    inp.setSelectionRange(pos, pos);
                } else if (typeof inp.select === "function") {
                    inp.select();
                }
                if (String(inp.value || "").trim().startsWith("=")) {
                    beginFormulaSession(gridId, inp);
                }
            }
        }, 0);
    }

    // --- Keyboard Handler on Grid Host ---

    function handleGridKeyDown(evt, gridId) {
        const ad = adapters.get(gridId);
        if (!ad) return;

        // Do not intercept if focus is already inside an <input> / <textarea> / <select>
        const target = evt.target;
        if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT")) {
            return;
        }

        const rows = ad.getRows() || [];
        if (!rows.length) return;
        const maxR = rows.length - 1;
        const maxC = Math.max(...rows.map(r => r.length), 1) - 1;
        const rng = getNormalizedRange(ad);
        const cur = rng.active;
        const curEnd = rng.end;
        const mod = evt.ctrlKey || evt.metaKey;
        const readOnly = Boolean(ad.isReadOnly && ad.isReadOnly());

        if (mod && evt.key.toLowerCase() === "c") {
            evt.preventDefault();
            copySelection(gridId);
            return;
        }
        if (mod && evt.key.toLowerCase() === "x") {
            evt.preventDefault();
            if (!readOnly) cutSelection(gridId);
            return;
        }
        if (mod && evt.key.toLowerCase() === "v") {
            evt.preventDefault();
            if (!readOnly) pasteIntoSelection(gridId);
            return;
        }
        if (mod && evt.key.toLowerCase() === "z") {
            evt.preventDefault();
            if (!readOnly) {
                if (evt.shiftKey) redo(gridId);
                else undo(gridId);
            }
            return;
        }
        if (mod && evt.key.toLowerCase() === "y") {
            evt.preventDefault();
            if (!readOnly) redo(gridId);
            return;
        }
        if (mod && evt.key.toLowerCase() === "b") {
            evt.preventDefault();
            if (!readOnly) toggleBoldSelection(gridId);
            return;
        }
        if (evt.altKey && evt.key === "=") {
            evt.preventDefault();
            if (!readOnly) autoSum(gridId);
            return;
        }

        // Navigation keys
        let nextR = evt.shiftKey ? curEnd.r : cur.r;
        let nextC = evt.shiftKey ? curEnd.c : cur.c;
        let handledNav = true;

        if (evt.key === "ArrowUp") nextR = Math.max(0, nextR - 1);
        else if (evt.key === "ArrowDown") nextR = Math.min(maxR, nextR + 1);
        else if (evt.key === "ArrowLeft") nextC = Math.max(0, nextC - 1);
        else if (evt.key === "ArrowRight") nextC = Math.min(maxC, nextC + 1);
        else if (evt.key === "Tab") {
            if (evt.shiftKey) {
                nextC = cur.c > 0 ? cur.c - 1 : maxC;
                nextR = cur.c > 0 ? cur.r : Math.max(0, cur.r - 1);
            } else {
                nextC = cur.c < maxC ? cur.c + 1 : 0;
                nextR = cur.c < maxC ? cur.r : Math.min(maxR, cur.r + 1);
            }
        } else if (evt.key === "Enter") {
            if (readOnly && ad.onReadOnlyPickEnter) {
                evt.preventDefault();
                ad.onReadOnlyPickEnter(rng);
                return;
            }
            nextR = evt.shiftKey ? Math.max(0, cur.r - 1) : Math.min(maxR, cur.r + 1);
            nextC = cur.c;
        } else if (evt.key === "Home") {
            nextR = mod ? 0 : cur.r;
            nextC = 0;
        } else if (evt.key === "End") {
            nextR = mod ? maxR : cur.r;
            nextC = maxC;
        } else {
            handledNav = false;
        }

        if (handledNav) {
            evt.preventDefault();
            if (evt.shiftKey && evt.key !== "Tab" && evt.key !== "Enter") {
                ad.setSelection({ r: cur.r, c: cur.c, end: { r: nextR, c: nextC } });
            } else {
                ad.setSelection({ r: nextR, c: nextC, end: { r: nextR, c: nextC } });
            }
            if (ad.onRender) ad.onRender();
            _scrollCellIntoView(ad, nextR, nextC);
            focusGridHost(gridId);
            return;
        }

        if (evt.key === "Escape") {
            const isMultiRange = rng.r1 !== rng.r2 || rng.c1 !== rng.c2;
            if (isMultiRange) {
                evt.stopPropagation();
                ad.setSelection({ r: cur.r, c: cur.c, end: { r: cur.r, c: cur.c } });
                if (ad.onRender) ad.onRender();
                focusGridHost(gridId);
            }
            return;
        }

        if (readOnly) return;

        if (evt.key === "Delete" || evt.key === "Backspace") {
            evt.preventDefault();
            clearSelection(gridId);
            return;
        }

        if (evt.key === "F2") {
            evt.preventDefault();
            startEditWithSeed(gridId, cur.r, cur.c, null);
            return;
        }

        // Direct type-to-edit on any printable character (exact Excel UX — no double-click needed!)
        if (evt.key.length === 1 && !mod && !evt.altKey) {
            evt.preventDefault();
            startEditWithSeed(gridId, cur.r, cur.c, evt.key);
        }
    }

    function handlePasteEvent(evt, gridId) {
        const target = evt.target;
        if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
        const ad = adapters.get(gridId);
        if (!ad || (ad.isReadOnly && ad.isReadOnly())) return;
        const txt = evt.clipboardData && evt.clipboardData.getData("text/plain");
        if (txt) {
            evt.preventDefault();
            _applyPasteTsv(gridId, txt);
        }
    }

    function handleInlineInputKeyDown(evt, gridId, r, c) {
        const ad = adapters.get(gridId);
        if (!ad) return;
        const rows = ad.getRows() || [];
        const maxR = Math.max(rows.length - 1, 0);
        const maxC = Math.max(...rows.map(rw => rw.length), 1) - 1;

        if (evt.key === "Enter") {
            evt.preventDefault();
            clearFormulaSession();
            pushUndo(gridId);
            ad.setEditing(null);
            ad.applyCellRaw(r, c, evt.target.value, { silent: true });
            const nextR = evt.shiftKey ? Math.max(0, r - 1) : Math.min(maxR, r + 1);
            ad.setSelection({ r: nextR, c, end: { r: nextR, c } });
            if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
            if (ad.onRender) ad.onRender();
            focusGridHost(gridId);
        } else if (evt.key === "Tab") {
            evt.preventDefault();
            clearFormulaSession();
            pushUndo(gridId);
            ad.setEditing(null);
            ad.applyCellRaw(r, c, evt.target.value, { silent: true });
            const nextC = evt.shiftKey ? Math.max(0, c - 1) : Math.min(maxC, c + 1);
            ad.setSelection({ r, c: nextC, end: { r, c: nextC } });
            if (ad.onAfterBatchMutate) ad.onAfterBatchMutate();
            if (ad.onRender) ad.onRender();
            focusGridHost(gridId);
        } else if (evt.key === "Escape") {
            evt.preventDefault();
            evt.stopPropagation();
            clearFormulaSession();
            ad.setEditing(null);
            if (ad.onRender) ad.onRender();
            focusGridHost(gridId);
        }
    }

    function handleInlineInputFocus(evt, gridId) {
        const inp = evt.target;
        if (!inp) return;
        inp.dataset.excelGridId = gridId;
        if (String(inp.value || "").trim().startsWith("=")) {
            beginFormulaSession(gridId, inp);
        }
    }

    function handleInlineInputChange(evt, gridId) {
        const inp = evt.target;
        if (!inp) return;
        inp.dataset.excelGridId = gridId;
        if (String(inp.value || "").trim().startsWith("=")) {
            beginFormulaSession(gridId, inp);
        } else if (activeFormulaSession && activeFormulaSession.inputEl === inp) {
            clearFormulaSession();
        }
    }

    global.ExcelGridEngine = {
        colToLetter,
        toRef,
        toRangeRef,
        registerGrid,
        unregisterGrid,
        pushUndo,
        getNormalizedRange,
        isCellInRange,
        getRangeSelectionStats,
        focusGridHost,
        beginFormulaSession,
        clearFormulaSession,
        isInFormulaEditMode,
        handleCellMouseDown,
        handleCellMouseEnter,
        handleGridKeyDown,
        handlePasteEvent,
        handleInlineInputKeyDown,
        handleInlineInputFocus,
        handleInlineInputChange,
        copySelection,
        cutSelection,
        pasteIntoSelection,
        clearSelection,
        toggleBoldSelection,
        undo,
        redo,
        autoSum,
        insertFormulaSnippet,
        startEditWithSeed,
    };
})(window);
