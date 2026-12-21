/**
 * Step 7 Custom Narrative & Dynamic-Linked Disclosures Workspace (5th Tab)
 * - Notion-style Header + Rich Content Blocks (Paragraph, Subheading, Bullet, Numbered, Summary Table)
 * - Live `/` slash command palette in Header, Content blocks, and Table cells
 * - Dynamic tokens for Reporting Date, Base Currency, Company/Entity info, BS/PL/CFS/SOCIE/Note items, and `/sum` multi-item formulas
 * - Auto-persists to Company Profile and freezes snapshots on Finalized / Audit-Locked runs
 */

const customDisclosureState = {
    initialized: false,
    loading: false,
    saving: false,
    companyId: null,
    isLocked: false,
    isPreview: false,
    notes: [],
    sequenceItems: [],
    hasCompanyTemplate: false,
    sequenceFilter: "",
    activeEntryId: null,
    catalog: {},
    activeNoteId: null,
    dropdownOpen: false,
    saveTimer: null,
    lastFocusTarget: null, // { kind: 'header' | 'block' | 'cell', blockId, rowIdx, colIdx, range }
    slash: {
        open: false,
        mode: "ROOT", // "ROOT" | "STMT" | "ENTITY" | "SUM" | "FORMULA"
        stmtType: "BS",
        periodScope: "CUR", // "CUR" | "PREV"
        entityScope: "",
        query: "",
        activeIdx: 0,
        anchorEl: null,
        savedRange: null,
        slashCharLen: 1,
        sumOperands: [],
        sumLabel: "",
        formulaExpr: "=",
        formulaBindings: {},
        formulaLabel: "",
        formulaFormat: "number", // "number" | "percent" | "ratio"
        formulaDecimals: 2,
        formulaNextVarIdx: 1,
        editingTokenTarget: null, // if editing existing SUM_FORMULA or FORMULA_EXPR chip
    },
    inspector: {
        open: false,
        chipEl: null,
        token: null,
    },
    agent: {
        open: false,
        loading: false,
        prompt: "",
        responseFormat: "auto", // "auto" | "bullets_2_3" | "paragraph" | "single_sentence"
        targetContext: "",
        result: null,
        error: null,
    },
};

function _discUid(prefix = "id") {
    return `${prefix}_${Math.random().toString(36).slice(2, 10)}`;
}

function _discGetActiveEntry() {
    const seq = customDisclosureState.sequenceItems || [];
    if (seq.length > 0) {
        let found = seq.find(it => it.entry_id === customDisclosureState.activeEntryId);
        if (!found && customDisclosureState.activeNoteId) {
            found = seq.find(it => it.entry_id === `disc:${customDisclosureState.activeNoteId}`);
        }
        if (!found) found = seq[0];
        customDisclosureState.activeEntryId = found.entry_id;
        if (found.item_kind === "DISCLOSURE" && found.note_id) {
            customDisclosureState.activeNoteId = found.note_id;
        }
        return found;
    }
    return null;
}

function _discGetActiveNote() {
    if (!customDisclosureState.notes.length) return null;
    const found = customDisclosureState.notes.find(n => n.note_id === customDisclosureState.activeNoteId);
    if (found) return found;
    customDisclosureState.activeNoteId = customDisclosureState.notes[0].note_id;
    return customDisclosureState.notes[0];
}

function _discFormatPreviewNum(val, decimals = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("en-IN", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
    });
}

function _discTokenChipLabel(seg) {
    const tok = seg.token || {};
    if (seg.resolved_text && !seg.is_preview) return seg.resolved_text;
    if (seg.is_preview) {
        if (tok.kind === "STMT_LINE" || tok.kind === "SUM_FORMULA" || tok.kind === "FORMULA_EXPR") {
            const cur = customDisclosureState.catalog?.currency || "";
            const pfx = tok.show_currency && cur ? `${cur} ` : "";
            return `${pfx}— (${tok.label || tok.formula_expr || tok.statement_tag || "Populates on run"})`;
        }
    }
    return seg.resolved_text || tok.label || tok.formula_expr || `/${String(tok.kind || "token").toLowerCase()}`;
}

function _discTokenBadgeTypeLabel(tok) {
    const k = String(tok?.kind || "").toUpperCase();
    const isPrev = String(tok?.period_scope || "CUR").toUpperCase() === "PREV";
    const pPfx = isPrev ? "PREV·" : "";
    if (k === "DATE") return "DATE";
    if (k === "CURRENCY") return "FX";
    if (k === "COMPANY_NAME" || k === "COMPANY_CODE" || k === "RUN_NAME" || k === "SUBSIDIARY_COUNT") return "META";
    if (k === "DENOMINATION") return "SCALE";
    if (k === "ENTITY_INFO") return tok.entity_code || "ENT";
    if (k === "STMT_LINE") return `${pPfx}${tok.source_type || "STMT"}`;
    if (k === "SUM_FORMULA") return "SUM";
    if (k === "FORMULA_EXPR") return "FX=";
    return "LINK";
}

function _renderSegmentsToHtml(segments) {
    const segs = Array.isArray(segments) ? segments : [];
    return segs.map(seg => {
        if (seg.type === "token" && seg.token) {
            const tok = seg.token;
            const tokJson = escapeHtml(JSON.stringify(tok));
            const label = escapeHtml(_discTokenChipLabel(seg));
            const badge = escapeHtml(_discTokenBadgeTypeLabel(tok));
            const isErr = Boolean(seg.resolve_error);
            const isPrev = Boolean(seg.is_preview);
            const cls = isErr
                ? "disc-token-chip is-error"
                : (isPrev ? "disc-token-chip is-preview" : "disc-token-chip");
            const title = escapeHtml(
                isErr
                    ? `Unresolved: ${seg.resolve_error}`
                    : `${tok.label || tok.kind} (click to inspect)`
            );
            return `<span contenteditable="false" class="${cls}" data-token-id="${escapeHtml(tok.token_id || "")}" data-token-json="${tokJson}" title="${title}"><span class="disc-token-tag">${badge}</span><span class="disc-token-val">${label}</span></span>`;
        }
        let txtHtml = escapeHtml(seg.text || "").replace(/\n/g, "<br>");
        if (!txtHtml) return "";
        if (seg.bold) txtHtml = `<strong>${txtHtml}</strong>`;
        if (seg.italic) txtHtml = `<em>${txtHtml}</em>`;
        if (seg.underline) txtHtml = `<u>${txtHtml}</u>`;
        return txtHtml;
    }).join("");
}

function _serializeElementToSegments(rootEl) {
    if (!rootEl) return [];
    const out = [];

    function pushText(txt, styles) {
        if (!txt) return;
        const cleanTxt = txt.replace(/\u200B/g, "");
        if (!cleanTxt) return;
        const last = out[out.length - 1];
        if (
            last &&
            last.type === "text" &&
            Boolean(last.bold) === Boolean(styles.bold) &&
            Boolean(last.italic) === Boolean(styles.italic) &&
            Boolean(last.underline) === Boolean(styles.underline)
        ) {
            last.text += cleanTxt;
        } else {
            out.push({
                type: "text",
                text: cleanTxt,
                bold: Boolean(styles.bold),
                italic: Boolean(styles.italic),
                underline: Boolean(styles.underline),
            });
        }
    }

    function walk(node, styles) {
        if (!node) return;
        if (node.nodeType === Node.TEXT_NODE) {
            pushText(node.nodeValue || "", styles);
            return;
        }
        if (node.nodeType !== Node.ELEMENT_NODE) return;

        if (node.classList && node.classList.contains("disc-token-chip")) {
            const rawJson = node.getAttribute("data-token-json") || "{}";
            try {
                const tok = JSON.parse(rawJson);
                out.push({
                    type: "token",
                    token: tok,
                });
            } catch (_) {
                // ignore malformed chip
            }
            return;
        }

        const tag = node.tagName.toUpperCase();
        if (tag === "BR") {
            pushText("\n", styles);
            return;
        }

        const nextStyles = {
            bold: styles.bold || tag === "B" || tag === "STRONG",
            italic: styles.italic || tag === "I" || tag === "EM",
            underline: styles.underline || tag === "U",
        };
        const isBlock = tag === "DIV" || tag === "P";
        if (isBlock && out.length > 0) {
            const prev = out[out.length - 1];
            if (prev.type !== "text" || !prev.text.endsWith("\n")) {
                pushText("\n", styles);
            }
        }
        node.childNodes.forEach(ch => walk(ch, nextStyles));
    }

    walk(rootEl, { bold: false, italic: false, underline: false });
    return out;
}

// ---------------------------------------------------------------------------
// Data Fetching & Synchronization
// ---------------------------------------------------------------------------

async function refreshCustomDisclosures(forceSelectNoteId = null) {
    if (customDisclosureState.loading) return;
    customDisclosureState.loading = true;
    try {
        const res = await fetch("/api/step7/custom-disclosures");
        const data = await res.json();
        if (data && data.success) {
            customDisclosureState.companyId = data.company_id || null;
            customDisclosureState.notes = Array.isArray(data.notes) ? data.notes : [];
            customDisclosureState.sequenceItems = Array.isArray(data.sequence_items) ? data.sequence_items : [];
            customDisclosureState.hasCompanyTemplate = Boolean(data.has_company_template);
            customDisclosureState.catalog = data.catalog || {};
            customDisclosureState.isLocked = Boolean(data.is_locked) || (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_7.edit_statements"));
            customDisclosureState.isPreview = Boolean(data.is_preview);

            const seq = customDisclosureState.sequenceItems;
            if (forceSelectNoteId) {
                const hit = seq.find(it => it.entry_id === forceSelectNoteId || it.entry_id === `disc:${forceSelectNoteId}` || it.note_id === forceSelectNoteId);
                if (hit) {
                    customDisclosureState.activeEntryId = hit.entry_id;
                    if (hit.item_kind === "DISCLOSURE" && hit.note_id) customDisclosureState.activeNoteId = hit.note_id;
                }
            }
            if (!customDisclosureState.activeEntryId || !seq.some(it => it.entry_id === customDisclosureState.activeEntryId)) {
                const fallback = seq[0] || null;
                customDisclosureState.activeEntryId = fallback ? fallback.entry_id : null;
                if (fallback && fallback.item_kind === "DISCLOSURE" && fallback.note_id) {
                    customDisclosureState.activeNoteId = fallback.note_id;
                }
            }
            if (
                !customDisclosureState.activeNoteId ||
                !customDisclosureState.notes.some(n => n.note_id === customDisclosureState.activeNoteId)
            ) {
                customDisclosureState.activeNoteId = customDisclosureState.notes.length
                    ? customDisclosureState.notes[0].note_id
                    : null;
            }
            customDisclosureState.initialized = true;
        }
    } catch (err) {
        console.error("Failed to fetch custom disclosures:", err);
    } finally {
        customDisclosureState.loading = false;
    }
}

function _setDisclosuresSaveIndicator(_mode) {
    // Background autosave runs silently (Notion-style) without toolbar pill clutter.
}

function _syncActiveNoteFromDom() {
    const note = _discGetActiveNote();
    if (!note) return null;
    const numInput = document.getElementById("disc-note-number-input");
    if (numInput) {
        note.note_number = numInput.value.trim();
        if (note._lastSavedNumber === undefined) note._lastSavedNumber = note.note_number;
    }

    const hdrEl = document.getElementById("disc-header-editor");
    if (hdrEl) {
        note.header_segments = _serializeElementToSegments(hdrEl);
    }

    (note.blocks || []).forEach(blk => {
        if (blk.block_type === "table") {
            (blk.rows || []).forEach((row, rIdx) => {
                row.forEach((cell, cIdx) => {
                    const cellEl = document.querySelector(
                        `[data-disc-cell-block="${blk.block_id}"][data-disc-row="${rIdx}"][data-disc-col="${cIdx}"]`
                    );
                    if (cellEl) {
                        cell.segments = _serializeElementToSegments(cellEl);
                    }
                });
            });
        } else {
            const blkEl = document.querySelector(`[data-disc-block-editor="${blk.block_id}"]`);
            if (blkEl) {
                blk.segments = _serializeElementToSegments(blkEl);
            }
        }
    });
    return note;
}

function scheduleCustomDisclosureSave(immediate = false) {
    if (customDisclosureState.isLocked) return;
    _setDisclosuresSaveIndicator("SAVING");
    if (customDisclosureState.saveTimer) {
        clearTimeout(customDisclosureState.saveTimer);
        customDisclosureState.saveTimer = null;
    }
    const runner = () => saveActiveCustomDisclosure({ reRender: false });
    if (immediate) {
        runner();
    } else {
        customDisclosureState.saveTimer = setTimeout(runner, 550);
    }
}

async function saveActiveCustomDisclosure(opts = { reRender: true }) {
    if (customDisclosureState.isLocked) return;
    const note = _syncActiveNoteFromDom();
    if (!note) return;
    customDisclosureState.saving = true;
    _setDisclosuresSaveIndicator("SAVING");
    try {
        const res = await fetch("/api/step7/custom-disclosures", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                note_id: note.note_id,
                note_number: note.note_number || "",
                order_index: note.order_index || 0,
                header_segments: note.header_segments || [],
                blocks: note.blocks || [],
            }),
        });
        const data = await res.json();
        if (!res.ok) {
            const msg = data?.detail || "Could not save disclosure note.";
            _showSequenceInlineBanner(msg, "error");
            if (typeof showToast === "function") showToast("Validation Error", msg, "error");
            const numInput = document.getElementById("disc-note-number-input");
            const prev = (customDisclosureState.sequenceItems || []).find(it => it.note_id === note.note_id);
            if (numInput && prev) numInput.value = prev.note_number || "";
            return;
        }
        if (data && data.success) {
            customDisclosureState.notes = Array.isArray(data.notes) ? data.notes : customDisclosureState.notes;
            customDisclosureState.sequenceItems = Array.isArray(data.sequence_items) ? data.sequence_items : customDisclosureState.sequenceItems;
            customDisclosureState.catalog = data.catalog || customDisclosureState.catalog;
            if (typeof syncStatementsFromUnifiedApi === "function") syncStatementsFromUnifiedApi(data);
            _renderDisclosuresDropdownMenu();
            _refreshSequenceRailDom();
            _updateDisclosuresTabLabel();
            if (opts.reRender) {
                const container = document.getElementById("step7-disclosures-container");
                if (container) _renderCustomDisclosureWorkspace(container);
            } else {
                // Refresh live token values cleanly in-place without disturbing caret if user isn't mid-edit
                _refreshDisplayedTokenValuesInDom();
            }
            _setDisclosuresSaveIndicator("SYNCED");
        }
    } catch (err) {
        console.error("Error saving custom disclosure:", err);
    } finally {
        customDisclosureState.saving = false;
    }
}

function _refreshDisplayedTokenValuesInDom() {
    const note = _discGetActiveNote();
    if (!note) return;
    const tokMap = {};
    const collect = (segs) => {
        (segs || []).forEach(s => {
            if (s.type === "token" && s.token && s.token.token_id) {
                tokMap[s.token.token_id] = s;
            }
        });
    };
    collect(note.header_segments);
    (note.blocks || []).forEach(b => {
        collect(b.segments);
        (b.rows || []).forEach(r => r.forEach(c => collect(c.segments)));
    });
    document.querySelectorAll(".disc-token-chip").forEach(chip => {
        const tid = chip.getAttribute("data-token-id");
        const seg = tid ? tokMap[tid] : null;
        if (!seg) return;
        const valSpan = chip.querySelector(".disc-token-val");
        if (valSpan) valSpan.textContent = _discTokenChipLabel(seg);
        chip.classList.toggle("is-error", Boolean(seg.resolve_error));
        chip.classList.toggle("is-preview", Boolean(seg.is_preview));
    });
}

// ---------------------------------------------------------------------------
// 5th Tab Dropdown Control & Note Lifecycle
// ---------------------------------------------------------------------------

function _updateDisclosuresTabLabel() {
    const btn = document.querySelector('[data-stmt-tab="DISCLOSURES"]');
    if (!btn) return;
    const lblSpan = btn.querySelector("#disc-tab-btn-label");
    if (!lblSpan) return;
    const cnt = (customDisclosureState.sequenceItems || []).length || customDisclosureState.notes.length;
    lblSpan.textContent = cnt > 0 ? `Disclosures (${cnt})` : "Disclosures";
}

function closeDisclosuresDropdown() {
    customDisclosureState.dropdownOpen = false;
    const menu = document.getElementById("step7-disclosures-dropdown");
    if (menu) menu.classList.add("hidden");
}

async function toggleDisclosuresDropdown(e) {
    if (e) e.stopPropagation();
    if (typeof closeCfsCompanyFormatPopover === "function") closeCfsCompanyFormatPopover();
    if (typeof closeAuditSealPopover === "function") closeAuditSealPopover();

    const menu = document.getElementById("step7-disclosures-dropdown");
    if (!menu) return;
    const willOpen = menu.classList.contains("hidden");
    if (!willOpen) {
        closeDisclosuresDropdown();
        return;
    }
    if (!customDisclosureState.initialized) {
        await refreshCustomDisclosures();
    }
    customDisclosureState.dropdownOpen = true;
    _renderDisclosuresDropdownMenu();
    menu.classList.remove("hidden");
}

function _nextAvailableTopSeqNumber() {
    const seq = customDisclosureState.sequenceItems || [];
    let maxTop = 0;
    seq.forEach(it => {
        const first = parseInt(String(it.note_number || "").split(".")[0], 10);
        if (!Number.isNaN(first) && first > maxTop) maxTop = first;
    });
    return String(maxTop + 1);
}

function _discSvgGripSixDots() {
    return typeof _cfsSvgGrip === "function"
        ? _cfsSvgGrip()
        : `<svg class="w-3.5 h-3.5" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="5.5" cy="3.5" r="1.15"/><circle cx="10.5" cy="3.5" r="1.15"/><circle cx="5.5" cy="8" r="1.15"/><circle cx="10.5" cy="8" r="1.15"/><circle cx="5.5" cy="12.5" r="1.15"/><circle cx="10.5" cy="12.5" r="1.15"/></svg>`;
}

