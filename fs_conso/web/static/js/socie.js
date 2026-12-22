/**
 * Step 7 Consolidated Statement of Changes in Equity (SOCIE) & Non-Blocking Multi-Rule Checks UI
 * Supports Part A (Equity Share Capital) & Part B (Other Equity) with:
 * - Synced 4-button Ghost Icon Rail (Ingestion & Format popover, Checks, Export .xlsx, Full-Screen Pop-Out)
 * - Hybrid Batch Multi-File & One-by-One Append Ingestion (Excel/CSV/PDF/Image + Quality Gate auto-reroute)
 * - Copy From Company & Company Profile Template Persistence
 * - Native Excel Keyboard Shortcuts, Multi-Cell Copy/Paste, Undo/Redo, AutoSum, & Point-and-Click Formulas
 * - Dynamic Cell Linking ("Flowing Numbers") & Non-Blocking Multi-Rule Checks with Red Highlighting
 */

const socieWorkspace = {
    contextMode: "RUN", // "RUN" | "COMPANY_PROFILE"
    companyId: null,
    containerId: "step7-socie-container",
    state: null,        // EquityChangesState
    bsItems: [],
    plItems: [],
    cfsItems: [],
    notesCatalog: [],
    entities: [],
    baselineRuns: [],
    workbooks: [],
    runDenomination: "units",
    isFinalized: false,
    isAuditLocked: false,
    isFormatPreview: false,
    includeNonSealedBaselines: false,
    hasCompanyTemplate: false,
    companyTemplateUpdatedAt: null,
    hasCachedUpload: { PART_A: false, PART_B: false },
    selectedCell: {
        PART_A: { r: 0, c: 0, end: { r: 0, c: 0 } },
        PART_B: { r: 0, c: 0, end: { r: 0, c: 0 } },
    },
    editingCell: null, // { partId, r, c, seed }
    fullscreenPartId: null, // null | "PART_A" | "PART_B"
    dirty: false,
    saving: false,
    // Modal working state
    ingestPartId: "PART_A",
    ingestPendingFiles: [],
    copyPartId: "PART_A",
    copyCatalog: [],
    linkPartId: "PART_A",
    linkCell: { r: 0, c: 0 },
    checksPartId: "PART_A",
};

function _socieGridId(partId) {
    return partId === "PART_A" ? "SOCIE_PART_A" : "SOCIE_PART_B";
}

function _socieColLetter(idx) {
    let n = idx + 1;
    let s = "";
    while (n > 0) {
        const rem = (n - 1) % 26;
        s = String.fromCharCode(65 + rem) + s;
        n = Math.floor((n - 1) / 26);
    }
    return s;
}

function _socieCellRef(r, c) {
    return `${_socieColLetter(c)}${r + 1}`;
}

function _parseSocieCellRef(ref) {
    const m = String(ref || "").trim().match(/^\$?([A-Za-z]{1,3})\$?(\d{1,5})$/);
    if (!m) return null;
    let c = 0;
    const colStr = m[1].toUpperCase();
    for (let i = 0; i < colStr.length; i++) {
        c = c * 26 + (colStr.charCodeAt(i) - 64);
    }
    return { r: parseInt(m[2], 10) - 1, c: c - 1 };
}

function _getSociePart(partId) {
    if (!socieWorkspace.state) return { part_id: partId, title: "", rows: [], merges: [], col_widths: [] };
    return partId === "PART_A" ? socieWorkspace.state.part_a : socieWorkspace.state.part_b;
}

function _isSocieLocked() {
    if (typeof window.hasPerm === "function") {
        if (socieWorkspace.contextMode === "RUN" && !window.hasPerm("pipeline.step_7.edit_statements")) return true;
        if (socieWorkspace.contextMode === "COMPANY" && !window.hasPerm("companies.formats")) return true;
    }
    return Boolean(socieWorkspace.isFinalized || socieWorkspace.isAuditLocked) && socieWorkspace.contextMode === "RUN";
}

function _socieFormatNumber(num) {
    if (num === null || num === undefined || Number.isNaN(Number(num))) return "0.00";
    if (typeof formatNum === "function") return formatNum(Number(num));
    return Number(num).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function _registerSocieGridAdapters() {
    if (typeof ExcelGridEngine === "undefined") return;
    ["PART_A", "PART_B"].forEach(partId => {
        const gid = _socieGridId(partId);
        ExcelGridEngine.registerGrid(gid, {
            getRows: () => (_getSociePart(partId).rows || []),
            setRows: (newRows) => {
                const p = _getSociePart(partId);
                p.rows = newRows;
                socieWorkspace.dirty = true;
            },
            getSelection: () => socieWorkspace.selectedCell[partId] || { r: 0, c: 0 },
            setSelection: (sel) => { socieWorkspace.selectedCell[partId] = sel; },
            getEditing: () => (socieWorkspace.editingCell && socieWorkspace.editingCell.partId === partId ? socieWorkspace.editingCell : null),
            setEditing: (ed) => { socieWorkspace.editingCell = ed ? { partId, ...ed } : null; },
            isReadOnly: () => _isSocieLocked(),
            getHostEl: () => {
                if (socieWorkspace.fullscreenPartId === partId) {
                    return document.getElementById("socie-fullscreen-grid-host");
                }
                return document.getElementById(`socie-grid-host-${partId}`);
            },
            applyCellRaw: (r, c, rawVal, opts) => _setSocieCellValue(partId, r, c, rawVal, { skipRepaint: true, ...(opts || {}) }),
            commitActiveEdit: () => {
                const ed = socieWorkspace.editingCell;
                if (!ed || ed.partId !== partId) return;
                const inp = document.getElementById(`socie-inline-editor-${partId}`);
                if (inp) _setSocieCellValue(partId, ed.r, ed.c, inp.value, { skipRepaint: true });
                socieWorkspace.editingCell = null;
            },
            onAfterBatchMutate: () => {
                saveSocieWorkspace(false);
            },
            onSelectionChange: () => {
                _renderActiveSocieViews();
            },
            applySelectionClasses: (rng, sel) => {
                _applySocieSelectionClassesInPlace(partId, rng, sel);
            },
            onRender: () => {
                _renderActiveSocieViews();
            },
        });
    });
}

function _applySocieSelectionClassesInPlace(partId, rng, sel) {
    const selectors = [
        `#socie-grid-scroll-${partId} table.socie-grid-table`,
        socieWorkspace.fullscreenPartId === partId ? `#socie-fullscreen-body table.socie-grid-table` : null,
    ].filter(Boolean);
    selectors.forEach(q => {
        const tbl = document.querySelector(q);
        if (!tbl) return;
        const colThs = tbl.querySelectorAll("thead th.socie-col-addr");
        colThs.forEach((th, idx) => {
            if (idx === 0) return;
            const c = idx - 1;
            const on = c >= rng.c1 && c <= rng.c2;
            th.classList.toggle("bg-blue-100", on);
            th.classList.toggle("text-kpmg-navy", on);
        });
        const rowTds = tbl.querySelectorAll("tbody tr > td.socie-row-addr");
        rowTds.forEach((td, rIdx) => {
            const on = rIdx >= rng.r1 && rIdx <= rng.r2;
            td.classList.toggle("bg-blue-100", on);
            td.classList.toggle("text-kpmg-navy", on);
            td.classList.toggle("font-bold", on);
        });
        tbl.querySelectorAll("tbody td[data-excel-r]").forEach(td => {
            const r = Number(td.dataset.excelR);
            const c = Number(td.dataset.excelC);
            const isSel = sel && sel.r === r && sel.c === c;
            const inRange = r >= rng.r1 && r <= rng.r2 && c >= rng.c1 && c <= rng.c2;
            td.classList.toggle("is-selected", isSel);
            td.classList.toggle("in-range", inRange);
        });
    });
}

function _renderActiveSocieViews() {
    _paintSocieWorkspace();
    if (socieWorkspace.fullscreenPartId) {
        _paintSocieFullscreenModal();
    }
}

function closeAllSociePopovers() {
    document.querySelectorAll("[data-socie-ingest-popover='true']").forEach(el => {
        el.classList.add("hidden");
    });
}

document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-socie-ingest-wrap='true']")) {
        closeAllSociePopovers();
    }
});

document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!socieWorkspace.fullscreenPartId) return;
    const subModalOpen = ["modal-socie-ingest", "modal-socie-copy", "modal-socie-link", "modal-socie-checks"]
        .some(id => {
            const el = document.getElementById(id);
            return el && !el.classList.contains("hidden");
        });
    if (subModalOpen || socieWorkspace.editingCell) return;
    const tag = e.target && e.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    const openPopover = Array.from(document.querySelectorAll("[data-socie-ingest-popover='true']"))
        .some(el => !el.classList.contains("hidden"));
    if (openPopover) {
        closeAllSociePopovers();
        return;
    }
    e.preventDefault();
    closeSocieFullscreen();
});

function toggleSocieIngestPopover(evt, partId, ctxKey) {
    if (evt) evt.stopPropagation();
    const popId = `socie-ingest-popover-${partId}-${ctxKey}`;
    const pop = document.getElementById(popId);
    const wasHidden = pop ? pop.classList.contains("hidden") : true;
    closeAllSociePopovers();
    if (pop && wasHidden) {
        pop.classList.remove("hidden");
    }
}

function _buildSocieToolbarSlotHtml() {
    return `
        <span id="socie-save-status" class="hidden inline-flex items-center space-x-1.5 px-2.5 py-0.5 rounded bg-blue-50 text-kpmg-blue text-[11px] font-medium border border-blue-200">
            <span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric"></span>
            <span>Saved</span>
        </span>
    `;
}

function _hydrateSocieFromPayload(data) {
    socieWorkspace.state = data.equity_changes || {
        part_a: { part_id: "PART_A", title: "A. Equity Share Capital", rows: [], merges: [], col_widths: [] },
        part_b: { part_id: "PART_B", title: "B. Other Equity", rows: [], merges: [], col_widths: [] },
        checks: [],
        check_results: [],
    };
    socieWorkspace.bsItems = data.bs_items || [];
    socieWorkspace.plItems = data.pl_items || [];
    socieWorkspace.cfsItems = data.cfs_items || [];
    socieWorkspace.notesCatalog = data.notes_catalog || [];
    socieWorkspace.entities = data.entities || [];
    socieWorkspace.baselineRuns = data.baseline_runs || [];
    socieWorkspace.workbooks = data.workbooks || [];
    socieWorkspace.runDenomination = data.run_denomination || "units";
    socieWorkspace.isFinalized = Boolean(data.is_finalized);
    socieWorkspace.isAuditLocked = Boolean(data.is_audit_locked);
    socieWorkspace.isFormatPreview = Boolean(data.is_format_preview);
    socieWorkspace.hasCompanyTemplate = Boolean(data.has_company_template);
    socieWorkspace.companyTemplateUpdatedAt = data.company_template_updated_at || null;
    socieWorkspace.hasCachedUpload = data.has_cached_upload || { PART_A: false, PART_B: false };
    socieWorkspace.dirty = false;

    _registerSocieGridAdapters();
}

