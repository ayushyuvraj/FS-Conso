/**
 * Multi-Period Financial Statements Workspace
 *
 * Implements:
 * - Smart Two-Stage Hub (Saved Comparisons Directory / Setup Card <-> Focused Table Canvas)
 * - Method 1 (Hybrid Upload + HITL Classification & Totals Reconciliation)
 * - Method 2 (Combining 2..N Consolidation Runs read-only)
 * - 2..24+ Period Scaling with pinned Line Item & Note columns, collapsible sections,
 *   WCAG-AA zero dimming, hover provenance, opt-in sparklines, and formula-driven Excel export.
 */

(function () {
    "use strict";

    const DENOM_OPTIONS = [
        { value: "units", label: "Units" },
        { value: "tens", label: "Tens" },
        { value: "hundreds", label: "Hundreds" },
        { value: "thousand", label: "Thousands" },
        { value: "ten_thousand", label: "Ten Thousands" },
        { value: "lakh", label: "Lakhs" },
        { value: "million", label: "Millions" },
        { value: "crore", label: "Crores" },
        { value: "ten_crores", label: "Ten Crores" },
    ];

    const BS_SECTIONS = [
        { key: "H_NCA", label: "Non-Current Assets" },
        { key: "H_CA", label: "Current Assets" },
        { key: "H_EQUITY", label: "Equity" },
        { key: "H_NCL", label: "Non-Current Liabilities" },
        { key: "H_CL", label: "Current Liabilities" },
    ];

    const PL_SECTIONS = [
        { key: "H_INC", label: "Income" },
        { key: "H_EXP", label: "Expenses" },
        { key: "H_TAX", label: "Tax Expense" },
        { key: "H_ATTR", label: "Attributable To" },
    ];

    const mpState = {
        mode: "HUB", // "HUB" | "SETUP" | "CANVAS"
        companies: [],
        selectedCompanyId: "",
        comparisonsList: [],
        hubSearch: "",
        eligibleRuns: [],
        activeComparisonId: null,
        builtData: null, // Response from GET/PUT /api/multi-period/comparisons/{id}
        activeStatementTab: "BS", // "BS" | "PL"
        collapsedSections: new Set(),
        openPopover: null, // "ADD_PERIOD" | "VARIANCE" | "DISPLAY" | "COL_<id>"
        pendingSelectedRuns: new Set(),
        setupTitle: "",
        setupSelectedRuns: new Set(),
        setupLaunchUploadAfter: false,
        editingTitle: false,

        // Upload & HITL Modal state
        modalOpen: false,
        modalStep: "UPLOAD", // "UPLOAD" | "RECONCILE"
        modalIsLoading: false,
        modalError: "",
        uploadTargetColumnId: "", // empty -> new period; or existing uploaded column_id
        uploadStatementHint: "AUTO",
        uploadSourceScale: "auto",
        uploadPeriodLabel: "",
        uploadCutoffDate: "",
        uploadSelectedFile: null,
        previewStatements: [],
        activePreviewIdx: 0,
        previewCatalogs: { BS: [], PL: [] },
        previewCustomLines: [],
        hitlFilter: "ATTENTION", // "ATTENTION" | "MATCHED" | "ALL"
    };

    function esc(str) {
        if (typeof window.escapeHtml === "function") return window.escapeHtml(str);
        return String(str || "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function fmtAmt(val) {
        if (val === null || val === undefined || isNaN(val)) return "—";
        const n = Number(val);
        const absStr = Math.abs(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        return n < -0.004 ? `(${absStr})` : absStr;
    }

    function fmtDelta(val) {
        if (val === null || val === undefined || isNaN(val)) return "—";
        const n = Number(val);
        const absStr = Math.abs(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        if (n > 0.004) return `+${absStr}`;
        if (n < -0.004) return `(${absStr})`;
        return "0.00";
    }

    function fmtPct(pct) {
        if (pct === null || pct === undefined || isNaN(pct)) return "—";
        const n = Number(pct);
        const sign = n > 0.05 ? "+" : "";
        return `${sign}${n.toFixed(1)}%`;
    }

    function getDenomFactor(denomKey) {
        const map = {
            units: 1, tens: 10, hundreds: 100, thousand: 1000,
            ten_thousand: 10000, lakh: 100000, million: 1000000,
            crore: 10000000, ten_crores: 100000000,
        };
        return map[String(denomKey || "units").toLowerCase()] || 1;
    }

    function getDenomLabel(denomKey) {
        const found = DENOM_OPTIONS.find(d => d.value === denomKey);
        return found ? found.label : "Units";
    }

    function getSectionsForStmt(stType) {
        return stType === "PL" ? PL_SECTIONS : BS_SECTIONS;
    }

    function getSectionLabel(stType, secKey) {
        const list = getSectionsForStmt(stType);
        const found = list.find(s => s.key === secKey);
        return found ? found.label : secKey;
    }

    // Global click-outside and Escape handler for popovers & modal
    let listenersBound = false;
    function bindGlobalListeners() {
        if (listenersBound) return;
        listenersBound = true;
        document.addEventListener("click", (e) => {
            if (!mpState.openPopover) return;
            const popRoot = e.target && e.target.closest ? e.target.closest("[data-mp-popover-scope]") : null;
            if (!popRoot) {
                mpState.openPopover = null;
                renderWorkspace();
            }
        });
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") {
                if (mpState.modalOpen) {
                    closeUploadModal();
                } else if (mpState.openPopover) {
                    mpState.openPopover = null;
                    renderWorkspace();
                }
            }
        });
    }

    window.renderMultiPeriodWorkspace = async function () {
        bindGlobalListeners();
        await bootstrapData();
        renderWorkspace();
    };

    async function bootstrapData() {
        try {
            const hasCachedCompanies = Array.isArray(window.companiesList) && window.companiesList.length > 0;
            const [compData, cmpData] = await Promise.all([
                hasCachedCompanies
                    ? Promise.resolve({ companies: window.companiesList })
                    : fetch("/api/companies").then(r => r.json()),
                fetch("/api/multi-period/comparisons").then(r => r.json()),
            ]);

            mpState.companies = compData.companies || [];
            mpState.comparisonsList = cmpData.comparisons || [];

            if (!mpState.selectedCompanyId) {
                const activeCid = window.appStatus && window.appStatus.active_company_id;
                if (activeCid && mpState.companies.some(c => c.company_id === activeCid)) {
                    mpState.selectedCompanyId = activeCid;
                } else if (mpState.companies.length > 0) {
                    mpState.selectedCompanyId = mpState.companies[0].company_id;
                }
            }

            const savedCmpId = localStorage.getItem("fs_conso_mp_active_comparison_id");
            if (mpState.mode === "CANVAS" && mpState.activeComparisonId) {
                await openComparison(mpState.activeComparisonId, false);
            } else if (savedCmpId && mpState.comparisonsList.some(c => c.comparison_id === savedCmpId)) {
                await openComparison(savedCmpId, true);
            } else {
                if (mpState.selectedCompanyId) {
                    await refreshEligibleRuns(mpState.selectedCompanyId);
                }
                if (mpState.comparisonsList.length === 0 && mpState.mode === "HUB") {
                    mpState.mode = "SETUP";
                }
            }
        } catch (err) {
            console.error("Multi-Period bootstrap error:", err);
        }
    }

    async function refreshEligibleRuns(companyId) {
        if (!companyId) {
            mpState.eligibleRuns = [];
            return;
        }
        try {
            const res = await fetch(`/api/multi-period/runs?company_id=${encodeURIComponent(companyId)}`);
            const data = await res.json();
            mpState.eligibleRuns = data.runs || [];
        } catch (err) {
            mpState.eligibleRuns = [];
        }
    }

    async function openComparison(comparisonId, switchMode = true) {
        try {
            const res = await fetch(`/api/multi-period/comparisons/${encodeURIComponent(comparisonId)}`);
            const data = await res.json();
            if (!res.ok || !data.success) {
                if (switchMode) mpState.mode = "HUB";
                renderWorkspace();
                return;
            }
            mpState.activeComparisonId = comparisonId;
            mpState.builtData = data;
            mpState.selectedCompanyId = data.comparison.company_id;
            try { localStorage.setItem("fs_conso_mp_active_comparison_id", comparisonId); } catch (_) {}
            if (switchMode) mpState.mode = "CANVAS";
            await refreshEligibleRuns(mpState.selectedCompanyId);
            renderWorkspace();
        } catch (err) {
            console.error("Failed to open comparison:", err);
        }
    }

    async function patchActiveComparison(payload) {
        if (!mpState.activeComparisonId || !mpState.builtData) return;
        try {
            const res = await fetch(`/api/multi-period/comparisons/${encodeURIComponent(mpState.activeComparisonId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    company_id: mpState.builtData.comparison.company_id,
                    ...payload,
                }),
            });
            const data = await res.json();
            if (res.ok && data.success) {
                mpState.builtData = data;
                renderWorkspace();
            }
        } catch (err) {
            console.error("Failed to update comparison:", err);
        }
    }

    function renderWorkspace() {
        const container = document.getElementById("view-multi-period");
        if (!container) return;

        let html = "";
        if (mpState.mode === "CANVAS" && mpState.builtData) {
            html = renderCanvasView();
        } else if (mpState.mode === "SETUP") {
            html = renderSetupView();
        } else {
            html = renderHubView();
        }

        if (mpState.modalOpen) {
            html += renderUploadReconcileModal();
        }

        container.innerHTML = html;
        if (mpState.modalOpen && mpState.modalStep === "UPLOAD") {
            bindDropzone();
        }
    }

    // -------------------------------------------------------------------------
    // STAGE 1A: SAVED COMPARISONS HUB
    // -------------------------------------------------------------------------

    function renderHubView() {
        const compOpts = ['<option value="">All Companies</option>'].concat(
            mpState.companies.map(c => `<option value="${esc(c.company_id)}" ${mpState.selectedCompanyId === c.company_id ? "selected" : ""}>${esc(c.company_name)} (${esc(c.company_code)})</option>`)
        ).join("");

        const q = mpState.hubSearch.trim().toLowerCase();
        const filtered = mpState.comparisonsList.filter(item => {
            if (mpState.selectedCompanyId && item.company_id !== mpState.selectedCompanyId) return false;
            if (q) {
                const hay = `${item.title} ${item.company_name} ${item.company_code} ${(item.period_labels || []).join(" ")}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });

        const rowsHtml = filtered.map(item => {
            const periodSummary = (item.period_labels || []).slice(0, 4).join(" · ") + ((item.period_labels || []).length > 4 ? ` +${item.period_labels.length - 4}` : "");
            const srcParts = [];
            if (item.run_count > 0) srcParts.push(`${item.run_count} Run${item.run_count > 1 ? "s" : ""}`);
            if (item.upload_count > 0) srcParts.push(`${item.upload_count} Upload${item.upload_count > 1 ? "s" : ""}`);
            const srcText = srcParts.join(" · ") || "0 Periods";

            const updatedDisplay = typeof window.formatDateTime === "function"
                ? window.formatDateTime(item.updated_at || "")
                : (item.updated_at || "");
            return `
                <tr class="hover:bg-slate-50/80 transition-colors border-b border-slate-100 cursor-pointer"
                    onclick="window.mpActions.openComparison('${esc(item.comparison_id)}')">
                    <td class="py-2.5 px-3">
                        <div class="flex items-center space-x-2">
                            <span class="font-bold text-xs text-kpmg-navy">${esc(item.title)}</span>
                            ${item.has_reconciliation_warning ? `<span class="text-[10px] font-semibold text-amber-700 bg-amber-50 border border-amber-200 px-1.5 py-0.5 rounded">Review</span>` : ""}
                        </div>
                        <div class="text-[11px] text-slate-500 mt-0.5">${esc(periodSummary || "No periods attached yet")}</div>
                    </td>
                    <td class="py-2.5 px-3">
                        <div class="font-semibold text-xs text-slate-800">${esc(item.company_name)}</div>
                        <span class="text-[10px] font-mono text-slate-500">${esc(item.company_code)} · ${esc(item.reporting_currency || "INR")}</span>
                    </td>
                    <td class="py-2.5 px-3 text-xs font-medium text-slate-700">${item.period_count} Period${item.period_count === 1 ? "" : "s"}</td>
                    <td class="py-2.5 px-3 text-xs text-slate-600">${esc(srcText)}</td>
                    <td class="py-2.5 px-3 text-xs text-slate-500 whitespace-nowrap">${esc(updatedDisplay)}</td>
                    <td class="py-2.5 px-3 text-right">
                        <div class="inline-flex items-center space-x-1" onclick="event.stopPropagation()">
                            ${(typeof window.hasPerm !== "function" || window.hasPerm("multi_period.export")) ? `
                            <a href="/api/multi-period/comparisons/${encodeURIComponent(item.comparison_id)}/export-excel?company_id=${encodeURIComponent(item.company_id)}"
                                class="w-7 h-7 rounded text-slate-500 hover:text-kpmg-blue hover:bg-blue-50 transition flex items-center justify-center"
                                title="Export Multi-Period Excel" aria-label="Export Multi-Period Excel">
                                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                            </a>` : ""}
                            ${(typeof window.hasPerm !== "function" || window.hasPerm("multi_period.delete")) ? `
                            <button type="button" onclick="window.mpActions.deleteComparison('${esc(item.comparison_id)}', '${esc(item.company_id)}')"
                                class="w-7 h-7 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition flex items-center justify-center cursor-pointer"
                                title="Delete Saved Comparison" aria-label="Delete Saved Comparison">
                                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
                            </button>` : ""}
                            <button type="button" onclick="window.mpActions.openComparison('${esc(item.comparison_id)}')"
                                class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition mp-btn-tactile cursor-pointer">
                                Open
                            </button>
                        </div>
                    </td>
                </tr>
            `;
        }).join("");

        return `
            <div class="space-y-3.5 w-full">
                <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between border-b border-slate-200/80 pb-2.5 gap-2">
                    <div>
                        <h2 class="text-xl font-bold text-kpmg-navy tracking-tight">Multi-Period Statements</h2>
                        <p class="text-xs text-slate-500 mt-0.5">Compare Balance Sheets and Statements of Profit &amp; Loss side-by-side across consolidation runs and custom uploaded periods.</p>
                    </div>
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("multi_period.create_edit")) ? `
                    <button type="button" onclick="window.mpActions.enterSetup()"
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1 shadow-xs mp-btn-tactile cursor-pointer">
                        <svg class="w-3 h-3 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                        <span>New Comparison</span>
                    </button>` : ""}
                </div>

                <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 w-full py-0.5">
                    <div class="flex-1 max-w-xs sm:max-w-sm relative">
                        <div class="flex items-center w-full h-9 rounded bg-slate-100/70 hover:bg-slate-100 focus-within:bg-white focus-within:ring-2 focus-within:ring-kpmg-blue/15 border border-transparent transition">
                            <svg class="w-4 h-4 text-slate-400 ml-3 flex-shrink-0 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
                            <input type="text" value="${esc(mpState.hubSearch)}" placeholder="Search saved comparisons..."
                                oninput="window.mpActions.onHubSearch(this.value)"
                                class="w-full h-full pl-2.5 pr-8 bg-transparent border-0 text-xs text-slate-800 placeholder:text-slate-500 focus:outline-none">
                        </div>
                    </div>
                    <select onchange="window.mpActions.onHubCompanyFilter(this.value)"
                        class="h-8 px-2.5 rounded bg-slate-100/80 border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-100 focus:bg-white focus:outline-none cursor-pointer">
                        ${compOpts}
                    </select>
                </div>

                ${filtered.length === 0 ? `
                    <div class="border border-slate-200 rounded-xl bg-slate-50/50 p-10 text-center space-y-2.5">
                        <p class="text-xs font-medium text-slate-700">No saved comparisons match the current filter.</p>
                        <button type="button" onclick="window.mpActions.enterSetup()"
                            class="h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition mp-btn-tactile cursor-pointer">
                            Create Multi-Period Comparison
                        </button>
                    </div>
                ` : `
                    <div class="rounded-xl border border-slate-200/90 shadow-2xs bg-white overflow-hidden">
                        <div class="overflow-x-auto">
                            <table class="w-full text-left border-collapse text-xs">
                                <thead class="bg-slate-50/90 border-b border-slate-200 text-[10px] font-bold text-slate-500 uppercase tracking-wider select-none">
                                    <tr>
                                        <th class="py-2.5 px-3">Comparison Name</th>
                                        <th class="py-2.5 px-3">Company</th>
                                        <th class="py-2.5 px-3">Horizon</th>
                                        <th class="py-2.5 px-3">Sources</th>
                                        <th class="py-2.5 px-3">Last Updated</th>
                                        <th class="py-2.5 px-3 text-right">Action</th>
                                    </tr>
                                </thead>
                                <tbody class="bg-white">${rowsHtml}</tbody>
                            </table>
                        </div>
                    </div>
                `}
            </div>
        `;
    }

    // -------------------------------------------------------------------------
    // STAGE 1B: CLEAN SETUP / FIRST-RUN CARD
    // -------------------------------------------------------------------------

    function renderSetupView() {
        const compOpts = mpState.companies.map(c =>
            `<option value="${esc(c.company_id)}" ${mpState.selectedCompanyId === c.company_id ? "selected" : ""}>${esc(c.company_name)} (${esc(c.company_code)} · ${esc(c.reporting_currency || "INR")})</option>`
        ).join("");

        const runsHtml = mpState.eligibleRuns.length === 0
            ? `<div class="p-4 rounded-lg bg-slate-50 border border-slate-200 text-xs text-slate-600">No completed runs found for this company yet. You can still start a comparison and upload statements manually.</div>`
            : `<div class="max-h-56 overflow-y-auto divide-y divide-slate-100 border border-slate-200 rounded-lg bg-white">
                ${mpState.eligibleRuns.map(r => {
                    const checked = mpState.setupSelectedRuns.has(r.run_id);
                    return `
                        <label class="flex items-center justify-between px-3 py-2 hover:bg-slate-50 cursor-pointer text-xs">
                            <div class="flex items-center space-x-2.5 min-w-0">
                                <input type="checkbox" ${checked ? "checked" : ""}
                                    onchange="window.mpActions.toggleSetupRun('${esc(r.run_id)}', this.checked)"
                                    class="w-3.5 h-3.5 accent-kpmg-blue cursor-pointer">
                                <div class="min-w-0">
                                    <div class="font-semibold text-kpmg-navy truncate">${esc(r.run_name)}</div>
                                    <div class="text-[11px] font-mono text-slate-500">Cutoff: ${esc(r.run_date)} · v${r.version || 1} · ${r.is_finalized ? "Finalized" : esc(r.status)}</div>
                                </div>
                            </div>
                            <span class="text-[11px] font-mono text-slate-500 shrink-0 ml-2">${r.entity_count || 1} Entities</span>
                        </label>
                    `;
                }).join("")}
            </div>`;

        return `
            <div class="w-full max-w-2xl mx-auto py-8 px-2 space-y-4">
                ${mpState.comparisonsList.length > 0 ? `
                    <button type="button" onclick="window.mpActions.backToHub()"
                        class="text-xs font-semibold text-slate-600 hover:text-kpmg-navy flex items-center space-x-1 cursor-pointer">
                        <span>&larr;</span><span>Back to Saved Comparisons</span>
                    </button>
                ` : ""}

                <div class="bg-white border border-slate-200/90 rounded-xl shadow-xs p-6 md:p-7 space-y-5">
                    <div>
                        <h2 class="text-lg font-bold text-kpmg-navy tracking-tight">New Multi-Period Comparison</h2>
                        <p class="text-xs text-slate-500 mt-0.5">Select completed consolidation runs to combine, or launch with one run and upload a custom Balance Sheet or P&amp;L.</p>
                    </div>

                    <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <div class="space-y-1.5">
                            <label class="block text-xs font-semibold text-slate-700" for="mp-setup-company">Client Company</label>
                            <select id="mp-setup-company" onchange="window.mpActions.onSetupCompanyChange(this.value)"
                                class="w-full h-9 px-3 rounded-lg bg-slate-50 border border-slate-200 text-xs font-semibold text-slate-800 focus:bg-white focus:border-kpmg-blue focus:outline-none cursor-pointer">
                                ${compOpts || '<option value="">No companies configured</option>'}
                            </select>
                        </div>
                        <div class="space-y-1.5">
                            <label class="block text-xs font-semibold text-slate-700" for="mp-setup-title">Comparison Title</label>
                            <input id="mp-setup-title" type="text" value="${esc(mpState.setupTitle)}"
                                oninput="window.mpActions.onSetupTitleInput(this.value)"
                                placeholder="e.g. FY25 vs FY26 Comparative Statements"
                                class="w-full h-9 px-3 rounded-lg bg-slate-50 border border-slate-200 text-xs text-slate-800 placeholder:text-slate-500 focus:bg-white focus:border-kpmg-blue focus:outline-none">
                        </div>
                    </div>

                    <div class="space-y-2">
                        <div class="flex items-center justify-between">
                            <span class="text-xs font-semibold text-slate-700">Consolidation Runs to Include (${mpState.setupSelectedRuns.size} selected)</span>
                            ${mpState.eligibleRuns.length > 0 ? `
                                <button type="button" onclick="window.mpActions.clearSetupRuns()" class="text-[11px] font-medium text-kpmg-blue hover:underline cursor-pointer">Clear</button>
                            ` : ""}
                        </div>
                        ${runsHtml}
                    </div>

                    <label class="flex items-center space-x-2 text-xs text-slate-700 cursor-pointer select-none">
                        <input type="checkbox" ${mpState.setupLaunchUploadAfter ? "checked" : ""}
                            onchange="window.mpActions.toggleSetupUploadAfter(this.checked)"
                            class="w-3.5 h-3.5 accent-kpmg-blue cursor-pointer">
                        <span>Also upload a custom period statement (Excel, CSV, PDF, or Image) immediately</span>
                    </label>

                    <div class="pt-2 flex items-center justify-end space-x-2 border-t border-slate-100">
                        ${mpState.comparisonsList.length > 0 ? `
                            <button type="button" onclick="window.mpActions.backToHub()"
                                class="h-9 px-4 rounded-lg bg-white border border-slate-200 text-slate-700 text-xs font-medium hover:bg-slate-50 cursor-pointer">Cancel</button>
                        ` : ""}
                        <button type="button" onclick="window.mpActions.createComparison()" ${!mpState.selectedCompanyId ? "disabled" : ""}
                            class="h-9 px-5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition mp-btn-tactile cursor-pointer disabled:opacity-40">
                            Compare Statements &rarr;
                        </button>
                    </div>
                </div>
            </div>
        `;
    }

    // -------------------------------------------------------------------------
    // STAGE 2: FOCUSED COMPARISON CANVAS (THE TABLE IS THE WORKSPACE)
    // -------------------------------------------------------------------------

    function renderCanvasView() {
        const bd = mpState.builtData;
        const comp = bd.comparison;
        const isBS = mpState.activeStatementTab === "BS";
        const stmt = isBS ? bd.balance_sheet : bd.profit_and_loss;
        const cols = stmt.columns || [];
        const varCols = stmt.variance_columns || [];
        const rows = stmt.rows || [];
        const showSpark = Boolean(comp.show_trend_sparklines && cols.filter(c => c.statement_available).length >= 3);
        const hideZeros = Boolean(comp.hide_zero_rows);
        const denomLabel = bd.denomination_label || "Units";
        const denomSuffix = (comp.denomination && comp.denomination !== "units")
            ? `<div class="text-[10px] text-slate-500 font-normal font-sans mt-0.5 leading-tight">in ${esc(denomLabel)}</div>`
            : "";

        // Build top interactive table headers
        const periodHeadersHtml = cols.map((c, idx) => {
            const isMenuOpen = mpState.openPopover === `COL_${c.column_id}`;
            const warnHtml = c.has_reconciliation_warning
                ? `<span class="inline-block w-1.5 h-1.5 rounded-full bg-amber-500 ml-1" title="Review reconciliation variance"></span>`
                : "";
            const subLine = c.source_type === "RUN"
                ? `Run · v${c.run_version || 1}`
                : (c.statement_available ? `Uploaded · ${esc(c.scale_label || "Units")}` : "Not uploaded");

            return `
                <th class="num-cell min-w-[145px] px-3 py-2 bg-slate-100 text-kpmg-navy font-bold border-r border-slate-200 relative" data-mp-popover-scope="true">
                    <div class="flex items-start justify-end space-x-1">
                        <div class="text-right min-w-0">
                            <div class="flex items-center justify-end text-xs font-bold text-kpmg-navy truncate">
                                <span>${esc(c.label)}</span>${warnHtml}
                            </div>
                            <div class="text-[10px] font-normal text-slate-500 mt-0.5">${subLine}</div>
                            ${denomSuffix}
                        </div>
                        <button type="button" onclick="event.stopPropagation(); window.mpActions.togglePopover('COL_${esc(c.column_id)}')"
                            class="mp-col-menu-btn ${isMenuOpen ? "is-open" : ""} w-5 h-5 rounded hover:bg-slate-200/80 text-slate-600 flex items-center justify-center shrink-0 cursor-pointer"
                            aria-label="Period column actions" title="Period actions">
                            <svg class="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 20 20"><path d="M10 6a2 2 0 110-4 2 2 0 010 4zm0 6a2 2 0 110-4 2 2 0 010 4zm0 6a2 2 0 110-4 2 2 0 010 4z"/></svg>
                        </button>
                    </div>
                    ${isMenuOpen ? renderColumnHeaderPopover(c, idx, cols.length, isBS) : ""}
                </th>
            `;
        }).join("");

        const varHeadersHtml = varCols.map(vc => `
            <th class="num-cell min-w-[130px] px-3 py-2 bg-blue-50/70 text-kpmg-navy font-bold border-r border-slate-200">
                <div class="text-xs">Change</div>
                <div class="text-[10px] font-normal text-slate-600 mt-0.5">${esc(vc.target_label)} vs ${esc(vc.base_label)}</div>
                ${denomSuffix}
            </th>
            <th class="num-cell min-w-[90px] px-3 py-2 bg-blue-50/70 text-kpmg-navy font-bold border-r border-slate-200">
                <div class="text-xs">Change %</div>
            </th>
        `).join("");

        const sparkHeaderHtml = showSpark
            ? `<th class="text-center min-w-[96px] px-2 py-2 bg-slate-100 text-kpmg-navy font-bold border-r border-slate-200"><div class="text-xs">Trend</div><div class="text-[10px] font-normal text-slate-500 mt-0.5">Chronological</div></th>`
            : "";

        const totalColCount = 2 + cols.length + (varCols.length * 2) + (showSpark ? 1 : 0);

        // Render rows respecting collapsible sections & hideZeros
        let currentCollapsed = false;
        const rowsHtml = rows.map(r => {
            const isHeader = Boolean(r.is_header);
            const isTotal = Boolean(r.is_total);

            if (isHeader && !isTotal) {
                const collapsible = r.tag !== "H_ASSETS" && r.tag !== "H_EQUITY_LIAB";
                const isCol = collapsible && mpState.collapsedSections.has(`${mpState.activeStatementTab}:${r.tag}`);
                if (collapsible) currentCollapsed = isCol;
                else currentCollapsed = false;

                return `
                    <tr class="bg-slate-50 border-t border-b border-slate-200">
                        <td colspan="${totalColCount}" class="py-2 pl-3 text-xs font-bold uppercase tracking-wider text-kpmg-navy border-l-4 border-kpmg-blue">
                            <div class="flex items-center space-x-1.5">
                                ${collapsible ? `
                                    <button type="button" onclick="window.mpActions.toggleSectionCollapse('${esc(r.tag)}')"
                                        class="w-4 h-4 rounded hover:bg-slate-200/70 flex items-center justify-center text-slate-600 cursor-pointer"
                                        aria-label="Toggle section">
                                        <svg class="w-3 h-3 transition-transform ${isCol ? "-rotate-90" : ""}" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M19 9l-7 7-7-7"/></svg>
                                    </button>
                                ` : ""}
                                <span class="statement-sticky-header-span">${esc(r.title)}</span>
                            </div>
                        </td>
                    </tr>
                `;
            }

            if (!isTotal && currentCollapsed) return "";
            if (!isTotal && hideZeros && r.all_zero) return "";

            const isGrandTotal = r.tag === "TOTAL_ASSETS" || r.tag === "TOTAL_EQUITY_LIAB" || r.tag === "PAT";
            const rowClass = isGrandTotal
                ? "bg-blue-50/50 font-bold border-t border-b-2 border-kpmg-navy"
                : isTotal
                    ? "bg-blue-50/30 font-bold border-t border-b border-slate-300"
                    : "hover:bg-slate-50/70 border-b border-slate-100 transition";

            const badgeHtml = r.is_custom
                ? `<span class="mp-inline-tag mp-inline-tag-added" title="Included from uploaded statement (${esc((r.custom_sources || []).join(", "))})">Added</span>`
                : (r.is_realigned
                    ? `<span class="mp-inline-tag mp-inline-tag-realigned" title="Classification aligned within this comparison only; source runs unchanged">Realigned</span>`
                    : "");

            const titleCell = `
                <td class="col-pinned-line-item py-2 ${isTotal ? "pl-3 font-bold text-kpmg-navy" : "pl-6 text-slate-800"} text-xs bg-white"
                    style="position: sticky; left: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 20;">
                    <div class="flex items-center justify-between gap-1.5">
                        <span class="truncate" title="${esc(r.title)}">${esc(r.title)}</span>
                        ${badgeHtml}
                    </div>
                </td>
            `;

            const noteCell = `
                <td class="col-pinned-note text-center font-mono text-[11px] text-slate-500 border-r border-slate-100 bg-white"
                    style="position: sticky; left: 260px; width: 60px; min-width: 60px; max-width: 60px; z-index: 20;">
                    ${esc(r.note || "—")}
                </td>
            `;

            const valCells = cols.map(c => {
                if (!c.statement_available) {
                    return `<td class="num-cell py-2 px-3 text-xs mp-tabular mp-num-missing border-r border-slate-100" title="Statement not uploaded for ${esc(c.label)}">—</td>`;
                }
                const val = (r.values || {})[c.column_id];
                const isZero = val === null || val === undefined || Math.abs(Number(val)) < 0.005;
                const numCls = isTotal ? "font-bold text-kpmg-navy" : (isZero ? "mp-num-zero" : "mp-num-active");
                const prov = esc(((r.provenance || {})[c.column_id]) || "");
                const ctx = esc(`${r.title} [${c.label}]`);
                return `
                    <td class="num-cell py-2 px-3 text-xs mp-tabular ${numCls} border-r border-slate-100 formula-interactive"
                        onmouseenter="if(typeof showFormula==='function') showFormula(event, '${prov}', '${ctx}')"
                        onmouseleave="if(typeof hideFormula==='function') hideFormula()">
                        ${fmtAmt(val)}
                    </td>
                `;
            }).join("");

            const varCells = varCols.map(vc => {
                const vObj = (r.variances || {})[vc.var_id] || {};
                const diff = vObj.amount;
                const pct = vObj.pct;
                if (diff === null || diff === undefined) {
                    return `
                        <td class="num-cell py-2 px-3 text-xs mp-tabular mp-num-missing border-r border-slate-100">—</td>
                        <td class="num-cell py-2 px-3 text-xs mp-tabular mp-num-missing border-r border-slate-100">—</td>
                    `;
                }
                const deltaCls = diff > 0.004 ? "mp-delta-pos" : (diff < -0.004 ? "mp-delta-neg" : "mp-num-zero");
                const vFormula = esc(`= ${vc.target_label} - ${vc.base_label}`);
                const vCtx = esc(`${r.title} [Variance]`);
                return `
                    <td class="num-cell py-2 px-3 text-xs mp-tabular ${deltaCls} border-r border-slate-100 formula-interactive"
                        onmouseenter="if(typeof showFormula==='function') showFormula(event, '${vFormula}', '${vCtx}')"
                        onmouseleave="if(typeof hideFormula==='function') hideFormula()">
                        ${fmtDelta(diff)}
                    </td>
                    <td class="num-cell py-2 px-3 text-xs mp-tabular ${deltaCls} border-r border-slate-100">
                        ${fmtPct(pct)}
                    </td>
                `;
            }).join("");

            const sparkCell = showSpark ? `<td class="py-1.5 px-2 text-center border-r border-slate-100">${renderSparklineSvg(r.sparkline || [])}</td>` : "";

            return `<tr class="${rowClass}">${titleCell}${noteCell}${valCells}${varCells}${sparkCell}</tr>`;
        }).join("");

        // Balance Check Strip on Balance Sheet
        const bsFooterStrip = isBS && cols.length > 0 ? renderBalanceStatusFooter(cols, stmt.balance_summary || {}) : "";

        return `
            <div class="space-y-3 w-full">
                <!-- Quiet Top Breadcrumb & Editable Title -->
                <div class="flex flex-wrap items-center justify-between gap-2 pb-1">
                    <div class="flex items-center space-x-2.5 min-w-0">
                        <button type="button" onclick="window.mpActions.backToHub()"
                            class="h-7 px-2 rounded hover:bg-slate-100 text-xs font-semibold text-slate-600 hover:text-kpmg-navy transition flex items-center space-x-1 cursor-pointer">
                            <span>&larr;</span><span>Comparisons</span>
                        </button>
                        <span class="text-slate-300">/</span>
                        ${mpState.editingTitle ? `
                            <input id="mp-inline-title-input" type="text" value="${esc(comp.title)}"
                                onblur="window.mpActions.saveInlineTitle(this.value)"
                                onkeydown="if(event.key==='Enter') this.blur(); if(event.key==='Escape'){ window.mpActions.cancelInlineTitle(); }"
                                class="h-7 px-2 rounded border border-kpmg-blue text-sm font-bold text-kpmg-navy focus:outline-none">
                        ` : `
                            <button type="button" onclick="window.mpActions.startInlineTitle()" title="Click to rename comparison"
                                class="text-sm md:text-base font-bold text-kpmg-navy hover:text-kpmg-blue transition truncate text-left cursor-pointer">
                                ${esc(comp.title)}
                            </button>
                        `}
                        <span class="text-[11px] font-mono text-slate-500 bg-slate-100 px-2 py-0.5 rounded">${esc(comp.company_code)} · ${esc(comp.reporting_currency)}</span>
                    </div>
                    <span class="text-[11px] text-slate-500">Saved separately · Source runs unmodified</span>
                </div>

                <!-- Single Quiet Unified Toolbar -->
                <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 border-b border-kpmg-border pb-3">
                    <div class="flex items-center space-x-2">
                        <button type="button" onclick="window.mpActions.switchStmtTab('BS')"
                            class="px-3.5 py-1.5 rounded text-xs font-semibold transition mp-btn-tactile cursor-pointer ${isBS ? "bg-kpmg-blue text-white shadow-xs" : "bg-white hover:bg-slate-100 text-kpmg-navy border border-kpmg-border"}">
                            Balance Sheet
                        </button>
                        <button type="button" onclick="window.mpActions.switchStmtTab('PL')"
                            class="px-3.5 py-1.5 rounded text-xs font-semibold transition mp-btn-tactile cursor-pointer ${!isBS ? "bg-kpmg-blue text-white shadow-xs" : "bg-white hover:bg-slate-100 text-kpmg-navy border border-kpmg-border"}">
                            Profit &amp; Loss
                        </button>
                    </div>

                    <div class="flex flex-wrap items-center gap-2">
                        ${(typeof window.hasPerm !== "function" || window.hasPerm("multi_period.create_edit") || window.hasPerm("multi_period.upload")) ? `
                        <!-- + Add Period Popover -->
                        <div class="relative" data-mp-popover-scope="true">
                            <button type="button" onclick="event.stopPropagation(); window.mpActions.togglePopover('ADD_PERIOD')"
                                class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1 shadow-xs mp-btn-tactile cursor-pointer">
                                <svg class="w-3 h-3 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                                <span>Add Period</span>
                            </button>
                            ${mpState.openPopover === "ADD_PERIOD" ? renderAddPeriodPopover() : ""}
                        </div>` : ""}

                        <!-- Variance Popover -->
                        <div class="relative" data-mp-popover-scope="true">
                            <button type="button" onclick="event.stopPropagation(); window.mpActions.togglePopover('VARIANCE')"
                                class="h-7 px-2.5 rounded ${comp.variance_mode !== "NONE" ? "bg-blue-50 border-blue-300 text-kpmg-blue" : "bg-white border-slate-300 text-kpmg-navy hover:bg-slate-50"} border text-[11px] font-semibold transition flex items-center space-x-1 mp-btn-tactile cursor-pointer">
                                <span>Variance${comp.variance_mode === "PAIRWISE" ? ": 2 Periods" : (comp.variance_mode === "ADJACENT" ? ": Period-over-Period" : "")}</span>
                                <svg class="w-3 h-3 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
                            </button>
                            ${mpState.openPopover === "VARIANCE" ? renderVariancePopover(cols) : ""}
                        </div>

                        <!-- Display Popover -->
                        <div class="relative" data-mp-popover-scope="true">
                            <button type="button" onclick="event.stopPropagation(); window.mpActions.togglePopover('DISPLAY')"
                                class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 border border-slate-300 text-kpmg-navy text-[11px] font-semibold transition flex items-center space-x-1 mp-btn-tactile cursor-pointer">
                                <span>Display</span>
                                <svg class="w-3 h-3 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
                            </button>
                            ${mpState.openPopover === "DISPLAY" ? renderDisplayPopover() : ""}
                        </div>

                        ${(typeof window.hasPerm !== "function" || window.hasPerm("multi_period.export")) ? `
                        <!-- Export .xlsx Ghost Icon -->
                        <a href="/api/multi-period/comparisons/${encodeURIComponent(comp.comparison_id)}/export-excel?company_id=${encodeURIComponent(comp.company_id)}"
                            class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer mp-btn-tactile"
                            title="Download Formula-Linked Multi-Period Excel" aria-label="Download Multi-Period Excel">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                        </a>` : ""}
                    </div>
                </div>

                <!-- Table Workspace -->
                ${cols.length === 0 ? `
                    <div class="p-12 text-center bg-white rounded-lg border border-kpmg-border space-y-3">
                        <h4 class="font-bold text-sm text-kpmg-navy">No Periods Attached Yet</h4>
                        <p class="text-xs text-slate-600 max-w-md mx-auto">Use <strong>Add Period</strong> above to combine completed Consolidation Runs or upload a custom Balance Sheet / P&amp;L.</p>
                    </div>
                ` : `
                    <div class="overflow-x-auto mp-table-scroll min-h-[460px] max-h-[calc(100vh-295px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                        <table class="fin-table">
                            <thead class="bg-slate-100 shadow-xs">
                                <tr>
                                    <th class="col-pinned-line-item text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200"
                                        style="position: sticky; left: 0px; top: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 55;">Line Item</th>
                                    <th class="col-pinned-note text-center px-2 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200"
                                        style="position: sticky; left: 260px; top: 0px; width: 60px; min-width: 60px; max-width: 60px; z-index: 55;">Note</th>
                                    ${periodHeadersHtml}
                                    ${varHeadersHtml}
                                    ${sparkHeaderHtml}
                                </tr>
                            </thead>
                            <tbody>${rowsHtml}</tbody>
                        </table>
                    </div>
                    ${bsFooterStrip}
                `}
            </div>
        `;
    }

    function renderBalanceStatusFooter(cols, balSummary) {
        const items = cols.map(c => {
            const st = balSummary[c.column_id];
            if (!st || !st.available) {
                return `<span class="text-slate-500">${esc(c.label)}: Not uploaded</span>`;
            }
            if (st.is_balanced) {
                return `<span class="text-teal-700 font-medium">${esc(c.label)}: Balanced</span>`;
            }
            if (c.source_type === "UPLOADED") {
                return `<button type="button" onclick="window.mpActions.reopenReconcile('${esc(c.column_id)}')" class="text-rose-700 font-semibold hover:underline cursor-pointer">${esc(c.label)}: Variance ${fmtAmt(st.variance)} (Review)</button>`;
            }
            return `<span class="text-amber-700 font-medium" title="Variance present in source Consolidation Run">${esc(c.label)}: Variance ${fmtAmt(st.variance)}</span>`;
        }).join(`<span class="text-slate-300">&middot;</span>`);

        return `
            <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600 pt-0.5">
                <div class="flex flex-wrap items-center gap-2">
                    <span class="font-semibold text-slate-700">Balance Check:</span>
                    ${items}
                </div>
                <span class="mp-tabular text-slate-500">${cols.length} Period${cols.length === 1 ? "" : "s"}</span>
            </div>
        `;
    }

    function renderSparklineSvg(values) {
        const pts = (values || []).filter(v => v !== null && v !== undefined && !isNaN(v)).map(Number);
        if (pts.length < 2) return `<span class="text-[11px] text-slate-500">—</span>`;
        const w = 68, h = 18, pad = 2;
        const minV = Math.min(...pts);
        const maxV = Math.max(...pts);
        const span = maxV - minV;
        const coords = pts.map((v, i) => {
            const x = pad + (i / (pts.length - 1)) * (w - pad * 2);
            const y = span < 1e-6 ? h / 2 : (h - pad) - ((v - minV) / span) * (h - pad * 2);
            return [x.toFixed(1), y.toFixed(1)];
        });
        const dAttr = coords.map((p, i) => `${i === 0 ? "M" : "L"}${p[0]},${p[1]}`).join(" ");
        const last = coords[coords.length - 1];
        const trendColor = pts[pts.length - 1] >= pts[0] ? "#00338D" : "#BE123C";
        const tip = `Chronological trend: ${pts.map(v => fmtAmt(v)).join(" -> ")}`;
        return `
            <svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" class="inline-block align-middle" aria-label="${esc(tip)}" title="${esc(tip)}">
                <path d="${dAttr}" fill="none" stroke="${trendColor}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
                <circle cx="${last[0]}" cy="${last[1]}" r="2" fill="${trendColor}"/>
            </svg>
        `;
    }

    function renderColumnHeaderPopover(col, idx, totalCols, isBS) {
        const isMissingCurrentStmt = col.source_type === "UPLOADED" && !col.statement_available;
        return `
            <div onclick="event.stopPropagation()" class="mp-popover absolute right-0 top-full mt-1 w-52 p-1.5 z-[70] text-left font-sans font-normal text-xs">
                ${col.source_type === "UPLOADED" ? `
                    <button type="button" onclick="window.mpActions.reopenReconcile('${esc(col.column_id)}')"
                        class="w-full text-left px-2.5 py-1.5 rounded-md hover:bg-slate-100 text-kpmg-navy font-medium cursor-pointer">
                        Review Reconciliation
                    </button>
                    ${isMissingCurrentStmt ? `
                        <button type="button" onclick="window.mpActions.openUploadForColumn('${esc(col.column_id)}', '${isBS ? "BS" : "PL"}')"
                            class="w-full text-left px-2.5 py-1.5 rounded-md hover:bg-blue-50 text-kpmg-blue font-semibold cursor-pointer">
                            Upload ${isBS ? "Balance Sheet" : "Profit & Loss"}
                        </button>
                    ` : ""}
                    <div class="h-[1px] bg-slate-100 my-1"></div>
                ` : ""}
                <button type="button" ${idx === 0 ? "disabled" : ""} onclick="window.mpActions.moveColumn('${esc(col.column_id)}', 'LEFT')"
                    class="w-full text-left px-2.5 py-1.5 rounded-md hover:bg-slate-100 text-slate-700 disabled:opacity-35 cursor-pointer">
                    Move Left
                </button>
                <button type="button" ${idx === totalCols - 1 ? "disabled" : ""} onclick="window.mpActions.moveColumn('${esc(col.column_id)}', 'RIGHT')"
                    class="w-full text-left px-2.5 py-1.5 rounded-md hover:bg-slate-100 text-slate-700 disabled:opacity-35 cursor-pointer">
                    Move Right
                </button>
                <div class="h-[1px] bg-slate-100 my-1"></div>
                <button type="button" onclick="window.mpActions.removeColumn('${esc(col.column_id)}')"
                    class="w-full text-left px-2.5 py-1.5 rounded-md hover:bg-rose-50 text-rose-700 font-medium cursor-pointer">
                    Remove Period
                </button>
            </div>
        `;
    }

    function renderAddPeriodPopover() {
        const currentRunIds = new Set((mpState.builtData.comparison.periods || []).map(p => p.run_id).filter(Boolean));
        const availableRuns = mpState.eligibleRuns.filter(r => !currentRunIds.has(r.run_id));

        return `
            <div onclick="event.stopPropagation()" class="mp-popover absolute right-0 top-full mt-1.5 w-80 p-3 z-[70] text-xs space-y-3">
                <div>
                    <button type="button" onclick="window.mpActions.openUploadNewPeriod()"
                        class="w-full p-2.5 rounded-lg border border-slate-200 hover:border-kpmg-blue hover:bg-blue-50/40 text-left transition flex items-center justify-between cursor-pointer">
                        <div>
                            <div class="font-bold text-kpmg-navy">Upload Statement File</div>
                            <div class="text-[11px] text-slate-500 mt-0.5">Excel, CSV, PDF, or Image (1 or multi-period)</div>
                        </div>
                        <svg class="w-4 h-4 text-kpmg-blue shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                    </button>
                </div>

                <div class="h-[1px] bg-slate-100"></div>

                <div class="space-y-2">
                    <div class="font-bold text-[11px] uppercase tracking-wider text-slate-500">Add Consolidation Runs</div>
                    ${availableRuns.length === 0 ? `
                        <div class="text-[11px] text-slate-500 py-2">All completed runs for this company are already included.</div>
                    ` : `
                        <div class="max-h-44 overflow-y-auto divide-y divide-slate-100 border border-slate-200 rounded-lg">
                            ${availableRuns.map(r => `
                                <label class="flex items-center space-x-2 px-2.5 py-2 hover:bg-slate-50 cursor-pointer">
                                    <input type="checkbox" ${mpState.pendingSelectedRuns.has(r.run_id) ? "checked" : ""}
                                        onchange="window.mpActions.togglePendingRun('${esc(r.run_id)}', this.checked)"
                                        class="w-3.5 h-3.5 accent-kpmg-blue cursor-pointer">
                                    <div class="min-w-0 flex-1">
                                        <div class="font-semibold text-kpmg-navy truncate">${esc(r.run_name)}</div>
                                        <div class="text-[10px] font-mono text-slate-500">${esc(r.run_date)} · v${r.version || 1}</div>
                                    </div>
                                </label>
                            `).join("")}
                        </div>
                        <button type="button" ${mpState.pendingSelectedRuns.size === 0 ? "disabled" : ""}
                            onclick="window.mpActions.commitPendingRuns()"
                            class="w-full h-8 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white font-semibold transition mp-btn-tactile cursor-pointer disabled:opacity-40">
                            Add Selected Runs (${mpState.pendingSelectedRuns.size})
                        </button>
                    `}
                </div>
            </div>
        `;
    }

    function renderVariancePopover(cols) {
        const comp = mpState.builtData.comparison;
        const mode = comp.variance_mode || "NONE";
        const colOpts = (selId) => cols.map(c =>
            `<option value="${esc(c.column_id)}" ${c.column_id === selId ? "selected" : ""}>${esc(c.label)}</option>`
        ).join("");
        const effTarget = comp.variance_target_col_id || (cols[0] && cols[0].column_id) || "";
        const effBase = comp.variance_base_col_id || (cols[1] && cols[1].column_id) || "";

        return `
            <div onclick="event.stopPropagation()" class="mp-popover absolute right-0 top-full mt-1.5 w-72 p-3 z-[70] text-xs space-y-2.5">
                <div class="font-bold text-[11px] uppercase tracking-wider text-slate-500">Variance Mode</div>
                <div class="space-y-1.5">
                    <label class="flex items-center space-x-2 cursor-pointer">
                        <input type="radio" name="mp-var-mode" ${mode === "NONE" ? "checked" : ""}
                            onchange="window.mpActions.setVarianceMode('NONE')" class="accent-kpmg-blue">
                        <span class="font-medium text-slate-800">Values Only (Clean Grid)</span>
                    </label>
                    <label class="flex items-center space-x-2 cursor-pointer">
                        <input type="radio" name="mp-var-mode" ${mode === "PAIRWISE" ? "checked" : ""}
                            onchange="window.mpActions.setVarianceMode('PAIRWISE')" class="accent-kpmg-blue">
                        <span class="font-medium text-slate-800">Compare Any 2 Periods (&Delta; &amp; %)</span>
                    </label>
                    <label class="flex items-center space-x-2 cursor-pointer">
                        <input type="radio" name="mp-var-mode" ${mode === "ADJACENT" ? "checked" : ""}
                            onchange="window.mpActions.setVarianceMode('ADJACENT')" class="accent-kpmg-blue">
                        <span class="font-medium text-slate-800">Period-over-Period Adjacent &Delta;</span>
                    </label>
                </div>
                ${mode === "PAIRWISE" && cols.length >= 2 ? `
                    <div class="pt-2 border-t border-slate-100 space-y-2">
                        <div>
                            <label class="block text-[11px] font-semibold text-slate-600 mb-1">Target Period</label>
                            <select onchange="window.mpActions.setVarianceCols(this.value, '${esc(effBase)}')"
                                class="w-full h-8 px-2 rounded border border-slate-300 text-xs bg-white">
                                ${colOpts(effTarget)}
                            </select>
                        </div>
                        <div>
                            <label class="block text-[11px] font-semibold text-slate-600 mb-1">Baseline Period</label>
                            <select onchange="window.mpActions.setVarianceCols('${esc(effTarget)}', this.value)"
                                class="w-full h-8 px-2 rounded border border-slate-300 text-xs bg-white">
                                ${colOpts(effBase)}
                            </select>
                        </div>
                    </div>
                ` : ""}
            </div>
        `;
    }

    function renderDisplayPopover() {
        const bd = mpState.builtData;
        const comp = bd.comparison;
        const allRuns = Boolean(bd.all_runs);
        const entities = bd.available_entities || [];

        return `
            <div onclick="event.stopPropagation()" class="mp-popover absolute right-0 top-full mt-1.5 w-72 p-3.5 z-[70] text-xs space-y-3">
                <div class="space-y-1">
                    <label class="block text-[11px] font-bold uppercase tracking-wider text-slate-500">Period Order</label>
                    <div class="grid grid-cols-2 gap-1.5">
                        <button type="button" onclick="window.mpActions.setDisplayOption({ sort_order: 'DESC' })"
                            class="h-7 rounded border text-[11px] font-semibold cursor-pointer ${comp.sort_order === "DESC" ? "bg-kpmg-blue border-kpmg-blue text-white" : "bg-white border-slate-200 text-slate-700 hover:bg-slate-50"}">
                            Newest First
                        </button>
                        <button type="button" onclick="window.mpActions.setDisplayOption({ sort_order: 'ASC' })"
                            class="h-7 rounded border text-[11px] font-semibold cursor-pointer ${comp.sort_order === "ASC" ? "bg-kpmg-blue border-kpmg-blue text-white" : "bg-white border-slate-200 text-slate-700 hover:bg-slate-50"}">
                            Oldest First
                        </button>
                    </div>
                </div>

                <div class="space-y-1">
                    <label class="block text-[11px] font-bold uppercase tracking-wider text-slate-500">Denomination</label>
                    <select onchange="window.mpActions.setDisplayOption({ denomination: this.value })"
                        class="w-full h-8 px-2 rounded border border-slate-300 text-xs bg-white">
                        ${DENOM_OPTIONS.map(d => `<option value="${d.value}" ${comp.denomination === d.value ? "selected" : ""}>${d.label}</option>`).join("")}
                    </select>
                </div>

                <div class="space-y-1">
                    <label class="block text-[11px] font-bold uppercase tracking-wider text-slate-500">Entity Scope</label>
                    <select ${!allRuns ? "disabled" : ""} onchange="window.mpActions.setDisplayOption({ entity_scope: this.value })"
                        class="w-full h-8 px-2 rounded border border-slate-300 text-xs bg-white disabled:bg-slate-100 disabled:text-slate-500">
                        <option value="CONSOLIDATED_NET" ${bd.effective_entity_scope === "CONSOLIDATED_NET" ? "selected" : ""}>Consolidated Net</option>
                        ${allRuns ? entities.map(e => `<option value="${esc(e)}" ${bd.effective_entity_scope === e ? "selected" : ""}>${esc(e)} Net</option>`).join("") : ""}
                    </select>
                    ${!allRuns ? `<p class="text-[10px] text-slate-500">Entity drill-down activates when all columns are Consolidation Runs.</p>` : ""}
                </div>

                <div class="pt-2 border-t border-slate-100 space-y-2">
                    <label class="flex items-center justify-between cursor-pointer">
                        <span class="font-medium text-slate-700">Hide all-zero rows</span>
                        <input type="checkbox" ${comp.hide_zero_rows ? "checked" : ""}
                            onchange="window.mpActions.setDisplayOption({ hide_zero_rows: this.checked })"
                            class="w-3.5 h-3.5 accent-kpmg-blue cursor-pointer">
                    </label>
                    <label class="flex items-center justify-between cursor-pointer">
                        <span class="font-medium text-slate-700">Trend sparklines (3+ periods)</span>
                        <input type="checkbox" ${comp.show_trend_sparklines ? "checked" : ""}
                            onchange="window.mpActions.setDisplayOption({ show_trend_sparklines: this.checked })"
                            class="w-3.5 h-3.5 accent-kpmg-blue cursor-pointer">
                    </label>
                </div>
            </div>
        `;
    }

    // -------------------------------------------------------------------------
    // UPLOAD & HITL RECONCILIATION WORKBENCH MODAL
    // -------------------------------------------------------------------------

    function renderUploadReconcileModal() {
        const isReconcile = mpState.modalStep === "RECONCILE";
        return `
            <div class="fixed inset-0 z-[75] bg-slate-900/65 backdrop-blur-sm flex items-center justify-center p-3 sm:p-5"
                 onclick="if(event.target===this) window.mpActions.closeModal()">
                <div class="mp-modal-card relative bg-white rounded-2xl border border-slate-200 w-full ${isReconcile ? "max-w-5xl h-[88vh]" : "max-w-xl"} flex flex-col overflow-hidden">
                    <div class="h-14 px-6 glass-kpmg-drawer-header text-white flex items-center justify-between flex-shrink-0">
                        <div class="flex items-center space-x-2.5">
                            <svg class="w-4 h-4 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
                            <span class="font-bold text-sm text-white">${isReconcile ? "Reconcile Uploaded Statements" : "Upload Custom Period Statement"}</span>
                        </div>
                        <button type="button" onclick="window.mpActions.closeModal()"
                            class="text-white/80 hover:text-white text-xl font-bold leading-none cursor-pointer" aria-label="Close modal">&times;</button>
                    </div>

                    ${isReconcile ? renderReconcileModalBody() : renderUploadStepBody()}
                </div>
            </div>
        `;
    }

    function renderUploadStepBody() {
        const uploadedCols = (mpState.builtData && mpState.builtData.comparison.periods || []).filter(p => p.source_type === "UPLOADED");
        return `
            <div class="p-6 space-y-4 text-xs overflow-y-auto flex-1">
                ${mpState.modalError ? `<div class="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 font-medium">${esc(mpState.modalError)}</div>` : ""}

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Statement Type</label>
                        <select onchange="window.mpActions.setUploadField('uploadStatementHint', this.value)"
                            class="w-full h-9 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-xs font-medium text-slate-800">
                            <option value="AUTO" ${mpState.uploadStatementHint === "AUTO" ? "selected" : ""}>Auto-detect (BS, P&amp;L, or Both Tabs)</option>
                            <option value="BS" ${mpState.uploadStatementHint === "BS" ? "selected" : ""}>Balance Sheet</option>
                            <option value="PL" ${mpState.uploadStatementHint === "PL" ? "selected" : ""}>Profit &amp; Loss</option>
                        </select>
                    </div>
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Source Unit Scale</label>
                        <select onchange="window.mpActions.setUploadField('uploadSourceScale', this.value)"
                            class="w-full h-9 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-xs font-medium text-slate-800">
                            <option value="auto" ${mpState.uploadSourceScale === "auto" ? "selected" : ""}>Auto-detect from sheet header</option>
                            ${DENOM_OPTIONS.map(d => `<option value="${d.value}" ${mpState.uploadSourceScale === d.value ? "selected" : ""}>${d.label}</option>`).join("")}
                        </select>
                    </div>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Period Label (Optional)</label>
                        <input type="text" value="${esc(mpState.uploadPeriodLabel)}" placeholder="Auto-read or e.g. 31 Mar 2025"
                            oninput="window.mpActions.setUploadField('uploadPeriodLabel', this.value)"
                            class="w-full h-9 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-xs text-slate-800 focus:bg-white focus:border-kpmg-blue focus:outline-none">
                    </div>
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Cutoff Date (Optional)</label>
                        <input type="date" value="${esc(mpState.uploadCutoffDate)}"
                            onchange="window.mpActions.setUploadField('uploadCutoffDate', this.value)"
                            class="w-full h-9 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-xs font-mono text-slate-800 focus:bg-white focus:border-kpmg-blue focus:outline-none">
                    </div>
                </div>

                ${uploadedCols.length > 0 ? `
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Destination Period Slot</label>
                        <select onchange="window.mpActions.setUploadField('uploadTargetColumnId', this.value)"
                            class="w-full h-9 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-xs text-slate-800">
                            <option value="" ${!mpState.uploadTargetColumnId ? "selected" : ""}>Create New Period Column(s)</option>
                            ${uploadedCols.map(u => `<option value="${esc(u.column_id)}" ${mpState.uploadTargetColumnId === u.column_id ? "selected" : ""}>Attach to existing period: ${esc(u.label)}</option>`).join("")}
                        </select>
                    </div>
                ` : ""}

                <div id="mp-upload-dropzone" class="luxury-dropzone p-7 text-center cursor-pointer"
                    onclick="document.getElementById('mp-upload-file-input').click()">
                    <svg class="mx-auto h-9 w-9 text-kpmg-blue" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"/></svg>
                    <p class="mt-2 text-xs font-semibold text-kpmg-navy">
                        ${mpState.uploadSelectedFile ? esc(mpState.uploadSelectedFile.name) : "Drop Balance Sheet or P&L file here, or click to browse"}
                    </p>
                    <p class="text-[11px] text-slate-500 mt-0.5">Supports .xlsx, .xls, .csv, .pdf, .png, .jpg, .webp (single or multi-period columns)</p>
                    <input id="mp-upload-file-input" type="file" accept=".xlsx,.xls,.csv,.pdf,.png,.jpg,.jpeg,.webp" class="hidden"
                        onclick="event.stopPropagation()" onchange="window.mpActions.onFilePicked(this)">
                </div>

                <div class="pt-3 flex items-center justify-end space-x-2 border-t border-slate-100">
                    <button type="button" onclick="window.mpActions.closeModal()"
                        class="h-9 px-4 rounded-lg bg-white border border-slate-300 text-slate-700 font-medium hover:bg-slate-50 cursor-pointer">Cancel</button>
                    <button type="button" id="mp-btn-analyze-upload" onclick="window.mpActions.analyzeUpload()"
                        ${!mpState.uploadSelectedFile || mpState.modalIsLoading ? "disabled" : ""}
                        class="h-9 px-5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white font-semibold transition mp-btn-tactile cursor-pointer disabled:opacity-45">
                        ${mpState.modalIsLoading ? "Analyzing Statements..." : "Analyze & Reconcile"}
                    </button>
                </div>
            </div>
        `;
    }

    function renderReconcileModalBody() {
        const previews = mpState.previewStatements || [];
        const cur = previews[mpState.activePreviewIdx] || previews[0];
        if (!cur) return `<div class="p-8 text-center text-xs text-slate-500">No statement data to reconcile.</div>`;

        const stType = cur.statement_type === "PL" ? "PL" : "BS";
        const lines = cur.lines || [];
        const attentionLines = lines.filter(l => l.status === "SECTION_CONFLICT" || l.status === "NEW_LINE");
        const matchedLines = lines.filter(l => l.status === "MATCHED");
        const visibleLines = mpState.hitlFilter === "ATTENTION"
            ? attentionLines
            : (mpState.hitlFilter === "MATCHED" ? matchedLines : lines);

        const recon = computeClientReconciliation(cur);
        const catalog = (mpState.previewCatalogs[stType] || []).concat(
            (mpState.previewCustomLines || []).filter(c => c.statement_type === stType)
        );
        const sectionsList = getSectionsForStmt(stType);

        // Tabs for multi-sheet / multi-period uploads
        const tabsHtml = previews.length > 1 ? `
            <div class="px-5 py-2 bg-slate-100/70 border-b border-slate-200 flex items-center gap-2 overflow-x-auto flex-shrink-0">
                ${previews.map((p, idx) => {
                    const attnCount = (p.lines || []).filter(l => l.status !== "MATCHED").length;
                    const active = idx === mpState.activePreviewIdx;
                    return `
                        <button type="button" onclick="window.mpActions.switchPreviewTab(${idx})"
                            class="px-3 py-1.5 rounded-lg text-xs font-semibold shrink-0 transition cursor-pointer ${active ? "bg-kpmg-blue text-white shadow-xs" : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-50"}">
                            <span>${esc(p.period_label)} · ${p.statement_type === "PL" ? "P&L" : "Balance Sheet"}</span>
                            ${attnCount > 0 ? `<span class="ml-1.5 px-1.5 py-0.2 rounded-full text-[10px] ${active ? "bg-white/20 text-white" : "bg-amber-100 text-amber-800"}">${attnCount}</span>` : ""}
                        </button>
                    `;
                }).join("")}
            </div>
        ` : "";

        // Build clean line cards
        const linesHtml = visibleLines.length === 0 ? `
            <div class="p-8 text-center rounded-xl border border-emerald-200 bg-emerald-50/40 text-xs text-emerald-900 space-y-1">
                <div class="font-bold">All ${matchedLines.length} lines matched cleanly in their standard sections</div>
                <div class="text-emerald-800/80">Switch to <strong>Matched (${matchedLines.length})</strong> above to inspect or adjust any mapping, or click <strong>Apply to Comparison</strong> below.</div>
            </div>
        ` : visibleLines.map(ln => renderHitlLineRow(ln, cur, catalog, sectionsList)).join("");

        return `
            ${tabsHtml}

            <!-- Period Metadata & Scale Strip -->
            <div class="px-6 py-3 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3 flex-shrink-0 text-xs">
                <div class="flex flex-wrap items-center gap-3">
                    <div class="flex items-center space-x-1.5">
                        <span class="text-slate-500 font-medium">Label:</span>
                        <input type="text" value="${esc(cur.period_label)}"
                            onchange="window.mpActions.updatePreviewMeta('period_label', this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white font-semibold text-kpmg-navy w-36">
                    </div>
                    <div class="flex items-center space-x-1.5">
                        <span class="text-slate-500 font-medium">Cutoff:</span>
                        <input type="date" value="${esc(cur.cutoff_date || "")}"
                            onchange="window.mpActions.updatePreviewMeta('cutoff_date', this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white font-mono text-slate-800">
                    </div>
                    <div class="flex items-center space-x-1.5">
                        <span class="text-slate-500 font-medium">Source Scale:</span>
                        <select onchange="window.mpActions.updatePreviewScale(this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white font-medium text-kpmg-navy">
                            ${DENOM_OPTIONS.map(d => `<option value="${d.value}" ${cur.source_scale === d.value ? "selected" : ""}>${d.label}</option>`).join("")}
                        </select>
                    </div>
                </div>

                <!-- Progressive Filter Pills -->
                <div class="flex items-center space-x-1 bg-white p-0.5 rounded-lg border border-slate-200">
                    <button type="button" onclick="window.mpActions.setHitlFilter('ATTENTION')"
                        class="px-2.5 h-6 rounded-md text-[11px] font-semibold cursor-pointer ${mpState.hitlFilter === "ATTENTION" ? "bg-kpmg-blue text-white" : "text-slate-600 hover:bg-slate-100"}">
                        Needs Attention (${attentionLines.length})
                    </button>
                    <button type="button" onclick="window.mpActions.setHitlFilter('MATCHED')"
                        class="px-2.5 h-6 rounded-md text-[11px] font-semibold cursor-pointer ${mpState.hitlFilter === "MATCHED" ? "bg-kpmg-blue text-white" : "text-slate-600 hover:bg-slate-100"}">
                        Matched (${matchedLines.length})
                    </button>
                    <button type="button" onclick="window.mpActions.setHitlFilter('ALL')"
                        class="px-2.5 h-6 rounded-md text-[11px] font-semibold cursor-pointer ${mpState.hitlFilter === "ALL" ? "bg-kpmg-blue text-white" : "text-slate-600 hover:bg-slate-100"}">
                        All (${lines.length})
                    </button>
                </div>
            </div>

            <!-- Scrollable Line Items Body -->
            <div class="flex-1 overflow-y-auto p-5 space-y-2.5 bg-slate-50/40">
                ${mpState.modalError ? `<div class="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs font-medium">${esc(mpState.modalError)}</div>` : ""}
                ${linesHtml}
            </div>

            <!-- Live Non-Blocking Totals Integrity Footer -->
            <div class="px-6 py-3 bg-white border-t border-slate-200 flex flex-wrap items-center justify-between gap-3 flex-shrink-0 text-xs">
                <div class="flex flex-wrap items-center gap-4">
                    ${stType === "BS" ? `
                        <div>
                            <span class="text-slate-500">Extracted Assets (Base Units):</span>
                            <strong class="mp-tabular text-kpmg-navy ml-1">${fmtAmt(recon.total_assets)}</strong>
                        </div>
                        <div>
                            <span class="text-slate-500">Equity &amp; Liabilities:</span>
                            <strong class="mp-tabular text-kpmg-navy ml-1">${fmtAmt(recon.total_eq_liab)}</strong>
                        </div>
                        <span class="px-2 py-0.5 rounded font-semibold ${recon.has_warning ? "bg-amber-50 text-amber-800 border border-amber-200" : "bg-teal-50 text-teal-800 border border-teal-200"}">
                            ${recon.has_warning ? `Variance: ${fmtAmt(recon.max_variance)} (Non-blocking — editable later)` : "Totals Reconciled"}
                        </span>
                    ` : `
                        <div>
                            <span class="text-slate-500">Income (Base Units):</span>
                            <strong class="mp-tabular text-kpmg-navy ml-1">${fmtAmt(recon.total_income)}</strong>
                        </div>
                        <div>
                            <span class="text-slate-500">Expenses:</span>
                            <strong class="mp-tabular text-kpmg-navy ml-1">${fmtAmt(recon.total_exp)}</strong>
                        </div>
                        <div>
                            <span class="text-slate-500">PAT:</span>
                            <strong class="mp-tabular text-kpmg-navy ml-1">${fmtAmt(recon.pat)}</strong>
                        </div>
                        <span class="px-2 py-0.5 rounded font-semibold ${recon.has_warning ? "bg-amber-50 text-amber-800 border border-amber-200" : "bg-teal-50 text-teal-800 border border-teal-200"}">
                            ${recon.has_warning ? `Variance vs Sheet Total: ${fmtAmt(recon.max_variance)}` : "Totals Reconciled"}
                        </span>
                    `}
                </div>

                <div class="flex items-center space-x-2">
                    <button type="button" onclick="window.mpActions.closeModal()"
                        class="h-8 px-4 rounded-lg bg-white border border-slate-300 text-slate-700 font-medium hover:bg-slate-50 cursor-pointer">Cancel</button>
                    <button type="button" onclick="window.mpActions.commitReconciledUpload()" ${mpState.modalIsLoading ? "disabled" : ""}
                        class="h-8 px-5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white font-semibold transition mp-btn-tactile cursor-pointer disabled:opacity-45">
                        ${mpState.modalIsLoading ? "Applying..." : "Apply to Comparison"}
                    </button>
                </div>
            </div>
        `;
    }

    function renderHitlLineRow(ln, stmtPreview, catalog, sectionsList) {
        const stType = stmtPreview.statement_type === "PL" ? "PL" : "BS";
        const periodLbl = stmtPreview.period_label || "Uploaded Period";
        const isConflict = ln.status === "SECTION_CONFLICT";
        const isNew = ln.status === "NEW_LINE";

        // Two-Path Provenance Pill (Strictly Deterministic vs AI Agent)
        const provBadge = ln.match_method === "DETERMINISTIC"
            ? `<span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-700">Deterministic</span>`
            : (ln.match_method === "AI_AGENT"
                ? `<span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-blue-50 text-kpmg-blue">AI Agent · ${Math.round((ln.confidence || 0) * 100)}%</span>`
                : `<span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-800">Unmatched Line</span>`);

        if (isConflict) {
            const canonLbl = getSectionLabel(stType, ln.canonical_section_key);
            const upLbl = getSectionLabel(stType, ln.uploaded_section_key);
            const act = ln.resolution_action || "ALIGN_CANONICAL_SECTION";
            return `
                <div class="p-3.5 rounded-xl bg-white border border-amber-300 shadow-2xs space-y-2.5 text-xs">
                    <div class="flex items-start justify-between gap-3">
                        <div class="min-w-0">
                            <div class="flex items-center space-x-2 flex-wrap">
                                <span class="font-bold text-kpmg-navy">${esc(ln.raw_title)}</span>
                                <span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-800 border border-amber-200">Classification Mismatch</span>
                                ${provBadge}
                            </div>
                            <p class="text-[11px] text-slate-600 mt-1">
                                Standard group classification: <strong>${esc(canonLbl)}</strong> &middot; ${esc(periodLbl)} file: <strong>${esc(upLbl)}</strong>
                            </p>
                        </div>
                        <div class="text-right shrink-0">
                            <div class="mp-tabular font-bold text-kpmg-navy">${fmtAmt(ln.amount_normalized)}</div>
                            <div class="text-[10px] text-slate-500">Base Units</div>
                        </div>
                    </div>

                    <div class="grid grid-cols-1 md:grid-cols-3 gap-2">
                        <label class="mp-choice-pill ${act === "ALIGN_CANONICAL_SECTION" ? "is-selected" : ""}">
                            <input type="radio" name="conf_${esc(ln.line_id)}" ${act === "ALIGN_CANONICAL_SECTION" ? "checked" : ""}
                                onchange="window.mpActions.setLineResolution('${esc(ln.line_id)}', 'ALIGN_CANONICAL_SECTION', '${esc(ln.canonical_section_key)}', '${esc(ln.matched_tag || "")}')"
                                class="mt-0.5 accent-kpmg-blue">
                            <div>
                                <div class="font-semibold text-kpmg-navy">Align under ${esc(canonLbl)}</div>
                                <div class="text-[10px] text-slate-500">Consolidated standard basis</div>
                            </div>
                        </label>
                        <label class="mp-choice-pill ${act === "ALIGN_UPLOADED_SECTION" ? "is-selected" : ""}">
                            <input type="radio" name="conf_${esc(ln.line_id)}" ${act === "ALIGN_UPLOADED_SECTION" ? "checked" : ""}
                                onchange="window.mpActions.setLineResolution('${esc(ln.line_id)}', 'ALIGN_UPLOADED_SECTION', '${esc(ln.uploaded_section_key)}', '${esc(ln.matched_tag || "")}')"
                                class="mt-0.5 accent-kpmg-blue">
                            <div>
                                <div class="font-semibold text-kpmg-navy">Align under ${esc(upLbl)}</div>
                                <div class="text-[10px] text-slate-500">${esc(periodLbl)} basis (comparison only)</div>
                            </div>
                        </label>
                        <label class="mp-choice-pill ${act === "DISPLAY_SEPARATELY" ? "is-selected" : ""}">
                            <input type="radio" name="conf_${esc(ln.line_id)}" ${act === "DISPLAY_SEPARATELY" ? "checked" : ""}
                                onchange="window.mpActions.setLineResolution('${esc(ln.line_id)}', 'DISPLAY_SEPARATELY', '${esc(ln.uploaded_section_key)}', '')"
                                class="mt-0.5 accent-kpmg-blue">
                            <div>
                                <div class="font-semibold text-kpmg-navy">Display Separately</div>
                                <div class="text-[10px] text-slate-500">Keep in respective sections</div>
                            </div>
                        </label>
                    </div>
                </div>
            `;
        }

        // NEW_LINE or MATCHED row
        const act = ln.resolution_action || (isNew ? "INCLUDE_NEW_LINE" : "MAP_TO_EXISTING");
        const catOpts = catalog.map(c =>
            `<option value="${esc(c.tag)}" ${ln.target_line_tag === c.tag ? "selected" : ""}>${esc(c.title)} (${esc(c.section_label || getSectionLabel(stType, c.section_key))})</option>`
        ).join("");
        const secOpts = sectionsList.map(s =>
            `<option value="${esc(s.key)}" ${ln.target_section_key === s.key ? "selected" : ""}>${esc(s.label)}</option>`
        ).join("");

        return `
            <div class="p-3 rounded-xl bg-white border border-slate-200 shadow-2xs flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs">
                <div class="min-w-0 flex-1">
                    <div class="flex items-center space-x-2 flex-wrap">
                        <span class="font-bold text-kpmg-navy">${esc(ln.raw_title)}</span>
                        ${isNew
                            ? `<span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-teal-50 text-teal-800 border border-teal-200">New Line Item</span>`
                            : `<span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-800">Aligned &rarr; ${esc(ln.matched_title || "")}</span>`}
                        ${provBadge}
                    </div>
                    <div class="text-[11px] text-slate-500 mt-0.5">${esc(ln.reasoning || `Detected in ${ln.raw_section_hint}`)}</div>
                </div>

                <div class="flex flex-wrap items-center gap-2 shrink-0">
                    <span class="mp-tabular font-bold text-kpmg-navy mr-1">${fmtAmt(ln.amount_normalized)}</span>
                    <select onchange="window.mpActions.onLineActionTypeChange('${esc(ln.line_id)}', this.value)"
                        class="h-7 px-2 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-kpmg-navy">
                        <option value="INCLUDE_NEW_LINE" ${act === "INCLUDE_NEW_LINE" ? "selected" : ""}>Include in Section</option>
                        <option value="MAP_TO_EXISTING" ${act === "MAP_TO_EXISTING" ? "selected" : ""}>Map to Existing Line</option>
                        <option value="IGNORE" ${act === "IGNORE" ? "selected" : ""}>Exclude Line</option>
                    </select>

                    ${act === "INCLUDE_NEW_LINE" ? `
                        <select onchange="window.mpActions.setLineSection('${esc(ln.line_id)}', this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-slate-800">
                            ${secOpts}
                        </select>
                    ` : (act === "MAP_TO_EXISTING" ? `
                        <select onchange="window.mpActions.setLineTargetTag('${esc(ln.line_id)}', this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-slate-800 max-w-[230px]">
                            ${catOpts}
                        </select>
                    ` : "")}
                </div>
            </div>
        `;
    }

    function computeClientReconciliation(stmtPreview) {
        const stType = stmtPreview.statement_type === "PL" ? "PL" : "BS";
        const catalog = mpState.previewCatalogs[stType] || [];
        const sums = {};
        for (const ln of (stmtPreview.lines || [])) {
            if (ln.resolution_action === "IGNORE") continue;
            let sec = ln.target_section_key || ln.uploaded_section_key || "";
            if (ln.status === "SECTION_CONFLICT") {
                sec = ln.resolution_action === "ALIGN_CANONICAL_SECTION"
                    ? (ln.canonical_section_key || sec)
                    : (ln.uploaded_section_key || sec);
            } else if (ln.resolution_action === "MAP_TO_EXISTING" && ln.target_line_tag) {
                const hit = catalog.find(c => c.tag === ln.target_line_tag);
                if (hit) sec = hit.section_key;
            }
            sums[sec] = (sums[sec] || 0) + Number(ln.amount_normalized || 0);
        }

        const rep = stmtPreview.reported_totals || {};
        if (stType === "BS") {
            const totalAssets = (sums.H_NCA || 0) + (sums.H_CA || 0);
            const totalEqLiab = (sums.H_EQUITY || 0) + (sums.H_NCL || 0) + (sums.H_CL || 0);
            const bsVar = Math.abs(totalAssets - totalEqLiab);
            let printedVar = 0;
            if (rep.TOTAL_ASSETS !== undefined) printedVar = Math.max(printedVar, Math.abs(totalAssets - Number(rep.TOTAL_ASSETS)));
            if (rep.TOTAL_EQUITY_LIAB !== undefined) printedVar = Math.max(printedVar, Math.abs(totalEqLiab - Number(rep.TOTAL_EQUITY_LIAB)));
            const maxVar = Math.max(bsVar, printedVar);
            return {
                total_assets: totalAssets,
                total_eq_liab: totalEqLiab,
                max_variance: maxVar,
                has_warning: maxVar >= 0.05,
            };
        } else {
            const inc = sums.H_INC || 0;
            const exp = sums.H_EXP || 0;
            const pat = (inc - exp) - (sums.H_TAX || 0);
            let printedVar = 0;
            if (rep.PAT !== undefined) printedVar = Math.max(printedVar, Math.abs(pat - Number(rep.PAT)));
            if (rep.TOTAL_INCOME !== undefined) printedVar = Math.max(printedVar, Math.abs(inc - Number(rep.TOTAL_INCOME)));
            return {
                total_income: inc,
                total_exp: exp,
                pat,
                max_variance: printedVar,
                has_warning: printedVar >= 0.05,
            };
        }
    }

    function bindDropzone() {
        const dz = document.getElementById("mp-upload-dropzone");
        if (!dz || dz.dataset.bound) return;
        dz.dataset.bound = "1";
        dz.addEventListener("dragover", (e) => {
            e.preventDefault();
            dz.classList.add("border-kpmg-blue", "bg-blue-50/40");
        });
        dz.addEventListener("dragleave", () => {
            dz.classList.remove("border-kpmg-blue", "bg-blue-50/40");
        });
        dz.addEventListener("drop", (e) => {
            e.preventDefault();
            dz.classList.remove("border-kpmg-blue", "bg-blue-50/40");
            if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                mpState.uploadSelectedFile = e.dataTransfer.files[0];
                mpState.modalError = "";
                renderWorkspace();
            }
        });
    }

    // -------------------------------------------------------------------------
    // EXPOSED UI ACTIONS
    // -------------------------------------------------------------------------

    function closeUploadModal() {
        mpState.modalOpen = false;
        mpState.modalIsLoading = false;
        mpState.modalError = "";
        mpState.uploadSelectedFile = null;
        renderWorkspace();
    }

    window.mpActions = {
        onHubSearch(val) {
            mpState.hubSearch = val || "";
            renderWorkspace();
        },
        onHubCompanyFilter(cid) {
            mpState.selectedCompanyId = cid || "";
            renderWorkspace();
        },
        enterSetup() {
            mpState.mode = "SETUP";
            mpState.setupTitle = "";
            mpState.setupSelectedRuns = new Set();
            mpState.setupLaunchUploadAfter = false;
            if (!mpState.selectedCompanyId && mpState.companies.length > 0) {
                mpState.selectedCompanyId = mpState.companies[0].company_id;
            }
            refreshEligibleRuns(mpState.selectedCompanyId).then(() => renderWorkspace());
        },
        onSetupTitleInput(val) {
            mpState.setupTitle = val || "";
        },
        backToHub() {
            mpState.mode = "HUB";
            mpState.activeComparisonId = null;
            mpState.openPopover = null;
            mpState.editingTitle = false;
            try { localStorage.removeItem("fs_conso_mp_active_comparison_id"); } catch (_) {}
            bootstrapData().then(() => {
                mpState.mode = "HUB";
                renderWorkspace();
            });
        },
        async onSetupCompanyChange(cid) {
            mpState.selectedCompanyId = cid;
            mpState.setupSelectedRuns = new Set();
            await refreshEligibleRuns(cid);
            renderWorkspace();
        },
        toggleSetupRun(runId, checked) {
            if (checked) mpState.setupSelectedRuns.add(runId);
            else mpState.setupSelectedRuns.delete(runId);
            renderWorkspace();
        },
        clearSetupRuns() {
            mpState.setupSelectedRuns.clear();
            renderWorkspace();
        },
        toggleSetupUploadAfter(checked) {
            mpState.setupLaunchUploadAfter = Boolean(checked);
        },
        async createComparison() {
            const titleEl = document.getElementById("mp-setup-title");
            const titleVal = (titleEl ? titleEl.value.trim() : "") || mpState.setupTitle.trim();
            const runIds = Array.from(mpState.setupSelectedRuns);
            try {
                const res = await fetch("/api/multi-period/comparisons", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        company_id: mpState.selectedCompanyId,
                        title: titleVal || null,
                        run_ids: runIds,
                    }),
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    alert(data.detail || "Unable to create comparison.");
                    return;
                }
                mpState.activeComparisonId = data.comparison_id;
                mpState.builtData = data;
                mpState.mode = "CANVAS";
                try { localStorage.setItem("fs_conso_mp_active_comparison_id", data.comparison_id); } catch (_) {}
                const cmpRes = await fetch("/api/multi-period/comparisons");
                const cmpList = await cmpRes.json();
                mpState.comparisonsList = cmpList.comparisons || [];
                if (mpState.setupLaunchUploadAfter) {
                    window.mpActions.openUploadNewPeriod();
                } else {
                    renderWorkspace();
                }
            } catch (err) {
                alert("Error creating comparison: " + (err.message || err));
            }
        },
        openComparison(id) {
            openComparison(id, true);
        },
        async deleteComparison(id, companyId) {
            if (!confirm("Delete this saved Multi-Period comparison? Source Consolidation Runs will not be affected.")) return;
            await fetch(`/api/multi-period/comparisons/${encodeURIComponent(id)}?company_id=${encodeURIComponent(companyId)}`, {
                method: "DELETE",
            });
            try {
                if (localStorage.getItem("fs_conso_mp_active_comparison_id") === id) {
                    localStorage.removeItem("fs_conso_mp_active_comparison_id");
                }
            } catch (_) {}
            mpState.comparisonsList = mpState.comparisonsList.filter(c => c.comparison_id !== id);
            renderWorkspace();
        },
        switchStmtTab(tab) {
            if (typeof window.hideFormula === "function") window.hideFormula();
            mpState.activeStatementTab = tab;
            mpState.openPopover = null;
            renderWorkspace();
        },
        toggleSectionCollapse(tag) {
            const key = `${mpState.activeStatementTab}:${tag}`;
            if (mpState.collapsedSections.has(key)) mpState.collapsedSections.delete(key);
            else mpState.collapsedSections.add(key);
            renderWorkspace();
        },
        togglePopover(name) {
            mpState.openPopover = mpState.openPopover === name ? null : name;
            if (mpState.openPopover === "ADD_PERIOD") {
                mpState.pendingSelectedRuns.clear();
            }
            renderWorkspace();
        },
        togglePendingRun(runId, checked) {
            if (checked) mpState.pendingSelectedRuns.add(runId);
            else mpState.pendingSelectedRuns.delete(runId);
            renderWorkspace();
        },
        async commitPendingRuns() {
            const ids = Array.from(mpState.pendingSelectedRuns);
            mpState.openPopover = null;
            mpState.pendingSelectedRuns.clear();
            await patchActiveComparison({ add_run_ids: ids });
        },
        async moveColumn(colId, dir) {
            mpState.openPopover = null;
            await patchActiveComparison({ move_column_id: colId, move_direction: dir });
        },
        async removeColumn(colId) {
            mpState.openPopover = null;
            await patchActiveComparison({ remove_column_id: colId });
        },
        async setVarianceMode(mode) {
            await patchActiveComparison({ variance_mode: mode });
        },
        async setVarianceCols(targetId, baseId) {
            await patchActiveComparison({
                variance_mode: "PAIRWISE",
                variance_target_col_id: targetId,
                variance_base_col_id: baseId,
            });
        },
        async setDisplayOption(opts) {
            await patchActiveComparison(opts);
        },
        startInlineTitle() {
            mpState.editingTitle = true;
            renderWorkspace();
            const inp = document.getElementById("mp-inline-title-input");
            if (inp) { inp.focus(); inp.select(); }
        },
        cancelInlineTitle() {
            mpState.editingTitle = false;
            renderWorkspace();
        },
        async saveInlineTitle(val) {
            mpState.editingTitle = false;
            const clean = String(val || "").trim();
            if (clean && mpState.builtData && clean !== mpState.builtData.comparison.title) {
                await patchActiveComparison({ title: clean });
            } else {
                renderWorkspace();
            }
        },
        openUploadNewPeriod() {
            mpState.openPopover = null;
            mpState.modalOpen = true;
            mpState.modalStep = "UPLOAD";
            mpState.modalError = "";
            mpState.uploadTargetColumnId = "";
            mpState.uploadStatementHint = "AUTO";
            mpState.uploadSourceScale = "auto";
            mpState.uploadPeriodLabel = "";
            mpState.uploadCutoffDate = "";
            mpState.uploadSelectedFile = null;
            renderWorkspace();
        },
        openUploadForColumn(colId, stmtHint) {
            mpState.openPopover = null;
            mpState.modalOpen = true;
            mpState.modalStep = "UPLOAD";
            mpState.modalError = "";
            mpState.uploadTargetColumnId = colId;
            mpState.uploadStatementHint = stmtHint || "AUTO";
            mpState.uploadSourceScale = "auto";
            mpState.uploadPeriodLabel = "";
            mpState.uploadCutoffDate = "";
            mpState.uploadSelectedFile = null;
            renderWorkspace();
        },
        closeModal: closeUploadModal,
        setUploadField(field, val) {
            mpState[field] = val;
        },
        onFilePicked(input) {
            if (input.files && input.files.length > 0) {
                mpState.uploadSelectedFile = input.files[0];
                mpState.modalError = "";
                renderWorkspace();
            }
        },
        async analyzeUpload() {
            if (!mpState.uploadSelectedFile || !mpState.activeComparisonId) return;
            mpState.modalIsLoading = true;
            mpState.modalError = "";
            renderWorkspace();

            try {
                const fd = new FormData();
                fd.append("file", mpState.uploadSelectedFile);
                fd.append("company_id", mpState.builtData.comparison.company_id);
                fd.append("statement_type_hint", mpState.uploadStatementHint);
                fd.append("source_scale", mpState.uploadSourceScale);
                if (mpState.uploadPeriodLabel.trim()) fd.append("period_label", mpState.uploadPeriodLabel.trim());
                if (mpState.uploadCutoffDate.trim()) fd.append("cutoff_date", mpState.uploadCutoffDate.trim());
                fd.append("use_ai", "true");

                const res = await fetch(`/api/multi-period/comparisons/${encodeURIComponent(mpState.activeComparisonId)}/upload-preview`, {
                    method: "POST",
                    body: fd,
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    mpState.modalError = data.detail || "Unable to parse uploaded statement.";
                    mpState.modalIsLoading = false;
                    renderWorkspace();
                    return;
                }
                mpState.previewStatements = (data.statements || []).map(s => ({
                    ...s,
                    target_column_id: mpState.uploadTargetColumnId || null,
                }));
                mpState.previewCatalogs = data.catalogs || { BS: [], PL: [] };
                mpState.previewCustomLines = data.existing_custom_lines || [];
                mpState.activePreviewIdx = 0;
                const first = mpState.previewStatements[0];
                const hasAttn = first && (first.lines || []).some(l => l.status !== "MATCHED");
                mpState.hitlFilter = hasAttn ? "ATTENTION" : "ALL";
                mpState.modalStep = "RECONCILE";
                mpState.modalIsLoading = false;
                renderWorkspace();
            } catch (err) {
                mpState.modalError = "Network error while analyzing upload: " + (err.message || err);
                mpState.modalIsLoading = false;
                renderWorkspace();
            }
        },
        async reopenReconcile(colId) {
            mpState.openPopover = null;
            if (!mpState.activeComparisonId) return;
            try {
                const res = await fetch(
                    `/api/multi-period/comparisons/${encodeURIComponent(mpState.activeComparisonId)}/period/${encodeURIComponent(colId)}/reconcile?company_id=${encodeURIComponent(mpState.builtData.comparison.company_id)}`
                );
                const data = await res.json();
                if (!res.ok || !data.success) return;
                mpState.previewStatements = data.statements || [];
                mpState.previewCatalogs = data.catalogs || { BS: [], PL: [] };
                mpState.previewCustomLines = data.existing_custom_lines || [];
                mpState.activePreviewIdx = 0;
                const first = mpState.previewStatements[0];
                const hasAttn = first && (first.lines || []).some(l => l.status !== "MATCHED");
                mpState.hitlFilter = hasAttn ? "ATTENTION" : "ALL";
                mpState.modalOpen = true;
                mpState.modalStep = "RECONCILE";
                mpState.modalError = "";
                renderWorkspace();
            } catch (err) {
                console.error("Failed to reopen reconciliation:", err);
            }
        },
        switchPreviewTab(idx) {
            mpState.activePreviewIdx = idx;
            const cur = mpState.previewStatements[idx];
            const hasAttn = cur && (cur.lines || []).some(l => l.status !== "MATCHED");
            mpState.hitlFilter = hasAttn ? "ATTENTION" : "ALL";
            renderWorkspace();
        },
        setHitlFilter(f) {
            mpState.hitlFilter = f;
            renderWorkspace();
        },
        updatePreviewMeta(key, val) {
            const cur = mpState.previewStatements[mpState.activePreviewIdx];
            if (cur) cur[key] = val;
        },
        updatePreviewScale(newScale) {
            const cur = mpState.previewStatements[mpState.activePreviewIdx];
            if (!cur) return;
            const newFactor = getDenomFactor(newScale);
            cur.source_scale = newScale;
            cur.scale_factor = newFactor;
            (cur.lines || []).forEach(ln => {
                ln.amount_normalized = Math.round((Number(ln.amount_raw || 0) * newFactor) * 100) / 100;
            });
            const rawTots = cur.reported_totals_raw || {};
            const nextRep = {};
            Object.keys(rawTots).forEach(k => {
                nextRep[k] = Math.round((Number(rawTots[k]) * newFactor) * 100) / 100;
            });
            if (Object.keys(nextRep).length > 0) {
                cur.reported_totals = nextRep;
            }
            renderWorkspace();
        },
        setLineResolution(lineId, action, targetSec, targetTag) {
            const cur = mpState.previewStatements[mpState.activePreviewIdx];
            if (!cur) return;
            const ln = (cur.lines || []).find(l => l.line_id === lineId);
            if (!ln) return;
            ln.resolution_action = action;
            if (targetSec) ln.target_section_key = targetSec;
            if (targetTag) ln.target_line_tag = targetTag;
            renderWorkspace();
        },
        onLineActionTypeChange(lineId, action) {
            const cur = mpState.previewStatements[mpState.activePreviewIdx];
            if (!cur) return;
            const ln = (cur.lines || []).find(l => l.line_id === lineId);
            if (!ln) return;
            ln.resolution_action = action;
            if (action === "MAP_TO_EXISTING" && !ln.target_line_tag) {
                const stType = cur.statement_type === "PL" ? "PL" : "BS";
                const cat = mpState.previewCatalogs[stType] || [];
                const sameSec = cat.find(c => c.section_key === ln.target_section_key) || cat[0];
                if (sameSec) ln.target_line_tag = sameSec.tag;
            }
            renderWorkspace();
        },
        setLineSection(lineId, secKey) {
            const cur = mpState.previewStatements[mpState.activePreviewIdx];
            if (!cur) return;
            const ln = (cur.lines || []).find(l => l.line_id === lineId);
            if (ln) {
                ln.target_section_key = secKey;
                renderWorkspace();
            }
        },
        setLineTargetTag(lineId, tag) {
            const cur = mpState.previewStatements[mpState.activePreviewIdx];
            if (!cur) return;
            const ln = (cur.lines || []).find(l => l.line_id === lineId);
            if (ln) {
                ln.target_line_tag = tag;
                const stType = cur.statement_type === "PL" ? "PL" : "BS";
                const cat = (mpState.previewCatalogs[stType] || []).concat(mpState.previewCustomLines || []);
                const hit = cat.find(c => c.tag === tag);
                if (hit && hit.section_key) ln.target_section_key = hit.section_key;
                renderWorkspace();
            }
        },
        async commitReconciledUpload() {
            if (!mpState.activeComparisonId || mpState.previewStatements.length === 0) return;
            mpState.modalIsLoading = true;
            mpState.modalError = "";
            renderWorkspace();

            try {
                const res = await fetch(`/api/multi-period/comparisons/${encodeURIComponent(mpState.activeComparisonId)}/commit-upload`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        company_id: mpState.builtData.comparison.company_id,
                        statements: mpState.previewStatements,
                    }),
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    mpState.modalError = data.detail || "Failed to apply uploaded statement.";
                    mpState.modalIsLoading = false;
                    renderWorkspace();
                    return;
                }
                mpState.builtData = data;
                mpState.modalOpen = false;
                mpState.modalIsLoading = false;
                mpState.uploadSelectedFile = null;
                mpState.previewStatements = [];
                renderWorkspace();
            } catch (err) {
                mpState.modalError = "Network error committing upload: " + (err.message || err);
                mpState.modalIsLoading = false;
                renderWorkspace();
            }
        },
    };
})();