function _discStopAutoScroll() {
    if (customDisclosureState._autoScrollRaf) {
        cancelAnimationFrame(customDisclosureState._autoScrollRaf);
        customDisclosureState._autoScrollRaf = null;
    }
    customDisclosureState._autoScrollState = null;
}

function _discUpdateAutoScroll(evt, rowOrContainerEl) {
    if (!customDisclosureState.dragPayload) return;
    const scrollEl = rowOrContainerEl
        ? (rowOrContainerEl.closest("#disc-sequence-rail-list, #step7-disclosures-dropdown-scroll") || rowOrContainerEl)
        : null;
    if (!scrollEl || scrollEl.scrollHeight <= scrollEl.clientHeight) {
        _discStopAutoScroll();
        return;
    }
    const rect = scrollEl.getBoundingClientRect();
    const edgePx = Math.min(54, Math.max(28, rect.height * 0.16));
    let speed = 0;
    if (evt.clientY < rect.top + edgePx && scrollEl.scrollTop > 0) {
        const ratio = Math.min(1, Math.max(0, (rect.top + edgePx - evt.clientY) / edgePx));
        speed = -Math.max(4, Math.round(4 + ratio * 14));
    } else if (evt.clientY > rect.bottom - edgePx && scrollEl.scrollTop + scrollEl.clientHeight < scrollEl.scrollHeight) {
        const ratio = Math.min(1, Math.max(0, (evt.clientY - (rect.bottom - edgePx)) / edgePx));
        speed = Math.max(4, Math.round(4 + ratio * 14));
    }
    if (speed === 0) {
        _discStopAutoScroll();
        return;
    }
    customDisclosureState._autoScrollState = { el: scrollEl, speed };
    if (!customDisclosureState._autoScrollRaf) {
        const step = () => {
            const st = customDisclosureState._autoScrollState;
            if (!st || !customDisclosureState.dragPayload || !document.body.contains(st.el)) {
                _discStopAutoScroll();
                return;
            }
            st.el.scrollTop += st.speed;
            customDisclosureState._autoScrollRaf = requestAnimationFrame(step);
        };
        customDisclosureState._autoScrollRaf = requestAnimationFrame(step);
    }
}

function discArmSeqRowDrag(evt, entryId) {
    if (customDisclosureState.isLocked) return;
    const row = evt.currentTarget ? evt.currentTarget.closest("[data-seq-entry-id]") : null;
    if (row) row.setAttribute("draggable", "true");
}

function discSeqHandleGripKeydown(evt, entryId) {
    if (customDisclosureState.isLocked) return;
    if (evt.altKey && (evt.key === "ArrowUp" || evt.key === "ArrowDown")) {
        evt.preventDefault();
        evt.stopPropagation();
        moveUnifiedSequenceEntry(entryId, evt.key === "ArrowUp" ? -1 : 1);
    }
}

function discSeqDragStart(evt, entryId) {
    if (customDisclosureState.isLocked) { evt.preventDefault(); return; }
    customDisclosureState.dragPayload = { entryId };
    if (evt.dataTransfer) {
        evt.dataTransfer.effectAllowed = "move";
        evt.dataTransfer.setData("text/plain", entryId);
    }
    const row = evt.currentTarget;
    if (row) row.classList.add("cfs-row-dragging");
}

function discSeqDragEnd() {
    _discStopAutoScroll();
    document.querySelectorAll("[data-seq-entry-id]").forEach(el => {
        el.removeAttribute("draggable");
        el.classList.remove("cfs-row-dragging", "disc-drop-before", "disc-drop-after");
    });
    customDisclosureState.dragPayload = null;
}

function discSeqContainerDragOver(evt) {
    if (!customDisclosureState.dragPayload) return;
    evt.preventDefault();
    _discUpdateAutoScroll(evt, evt.currentTarget);
}

function discSeqRowDragOver(evt, targetEntryId) {
    const drag = customDisclosureState.dragPayload;
    if (!drag) return;
    evt.preventDefault();
    _discUpdateAutoScroll(evt, evt.currentTarget);
    if (drag.entryId === targetEntryId) return;
    const row = evt.currentTarget;
    if (!row) return;
    row.classList.remove("disc-drop-before", "disc-drop-after");
    const rect = row.getBoundingClientRect();
    const relY = (evt.clientY - rect.top) / Math.max(1, rect.height);
    row.classList.add(relY < 0.5 ? "disc-drop-before" : "disc-drop-after");
}

function discSeqRowDragLeave(evt) {
    const row = evt.currentTarget;
    if (row) row.classList.remove("disc-drop-before", "disc-drop-after");
}

async function discSeqRowDrop(evt, targetEntryId) {
    evt.preventDefault();
    evt.stopPropagation();
    const drag = customDisclosureState.dragPayload;
    const row = evt.currentTarget;
    const position = row && row.classList.contains("disc-drop-before") ? "before" : "after";
    const sourceEntryId = drag ? drag.entryId : (evt.dataTransfer ? evt.dataTransfer.getData("text/plain") : "");
    discSeqDragEnd();
    if (!sourceEntryId || sourceEntryId === targetEntryId || customDisclosureState.isLocked) return;

    try {
        const res = await fetch("/api/step7/unified-sequence/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                entry_id: sourceEntryId,
                target_entry_id: targetEntryId,
                position,
            }),
        });
        const data = await res.json();
        if (!res.ok) {
            _showSequenceInlineBanner(data?.detail || "Could not reorder sequence.", "error");
            return;
        }
        if (data && data.success) {
            customDisclosureState.notes = data.notes || customDisclosureState.notes;
            customDisclosureState.sequenceItems = data.sequence_items || customDisclosureState.sequenceItems;
            customDisclosureState.catalog = data.catalog || customDisclosureState.catalog;
            if (typeof syncStatementsFromUnifiedApi === "function") syncStatementsFromUnifiedApi(data);
            _renderDisclosuresDropdownMenu();
            _refreshSequenceRailDom();
            _updateDisclosuresTabLabel();
            const movedItem = (customDisclosureState.sequenceItems || []).find(x => x.entry_id === sourceEntryId);
            if (movedItem) {
                _showSequenceInlineBanner(`Moved '${movedItem.title}' to ${movedItem.note_number} and synced BS & P&L`, "success");
            }
            const active = _discGetActiveEntry();
            if (active && active.item_kind === "STATEMENT_NOTE") {
                const badge = document.getElementById("note-ws-badge");
                if (badge) badge.textContent = String(active.note_number || "");
                const headerNum = document.getElementById("disc-stmt-note-num-input");
                if (headerNum) {
                    headerNum.value = active.note_number || "";
                    headerNum.dataset.prevNum = active.note_number || "";
                }
            } else {
                const container = document.getElementById("step7-disclosures-container");
                if (container && currentStatementTab === "DISCLOSURES") {
                    _renderCustomDisclosureWorkspace(container);
                }
            }
        }
    } catch (err) {
        console.error("Failed to drop unified sequence item:", err);
    }
}

function _renderUnifiedSequenceListHtml(itemsOverride = null, { compact = false } = {}) {
    const allItems = customDisclosureState.sequenceItems || [];
    const filterQ = (customDisclosureState.sequenceFilter || "").trim().toLowerCase();
    const items = itemsOverride || (filterQ
        ? allItems.filter(it =>
            String(it.note_number || "").toLowerCase().includes(filterQ) ||
            String(it.title || "").toLowerCase().includes(filterQ) ||
            String(it.line_item_tag || "").toLowerCase().includes(filterQ) ||
            String(it.statement_type || "").toLowerCase().includes(filterQ)
        )
        : allItems);
    const activeEid = customDisclosureState.activeEntryId;
    const locked = customDisclosureState.isLocked;

    if (!items.length) {
        return `<div class="px-4 py-5 text-center text-[11px] text-slate-400">${filterQ ? "No matching notes or disclosures." : "No disclosures or statement notes yet."}</div>`;
    }

    return items.map((it, idx) => {
        const eid = escapeHtml(it.entry_id);
        const isActive = currentStatementTab === "DISCLOSURES" && it.entry_id === activeEid;
        const numRaw = String(it.note_number || (idx + 1));
        const depth = Math.max(0, Math.min(3, numRaw.split(".").length - 1));
        const indentStyle = depth > 0 ? `padding-left: ${10 + depth * 12}px;` : "";
        const titleTxt = escapeHtml(it.title || "Untitled");
        const isStmt = it.item_kind === "STATEMENT_NOTE";
        const kindBadge = isStmt
            ? `<span class="px-1 py-0.5 rounded text-[9px] font-bold uppercase tracking-tight shrink-0 ${it.statement_type === 'PL' ? 'bg-teal-50 text-teal-700 border border-teal-200/80' : 'bg-blue-50 text-kpmg-blue border border-blue-200/80'}">${escapeHtml(it.statement_type || 'FS')}</span>`
            : `<span class="px-1 py-0.5 rounded text-[9px] font-semibold uppercase tracking-tight shrink-0 bg-slate-100 text-slate-600 border border-slate-200">Text</span>`;
        const statusDot = isStmt
            ? `<span class="w-1.5 h-1.5 rounded-full shrink-0 ${it.status === 'FILLED' ? 'bg-emerald-500' : (it.has_template ? 'bg-sky-500' : 'bg-slate-300')}" title="${it.status === 'FILLED' ? 'Values Filled' : (it.has_template ? 'Schedule Template Attached' : 'No Schedule Yet')}"></span>`
            : "";

        const dragHandleHtml = locked ? "" : `
            <button type="button"
                class="cfs-drag-handle shrink-0 -ml-0.5"
                title="Drag to reorder & scroll anywhere (or Alt+Up / Alt+Down)"
                aria-label="Reorder ${titleTxt}"
                onclick="event.stopPropagation()"
                onpointerdown="discArmSeqRowDrag(event, '${eid}')"
                onkeydown="discSeqHandleGripKeydown(event, '${eid}')">
                ${_discSvgGripSixDots()}
            </button>
        `;

        const rowActions = locked || isStmt ? "" : `
            <div class="flex items-center space-x-0.5 ${compact ? 'opacity-0 group-hover:opacity-100' : 'opacity-70 group-hover:opacity-100'} transition shrink-0" onclick="event.stopPropagation()">
                <button type="button" onclick="deleteCustomDisclosureNote('${escapeHtml(it.note_id)}')" class="w-5 h-5 rounded hover:bg-rose-100 text-slate-400 hover:text-rose-600 text-xs flex items-center justify-center cursor-pointer" title="Delete Disclosure">&times;</button>
            </div>
        `;

        const numControl = locked
            ? `<span class="px-1.5 py-0.5 rounded font-mono text-[10px] font-bold shrink-0 ${isActive ? 'bg-kpmg-blue text-white' : 'bg-slate-100 text-kpmg-navy border border-slate-200'}">${escapeHtml(numRaw)}</span>`
            : `<input type="text" value="${escapeHtml(numRaw)}" data-seq-num-input="${eid}" data-prev-num="${escapeHtml(numRaw)}"
                onclick="event.stopPropagation(); this.select();"
                onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}else if(event.key==='Escape'){this.value=this.dataset.prevNum;this.blur();}"
                onchange="handleUnifiedSeqNumInputChange(this, '${eid}')"
                title="Click to edit hierarchical number (e.g. 1, 1.1, 2)"
                class="w-11 px-1 py-0.5 rounded font-mono text-[10px] font-bold text-center shrink-0 transition focus:outline-none focus:ring-2 focus:ring-kpmg-electric ${isActive ? 'bg-kpmg-blue text-white border border-kpmg-blue' : 'bg-slate-100 text-kpmg-navy border border-slate-200 hover:border-kpmg-blue'}" />`;

        return `
            <div onclick="selectUnifiedSequenceEntry('${eid}')" data-seq-entry-id="${eid}" style="${indentStyle}"
                ondragstart="discSeqDragStart(event, '${eid}')"
                ondragend="discSeqDragEnd()"
                ondragover="discSeqRowDragOver(event, '${eid}')"
                ondragleave="discSeqRowDragLeave(event)"
                ondrop="discSeqRowDrop(event, '${eid}')"
                class="group px-2.5 py-2 flex items-center justify-between gap-1.5 cursor-pointer transition ${isActive ? 'bg-blue-50/90 text-kpmg-navy border-l-2 border-l-kpmg-blue' : 'hover:bg-slate-50 text-slate-700'}">
                <div class="flex items-center space-x-1.5 min-w-0">
                    ${dragHandleHtml}
                    ${numControl}
                    ${statusDot}
                    <span class="text-xs font-medium truncate" title="${titleTxt}">${titleTxt}</span>
                </div>
                <div class="flex items-center space-x-1 shrink-0">
                    ${kindBadge}
                    ${rowActions}
                </div>
            </div>
        `;
    }).join("");
}

function _refreshSequenceRailDom() {
    const railList = document.getElementById("disc-sequence-rail-list");
    if (railList) railList.innerHTML = _renderUnifiedSequenceListHtml(null, { compact: false });
}

function _showSequenceInlineBanner(msg, kind = "error") {
    const el = document.getElementById("disc-sequence-error-banner");
    if (!el) return;
    el.textContent = msg;
    el.className = kind === "success"
        ? "px-2.5 py-1.5 rounded-md bg-teal-50 border border-teal-200 text-teal-800 text-[11px] font-medium leading-snug"
        : "px-2.5 py-1.5 rounded-md bg-rose-50 border border-rose-200 text-rose-700 text-[11px] font-medium leading-snug";
    el.classList.remove("hidden");
    clearTimeout(customDisclosureState._bannerTimer);
    customDisclosureState._bannerTimer = setTimeout(() => {
        const b = document.getElementById("disc-sequence-error-banner");
        if (b) b.classList.add("hidden");
    }, 5000);
}

async function handleUnifiedSeqNumInputChange(inputEl, entryId) {
    if (!inputEl) return;
    const prev = inputEl.dataset.prevNum || "";
    const next = String(inputEl.value || "").trim();
    if (!next || next === prev) {
        inputEl.value = prev;
        return;
    }
    const ok = await renumberUnifiedSequenceEntry(entryId, next);
    if (!ok) {
        inputEl.value = prev;
    }
}

function _renderDisclosuresDropdownMenu() {
    const menu = document.getElementById("step7-disclosures-dropdown");
    if (!menu) return;
    const locked = customDisclosureState.isLocked;
    const createBtnHtml = locked
        ? `<div class="px-3.5 py-2 text-[11px] text-slate-400 italic border-b border-slate-100">Run locked — viewing frozen Disclosures &amp; Notes</div>`
        : `<button type="button" onclick="createNewCustomDisclosureNote(event)"
                class="w-full px-3.5 py-2.5 text-left flex items-center space-x-2.5 text-xs font-bold text-kpmg-blue hover:bg-blue-50/80 transition border-b border-slate-100 cursor-pointer rounded-t-xl">
                <span class="w-5 h-5 rounded-md bg-kpmg-blue text-white flex items-center justify-center text-sm leading-none shadow-2xs">+</span>
                <span>Create new text disclosure</span>
           </button>`;

    const listHtml = `<div id="step7-disclosures-dropdown-scroll" ondragover="discSeqContainerDragOver(event)" class="max-h-80 overflow-y-auto divide-y divide-slate-100/80 py-1">${_renderUnifiedSequenceListHtml(null, { compact: true })}</div>`;
    menu.innerHTML = `${createBtnHtml}${listHtml}`;
}

async function createNewCustomDisclosureNote(e) {
    if (e) e.stopPropagation();
    closeDisclosuresDropdown();
    if (customDisclosureState.isLocked) return;

    const nextNum = _nextAvailableTopSeqNumber();
    const payload = {
        note_id: _discUid("disc"),
        note_number: nextNum,
        order_index: (customDisclosureState.sequenceItems || []).length,
        header_segments: [{ type: "text", text: "" }],
        blocks: [{
            block_id: _discUid("blk"),
            block_type: "paragraph",
            segments: [{ type: "text", text: "" }],
            rows: [],
        }],
    };
    try {
        const res = await fetch("/api/step7/custom-disclosures", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) {
            if (typeof showToast === "function") showToast("Cannot Create Disclosure", data?.detail || "Invalid number", "error");
            return;
        }
        if (data && data.success) {
            customDisclosureState.notes = data.notes || [];
            customDisclosureState.sequenceItems = data.sequence_items || [];
            customDisclosureState.catalog = data.catalog || customDisclosureState.catalog;
            const nid = data.saved_note?.note_id || payload.note_id;
            customDisclosureState.activeNoteId = nid;
            customDisclosureState.activeEntryId = `disc:${nid}`;
            if (typeof syncStatementsFromUnifiedApi === "function") syncStatementsFromUnifiedApi(data);
            _updateDisclosuresTabLabel();
            if (currentStatementTab !== "DISCLOSURES") {
                switchStatementTab("DISCLOSURES");
            } else {
                const container = document.getElementById("step7-disclosures-container");
                if (container) _renderCustomDisclosureWorkspace(container);
            }
            setTimeout(() => {
                const hdr = document.getElementById("disc-header-editor");
                if (hdr) hdr.focus();
            }, 60);
        }
    } catch (err) {
        console.error("Failed to create disclosure note:", err);
    }
}

function selectUnifiedSequenceEntry(entryId) {
    closeDisclosuresDropdown();
    const seq = customDisclosureState.sequenceItems || [];
    const entry = seq.find(it => it.entry_id === entryId || it.note_id === entryId);
    if (!entry) return;
    customDisclosureState.activeEntryId = entry.entry_id;
    if (entry.item_kind === "DISCLOSURE" && entry.note_id) {
        customDisclosureState.activeNoteId = entry.note_id;
    }
    if (currentStatementTab !== "DISCLOSURES") {
        switchStatementTab("DISCLOSURES");
    } else {
        const container = document.getElementById("step7-disclosures-container");
        if (container) _renderCustomDisclosureWorkspace(container);
    }
}