async function renderStep7Socie(containerEl) {
    if (!containerEl) return;
    socieWorkspace.contextMode = "RUN";
    socieWorkspace.containerId = containerEl.id || "step7-socie-container";

    try {
        const res = await fetch("/api/step7/equity-changes");
        const data = await res.json();
        if (!res.ok || !data.success) {
            containerEl.innerHTML = `<div class="p-8 text-center text-rose-700 bg-rose-50 border border-rose-200 rounded-lg text-xs">${escapeHtml(data.detail || data.message || "Unable to load SOCIE workspace.")}</div>`;
            return;
        }
        _hydrateSocieFromPayload(data);
        _paintSocieWorkspace(containerEl);
    } catch (err) {
        containerEl.innerHTML = `<div class="p-8 text-center text-rose-700 bg-rose-50 border border-rose-200 rounded-lg text-xs">Failed to load Consolidated Statement of Changes in Equity: ${escapeHtml(err.message || String(err))}</div>`;
    }
}

function renderCompanySocieFormatTab(containerEl, companyPayload) {
    if (!containerEl || !companyPayload) return;
    socieWorkspace.contextMode = "COMPANY_PROFILE";
    socieWorkspace.companyId = companyPayload.company_id;
    socieWorkspace.containerId = containerEl.id || "company-stmt-formats-body";
    _hydrateSocieFromPayload({
        ...companyPayload,
        is_finalized: false,
        is_audit_locked: false,
        is_format_preview: true,
        baseline_runs: [],
        entities: [],
        workbooks: [],
        cfs_items: [],
        notes_catalog: Object.values(companyPayload.notes_status || {}),
        has_company_template: Boolean(companyPayload.has_socie_template),
        company_template_updated_at: companyPayload.socie_updated_at || null,
    });
    _paintSocieWorkspace(containerEl);
}

function _buildSocieHeaderBarsHtml() {
    const st = socieWorkspace.state || {};
    const results = st.check_results || [];
    const totalChecks = results.length;
    const failedChecks = results.filter(r => !r.passed).length;

    let checkSummaryHtml = "";
    if (totalChecks > 0) {
        if (failedChecks > 0) {
            checkSummaryHtml = `
                <span class="inline-flex items-center space-x-1.5 px-3 py-1 rounded-full bg-rose-100 text-rose-900 border border-rose-300 text-[11px] font-bold">
                    <span class="w-2 h-2 rounded-full bg-rose-600"></span>
                    <span>${failedChecks} of ${totalChecks} Check${totalChecks === 1 ? "" : "s"} Unfulfilled (Non-Blocking)</span>
                </span>
            `;
        } else {
            checkSummaryHtml = `
                <span class="inline-flex items-center space-x-1.5 px-3 py-1 rounded-full bg-teal-50 text-teal-900 border border-teal-200 text-[11px] font-bold">
                    <span class="w-2 h-2 rounded-full bg-[#0D9488]"></span>
                    <span>All ${totalChecks} Check${totalChecks === 1 ? "" : "s"} Satisfied</span>
                </span>
            `;
        }
    } else {
        checkSummaryHtml = `<span class="text-[11px] text-slate-500">No checks configured yet</span>`;
    }

    if (socieWorkspace.contextMode === "COMPANY_PROFILE") {
        return `
            <div class="mb-3 px-4 py-2.5 rounded-lg bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span class="text-slate-600">Configure reusable <strong class="text-kpmg-navy">Part A (Equity Share Capital)</strong>, <strong class="text-kpmg-navy">Part B (Other Equity)</strong>, cell links, and company checks. Saves automatically to Company Profile.</span>
                <div class="flex items-center space-x-2">
                    ${checkSummaryHtml}
                    <button type="button" onclick="saveSocieWorkspace(true)" class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition cursor-pointer btn-tactile">Save Company Format</button>
                </div>
            </div>
        `;
    }

    const selPriorId = st.prior_run_id || "";
    const showAll = Boolean(socieWorkspace.includeNonSealedBaselines);
    const filteredRuns = (socieWorkspace.baselineRuns || []).filter(r => r.is_audit_locked || showAll || r.run_id === selPriorId);
    const disAttr = _isSocieLocked() ? "disabled" : "";
    const optsHtml = filteredRuns.map(r => {
        const tag = r.is_audit_locked ? "[Audit Sealed]" : (r.is_finalized ? "[Finalized]" : "[Completed]");
        return `<option value="${escapeHtml(r.run_id)}" ${selPriorId === r.run_id ? "selected" : ""}>${escapeHtml(`${tag} ${r.run_name || r.run_id} (${r.run_date || ""})`)}</option>`;
    }).join("");

    return `
        <div class="mb-3 px-3.5 py-2.5 rounded-xl bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div class="flex flex-wrap items-center gap-2.5">
                <label for="socie-prior-baseline-select" class="text-[11px] font-bold text-kpmg-navy uppercase tracking-wide whitespace-nowrap">Prior Baseline Run:</label>
                <select id="socie-prior-baseline-select" ${disAttr} onchange="onSociePriorBaselineChange(this.value)"
                    class="h-7 px-2.5 rounded border border-slate-300 bg-white text-[11px] font-semibold text-kpmg-navy min-w-[240px] max-w-[380px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    <option value="">-- None (Current Period Only) --</option>
                    ${optsHtml}
                </select>
                <label class="inline-flex items-center space-x-1.5 text-[11px] text-slate-600 cursor-pointer select-none">
                    <input type="checkbox" ${showAll ? "checked" : ""} onchange="onSocieBaselineScopeToggle(this.checked)"
                        class="rounded border-slate-300 text-kpmg-blue focus:ring-kpmg-blue cursor-pointer">
                    <span>Include non-sealed runs</span>
                </label>
            </div>
            <div class="flex items-center space-x-2.5">
                ${checkSummaryHtml}
            </div>
        </div>
    `;
}

function _paintSocieWorkspace(containerEl) {
    if (!containerEl) containerEl = document.getElementById(socieWorkspace.containerId);
    if (!containerEl) return;

    const prevScroll = {};
    ["PART_A", "PART_B"].forEach(pid => {
        const h = document.getElementById(`socie-grid-host-${pid}`);
        if (h) prevScroll[pid] = { top: h.scrollTop, left: h.scrollLeft };
    });

    const html = `
        <div class="space-y-4 w-full">
            ${_buildSocieHeaderBarsHtml()}
            ${_renderSociePartCardHtml("PART_A")}
            ${_renderSociePartCardHtml("PART_B")}
        </div>
    `;
    containerEl.innerHTML = html;

    ["PART_A", "PART_B"].forEach(pid => {
        const h = document.getElementById(`socie-grid-host-${pid}`);
        if (h && prevScroll[pid]) {
            h.scrollTop = prevScroll[pid].top;
            h.scrollLeft = prevScroll[pid].left;
        }
    });
}

/**
 * Unified 4-button Ghost Icon Rail synced across Part A, Part B, and Full-Screen Pop-Out:
 * 1. Ingestion & Templates Ghost Icon (Popover: Ingest/Append File, Re-read with AI, Copy From Company)
 * 2. Checks Ghost Icon (count + red alert badge)
 * 3. Export .xlsx Ghost Icon
 * 4. Expand Full Screen / Exit Full Screen Ghost Icon
 */
function _buildSociePartHeaderActionsHtml(partId, opts = {}) {
    const isFullscreen = Boolean(opts.isFullscreen);
    const onDark = Boolean(opts.onDarkHeader);
    const ctxKey = isFullscreen ? "fs" : "card";
    const part = _getSociePart(partId);
    const rows = part.rows || [];
    const locked = _isSocieLocked();
    const disAttr = locked ? "disabled" : "";
    const st = socieWorkspace.state || {};
    const partChecks = (st.checks || []).filter(c => (c.part_id || "PART_A") === partId);
    const partResults = (st.check_results || []).filter(r => (r.part_id || "PART_A") === partId);
    const failedCount = partResults.filter(r => !r.passed).length;
    const cachedUploadAvailable = Boolean(socieWorkspace.hasCachedUpload && socieWorkspace.hasCachedUpload[partId]);

    const btnBase = onDark
        ? "w-8 h-8 rounded-lg text-white/85 hover:text-white hover:bg-white/15 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none disabled:opacity-40 disabled:cursor-not-allowed"
        : "w-8 h-8 rounded text-slate-500 hover:text-kpmg-navy hover:bg-slate-200/70 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none disabled:opacity-40 disabled:cursor-not-allowed";

    const checkBtnCls = failedCount > 0
        ? (onDark
            ? "w-8 h-8 rounded-lg text-rose-200 hover:text-white bg-rose-500/30 hover:bg-rose-500/45 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
            : "w-8 h-8 rounded text-rose-700 bg-rose-50 hover:bg-rose-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none")
        : btnBase;

    const checkDotHtml = failedCount > 0
        ? `<span class="absolute -top-0.5 -right-0.5 min-w-[15px] h-[15px] px-1 rounded-full bg-rose-600 text-white font-mono text-[9px] font-extrabold flex items-center justify-center ring-1 ring-white">${failedCount}</span>`
        : (partChecks.length > 0
            ? `<span class="absolute -top-0.5 -right-0.5 min-w-[15px] h-[15px] px-1 rounded-full bg-[#0D9488] text-white font-mono text-[9px] font-bold flex items-center justify-center ring-1 ring-white">${partChecks.length}</span>`
            : "");

    const exportHtml = (rows.length > 0 && socieWorkspace.contextMode === "RUN")
        ? `<a href="/api/step7/equity-changes/${partId}/export-xlsx"
               class="${btnBase}"
               title="Export ${partId === "PART_A" ? "Part A" : "Part B"} to Excel (.xlsx)">
               <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
               </svg>
           </a>`
        : `<button type="button" disabled class="${btnBase}" title="Add or ingest rows first to export .xlsx">
               <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
               </svg>
           </button>`;

    const expandOrExitHtml = isFullscreen
        ? `<button type="button" onclick="closeSocieFullscreen()"
               class="${btnBase}"
               title="Exit Full-Screen View (Esc)">
               <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 9L4 4m0 0v5m0-5h5m6 5l5-5m0 0v5m0-5h-5m-6 10l-5 5m0 0v-5m0 5h5m6-5l5 5m0 0v-5m0 5h-5" />
               </svg>
           </button>`
        : `<button type="button" onclick="openSocieFullscreen('${partId}')"
               class="${btnBase}"
               title="Pop Out Full-Screen View">
               <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 8V4m0 0h4M4 4l5 5m11-5h-4m4 0v4m0-4l-5 5M4 16v4m0 0h4m-4 0l5-5m11 5l-5-5m5 5v-4m0 4h-4" />
               </svg>
           </button>`;

    return `
        <div class="flex items-center space-x-1 shrink-0">
            <!-- 1. Ingestion & Templates Ghost Icon + Popover -->
            <div class="relative inline-flex items-center" data-socie-ingest-wrap="true">
                <button type="button" ${disAttr}
                    onclick="toggleSocieIngestPopover(event, '${partId}', '${ctxKey}')"
                    class="${btnBase}"
                    title="Ingestion &amp; Format Templates (Ingest/Append, Re-read with AI, Copy From Company)">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                    </svg>
                </button>
                <div id="socie-ingest-popover-${partId}-${ctxKey}" data-socie-ingest-popover="true"
                    class="hidden absolute right-0 top-full mt-1.5 w-60 popover-menu-spring py-1.5 z-[80] text-xs text-slate-800 select-none">
                    <div class="px-3 py-1.5 text-[10px] font-bold text-slate-400 uppercase tracking-wider">Ingestion &amp; Templates</div>
                    <div class="space-y-0.5 px-1">
                        <button type="button" ${disAttr} onclick="closeAllSociePopovers(); openSocieIngestModal('${partId}')"
                            class="w-full text-left px-2.5 py-2 rounded-lg flex items-center space-x-2 text-xs font-medium text-kpmg-navy hover:bg-blue-50 hover:text-kpmg-blue transition cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-kpmg-blue shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                            </svg>
                            <span>Ingest / Append File</span>
                        </button>
                        <button type="button" ${disAttr || (!cachedUploadAvailable ? "disabled" : "")}
                            onclick="closeAllSociePopovers(); rerunSocieIngestWithAiAgent('${partId}')"
                            class="w-full text-left px-2.5 py-2 rounded-lg flex items-center space-x-2 text-xs font-medium text-kpmg-navy hover:bg-blue-50 hover:text-kpmg-blue transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                            title="${cachedUploadAvailable ? "Re-read the last uploaded PDF/Image with Gemini Vision Agent" : "Ingest a file first to enable AI re-read"}">
                            <svg class="w-3.5 h-3.5 text-[#0091DA] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                            </svg>
                            <span>Re-read with AI Agent</span>
                        </button>
                        <button type="button" ${disAttr} onclick="closeAllSociePopovers(); openSocieCopyModal('${partId}')"
                            class="w-full text-left px-2.5 py-2 rounded-lg flex items-center space-x-2 text-xs font-medium text-slate-700 hover:bg-slate-100 hover:text-kpmg-navy transition cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-[#0D9488] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 7v8a2 2 0 002 2h6M8 7V5a2 2 0 012-2h4.586a1 1 0 01.707.293l4.414 4.414a1 1 0 01.293.707V15a2 2 0 01-2 2h-2M8 7H6a2 2 0 00-2 2v10a2 2 0 002 2h8a2 2 0 002-2v-2" />
                            </svg>
                            <span>Copy From Company</span>
                        </button>
                        ${socieWorkspace.contextMode === "RUN" ? `
                        <div class="my-1 border-t border-slate-100"></div>
                        <button type="button" ${disAttr || (!socieWorkspace.hasCompanyTemplate ? "disabled" : "")}
                            onclick="closeAllSociePopovers(); reloadSocieFromCompanyTemplate()"
                            class="w-full text-left px-2.5 py-2 rounded-lg flex items-center space-x-2 text-xs font-medium text-slate-700 hover:bg-slate-100 hover:text-kpmg-navy transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                            title="${socieWorkspace.hasCompanyTemplate ? "Reset Part A & Part B grids and checks from saved Company Profile template" : "No Company Profile SOCIE format saved yet"}">
                            <svg class="w-3.5 h-3.5 text-slate-500 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                            </svg>
                            <span>Reload Company Format</span>
                        </button>` : ""}
                    </div>
                </div>
            </div>

            <!-- 2. Checks Ghost Icon -->
            <button type="button" onclick="openSocieChecksModal('${partId}')"
                class="${checkBtnCls}"
                title="Reconciliation &amp; Validation Checks (${partChecks.length} configured${failedCount > 0 ? `, ${failedCount} unfulfilled` : ""})">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" />
                </svg>
                ${checkDotHtml}
            </button>

            <!-- 3. Export .xlsx Ghost Icon -->
            ${exportHtml}

            <!-- 4. Pop-Out Full-Screen Ghost Icon -->
            ${expandOrExitHtml}
        </div>
    `;
}

