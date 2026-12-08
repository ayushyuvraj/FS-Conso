/**
 * Step 7 Consolidated Statement of Changes in Equity (SOCIE) & Non-Blocking Multi-Rule Checks UI
 * Supports Part A (Equity Share Capital) & Part B (Other Equity) with:
 * - Hybrid Ingest (Excel/CSV/PDF/Image + Quality Gate auto-reroute to AI Agent)
 * - Copy From Company
 * - Inbuilt Excel Grid + Formula Bar
 * - Dynamic Cell Linking ("Flowing Numbers" from BS, P&L, Prior Baseline deltas, Notes, Non-TB)
 * - Multi-Rule Non-Blocking Checks with Red Highlighting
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
    selectedCell: { PART_A: { r: 0, c: 0 }, PART_B: { r: 0, c: 0 } },
    editingCell: null, // { partId, r, c }
    dirty: false,
    saving: false,
    // Modal working state
    ingestPartId: "PART_A",
    ingestPendingFile: null,
    copyPartId: "PART_A",
    copyCatalog: [],
    linkPartId: "PART_A",
    linkCell: { r: 0, c: 0 },
    checksPartId: "PART_A",
};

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
    return Boolean(socieWorkspace.isFinalized || socieWorkspace.isAuditLocked) && socieWorkspace.contextMode === "RUN";
}

function _socieFormatNumber(num) {
    if (num === null || num === undefined || Number.isNaN(Number(num))) return "0.00";
    if (typeof formatNum === "function") return formatNum(Number(num));
    return Number(num).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function _buildSocieToolbarSlotHtml() {
    return `
        <span id="socie-save-status" class="hidden inline-flex items-center space-x-1.5 px-2 py-0.5 rounded bg-blue-50 text-kpmg-blue text-[11px] font-medium border border-blue-200">
            <span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric"></span>
            <span>Saved</span>
        </span>
        <button type="button" id="btn-socie-save-all" onclick="saveSocieWorkspace(true)"
            class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-2xs btn-tactile cursor-pointer">
            <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
            </svg>
            <span>Save &amp; Evaluate</span>
        </button>
        <button type="button" id="btn-socie-reload-tpl" onclick="reloadSocieFromCompanyTemplate()"
            class="hidden h-7 px-2.5 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-200 transition btn-tactile cursor-pointer"
            title="Reload saved Company Profile SOCIE layout &amp; checks">
            Reload Format
        </button>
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

    const reloadBtn = document.getElementById("btn-socie-reload-tpl");
    if (reloadBtn) {
        if (socieWorkspace.hasCompanyTemplate && !_isSocieLocked() && socieWorkspace.contextMode === "RUN") {
            reloadBtn.classList.remove("hidden");
        } else {
            reloadBtn.classList.add("hidden");
        }
    }
    const saveBtn = document.getElementById("btn-socie-save-all");
    if (saveBtn) {
        saveBtn.disabled = _isSocieLocked();
        if (_isSocieLocked()) saveBtn.classList.add("opacity-50", "cursor-not-allowed");
        else saveBtn.classList.remove("opacity-50", "cursor-not-allowed");
    }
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

    const html = `
        <div class="space-y-4 w-full">
            ${_buildSocieHeaderBarsHtml()}
            ${_renderSociePartCardHtml("PART_A")}
            ${_renderSociePartCardHtml("PART_B")}
        </div>
    `;
    containerEl.innerHTML = html;
}

function _renderSociePartCardHtml(partId) {
    const part = _getSociePart(partId);
    const rows = part.rows || [];
    const merges = part.merges || [];
    const locked = _isSocieLocked();
    const disAttr = locked ? "disabled" : "";
    const partBadge = partId === "PART_A" ? "Part A" : "Part B";
    const partTitle = partId === "PART_A" ? "Equity Share Capital" : "Other Equity";

    const st = socieWorkspace.state || {};
    const partChecks = (st.checks || []).filter(c => (c.part_id || "PART_A") === partId);
    const partResults = (st.check_results || []).filter(r => (r.part_id || "PART_A") === partId);
    const failedCount = partResults.filter(r => !r.passed).length;

    const method = part.extraction_method || "MANUAL";
    const srcType = part.source_type || "MANUAL";
    let provenancePill = "";
    if (rows.length > 0) {
        if (part.rerouted_to_agent) {
            const reasonsTxt = (part.quality_gate_reasons || []).join("; ") || "Complex PDF layout detected by Quality Gate";
            provenancePill = `
                <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-blue-50 text-kpmg-blue border border-blue-200"
                    title="Auto-rerouted from deterministic parser: ${escapeHtml(reasonsTxt)}">
                    ${escapeHtml(srcType)} &bull; Auto-Rerouted to AI Vision
                </span>
            `;
        } else {
            const mLbl = method === "GEMINI_AI" ? "AI Vision Agent" : (method === "DETERMINISTIC" ? "Deterministic Code" : (srcType === "COPIED" ? `Copied` : "Manual Grid"));
            provenancePill = `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-700 border border-slate-200">${escapeHtml(srcType)} &bull; ${escapeHtml(mLbl)}</span>`;
        }
    }

    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const selRef = _socieCellRef(sel.r, sel.c);
    const selCellObj = (rows[sel.r] && rows[sel.r][sel.c]) ? rows[sel.r][sel.c] : null;
    const selFormulaVal = selCellObj
        ? (selCellObj.value !== null && selCellObj.value !== undefined ? String(selCellObj.value) : "")
        : "";
    const selEvalPreview = (selCellObj && selCellObj.computed_value !== null && selCellObj.computed_value !== undefined && String(selCellObj.value || "").startsWith("="))
        ? `= ${_socieFormatNumber(selCellObj.computed_value)}`
        : (selCellObj && selCellObj.link_error ? `Err: ${selCellObj.link_error}` : "");

    const checkBtnCls = failedCount > 0
        ? "bg-rose-50 hover:bg-rose-100 text-rose-800 border-rose-300"
        : "bg-white hover:bg-slate-50 text-kpmg-navy border-slate-300";

    const cachedUploadAvailable = Boolean(socieWorkspace.hasCachedUpload && socieWorkspace.hasCachedUpload[partId]);

    const gridBodyHtml = rows.length === 0
        ? `
            <div class="p-8 text-center bg-slate-50/50 border-t border-slate-200 space-y-3">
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
        `
        : `
            <!-- Formula Bar -->
            <div class="excel-formula-bar border-t border-slate-200">
                <span class="excel-cell-badge">${escapeHtml(selRef)}</span>
                <span class="excel-fx-badge">fx</span>
                <input id="socie-fx-input-${partId}" type="text" ${disAttr}
                    value="${escapeHtml(selFormulaVal)}"
                    placeholder="Enter text, number, =SUM(B4:B8), or =CUR[PL:PAT]"
                    onkeydown="handleSocieFormulaKeydown(event, '${partId}')"
                    oninput="handleSocieFormulaInput('${partId}', this.value)"
                    class="flex-1 h-7 px-2.5 rounded-md border border-slate-200 bg-white font-mono text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:outline-none disabled:opacity-60">
                <span id="socie-fx-preview-${partId}" class="text-[11px] font-mono ${selCellObj && selCellObj.link_error ? 'text-rose-600' : 'text-slate-500'} px-2 truncate max-w-[220px]">${escapeHtml(selEvalPreview)}</span>
                <button type="button" ${disAttr} onclick="openSocieLinkModal('${partId}')"
                    class="h-7 px-2.5 rounded-md bg-blue-50 hover:bg-blue-100 border border-blue-200 text-kpmg-blue text-[11px] font-semibold transition cursor-pointer shrink-0 disabled:opacity-50"
                    title="Bind selected cell ${escapeHtml(selRef)} to BS, P&amp;L, Prior Baseline, Note, or Workbook">
                    Flow / Link Cell
                </button>
            </div>
            <!-- Grid Controls -->
            <div class="px-3 py-1.5 bg-slate-50 border-t border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <div class="flex flex-wrap items-center gap-1">
                    <button type="button" ${disAttr} onclick="socieGridAddRow('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">+ Row</button>
                    <button type="button" ${disAttr} onclick="socieGridAddCol('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">+ Col</button>
                    <button type="button" ${disAttr} onclick="socieGridDelRow('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-rose-50 border border-slate-200 text-slate-600 hover:text-rose-700 font-medium cursor-pointer disabled:opacity-50">- Row</button>
                    <button type="button" ${disAttr} onclick="socieGridDelCol('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-rose-50 border border-slate-200 text-slate-600 hover:text-rose-700 font-medium cursor-pointer disabled:opacity-50">- Col</button>
                    <button type="button" ${disAttr} onclick="socieGridToggleRowStyle('${partId}', 'header')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">Header</button>
                    <button type="button" ${disAttr} onclick="socieGridToggleRowStyle('${partId}', 'total')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50">Total</button>
                    <button type="button" ${disAttr} onclick="socieGridMergePrompt('${partId}')" class="h-6 px-2 rounded bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-medium cursor-pointer disabled:opacity-50" title="Merge or unmerge cells">Merge</button>
                </div>
                <div class="flex items-center space-x-2 text-[10px] text-slate-500">
                    <span class="inline-flex items-center space-x-1"><span class="w-2 h-2 rounded-full bg-[#0091DA]"></span><span>Linked Flow Cell</span></span>
                    <span class="inline-flex items-center space-x-1"><span class="w-2 h-2 rounded-full bg-[#DC2626]"></span><span>Unfulfilled Check</span></span>
                </div>
            </div>
            <!-- Spreadsheet Canvas -->
            <div class="overflow-x-auto max-h-[420px] bg-white">
                ${_renderSocieGridTableHtml(partId, rows, merges, partResults)}
            </div>
        `;

    const checksLedgerHtml = _renderSocieChecksLedgerHtml(partId, partChecks, partResults);

    return `
        <div class="bg-white rounded-xl border border-kpmg-border shadow-2xs overflow-hidden">
            <div class="px-4 py-2.5 bg-slate-50/90 flex flex-wrap items-center justify-between gap-2">
                <div class="flex items-center space-x-2.5 min-w-0">
                    <span class="px-2 py-0.5 rounded bg-kpmg-navy text-white font-mono text-[10px] font-bold">${escapeHtml(partBadge)}</span>
                    <h4 class="font-bold text-xs sm:text-sm text-kpmg-navy truncate">${escapeHtml(partTitle)}</h4>
                    ${provenancePill}
                </div>
                <div class="flex flex-wrap items-center gap-1.5">
                    <button type="button" ${disAttr} onclick="openSocieIngestModal('${partId}')"
                        class="h-7 px-2.5 rounded bg-white hover:bg-blue-50 border border-slate-300 text-kpmg-navy text-[11px] font-semibold transition cursor-pointer disabled:opacity-50">
                        Ingest File
                    </button>
                    ${cachedUploadAvailable ? `
                        <button type="button" ${disAttr} onclick="rerunSocieIngestWithAiAgent('${partId}')"
                            class="h-7 px-2.5 rounded bg-blue-50 hover:bg-blue-100 border border-blue-200 text-kpmg-blue text-[11px] font-semibold transition cursor-pointer disabled:opacity-50"
                            title="Re-read the last uploaded PDF/Image directly using Gemini Multimodal Agent">
                            Re-read w/ AI
                        </button>
                    ` : ""}
                    <button type="button" ${disAttr} onclick="openSocieCopyModal('${partId}')"
                        class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 border border-slate-300 text-kpmg-navy text-[11px] font-semibold transition cursor-pointer disabled:opacity-50">
                        Copy From Company
                    </button>
                    <button type="button" onclick="openSocieChecksModal('${partId}')"
                        class="h-7 px-2.5 rounded border text-[11px] font-semibold transition cursor-pointer ${checkBtnCls}">
                        Checks (${partChecks.length})${failedCount > 0 ? ` &bull; ${failedCount} Failed` : ""}
                    </button>
                    ${rows.length > 0 && socieWorkspace.contextMode === "RUN" ? `
                        <a href="/api/step7/equity-changes/${partId}/export-xlsx"
                            class="h-7 px-2.5 rounded bg-white hover:bg-slate-100 border border-slate-300 text-kpmg-navy text-[11px] font-semibold inline-flex items-center cursor-pointer">
                            Export .xlsx
                        </a>
                    ` : ""}
                </div>
            </div>
            ${gridBodyHtml}
            ${checksLedgerHtml}
        </div>
    `;
}

function _renderSocieGridTableHtml(partId, rows, merges, partResults) {
    const numCols = Math.max(...rows.map(r => r.length), 1);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const editing = socieWorkspace.editingCell;

    // Build merge lookup maps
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

    // Index check results per cell ref (case-insensitive)
    const checksByRef = {};
    (partResults || []).forEach(res => {
        const key = String(res.target_cell_ref || "").trim().toUpperCase();
        if (!key) return;
        if (!checksByRef[key]) checksByRef[key] = [];
        checksByRef[key].push(res);
    });

    let colHeadersHtml = `<th class="socie-col-addr w-[36px] min-w-[36px]"></th>`;
    for (let c = 0; c < numCols; c++) {
        colHeadersHtml += `<th class="socie-col-addr min-w-[125px]">${_socieColLetter(c)}</th>`;
    }

    const bodyRowsHtml = rows.map((row, rIdx) => {
        let cellsHtml = `<td class="socie-row-addr">${rIdx + 1}</td>`;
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
            const isEditing = editing && editing.partId === partId && editing.r === rIdx && editing.c === cIdx;

            const classes = ["socie-cell"];
            if (cell.is_header) classes.push("is-header");
            else if (cell.is_total) classes.push("is-total");
            if (cell.bold && !cell.is_header && !cell.is_total) classes.push("font-bold");
            if (isSel) classes.push("is-selected");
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

            const innerHtml = isEditing
                ? `<input id="socie-inline-editor" type="text" value="${escapeHtml(cell.value !== null && cell.value !== undefined ? String(cell.value) : "")}"
                        onkeydown="handleSocieInlineKeydown(event, '${partId}', ${rIdx}, ${cIdx})"
                        onblur="commitSocieInlineEdit('${partId}', ${rIdx}, ${cIdx}, this.value)"
                        class="w-full h-6 px-1.5 rounded border border-kpmg-electric bg-white text-slate-900 font-mono text-xs focus:outline-none">`
                : `${failBadgeHtml}<span class="block truncate">${escapeHtml(displayText)}</span>`;

            cellsHtml += `
                <td ${spanAttrs} ${titleAttr}
                    onclick="selectSocieCell('${partId}', ${rIdx}, ${cIdx})"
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
    socieWorkspace.selectedCell[partId] = { r, c };
    if (socieWorkspace.editingCell && (socieWorkspace.editingCell.partId !== partId || socieWorkspace.editingCell.r !== r || socieWorkspace.editingCell.c !== c)) {
        socieWorkspace.editingCell = null;
    }
    _paintSocieWorkspace();
}

function startSocieInlineEdit(partId, r, c) {
    if (_isSocieLocked()) return;
    socieWorkspace.selectedCell[partId] = { r, c };
    socieWorkspace.editingCell = { partId, r, c };
    _paintSocieWorkspace();
    setTimeout(() => {
        const inp = document.getElementById("socie-inline-editor");
        if (inp) {
            inp.focus();
            inp.select();
        }
    }, 10);
}

function handleSocieInlineKeydown(e, partId, r, c) {
    if (e.key === "Enter") {
        e.preventDefault();
        commitSocieInlineEdit(partId, r, c, e.target.value);
    } else if (e.key === "Escape") {
        socieWorkspace.editingCell = null;
        _paintSocieWorkspace();
    }
}

function commitSocieInlineEdit(partId, r, c, rawVal) {
    socieWorkspace.editingCell = null;
    _setSocieCellValue(partId, r, c, rawVal);
    saveSocieWorkspace(false);
}

function handleSocieFormulaKeydown(e, partId) {
    if (e.key === "Enter") {
        e.preventDefault();
        const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
        _setSocieCellValue(partId, sel.r, sel.c, e.target.value);
        saveSocieWorkspace(false);
    }
}

function handleSocieFormulaInput(partId, val) {
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    _setSocieCellValue(partId, sel.r, sel.c, val, { skipRepaint: true });
    const prevEl = document.getElementById(`socie-fx-preview-${partId}`);
    if (prevEl && String(val || "").trim().startsWith("=")) {
        prevEl.textContent = "Press Enter or Save to evaluate";
    }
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
        // Clear structured link only if user manually overwrote with a different formula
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
    if (!opts.skipRepaint) _paintSocieWorkspace();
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
    socieWorkspace.selectedCell[partId] = { r: 0, c: 0 };
    _paintSocieWorkspace();
    saveSocieWorkspace(false);
}

function socieGridAddRow(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const cols = Math.max(...(part.rows || []).map(r => r.length), 5);
    const newRow = Array.from({ length: cols }, () => ({ value: null, data_type: "blank", is_header: false, is_total: false, bold: false, align: "left" }));
    part.rows.push(newRow);
    _paintSocieWorkspace();
    saveSocieWorkspace(false);
}

function socieGridAddCol(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    if (!part.rows.length) return createBlankSocieGrid(partId);
    part.rows.forEach((r, idx) => {
        r.push({ value: idx === 0 ? `Col ${r.length}` : null, data_type: idx === 0 ? "text" : "blank", is_header: idx === 0, is_total: r.some(c => c.is_total), bold: idx === 0, align: idx === 0 ? "center" : "right" });
    });
    _paintSocieWorkspace();
    saveSocieWorkspace(false);
}

function socieGridDelRow(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    if (part.rows.length <= 1) return;
    const sel = socieWorkspace.selectedCell[partId] || { r: part.rows.length - 1, c: 0 };
    part.rows.splice(sel.r, 1);
    socieWorkspace.selectedCell[partId].r = Math.max(0, Math.min(sel.r, part.rows.length - 1));
    _paintSocieWorkspace();
    saveSocieWorkspace(false);
}

function socieGridDelCol(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const cols = Math.max(...part.rows.map(r => r.length), 0);
    if (cols <= 2) return;
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: cols - 1 };
    part.rows.forEach(r => { if (sel.c < r.length) r.splice(sel.c, 1); });
    socieWorkspace.selectedCell[partId].c = Math.max(0, Math.min(sel.c, cols - 2));
    _paintSocieWorkspace();
    saveSocieWorkspace(false);
}

function socieGridToggleRowStyle(partId, kind) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const row = part.rows[sel.r];
    if (!row) return;
    const flag = kind === "header" ? "is_header" : "is_total";
    const nextVal = !row.some(c => c[flag]);
    row.forEach(c => {
        c[flag] = nextVal;
        c.bold = nextVal || c.is_header || c.is_total;
    });
    _paintSocieWorkspace();
    saveSocieWorkspace(false);
}

function socieGridMergePrompt(partId) {
    if (_isSocieLocked()) return;
    const part = _getSociePart(partId);
    const sel = socieWorkspace.selectedCell[partId] || { r: 0, c: 0 };
    const curRef = _socieCellRef(sel.r, sel.c);
    // If selected cell is already part of a merge, unmerge it; else prompt end cell
    const existingIdx = (part.merges || []).findIndex(m => sel.r >= m.start_row && sel.r <= m.end_row && sel.c >= m.start_col && sel.c <= m.end_col);
    if (existingIdx >= 0) {
        part.merges.splice(existingIdx, 1);
        _paintSocieWorkspace();
        saveSocieWorkspace(false);
        return;
    }
    const endRef = window.prompt(`Merge from ${curRef} to end cell (e.g. D1):`, curRef);
    if (!endRef) return;
    const parsed = _parseSocieCellRef(endRef);
    if (!parsed) return;
    const sr = Math.min(sel.r, parsed.r), sc = Math.min(sel.c, parsed.c);
    const er = Math.max(sel.r, parsed.r), ec = Math.max(sel.c, parsed.c);
    if (er > sr || ec > sc) {
        part.merges = part.merges || [];
        part.merges.push({ start_row: sr, start_col: sc, end_row: er, end_col: ec });
        _paintSocieWorkspace();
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
    const method = "PUT";

    const statusBadge = document.getElementById("socie-save-status");
    if (statusBadge) {
        statusBadge.classList.remove("hidden");
        statusBadge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric animate-pulse"></span><span>Saving...</span>`;
    }

    try {
        const res = await fetch(url, {
            method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                part_a: st.part_a,
                part_b: st.part_b,
                prior_run_id: st.prior_run_id || null,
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
        } else {
            _hydrateSocieFromPayload(data);
            _paintSocieWorkspace();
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
    saveSocieWorkspace(false);
}

function onSocieBaselineScopeToggle(checked) {
    socieWorkspace.includeNonSealedBaselines = Boolean(checked);
    _paintSocieWorkspace();
}

async function reloadSocieFromCompanyTemplate() {
    if (_isSocieLocked()) return;
    try {
        const res = await fetch("/api/step7/equity-changes/template/reload", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to reload template.");
        _hydrateSocieFromPayload(data);
        _paintSocieWorkspace();
    } catch (err) {
        if (typeof showToast === "function") showToast("Reload Failed", err.message || String(err), "error");
    }
}

// --- Hybrid File Ingestion (Quality Gate -> Auto AI Agent Reroute) ---

function openSocieIngestModal(partId) {
    if (_isSocieLocked()) return;
    socieWorkspace.ingestPartId = partId;
    socieWorkspace.ingestPendingFile = null;
    const titleEl = document.getElementById("socie-ingest-title");
    if (titleEl) {
        titleEl.textContent = `Ingest ${partId === "PART_A" ? "Part A: Equity Share Capital" : "Part B: Other Equity"}`;
    }
    const lbl = document.getElementById("socie-ingest-file-label");
    if (lbl) lbl.textContent = "Drop Excel, CSV, PDF, or Image here, or click to browse";
    const inp = document.getElementById("socie-ingest-file-input");
    if (inp) inp.value = "";
    const statusEl = document.getElementById("socie-ingest-status");
    if (statusEl) { statusEl.classList.add("hidden"); statusEl.innerHTML = ""; }
    const sheetRow = document.getElementById("socie-ingest-sheet-row");
    if (sheetRow) sheetRow.classList.add("hidden");
    const modal = document.getElementById("modal-socie-ingest");
    if (modal) modal.classList.remove("hidden");
}

function closeSocieIngestModal() {
    const modal = document.getElementById("modal-socie-ingest");
    if (modal) modal.classList.add("hidden");
}

function handleSocieIngestFileSelected(input) {
    if (!input.files || !input.files[0]) return;
    socieWorkspace.ingestPendingFile = input.files[0];
    const lbl = document.getElementById("socie-ingest-file-label");
    if (lbl) lbl.textContent = `${input.files[0].name} (${(input.files[0].size / 1024).toFixed(1)} KB)`;
}

async function submitSocieIngest(opts = {}) {
    const partId = opts.partId || socieWorkspace.ingestPartId || "PART_A";
    const useCached = Boolean(opts.useCachedFile);
    const forceAi = Boolean(opts.forceAiAgent);
    const file = socieWorkspace.ingestPendingFile;

    if (!useCached && !file) {
        const stEl = document.getElementById("socie-ingest-status");
        if (stEl) {
            stEl.className = "p-3 rounded-lg text-xs bg-rose-50 border border-rose-200 text-rose-800";
            stEl.textContent = "Please select an Excel, CSV, PDF, or Image file first.";
            stEl.classList.remove("hidden");
        }
        return;
    }

    const modeRadio = document.querySelector('input[name="socie-ingest-mode"]:checked');
    const mode = modeRadio ? modeRadio.value : "keep_numbers";
    const sheetSel = document.getElementById("socie-ingest-sheet-select");
    const sheetRow = document.getElementById("socie-ingest-sheet-row");
    const sheetName = (sheetSel && sheetRow && !sheetRow.classList.contains("hidden")) ? sheetSel.value : "";

    const btn = document.getElementById("btn-run-socie-ingest");
    if (btn && !useCached) {
        btn.disabled = true;
        btn.textContent = "Processing (Quality Gate / Agent)...";
    }

    const fd = new FormData();
    if (!useCached && file) fd.append("file", file);
    fd.append("mode", mode);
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
            _paintSocieWorkspace();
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
        _paintSocieWorkspace();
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
    socieWorkspace.linkCell = { ...sel };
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

    // Populate entity dropdown
    const entSel = document.getElementById("socie-link-entity");
    if (entSel) {
        entSel.innerHTML = `<option value="">Consolidated Net</option>` +
            (socieWorkspace.entities || []).map(ec => `<option value="${escapeHtml(ec)}">${escapeHtml(ec)} (Net)</option>`).join("");
        entSel.value = existing.entity_code || "";
    }

    // Populate Notes & Workbooks dropdowns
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