function selectCustomDisclosureNote(noteId) {
    selectUnifiedSequenceEntry(`disc:${noteId}`);
}

async function deleteCustomDisclosureNote(noteId) {
    if (customDisclosureState.isLocked) return;
    if (!confirm("Delete this disclosure note from the Company Profile and active run?")) return;
    try {
        const res = await fetch(`/api/step7/custom-disclosures/${encodeURIComponent(noteId)}`, { method: "DELETE" });
        const data = await res.json();
        if (data && data.success) {
            customDisclosureState.notes = data.notes || [];
            customDisclosureState.sequenceItems = data.sequence_items || [];
            if (typeof syncStatementsFromUnifiedApi === "function") syncStatementsFromUnifiedApi(data);
            if (customDisclosureState.activeNoteId === noteId || customDisclosureState.activeEntryId === `disc:${noteId}`) {
                const first = (customDisclosureState.sequenceItems || [])[0] || null;
                customDisclosureState.activeEntryId = first ? first.entry_id : null;
                customDisclosureState.activeNoteId = first && first.item_kind === "DISCLOSURE" ? first.note_id : null;
            }
            _renderDisclosuresDropdownMenu();
            _updateDisclosuresTabLabel();
            const container = document.getElementById("step7-disclosures-container");
            if (container && currentStatementTab === "DISCLOSURES") {
                _renderCustomDisclosureWorkspace(container);
            }
        }
    } catch (err) {
        console.error("Failed to delete note:", err);
    }
}

async function moveUnifiedSequenceEntry(entryId, delta) {
    if (customDisclosureState.isLocked) return;
    try {
        const res = await fetch("/api/step7/unified-sequence/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ entry_id: entryId, direction: delta }),
        });
        const data = await res.json();
        if (!res.ok) {
            if (typeof showToast === "function") showToast("Cannot Reorder", data?.detail || "Reorder failed.", "error");
            return;
        }
        if (data && data.success) {
            customDisclosureState.notes = data.notes || customDisclosureState.notes;
            customDisclosureState.sequenceItems = data.sequence_items || customDisclosureState.sequenceItems;
            customDisclosureState.catalog = data.catalog || customDisclosureState.catalog;
            if (typeof syncStatementsFromUnifiedApi === "function") syncStatementsFromUnifiedApi(data);
            _renderDisclosuresDropdownMenu();
            _refreshSequenceRailDom();
            _updateDisclosuresTabLabel();
            const active = _discGetActiveEntry();
            if (active && active.item_kind === "STATEMENT_NOTE") {
                const badge = document.getElementById("note-ws-badge");
                if (badge) badge.textContent = String(active.note_number || "");
                const headerNum = document.getElementById("disc-stmt-note-num-input");
                if (headerNum) {
                    headerNum.value = active.note_number || "";
                    headerNum.dataset.prevNum = active.note_number || "";
                }
            } else {
                const container = document.getElementById("step7-disclosures-container");
                if (container && currentStatementTab === "DISCLOSURES") {
                    _renderCustomDisclosureWorkspace(container);
                }
            }
        }
    } catch (err) {
        console.error("Failed to reorder unified sequence:", err);
    }
}

async function renumberUnifiedSequenceEntry(entryId, newNumber) {
    if (customDisclosureState.isLocked) return false;
    try {
        const res = await fetch("/api/step7/unified-sequence/renumber", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ entry_id: entryId, note_number: String(newNumber || "").trim() }),
        });
        const data = await res.json();
        if (!res.ok) {
            const msg = data?.detail || "Number already assigned.";
            _showSequenceInlineBanner(msg, "error");
            if (typeof showToast === "function") showToast("Duplicate or Invalid Number", msg, "error");
            return false;
        }
        if (data && data.success) {
            customDisclosureState.notes = data.notes || customDisclosureState.notes;
            customDisclosureState.sequenceItems = data.sequence_items || customDisclosureState.sequenceItems;
            customDisclosureState.catalog = data.catalog || customDisclosureState.catalog;
            customDisclosureState.activeEntryId = entryId;
            if (typeof syncStatementsFromUnifiedApi === "function") syncStatementsFromUnifiedApi(data);
            _renderDisclosuresDropdownMenu();
            _refreshSequenceRailDom();
            _updateDisclosuresTabLabel();
            const active = _discGetActiveEntry();
            if (active && active.item_kind === "STATEMENT_NOTE") {
                const badge = document.getElementById("note-ws-badge");
                if (badge) badge.textContent = String(active.note_number || "");
                const headerNum = document.getElementById("disc-stmt-note-num-input");
                if (headerNum) {
                    headerNum.value = active.note_number || "";
                    headerNum.dataset.prevNum = active.note_number || "";
                }
            } else {
                const container = document.getElementById("step7-disclosures-container");
                if (container && currentStatementTab === "DISCLOSURES") {
                    _renderCustomDisclosureWorkspace(container);
                }
            }
        if (res.ok && data && data.success) {
            _showSequenceInlineBanner(`Renumbered to ${newNumber} and synced Balance Sheet & P&L`, "success");
        }
        return true;
        }
        return false;
    } catch (err) {
        console.error("Failed to renumber entry:", err);
        return false;
    }
}