function _buildSocieProvenancePillHtml(part) {
    const rows = part.rows || [];
    if (!rows.length) return "";
    const method = part.extraction_method || "MANUAL";
    const srcType = part.source_type || "MANUAL";
    if (part.rerouted_to_agent) {
        const reasonsTxt = (part.quality_gate_reasons || []).join("; ") || "Complex PDF layout detected by Quality Gate";
        return `
            <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-blue-50 text-kpmg-blue border border-blue-200"
                title="Auto-rerouted from deterministic parser: ${escapeHtml(reasonsTxt)}">
                ${escapeHtml(srcType)} &bull; Auto-Rerouted to AI Vision
            </span>
        `;
    }
    const mLbl = method === "GEMINI_AI" ? "AI Vision Agent" : (method === "DETERMINISTIC" ? "Deterministic Code" : (srcType === "COPIED" ? "Copied" : "Manual Grid"));
    return `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-700 border border-slate-200">${escapeHtml(srcType)} &bull; ${escapeHtml(mLbl)}</span>`;
}

function _buildSocieEditorBodyHtml(partId, opts = {}) {
    const isFullscreen = Boolean(opts.isFullscreen);
    const part = _getSociePart(partId);
    const rows = part.rows || [];
    const merges = part.merges || [];
    const locked = _isSocieLocked();
    const disAttr = locked ? "disabled" : "";
    const partBadge = partId === "PART_A" ? "Part A" : "Part B";
    const partTitle = partId === "PART_A" ? "Equity Share Capital" : "Other Equity";

    const st = socieWorkspace.state || {};
    const partResults = (st.check_results || []).filter(r => (r.part_id || "PART_A") === partId);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const selRef = _socieCellRef(sel.r, sel.c);
    const selCellObj = (rows[sel.r] && rows[sel.r][sel.c]) ? rows[sel.r][sel.c] : null;
    const selFormulaVal = selCellObj
        ? (selCellObj.value !== null && selCellObj.value !== undefined ? String(selCellObj.value) : "")
        : "";
    const selEvalPreview = (selCellObj && selCellObj.computed_value !== null && selCellObj.computed_value !== undefined && String(selCellObj.value || "").startsWith("="))
        ? `= ${_socieFormatNumber(selCellObj.computed_value)}`
        : (selCellObj && selCellObj.link_error ? `Err: ${selCellObj.link_error}` : "");

    const gid = _socieGridId(partId);
    const ad = typeof ExcelGridEngine !== "undefined" ? {
        getRows: () => rows,
        getSelection: () => sel,
    } : null;
    const stats = (typeof ExcelGridEngine !== "undefined" && rows.length && ad)
        ? ExcelGridEngine.getRangeSelectionStats(ad)
        : { ref: selRef, isMulti: false, count: 0, numCount: 0, sum: 0 };

    if (rows.length === 0) {
        return `
            <div class="p-8 text-center bg-slate-50/50 border-t border-slate-200 space-y-3 ${isFullscreen ? 'flex-1 flex flex-col items-center justify-center' : ''}">
                <p class="text-xs text-slate-600">No schedule layout configured yet for <strong>${escapeHtml(partBadge)}: ${escapeHtml(partTitle)}</strong>.</p>
                <div class="flex flex-wrap items-center justify-center gap-2">
                    <button type="button" ${disAttr} onclick="openSocieIngestModal('${partId}')" class="h-8 px-3.5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition btn-tactile cursor-pointer disabled:opacity-50">
                        Ingest Excel / PDF / Image
                    </button>
                    <button type="button" ${disAttr} onclick="openSocieCopyModal('${partId}')" class="h-8 px-3.5 rounded-lg bg-white hover:bg-slate-50 text-kpmg-navy border border-slate-300 text-xs font-semibold transition btn-tactile cursor-pointer disabled:opacity-50">
                        Copy From Company
                    </button>
                    <button type="button" ${disAttr} onclick="createBlankSocieGrid('${partId}')" class="h-8 px-3.5 rounded-lg bg-white hover:bg-slate-50 text-slate-700 border border-slate-300 text-xs font-semibold transition btn-tactile cursor-pointer disabled:opacity-50">
                        Create Blank Excel Grid
                    </button>
                </div>
            </div>
        `;
    }

    const hostId = isFullscreen ? "socie-fullscreen-grid-host" : `socie-grid-host-${partId}`;
    const fxId = isFullscreen ? `socie-fx-input-${partId}-fs` : `socie-fx-input-${partId}`;
    const fxPrevId = isFullscreen ? `socie-fx-preview-${partId}-fs` : `socie-fx-preview-${partId}`;
    const canvasHeightCls = isFullscreen ? "flex-1 min-h-0" : "max-h-[420px]";

    return `
        <!-- Formula Bar -->
        <div class="excel-formula-bar border-t border-slate-200 flex-shrink-0">
            <span class="excel-cell-badge" title="Selected cell or range">${escapeHtml(stats.isMulti ? stats.ref : selRef)}</span>
            <span class="excel-fx-badge">fx</span>
            <input id="${fxId}" type="text" ${disAttr}
                data-excel-grid-id="${gid}"
                value="${escapeHtml(selFormulaVal)}"
                placeholder="Type directly in any cell, or enter =SUM(B4:B8), =CUR[PL:PAT] (click cells while typing =)"
                onfocus="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputFocus(event, '${gid}')"
                onkeydown="handleSocieFormulaKeydown(event, '${partId}')"
                oninput="handleSocieFormulaInput('${partId}', this.value, '${fxPrevId}'); if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputChange(event, '${gid}')"
                onblur="handleSocieFormulaBlur('${partId}')"
                class="flex-1 h-7 px-2.5 rounded-md border border-slate-200 bg-white font-mono text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:outline-none disabled:opacity-60">
            <span id="${fxPrevId}" class="text-[11px] font-mono ${selCellObj && selCellObj.link_error ? 'text-rose-600' : 'text-slate-500'} px-2 truncate max-w-[200px]">${escapeHtml(selEvalPreview)}</span>
            <button type="button" ${disAttr} onclick="openSocieLinkModal('${partId}')"
                class="h-7 px-2.5 rounded-md bg-blue-50 hover:bg-blue-100 border border-blue-200 text-kpmg-blue text-[11px] font-semibold transition cursor-pointer shrink-0 disabled:opacity-50"
                title="Bind selected cell ${escapeHtml(selRef)} to BS, P&amp;L, Prior Baseline, Note, or Workbook">
                Flow / Link Cell
            </button>
        </div>

        <!-- Grid Controls + Excel Formula Shortcuts -->
        <div class="px-3 py-1.5 bg-slate-50 border-t border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 text-[11px] flex-shrink-0">
            <div class="flex flex-wrap items-center gap-1">
                <button type="button" ${disAttr} onclick="socieGridAddRow('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">+ Row</button>
                <button type="button" ${disAttr} onclick="socieGridAddCol('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">+ Col</button>
                <button type="button" ${disAttr} onclick="socieGridDelRow('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-rose-50 border border-slate-200 text-slate-600 hover:text-rose-700 font-medium cursor-pointer disabled:opacity-50">- Row</button>
                <button type="button" ${disAttr} onclick="socieGridDelCol('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-rose-50 border border-slate-200 text-slate-600 hover:text-rose-700 font-medium cursor-pointer disabled:opacity-50">- Col</button>
                <button type="button" ${disAttr} onclick="socieGridToggleRowStyle('${partId}', 'header')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">Header</button>
                <button type="button" ${disAttr} onclick="socieGridToggleRowStyle('${partId}', 'total')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">Total</button>
                <button type="button" ${disAttr} onclick="socieGridMergePrompt('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50" title="Merge or unmerge selected range">Merge</button>
                <div class="h-4 w-px bg-slate-300 mx-0.5"></div>
                <button type="button" ${disAttr} onclick="ExcelGridEngine.autoSum('${gid}')" class="h-6 px-2 rounded bg-blue-50 hover:bg-blue-100 border border-blue-200 text-kpmg-blue font-bold cursor-pointer disabled:opacity-50" title="Insert =SUM() of contiguous cells above/left (Alt+=)">&Sigma; AutoSum</button>
                <button type="button" ${disAttr} onclick="ExcelGridEngine.insertFormulaSnippet('${gid}', '=SUM(')" class="h-6 px-1.5 rounded bg-white hover:bg-slate-100 border border-slate-200 font-mono text-[10px] text-slate-700 cursor-pointer disabled:opacity-50" title="Start =SUM( and click/drag cells">=SUM</button>
                <button type="button" ${disAttr} onclick="ExcelGridEngine.undo('${gid}')" class="h-6 px-1.5 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-600 cursor-pointer disabled:opacity-50" title="Undo (Ctrl+Z)">&#8630;</button>
                <button type="button" ${disAttr} onclick="ExcelGridEngine.redo('${gid}')" class="h-6 px-1.5 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-600 cursor-pointer disabled:opacity-50" title="Redo (Ctrl+Y)">&#8631;</button>
            </div>
            <div class="flex items-center space-x-2.5 text-[10px] text-slate-500">
                ${stats.numCount > 1 ? `<span class="font-mono font-semibold text-kpmg-navy bg-blue-50 px-1.5 py-0.5 rounded border border-blue-200">Count: ${stats.numCount} &bull; Sum: ${_socieFormatNumber(stats.sum)}</span>` : ""}
                <span class="hidden lg:inline text-slate-400">Type directly &bull; Arrows / Tab / Enter &bull; Ctrl+C/V/Z/B &bull; Click cells during =</span>
                <span class="inline-flex items-center space-x-1"><span class="w-2 h-2 rounded-full bg-[#0091DA]"></span><span>Linked</span></span>
                <span class="inline-flex items-center space-x-1"><span class="w-2 h-2 rounded-full bg-[#DC2626]"></span><span>Check Fail</span></span>
            </div>
        </div>

        <!-- Spreadsheet Canvas (Keyboard Focusable Host) -->
        <div id="${hostId}" tabindex="0"
            onkeydown="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleGridKeyDown(event, '${gid}')"
            onpaste="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handlePasteEvent(event, '${gid}')"
            class="excel-grid-host overflow-auto ${canvasHeightCls} bg-white">
            ${_renderSocieGridTableHtml(partId, rows, merges, partResults)}
        </div>
    `;
}