async function saveUnifiedSequenceAsTemplate() {
    if (customDisclosureState.isLocked) return;
    try {
        const res = await fetch("/api/step7/unified-sequence/save-template", { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
            if (typeof showToast === "function") showToast("Template Save Failed", data?.detail || "Could not save template.", "error");
            return;
        }
        customDisclosureState.hasCompanyTemplate = true;
        const btn = document.getElementById("btn-save-sequence-template");
        if (btn) {
            btn.textContent = "Sequence Template Saved ✓";
            btn.classList.add("bg-teal-50", "text-teal-800", "border-teal-300");
        }
        if (typeof showToast === "function") showToast("Company Template Saved", data.message || "Future runs will auto-apply this sequence.", "success");
    } catch (err) {
        console.error("Failed to save sequence template:", err);
    }
}

async function moveCustomDisclosureNote(noteId, delta) {
    return moveUnifiedSequenceEntry(`disc:${noteId}`, delta);
}

// ---------------------------------------------------------------------------
// Workspace Rendering
// ---------------------------------------------------------------------------

function _buildDisclosuresToolbarSlotHtml() {
    if (customDisclosureState.isLocked) return "";
    return `
        <button type="button" id="btn-disc-copy-ghost" onclick="openCustomDisclosureCopyModal()"
            class="w-8 h-8 shrink-0 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile select-none"
            title="Copy Disclosure Note from Another Company">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 7v8a2 2 0 002 2h6M8 7V5a2 2 0 012-2h4.586a1 1 0 01.707.293l4.414 4.414a1 1 0 01.293.707V15a2 2 0 01-2 2h-2M8 7H6a2 2 0 00-2 2v10a2 2 0 002 2h8a2 2 0 002-2v-2"/>
            </svg>
        </button>
    `;
}

async function renderStep7CustomDisclosures(containerEl) {
    if (!containerEl) return;
    await refreshCustomDisclosures();
    _updateDisclosuresTabLabel();
    _setDisclosuresSaveIndicator(customDisclosureState.isLocked ? "LOCKED" : "SYNCED");
    _renderCustomDisclosureWorkspace(containerEl);
}

function _renderCustomDisclosureWorkspace(containerEl) {
    if (!containerEl) return;
    if (typeof restoreNoteWorkspaceToModal === "function") {
        restoreNoteWorkspaceToModal();
    }
    const locked = customDisclosureState.isLocked;
    const seq = customDisclosureState.sequenceItems || [];
    const activeEntry = _discGetActiveEntry();

    if (!seq.length && !customDisclosureState.notes.length) {
        containerEl.innerHTML = `
            <div class="bg-white rounded-xl border border-kpmg-border p-12 text-center shadow-2xs">
                <div class="w-12 h-12 rounded-2xl bg-blue-50 border border-blue-100 text-kpmg-blue mx-auto mb-3 flex items-center justify-center">
                    <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                    </svg>
                </div>
                <h4 class="font-bold text-sm text-kpmg-navy mb-1">No Disclosures or Statement Notes Yet</h4>
                <p class="text-xs text-slate-500 max-w-md mx-auto mb-4">
                    Create dynamic company-specific Disclosures. Type <kbd class="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 font-mono text-[10px]">/</kbd> anywhere in a Header, Paragraph, or Table cell to link Dates, Base Currency, or Statement values.
                </p>
                ${locked ? "" : `
                    <div class="flex items-center justify-center space-x-2">
                        <button type="button" onclick="createNewCustomDisclosureNote(event)"
                            class="h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition shadow-xs cursor-pointer btn-tactile">
                            + Create text disclosure
                        </button>
                        <button type="button" onclick="openCustomDisclosureCopyModal()"
                            class="h-8 px-4 rounded-lg bg-white hover:bg-slate-50 text-kpmg-navy border border-slate-300 text-xs font-semibold transition cursor-pointer btn-tactile">
                            Copy from another company
                        </button>
                    </div>
                `}
            </div>
        `;
        return;
    }

    const railHtml = `
        <aside id="disc-sequence-rail" class="w-full lg:w-[320px] xl:w-[340px] shrink-0 bg-white rounded-xl border border-kpmg-border shadow-2xs flex flex-col overflow-hidden">
            <div class="px-3.5 py-2.5 bg-slate-50/90 border-b border-slate-200/80 space-y-2">
                <div class="flex items-center justify-between gap-2">
                    <span class="text-[11px] font-bold uppercase tracking-wider text-kpmg-navy">Disclosures &amp; Notes (${seq.length})</span>
                    ${locked
                        ? `<span class="text-[10px] font-mono text-slate-400">Locked</span>`
                        : `<button type="button" onclick="createNewCustomDisclosureNote(event)" class="h-6 px-2 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[10px] font-semibold cursor-pointer btn-tactile">+ Text</button>`}
                </div>
                <input id="disc-sequence-filter-input" type="text" value="${escapeHtml(customDisclosureState.sequenceFilter || "")}"
                    oninput="customDisclosureState.sequenceFilter = this.value; _refreshSequenceRailDom();"
                    placeholder="Filter by #, title, BS / P&L..."
                    class="w-full h-7 px-2.5 rounded-md border border-slate-200 bg-white text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-kpmg-electric" />
                ${locked ? "" : `
                    <button type="button" id="btn-save-sequence-template" onclick="saveUnifiedSequenceAsTemplate()"
                        class="w-full h-7 px-2.5 rounded-md border text-[11px] font-semibold transition cursor-pointer flex items-center justify-center space-x-1.5 ${customDisclosureState.hasCompanyTemplate ? 'bg-teal-50/70 border-teal-200 text-teal-800 hover:bg-teal-100/70' : 'bg-white border-slate-200 text-kpmg-navy hover:bg-slate-50'}"
                        title="Save this unified ordering and numbering (e.g. 1, 1.1, 2) as default template for future runs without altering prior runs">
                        <span>${customDisclosureState.hasCompanyTemplate ? 'Update Company Sequence Template' : 'Save Sequence as Template'}</span>
                    </button>
                `}
                <div id="disc-sequence-error-banner" class="hidden"></div>
            </div>
            <div id="disc-sequence-rail-list" ondragover="discSeqContainerDragOver(event)" class="max-h-[420px] lg:max-h-[calc(100vh-290px)] overflow-y-auto divide-y divide-slate-100/80">
                ${_renderUnifiedSequenceListHtml(null, { compact: false })}
            </div>
        </aside>
    `;

    // Statement Note selected inline inside Disclosures
    if (activeEntry && activeEntry.item_kind === "STATEMENT_NOTE") {
        const stLabel = activeEntry.statement_type === "PL" ? "Statement of Profit and Loss" : "Consolidated Balance Sheet";
        const stTab = activeEntry.statement_type === "PL" ? "PL" : "BS";
        containerEl.innerHTML = `
            <div class="flex flex-col lg:flex-row gap-4 items-start">
                ${railHtml}
                <div class="flex-1 min-w-0 w-full space-y-2.5">
                    <div class="bg-white rounded-xl border border-kpmg-border px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 shadow-2xs">
                        <div class="flex items-center space-x-2.5 min-w-0">
                            <div class="inline-flex items-center space-x-1 bg-slate-50 border border-slate-200 rounded-lg px-2 py-1">
                                <span class="text-[11px] font-bold text-slate-400">#</span>
                                <input id="disc-stmt-note-num-input" type="text" value="${escapeHtml(activeEntry.note_number || "")}"
                                    data-prev-num="${escapeHtml(activeEntry.note_number || "")}"
                                    ${locked ? "disabled" : ""}
                                    onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}else if(event.key==='Escape'){this.value=this.dataset.prevNum;this.blur();}"
                                    onchange="handleUnifiedSeqNumInputChange(this, '${escapeHtml(activeEntry.entry_id)}')"
                                    class="w-12 text-xs font-mono font-bold text-kpmg-navy bg-transparent focus:outline-none text-center" />
                            </div>
                            <span class="text-xs font-bold text-kpmg-navy truncate">${escapeHtml(activeEntry.title || activeEntry.line_item_tag)}</span>
                            <span class="px-2 py-0.5 rounded bg-blue-50 border border-blue-200 text-kpmg-blue font-mono text-[10px] font-semibold">${escapeHtml(stLabel)}</span>
                        </div>
                        <button type="button" onclick="switchStatementTab('${stTab}')"
                            class="h-7 px-2.5 rounded-md bg-white hover:bg-slate-50 border border-slate-200 text-[11px] font-semibold text-kpmg-navy cursor-pointer transition">
                            View on ${activeEntry.statement_type === "PL" ? "P&amp;L" : "Balance Sheet"} &rarr;
                        </button>
                    </div>
                    <div id="step7-disc-inline-note-slot" class="w-full min-h-[680px]"></div>
                </div>
            </div>
        `;
        if (typeof openNoteWorkspace === "function") {
            openNoteWorkspace(
                activeEntry.line_item_tag,
                activeEntry.note_number,
                activeEntry.title,
                { targetContainerId: "step7-disc-inline-note-slot" }
            );
        }
        return;
    }

    const note = _discGetActiveNote();
    if (!note) {
        containerEl.innerHTML = `<div class="flex flex-col lg:flex-row gap-4 items-start">${railHtml}<div class="flex-1 bg-white rounded-xl border border-kpmg-border p-10 text-center text-xs text-slate-400">Select an item on the left to view or edit.</div></div>`;
        return;
    }

    const headerHtml = _renderSegmentsToHtml(note.header_segments || []);
    const blocksHtml = _renderBlocksListHtml(note.blocks || [], locked);

    const previewBadge = customDisclosureState.isPreview
        ? `<span class="px-2 py-0.5 rounded bg-blue-50 border border-blue-200 text-kpmg-blue font-mono text-[10px] font-semibold">Format Preview (numbers populate after Step 6)</span>`
        : `<span class="px-2 py-0.5 rounded bg-teal-50 border border-teal-200 text-teal-800 font-mono text-[10px] font-semibold">Live Statements Connected</span>`;

    const copiedBadge = note.copied_from
        ? `<span class="px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-mono">Cloned from ${escapeHtml(note.copied_from)}</span>`
        : "";

    const priorMeta = (customDisclosureState.catalog && customDisclosureState.catalog.prior_baseline) || {};
    const baselineBadge = priorMeta.has_baseline
        ? `<span class="px-2 py-0.5 rounded bg-indigo-50 border border-indigo-200 text-indigo-800 font-mono text-[10px] font-semibold" title="Step 7 Prior Baseline (used by PREV tokens & Reasoning Agent)">Baseline: ${escapeHtml(priorMeta.prior_run_name || priorMeta.prior_run_id || "")}${priorMeta.prior_run_period ? ` (${escapeHtml(priorMeta.prior_run_period)})` : ""}</span>`
        : "";

    containerEl.innerHTML = `
        <div class="flex flex-col lg:flex-row gap-4 items-start">
            ${railHtml}
            <div class="flex-1 min-w-0 w-full bg-white rounded-xl border border-kpmg-border shadow-2xs overflow-visible">
                <!-- Note Document Top Bar -->
                <div class="px-6 py-3 bg-slate-50/80 border-b border-slate-200/80 flex flex-wrap items-center justify-between gap-2 rounded-t-xl">
                    <div class="flex items-center space-x-2.5 flex-wrap gap-y-1">
                        <div class="inline-flex items-center space-x-1 bg-white border border-slate-200 rounded-lg px-2 py-1 shadow-2xs">
                            <span class="text-[11px] font-bold text-slate-400">#</span>
                            <input id="disc-note-number-input" type="text" value="${escapeHtml(note.note_number || "")}"
                                data-prev-num="${escapeHtml(note.note_number || "")}"
                                ${locked ? "disabled" : ""}
                                onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}else if(event.key==='Escape'){this.value=this.dataset.prevNum;this.blur();}"
                                onchange="handleUnifiedSeqNumInputChange(this, 'disc:${escapeHtml(note.note_id)}')"
                                placeholder="#"
                                class="w-12 text-xs font-mono font-bold text-kpmg-navy bg-transparent focus:outline-none text-center" />
                        </div>
                        ${previewBadge}
                        ${baselineBadge}
                        ${copiedBadge}
                    </div>
                <div class="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                    <button type="button" onclick="openDisclosureReasoningModal()"
                        class="h-7 px-2.5 rounded-md bg-amber-50 hover:bg-amber-100 text-amber-900 border border-amber-200 font-semibold transition cursor-pointer flex items-center space-x-1"
                        title="On-Demand Read-Only Reasoning Agent (analyzes Prior Baseline vs Current Run numbers)">
                        <span class="font-mono font-bold text-amber-700">&#10022;</span>
                        <span>Ask Reasoning Agent</span>
                    </button>
                    <button type="button" onclick="exportCustomDisclosureXlsx('${escapeHtml(note.note_id)}', 'with_numbers')"
                        class="h-7 px-2.5 rounded-md bg-white hover:bg-slate-100 text-kpmg-navy border border-slate-200 font-semibold transition cursor-pointer"
                        title="Download this Disclosure Note with populated numbers">
                        Download (Numbers)
                    </button>
                    <button type="button" onclick="exportCustomDisclosureXlsx('${escapeHtml(note.note_id)}', 'format_only')"
                        class="h-7 px-2.5 rounded-md bg-slate-50 hover:bg-slate-100 text-slate-700 border border-slate-200 font-medium transition cursor-pointer"
                        title="Download empty format template without populated numbers">
                        Format Only
                    </button>
                    ${locked ? "" : `
                        <button type="button" onclick="openSlashPaletteFromToolbar(event)"
                            class="h-7 px-2.5 rounded-md bg-blue-50 hover:bg-blue-100 text-kpmg-blue border border-blue-200 font-semibold transition cursor-pointer flex items-center space-x-1"
                            title="Insert dynamic / link at cursor">
                            <span class="font-mono font-bold">/</span>
                            <span>Insert Dynamic Link</span>
                        </button>
                        <button type="button" onclick="openFormulaComposerFromToolbar(event)"
                            class="h-7 px-2.5 rounded-md bg-teal-50 hover:bg-teal-100 text-[#0D9488] border border-teal-200 font-semibold transition cursor-pointer flex items-center space-x-1"
                            title="Compose = Excel-like formula (+ - * / SUM AVG)">
                            <span class="font-mono font-bold">=</span>
                            <span>Formula</span>
                        </button>
                        <button type="button" onclick="addDisclosureBlock('table')"
                            class="h-7 px-2.5 rounded-md bg-white hover:bg-slate-100 text-slate-700 border border-slate-200 font-medium transition cursor-pointer">
                            + Table
                        </button>
                        <button type="button" onclick="saveActiveCustomDisclosure({ reRender: true })"
                            class="h-7 px-2.5 rounded-md bg-kpmg-blue hover:bg-kpmg-navy text-white font-semibold transition cursor-pointer btn-tactile">
                            Save &amp; Recalculate
                        </button>
                    `}
                </div>
            </div>

            <!-- Notion-style Document Canvas -->
            <div class="px-8 py-7 max-w-5xl mx-auto space-y-5">
                <!-- Header Section -->
                <div class="border-b border-slate-100 pb-4">
                    <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1.5 flex items-center justify-between">
                        <span>Disclosure Header (supports <code class="font-mono text-kpmg-blue">/</code> dynamic links)</span>
                        <span class="text-[10px] text-slate-400 font-normal">Updated ${escapeHtml(note.updated_at || "")}</span>
                    </div>
                    <div id="disc-header-editor"
                        contenteditable="${locked ? "false" : "true"}"
                        data-placeholder="Enter Disclosure Header (type / to insert Date, Currency, or Statement value)..."
                        class="disc-editable-area text-xl font-bold text-kpmg-navy leading-snug focus:outline-none min-h-[34px] py-1 rounded-md"
                    >${headerHtml}</div>
                </div>

                <!-- Content Blocks Section -->
                <div class="space-y-2.5">
                    <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                        Disclosure Content &amp; Schedules (type <code class="font-mono text-kpmg-blue">/</code> in any paragraph or table cell)
                    </div>
                    <div id="disc-blocks-list" class="space-y-2">
                        ${blocksHtml}
                    </div>
                    ${locked ? "" : `
                        <div class="pt-3 flex flex-wrap items-center gap-2">
                            <button type="button" onclick="addDisclosureBlock('paragraph')"
                                class="h-7 px-3 rounded-md border border-dashed border-slate-300 hover:border-kpmg-blue hover:bg-blue-50/40 text-xs text-slate-500 hover:text-kpmg-blue font-medium transition cursor-pointer">
                                + Add Paragraph
                            </button>
                            <button type="button" onclick="addDisclosureBlock('heading')"
                                class="h-7 px-3 rounded-md border border-dashed border-slate-300 hover:border-kpmg-blue hover:bg-blue-50/40 text-xs text-slate-500 hover:text-kpmg-blue font-medium transition cursor-pointer">
                                + Subheading
                            </button>
                            <button type="button" onclick="addDisclosureBlock('bullet')"
                                class="h-7 px-3 rounded-md border border-dashed border-slate-300 hover:border-kpmg-blue hover:bg-blue-50/40 text-xs text-slate-500 hover:text-kpmg-blue font-medium transition cursor-pointer">
                                + Bullet List
                            </button>
                            <button type="button" onclick="addDisclosureBlock('numbered')"
                                class="h-7 px-3 rounded-md border border-dashed border-slate-300 hover:border-kpmg-blue hover:bg-blue-50/40 text-xs text-slate-500 hover:text-kpmg-blue font-medium transition cursor-pointer">
                                + Numbered List
                            </button>
                            <button type="button" onclick="addDisclosureBlock('table')"
                                class="h-7 px-3 rounded-md border border-dashed border-slate-300 hover:border-kpmg-blue hover:bg-blue-50/40 text-xs text-slate-500 hover:text-kpmg-blue font-medium transition cursor-pointer">
                                + Summary Table
                            </button>
                        </div>
                    `}
                </div>
            </div>
        </div>
        </div>
    `;

    _bindDisclosureCanvasListeners();
}

function _renderBlocksListHtml(blocks, locked) {
    let numCounter = 0;
    return (blocks || []).map((blk, idx) => {
        const bid = escapeHtml(blk.block_id);
        const btype = blk.block_type || "paragraph";
        if (btype === "numbered") numCounter += 1;
        else numCounter = 0;

        const gutterHtml = locked ? "" : `
            <div class="disc-block-gutter flex items-center space-x-1 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition pt-1 shrink-0 select-none">
                <select onchange="changeDisclosureBlockType('${bid}', this.value)"
                    class="h-6 px-1 rounded bg-slate-100 hover:bg-slate-200 text-[10px] font-semibold text-slate-600 border border-slate-200 cursor-pointer focus:outline-none"
                    title="Change block type">
                    <option value="paragraph" ${btype === "paragraph" ? "selected" : ""}>Text</option>
                    <option value="heading" ${btype === "heading" ? "selected" : ""}>H2</option>
                    <option value="bullet" ${btype === "bullet" ? "selected" : ""}>• List</option>
                    <option value="numbered" ${btype === "numbered" ? "selected" : ""}>1. List</option>
                    <option value="table" ${btype === "table" ? "selected" : ""}>Table</option>
                </select>
                <button type="button" onclick="deleteDisclosureBlock('${bid}')"
                    class="w-5 h-6 rounded hover:bg-rose-100 text-slate-400 hover:text-rose-600 text-xs flex items-center justify-center cursor-pointer"
                    title="Delete block">&times;</button>
            </div>
        `;

        if (btype === "table") {
            return _renderTableBlockHtml(blk, gutterHtml, locked);
        }

        const innerHtml = _renderSegmentsToHtml(blk.segments || []);
        let prefixHtml = "";
        let editorCls = "text-sm text-slate-800 leading-relaxed";
        let placeholder = "Type '/' for dynamic link, or write disclosure text...";
        if (btype === "heading") {
            editorCls = "text-base font-bold text-kpmg-blue leading-snug pt-1";
            placeholder = "Subheading (supports / links)...";
        } else if (btype === "bullet") {
            prefixHtml = `<span class="text-kpmg-blue font-bold select-none pt-0.5 pl-2 pr-1">&bull;</span>`;
        } else if (btype === "numbered") {
            prefixHtml = `<span class="text-kpmg-navy font-mono text-xs font-bold select-none pt-1 pl-1.5 pr-1">${numCounter}.</span>`;
        }

        return `
            <div class="disc-block-row group flex items-start gap-2 rounded-lg px-2 py-1 hover:bg-slate-50/70 transition" data-disc-block-id="${bid}">
                ${gutterHtml}
                <div class="flex-1 min-w-0 flex items-start">
                    ${prefixHtml}
                    <div contenteditable="${locked ? "false" : "true"}"
                        data-disc-block-editor="${bid}"
                        data-block-type="${escapeHtml(btype)}"
                        data-placeholder="${escapeHtml(placeholder)}"
                        class="disc-editable-area flex-1 min-w-0 focus:outline-none py-0.5 ${editorCls}"
                    >${innerHtml}</div>
                </div>
            </div>
        `;
    }).join("");
}

function _renderTableBlockHtml(blk, gutterHtml, locked) {
    const bid = escapeHtml(blk.block_id);
    const rows = blk.rows || [];
    const tableToolbar = locked ? "" : `
        <div class="px-3 py-1.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <span class="font-semibold text-kpmg-navy text-[10px] uppercase tracking-wider">Embedded Summary Table</span>
            <div class="flex flex-wrap items-center gap-1">
                <button type="button" onclick="discTableAddRow('${bid}')" class="px-2 py-0.5 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer">+ Row</button>
                <button type="button" onclick="discTableAddCol('${bid}')" class="px-2 py-0.5 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer">+ Col</button>
                <button type="button" onclick="discTableDelLastRow('${bid}')" class="px-2 py-0.5 rounded bg-white hover:bg-rose-50 border border-slate-200 text-slate-600 hover:text-rose-700 font-medium cursor-pointer">- Row</button>
                <button type="button" onclick="discTableDelLastCol('${bid}')" class="px-2 py-0.5 rounded bg-white hover:bg-rose-50 border border-slate-200 text-slate-600 hover:text-rose-700 font-medium cursor-pointer">- Col</button>
                <button type="button" onclick="discTableToggleRowStyle('${bid}', 'total')" class="px-2 py-0.5 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer" title="Toggle Total style on last row">Total Row</button>
            </div>
        </div>
    `;

function _discExcelColLetter(idx) {
    let n = idx;
    let s = "";
    while (n >= 0) {
        s = String.fromCharCode((n % 26) + 65) + s;
        n = Math.floor(n / 26) - 1;
    }
    return s;
}

    const rowsHtml = rows.map((row, rIdx) => {
        const cellsHtml = row.map((cell, cIdx) => {
            const cellCoord = `${_discExcelColLetter(cIdx)}${rIdx + 1}`;
            const isHdr = Boolean(cell.is_header);
            const isTot = Boolean(cell.is_total);
            const align = cell.align || (cIdx > 0 && !isHdr ? "right" : "left");
            const tdCls = isHdr
                ? "bg-kpmg-blue text-white font-bold text-xs border border-blue-800/40"
                : (isTot
                    ? "bg-blue-50/50 font-bold text-kpmg-navy text-xs border-t border-b-2 border-kpmg-navy border-x border-slate-200"
                    : "bg-white text-slate-800 text-xs border border-slate-200");
            const alignCls = align === "right" ? "text-right font-mono" : (align === "center" ? "text-center" : "text-left");
            return `
                <td class="p-0 ${tdCls}" title="Cell ${cellCoord}">
                    <div contenteditable="${locked ? "false" : "true"}"
                        data-disc-cell-block="${bid}"
                        data-disc-row="${rIdx}"
                        data-disc-col="${cIdx}"
                        data-disc-coord="${cellCoord}"
                        data-placeholder="${isHdr ? "Header" : `Text, /, or = (${cellCoord})`}"
                        class="disc-editable-area px-2.5 py-1.5 min-h-[28px] focus:outline-none focus:bg-blue-50/40 ${alignCls}"
                    >${_renderSegmentsToHtml(cell.segments || [])}</div>
                </td>
            `;
        }).join("");
        return `<tr>${cellsHtml}</tr>`;
    }).join("");

    return `
        <div class="disc-block-row group flex items-start gap-2 rounded-lg px-2 py-1" data-disc-block-id="${bid}">
            ${gutterHtml}
            <div class="flex-1 min-w-0 rounded-lg border border-slate-200 overflow-hidden shadow-2xs bg-white">
                ${tableToolbar}
                <div class="overflow-x-auto">
                    <table class="w-full table-fixed border-collapse">${rowsHtml}</table>
                </div>
            </div>
        </div>
    `;
}

// ---------------------------------------------------------------------------
// Block & Table Structural Actions
// ---------------------------------------------------------------------------

function addDisclosureBlock(blockType = "paragraph", afterBlockId = null) {
    if (customDisclosureState.isLocked) return;
    const note = _syncActiveNoteFromDom();
    if (!note) return;
    const newBlk = {
        block_id: _discUid("blk"),
        block_type: blockType,
        segments: [{ type: "text", text: "" }],
        rows: blockType === "table" ? [
            [
                { segments: [{ type: "text", text: "Particulars" }], is_header: true, is_total: false, align: "left" },
                { segments: [{ type: "text", text: "Amount" }], is_header: true, is_total: false, align: "right" },
            ],
            [
                { segments: [{ type: "text", text: "" }], is_header: false, is_total: false, align: "left" },
                { segments: [{ type: "text", text: "" }], is_header: false, is_total: false, align: "right" },
            ],
        ] : [],
    };
    note.blocks = note.blocks || [];
    if (afterBlockId) {
        const idx = note.blocks.findIndex(b => b.block_id === afterBlockId);
        note.blocks.splice(idx >= 0 ? idx + 1 : note.blocks.length, 0, newBlk);
    } else {
        note.blocks.push(newBlk);
    }
    const container = document.getElementById("step7-disclosures-container");
    if (container) _renderCustomDisclosureWorkspace(container);
    scheduleCustomDisclosureSave();
    setTimeout(() => {
        if (blockType === "table") {
            const firstCell = document.querySelector(`[data-disc-cell-block="${newBlk.block_id}"][data-disc-row="1"][data-disc-col="0"]`);
            if (firstCell) firstCell.focus();
        } else {
            const ed = document.querySelector(`[data-disc-block-editor="${newBlk.block_id}"]`);
            if (ed) ed.focus();
        }
    }, 30);
}

function changeDisclosureBlockType(blockId, newType) {
    if (customDisclosureState.isLocked) return;
    const note = _syncActiveNoteFromDom();
    if (!note) return;
    const blk = (note.blocks || []).find(b => b.block_id === blockId);
    if (!blk) return;
    blk.block_type = newType;
    if (newType === "table" && (!blk.rows || !blk.rows.length)) {
        blk.rows = [
            [
                { segments: blk.segments && blk.segments.length ? blk.segments : [{ type: "text", text: "Particulars" }], is_header: true, is_total: false, align: "left" },
                { segments: [{ type: "text", text: "Amount" }], is_header: true, is_total: false, align: "right" },
            ],
            [
                { segments: [{ type: "text", text: "" }], is_header: false, is_total: false, align: "left" },
                { segments: [{ type: "text", text: "" }], is_header: false, is_total: false, align: "right" },
            ],
        ];
    }
    const container = document.getElementById("step7-disclosures-container");
    if (container) _renderCustomDisclosureWorkspace(container);
    scheduleCustomDisclosureSave();
}

function deleteDisclosureBlock(blockId) {
    if (customDisclosureState.isLocked) return;
    const note = _syncActiveNoteFromDom();
    if (!note) return;
    note.blocks = (note.blocks || []).filter(b => b.block_id !== blockId);
    if (!note.blocks.length) {
        note.blocks.push({ block_id: _discUid("blk"), block_type: "paragraph", segments: [{ type: "text", text: "" }], rows: [] });
    }
    const container = document.getElementById("step7-disclosures-container");
    if (container) _renderCustomDisclosureWorkspace(container);
    scheduleCustomDisclosureSave();
}

function discTableAddRow(blockId) {
    const note = _syncActiveNoteFromDom();
    const blk = note && (note.blocks || []).find(b => b.block_id === blockId);
    if (!blk || !blk.rows) return;
    const cols = blk.rows[0] ? blk.rows[0].length : 2;
    const newRow = Array.from({ length: cols }, (_, ci) => ({
        segments: [{ type: "text", text: "" }],
        is_header: false,
        is_total: false,
        align: ci === 0 ? "left" : "right",
    }));
    blk.rows.push(newRow);
    _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
    scheduleCustomDisclosureSave();
}

function discTableAddCol(blockId) {
    const note = _syncActiveNoteFromDom();
    const blk = note && (note.blocks || []).find(b => b.block_id === blockId);
    if (!blk || !blk.rows) return;
    blk.rows.forEach((row, rIdx) => {
        row.push({
            segments: [{ type: "text", text: rIdx === 0 ? `Col ${row.length + 1}` : "" }],
            is_header: Boolean(row[0]?.is_header),
            is_total: Boolean(row[0]?.is_total),
            align: "right",
        });
    });
    _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
    scheduleCustomDisclosureSave();
}

function discTableDelLastRow(blockId) {
    const note = _syncActiveNoteFromDom();
    const blk = note && (note.blocks || []).find(b => b.block_id === blockId);
    if (!blk || !blk.rows || blk.rows.length <= 1) return;
    blk.rows.pop();
    _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
    scheduleCustomDisclosureSave();
}

function discTableDelLastCol(blockId) {
    const note = _syncActiveNoteFromDom();
    const blk = note && (note.blocks || []).find(b => b.block_id === blockId);
    if (!blk || !blk.rows || !blk.rows[0] || blk.rows[0].length <= 1) return;
    blk.rows.forEach(r => r.pop());
    _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
    scheduleCustomDisclosureSave();
}

function discTableToggleRowStyle(blockId, styleType) {
    const note = _syncActiveNoteFromDom();
    const blk = note && (note.blocks || []).find(b => b.block_id === blockId);
    if (!blk || !blk.rows || !blk.rows.length) return;
    const lastRow = blk.rows[blk.rows.length - 1];
    const nextVal = !lastRow[0]?.is_total;
    lastRow.forEach(c => { c.is_total = nextVal; });
    _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
    scheduleCustomDisclosureSave();
}

// ---------------------------------------------------------------------------
// Editable Area Event Binding & Slash Command Detection
// ---------------------------------------------------------------------------

function _bindDisclosureCanvasListeners() {
    document.querySelectorAll(".disc-editable-area").forEach(el => {
        el.addEventListener("focus", () => _recordLastFocusTarget(el));
        el.addEventListener("mouseup", () => _recordLastFocusTarget(el));
        el.addEventListener("click", (ev) => {
            const chip = ev.target.closest(".disc-token-chip");
            if (chip) {
                ev.preventDefault();
                ev.stopPropagation();
                openTokenChipInspector(chip);
            }
        });
        el.addEventListener("keydown", (ev) => _handleEditableKeydown(ev, el));
        el.addEventListener("input", () => {
            _recordLastFocusTarget(el);
            _detectSlashTrigger(el);
            scheduleCustomDisclosureSave();
        });
    });
}

function _recordLastFocusTarget(el) {
    const sel = window.getSelection();
    const range = (sel && sel.rangeCount > 0) ? sel.getRangeAt(0).cloneRange() : null;
    customDisclosureState.lastFocusTarget = { el, range };
}

function _handleEditableKeydown(ev, el) {
    if (customDisclosureState.slash.open) {
        if (ev.key === "ArrowDown") {
            ev.preventDefault();
            _moveSlashSelection(1);
            return;
        }
        if (ev.key === "ArrowUp") {
            ev.preventDefault();
            _moveSlashSelection(-1);
            return;
        }
        if (ev.key === "Enter" && customDisclosureState.slash.mode === "ROOT") {
            const items = _getFilteredSlashItems();
            if (items.length > 0) {
                ev.preventDefault();
                _triggerSlashItemByIdx(customDisclosureState.slash.activeIdx || 0);
                return;
            }
        }
        if (ev.key === "Escape") {
            ev.preventDefault();
            closeSlashPalette();
            return;
        }
    }

    const isBlock = el.hasAttribute("data-disc-block-editor");
    const isHeader = el.id === "disc-header-editor";
    if (ev.key === "Enter" && !ev.shiftKey && (isBlock || isHeader)) {
        ev.preventDefault();
        if (isHeader) {
            const note = _discGetActiveNote();
            if (note && note.blocks && note.blocks.length) {
                const firstBlk = document.querySelector(`[data-disc-block-editor="${note.blocks[0].block_id}"]`);
                if (firstBlk) firstBlk.focus();
            } else {
                addDisclosureBlock("paragraph");
            }
        } else {
            const bid = el.getAttribute("data-disc-block-editor");
            const btype = el.getAttribute("data-block-type");
            const nextType = (btype === "bullet" || btype === "numbered") ? btype : "paragraph";
            addDisclosureBlock(nextType, bid);
        }
        return;
    }

    if (ev.key === "Backspace" && isBlock) {
        const segs = _serializeElementToSegments(el);
        const isEmpty = segs.length === 0 || (segs.length === 1 && segs[0].type === "text" && !segs[0].text.trim());
        if (isEmpty) {
            const note = _discGetActiveNote();
            if (note && note.blocks && note.blocks.length > 1) {
                ev.preventDefault();
                const bid = el.getAttribute("data-disc-block-editor");
                const idx = note.blocks.findIndex(b => b.block_id === bid);
                const prevBid = idx > 0 ? note.blocks[idx - 1].block_id : null;
                deleteDisclosureBlock(bid);
                if (prevBid) {
                    setTimeout(() => {
                        const prevEl = document.querySelector(`[data-disc-block-editor="${prevBid}"]`);
                        if (prevEl) prevEl.focus();
                    }, 30);
                }
            }
        }
    }
}

function _detectSlashTrigger(el) {
    if (customDisclosureState.isLocked) return;
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0);
    if (!range.collapsed) return;
    const node = range.startContainer;
    if (!node || node.nodeType !== Node.TEXT_NODE) {
        if (customDisclosureState.slash.open) closeSlashPalette();
        return;
    }
    const textBefore = (node.nodeValue || "").slice(0, range.startOffset);
    const slashIdx = textBefore.lastIndexOf("/");
    const eqIdx = textBefore.lastIndexOf("=");

    if (eqIdx !== -1 && eqIdx > slashIdx && (eqIdx === 0 || /\s/.test(textBefore[eqIdx - 1]))) {
        const afterEq = textBefore.slice(eqIdx + 1);
        if (!afterEq) {
            const rClone = range.cloneRange();
            rClone.setStart(node, eqIdx);
            rClone.setEnd(node, range.startOffset);
            const rect = rClone.getBoundingClientRect();
            _resetFormulaDraftState();
            openSlashPalette({
                anchorEl: el,
                savedRange: rClone,
                query: "",
                rect,
                mode: "FORMULA",
            });
            return;
        }
    }

    if (slashIdx === -1) {
        if (customDisclosureState.slash.open && customDisclosureState.slash.mode !== "FORMULA") closeSlashPalette();
        return;
    }
    // Trigger only if '/' is at start or preceded by whitespace
    if (slashIdx > 0 && !/\s/.test(textBefore[slashIdx - 1])) {
        if (customDisclosureState.slash.open) closeSlashPalette();
        return;
    }
    const query = textBefore.slice(slashIdx + 1);
    if (/\s/.test(query)) {
        if (customDisclosureState.slash.open) closeSlashPalette();
        return;
    }

    const rClone = range.cloneRange();
    rClone.setStart(node, slashIdx);
    rClone.setEnd(node, range.startOffset);

    const rect = rClone.getBoundingClientRect();
    openSlashPalette({
        anchorEl: el,
        savedRange: rClone,
        query,
        rect,
        mode: customDisclosureState.slash.open ? customDisclosureState.slash.mode : "ROOT",
    });
}

// ---------------------------------------------------------------------------
// Notion-style `/` Slash Command Palette
// ---------------------------------------------------------------------------

function _ensureSlashPaletteEl() {
    let el = document.getElementById("disc-slash-palette");
    if (!el) {
        el = document.createElement("div");
        el.id = "disc-slash-palette";
        el.className = "hidden fixed z-[95] w-[420px] max-w-[94vw] popover-menu-spring overflow-hidden text-xs";
        el.addEventListener("mousedown", (ev) => {
            // Keep focus from blowing away saved range unless clicking an input inside the palette
            if (!["INPUT", "SELECT"].includes(ev.target.tagName)) {
                ev.preventDefault();
            }
        });
        el.addEventListener("click", (ev) => {
            ev.stopPropagation();
        });
        document.body.appendChild(el);
    }
    return el;
}

function _resetFormulaDraftState() {
    customDisclosureState.slash.formulaExpr = "=";
    customDisclosureState.slash.formulaBindings = {};
    customDisclosureState.slash.formulaLabel = "";
    customDisclosureState.slash.formulaFormat = "number";
    customDisclosureState.slash.formulaDecimals = 2;
    customDisclosureState.slash.formulaNextVarIdx = 1;
    customDisclosureState.slash.editingTokenTarget = null;
}

function openFormulaComposerFromToolbar(e) {
    if (e) e.stopPropagation();
    if (customDisclosureState.isLocked) return;
    let target = customDisclosureState.lastFocusTarget?.el;
    if (!target || !document.body.contains(target)) {
        const firstBlk = document.querySelector("[data-disc-block-editor], [data-disc-cell-block]");
        target = firstBlk || document.getElementById("disc-header-editor");
    }
    if (!target) return;
    target.focus();
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(target);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);
    const rect = target.getBoundingClientRect();
    _resetFormulaDraftState();
    openSlashPalette({
        anchorEl: target,
        savedRange: range,
        query: "",
        rect: { left: rect.left + 12, bottom: rect.bottom, top: rect.top },
        mode: "FORMULA",
    });
}

function openSlashPaletteFromToolbar(e) {
    if (e) e.stopPropagation();
    if (customDisclosureState.isLocked) return;
    let target = customDisclosureState.lastFocusTarget?.el;
    if (!target || !document.body.contains(target)) {
        target = document.getElementById("disc-header-editor");
    }
    if (!target) return;
    target.focus();
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(target);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);
    const rect = target.getBoundingClientRect();
    openSlashPalette({
        anchorEl: target,
        savedRange: range,
        query: "",
        rect: { left: rect.left + 12, bottom: rect.bottom, top: rect.top },
        mode: "ROOT",
    });
}

function openSlashPalette({ anchorEl, savedRange, query, rect, mode = "ROOT" }) {
    const pal = _ensureSlashPaletteEl();
    customDisclosureState.slash.open = true;
    customDisclosureState.slash.anchorEl = anchorEl;
    customDisclosureState.slash.savedRange = savedRange;
    customDisclosureState.slash.query = query || "";
    customDisclosureState.slash.mode = mode;
    customDisclosureState.slash.activeIdx = 0;

    _renderSlashPaletteContent();
    pal.classList.remove("hidden");

    const cw = document.documentElement.clientWidth || window.innerWidth;
    const ch = document.documentElement.clientHeight || window.innerHeight;
    const topPos = Math.min(ch - 360, Math.max(12, (rect?.bottom || 180) + 6));
    const leftPos = Math.min(cw - 436, Math.max(12, rect?.left || 180));
    pal.style.top = `${topPos}px`;
    pal.style.left = `${leftPos}px`;
}

function closeSlashPalette() {
    customDisclosureState.slash.open = false;
    customDisclosureState.slash.mode = "ROOT";
    customDisclosureState.slash.editingTokenTarget = null;
    const pal = document.getElementById("disc-slash-palette");
    if (pal) pal.classList.add("hidden");
}

function _getFilteredSlashItems() {
    const cat = customDisclosureState.catalog || {};
    const q = (customDisclosureState.slash.query || "").trim().toLowerCase();
    const items = [];

    (cat.run_inputs || []).forEach(ri => {
        items.push({
            id: `RUN_${ri.kind}`,
            group: "Run & Company Inputs",
            cmd: ri.command,
            label: ri.label,
            preview: ri.preview,
            action: () => _insertTokenFromSlash({
                token_id: _discUid("tok"),
                kind: ri.kind,
                label: ri.label,
            }),
        });
    });

    items.push(
        {
            id: "STMT_BS",
            group: "Financial Statements",
            cmd: "/bs",
            label: "Balance Sheet Line Item",
            preview: `${(cat.bs_items || []).length} items`,
            action: () => _switchSlashSubMode("STMT", "BS"),
        },
        {
            id: "STMT_PL",
            group: "Financial Statements",
            cmd: "/pl",
            label: "Profit & Loss Line Item",
            preview: `${(cat.pl_items || []).length} items`,
            action: () => _switchSlashSubMode("STMT", "PL"),
        },
        {
            id: "STMT_CFS",
            group: "Financial Statements",
            cmd: "/cfs",
            label: "Cash Flow Statement Item",
            preview: `${(cat.cfs_items || []).length} items`,
            action: () => _switchSlashSubMode("STMT", "CFS"),
        },
        {
            id: "STMT_SOCIE",
            group: "Financial Statements",
            cmd: "/socie",
            label: "Statement of Equity Cell",
            preview: `${(cat.socie_cells || []).length} cells`,
            action: () => _switchSlashSubMode("STMT", "SOCIE"),
        },
        {
            id: "STMT_NOTE",
            group: "Financial Statements",
            cmd: "/note",
            label: "BS / P&L Note Schedule",
            preview: `${(cat.note_schedules || []).length} schedules`,
            action: () => _switchSlashSubMode("STMT", "NOTE"),
        },
        {
            id: "TB_CTB",
            group: "Trial Balances",
            cmd: "/ctb",
            label: "Consolidated Trial Balance (CTB)",
            preview: `${(cat.ctb_items || []).length} rows`,
            action: () => _switchSlashSubMode("STMT", "CTB"),
        },
        {
            id: "TB_TTB",
            group: "Trial Balances",
            cmd: "/ttb",
            label: "Translated Trial Balance (TTB)",
            preview: `${(cat.ttb_items || []).length} rows`,
            action: () => _switchSlashSubMode("STMT", "TTB"),
        },
        {
            id: "TB_RTB",
            group: "Trial Balances",
            cmd: "/rtb",
            label: "Step 1 Raw Trial Balance (RTB)",
            preview: `${(cat.rtb_items || []).length} rows`,
            action: () => _switchSlashSubMode("STMT", "RTB"),
        },
        {
            id: "SUM_FORMULA",
            group: "Dynamic Calculations",
            cmd: "/sum",
            label: "Sum / Subtract Multiple Items",
            preview: "e.g. A + B - C",
            action: () => _switchSlashSubMode("SUM"),
        },
        {
            id: "FORMULA_EXPR",
            group: "Dynamic Calculations",
            cmd: "/formula or =",
            label: "Excel Formula (= arithmetic / ratios / SUM)",
            preview: "e.g. =V1/V2",
            action: () => {
                _resetFormulaDraftState();
                _switchSlashSubMode("FORMULA");
            },
        },
        {
            id: "REASONING_AGENT",
            group: "AI Analysis (Read-Only)",
            cmd: "/agent",
            label: "Ask Reasoning Agent (Prior vs Current)",
            preview: "2-3 variance bullets",
            action: () => {
                closeSlashPalette();
                openDisclosureReasoningModal();
            },
        },
        {
            id: "ENTITY_INFO",
            group: "Group Hierarchy",
            cmd: "/entity",
            label: "Entity Details (Name, Currency, Ownership %)",
            preview: `${(cat.entities || []).length} entities`,
            action: () => _switchSlashSubMode("ENTITY"),
        }
    );

    if (!q) return items;
    return items.filter(it =>
        it.label.toLowerCase().includes(q) ||
        it.cmd.toLowerCase().includes(q) ||
        it.group.toLowerCase().includes(q)
    );
}

function _moveSlashSelection(delta) {
    const items = _getFilteredSlashItems();
    if (!items.length) return;
    customDisclosureState.slash.activeIdx = (customDisclosureState.slash.activeIdx + delta + items.length) % items.length;
    _renderSlashPaletteContent();
}

function _switchSlashSubMode(mode, stmtType = "BS") {
    customDisclosureState.slash.mode = mode;
    customDisclosureState.slash.stmtType = stmtType;
    customDisclosureState.slash.entityScope = "";
    if (mode === "SUM" && !customDisclosureState.slash.sumOperands.length) {
        customDisclosureState.slash.sumOperands = [];
        customDisclosureState.slash.sumLabel = "";
    }
    _renderSlashPaletteContent();
}

function _renderSlashPaletteContent() {
    const pal = _ensureSlashPaletteEl();
    const s = customDisclosureState.slash;
    if (s.mode === "STMT") {
        pal.innerHTML = _buildSlashStmtSubHtml();
        return;
    }
    if (s.mode === "ENTITY") {
        pal.innerHTML = _buildSlashEntitySubHtml();
        return;
    }
    if (s.mode === "SUM") {
        pal.innerHTML = _buildSlashSumSubHtml();
        return;
    }
    if (s.mode === "FORMULA") {
        pal.innerHTML = _buildSlashFormulaSubHtml();
        return;
    }

    const items = _getFilteredSlashItems();
    const qDisplay = s.query ? `<span class="font-mono text-kpmg-blue">/${escapeHtml(s.query)}</span>` : `<span class="text-slate-400">Type to filter (e.g. date, bs, sum)...</span>`;
    let rowsHtml = "";
    if (!items.length) {
        rowsHtml = `<div class="p-4 text-center text-slate-400 text-[11px]">No matching commands for "/${escapeHtml(s.query)}".</div>`;
    } else {
        let lastGroup = "";
        rowsHtml = items.map((it, idx) => {
            const grpHdr = it.group !== lastGroup
                ? `<div class="px-3 pt-2 pb-1 text-[10px] font-bold uppercase tracking-wider text-slate-400 bg-slate-50/70">${escapeHtml(it.group)}</div>`
                : "";
            lastGroup = it.group;
            const isAct = idx === s.activeIdx;
            return `
                ${grpHdr}
                <button type="button" data-slash-idx="${idx}" onclick="_triggerSlashItemByIdx(${idx})"
                    class="w-full px-3 py-2 text-left flex items-center justify-between gap-2 transition cursor-pointer ${isAct ? 'bg-blue-50 text-kpmg-navy' : 'hover:bg-slate-50 text-slate-700'}">
                    <div class="flex items-center space-x-2 min-w-0">
                        <span class="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 font-mono text-[10px] font-bold text-kpmg-blue shrink-0">${escapeHtml(it.cmd)}</span>
                        <span class="font-medium truncate">${escapeHtml(it.label)}</span>
                    </div>
                    <span class="text-[10px] font-mono text-slate-400 truncate max-w-[120px] shrink-0">${escapeHtml(it.preview || "")}</span>
                </button>
            `;
        }).join("");
    }

    pal.innerHTML = `
        <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
            <div class="text-[11px] font-semibold text-kpmg-navy">Link Dynamic Data &bull; ${qDisplay}</div>
            <button type="button" onclick="closeSlashPalette()" class="text-slate-400 hover:text-slate-700 font-bold text-sm cursor-pointer">&times;</button>
        </div>
        <div class="max-h-72 overflow-y-auto">${rowsHtml}</div>
    `;
}

function _triggerSlashItemByIdx(idx) {
    const items = _getFilteredSlashItems();
    const item = items[idx];
    if (item && typeof item.action === "function") item.action();
}

function _setSlashPeriodScope(scope) {
    customDisclosureState.slash.periodScope = String(scope || "CUR").toUpperCase() === "PREV" ? "PREV" : "CUR";
    _renderSlashPaletteContent();
}