function _renderSociePartCardHtml(partId) {
    const part = _getSociePart(partId);
    const partBadge = partId === "PART_A" ? "Part A" : "Part B";
    const partTitle = partId === "PART_A" ? "Equity Share Capital" : "Other Equity";
    const st = socieWorkspace.state || {};
    const partChecks = (st.checks || []).filter(c => (c.part_id || "PART_A") === partId);
    const partResults = (st.check_results || []).filter(r => (r.part_id || "PART_A") === partId);

    const checksLedgerHtml = _renderSocieChecksLedgerHtml(partId, partChecks, partResults);

    return `
        <div class="bg-white rounded-xl border border-kpmg-border shadow-2xs overflow-hidden">
            <div class="px-4 py-2.5 bg-slate-50/90 flex items-center justify-between gap-2">
                <div class="flex items-center space-x-2.5 min-w-0">
                    <span class="px-2 py-0.5 rounded bg-kpmg-navy text-white font-mono text-[10px] font-bold shrink-0">${escapeHtml(partBadge)}</span>
                    <h4 class="font-bold text-xs sm:text-sm text-kpmg-navy truncate">${escapeHtml(partTitle)}</h4>
                    ${_buildSocieProvenancePillHtml(part)}
                </div>
                ${_buildSociePartHeaderActionsHtml(partId, { isFullscreen: false, onDarkHeader: false })}
            </div>
            ${_buildSocieEditorBodyHtml(partId, { isFullscreen: false })}
            ${checksLedgerHtml}
        </div>
    `;
}

function openSocieFullscreen(partId) {
    socieWorkspace.fullscreenPartId = partId;
    const modal = document.getElementById("modal-socie-fullscreen");
    if (modal) modal.classList.remove("hidden");
    _paintSocieFullscreenModal();
}

function closeSocieFullscreen() {
    socieWorkspace.fullscreenPartId = null;
    const modal = document.getElementById("modal-socie-fullscreen");
    if (modal) modal.classList.add("hidden");
    _paintSocieWorkspace();
}

function _paintSocieFullscreenModal() {
    const partId = socieWorkspace.fullscreenPartId;
    const card = document.getElementById("socie-fullscreen-card");
    if (!partId || !card) return;
    const prevFsHost = document.getElementById("socie-fullscreen-grid-host");
    const prevTop = prevFsHost ? prevFsHost.scrollTop : 0;
    const prevLeft = prevFsHost ? prevFsHost.scrollLeft : 0;
    const part = _getSociePart(partId);
    const partBadge = partId === "PART_A" ? "Part A" : "Part B";
    const partTitle = partId === "PART_A" ? "Equity Share Capital" : "Other Equity";
    const st = socieWorkspace.state || {};
    const partChecks = (st.checks || []).filter(c => (c.part_id || "PART_A") === partId);
    const partResults = (st.check_results || []).filter(r => (r.part_id || "PART_A") === partId);

    card.innerHTML = `
        <div class="px-5 py-3 glass-kpmg-drawer-header text-white flex items-center justify-between gap-3 flex-shrink-0">
            <div class="flex items-center space-x-2.5 min-w-0">
                <span class="px-2.5 py-0.5 rounded bg-white/15 border border-white/25 font-mono text-[11px] font-bold text-[#ACEAFF] shrink-0">${escapeHtml(partBadge)}</span>
                <h3 class="font-bold text-sm sm:text-base text-white truncate">${escapeHtml(partTitle)} &mdash; Full-Screen Sheet</h3>
                <span class="hidden sm:inline-block">${_buildSocieProvenancePillHtml(part)}</span>
            </div>
            <div class="flex items-center space-x-2 shrink-0">
                ${_buildSociePartHeaderActionsHtml(partId, { isFullscreen: true, onDarkHeader: true })}
            </div>
        </div>
        <div class="flex-1 min-h-0 flex flex-col overflow-hidden bg-white">
            ${_buildSocieEditorBodyHtml(partId, { isFullscreen: true })}
        </div>
        ${partChecks.length > 0 ? `<div class="max-h-[160px] overflow-y-auto flex-shrink-0">${_renderSocieChecksLedgerHtml(partId, partChecks, partResults)}</div>` : ""}
    `;
    const nextFsHost = document.getElementById("socie-fullscreen-grid-host");
    if (nextFsHost) {
        nextFsHost.scrollTop = prevTop;
        nextFsHost.scrollLeft = prevLeft;
    }
}