function _buildSlashStmtSubHtml() {
    const cat = customDisclosureState.catalog || {};
    const st = customDisclosureState.slash.stmtType || "BS";
    const pScope = (customDisclosureState.slash.periodScope || "CUR").toUpperCase();
    const entScope = customDisclosureState.slash.entityScope || "";
    const entities = cat.entity_codes || [];
    const priorMeta = cat.prior_baseline || {};

    const periodToggleHtml = `
        <div class="inline-flex rounded border border-slate-200 overflow-hidden bg-white">
            <button type="button" onclick="_setSlashPeriodScope('CUR')"
                class="px-2 py-0.5 text-[10px] font-bold cursor-pointer ${pScope === 'CUR' ? 'bg-kpmg-navy text-white' : 'text-slate-600 hover:bg-slate-50'}">Current (CUR)</button>
            <button type="button" onclick="_setSlashPeriodScope('PREV')"
                class="px-2 py-0.5 text-[10px] font-bold border-l border-slate-200 cursor-pointer ${pScope === 'PREV' ? 'bg-indigo-700 text-white' : 'text-slate-600 hover:bg-slate-50'}"
                title="${priorMeta.has_baseline ? `Baseline: ${escapeHtml(priorMeta.prior_run_name || '')}` : 'No Step 7 baseline configured'}">Prior Baseline (PREV)</button>
        </div>
    `;

    const allTabs = pScope === "PREV"
        ? ["BS", "PL", "CFS", "SOCIE", "NOTE"]
        : ["BS", "PL", "CFS", "SOCIE", "NOTE", "CTB", "TTB", "RTB"];
    const tabs = allTabs.map(k =>
        `<button type="button" onclick="_switchSlashSubMode('STMT', '${k}')"
            class="px-2 py-0.5 rounded text-[10px] font-bold cursor-pointer ${st === k ? 'bg-kpmg-blue text-white' : 'bg-white text-slate-600 border border-slate-200 hover:bg-slate-100'}">${k}</button>`
    ).join("");

    const entSelector = pScope === "CUR" && (st === "BS" || st === "PL" || st === "TTB" || st === "RTB") && entities.length ? `
        <select id="disc-slash-ent-scope" onchange="customDisclosureState.slash.entityScope = this.value; _renderSlashPaletteContent()"
            class="h-7 px-2 rounded border border-slate-200 bg-white text-[11px] font-medium text-kpmg-navy">
            <option value="" ${!entScope ? "selected" : ""}>${(st === "TTB" || st === "RTB") ? "All Entities" : "Consolidated Net"}</option>
            ${entities.map(ec => `<option value="${escapeHtml(ec)}" ${entScope === ec ? "selected" : ""}>${escapeHtml(ec)}${(st === "BS" || st === "PL") ? " (Entity Net)" : ""}</option>`).join("")}
        </select>
    ` : "";

    let items = [];
    if (pScope === "PREV") {
        if (st === "BS") items = cat.prior_bs_items || [];
        else if (st === "PL") items = cat.prior_pl_items || [];
        else if (st === "CFS") items = cat.prior_cfs_items || [];
    } else {
        if (st === "BS") items = cat.bs_items || [];
        else if (st === "PL") items = cat.pl_items || [];
        else if (st === "CFS") items = cat.cfs_items || [];
        else if (st === "SOCIE") items = cat.socie_cells || [];
        else if (st === "NOTE") items = cat.note_schedules || [];
        else if (st === "CTB") items = cat.ctb_items || [];
        else if (st === "TTB") items = (cat.ttb_items || []).filter(it => !entScope || String(it.entity_code || "").toLowerCase() === entScope.toLowerCase());
        else if (st === "RTB") items = (cat.rtb_items || []).filter(it => !entScope || String(it.entity_code || "").toLowerCase() === entScope.toLowerCase());
    }

    const noPriorBanner = (pScope === "PREV" && !priorMeta.has_baseline)
        ? `<div class="p-3 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-900">No Step 7 Prior Baseline run configured yet (set a baseline in Cash Flow / SOCIE or Audit-Lock a prior run).</div>`
        : "";

    const itemsHtml = !items.length
        ? `<div class="p-4 text-center text-slate-400 text-[11px]">No items available in ${pScope} ${escapeHtml(st)} yet.</div>`
        : items.map((it, i) => {
            const rawPv = (it.preview_value !== null && it.preview_value !== undefined)
                ? it.preview_value
                : it.amount_display;
            const pVal = (rawPv !== null && rawPv !== undefined)
                ? _discFormatPreviewNum(rawPv)
                : (it.total_cell_ref ? `Cell ${it.total_cell_ref}` : "—");
            const prefix = it.note ? `Note ${it.note} &bull; ` : (it.note_number ? `Note ${it.note_number} &bull; ` : "");
            const dispTitle = it.title || `${it.code || ""} ${it.description || ""}`.trim();
            const subHint = it.tag || it.rollup_hint || "";
            return `
                <button type="button" onclick="_selectSlashStmtItem('${st}', ${i}, '${pScope}')"
                    class="w-full px-3 py-2 text-left flex items-center justify-between gap-2 hover:bg-blue-50/70 transition border-b border-slate-100/80 cursor-pointer">
                    <div class="min-w-0">
                        <div class="text-xs font-medium text-slate-800 truncate">${prefix}${escapeHtml(dispTitle)}</div>
                        ${subHint ? `<div class="text-[10px] font-mono text-slate-400 truncate">${pScope === 'PREV' ? 'PREV &bull; ' : ''}${escapeHtml(subHint)}</div>` : ""}
                    </div>
                    <span class="font-mono text-[11px] font-semibold text-kpmg-blue shrink-0">${escapeHtml(pVal)}</span>
                </button>
            `;
        }).join("");

    return `
        <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 space-y-2">
            <div class="flex items-center justify-between gap-2">
                <button type="button" onclick="_switchSlashSubMode('ROOT')" class="text-[11px] font-semibold text-kpmg-blue hover:underline cursor-pointer">&larr; All</button>
                ${periodToggleHtml}
                <div class="flex items-center space-x-1">${tabs}</div>
            </div>
            <div class="flex items-center gap-2">
                <input id="disc-slash-stmt-search" type="text" oninput="_filterSlashStmtRows(this.value)"
                    placeholder="Filter ${pScope} ${escapeHtml(st)} lines..."
                    class="flex-1 h-7 px-2.5 rounded border border-slate-200 bg-white text-[11px] focus:outline-none focus:border-kpmg-blue" />
                ${entSelector}
            </div>
        </div>
        ${noPriorBanner}
        <div id="disc-slash-stmt-list" class="max-h-60 overflow-y-auto">${itemsHtml}</div>
    `;
}

function _filterSlashStmtRows(q) {
    const term = (q || "").trim().toLowerCase();
    const list = document.getElementById("disc-slash-stmt-list");
    if (!list) return;
    list.querySelectorAll("button").forEach(btn => {
        const txt = (btn.textContent || "").toLowerCase();
        btn.style.display = (!term || txt.includes(term)) ? "" : "none";
    });
}

function _selectSlashStmtItem(st, idx, periodScope = "CUR") {
    const cat = customDisclosureState.catalog || {};
    const pScope = String(periodScope || customDisclosureState.slash.periodScope || "CUR").toUpperCase();
    let list = [];
    if (pScope === "PREV") {
        if (st === "BS") list = cat.prior_bs_items || [];
        else if (st === "PL") list = cat.prior_pl_items || [];
        else if (st === "CFS") list = cat.prior_cfs_items || [];
    } else {
        if (st === "BS") list = cat.bs_items || [];
        else if (st === "PL") list = cat.pl_items || [];
        else if (st === "CFS") list = cat.cfs_items || [];
        else if (st === "SOCIE") list = cat.socie_cells || [];
        else if (st === "NOTE") list = cat.note_schedules || [];
    }

    const item = list[idx];
    if (!item) return;
    const entScope = (pScope === "CUR" && (st === "BS" || st === "PL" || st === "TTB" || st === "RTB")) ? (customDisclosureState.slash.entityScope || null) : null;
    if (st === "CTB" || st === "TTB" || st === "RTB") {
        const filteredTb = st === "CTB"
            ? (cat.ctb_items || [])
            : ((st === "TTB" ? (cat.ttb_items || []) : (cat.rtb_items || [])).filter(it => !entScope || String(it.entity_code || "").toLowerCase() === entScope.toLowerCase()));
        const tbItem = filteredTb[idx];
        if (!tbItem) return;
        const ecVal = tbItem.entity_code || entScope || null;
        _insertTokenFromSlash({
            token_id: _discUid("tok"),
            kind: "STMT_LINE",
            label: `${st}: ${tbItem.code} ${tbItem.description || ""}`.trim(),
            source_type: st,
            statement_tag: tbItem.code,
            entity_code: ecVal,
            period_scope: "CUR",
            use_denomination: (st !== "RTB"),
            show_currency: false,
            decimals: 2,
        });
        return;
    }

    if (st === "NOTE") {
        const cellRef = item.total_cell_ref || prompt(`Enter cell coordinate in Note ${item.note_number || item.title} (e.g. D10):`, "D10");
        if (!cellRef) return;
        _insertTokenFromSlash({
            token_id: _discUid("tok"),
            kind: "STMT_LINE",
            label: `Note ${item.note_number || ""} ${item.title}`.trim(),
            source_type: "NOTE",
            statement_tag: item.tag,
            cell_ref: cellRef.trim().toUpperCase(),
            period_scope: pScope,
            use_denomination: true,
            show_currency: false,
            decimals: 2,
        });
        return;
    }

    if (st === "SOCIE") {
        _insertTokenFromSlash({
            token_id: _discUid("tok"),
            kind: "STMT_LINE",
            label: item.title,
            source_type: "SOCIE",
            socie_part: item.socie_part || "PART_A",
            cell_ref: item.cell_ref,
            period_scope: pScope,
            use_denomination: true,
            show_currency: false,
            decimals: 2,
        });
        return;
    }

    const entLabel = entScope ? ` (${entScope})` : "";
    const pPrefix = pScope === "PREV" ? "Prior: " : "";
    _insertTokenFromSlash({
        token_id: _discUid("tok"),
        kind: "STMT_LINE",
        label: `${pPrefix}${item.title}${entLabel}`,
        source_type: st,
        statement_tag: item.tag,
        entity_code: entScope,
        period_scope: pScope,
        use_denomination: true,
        show_currency: false,
        decimals: 2,
    });
}

function _buildSlashEntitySubHtml() {
    const entities = customDisclosureState.catalog?.entities || [];
    const rows = !entities.length
        ? `<div class="p-4 text-center text-slate-400 text-[11px]">No entities configured in hierarchy.</div>`
        : entities.map(ent => `
            <div class="px-3 py-2 border-b border-slate-100 space-y-1.5">
                <div class="flex items-center justify-between">
                    <span class="font-bold text-xs text-kpmg-navy">${escapeHtml(ent.entity_code)} &mdash; ${escapeHtml(ent.entity_name)}</span>
                    <span class="text-[10px] font-mono text-slate-400">${ent.is_parent ? "Parent" : "Subsidiary"}</span>
                </div>
                <div class="flex flex-wrap gap-1.5">
                    <button type="button" onclick="_selectEntityField('${escapeHtml(ent.entity_code)}', 'name', '${escapeHtml(ent.entity_name)}')" class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-[10px] font-semibold text-kpmg-navy cursor-pointer">Legal Name</button>
                    <button type="button" onclick="_selectEntityField('${escapeHtml(ent.entity_code)}', 'currency', '${escapeHtml(ent.entity_code)} Currency')" class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-[10px] font-semibold text-kpmg-navy cursor-pointer">Currency (${escapeHtml(ent.input_currency)})</button>
                    <button type="button" onclick="_selectEntityField('${escapeHtml(ent.entity_code)}', 'ownership_pct', '${escapeHtml(ent.entity_code)} Ownership %')" class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-[10px] font-semibold text-kpmg-navy cursor-pointer">Ownership (${Math.round((ent.holding_percentage || 0) * 1000) / 10}%)</button>
                    <button type="button" onclick="_selectEntityField('${escapeHtml(ent.entity_code)}', 'nci_pct', '${escapeHtml(ent.entity_code)} NCI %')" class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-[10px] font-semibold text-kpmg-navy cursor-pointer">NCI (${ent.nci_pct}%)</button>
                </div>
            </div>
        `).join("");

    return `
        <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
            <button type="button" onclick="_switchSlashSubMode('ROOT')" class="text-[11px] font-semibold text-kpmg-blue hover:underline cursor-pointer">&larr; All Commands</button>
            <span class="text-[11px] font-bold text-kpmg-navy">Insert Entity Detail</span>
        </div>
        <div class="max-h-64 overflow-y-auto">${rows}</div>
    `;
}

function _selectEntityField(entityCode, field, label) {
    _insertTokenFromSlash({
        token_id: _discUid("tok"),
        kind: "ENTITY_INFO",
        entity_code: entityCode,
        entity_field: field,
        label,
    });
}

function _buildSlashSumSubHtml() {
    const cat = customDisclosureState.catalog || {};
    const ops = customDisclosureState.slash.sumOperands || [];
    const entities = cat.entity_codes || [];

    const opsHtml = !ops.length
        ? `<div class="p-3 text-center text-[11px] text-slate-400 bg-slate-50 rounded-lg border border-dashed border-slate-200">Add 2 or more statement items below to combine them.</div>`
        : ops.map((op, i) => `
            <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded bg-slate-50 border border-slate-200 text-[11px]">
                <div class="flex items-center space-x-1.5 min-w-0">
                    <button type="button" onclick="_toggleSumOperandSign(${i})"
                        class="w-5 h-5 rounded font-mono font-bold text-xs flex items-center justify-center cursor-pointer ${op.operator === '-' ? 'bg-rose-100 text-rose-700' : 'bg-blue-100 text-kpmg-blue'}">${escapeHtml(op.operator)}</button>
                    <span class="px-1 py-0.5 rounded bg-white border border-slate-200 font-mono text-[9px] font-bold text-slate-600">${op.period_scope === 'PREV' ? 'PREV·' : ''}${escapeHtml(op.source_type)}</span>
                    <span class="font-medium text-slate-800 truncate">${escapeHtml(op.label)}</span>
                </div>
                <button type="button" onclick="_removeSumOperand(${i})" class="text-slate-400 hover:text-rose-600 font-bold px-1 cursor-pointer">&times;</button>
            </div>
        `).join("");

    return `
        <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
            <button type="button" onclick="_switchSlashSubMode('ROOT')" class="text-[11px] font-semibold text-kpmg-blue hover:underline cursor-pointer">&larr; All Commands</button>
            <span class="text-[11px] font-bold text-kpmg-navy">Multi-Item Sum / Formula (/sum)</span>
        </div>
        <div class="p-3 space-y-2.5 max-h-80 overflow-y-auto">
            <div class="space-y-1.5">${opsHtml}</div>
            <div class="p-2.5 rounded-lg bg-blue-50/40 border border-blue-100 space-y-2">
                <div class="grid grid-cols-4 gap-1.5">
                    <select id="disc-sum-period" onchange="_refreshSumLineDropdown()" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px] font-semibold">
                        <option value="CUR">CUR</option>
                        <option value="PREV">PREV</option>
                    </select>
                    <select id="disc-sum-src" onchange="_refreshSumLineDropdown()" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px] font-semibold">
                        <option value="BS">BS</option>
                        <option value="PL">PL</option>
                        <option value="CFS">CFS</option>
                    </select>
                    <select id="disc-sum-sign" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px] font-mono font-bold">
                        <option value="+">+ Add</option>
                        <option value="-">- Subtract</option>
                    </select>
                    <select id="disc-sum-ent" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px]">
                        <option value="">Conso</option>
                        ${entities.map(ec => `<option value="${escapeHtml(ec)}">${escapeHtml(ec)}</option>`).join("")}
                    </select>
                </div>
                <div class="flex items-center gap-1.5">
                    <select id="disc-sum-tag" class="flex-1 h-7 px-2 rounded border border-slate-200 bg-white text-[11px]"></select>
                    <button type="button" onclick="_addSumOperandFromSelect()"
                        class="h-7 px-2.5 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold cursor-pointer shrink-0">+ Add</button>
                </div>
            </div>
            <div>
                <input id="disc-sum-label" type="text" value="${escapeHtml(customDisclosureState.slash.sumLabel || "")}"
                    oninput="customDisclosureState.slash.sumLabel = this.value"
                    placeholder="Optional label (e.g. Total Cash & Receivables)"
                    class="w-full h-7 px-2.5 rounded border border-slate-200 text-[11px]" />
            </div>
            <div class="flex justify-end pt-1">
                <button type="button" onclick="_commitSumToken()" ${ops.length ? "" : "disabled"}
                    class="h-7 px-3.5 rounded bg-kpmg-blue hover:bg-kpmg-navy disabled:opacity-40 text-white text-[11px] font-semibold cursor-pointer">
                    Insert Formula Chip
                </button>
            </div>
        </div>
    `;
}

function _buildSlashFormulaSubHtml() {
    const s = customDisclosureState.slash;
    const cat = customDisclosureState.catalog || {};
    const entities = cat.entity_codes || [];
    const bindings = s.formulaBindings || {};
    const bindEntries = Object.entries(bindings);

    const bindingsHtml = !bindEntries.length
        ? `<div class="text-[10px] text-slate-400">Tip: Bind metrics as <code class="font-mono text-kpmg-blue">V1, V2</code> below, or reference table cells like <code class="font-mono text-kpmg-blue">B2 / C2</code> or <code class="font-mono text-kpmg-blue">SUM(B2:B4)</code>.</div>`
        : `<div class="flex flex-wrap gap-1.5">` + bindEntries.map(([vName, op]) => `
            <span class="inline-flex items-center space-x-1 px-2 py-0.5 rounded bg-blue-50 border border-blue-200 text-[10px] text-kpmg-navy">
                <strong class="font-mono text-kpmg-blue">${escapeHtml(vName)}</strong>
                <span class="text-slate-500">${op.period_scope === 'PREV' ? '[PREV]' : ''}[${escapeHtml(op.source_type)}]</span>
                <span class="truncate max-w-[140px]">${escapeHtml(op.label || op.statement_tag)}</span>
                <button type="button" onclick="_removeFormulaBinding('${escapeHtml(vName)}')" class="text-slate-400 hover:text-rose-600 font-bold cursor-pointer ml-1">&times;</button>
            </span>
        `).join("") + `</div>`;

    return `
        <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
            <button type="button" onclick="_switchSlashSubMode('ROOT')" class="text-[11px] font-semibold text-kpmg-blue hover:underline cursor-pointer">&larr; All</button>
            <span class="text-[11px] font-bold text-kpmg-navy">Inline Formula Composer (=)</span>
        </div>
        <div class="p-3 space-y-2.5 max-h-[340px] overflow-y-auto">
            <div>
                <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Formula Expression (= arithmetic, (), SUM, AVERAGE, MIN, MAX, ABS, ROUND)</label>
                <input id="disc-formula-expr-input" type="text" value="${escapeHtml(s.formulaExpr || '=')}"
                    oninput="customDisclosureState.slash.formulaExpr = this.value"
                    onkeydown="if(event.key==='Enter'){event.preventDefault(); _commitFormulaExprToken();}"
                    placeholder="e.g. =V1 / V2 or =(V1 - V2) / V2"
                    class="w-full h-8 px-2.5 rounded border border-kpmg-blue bg-white text-xs font-mono text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue" />
            </div>
            <div class="p-2 rounded-lg bg-blue-50/40 border border-blue-100 space-y-1.5">
                <div class="text-[10px] font-bold text-slate-500 uppercase">Insert Statement / Prior Metric Variable</div>
                <div class="grid grid-cols-3 gap-1.5">
                    <select id="disc-fx-period" onchange="_refreshFormulaMetricDropdown()" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px] font-semibold">
                        <option value="CUR">CUR (Current)</option>
                        <option value="PREV">PREV (Prior Baseline)</option>
                    </select>
                    <select id="disc-fx-src" onchange="_refreshFormulaMetricDropdown()" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px] font-semibold">
                        <option value="BS">BS</option>
                        <option value="PL">PL</option>
                        <option value="CFS">CFS</option>
                    </select>
                    <select id="disc-fx-ent" class="h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px]">
                        <option value="">Conso Net</option>
                        ${entities.map(ec => `<option value="${escapeHtml(ec)}">${escapeHtml(ec)}</option>`).join("")}
                    </select>
                </div>
                <div class="flex items-center gap-1.5">
                    <select id="disc-fx-tag" class="flex-1 h-7 px-2 rounded border border-slate-200 bg-white text-[11px]"></select>
                    <button type="button" onclick="_bindMetricIntoFormula()"
                        class="h-7 px-2.5 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold cursor-pointer shrink-0">+ Bind V${s.formulaNextVarIdx || 1}</button>
                </div>
            </div>
            ${bindingsHtml}
            <div class="grid grid-cols-3 gap-2">
                <div>
                    <label class="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">Format</label>
                    <select id="disc-fx-format" onchange="customDisclosureState.slash.formulaFormat = this.value"
                        class="w-full h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px] font-semibold">
                        <option value="number" ${s.formulaFormat === 'number' ? 'selected' : ''}>Number</option>
                        <option value="percent" ${s.formulaFormat === 'percent' ? 'selected' : ''}>Percent (% &times;100)</option>
                        <option value="ratio" ${s.formulaFormat === 'ratio' ? 'selected' : ''}>Ratio (x)</option>
                    </select>
                </div>
                <div>
                    <label class="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">Decimals</label>
                    <select id="disc-fx-decimals" onchange="customDisclosureState.slash.formulaDecimals = Number(this.value)"
                        class="w-full h-7 px-1.5 rounded border border-slate-200 bg-white text-[11px]">
                        <option value="0" ${Number(s.formulaDecimals) === 0 ? 'selected' : ''}>0</option>
                        <option value="2" ${Number(s.formulaDecimals ?? 2) === 2 ? 'selected' : ''}>2</option>
                        <option value="4" ${Number(s.formulaDecimals) === 4 ? 'selected' : ''}>4</option>
                    </select>
                </div>
                <div>
                    <label class="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">Chip Label</label>
                    <input type="text" value="${escapeHtml(s.formulaLabel || '')}"
                        oninput="customDisclosureState.slash.formulaLabel = this.value"
                        placeholder="e.g. Current Ratio"
                        class="w-full h-7 px-2 rounded border border-slate-200 text-[11px]" />
                </div>
            </div>
            <div class="flex justify-end pt-1">
                <button type="button" onclick="_commitFormulaExprToken()"
                    class="h-7 px-3.5 rounded bg-[#0D9488] hover:bg-teal-700 text-white text-[11px] font-semibold cursor-pointer">
                    Insert Formula
                </button>
            </div>
        </div>
    `;
}

// Populate line dropdown immediately after _renderSlashPaletteContent renders SUM, STMT, or FORMULA
const _origRenderSlash = _renderSlashPaletteContent;
_renderSlashPaletteContent = function () {
    _origRenderSlash();
    if (customDisclosureState.slash.mode === "SUM") {
        _refreshSumLineDropdown();
    } else if (customDisclosureState.slash.mode === "FORMULA") {
        _refreshFormulaMetricDropdown();
        setTimeout(() => {
            const inp = document.getElementById("disc-formula-expr-input");
            if (inp) {
                inp.focus();
                inp.selectionStart = inp.selectionEnd = inp.value.length;
            }
        }, 10);
    } else if (customDisclosureState.slash.mode === "STMT") {
        setTimeout(() => {
            const searchEl = document.getElementById("disc-slash-stmt-search");
            if (searchEl) searchEl.focus();
        }, 10);
    }
};

function _refreshSumLineDropdown() {
    const pScope = (document.getElementById("disc-sum-period")?.value || "CUR").toUpperCase();
    const srcSel = document.getElementById("disc-sum-src");
    const tagSel = document.getElementById("disc-sum-tag");
    if (!srcSel || !tagSel) return;
    const st = srcSel.value;
    const cat = customDisclosureState.catalog || {};
    let list = [];
    if (pScope === "PREV") {
        list = st === "BS" ? (cat.prior_bs_items || []) : (st === "PL" ? (cat.prior_pl_items || []) : (cat.prior_cfs_items || []));
    } else {
        list = st === "BS" ? (cat.bs_items || []) : (st === "PL" ? (cat.pl_items || []) : (cat.cfs_items || []));
    }
    tagSel.innerHTML = list.length
        ? list.map(it => `<option value="${escapeHtml(it.tag)}">${escapeHtml(it.title)}</option>`).join("")
        : `<option value="">(No ${pScope} ${st} items)</option>`;
}

function _refreshFormulaMetricDropdown() {
    const pScope = (document.getElementById("disc-fx-period")?.value || "CUR").toUpperCase();
    const srcSel = document.getElementById("disc-fx-src");
    const tagSel = document.getElementById("disc-fx-tag");
    if (!srcSel || !tagSel) return;
    const st = srcSel.value;
    const cat = customDisclosureState.catalog || {};
    let list = [];
    if (pScope === "PREV") {
        list = st === "BS" ? (cat.prior_bs_items || []) : (st === "PL" ? (cat.prior_pl_items || []) : (cat.prior_cfs_items || []));
    } else {
        list = st === "BS" ? (cat.bs_items || []) : (st === "PL" ? (cat.pl_items || []) : (cat.cfs_items || []));
    }
    tagSel.innerHTML = list.length
        ? list.map(it => `<option value="${escapeHtml(it.tag)}">${escapeHtml(it.title)}</option>`).join("")
        : `<option value="">(No ${pScope} ${st} items)</option>`;
}