function _renderSocieGridTableHtml(partId, rows, merges, partResults) {
    const numCols = Math.max(...rows.map(r => r.length), 1);
    const gid = _socieGridId(partId);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const editing = socieWorkspace.editingCell;

    const ad = { getSelection: () => sel };
    const rng = (typeof ExcelGridEngine !== "undefined")
        ? ExcelGridEngine.getNormalizedRange(ad)
        : { r1: sel.r, c1: sel.c, r2: sel.r, c2: sel.c };

    const skipCells = new Set();
    const spanMap = {};
    (merges || []).forEach(m => {
        const sr = Number(m.start_row), sc = Number(m.start_col);
        const er = Number(m.end_row), ec = Number(m.end_col);
        if (er < sr || ec < sc) return;
        spanMap[`${sr},${sc}`] = { rowspan: er - sr + 1, colspan: ec - sc + 1 };
        for (let rr = sr; rr <= er; rr++) {
            for (let cc = sc; cc <= ec; cc++) {
                if (rr !== sr || cc !== sc) skipCells.add(`${rr},${cc}`);
            }
        }
    });

    const checksByRef = {};
    (partResults || []).forEach(res => {
        const key = String(res.target_cell_ref || "").trim().toUpperCase();
        if (!key) return;
        if (!checksByRef[key]) checksByRef[key] = [];
        checksByRef[key].push(res);
    });

    let colHeadersHtml = `<th class="socie-col-addr w-[36px] min-w-[36px]"></th>`;
    for (let c = 0; c < numCols; c++) {
        const inAxis = c >= rng.c1 && c <= rng.c2;
        colHeadersHtml += `<th class="socie-col-addr min-w-[125px] ${inAxis ? 'bg-blue-100 text-kpmg-navy' : ''}">${_socieColLetter(c)}</th>`;
    }

    const bodyRowsHtml = rows.map((row, rIdx) => {
        const inRowAxis = rIdx >= rng.r1 && rIdx <= rng.r2;
        let cellsHtml = `<td class="socie-row-addr ${inRowAxis ? 'bg-blue-100 text-kpmg-navy font-bold' : ''}">${rIdx + 1}</td>`;
        for (let cIdx = 0; cIdx < numCols; cIdx++) {
            if (skipCells.has(`${rIdx},${cIdx}`)) continue;
            const cell = row[cIdx] || { value: null, data_type: "blank" };
            const span = spanMap[`${rIdx},${cIdx}`];
            const spanAttrs = span
                ? `${span.rowspan > 1 ? `rowspan="${span.rowspan}"` : ""} ${span.colspan > 1 ? `colspan="${span.colspan}"` : ""}`
                : "";

            const ref = _socieCellRef(rIdx, cIdx);
            const cellChecks = checksByRef[ref] || [];
            const failedChecks = cellChecks.filter(ch => !ch.passed);
            const hasFail = failedChecks.length > 0;
            const hasPassOnly = cellChecks.length > 0 && failedChecks.length === 0;
            const isLinked = Boolean(cell.link) || (typeof cell.value === "string" && /(CUR|PREV|NOTE|NONTB|PART_A|PART_B)\s*[\[!]/i.test(cell.value));
            const isSel = sel.r === rIdx && sel.c === cIdx;
            const inRange = rIdx >= rng.r1 && rIdx <= rng.r2 && cIdx >= rng.c1 && cIdx <= rng.c2;
            const isEditing = editing && editing.partId === partId && editing.r === rIdx && editing.c === cIdx;

            const classes = ["socie-cell"];
            if (cell.is_header) classes.push("is-header");
            else if (cell.is_total) classes.push("is-total");
            if (cell.bold && !cell.is_header && !cell.is_total) classes.push("font-bold");
            if (isSel) classes.push("is-selected");
            if (inRange) classes.push("in-range");
            if (isLinked) classes.push("socie-cell-linked");
            if (hasFail) classes.push("socie-cell-check-fail");
            else if (hasPassOnly) classes.push("socie-cell-check-pass");

            const alignCls = cell.align === "right" ? "text-right font-mono" : (cell.align === "center" ? "text-center" : "text-left");
            classes.push(alignCls);

            let displayText = "";
            if (cell.link_error) {
                displayText = `#ERR`;
            } else if (cell.data_type === "formula" || (typeof cell.value === "string" && cell.value.trim().startsWith("=")) || cell.link) {
                displayText = (cell.computed_value !== null && cell.computed_value !== undefined)
                    ? _socieFormatNumber(cell.computed_value)
                    : (cell.value || "—");
            } else if (cell.data_type === "number" && cell.value !== null && cell.value !== undefined && cell.value !== "") {
                displayText = _socieFormatNumber(cell.value);
            } else if (cell.value !== null && cell.value !== undefined) {
                displayText = String(cell.value);
            }

            const tooltipParts = [];
            if (cell.value && String(cell.value).startsWith("=")) tooltipParts.push(`Formula: ${cell.value}`);
            if (cell.link_error) tooltipParts.push(`Link Error: ${cell.link_error}`);
            failedChecks.forEach(fc => tooltipParts.push(`FAIL [${fc.label}]: ${fc.message}`));
            const titleAttr = tooltipParts.length ? `title="${escapeHtml(tooltipParts.join(" | "))}"` : "";

            const failBadgeHtml = hasFail
                ? `<button type="button" onclick="event.stopPropagation(); openSocieChecksModal('${partId}', '${ref}')" class="socie-check-badge-btn" title="${escapeHtml(failedChecks.map(f => f.label + ': ' + f.message).join('\n'))}">! ${failedChecks.length}</button>`
                : "";

            const editVal = (editing && editing.seed !== null && editing.seed !== undefined)
                ? editing.seed
                : (cell.value !== null && cell.value !== undefined ? String(cell.value) : "");

            const innerHtml = isEditing
                ? `<input id="socie-inline-editor-${partId}" data-excel-inline="true" data-excel-grid-id="${gid}" type="text" value="${escapeHtml(editVal)}"
                        onfocus="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputFocus(event, '${gid}')"
                        oninput="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputChange(event, '${gid}')"
                        onkeydown="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputKeyDown(event, '${gid}', ${rIdx}, ${cIdx})"
                        onblur="commitSocieInlineEdit('${partId}', ${rIdx}, ${cIdx}, this.value)"
                        class="w-full h-6 px-1.5 rounded border border-kpmg-electric bg-white text-slate-900 font-mono text-xs focus:outline-none">`
                : `${failBadgeHtml}<span class="block truncate">${escapeHtml(displayText)}</span>`;

            cellsHtml += `
                <td ${spanAttrs} ${titleAttr}
                    data-excel-r="${rIdx}" data-excel-c="${cIdx}"
                    onmousedown="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleCellMouseDown(event, '${gid}', ${rIdx}, ${cIdx})"
                    onmouseenter="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleCellMouseEnter(event, '${gid}', ${rIdx}, ${cIdx})"
                    ondblclick="startSocieInlineEdit('${partId}', ${rIdx}, ${cIdx})"
                    class="${classes.join(" ")}">
                    ${innerHtml}
                </td>
            `;
        }
        return `<tr>${cellsHtml}</tr>`;
    }).join("");

    return `
        <table class="socie-grid-table">
            <thead><tr>${colHeadersHtml}</tr></thead>
            <tbody>${bodyRowsHtml}</tbody>
        </table>
    `;
}

function _renderSocieChecksLedgerHtml(partId, partChecks, partResults) {
    if (!partChecks || partChecks.length === 0) return "";
    const resMap = {};
    (partResults || []).forEach(r => { resMap[r.check_id] = r; });

    const rowsHtml = partChecks.map(chk => {
        const res = resMap[chk.check_id];
        const passed = res ? Boolean(res.passed) : false;
        const statusLbl = res ? res.status : "PENDING";
        const rowCls = res && !passed ? "bg-rose-50/90 text-rose-900" : "bg-white text-slate-700";
        const badgeCls = !res
            ? "bg-slate-100 text-slate-600"
            : (passed ? "bg-teal-50 text-teal-800 border border-teal-200" : "bg-rose-600 text-white");

        const refDesc = chk.reference_type === "CONSTANT"
            ? String(chk.constant_value ?? 0)
            : (chk.reference_type === "SOCIE_CELL"
                ? `${chk.reference_part_id || partId}!${chk.reference_cell_ref || ""}`
                : (chk.reference_formula || `${chk.reference_type}:${chk.reference_tag || ""}`));

        return `
            <tr class="${rowCls} border-t border-slate-100 text-[11px]">
                <td class="py-1.5 px-3 font-mono font-bold text-center">${escapeHtml(chk.target_cell_ref)}</td>
                <td class="py-1.5 px-3 font-medium">${escapeHtml(chk.label || "Check")}</td>
                <td class="py-1.5 px-3 font-mono text-[10px]">${escapeHtml(chk.operator)} ${escapeHtml(refDesc)}</td>
                <td class="py-1.5 px-3 text-right font-mono">${res && res.actual_value !== null ? _socieFormatNumber(res.actual_value) : "—"}</td>
                <td class="py-1.5 px-3 text-right font-mono">${res && res.expected_value !== null ? _socieFormatNumber(res.expected_value) : "—"}</td>
                <td class="py-1.5 px-3 text-right font-mono font-bold ${res && !passed ? 'text-rose-700' : ''}">${res && res.variance !== null ? _socieFormatNumber(res.variance) : "—"}</td>
                <td class="py-1.5 px-3 text-center">
                    <span class="px-2 py-0.5 rounded font-mono text-[10px] font-bold ${badgeCls}">${escapeHtml(statusLbl)}</span>
                </td>
            </tr>
        `;
    }).join("");

    return `
        <div class="border-t border-slate-200 bg-slate-50/60">
            <div class="px-4 py-1.5 flex items-center justify-between text-[11px] font-bold text-kpmg-navy border-b border-slate-200/70">
                <span>Checks Ledger (${partChecks.length})</span>
                <button type="button" onclick="openSocieChecksModal('${partId}')" class="text-kpmg-blue hover:underline font-semibold cursor-pointer">Manage Checks &rarr;</button>
            </div>
            <div class="overflow-x-auto">
                <table class="w-full text-left border-collapse">
                    <thead>
                        <tr class="text-[10px] uppercase tracking-wider text-slate-500 bg-slate-100/70">
                            <th class="py-1 px-3 text-center w-16">Cell</th>
                            <th class="py-1 px-3">Check Description</th>
                            <th class="py-1 px-3">Criteria</th>
                            <th class="py-1 px-3 text-right">Actual</th>
                            <th class="py-1 px-3 text-right">Expected</th>
                            <th class="py-1 px-3 text-right">Variance</th>
                            <th class="py-1 px-3 text-center w-20">Status</th>
                        </tr>
                    </thead>
                    <tbody>${rowsHtml}</tbody>
                </table>
            </div>
        </div>
    `;
}

// --- Grid Selection & Editing ---

function selectSocieCell(partId, r, c) {
    socieWorkspace.selectedCell[partId] = { r, c, end: { r, c } };
    if (socieWorkspace.editingCell && (socieWorkspace.editingCell.partId !== partId || socieWorkspace.editingCell.r !== r || socieWorkspace.editingCell.c !== c)) {
        socieWorkspace.editingCell = null;
    }
    _renderActiveSocieViews();
}

function startSocieInlineEdit(partId, r, c) {
    if (_isSocieLocked()) return;
    if (typeof ExcelGridEngine !== "undefined") {
        ExcelGridEngine.startEditWithSeed(_socieGridId(partId), r, c, null);
        return;
    }
    socieWorkspace.selectedCell[partId] = { r, c, end: { r, c } };
    socieWorkspace.editingCell = { partId, r, c, seed: null };
    _renderActiveSocieViews();
    setTimeout(() => {
        const inp = document.getElementById(`socie-inline-editor-${partId}`);
        if (inp) {
            inp.focus();
            inp.select();
        }
    }, 0);
}

function commitSocieInlineEdit(partId, r, c, rawVal) {
    if (!socieWorkspace.editingCell) return;
    if (typeof ExcelGridEngine !== "undefined") {
        ExcelGridEngine.clearFormulaSession();
        ExcelGridEngine.pushUndo(_socieGridId(partId));
    }
    socieWorkspace.editingCell = null;
    _setSocieCellValue(partId, r, c, rawVal);
    saveSocieWorkspace(false);
}

function handleSocieFormulaKeydown(e, partId) {
    if (e.key === "Enter") {
        e.preventDefault();
        if (typeof ExcelGridEngine !== "undefined") {
            ExcelGridEngine.clearFormulaSession();
            ExcelGridEngine.pushUndo(_socieGridId(partId));
        }
        const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
        _setSocieCellValue(partId, sel.r, sel.c, e.target.value);
        saveSocieWorkspace(false);
    } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (typeof ExcelGridEngine !== "undefined") {
            ExcelGridEngine.clearFormulaSession();
            ExcelGridEngine.focusGridHost(_socieGridId(partId));
        }
    }
}

function handleSocieFormulaInput(partId, val, prevElId) {
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    _setSocieCellValue(partId, sel.r, sel.c, val, { skipRepaint: true });
    const prevEl = document.getElementById(prevElId || `socie-fx-preview-${partId}`);
    if (prevEl && String(val || "").trim().startsWith("=")) {
        prevEl.textContent = "Press Enter or Tab to evaluate";
    }
}

function handleSocieFormulaBlur(partId) {
    if (!socieWorkspace.dirty || _isSocieLocked()) return;
    if (typeof ExcelGridEngine !== "undefined" && typeof ExcelGridEngine.isInFormulaEditMode === "function") {
        if (ExcelGridEngine.isInFormulaEditMode(_socieGridId(partId))) return;
    }
    saveSocieWorkspace(false);
}

function _setSocieCellValue(partId, r, c, rawVal, opts = {}) {
    const part = _getSociePart(partId);
    if (!part.rows[r] || !part.rows[r][c]) return;
    const cell = part.rows[r][c];
    const s = String(rawVal ?? "").trim();

    if (s === "") {
        cell.value = null;
        cell.computed_value = null;
        cell.data_type = "blank";
        cell.link = null;
        cell.link_error = null;
    } else if (s.startsWith("=")) {
        cell.value = s;
        cell.data_type = "formula";
        cell.align = "right";
        if (cell.link && !s.includes("CUR[") && !s.includes("PREV[") && !s.includes("NOTE[") && !s.includes("NONTB[")) {
            cell.link = null;
        }
    } else {
        const cleaned = s.replace(/,/g, "");
        const num = Number(cleaned);
        if (!cell.is_header && cleaned !== "" && !Number.isNaN(num) && !/^(19|20)\d{2}$/.test(cleaned)) {
            cell.value = num;
            cell.computed_value = num;
            cell.data_type = "number";
            cell.align = "right";
        } else {
            cell.value = s;
            cell.computed_value = null;
            cell.data_type = "text";
        }
        cell.link = null;
        cell.link_error = null;
    }
    socieWorkspace.dirty = true;
    if (!opts.skipRepaint) _renderActiveSocieViews();
}

function createBlankSocieGrid(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const rows = [];
    const numRows = 8, numCols = 5;
    for (let r = 0; r < numRows; r++) {
        const row = [];
        for (let c = 0; c < numCols; c++) {
            const isHdr = r === 0;
            const isTot = r === numRows - 1;
            let val = null;
            if (isHdr) val = c === 0 ? "Particulars" : `Column ${c}`;
            else if (isTot && c === 0) val = "Balance at the end of the reporting period";
            else if (r === 1 && c === 0) val = "Balance at the beginning of the reporting period";
            row.push({
                value: val,
                computed_value: null,
                data_type: val ? "text" : "blank",
                is_header: isHdr,
                is_total: isTot,
                bold: isHdr || isTot,
                align: isHdr ? "center" : "left",
            });
        }
        rows.push(row);
    }
    part.rows = rows;
    part.merges = [];
    part.col_widths = [240, 140, 140, 140, 140];
    part.source_type = "MANUAL";
    part.extraction_method = "MANUAL";
    socieWorkspace.selectedCell[partId] = { r: 0, c: 0, end: { r: 0, c: 0 } };
    _renderActiveSocieViews();
    saveSocieWorkspace(false);
}

function socieGridAddRow(partId) {
    if (_isSocieLocked()) return;
    if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
    const part = _getSociePart(partId);
    const cols = Math.max(...(part.rows || []).map(r => r.length), 5);
    const newRow = Array.from({ length: cols }, () => ({ value: null, data_type: "blank", is_header: false, is_total: false, bold: false, align: "left" }));
    part.rows.push(newRow);
    _renderActiveSocieViews();
    saveSocieWorkspace(false);
}

function socieGridAddCol(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    if (!part.rows.length) return createBlankSocieGrid(partId);
    if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
    part.rows.forEach((r, idx) => {
        r.push({ value: idx === 0 ? `Col ${r.length}` : null, data_type: idx === 0 ? "text" : "blank", is_header: idx === 0, is_total: r.some(c => c.is_total), bold: idx === 0, align: idx === 0 ? "center" : "right" });
    });
    _renderActiveSocieViews();
    saveSocieWorkspace(false);
}

function socieGridDelRow(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    if (part.rows.length <= 1) return;
    if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
    const sel = socieWorkspace.selectedCell[partId] || { r: part.rows.length - 1, c: 0 };
    part.rows.splice(sel.r, 1);
    const nr = Math.max(0, Math.min(sel.r, part.rows.length - 1));
    socieWorkspace.selectedCell[partId] = { r: nr, c: sel.c, end: { r: nr, c: sel.c } };
    _renderActiveSocieViews();
    saveSocieWorkspace(false);
}

function socieGridDelCol(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const cols = Math.max(...part.rows.map(r => r.length), 0);
    if (cols <= 2) return;
    if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: cols - 1 };
    part.rows.forEach(r => { if (sel.c < r.length) r.splice(sel.c, 1); });
    const nc = Math.max(0, Math.min(sel.c, cols - 2));
    socieWorkspace.selectedCell[partId] = { r: sel.r, c: nc, end: { r: sel.r, c: nc } };
    _renderActiveSocieViews();
    saveSocieWorkspace(false);
}

function socieGridToggleRowStyle(partId, kind) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const row = part.rows[sel.r];
    if (!row) return;
    if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
    const flag = kind === "header" ? "is_header" : "is_total";
    const nextVal = !row.some(c => c[flag]);
    row.forEach(c => {
        c[flag] = nextVal;
        c.bold = nextVal || c.is_header || c.is_total;
    });
    _renderActiveSocieViews();
    saveSocieWorkspace(false);
}

function socieGridMergePrompt(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const rng = (typeof ExcelGridEngine !== "undefined")
        ? ExcelGridEngine.getNormalizedRange({ getSelection: () => sel })
        : { r1: sel.r, c1: sel.c, r2: sel.r, c2: sel.c };

    const existingIdx = (part.merges || []).findIndex(m => rng.r1 >= m.start_row && rng.r1 <= m.end_row && rng.c1 >= m.start_col && rng.c1 <= m.end_col);
    if (existingIdx >= 0) {
        part.merges.splice(existingIdx, 1);
        _renderActiveSocieViews();
        saveSocieWorkspace(false);
        return;
    }

    if (rng.r2 > rng.r1 || rng.c2 > rng.c1) {
        part.merges = part.merges || [];
        part.merges.push({ start_row: rng.r1, start_col: rng.c1, end_row: rng.r2, end_col: rng.c2 });
        _renderActiveSocieViews();
        saveSocieWorkspace(false);
        return;
    }

    const curRef = _socieCellRef(sel.r, sel.c);
    const endRef = window.prompt(`Merge from ${curRef} to end cell (e.g. D1):`, curRef);
    if (!endRef) return;
    const parsed = _parseSocieCellRef(endRef);
    if (!parsed) return;
    const sr = Math.min(sel.r, parsed.r), sc = Math.min(sel.c, parsed.c);
    const er = Math.max(sel.r, parsed.r), ec = Math.max(sel.c, parsed.c);
    if (er > sr || ec > sc) {
        part.merges = part.merges || [];
        part.merges.push({ start_row: sr, start_col: sc, end_row: er, end_col: ec });
        _renderActiveSocieViews();
        saveSocieWorkspace(false);
    }
}

// --- Persistence & Prior Baseline ---

async function saveSocieWorkspace(showToastMsg = false) {
    if (_isSocieLocked() || !socieWorkspace.state) return;
    const st = socieWorkspace.state;
    const url = socieWorkspace.contextMode === "COMPANY_PROFILE"
        ? `/api/companies/${encodeURIComponent(socieWorkspace.companyId)}/statement-formats/equity-changes`
        : "/api/step7/equity-changes";

    const statusBadge = document.getElementById("socie-save-status");
    if (statusBadge) {
        statusBadge.classList.remove("hidden");
        statusBadge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric animate-pulse"></span><span>Saving...</span>`;
    }

    try {
        const res = await fetch(url, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                part_a: st.part_a,
                part_b: st.part_b,
                prior_run_id: (st.prior_run_id ? st.prior_run_id : "__NONE__"),
                checks: st.checks || [],
                save_as_company_template: true,
            }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.detail || data.message || "Failed to save SOCIE.");
        }
        if (socieWorkspace.contextMode === "COMPANY_PROFILE") {
            if (typeof companyStmtFormatsState !== "undefined") companyStmtFormatsState.data = data;
            renderCompanySocieFormatTab(document.getElementById(socieWorkspace.containerId), data);
            if (socieWorkspace.fullscreenPartId) _paintSocieFullscreenModal();
        } else {
            _hydrateSocieFromPayload(data);
            _renderActiveSocieViews();
        }
        if (statusBadge) {
            statusBadge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-[#0D9488]"></span><span>Saved</span>`;
        }
        if (showToastMsg && typeof showToast === "function") {
            showToast("SOCIE Saved", "Evaluated grids, cell links, and checks.", "success");
        }
    } catch (err) {
        if (statusBadge) statusBadge.classList.add("hidden");
        if (typeof showToast === "function") showToast("Save Failed", err.message || String(err), "error");
    }
}

function onSociePriorBaselineChange(priorRunId) {
    if (!socieWorkspace.state) return;
    socieWorkspace.state.prior_run_id = priorRunId || null;
    if (typeof syncStep7BaselineIndicatorFromLocal === "function") {
        const meta = (socieWorkspace.baselineRuns || []).find(r => r.run_id === priorRunId) || null;
        syncStep7BaselineIndicatorFromLocal(priorRunId || null, meta);
    }
    saveSocieWorkspace(false);
}

function onSocieBaselineScopeToggle(checked) {
    socieWorkspace.includeNonSealedBaselines = Boolean(checked);
    _renderActiveSocieViews();
}

async function reloadSocieFromCompanyTemplate() {
    if (_isSocieLocked()) return;
    try {
        const res = await fetch("/api/step7/equity-changes/template/reload", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to reload template.");
        _hydrateSocieFromPayload(data);
        _renderActiveSocieViews();
        if (typeof showToast === "function") {
            showToast("Format Reloaded", "Loaded saved Company Profile SOCIE format and checks.", "info");
        }
    } catch (err) {
        if (typeof showToast === "function") showToast("Reload Failed", err.message || String(err), "error");
    }
}

// --- Hybrid Batch Multi-File & Append Ingestion ---

function _initSocieIngestDropzone() {
    const dz = document.getElementById("socie-ingest-dropzone");
    if (!dz || dz.dataset.multiDzInit) return;
    dz.dataset.multiDzInit = "true";
    ["dragenter", "dragover"].forEach(ev => {
        dz.addEventListener(ev, e => {
            e.preventDefault();
            e.stopPropagation();
            dz.classList.add("dragover");
        });
    });
    ["dragleave", "drop"].forEach(ev => {
        dz.addEventListener(ev, e => {
            e.preventDefault();
            e.stopPropagation();
            dz.classList.remove("dragover");
        });
    });
    dz.addEventListener("drop", e => {
        const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
        if (files.length > 0) {
            socieWorkspace.ingestPendingFiles = files;
            _updateSocieIngestFileLabel();
        }
    });
}

function _updateSocieIngestFileLabel() {
    const files = socieWorkspace.ingestPendingFiles || [];
    const lbl = document.getElementById("socie-ingest-file-label");
    if (!lbl) return;
    if (!files.length) {
        lbl.textContent = "Drop 1 or multiple Excel, CSV, PDF, or Image pages here";
        return;
    }
    if (files.length === 1) {
        lbl.textContent = `${files[0].name} (${Math.max(1, Math.round(files[0].size / 1024))} KB)`;
    } else {
        const names = files.map(f => f.name).join(", ");
        lbl.textContent = `${files.length} pages selected: ${names}`;
    }
}

function openSocieIngestModal(partId) {
    if (_isSocieLocked()) return;
    socieWorkspace.ingestPartId = partId;
    socieWorkspace.ingestPendingFiles = [];
    const part = _getSociePart(partId);
    const hasExisting = Boolean(part.rows && part.rows.length > 0);

    const titleEl = document.getElementById("socie-ingest-title");
    if (titleEl) {
        titleEl.textContent = `Ingest ${partId === "PART_A" ? "Part A: Equity Share Capital" : "Part B: Other Equity"}`;
    }
    const actionWrap = document.getElementById("socie-ingest-action-wrap");
    if (actionWrap) {
        actionWrap.classList.toggle("hidden", !hasExisting);
        const replaceRadio = document.querySelector('input[name="socie-ingest-action"][value="replace"]');
        if (replaceRadio && !hasExisting) replaceRadio.checked = true;
    }
    _updateSocieIngestFileLabel();
    const inp = document.getElementById("socie-ingest-file-input");
    if (inp) inp.value = "";
    const statusEl = document.getElementById("socie-ingest-status");
    if (statusEl) { statusEl.classList.add("hidden"); statusEl.innerHTML = ""; }
    const sheetRow = document.getElementById("socie-ingest-sheet-row");
    if (sheetRow) sheetRow.classList.add("hidden");
    const modal = document.getElementById("modal-socie-ingest");
    if (modal) modal.classList.remove("hidden");
    _initSocieIngestDropzone();
}

function closeSocieIngestModal() {
    const modal = document.getElementById("modal-socie-ingest");
    if (modal) modal.classList.add("hidden");
}

function handleSocieIngestFileSelected(input) {
    const files = Array.from((input && input.files) || []);
    if (!files.length) return;
    socieWorkspace.ingestPendingFiles = files;
    _updateSocieIngestFileLabel();
}

async function submitSocieIngest(opts = {}) {
    const partId = opts.partId || socieWorkspace.ingestPartId || "PART_A";
    const useCached = Boolean(opts.useCachedFile);
    const forceAi = Boolean(opts.forceAiAgent);
    const files = socieWorkspace.ingestPendingFiles || [];

    if (!useCached && files.length === 0) {
        const stEl = document.getElementById("socie-ingest-status");
        if (stEl) {
            stEl.className = "p-3 rounded-lg text-xs bg-rose-50 border border-rose-200 text-rose-800";
            stEl.textContent = "Please select one or more Excel, CSV, PDF, or Image files first.";
            stEl.classList.remove("hidden");
        }
        return;
    }

    const modeRadio = document.querySelector('input[name="socie-ingest-mode"]:checked');
    const mode = modeRadio ? modeRadio.value : "keep_numbers";
    const actionRadio = document.querySelector('input[name="socie-ingest-action"]:checked');
    const ingestAction = (!useCached && actionRadio) ? actionRadio.value : "replace";
    const sheetSel = document.getElementById("socie-ingest-sheet-select");
    const sheetRow = document.getElementById("socie-ingest-sheet-row");
    const sheetName = (sheetSel && sheetRow && !sheetRow.classList.contains("hidden")) ? sheetSel.value : "";

    const btn = document.getElementById("btn-run-socie-ingest");
    if (btn && !useCached) {
        btn.disabled = true;
        btn.textContent = ingestAction === "append" ? "Appending & Stitching..." : "Processing (Quality Gate / Agent)...";
    }

    const fd = new FormData();
    if (!useCached) {
        files.forEach(f => fd.append("files", f));
    }
    fd.append("mode", mode);
    fd.append("ingest_action", ingestAction);
    if (sheetName) fd.append("sheet_name", sheetName);
    if (forceAi) fd.append("force_ai_agent", "true");
    if (useCached) fd.append("use_cached_file", "true");

    try {
        const res = await fetch(`/api/step7/equity-changes/${encodeURIComponent(partId)}/ingest`, {
            method: "POST",
            body: fd,
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.detail || "Failed to ingest file.");
        }

        if (Array.isArray(data.available_sheets) && data.available_sheets.length > 1 && sheetSel && sheetRow && !useCached) {
            sheetSel.innerHTML = data.available_sheets.map(s => `<option value="${escapeHtml(s)}" ${s === data.selected_sheet ? "selected" : ""}>${escapeHtml(s)}</option>`).join("");
            sheetRow.classList.remove("hidden");
        }

        _hydrateSocieFromPayload(data);
        if (socieWorkspace.contextMode === "COMPANY_PROFILE") {
            await saveSocieWorkspace(false);
        } else {
            _renderActiveSocieViews();
        }
        closeSocieIngestModal();
    } catch (err) {
        const stEl = document.getElementById("socie-ingest-status");
        if (stEl && !useCached) {
            stEl.className = "p-3 rounded-lg text-xs bg-rose-50 border border-rose-200 text-rose-800";
            stEl.textContent = err.message || String(err);
            stEl.classList.remove("hidden");
        } else if (typeof showToast === "function") {
            showToast("Ingestion Error", err.message || String(err), "error");
        }
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = "Ingest & Build Table";
        }
    }
}