function _bindMetricIntoFormula() {
    const pScope = (document.getElementById("disc-fx-period")?.value || "CUR").toUpperCase();
    const st = document.getElementById("disc-fx-src")?.value || "BS";
    const ent = (pScope === "CUR" && (st === "BS" || st === "PL")) ? (document.getElementById("disc-fx-ent")?.value || null) : null;
    const tagSel = document.getElementById("disc-fx-tag");
    const tag = tagSel?.value;
    if (!tag) return;
    const title = tagSel.options[tagSel.selectedIndex]?.text || tag;
    const s = customDisclosureState.slash;
    let idx = Number(s.formulaNextVarIdx || 1);
    while (s.formulaBindings[`V${idx}`]) idx += 1;
    const varName = `V${idx}`;
    s.formulaNextVarIdx = idx + 1;
    s.formulaBindings[varName] = {
        operand_id: _discUid("op"),
        operator: "+",
        source_type: st,
        statement_tag: tag,
        entity_code: ent,
        period_scope: pScope,
        label: `${pScope === 'PREV' ? 'Prior: ' : ''}${title}${ent ? ` (${ent})` : ''}`,
    };
    const expr = String(s.formulaExpr || "=").trim();
    s.formulaExpr = (expr === "=" || /[+\-*/(,]\s*$/.test(expr)) ? `${expr}${varName}` : `${expr} + ${varName}`;
    _renderSlashPaletteContent();
}

function _removeFormulaBinding(varName) {
    if (customDisclosureState.slash.formulaBindings) {
        delete customDisclosureState.slash.formulaBindings[varName];
    }
    _renderSlashPaletteContent();
}

function _commitFormulaExprToken() {
    const s = customDisclosureState.slash;
    const inpVal = document.getElementById("disc-formula-expr-input")?.value;
    let expr = String(inpVal !== undefined ? inpVal : (s.formulaExpr || "")).trim();
    if (!expr || expr === "=") return;
    if (!expr.startsWith("=")) expr = `=${expr}`;
    const lbl = (s.formulaLabel || "").trim() || expr;
    const editChip = s.editingTokenTarget;
    if (editChip) {
        try {
            const existing = JSON.parse(editChip.getAttribute("data-token-json") || "{}");
            existing.kind = "FORMULA_EXPR";
            existing.label = lbl;
            existing.formula_expr = expr;
            existing.formula_bindings = JSON.parse(JSON.stringify(s.formulaBindings || {}));
            existing.value_format = s.formulaFormat || "number";
            existing.decimals = Number(s.formulaDecimals ?? 2);
            editChip.setAttribute("data-token-json", JSON.stringify(existing));
        } catch (_) {}
        closeSlashPalette();
        saveActiveCustomDisclosure({ reRender: true });
        return;
    }

    _insertTokenFromSlash({
        token_id: _discUid("tok"),
        kind: "FORMULA_EXPR",
        label: lbl,
        formula_expr: expr,
        formula_bindings: JSON.parse(JSON.stringify(s.formulaBindings || {})),
        value_format: s.formulaFormat || "number",
        use_denomination: true,
        show_currency: false,
        decimals: Number(s.formulaDecimals ?? 2),
    });
}

function _addSumOperandFromSelect() {
    const pScope = (document.getElementById("disc-sum-period")?.value || "CUR").toUpperCase();
    const st = document.getElementById("disc-sum-src")?.value || "BS";
    const opSign = document.getElementById("disc-sum-sign")?.value || "+";
    const ent = (pScope === "CUR" && (st === "BS" || st === "PL")) ? (document.getElementById("disc-sum-ent")?.value || null) : null;
    const tagSel = document.getElementById("disc-sum-tag");
    const tag = tagSel?.value;
    if (!tag) return;
    const title = tagSel.options[tagSel.selectedIndex]?.text || tag;
    customDisclosureState.slash.sumOperands.push({
        operand_id: _discUid("op"),
        operator: opSign,
        source_type: st,
        statement_tag: tag,
        entity_code: ent,
        period_scope: pScope,
        label: `${pScope === 'PREV' ? 'Prior: ' : ''}${title}${ent ? ` (${ent})` : ''}`,
    });
    _renderSlashPaletteContent();
}

function _toggleSumOperandSign(idx) {
    const op = customDisclosureState.slash.sumOperands[idx];
    if (!op) return;
    op.operator = op.operator === "-" ? "+" : "-";
    _renderSlashPaletteContent();
}

function _removeSumOperand(idx) {
    customDisclosureState.slash.sumOperands.splice(idx, 1);
    _renderSlashPaletteContent();
}

function _commitSumToken() {
    const ops = [...(customDisclosureState.slash.sumOperands || [])];
    if (!ops.length) return;
    const lbl = (customDisclosureState.slash.sumLabel || "").trim() || ops.map((o, i) => `${i === 0 && o.operator === "+" ? "" : o.operator}${o.label}`).join(" ");
    const editChip = customDisclosureState.slash.editingTokenTarget;
    if (editChip) {
        try {
            const existing = JSON.parse(editChip.getAttribute("data-token-json") || "{}");
            existing.kind = "SUM_FORMULA";
            existing.label = lbl;
            existing.operands = ops;
            editChip.setAttribute("data-token-json", JSON.stringify(existing));
        } catch (_) {}
        closeSlashPalette();
        saveActiveCustomDisclosure({ reRender: true });
        return;
    }

    _insertTokenFromSlash({
        token_id: _discUid("tok"),
        kind: "SUM_FORMULA",
        label: lbl,
        operands: ops,
        use_denomination: true,
        show_currency: false,
        decimals: 2,
    });
}

function _insertTokenFromSlash(tokenSpec) {
    const { anchorEl, savedRange } = customDisclosureState.slash;
    closeSlashPalette();
    if (!anchorEl) return;

    const chip = document.createElement("span");
    chip.contentEditable = "false";
    chip.className = "disc-token-chip";
    chip.setAttribute("data-token-id", tokenSpec.token_id);
    chip.setAttribute("data-token-json", JSON.stringify(tokenSpec));
    chip.title = `${tokenSpec.label || tokenSpec.kind} (click to inspect)`;
    chip.innerHTML = `<span class="disc-token-tag">${escapeHtml(_discTokenBadgeTypeLabel(tokenSpec))}</span><span class="disc-token-val">${escapeHtml(tokenSpec.label || tokenSpec.kind)}</span>`;

    const spaceAfter = document.createTextNode(" ");

    anchorEl.focus();
    const sel = window.getSelection();
    if (savedRange && anchorEl.contains(savedRange.commonAncestorContainer)) {
        savedRange.deleteContents();
        savedRange.insertNode(spaceAfter);
        savedRange.insertNode(chip);
        const afterRange = document.createRange();
        afterRange.setStartAfter(spaceAfter);
        afterRange.collapse(true);
        sel.removeAllRanges();
        sel.addRange(afterRange);
    } else {
        anchorEl.appendChild(chip);
        anchorEl.appendChild(spaceAfter);
    }
    saveActiveCustomDisclosure({ reRender: false });
}

// ---------------------------------------------------------------------------
// Token Chip Inspector Popover
// ---------------------------------------------------------------------------

function openTokenChipInspector(chipEl) {
    let pop = document.getElementById("disc-chip-popover");
    if (!pop) {
        pop = document.createElement("div");
        pop.id = "disc-chip-popover";
        pop.className = "hidden fixed z-[96] w-72 popover-menu-spring p-3 text-xs";
        pop.addEventListener("click", (ev) => ev.stopPropagation());
        document.body.appendChild(pop);
    }
    let tok = {};
    try {
        tok = JSON.parse(chipEl.getAttribute("data-token-json") || "{}");
    } catch (_) {}

    customDisclosureState.inspector = { open: true, chipEl, token: tok };
    const isNum = tok.kind === "STMT_LINE" || tok.kind === "SUM_FORMULA" || tok.kind === "FORMULA_EXPR";
    const locked = customDisclosureState.isLocked;
    const valTxt = chipEl.querySelector(".disc-token-val")?.textContent || "—";

    const numOpts = (isNum && !locked) ? `
        <div class="pt-2 border-t border-slate-100 space-y-1.5">
            <label class="flex items-center justify-between text-[11px] text-slate-700 cursor-pointer">
                <span>Show Currency Code</span>
                <input type="checkbox" ${tok.show_currency ? "checked" : ""} onchange="_updateInspectedTokenOpt('show_currency', this.checked)" class="accent-kpmg-blue">
            </label>
            <label class="flex items-center justify-between text-[11px] text-slate-700 cursor-pointer">
                <span>Scale to Denomination</span>
                <input type="checkbox" ${tok.use_denomination !== false ? "checked" : ""} onchange="_updateInspectedTokenOpt('use_denomination', this.checked)" class="accent-kpmg-blue">
            </label>
            <div class="flex items-center justify-between text-[11px] text-slate-700">
                <span>Display Format</span>
                <select onchange="_updateInspectedTokenOpt('value_format', this.value)" class="h-6 px-1.5 rounded border border-slate-200 bg-white text-[11px]">
                    <option value="number" ${(tok.value_format || 'number') === 'number' ? 'selected' : ''}>Number</option>
                    <option value="percent" ${tok.value_format === 'percent' ? 'selected' : ''}>Percent (% &times;100)</option>
                    <option value="ratio" ${tok.value_format === 'ratio' ? 'selected' : ''}>Ratio (x)</option>
                </select>
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-700">
                <span>Decimals</span>
                <select onchange="_updateInspectedTokenOpt('decimals', Number(this.value))" class="h-6 px-1.5 rounded border border-slate-200 bg-white text-[11px]">
                    <option value="0" ${Number(tok.decimals) === 0 ? "selected" : ""}>0</option>
                    <option value="2" ${Number(tok.decimals ?? 2) === 2 ? "selected" : ""}>2</option>
                    <option value="4" ${Number(tok.decimals) === 4 ? "selected" : ""}>4</option>
                </select>
            </div>
        </div>
    ` : "";

    const editFormulaBtn = tok.kind === "SUM_FORMULA"
        ? `<button type="button" onclick="_editInspectedSumToken()" class="h-6 px-2.5 rounded bg-blue-50 hover:bg-blue-100 text-kpmg-blue font-semibold text-[11px] cursor-pointer">Edit Sum</button>`
        : (tok.kind === "FORMULA_EXPR"
            ? `<button type="button" onclick="_editInspectedFormulaToken()" class="h-6 px-2.5 rounded bg-teal-50 hover:bg-teal-100 text-[#0D9488] font-semibold text-[11px] cursor-pointer">Edit Formula</button>`
            : `<span></span>`);

    const actionBtns = locked ? "" : `
        <div class="pt-2 border-t border-slate-100 flex items-center justify-between gap-2">
            ${editFormulaBtn}
            <button type="button" onclick="_removeInspectedToken()" class="h-6 px-2.5 rounded bg-rose-50 hover:bg-rose-100 text-rose-700 font-semibold text-[11px] cursor-pointer">Remove</button>
        </div>
    `;

    pop.innerHTML = `
        <div class="flex items-start justify-between gap-2 mb-1.5">
            <div>
                <div class="text-[10px] font-bold uppercase tracking-wider text-kpmg-blue">${escapeHtml(_discTokenBadgeTypeLabel(tok))} Dynamic Link</div>
                <div class="font-semibold text-kpmg-navy text-xs mt-0.5">${escapeHtml(tok.label || tok.kind)}</div>
            </div>
            <button type="button" onclick="closeTokenChipInspector()" class="text-slate-400 hover:text-slate-700 font-bold text-sm cursor-pointer">&times;</button>
        </div>
        <div class="px-2.5 py-1.5 rounded bg-slate-50 border border-slate-200 font-mono text-xs font-bold text-kpmg-navy mb-2">${escapeHtml(valTxt)}</div>
        ${numOpts}
        ${actionBtns}
    `;

    const rect = chipEl.getBoundingClientRect();
    pop.classList.remove("hidden");
    pop.style.top = `${Math.min(window.innerHeight - 230, Math.max(12, rect.bottom + 6))}px`;
    pop.style.left = `${Math.min(window.innerWidth - 300, Math.max(12, rect.left))}px`;
}

function closeTokenChipInspector() {
    customDisclosureState.inspector = { open: false, chipEl: null, token: null };
    const pop = document.getElementById("disc-chip-popover");
    if (pop) pop.classList.add("hidden");
}

function _updateInspectedTokenOpt(field, val) {
    const { chipEl, token } = customDisclosureState.inspector;
    if (!chipEl || !token) return;
    token[field] = val;
    chipEl.setAttribute("data-token-json", JSON.stringify(token));
    saveActiveCustomDisclosure({ reRender: false });
}

function _removeInspectedToken() {
    const { chipEl } = customDisclosureState.inspector;
    closeTokenChipInspector();
    if (chipEl && chipEl.parentNode) {
        chipEl.parentNode.removeChild(chipEl);
        saveActiveCustomDisclosure({ reRender: false });
    }
}

function _editInspectedSumToken() {
    const { chipEl, token } = customDisclosureState.inspector;
    closeTokenChipInspector();
    if (!chipEl || !token) return;
    customDisclosureState.slash.sumOperands = Array.isArray(token.operands) ? JSON.parse(JSON.stringify(token.operands)) : [];
    customDisclosureState.slash.sumLabel = token.label || "";
    customDisclosureState.slash.editingTokenTarget = chipEl;
    const rect = chipEl.getBoundingClientRect();
    openSlashPalette({
        anchorEl: chipEl.closest(".disc-editable-area"),
        savedRange: null,
        query: "",
        rect,
        mode: "SUM",
    });
}

function _editInspectedFormulaToken() {
    const { chipEl, token } = customDisclosureState.inspector;
    closeTokenChipInspector();
    if (!chipEl || !token) return;
    customDisclosureState.slash.formulaExpr = token.formula_expr || "=";
    customDisclosureState.slash.formulaBindings = token.formula_bindings ? JSON.parse(JSON.stringify(token.formula_bindings)) : {};
    customDisclosureState.slash.formulaLabel = token.label || "";
    customDisclosureState.slash.formulaFormat = token.value_format || "number";
    customDisclosureState.slash.formulaDecimals = Number(token.decimals ?? 2);
    customDisclosureState.slash.formulaNextVarIdx = Object.keys(customDisclosureState.slash.formulaBindings).length + 1;
    customDisclosureState.slash.editingTokenTarget = chipEl;
    const rect = chipEl.getBoundingClientRect();
    openSlashPalette({
        anchorEl: chipEl.closest(".disc-editable-area"),
        savedRange: null,
        query: "",
        rect,
        mode: "FORMULA",
    });
}

// ---------------------------------------------------------------------------
// On-Demand Read-Only Disclosure Reasoning Agent UI
// ---------------------------------------------------------------------------

function _ensureDisclosureReasoningModal() {
    let modal = document.getElementById("disc-reasoning-modal");
    if (!modal) {
        modal = document.createElement("div");
        modal.id = "disc-reasoning-modal";
        modal.className = "hidden fixed inset-0 z-[99] bg-slate-900/60 backdrop-blur-sm flex items-center justify-center p-4";
        document.body.appendChild(modal);
    }
    return modal;
}

function openDisclosureReasoningModal(prefillContext = "") {
    _syncActiveNoteFromDom();
    customDisclosureState.agent.open = true;
    customDisclosureState.agent.loading = false;
    customDisclosureState.agent.error = null;
    if (prefillContext) customDisclosureState.agent.targetContext = prefillContext;
    if (!customDisclosureState.agent.prompt) {
        customDisclosureState.agent.prompt = "Explain the key variance drivers between Prior Baseline and Current Run in 2-3 crisp audit bullets.";
    }
    _renderDisclosureReasoningModal();
    document.getElementById("disc-reasoning-modal")?.classList.remove("hidden");
    setTimeout(() => document.getElementById("disc-agent-prompt")?.focus(), 20);
}

function closeDisclosureReasoningModal() {
    customDisclosureState.agent.open = false;
    document.getElementById("disc-reasoning-modal")?.classList.add("hidden");
}

function _renderDisclosureReasoningModal() {
    const modal = _ensureDisclosureReasoningModal();
    const a = customDisclosureState.agent;
    const priorMeta = (customDisclosureState.catalog && customDisclosureState.catalog.prior_baseline) || {};
    const baselineInfoHtml = priorMeta.has_baseline
        ? `<div class="px-3 py-2 rounded-lg bg-indigo-50 border border-indigo-200 text-[11px] text-indigo-900 flex items-center justify-between gap-2">
               <span><strong>Active Step 7 Baseline:</strong> ${escapeHtml(priorMeta.prior_run_name || priorMeta.prior_run_id || "")}${priorMeta.prior_run_period ? ` (${escapeHtml(priorMeta.prior_run_period)})` : ""}</span>
               <span class="px-1.5 py-0.5 rounded bg-white border border-indigo-200 font-mono text-[10px]">Read-Only</span>
           </div>`
        : `<div class="px-3 py-2 rounded-lg bg-slate-100 border border-slate-200 text-[11px] text-slate-600">
               No prior Step 7 baseline detected yet — agent will reason strictly across current run statements, notes &amp; JEs.
           </div>`;

    const fmts = [
        ["auto", "Auto (Follow Prompt)"],
        ["bullets_2_3", "2–3 Crisp Bullets"],
        ["paragraph", "Single Paragraph"],
        ["single_sentence", "One Sentence"],
    ];

    let resultHtml = "";
    if (a.loading) {
        resultHtml = `<div class="p-6 text-center text-xs text-slate-500 border border-slate-200 rounded-xl bg-slate-50 animate-pulse">Analyzing financial statements, Step 7 baseline, notes &amp; journal entries...</div>`;
    } else if (a.error) {
        resultHtml = `<div class="p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">${escapeHtml(a.error)}</div>`;
    } else if (a.result) {
        const res = a.result;
        if (res.in_scope === false) {
            resultHtml = `<div class="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900">${escapeHtml(res.narrative || "Out of scope.")}</div>`;
        } else {
            const listHtml = (res.bullets && res.bullets.length)
                ? `<ul class="list-disc pl-5 space-y-1.5 text-xs text-slate-800">${res.bullets.map(b => `<li>${escapeHtml(b)}</li>`).join("")}</ul>`
                : `<p class="text-xs text-slate-800 leading-relaxed">${escapeHtml(res.narrative || "")}</p>`;
            const populateBtn = !customDisclosureState.isLocked && (res.suggested_blocks || []).length > 0
                ? `<button type="button" onclick="populateReasoningResultIntoNote()" class="h-8 px-3.5 rounded-lg bg-[#0D9488] hover:bg-teal-700 text-white text-xs font-semibold cursor-pointer btn-tactile">Populate into Active Note</button>`
                : "";
            resultHtml = `
                <div class="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-[10px] font-bold uppercase tracking-wider text-kpmg-navy">Verified Variance &amp; Reasoning Output</span>
                        <span class="text-[10px] font-mono text-slate-400">Read-Only &middot; Zero Mutations</span>
                    </div>
                    ${listHtml}
                    <div class="pt-2 border-t border-slate-200 flex justify-end gap-2">
                        ${populateBtn}
                    </div>
                </div>
            `;
        }
    }

    modal.innerHTML = `
        <div class="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-2xl overflow-hidden">
            <div class="px-5 py-3.5 glass-kpmg-drawer-header text-white flex items-center justify-between">
                <div>
                    <h3 class="font-bold text-sm">On-Demand Reasoning Agent (Step 7 Disclosures)</h3>
                    <p class="text-[11px] text-white/80">Real-time read-only comparison across Prior Baseline, Current Run, Notes &amp; Audit JEs.</p>
                </div>
                <button type="button" onclick="closeDisclosureReasoningModal()" class="text-white/80 hover:text-white text-lg font-bold cursor-pointer">&times;</button>
            </div>
            <div class="p-5 space-y-3.5 max-h-[75vh] overflow-y-auto">
                ${baselineInfoHtml}
                <div>
                    <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">What should the agent analyze or draft?</label>
                    <textarea id="disc-agent-prompt" rows="3"
                        oninput="customDisclosureState.agent.prompt = this.value"
                        placeholder="e.g. Why did Debt-to-Equity / this ratio move from 16% to 20%? Explain in 2-3 crisp bullets."
                        class="w-full p-2.5 rounded-lg border border-slate-300 text-xs text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue">${escapeHtml(a.prompt || "")}</textarea>
                    <div class="mt-1.5 flex flex-wrap gap-1.5">
                        <button type="button" onclick="customDisclosureState.agent.prompt = 'Explain why the key ratios/metrics in this note moved vs Prior Baseline in 2-3 crisp bullets.'; document.getElementById('disc-agent-prompt').value = customDisclosureState.agent.prompt;"
                            class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-[10px] text-slate-600 hover:text-kpmg-blue border border-slate-200 cursor-pointer">Variance Drivers (2-3 bullets)</button>
                        <button type="button" onclick="customDisclosureState.agent.prompt = 'Draft a concise 1-paragraph disclosure note explaining revenue and margin movement vs Prior Baseline.'; document.getElementById('disc-agent-prompt').value = customDisclosureState.agent.prompt;"
                            class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-[10px] text-slate-600 hover:text-kpmg-blue border border-slate-200 cursor-pointer">Draft Narrative Paragraph</button>
                    </div>
                </div>
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex flex-wrap items-center gap-1.5">
                        <span class="text-[10px] font-bold text-slate-500 uppercase mr-1">Format:</span>
                        ${fmts.map(([k, lbl]) => `
                            <button type="button" onclick="customDisclosureState.agent.responseFormat = '${k}'; _renderDisclosureReasoningModal();"
                                class="px-2.5 py-1 rounded text-[11px] font-semibold cursor-pointer ${a.responseFormat === k ? 'bg-kpmg-navy text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}">${lbl}</button>
                        `).join("")}
                    </div>
                    <button type="button" onclick="runDisclosureReasoningAgent()" ${a.loading ? "disabled" : ""}
                        class="h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold cursor-pointer btn-tactile disabled:opacity-50">
                        ${a.loading ? "Analyzing..." : "Analyze (Read-Only)"}
                    </button>
                </div>
                ${resultHtml}
            </div>
        </div>
    `;
}

async function runDisclosureReasoningAgent() {
    _syncActiveNoteFromDom();
    const activeNote = _discGetActiveNote();
    const a = customDisclosureState.agent;
    const promptVal = (document.getElementById("disc-agent-prompt")?.value || a.prompt || "").trim();
    if (!promptVal) {
        a.error = "Enter a question or instruction for the Reasoning Agent.";
        _renderDisclosureReasoningModal();
        return;
    }
    a.prompt = promptVal;
    a.loading = true;
    a.error = null;
    a.result = null;
    _renderDisclosureReasoningModal();

    try {
        const res = await fetch("/api/step7/custom-disclosures/analyze", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                prompt: promptVal,
                response_format: a.responseFormat || "auto",
                note_id: activeNote ? activeNote.note_id : null,
                note_draft: activeNote || null,
                target_context: a.targetContext || null,
            }),
        });
        const data = await res.json();
        a.loading = false;
        if (!res.ok || !data.success) {
            a.error = data.error || data.detail || "Reasoning Agent is currently unavailable.";
        } else {
            a.result = data;
        }
    } catch (err) {
        a.loading = false;
        a.error = err.message || "Network error contacting Reasoning Agent.";
    }
    _renderDisclosureReasoningModal();
}

async function populateReasoningResultIntoNote() {
    if (customDisclosureState.isLocked) return;
    const res = customDisclosureState.agent.result;
    const activeNote = _discGetActiveNote();
    if (!res || !activeNote || !Array.isArray(res.suggested_blocks) || !res.suggested_blocks.length) return;
    _syncActiveNoteFromDom();
    res.suggested_blocks.forEach(sb => {
        activeNote.blocks.push({
            block_id: _discUid("blk"),
            block_type: sb.block_type || "bullet",
            segments: sb.segments || [],
            rows: [],
        });
    });
    closeDisclosureReasoningModal();
    _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
    await saveActiveCustomDisclosure({ reRender: true });
    if (typeof showToast === "function") {
        showToast("Populated into Note", `Inserted ${res.suggested_blocks.length} reasoned block(s) into Note ${activeNote.note_number || ""}.`, "success");
    }
}

// ---------------------------------------------------------------------------
// Cross-Company Copy Modal
// ---------------------------------------------------------------------------

async function openCustomDisclosureCopyModal() {
    if (customDisclosureState.isLocked) return;
    let modal = document.getElementById("disc-copy-modal");
    if (!modal) {
        modal = document.createElement("div");
        modal.id = "disc-copy-modal";
        modal.className = "hidden fixed inset-0 z-[98] bg-slate-900/60 backdrop-blur-sm flex items-center justify-center p-4";
        document.body.appendChild(modal);
    }
    modal.innerHTML = `
        <div class="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-xl overflow-hidden">
            <div class="px-5 py-3.5 glass-kpmg-drawer-header text-white flex items-center justify-between">
                <h3 class="font-bold text-sm">Copy Disclosure Note From Another Company</h3>
                <button type="button" onclick="closeCustomDisclosureCopyModal()" class="text-white/80 hover:text-white text-lg font-bold cursor-pointer">&times;</button>
            </div>
            <div id="disc-copy-modal-body" class="p-5 max-h-[60vh] overflow-y-auto text-xs text-slate-600">
                Loading saved company disclosures...
            </div>
        </div>
    `;
    modal.classList.remove("hidden");

    try {
        const res = await fetch("/api/step7/custom-disclosures/catalog");
        const data = await res.json();
        const body = document.getElementById("disc-copy-modal-body");
        if (!body) return;
        const items = (data && data.catalog) || [];
        if (!items.length) {
            body.innerHTML = `<div class="p-6 text-center text-slate-400">No custom disclosure notes saved on other companies yet.</div>`;
            return;
        }
        body.innerHTML = `<div class="space-y-2">` + items.map(it => `
            <div class="p-3 rounded-xl border border-slate-200 bg-slate-50/70 flex items-center justify-between gap-3">
                <div class="min-w-0">
                    <div class="font-bold text-kpmg-navy truncate">Note ${escapeHtml(it.note_number || "?")} &mdash; ${escapeHtml(it.title_plain)}</div>
                    <div class="text-[11px] text-slate-500 mt-0.5">${escapeHtml(it.company_name)} (${escapeHtml(it.company_code)}) &bull; ${it.block_count} block(s)</div>
                </div>
                <button type="button" onclick="executeCopyCustomDisclosure('${escapeHtml(it.company_id)}', '${escapeHtml(it.note_id)}')"
                    class="h-7 px-3 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold cursor-pointer shrink-0">
                    Clone Note
                </button>
            </div>
        `).join("") + `</div>`;
    } catch (err) {
        console.error("Copy catalog error:", err);
    }
}

function closeCustomDisclosureCopyModal() {
    const modal = document.getElementById("disc-copy-modal");
    if (modal) modal.classList.add("hidden");
}

async function executeCopyCustomDisclosure(sourceCompanyId, sourceNoteId) {
    try {
        const res = await fetch("/api/step7/custom-disclosures/copy", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ source_company_id: sourceCompanyId, source_note_id: sourceNoteId }),
        });
        const data = await res.json();
        if (data && data.success) {
            closeCustomDisclosureCopyModal();
            customDisclosureState.notes = data.notes || [];
            customDisclosureState.catalog = data.catalog || customDisclosureState.catalog;
            if (data.copied_note?.note_id) {
                customDisclosureState.activeNoteId = data.copied_note.note_id;
            }
            _updateDisclosuresTabLabel();
            _renderCustomDisclosureWorkspace(document.getElementById("step7-disclosures-container"));
        }
    } catch (err) {
        console.error("Failed to clone disclosure note:", err);
    }
}

// Global click-outside cleanup for Disclosures dropdown, slash palette, and chip inspector
document.addEventListener("click", (ev) => {
    const wrap = document.getElementById("step7-disclosures-tab-wrap");
    if (customDisclosureState.dropdownOpen && wrap && !wrap.contains(ev.target)) {
        closeDisclosuresDropdown();
    }
    const pal = document.getElementById("disc-slash-palette");
    if (customDisclosureState.slash.open && pal && !pal.contains(ev.target) && !ev.target.closest(".disc-editable-area")) {
        closeSlashPalette();
    }
    const chipPop = document.getElementById("disc-chip-popover");
    if (customDisclosureState.inspector.open && chipPop && !chipPop.contains(ev.target) && !ev.target.closest(".disc-token-chip")) {
        closeTokenChipInspector();
    }
});

function exportCustomDisclosureXlsx(noteId, mode = "with_numbers") {
    if (!noteId) return;
    const exportMode = mode === "format_only" ? "format_only" : "with_numbers";
    window.location.href = `/api/step7/custom-disclosures/${encodeURIComponent(noteId)}/export-xlsx?mode=${encodeURIComponent(exportMode)}`;
}