function rerunSocieIngestWithAiAgent(partId) {
    submitSocieIngest({ partId, useCachedFile: true, forceAiAgent: true });
}

// --- Copy From Another Company ---

async function openSocieCopyModal(partId) {
    if (_isSocieLocked()) return;
    socieWorkspace.copyPartId = partId;
    const titleEl = document.getElementById("socie-copy-title");
    if (titleEl) {
        titleEl.textContent = `Copy Format into ${partId === "PART_A" ? "Part A: Equity Share Capital" : "Part B: Other Equity"}`;
    }
    const modal = document.getElementById("modal-socie-copy");
    if (modal) modal.classList.remove("hidden");

    const listEl = document.getElementById("socie-copy-catalog-list");
    if (listEl) listEl.innerHTML = `<div class="p-6 text-center text-xs text-slate-500">Loading saved company SOCIE templates...</div>`;

    try {
        const res = await fetch("/api/step7/equity-changes/catalog");
        const data = await res.json();
        socieWorkspace.copyCatalog = data.catalog || [];
        renderSocieCopyCatalog();
    } catch (err) {
        if (listEl) listEl.innerHTML = `<div class="p-4 text-xs text-rose-700 bg-rose-50 rounded-lg">${escapeHtml(err.message || String(err))}</div>`;
    }
}

function closeSocieCopyModal() {
    const modal = document.getElementById("modal-socie-copy");
    if (modal) modal.classList.add("hidden");
}

function renderSocieCopyCatalog() {
    const listEl = document.getElementById("socie-copy-catalog-list");
    if (!listEl) return;
    const q = (document.getElementById("socie-copy-search")?.value || "").trim().toLowerCase();
    const filtered = (socieWorkspace.copyCatalog || []).filter(it => {
        if (!q) return true;
        return `${it.company_code} ${it.company_name} ${it.part_id} ${it.title}`.toLowerCase().includes(q);
    });
    if (!filtered.length) {
        listEl.innerHTML = `<div class="p-6 text-center text-xs text-slate-500 bg-white rounded-xl border border-slate-200">No saved SOCIE formats found in other companies yet.</div>`;
        return;
    }
    listEl.innerHTML = filtered.map(it => `
        <div class="p-3 rounded-xl bg-white border border-slate-200 flex items-center justify-between gap-3 hover:border-kpmg-electric transition">
            <div class="min-w-0">
                <div class="flex items-center space-x-2">
                    <span class="px-2 py-0.5 rounded bg-kpmg-navy text-white font-mono text-[10px] font-bold">${escapeHtml(it.company_code)}</span>
                    <span class="font-bold text-xs text-kpmg-navy truncate">${escapeHtml(it.company_name)} &mdash; ${escapeHtml(it.title)}</span>
                </div>
                <div class="text-[11px] text-slate-500 mt-1 font-mono">${it.row_count} rows &times; ${it.col_count} cols &bull; ${it.check_count || 0} checks &bull; ${escapeHtml(it.extraction_method)}</div>
            </div>
            <button type="button" onclick="applySocieCopyFromCompany('${escapeHtml(it.company_id)}', '${escapeHtml(it.part_id)}')"
                class="h-8 px-3.5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition cursor-pointer shrink-0">
                Use Format
            </button>
        </div>
    `).join("");
}

async function applySocieCopyFromCompany(sourceCompanyId, sourcePartId) {
    const includeValues = Boolean(document.getElementById("chk-socie-copy-values")?.checked);
    try {
        const res = await fetch(`/api/step7/equity-changes/${encodeURIComponent(socieWorkspace.copyPartId)}/copy-from-company`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                source_company_id: sourceCompanyId,
                source_part_id: sourcePartId,
                include_values: includeValues,
            }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Failed to copy SOCIE format.");
        _hydrateSocieFromPayload(data);
        _renderActiveSocieViews();
        if (typeof showToast === "function") {
            showToast("Format Reloaded", "Loaded saved Company Profile SOCIE format and checks.", "info");
        }
        closeSocieCopyModal();
    } catch (err) {
        if (typeof showToast === "function") showToast("Copy Failed", err.message || String(err), "error");
    }
}

// --- Dynamic Cell Source Linker ("Flowing Numbers") ---

function openSocieLinkModal(partId) {
    if (_isSocieLocked()) return;
    socieWorkspace.linkPartId = partId;
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    socieWorkspace.linkCell = { r: sel.r, c: sel.c };
    const part = _getSociePart(partId);
    const cell = (part.rows[sel.r] && part.rows[sel.r][sel.c]) ? part.rows[sel.r][sel.c] : {};
    const existing = cell.link || {};

    document.getElementById("socie-link-cell-badge").textContent = `${partId === "PART_A" ? "Part A" : "Part B"} ! ${_socieCellRef(sel.r, sel.c)}`;
    document.getElementById("socie-link-source-type").value = existing.source_type || "BS";
    document.getElementById("socie-link-period-mode").value = existing.period_comparison || "CURRENT";
    document.getElementById("socie-link-note-cell").value = existing.cell_formula || "E10";
    document.getElementById("socie-link-wb-cell").value = existing.cell_formula || "B12";
    document.getElementById("socie-link-target-part").value = existing.target_part_id || (partId === "PART_A" ? "PART_B" : "PART_A");
    document.getElementById("socie-link-part-cell").value = existing.cell_formula || "E8";
    document.getElementById("socie-link-custom-formula").value = existing.period_formula || (String(cell.value || "").startsWith("=") ? cell.value : "");

    const entSel = document.getElementById("socie-link-entity");
    if (entSel) {
        entSel.innerHTML = `<option value="">Consolidated Net</option>` +
            (socieWorkspace.entities || []).map(ec => `<option value="${escapeHtml(ec)}">${escapeHtml(ec)} (Net)</option>`).join("");
        entSel.value = existing.entity_code || "";
    }

    const noteSel = document.getElementById("socie-link-note-tag");
    if (noteSel) {
        noteSel.innerHTML = (socieWorkspace.notesCatalog || []).map(n =>
            `<option value="${escapeHtml(n.line_item_tag)}">Note ${escapeHtml(n.note_number || "")} — ${escapeHtml(n.line_item_title || n.line_item_tag)}</option>`
        ).join("");
        if (existing.schedule_tag) noteSel.value = existing.schedule_tag;
    }

    const wbSel = document.getElementById("socie-link-wb-id");
    if (wbSel) {
        wbSel.innerHTML = (socieWorkspace.workbooks || []).length
            ? socieWorkspace.workbooks.map(wb => `<option value="${escapeHtml(wb.workbook_id)}">${escapeHtml(wb.filename)}</option>`).join("")
            : `<option value="">-- No Non-TB Workbooks Uploaded in Cash Flow --</option>`;
        if (existing.non_tb_workbook_id) wbSel.value = existing.non_tb_workbook_id;
    }
    onSocieLinkWorkbookChange(existing.non_tb_sheet);
    onSocieLinkFieldChange(existing.statement_tag);

    document.getElementById("modal-socie-link")?.classList.remove("hidden");
}

function closeSocieLinkModal() {
    document.getElementById("modal-socie-link")?.classList.add("hidden");
}

function onSocieLinkWorkbookChange(preselectSheet) {
    const wbId = document.getElementById("socie-link-wb-id")?.value;
    const shSel = document.getElementById("socie-link-wb-sheet");
    if (!shSel) return;
    const wb = (socieWorkspace.workbooks || []).find(w => w.workbook_id === wbId);
    const sheets = wb ? (wb.sheet_names || []) : [];
    shSel.innerHTML = sheets.map(s => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
    if (preselectSheet && sheets.includes(preselectSheet)) shSel.value = preselectSheet;
}

function _buildSocieLinkObjectFromModal() {
    const st = document.getElementById("socie-link-source-type").value;
    if (st === "BS" || st === "PL" || st === "CFS") {
        return {
            source_type: st,
            statement_tag: document.getElementById("socie-link-stmt-tag").value,
            entity_code: st === "CFS" ? null : (document.getElementById("socie-link-entity").value || null),
            period_comparison: document.getElementById("socie-link-period-mode").value,
        };
    }
    if (st === "NOTE") {
        return {
            source_type: "NOTE",
            schedule_tag: document.getElementById("socie-link-note-tag").value,
            cell_formula: document.getElementById("socie-link-note-cell").value.trim(),
        };
    }
    if (st === "NON_TB") {
        return {
            source_type: "NON_TB",
            non_tb_workbook_id: document.getElementById("socie-link-wb-id").value,
            non_tb_sheet: document.getElementById("socie-link-wb-sheet").value,
            cell_formula: document.getElementById("socie-link-wb-cell").value.trim(),
        };
    }
    if (st === "SOCIE_PART") {
        return {
            source_type: "SOCIE_PART",
            target_part_id: document.getElementById("socie-link-target-part").value,
            cell_formula: document.getElementById("socie-link-part-cell").value.trim().toUpperCase(),
        };
    }
    return {
        source_type: "PERIOD_FORMULA",
        period_formula: document.getElementById("socie-link-custom-formula").value.trim(),
    };
}

function _buildPreviewExprFromLink(link) {
    if (link.source_type === "PERIOD_FORMULA") return link.period_formula || "";
    if (link.source_type === "BS" || link.source_type === "PL" || link.source_type === "CFS") {
        if (!link.statement_tag) return "";
        const ent = link.entity_code ? `@${link.entity_code}` : "";
        const inner = `${link.source_type}:${link.statement_tag}${ent}`;
        if (link.period_comparison === "PRIOR_ONLY") return `=PREV[${inner}]`;
        if (link.period_comparison === "CURRENT_MINUS_PRIOR") return `=CUR[${inner}] - PREV[${inner}]`;
        if (link.period_comparison === "PRIOR_MINUS_CURRENT") return `=PREV[${inner}] - CUR[${inner}]`;
        return `=CUR[${inner}]`;
    }
    if (link.source_type === "NOTE") return link.schedule_tag && link.cell_formula ? `=NOTE[${link.schedule_tag}!${link.cell_formula}]` : "";
    if (link.source_type === "NON_TB") return link.non_tb_workbook_id && link.cell_formula ? `=NONTB[${link.non_tb_workbook_id}!'${link.non_tb_sheet || "Sheet1"}'!${link.cell_formula}]` : "";
    if (link.source_type === "SOCIE_PART") return link.cell_formula ? `=${link.target_part_id}!${link.cell_formula}` : "";
    return "";
}

async function onSocieLinkFieldChange(preselectTag) {
    const st = document.getElementById("socie-link-source-type").value;
    document.getElementById("socie-link-stmt-fields").classList.toggle("hidden", !(st === "BS" || st === "PL" || st === "CFS"));
    document.getElementById("socie-link-entity-wrap").classList.toggle("hidden", st === "CFS");
    document.getElementById("socie-link-note-fields").classList.toggle("hidden", st !== "NOTE");
    document.getElementById("socie-link-nontb-fields").classList.toggle("hidden", st !== "NON_TB");
    document.getElementById("socie-link-part-fields").classList.toggle("hidden", st !== "SOCIE_PART");
    document.getElementById("socie-link-formula-fields").classList.toggle("hidden", st !== "PERIOD_FORMULA");

    if (st === "BS" || st === "PL" || st === "CFS") {
        const tagSel = document.getElementById("socie-link-stmt-tag");
        const curVal = typeof preselectTag === "string" ? preselectTag : tagSel.value;
        const items = st === "BS" ? socieWorkspace.bsItems : (st === "PL" ? socieWorkspace.plItems : socieWorkspace.cfsItems);
        tagSel.innerHTML = items.map(it =>
            `<option value="${escapeHtml(it.tag)}">${it.note ? `Note ${escapeHtml(it.note)} — ` : ""}${escapeHtml(it.title)}</option>`
        ).join("");
        if (curVal && items.some(i => i.tag === curVal)) tagSel.value = curVal;
    }

    const link = _buildSocieLinkObjectFromModal();
    const expr = _buildPreviewExprFromLink(link);
    document.getElementById("socie-link-formula-preview").textContent = expr || "—";
    const valPrev = document.getElementById("socie-link-value-preview");
    if (!expr) { valPrev.textContent = "—"; return; }

    try {
        const res = await fetch("/api/step7/equity-changes/evaluate-expression", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                formula: expr,
                active_part: socieWorkspace.linkPartId,
                prior_run_id: socieWorkspace.state?.prior_run_id || null,
                part_a: socieWorkspace.state?.part_a,
                part_b: socieWorkspace.state?.part_b,
            }),
        });
        const d = await res.json();
        valPrev.textContent = d.success ? _socieFormatNumber(d.value) : (d.error || "Pending");
        valPrev.className = `font-mono text-xs font-bold mt-0.5 ${d.success ? "text-kpmg-blue" : "text-amber-700"}`;
    } catch (_) {
        valPrev.textContent = "—";
    }
}

function applySocieCellLink() {
    const partId = socieWorkspace.linkPartId;
    const { r, c } = socieWorkspace.linkCell;
    const part = _getSociePart(partId);
    if (!part.rows[r] || !part.rows[r][c]) return;
    if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
    const link = _buildSocieLinkObjectFromModal();
    const expr = _buildPreviewExprFromLink(link);
    if (!expr) return;
    const cell = part.rows[r][c];
    cell.link = link;
    cell.value = expr;
    cell.data_type = "formula";
    cell.align = "right";
    closeSocieLinkModal();
    saveSocieWorkspace(false);
}

function clearSocieCellLink() {
    const partId = socieWorkspace.linkPartId;
    const { r, c } = socieWorkspace.linkCell;
    const part = _getSociePart(partId);
    if (part.rows[r] && part.rows[r][c]) {
        if (typeof ExcelGridEngine !== "undefined") ExcelGridEngine.pushUndo(_socieGridId(partId));
        part.rows[r][c].link = null;
        part.rows[r][c].link_error = null;
        part.rows[r][c].value = null;
        part.rows[r][c].computed_value = null;
        part.rows[r][c].data_type = "blank";
    }
    closeSocieLinkModal();
    saveSocieWorkspace(false);
}

// --- Non-Blocking Multi-Rule Checks Manager ---

function openSocieChecksModal(partId, targetCellRefOverride) {
    socieWorkspace.checksPartId = partId;
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const defaultRef = targetCellRefOverride || _socieCellRef(sel.r, sel.c);
    document.getElementById("socie-checks-scope-lbl").textContent = partId === "PART_A" ? "Part A: Equity Share Capital" : "Part B: Other Equity";
    document.getElementById("socie-chk-cell").value = defaultRef;
    document.getElementById("socie-chk-label").value = "";
    document.getElementById("socie-chk-operator").value = "==";
    document.getElementById("socie-chk-ref-type").value = "BS";
    document.getElementById("socie-chk-tolerance").value = "0.05";
    onSocieCheckRefTypeChange();
    _renderSocieChecksModalList();
    document.getElementById("modal-socie-checks")?.classList.remove("hidden");
}

function closeSocieChecksModal() {
    document.getElementById("modal-socie-checks")?.classList.add("hidden");
}

function onSocieCheckRefTypeChange() {
    const rtype = document.getElementById("socie-chk-ref-type").value;
    const tagSel = document.getElementById("socie-chk-ref-tag");
    const inp = document.getElementById("socie-chk-ref-input");
    const socieWrap = document.getElementById("socie-chk-ref-socie-wrap");

    tagSel.classList.add("hidden");
    inp.classList.add("hidden");
    socieWrap.classList.add("hidden");

    if (rtype === "BS" || rtype === "PL" || rtype === "CFS") {
        const items = rtype === "BS" ? socieWorkspace.bsItems : (rtype === "PL" ? socieWorkspace.plItems : socieWorkspace.cfsItems);
        tagSel.innerHTML = items.map(it =>
            `<option value="${escapeHtml(it.tag)}">${it.note ? `Note ${escapeHtml(it.note)} — ` : ""}${escapeHtml(it.title)}</option>`
        ).join("");
        tagSel.classList.remove("hidden");
    } else if (rtype === "SOCIE_CELL") {
        socieWrap.classList.remove("hidden");
    } else {
        inp.value = "";
        inp.placeholder = rtype === "CONSTANT" ? "e.g. 0" : "e.g. =CUR[BS:OTHER_EQUITY] - PREV[BS:OTHER_EQUITY]";
        inp.classList.remove("hidden");
    }
}

function addSocieCheckRule() {
    if (_isSocieLocked() || !socieWorkspace.state) return;
    const partId = socieWorkspace.checksPartId;
    const cellRef = (document.getElementById("socie-chk-cell").value || "").trim().toUpperCase();
    if (!_parseSocieCellRef(cellRef)) {
        alert("Enter a valid cell reference like E8.");
        return;
    }
    const label = (document.getElementById("socie-chk-label").value || "").trim();
    const operator = document.getElementById("socie-chk-operator").value;
    const rtype = document.getElementById("socie-chk-ref-type").value;
    const tol = parseFloat(document.getElementById("socie-chk-tolerance").value || "0.05") || 0.05;
    const persist = Boolean(document.getElementById("socie-chk-persist").checked);

    const rule = {
        check_id: `chk_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        statement: "SOCIE",
        part_id: partId,
        target_cell_ref: cellRef,
        target_label: cellRef,
        label: label || `${cellRef} ${operator} ${rtype}`,
        operator,
        reference_type: rtype,
        tolerance: tol,
        persist_to_company: persist,
    };

    if (rtype === "BS" || rtype === "PL" || rtype === "CFS") {
        rule.reference_tag = document.getElementById("socie-chk-ref-tag").value;
    } else if (rtype === "SOCIE_CELL") {
        rule.reference_part_id = document.getElementById("socie-chk-ref-part").value;
        rule.reference_cell_ref = (document.getElementById("socie-chk-ref-cell").value || "").trim().toUpperCase();
    } else if (rtype === "CONSTANT") {
        rule.constant_value = parseFloat(document.getElementById("socie-chk-ref-input").value || "0") || 0.0;
    } else {
        rule.reference_formula = document.getElementById("socie-chk-ref-input").value.trim();
    }

    socieWorkspace.state.checks = socieWorkspace.state.checks || [];
    socieWorkspace.state.checks.push(rule);
    document.getElementById("socie-chk-label").value = "";
    saveSocieWorkspace(false).then(() => _renderSocieChecksModalList());
}

function deleteSocieCheckRule(checkId) {
    if (_isSocieLocked() || !socieWorkspace.state) return;
    socieWorkspace.state.checks = (socieWorkspace.state.checks || []).filter(c => c.check_id !== checkId);
    saveSocieWorkspace(false).then(() => _renderSocieChecksModalList());
}

function _renderSocieChecksModalList() {
    const listEl = document.getElementById("socie-checks-modal-list");
    const sumEl = document.getElementById("socie-checks-modal-summary");
    if (!listEl || !socieWorkspace.state) return;
    const partId = socieWorkspace.checksPartId;
    const checks = (socieWorkspace.state.checks || []).filter(c => (c.part_id || "PART_A") === partId);
    const resMap = {};
    (socieWorkspace.state.check_results || []).forEach(r => { resMap[r.check_id] = r; });

    const failCnt = checks.filter(c => resMap[c.check_id] && !resMap[c.check_id].passed).length;
    if (sumEl) sumEl.textContent = `${checks.length} rule(s) • ${failCnt} unfulfilled`;

    if (!checks.length) {
        listEl.innerHTML = `<div class="p-6 text-center text-xs text-slate-400">No checks configured for this part yet. Add one above.</div>`;
        return;
    }

    listEl.innerHTML = checks.map(chk => {
        const res = resMap[chk.check_id];
        const isFail = res && !res.passed;
        const rowBg = isFail ? "bg-rose-50/80" : "bg-white";
        const badge = !res
            ? `<span class="px-2 py-0.5 rounded bg-slate-100 text-slate-600 font-mono text-[10px] font-bold">PENDING</span>`
            : (res.passed
                ? `<span class="px-2 py-0.5 rounded bg-teal-50 text-teal-800 border border-teal-200 font-mono text-[10px] font-bold">PASS</span>`
                : `<span class="px-2 py-0.5 rounded bg-rose-600 text-white font-mono text-[10px] font-bold">FAIL</span>`);

        return `
            <div class="p-3 ${rowBg} flex items-center justify-between gap-3">
                <div class="min-w-0">
                    <div class="flex items-center space-x-2">
                        <span class="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 font-mono text-[10px] font-bold text-kpmg-navy">${escapeHtml(chk.target_cell_ref)}</span>
                        <span class="font-bold text-xs ${isFail ? 'text-rose-900' : 'text-kpmg-navy'} truncate">${escapeHtml(chk.label)}</span>
                        ${badge}
                    </div>
                    <div class="text-[11px] ${isFail ? 'text-rose-700 font-medium' : 'text-slate-500'} mt-1">
                        ${res ? escapeHtml(res.message) : "Will evaluate on save."}
                    </div>
                </div>
                ${_isSocieLocked() ? "" : `
                    <button type="button" onclick="deleteSocieCheckRule('${escapeHtml(chk.check_id)}')"
                        class="h-7 px-2.5 rounded border border-rose-200 text-rose-700 hover:bg-rose-100 text-[11px] font-semibold cursor-pointer shrink-0">
                        Remove
                    </button>
                `}
            </div>
        `;
    }).join("");
}
