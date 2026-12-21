/**
 * Enterprise Financial Consolidation Portal - Frontend State Machine
 * Real accounting, real LangGraph agents, zero simulations.
 * Incorporates Emil Kowalski physics, Impeccable luxury styling, and UI/UX Pro Max density.
 */

let appStatus = {};
let pipelineData = {};
let activeStep = 1;
let activeSection = 'RUN'; // 'RUN' or 'AUDIT'
let activeNavSection = localStorage.getItem("fs_conso_active_nav_section") || 'DASHBOARDS';
let isLauncherActive = true;
let isNavigatingDirectly = false;
let activeRunId = null;
let activeRunName = null;
let activeRunPeriod = null;
let auditRunsList = [];
let auditRunSearchQuery = "";
let auditFilterCompany = "ALL";
let auditFilterStatus = "ALL";
let auditCurrentPage = 1;
let auditPageSize = 10;
let sidebarCollapsed = false;
let availableCompanies = [];
let pendingHITLItems = [];
let collapseEntityColumns = false;
let activeDenomination = 'units';
let activeDenominationFactor = 1.0;
let activeDenominationLabel = 'Units';
let step6SelectedEntity = 'ALL';
let step7SelectedEntity = 'ALL';
let step6ActiveTab = 'CONSO_TB'; // 'CONSO_TB' | 'JOURNAL_ENTRIES'
let step6JeWorkspace = null;
let step6JeTypeFilter = 'ALL';
let step6JeVersionFilter = 'ALL';
let step6JeSearchQuery = '';
let step6ComposerMode = 'TRANSACTIONAL'; // 'TRANSACTIONAL' | 'PRESENTATIONAL'
let step6SplitMode = false;
let step6PresentationalSplitMode = false;
let step6PresentationalMergeMode = false;
let step6JeWorkspaceRunKey = null;
let step6InputScale = 'DISPLAY'; // 'DISPLAY' | 'UNITS'
let step6EditingEntryId = null;
let step6Draft = null;
let step6ActivePickerCtx = null;
let step6PickerHighlightIdx = 0;
let step6ChangesOnly = false;
let step6CompareVer = 'NONE';
let step6CompareMap = null;
let step7ChangesOnly = false;
let step7CompareVer = 'NONE';
let step7CompareMap = null;
let step6ModalCtx = null;

function _cancelPendingStep7Autosaves() {
    try {
        if (typeof cfsWorkspace !== "undefined" && cfsWorkspace && cfsWorkspace.saveTimer) {
            clearTimeout(cfsWorkspace.saveTimer);
            cfsWorkspace.saveTimer = null;
        }
    } catch (_) {}
    try {
        if (typeof customDisclosureState !== "undefined" && customDisclosureState && customDisclosureState.saveTimer) {
            clearTimeout(customDisclosureState.saveTimer);
            customDisclosureState.saveTimer = null;
        }
    } catch (_) {}
}

function resetRunClientCaches() {
    _cancelPendingStep7Autosaves();
    statementsData = null;
    cashFlowData = null;
    goodwillScheduleData = null;
    step1ApprovalState = null;
    step7NotesStatusMap = {};
    currentLineageTrace = null;
    activeStep2Entity = null;
    activeStep3Entity = null;
    step6SelectedEntity = 'ALL';
    step7SelectedEntity = 'ALL';
    step6ActiveTab = 'CONSO_TB';
    step6JeWorkspace = null;
    step6JeWorkspaceRunKey = null;
    step6JeTypeFilter = 'ALL';
    step6JeVersionFilter = 'ALL';
    step6JeSearchQuery = '';
    step6ComposerMode = 'TRANSACTIONAL';
    step6SplitMode = false;
    step6PresentationalSplitMode = false;
    step6PresentationalMergeMode = false;
    step6EditingEntryId = null;
    step6Draft = null;
    step6ActivePickerCtx = null;
    step6PickerHighlightIdx = 0;
    step6ChangesOnly = false;
    step6CompareVer = 'NONE';
    step6CompareMap = null;
    step7ChangesOnly = false;
    step7CompareVer = 'NONE';
    step7CompareMap = null;
    lastMorphStep = null;
    step7ShellSig = null;
    lastStatementTabIndex = 0;
    if (typeof closeStep7Popovers === 'function') closeStep7Popovers();
    if (typeof cfsWorkspace !== 'undefined' && cfsWorkspace) {
        cfsWorkspace.state = null;
    }
    if (typeof socieWorkspace !== 'undefined' && socieWorkspace) {
        socieWorkspace.state = null;
    }
    if (typeof customDisclosureState !== 'undefined') {
        customDisclosureState.initialized = false;
        customDisclosureState.activeNoteId = null;
        customDisclosureState.notes = [];
    }
    pendingHITLItems = [];
    if (typeof hitlPendingReviews !== 'undefined') hitlPendingReviews = [];
    if (typeof companyStmtFormatsState !== 'undefined') {
        companyStmtFormatsState = { companyId: null, data: null, activeTab: "BS" };
    }
}

document.addEventListener("DOMContentLoaded", async () => {
    initSidebar();
    initToolbarDropdowns();
    initDateFormatSetting();
    initDialogAndDrawerResizers();
    initTableColumnResizers();
    initTableObserver();
    populateProfileCurrencySelects();

    if (typeof window.bootstrapAuthSession === "function") {
        await window.bootstrapAuthSession();
        if (!window.getRbacState().authenticated && window.rbacReadyPromise) {
            await window.rbacReadyPromise;
        }
    }

    await fetchCompanies();
    await fetchStatus();
    await loadPipelineStepsMetadata();
    if (typeof window.applyRBACEnforcement === "function") {
        window.applyRBACEnforcement();
    }
    if (typeof window.hasPerm !== "function" || window.hasPerm("settings.ai_engine")) {
        await syncCachedApiKeyIfAvailable();
    }
    let isFreshSession = false;
    try {
        if (!sessionStorage.getItem("fs_conso_session_active")) {
            sessionStorage.setItem("fs_conso_session_active", "1");
            isFreshSession = true;
        }
    } catch (_) { }
    const savedNav = isFreshSession ? 'DASHBOARDS' : (localStorage.getItem("fs_conso_active_nav_section") || 'DASHBOARDS');
    if (savedNav === 'PIPELINE' && !isLauncherActive && activeRunId && (typeof window.hasPerm !== "function" || window.hasPerm("pipeline.view"))) {
        await loadPipelineData();
        let savedStep = null;
        try {
            const rawSaved = sessionStorage.getItem(`fs_conso_step_${activeRunId}`);
            if (rawSaved) savedStep = parseInt(rawSaved, 10);
        } catch (_) { }
        const totalSteps = getTotalPipelineSteps();
        const fallbackStep = Math.max(1, Math.min(totalSteps, (appStatus && appStatus.current_step) || 1));
        const targetStep = (savedStep && !isNaN(savedStep)) ? Math.max(1, Math.min(totalSteps, savedStep)) : fallbackStep;
        isNavigatingDirectly = true;
        switchNavSection('PIPELINE');
        isNavigatingDirectly = false;
        switchStep(targetStep);
    } else {
        switchNavSection(savedNav);
        if (typeof window.hasPerm !== "function" || window.hasPerm("pipeline.view")) {
            loadPipelineData();
        }
    }
    initDropZone();
    initBatchDropZone();
    initCOADropZone();
});

function initSidebar() {
    try {
        const saved = localStorage.getItem("fs_conso_sidebar_collapsed");
        if (saved === "true") {
            sidebarCollapsed = true;
            applySidebarState();
        }
    } catch (_) { }

    initSidebarTooltips();

    // Global keyboard shortcut: Ctrl+B or Cmd+B to toggle sidebar
    document.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && (e.key === "b" || e.key === "B")) {
            e.preventDefault();
            toggleSidebar();
        }
    });
}

function initSidebarTooltips() {
    let tooltipEl = document.getElementById("sidebar-floating-tooltip");
    if (!tooltipEl) {
        tooltipEl = document.createElement("div");
        tooltipEl.id = "sidebar-floating-tooltip";
        tooltipEl.className = "fixed pointer-events-none z-50 text-xs font-semibold px-2.5 py-1.5 rounded-md bg-[#001D48] text-white shadow-xl border border-[#0091DA]/40 opacity-0 transition-opacity duration-150";
        document.body.appendChild(tooltipEl);
    }

    document.querySelectorAll("#sidebar-nav .sidebar-nav-item, #sidebar-profile-trigger").forEach(item => {
        item.addEventListener("mouseenter", () => {
            if (!sidebarCollapsed) return;
            const text = item.getAttribute("data-tooltip");
            if (!text) return;
            tooltipEl.textContent = text;
            const rect = item.getBoundingClientRect();
            tooltipEl.style.top = `${rect.top + (rect.height / 2) - 14}px`;
            tooltipEl.style.left = `${rect.right + 10}px`;
            tooltipEl.classList.remove("opacity-0");
            tooltipEl.classList.add("opacity-100");
        });
        item.addEventListener("mouseleave", () => {
            tooltipEl.classList.remove("opacity-100");
            tooltipEl.classList.add("opacity-0");
        });
        item.addEventListener("click", () => {
            tooltipEl.classList.remove("opacity-100");
            tooltipEl.classList.add("opacity-0");
        });
    });
}

function toggleSidebar() {
    sidebarCollapsed = !sidebarCollapsed;
    applySidebarState();
    try {
        localStorage.setItem("fs_conso_sidebar_collapsed", sidebarCollapsed ? "true" : "false");
    } catch (_) { }
}

function applySidebarState() {
    const sidebar = document.getElementById("sidebar-nav");
    const mainLayout = document.getElementById("main-layout-container");
    const toggleBtn = document.getElementById("btn-toggle-sidebar");

    if (sidebar) {
        if (sidebarCollapsed) {
            sidebar.classList.add("collapsed");
        } else {
            sidebar.classList.remove("collapsed");
        }
    }
    if (mainLayout) {
        if (sidebarCollapsed) {
            mainLayout.classList.add("sidebar-collapsed");
        } else {
            mainLayout.classList.remove("sidebar-collapsed");
        }
    }
    if (toggleBtn) {
        toggleBtn.setAttribute("aria-expanded", sidebarCollapsed ? "false" : "true");
        toggleBtn.title = sidebarCollapsed ? "Expand Sidebar (Ctrl+B)" : "Collapse Sidebar (Ctrl+B)";
    }
}

async function syncCachedApiKeyIfAvailable() {
    try {
        const cachedKey = localStorage.getItem("fs_conso_gemini_key");
        if (cachedKey && !appStatus.has_active_api_key) {
            const res = await fetch("/api/settings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ gemini_api_key: cachedKey })
            });
            const data = await res.json();
            if (data.success) {
                await fetchStatus();
            }
        }
    } catch (_) { }
}

// -------------------------------------------------------------
// Company Profile State, Reference Helpers & Shake Validation
// -------------------------------------------------------------
let selectedCOAFile = null;
let selectedCOAPreviewId = null;
let activeCOAPreviewData = null;
let activeCOAPreviewTab = "BS";
let isCOAPreviewExpanded = false;
let isCOAPreviewLoading = false;
let editingProfileHasExistingCOA = false;
let selectedLogoFile = null;
let selectedLogoPreviewUrl = null;
let selectedLogoDataUrl = null;
let removeExistingLogo = false;
let editingProfileLogoUrl = null;
let onlineLogoCandidates = [];
let subsidiaryDrafts = [];
let pendingDeleteCompanyId = null;

// Option A: Directory Search, Sort & Filter State
let companySearchQuery = "";
let companySortKey = "name-asc";
let companyFilterCategory = "ALL"; // 'ALL', 'WITH_SUBS', 'STANDALONE'
let companyFilterCurrency = "ALL"; // 'ALL' or specific ISO currency e.g. 'INR', 'USD'
let expandedCompanyIds = new Set();
let companyCurrentPage = 1;
let companyPageSize = 10;

// -------------------------------------------------------------
// Enterprise Date Formatting System (Google / Microsoft Standards)
// -------------------------------------------------------------

let currentDateFormat = "YYYY-MM-DD HH:mm";

function syncDateFormatCookie() {
    try {
        document.cookie = `fs_conso_date_format=${encodeURIComponent(currentDateFormat)}; path=/; SameSite=Lax`;
    } catch (_) { }
}

function initDateFormatSetting() {
    try {
        const saved = localStorage.getItem("fs_conso_date_format");
        if (saved) {
            currentDateFormat = saved;
        }
        const selectEl = document.getElementById("setting-date-format");
        if (selectEl) {
            selectEl.value = currentDateFormat;
        }
        syncDateFormatCookie();
    } catch (_) { }
}

function handleDateFormatChange(val) {
    currentDateFormat = val || "YYYY-MM-DD HH:mm";
    try {
        localStorage.setItem("fs_conso_date_format", currentDateFormat);
    } catch (_) { }
    syncDateFormatCookie();
    renderCompanyTableBody();
    renderHeaderStatus();
    updateBatchUploadPeriodDisplay();
    if (activeNavSection === 'AUDIT') fetchAndRenderAuditRuns();
    if (step1ApprovalState) renderPerimeterApprovalModalContent(step1ApprovalState);
    showToast("Date Format Updated", `Timestamps formatted as ${currentDateFormat}`, "info");
}

function parseLocalDate(dateVal) {
    if (!dateVal) return null;
    if (dateVal instanceof Date) return isNaN(dateVal.getTime()) ? null : dateVal;
    const str = String(dateVal).trim();
    if (!str) return null;

    // Check YYYY-MM-DD or YYYY/MM/DD
    const isoMatch = str.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})/);
    if (isoMatch) {
        const y = parseInt(isoMatch[1], 10);
        const m = parseInt(isoMatch[2], 10) - 1;
        const d = parseInt(isoMatch[3], 10);
        return new Date(y, m, d);
    }

    // Check DD-MM-YYYY / MM-DD-YYYY respecting Settings date format preference
    const numMatch = str.match(/^(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})/);
    if (numMatch) {
        const p1 = parseInt(numMatch[1], 10);
        const p2 = parseInt(numMatch[2], 10);
        let y = parseInt(numMatch[3], 10);
        if (y < 100) y += 2000;
        const preferMDY = currentDateFormat === "MM/DD/YYYY hh:mm A";
        if (p1 > 12) return new Date(y, p2 - 1, p1);
        if (p2 > 12) return new Date(y, p1 - 1, p2);
        return preferMDY ? new Date(y, p1 - 1, p2) : new Date(y, p2 - 1, p1);
    }

    // Check DD-Mon-YYYY or Mon DD YYYY
    const monNames = {
        jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5,
        jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11
    };
    const namedMonthMatch = str.match(/^(\d{1,2})[-/\s]+([A-Za-z]{3,9})[-/\s,]+(\d{2,4})/);
    if (namedMonthMatch) {
        const d = parseInt(namedMonthMatch[1], 10);
        const monKey = namedMonthMatch[2].slice(0, 3).toLowerCase();
        let y = parseInt(namedMonthMatch[3], 10);
        if (y < 100) y += 2000;
        if (monNames[monKey] !== undefined) {
            return new Date(y, monNames[monKey], d);
        }
    }
    const mdyNamedMatch = str.match(/^([A-Za-z]{3,9})[-/\s]+(\d{1,2}),?[-/\s]+(\d{2,4})/);
    if (mdyNamedMatch) {
        const monKey = mdyNamedMatch[1].slice(0, 3).toLowerCase();
        const d = parseInt(mdyNamedMatch[2], 10);
        let y = parseInt(mdyNamedMatch[3], 10);
        if (y < 100) y += 2000;
        if (monNames[monKey] !== undefined) {
            return new Date(y, monNames[monKey], d);
        }
    }

    // Fallback standard parse
    const parsed = new Date(str.replace(" ", "T"));
    if (!isNaN(parsed.getTime())) return parsed;
    const fallback = new Date(str);
    return isNaN(fallback.getTime()) ? null : fallback;
}

function formatDateOnly(dateVal) {
    if (!dateVal) return "—";
    const d = parseLocalDate(dateVal);
    if (!d || isNaN(d.getTime())) return String(dateVal);

    const year = d.getFullYear();
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const monthStr = monthNames[d.getMonth()];

    switch (currentDateFormat) {
        case "DD-MM-YYYY HH:mm":
            return `${day}-${month}-${year}`;
        case "MM/DD/YYYY hh:mm A":
            return `${month}/${day}/${year}`;
        case "DD MMM YYYY, HH:mm":
            return `${day} ${monthStr} ${year}`;
        case "MMM DD, YYYY, hh:mm A":
            return `${monthStr} ${day}, ${year}`;
        case "YYYY-MM-DD HH:mm":
        default:
            return `${year}-${month}-${day}`;
    }
}

function formatDateTime(dateVal) {
    if (!dateVal) return "—";
    let d;
    if (typeof dateVal === "string") {
        const clean = dateVal.trim();
        if (!clean) return "—";
        d = new Date(clean.replace(" ", "T"));
        if (isNaN(d.getTime())) {
            d = new Date(clean);
        }
    } else {
        d = new Date(dateVal);
    }
    if (isNaN(d.getTime())) {
        return String(dateVal);
    }

    const year = d.getFullYear();
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    const hours24 = d.getHours();
    const hours = String(hours24).padStart(2, "0");
    const minutes = String(d.getMinutes()).padStart(2, "0");
    const hours12 = String(hours24 % 12 || 12).padStart(2, "0");
    const ampm = hours24 >= 12 ? "PM" : "AM";
    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const monthStr = monthNames[d.getMonth()];

    switch (currentDateFormat) {
        case "DD-MM-YYYY HH:mm":
            return `${day}-${month}-${year} ${hours}:${minutes}`;
        case "MM/DD/YYYY hh:mm A":
            return `${month}/${day}/${year} ${hours12}:${minutes} ${ampm}`;
        case "DD MMM YYYY, HH:mm":
            return `${day} ${monthStr} ${year}, ${hours}:${minutes}`;
        case "MMM DD, YYYY, hh:mm A":
            return `${monthStr} ${day}, ${year}, ${hours12}:${minutes} ${ampm}`;
        case "YYYY-MM-DD HH:mm":
        default:
            return `${year}-${month}-${day} ${hours}:${minutes}`;
    }
}

function buildCurrencyOptionsHtml(selectedCode = "") {
    const clean = String(selectedCode || "").trim().toUpperCase();
    const list = (typeof TOP_CURRENCIES !== "undefined" ? TOP_CURRENCIES : []);
    const hasMatch = clean && list.some(c => String(c.code || "").toUpperCase() === clean);
    const placeholder = `<option value="" ${!clean ? 'selected' : ''}>Select currency...</option>`;
    const customOpt = (clean && !hasMatch)
        ? `<option value="${escapeHtml(clean)}" selected>${escapeHtml(clean)} — Custom / Saved</option>`
        : "";
    const opts = list.map(c =>
        `<option value="${escapeHtml(c.code)}" ${String(c.code || "").toUpperCase() === clean ? 'selected' : ''}>${escapeHtml(c.code)} — ${escapeHtml(c.name)} (${escapeHtml(c.symbol)})</option>`
    ).join("");
    return placeholder + customOpt + opts;
}

function buildCountryOptionsHtml(selectedCountry = "") {
    const clean = String(selectedCountry || "").trim();
    const list = (typeof ALL_COUNTRIES !== "undefined" ? ALL_COUNTRIES : []);
    const hasMatch = clean && list.some(country => country.toLowerCase() === clean.toLowerCase());
    const placeholder = `<option value="" ${!clean ? 'selected' : ''}>Select country (optional)...</option>`;
    const customOpt = (clean && !hasMatch)
        ? `<option value="${escapeHtml(clean)}" selected>${escapeHtml(clean)}</option>`
        : "";
    const opts = list.map(country =>
        `<option value="${escapeHtml(country)}" ${country.toLowerCase() === clean.toLowerCase() ? 'selected' : ''}>${escapeHtml(country)}</option>`
    ).join("");
    return placeholder + customOpt + opts;
}

function populateProfileCurrencySelects() {
    const repSel = document.getElementById("profile-reporting-currency");
    if (repSel) {
        repSel.innerHTML = buildCurrencyOptionsHtml("");
    }
}

function triggerFieldShake(el, message) {
    if (!el) return;
    el.classList.remove("shake-error");
    void el.offsetWidth; // Force reflow so repeated invalid submits re-trigger shake
    el.classList.add("input-invalid", "shake-error");

    const parent = el.parentElement;
    const hint = parent ? parent.querySelector(".field-error-hint") : null;
    if (hint && message) {
        hint.textContent = message;
        hint.classList.remove("hidden");
    }
}

function clearFieldError(el) {
    if (!el) return;
    el.classList.remove("input-invalid", "shake-error");
    const parent = el.parentElement;
    const hint = parent ? parent.querySelector(".field-error-hint") : null;
    if (hint) {
        hint.textContent = "";
        hint.classList.add("hidden");
    }
}

function validateOwnershipValue(raw) {
    const trimmed = String(raw || "").trim();
    if (!trimmed) return { valid: false, message: "Ownership % is required." };
    if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) {
        return { valid: false, message: "Enter a percentage up to 2 decimals (e.g. 75.50)." };
    }
    const num = Number(trimmed);
    if (!Number.isFinite(num) || num <= 0 || num > 100) {
        return { valid: false, message: "Must be between 0.01% and 100.00%." };
    }
    return { valid: true, value: Number(num.toFixed(2)) };
}

function validateFieldOnBlur(el) {
    if (!el) return true;
    const id = el.id || "";
    const role = el.dataset.role || "";
    const val = (el.value || "").trim();

    if (id === "profile-company-name") {
        if (!val) { triggerFieldShake(el, "Company name is required."); return false; }
        clearFieldError(el); return true;
    }
    if (id === "profile-company-code") {
        if (!val) { triggerFieldShake(el, "Company code is required."); return false; }
        const editId = (document.getElementById("profile-edit-company-id")?.value || "").trim().toLowerCase();
        const duplicate = availableCompanies.find(c => {
            const cId = (c.company_id || "").toLowerCase();
            const cCode = (c.company_code || "").toUpperCase();
            const isSelf = cId === editId || cCode === editId.toUpperCase();
            return !isSelf && cCode === val.toUpperCase();
        });
        if (duplicate) { triggerFieldShake(el, `Code '${val.toUpperCase()}' is already in use.`); return false; }
        clearFieldError(el); return true;
    }
    if (id === "profile-reporting-currency") {
        if (!val) { triggerFieldShake(el, "Reporting currency is required."); return false; }
        clearFieldError(el); return true;
    }
    if (id === "profile-subsidiary-count") {
        const n = Number(val);
        if (val === "" || !Number.isInteger(n) || n < 0 || n > 100) {
            triggerFieldShake(el, "Enter a whole number from 0 to 100.");
            return false;
        }
        clearFieldError(el); return true;
    }
    if (role === "sub-entity-name") {
        if (!val) { triggerFieldShake(el, "Entity name is required."); return false; }
        clearFieldError(el); return true;
    }
    if (role === "sub-currency") {
        if (!val) { triggerFieldShake(el, "Entity currency is required."); return false; }
        clearFieldError(el); return true;
    }
    if (role === "sub-ownership") {
        const res = validateOwnershipValue(val);
        if (!res.valid) { triggerFieldShake(el, res.message); return false; }
        clearFieldError(el); return true;
    }
    if (role === "sub-acq-date") {
        if (!val) { triggerFieldShake(el, "Acquisition date is required."); return false; }
        clearFieldError(el); return true;
    }
    return true;
}

async function fetchCompanies() {
    try {
        const res = await fetch("/api/companies");
        if (res.ok) {
            const data = await res.json();
            availableCompanies = data.companies || [];
            populateCompanySelector(data.active_company_id);
            populateLauncherCompanies();
        }
    } catch (err) {
        console.error("Failed to load companies:", err);
    }
}

function populateCompanySelector(activeId) {
    const sel = document.getElementById("select-company");
    if (!sel) return;
    sel.innerHTML = availableCompanies.map(c => `
        <option value="${escapeHtml(c.company_id)}" class="bg-slate-900 text-white" ${c.company_id === activeId ? 'selected' : ''}>
            ${escapeHtml(c.company_name)} (${escapeHtml(c.company_code || c.company_id)})
        </option>
    `).join("");
}

async function handleCompanySwitch(companyId) {
    if (!companyId || companyId === appStatus.active_company_id) return;
    try {
        showToast("Switching Company", `Loading profile for ${companyId}...`, "info");
        const res = await fetch("/api/companies/switch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ company_id: companyId })
        });
        const data = await res.json();
        if (data.success) {
            resetRunClientCaches();
            if (typeof window.bootstrapAuthSession === "function") {
                await window.bootstrapAuthSession();
            }
            await fetchCompanies();
            await fetchStatus();
            await loadPipelineData();
            showToast("Active Profile Switched", `Active profile is now ${appStatus.active_company_name || companyId}.`, "success");
            const firstSec = (typeof window.getFirstPermittedNavSection === "function") ? window.getFirstPermittedNavSection() : "COMPANIES";
            if (activeNavSection === 'COMPANIES' && (typeof window.hasPerm !== "function" || window.hasPerm("companies.view"))) {
                renderCompanyWorkspace();
            } else if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.view") && firstSec) {
                switchNavSection(firstSec);
            } else {
                switchStep(1);
            }
        } else {
            showToast("Switch Failed", data.detail || "Could not switch company profile.", "error");
        }
    } catch (err) {
        showToast("Error", "Error switching company: " + err, "error");
    }
}

function captureSubsidiaryDraftsFromDOM() {
    const cards = document.querySelectorAll("#subsidiaries-container .subsidiary-card");
    cards.forEach((card, idx) => {
        subsidiaryDrafts[idx] = {
            entity_code: card.dataset.entityCode || "",
            entity_name: card.querySelector('[data-role="sub-entity-name"]')?.value || "",
            company_reg_number: card.querySelector('[data-role="sub-reg-no"]')?.value || "",
            country_of_inc: card.querySelector('[data-role="sub-country"]')?.value || "",
            date_of_inc: card.querySelector('[data-role="sub-inc-date"]')?.value || "",
            input_currency: card.querySelector('[data-role="sub-currency"]')?.value || "",
            ownership_pct: card.querySelector('[data-role="sub-ownership"]')?.value || "",
            acquisition_date: card.querySelector('[data-role="sub-acq-date"]')?.value || ""
        };
    });
}

function handleSubsidiaryCountChange(rawValue) {
    const countInput = document.getElementById("profile-subsidiary-count");
    if (rawValue === "" || rawValue === null || rawValue === undefined) {
        return;
    }
    const count = parseInt(rawValue, 10);
    if (!Number.isInteger(count) || count < 0 || count > 100) {
        triggerFieldShake(countInput, "Enter a whole number between 0 and 100.");
        return;
    }
    clearFieldError(countInput);
    captureSubsidiaryDraftsFromDOM();

    while (subsidiaryDrafts.length < count) {
        subsidiaryDrafts.push({
            entity_code: "",
            entity_name: "",
            company_reg_number: "",
            country_of_inc: "",
            date_of_inc: "",
            input_currency: "",
            ownership_pct: "",
            acquisition_date: ""
        });
    }
    subsidiaryDrafts = subsidiaryDrafts.slice(0, count);
    renderSubsidiaryRows(count);
}

function renderSubsidiaryRows(count) {
    const section = document.getElementById("subsidiaries-section");
    const container = document.getElementById("subsidiaries-container");
    const badge = document.getElementById("subsidiaries-count-badge");
    if (!section || !container) return;

    if (count <= 0) {
        section.classList.add("hidden");
        container.innerHTML = "";
        if (badge) badge.textContent = "0 Entities";
        return;
    }

    section.classList.remove("hidden");
    if (badge) badge.textContent = `${count} ${count === 1 ? 'Subsidiary' : 'Subsidiaries'}`;

    container.innerHTML = subsidiaryDrafts.map((sub, idx) => `
        <div class="subsidiary-card rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3" data-sub-index="${idx}" data-entity-code="${escapeHtml(sub.entity_code || '')}">
            <div class="flex items-center justify-between">
                <div class="flex items-center space-x-2">
                    <span class="w-5 h-5 rounded-full bg-kpmg-blue text-white text-[10px] font-bold flex items-center justify-center">${idx + 1}</span>
                    <span class="font-bold text-xs text-kpmg-navy">Subsidiary #${idx + 1}</span>
                    ${sub.entity_code ? `<span class="font-mono text-[10px] px-2 py-0.5 rounded bg-slate-200/80 text-slate-700">${escapeHtml(sub.entity_code)}</span>` : ''}
                </div>
                <span class="text-[10px] text-slate-500">Fields marked <span class="text-rose-600 font-bold">*</span> are mandatory</span>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                <div class="lg:col-span-2">
                    <label class="font-semibold text-slate-700 block mb-1">Entity Name <span class="text-rose-600">*</span></label>
                    <input type="text" data-role="sub-entity-name" value="${escapeHtml(sub.entity_name)}"
                        placeholder="e.g. Acme Diagnostics Pvt Ltd"
                        oninput="clearFieldError(this)" onblur="validateFieldOnBlur(this)"
                        class="w-full h-9 px-3 rounded-lg border border-slate-300 bg-white text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                    <div class="field-error-hint hidden"></div>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 block mb-1">Registration Number <span class="text-slate-400 font-normal">(Optional)</span></label>
                    <input type="text" data-role="sub-reg-no" value="${escapeHtml(sub.company_reg_number)}"
                        placeholder="e.g. U85110KA2020PTC..."
                        class="w-full h-9 px-3 rounded-lg border border-slate-300 bg-white font-mono text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 block mb-1">Country of Incorporation <span class="text-slate-400 font-normal">(Optional)</span></label>
                    <select data-role="sub-country"
                        class="w-full h-9 px-2.5 rounded-lg border border-slate-300 bg-white text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                        ${buildCountryOptionsHtml(sub.country_of_inc)}
                    </select>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 block mb-1">Date of Incorporation <span class="text-slate-400 font-normal">(Optional)</span></label>
                    <input type="date" data-role="sub-inc-date" value="${escapeHtml(sub.date_of_inc)}"
                        class="w-full h-9 px-3 rounded-lg border border-slate-300 bg-white font-mono text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 block mb-1">Entity Currency <span class="text-rose-600">*</span></label>
                    <select data-role="sub-currency"
                        onchange="validateFieldOnBlur(this)"
                        class="w-full h-9 px-2.5 rounded-lg border border-slate-300 bg-white text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                        ${buildCurrencyOptionsHtml(sub.input_currency)}
                    </select>
                    <div class="field-error-hint hidden"></div>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 block mb-1">Ownership % <span class="text-rose-600">*</span></label>
                    <div class="relative">
                        <input type="text" inputmode="decimal" data-role="sub-ownership" value="${escapeHtml(sub.ownership_pct !== '' && sub.ownership_pct !== undefined ? String(sub.ownership_pct) : '')}"
                            placeholder="e.g. 75.50"
                            oninput="clearFieldError(this)" onblur="validateFieldOnBlur(this)"
                            class="w-full h-9 pl-3 pr-7 rounded-lg border border-slate-300 bg-white font-mono text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                        <span class="absolute right-2.5 top-1/2 -translate-y-1/2 text-[11px] font-mono text-slate-400 pointer-events-none">%</span>
                    </div>
                    <div class="field-error-hint hidden"></div>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 block mb-1">Acquisition Date <span class="text-rose-600">*</span></label>
                    <input type="date" data-role="sub-acq-date" value="${escapeHtml(sub.acquisition_date)}"
                        onchange="validateFieldOnBlur(this)" onblur="validateFieldOnBlur(this)"
                        class="w-full h-9 px-3 rounded-lg border border-slate-300 bg-white font-mono text-xs text-slate-900 focus:ring-2 focus:ring-kpmg-electric focus:border-kpmg-blue focus:outline-none transition">
                    <div class="field-error-hint hidden"></div>
                </div>
            </div>
        </div>
    `).join("");
}

function resetCOAError() {
    const dropZone = document.getElementById("coa-drop-zone");
    const errEl = document.getElementById("coa-file-error");
    if (dropZone) dropZone.classList.remove("input-invalid", "shake-error");
    if (errEl) {
        errEl.textContent = "";
        errEl.classList.add("hidden");
    }
}

function showCOAShakeError(message) {
    const dropZone = document.getElementById("coa-drop-zone");
    const errEl = document.getElementById("coa-file-error");
    if (dropZone) {
        dropZone.classList.remove("shake-error");
        void dropZone.offsetWidth;
        dropZone.classList.add("input-invalid", "shake-error");
    }
    if (errEl) {
        errEl.textContent = message;
        errEl.classList.remove("hidden");
    }
}

let coaPreviewAbortCtrl = null;

function handleCOAFileSelected(input) {
    if (input && input.files && input.files.length > 0) {
        selectedCOAFile = input.files[0];
        selectedCOAPreviewId = null;
        updateCOADropZoneLabel();
        resetCOAError();
        previewSelectedCOAFile(selectedCOAFile);
    }
    if (input) input.value = "";
}

function onProfileRollupPlacementChange() {
    if (selectedCOAFile) {
        previewSelectedCOAFile(selectedCOAFile);
        return;
    }
    const editId = (document.getElementById("profile-edit-company-id")?.value || "").trim();
    if (editId && editingProfileHasExistingCOA) {
        loadExistingCompanyCOAPreview(editId);
    }
}

function syncCOAPreviewToggleButton() {
    const btn = document.getElementById("btn-toggle-coa-preview");
    const lbl = document.getElementById("coa-preview-btn-label");
    const collapse = document.getElementById("coa-format-preview-collapse");
    const ready = Boolean(
        isCOAPreviewLoading
        || (activeCOAPreviewData && ((activeCOAPreviewData.balance_sheet_format?.rows?.length || 0) > 0 || (activeCOAPreviewData.profit_and_loss_format?.rows?.length || 0) > 0))
    );
    if (btn) {
        btn.disabled = !ready;
        btn.classList.toggle("is-active", isCOAPreviewExpanded && ready);
        btn.setAttribute("aria-expanded", String(Boolean(isCOAPreviewExpanded && ready)));
    }
    if (lbl) {
        if (isCOAPreviewLoading) {
            lbl.textContent = "Analyzing...";
        } else {
            lbl.textContent = "Preview";
        }
    }
    if (collapse) {
        collapse.classList.toggle("is-open", Boolean(isCOAPreviewExpanded && ready));
        collapse.setAttribute("aria-hidden", String(!(isCOAPreviewExpanded && ready)));
    }
}

function hideCOAPreviewPanel() {
    isCOAPreviewExpanded = false;
    isCOAPreviewLoading = false;
    const loading = document.getElementById("coa-preview-loading");
    const body = document.getElementById("coa-preview-body");
    if (loading) loading.classList.add("hidden");
    if (body) body.classList.add("hidden");
    syncCOAPreviewToggleButton();
}

function toggleCOAPreviewPanel() {
    const hasData = Boolean(
        isCOAPreviewLoading
        || (activeCOAPreviewData && ((activeCOAPreviewData.balance_sheet_format?.rows?.length || 0) > 0 || (activeCOAPreviewData.profit_and_loss_format?.rows?.length || 0) > 0))
    );
    if (!hasData) return;
    isCOAPreviewExpanded = !isCOAPreviewExpanded;
    if (isCOAPreviewExpanded && activeCOAPreviewData && !isCOAPreviewLoading) {
        renderCOAPreviewPanel();
    } else {
        syncCOAPreviewToggleButton();
    }
}

function switchCOAPreviewTab(tabKey) {
    activeCOAPreviewTab = tabKey === "PL" ? "PL" : "BS";
    renderCOAPreviewPanel();
}

function _renderCOAStatementTableHtml(fmt) {
    const rows = (fmt && fmt.rows) || [];
    if (!rows.length) {
        return `<div class="p-6 text-center text-xs text-slate-500">No line items detected for this statement. Check Level columns (Level 0..N) or upload the standard 2-sheet template.</div>`;
    }
    const maxLvl = Math.max(3, Number((fmt && fmt.max_level) || 3));
    const bodyHtml = rows.map((r) => {
        const lvl = Number(r.level || 1);
        const depth = Math.max(0, maxLvl - lvl);
        const indentPx = 12 + Math.min(depth, 6) * 14;
        let rowCls = "coa-preview-row-l1";
        if (r.is_total) {
            rowCls = lvl >= maxLvl ? "coa-preview-row-l3-total" : "coa-preview-row-l2-total";
        } else if (r.is_header) {
            rowCls = lvl >= maxLvl ? "coa-preview-row-l3" : "coa-preview-row-l2";
        }
        const lvlBadge = r.is_total
            ? "TOTAL"
            : (r.is_inline_total ? `L${escapeHtml(String(lvl))} · ROLLUP` : `L${escapeHtml(String(lvl))}`);
        const codeCell = r.coa_code ? `<span class="coa-mono text-slate-600">${escapeHtml(String(r.coa_code))}</span>` : `<span class="text-slate-300">—</span>`;
        const noteCell = r.note ? `<span class="coa-mono px-1.5 py-0.5 rounded bg-slate-100 text-kpmg-navy text-[10px]">${escapeHtml(String(r.note))}</span>` : `<span class="text-slate-300">—</span>`;
        const isLeaf = !r.is_header && !r.is_total;
        const l0Cell = isLeaf
            ? `<span class="coa-mono text-slate-600">${Number(r.l0_count || 0)}</span>`
            : `<span class="text-slate-300">—</span>`;
        return `<tr class="${rowCls}">
            <td style="padding-left: ${indentPx}px;">${escapeHtml(String(r.title || ""))}</td>
            <td class="text-center whitespace-nowrap">${lvlBadge}</td>
            <td class="text-center">${codeCell}</td>
            <td class="text-center">${noteCell}</td>
            <td class="text-right">${l0Cell}</td>
        </tr>`;
    }).join("");
    return `<table class="coa-preview-table">
        <thead>
            <tr>
                <th class="text-left">Statement Line Item</th>
                <th class="text-center w-16">Level</th>
                <th class="text-center w-24">COA Code</th>
                <th class="text-center w-16">Note</th>
                <th class="text-right w-20">L0 GLs</th>
            </tr>
        </thead>
        <tbody>${bodyHtml}</tbody>
    </table>`;
}

function renderCOAPreviewPanel() {
    const loading = document.getElementById("coa-preview-loading");
    const body = document.getElementById("coa-preview-body");
    if (!body || !activeCOAPreviewData) return;

    if (loading) loading.classList.add("hidden");
    body.classList.remove("hidden");

    const data = activeCOAPreviewData;
    const isAI = data.provenance === "GEMINI_AI";
    const badge = document.getElementById("coa-preview-provenance-badge");
    if (badge) {
        badge.className = `coa-provenance-badge ${isAI ? "ai-agent" : "deterministic"}`;
        badge.textContent = isAI ? "AI Agent" : "Deterministic Match";
    }

    const gateMsg = document.getElementById("coa-preview-gate-msg");
    if (gateMsg) {
        const reasons = (data.gate_reasons || []).join(" ");
        if (isAI) {
            gateMsg.textContent = reasons
                ? `Extracted via AI Agent: ${reasons}`
                : "Extracted and structured via COA AI Agent.";
        } else if (data.is_standard_two_sheet) {
            gateMsg.textContent = "Verified standard 2-sheet Balance Sheet & Profit and Loss layout.";
        } else {
            gateMsg.textContent = `Derived from Base Chart of Accounts${data.filename ? " (" + data.filename + ")" : ""}.`;
        }
    }

    const bsFmt = data.balance_sheet_format || {};
    const plFmt = data.profit_and_loss_format || {};
    const counts = data.account_counts || {};
    const bsLeafCnt = (bsFmt.rows || []).filter(r => !r.is_header && !r.is_total).length || Number(bsFmt.l1_count || 0);
    const plLeafCnt = (plFmt.rows || []).filter(r => !r.is_header && !r.is_total).length || Number(plFmt.l1_count || 0);
    const topMaxLvl = Math.max(Number(bsFmt.max_level || 0), Number(plFmt.max_level || 0), 3);
    const metricsEl = document.getElementById("coa-preview-metrics");
    if (metricsEl) {
        metricsEl.innerHTML = [
            `<span>Levels: <strong>L${topMaxLvl}..L0</strong></span>`,
            `<span>BS Items: <strong>${bsLeafCnt}</strong></span>`,
            `<span>P&amp;L Items: <strong>${plLeafCnt}</strong></span>`,
            `<span>L0 GLs: <strong>${Number(counts.level_0 || 0)}</strong></span>`,
        ].join(`<span class="text-slate-300">|</span>`);
    }

    const warnEl = document.getElementById("coa-preview-warnings");
    if (warnEl) {
        const warns = data.warnings || [];
        if (warns.length) {
            warnEl.textContent = warns.join(" ");
            warnEl.classList.remove("hidden");
        } else {
            warnEl.classList.add("hidden");
        }
    }

    const bsCountEl = document.getElementById("coa-bs-count");
    const plCountEl = document.getElementById("coa-pl-count");
    if (bsCountEl) bsCountEl.textContent = String(bsLeafCnt);
    if (plCountEl) plCountEl.textContent = String(plLeafCnt);

    [["BS", "coa-tab-bs"], ["PL", "coa-tab-pl"]].forEach(([key, id]) => {
        const btn = document.getElementById(id);
        if (btn) btn.classList.toggle("active", activeCOAPreviewTab === key);
    });

    const contentEl = document.getElementById("coa-preview-content");
    if (!contentEl) return;
    if (activeCOAPreviewTab === "PL") {
        contentEl.innerHTML = _renderCOAStatementTableHtml(plFmt);
    } else {
        contentEl.innerHTML = _renderCOAStatementTableHtml(bsFmt);
    }
    syncCOAPreviewToggleButton();
}

async function previewSelectedCOAFile(file) {
    if (!file) return;
    if (coaPreviewAbortCtrl) {
        try { coaPreviewAbortCtrl.abort(); } catch (_) { }
    }
    const ctrl = new AbortController();
    coaPreviewAbortCtrl = ctrl;

    isCOAPreviewLoading = true;
    const loading = document.getElementById("coa-preview-loading");
    const loadingTxt = document.getElementById("coa-preview-loading-text");
    const body = document.getElementById("coa-preview-body");
    if (body) body.classList.add("hidden");
    if (loading) loading.classList.remove("hidden");
    if (loadingTxt) loadingTxt.textContent = `Analyzing '${file.name}' (2-Sheet Deterministic Gate -> AI Agent if needed)...`;
    syncCOAPreviewToggleButton();

    try {
        const fd = new FormData();
        fd.append("coa_file", file);
        const editId = (document.getElementById("profile-edit-company-id")?.value || "").trim();
        if (editId) fd.append("company_id", editId);
        const placement = (document.getElementById("profile-rollup-placement")?.value || "bottom").trim();
        fd.append("rollup_total_placement", placement);
        const res = await fetch("/api/companies/coa/preview", { method: "POST", body: fd, signal: ctrl.signal });
        const data = await res.json().catch(() => ({}));
        if (ctrl.signal.aborted) return;
        isCOAPreviewLoading = false;
        if (!res.ok || !data.success) {
            activeCOAPreviewData = null;
            hideCOAPreviewPanel();
            showCOAShakeError(data.detail || `Failed to analyze COA (${res.status}).`);
            return;
        }
        selectedCOAPreviewId = data.preview_id || null;
        activeCOAPreviewData = data;
        activeCOAPreviewTab = "BS";
        renderCOAPreviewPanel();
    } catch (err) {
        if (err && err.name === "AbortError") return;
        isCOAPreviewLoading = false;
        activeCOAPreviewData = null;
        hideCOAPreviewPanel();
        showCOAShakeError(err?.message || "Network error analyzing COA format.");
    }
}

async function loadExistingCompanyCOAPreview(companyId) {
    if (!companyId) return;
    try {
        const placement = (document.getElementById("profile-rollup-placement")?.value || "").trim();
        const q = placement ? `?rollup_total_placement=${encodeURIComponent(placement)}` : "";
        const res = await fetch(`/api/companies/${encodeURIComponent(companyId)}/coa/preview${q}`);
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.success && ((data.balance_sheet_format?.rows?.length || 0) > 0 || (data.profit_and_loss_format?.rows?.length || 0) > 0)) {
            selectedCOAPreviewId = null;
            activeCOAPreviewData = data;
            activeCOAPreviewTab = "BS";
            renderCOAPreviewPanel();
        }
    } catch (_) { }
}

function updateCOADropZoneLabel(existingFilename = null, existingCount = 0) {
    const label = document.getElementById("coa-file-label");
    const sublabel = document.getElementById("coa-file-sublabel");
    if (!label || !sublabel) return;

    if (selectedCOAFile) {
        label.innerHTML = `<span class="text-emerald-700">✓ Selected Base COA:</span> <span class="font-mono text-kpmg-navy">${escapeHtml(selectedCOAFile.name)}</span> (${(selectedCOAFile.size / 1024).toFixed(1)} KB)`;
        sublabel.textContent = "Click or drop another .xlsx, .xls, or .csv file to replace.";
    } else if (existingFilename) {
        label.innerHTML = `<span class="text-kpmg-blue">Current Base COA:</span> <span class="font-mono text-kpmg-navy">${escapeHtml(existingFilename)}</span> (${existingCount} accounts)`;
        sublabel.textContent = "Upload a new .xlsx, .xls, or .csv file only if you want to replace the Chart of Accounts for future runs.";
    } else {
        label.innerHTML = `Upload Base Chart of Accounts (.xlsx, .xls, .csv) <span class="text-rose-600">*</span>`;
        sublabel.textContent = "This Chart of Accounts acts as the foundational ledger structure for all future consolidation runs of this company.";
    }
}

function initCOADropZone() {
    const dropZone = document.getElementById("coa-drop-zone");
    if (!dropZone || dropZone.dataset.initialized) return;
    dropZone.dataset.initialized = "true";

    ['dragenter', 'dragover'].forEach(evt => {
        dropZone.addEventListener(evt, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.add("dragover");
        });
    });
    ['dragleave', 'drop'].forEach(evt => {
        dropZone.addEventListener(evt, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.remove("dragover");
        });
    });
    dropZone.addEventListener("drop", (e) => {
        const files = e.dataTransfer?.files;
        if (files && files.length > 0) {
            selectedCOAFile = files[0];
            selectedCOAPreviewId = null;
            updateCOADropZoneLabel();
            resetCOAError();
            previewSelectedCOAFile(selectedCOAFile);
        }
    });
}

function resetProfileLogoState(existingLogoUrl = null, autoFetchDefault = true) {
    if (selectedLogoPreviewUrl && selectedLogoPreviewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(selectedLogoPreviewUrl); } catch (_) { }
    }
    selectedLogoFile = null;
    selectedLogoPreviewUrl = null;
    selectedLogoDataUrl = null;
    removeExistingLogo = false;
    editingProfileLogoUrl = existingLogoUrl || null;
    onlineLogoCandidates = [];

    const fileInput = document.getElementById("profile-logo-input");
    if (fileInput) fileInput.value = "";
    const autoCheck = document.getElementById("profile-logo-autofetch");
    if (autoCheck) autoCheck.checked = Boolean(autoFetchDefault);
    hideLogoCandidates();
    renderProfileLogoPreview();
}

function renderProfileLogoPreview() {
    const slotEl = document.getElementById("profile-logo-slot");
    const imgEl = document.getElementById("profile-logo-preview-img");
    const fallbackEl = document.getElementById("profile-logo-fallback");
    const statusEl = document.getElementById("profile-logo-status");
    const removeBtn = document.getElementById("btn-remove-profile-logo");
    const uploadBtn = document.getElementById("btn-upload-logo");
    const autoCheck = document.getElementById("profile-logo-autofetch");

    const activeSrc = selectedLogoPreviewUrl || selectedLogoDataUrl || (!removeExistingLogo ? editingProfileLogoUrl : null);

    const EMPTY_SLOT_CLS = [
        "border-dashed", "border-slate-300", "bg-slate-50/70",
        "hover:border-kpmg-electric", "hover:bg-blue-50/40",
        "text-slate-400", "hover:text-kpmg-blue"
    ];
    const POPULATED_SLOT_CLS = [
        "border-solid", "border-slate-200", "bg-white",
        "shadow-xs", "ring-1", "ring-slate-900/[0.04]",
        "hover:border-kpmg-blue/50"
    ];

    if (imgEl && fallbackEl) {
        if (activeSrc) {
            imgEl.src = activeSrc;
            imgEl.classList.remove("hidden");
            fallbackEl.classList.add("hidden");
            if (slotEl) {
                slotEl.classList.remove(...EMPTY_SLOT_CLS);
                slotEl.classList.add(...POPULATED_SLOT_CLS);
                slotEl.title = "Click to replace company logo";
                slotEl.setAttribute("aria-label", "Replace company logo");
            }
        } else {
            imgEl.classList.add("hidden");
            imgEl.removeAttribute("src");
            fallbackEl.classList.remove("hidden");
            if (slotEl) {
                slotEl.classList.remove(...POPULATED_SLOT_CLS);
                slotEl.classList.add(...EMPTY_SLOT_CLS);
                slotEl.title = "Click to upload company logo";
                slotEl.setAttribute("aria-label", "Upload company logo");
            }
        }
    }

    if (removeBtn) {
        if (activeSrc) {
            removeBtn.classList.remove("hidden");
            removeBtn.classList.add("flex");
        } else {
            removeBtn.classList.add("hidden");
            removeBtn.classList.remove("flex");
        }
    }
    if (uploadBtn) {
        const lbl = activeSrc ? "Replace Photo" : "Upload Photo";
        uploadBtn.title = lbl;
        uploadBtn.setAttribute("aria-label", lbl);
    }
    if (statusEl) {
        if (selectedLogoFile) {
            statusEl.textContent = `Ready: ${selectedLogoFile.name}`;
        } else if (selectedLogoDataUrl) {
            statusEl.textContent = "Online logo selected (unsaved)";
        } else if (!removeExistingLogo && editingProfileLogoUrl) {
            statusEl.textContent = "Saved logo";
        } else if (autoCheck && autoCheck.checked) {
            statusEl.textContent = "Auto-fetch enabled";
        } else {
            statusEl.textContent = "No logo set (optional)";
        }
    }
}

function onLogoAutoFetchToggle() {
    renderProfileLogoPreview();
}

function handleLogoFileSelected(input) {
    if (!input || !input.files || input.files.length === 0) return;
    const file = input.files[0];
    const allowedExt = /\.(png|jpe?g|webp)$/i;
    if (!allowedExt.test(file.name || "")) {
        showToast("Unsupported Image", "Please upload a PNG, JPG, or WEBP logo image.", "warning");
        input.value = "";
        return;
    }
    if (file.size > 2 * 1024 * 1024) {
        showToast("Image Too Large", "Company logo must be 2 MB or smaller.", "warning");
        input.value = "";
        return;
    }
    if (selectedLogoPreviewUrl && selectedLogoPreviewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(selectedLogoPreviewUrl); } catch (_) { }
    }
    selectedLogoFile = file;
    selectedLogoPreviewUrl = URL.createObjectURL(file);
    selectedLogoDataUrl = null;
    removeExistingLogo = false;
    hideLogoCandidates();
    renderProfileLogoPreview();
}

function clearSelectedCompanyLogo() {
    if (selectedLogoPreviewUrl && selectedLogoPreviewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(selectedLogoPreviewUrl); } catch (_) { }
    }
    selectedLogoFile = null;
    selectedLogoPreviewUrl = null;
    selectedLogoDataUrl = null;
    removeExistingLogo = Boolean(editingProfileLogoUrl);
    editingProfileLogoUrl = null;
    const fileInput = document.getElementById("profile-logo-input");
    if (fileInput) fileInput.value = "";
    const autoCheck = document.getElementById("profile-logo-autofetch");
    if (autoCheck) autoCheck.checked = false;
    hideLogoCandidates();
    renderProfileLogoPreview();
}

function hideLogoCandidates() {
    const wrap = document.getElementById("profile-logo-candidates");
    const list = document.getElementById("profile-logo-candidates-list");
    if (wrap) wrap.classList.add("hidden");
    if (list) list.innerHTML = "";
}

async function searchCompanyLogoOnline() {
    const nameVal = (document.getElementById("profile-company-name")?.value || "").trim();
    const domainVal = (document.getElementById("profile-company-domain")?.value || "").trim();
    const btn = document.getElementById("btn-search-logo-online");
    const wrap = document.getElementById("profile-logo-candidates");
    const list = document.getElementById("profile-logo-candidates-list");

    if (!nameVal && !domainVal) {
        showToast("Company Name Required", "Enter a Company Name or Website Domain before searching online.", "warning");
        document.getElementById("profile-company-name")?.focus();
        return;
    }

    const origHtml = btn ? btn.innerHTML : "";
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<svg class="w-3.5 h-3.5 animate-spin text-kpmg-blue" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="3"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v3a5 5 0 00-5 5H4z"></path></svg>`;
    }

    try {
        const res = await fetch("/api/companies/logo-search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ company_name: nameVal, website_domain: domainVal || null })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            showToast("Logo Search Error", data.detail || "Unable to search logos online.", "warning");
            return;
        }
        onlineLogoCandidates = data.candidates || [];
        if (!wrap || !list) return;

        if (onlineLogoCandidates.length === 0) {
            list.innerHTML = `<div class="col-span-full text-[11px] text-slate-500 py-1.5">No online logo matches found. Try adding the official Website/Domain or upload a photo manually.</div>`;
            wrap.classList.remove("hidden");
            return;
        }

        list.innerHTML = onlineLogoCandidates.map((cand, idx) => `
            <button type="button" onclick="selectOnlineLogoCandidate(${idx})"
                class="flex items-center space-x-2 p-1.5 rounded-lg bg-white hover:bg-blue-50/70 border border-slate-200 hover:border-kpmg-blue text-left transition cursor-pointer btn-tactile">
                <img src="${escapeHtml(cand.preview_data_url)}" alt="${escapeHtml(cand.name)}"
                    class="w-7 h-7 rounded object-contain bg-white border border-slate-100 p-0.5 flex-shrink-0" />
                <div class="min-w-0 flex-1">
                    <div class="font-semibold text-[11px] text-kpmg-navy truncate">${escapeHtml(cand.name)}</div>
                    <div class="text-[10px] font-mono text-slate-400 truncate">${escapeHtml(cand.domain || cand.source)}</div>
                </div>
            </button>
        `).join("");
        wrap.classList.remove("hidden");
    } catch (err) {
        showToast("Offline / Network Error", "Online logo lookup failed; you can upload a photo manually.", "warning");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = origHtml;
        }
    }
}

function selectOnlineLogoCandidate(index) {
    const cand = onlineLogoCandidates[index];
    if (!cand || !cand.preview_data_url) return;
    if (selectedLogoPreviewUrl && selectedLogoPreviewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(selectedLogoPreviewUrl); } catch (_) { }
    }
    selectedLogoFile = null;
    selectedLogoPreviewUrl = null;
    selectedLogoDataUrl = cand.preview_data_url;
    removeExistingLogo = false;
    const domainInput = document.getElementById("profile-company-domain");
    if (domainInput && !domainInput.value.trim() && cand.domain && cand.domain !== "wikipedia.org") {
        domainInput.value = cand.domain;
    }
    const fileInput = document.getElementById("profile-logo-input");
    if (fileInput) fileInput.value = "";
    hideLogoCandidates();
    renderProfileLogoPreview();
}

function openCreateProfileModal() {
    const modal = document.getElementById("modal-company-profile");
    if (!modal) return;
    document.getElementById("form-company-profile").reset();
    document.getElementById("profile-edit-company-id").value = "";
    document.getElementById("modal-profile-title").textContent = "Create Company Profile";
    document.getElementById("btn-save-profile").textContent = "Create Profile";

    const codeInput = document.getElementById("profile-company-code");
    if (codeInput) codeInput.readOnly = false;
    const domInput = document.getElementById("profile-company-domain");
    if (domInput) domInput.value = "";

    populateProfileCurrencySelects();
    document.getElementById("profile-subsidiary-count").value = "0";
    subsidiaryDrafts = [];
    renderSubsidiaryRows(0);

    selectedCOAFile = null;
    selectedCOAPreviewId = null;
    activeCOAPreviewData = null;
    activeCOAPreviewTab = "BS";
    editingProfileHasExistingCOA = false;
    const placeSel = document.getElementById("profile-rollup-placement");
    if (placeSel) placeSel.value = "bottom";
    const dlCurrBtn = document.getElementById("btn-download-current-coa");
    if (dlCurrBtn) {
        dlCurrBtn.classList.add("hidden");
        dlCurrBtn.href = "#";
    }
    const coaInput = document.getElementById("profile-coa-input");
    if (coaInput) coaInput.value = "";
    updateCOADropZoneLabel();
    resetCOAError();
    hideCOAPreviewPanel();
    resetProfileLogoState(null, true);

    modal.querySelectorAll(".input-invalid, .shake-error").forEach(el => clearFieldError(el));
    modal.classList.remove("hidden");
    setTimeout(() => document.getElementById("profile-company-name")?.focus(), 50);
}

function openEditProfileModal(companyId) {
    const targetClean = String(companyId || "").trim();
    const comp = availableCompanies.find(c =>
        (c.company_id && c.company_id.toLowerCase() === targetClean.toLowerCase()) ||
        (c.company_code && c.company_code.toUpperCase() === targetClean.toUpperCase())
    );
    if (!comp) return;
    const modal = document.getElementById("modal-company-profile");
    if (!modal) return;

    document.getElementById("form-company-profile").reset();
    document.getElementById("profile-edit-company-id").value = comp.company_id;
    document.getElementById("modal-profile-title").textContent = `Edit Profile — ${comp.company_name}`;
    document.getElementById("btn-save-profile").textContent = "Save Changes";

    document.getElementById("profile-company-name").value = comp.company_name || "";
    const codeInput = document.getElementById("profile-company-code");
    codeInput.value = comp.company_code || "";
    codeInput.readOnly = false;
    const domInput = document.getElementById("profile-company-domain");
    if (domInput) domInput.value = comp.website_domain || "";

    const repSel = document.getElementById("profile-reporting-currency");
    repSel.innerHTML = buildCurrencyOptionsHtml(comp.reporting_currency || "");

    const subs = comp.subsidiaries || [];
    document.getElementById("profile-subsidiary-count").value = String(subs.length);
    subsidiaryDrafts = subs.map(s => ({
        entity_code: s.entity_code || "",
        entity_name: s.entity_name || "",
        company_reg_number: s.company_reg_number || "",
        country_of_inc: s.country_of_inc || "",
        date_of_inc: s.date_of_inc || "",
        input_currency: s.input_currency || "",
        ownership_pct: s.ownership_pct !== undefined && s.ownership_pct !== null ? Number(s.ownership_pct).toFixed(2) : "",
        acquisition_date: s.acquisition_date || ""
    }));
    renderSubsidiaryRows(subs.length);

    selectedCOAFile = null;
    selectedCOAPreviewId = null;
    activeCOAPreviewData = null;
    activeCOAPreviewTab = "BS";
    editingProfileHasExistingCOA = (comp.coa_account_count || 0) > 0;
    const placeSel = document.getElementById("profile-rollup-placement");
    if (placeSel) placeSel.value = (comp.rollup_total_placement === "top_inline") ? "top_inline" : "bottom";
    const dlCurrBtn = document.getElementById("btn-download-current-coa");
    if (dlCurrBtn) {
        if (editingProfileHasExistingCOA) {
            dlCurrBtn.href = `/api/companies/${encodeURIComponent(comp.company_id)}/coa/download`;
            dlCurrBtn.classList.remove("hidden");
        } else {
            dlCurrBtn.href = "#";
            dlCurrBtn.classList.add("hidden");
        }
    }
    const coaInput = document.getElementById("profile-coa-input");
    if (coaInput) coaInput.value = "";
    updateCOADropZoneLabel(comp.coa_filename || "Base Chart of Accounts", comp.coa_account_count || 0);
    resetCOAError();
    hideCOAPreviewPanel();
    if (editingProfileHasExistingCOA) {
        loadExistingCompanyCOAPreview(comp.company_id);
    }

    const existingLogoUrl = comp.has_logo
        ? `/api/companies/${encodeURIComponent(comp.company_id)}/logo?v=${encodeURIComponent(comp.logo_updated_at || "1")}`
        : null;
    resetProfileLogoState(existingLogoUrl, !comp.has_logo);

    modal.querySelectorAll(".input-invalid, .shake-error").forEach(el => clearFieldError(el));
    modal.classList.remove("hidden");
}

function closeCompanyProfileModal() {
    const modal = document.getElementById("modal-company-profile");
    if (modal) modal.classList.add("hidden");
}

async function submitCompanyProfile(e) {
    e.preventDefault();
    const editId = document.getElementById("profile-edit-company-id").value.trim();
    const nameEl = document.getElementById("profile-company-name");
    const codeEl = document.getElementById("profile-company-code");
    const currEl = document.getElementById("profile-reporting-currency");
    const countEl = document.getElementById("profile-subsidiary-count");

    let firstInvalid = null;
    const recordInvalid = (el) => { if (!firstInvalid && el) firstInvalid = el; };

    if (!validateFieldOnBlur(nameEl)) recordInvalid(nameEl);
    if (!validateFieldOnBlur(codeEl)) recordInvalid(codeEl);
    if (!validateFieldOnBlur(currEl)) recordInvalid(currEl);
    if (!validateFieldOnBlur(countEl)) recordInvalid(countEl);

    const subCount = parseInt(countEl.value, 10);
    const cards = Array.from(document.querySelectorAll("#subsidiaries-container .subsidiary-card"));
    const subsidiariesPayload = [];

    cards.forEach((card) => {
        const entNameEl = card.querySelector('[data-role="sub-entity-name"]');
        const regEl = card.querySelector('[data-role="sub-reg-no"]');
        const countryEl = card.querySelector('[data-role="sub-country"]');
        const incDateEl = card.querySelector('[data-role="sub-inc-date"]');
        const subCurrEl = card.querySelector('[data-role="sub-currency"]');
        const ownEl = card.querySelector('[data-role="sub-ownership"]');
        const acqEl = card.querySelector('[data-role="sub-acq-date"]');

        if (!validateFieldOnBlur(entNameEl)) recordInvalid(entNameEl);
        if (!validateFieldOnBlur(subCurrEl)) recordInvalid(subCurrEl);
        if (!validateFieldOnBlur(ownEl)) recordInvalid(ownEl);
        if (!validateFieldOnBlur(acqEl)) recordInvalid(acqEl);

        const ownCheck = validateOwnershipValue(ownEl?.value);
        subsidiariesPayload.push({
            entity_code: card.dataset.entityCode || null,
            entity_name: (entNameEl?.value || "").trim(),
            company_reg_number: (regEl?.value || "").trim() || null,
            country_of_inc: (countryEl?.value || "").trim() || null,
            date_of_inc: (incDateEl?.value || "").trim() || null,
            input_currency: (subCurrEl?.value || "").trim(),
            ownership_pct: ownCheck.valid ? ownCheck.value : 0,
            acquisition_date: (acqEl?.value || "").trim()
        });
    });

    if (!editId && !selectedCOAFile) {
        showCOAShakeError("Default Chart of Accounts file (.xlsx, .xls, .csv) is mandatory.");
        recordInvalid(document.getElementById("coa-drop-zone"));
    }

    if (firstInvalid) {
        firstInvalid.scrollIntoView({ behavior: "smooth", block: "center" });
        if (typeof firstInvalid.focus === "function") firstInvalid.focus();
        showToast("Incomplete Profile", "Please fill in all highlighted mandatory fields.", "warning");
        return;
    }

    const domEl = document.getElementById("profile-company-domain");
    const autoFetchEl = document.getElementById("profile-logo-autofetch");
    const placeEl = document.getElementById("profile-rollup-placement");

    const payload = {
        company_name: nameEl.value.trim(),
        company_code: codeEl.value.trim().toUpperCase(),
        reporting_currency: currEl.value.trim().toUpperCase(),
        number_of_subsidiaries: Number.isInteger(subCount) ? subCount : 0,
        subsidiaries: subsidiariesPayload,
        website_domain: domEl ? (domEl.value.trim() || null) : null,
        auto_fetch_logo: autoFetchEl ? Boolean(autoFetchEl.checked) : true,
        remove_logo: Boolean(removeExistingLogo),
        logo_data_url: selectedLogoDataUrl || null,
        rollup_total_placement: placeEl ? (placeEl.value || "bottom") : "bottom"
    };

    const formData = new FormData();
    formData.append("profile_json", JSON.stringify(payload));
    if (selectedCOAPreviewId) {
        formData.append("coa_preview_id", selectedCOAPreviewId);
    } else if (selectedCOAFile) {
        formData.append("coa_file", selectedCOAFile);
    }
    if (selectedLogoFile) {
        formData.append("logo_file", selectedLogoFile);
    }

    const saveBtn = document.getElementById("btn-save-profile");
    const origBtnText = saveBtn.textContent;
    saveBtn.disabled = true;
    saveBtn.textContent = editId ? "Saving Changes..." : "Creating Profile...";

    try {
        const url = editId ? `/api/companies/${encodeURIComponent(editId)}` : "/api/companies/create";
        const method = editId ? "PUT" : "POST";
        const res = await fetch(url, { method, body: formData });

        let data = {};
        const resText = await res.text();
        try {
            data = JSON.parse(resText);
        } catch (_) {
            data = { detail: resText || `Server returned HTTP ${res.status} ${res.statusText}` };
        }

        if (res.ok && data.success) {
            closeCompanyProfileModal();
            showToast(
                editId ? "Profile Updated" : "Profile Created",
                `${payload.company_name} (${payload.company_code}) saved with ${data.company.coa_account_count} COA accounts.`,
                "success"
            );
            await fetchCompanies();
            await fetchStatus();
            await loadPipelineData();
            renderCompanyWorkspace();
        } else {
            const rawMsg = (data && (data.detail || data.message)) || `Server returned HTTP ${res.status}`;
            const msg = typeof rawMsg === "object" ? JSON.stringify(rawMsg) : String(rawMsg);
            if (msg.toLowerCase().includes("chart of accounts") || msg.toLowerCase().includes("coa")) {
                showCOAShakeError(msg);
            } else if (msg.toLowerCase().includes("code")) {
                triggerFieldShake(codeEl, msg);
            }
            showToast("Validation Error", msg, "error");
        }
    } catch (err) {
        showToast("Network Error", "Failed to save company profile: " + err.message, "error");
    } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = origBtnText;
    }
}

function openDeleteProfileModal(companyId) {
    const targetClean = String(companyId || "").trim();
    const comp = availableCompanies.find(c =>
        (c.company_id && c.company_id.toLowerCase() === targetClean.toLowerCase()) ||
        (c.company_code && c.company_code.toUpperCase() === targetClean.toUpperCase())
    );
    if (!comp) return;
    pendingDeleteCompanyId = companyId;
    document.getElementById("delete-profile-name").textContent = comp.company_name || companyId;
    document.getElementById("delete-profile-code").textContent = comp.company_code || companyId;
    document.getElementById("modal-delete-profile").classList.remove("hidden");
}

function closeDeleteProfileModal() {
    pendingDeleteCompanyId = null;
    document.getElementById("modal-delete-profile").classList.add("hidden");
}

async function confirmDeleteProfile() {
    if (!pendingDeleteCompanyId) return;
    const targetId = pendingDeleteCompanyId;
    try {
        const res = await fetch(`/api/companies/${encodeURIComponent(targetId)}`, { method: "DELETE" });
        const data = await res.json();
        if (res.ok && data.success) {
            closeDeleteProfileModal();
            showToast("Profile Deleted", "Company profile has been removed.", "info");
            resetRunClientCaches();
            await fetchCompanies();
            await fetchStatus();
            await loadPipelineData();
            renderCompanyWorkspace();
        } else {
            showToast("Delete Failed", data.detail || "Could not delete profile.", "error");
        }
    } catch (err) {
        showToast("Network Error", "Failed to delete profile: " + err, "error");
    }
}

async function fetchStatus() {
    try {
        const res = await fetch("/api/status");
        appStatus = await res.json();
        if (appStatus) {
            if (typeof appStatus.is_launcher_active === "boolean") {
                isLauncherActive = appStatus.is_launcher_active;
            }
            activeRunId = appStatus.active_run_id || null;
            activeRunName = appStatus.active_run_name || null;
            if (appStatus.current_period) {
                activeRunPeriod = appStatus.current_period;
            }
            if (appStatus.denomination) {
                activeDenomination = appStatus.denomination;
                activeDenominationFactor = appStatus.denomination_factor || 1.0;
                activeDenominationLabel = appStatus.denomination_label || 'Units';
            }
        }
        renderHeaderStatus();
        renderStepperState();
        renderPrerequisiteBanner();
        renderHITLBadge();
    } catch (err) {
        console.error("Status check failed:", err);
    }
}

async function loadPipelineData() {
    try {
        const res = await fetch("/api/pipeline-data");
        pipelineData = await res.json();
        if (pipelineData && pipelineData.denomination) {
            activeDenomination = pipelineData.denomination;
            activeDenominationFactor = pipelineData.denomination_factor || 1.0;
            activeDenominationLabel = pipelineData.denomination_label || 'Units';
        }
        if (activeNavSection === 'COMPANIES') {
            renderCompanyWorkspace();
        } else if (activeNavSection === 'PIPELINE') {
            renderActiveStepContent();
        } else {
            renderObservabilityConsole();
        }
    } catch (err) {
        console.error("Failed to load pipeline data:", err);
    }
}

function renderHeaderStatus() {
    const keyDot = document.getElementById("key-dot");
    const keyLabel = document.getElementById("key-label");
    const keyPill = document.getElementById("key-pill");
    const badgeObs = document.getElementById("badge-nav-observability");
    const dispPeriod = document.getElementById("disp-period");
    const dispCurr = document.getElementById("disp-curr");
    const wrapPeriodCurr = document.getElementById("header-period-curr-wrap");

    if (wrapPeriodCurr) {
        if (activeNavSection === 'AUDIT' || activeNavSection === 'COMPANIES' || activeNavSection === 'MULTI_PERIOD' || (activeNavSection === 'PIPELINE' && (isLauncherActive || !appStatus.active_company_id))) {
            wrapPeriodCurr.classList.add("hidden");
            wrapPeriodCurr.classList.remove("md:flex", "flex");
        } else {
            wrapPeriodCurr.classList.remove("hidden");
            wrapPeriodCurr.classList.add("md:flex");
        }
    }

    if (appStatus.current_period) {
        activeRunPeriod = appStatus.current_period;
    }
    const topDenomSelect = document.getElementById("top-nav-denomination-select");
    if (activeNavSection !== 'DASHBOARDS') {
        if (dispPeriod) {
            dispPeriod.textContent = (!isLauncherActive && appStatus.active_company_id) ? (appStatus.current_period ? formatDateOnly(appStatus.current_period) : "Pending Run") : "—";
        }
        if (dispCurr) {
            dispCurr.textContent = (!isLauncherActive && appStatus.active_company_id) ? (appStatus.reporting_currency || "—") : "—";
        }
        if (topDenomSelect && activeDenomination) {
            topDenomSelect.value = activeDenomination;
        }
    }

    // Active Company Titles & Badges
    const headerCenterContainer = document.getElementById("header-center-title-container");
    const headerCompanyLogo = document.getElementById("header-active-company-logo");
    const headerCompanyDivider = document.getElementById("header-active-company-divider");
    const headerCenterTextStack = document.getElementById("header-center-text-stack");
    const headerCompany = document.getElementById("header-active-company-name");
    const headerRunMeta = document.getElementById("header-run-meta");
    const headerRunName = document.getElementById("header-active-run-name");
    const headerRunSep = document.getElementById("header-active-run-sep");
    const headerRunId = document.getElementById("header-active-run-id");
    const headerLockPill = document.getElementById("header-active-lock-pill");
    const sidebarEntityBadge = document.getElementById("sidebar-entity-badge");
    const miniCompanyCode = document.getElementById("sidebar-mini-company-code");

    const hideHeaderCenter = (activeNavSection === 'DASHBOARDS' || activeNavSection === 'AUDIT' || activeNavSection === 'COMPANIES' || activeNavSection === 'MULTI_PERIOD' || isLauncherActive || !appStatus.active_company_id);

    if (headerCenterContainer) {
        if (hideHeaderCenter) {
            headerCenterContainer.classList.add("hidden");
            headerCenterContainer.classList.remove("sm:flex");
        } else {
            headerCenterContainer.classList.remove("hidden");
            headerCenterContainer.classList.add("sm:flex");
        }
    }

    const showCompanyLogo = !hideHeaderCenter && Boolean(appStatus.active_company_has_logo && appStatus.active_company_id);
    if (headerCompanyLogo) {
        if (showCompanyLogo) {
            const ver = encodeURIComponent(appStatus.active_company_logo_updated_at || "1");
            headerCompanyLogo.src = `/api/companies/${encodeURIComponent(appStatus.active_company_id)}/logo?v=${ver}`;
            headerCompanyLogo.alt = appStatus.active_company_name || "Company Logo";
            headerCompanyLogo.classList.remove("hidden");
        } else {
            headerCompanyLogo.classList.add("hidden");
            headerCompanyLogo.removeAttribute("src");
        }
    }
    if (headerCompanyDivider) {
        headerCompanyDivider.classList.toggle("hidden", !showCompanyLogo);
    }
    if (headerCenterTextStack) {
        headerCenterTextStack.classList.toggle("items-start", showCompanyLogo);
        headerCenterTextStack.classList.toggle("text-left", showCompanyLogo);
        headerCenterTextStack.classList.toggle("items-center", !showCompanyLogo);
        headerCenterTextStack.classList.toggle("text-center", !showCompanyLogo);
    }
    if (headerRunMeta) {
        headerRunMeta.classList.toggle("items-start", showCompanyLogo);
        headerRunMeta.classList.toggle("text-left", showCompanyLogo);
        headerRunMeta.classList.toggle("items-center", !showCompanyLogo);
        headerRunMeta.classList.toggle("text-center", !showCompanyLogo);
    }

    if (headerCompany) {
        if (hideHeaderCenter) {
            headerCompany.textContent = "";
        } else {
            headerCompany.textContent = appStatus.active_company_name || "No Active Profile";
        }
    }
    if (headerRunMeta && headerRunId) {
        if (hideHeaderCenter || !appStatus.active_run_id) {
            headerRunMeta.classList.add("hidden");
            headerRunMeta.classList.remove("flex");
            if (headerRunName) headerRunName.textContent = "";
            headerRunId.textContent = "";
        } else {
            headerRunMeta.classList.remove("hidden");
            headerRunMeta.classList.add("flex");
            const resolvedRunName = appStatus.active_run_name || activeRunName || appStatus.active_run_id;
            if (headerRunName) {
                headerRunName.textContent = resolvedRunName;
                headerRunName.title = `${resolvedRunName} (${appStatus.active_run_id})`;
            }
            headerRunId.textContent = appStatus.active_run_id;
            headerRunId.title = `Unique Run Code: ${appStatus.active_run_id}`;
            if (headerRunSep) {
                headerRunSep.classList.toggle("hidden", !resolvedRunName || resolvedRunName === appStatus.active_run_id);
            }
            if (headerLockPill) {
                if (Boolean(appStatus.is_finalized)) {
                    headerLockPill.classList.remove("hidden");
                    headerLockPill.classList.add("inline-flex");
                } else {
                    headerLockPill.classList.add("hidden");
                    headerLockPill.classList.remove("inline-flex");
                }
            }
        }
    }
    if (miniCompanyCode) {
        if (appStatus.active_company_code) {
            miniCompanyCode.textContent = appStatus.active_company_code.slice(0, 3);
        } else {
            miniCompanyCode.textContent = "—";
        }
    }
    if (sidebarEntityBadge) {
        const count = appStatus.all_entities ? appStatus.all_entities.length : 0;
        sidebarEntityBadge.textContent = `${count} Entities`;
    }

    if (keyDot && keyLabel && keyPill) {
        if (appStatus.has_active_api_key) {
            keyDot.className = "w-2.5 h-2.5 rounded-full bg-emerald-500";
            keyLabel.textContent = "";
            keyPill.className = "w-7 h-7 rounded-full flex items-center justify-center cursor-default";
            keyPill.title = "Gemini API: Configured";
        } else {
            keyDot.className = "w-2.5 h-2.5 rounded-full bg-rose-500 animate-pulse";
            keyLabel.textContent = "";
            keyPill.className = "w-7 h-7 rounded-full flex items-center justify-center cursor-default";
            keyPill.title = "Gemini API: Not Configured";
        }
    }

    const updateObsEl = (el) => {
        if (!el) return;
        if (appStatus.is_running) {
            el.textContent = "Running...";
            el.className = "px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/30 text-amber-300 font-bold animate-pulse";
        } else if (appStatus.is_blocked || appStatus.halted_node) {
            el.textContent = `Halted: ${appStatus.halted_node || 'Gate'}`;
            el.className = "px-1.5 py-0.5 rounded text-[10px] font-mono bg-rose-500/30 text-rose-300 font-bold";
        } else if (appStatus.teacher_score > 0) {
            el.textContent = `${appStatus.teacher_score}/100`;
            el.className = "px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/30 text-emerald-300 font-bold";
        } else {
            el.textContent = "Live";
            el.className = "px-1.5 py-0.5 rounded text-[10px] font-mono bg-slate-500/30 text-slate-300 font-bold";
        }
    };

    updateObsEl(badgeObs);

    const finalized = isRunFinalized();
    if (topDenomSelect) {
        const isDash = (activeNavSection === 'DASHBOARDS');
        topDenomSelect.disabled = isDash ? false : finalized;
        topDenomSelect.title = (!isDash && finalized) ? "Run is finalized and locked" : "Display Presentation Denomination";
    }
}

async function onTopNavDenominationChange(val) {
    if (!val) return;
    if (activeNavSection === 'DASHBOARDS' && typeof window.onDashboardDenominationChange === 'function') {
        await window.onDashboardDenominationChange(val);
        return;
    }
    activeDenomination = val;
    try {
        const res = await fetch("/api/runs/denomination", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ denomination: val })
        });
        const data = await res.json();
        if (data && data.success) {
            activeDenomination = data.denomination;
            activeDenominationFactor = data.denomination_factor || 1.0;
            activeDenominationLabel = data.denomination_label || 'Units';
            if (appStatus) {
                appStatus.denomination = data.denomination;
                appStatus.denomination_factor = data.denomination_factor;
                appStatus.denomination_label = data.denomination_label;
            }
            if (pipelineData) {
                pipelineData.denomination = data.denomination;
                pipelineData.denomination_factor = data.denomination_factor;
                pipelineData.denomination_label = data.denomination_label;
            }
            showToast("Denomination Updated", `Display scaled to ${activeDenominationLabel}.`, "info");
            renderActiveStepContent();
        }
    } catch (err) {
        console.error("Failed to update presentation denomination:", err);
    }
}

function renderPrerequisiteBanner() {
    const banner = document.getElementById("banner-prerequisites");
    const textEl = document.getElementById("text-prerequisites");
    if (!banner || !textEl) return;

    const prereqs = appStatus.missing_prerequisites || [];
    if (prereqs.length > 0) {
        textEl.innerHTML = `<strong>Attention Required:</strong> ${prereqs.map(p => escapeHtml(p)).join(" &bull; ")}`;
        banner.classList.remove("hidden");
    } else {
        banner.classList.add("hidden");
    }
}

function renderHITLBadge() {
    const btn = document.getElementById("btn-hitl-trigger");
    const countBadge = document.getElementById("badge-hitl-count");
    if (!btn || !countBadge) return;

    let pendingCount = 0;
    const tabs = (typeof getStep2EntityTabs === 'function') ? getStep2EntityTabs() : [];
    if (tabs.length > 0 && typeof getMappingsForEntity === 'function') {
        tabs.forEach(t => {
            const ms = getMappingsForEntity(t.entity_code);
            pendingCount += ms.filter(m => m.needs_review).length;
        });
    } else if (pipelineData && pipelineData.mapping_decisions && pipelineData.mapping_decisions.length > 0) {
        pendingCount = pipelineData.mapping_decisions.filter(m => m.needs_review).length;
    } else if (appStatus && appStatus.hitl_pending_reviews) {
        pendingCount = appStatus.hitl_pending_reviews.length;
    }

    if (pendingCount > 0) {
        countBadge.textContent = pendingCount;
        btn.classList.remove("hidden");
        btn.classList.add("flex");
    } else {
        countBadge.textContent = "0";
        btn.classList.add("hidden");
        btn.classList.remove("flex");
    }
}

function switchNavSection(section) {
    if (typeof hideFormula === 'function') hideFormula();
    if (typeof window.hasPerm === "function") {
        const navPermMap = {
            DASHBOARDS: "dashboards.view",
            COMPANIES: "companies.view",
            PIPELINE: "pipeline.view",
            AUDIT: "audit.view",
            MULTI_PERIOD: "multi_period.view",
        };
        const reqPerm = navPermMap[section];
        if (reqPerm && !window.hasPerm(reqPerm)) {
            const fallback = (typeof window.getFirstPermittedNavSection === "function") ? window.getFirstPermittedNavSection() : null;
            if (fallback && fallback !== section) {
                section = fallback;
            } else {
                activeNavSection = section;
                ["view-dashboards", "view-companies", "view-conso-launcher", "view-pipeline-run", "view-observability", "view-multi-period", "pipeline-stepper-container"]
                    .forEach(id => document.getElementById(id)?.classList.add("hidden"));
                let emptyHost = document.getElementById("rbac-no-access-panel");
                if (!emptyHost) {
                    emptyHost = document.createElement("div");
                    emptyHost.id = "rbac-no-access-panel";
                    emptyHost.className = "max-w-lg mx-auto my-20 p-6 rounded-2xl border border-slate-200 bg-slate-50 text-center space-y-2 text-xs";
                    emptyHost.innerHTML = `<h3 class="text-sm font-bold text-kpmg-navy">Workspace Access Restricted</h3><p class="text-slate-500">Your active persona currently has no pages enabled. Contact your Product Controller (CFO) to grant page permissions.</p>`;
                    document.getElementById("main-layout-container")?.appendChild(emptyHost);
                }
                emptyHost.classList.remove("hidden");
                return;
            }
        }
        document.getElementById("rbac-no-access-panel")?.classList.add("hidden");
    }
    activeNavSection = section;
    activeSection = (section === 'AUDIT') ? 'AUDIT' : 'RUN';
    try {
        localStorage.setItem("fs_conso_active_nav_section", section);
    } catch (_) { }

    const itemDashboards = document.getElementById("nav-item-dashboards");
    const itemCompanies = document.getElementById("nav-item-companies");
    const itemPipeline = document.getElementById("nav-item-pipeline");
    const itemAudit = document.getElementById("nav-item-audit");
    const itemMultiPeriod = document.getElementById("nav-item-multi-period");

    [itemDashboards, itemCompanies, itemPipeline, itemAudit, itemMultiPeriod].forEach(el => el?.classList.remove("active"));

    if (section === 'DASHBOARDS') {
        itemDashboards?.classList.add("active");
    } else if (section === 'COMPANIES') {
        itemCompanies?.classList.add("active");
    } else if (section === 'PIPELINE') {
        itemPipeline?.classList.add("active");
    } else if (section === 'AUDIT') {
        itemAudit?.classList.add("active");
    } else if (section === 'MULTI_PERIOD') {
        itemMultiPeriod?.classList.add("active");
    }

    // Direct click on Consolidation in left sidebar nav defaults to fresh run launcher
    if (section === 'PIPELINE' && !isNavigatingDirectly) {
        isLauncherActive = true;
    }

    renderHeaderStatus();

    const viewDashboards = document.getElementById("view-dashboards");
    const viewCompanies = document.getElementById("view-companies");
    const viewLauncher = document.getElementById("view-conso-launcher");
    const viewPipeline = document.getElementById("view-pipeline-run");
    const viewAudit = document.getElementById("view-observability");
    const viewMultiPeriod = document.getElementById("view-multi-period");
    const stepperContainer = document.getElementById("pipeline-stepper-container");

    if (section === 'DASHBOARDS') {
        viewDashboards?.classList.remove("hidden");
        viewCompanies?.classList.add("hidden");
        viewLauncher?.classList.add("hidden");
        viewPipeline?.classList.add("hidden");
        viewAudit?.classList.add("hidden");
        viewMultiPeriod?.classList.add("hidden");
        stepperContainer?.classList.add("hidden");
        if (typeof window.renderDashboardWorkspace === "function") {
            window.renderDashboardWorkspace();
        }
    } else if (section === 'COMPANIES') {
        viewDashboards?.classList.add("hidden");
        viewCompanies?.classList.remove("hidden");
        viewLauncher?.classList.add("hidden");
        viewPipeline?.classList.add("hidden");
        viewAudit?.classList.add("hidden");
        viewMultiPeriod?.classList.add("hidden");
        stepperContainer?.classList.add("hidden");
        renderCompanyWorkspace();
    } else if (section === 'PIPELINE') {
        viewDashboards?.classList.add("hidden");
        viewCompanies?.classList.add("hidden");
        viewAudit?.classList.add("hidden");
        viewMultiPeriod?.classList.add("hidden");
        if (isLauncherActive) {
            viewLauncher?.classList.remove("hidden");
            viewPipeline?.classList.add("hidden");
            stepperContainer?.classList.add("hidden");
            populateLauncherCompanies();
        } else {
            viewLauncher?.classList.add("hidden");
            viewPipeline?.classList.remove("hidden");
            stepperContainer?.classList.remove("hidden");
            renderStepperState();
            renderActiveStepContent();
        }
    } else if (section === 'AUDIT') {
        viewDashboards?.classList.add("hidden");
        viewCompanies?.classList.add("hidden");
        viewLauncher?.classList.add("hidden");
        viewPipeline?.classList.add("hidden");
        viewMultiPeriod?.classList.add("hidden");
        viewAudit?.classList.remove("hidden");
        stepperContainer?.classList.add("hidden");
        fetchAndRenderAuditRuns();
    } else if (section === 'MULTI_PERIOD') {
        viewDashboards?.classList.add("hidden");
        viewCompanies?.classList.add("hidden");
        viewLauncher?.classList.add("hidden");
        viewPipeline?.classList.add("hidden");
        viewAudit?.classList.add("hidden");
        viewMultiPeriod?.classList.remove("hidden");
        stepperContainer?.classList.add("hidden");
        if (typeof window.renderMultiPeriodWorkspace === "function") {
            window.renderMultiPeriodWorkspace();
        }
    }
}

// Backward compatibility alias
function switchSection(section) {
    if (section === 'RUN') {
        switchNavSection('PIPELINE');
    } else if (section === 'AUDIT') {
        switchNavSection('AUDIT');
    } else {
        switchNavSection(section);
    }
}

// -------------------------------------------------------------
// High-Density Institutional Ledger Directory: Clean Toolbar, Sort & Filter
// -------------------------------------------------------------

function initToolbarDropdowns() {
    document.addEventListener("click", (e) => {
        const sortContainer = document.getElementById("sort-dropdown-container");
        const filterContainer = document.getElementById("filter-dropdown-container");
        const cfsFmtContainer = document.getElementById("cfs-company-format-container");
        const sealPopover = document.getElementById("audit-seal-floating-popover");
        if (sortContainer && !sortContainer.contains(e.target)) {
            closeSortDropdown();
        }
        if (filterContainer && !filterContainer.contains(e.target)) {
            closeFilterDropdown();
        }
        if (cfsFmtContainer && !cfsFmtContainer.contains(e.target)) {
            closeCfsCompanyFormatPopover();
        }
        if (sealPopover && !sealPopover.contains(e.target) && !(e.target && e.target.closest && e.target.closest("[data-audit-seal-btn='true']"))) {
            closeAuditSealPopover();
        }
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            closeSortDropdown();
            closeFilterDropdown();
            closeStep7Popovers();
            closeRunCommentsDrawer();
            closeAuditLockModal();
        }
    });
}

function handleCompanySearch(val) {
    companySearchQuery = (val || "").trim().toLowerCase();
    companyCurrentPage = 1;
    const clearBtn = document.getElementById("btn-clear-search");
    if (clearBtn) clearBtn.classList.toggle("hidden", !companySearchQuery);
    renderCompanyTableBody();
}

function clearCompanySearch() {
    const input = document.getElementById("company-directory-search");
    if (input) input.value = "";
    companySearchQuery = "";
    companyCurrentPage = 1;
    const clearBtn = document.getElementById("btn-clear-search");
    if (clearBtn) clearBtn.classList.add("hidden");
    renderCompanyTableBody();
}

// -------------------------------------------------------------
// Sort Popover Logic
// -------------------------------------------------------------

const SORT_OPTIONS = [
    { key: "name-asc", label: "Company Name (A → Z)" },
    { key: "name-desc", label: "Company Name (Z → A)" },
    { key: "code-asc", label: "Company Code (A → Z)" },
    { key: "subs-desc", label: "Most Subsidiaries" },
    { key: "subs-asc", label: "Least Subsidiaries" },
    { key: "coa-desc", label: "Most COA Accounts" },
    { key: "date-desc", label: "Recently Updated" }
];

function toggleSortDropdown(e) {
    if (e) e.stopPropagation();
    closeFilterDropdown();
    const menu = document.getElementById("sort-popover-menu");
    if (!menu) return;
    const isHidden = menu.classList.contains("hidden");
    if (isHidden) {
        renderSortOptionsList();
        menu.classList.remove("hidden");
    } else {
        menu.classList.add("hidden");
    }
}

function closeSortDropdown() {
    const menu = document.getElementById("sort-popover-menu");
    if (menu) menu.classList.add("hidden");
}

function renderSortOptionsList() {
    const container = document.getElementById("sort-options-list");
    if (!container) return;
    container.innerHTML = SORT_OPTIONS.map(opt => {
        const isSelected = (companySortKey === opt.key);
        return `
            <button type="button" onclick="selectSortOption('${escapeHtml(opt.key)}')"
                class="w-full text-left px-3 py-1.5 rounded-lg flex items-center justify-between text-xs transition cursor-pointer select-none ${isSelected ? 'bg-blue-50 text-kpmg-blue font-bold' : 'text-slate-700 hover:bg-slate-50 font-medium'
            }">
                <span>${escapeHtml(opt.label)}</span>
                ${isSelected ? '<span class="text-kpmg-blue font-bold text-xs">✓</span>' : ''}
            </button>
        `;
    }).join("");
}

function selectSortOption(key) {
    companySortKey = key;
    closeSortDropdown();
    updateSortButtonIndicator();
    renderCompanyTableBody();
}

function updateSortButtonIndicator() {
    const indicator = document.getElementById("sort-active-indicator");
    if (indicator) {
        indicator.classList.toggle("hidden", companySortKey === "name-asc");
    }
}

// -------------------------------------------------------------
// Filter Popover Logic (Subsidiary Scope & Base Currency)
// -------------------------------------------------------------

function toggleFilterDropdown(e) {
    if (e) e.stopPropagation();
    closeSortDropdown();
    const menu = document.getElementById("filter-popover-menu");
    if (!menu) return;
    const isHidden = menu.classList.contains("hidden");
    if (isHidden) {
        renderFilterOptionsContent();
        menu.classList.remove("hidden");
    } else {
        menu.classList.add("hidden");
    }
}

function closeFilterDropdown() {
    const menu = document.getElementById("filter-popover-menu");
    if (menu) menu.classList.add("hidden");
}

function renderFilterOptionsContent() {
    const subsContainer = document.getElementById("filter-subsidiaries-options");
    const currContainer = document.getElementById("filter-currency-options");
    const summaryEl = document.getElementById("filter-status-summary");
    if (!subsContainer || !currContainer) return;

    const allCount = (availableCompanies || []).length;
    const withSubsCount = (availableCompanies || []).filter(c => c.subsidiaries && c.subsidiaries.length > 0).length;
    const standaloneCount = (availableCompanies || []).filter(c => !c.subsidiaries || c.subsidiaries.length === 0).length;

    // Render subsidiary structure options
    subsContainer.innerHTML = `
        <label class="flex items-center space-x-2.5 p-1.5 rounded-lg hover:bg-slate-50 cursor-pointer transition select-none ${companyFilterCategory === 'ALL' ? 'bg-blue-50/60 font-semibold text-kpmg-navy' : 'text-slate-700'}">
            <input type="radio" name="popover-subs-filter" value="ALL" ${companyFilterCategory === 'ALL' ? 'checked' : ''} onchange="handleFilterCategoryChange('ALL')" class="text-kpmg-blue focus:ring-kpmg-blue h-3.5 w-3.5 cursor-pointer">
            <span class="text-xs flex-1">All Profiles</span>
            <span class="text-[10px] font-mono text-slate-400">${allCount}</span>
        </label>
        <label class="flex items-center space-x-2.5 p-1.5 rounded-lg hover:bg-slate-50 cursor-pointer transition select-none ${companyFilterCategory === 'WITH_SUBS' ? 'bg-blue-50/60 font-semibold text-kpmg-navy' : 'text-slate-700'}">
            <input type="radio" name="popover-subs-filter" value="WITH_SUBS" ${companyFilterCategory === 'WITH_SUBS' ? 'checked' : ''} onchange="handleFilterCategoryChange('WITH_SUBS')" class="text-kpmg-blue focus:ring-kpmg-blue h-3.5 w-3.5 cursor-pointer">
            <span class="text-xs flex-1">With Subsidiaries</span>
            <span class="text-[10px] font-mono text-slate-400">${withSubsCount}</span>
        </label>
        <label class="flex items-center space-x-2.5 p-1.5 rounded-lg hover:bg-slate-50 cursor-pointer transition select-none ${companyFilterCategory === 'STANDALONE' ? 'bg-blue-50/60 font-semibold text-kpmg-navy' : 'text-slate-700'}">
            <input type="radio" name="popover-subs-filter" value="STANDALONE" ${companyFilterCategory === 'STANDALONE' ? 'checked' : ''} onchange="handleFilterCategoryChange('STANDALONE')" class="text-kpmg-blue focus:ring-kpmg-blue h-3.5 w-3.5 cursor-pointer">
            <span class="text-xs flex-1">Standalone (0 Subs)</span>
            <span class="text-[10px] font-mono text-slate-400">${standaloneCount}</span>
        </label>
    `;

    // Extract dynamic reporting currencies from available companies
    const currenciesMap = {};
    (availableCompanies || []).forEach(c => {
        const curr = (c.reporting_currency || "").toUpperCase().trim();
        if (curr) {
            currenciesMap[curr] = (currenciesMap[curr] || 0) + 1;
        }
    });
    const currencyKeys = Object.keys(currenciesMap).sort();

    let currHtml = `
        <label class="flex items-center space-x-2.5 p-1.5 rounded-lg hover:bg-slate-50 cursor-pointer transition select-none ${companyFilterCurrency === 'ALL' ? 'bg-blue-50/60 font-semibold text-kpmg-navy' : 'text-slate-700'}">
            <input type="radio" name="popover-currency-filter" value="ALL" ${companyFilterCurrency === 'ALL' ? 'checked' : ''} onchange="handleFilterCurrencyChange('ALL')" class="text-kpmg-blue focus:ring-kpmg-blue h-3.5 w-3.5 cursor-pointer">
            <span class="text-xs flex-1">All Currencies</span>
            <span class="text-[10px] font-mono text-slate-400">${allCount}</span>
        </label>
    `;

    currencyKeys.forEach(curr => {
        const isChecked = (companyFilterCurrency === curr);
        currHtml += `
            <label class="flex items-center space-x-2.5 p-1.5 rounded-lg hover:bg-slate-50 cursor-pointer transition select-none ${isChecked ? 'bg-blue-50/60 font-semibold text-kpmg-navy' : 'text-slate-700'}">
                <input type="radio" name="popover-currency-filter" value="${escapeHtml(curr)}" ${isChecked ? 'checked' : ''} onchange="handleFilterCurrencyChange('${escapeHtml(curr)}')" class="text-kpmg-blue focus:ring-kpmg-blue h-3.5 w-3.5 cursor-pointer">
                <span class="text-xs flex-1 font-mono font-medium">${escapeHtml(curr)}</span>
                <span class="text-[10px] font-mono text-slate-400">${currenciesMap[curr]}</span>
            </label>
        `;
    });

    currContainer.innerHTML = currHtml;

    if (summaryEl) {
        const activeCount = (companyFilterCategory !== 'ALL' ? 1 : 0) + (companyFilterCurrency !== 'ALL' ? 1 : 0);
        summaryEl.textContent = activeCount > 0 ? `${activeCount} filter${activeCount > 1 ? 's' : ''} active` : 'Showing all profiles';
    }
}

function handleFilterCategoryChange(cat) {
    companyFilterCategory = cat;
    companyCurrentPage = 1;
    updateFilterBadge();
    renderFilterOptionsContent();
    renderCompanyTableBody();
}

function handleFilterCurrencyChange(curr) {
    companyFilterCurrency = curr;
    companyCurrentPage = 1;
    updateFilterBadge();
    renderFilterOptionsContent();
    renderCompanyTableBody();
}

function resetAllCompanyFilters() {
    companyFilterCategory = 'ALL';
    companyFilterCurrency = 'ALL';
    companyCurrentPage = 1;
    updateFilterBadge();
    renderFilterOptionsContent();
    renderCompanyTableBody();
}

function clearAllFiltersAndSearch() {
    clearCompanySearch();
    resetAllCompanyFilters();
}

function updateFilterBadge() {
    const badge = document.getElementById("filter-active-badge");
    const activeCount = (companyFilterCategory !== 'ALL' ? 1 : 0) + (companyFilterCurrency !== 'ALL' ? 1 : 0);
    if (badge) {
        if (activeCount > 0) {
            badge.textContent = String(activeCount);
            badge.classList.remove("hidden");
        } else {
            badge.classList.add("hidden");
        }
    }
}

// -------------------------------------------------------------
// Expansion & Sorter Filter Logic
// -------------------------------------------------------------

function toggleCompanyExpansion(companyId) {
    if (!companyId) return;
    if (expandedCompanyIds.has(companyId)) {
        expandedCompanyIds.delete(companyId);
    } else {
        expandedCompanyIds.add(companyId);
    }
    const tray = document.getElementById(`tray-${companyId}`);
    const chevron = document.getElementById(`chevron-${companyId}`);
    const row = document.getElementById(`row-${companyId}`);
    const isNowExpanded = expandedCompanyIds.has(companyId);

    if (tray) tray.classList.toggle("hidden", !isNowExpanded);
    if (chevron) chevron.classList.toggle("expanded", isNowExpanded);
    if (row) row.classList.toggle("is-expanded", isNowExpanded);
}

function filterAndSortCompanies() {
    let list = (availableCompanies || []).slice();

    // 1. Category Filter (Subsidiary Structure)
    if (companyFilterCategory === 'WITH_SUBS') {
        list = list.filter(c => (c.subsidiaries && c.subsidiaries.length > 0));
    } else if (companyFilterCategory === 'STANDALONE') {
        list = list.filter(c => (!c.subsidiaries || c.subsidiaries.length === 0));
    }

    // 2. Base Reporting Currency Filter
    if (companyFilterCurrency && companyFilterCurrency !== 'ALL') {
        list = list.filter(c => (c.reporting_currency || "").toUpperCase() === companyFilterCurrency.toUpperCase());
    }

    // 3. Search Query Filter
    if (companySearchQuery) {
        const q = companySearchQuery;
        list = list.filter(c => {
            const nameMatch = (c.company_name || "").toLowerCase().includes(q);
            const codeMatch = (c.company_code || "").toLowerCase().includes(q);
            const idMatch = (c.company_id || "").toLowerCase().includes(q);
            const currMatch = (c.reporting_currency || "").toLowerCase().includes(q);
            const subMatch = (c.subsidiaries || []).some(s =>
                (s.entity_name || "").toLowerCase().includes(q) ||
                (s.company_reg_number || "").toLowerCase().includes(q) ||
                (s.country_of_inc || "").toLowerCase().includes(q) ||
                (s.input_currency || "").toLowerCase().includes(q)
            );
            return nameMatch || codeMatch || idMatch || currMatch || subMatch;
        });
    }

    // 4. Multi-Attribute Sorter
    list.sort((a, b) => {
        switch (companySortKey) {
            case 'name-asc':
                return (a.company_name || "").localeCompare(b.company_name || "", undefined, { sensitivity: 'base' });
            case 'name-desc':
                return (b.company_name || "").localeCompare(a.company_name || "", undefined, { sensitivity: 'base' });
            case 'code-asc':
                return (a.company_code || a.company_id || "").localeCompare(b.company_code || b.company_id || "", undefined, { sensitivity: 'base' });
            case 'subs-desc':
                return (b.subsidiaries?.length || 0) - (a.subsidiaries?.length || 0);
            case 'subs-asc':
                return (a.subsidiaries?.length || 0) - (b.subsidiaries?.length || 0);
            case 'coa-desc':
                return (b.coa_account_count || 0) - (a.coa_account_count || 0);
            case 'date-desc':
                return (b.updated_at || b.created_at || "").localeCompare(a.updated_at || a.created_at || "");
            default:
                return 0;
        }
    });

    return list;
}

// -------------------------------------------------------------
// Enterprise Data Pagination Controls
// -------------------------------------------------------------

function renderPaginationControls({
    idPrefix = "page",
    currentPage = 1,
    totalItems = 0,
    pageSize = 10,
    pageSizeOptions = [10, 25, 50, 100],
    itemLabelSingular = "item",
    itemLabelPlural = "items",
    onPageChangeFnName = "goToPage",
    onPageSizeChangeFnName = "changePageSize"
}) {
    if (totalItems <= 0) return "";

    const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
    const validCurrentPage = Math.min(Math.max(1, currentPage), totalPages);
    const startItem = (validCurrentPage - 1) * pageSize + 1;
    const endItem = Math.min(validCurrentPage * pageSize, totalItems);
    const label = totalItems === 1 ? itemLabelSingular : itemLabelPlural;

    // Smart windowing for page buttons
    const pages = [];
    if (totalPages <= 7) {
        for (let i = 1; i <= totalPages; i++) pages.push(i);
    } else {
        if (validCurrentPage <= 4) {
            pages.push(1, 2, 3, 4, 5, "...", totalPages);
        } else if (validCurrentPage >= totalPages - 3) {
            pages.push(1, "...", totalPages - 4, totalPages - 3, totalPages - 2, totalPages - 1, totalPages);
        } else {
            pages.push(1, "...", validCurrentPage - 1, validCurrentPage, validCurrentPage + 1, "...", totalPages);
        }
    }

    const prevDisabled = validCurrentPage <= 1;
    const nextDisabled = validCurrentPage >= totalPages;

    const pageButtonsHtml = pages.map((p) => {
        if (p === "...") {
            return `<span class="px-1.5 py-1 text-xs text-slate-400 select-none">…</span>`;
        }
        const isActive = p === validCurrentPage;
        return `
            <button type="button"
                onclick="${onPageChangeFnName}(${p})"
                class="min-w-[28px] h-7 px-2 rounded text-xs font-mono font-medium transition flex items-center justify-center btn-tactile ${isActive
                ? 'bg-kpmg-blue text-white shadow-xs font-bold pointer-events-none'
                : 'bg-white hover:bg-slate-100 text-slate-700 border border-slate-200 cursor-pointer'
            }"
                aria-label="Page ${p}" ${isActive ? 'aria-current="page"' : ''}>
                ${p}
            </button>
        `;
    }).join("");

    const pageSizeSelectHtml = `
        <div class="flex items-center space-x-1.5 text-xs text-slate-500">
            <span class="whitespace-nowrap">Rows per page:</span>
            <select onchange="${onPageSizeChangeFnName}(Number(this.value))"
                class="h-7 px-2 py-0.5 rounded border border-slate-200 bg-white text-xs font-mono text-slate-700 hover:border-slate-300 focus:outline-none focus:ring-1 focus:ring-kpmg-blue cursor-pointer shadow-2xs">
                ${pageSizeOptions.map(opt => `<option value="${opt}" ${opt === pageSize ? 'selected' : ''}>${opt}</option>`).join("")}
            </select>
        </div>
    `;

    return `
        <div class="fin-pagination-bar border-t border-slate-200 bg-slate-50/70 px-4 py-2.5 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-600 select-none">
            <!-- Left: Showing summary -->
            <div class="flex items-center space-x-1 text-xs text-slate-500">
                <span>Showing</span>
                <span class="font-mono font-semibold text-slate-800">${startItem}</span>
                <span>–</span>
                <span class="font-mono font-semibold text-slate-800">${endItem}</span>
                <span>of</span>
                <span class="font-mono font-semibold text-slate-800">${totalItems}</span>
                <span>${escapeHtml(label)}</span>
            </div>

            <!-- Right: Controls -->
            <div class="flex flex-wrap items-center gap-3">
                ${pageSizeSelectHtml}

                <div class="inline-flex items-center space-x-1">
                    <!-- Prev Page -->
                    <button type="button"
                        onclick="${onPageChangeFnName}(${validCurrentPage - 1})"
                        ${prevDisabled ? 'disabled' : ''}
                        class="h-7 px-2 rounded border border-slate-200 bg-white text-slate-700 text-xs font-medium transition flex items-center justify-center btn-tactile ${prevDisabled ? 'opacity-40 cursor-not-allowed pointer-events-none' : 'hover:bg-slate-100 cursor-pointer'
        }"
                        title="Previous page">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
                        </svg>
                    </button>

                    <!-- Page Numbers -->
                    ${pageButtonsHtml}

                    <!-- Next Page -->
                    <button type="button"
                        onclick="${onPageChangeFnName}(${validCurrentPage + 1})"
                        ${nextDisabled ? 'disabled' : ''}
                        class="h-7 px-2 rounded border border-slate-200 bg-white text-slate-700 text-xs font-medium transition flex items-center justify-center btn-tactile ${nextDisabled ? 'opacity-40 cursor-not-allowed pointer-events-none' : 'hover:bg-slate-100 cursor-pointer'
        }"
                        title="Next page">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                        </svg>
                    </button>
                </div>
            </div>
        </div>
    `;
}

function renderCompanyWorkspace() {
    const container = document.getElementById("company-perimeter-content");
    const toolbar = document.getElementById("company-directory-toolbar");
    if (!container) return;

    const totalCompanies = availableCompanies || [];

    if (totalCompanies.length === 0) {
        if (toolbar) toolbar.classList.add("hidden");
        container.innerHTML = `
            <div class="border border-dashed border-slate-300 rounded-2xl bg-slate-50/60 p-12 text-center space-y-4">
                <div class="w-12 h-12 rounded-xl bg-blue-50 border border-blue-200 text-kpmg-blue flex items-center justify-center mx-auto">
                    <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
                    </svg>
                </div>
                <div class="max-w-md mx-auto space-y-1">
                    <h3 class="font-bold text-sm text-kpmg-navy">No Company Profiles Added Yet</h3>
                    <p class="text-xs text-kpmg-muted leading-relaxed">
                        Create your first company profile with its reporting currency, subsidiary ownership structure, and base Chart of Accounts to begin consolidation.
                    </p>
                </div>
                <div>
                    <button onclick="openCreateProfileModal()" class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1 shadow-xs btn-tactile cursor-pointer" title="Create Company Profile">
                        <svg class="w-3 h-3 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
                        </svg>
                        <span>Create</span>
                    </button>
                </div>
            </div>
        `;
        return;
    }

    if (toolbar) {
        toolbar.classList.remove("hidden");
        toolbar.classList.add("flex");
    }

    updateFilterBadge();
    updateSortButtonIndicator();
    renderCompanyTableBody();
}

function renderCompanyTableBody() {
    const container = document.getElementById("company-perimeter-content");
    if (!container) return;

    const filtered = filterAndSortCompanies();

    if (filtered.length === 0) {
        const hasFilters = companyFilterCategory !== 'ALL' || companyFilterCurrency !== 'ALL' || !!companySearchQuery;
        container.innerHTML = `
            <div class="border border-slate-200 rounded-xl bg-slate-50/50 p-8 text-center space-y-2">
                <p class="text-xs text-slate-600 font-medium">No company profiles match ${companySearchQuery ? `search query <strong class="text-kpmg-navy">"${escapeHtml(companySearchQuery)}"</strong>` : 'current filter criteria'}.</p>
                ${hasFilters ? `<button onclick="clearAllFiltersAndSearch()" class="text-xs text-kpmg-blue font-semibold hover:underline cursor-pointer">Reset search and filters</button>` : ''}
            </div>
        `;
        return;
    }

    const totalPages = Math.max(1, Math.ceil(filtered.length / companyPageSize));
    if (companyCurrentPage > totalPages) {
        companyCurrentPage = totalPages;
    }
    if (companyCurrentPage < 1) {
        companyCurrentPage = 1;
    }

    const startIndex = (companyCurrentPage - 1) * companyPageSize;
    const endIndex = Math.min(startIndex + companyPageSize, filtered.length);
    const pagedCompanies = filtered.slice(startIndex, endIndex);

    const rowsHtml = pagedCompanies.map(comp => {
        const subs = comp.subsidiaries || [];
        const isExpanded = expandedCompanyIds.has(comp.company_id);
        const whollyOwnedCount = subs.filter(s => Number(s.ownership_pct) >= 100).length;
        const nciCount = subs.length - whollyOwnedCount;
        const subCurrencies = Array.from(new Set(subs.map(s => s.input_currency).filter(Boolean)));
        const coaAccounts = comp.coa_account_count || 0;
        const coaFile = comp.coa_filename || "Chart of Accounts";

        const nestedSubsidiaryTable = subs.length > 0 ? `
            <div class="overflow-x-auto rounded-lg border border-slate-200 bg-white">
                <table class="w-full text-left border-collapse text-xs">
                    <thead class="bg-slate-100/80 border-b border-slate-200 text-[10px] font-bold text-slate-500 uppercase tracking-wider">
                        <tr>
                            <th class="w-8 px-3 py-2 text-center">#</th>
                            <th class="px-3 py-2">Subsidiary Entity</th>
                            <th class="px-3 py-2">Reg. Number</th>
                            <th class="px-3 py-2">Country of Inc.</th>
                            <th class="px-3 py-2">Date of Inc.</th>
                            <th class="px-3 py-2 text-center">Currency</th>
                            <th class="px-3 py-2 text-right">Ownership %</th>
                            <th class="px-3 py-2 text-right">NCI %</th>
                            <th class="px-3 py-2 text-center">Acquisition Date</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100">
                        ${subs.map((s, idx) => `
                            <tr class="hover:bg-slate-50/80 transition">
                                <td class="px-3 py-2 font-mono text-[11px] text-slate-400 text-center">${idx + 1}</td>
                                <td class="px-3 py-2 text-slate-700">
                                    <div class="flex items-center space-x-1.5">
                                        <span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric flex-shrink-0"></span>
                                        <span>${escapeHtml(s.entity_name)}</span>
                                    </div>
                                </td>
                                <td class="px-3 py-2 font-mono text-[11px] text-slate-600">${s.company_reg_number ? escapeHtml(s.company_reg_number) : '<span class="text-slate-400">—</span>'}</td>
                                <td class="px-3 py-2 text-slate-700">${s.country_of_inc ? escapeHtml(s.country_of_inc) : '<span class="text-slate-400">—</span>'}</td>
                                <td class="px-3 py-2 font-mono text-[11px] text-slate-600">${s.date_of_inc ? escapeHtml(formatDateOnly(s.date_of_inc)) : '<span class="text-slate-400">—</span>'}</td>
                                <td class="px-3 py-2 text-center font-mono text-xs text-slate-700">
                                    ${escapeHtml(s.input_currency)}
                                </td>
                                <td class="px-3 py-2 text-right font-mono text-xs text-slate-700">${Number(s.ownership_pct).toFixed(2)}%</td>
                                <td class="px-3 py-2 text-right font-mono text-xs text-slate-500">${Number(s.nci_pct).toFixed(2)}%</td>
                                <td class="px-3 py-2 text-center font-mono text-[11px] text-slate-700">${s.acquisition_date ? escapeHtml(formatDateOnly(s.acquisition_date)) : '<span class="text-slate-400">—</span>'}</td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            </div>
        ` : `
            <div class="px-4 py-3 rounded-lg border border-slate-200 bg-white text-xs text-slate-500 flex items-center justify-between">
                <span>Standalone Parent Entity — 0 Subsidiaries configured.</span>
                <button onclick="event.stopPropagation(); openEditProfileModal('${escapeHtml(comp.company_id)}')" class="text-kpmg-blue font-semibold hover:underline cursor-pointer">+ Add Subsidiaries</button>
            </div>
        `;

        return `
            <!-- Primary High-Density Company Row (~42px) -->
            <tr id="row-${escapeHtml(comp.company_id)}"
                onclick="toggleCompanyExpansion('${escapeHtml(comp.company_id)}')"
                class="fin-ledger-row ${isExpanded ? 'is-expanded' : ''} cursor-pointer group select-none">
                
                <!-- Expand Chevron (1-Click Toggle) -->
                <td class="px-3 py-2 text-center w-10">
                    <span id="chevron-${escapeHtml(comp.company_id)}" class="chevron-icon ${isExpanded ? 'expanded' : ''} text-slate-400 group-hover:text-kpmg-blue text-xs font-mono font-bold">▶</span>
                </td>

                <!-- Headerless Unboxed Company Symbol Column (32x32) -->
                <td class="company-symbol-col w-14 text-center align-middle">
                    ${comp.has_logo
                        ? `<img src="/api/companies/${encodeURIComponent(comp.company_id)}/logo?v=${encodeURIComponent(comp.logo_updated_at || '1')}" alt="${escapeHtml(comp.company_name)}" class="w-8 h-8 min-w-[32px] mx-auto object-contain flex-shrink-0" />`
                        : `<span class="w-8 h-8 min-w-[32px] mx-auto flex items-center justify-center text-[11px] font-mono font-semibold tracking-tight text-slate-400 select-none">${escapeHtml((comp.company_code || comp.company_name || 'C').slice(0, 2).toUpperCase())}</span>`}
                </td>

                <!-- Company Name -->
                <td class="px-3 py-2 align-middle">
                    <span class="text-xs font-semibold text-slate-800 group-hover:text-kpmg-navy transition">${escapeHtml(comp.company_name)}</span>
                </td>

                <!-- Company Code -->
                <td class="px-3 py-2 whitespace-nowrap align-middle">
                    <span class="inline-flex items-center px-1.5 py-0.5 rounded bg-slate-100/80 font-mono text-[11px] font-medium text-slate-500 tracking-tight">${escapeHtml(comp.company_code || comp.company_id)}</span>
                </td>

                <!-- Reporting Currency -->
                <td class="px-3 py-2 text-center whitespace-nowrap">
                    <span class="font-mono text-xs text-slate-700">${escapeHtml(comp.reporting_currency)}</span>
                </td>

                <!-- Subsidiaries Count -->
                <td class="px-3 py-2 whitespace-nowrap">
                    <span class="font-mono text-xs text-slate-700">${subs.length}</span>
                </td>

                <!-- Subsidiary Currencies -->
                <td class="px-3 py-2 whitespace-nowrap">
                    <span class="font-mono text-xs text-slate-700">${escapeHtml(subCurrencies.length > 0 ? subCurrencies.join(", ") : "—")}</span>
                </td>

                <!-- Base Chart of Accounts -->
                <td class="px-3 py-2 whitespace-nowrap" title="${escapeHtml(coaFile)}">
                    <span class="font-mono text-xs text-slate-700">${coaAccounts} GL Accounts</span>
                </td>

                <!-- Created Timestamp -->
                <td class="px-3 py-2 whitespace-nowrap font-mono text-[11px] text-slate-500">
                    ${formatDateTime(comp.created_at)}
                </td>

                <!-- Last Updated Timestamp -->
                <td class="px-3 py-2 whitespace-nowrap font-mono text-[11px] text-slate-500">
                    ${formatDateTime(comp.updated_at || comp.created_at)}
                </td>

                <!-- 1-Click Icon Actions (Statement Formats, Report Formats, Pencil & Trash Icons - Ghost Style) -->
                <td class="px-3 py-2 text-right whitespace-nowrap" onclick="event.stopPropagation()">
                    <div class="inline-flex items-center space-x-1">
                        ${(typeof window.hasPerm !== "function" || window.hasPerm("companies.formats")) ? `
                        <button onclick="openCompanyStatementFormatsModal('${escapeHtml(comp.company_id)}')"
                            class="relative w-7 h-7 rounded text-slate-400 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile"
                            title="Statement Formats (Balance Sheet, P&amp;L &amp; Cash Flow)">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M3 6h18M3 14h18M3 18h18" />
                            </svg>
                            ${(comp.coa_account_count > 0 || comp.has_cash_flow_template) ? `<span class="absolute top-1 right-1 w-1.5 h-1.5 rounded-full ${comp.has_cash_flow_template ? 'bg-emerald-500' : 'bg-kpmg-electric'}"></span>` : ''}
                        </button>` : ''}
                        ${(typeof window.hasPerm !== "function" || window.hasPerm("companies.disclosures")) ? `
                        <button onclick="openCompanyDisclosuresDrawer('${escapeHtml(comp.company_id)}')"
                            class="relative w-7 h-7 rounded text-slate-400 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile"
                            title="Report Formats & Note Disclosures (${comp.disclosure_count || 0} saved)">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                            </svg>
                            ${(comp.disclosure_count || 0) > 0 ? `<span class="absolute -top-0.5 -right-0.5 min-w-[14px] h-[14px] px-0.5 rounded-full bg-kpmg-blue text-white font-mono text-[9px] font-bold flex items-center justify-center leading-none">${comp.disclosure_count}</span>` : ''}
                        </button>` : ''}
                        ${(typeof window.hasPerm !== "function" || window.hasPerm("companies.edit")) ? `
                        <button onclick="openEditProfileModal('${escapeHtml(comp.company_id)}')"
                            class="w-7 h-7 rounded text-slate-400 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile"
                            title="Edit Profile & Base COA">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
                            </svg>
                        </button>` : ''}
                        ${(typeof window.hasPerm !== "function" || window.hasPerm("companies.delete")) ? `
                        <button onclick="openDeleteProfileModal('${escapeHtml(comp.company_id)}')"
                            class="w-7 h-7 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition flex items-center justify-center cursor-pointer btn-tactile"
                            title="Delete Profile">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                            </svg>
                        </button>` : ''}
                    </div>
                </td>
            </tr>

            <!-- Expandable Nested Tray for Subsidiaries & Master Details -->
            <tr id="tray-${escapeHtml(comp.company_id)}" class="company-detail-tray ${isExpanded ? '' : 'hidden'} bg-slate-50/70 border-b border-slate-200">
                <td colspan="11" class="p-4 pl-12 pr-6">
                    <div class="space-y-3">
                        <!-- Summary Ribbon inside Tray -->
                        <div class="flex flex-wrap items-center justify-between text-xs text-slate-600 gap-2 border-b border-slate-200 pb-2.5">
                            <div class="flex flex-wrap items-center gap-3">
                                <span>Parent Code: <strong class="font-mono text-kpmg-navy">${escapeHtml(comp.company_code || comp.company_id)}</strong></span>
                                <span class="text-slate-300">•</span>
                                <span>Functional Base: <strong class="font-mono text-kpmg-blue">${escapeHtml(comp.reporting_currency)}</strong></span>
                                <span class="text-slate-300">•</span>
                                <span>COA File: <strong class="font-mono text-slate-700">${escapeHtml(coaFile)}</strong> (${coaAccounts} accounts${comp.coa_uploaded_at ? ` • ${escapeHtml(comp.coa_uploaded_at)}` : ''})</span>
                                <span class="text-slate-300">•</span>
                                <button type="button" onclick="event.stopPropagation(); openCompanyStatementFormatsModal('${escapeHtml(comp.company_id)}')" class="text-kpmg-blue hover:text-kpmg-navy font-semibold hover:underline cursor-pointer">
                                    Statement Formats: BS &bull; P&amp;L &bull; Cash Flow &rarr;
                                </button>
                                <span class="text-slate-300">•</span>
                                <button type="button" onclick="event.stopPropagation(); openCompanyDisclosuresDrawer('${escapeHtml(comp.company_id)}')" class="text-kpmg-blue hover:text-kpmg-navy font-semibold hover:underline cursor-pointer">
                                    Report Formats: <strong class="font-mono">${comp.disclosure_count || 0}</strong> saved &rarr;
                                </button>
                            </div>
                            <div class="text-[11px] text-slate-500 font-mono flex items-center space-x-3">
                                <span>Created: <strong class="text-slate-700">${formatDateTime(comp.created_at)}</strong></span>
                                <span class="text-slate-300">•</span>
                                <span>Updated: <strong class="text-slate-700">${formatDateTime(comp.updated_at || comp.created_at)}</strong></span>
                            </div>
                        </div>

                        <!-- Nested Subsidiary Table -->
                        ${nestedSubsidiaryTable}
                    </div>
                </td>
            </tr>
        `;
    }).join("");

    const paginationHtml = renderPaginationControls({
        idPrefix: "company-page",
        currentPage: companyCurrentPage,
        totalItems: filtered.length,
        pageSize: companyPageSize,
        pageSizeOptions: [10, 25, 50, 100],
        itemLabelSingular: "profile",
        itemLabelPlural: "profiles",
        onPageChangeFnName: "goToCompanyPage",
        onPageSizeChangeFnName: "changeCompanyPageSize"
    });

    container.innerHTML = `
        <div class="rounded-xl border border-slate-200 bg-white shadow-2xs overflow-hidden">
            <div class="overflow-x-auto">
                <table class="w-full text-left border-collapse fin-ledger-table">
                    <thead class="bg-slate-50 border-b border-slate-200 text-[10px] font-bold text-slate-500 uppercase tracking-wider select-none sticky top-0 z-10">
                        <tr>
                            <th class="w-10 px-3 py-2.5 text-center"></th>
                            <th class="company-symbol-col w-14" aria-label="Company Symbol"></th>
                            <th class="px-3 py-2.5">Company Name</th>
                            <th class="px-3 py-2.5">Code</th>
                            <th class="px-3 py-2.5 text-center">Currency</th>
                            <th class="px-3 py-2.5">Subsidiaries</th>
                            <th class="px-3 py-2.5">Subsidiary Currencies</th>
                            <th class="px-3 py-2.5">Base COA</th>
                            <th class="px-3 py-2.5">Created</th>
                            <th class="px-3 py-2.5">Last Updated</th>
                            <th class="px-3 py-2.5 text-right">Actions</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100 text-xs text-slate-800">
                        ${rowsHtml}
                    </tbody>
                </table>
            </div>
            ${paginationHtml}
        </div>
    `;
}

function goToCompanyPage(page) {
    companyCurrentPage = Math.max(1, page);
    renderCompanyTableBody();
}

function changeCompanyPageSize(newSize) {
    if (!newSize || newSize <= 0) return;
    const oldStartIndex = (companyCurrentPage - 1) * companyPageSize;
    companyPageSize = newSize;
    companyCurrentPage = Math.floor(oldStartIndex / newSize) + 1;
    renderCompanyTableBody();
}

function renderStepperState() {
    const completed = appStatus.completed_steps || [];
    const maxUnlocked = Math.max(1, (appStatus.current_step || 1));
    const mappings = (pipelineData && pipelineData.mapping_decisions) ? pipelineData.mapping_decisions : [];
    const hasPendingStep2Reviews = mappings.some(m => m.needs_review);
    const isFinalized = isRunFinalized();
    const totalSteps = getTotalPipelineSteps();

    for (let s = 1; s <= totalSteps; s++) {
        const btn = document.getElementById(`step-btn-${s}`);
        if (!btn) continue;

        btn.classList.remove("active", "completed", "locked", "review-needed", "cursor-not-allowed", "cursor-pointer", "rbac-restricted");

        const rbacPermitted = (typeof window.hasPerm !== "function") || window.hasPerm(`pipeline.step_${s}`);
        if (!rbacPermitted) {
            btn.classList.add("rbac-restricted");
            btn.dataset.rbacLocked = "true";
            const labelSpan = btn.querySelector("span:last-child");
            if (labelSpan) labelSpan.innerHTML = `${getStepTitle(s)} <svg class="inline-block w-2.5 h-2.5 ml-0.5 text-slate-400 -mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>`;
            continue;
        }
        btn.dataset.rbacLocked = "false";

        // Subtle lock glyph on step label when finalized
        const labelSpan = btn.querySelector("span:last-child");
        if (labelSpan) {
            const title = getStepTitle(s);
            if (isFinalized) {
                labelSpan.innerHTML = `${title} <svg class="inline-block w-2.5 h-2.5 ml-0.5 text-slate-400 -mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>`;
            } else {
                labelSpan.textContent = title;
            }
        }

        if (isFinalized) {
            if (s === activeStep) {
                btn.classList.add("active", "cursor-pointer");
            } else if (completed.includes(s)) {
                btn.classList.add("completed", "cursor-pointer");
            } else {
                btn.classList.add("locked", "cursor-not-allowed");
            }
            continue;
        }

        if (s === activeStep) {
            btn.classList.add("active", "cursor-pointer");
        } else if (s === 2 && hasPendingStep2Reviews) {
            btn.classList.add("review-needed", "cursor-pointer");
        } else if (completed.includes(s) && (s <= 2 || !hasPendingStep2Reviews)) {
            btn.classList.add("completed", "cursor-pointer");
        } else if (s <= maxUnlocked && (s <= 2 || !hasPendingStep2Reviews)) {
            btn.classList.add("cursor-pointer");
        } else if (isFormatPreviewStep(s)) {
            btn.classList.add("cursor-pointer");
        } else {
            btn.classList.add("locked", "cursor-not-allowed");
        }
    }
}

let lastMorphStep = null;

function _applyStepMorphAnimation(container, fromStep, toStep) {
    if (!container || fromStep == null || fromStep === toStep) return;
    container.classList.remove("step-morph-forward", "step-morph-backward");
    void container.offsetWidth;
    const animClass = toStep > fromStep ? "step-morph-forward" : "step-morph-backward";
    container.classList.add(animClass);
    container.addEventListener("animationend", () => {
        container.classList.remove("step-morph-forward", "step-morph-backward");
    }, { once: true });
}

function switchStep(step) {
    if (typeof hideFormula === 'function') hideFormula();
    if (activeNavSection !== 'PIPELINE') {
        switchNavSection('PIPELINE');
    }
    const totalStepsCheck = getTotalPipelineSteps();
    if (typeof window.hasPerm === "function" && !window.hasPerm(`pipeline.step_${step}`)) {
        let firstAllowed = null;
        for (let s = 1; s <= totalStepsCheck; s++) {
            if (window.hasPerm(`pipeline.step_${s}`)) { firstAllowed = s; break; }
        }
        if (firstAllowed && firstAllowed !== step) {
            step = firstAllowed;
        } else if (!firstAllowed) {
            activeStep = step;
            renderStepperState();
            const sc = document.getElementById("step-content");
            if (sc) sc.innerHTML = `<div class="p-10 text-center rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-500">All pipeline steps are currently restricted for your active persona.</div>`;
            return;
        }
    }
    const prevStep = lastMorphStep != null ? lastMorphStep : activeStep;
    const completed = appStatus.completed_steps || [];
    const totalSteps = getTotalPipelineSteps();
    if (isRunFinalized() && completed.length >= totalSteps) {
        activeStep = Math.min(totalSteps, Math.max(1, step));
        try { if (activeRunId) sessionStorage.setItem(`fs_conso_step_${activeRunId}`, String(activeStep)); } catch (_) { }
        renderStepperState();
        renderActiveStepContent(prevStep !== activeStep ? prevStep : null);
        return;
    }
    const rawTbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const mappings = (pipelineData && pipelineData.mapping_decisions) ? pipelineData.mapping_decisions : [];
    const hasPendingStep2Reviews = mappings.some(m => m.needs_review);

    // GENERIC RULE: If anything in any given step is not complete, cannot proceed to the next step.
    // Exception: steps with supports_format_preview (e.g. Step 7 Format View) can open before consolidation finishes.
    const bypassForFormatPreview = isFormatPreviewStep(step);
    if (step >= 2 && !bypassForFormatPreview) {
        // Step 1 prerequisite: Raw TBs uploaded and verified
        if (rawTbs.length === 0 || appStatus.is_perimeter_complete === false) {
            showToast("Step Locked", "Cannot proceed to Step 2: Step 1 Ingestion is not complete. Please upload and validate all perimeter trial balances first.", "warning");
            activeStep = 1;
            renderStepperState();
            renderActiveStepContent();
            return;
        }
    }

    if (step >= 3 && !bypassForFormatPreview) {
        // Step 2 prerequisite: Chart of Accounts mapping complete with zero pending reviews
        if (mappings.length === 0 || hasPendingStep2Reviews || !completed.includes(2)) {
            const pendingCount = mappings.filter(m => m.needs_review).length;
            showToast("Step Locked", `Cannot proceed to Step ${step}: Step 2 Mapping is not complete. ${pendingCount > 0 ? `${pendingCount} account review(s) require resolution.` : 'Please resolve pending reviews in Step 2 first.'}`, "warning");
            activeStep = 2;
            renderStepperState();
            renderActiveStepContent();
            return;
        }
    }

    if (step >= 4 && !bypassForFormatPreview) {
        // Step 3 prerequisite: FX Translation complete
        if (!completed.includes(3) || !pipelineData.translated_tbs || pipelineData.translated_tbs.length === 0) {
            showToast("Step Locked", `Cannot proceed to Step ${step}: Step 3 Currency Translation is not complete.`, "warning");
            activeStep = 3;
            renderStepperState();
            renderActiveStepContent();
            return;
        }
    }

    if (step >= 5 && !bypassForFormatPreview) {
        // Step 4 prerequisite: Intercompany Eliminations complete
        if (!completed.includes(4) || !pipelineData.eliminations) {
            showToast("Step Locked", `Cannot proceed to Step ${step}: Step 4 Intercompany Eliminations are not complete.`, "warning");
            activeStep = 4;
            renderStepperState();
            renderActiveStepContent();
            return;
        }
    }

    if (step >= 6 && !bypassForFormatPreview) {
        // Step 5 prerequisite: Goodwill Calculation Schedule complete
        if (!completed.includes(5)) {
            showToast("Step Locked", "Cannot proceed to Step 6: Step 5 Goodwill schedule must be reviewed and confirmed first.", "warning");
            activeStep = 5;
            renderStepperState();
            renderActiveStepContent();
            return;
        }
    }

    if (step >= 7 && !isFormatPreviewStep(step)) {
        // Step 6 prerequisite: Consolidation Aggregation complete
        if (!completed.includes(6) || !pipelineData.consolidated_tb) {
            showToast("Step Locked", "Cannot proceed to Step 7: Step 6 Consolidation Aggregation is not complete.", "warning");
            activeStep = 6;
            renderStepperState();
            renderActiveStepContent();
            return;
        }
    }

    const targetStep = Math.min(getTotalPipelineSteps(), Math.max(1, step));
    activeStep = targetStep;
    try { if (activeRunId) sessionStorage.setItem(`fs_conso_step_${activeRunId}`, String(activeStep)); } catch (_) { }
    renderStepperState();
    renderActiveStepContent(prevStep !== targetStep ? prevStep : null);
}

function renderActiveStepContent(morphFromStep = null) {
    const container = document.getElementById("step-content");
    if (!container) return;

    if (activeStep === 1) renderStep1(container);
    else if (activeStep === 2) renderStep2(container);
    else if (activeStep === 3) renderStep3(container);
    else if (activeStep === 4) renderStep4(container);
    else if (activeStep === 5) renderStep5(container);
    else if (activeStep === 6) renderStep6(container);
    else if (activeStep === 7) renderStep7(container);

    if (morphFromStep != null && morphFromStep !== activeStep) {
        _applyStepMorphAnimation(container, morphFromStep, activeStep);
    }
    lastMorphStep = activeStep;
}

// ============================================================================
// STEP 1: DUAL-ENGINE INGESTION, MULTI-SHEET PARSING & PERIMETER APPROVAL
// ============================================================================

let step1ApprovalState = null;
let selectedSingleUploadEntity = null;
let selectedSingleFile = null;

async function fetchStep1ApprovalState() {
    try {
        const res = await fetch('/api/pipeline/ingestion-approval-state');
        const data = await res.json();
        if (data.success && data.approval_state) {
            step1ApprovalState = data.approval_state;
        }
    } catch (e) {
        console.error('Failed to fetch Step 1 approval state:', e);
    }
}

async function refreshCurrentStep() {
    showToast('Refreshing', 'Reloading workspace data...', 'info');
    await fetchStatus();
    await loadPipelineData();
    switchStep(activeStep || 1);
    const container = document.getElementById('step-content');
    if (container) {
        if (activeStep === 1) renderStep1(container);
        else if (activeStep === 2) renderStep2(container);
        else if (activeStep === 3) renderStep3(container);
        else if (activeStep === 4) renderStep4(container);
        else if (activeStep === 5) renderStep5(container);
        else if (activeStep === 6) renderStep6(container);
        else if (activeStep === 7) renderStep7(container);
    }
}

let uploadTriggeredFromConsolidate = false;

function onDirectUploadClick() {
    if (isRunFinalized()) {
        showToast("Run Finalized", "Consolidation run is finalized and locked.", "warning");
        return;
    }
    uploadTriggeredFromConsolidate = false;
    openBatchUploadModal();
}

async function onStep1ConsolidateClick() {
    if (isRunFinalized()) {
        showToast("Run Finalized", "Consolidation run is finalized and locked.", "warning");
        return;
    }
    const rawTbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const uploadedEntities = (appStatus && appStatus.uploaded_entities) ? appStatus.uploaded_entities : [];
    if (rawTbs.length === 0 && uploadedEntities.length === 0) {
        uploadTriggeredFromConsolidate = true;
        showToast("Upload Required", "Please upload entity trial balances before running consolidation.", "info");
        openBatchUploadModal();
        return;
    }

    if (appStatus && appStatus.is_perimeter_complete === false) {
        uploadTriggeredFromConsolidate = true;
        const missing = (appStatus.missing_entities || []).join(", ");
        showToast("Perimeter Incomplete", `Trial balances missing for ${missing || 'pending entities'}. Please upload all perimeter entities.`, "warning");
        openBatchUploadModal();
        return;
    }

    await startStep1AIMappingAndConsolidation();
}

function showStep2AgenticLoader() {
    const container = document.getElementById("step2-table-container");
    if (!container) return;
    let loader = document.getElementById("step2-agentic-loader");
    if (!loader) {
        loader = document.createElement("div");
        loader.id = "step2-agentic-loader";
        loader.className = "absolute inset-0 z-30 bg-white/85 backdrop-blur-[2px] rounded-lg flex flex-col items-center justify-center space-y-2.5 transition-all duration-300 select-none pointer-events-auto";
        loader.innerHTML = `
            <div class="relative p-[1px] rounded-2xl bg-gradient-to-r from-kpmg-blue via-[#0091DA] to-kpmg-navy shadow-md">
                <div class="flex items-center space-x-3 px-5 py-3 rounded-2xl bg-white/95 backdrop-blur-md">
                    <!-- High-End Geometric AI Animation Graphic -->
                    <div class="relative w-7 h-7 flex items-center justify-center shrink-0">
                        <svg class="w-7 h-7 animate-spin-slow" viewBox="0 0 32 32" fill="none">
                            <defs>
                                <linearGradient id="agentic-orbit-grad" x1="0%" y1="0%" x2="100%" y2="100%">
                                    <stop offset="0%" stop-color="#0091DA" />
                                    <stop offset="60%" stop-color="#00338D" />
                                    <stop offset="100%" stop-color="#D4AF37" />
                                </linearGradient>
                            </defs>
                            <!-- Orbital ring with dashed nodes -->
                            <circle cx="16" cy="16" r="12" stroke="url(#agentic-orbit-grad)" stroke-width="1.75" stroke-dasharray="8 5 3 5" stroke-linecap="round" />
                        </svg>
                        <svg class="w-4 h-4 absolute inset-0 m-auto animate-spin-reverse" viewBox="0 0 24 24" fill="none">
                            <circle cx="12" cy="12" r="8" stroke="#0091DA" stroke-width="1.25" stroke-dasharray="4 4" stroke-linecap="round" opacity="0.8" />
                        </svg>
                        <!-- Center Sparkle Node -->
                        <div class="w-2.5 h-2.5 rounded-full bg-gradient-to-tr from-kpmg-blue to-[#0091DA] shadow-xs animate-pulse-subtle"></div>
                    </div>
                    <div>
                        <div class="text-xs font-bold text-kpmg-navy tracking-wide flex items-center space-x-1.5">
                            <span>Fetch AI Agents Working</span>
                            <span class="inline-flex space-x-0.5">
                                <span class="w-1 h-1 rounded-full bg-kpmg-blue animate-bounce" style="animation-delay: 0s;"></span>
                                <span class="w-1 h-1 rounded-full bg-kpmg-blue animate-bounce" style="animation-delay: 0.15s;"></span>
                                <span class="w-1 h-1 rounded-full bg-kpmg-blue animate-bounce" style="animation-delay: 0.3s;"></span>
                            </span>
                        </div>
                        <div class="text-[10px] text-slate-500 font-medium mt-0.5">Standardizing local GL accounts against Group Chart of Accounts</div>
                    </div>
                </div>
            </div>
        `;
        container.classList.add("relative");
        container.appendChild(loader);
    }
}

function hideStep2AgenticLoader() {
    const loader = document.getElementById("step2-agentic-loader");
    if (loader && loader.parentNode) {
        loader.parentNode.removeChild(loader);
    }
}

async function startStep1AIMappingAndConsolidation() {
    // 1. Instantly navigate to Step 2 so the user lands directly on the Chart of Accounts Alignment page
    switchStep(2);

    // 2. Render subtle agentic loader over Step 2's alignment table
    showStep2AgenticLoader();

    try {
        const res = await fetch("/api/pipeline/run-mapping", {
            method: "POST"
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            showToast("Mapping Warning", data.detail || "AI Mapping encountered an issue. Reviewing in Step 2.", "warning");
        }
        await fetchStatus();
        await loadPipelineData();
    } catch (err) {
        showToast("Network Error", "Failed to run mapping: " + err, "error");
    } finally {
        hideStep2AgenticLoader();
        const container = document.getElementById("step-content");
        if (container && activeStep === 2) {
            renderStep2(container);
        }
        refreshHITLCounters();
        renderHITLBadge();
    }
}

function renderStep1(el) {
    const tbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const tbMap = new Map();
    tbs.forEach(tb => {
        if (tb.entity_code) {
            tbMap.set(tb.entity_code.toUpperCase(), tb);
        }
    });

    const perimeter = (appStatus && appStatus.perimeter_entities) ? appStatus.perimeter_entities : [];
    const hasPerimeter = perimeter.length > 0;

    let rowsHtml = '';
    if (hasPerimeter) {
        rowsHtml = perimeter.map(ent => {
            const tb = tbMap.get(ent.entity_code.toUpperCase());
            const isUploaded = !!tb;
            const displayName = ent.entity_name || (tb && tb.entity_name) || ent.entity_code;
            const currency = ent.currency || (tb && tb.currency) || '—';
            const holdingPct = ent.holding_percentage != null ? `${Math.round(ent.holding_percentage * 100)}%` : (ent.is_parent ? '100%' : '100%');
            const rolePill = ent.is_parent
                ? `<span class="px-1.5 py-0.2 rounded text-[10px] bg-blue-100 text-kpmg-blue font-semibold">PARENT</span>`
                : `<span class="px-1.5 py-0.2 rounded text-[10px] bg-slate-100 text-slate-600 font-medium">${holdingPct} OWNED</span>`;
            const icNoticePill = (isUploaded && tb.ic_columns_present === false)
                ? `<span class="px-1.5 py-0.2 rounded text-[10px] bg-amber-50 text-amber-700 border border-amber-200/80 font-medium cursor-help" title="Intercompany Flag (Y/N) &amp; Counterparty columns were not detected in this TB; all rows defaulted to 'N'. You can proceed normally without blocking.">No IC Cols (Assumed N)</span>`
                : '';

            // Detect issues for the row
            const issues = [];
            if (!isUploaded) {
                issues.push("Missing Trial Balance: No file uploaded or assigned for this perimeter entity.");
            } else {
                if (!tb.row_count || tb.row_count === 0) {
                    issues.push("Empty Trial Balance: 0 accounts found in the assigned sheet.");
                }
                if ((tb.total_debit === 0 || tb.total_debit == null) && (tb.total_credit === 0 || tb.total_credit == null) && tb.row_count > 0) {
                    issues.push("Amounts unpopulated: Debit and Credit columns were not identified or parsed.");
                }
                if (!tb.is_tallied && Math.abs(tb.signed_sum || 0) > 0.01) {
                    issues.push(`Unbalanced Trial Balance: Debits (${formatNum(tb.total_debit)}) != Credits (${formatNum(tb.total_credit)}), Discrepancy = ${formatNum(tb.signed_sum)}.`);
                }
            }

            let statusIndicatorHtml = '';
            if (issues.length === 0) {
                statusIndicatorHtml = `
                    <div class="w-5 h-5 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0 mt-0.5"
                         title="Ingestion Complete: Valid trial balance with ${tb.row_count} accounts (${formatNum(tb.total_debit)} Debits, ${formatNum(tb.total_credit)} Credits).">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" /></svg>
                    </div>
                `;
            } else {
                const issuesText = issues.map(iss => `• ${iss}`).join('\n');
                statusIndicatorHtml = `
                    <div class="w-5 h-5 rounded-full bg-rose-100 text-rose-700 flex items-center justify-center shrink-0 mt-0.5 cursor-help"
                         title="Issues detected:\n${issuesText}">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg>
                    </div>
                `;
            }

            if (isUploaded) {
                return `
                    <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition">
                        <td class="py-2.5 px-3 text-xs">
                            <div class="flex items-start space-x-2.5">
                                ${statusIndicatorHtml}
                                <div>
                                    <div class="font-bold text-kpmg-navy text-[13px] leading-snug">
                                        ${escapeHtml(displayName)}
                                    </div>
                                    <div class="flex items-center flex-wrap gap-1.5 mt-0.5 text-[11px] text-slate-500">
                                        <span class="font-mono font-semibold">${escapeHtml(ent.entity_code)}</span>
                                        <span>•</span>
                                        ${rolePill}
                                        ${icNoticePill}
                                    </div>
                                </div>
                            </div>
                        </td>
                        <td class="py-2.5 px-3 text-xs">
                            <span class="px-2 py-0.5 rounded bg-slate-100 font-mono text-[11px] font-semibold text-slate-700 border border-slate-200/60">${escapeHtml(currency)}</span>
                        </td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono">${tb.row_count}</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono">${formatNum(tb.total_debit)}</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono">${formatNum(tb.total_credit)}</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono font-bold ${tb.is_tallied ? 'text-emerald-600' : 'text-rose-600'}">${formatNum(tb.signed_sum)}</td>
                        <td class="text-center py-2.5 px-3 text-xs">
                            <span class="px-2.5 py-0.5 rounded text-[11px] font-semibold ${tb.is_tallied ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
                                ${tb.is_tallied ? 'Tallied (0.00)' : 'Unbalanced'}
                            </span>
                        </td>
                    </tr>
                `;
            } else {
                return `
                    <tr class="hover:bg-amber-50/30 border-b border-gray-100 transition bg-slate-50/40">
                        <td class="py-2.5 px-3 text-xs">
                            <div class="flex items-start space-x-2.5">
                                ${statusIndicatorHtml}
                                <div>
                                    <div class="font-bold text-slate-700 text-[13px] leading-snug">
                                        ${escapeHtml(displayName)}
                                    </div>
                                    <div class="flex items-center flex-wrap gap-1.5 mt-0.5 text-[11px] text-slate-500">
                                        <span class="font-mono font-semibold">${escapeHtml(ent.entity_code)}</span>
                                        <span>•</span>
                                        ${rolePill}
                                        ${icNoticePill}
                                    </div>
                                </div>
                            </div>
                        </td>
                        <td class="py-2.5 px-3 text-xs">
                            <span class="px-2 py-0.5 rounded bg-slate-100 font-mono text-[11px] font-semibold text-slate-500 border border-slate-200/60">${escapeHtml(currency)}</span>
                        </td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                        <td class="text-center py-2.5 px-3 text-xs">
                            <span class="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded text-[11px] font-semibold bg-rose-50 text-rose-700 border border-rose-200/80">
                                <span class="w-1.5 h-1.5 rounded-full bg-rose-500 mr-1 animate-pulse"></span>
                                Pending Upload
                            </span>
                        </td>
                    </tr>
                `;
            }
        }).join('');

        // Also check if any uploaded TB is outside perimeter (e.g. prior period or ad-hoc)
        const perimeterCodes = new Set(perimeter.map(p => p.entity_code.toUpperCase()));
        const extraTbs = tbs.filter(tb => !perimeterCodes.has((tb.entity_code || '').toUpperCase()));
        if (extraTbs.length > 0) {
            rowsHtml += extraTbs.map(tb => {
                const issues = [];
                if (!tb.row_count || tb.row_count === 0) issues.push("Empty Trial Balance: 0 accounts found.");
                if ((tb.total_debit === 0 || tb.total_debit == null) && (tb.total_credit === 0 || tb.total_credit == null) && tb.row_count > 0) {
                    issues.push("Amounts unpopulated: Debit and Credit columns were not identified.");
                }
                if (!tb.is_tallied && Math.abs(tb.signed_sum || 0) > 0.01) {
                    issues.push(`Unbalanced Trial Balance: Debits (${formatNum(tb.total_debit)}) != Credits (${formatNum(tb.total_credit)}), Discrepancy = ${formatNum(tb.signed_sum)}.`);
                }
                const indHtml = issues.length === 0
                    ? `<div class="w-5 h-5 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0 mt-0.5" title="Valid trial balance"><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" /></svg></div>`
                    : `<div class="w-5 h-5 rounded-full bg-rose-100 text-rose-700 flex items-center justify-center shrink-0 mt-0.5 cursor-help" title="Issues detected:\n${issues.map(i => `• ${i}`).join('\n')}"><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg></div>`;

                return `
                    <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition">
                        <td class="py-2.5 px-3 text-xs">
                            <div class="flex items-start space-x-2.5">
                                ${indHtml}
                                <div>
                                    <div class="font-bold text-kpmg-navy text-[13px] leading-snug">
                                        ${escapeHtml(tb.entity_name || tb.entity_code)}
                                    </div>
                                    <div class="flex items-center space-x-1.5 mt-0.5 text-[11px] text-slate-500">
                                        <span class="font-mono font-semibold">${escapeHtml(tb.entity_code)}</span>
                                        ${tb.is_prior_period ? '<span class="ml-1 px-1.5 py-0.2 rounded text-[9px] bg-slate-200 text-slate-700 font-mono">PRIOR</span>' : ''}
                                    </div>
                                </div>
                            </div>
                        </td>
                        <td class="py-2.5 px-3 text-xs"><span class="px-2 py-0.5 rounded bg-gray-100 font-mono text-[11px] font-semibold text-slate-700">${escapeHtml(tb.currency)}</span></td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono">${tb.row_count}</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono">${formatNum(tb.total_debit)}</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono">${formatNum(tb.total_credit)}</td>
                        <td class="num-cell py-2.5 px-3 text-xs font-mono font-bold ${tb.is_tallied ? 'text-emerald-600' : 'text-rose-600'}">${formatNum(tb.signed_sum)}</td>
                        <td class="text-center py-2.5 px-3 text-xs">
                            <span class="px-2.5 py-0.5 rounded text-[11px] font-semibold ${tb.is_tallied ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
                                ${tb.is_tallied ? 'Tallied (0.00)' : 'Unbalanced'}
                            </span>
                        </td>
                    </tr>
                `;
            }).join('');
        }
    } else {
        // Fallback when no perimeter is configured
        rowsHtml = tbs.map(tb => {
            const issues = [];
            if (!tb.row_count || tb.row_count === 0) issues.push("Empty Trial Balance: 0 accounts found.");
            if ((tb.total_debit === 0 || tb.total_debit == null) && (tb.total_credit === 0 || tb.total_credit == null) && tb.row_count > 0) {
                issues.push("Amounts unpopulated: Debit and Credit columns were not identified.");
            }
            if (!tb.is_tallied && Math.abs(tb.signed_sum || 0) > 0.01) {
                issues.push(`Unbalanced Trial Balance: Debits (${formatNum(tb.total_debit)}) != Credits (${formatNum(tb.total_credit)}), Discrepancy = ${formatNum(tb.signed_sum)}.`);
            }
            const indHtml = issues.length === 0
                ? `<div class="w-5 h-5 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0 mt-0.5" title="Valid trial balance"><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" /></svg></div>`
                : `<div class="w-5 h-5 rounded-full bg-rose-100 text-rose-700 flex items-center justify-center shrink-0 mt-0.5 cursor-help" title="Issues detected:\n${issues.map(i => `• ${i}`).join('\n')}"><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg></div>`;

            return `
                <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition">
                    <td class="font-bold text-kpmg-navy py-2.5 px-3 text-xs">
                        <div class="flex items-start space-x-2.5">
                            ${indHtml}
                            <div>
                                <div class="font-bold text-kpmg-navy text-[13px] leading-snug">
                                    ${escapeHtml(tb.entity_name || tb.entity_code)}
                                </div>
                                <div class="text-[11px] text-slate-500 font-mono">
                                    (${escapeHtml(tb.entity_code)})
                                    ${tb.is_prior_period ? '<span class="ml-1 px-1.5 py-0.2 rounded text-[9px] bg-slate-200 text-slate-700 font-mono">PRIOR</span>' : ''}
                                </div>
                            </div>
                        </div>
                    </td>
                    <td class="py-2.5 px-3 text-xs"><span class="px-2 py-0.5 rounded bg-gray-100 font-mono text-[11px] font-semibold text-slate-700">${escapeHtml(tb.currency)}</span></td>
                    <td class="num-cell py-2.5 px-3 text-xs font-mono">${tb.row_count}</td>
                    <td class="num-cell py-2.5 px-3 text-xs font-mono">${formatNum(tb.total_debit)}</td>
                    <td class="num-cell py-2.5 px-3 text-xs font-mono">${formatNum(tb.total_credit)}</td>
                    <td class="num-cell py-2.5 px-3 text-xs font-mono font-bold ${tb.is_tallied ? 'text-emerald-600' : 'text-rose-600'}">${formatNum(tb.signed_sum)}</td>
                    <td class="text-center py-2.5 px-3 text-xs">
                        <span class="px-2.5 py-0.5 rounded text-[11px] font-semibold ${tb.is_tallied ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
                            ${tb.is_tallied ? 'Tallied (0.00)' : 'Unbalanced'}
                        </span>
                    </td>
                </tr>
            `;
        }).join('');
    }

    // Check if FX rate table is collected and verified
    let fxRowHtml = '';
    const fxRates = (pipelineData && pipelineData.fx_rates) ? pipelineData.fx_rates : null;
    const isFxVerified = fxRates && fxRates.rates && Object.keys(fxRates.rates).length > 0;
    const pairCount = isFxVerified ? Object.keys(fxRates.rates).length : 0;
    const fxStatusHtml = isFxVerified
        ? `<div class="w-5 h-5 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0 mt-0.5" title="Exchange Rates Verified: Active exchange rate schedule for ${escapeHtml(fxRates.reporting_currency || 'INR')} (${pairCount} currency pairs)."><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" /></svg></div>`
        : `<div class="w-5 h-5 rounded-full bg-rose-100 text-rose-700 flex items-center justify-center shrink-0 mt-0.5 cursor-help" title="Issues detected:\n• Exchange Rates Missing: Required for Step 3 currency translation."><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg></div>`;

    if (fxRates && (pairCount > 0 || hasPerimeter)) {
        fxRowHtml = `
            <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition bg-blue-50/20">
                <td class="py-2.5 px-3 text-xs">
                    <div class="flex items-start space-x-2.5">
                        ${fxStatusHtml}
                        <div>
                            <div class="font-bold text-kpmg-navy text-[13px] leading-snug">
                                Foreign Exchange Rates Table
                            </div>
                            <div class="flex items-center space-x-1.5 mt-0.5 text-[11px] text-slate-500">
                                <span class="font-mono font-semibold">FX_RATES</span>
                                <span>•</span>
                                <span class="px-1.5 py-0.2 rounded text-[10px] bg-indigo-100 text-indigo-700 font-semibold">CURRENCY CONVERSION</span>
                            </div>
                        </div>
                    </div>
                </td>
                <td class="py-2.5 px-3 text-xs">
                    <span class="px-2 py-0.5 rounded bg-slate-100 font-mono text-[11px] font-semibold text-slate-700 border border-slate-200/60">${escapeHtml((fxRates && fxRates.reporting_currency) || 'INR')}</span>
                </td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono">${isFxVerified ? `${pairCount} Pairs` : '—'}</td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-400">—</td>
                <td class="text-center py-2.5 px-3 text-xs">
                    <span class="px-2.5 py-0.5 rounded text-[11px] font-semibold ${isFxVerified ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
                        ${isFxVerified ? 'Verified' : 'Missing Rates'}
                    </span>
                </td>
            </tr>
        `;
    }

    const isFinalized = isRunFinalized();
    const canS1View = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_1.view");
    const canS1Upload = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_1.upload");
    const canS1Review = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_1.review_approve");
    const canS1Reset = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_1.reset");
    const canS1Consolidate = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_1.consolidate");
    el.innerHTML = `
        <div class="space-y-3 w-full">
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-kpmg-border pb-3">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Ingested Entity Submissions</h3>
                    <p class="text-xs text-kpmg-muted">Deterministic & Gemini Agentic Brain pipeline with dynamic currency parsing and perimeter verification.</p>
                </div>
                <div class="flex items-center space-x-1.5">
                    ${canS1Upload ? `
                    <!-- 1. Ghost Upload Icon Button -->
                    <button onclick="onDirectUploadClick()" ${isFinalized ? 'disabled' : ''}
                        class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Upload Trial Balance Files'}">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                        </svg>
                    </button>` : ''}

                    ${canS1Review ? `
                    <!-- 2. Ghost Review Mappings Icon Button -->
                    <button id="btn-review-mappings" onclick="openIngestionSummaryModal()"
                        class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
                        title="Review Ingestion Mappings & Perimeter Configuration">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-3 7h3m-3 4h3m-6-4h.01M9 16h.01" />
                        </svg>
                    </button>` : ''}

                    ${canS1Reset ? `
                    <!-- 3. Ghost Reset / Delete Icon Button -->
                    <button onclick="triggerResetBaseline()" ${isFinalized ? 'disabled' : ''}
                        class="w-8 h-8 rounded text-slate-500 hover:text-rose-600 hover:bg-rose-50 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Reset Baseline / Clear Ingestion'}">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                        </svg>
                    </button>` : ''}

                    ${canS1Consolidate ? `
                    <!-- 4. Consolidate Primary Action Button -->
                    <button id="btn-run-pipeline" onclick="onStep1ConsolidateClick()" ${isFinalized ? 'disabled' : ''}
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Consolidate'}">
                        <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Consolidate</span>
                    </button>` : ''}
                </div>
            </div>

            ${canS1View ? `
            <div id="step1-table-wrapper" class="relative overflow-x-auto min-h-[460px] max-h-[calc(100vh-280px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">` : `
            <div class="p-8 rounded-xl border border-slate-200 bg-slate-50 text-center text-xs text-slate-500">Trial balance table viewing is disabled for your persona. Enabled actions in the toolbar above remain available.</div>
            <div id="step1-table-wrapper" class="hidden">`}
                <table class="fin-table">
                    <thead class="bg-slate-100 shadow-xs">
                        <tr>
                            <th>Entity Name & Code</th>
                            <th>Currency</th>
                            <th class="num-cell">GL Accounts</th>
                            <th class="num-cell">
                                <div>Total Debits</div>
                                ${getDenominationHeaderSuffix()}
                            </th>
                            <th class="num-cell">
                                <div>Total Credits</div>
                                ${getDenominationHeaderSuffix()}
                            </th>
                            <th class="num-cell">
                                <div>Signed Balance</div>
                                ${getDenominationHeaderSuffix()}
                            </th>
                            <th class="text-center">Validation Status</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${rowsHtml}${fxRowHtml}
                    </tbody>
                </table>
            </div>
        </div>
    `;
}

// PERIMETER APPROVAL DIALOG (DISPLAYED ON TOP AFTER BATCH UPLOAD)
// ============================================================================

function openPerimeterApprovalModal(approvalState) {
    if (approvalState) {
        step1ApprovalState = approvalState;
    }
    const modal = document.getElementById('modal-perimeter-approval');
    if (!modal) return;
    const errBanner = document.getElementById('perimeter-approval-error-banner');
    if (errBanner) {
        errBanner.classList.add('hidden');
        errBanner.innerHTML = '';
    }

    renderPerimeterApprovalModalContent(step1ApprovalState);
    modal.classList.remove('hidden');
}

async function openIngestionSummaryModal() {
    if (step1ApprovalState && step1ApprovalState.parent) {
        openPerimeterApprovalModal(step1ApprovalState);
        return;
    }
    try {
        const res = await fetch('/api/pipeline/ingestion-approval-state');
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            showToast(err.detail || 'Failed to retrieve ingestion summary', 'error');
            return;
        }
        const data = await res.json();
        if (data.approval_state) {
            openPerimeterApprovalModal(data.approval_state);
        } else {
            showToast('No ingestion summary available. Please upload files first.', 'info');
        }
    } catch (e) {
        showToast('Error opening ingestion summary: ' + e.message, 'error');
    }
}

function closePerimeterApprovalModal() {
    const modal = document.getElementById('modal-perimeter-approval');
    if (modal) modal.classList.add('hidden');
}

let activeApprovalTab = 'ENTITIES'; // 'ENTITIES' | 'FX' | 'IGNORED'
let approvalActiveFilter = 'ALL';
let approvalSearchQuery = '';

function switchApprovalTab(tabName) {
    activeApprovalTab = tabName;
    const tabs = ['ENTITIES', 'FX', 'IGNORED'];
    tabs.forEach(t => {
        const btn = document.getElementById(`tab-approval-view-${t.toLowerCase()}`);
        const pane = document.getElementById(`pane-approval-${t.toLowerCase()}`);
        if (btn) {
            if (t === activeApprovalTab) {
                btn.className = 'px-3 py-1.5 rounded-md text-xs font-semibold flex items-center space-x-1.5 bg-kpmg-navy text-white shadow-xs transition cursor-pointer';
            } else {
                btn.className = 'px-3 py-1.5 rounded-md text-xs font-semibold flex items-center space-x-1.5 text-slate-700 hover:text-slate-900 transition cursor-pointer';
            }
        }
        if (pane) {
            if (t === activeApprovalTab) {
                pane.classList.remove('view-hidden');
            } else {
                pane.classList.add('view-hidden');
            }
        }
    });

    const entControls = document.getElementById('entities-quick-controls');
    if (entControls) {
        if (activeApprovalTab === 'ENTITIES') entControls.classList.remove('hidden');
        else entControls.classList.add('hidden');
    }

    validateApprovalFields(false);
}

function triggerRowFileUpload(domKey) {
    if (isRunFinalized()) return;
    const input = document.getElementById(`row-file-input-${domKey}`);
    if (input) input.click();
}

async function handleRowFileUpload(event, entityCode) {
    if (isRunFinalized()) return;
    const input = event.target;
    if (!input || !input.files || input.files.length === 0) return;
    if (input.files.length !== 1) {
        showToast('Single File Required', 'Please select exactly one file for this entity.', 'error');
        input.value = '';
        return;
    }

    const file = input.files[0];
    if (file.size > 25 * 1024 * 1024) {
        showToast('File Too Large', `${file.name} exceeds the 25 MB upload limit.`, 'error');
        input.value = '';
        return;
    }
    const targetObj = _getApprovalTargetObj(entityCode);
    const resolvedEntityCode = (entityCode === 'FX_RATES')
        ? 'FX_RATES'
        : ((targetObj && targetObj.entity_code) || entityCode);

    const formData = new FormData();
    formData.append('file', file);
    formData.append('entity_code', resolvedEntityCode);

    const targetPeriod = (step1ApprovalState && step1ApprovalState.target_period) || '';
    if (targetPeriod) formData.append('period', targetPeriod);

    const chkDet = document.getElementById('modal-chk-deterministic');
    const chkAI = document.getElementById('modal-chk-ai-agents');
    formData.append('use_deterministic', chkDet ? String(chkDet.checked) : 'true');
    formData.append('use_ai', chkAI ? String(chkAI.checked) : 'true');

    showToast('Processing File', `Classifying and mapping ${file.name} for ${entityCode}...`, 'info');

    try {
        const res = await fetch('/api/pipeline/single-entity-upload', {
            method: 'POST',
            body: formData
        });
        const data = await res.json();
        if (res.ok && data.success) {
            step1ApprovalState = data.approval_state;
            renderPerimeterApprovalModalContent(step1ApprovalState);
            validateApprovalFields(false);
            showToast('File Mapped', `Successfully updated mappings for ${entityCode} from ${file.name}.`, 'success');
        } else {
            showToast('Upload Error', data.detail || 'Failed to map uploaded file.', 'error');
        }
    } catch (e) {
        showToast('Network Error', 'Upload failed: ' + e.message, 'error');
    } finally {
        input.value = '';
    }
}

function showApprovalTooltip(event, entityCode, statusType) {
    const tooltip = document.getElementById('approval-floating-tooltip');
    if (!tooltip || !step1ApprovalState) return;

    let target = null;
    let name = '';
    let isParent = false;
    let isFx = false;

    if (entityCode === 'FX_RATES' || String(entityCode).indexOf('FX_ROW_') === 0) {
        target = step1ApprovalState.fx_rates || {};
        name = 'Foreign Exchange Rates';
        isFx = true;
    } else if (step1ApprovalState.parent && (step1ApprovalState.parent.entity_code === entityCode || entityCode === 'parent')) {
        target = step1ApprovalState.parent;
        name = target.entity_name || target.entity_code;
        isParent = true;
    } else {
        target = (step1ApprovalState.subsidiaries || []).find(s => s.entity_code === entityCode);
        name = target ? (target.entity_name || target.entity_code) : entityCode;
    }

    if (!target) return;

    const bullets = [];
    const targetPeriod = step1ApprovalState.target_period || '31-03-2024';
    const confPct = Math.round((target.confidence || 1.0) * 100);

    if (isFx || String(entityCode).indexOf('FX_ROW_') === 0) {
        const subCode = String(entityCode).indexOf('FX_ROW_') === 0 ? String(entityCode).slice(7) : null;
        const fxObj = step1ApprovalState.fx_rates || {};
        const fRows = fxObj.foreign_subsidiaries || [];
        const fRow = subCode ? fRows.find(r => r.entity_code === subCode) : (fRows[0] || null);
        name = fRow ? `${fRow.entity_name} (${fRow.subsidiary_currency} → ${fRow.base_currency})` : 'Foreign Exchange Rates';
        if (fRow) {
            const validRow = (parseFloat(fRow.closing_rate) > 0) && (parseFloat(fRow.average_rate) > 0) && (parseFloat(fRow.historical_rate) > 0);
            if (validRow) {
                bullets.push(`<li class="text-emerald-400">• Applied Rates: Cls ${escapeHtml(String(fRow.closing_rate))} | Avg ${escapeHtml(String(fRow.average_rate))} | Hist ${escapeHtml(String(fRow.historical_rate))}</li>`);
            } else {
                bullets.push(`<li class="text-rose-400 font-semibold">• FX Status: Missing or invalid positive rate(s) for ${escapeHtml(fRow.subsidiary_currency)} → ${escapeHtml(fRow.base_currency)}</li>`);
            }
            const srcLabel = fRow.source === 'UPLOADED_FILE' ? 'Uploaded Workbook' : (fRow.source === 'COMPANY_PROFILE' ? 'Company Profile' : (fRow.source === 'MANUAL' ? 'Inline Manual Entry' : 'Missing'));
            bullets.push(`<li class="text-indigo-300">• Rate Source: ${escapeHtml(srcLabel)} (Period: ${escapeHtml(targetPeriod)})</li>`);
        } else {
            bullets.push(`<li class="text-emerald-400">• FX Status: All entities report in base currency (${escapeHtml(step1ApprovalState.reporting_currency || 'INR')})</li>`);
        }
        if (fxObj.filename) {
            bullets.push(`<li class="text-slate-300">• Source File: <span class="font-mono text-slate-200">${escapeHtml(fxObj.filename)}</span> (${escapeHtml(fxObj.sheet_name || 'Default')})</li>`);
        }
        const fxConf = Math.round(((fxObj.confidence != null ? fxObj.confidence : 1.0)) * 100);
        const fxMethod = fxObj.classification_method || 'DETERMINISTIC';
        bullets.push(`<li class="text-slate-400">• Method: ${fxConf}% Confidence (${escapeHtml(fxMethod)})</li>`);
    } else {
        if (target.date_status === 'MISMATCH') {
            bullets.push(`<li class="text-rose-400 font-semibold">• Date Discrepancy: File has ${escapeHtml(target.detected_period || '')} vs Cutoff ${escapeHtml(formatDateOnly(targetPeriod))}</li>`);
        } else {
            bullets.push(`<li class="text-emerald-400">• Period: Aligned with ${escapeHtml(targetPeriod)}</li>`);
        }

        if (!target.filename) {
            bullets.push(`<li class="text-rose-400 font-semibold">• File Status: No trial balance sheet assigned</li>`);
        } else {
            bullets.push(`<li class="text-slate-300">• File: <span class="font-mono text-slate-200">${escapeHtml(target.filename)}</span></li>`);
            bullets.push(`<li class="text-slate-300">• Sheet: <span class="font-mono text-slate-200">${escapeHtml(target.sheet_name || 'Default')}</span></li>`);
        }

        bullets.push(`<li class="text-indigo-300">• Scale: ${escapeHtml(target.scale_instruction || 'Reported in exact absolute currency')}</li>`);

        const cols = target.detected_columns || {};
        bullets.push(`<li class="text-slate-300">• Mapped: Code: ${escapeHtml(cols.account_code || 'None')}, Debit: ${escapeHtml(cols.debit || cols.amount || 'None')}, Credit: ${escapeHtml(cols.credit || cols.amount || 'None')}</li>`);
        if (target.dry_run_summary && typeof target.dry_run_summary.row_count === 'number') {
            const dr = target.dry_run_summary;
            const diffStr = typeof dr.net_diff === 'number' ? dr.net_diff.toFixed(2) : '0.00';
            const clsDry = target.dry_run_status === 'FAIL' ? 'text-rose-400 font-semibold' : 'text-emerald-400';
            bullets.push(`<li class="${clsDry}">• Dry-Run: ${dr.row_count} rows • Diff: ${diffStr}</li>`);
        }
        if (target.currency_denom_warning) {
            bullets.push(`<li class="text-amber-300 font-semibold">• ${escapeHtml(target.currency_denom_warning)}</li>`);
        }
        (target.warnings || []).slice(0, 2).forEach(w => {
            if (w && w !== target.currency_denom_warning) {
                bullets.push(`<li class="text-rose-300">• ${escapeHtml(w)}</li>`);
            }
        });
        if (target.filename && !target.ic_columns_present && !(cols.ic_flag || cols.ic_counterparty)) {
            bullets.push(`<li class="text-amber-300">• IC Columns: Not detected — all rows defaulted to 'N' (non-blocking)</li>`);
        }
        const methodLabel = target.classification_method || target.method || 'DETERMINISTIC';
        bullets.push(`<li class="text-slate-400">• Method: ${confPct}% Confidence (${escapeHtml(methodLabel)})</li>`);
    }

    const isFlagged = statusType === 'flagged';
    tooltip.innerHTML = `
        <div class="font-bold text-xs border-b border-slate-700/80 pb-1 mb-1.5 flex items-center justify-between">
            <span class="truncate pr-1 text-white">${escapeHtml(name)}</span>
            <span class="font-mono text-[9px] px-1 py-0.2 rounded shrink-0 ${isFlagged ? 'bg-rose-900/90 text-rose-200 border border-rose-700/60' : 'bg-emerald-900/90 text-emerald-200 border border-emerald-700/60'}">${isFlagged ? 'FLAGGED' : 'READY'}</span>
        </div>
        <ul class="space-y-1 text-[11px] leading-relaxed">
            ${bullets.join('')}
        </ul>
    `;

    tooltip.classList.remove('hidden');

    const rect = event.currentTarget.getBoundingClientRect();
    const tooltipWidth = 320;
    const tooltipHeight = tooltip.offsetHeight || 170;

    // Viewport-anchored coordinates directly beside the hovered icon
    let left = rect.right + 10;
    if (left + tooltipWidth > window.innerWidth - 10) {
        left = rect.left - tooltipWidth - 10;
    }

    let top = rect.top - 8;
    // Guard against bottom cutoff by flipping upwards relative to icon
    if (top + tooltipHeight > window.innerHeight - 20) {
        top = rect.bottom - tooltipHeight + 8;
    }
    if (top < 15) {
        top = 15;
    }

    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${top}px`;
}

function hideApprovalTooltip() {
    const tooltip = document.getElementById('approval-floating-tooltip');
    if (tooltip) tooltip.classList.add('hidden');
}

function validateApprovalFields(applyShake = false) {
    if (!step1ApprovalState) return 0;

    let unfilledCount = 0;
    const checkSelect = (id, isRequired = true) => {
        const el = document.getElementById(id);
        if (!el) return;
        const val = (el.value || '').trim();
        const isUnfilled = isRequired && (!val || val.startsWith('--'));
        if (isUnfilled) {
            el.classList.add('required-unfilled');
            if (applyShake) {
                el.classList.add('animate-field-shake');
                setTimeout(() => el.classList.remove('animate-field-shake'), 450);
            }
            unfilledCount++;
        } else {
            el.classList.remove('required-unfilled');
        }
    };

    // 1. Parent Selects: File, Sheet, Code, Debit, Credit
    if (step1ApprovalState.parent) {
        checkSelect('select-parent-file', true);
        checkSelect('select-parent-sheet', true);
        checkSelect('col-parent-code', true);
        checkSelect('col-parent-debit', true);
        checkSelect('col-parent-credit', true);
    }

    // 2. Subsidiary Selects: File, Sheet, Code, Debit, Credit
    (step1ApprovalState.subsidiaries || []).forEach(sub => {
        const code = sub.entity_code;
        checkSelect(`select-${code}-file`, true);
        checkSelect(`select-${code}-sheet`, true);
        checkSelect(`col-${code}-code`, true);
        checkSelect(`col-${code}-debit`, true);
        checkSelect(`col-${code}-credit`, true);
    });

    // 3. FX Inline Rates: validate positive Closing, Average, Historical rates for each foreign subsidiary
    const fxState = step1ApprovalState.fx_rates || {};
    const foreignSubs = fxState.foreign_subsidiaries || [];
    foreignSubs.forEach(r => {
        ['closing', 'average', 'historical'].forEach(fld => {
            const inp = document.getElementById(`fx-rate-${r.entity_code}-${fld}`);
            if (!inp) return;
            const num = parseFloat(inp.value);
            const bad = isNaN(num) || num <= 0;
            if (bad) {
                inp.classList.add('required-unfilled');
                if (applyShake) {
                    inp.classList.add('animate-field-shake');
                    setTimeout(() => inp.classList.remove('animate-field-shake'), 450);
                }
                unfilledCount++;
            } else {
                inp.classList.remove('required-unfilled');
            }
        });
    });

    // Check date mismatches
    const hasDateMismatch = (step1ApprovalState.parent && step1ApprovalState.parent.date_status === 'MISMATCH') ||
        (step1ApprovalState.subsidiaries || []).some(s => s.date_status === 'MISMATCH');

    // Update Approve & Confirm Ingestion button title (preserving authentic KPMG color)
    const btnConfirm = document.getElementById('btn-confirm-perimeter-modal');
    if (btnConfirm) {
        if (unfilledCount > 0 || hasDateMismatch) {
            btnConfirm.title = unfilledCount > 0
                ? `${unfilledCount} required mapping fields need to be selected (highlighted in red).`
                : 'Cannot confirm: Reporting period mismatch detected.';
        } else {
            btnConfirm.title = 'Approve and lock perimeter ingestion';
        }
    }

    return unfilledCount;
}

function onApprovalSelectChange(el) {
    if (el) {
        const val = (el.value || '').trim();
        if (val && !val.startsWith('--')) {
            el.classList.remove('required-unfilled');
        }
    }
    validateApprovalFields(false);
}

function filterApprovalGrid(filterType, searchQuery) {
    if (filterType !== undefined) approvalActiveFilter = filterType;
    if (searchQuery !== undefined) approvalSearchQuery = (searchQuery || '').trim().toLowerCase();

    // Update filter tabs UI
    const tabs = ['ALL', 'FLAGGED', 'READY'];
    tabs.forEach(t => {
        const btn = document.getElementById(`tab-approval-${t.toLowerCase()}`);
        if (btn) {
            if (t === approvalActiveFilter) {
                btn.className = 'px-2.5 py-1 rounded-md text-xs font-semibold bg-kpmg-navy text-white shadow-xs transition';
            } else {
                btn.className = 'px-2.5 py-1 rounded-md text-xs font-medium text-slate-600 hover:text-slate-900 transition';
            }
        }
    });

    const rows = document.querySelectorAll('[data-approval-row]');
    let visibleCount = 0;
    rows.forEach(row => {
        const rowStatus = row.getAttribute('data-status');
        const rowSearch = (row.getAttribute('data-search') || '').toLowerCase();
        const entityCode = row.getAttribute('data-entity-code') || '';
        const drawerRow = document.getElementById(`drawer-${entityCode}`);

        let matchesFilter = true;
        if (approvalActiveFilter === 'FLAGGED' && rowStatus !== 'flagged') matchesFilter = false;
        if (approvalActiveFilter === 'READY' && rowStatus !== 'ready') matchesFilter = false;

        let matchesSearch = true;
        if (approvalSearchQuery && !rowSearch.includes(approvalSearchQuery)) matchesSearch = false;

        if (matchesFilter && matchesSearch) {
            row.classList.remove('hidden');
            visibleCount++;
        } else {
            row.classList.add('hidden');
            if (drawerRow) drawerRow.classList.add('hidden');
        }
    });

    const emptyRow = document.getElementById('approval-grid-empty');
    if (emptyRow) {
        if (visibleCount === 0) emptyRow.classList.remove('hidden');
        else emptyRow.classList.add('hidden');
    }
}

function renderPerimeterApprovalModalContent(state) {
    const container = document.getElementById('perimeter-approval-cards-container');
    const footerStatus = document.getElementById('perimeter-approval-footer-status');
    if (!container) return;

    if (!state) {
        container.innerHTML = `
            <div class="p-8 text-center text-slate-500">
                <p class="text-sm">No perimeter approval data available.</p>
            </div>
        `;
        return;
    }

    const fileMap = state.files_map || state.available_files_and_sheets || {};
    const fileList = Object.keys(fileMap);

    const genFileOptions = (selectedFile) => {
        let opts = '<option value="">-- Select File --</option>';
        let matched = false;
        fileList.forEach(f => {
            const isSel = (f === selectedFile);
            if (isSel) matched = true;
            opts += `<option value="${escapeHtml(f)}" ${isSel ? 'selected' : ''}>${escapeHtml(f)}</option>`;
        });
        if (selectedFile && !matched) {
            opts += `<option value="${escapeHtml(selectedFile)}" selected>${escapeHtml(selectedFile)}</option>`;
        }
        return opts;
    };

    const genSheetOptions = (filename, selectedSheet) => {
        const sheets = fileMap[filename] || [];
        if (sheets.length === 0) {
            if (selectedSheet) {
                return `<option value="${escapeHtml(selectedSheet)}" selected>${escapeHtml(selectedSheet)}</option>`;
            }
            return '<option value="">Default Sheet</option>';
        }
        let opts = '';
        let matched = false;
        sheets.forEach(s => {
            const isSel = (s === selectedSheet);
            if (isSel) matched = true;
            opts += `<option value="${escapeHtml(s)}" ${isSel ? 'selected' : ''}>${escapeHtml(s)}</option>`;
        });
        if (selectedSheet && !matched) {
            opts += `<option value="${escapeHtml(selectedSheet)}" selected>${escapeHtml(selectedSheet)}</option>`;
        }
        return opts;
    };

    const _isNumericText = (val) => {
        const s = String(val || '').trim();
        if (!s) return true;
        return /^[\(\[]?[+-]?[₹$€£]?\s*\d[\d,\.\s]*%?[\)\]]?$/.test(s);
    };

    const _HEADER_KEYWORDS = ['account', 'gl', 'code', 'desc', 'name', 'particular', 'debit', 'credit', 'balance', 'amount', 'currency', 'rate', 'date', 'ic', 'intercompany', 'counterparty', 'dr', 'cr', 'closing', 'average', 'historical', 'swap'];

    const genColOptions = (entityOrFxObj, selectedCol, defaultLabel) => {
        const colSet = new Set();
        // Priority 1: genuine server-profiled header names (`available_columns` / `column_profiles`)
        const avail = (entityOrFxObj && Array.isArray(entityOrFxObj.available_columns)) ? entityOrFxObj.available_columns : [];
        avail.forEach(h => {
            const trimmed = String(h || '').replace(/\s+/g, ' ').trim();
            if (trimmed && !_isNumericText(trimmed) && !/^unnamed:/i.test(trimmed)) colSet.add(trimmed);
        });
        if (colSet.size === 0 && entityOrFxObj && Array.isArray(entityOrFxObj.column_profiles)) {
            entityOrFxObj.column_profiles.forEach(p => {
                const trimmed = String((p && p.header) || '').replace(/\s+/g, ' ').trim();
                if (trimmed && !_isNumericText(trimmed) && !/^unnamed:/i.test(trimmed)) colSet.add(trimmed);
            });
        }
        // Priority 2: fallback ONLY to the highest-scoring header row in sample_rows (never arbitrary data rows)
        const sampleRows = (entityOrFxObj && Array.isArray(entityOrFxObj.sample_rows)) ? entityOrFxObj.sample_rows : (Array.isArray(entityOrFxObj) ? entityOrFxObj : []);
        if (colSet.size === 0 && sampleRows.length > 0) {
            let bestRow = null;
            let bestScore = -1;
            for (let r = 0; r < Math.min(20, sampleRows.length); r++) {
                const row = sampleRows[r] || [];
                const cells = row.map(c => String(c || '').replace(/\s+/g, ' ').trim()).filter(Boolean);
                if (cells.length < 2) continue;
                const nonNumCells = cells.filter(c => !_isNumericText(c));
                if (nonNumCells.length < 2) continue;
                const kwHits = nonNumCells.filter(c => _HEADER_KEYWORDS.some(k => c.toLowerCase().includes(k))).length;
                const score = cells.length * 2 + kwHits * 6 + nonNumCells.length;
                if (kwHits >= 1 && score > bestScore) {
                    bestScore = score;
                    bestRow = nonNumCells;
                }
            }
            if (bestRow) {
                bestRow.forEach(h => colSet.add(h));
            }
        }

        let opts = '<option value="">-- Auto / None --</option>';
        let matched = false;
        const selClean = String(selectedCol || '').trim().toLowerCase();

        colSet.forEach(h => {
            const hClean = h.trim().toLowerCase();
            const isSel = (selectedCol && (h === selectedCol || hClean === selClean));
            if (isSel) matched = true;
            opts += `<option value="${escapeHtml(h)}" ${isSel ? 'selected' : ''}>${escapeHtml(h)}</option>`;
        });

        if (selectedCol && !matched) {
            opts += `<option value="${escapeHtml(selectedCol)}" selected>${escapeHtml(selectedCol)}</option>`;
        }
        return opts;
    };

    const genScaleOptions = (currentMult) => {
        const scales = [
            { val: 1, label: "Units / Absolute (×1)" },
            { val: 100000, label: "₹ Lakhs (×100,000)" },
            { val: 10000000, label: "₹ Crores (×10,000,000)" },
            { val: 1000000, label: "Millions (×1,000,000)" },
            { val: 1000, label: "Thousands (×1,000)" },
            { val: 100, label: "Hundreds (×100)" }
        ];
        let opts = '';
        let matched = false;
        const curNum = parseFloat(currentMult) || 1.0;
        scales.forEach(s => {
            const isSel = Math.abs(s.val - curNum) < 0.001;
            if (isSel) matched = true;
            opts += `<option value="${s.val}" ${isSel ? 'selected' : ''}>${s.label}</option>`;
        });
        if (!matched) {
            opts += `<option value="${curNum}" selected>Custom (×${curNum})</option>`;
        }
        return opts;
    };

    const parent = state.parent;
    const subs = state.subsidiaries || [];
    const fx = state.fx_rates || {};
    const unassigned = state.unassigned_sheets || state.unassigned_items || [];
    const repCurrUpper = String(state.reporting_currency || 'INR').trim().toUpperCase();

    // Ensure foreign_subsidiaries exists even on legacy states
    if (!Array.isArray(fx.foreign_subsidiaries)) {
        const previewList = fx.rates_preview || [];
        fx.foreign_subsidiaries = subs
            .filter(s => String(s.currency || repCurrUpper).trim().toUpperCase() !== repCurrUpper)
            .map(s => {
                const sc = String(s.currency || repCurrUpper).trim().toUpperCase();
                const match = previewList.find(p => String(p.from_currency || '').toUpperCase() === sc && String(p.to_currency || repCurrUpper).toUpperCase() === repCurrUpper);
                const cR = match ? match.closing_rate : null;
                const aR = match ? match.average_rate : null;
                const hR = match ? match.historical_rate : null;
                return {
                    entity_code: s.entity_code,
                    entity_name: s.entity_name || s.entity_code,
                    holding_pct: s.holding_pct,
                    base_currency: repCurrUpper,
                    subsidiary_currency: sc,
                    closing_rate: cR,
                    average_rate: aR,
                    historical_rate: hR,
                    swap_rate: match ? match.swap_rate : null,
                    source: match ? (fx.is_existing ? 'COMPANY_PROFILE' : 'UPLOADED_FILE') : 'MISSING',
                    is_valid: Boolean(cR > 0 && aR > 0 && hR > 0),
                };
            });
    }
    const foreignSubs = fx.foreign_subsidiaries || [];
    const isFxRowValid = (r) => Boolean(parseFloat(r.closing_rate) > 0 && parseFloat(r.average_rate) > 0 && parseFloat(r.historical_rate) > 0);
    const totalEntities = (parent ? 1 : 0) + subs.length;
    const mappedEntities = (parent && parent.filename ? 1 : 0) + subs.filter(s => s.filename).length;
    const isFxMapped = foreignSubs.length === 0 ? true : foreignSubs.every(isFxRowValid);

    const isEntityFlagged = (ent) => {
        if (!ent || !ent.filename || ent.date_status === 'MISMATCH') return true;
        const c = ent.detected_columns || {};
        if (!c.account_code || (!c.debit && !c.amount) || (!c.credit && !c.amount)) return true;
        if (ent.dry_run_status === 'FAIL') return true;
        if (ent.currency_denom_warning && !ent.allow_indian_scale_override) return true;
        return false;
    };
    const isParentFlagged = isEntityFlagged(parent);
    const flaggedSubsCount = subs.filter(isEntityFlagged).length;
    const flaggedCount = (isParentFlagged ? 1 : 0) + flaggedSubsCount + (!isFxMapped ? 1 : 0);
    const readyCount = Math.max(0, totalEntities + 1 - flaggedCount);

    let html = `
        <div class="space-y-3">
            <!-- 3-Segment Top Switcher Bar -->
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 p-2 rounded-xl bg-slate-50 border border-slate-200">
                <div class="inline-flex p-1 bg-slate-200/80 rounded-lg space-x-1 text-xs">
                    <button type="button" id="tab-approval-view-entities" onclick="switchApprovalTab('ENTITIES')"
                        class="px-3 py-1.5 rounded-md text-xs font-semibold flex items-center space-x-1.5 transition cursor-pointer ${activeApprovalTab === 'ENTITIES' ? 'bg-kpmg-navy text-white shadow-xs' : 'text-slate-700 hover:text-slate-900'}">
                        <span>🏢 Perimeter Entities</span>
                        <span class="px-1.5 py-0.2 rounded-full text-[10px] font-mono ${flaggedSubsCount + (isParentFlagged ? 1 : 0) > 0 ? 'bg-amber-400 text-slate-900' : 'bg-emerald-500 text-white'}">${totalEntities}</span>
                    </button>
                    <button type="button" id="tab-approval-view-fx" onclick="switchApprovalTab('FX')"
                        class="px-3 py-1.5 rounded-md text-xs font-semibold flex items-center space-x-1.5 transition cursor-pointer ${activeApprovalTab === 'FX' ? 'bg-kpmg-navy text-white shadow-xs' : 'text-slate-700 hover:text-slate-900'}">
                        <span>💱 Foreign Exchange</span>
                        <span class="px-1.5 py-0.2 rounded-full text-[10px] font-mono ${isFxMapped ? 'bg-emerald-500 text-white' : 'bg-rose-500 text-white'}">${isFxMapped ? '✓' : '!'}</span>
                    </button>
                    <button type="button" id="tab-approval-view-ignored" onclick="switchApprovalTab('IGNORED')"
                        class="px-3 py-1.5 rounded-md text-xs font-semibold flex items-center space-x-1.5 transition cursor-pointer ${activeApprovalTab === 'IGNORED' ? 'bg-kpmg-navy text-white shadow-xs' : 'text-slate-700 hover:text-slate-900'}">
                        <span>📄 Ignored Extra Sheets</span>
                        <span class="px-1.5 py-0.2 rounded-full text-[10px] font-mono bg-slate-400 text-white">${unassigned.length}</span>
                    </button>
                </div>

                <!-- Fast Filter & Search (for Entities View) -->
                <div id="entities-quick-controls" class="flex items-center space-x-2 ${activeApprovalTab === 'ENTITIES' ? '' : 'hidden'}">
                    <div class="inline-flex items-center p-0.5 bg-slate-200/70 rounded-lg space-x-0.5 text-xs">
                        <button type="button" id="tab-approval-all" onclick="filterApprovalGrid('ALL')"
                            class="px-2.5 py-1 rounded-md text-xs font-semibold ${approvalActiveFilter === 'ALL' ? 'bg-kpmg-navy text-white shadow-xs' : 'text-slate-600 hover:text-slate-900'}">
                            All (${totalEntities})
                        </button>
                        <button type="button" id="tab-approval-flagged" onclick="filterApprovalGrid('FLAGGED')"
                            class="px-2.5 py-1 rounded-md text-xs font-semibold ${approvalActiveFilter === 'FLAGGED' ? 'bg-kpmg-navy text-white shadow-xs' : 'text-slate-600 hover:text-slate-900'}">
                            Flagged (${flaggedSubsCount + (isParentFlagged ? 1 : 0)})
                        </button>
                        <button type="button" id="tab-approval-ready" onclick="filterApprovalGrid('READY')"
                            class="px-2.5 py-1 rounded-md text-xs font-semibold ${approvalActiveFilter === 'READY' ? 'bg-kpmg-navy text-white shadow-xs' : 'text-slate-600 hover:text-slate-900'}">
                            Ready (${totalEntities - (flaggedSubsCount + (isParentFlagged ? 1 : 0))})
                        </button>
                    </div>
                    <div class="relative">
                        <input type="text" placeholder="Filter entity or code..."
                            value="${escapeHtml(approvalSearchQuery)}"
                            oninput="filterApprovalGrid(undefined, this.value)"
                            class="w-44 h-7 pl-6 pr-2 text-xs rounded-md border border-slate-200 bg-white placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-kpmg-blue font-mono" />
                        <svg class="w-3 h-3 text-slate-400 absolute left-2 top-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
                        </svg>
                    </div>
                </div>
            </div>

            <!-- ========================================================================= -->
            <!-- VIEW 1: PERIMETER ENTITIES TABLE                                          -->
            <!-- ========================================================================= -->
            <div id="pane-approval-entities" class="approval-view-pane ${activeApprovalTab === 'ENTITIES' ? '' : 'view-hidden'} border border-slate-200 rounded-xl overflow-x-auto bg-white shadow-xs max-h-[58vh]">
                <table class="w-full text-left text-xs border-collapse">
                    <thead class="sticky top-0 z-20 bg-slate-100 border-b border-slate-200 font-semibold text-slate-700 shadow-2xs">
                        <tr>
                            <th class="py-2 px-2 text-center w-11">Status</th>
                            <th class="py-2 px-2.5 min-w-[160px]">Entity & Role</th>
                            <th class="py-2 px-2 min-w-[150px]">Assigned File</th>
                            <th class="py-2 px-2 min-w-[115px]">Worksheet</th>
                            <th class="py-2 px-2 min-w-[110px]">Account Code</th>
                            <th class="py-2 px-2 min-w-[110px]">Debit</th>
                            <th class="py-2 px-2 min-w-[110px]">Credit</th>
                            <th class="py-2 px-2 min-w-[100px]">IC Flag (Y/N)</th>
                            <th class="py-2 px-2 min-w-[110px]">Counterparty</th>
                            <th class="py-2 px-2 min-w-[125px]">Scale / Denom</th>
                            <th class="py-2 px-2 text-center min-w-[110px]">Actions</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100 font-mono text-[11px]">
    `;

    // 1. RENDER PARENT COMPANY ROW
    if (parent) {
        const sampleRows = parent.sample_rows || [];
        const isMapped = !!parent.filename;
        const confPct = Math.round((parent.confidence || 1.0) * 100);
        const code = parent.entity_code;
        const hasDateMismatch = parent.date_status === 'MISMATCH';
        const cols = parent.detected_columns || {};
        const isFlagged = isEntityFlagged(parent);
        const rowStatus = isFlagged ? 'flagged' : 'ready';

        const statusIcon = isFlagged
            ? `<div onmouseenter="showApprovalTooltip(event, 'parent', 'flagged')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-rose-100 text-rose-700 border border-rose-300">✕</div>`
            : `<div onmouseenter="showApprovalTooltip(event, 'parent', 'ready')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-emerald-100 text-emerald-700 border border-emerald-300">✓</div>`;

        const debitPrefill = cols.debit || cols.amount || '';
        const creditPrefill = cols.credit || cols.amount || '';

        html += `
            <tr data-approval-row data-status="${rowStatus}" data-search="${escapeHtml((parent.entity_name || code) + ' ' + code)}" data-entity-code="parent" class="hover:bg-slate-50/70 transition">
                <td class="py-1.5 px-2 text-center align-middle">
                    <div class="inline-flex items-center justify-center">
                        ${statusIcon}
                    </div>
                </td>
                <td class="py-1.5 px-2.5 align-middle">
                    <div class="flex items-center space-x-2">
                        <div class="w-6 h-6 rounded bg-kpmg-navy text-white flex items-center justify-center font-bold text-[10px]">P</div>
                        <div>
                            <div class="flex items-center space-x-1.5">
                                <span class="font-bold text-slate-800 text-xs">${escapeHtml(parent.entity_name || code)}</span>
                                <span class="px-1.5 py-0.2 rounded text-[9px] bg-blue-100 text-kpmg-blue font-semibold">PARENT</span>
                                <span class="text-[10px] text-slate-400 font-mono">(${escapeHtml(code)})</span>
                            </div>
                            <div class="text-[10px] text-slate-500 font-mono">Currency: <strong class="text-slate-700">${escapeHtml(parent.currency || state.reporting_currency || 'INR')}</strong></div>
                        </div>
                    </div>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="select-parent-file" onchange="updateEntityFileMapping('${escapeHtml(code)}', this.value);"
                        class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genFileOptions(parent.filename)}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="select-parent-sheet" onchange="updateEntitySheetMapping('${escapeHtml(code)}', this.value);"
                        class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genSheetOptions(parent.filename, parent.sheet_name)}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-parent-code" onchange="onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'column', this)" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(parent, cols.account_code, 'Account Code')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-parent-debit" onchange="onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'column', this)" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(parent, debitPrefill, 'Debit')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-parent-credit" onchange="onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'column', this)" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(parent, creditPrefill, 'Credit')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-parent-icflag" onchange="onApprovalSelectChange(this)" title="${cols.ic_flag ? 'Detected IC Flag column' : 'Not detected — defaulted to N (non-blocking)'}" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(parent, cols.ic_flag || '', 'IC Flag')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-parent-iccp" onchange="onApprovalSelectChange(this)" title="${cols.ic_counterparty ? 'Detected Counterparty column' : 'Not detected — optional (non-blocking)'}" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(parent, cols.ic_counterparty || '', 'Counterparty')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="scale-parent" onchange="updateEntityScaleInstruction('${escapeHtml(code)}', this.value); onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'scale', this);"
                        class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genScaleOptions(parent.scale_multiplier)}
                    </select>
                </td>
                <!-- Sequence: Confidence % -> View (eye) -> Upload (ghost) -->
                <td class="py-1.5 px-2 text-center align-middle">
                    <div class="flex items-center justify-center space-x-1.5">
                        <span class="text-[10px] font-mono text-slate-600 font-bold">${confPct}%</span>
                        <button type="button" onclick="toggleSamplePreview('drawer-parent')"
                            class="w-6 h-6 rounded hover:bg-slate-200 text-slate-600 hover:text-kpmg-blue inline-flex items-center justify-center transition cursor-pointer"
                            title="Toggle Sample Data & Scale Details">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                            </svg>
                        </button>
                        <button type="button" onclick="triggerRowFileUpload('parent')"
                            class="w-6 h-6 rounded hover:bg-slate-200 text-slate-500 hover:text-kpmg-blue inline-flex items-center justify-center transition cursor-pointer"
                            title="Upload / Replace file for ${escapeHtml(parent.entity_name || code)}">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                            </svg>
                        </button>
                        <input type="file" id="row-file-input-parent" class="hidden" accept=".xlsx,.xls,.csv" onchange="handleRowFileUpload(event, 'parent')" />
                    </div>
                </td>
            </tr>

            <!-- Parent Drawer Row -->
            <tr id="drawer-parent" class="hidden bg-slate-50/80 border-b border-slate-200">
                <td colspan="11" class="p-3 font-sans">
                    ${hasDateMismatch ? `
                        <div class="mb-2 p-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 text-xs flex items-center space-x-2">
                            <svg class="w-4 h-4 text-rose-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
                            <span><strong>Period Discrepancy:</strong> File contains data for <strong>${escapeHtml(parent.detected_period || '')}</strong>, but active consolidation run cutoff is <strong>${escapeHtml(formatDateOnly(state.target_period) || '31-03-2024')}</strong>. This data belongs to a different reporting period.</span>
                        </div>
                    ` : ''}
                    ${parent.dry_run_status === 'FAIL' && parent.dry_run_summary && parent.dry_run_summary.errors && parent.dry_run_summary.errors.length > 0 ? `
                        <div class="mb-2 p-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 text-xs">
                            <strong>Dry-Run Validation Alert:</strong> ${escapeHtml(parent.dry_run_summary.errors.join(' | '))}
                        </div>
                    ` : ''}
                    <div class="text-[11px] text-indigo-900 font-medium mb-1.5 flex items-center space-x-1.5">
                        <svg class="w-3.5 h-3.5 text-indigo-600 shrink-0" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd"></path></svg>
                        <span>Scale Normalization: <strong id="scale-instr-${escapeHtml(code)}">${escapeHtml(parent.scale_instruction || 'Reported in exact absolute currency (multiplier 1.0)')}</strong></span>
                    </div>
                    ${sampleRows.length > 0 ? `
                        <div class="overflow-x-auto text-[10px] font-mono border border-slate-200 rounded bg-white max-h-36">
                            <table class="w-full text-left">
                                <tbody>
                                    ${sampleRows.slice(0, 8).map((r, i) => `<tr class="${i === 0 ? 'font-bold bg-slate-100' : 'border-b border-slate-100'}">${r.map(c => `<td class="p-1">${escapeHtml(String(c))}</td>`).join('')}</tr>`).join('')}
                                </tbody>
                            </table>
                        </div>
                    ` : '<div class="text-[11px] text-slate-400">No raw rows extracted yet.</div>'}
                </td>
            </tr>
        `;
    }

    // 2. RENDER SUBSIDIARY ROWS
    subs.forEach((sub, sIdx) => {
        const sampleRows = sub.sample_rows || [];
        const isMapped = !!sub.filename;
        const confPct = Math.round((sub.confidence || 1.0) * 100);
        const code = sub.entity_code;
        const hasDateMismatch = sub.date_status === 'MISMATCH';
        const cols = sub.detected_columns || {};
        const isFlagged = isEntityFlagged(sub);
        const rowStatus = isFlagged ? 'flagged' : 'ready';

        const statusIcon = isFlagged
            ? `<div onmouseenter="showApprovalTooltip(event, '${escapeHtml(code)}', 'flagged')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-rose-100 text-rose-700 border border-rose-300">✕</div>`
            : `<div onmouseenter="showApprovalTooltip(event, '${escapeHtml(code)}', 'ready')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-emerald-100 text-emerald-700 border border-emerald-300">✓</div>`;

        const debitPrefill = cols.debit || cols.amount || '';
        const creditPrefill = cols.credit || cols.amount || '';

        html += `
            <tr data-approval-row data-status="${rowStatus}" data-search="${escapeHtml((sub.entity_name || code) + ' ' + code)}" data-entity-code="${escapeHtml(code)}" class="hover:bg-slate-50/70 transition">
                <td class="py-1.5 px-2 text-center align-middle">
                    <div class="inline-flex items-center justify-center">
                        ${statusIcon}
                    </div>
                </td>
                <td class="py-1.5 px-2.5 align-middle">
                    <div class="flex items-center space-x-2">
                        <div class="w-6 h-6 rounded bg-slate-700 text-white flex items-center justify-center font-bold text-[10px]">S${sIdx + 1}</div>
                        <div>
                            <div class="flex items-center space-x-1.5">
                                <span class="font-bold text-slate-800 text-xs">${escapeHtml(sub.entity_name || code)}</span>
                                <span class="px-1.5 py-0.2 rounded text-[9px] bg-slate-100 text-slate-600 font-semibold">${sub.holding_pct != null ? `${sub.holding_pct}%` : (sub.holding_percentage != null ? `${Math.round(sub.holding_percentage * 100)}%` : '100%')}</span>
                                <span class="text-[10px] text-slate-400 font-mono">(${escapeHtml(code)})</span>
                            </div>
                            <div class="text-[10px] text-slate-500 font-mono">Currency: <strong class="text-slate-700">${escapeHtml(sub.currency || 'INR')}</strong></div>
                        </div>
                    </div>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="select-${escapeHtml(code)}-file" onchange="updateEntityFileMapping('${escapeHtml(code)}', this.value);"
                        class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genFileOptions(sub.filename)}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="select-${escapeHtml(code)}-sheet" onchange="updateEntitySheetMapping('${escapeHtml(code)}', this.value);"
                        class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genSheetOptions(sub.filename, sub.sheet_name)}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-${escapeHtml(code)}-code" onchange="onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'column', this)" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(sub, cols.account_code, 'Account Code')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-${escapeHtml(code)}-debit" onchange="onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'column', this)" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(sub, debitPrefill, 'Debit')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-${escapeHtml(code)}-credit" onchange="onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'column', this)" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(sub, creditPrefill, 'Credit')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-${escapeHtml(code)}-icflag" onchange="onApprovalSelectChange(this)" title="${cols.ic_flag ? 'Detected IC Flag column' : 'Not detected — defaulted to N (non-blocking)'}" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(sub, cols.ic_flag || '', 'IC Flag')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="col-${escapeHtml(code)}-iccp" onchange="onApprovalSelectChange(this)" title="${cols.ic_counterparty ? 'Detected Counterparty column' : 'Not detected — optional (non-blocking)'}" class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genColOptions(sub, cols.ic_counterparty || '', 'Counterparty')}
                    </select>
                </td>
                <td class="py-1.5 px-2 align-middle">
                    <select id="scale-${escapeHtml(code)}" onchange="updateEntityScaleInstruction('${escapeHtml(code)}', this.value); onApprovalColumnOrScaleChange('${escapeHtml(code)}', 'scale', this);"
                        class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                        ${genScaleOptions(sub.scale_multiplier)}
                    </select>
                </td>
                <!-- Sequence: Confidence % -> View (eye) -> Upload (ghost) -->
                <td class="py-1.5 px-2 text-center align-middle">
                    <div class="flex items-center justify-center space-x-1.5">
                        <span class="text-[10px] font-mono text-slate-600 font-bold">${confPct}%</span>
                        <button type="button" onclick="toggleSamplePreview('drawer-${escapeHtml(code)}')"
                            class="w-6 h-6 rounded hover:bg-slate-200 text-slate-600 hover:text-kpmg-blue inline-flex items-center justify-center transition cursor-pointer"
                            title="Toggle Sample Data & Scale Details">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                            </svg>
                        </button>
                        <button type="button" onclick="triggerRowFileUpload('${escapeHtml(code)}')"
                            class="w-6 h-6 rounded hover:bg-slate-200 text-slate-500 hover:text-kpmg-blue inline-flex items-center justify-center transition cursor-pointer"
                            title="Upload / Replace file for ${escapeHtml(sub.entity_name || code)}">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                            </svg>
                        </button>
                        <input type="file" id="row-file-input-${escapeHtml(code)}" class="hidden" accept=".xlsx,.xls,.csv" onchange="handleRowFileUpload(event, '${escapeHtml(code)}')" />
                    </div>
                </td>
            </tr>

            <!-- Subsidiary Drawer Row -->
            <tr id="drawer-${escapeHtml(code)}" class="hidden bg-slate-50/80 border-b border-slate-200">
                <td colspan="11" class="p-3 font-sans">
                    ${hasDateMismatch ? `
                        <div class="mb-2 p-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 text-xs flex items-center space-x-2">
                            <svg class="w-4 h-4 text-rose-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
                            <span><strong>Period Discrepancy:</strong> File contains data for <strong>${escapeHtml(sub.detected_period || '')}</strong>, but active consolidation run cutoff is <strong>${escapeHtml(formatDateOnly(state.target_period) || '31-03-2024')}</strong>. This data belongs to a different reporting period.</span>
                        </div>
                    ` : ''}
                    ${sub.currency_denom_warning ? `
                        <div class="mb-2 p-2 rounded-lg bg-amber-50 border border-amber-200 text-amber-950 text-xs flex flex-wrap items-center justify-between gap-2">
                            <span><strong>Currency / Scale Check:</strong> ${escapeHtml(sub.currency_denom_warning)}</span>
                            ${String(sub.currency_denom_warning).indexOf('Denomination Mismatch:') === 0 ? `
                                <label class="inline-flex items-center space-x-1.5 text-[11px] font-semibold cursor-pointer">
                                    <input type="checkbox" ${sub.allow_indian_scale_override ? 'checked' : ''} onchange="toggleIndianScaleOverride('${escapeHtml(code)}', this.checked)" class="w-3.5 h-3.5 rounded accent-amber-600" />
                                    <span>Confirm Indian scale override</span>
                                </label>
                            ` : ''}
                        </div>
                    ` : ''}
                    ${sub.dry_run_status === 'FAIL' && sub.dry_run_summary && sub.dry_run_summary.errors && sub.dry_run_summary.errors.length > 0 ? `
                        <div class="mb-2 p-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 text-xs">
                            <strong>Dry-Run Validation Alert:</strong> ${escapeHtml(sub.dry_run_summary.errors.join(' | '))}
                        </div>
                    ` : ''}
                    <div class="text-[11px] text-indigo-900 font-medium mb-1.5 flex items-center space-x-1.5">
                        <svg class="w-3.5 h-3.5 text-indigo-600 shrink-0" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd"></path></svg>
                        <span>Scale Normalization: <strong id="scale-instr-${escapeHtml(code)}">${escapeHtml(sub.scale_instruction || 'Reported in exact absolute currency (multiplier 1.0)')}</strong></span>
                    </div>
                    ${sampleRows.length > 0 ? `
                        <div class="overflow-x-auto text-[10px] font-mono border border-slate-200 rounded bg-white max-h-36">
                            <table class="w-full text-left">
                                <tbody>
                                    ${sampleRows.slice(0, 8).map((r, i) => `<tr class="${i === 0 ? 'font-bold bg-slate-100' : 'border-b border-slate-100'}">${r.map(c => `<td class="p-1">${escapeHtml(String(c))}</td>`).join('')}</tr>`).join('')}
                                </tbody>
                            </table>
                        </div>
                    ` : '<div class="text-[11px] text-slate-400">No raw rows extracted yet.</div>'}
                </td>
            </tr>
        `;
    });

    // Empty state row for filter/search
    html += `
                        <tr id="approval-grid-empty" class="hidden">
                            <td colspan="11" class="p-8 text-center text-slate-400 font-sans">
                                No entities match the active filter or search query.
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>

            <!-- ========================================================================= -->
            <!-- VIEW 2: FOREIGN EXCHANGE RATES TABLE (PER-SUBSIDIARY APPLIED RATES)       -->
            <!-- ========================================================================= -->
            <div id="pane-approval-fx" class="approval-view-pane ${activeApprovalTab === 'FX' ? '' : 'view-hidden'} border border-slate-200 rounded-xl overflow-x-auto bg-white shadow-xs max-h-[58vh]">
                <table class="w-full text-left text-xs border-collapse">
                    <thead class="sticky top-0 z-20 bg-indigo-50/70 border-b border-indigo-200 font-semibold text-indigo-950 shadow-2xs">
                        <tr>
                            <th class="py-2 px-2 text-center w-11">Status</th>
                            <th class="py-2 px-2.5 min-w-[115px]">Base Currency</th>
                            <th class="py-2 px-2.5 min-w-[205px]">Subsidiary & Currency</th>
                            <th class="py-2 px-2 min-w-[105px]">Closing Rate</th>
                            <th class="py-2 px-2 min-w-[105px]">Average Rate</th>
                            <th class="py-2 px-2 min-w-[105px]">Historical Rate</th>
                            <th class="py-2 px-2 text-center min-w-[115px]">Actions</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100 font-mono text-[11px]">
    `;

    const fxSampleRows = fx.sample_rows || [];
    const fxConfPct = Math.round(((fx.confidence != null ? fx.confidence : (isFxMapped ? 1.0 : 0.0))) * 100);
    const fxActionsCell = `
        <td class="py-2 px-2 text-center align-middle">
            <div class="flex items-center justify-center space-x-1.5">
                <span class="text-[10px] font-mono text-slate-600 font-bold">${fxConfPct}%</span>
                <button type="button" onclick="toggleSamplePreview('drawer-FX_RATES')"
                    class="w-6 h-6 rounded hover:bg-indigo-100 text-indigo-700 inline-flex items-center justify-center transition cursor-pointer"
                    title="Inspect FX Source Sheet, Columns & Raw Preview">
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                    </svg>
                </button>
                <button type="button" onclick="triggerRowFileUpload('FX_RATES')"
                    class="w-6 h-6 rounded hover:bg-indigo-100 text-indigo-700 inline-flex items-center justify-center transition cursor-pointer"
                    title="Upload / Replace Foreign Exchange Rates schedule">
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                    </svg>
                </button>
                <input type="file" id="row-file-input-FX_RATES" class="hidden" accept=".xlsx,.xls,.csv" onchange="handleRowFileUpload(event, 'FX_RATES')" />
            </div>
        </td>
    `;

    if (foreignSubs.length > 0) {
        foreignSubs.forEach((fRow, idx) => {
            const validRow = isFxRowValid(fRow);
            const codeEsc = escapeHtml(fRow.entity_code);
            const subCurrEsc = escapeHtml(fRow.subsidiary_currency);
            const baseCurrEsc = escapeHtml(fRow.base_currency || repCurrUpper);
            const srcBadge = fRow.source === 'UPLOADED_FILE'
                ? '<span class="px-1.5 py-0.2 rounded text-[9px] bg-emerald-100 text-emerald-800 font-semibold">FILE</span>'
                : (fRow.source === 'COMPANY_PROFILE'
                    ? '<span class="px-1.5 py-0.2 rounded text-[9px] bg-indigo-100 text-indigo-800 font-semibold">PROFILE</span>'
                    : (fRow.source === 'MANUAL'
                        ? '<span class="px-1.5 py-0.2 rounded text-[9px] bg-amber-100 text-amber-800 font-semibold">MANUAL</span>'
                        : '<span class="px-1.5 py-0.2 rounded text-[9px] bg-rose-100 text-rose-800 font-semibold">MISSING</span>'));

            const statusBadge = validRow
                ? `<div id="fx-status-badge-${codeEsc}" onmouseenter="showApprovalTooltip(event, 'FX_ROW_${codeEsc}', 'ready')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-emerald-100 text-emerald-700 border border-emerald-300">✓</div>`
                : `<div id="fx-status-badge-${codeEsc}" onmouseenter="showApprovalTooltip(event, 'FX_ROW_${codeEsc}', 'flagged')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-rose-100 text-rose-700 border border-rose-300">✕</div>`;

            html += `
                <tr class="hover:bg-indigo-50/40 transition">
                    <td class="py-2 px-2 text-center align-middle">
                        <div class="inline-flex items-center justify-center">${statusBadge}</div>
                    </td>
                    <td class="py-2 px-2.5 align-middle">
                        <div class="flex items-center space-x-1.5">
                            <span class="px-2 py-0.5 rounded bg-kpmg-navy text-white font-mono text-[11px] font-bold">${baseCurrEsc}</span>
                            <span class="text-[10px] text-slate-400 font-sans">Parent Base</span>
                        </div>
                    </td>
                    <td class="py-2 px-2.5 align-middle font-sans">
                        <div class="flex items-center space-x-2">
                            <span class="px-2 py-0.5 rounded bg-indigo-100 text-indigo-900 font-mono text-[11px] font-bold border border-indigo-200">${subCurrEsc}</span>
                            <div class="min-w-0">
                                <div class="font-bold text-slate-800 text-xs truncate">${escapeHtml(fRow.entity_name || fRow.entity_code)}</div>
                                <div class="flex items-center space-x-1.5 text-[10px] text-slate-500 font-mono">
                                    <span>(${codeEsc})</span>
                                    <span>•</span>
                                    ${srcBadge}
                                </div>
                            </div>
                        </div>
                    </td>
                    <td class="py-2 px-2 align-middle">
                        <input id="fx-rate-${codeEsc}-closing" type="number" step="any" min="0.0001"
                            value="${fRow.closing_rate != null ? escapeHtml(String(fRow.closing_rate)) : ''}"
                            placeholder="Closing"
                            oninput="onFxRateInputChange('${codeEsc}', '${subCurrEsc}', 'closing_rate', this.value)"
                            class="w-full h-7 px-2 text-[11px] font-mono text-right rounded border border-slate-200 bg-white text-slate-800 focus:ring-1 focus:ring-kpmg-blue transition tabular-nums" />
                    </td>
                    <td class="py-2 px-2 align-middle">
                        <input id="fx-rate-${codeEsc}-average" type="number" step="any" min="0.0001"
                            value="${fRow.average_rate != null ? escapeHtml(String(fRow.average_rate)) : ''}"
                            placeholder="Average"
                            oninput="onFxRateInputChange('${codeEsc}', '${subCurrEsc}', 'average_rate', this.value)"
                            class="w-full h-7 px-2 text-[11px] font-mono text-right rounded border border-slate-200 bg-white text-slate-800 focus:ring-1 focus:ring-kpmg-blue transition tabular-nums" />
                    </td>
                    <td class="py-2 px-2 align-middle">
                        <input id="fx-rate-${codeEsc}-historical" type="number" step="any" min="0.0001"
                            value="${fRow.historical_rate != null ? escapeHtml(String(fRow.historical_rate)) : ''}"
                            placeholder="Historical"
                            oninput="onFxRateInputChange('${codeEsc}', '${subCurrEsc}', 'historical_rate', this.value)"
                            class="w-full h-7 px-2 text-[11px] font-mono text-right rounded border border-slate-200 bg-white text-slate-800 focus:ring-1 focus:ring-kpmg-blue transition tabular-nums" />
                    </td>
                    ${idx === 0 ? fxActionsCell : `
                    <td class="py-2 px-2 text-center align-middle text-[10px] text-slate-400 font-sans">
                        <span>Shared FX Schedule</span>
                    </td>`}
                </tr>
            `;
        });
    } else {
        const fxStatusIcon = `<div onmouseenter="showApprovalTooltip(event, 'FX_RATES', 'ready')" onmouseleave="hideApprovalTooltip()" class="status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-emerald-100 text-emerald-700 border border-emerald-300">✓</div>`;
        html += `
            <tr class="hover:bg-indigo-50/40 transition">
                <td class="py-2.5 px-2 text-center align-middle"><div class="inline-flex items-center justify-center">${fxStatusIcon}</div></td>
                <td class="py-2.5 px-2.5 align-middle"><span class="px-2 py-0.5 rounded bg-kpmg-navy text-white font-mono text-[11px] font-bold">${escapeHtml(repCurrUpper)}</span></td>
                <td colspan="4" class="py-2.5 px-2.5 align-middle font-sans text-xs text-slate-600">
                    All subsidiaries in perimeter report in parent base currency (<strong>${escapeHtml(repCurrUpper)}</strong>). No FX conversion required.
                </td>
                ${fxActionsCell}
            </tr>
        `;
    }

    html += `
        <!-- FX Eye Preview Drawer (Source File, Worksheet, Column Mappings & Raw Preview) -->
        <tr id="drawer-FX_RATES" class="hidden bg-indigo-50/30 border-b border-indigo-100">
            <td colspan="7" class="p-3 font-sans space-y-2.5">
                <div class="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-6 gap-2 bg-white p-2.5 rounded-lg border border-indigo-200/80">
                    <div>
                        <label class="block text-[10px] font-semibold text-slate-500 mb-0.5">Source File</label>
                        <select id="select-FX_RATES-file" onchange="updateEntityFileMapping('FX_RATES', this.value);"
                            class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                            ${genFileOptions(fx.filename)}
                        </select>
                    </div>
                    <div>
                        <label class="block text-[10px] font-semibold text-slate-500 mb-0.5">Worksheet</label>
                        <select id="select-FX_RATES-sheet" onchange="updateEntitySheetMapping('FX_RATES', this.value);"
                            class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                            ${genSheetOptions(fx.filename, fx.sheet_name)}
                        </select>
                    </div>
                    <div>
                        <label class="block text-[10px] font-semibold text-slate-500 mb-0.5">Closing Column</label>
                        <select id="col-fx-closing" onchange="onFxColumnMappingChange()"
                            class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                            ${genColOptions(fx, (fx.detected_columns || {}).closing_rate, 'Closing Rate')}
                        </select>
                    </div>
                    <div>
                        <label class="block text-[10px] font-semibold text-slate-500 mb-0.5">Average Column</label>
                        <select id="col-fx-average" onchange="onFxColumnMappingChange()"
                            class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                            ${genColOptions(fx, (fx.detected_columns || {}).average_rate, 'Average Rate')}
                        </select>
                    </div>
                    <div>
                        <label class="block text-[10px] font-semibold text-slate-500 mb-0.5">Historical Column</label>
                        <select id="col-fx-historical" onchange="onFxColumnMappingChange()"
                            class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                            ${genColOptions(fx, (fx.detected_columns || {}).historical_rate, 'Historical Rate')}
                        </select>
                    </div>
                    <div>
                        <label class="block text-[10px] font-semibold text-slate-500 mb-0.5">Swap Column</label>
                        <select id="col-fx-swap" onchange="onFxColumnMappingChange()"
                            class="w-full h-7 px-1.5 py-0 text-[11px] font-mono rounded border border-slate-200 bg-white text-slate-700 focus:ring-1 focus:ring-kpmg-blue transition">
                            ${genColOptions(fx, (fx.detected_columns || {}).swap_rate, 'Swap Rate (Optional)')}
                        </select>
                    </div>
                </div>
                ${fx.date_status === 'MISMATCH' ? `
                    <div class="p-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 text-xs">
                        <strong>FX Period Discrepancy:</strong> FX schedule pertains to <strong>${escapeHtml(fx.detected_period || '')}</strong>, vs active run cutoff <strong>${escapeHtml(formatDateOnly(state.target_period) || '')}</strong>.
                    </div>
                ` : ''}
                <div>
                    <div class="text-[10px] uppercase font-bold text-indigo-950 mb-1 tracking-wider">Top Extracted FX Rates Rows:</div>
                    ${fxSampleRows.length > 0 ? `
                        <div class="overflow-x-auto text-[10px] font-mono border border-indigo-200 rounded bg-white max-h-36">
                            <table class="w-full text-left">
                                <tbody>
                                    ${fxSampleRows.slice(0, 8).map((r, i) => `<tr class="${i === 0 ? 'font-bold bg-indigo-100/60' : 'border-b border-indigo-100/40'}">${r.map(c => `<td class="p-1">${escapeHtml(String(c))}</td>`).join('')}</tr>`).join('')}
                                </tbody>
                            </table>
                        </div>
                    ` : '<div class="text-[11px] text-slate-400">No raw FX sheet rows extracted — using Company Profile / inline rates.</div>'}
                </div>
            </td>
        </tr>
    `;

    html += `
                    </tbody>
                </table>
            </div>

            <!-- ========================================================================= -->
            <!-- VIEW 3: IGNORED EXTRA SHEETS TABLE                                        -->
            <!-- ========================================================================= -->
            <div id="pane-approval-ignored" class="approval-view-pane ${activeApprovalTab === 'IGNORED' ? '' : 'view-hidden'} border border-slate-200 rounded-xl overflow-x-auto bg-white shadow-xs max-h-[58vh]">
                <table class="w-full text-left text-xs border-collapse">
                    <thead class="sticky top-0 z-20 bg-slate-100 border-b border-slate-200 font-semibold text-slate-700 shadow-2xs">
                        <tr>
                            <th class="py-2 px-3 text-center w-24">Status</th>
                            <th class="py-2 px-3 min-w-[180px]">Sheet Name</th>
                            <th class="py-2 px-3 min-w-[220px]">Source File</th>
                            <th class="py-2 px-3 min-w-[220px]">Exclusion Context</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100 font-mono text-[11px]">
                        ${unassigned.length > 0 ? unassigned.map(u => `
                            <tr class="hover:bg-slate-50 transition">
                                <td class="py-2.5 px-3 text-center align-middle">
                                    <span class="px-2 py-0.5 rounded text-[10px] bg-slate-200 text-slate-700 font-semibold">Ignored</span>
                                </td>
                                <td class="py-2.5 px-3 align-middle font-bold text-slate-800">
                                    ${escapeHtml(u.sheet_name || 'Sheet')}
                                </td>
                                <td class="py-2.5 px-3 align-middle text-slate-500">
                                    ${escapeHtml(u.filename)}
                                </td>
                                <td class="py-2.5 px-3 align-middle font-sans text-slate-500 text-[11px]">
                                    Non-perimeter reference sheet (excluded from trial balance consolidation pipeline).
                                </td>
                            </tr>
                        `).join('') : `
                            <tr>
                                <td colspan="4" class="p-8 text-center text-slate-400 font-sans">
                                    No ignored or extra sheets found in the uploaded workbooks.
                                </td>
                            </tr>
                        `}
                    </tbody>
                </table>
            </div>

        </div>
    `;

    container.innerHTML = html;

    if (approvalActiveFilter !== 'ALL' || approvalSearchQuery !== '') {
        filterApprovalGrid(approvalActiveFilter, approvalSearchQuery);
    }

    validateApprovalFields(false);

    const finalized = isRunFinalized();
    if (finalized) {
        container.querySelectorAll('select, input[type="file"], button[onclick*="triggerRowFileUpload"]').forEach(ctrl => {
            ctrl.disabled = true;
            ctrl.classList.add('opacity-60', 'cursor-not-allowed');
        });
    }
    const btnConfirmModal = document.getElementById('btn-confirm-perimeter-modal');
    if (btnConfirmModal) {
        btnConfirmModal.disabled = finalized;
        btnConfirmModal.classList.toggle('opacity-40', finalized);
        btnConfirmModal.classList.toggle('cursor-not-allowed', finalized);
        if (finalized) {
            btnConfirmModal.title = 'Run is finalized and locked (read-only preview)';
        }
    }

    // Update footer status
    if (footerStatus) {
        const fxStatusText = isFxMapped ? 'FX Rates Verified' : 'FX Rates Missing';
        footerStatus.innerHTML = `<span class="font-semibold text-slate-700">${mappedEntities}/${totalEntities} Entities Mapped</span> • <span class="${isFxMapped ? 'text-emerald-700 font-semibold' : 'text-amber-700 font-semibold'}">${fxStatusText}</span>`;
    }
}


function updateEntityScaleInstruction(entityCode, scaleValue) {
    const mult = parseFloat(scaleValue) || 1.0;
    const instrSpan = document.getElementById(`scale-instr-${entityCode}`);
    let desc = `Reported in exact absolute currency (multiplier 1.0)`;
    if (Math.abs(mult - 100000) < 0.1) {
        desc = `Reported in ₹ Lakhs — multiplying by 100,000 to normalize to absolute currency`;
    } else if (Math.abs(mult - 10000000) < 0.1) {
        desc = `Reported in ₹ Crores — multiplying by 10,000,000 to normalize to absolute currency`;
    } else if (Math.abs(mult - 1000000) < 0.1) {
        desc = `Reported in Millions — multiplying by 1,000,000 to normalize to absolute currency`;
    } else if (Math.abs(mult - 1000) < 0.1) {
        desc = `Reported in Thousands — multiplying by 1,000 to normalize to absolute currency`;
    } else if (Math.abs(mult - 100) < 0.1) {
        desc = `Reported in Hundreds — multiplying by 100 to normalize to absolute currency`;
    } else if (mult !== 1.0) {
        desc = `Multiplying by ${mult} to normalize to absolute currency`;
    }
    if (instrSpan) instrSpan.textContent = desc;

    if (step1ApprovalState) {
        if (step1ApprovalState.parent && step1ApprovalState.parent.entity_code === entityCode) {
            step1ApprovalState.parent.scale_multiplier = mult;
            step1ApprovalState.parent.scale_instruction = desc;
        } else if (step1ApprovalState.subsidiaries) {
            const sub = step1ApprovalState.subsidiaries.find(s => s.entity_code === entityCode);
            if (sub) {
                sub.scale_multiplier = mult;
                sub.scale_instruction = desc;
            }
        }
    }
}

function _getApprovalTargetObj(entityCode) {
    if (!step1ApprovalState) return null;
    if (entityCode === 'FX_RATES') return step1ApprovalState.fx_rates || null;
    if (step1ApprovalState.parent && (step1ApprovalState.parent.entity_code === entityCode || entityCode === 'parent')) {
        return step1ApprovalState.parent;
    }
    return (step1ApprovalState.subsidiaries || []).find(s => s.entity_code === entityCode) || null;
}

function _readEntityModalSelections(entityCode) {
    const target = _getApprovalTargetObj(entityCode);
    if (!target) return {};
    const pfx = (step1ApprovalState && step1ApprovalState.parent && (step1ApprovalState.parent.entity_code === entityCode || entityCode === 'parent'))
        ? 'parent'
        : entityCode;
    const codeSel = document.getElementById(`col-${pfx}-code`);
    const debitSel = document.getElementById(`col-${pfx}-debit`);
    const creditSel = document.getElementById(`col-${pfx}-credit`);
    const icFlagSel = document.getElementById(`col-${pfx}-icflag`);
    const icCpSel = document.getElementById(`col-${pfx}-iccp`);
    const scaleSel = document.getElementById(`scale-${pfx}`);

    const cols = Object.assign({}, target.detected_columns || {});
    if (codeSel) cols.account_code = codeSel.value || '';
    if (debitSel) cols.debit = debitSel.value || '';
    if (creditSel) cols.credit = creditSel.value || '';
    if (cols.debit && (!cols.credit || cols.debit === cols.credit)) {
        cols.amount = cols.debit;
        cols.net_amount = cols.debit;
    } else if (cols.debit && cols.credit && cols.debit !== cols.credit) {
        delete cols.amount;
        delete cols.net_amount;
    }
    if (icFlagSel) cols.ic_flag = icFlagSel.value || '';
    if (icCpSel) cols.ic_counterparty = icCpSel.value || '';

    const scaleMult = scaleSel ? (parseFloat(scaleSel.value) || 1.0) : (target.scale_multiplier || 1.0);
    return { cols, scaleMult, target };
}

async function reInspectEntityMapping(entityCode, autoRedetect = false, preserveScale = true) {
    const target = _getApprovalTargetObj(entityCode);
    if (!target || !target.filename) {
        renderPerimeterApprovalModalContent(step1ApprovalState);
        return;
    }
    let colsPayload = null;
    let scalePayload = null;
    if (!autoRedetect && entityCode !== 'FX_RATES') {
        const sel = _readEntityModalSelections(entityCode);
        colsPayload = sel.cols;
        scalePayload = preserveScale ? sel.scaleMult : null;
    } else if (!autoRedetect && entityCode === 'FX_RATES') {
        const fxCols = Object.assign({}, target.detected_columns || {});
        const fxC = document.getElementById('col-fx-closing');
        const fxA = document.getElementById('col-fx-average');
        const fxH = document.getElementById('col-fx-historical');
        const fxS = document.getElementById('col-fx-swap');
        if (fxC) fxCols.closing_rate = fxC.value || '';
        if (fxA) fxCols.average_rate = fxA.value || '';
        if (fxH) fxCols.historical_rate = fxH.value || '';
        if (fxS) fxCols.swap_rate = fxS.value || '';
        colsPayload = fxCols;
    }
    try {
        const res = await fetch('/api/pipeline/re-inspect-mapping', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                entity_code: entityCode === 'FX_RATES' ? 'FX_RATES' : (target.entity_code || entityCode),
                filename: target.filename,
                sheet_name: target.sheet_name || null,
                columns: colsPayload,
                scale_multiplier: scalePayload,
                allow_indian_scale_override: Boolean(target.allow_indian_scale_override),
                summary_row_labels: target.summary_row_labels || [],
                is_wide_matrix: target.is_wide_matrix != null ? target.is_wide_matrix : null,
                auto_redetect: autoRedetect,
            })
        });
        if (res.ok) {
            const data = await res.json();
            if (data.sample_rows) target.sample_rows = data.sample_rows;
            if (data.available_columns) target.available_columns = data.available_columns;
            if (data.column_profiles) target.column_profiles = data.column_profiles;
            if (data.detected_columns) target.detected_columns = data.detected_columns;
            if (data.rates_preview) target.rates_preview = data.rates_preview;
            if (data.foreign_subsidiaries) target.foreign_subsidiaries = data.foreign_subsidiaries;
            if (data.classification_method) target.classification_method = data.classification_method;
            if (data.scale_multiplier != null) target.scale_multiplier = data.scale_multiplier;
            if (data.scale_instruction) target.scale_instruction = data.scale_instruction;
            if (data.denomination) target.denomination = data.denomination;
            if (data.date_status) target.date_status = data.date_status;
            if (data.detected_period !== undefined) target.detected_period = data.detected_period;
            if (data.dry_run_status) target.dry_run_status = data.dry_run_status;
            if (data.dry_run_summary) target.dry_run_summary = data.dry_run_summary;
            if (data.warnings) target.warnings = data.warnings;
            target.currency_denom_warning = data.currency_denom_warning || null;
        }
    } catch (e) {
        // Non-blocking fallback
    }
    renderPerimeterApprovalModalContent(step1ApprovalState);
}

function onFxColumnMappingChange() {
    reInspectEntityMapping('FX_RATES', false, true);
}

function onFxRateInputChange(entityCode, subCurrency, fieldName, rawVal) {
    if (!step1ApprovalState || !step1ApprovalState.fx_rates) return;
    const fSubs = step1ApprovalState.fx_rates.foreign_subsidiaries || [];
    const parsed = rawVal === '' ? null : parseFloat(rawVal);
    const valClean = (parsed !== null && !isNaN(parsed)) ? parsed : null;

    // Update target row and sync sibling rows sharing the same subsidiary currency
    fSubs.forEach(r => {
        if (r.entity_code === entityCode || r.subsidiary_currency === subCurrency) {
            r[fieldName] = valClean;
            r.source = 'MANUAL';
            r.is_valid = Boolean(r.closing_rate > 0 && r.average_rate > 0 && r.historical_rate > 0);

            if (r.entity_code !== entityCode) {
                const shortFld = fieldName.replace('_rate', '');
                const sibInp = document.getElementById(`fx-rate-${r.entity_code}-${shortFld}`);
                if (sibInp && sibInp.value !== rawVal) {
                    sibInp.value = rawVal;
                }
            }
            const badge = document.getElementById(`fx-status-badge-${r.entity_code}`);
            if (badge) {
                if (r.is_valid) {
                    badge.className = 'status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-emerald-100 text-emerald-700 border border-emerald-300';
                    badge.textContent = '✓';
                    badge.setAttribute('onmouseenter', `showApprovalTooltip(event, 'FX_ROW_${r.entity_code}', 'ready')`);
                } else {
                    badge.className = 'status-indicator-badge w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] bg-rose-100 text-rose-700 border border-rose-300';
                    badge.textContent = '✕';
                    badge.setAttribute('onmouseenter', `showApprovalTooltip(event, 'FX_ROW_${r.entity_code}', 'flagged')`);
                }
            }
        }
    });

    const allFxValid = fSubs.length === 0 || fSubs.every(r => r.is_valid);
    const fxTabBtn = document.getElementById('tab-approval-view-fx');
    if (fxTabBtn) {
        const pill = fxTabBtn.querySelector('span:last-child');
        if (pill) {
            pill.className = `px-1.5 py-0.2 rounded-full text-[10px] font-mono ${allFxValid ? 'bg-emerald-500 text-white' : 'bg-rose-500 text-white'}`;
            pill.textContent = allFxValid ? '✓' : '!';
        }
    }
    const footerStatus = document.getElementById('perimeter-approval-footer-status');
    if (footerStatus) {
        const parent = step1ApprovalState.parent;
        const subs = step1ApprovalState.subsidiaries || [];
        const totalEntities = (parent ? 1 : 0) + subs.length;
        const mappedEntities = (parent && parent.filename ? 1 : 0) + subs.filter(s => s.filename).length;
        const fxStatusText = allFxValid ? 'FX Rates Verified' : 'FX Rates Missing';
        footerStatus.innerHTML = `<span class="font-semibold text-slate-700">${mappedEntities}/${totalEntities} Entities Mapped</span> • <span class="${allFxValid ? 'text-emerald-700 font-semibold' : 'text-amber-700 font-semibold'}">${fxStatusText}</span>`;
    }
    validateApprovalFields(false);
}

function toggleIndianScaleOverride(entityCode, checked) {
    const target = _getApprovalTargetObj(entityCode);
    if (!target) return;
    target.allow_indian_scale_override = Boolean(checked);
    reInspectEntityMapping(entityCode, false, true);
}

function onApprovalColumnOrScaleChange(entityCode, source, el) {
    onApprovalSelectChange(el);
    if (entityCode === 'FX_RATES') return;
    const sel = _readEntityModalSelections(entityCode);
    if (sel.target) {
        sel.target.detected_columns = sel.cols;
        sel.target.scale_multiplier = sel.scaleMult;
    }
    // If the user changed Debit/Credit, allow scale auto-detection from the newly chosen header; if scale changed, keep scale.
    const preserveScale = (source === 'scale');
    reInspectEntityMapping(entityCode, false, preserveScale);
}

function updateEntityFileMapping(entityCode, filename) {
    if (!step1ApprovalState) return;
    const fileMap = step1ApprovalState.files_map || step1ApprovalState.available_files_and_sheets || {};
    const sheets = fileMap[filename] || [];
    const firstSheet = sheets[0] || '';

    if (entityCode === 'FX_RATES') {
        if (!step1ApprovalState.fx_rates) step1ApprovalState.fx_rates = {};
        step1ApprovalState.fx_rates.filename = filename;
        step1ApprovalState.fx_rates.sheet_name = firstSheet;
    } else if (step1ApprovalState.parent && step1ApprovalState.parent.entity_code === entityCode) {
        step1ApprovalState.parent.filename = filename;
        step1ApprovalState.parent.sheet_name = firstSheet;
    } else {
        const sub = (step1ApprovalState.subsidiaries || []).find(s => s.entity_code === entityCode);
        if (sub) {
            sub.filename = filename;
            sub.sheet_name = firstSheet;
        }
    }
    reInspectEntityMapping(entityCode, true, false);
}

function updateEntitySheetMapping(entityCode, sheetName) {
    if (!step1ApprovalState) return;
    if (entityCode === 'FX_RATES') {
        if (step1ApprovalState.fx_rates) step1ApprovalState.fx_rates.sheet_name = sheetName;
    } else if (step1ApprovalState.parent && step1ApprovalState.parent.entity_code === entityCode) {
        step1ApprovalState.parent.sheet_name = sheetName;
    } else {
        const sub = (step1ApprovalState.subsidiaries || []).find(s => s.entity_code === entityCode);
        if (sub) sub.sheet_name = sheetName;
    }
    reInspectEntityMapping(entityCode, true, false);
}

function toggleSamplePreview(id) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle('hidden');
}

async function confirmPerimeterApprovalModal() {
    if (isRunFinalized()) return;
    if (!step1ApprovalState) return;

    const btn = document.getElementById('btn-confirm-perimeter-modal');

    // Strict Required Mapping Gate & Shake Animation for Unfilled Fields
    const unfilledCount = validateApprovalFields(true);
    if (unfilledCount > 0) {
        showToast('Incomplete Mapping', `Please select all required mapping columns (${unfilledCount} unfilled highlighted in red) before confirming.`, 'error');
        return;
    }

    // Strict Period Discrepancy Guard: check if any perimeter entity has unresolved date mismatch
    const mismatches = [];
    if (step1ApprovalState.parent && step1ApprovalState.parent.date_status === 'MISMATCH') {
        mismatches.push(`${step1ApprovalState.parent.entity_name || step1ApprovalState.parent.entity_code} (${step1ApprovalState.parent.detected_period || 'Different Period'})`);
    }
    (step1ApprovalState.subsidiaries || []).forEach(s => {
        if (s.date_status === 'MISMATCH') {
            mismatches.push(`${s.entity_name || s.entity_code} (${s.detected_period || 'Different Period'})`);
        }
    });
    if (step1ApprovalState.fx_rates && step1ApprovalState.fx_rates.filename && step1ApprovalState.fx_rates.date_status === 'MISMATCH') {
        mismatches.push(`FX Rates Schedule (${step1ApprovalState.fx_rates.detected_period || 'Different Period'})`);
    }

    if (mismatches.length > 0) {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg><span>Approve & Confirm Ingestion</span>`;
        }
        showToast(`Cannot Confirm Ingestion: Period Discrepancy detected for ${mismatches.join(', ')}. The uploaded file contains data for a different reporting period than the active run date (${step1ApprovalState.target_period}).`, 'error');
        return;
    }

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<span>Validating & Normalizing Balances...</span>`;
    }
    const errBanner = document.getElementById('perimeter-approval-error-banner');
    if (errBanner) {
        errBanner.classList.add('hidden');
        errBanner.innerHTML = '';
    }

    const payload = {
        entities: []
    };

    if (step1ApprovalState.parent && step1ApprovalState.parent.filename) {
        const pCodeSel = document.getElementById('col-parent-code');
        const pDebitSel = document.getElementById('col-parent-debit');
        const pCreditSel = document.getElementById('col-parent-credit');
        const pIcFlagSel = document.getElementById('col-parent-icflag');
        const pIcCpSel = document.getElementById('col-parent-iccp');
        const pScaleSel = document.getElementById('scale-parent');
        const cols = Object.assign({}, step1ApprovalState.parent.detected_columns || {});
        if (pCodeSel && pCodeSel.value) cols.account_code = pCodeSel.value;
        if (pDebitSel && pDebitSel.value) cols.debit = pDebitSel.value;
        if (pCreditSel && pCreditSel.value) cols.credit = pCreditSel.value;
        if (cols.debit && (!cols.credit || cols.debit === cols.credit)) {
            cols.amount = cols.debit;
            cols.net_amount = cols.debit;
        } else if (cols.debit && cols.credit && cols.debit !== cols.credit) {
            delete cols.amount;
            delete cols.net_amount;
        }
        if (pIcFlagSel) cols.ic_flag = pIcFlagSel.value || '';
        if (pIcCpSel) cols.ic_counterparty = pIcCpSel.value || '';

        const scaleMult = pScaleSel ? (parseFloat(pScaleSel.value) || 1.0) : (step1ApprovalState.parent.scale_multiplier || 1.0);

        payload.entities.push({
            entity_code: step1ApprovalState.parent.entity_code,
            filename: step1ApprovalState.parent.filename,
            sheet_name: step1ApprovalState.parent.sheet_name,
            columns: cols,
            scale_multiplier: scaleMult,
            summary_row_labels: step1ApprovalState.parent.summary_row_labels || [],
            is_wide_matrix: step1ApprovalState.parent.is_wide_matrix != null ? step1ApprovalState.parent.is_wide_matrix : null,
            allow_indian_scale_override: Boolean(step1ApprovalState.parent.allow_indian_scale_override)
        });
    }

    if (step1ApprovalState.subsidiaries) {
        step1ApprovalState.subsidiaries.forEach(s => {
            if (s.filename) {
                const sCodeSel = document.getElementById(`col-${s.entity_code}-code`);
                const sDebitSel = document.getElementById(`col-${s.entity_code}-debit`);
                const sCreditSel = document.getElementById(`col-${s.entity_code}-credit`);
                const sIcFlagSel = document.getElementById(`col-${s.entity_code}-icflag`);
                const sIcCpSel = document.getElementById(`col-${s.entity_code}-iccp`);
                const sScaleSel = document.getElementById(`scale-${s.entity_code}`);
                const cols = Object.assign({}, s.detected_columns || {});
                if (sCodeSel && sCodeSel.value) cols.account_code = sCodeSel.value;
                if (sDebitSel && sDebitSel.value) cols.debit = sDebitSel.value;
                if (sCreditSel && sCreditSel.value) cols.credit = sCreditSel.value;
                if (cols.debit && (!cols.credit || cols.debit === cols.credit)) {
                    cols.amount = cols.debit;
                    cols.net_amount = cols.debit;
                } else if (cols.debit && cols.credit && cols.debit !== cols.credit) {
                    delete cols.amount;
                    delete cols.net_amount;
                }
                if (sIcFlagSel) cols.ic_flag = sIcFlagSel.value || '';
                if (sIcCpSel) cols.ic_counterparty = sIcCpSel.value || '';

                const scaleMult = sScaleSel ? (parseFloat(sScaleSel.value) || 1.0) : (s.scale_multiplier || 1.0);

                payload.entities.push({
                    entity_code: s.entity_code,
                    filename: s.filename,
                    sheet_name: s.sheet_name,
                    columns: cols,
                    scale_multiplier: scaleMult,
                    summary_row_labels: s.summary_row_labels || [],
                    is_wide_matrix: s.is_wide_matrix != null ? s.is_wide_matrix : null,
                    allow_indian_scale_override: Boolean(s.allow_indian_scale_override)
                });
            }
        });
    }

    if (step1ApprovalState.fx_rates) {
        const fxObj = step1ApprovalState.fx_rates;
        const fxClosingSel = document.getElementById('col-fx-closing');
        const fxAvgSel = document.getElementById('col-fx-average');
        const fxHistSel = document.getElementById('col-fx-historical');
        const fxSwapSel = document.getElementById('col-fx-swap');
        const cols = Object.assign({}, fxObj.detected_columns || {});
        if (fxClosingSel && fxClosingSel.value) cols.closing_rate = fxClosingSel.value;
        if (fxAvgSel && fxAvgSel.value) cols.average_rate = fxAvgSel.value;
        if (fxHistSel && fxHistSel.value) cols.historical_rate = fxHistSel.value;
        if (fxSwapSel && fxSwapSel.value) cols.swap_rate = fxSwapSel.value;

        const manualRates = (fxObj.foreign_subsidiaries || []).map(r => {
            const cEl = document.getElementById(`fx-rate-${r.entity_code}-closing`);
            const aEl = document.getElementById(`fx-rate-${r.entity_code}-average`);
            const hEl = document.getElementById(`fx-rate-${r.entity_code}-historical`);
            const cVal = cEl ? parseFloat(cEl.value) : r.closing_rate;
            const aVal = aEl ? parseFloat(aEl.value) : r.average_rate;
            const hVal = hEl ? parseFloat(hEl.value) : r.historical_rate;
            return {
                from_currency: r.subsidiary_currency,
                to_currency: r.base_currency || step1ApprovalState.reporting_currency || 'INR',
                closing_rate: cVal,
                average_rate: aVal,
                historical_rate: hVal,
                swap_rate: r.swap_rate != null ? r.swap_rate : null
            };
        }).filter(mr => mr.from_currency && mr.closing_rate > 0 && mr.average_rate > 0 && mr.historical_rate > 0);

        if (fxObj.filename || manualRates.length > 0) {
            payload.fx_rates = {
                filename: fxObj.filename || null,
                sheet_name: fxObj.sheet_name || null,
                columns: cols,
                manual_rates: manualRates
            };
        }
    }

    try {
        const res = await fetch('/api/pipeline/confirm-ingestion', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok && data.success) {
            closePerimeterApprovalModal();
            showToast('Ingestion Approved', 'Step 1 locked with green checkmark. Balances normalized to absolute currency.', 'success');
            await fetchStatus();
            await loadPipelineData();
            switchStep(1);
            const container = document.getElementById('step-content');
            if (container) renderStep1(container);

            if (uploadTriggeredFromConsolidate) {
                uploadTriggeredFromConsolidate = false;
                startStep1AIMappingAndConsolidation();
            }
        } else {
            const msg = data.detail || 'Cannot close Step 1 until all perimeter entities pass validation.';
            if (errBanner) {
                errBanner.innerHTML = `<svg class="w-4 h-4 text-rose-600 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg><div><strong>Validation Failed:</strong> ${escapeHtml(msg)}</div>`;
                errBanner.classList.remove('hidden');
            }
            showToast('Approval Incomplete', msg, 'error');
        }
    } catch (err) {
        if (errBanner) {
            errBanner.innerHTML = `<div><strong>Network Error:</strong> ${escapeHtml(String(err))}</div>`;
            errBanner.classList.remove('hidden');
        }
        showToast('Network Error', 'Confirmation failed: ' + err, 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = `<svg class="w-4 h-4 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg><span>Approve & Confirm Ingestion</span>`;
        }
    }
}

// Single Entity Upload Modal Functions
function openSingleUploadModal(entityCode, entityName) {
    selectedSingleUploadEntity = entityCode;
    selectedSingleFile = null;

    const modal = document.getElementById('modal-single-upload');
    const title = document.getElementById('single-upload-title');
    const desc = document.getElementById('single-upload-desc');
    const codeInput = document.getElementById('single-upload-entity-code');
    const label = document.getElementById('single-file-label');
    const fileInput = document.getElementById('single-file-input');

    if (fileInput) fileInput.value = '';
    if (codeInput) codeInput.value = entityCode;
    if (label) label.textContent = 'Choose file or drag here';
    if (title) title.textContent = `Upload Document for ${entityName}`;
    if (desc) desc.textContent = entityCode === 'FX_RATES' ? 'Upload an Excel or CSV file containing exchange rates table.' : `Upload an Excel or CSV trial balance specifically for ${entityName} (${entityCode}).`;

    if (modal) modal.classList.remove('hidden');
}

function closeSingleUploadModal() {
    const modal = document.getElementById('modal-single-upload');
    if (modal) modal.classList.add('hidden');
    selectedSingleUploadEntity = null;
    selectedSingleFile = null;
}

function handleSingleFileSelected(input) {
    if (input.files && input.files.length > 0) {
        selectedSingleFile = input.files[0];
        const label = document.getElementById('single-file-label');
        if (label) label.textContent = `${selectedSingleFile.name} (${(selectedSingleFile.size / 1024).toFixed(1)} KB)`;
    }
}

async function submitSingleUpload(e) {
    e.preventDefault();
    if (!selectedSingleFile || !selectedSingleUploadEntity) {
        showToast('Missing File', 'Please select a file to upload.', 'warning');
        return;
    }

    const btn = document.getElementById('btn-submit-single');
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<span>Uploading...</span>`;
    }

    const formData = new FormData();
    formData.append('file', selectedSingleFile);
    formData.append('entity_code', selectedSingleUploadEntity);

    const targetPeriod = (step1ApprovalState && step1ApprovalState.target_period) || (appStatus && appStatus.current_period) || '';
    if (targetPeriod) formData.append('period', targetPeriod);
    const chkDet = document.getElementById('modal-chk-deterministic');
    const chkAI = document.getElementById('modal-chk-ai-agents');
    formData.append('use_deterministic', chkDet ? String(chkDet.checked) : 'true');
    formData.append('use_ai', chkAI ? String(chkAI.checked) : 'true');

    try {
        const res = await fetch('/api/pipeline/single-entity-upload', {
            method: 'POST',
            body: formData
        });
        const data = await res.json();
        if (res.ok && data.success) {
            step1ApprovalState = data.approval_state;
            closeSingleUploadModal();
            showToast('File Uploaded', `Successfully mapped document for ${selectedSingleUploadEntity}.`, 'success');
            // If the perimeter approval modal is currently open, refresh its contents!
            const approvalModal = document.getElementById('modal-perimeter-approval');
            if (approvalModal && !approvalModal.classList.contains('hidden')) {
                renderPerimeterApprovalModalContent(step1ApprovalState);
            }
            const container = document.getElementById('step-content');
            if (container) renderStep1(container);
        } else {
            showToast('Upload Error', data.detail || 'Failed to upload file.', 'error');
        }
    } catch (err) {
        showToast('Network Error', 'Single upload failed: ' + err, 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = `<span>Upload & Map</span>`;
        }
    }
}

// ============================================================================
// STEP 2: COA MAPPING WITH DYNAMIC ENTITY TABS & LEVEL 0 DROPDOWNS
// ============================================================================

let activeStep2Entity = null;
let step2AccountSearchQuery = '';
let currentL0PopoverTarget = null;
let step2SortColumn = 'account_code';
let step2SortDirection = 'asc';

function toggleStep2Sort(columnKey) {
    if (step2SortColumn === columnKey) {
        step2SortDirection = (step2SortDirection === 'asc') ? 'desc' : 'asc';
    } else {
        step2SortColumn = columnKey;
        // Default to asc; for status, asc groups accounts needing review at the top
        step2SortDirection = 'asc';
    }
    const tbody = document.getElementById("step2-table-tbody");
    if (tbody) {
        const container = document.getElementById("step2-table-container");
        const savedScroll = container ? container.scrollTop : 0;
        renderStep2TableRows(tbody);
        updateStep2HeaderSortIndicators();
        if (container) container.scrollTop = savedScroll;
    }
}

function updateStep2HeaderSortIndicators() {
    const cols = ['account_code', 'account_name', 'currency', 'amount', 'level_0_mapping', 'confidence', 'status'];
    cols.forEach(col => {
        const icon = document.getElementById(`sort-icon-${col}`);
        if (!icon) return;
        if (step2SortColumn === col) {
            icon.textContent = step2SortDirection === 'asc' ? '▲' : '▼';
            icon.className = 'text-[10px] text-kpmg-blue font-bold font-mono';
        } else {
            icon.textContent = '▲▼';
            icon.className = 'text-[10px] text-slate-300 opacity-60 font-mono';
        }
    });
}

function sortStep2Mappings(mappings, col, dir) {
    const mult = (dir === 'desc') ? -1 : 1;
    return [...mappings].sort((a, b) => {
        if (col === 'status') {
            const aReview = a.needs_review ? 1 : 0;
            const bReview = b.needs_review ? 1 : 0;
            if (aReview !== bReview) {
                // In asc (mult=1): needs_review (1) comes before mapped (0)
                return (bReview - aReview) * mult;
            }
            return String(a.local_code || '').localeCompare(String(b.local_code || ''), undefined, { numeric: true });
        }
        if (col === 'account_code') {
            const aCode = String(a.local_code || '');
            const bCode = String(b.local_code || '');
            return aCode.localeCompare(bCode, undefined, { numeric: true }) * mult;
        }
        if (col === 'account_name') {
            const aName = String(a.local_description || '');
            const bName = String(b.local_description || '');
            return aName.localeCompare(bName, undefined, { sensitivity: 'base' }) * mult;
        }
        if (col === 'currency') {
            const aCur = String(a.currency || '');
            const bCur = String(b.currency || '');
            return aCur.localeCompare(bCur) * mult;
        }
        if (col === 'amount') {
            const aAmt = (typeof a.amount === 'number') ? a.amount : 0;
            const bAmt = (typeof b.amount === 'number') ? b.amount : 0;
            return (aAmt - bAmt) * mult;
        }
        if (col === 'level_0_mapping') {
            const aL0 = String(a.level_0_name || a.group_code || '');
            const bL0 = String(b.level_0_name || b.group_code || '');
            return aL0.localeCompare(bL0, undefined, { sensitivity: 'base' }) * mult;
        }
        if (col === 'confidence') {
            const aConf = (typeof a.confidence === 'number') ? a.confidence : 0;
            const bConf = (typeof b.confidence === 'number') ? b.confidence : 0;
            return (aConf - bConf) * mult;
        }
        return 0;
    });
}

function getStep2EntityTabs() {
    const perimeter = (appStatus && appStatus.perimeter_entities && appStatus.perimeter_entities.length > 0)
        ? appStatus.perimeter_entities
        : ((pipelineData && pipelineData.perimeter_entities) ? pipelineData.perimeter_entities : []);

    const rawTbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const rawTbMap = new Map();
    rawTbs.forEach(tb => {
        if (tb.entity_code) rawTbMap.set(tb.entity_code.toUpperCase(), tb);
    });

    const tabs = [];
    const seen = new Set();

    if (perimeter.length > 0) {
        // 1. Parent entity first
        const parent = perimeter.find(p => p.is_parent) || perimeter[0];
        if (parent) {
            const code = parent.entity_code.toUpperCase();
            seen.add(code);
            const tb = rawTbMap.get(code);
            tabs.push({
                entity_code: parent.entity_code,
                entity_name: parent.entity_name || (tb && tb.entity_name) || parent.entity_code,
                currency: parent.currency || parent.input_currency || (tb && tb.currency) || (appStatus && appStatus.reporting_currency) || 'INR',
                is_parent: true
            });
        }
        // 2. Each subsidiary in order
        perimeter.forEach(p => {
            const code = p.entity_code.toUpperCase();
            if (!seen.has(code)) {
                seen.add(code);
                const tb = rawTbMap.get(code);
                tabs.push({
                    entity_code: p.entity_code,
                    entity_name: p.entity_name || (tb && tb.entity_name) || p.entity_code,
                    currency: p.currency || p.input_currency || (tb && tb.currency) || '—',
                    is_parent: false
                });
            }
        });
    } else if (rawTbs.length > 0) {
        rawTbs.forEach((tb, idx) => {
            const code = tb.entity_code.toUpperCase();
            if (!seen.has(code)) {
                seen.add(code);
                tabs.push({
                    entity_code: tb.entity_code,
                    entity_name: tb.entity_name || tb.entity_code,
                    currency: tb.currency || '—',
                    is_parent: idx === 0
                });
            }
        });
    }

    return tabs;
}

function switchStep2EntityTab(entityCode) {
    activeStep2Entity = entityCode;
    step2AccountSearchQuery = '';
    const container = document.getElementById("step-content");
    if (container) renderStep2(container);
}

function onStep2AccountSearch(query) {
    step2AccountSearchQuery = (query || '').trim().toLowerCase();
    const tbody = document.getElementById("step2-table-tbody");
    if (!tbody) return;
    renderStep2TableRows(tbody);
}

async function runCOAMappingNow() {
    showToast("Mapping Accounts", "Running AI & deterministic COA standardizer...", "info");
    try {
        const res = await fetch("/api/pipeline/run-mapping", { method: "POST" });
        const data = await res.json();
        if (res.ok && data.success) {
            await loadPipelineData();
            showToast("Mapping Complete", `Mapped ${data.total_mapped} accounts (${data.pending_reviews} require review).`, "success");
            const container = document.getElementById("step-content");
            if (container) renderStep2(container);
        } else {
            showToast("Mapping Error", data.detail || "Failed to execute mapping.", "error");
        }
    } catch (err) {
        showToast("Network Error", "Mapping call failed: " + err, "error");
    }
}

function getMappingsForEntity(entityCode) {
    if (!entityCode) return [];
    const codeUpper = String(entityCode).trim().toUpperCase();
    const allMappings = (pipelineData && pipelineData.mapping_decisions) ? pipelineData.mapping_decisions : [];

    // Strict match on entity_code
    let matches = allMappings.filter(m => m.entity_code && String(m.entity_code).trim().toUpperCase() === codeUpper);

    // Find raw TB for this entity
    const rawTbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const rawTb = rawTbs.find(tb => (tb.entity_code || '').trim().toUpperCase() === codeUpper);

    // Fallback: If no mappings directly tagged with this entity_code, extract directly from raw_tbs
    if (matches.length === 0 && rawTb && rawTb.rows && rawTb.rows.length > 0) {
        matches = rawTb.rows.map(r => ({
            entity_code: entityCode,
            local_code: r.account_code,
            local_description: r.account_description,
            currency: rawTb.currency || 'INR',
            amount: (r.amount !== null && r.amount !== undefined && r.amount !== 0) ? r.amount : ((r.debit || 0) - (r.credit || 0)),
            group_code: '999999',
            group_description: `Unmapped: ${r.account_description}`,
            level_0_code: null,
            level_0_name: null,
            confidence: 0.0,
            needs_review: true,
            method: 'RAW_TB_IMPORT'
        }));
    } else if (matches.length > 0 && rawTb && rawTb.rows && rawTb.rows.length > 0) {
        // Enforce that amounts and currencies from raw TB are preserved if mapping has missing/zero amount
        const rawRowMap = new Map();
        rawTb.rows.forEach(r => {
            if (r.account_code) rawRowMap.set(String(r.account_code).trim(), r);
        });
        matches.forEach(m => {
            if (m.amount === null || m.amount === undefined || m.amount === 0) {
                const rawR = rawRowMap.get(String(m.local_code).trim());
                if (rawR) {
                    const rawAmt = (rawR.amount !== null && rawR.amount !== undefined && rawR.amount !== 0)
                        ? rawR.amount
                        : ((rawR.debit || 0) - (rawR.credit || 0));
                    if (rawAmt !== 0) m.amount = rawAmt;
                }
            }
            if (!m.currency && rawTb.currency) {
                m.currency = rawTb.currency;
            }
        });
    }

    return matches;
}

function refreshHITLCounters() {
    const tabs = getStep2EntityTabs();
    let totalPendingAllEntities = 0;
    let totalMappedAccounts = 0;

    tabs.forEach(t => {
        const ms = getMappingsForEntity(t.entity_code);
        const tabPending = ms.filter(m => m.needs_review).length;
        totalPendingAllEntities += tabPending;
        totalMappedAccounts += ms.length;

        // Update tab dot directly in DOM
        const tabDot = document.getElementById(`step2-tab-dot-${t.entity_code}`);
        if (tabDot) {
            if (tabPending > 0) {
                tabDot.className = "w-2 h-2 rounded-full bg-amber-400 animate-pulse ml-1";
                tabDot.title = `${tabPending} review(s) pending`;
            } else if (ms.length > 0) {
                tabDot.className = "w-1.5 h-1.5 rounded-full bg-emerald-400 ml-1";
                tabDot.title = "All accounts mapped";
            } else {
                tabDot.className = "hidden";
            }
        }
    });

    if (totalMappedAccounts === 0 && appStatus && appStatus.hitl_pending_reviews) {
        totalPendingAllEntities = appStatus.hitl_pending_reviews.length;
    }

    // Update top header HITL button & badge
    const hitlBtn = document.getElementById("btn-hitl-trigger");
    const hitlCountBadge = document.getElementById("badge-hitl-count");
    if (hitlBtn && hitlCountBadge) {
        if (totalPendingAllEntities > 0) {
            hitlCountBadge.textContent = totalPendingAllEntities;
            hitlBtn.classList.remove("hidden");
            hitlBtn.classList.add("flex");
        } else {
            hitlCountBadge.textContent = "0";
            hitlBtn.classList.add("hidden");
            hitlBtn.classList.remove("flex");
        }
    }

    // Update Consolidate button state
    const consBtn = document.getElementById("btn-consolidate-step2");
    if (consBtn) {
        const canConsolidate = totalPendingAllEntities === 0 && totalMappedAccounts > 0;
        consBtn.disabled = isRunFinalized() || !canConsolidate;
    }

    // Synchronize Stepper state
    if (typeof renderStepperState === 'function') {
        renderStepperState();
    }
}

async function triggerRemapPipeline() {
    if (isRunFinalized()) return;
    const btn = document.getElementById("btn-refresh-mapping");
    const icon = document.getElementById("icon-refresh-mapping");
    if (btn) btn.disabled = true;
    if (icon) icon.classList.add("animate-spin");
    showToast("Re-mapping Accounts", "Executing AI mapping agent on trial balances...", "info");
    try {
        const res = await fetch("/api/pipeline/remap", { method: "POST" });
        const data = await res.json();
        if (!res.ok || data.success === false) {
            showToast("Mapping Error", data.detail || data.error_message || "Re-mapping failed", "error");
        } else {
            if (data.ai_mapping_error) {
                showToast("AI Mapping Error", `AI offline: ${data.ai_mapping_error}. Exceptions assigned for review.`, "warning");
            } else {
                showToast("Mapping Complete", `Standardized ${data.mapping_decisions_count} accounts.`, "success");
            }
        }
        await fetchStatus();
        await loadPipelineData();
        renderActiveStepContent();
        renderHITLBadge();
        const hitlDrawer = document.getElementById("hitl-drawer");
        if (hitlDrawer && !hitlDrawer.classList.contains("hidden")) {
            loadHITLPending();
        }
    } catch (err) {
        showToast("Network Error", "Failed to connect to server: " + err, "error");
    } finally {
        if (btn) btn.disabled = isRunFinalized();
        if (icon) icon.classList.remove("animate-spin");
    }
}

function onStep2ConsolidateClick() {
    const tabs = getStep2EntityTabs();
    let totalPending = 0;
    tabs.forEach(t => {
        const ms = getMappingsForEntity(t.entity_code);
        totalPending += ms.filter(m => m.needs_review).length;
    });
    if (totalPending > 0) {
        showToast("Review Required", `Cannot proceed: ${totalPending} account(s) require review across entity tabs.`, "warning");
        return;
    }
    // Proceed to Step 3 and execute consolidation
    triggerRunPipeline();
}

function _renderUnifiedEntityTabsHtml(tabs, activeCode, options = {}) {
    const repCurr = ((options.reportingCurrency || (appStatus && appStatus.reporting_currency) || 'INR')).toUpperCase();
    const activeUpper = String(activeCode || '').trim().toUpperCase();
    const clickHandler = options.clickHandler || 'switchStep2EntityTab';
    const showStatusDots = Boolean(options.showStatusDots);

    return tabs.map(t => {
        const isActive = String(t.entity_code || '').trim().toUpperCase() === activeUpper;
        const srcCurr = ((t.currency && t.currency !== '—') ? t.currency : repCurr).toUpperCase();
        const isDiffCurr = srcCurr !== repCurr;
        const subCaption = t.is_parent
            ? (isDiffCurr ? `Parent | ${srcCurr} → ${repCurr}` : `Parent | ${repCurr}`)
            : (isDiffCurr ? `Sub | ${srcCurr} → ${repCurr}` : `Sub | ${srcCurr}`);

        let dotHtml = '';
        if (showStatusDots && typeof options.getPendingCount === 'function') {
            const pendingCount = options.getPendingCount(t.entity_code);
            const mappedCount = typeof options.getMappedCount === 'function' ? options.getMappedCount(t.entity_code) : 0;
            const dotCls = pendingCount > 0
                ? 'w-2 h-2 rounded-full bg-amber-400 animate-pulse shrink-0'
                : (mappedCount > 0 ? 'w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0' : 'hidden');
            const dotTitle = pendingCount > 0 ? `${pendingCount} review(s) pending` : 'All accounts mapped';
            dotHtml = `<span id="step2-tab-dot-${escapeHtml(t.entity_code)}" class="${dotCls}" title="${dotTitle}"></span>`;
        }

        return `
            <button type="button" onclick="${clickHandler}('${escapeHtml(t.entity_code)}')"
                class="entity-tab-btn ${isActive ? 'is-active' : ''}">
                <div class="flex items-center justify-between gap-2 w-full">
                    <span class="text-xs font-bold leading-tight truncate">${escapeHtml(t.entity_name || t.entity_code)}</span>
                    ${dotHtml}
                </div>
                <span class="entity-tab-subline">${escapeHtml(subCaption)}</span>
            </button>
        `;
    }).join("");
}

function renderStep2(el) {
    const tabs = getStep2EntityTabs();
    if (tabs.length === 0) {
        el.innerHTML = `
            <div class="p-12 text-center bg-white rounded border border-kpmg-border">
                <svg class="w-12 h-12 text-kpmg-muted mx-auto mb-3 opacity-40" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2"></path></svg>
                <h4 class="font-bold text-sm text-kpmg-navy mb-1">No Trial Balances Ingested</h4>
                <p class="text-xs text-kpmg-muted max-w-md mx-auto mb-4">Please complete Step 1 Ingestion and approve entity files before proceeding to mapping.</p>
                <button onclick="switchStep(1)" class="h-8 px-4 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition shadow-xs inline-flex items-center space-x-1.5 cursor-pointer">
                    <span>Go to Step 1 (Ingestion)</span>
                </button>
            </div>
        `;
        return;
    }

    if (!activeStep2Entity || !tabs.some(t => t.entity_code === activeStep2Entity)) {
        activeStep2Entity = tabs[0].entity_code;
    }

    // Global review count across ALL entities
    let totalPendingAllEntities = 0;
    let totalMappedAccounts = 0;
    tabs.forEach(t => {
        const ms = getMappingsForEntity(t.entity_code);
        totalMappedAccounts += ms.length;
        totalPendingAllEntities += ms.filter(m => m.needs_review).length;
    });
    const isFinalized = isRunFinalized();
    const canConsolidate = !isFinalized && totalPendingAllEntities === 0 && totalMappedAccounts > 0;

    // Unified 2-Line Entity Tabs Bar (Identical across Steps 2 & 3)
    const tabsHtml = _renderUnifiedEntityTabsHtml(tabs, activeStep2Entity, {
        reportingCurrency: (appStatus && appStatus.reporting_currency) || 'INR',
        showStatusDots: true,
        getPendingCount: (code) => getMappingsForEntity(code).filter(m => m.needs_review).length,
        getMappedCount: (code) => getMappingsForEntity(code).length,
        clickHandler: 'switchStep2EntityTab'
    });

    el.innerHTML = `
        <div class="space-y-3 w-full">
            <!-- 1. Header Toolbar -->
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-kpmg-border pb-3">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Chart of Accounts Alignment</h3>
                    <p class="text-xs text-kpmg-muted">Standardizes parent and subsidiary trial balances to Group COA format with dynamic Level 0 mapping.</p>
                </div>
                <div class="flex items-center space-x-2">
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_2.run_ai")) ? `
                    <!-- Refresh Mapping Icon-Only Ghost Button -->
                    <button id="btn-refresh-mapping" onclick="triggerRemapPipeline()" ${isFinalized ? 'disabled' : ''}
                        class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-navy hover:bg-slate-100 transition flex items-center justify-center btn-tactile cursor-pointer select-none disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Re-run AI mapping on active trial balances'}"
                        aria-label="Refresh Mapping">
                        <svg id="icon-refresh-mapping" class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                        </svg>
                    </button>` : ''}

                    <!-- Search Input -->
                    <div class="relative w-48 sm:w-64">
                        <svg class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                        </svg>
                        <input type="text" id="step2-account-search" placeholder="Search accounts..."
                            value="${escapeHtml(step2AccountSearchQuery)}"
                            oninput="onStep2AccountSearch(this.value)"
                            class="w-full h-7 pl-8 pr-2.5 rounded bg-slate-100 border border-slate-200 text-xs text-slate-800 placeholder:text-slate-400 focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue transition font-mono">
                    </div>

                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_1.consolidate") || window.hasPerm("pipeline.step_2.run_ai")) ? `
                    <!-- Consolidate Primary Action Button -->
                    <button id="btn-consolidate-step2" onclick="onStep2ConsolidateClick()"
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Consolidate'}" ${canConsolidate ? '' : 'disabled'}>
                        <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Consolidate</span>
                    </button>` : ''}
                </div>
            </div>

            ${(pipelineData && pipelineData.ai_mapping_error) ? `
            <!-- AI Offline / Configuration Warning Banner -->
            <div class="flex items-start justify-between p-3 bg-red-50 border border-red-200 rounded-lg text-xs text-red-800 shadow-2xs">
                <div class="flex items-start space-x-2.5">
                    <svg class="w-4 h-4 text-red-600 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                    </svg>
                    <div>
                        <div class="font-bold text-red-900">AI Mapping Engine Issue:</div>
                        <div class="text-red-800 mt-0.5">${escapeHtml(pipelineData.ai_mapping_error)}</div>
                        <div class="mt-1 text-slate-600">Please verify your Gemini API key in <a href="javascript:void(0)" onclick="toggleSettingsDrawer(true, 'ai')" class="text-kpmg-blue underline font-semibold hover:text-kpmg-navy">Settings</a> or check network connectivity, then click refresh to retry.</div>
                    </div>
                </div>
                <button onclick="triggerRemapPipeline()" ${isFinalized ? 'disabled' : ''} class="shrink-0 ml-3 px-2.5 py-1 bg-white hover:bg-red-50 text-red-700 border border-red-300 rounded font-semibold text-[11px] transition cursor-pointer shadow-2xs disabled:opacity-40 disabled:cursor-not-allowed">
                    Retry Mapping
                </button>
            </div>
            ` : ''}

            <!-- 2. Dynamic Entity Tabs Bar & Approve All Action -->
            <div class="flex items-center justify-between border-b border-slate-200 pb-2.5 gap-3">
                <div class="flex items-center space-x-2 overflow-x-auto select-none">
                    ${tabsHtml}
                </div>
                <div class="flex items-center space-x-2 shrink-0 pl-2">
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_2.batch_approve")) ? `
                    <button id="btn-approve-all-entity" onclick="approveAllMappedAccountsForActiveEntity()" ${isFinalized ? 'disabled' : ''}
                        class="h-7 px-2.5 rounded bg-emerald-50 hover:bg-emerald-100 text-emerald-800 border border-emerald-300 text-[11px] font-semibold flex items-center space-x-1.5 transition btn-tactile cursor-pointer shadow-2xs select-none disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Approve all proposed mappings with assigned Level 0 accounts for this entity'}">
                        <svg class="w-3.5 h-3.5 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
                        </svg>
                        <span>Approve All</span>
                    </button>` : ''}
                </div>
            </div>

            <!-- 3. High-Density Financial Ledger Table with Clickable Column Sorting -->
            <div id="step2-table-container" class="overflow-x-auto min-h-[460px] max-h-[calc(100vh-270px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                <table class="fin-table">
                    <thead class="bg-slate-100 shadow-xs">
                        <tr>
                            <th onclick="toggleStep2Sort('account_code')" class="cursor-pointer hover:bg-slate-200/80 transition select-none" style="width: 130px;" title="Click to sort by Account Code">
                                <div class="flex items-center space-x-1.5">
                                    <span>Account Code</span>
                                    <span id="sort-icon-account_code" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                </div>
                            </th>
                            <th onclick="toggleStep2Sort('account_name')" class="cursor-pointer hover:bg-slate-200/80 transition select-none" title="Click to sort alphabetically by Account Name">
                                <div class="flex items-center space-x-1.5">
                                    <span>Account Name</span>
                                    <span id="sort-icon-account_name" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                </div>
                            </th>
                            <th onclick="toggleStep2Sort('currency')" class="text-center cursor-pointer hover:bg-slate-200/80 transition select-none" style="width: 90px;" title="Click to sort by Currency">
                                <div class="flex items-center justify-center space-x-1.5">
                                    <span>Currency</span>
                                    <span id="sort-icon-currency" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                </div>
                            </th>
                            <th onclick="toggleStep2Sort('amount')" class="num-cell cursor-pointer hover:bg-slate-200/80 transition select-none" style="width: 140px;" title="Click to sort by Amount">
                                <div class="flex flex-col items-end">
                                    <div class="flex items-center justify-end space-x-1.5">
                                        <span>Amount</span>
                                        <span id="sort-icon-amount" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                    </div>
                                    ${getDenominationHeaderSuffix()}
                                </div>
                            </th>
                            <th onclick="toggleStep2Sort('level_0_mapping')" class="cursor-pointer hover:bg-slate-200/80 transition select-none" style="min-width: 300px;" title="Click to sort by Level 0 Mapping">
                                <div class="flex items-center space-x-1.5">
                                    <span>Level 0 Mapping</span>
                                    <span id="sort-icon-level_0_mapping" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                </div>
                            </th>
                            <th onclick="toggleStep2Sort('confidence')" class="num-cell cursor-pointer hover:bg-slate-200/80 transition select-none" style="width: 110px;" title="Click to sort by Confidence">
                                <div class="flex items-center justify-end space-x-1.5">
                                    <span>Confidence</span>
                                    <span id="sort-icon-confidence" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                </div>
                            </th>
                            <th onclick="toggleStep2Sort('status')" class="text-center cursor-pointer hover:bg-slate-200/80 transition select-none" style="width: 140px;" title="Click to group items requiring attention at the top">
                                <div class="flex items-center justify-center space-x-1.5">
                                    <span>Status</span>
                                    <span id="sort-icon-status" class="text-[10px] text-slate-300 opacity-60 font-mono">▲▼</span>
                                </div>
                            </th>
                        </tr>
                    </thead>
                    <tbody id="step2-table-tbody">
                        <!-- Populated by renderStep2TableRows -->
                    </tbody>
                </table>
            </div>
        </div>
    `;

    const tbody = document.getElementById("step2-table-tbody");
    if (tbody) {
        renderStep2TableRows(tbody);
        updateStep2HeaderSortIndicators();
        refreshHITLCounters();
        renderHITLBadge();
    }
}

function renderStep2TableRows(tbody) {
    if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_2.view")) {
        tbody.innerHTML = `<tr><td colspan="7" class="p-8 text-center text-slate-500 text-xs">Account mapping table view is restricted for your persona.</td></tr>`;
        return;
    }
    const tabs = getStep2EntityTabs();
    const currentTab = tabs.find(t => t.entity_code === activeStep2Entity) || tabs[0];
    if (!currentTab) return;

    const currentEntityCode = currentTab.entity_code;
    let entityMappings = getMappingsForEntity(currentEntityCode);

    // Search filter
    if (step2AccountSearchQuery) {
        entityMappings = entityMappings.filter(m =>
            (m.local_code && String(m.local_code).toLowerCase().includes(step2AccountSearchQuery)) ||
            (m.local_description && String(m.local_description).toLowerCase().includes(step2AccountSearchQuery)) ||
            (m.group_code && String(m.group_code).toLowerCase().includes(step2AccountSearchQuery)) ||
            (m.level_0_name && String(m.level_0_name).toLowerCase().includes(step2AccountSearchQuery))
        );
    }

    if (entityMappings.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="7" class="p-8 text-center text-kpmg-muted text-xs">
                    ${getMappingsForEntity(currentEntityCode).length === 0
                ? `Accounts not yet standardized for ${escapeHtml(currentTab.entity_name)}. <button onclick="runCOAMappingNow()" class="ml-2 font-bold text-kpmg-blue hover:underline cursor-pointer">Click here to run mapping</button>.`
                : `No accounts matching filter "${escapeHtml(step2AccountSearchQuery)}".`
            }
                </td>
            </tr>
        `;
        return;
    }

    // Apply column sorting
    entityMappings = sortStep2Mappings(entityMappings, step2SortColumn, step2SortDirection);

    tbody.innerHTML = entityMappings.map(m => {
        const isYellow = !!m.needs_review;
        const rowBg = isYellow
            ? 'bg-amber-50/80 hover:bg-amber-100/70 border-b border-amber-200 text-amber-950 font-medium'
            : 'hover:bg-slate-50/70 border-b border-slate-100 text-slate-800';

        const confPct = Math.round((m.confidence || 0) * 100);
        const confColor = isYellow ? 'text-amber-700' : (confPct >= 85 ? 'text-emerald-700' : 'text-amber-700');

        const currentL0Display = m.group_code && m.group_code !== '999999'
            ? `${m.group_code} - ${m.level_0_name || m.group_description || 'Standard Account'}`
            : 'Select Level 0 Mapping...';

        const currency = m.currency || currentTab.currency || 'INR';
        const entCode = m.entity_code || currentTab.entity_code;

        return `
            <tr id="step2-row-${escapeHtml(entCode)}-${escapeHtml(m.local_code)}"
                data-entity="${escapeHtml(entCode)}"
                data-code="${escapeHtml(m.local_code)}"
                class="${rowBg} transition duration-150">
                <!-- 1. Account Code -->
                <td class="font-mono text-xs font-bold py-2.5 px-3 text-slate-700">${escapeHtml(m.local_code)}</td>

                <!-- 2. Account Name -->
                <td class="font-medium py-2.5 px-3 text-xs text-slate-900">${escapeHtml(m.local_description)}</td>

                <!-- 3. Currency -->
                <td class="text-center py-2.5 px-3 text-xs">
                    <span class="px-2 py-0.5 rounded font-mono font-bold text-[10px] bg-slate-100 text-slate-700 border border-slate-200">
                        ${escapeHtml(currency)}
                    </span>
                </td>

                <!-- 4. Amount -->
                <td class="num-cell py-2.5 px-3 text-xs font-mono font-semibold text-slate-800">
                    ${formatNum(m.amount)}
                </td>

                <!-- 5. Level 0 Mapping Searchable Dropdown Button -->
                <td class="py-2 px-3 text-xs">
                    <button type="button" ${(isRunFinalized() || (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_2.resolve_single"))) ? 'disabled' : ''}
                        onclick="openL0Dropdown(event, '${escapeHtml(entCode)}', '${escapeHtml(m.local_code)}')"
                        class="step2-l0-btn w-full h-8 px-2.5 py-1 text-left text-xs font-medium rounded border ${isYellow
                ? 'border-amber-400 bg-amber-50 hover:bg-amber-100/90 text-amber-950 focus:ring-2 focus:ring-amber-400'
                : 'border-slate-200 bg-white hover:bg-slate-50 text-slate-800 focus:ring-2 focus:ring-kpmg-blue'
            } flex items-center justify-between transition cursor-pointer shadow-2xs disabled:opacity-60 disabled:cursor-not-allowed">
                        <span class="step2-l0-label truncate font-mono font-semibold">${escapeHtml(currentL0Display)}</span>
                        <svg class="w-3.5 h-3.5 text-slate-400 shrink-0 ml-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                        </svg>
                    </button>
                </td>

                <!-- 6. Confidence -->
                <td class="num-cell py-2.5 px-3 text-xs">
                    <div class="inline-flex items-center justify-end space-x-1.5">
                        <span class="step2-conf-pct font-mono font-bold ${confColor}">${confPct}%</span>
                        <button type="button"
                            onmouseenter="openCandidatePopover(event, '${escapeHtml(entCode)}', '${escapeHtml(m.local_code)}')"
                            onmouseleave="scheduleCloseCandidatePopover(250)"
                            onclick="openCandidatePopover(event, '${escapeHtml(entCode)}', '${escapeHtml(m.local_code)}')"
                            class="w-4 h-4 rounded-full bg-slate-100 hover:bg-kpmg-blue hover:text-white text-slate-500 text-[10px] font-bold inline-flex items-center justify-center transition shadow-2xs cursor-pointer select-none"
                            title="View mapping method and transparency details">
                            i
                        </button>
                    </div>
                </td>

                <!-- 7. Status Column: Clean Green Checkmark Tick when mapped, Alert Badge + Accept button when review required -->
                <td class="text-center py-2.5 px-3 text-xs">
                    <div class="step2-status-container inline-flex items-center justify-center space-x-1.5">
                        ${isYellow
                ? `
                                <span class="inline-flex items-center space-x-1 px-2 py-0.5 rounded text-[10px] font-bold bg-amber-100 text-amber-900 border border-amber-300">
                                    <svg class="w-3 h-3 text-amber-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                                    </svg>
                                    <span>Review Required</span>
                                </span>
                                ${(m.group_code && m.group_code !== '999999' && (typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_2.resolve_single")))
                    ? `<button type="button" ${isRunFinalized() ? 'disabled' : ''}
                                          onclick="acceptTopCandidate('${escapeHtml(entCode)}', '${escapeHtml(m.local_code)}')"
                                          class="h-6 px-2 rounded bg-emerald-600 hover:bg-emerald-700 text-white text-[10px] font-bold inline-flex items-center space-x-1 transition shadow-xs cursor-pointer btn-tactile disabled:opacity-40 disabled:cursor-not-allowed"
                                          title="${isRunFinalized() ? 'Run is finalized and locked' : `Accept default top match (${escapeHtml(m.group_code)})`}">
                                          <svg class="w-3 h-3 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7"/></svg>
                                          <span>Accept</span>
                                       </button>`
                    : ''
                }
                            `
                : `
                                <div class="inline-flex items-center justify-center w-6 h-6 rounded-full bg-emerald-100 text-emerald-600 border border-emerald-200 shadow-2xs" title="Mapped & Approved">
                                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
                                    </svg>
                                </div>
                            `
            }
                    </div>
                </td>
            </tr>
        `;
    }).join("");
}

// -------------------------------------------------------------
// Step 2 Unified In-Place Approval & Scroll Position Retention
// -------------------------------------------------------------

async function approveAllMappedAccountsForActiveEntity() {
    if (isRunFinalized()) return;
    const ent = activeStep2Entity;
    if (!ent) return;

    const ms = getMappingsForEntity(ent);
    const pendingWithAssignedCode = ms.filter(m => m.needs_review && m.group_code && m.group_code !== '999999');

    if (pendingWithAssignedCode.length === 0) {
        showToast("Nothing to Approve", "No pending review accounts with assigned candidates found for this entity.", "info");
        return;
    }

    try {
        showToast("Approving Mappings", `Approving ${pendingWithAssignedCode.length} accounts for ${ent}...`, "info");
        const res = await fetch('/api/hitl/batch-resolve', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                entity_code: ent,
                reasoning: "Auditor batch-approved all proposed mappings"
            })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            showToast("Approved All", `Approved ${data.resolved_count || pendingWithAssignedCode.length} accounts for ${ent}.`, "success");
            await fetchStatus();
            await loadPipelineData();
            const container = document.getElementById("step-content");
            if (container) renderStep2(container);
            renderStepperState();
            refreshHITLCounters();
            renderHITLBadge();
        } else {
            showToast("Batch Approve Failed", data.detail || "Unable to batch approve.", "error");
        }
    } catch (err) {
        showToast("Error", "Batch approve error: " + err, "error");
    }
}

async function approveMappingItem(entityCode, localCode, groupCode, l0Name, reasoning) {
    if (!groupCode || groupCode === '999999') {
        showToast("Cannot Accept", "No candidate option selected to approve.", "warning");
        return;
    }

    try {
        const res = await fetch('/api/hitl/resolve', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                entity_code: entityCode,
                local_code: localCode,
                group_code: groupCode,
                reasoning: reasoning || "Auditor approved Level 0 mapping"
            })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            // Update decision locally in pipelineData.mapping_decisions
            if (!pipelineData.mapping_decisions) pipelineData.mapping_decisions = [];
            const codeUpper = String(entityCode).trim().toUpperCase();
            let d = pipelineData.mapping_decisions.find(item =>
                item.entity_code && String(item.entity_code).trim().toUpperCase() === codeUpper && String(item.local_code).trim() === String(localCode).trim()
            );
            if (!d) {
                const ms = getMappingsForEntity(entityCode);
                const source = ms.find(m => String(m.local_code).trim() === String(localCode).trim());
                d = {
                    entity_code: entityCode,
                    local_code: localCode,
                    local_description: source ? source.local_description : localCode,
                    currency: source ? source.currency : 'INR',
                    amount: source ? source.amount : 0.0
                };
                pipelineData.mapping_decisions.push(d);
            }
            d.group_code = groupCode;
            d.group_description = data.resolved_name || l0Name;
            d.level_0_code = groupCode;
            d.level_0_name = data.level_0_name || l0Name;
            d.method = "USER_APPROVED_RULE";
            d.confidence = 1.0;
            d.needs_review = false;
            d.is_ambiguous = false;
            d.reasoning = reasoning;

            if (appStatus && appStatus.hitl_pending_reviews) {
                appStatus.hitl_pending_reviews = appStatus.hitl_pending_reviews.filter(r =>
                    !(String(r.local_code).trim() === String(localCode).trim() && (!r.entity_code || String(r.entity_code).trim().toUpperCase() === codeUpper))
                );
            }

            // In-place DOM update of the table row to guarantee ZERO scrolling or jumping
            const tr = document.querySelector(`tr[data-entity="${entityCode}"][data-code="${localCode}"]`);
            if (tr) {
                // Update row styling: remove amber background, restore standard row styling
                tr.className = "hover:bg-slate-50/70 border-b border-slate-100 text-slate-800 transition duration-150";

                // Update Level 0 button inside row
                const l0Btn = tr.querySelector(".step2-l0-btn");
                if (l0Btn) {
                    l0Btn.className = "step2-l0-btn w-full h-8 px-2.5 py-1 text-left text-xs font-medium rounded border border-slate-200 bg-white hover:bg-slate-50 text-slate-800 focus:ring-2 focus:ring-kpmg-blue flex items-center justify-between transition cursor-pointer shadow-2xs";
                    const l0Label = l0Btn.querySelector(".step2-l0-label");
                    if (l0Label) l0Label.textContent = `${groupCode} - ${d.level_0_name}`;
                }

                // Update Confidence percentage
                const confPctEl = tr.querySelector(".step2-conf-pct");
                if (confPctEl) {
                    confPctEl.className = "step2-conf-pct font-mono font-bold text-emerald-700";
                    confPctEl.textContent = "100%";
                }

                // Update Status container to clean green checkmark tick icon
                const statusContainer = tr.querySelector(".step2-status-container");
                if (statusContainer) {
                    statusContainer.innerHTML = `
                        <div class="inline-flex items-center justify-center w-6 h-6 rounded-full bg-emerald-100 text-emerald-600 border border-emerald-200 shadow-2xs" title="Mapped & Approved">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
                            </svg>
                        </div>
                    `;
                }
            }

            // Refresh HITL badges, tab dots, and Consolidate button state dynamically
            refreshHITLCounters();

            showToast("Mapping Approved", `Approved ${localCode} &rarr; ${groupCode} (${d.level_0_name})`, "success");
        } else {
            showToast("Approval Failed", data.detail || "Could not save approval.", "error");
        }
    } catch (err) {
        showToast("Network Error", "Approval failed: " + err, "error");
    }
}

async function acceptTopCandidate(entityCode, localCode) {
    if (isRunFinalized()) return;
    const mappings = getMappingsForEntity(entityCode);
    const m = mappings.find(item => String(item.local_code).trim() === String(localCode).trim());
    if (!m || !m.group_code || m.group_code === '999999') {
        showToast("Cannot Accept", "No candidate option selected to approve.", "warning");
        return;
    }
    await approveMappingItem(entityCode, localCode, m.group_code, m.level_0_name || m.group_description, "Auditor accepted default top candidate");
}

// -------------------------------------------------------------
// Step 2 Mapping Transparency & Provenance Popover ((i) Button)
// -------------------------------------------------------------

let candidatePopoverTimer = null;

function scheduleCloseCandidatePopover(delayMs = 250) {
    if (candidatePopoverTimer) clearTimeout(candidatePopoverTimer);
    candidatePopoverTimer = setTimeout(() => {
        const p = document.getElementById("step2-candidate-popover");
        if (p) p.classList.add("hidden");
    }, delayMs);
}

function cancelCloseCandidatePopover() {
    if (candidatePopoverTimer) {
        clearTimeout(candidatePopoverTimer);
        candidatePopoverTimer = null;
    }
}

function openCandidatePopover(event, entityCode, localCode) {
    if (event) event.stopPropagation();
    cancelCloseCandidatePopover();

    const btn = event.currentTarget;
    const rect = btn.getBoundingClientRect();

    let popover = document.getElementById("step2-candidate-popover");
    if (!popover) {
        popover = document.createElement("div");
        popover.id = "step2-candidate-popover";
        popover.className = "fixed z-50 bg-white/95 backdrop-blur-md border border-slate-200 rounded-xl shadow-2xl w-96 max-w-[92vw] overflow-hidden text-xs transition-all pointer-events-auto";
        popover.addEventListener("mouseenter", cancelCloseCandidatePopover);
        popover.addEventListener("mouseleave", () => scheduleCloseCandidatePopover(250));
        document.body.appendChild(popover);

        // Click outside listener
        document.addEventListener("click", (e) => {
            const p = document.getElementById("step2-candidate-popover");
            if (p && !p.classList.contains("hidden") && !p.contains(e.target) && !e.target.closest("button[title*='View mapping method']")) {
                p.classList.add("hidden");
            }
        });
    }

    const mappings = getMappingsForEntity(entityCode);
    const m = mappings.find(item => String(item.local_code).trim() === String(localCode).trim());
    if (!m) return;

    const threshold = Math.round((appStatus && appStatus.ai_confidence_threshold ? appStatus.ai_confidence_threshold : 0.85) * 100);
    const method = m.method || (m.needs_review ? 'UNMAPPED_EXCEPTION' : 'DIRECT_CODE_MATCH');
    const isDeterministic = (method === 'DIRECT_CODE_MATCH' || method === 'EXACT_NAME_MATCH' || method === 'DETERMINISTIC');
    const isUnmapped = (method === 'UNMAPPED_EXCEPTION' || (!m.group_code || m.group_code === '999999'));
    const isGemini = !isDeterministic && !isUnmapped;
    const isUserApproved = (method === 'USER_APPROVED_RULE' || !m.needs_review);
    const confPct = Math.round((m.confidence || 0) * 100);

    let methodBadgeHtml = '';
    let methodExplainHtml = '';

    if (isGemini) {
        const approvalBadge = isUserApproved ? '<span class="text-[9px] font-bold text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded border border-emerald-200">Auditor Confirmed</span>' : '';
        methodBadgeHtml = `
            <div class="flex items-center space-x-1.5">
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-purple-100 text-purple-800 border border-purple-200">AI Agent</span>
                ${approvalBadge}
            </div>
        `;
        methodExplainHtml = `
            <div class="px-2 py-1 rounded bg-purple-50/80 border border-purple-200/70 text-[10px] text-purple-900 font-medium mb-1.5 flex items-center space-x-1.5">
                <svg class="w-3 h-3 text-purple-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                <span>${isUserApproved ? 'Evaluated semantically by AI agent (Gemini LLM) and confirmed by auditor.' : 'Evaluated semantically by AI agent (Gemini LLM) with candidate ranking.'}</span>
            </div>
        `;
    } else if (isDeterministic) {
        const detLabel = method === 'EXACT_NAME_MATCH' ? 'Exact Title Match' : 'Direct GL Code Match';
        methodBadgeHtml = `<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">Deterministic Match</span>`;
        methodExplainHtml = `
            <div class="px-2 py-1 rounded bg-emerald-50/80 border border-emerald-200/70 text-[10px] text-emerald-900 font-medium mb-1.5 flex items-center space-x-1.5">
                <svg class="w-3 h-3 text-emerald-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                <span>Matched deterministically via Group COA rules (${detLabel}).</span>
            </div>
        `;
    } else {
        methodBadgeHtml = `<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-100 text-amber-800 border border-amber-200">Unmapped (Review Required)</span>`;
        methodExplainHtml = `
            <div class="px-2 py-1 rounded bg-amber-50/80 border border-amber-200/70 text-[10px] text-amber-900 font-medium mb-1.5 flex items-center space-x-1.5">
                <svg class="w-3 h-3 text-amber-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
                <span>Manual mapping required by auditor.</span>
            </div>
        `;
    }

    // Render candidate options or primary match
    const candidates = m.candidates || [];
    let optionsHtml = '';
    if (candidates.length === 0) {
        optionsHtml = `
            <div class="py-1 px-2 rounded border border-slate-200 bg-white flex items-center justify-between">
                <div class="truncate pr-2">
                    <span class="font-mono font-bold text-slate-800 text-[11px] mr-1.5">${escapeHtml(m.group_code || 'Unmapped')}</span>
                    <span class="font-medium text-slate-800 text-[11px]">${escapeHtml(m.level_0_name || m.group_description || 'Standard Account')}</span>
                </div>
                <span class="font-mono font-bold text-[10px] px-1.5 py-0.2 rounded border shrink-0 ${confPct >= threshold ? 'bg-emerald-100 text-emerald-800 border-emerald-200' : 'bg-amber-100 text-amber-800 border-amber-200'}">
                    ${confPct}%
                </span>
            </div>
        `;
    } else {
        optionsHtml = candidates.map((c, i) => {
            const cPct = Math.round((c.confidence || 0) * 100);
            const isSelected = String(c.group_account_code) === String(m.group_code);
            const confBadgeColor = cPct >= threshold ? 'bg-emerald-100 text-emerald-800 border-emerald-200' : 'bg-amber-100 text-amber-800 border-amber-200';
            const roFinalized = isRunFinalized();

            return `
                <div ${roFinalized ? '' : `onclick="approveMappingItem('${escapeHtml(entityCode)}', '${escapeHtml(localCode)}', '${escapeHtml(c.group_account_code)}', '${escapeHtml(c.level_0_account || c.group_account_name)}', 'Auditor selected candidate option ${i + 1}'); document.getElementById('step2-candidate-popover').classList.add('hidden');"`}
                    class="py-1 px-2 rounded border transition select-none flex items-center justify-between gap-1.5 ${roFinalized ? 'cursor-default' : 'cursor-pointer'} ${isSelected
                    ? 'bg-blue-50/80 border-kpmg-blue/50 shadow-2xs'
                    : (roFinalized ? 'bg-white border-slate-200' : 'bg-white border-slate-200 hover:bg-slate-50 hover:border-slate-300')
                }">
                    <div class="flex items-center space-x-1.5 truncate min-w-0">
                        <span class="text-[9px] font-bold uppercase tracking-wider text-slate-400 shrink-0">Opt ${i + 1}</span>
                        <span class="font-mono font-bold text-slate-800 text-[11px] shrink-0">${escapeHtml(c.group_account_code)}</span>
                        <span class="font-medium text-slate-800 text-[11px] truncate" title="${escapeHtml(c.level_0_account || c.group_account_name)}">${escapeHtml(c.level_0_account || c.group_account_name)}</span>
                        ${isSelected ? '<span class="text-[9px] font-bold text-kpmg-blue px-1 py-0.1 bg-blue-100 rounded shrink-0">Current</span>' : ''}
                    </div>
                    <span class="font-mono font-bold text-[10px] px-1.5 py-0.2 rounded border shrink-0 ${confBadgeColor}">
                        ${cPct}%
                    </span>
                </div>
            `;
        }).join("");
    }

    popover.innerHTML = `
        <div class="px-2.5 py-2 bg-slate-50/90 border-b border-slate-200 flex items-center justify-between">
            <div class="truncate pr-2">
                <div class="flex items-center space-x-1.5 mb-0.5">
                    ${methodBadgeHtml}
                    <span class="text-[9px] font-bold uppercase tracking-wider text-slate-400">Provenance</span>
                </div>
                <div class="font-bold text-xs text-kpmg-navy truncate">${escapeHtml(m.local_code)} - ${escapeHtml(m.local_description)}</div>
            </div>
            <button onclick="document.getElementById('step2-candidate-popover').classList.add('hidden')" class="text-slate-400 hover:text-slate-600 p-0.5 cursor-pointer">
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
        </div>
        <div class="p-2">
            ${methodExplainHtml}
            <div class="text-[9px] font-bold uppercase tracking-wider text-slate-400 mb-1">
                ${(candidates.length > 0) ? 'Ranked AI Candidates' : 'Assigned Mapping'}
            </div>
            <div class="space-y-1">
                ${optionsHtml}
            </div>
            <div class="flex items-center justify-between text-[9px] text-slate-400 mt-1.5 pt-1 border-t border-slate-100">
                <span>${isRunFinalized() ? 'Read-only finalized view' : 'Click any candidate to select'}</span>
                <span class="font-mono">Threshold: ${threshold}%</span>
            </div>
        </div>
    `;

    // Position popover directly adjacent to the (i) icon: align its top closely with the row
    popover.classList.remove("hidden");
    const popWidth = Math.min(360, window.innerWidth - 20);
    const popHeight = popover.offsetHeight || 190;

    // Horizontal placement: immediately to the left of the (i) button (or right if near left edge)
    let left = rect.left - popWidth - 10;
    if (left < 10) {
        left = rect.right + 10;
    }

    // Vertical placement: top aligned with the button row, clamped within viewport
    let top = rect.top - 8;
    if (top + popHeight > window.innerHeight - 10) {
        top = Math.max(10, window.innerHeight - popHeight - 10);
    }
    if (top < 10) top = 10;

    popover.style.top = `${Math.round(top)}px`;
    popover.style.left = `${Math.round(left)}px`;
}

// Global Level 0 Floating Dropdown Popover
function openL0Dropdown(event, entityCode, localCode) {
    event.stopPropagation();
    if (isRunFinalized()) return;
    const btn = event.currentTarget;
    const rect = btn.getBoundingClientRect();

    let popover = document.getElementById("step2-l0-popover");
    if (!popover) {
        popover = document.createElement("div");
        popover.id = "step2-l0-popover";
        popover.className = "fixed z-50 bg-white border border-slate-200 rounded-lg shadow-xl w-80 max-w-[90vw] overflow-hidden text-xs transition-all";
        document.body.appendChild(popover);

        // Global click listener to close popover
        document.addEventListener("click", (e) => {
            const p = document.getElementById("step2-l0-popover");
            if (p && !p.classList.contains("hidden") && !p.contains(e.target)) {
                p.classList.add("hidden");
                currentL0PopoverTarget = null;
            }
        });
    }

    currentL0PopoverTarget = { entityCode, localCode };

    // Position popover right below button, adjusting if near right edge
    const top = rect.bottom + 4;
    const left = Math.min(rect.left, window.innerWidth - 330);
    popover.style.top = `${top}px`;
    popover.style.left = `${Math.max(10, left)}px`;

    renderL0PopoverContent('', entityCode, localCode);
    popover.classList.remove("hidden");

    setTimeout(() => {
        const inp = document.getElementById("l0-popover-search-input");
        if (inp) inp.focus();
    }, 50);
}

function renderL0PopoverContent(query, entityCode, localCode) {
    const popover = document.getElementById("step2-l0-popover");
    if (!popover) return;

    // Get all available L0 choices from pipelineData or fallback
    let choices = (pipelineData && pipelineData.level_0_choices) ? pipelineData.level_0_choices : [];
    if (!choices || choices.length === 0) {
        // Fallback: extract from mapping decisions
        const mapSet = new Map();
        (pipelineData.mapping_decisions || []).forEach(m => {
            if (m.group_code && m.group_code !== '999999') {
                mapSet.set(m.group_code, {
                    account_code: m.group_code,
                    account_name: m.group_description || m.group_code,
                    level_0_account: m.level_0_name || m.group_description || m.group_code
                });
            }
        });
        choices = Array.from(mapSet.values());
    }

    const q = (query || '').trim().toLowerCase();
    const filtered = q
        ? choices.filter(c =>
            (c.account_code && c.account_code.toLowerCase().includes(q)) ||
            (c.account_name && c.account_name.toLowerCase().includes(q)) ||
            (c.level_0_account && c.level_0_account.toLowerCase().includes(q))
        )
        : choices;

    popover.innerHTML = `
        <div class="p-2 border-b border-slate-100 bg-slate-50">
            <div class="relative">
                <svg class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                </svg>
                <input type="text" id="l0-popover-search-input" value="${escapeHtml(query)}"
                    placeholder="Search by code or description..."
                    oninput="renderL0PopoverContent(this.value, '${escapeHtml(entityCode)}', '${escapeHtml(localCode)}')"
                    class="w-full h-7 pl-8 pr-2 text-xs bg-white border border-slate-200 rounded focus:outline-none focus:ring-1 focus:ring-kpmg-blue font-mono">
            </div>
        </div>
        <div class="max-h-56 overflow-y-auto p-1 space-y-0.5">
            ${filtered.length > 0
            ? filtered.map(c => `
                    <div onclick="selectL0Option('${escapeHtml(c.account_code)}', '${escapeHtml(c.level_0_account || c.account_name)}')"
                        class="px-2.5 py-1.5 rounded hover:bg-kpmg-blue hover:text-white cursor-pointer transition flex items-center justify-between group">
                        <div class="flex items-center space-x-2 truncate">
                            <span class="font-mono font-bold text-slate-700 group-hover:text-white">${escapeHtml(c.account_code)}</span>
                            <span class="truncate text-slate-800 group-hover:text-white">${escapeHtml(c.level_0_account || c.account_name)}</span>
                        </div>
                    </div>
                `).join("")
            : `<div class="p-4 text-center text-slate-400 text-xs">No Level 0 accounts found matching "${escapeHtml(query)}".</div>`
        }
        </div>
    `;
}

async function selectL0Option(groupCode, l0Name) {
    if (!currentL0PopoverTarget) return;
    const { entityCode, localCode } = currentL0PopoverTarget;

    const popover = document.getElementById("step2-l0-popover");
    if (popover) popover.classList.add("hidden");

    await approveMappingItem(entityCode, localCode, groupCode, l0Name, "Auditor selected Level 0 account");
    currentL0PopoverTarget = null;
}

// STEP 3: FX TRANSLATION (Dynamic Entity Tabs & 5-Category Presentation)
let activeStep3Entity = null;
let step3AccountSearchQuery = '';

function switchStep3EntityTab(entityCode) {
    activeStep3Entity = entityCode;
    const container = document.getElementById("step-content");
    if (container) renderStep3(container);
}

function handleStep3AccountSearch(query) {
    step3AccountSearchQuery = (query || '').trim().toLowerCase();
    const tbody = document.getElementById("step3-table-tbody");
    if (!tbody) return;
    renderStep3TableRows(tbody);
}

function getStep3EntityTabs() {
    const perimeter = (appStatus && appStatus.perimeter_entities && appStatus.perimeter_entities.length > 0)
        ? appStatus.perimeter_entities
        : ((pipelineData && pipelineData.perimeter_entities) ? pipelineData.perimeter_entities : []);

    const transTbs = (pipelineData && pipelineData.translated_tbs) ? pipelineData.translated_tbs : [];
    const transMap = new Map();
    transTbs.forEach(tb => {
        if (tb.entity_code) transMap.set(tb.entity_code.toUpperCase(), tb);
    });

    const rawTbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const rawTbMap = new Map();
    rawTbs.forEach(tb => {
        if (tb.entity_code) rawTbMap.set(tb.entity_code.toUpperCase(), tb);
    });

    const tabs = [];
    const seen = new Set();

    if (perimeter.length > 0) {
        // 1. Parent entity first
        const parent = perimeter.find(p => p.is_parent) || perimeter[0];
        if (parent) {
            const code = parent.entity_code.toUpperCase();
            seen.add(code);
            const tr = transMap.get(code);
            const raw = rawTbMap.get(code);
            tabs.push({
                entity_code: parent.entity_code,
                entity_name: parent.entity_name || (raw && raw.entity_name) || parent.entity_code,
                currency: parent.currency || parent.input_currency || (tr && tr.currency) || (raw && raw.currency) || (appStatus && appStatus.reporting_currency) || 'INR',
                is_parent: true
            });
        }
        // 2. Each subsidiary in order
        perimeter.forEach(p => {
            const code = p.entity_code.toUpperCase();
            if (!seen.has(code)) {
                seen.add(code);
                const tr = transMap.get(code);
                const raw = rawTbMap.get(code);
                tabs.push({
                    entity_code: p.entity_code,
                    entity_name: p.entity_name || (raw && raw.entity_name) || p.entity_code,
                    currency: p.currency || p.input_currency || (tr && tr.currency) || (raw && raw.currency) || '—',
                    is_parent: false
                });
            }
        });
    } else if (transTbs.length > 0) {
        transTbs.forEach((tb, idx) => {
            const code = tb.entity_code.toUpperCase();
            if (!seen.has(code)) {
                seen.add(code);
                tabs.push({
                    entity_code: tb.entity_code,
                    entity_name: tb.entity_name || tb.entity_code,
                    currency: tb.currency || '—',
                    is_parent: idx === 0
                });
            }
        });
    }

    return tabs;
}

function getCategoryBadge(cat) {
    const c = String(cat || 'Asset').trim();
    switch (c) {
        case 'Asset':
            return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-blue-100 text-blue-800 border border-blue-200">Asset</span>`;
        case 'Liability':
            return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-purple-100 text-purple-800 border border-purple-200">Liability</span>`;
        case 'Equity':
            return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-100 text-amber-900 border border-amber-300">Equity</span>`;
        case 'Income':
            return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-100 text-emerald-800 border border-emerald-200">Income</span>`;
        case 'Expense':
            return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-rose-100 text-rose-800 border border-rose-200">Expense</span>`;
        default:
            return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-700 border border-slate-200">${escapeHtml(c)}</span>`;
    }
}

function renderStep3TableRows(tbody) {
    if (!tbody) return;
    const trans = pipelineData.translated_tbs || [];
    const activeCode = (activeStep3Entity || (trans[0] && trans[0].entity_code) || '').trim().toUpperCase();
    const tb = trans.find(t => (t.entity_code || '').trim().toUpperCase() === activeCode);

    if (!tb || !tb.rows || tb.rows.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="7" class="p-8 text-center text-slate-400 text-xs">
                    No translated line items found for entity <strong>${escapeHtml(activeStep3Entity || 'Selected')}</strong>.
                </td>
            </tr>
        `;
        return;
    }

    let rows = tb.rows;
    if (step3AccountSearchQuery) {
        rows = rows.filter(r =>
            String(r.account_code || '').toLowerCase().includes(step3AccountSearchQuery) ||
            String(r.account_description || '').toLowerCase().includes(step3AccountSearchQuery) ||
            String(r.category || '').toLowerCase().includes(step3AccountSearchQuery)
        );
    }

    if (rows.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="7" class="p-8 text-center text-slate-400 text-xs">
                    No accounts matching "${escapeHtml(step3AccountSearchQuery)}".
                </td>
            </tr>
        `;
        return;
    }

    tbody.innerHTML = rows.map(r => {
        const catBadge = getCategoryBadge(r.category);
        const isFctr = Boolean(r.is_fctr_plug);
        const repCurr = tb.reporting_currency || (appStatus && appStatus.reporting_currency) || 'INR';
        const rowClass = isFctr
            ? 'bg-amber-50/80 font-semibold border-b border-amber-200 shadow-2xs'
            : 'hover:bg-slate-50/70 border-b border-gray-100 transition';

        return `
            <tr class="${rowClass}">
                <td class="font-mono text-xs py-2.5 px-3 ${isFctr ? 'text-amber-950 font-bold' : 'text-slate-800'}">
                    ${isFctr ? `<span class="inline-flex items-center space-x-1 px-1.5 py-0.5 rounded bg-amber-200 text-amber-900 font-bold text-[10px] mr-1.5">FCTR</span>` : ''}
                    ${escapeHtml(r.account_code)}
                </td>
                <td class="py-2.5 px-3 text-xs ${isFctr ? 'text-amber-950 font-bold' : 'text-gray-800'}">
                    ${escapeHtml(r.account_description)}
                </td>
                <td class="py-2.5 px-3 text-xs">
                    ${catBadge}
                </td>
                <td class="py-2.5 px-3 text-xs">
                    <span class="px-2 py-0.5 rounded bg-slate-100 font-mono text-[10px] font-semibold text-slate-700 border border-slate-200">
                        ${escapeHtml(r.source_currency)}
                    </span>
                </td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono font-semibold text-slate-800">
                    ${formatNum(r.source_amount)}
                </td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-800">
                    ${typeof r.rate_applied === 'number' ? r.rate_applied.toFixed(4) : escapeHtml(r.rate_applied)}
                </td>
                <td class="num-cell py-2.5 px-3 text-xs font-mono font-bold text-kpmg-navy formula-interactive"
                    onmouseenter="showFormula(event, '=${formatNum(r.source_amount)} * ${typeof r.rate_applied === 'number' ? r.rate_applied.toFixed(4) : r.rate_applied}', 'Source: TB_${tb.entity_code}')"
                    onmouseleave="hideFormula()">
                    ${formatNum(r.translated_amount)}
                </td>
            </tr>
        `;
    }).join("");
}

function renderStep3(el) {
    if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_3.view")) {
        el.innerHTML = `<div class="p-10 text-center rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-500">FX Translation viewing is restricted for your active persona.</div>`;
        return;
    }
    const tabs = getStep3EntityTabs();
    if (!activeStep3Entity && tabs.length > 0) {
        activeStep3Entity = tabs[0].entity_code;
    }

    const trans = pipelineData.translated_tbs || [];
    const activeCode = (activeStep3Entity || (tabs[0] && tabs[0].entity_code) || '').trim().toUpperCase();
    const tb = trans.find(t => (t.entity_code || '').trim().toUpperCase() === activeCode);
    const repCurr = (tb && tb.reporting_currency) || (appStatus && appStatus.reporting_currency) || 'INR';
    const srcCurr = (tb && (tb.source_currency || tb.currency)) || (tabs.find(t => t.entity_code.toUpperCase() === activeCode) || {}).currency || 'INR';
    const isIdentity = srcCurr.toUpperCase() === repCurr.toUpperCase();
    const isFinalized = isRunFinalized();

    // Unified 2-Line Entity Tabs Bar (Identical across Steps 2 & 3)
    const tabsHtml = _renderUnifiedEntityTabsHtml(tabs, activeStep3Entity || activeCode, {
        reportingCurrency: repCurr,
        showStatusDots: false,
        clickHandler: 'switchStep3EntityTab'
    });

    // Dynamic Closing / Average / Historical rates for the selected entity tab
    const closingRate = isIdentity
        ? '1.0000'
        : ((tb && tb.rows && (tb.rows.find(r => r.rate_type === 'Closing') || {}).rate_applied) || '—');
    const averageRate = isIdentity
        ? '1.0000'
        : ((tb && tb.rows && (tb.rows.find(r => r.rate_type === 'Average') || {}).rate_applied) || '—');
    const historicalRate = isIdentity
        ? '1.0000'
        : ((tb && tb.rows && (tb.rows.find(r => r.rate_type === 'Historical') || {}).rate_applied) || '—');

    el.innerHTML = `
        <div class="space-y-3 w-full">
            <!-- 1. Header Section -->
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-kpmg-border pb-3">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Foreign Currency Translation</h3>
                    <p class="text-xs text-kpmg-muted">Translates multi-currency entity balances into Parent base currency using Closing, Average, and Historical FX rates.</p>
                </div>
                <div class="flex items-center space-x-2">
                    <div class="relative w-48 sm:w-64">
                        <input type="text"
                            id="step3-search-input"
                            oninput="handleStep3AccountSearch(this.value)"
                            placeholder="Search accounts or categories..."
                            value="${escapeHtml(step3AccountSearchQuery)}"
                            class="w-full h-7 pl-8 pr-2.5 text-xs bg-slate-100 border border-slate-200 rounded placeholder:text-slate-400 focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue transition font-mono" />
                        <svg class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                        </svg>
                    </div>
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_3.manage")) ? `
                    <button id="btn-run-pipeline" onclick="triggerRunPipeline()" ${isFinalized ? 'disabled' : ''}
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Consolidate'}">
                        <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Consolidate</span>
                    </button>` : ''}
                </div>
            </div>

            <!-- 2. Unified Entity Tabs Bar & Dynamic FX Rates -->
            <div class="flex items-center justify-between border-b border-slate-200 pb-2.5 gap-3">
                <div class="flex items-center space-x-2 overflow-x-auto select-none">
                    ${tabsHtml}
                </div>
                <div class="hidden md:flex items-center space-x-2 text-[11px] font-mono text-slate-600 bg-slate-50 px-2.5 py-1 rounded border border-slate-200 shrink-0">
                    <span title="Assets &amp; Liabilities converted at Closing Rate">Closing: <strong class="text-kpmg-navy">${escapeHtml(String(closingRate))}</strong></span>
                    <span class="text-slate-300">|</span>
                    <span title="Income &amp; Expenses converted at Average Rate">Average: <strong class="text-kpmg-navy">${escapeHtml(String(averageRate))}</strong></span>
                    <span class="text-slate-300">|</span>
                    <span title="Equity converted at Historical Rate">Historical: <strong class="text-kpmg-navy">${escapeHtml(String(historicalRate))}</strong></span>
                </div>
            </div>

            <!-- 3. Ledger Table -->
            <div class="overflow-x-auto min-h-[460px] max-h-[calc(100vh-270px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                <table class="fin-table">
                    <thead class="bg-slate-100 shadow-xs">
                        <tr>
                            <th class="py-2.5 px-3 text-left">Account Code</th>
                            <th class="py-2.5 px-3 text-left">Description</th>
                            <th class="py-2.5 px-3 text-left">Category</th>
                            <th class="py-2.5 px-3 text-left">Currency</th>
                            <th class="py-2.5 px-3 num-cell">Source Amount</th>
                            <th class="py-2.5 px-3 num-cell">FX Rate Applied</th>
                            <th class="py-2.5 px-3 num-cell">
                                <div>Translated (${escapeHtml(repCurr)})</div>
                                ${getDenominationHeaderSuffix()}
                            </th>
                        </tr>
                    </thead>
                    <tbody id="step3-table-tbody" class="divide-y divide-gray-100">
                        <!-- Populated by renderStep3TableRows -->
                    </tbody>
                </table>
            </div>
        </div>
    `;

    const tbody = document.getElementById("step3-table-tbody");
    if (tbody) renderStep3TableRows(tbody);
}

async function toggleProceedDespiteExceptions(checked) {
    if (isRunFinalized()) return;
    if (!pipelineData) pipelineData = {};
    pipelineData.proceed_despite_exceptions = checked;
    try {
        const res = await fetch("/api/pipeline/eliminations/override", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ proceed_despite_exceptions: checked })
        });
        const data = await res.json();
        if (data.success) {
            showToast(
                checked ? "Override Authorized" : "Override Cleared",
                checked ? "Proceed despite exceptions enabled: consolidation will advance through Step 5." : "Exceptions will halt consolidation at Step 4.",
                checked ? "warning" : "info"
            );
        }
    } catch (e) {
        console.error("Failed to toggle eliminations override:", e);
    }
}

// STEP 4: ELIMINATIONS (IC FLAG Y/N + COUNTERPARTY TRANSLATED BASE-CURRENCY ENGINE)
let step4ActiveTab = 'PAIRS'; // 'PAIRS' | 'MATRIX'

function switchStep4Tab(tab) {
    step4ActiveTab = tab;
    const container = document.getElementById('step-content');
    if (container && activeStep === 4) renderStep4(container);
}

function downloadIcExceptionReport() {
    window.location.href = '/api/pipeline/eliminations/exception-report';
}

async function selectStep4HitlCounterparty(rowId, counterpartyRowId) {
    if (isRunFinalized()) return;
    if (!counterpartyRowId) return;
    try {
        const res = await fetch('/api/pipeline/eliminations/resolve-hitl', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ row_id: rowId, counterparty_row_id: counterpartyRowId })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            await fetchStatus();
            await loadPipelineData();
            const container = document.getElementById('step-content');
            if (container && activeStep === 4) renderStep4(container);
            showToast('Counter-Entry Updated', 'Intercompany pair updated and re-evaluated.', 'success');
        } else {
            showToast('Update Failed', data.detail || 'Could not update intercompany pairing.', 'error');
        }
    } catch (e) {
        showToast('Network Error', 'Failed to save intercompany selection: ' + e, 'error');
    }
}

function _formatStep4StatusBadge(status) {
    if (status === 'MATCHED') {
        return { label: 'Matched', cls: 'bg-emerald-100 text-emerald-800', textCls: '!text-emerald-600' };
    }
    if (status === 'TOLERANCE_MATCH' || status === 'TOLERANCE_WARNING') {
        return { label: 'Tolerance Match', cls: 'bg-amber-100 text-amber-800', textCls: '!text-amber-600' };
    }
    return { label: 'Exception', cls: 'bg-rose-100 text-rose-800', textCls: '!text-rose-600' };
}

function renderStep4(el) {
    if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_4.view")) {
        el.innerHTML = `<div class="p-10 text-center rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-500">Intercompany Eliminations viewing is restricted for your active persona.</div>`;
        return;
    }
    const elim = pipelineData.eliminations;
    if (!elim || !elim.pairs) {
        el.innerHTML = `<div class="p-8 text-center text-kpmg-muted">Run consolidation to view intercompany eliminations.</div>`;
        return;
    }

    const repCurr = elim.reporting_currency || (appStatus && appStatus.reporting_currency) || 'INR';
    const isProceedChecked = !!(pipelineData && pipelineData.proceed_despite_exceptions);
    const pairs = elim.pairs || [];

    // 1. Grouped Two-Row IC Pairs HTML (matching reference photo rows 35-36)
    let pairsHtml = '';
    if (pairs.length === 0) {
        pairsHtml = `
            <tr>
                <td colspan="10" class="p-10 text-center text-slate-500 text-xs">
                    No transactions flagged with <strong>IC Flag = Y</strong> across the ingested Trial Balances. Zero intercompany eliminations required.
                </td>
            </tr>
        `;
    } else {
        pairsHtml = pairs.map((p, idx) => {
            const netVar = (p.net_variance !== undefined && p.net_variance !== null)
                ? Number(p.net_variance)
                : ((Number(p.entity_amount) || 0) + (Number(p.counterparty_amount) || 0));
            const status = p.status || (Math.abs(netVar) < 0.01 ? 'MATCHED' : 'EXCEPTION');
            const st = _formatStep4StatusBadge(status);
            const groupId = p.ic_group_id || `IC Group ${idx + 1}`;
            const rowBg = idx % 2 === 0 ? 'bg-white' : 'bg-slate-50/40';

            let row2MiddleHtml = '';
            let row2AmtHtml = '';
            if (p.needs_hitl) {
                const opts = (p.candidates || []).map(c => {
                    const cLabel = `${c.local_account_code || c.account_code} - ${c.account_description} (${formatNum(c.amount)} ${repCurr})`;
                    return `<option value="${escapeHtml(c.row_id)}">${escapeHtml(cLabel)}</option>`;
                }).join('');
                row2MiddleHtml = `
                    <td class="py-2 px-2.5 text-xs font-semibold text-kpmg-blue">${escapeHtml(p.counterparty_code)}</td>
                    <td class="py-2 px-2.5 text-xs text-amber-700 font-semibold">HITL</td>
                    <td colspan="4" class="py-1.5 px-2.5 text-xs">
                        <select onchange="selectStep4HitlCounterparty('${escapeHtml(p.row_id)}', this.value)" ${(isRunFinalized() || (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_4.override"))) ? 'disabled' : ''}
                            class="w-full h-7 px-2 rounded border border-amber-300 bg-amber-50/70 text-xs font-medium text-slate-800 focus:ring-1 focus:ring-kpmg-blue cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed">
                            <option value="">-- Select Counter-Entry in ${escapeHtml(p.counterparty_code)} --</option>
                            ${opts}
                            <option value="__UNMATCHED__">No Counter-Entry (Mark as Exception)</option>
                        </select>
                    </td>
                `;
                row2AmtHtml = `<td class="num-cell py-2 px-2.5 text-xs font-mono text-slate-400">—</td>`;
            } else if (p.has_counter_entry) {
                row2MiddleHtml = `
                    <td class="py-2 px-2.5 text-xs font-semibold text-kpmg-blue">${escapeHtml(p.counterparty_code)}</td>
                    <td class="py-2 px-2.5 text-xs text-slate-600">${escapeHtml(p.counterparty_account_type || 'Liability')}</td>
                    <td class="py-2 px-2.5 text-xs font-mono text-slate-700">${escapeHtml(p.counterparty_local_account_code || p.counterparty_account_code || '')}</td>
                    <td class="py-2 px-2.5 text-xs text-slate-700">${escapeHtml(p.counterparty_account_description || '')}</td>
                    <td class="py-2 px-2.5 text-xs text-center font-mono font-semibold text-kpmg-navy">Y</td>
                    <td class="py-2 px-2.5 text-xs font-semibold text-kpmg-navy">${escapeHtml(p.entity_code)}</td>
                `;
                row2AmtHtml = `<td class="num-cell py-2 px-2.5 text-xs font-mono">${formatNum(p.counterparty_amount)}</td>`;
            } else {
                row2MiddleHtml = `
                    <td class="py-2 px-2.5 text-xs font-semibold text-rose-700">${escapeHtml(p.counterparty_code)}</td>
                    <td class="py-2 px-2.5 text-xs text-slate-400">—</td>
                    <td colspan="4" class="py-2 px-2.5 text-xs text-rose-700 italic">
                        ${escapeHtml(p.reasoning || `No reciprocal IC='Y' counter-entry found in ${p.counterparty_code}`)}
                    </td>
                `;
                row2AmtHtml = `<td class="num-cell py-2 px-2.5 text-xs font-mono text-rose-600">${formatNum(0)}</td>`;
            }

            return `
                <tr class="${rowBg} border-b border-slate-100 hover:bg-blue-50/30 transition">
                    <td class="py-2 px-2.5 text-xs font-bold text-kpmg-navy">${escapeHtml(p.entity_code)}</td>
                    <td class="py-2 px-2.5 text-xs text-slate-600">${escapeHtml(p.entity_account_type || 'Asset')}</td>
                    <td class="py-2 px-2.5 text-xs font-mono text-slate-700">${escapeHtml(p.local_account_code || p.account_code)}</td>
                    <td class="py-2 px-2.5 text-xs text-slate-800">${escapeHtml(p.account_description)}</td>
                    <td class="py-2 px-2.5 text-xs text-center font-mono font-semibold text-kpmg-navy">Y</td>
                    <td class="py-2 px-2.5 text-xs font-semibold text-kpmg-blue">${escapeHtml(p.counterparty_code)}</td>
                    <td class="num-cell py-2 px-2.5 text-xs font-mono font-semibold">${formatNum(p.entity_amount)}</td>
                    <td rowspan="2" class="num-cell py-2 px-2.5 text-xs font-mono font-bold align-middle border-l border-b-2 border-slate-200 ${st.textCls}">
                        ${formatNum(netVar)}
                    </td>
                    <td rowspan="2" class="text-center py-2 px-2.5 text-xs align-middle border-b-2 border-slate-200">
                        <span class="px-2.5 py-0.5 rounded text-[11px] font-semibold ${st.cls}">
                            ${escapeHtml(st.label)}
                        </span>
                    </td>
                    <td rowspan="2" class="py-2 px-2.5 text-xs font-mono font-semibold text-slate-600 align-middle whitespace-nowrap border-b-2 border-slate-200">
                        ${escapeHtml(groupId)}
                    </td>
                </tr>
                <tr class="${rowBg} border-b-2 border-slate-200 hover:bg-blue-50/30 transition">
                    ${row2MiddleHtml}
                    ${row2AmtHtml}
                </tr>
            `;
        }).join('');
    }

    // 2. Live Lower-Triangle Exception Matrix View (matching downloadable Excel format)
    const perimeter = (appStatus && appStatus.perimeter_entities) ? appStatus.perimeter_entities : [];
    const entityCodes = perimeter.map(e => e.entity_code);
    pairs.forEach(p => {
        if (p.entity_code && !entityCodes.includes(p.entity_code)) entityCodes.push(p.entity_code);
        if (p.counterparty_code && p.counterparty_code !== 'UNSPECIFIED' && !entityCodes.includes(p.counterparty_code)) entityCodes.push(p.counterparty_code);
    });
    const entIdx = new Map(entityCodes.map((c, i) => [c, i]));
    const matrixGrouped = new Map();
    pairs.forEach(p => {
        const ia = entIdx.has(p.entity_code) ? entIdx.get(p.entity_code) : -1;
        const ib = entIdx.has(p.counterparty_code) ? entIdx.get(p.counterparty_code) : -1;
        let rowEnt = p.entity_code;
        let colCp = entIdx.has(p.counterparty_code) ? p.counterparty_code : null;
        let accCode = p.local_account_code || p.account_code;
        let accDesc = p.account_description;
        if (ia >= 0 && ib >= 0 && ib > ia) {
            rowEnt = p.counterparty_code;
            colCp = p.entity_code;
            accCode = p.counterparty_local_account_code || p.counterparty_account_code || accCode;
            accDesc = p.counterparty_account_description || accDesc;
        }
        const key = `${entIdx.get(rowEnt) ?? 999}|${rowEnt}|${accCode}|${accDesc}`;
        if (!matrixGrouped.has(key)) {
            matrixGrouped.set(key, { entity_code: rowEnt, account_code: accCode, account_description: accDesc, deltas: {} });
        }
        if (colCp) {
            const entry = matrixGrouped.get(key);
            entry.deltas[colCp] = (entry.deltas[colCp] || 0) + (Number(p.net_variance) || 0);
        }
    });
    const matrixRows = matrixGrouped.size > 0
        ? Array.from(matrixGrouped.values())
        : entityCodes.map(c => ({ entity_code: c, account_code: '', account_description: '', deltas: {} }));

    const matrixHeaderCols = entityCodes.map(c => `<th class="text-center py-2 px-2.5 min-w-[110px]">${escapeHtml(c)}</th>`).join('');
    const matrixBodyRows = matrixRows.map(mr => {
        const rIdx = entIdx.get(mr.entity_code) ?? 0;
        const cells = entityCodes.map((cpCode, j) => {
            if (j >= rIdx) {
                return `<td class="py-2 px-2.5 bg-slate-500/80 border border-slate-300"></td>`;
            }
            const d = mr.deltas[cpCode];
            if (d === undefined || d === null) {
                return `<td class="py-2 px-2.5 bg-white border border-slate-200"></td>`;
            }
            const valCls = Math.abs(d) >= 0.01 ? '!text-rose-700 font-bold' : '!text-emerald-700';
            const valStyle = Math.abs(d) >= 0.01 ? 'color: #C00000 !important;' : 'color: #047857 !important;';
            return `<td class="num-cell py-2 px-2.5 bg-white border border-slate-200 font-mono text-xs ${valCls}" style="${valStyle}">${formatNum(d)}</td>`;
        }).join('');
        return `
            <tr class="border-b border-slate-200">
                <td class="py-2 px-2.5 font-mono text-xs text-slate-700">${escapeHtml(mr.account_code)}</td>
                <td class="py-2 px-2.5 text-xs text-slate-700">${escapeHtml(mr.account_description)}</td>
                <td class="py-2 px-2.5 text-xs font-bold text-kpmg-navy border-r border-slate-300">${escapeHtml(mr.entity_code)}</td>
                ${cells}
            </tr>
        `;
    }).join('');

    const isFinalized = isRunFinalized();
    el.innerHTML = `
        <div class="space-y-3 w-full">
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-kpmg-border pb-3">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Intercompany Elimination (Translated Numbers — ${escapeHtml(repCurr)})</h3>
                    <p class="text-xs text-kpmg-muted">Matched from TB <strong>IC Flag (Y/N)</strong> &amp; <strong>Counterparty</strong> in parent base currency (${escapeHtml(repCurr)}). Tolerance: ₹${formatNum(appStatus.ic_absolute_tolerance || 10000)} / ${((appStatus.ic_percent_tolerance || 0.01) * 100).toFixed(1)}%.</p>
                </div>
                <div class="flex items-center flex-wrap gap-2.5 text-xs">
                    <div class="inline-flex p-0.5 bg-slate-100 rounded-md border border-slate-200">
                        <button type="button" onclick="switchStep4Tab('PAIRS')"
                            class="px-2.5 py-1 rounded text-[11px] font-semibold transition cursor-pointer ${step4ActiveTab === 'PAIRS' ? 'bg-kpmg-navy text-white shadow-2xs' : 'text-slate-600 hover:text-slate-900'}">
                            IC Group Pairs (${pairs.length})
                        </button>
                        <button type="button" onclick="switchStep4Tab('MATRIX')"
                            class="px-2.5 py-1 rounded text-[11px] font-semibold transition cursor-pointer ${step4ActiveTab === 'MATRIX' ? 'bg-kpmg-navy text-white shadow-2xs' : 'text-slate-600 hover:text-slate-900'}">
                            Exception Matrix
                        </button>
                    </div>
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_4.override")) ? `
                    <label class="flex items-center space-x-1.5 select-none text-xs ${isFinalized ? 'opacity-50 cursor-not-allowed text-slate-400' : 'cursor-pointer text-slate-600 hover:text-slate-900'} transition">
                        <input type="checkbox" id="chk-proceed-despite-exceptions" 
                            onchange="toggleProceedDespiteExceptions(this.checked)"
                            ${isProceedChecked ? 'checked' : ''}
                            ${isFinalized ? 'disabled' : ''}
                            class="w-3.5 h-3.5 text-kpmg-blue rounded border-slate-300 focus:ring-kpmg-blue/30 cursor-pointer disabled:cursor-not-allowed">
                        <span class="font-medium text-[11px]">Proceed despite exceptions</span>
                    </label>` : ''}
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_4.export")) ? `
                    <button type="button" id="btn-download-ic-exception-report" onclick="downloadIcExceptionReport()"
                        class="h-7 px-3 rounded border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 hover:text-kpmg-blue hover:border-kpmg-blue text-[11px] font-semibold transition flex items-center space-x-1.5 btn-tactile cursor-pointer"
                        title="Download Intercompany Elimination Exception Report (.xlsx)">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                        </svg>
                        <span>IC Exception Report</span>
                    </button>` : ''}
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_4.override") || window.hasPerm("pipeline.step_1.consolidate")) ? `
                    <button id="btn-run-pipeline" onclick="triggerRunPipeline()" ${isFinalized ? 'disabled' : ''}
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Consolidate'}">
                        <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Consolidate</span>
                    </button>` : ''}
                </div>
            </div>
            <div class="overflow-x-auto min-h-[460px] max-h-[calc(100vh-280px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                ${step4ActiveTab === 'PAIRS' ? `
                <table class="fin-table">
                    <thead class="bg-slate-100 shadow-xs">
                        <tr>
                            <th>Entity</th>
                            <th>Account Type</th>
                            <th>Account Code</th>
                            <th>Description</th>
                            <th class="text-center">IC Flag</th>
                            <th>Counterparty</th>
                            <th class="num-cell">
                                <div>Amount (${escapeHtml(repCurr)})</div>
                                ${getDenominationHeaderSuffix()}
                            </th>
                            <th class="num-cell">
                                <div>Delta</div>
                                ${getDenominationHeaderSuffix()}
                            </th>
                            <th class="text-center">Status</th>
                            <th>Group</th>
                        </tr>
                    </thead>
                    <tbody>${pairsHtml}</tbody>
                </table>
                ` : `
                <table class="fin-table">
                    <thead class="bg-slate-100 shadow-xs">
                        <tr>
                            <th class="py-2 px-2.5">Account codes</th>
                            <th class="py-2 px-2.5">Account Description</th>
                            <th class="py-2 px-2.5 border-r border-slate-300">Counter Party / Entity</th>
                            ${matrixHeaderCols}
                        </tr>
                    </thead>
                    <tbody>${matrixBodyRows}</tbody>
                </table>
                `}
            </div>
        </div>
    `;
}

// ============================================================================
// STEP 5: GOODWILL ON CONSOLIDATION (IND AS 103 / IFRS 3)
// ============================================================================

let goodwillScheduleData = null;
let currentGoodwillL0Target = null;
let goodwillDebounceTimer = null;

async function fetchGoodwillScheduleData() {
    try {
        const res = await fetch("/api/pipeline/goodwill");
        const data = await res.json();
        if (data.success && data.schedule) {
            goodwillScheduleData = data;
            return data;
        }
    } catch (e) {
        console.error("Failed to fetch goodwill schedule:", e);
    }
    return null;
}

async function renderStep5(el) {
    if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_5.view")) {
        el.innerHTML = `<div class="p-10 text-center rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-500">Goodwill &amp; Acquisition Accounting viewing is restricted for your active persona.</div>`;
        return;
    }
    if (!goodwillScheduleData) {
        el.innerHTML = `
            <div class="p-12 text-center bg-white rounded border border-kpmg-border shadow-xs">
                <svg class="w-8 h-8 text-kpmg-blue animate-spin mx-auto mb-3" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path>
                </svg>
                <div class="text-xs font-semibold text-kpmg-navy">Loading Goodwill & Acquisition Schedule...</div>
            </div>
        `;
        await fetchGoodwillScheduleData();
    }

    if (!goodwillScheduleData || !goodwillScheduleData.schedule) {
        el.innerHTML = `
            <div class="p-12 text-center bg-white rounded border border-kpmg-border">
                <h4 class="font-bold text-sm text-kpmg-navy mb-1">Goodwill Schedule Unavailable</h4>
                <p class="text-xs text-kpmg-muted max-w-md mx-auto mb-4">Please ensure Steps 1 to 4 are completed first.</p>
                <button onclick="switchStep(4)" class="h-8 px-4 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition cursor-pointer">
                    Back to Step 4 Eliminations
                </button>
            </div>
        `;
        return;
    }

    const sched = goodwillScheduleData.schedule;
    const parentTbAccounts = goodwillScheduleData.parent_tb_accounts || [];
    const entities = sched.entities || [];
    if (!sched.adjustments || sched.adjustments.length === 0) {
        sched.adjustments = [{ id: "adj-1", name: "Fair Value & PPA Adjustments", remarks: "", amounts_by_entity: {} }];
    }
    const adjs = sched.adjustments;
    const dataByEnt = sched.data_by_entity || {};

    // Build header columns: Particulars | Parent Company | Sub 1 | Sub 2 ... | Remarks
    let entHeaders = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        const isParent = d.is_parent || (ent === sched.parent_entity_code);
        const displayName = d.entity_name || ent;
        const repCurr = (sched.reporting_currency || (appStatus && appStatus.reporting_currency) || 'INR').trim().toUpperCase();
        const entCurr = (d.currency || repCurr).trim().toUpperCase();
        const isDiffCurr = (entCurr !== repCurr);
        const currDisplay = isDiffCurr ? `${escapeHtml(entCurr)} &rarr; ${escapeHtml(repCurr)}` : escapeHtml(entCurr);

        return `
            <th class="text-center px-3 py-2.5 min-w-[160px]">
                <div class="font-bold text-xs text-kpmg-navy truncate text-center" title="${escapeHtml(displayName)}">${escapeHtml(displayName)}</div>
                <div class="text-[10px] font-mono text-slate-500 font-normal flex items-center justify-center space-x-1 mt-0.5">
                    ${isParent ? '<span class="px-1.5 py-0.2 rounded bg-blue-100 text-kpmg-blue font-bold text-[9px]">PARENT</span>' : '<span class="px-1.5 py-0.2 rounded bg-slate-100 text-slate-600 font-bold text-[9px]">SUBSIDIARY</span>'}
                    <span class="text-[9px] ${isDiffCurr ? 'text-kpmg-blue font-semibold' : 'text-slate-500'}">${currDisplay}</span>
                </div>
            </th>
        `;
    }).join("");

    const isFinalized = isRunFinalized() || (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_5.edit"));
    // ROW 1: Share capital
    let shareCapCells = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        const l0Code = d.share_capital_l0_code || '';
        const l0Name = d.share_capital_l0_name || '';

        return `
            <td class="py-2 px-3 text-xs align-top border-r border-slate-100 min-w-[160px]">
                <div class="num-cell font-mono font-bold text-xs text-slate-900 pb-1 text-right" id="goodwill-sc-val-${escapeHtml(ent)}">
                    ${formatNum(d.share_capital_amount)}
                </div>
                <button type="button" ${isFinalized ? 'disabled' : ''}
                    onclick="openGoodwillL0Dropdown(event, '${escapeHtml(ent)}')"
                    class="w-full max-w-[130px] ml-auto h-6 px-2 text-left text-[11px] font-mono rounded border ${l0Code ? 'border-slate-200 bg-white hover:bg-slate-50 text-kpmg-blue font-semibold' : 'border-amber-300 bg-amber-50 text-amber-900 font-semibold'} flex items-center justify-between transition cursor-pointer shadow-2xs disabled:opacity-50 disabled:cursor-not-allowed"
                    title="${escapeHtml(isFinalized ? 'Run is finalized and locked' : (l0Code ? `${l0Code} - ${l0Name}` : 'Select Group Level 0 Code'))}">
                    <span class="truncate font-mono">${escapeHtml(l0Code || 'Select Code')}</span>
                    <svg class="w-3 h-3 text-slate-400 shrink-0 ml-1" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
                </button>
            </td>
        `;
    }).join("");

    // ROW 2: Adjustments (one row by default, dynamic add with + button)
    let adjRowsHtml = adjs.map((adj, idx) => {
        let adjCells = entities.map(ent => {
            const val = (adj.amounts_by_entity && adj.amounts_by_entity[ent] != null) ? adj.amounts_by_entity[ent] : 0.0;
            return `
                <td class="py-1.5 px-2 text-xs align-middle border-r border-slate-100 min-w-[160px]">
                    <input type="number" step="any" ${isFinalized ? 'disabled' : ''}
                        value="${val}"
                        oninput="onGoodwillAdjustmentAmountInput('${escapeHtml(adj.id)}', '${escapeHtml(ent)}', this.value)"
                        class="num-cell h-7 px-2 text-xs font-mono font-semibold text-slate-800 bg-slate-50 border border-slate-200 rounded focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue w-full text-right disabled:opacity-60 disabled:cursor-not-allowed" />
                </td>
            `;
        }).join("");

        return `
            <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition">
                <td class="py-2 px-3 text-xs align-middle w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-white shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                    <div class="flex items-center space-x-1.5">
                        ${idx === 0 ? `
                            <button type="button" onclick="addGoodwillAdjustmentRow()" ${isFinalized ? 'disabled' : ''}
                                class="w-5 h-5 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-bold inline-flex items-center justify-center transition shadow-2xs btn-tactile cursor-pointer shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                                title="${isFinalized ? 'Run is finalized and locked' : 'Add another adjustment row'}">
                                +
                            </button>
                            <span class="font-bold text-xs text-slate-900">Adjustments</span>
                        ` : `
                            <button type="button" onclick="deleteGoodwillAdjustmentRow('${escapeHtml(adj.id)}')" ${isFinalized ? 'disabled' : ''}
                                class="w-4 h-4 rounded bg-red-50 hover:bg-red-100 text-red-600 text-xs font-bold inline-flex items-center justify-center transition shadow-2xs cursor-pointer shrink-0 ml-0.5 disabled:opacity-40 disabled:cursor-not-allowed"
                                title="${isFinalized ? 'Run is finalized and locked' : 'Remove adjustment row'}">
                                ×
                            </button>
                            <span class="text-xs text-slate-700 font-medium">Adjustment ${idx + 1}</span>
                        `}
                    </div>
                </td>
                ${adjCells}
                <td class="py-1.5 px-2 text-xs align-middle min-w-[180px]">
                    <input type="text" ${isFinalized ? 'disabled' : ''}
                        value="${escapeHtml(adj.remarks || '')}"
                        oninput="onGoodwillAdjustmentRemarksChange('${escapeHtml(adj.id)}', this.value)"
                        placeholder="Remarks..."
                        class="h-7 px-2 text-xs text-slate-700 bg-slate-50 border border-slate-200 rounded focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue w-full disabled:opacity-60 disabled:cursor-not-allowed" />
                </td>
            </tr>
        `;
    }).join("");

    // ROW 3: Retained earnings and addition
    let reCells = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        const val = d.retained_earnings_amount != null ? d.retained_earnings_amount : 0.0;
        return `
            <td class="py-1.5 px-2 text-xs align-middle border-r border-slate-100 min-w-[160px]">
                <input type="number" step="any" ${isFinalized ? 'disabled' : ''}
                    value="${val}"
                    oninput="onGoodwillRetainedEarningsInput('${escapeHtml(ent)}', this.value)"
                    class="num-cell h-7 px-2 text-xs font-mono font-semibold text-slate-800 bg-slate-50 border border-slate-200 rounded focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue w-full text-right disabled:opacity-60 disabled:cursor-not-allowed" />
            </td>
        `;
    }).join("");

    // ROW 4: Net asset acquisition
    let netAssetCells = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        return `
            <td class="py-2 px-3 text-xs align-middle border-r border-slate-100 bg-slate-50/50 min-w-[160px]">
                <div class="num-cell font-mono font-bold text-xs text-kpmg-navy formula-interactive py-1 text-right"
                    id="goodwill-net-assets-${escapeHtml(ent)}"
                    data-gw-net-assets="${escapeHtml(ent)}"
                    onmouseenter="showFormula(event, '=${formatNum(d.share_capital_amount)} + Adjustments + ${formatNum(d.retained_earnings_amount)}', 'Net Assets at Acquisition Date')"
                    onmouseleave="hideFormula()">
                    ${formatNum(d.net_assets_at_acquisition)}
                </div>
            </td>
        `;
    }).join("");

    // ROW 5: Investment by company
    let investCells = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        const isParent = d.is_parent || (ent === sched.parent_entity_code);
        const invAmt = d.investment_amount != null ? d.investment_amount : 0.0;
        const hitlActive = !isParent && d.needs_hitl;

        if (isParent) {
            return `
                <td class="py-2 px-3 text-xs align-top border-r border-slate-100 min-w-[160px]">
                    <div class="num-cell font-mono font-bold text-xs text-slate-400 py-1 text-right">0.00</div>
                    <div class="text-[11px] text-slate-400 font-mono italic text-center py-0.5">—</div>
                </td>
            `;
        }

        return `
            <td class="py-2 px-2 text-xs align-top border-r border-slate-100 min-w-[160px] ${hitlActive ? 'bg-amber-50/40' : ''}">
                <div class="space-y-1">
                    <input type="number" step="any" ${isFinalized ? 'disabled' : ''}
                        value="${invAmt}"
                        oninput="onGoodwillInvestmentInput('${escapeHtml(ent)}', this.value)"
                        class="num-cell h-7 px-2 text-xs font-mono font-semibold text-slate-800 bg-slate-50 border ${hitlActive ? 'border-amber-400 bg-amber-50/90 text-amber-950 focus:ring-amber-400' : 'border-slate-200 focus:ring-kpmg-blue'} rounded focus:bg-white focus:outline-none focus:ring-1 w-full text-right disabled:opacity-60 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : (hitlActive ? 'Low confidence / unmapped: please verify or adjust amount' : 'Investment by Parent')}" />

                    <button type="button" ${isFinalized ? 'disabled' : ''}
                        onclick="openGoodwillInvestDropdown(event, '${escapeHtml(ent)}')"
                        class="w-full max-w-[130px] ml-auto h-6 px-2 text-left text-[11px] font-mono rounded border ${d.investment_account_code ? 'border-slate-200 bg-white hover:bg-slate-50 text-kpmg-blue font-semibold' : 'border-amber-300 bg-amber-50 text-amber-900 font-semibold'} flex items-center justify-between transition cursor-pointer shadow-2xs disabled:opacity-50 disabled:cursor-not-allowed"
                        title="${escapeHtml(isFinalized ? 'Run is finalized and locked' : (d.investment_account_code ? `${d.investment_account_code} - ${d.investment_account_name || ''}` : 'Select Parent TB Account'))}">
                        <span class="truncate font-mono">${escapeHtml(d.investment_account_code || 'Select Code')}</span>
                        <svg class="w-3 h-3 text-slate-400 shrink-0 ml-1" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
                    </button>
                </div>
            </td>
        `;
    }).join("");

    // ROW 6: Goodwill
    let goodwillCells = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        const isGoodwill = (d.goodwill_amount || 0) > 0.001;
        return `
            <td class="py-2.5 px-3 text-xs align-middle border-r border-slate-100 min-w-[160px] ${isGoodwill ? 'bg-emerald-50/60' : ''}">
                <div class="num-cell font-mono font-bold text-xs ${isGoodwill ? 'text-emerald-700' : 'text-slate-400'} formula-interactive text-right"
                    id="goodwill-gw-val-${escapeHtml(ent)}"
                    data-gw-val="${escapeHtml(ent)}"
                    onmouseenter="showFormula(event, '=MAX(0, ${formatNum(d.investment_amount)} - ${formatNum(d.net_assets_at_acquisition)})', 'Goodwill on Acquisition')"
                    onmouseleave="hideFormula()">
                    ${formatNum(d.goodwill_amount || 0.0)}
                </div>
            </td>
        `;
    }).join("");

    // ROW 7: Reserves
    let reserveCells = entities.map(ent => {
        const d = dataByEnt[ent] || {};
        const isReserve = (d.capital_reserve_amount || 0) > 0.001;
        return `
            <td class="py-2.5 px-3 text-xs align-middle border-r border-slate-100 min-w-[160px] ${isReserve ? 'bg-amber-50/60' : ''}">
                <div class="num-cell font-mono font-bold text-xs ${isReserve ? 'text-amber-800' : 'text-slate-400'} formula-interactive text-right"
                    id="goodwill-cr-val-${escapeHtml(ent)}"
                    data-gw-cr="${escapeHtml(ent)}"
                    onmouseenter="showFormula(event, '=MAX(0, ${formatNum(d.net_assets_at_acquisition)} - ${formatNum(d.investment_amount)})', 'Capital Reserve (Bargain Purchase Gain)')"
                    onmouseleave="hideFormula()">
                    ${formatNum(d.capital_reserve_amount || 0.0)}
                </div>
            </td>
        `;
    }).join("");

    el.innerHTML = `
        <div class="space-y-3 w-full">
            <!-- 1. Header Section -->
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-kpmg-border pb-3">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Goodwill & Acquisition Accounting Matrix</h3>
                    <p class="text-xs text-kpmg-muted">Ind AS 103 / IFRS 3: Computes Goodwill and Capital Reserve by comparing Purchase Consideration (Investment) against Net Assets at Acquisition.</p>
                </div>
                <div class="flex items-center space-x-1.5">
                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_5.edit")) ? `
                    <!-- 1. Save Action Button (Floppy disk icon ghost button, matching Ingestion toolbar) -->
                    <button id="btn-goodwill-save" onclick="saveGoodwillScheduleManual()" ${isFinalized ? 'disabled' : ''}
                        class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Save Changes'}">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                            <path stroke-linecap="round" stroke-linejoin="round" d="M19 21H5a2 2 0 01-2-2V5a2 2 0 012-2h11l5 5v11a2 2 0 01-2 2z" />
                            <polyline stroke-linecap="round" stroke-linejoin="round" points="17 21 17 13 7 13 7 21" />
                            <polyline stroke-linecap="round" stroke-linejoin="round" points="7 3 7 8 15 8" />
                        </svg>
                    </button>` : ''}

                    ${(typeof window.hasPerm !== "function" || window.hasPerm("pipeline.step_5.confirm")) ? `
                    <!-- 2. Consolidate Primary Action Button (identical to Ingestion tab) -->
                    <button id="btn-run-pipeline" onclick="confirmGoodwillSchedule()" ${isRunFinalized() ? 'disabled' : ''}
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isRunFinalized() ? 'Run is finalized and locked' : 'Consolidate'}">
                        <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Consolidate</span>
                    </button>` : ''}
                </div>
            </div>

            <!-- 2. Master Goodwill Financial Schedule Table -->
            <div class="overflow-x-auto min-h-[460px] max-h-[calc(100vh-270px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                <table class="fin-table min-w-full">
                    <thead class="sticky top-0 bg-slate-100 z-20 shadow-xs border-b border-slate-200">
                        <tr>
                            <th class="text-left px-3 py-2.5 text-xs font-bold text-kpmg-navy w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-30 bg-slate-100 shadow-[inset_-1px_-1px_0_var(--kpmg-border)]">Particulars</th>
                            ${entHeaders}
                            <th class="text-center px-3 py-2.5 text-xs font-bold text-kpmg-navy min-w-[180px]">Remarks</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100">
                        <!-- ROW 1: Share capital -->
                        <tr class="hover:bg-slate-50/70 transition">
                            <td class="py-2.5 px-3 text-xs align-top w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-white shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                                <span class="font-bold text-xs text-slate-900">Share capital</span>
                            </td>
                            ${shareCapCells}
                            <td class="py-2 px-3 text-xs align-middle text-center text-slate-300 font-mono select-none min-w-[180px]">—</td>
                        </tr>

                        <!-- ROW 2: Adjustments -->
                        ${adjRowsHtml}

                        <!-- ROW 3: Retained earnings and addition -->
                        <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition">
                            <td class="py-2.5 px-3 text-xs align-middle w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-white shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                                <span class="font-bold text-xs text-slate-900">Retained earnings and addition</span>
                            </td>
                            ${reCells}
                            <td class="py-2 px-3 text-xs align-middle text-center text-slate-300 font-mono select-none min-w-[180px]">—</td>
                        </tr>

                        <!-- ROW 4: Net asset acquisition -->
                        <tr class="bg-blue-50/30 border-b-2 border-kpmg-border font-bold">
                            <td class="py-2.5 px-3 text-xs align-middle w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-blue-50/90 shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                                <span class="font-bold text-xs text-kpmg-navy">Net asset acquisition</span>
                            </td>
                            ${netAssetCells}
                            <td class="py-2 px-3 text-xs align-middle text-center text-slate-300 font-mono select-none min-w-[180px]">—</td>
                        </tr>

                        <!-- ROW 5: Investment by company -->
                        <tr class="hover:bg-slate-50/70 border-b border-gray-100 transition">
                            <td class="py-2.5 px-3 text-xs align-top w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-white shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                                <span class="font-bold text-xs text-slate-900">Investment by company</span>
                            </td>
                            ${investCells}
                            <td class="py-2 px-3 text-xs align-middle text-center text-slate-300 font-mono select-none min-w-[180px]">—</td>
                        </tr>

                        <!-- ROW 6: Goodwill -->
                        <tr class="hover:bg-emerald-50/30 border-b border-emerald-100 font-bold transition">
                            <td class="py-2.5 px-3 text-xs align-middle w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-emerald-50/90 shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                                <span class="font-bold text-xs text-emerald-800">Goodwill</span>
                            </td>
                            ${goodwillCells}
                            <td class="py-2 px-3 text-xs align-middle text-center text-slate-300 font-mono select-none min-w-[180px]">—</td>
                        </tr>

                        <!-- ROW 7: Reserves -->
                        <tr class="hover:bg-amber-50/30 border-b border-amber-100 font-bold transition">
                            <td class="py-2.5 px-3 text-xs align-middle w-[220px] min-w-[220px] max-w-[220px] sticky left-0 z-10 bg-amber-50/90 shadow-[inset_-1px_0_0_var(--kpmg-border)] border-r border-slate-100">
                                <span class="font-bold text-xs text-amber-900">Reserves</span>
                            </td>
                            ${reserveCells}
                            <td class="py-2 px-3 text-xs align-middle text-center text-slate-300 font-mono select-none min-w-[180px]">—</td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>
    `;
    recalcGoodwillClientSide();
}

// Global Level 0 Floating Dropdown Popover for Step 5 Goodwill
function openGoodwillL0Dropdown(event, entityCode) {
    event.stopPropagation();
    if (isRunFinalized()) return;
    const btn = event.currentTarget;
    const rect = btn.getBoundingClientRect();

    let popover = document.getElementById("step5-goodwill-l0-popover");
    if (!popover) {
        popover = document.createElement("div");
        popover.id = "step5-goodwill-l0-popover";
        popover.className = "fixed z-50 bg-white border border-slate-200 rounded-lg shadow-xl w-80 max-w-[90vw] overflow-hidden text-xs transition-all";
        document.body.appendChild(popover);

        document.addEventListener("click", (e) => {
            const p = document.getElementById("step5-goodwill-l0-popover");
            if (p && !p.classList.contains("hidden") && !p.contains(e.target)) {
                p.classList.add("hidden");
                currentGoodwillL0Target = null;
            }
        });
    }

    currentGoodwillL0Target = { entityCode };
    const top = rect.bottom + 4;
    const left = Math.min(rect.left, window.innerWidth - 330);
    popover.style.top = `${top}px`;
    popover.style.left = `${Math.max(10, left)}px`;

    renderGoodwillL0PopoverContent('', entityCode);
    popover.classList.remove("hidden");

    setTimeout(() => {
        const inp = document.getElementById("goodwill-l0-popover-search-input");
        if (inp) inp.focus();
    }, 50);
}

function renderGoodwillL0PopoverContent(query, entityCode) {
    const popover = document.getElementById("step5-goodwill-l0-popover");
    if (!popover) return;

    let choices = (pipelineData && pipelineData.level_0_choices) ? pipelineData.level_0_choices : [];
    if (!choices || choices.length === 0) {
        const mapSet = new Map();
        (pipelineData && pipelineData.mapping_decisions || []).forEach(m => {
            if (m.group_code && m.group_code !== '999999') {
                mapSet.set(m.group_code, {
                    account_code: m.group_code,
                    account_name: m.group_description || m.group_code,
                    level_0_account: m.level_0_name || m.group_description || m.group_code
                });
            }
        });
        choices = Array.from(mapSet.values());
    }

    const q = (query || '').trim().toLowerCase();
    const filtered = q
        ? choices.filter(c =>
            (c.account_code && c.account_code.toLowerCase().includes(q)) ||
            (c.account_name && c.account_name.toLowerCase().includes(q)) ||
            (c.level_0_account && c.level_0_account.toLowerCase().includes(q))
        )
        : choices;

    popover.innerHTML = `
        <div class="p-2 border-b border-slate-100 bg-slate-50 flex items-center justify-between">
            <span class="font-bold text-xs text-kpmg-navy">Select Level 0 Account</span>
            <span class="text-[10px] font-mono text-slate-500">${filtered.length} available</span>
        </div>
        <div class="p-2 border-b border-slate-100">
            <input type="text" id="goodwill-l0-popover-search-input"
                placeholder="Search code or description..."
                value="${escapeHtml(query || '')}"
                oninput="renderGoodwillL0PopoverContent(this.value, '${escapeHtml(entityCode)}')"
                class="w-full h-7 px-2 text-xs font-mono rounded bg-slate-100 border border-slate-200 focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
        </div>
        <div class="max-h-60 overflow-y-auto divide-y divide-slate-100">
            ${filtered.length === 0 ? `
                <div class="p-4 text-center text-slate-400 text-xs">No Level 0 accounts match search.</div>
            ` : filtered.map(c => `
                <button type="button"
                    onclick="selectGoodwillL0('${escapeHtml(entityCode)}', '${escapeHtml(c.account_code)}')"
                    class="w-full text-left p-2 hover:bg-blue-50/80 transition flex items-start space-x-2 cursor-pointer">
                    <span class="font-mono font-bold text-xs text-kpmg-blue shrink-0">${escapeHtml(c.account_code)}</span>
                    <span class="text-xs text-slate-800 line-clamp-1">${escapeHtml(c.level_0_account || c.account_name || c.account_code)}</span>
                </button>
            `).join("")}
        </div>
    `;
}

async function selectGoodwillL0(entityCode, l0Code) {
    const p = document.getElementById("step5-goodwill-l0-popover");
    if (p) p.classList.add("hidden");

    if (goodwillScheduleData && goodwillScheduleData.schedule) {
        const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
        if (d) {
            d.share_capital_l0_code = l0Code;
            // Compute immediate client-side Share Capital amount from translated TBs before server save completes
            const normEnt = String(entityCode || "").trim().toUpperCase();
            const normL0 = String(l0Code || "").trim();
            const tbs = (pipelineData && pipelineData.translated_tbs) || [];
            let sumSc = 0.0;
            let matched = false;
            for (const tb of tbs) {
                if (String(tb.entity_code || "").trim().toUpperCase() === normEnt) {
                    for (const row of (tb.rows || [])) {
                        if (String(row.account_code || "").trim() === normL0) {
                            sumSc += Math.abs(parseFloat(row.translated_amount) || 0.0);
                            matched = true;
                        }
                    }
                }
            }
            if (matched) {
                d.share_capital_amount = roundNum(sumSc);
                const elSc = document.getElementById(`goodwill-sc-val-${entityCode}`);
                if (elSc) elSc.textContent = formatNum(d.share_capital_amount);
            }
            recalcGoodwillClientSide();
        }
    }

    const saved = await saveGoodwillScheduleManual(true);
    if (saved) {
        renderStep5(document.getElementById("step-content"));
        showToast("Share Capital Updated", `Level 0 ${l0Code} mapped for ${entityCode}.`, "success");
    }
}

// Global Investment TB Floating Dropdown Popover for Step 5 Goodwill
let currentGoodwillInvestTarget = null;

function openGoodwillInvestDropdown(event, entityCode) {
    event.stopPropagation();
    if (isRunFinalized()) return;
    const btn = event.currentTarget;
    const rect = btn.getBoundingClientRect();

    let popover = document.getElementById("step5-goodwill-invest-popover");
    if (!popover) {
        popover = document.createElement("div");
        popover.id = "step5-goodwill-invest-popover";
        popover.className = "fixed z-50 bg-white border border-slate-200 rounded-lg shadow-xl w-80 max-w-[90vw] overflow-hidden text-xs transition-all";
        document.body.appendChild(popover);

        document.addEventListener("click", (e) => {
            const p = document.getElementById("step5-goodwill-invest-popover");
            if (p && !p.classList.contains("hidden") && !p.contains(e.target)) {
                p.classList.add("hidden");
                currentGoodwillInvestTarget = null;
            }
        });
    }

    currentGoodwillInvestTarget = { entityCode };
    const top = rect.bottom + 4;
    const left = Math.min(rect.left, window.innerWidth - 330);
    popover.style.top = `${top}px`;
    popover.style.left = `${Math.max(10, left)}px`;

    renderGoodwillInvestPopoverContent('', entityCode);
    popover.classList.remove("hidden");

    setTimeout(() => {
        const inp = document.getElementById("goodwill-invest-popover-search-input");
        if (inp) inp.focus();
    }, 50);
}

function renderGoodwillInvestPopoverContent(query, entityCode) {
    const popover = document.getElementById("step5-goodwill-invest-popover");
    if (!popover) return;

    const parentAccounts = (goodwillScheduleData && goodwillScheduleData.parent_tb_accounts) ? goodwillScheduleData.parent_tb_accounts : [];
    const q = (query || '').trim().toLowerCase();
    const filtered = q
        ? parentAccounts.filter(acc =>
            (acc.code && acc.code.toLowerCase().includes(q)) ||
            (acc.description && acc.description.toLowerCase().includes(q))
        )
        : parentAccounts;

    popover.innerHTML = `
        <div class="p-2 border-b border-slate-100 bg-slate-50 flex items-center justify-between">
            <span class="font-bold text-xs text-kpmg-navy">Select Parent TB Account</span>
            <span class="text-[10px] font-mono text-slate-500">${filtered.length} available</span>
        </div>
        <div class="p-2 border-b border-slate-100">
            <input type="text" id="goodwill-invest-popover-search-input"
                placeholder="Search account code or name..."
                value="${escapeHtml(query || '')}"
                oninput="renderGoodwillInvestPopoverContent(this.value, '${escapeHtml(entityCode)}')"
                class="w-full h-7 px-2 text-xs font-mono rounded bg-slate-100 border border-slate-200 focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
        </div>
        <div class="max-h-60 overflow-y-auto divide-y divide-slate-100">
            ${filtered.length === 0 ? `
                <div class="p-4 text-center text-slate-400 text-xs">No accounts match search.</div>
            ` : filtered.map(acc => `
                <button type="button"
                    onclick="selectGoodwillInvestAccount('${escapeHtml(entityCode)}', '${escapeHtml(acc.code)}')"
                    class="w-full text-left p-2 hover:bg-blue-50/80 transition flex items-start justify-between space-x-2 cursor-pointer">
                    <div class="min-w-0 pr-1">
                        <div class="font-mono font-bold text-xs text-kpmg-blue">${escapeHtml(acc.code)}</div>
                        <div class="text-[11px] text-slate-700 truncate">${escapeHtml(acc.description || '')}</div>
                    </div>
                    <div class="font-mono text-xs text-slate-900 font-semibold shrink-0">
                        ${formatNum(acc.amount)}
                    </div>
                </button>
            `).join("")}
        </div>
    `;
}

function selectGoodwillInvestAccount(entityCode, accountCode) {
    const popover = document.getElementById("step5-goodwill-invest-popover");
    if (popover) popover.classList.add("hidden");

    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
    const parentAccounts = goodwillScheduleData.parent_tb_accounts || [];
    const acc = parentAccounts.find(a => a.code === accountCode);

    if (d && acc) {
        d.investment_account_code = acc.code;
        d.investment_account_name = acc.description;
        d.investment_amount = acc.amount;
        d.needs_hitl = false;
    } else if (d) {
        d.investment_account_code = accountCode;
    }

    renderStep5(document.getElementById("step-content"));
    recalcGoodwillClientSide();
    saveGoodwillScheduleManual(false);
}

function recalcGoodwillClientSide() {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const sched = goodwillScheduleData.schedule;
    const adjs = sched.adjustments || [];
    const dataByEnt = sched.data_by_entity || {};

    let totalGw = 0.0;
    let totalCr = 0.0;

    (sched.entities || []).forEach(ent => {
        const d = dataByEnt[ent];
        if (!d) return;

        const isParent = Boolean(d.is_parent || ent === sched.parent_entity_code);
        const shareCap = parseFloat(d.share_capital_amount) || 0.0;
        const adjSum = adjs.reduce((acc, a) => acc + (parseFloat((a.amounts_by_entity || {})[ent]) || 0.0), 0.0);
        const retEarn = parseFloat(d.retained_earnings_amount) || 0.0;
        const netAssets = roundNum(shareCap + adjSum + retEarn);
        d.net_assets_at_acquisition = netAssets;

        if (isParent) {
            d.goodwill_amount = 0.0;
            d.capital_reserve_amount = 0.0;
        } else {
            const diff = roundNum((parseFloat(d.investment_amount) || 0.0) - netAssets);
            if (diff > 0.001) {
                d.goodwill_amount = diff;
                d.capital_reserve_amount = 0.0;
            } else if (diff < -0.001) {
                d.goodwill_amount = 0.0;
                d.capital_reserve_amount = Math.abs(diff);
            } else {
                d.goodwill_amount = 0.0;
                d.capital_reserve_amount = 0.0;
            }
            totalGw += d.goodwill_amount;
            totalCr += d.capital_reserve_amount;
        }

        const escEnt = (typeof CSS !== "undefined" && typeof CSS.escape === "function") ? CSS.escape(ent) : ent;
        const elNa = document.querySelector(`[data-gw-net-assets="${escEnt}"]`) || document.getElementById(`goodwill-net-assets-${ent}`);
        if (elNa) elNa.textContent = formatNum(d.net_assets_at_acquisition);
        const elGw = document.querySelector(`[data-gw-val="${escEnt}"]`) || document.getElementById(`goodwill-gw-val-${ent}`);
        if (elGw) {
            elGw.textContent = formatNum(d.goodwill_amount);
            if (d.goodwill_amount > 0) {
                elGw.classList.remove('text-slate-400');
                elGw.classList.add('text-emerald-700');
            } else {
                elGw.classList.remove('text-emerald-700');
                elGw.classList.add('text-slate-400');
            }
        }
        const elCr = document.querySelector(`[data-gw-cr="${escEnt}"]`) || document.getElementById(`goodwill-cr-val-${ent}`);
        if (elCr) {
            elCr.textContent = formatNum(d.capital_reserve_amount);
            if (d.capital_reserve_amount > 0) {
                elCr.classList.remove('text-slate-400');
                elCr.classList.add('text-amber-800');
            } else {
                elCr.classList.remove('text-amber-800');
                elCr.classList.add('text-slate-400');
            }
        }
    });

    sched.total_goodwill = roundNum(totalGw);
    sched.total_capital_reserve = roundNum(totalCr);

    const bGw = document.getElementById("goodwill-total-gw-badge");
    if (bGw) bGw.textContent = formatNum(sched.total_goodwill);
    const bCr = document.getElementById("goodwill-total-cr-badge");
    if (bCr) bCr.textContent = formatNum(sched.total_capital_reserve);
}

async function saveGoodwillScheduleManual(silent = false) {
    if (isRunFinalized()) {
        if (!silent) showToast("Run Finalized", "Cannot modify Goodwill schedule: consolidation run is finalized and locked.", "warning");
        return false;
    }
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return false;
    const sched = goodwillScheduleData.schedule;
    const saveBtn = document.getElementById("btn-goodwill-save");

    if (saveBtn) {
        saveBtn.disabled = true;
        saveBtn.innerHTML = `
            <svg class="w-4 h-4 animate-spin text-kpmg-blue" fill="none" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path>
            </svg>
        `;
    }

    const payload = {
        share_capital_l0_codes: {},
        retained_earnings: {},
        retained_earnings_remarks: {},
        investments: {},
        investment_accounts: {},
        investment_remarks: {},
        adjustments: sched.adjustments || []
    };
    sched.entities.forEach(ent => {
        const d = sched.data_by_entity[ent] || {};
        if (d.share_capital_l0_code) payload.share_capital_l0_codes[ent] = d.share_capital_l0_code;
        payload.retained_earnings[ent] = d.retained_earnings_amount || 0.0;
        payload.retained_earnings_remarks[ent] = d.retained_earnings_remarks || "";
        payload.investments[ent] = d.investment_amount || 0.0;
        if (d.investment_account_code) payload.investment_accounts[ent] = d.investment_account_code;
        payload.investment_remarks[ent] = d.investment_remarks || "";
    });

    try {
        const res = await fetch("/api/pipeline/goodwill/update", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (data.success && data.schedule) {
            goodwillScheduleData.schedule = data.schedule;
            step6JeWorkspace = null;
            recalcGoodwillClientSide();
            if (!silent) {
                showToast("Saved", "Goodwill and acquisition parameters saved successfully.", "success");
            }
            return true;
        } else {
            if (!silent) {
                showToast("Save Error", data.detail || "Failed to save schedule.", "error");
            }
            return false;
        }
    } catch (e) {
        if (!silent) {
            showToast("Network Error", "Save failed: " + e, "error");
        }
        return false;
    } finally {
        if (saveBtn) {
            saveBtn.disabled = false;
            saveBtn.innerHTML = `
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M19 21H5a2 2 0 01-2-2V5a2 2 0 012-2h11l5 5v11a2 2 0 01-2 2z" />
                    <polyline stroke-linecap="round" stroke-linejoin="round" points="17 21 17 13 7 13 7 21" />
                    <polyline stroke-linecap="round" stroke-linejoin="round" points="7 3 7 8 15 8" />
                </svg>
            `;
        }
    }
}

function onGoodwillAdjustmentAmountInput(adjId, entityCode, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const adj = (goodwillScheduleData.schedule.adjustments || []).find(a => a.id === adjId);
    if (adj) {
        if (!adj.amounts_by_entity) adj.amounts_by_entity = {};
        adj.amounts_by_entity[entityCode] = parseFloat(value) || 0.0;
    }
    recalcGoodwillClientSide();
}

function onGoodwillAdjustmentNameChange(adjId, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const adj = (goodwillScheduleData.schedule.adjustments || []).find(a => a.id === adjId);
    if (adj) adj.name = value || "Adjustment";
}

function onGoodwillAdjustmentRemarksChange(adjId, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const adj = (goodwillScheduleData.schedule.adjustments || []).find(a => a.id === adjId);
    if (adj) adj.remarks = value || "";
}

async function addGoodwillAdjustmentRow() {
    if (isRunFinalized()) return;
    await saveGoodwillScheduleManual(true);
    try {
        const res = await fetch("/api/pipeline/goodwill/add-adjustment", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: "Adjustment", remarks: "" })
        });
        const data = await res.json();
        if (data.success && data.schedule) {
            goodwillScheduleData.schedule = data.schedule;
            renderStep5(document.getElementById("step-content"));
            showToast("Row Added", "New adjustment line item created.", "info");
        }
    } catch (e) {
        showToast("Error", "Could not add adjustment row: " + e, "error");
    }
}

async function deleteGoodwillAdjustmentRow(adjId) {
    if (isRunFinalized()) return;
    await saveGoodwillScheduleManual(true);
    try {
        const res = await fetch("/api/pipeline/goodwill/delete-adjustment", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: adjId })
        });
        const data = await res.json();
        if (data.success && data.schedule) {
            goodwillScheduleData.schedule = data.schedule;
            renderStep5(document.getElementById("step-content"));
            showToast("Row Removed", "Adjustment row deleted.", "info");
        }
    } catch (e) {
        showToast("Error", "Could not remove adjustment row: " + e, "error");
    }
}

function onGoodwillRetainedEarningsInput(entityCode, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
    if (d) d.retained_earnings_amount = parseFloat(value) || 0.0;
    recalcGoodwillClientSide();
}

function onGoodwillRetainedEarningsRemarksChange(entityCode, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
    if (d) d.retained_earnings_remarks = value || "";
}

function onGoodwillInvestmentInput(entityCode, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
    if (d) {
        d.investment_amount = parseFloat(value) || 0.0;
        d.needs_hitl = false;
    }
    recalcGoodwillClientSide();
}

function onGoodwillInvestmentAccountSelect(entityCode, accountCode) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
    const parentAccounts = goodwillScheduleData.parent_tb_accounts || [];
    const acc = parentAccounts.find(a => a.code === accountCode);

    if (d && acc) {
        d.investment_account_code = acc.code;
        d.investment_account_name = acc.description;
        d.investment_amount = acc.amount;
        d.needs_hitl = false;
    } else if (d) {
        d.investment_account_code = accountCode;
    }
    renderStep5(document.getElementById("step-content"));
}

function onGoodwillInvestmentRemarksChange(entityCode, value) {
    if (!goodwillScheduleData || !goodwillScheduleData.schedule) return;
    const d = (goodwillScheduleData.schedule.data_by_entity || {})[entityCode];
    if (d) d.investment_remarks = value || "";
}

async function confirmGoodwillSchedule() {
    if (isRunFinalized()) return;
    const btn = document.getElementById("btn-run-pipeline");
    if (btn) btn.disabled = true;

    // First ensure any in-memory inputs are persisted cleanly
    await saveGoodwillScheduleManual(true);

    try {
        const res = await fetch("/api/pipeline/goodwill/confirm", {
            method: "POST"
        });
        const data = await res.json();
        if (data.success) {
            appStatus.completed_steps = data.completed_steps || [];
            step6JeWorkspace = null;
            statementsData = null;
            showToast("Goodwill Verified", `Consolidation schedule updated.`, "success");
            await loadPipelineData();
            switchStep(6);
        } else {
            showToast("Validation Error", data.detail || "Could not confirm Goodwill schedule.", "error");
        }
    } catch (e) {
        showToast("Error", "Failed to confirm Goodwill schedule: " + e, "error");
    } finally {
        if (btn) btn.disabled = isRunFinalized();
    }
}

function roundNum(n) {
    return Math.round((n + Number.EPSILON) * 100) / 100;
}

// ============================================================================
// STEP 6: CONSOLIDATION (TRIAL BALANCE MATRIX)
// ============================================================================
let step6SearchQuery = "";
let step6ActiveOnly = false;

function onStep6Search(val) {
    step6SearchQuery = val;
    const el = document.getElementById("step-content");
    if (!el) return;
    renderStep6(el);
    const inp = document.getElementById("step6-account-search");
    if (inp) {
        inp.focus();
        inp.selectionStart = inp.selectionEnd = inp.value.length;
    }
}

function clearStep6Search() {
    step6SearchQuery = "";
    const el = document.getElementById("step-content");
    if (el) renderStep6(el);
}

function toggleStep6ActiveOnly() {
    step6ActiveOnly = !step6ActiveOnly;
    const el = document.getElementById("step-content");
    if (el) renderStep6(el);
}

function switchStep6Tab(tab) {
    step6ActiveTab = tab === 'JOURNAL_ENTRIES' ? 'JOURNAL_ENTRIES' : 'CONSO_TB';
    step6ActivePickerCtx = null;
    const el = document.getElementById("step-content");
    if (el) renderStep6(el);
}

function _getAuditVersionMeta() {
    const versions = (pipelineData && pipelineData.audit_versions) || (appStatus && appStatus.audit_versions) || [];
    const activeVer = Number((pipelineData && pipelineData.active_audit_version != null) ? pipelineData.active_audit_version : ((appStatus && appStatus.active_audit_version) || 0));
    const draftVer = (pipelineData && pipelineData.current_draft_version != null) ? pipelineData.current_draft_version : ((appStatus && appStatus.current_draft_version != null) ? appStatus.current_draft_version : null);
    const activeSnap = versions.find(v => Number(v.version_num) === activeVer) || null;
    const isViewingFrozen = Boolean(activeSnap && activeSnap.status === "FROZEN");
    return { versions, activeVer, draftVer, activeSnap, isViewingFrozen };
}

function _bindFormulaAttrDelegation(rootEl) {
    if (!rootEl || rootEl.dataset.formulaDelegated === "1") return;
    rootEl.dataset.formulaDelegated = "1";
    rootEl.addEventListener("mouseover", e => {
        const td = e.target && e.target.closest ? e.target.closest("[data-formula-expr]") : null;
        if (td && typeof showFormula === "function") {
            showFormula(e, td.dataset.formulaExpr || "", td.dataset.formulaTitle || "");
        }
    });
    rootEl.addEventListener("mouseout", e => {
        const td = e.target && e.target.closest ? e.target.closest("[data-formula-expr]") : null;
        if (td && (!e.relatedTarget || !td.contains(e.relatedTarget)) && typeof hideFormula === "function") {
            hideFormula();
        }
    });
}

function openStep6JournalEntryComposer() {
    activeStep = 6;
    step6ActiveTab = 'JOURNAL_ENTRIES';
    renderStepperState();
    const sc = document.getElementById("step-content");
    if (sc) renderStep6(sc);
}

function _buildAuditVersionSwitcherHtml(contextPrefix = "step6") {
    const { versions, activeVer, draftVer } = _getAuditVersionMeta();
    const isFinalized = isRunFinalized();
    const canManageVersions = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_6.versions");
    const canManageJEs = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_6.journal_entries");
    const hasCtb = Boolean(pipelineData && pipelineData.consolidated_tb && pipelineData.consolidated_tb.rows);
    if (!hasCtb && (!versions || versions.length === 0)) return "";

    if (!versions || versions.length === 0) {
        return `
            <div class="flex items-center space-x-1.5">
                <select id="${escapeHtml(contextPrefix)}-version-switcher" disabled
                    class="h-7 px-2.5 rounded bg-white text-kpmg-navy text-[11px] font-semibold border border-slate-300 shadow-2xs"
                    title="Current consolidated baseline (no Post-Audit entries recorded yet)">
                    <option value="0" selected>Pre-Audit (Active)</option>
                </select>
                ${(!isFinalized && canManageJEs) ? `
                    <button type="button" onclick="openStep6JournalEntryComposer()"
                        class="h-7 px-2.5 rounded bg-white hover:bg-blue-50 text-kpmg-blue text-[11px] font-semibold border border-blue-200 shadow-2xs transition flex items-center space-x-1 btn-tactile cursor-pointer whitespace-nowrap"
                        title="Record Step 6B Post-Audit Journal Entries or Reclassifications (creates Post-Audit v1.0)">
                        <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                        <span>Post-Audit Entry</span>
                    </button>
                ` : ""}
            </div>
        `;
    }

    const opts = versions.map(v => {
        const stLbl = v.status === "FROZEN" ? "Locked" : "Draft";
        return `<option value="${Number(v.version_num)}" ${Number(v.version_num) === activeVer ? 'selected' : ''}>${escapeHtml(v.version_label)} (${stLbl})</option>`;
    }).join("");

    let actionBtn = "";
    if (!isFinalized) {
        if (draftVer !== null && Number(draftVer) === activeVer) {
            actionBtn = canManageVersions ? `
                <button type="button" onclick="handleFreezeAuditVersion()"
                    class="h-7 px-2.5 rounded bg-kpmg-navy hover:bg-kpmg-blue text-white text-[11px] font-semibold transition flex items-center space-x-1 shadow-xs btn-tactile cursor-pointer whitespace-nowrap"
                    title="Freeze Post-Audit v${Number(draftVer)}.0 (Locks Consolidated TB & all 5 Statement tabs)">
                    <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>
                    <span>Freeze v${Number(draftVer)}.0</span>
                </button>
                <button type="button" onclick="handleDiscardDraftVersion()"
                    class="h-7 px-2 rounded bg-white hover:bg-rose-50 text-rose-700 text-[11px] font-semibold border border-slate-300 hover:border-rose-200 transition btn-tactile cursor-pointer whitespace-nowrap"
                    title="Discard unfrozen Draft v${Number(draftVer)}.0 changes and revert to previous Frozen version">
                    Discard Draft
                </button>
            ` : "";
            if (contextPrefix === "step7" && canManageJEs) {
                actionBtn += `
                    <button type="button" onclick="openStep6JournalEntryComposer()"
                        class="h-7 px-2 rounded bg-white hover:bg-blue-50 text-kpmg-blue text-[11px] font-semibold border border-blue-200 transition btn-tactile cursor-pointer whitespace-nowrap"
                        title="Add/Edit Step 6B Journal Entries in Draft v${Number(draftVer)}.0">
                        + Entry
                    </button>
                `;
            }
        } else if (draftVer === null && canManageVersions) {
            const maxNum = versions.reduce((m, v) => Math.max(m, Number(v.version_num || 0)), 0);
            const nextVer = maxNum + 1;
            actionBtn = `
                <button type="button" onclick="handleStartNextAuditVersion()"
                    class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-300 shadow-2xs transition flex items-center space-x-1 btn-tactile cursor-pointer whitespace-nowrap"
                    title="Start Post-Audit v${nextVer}.0 (Draft) carrying prior entries as locked history">
                    <svg class="w-3.5 h-3.5 text-kpmg-blue" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    <span>New Version (v${nextVer}.0)</span>
                </button>
            `;
        }
    }

    return `
        <div class="flex items-center space-x-1.5">
            <select id="${escapeHtml(contextPrefix)}-version-switcher" onchange="handleSelectAuditVersion(this.value)"
                class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-300 shadow-2xs transition cursor-pointer focus:outline-none focus:ring-1 focus:ring-kpmg-blue"
                title="Switch between Pre-Audit and Post-Audit Versions">
                ${opts}
            </select>
            ${actionBtn}
        </div>
    `;
}

let _step6Hydrating = false;

async function _hydrateStep6AndRender(el) {
    if (_step6Hydrating) return;
    _step6Hydrating = true;
    try {
        await fetchStatus();
        await loadPipelineData();
    } finally {
        _step6Hydrating = false;
    }
    const sc = document.getElementById("step-content") || el;
    if (sc && activeStep === 6) {
        renderStep6(sc, { skipAutoHydrate: true });
    }
}

function renderStep6(el, opts = {}) {
    if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_6.view")) {
        el.innerHTML = `<div class="p-10 text-center rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-500">Consolidated Matrix &amp; Journal Entries viewing is restricted for your active persona.</div>`;
        return;
    }
    const isFinalized = isRunFinalized();
    const completedSteps = (appStatus && appStatus.completed_steps) || [];
    const ctb = pipelineData && pipelineData.consolidated_tb;
    if (!ctb || !ctb.rows) {
        if (!opts.skipAutoHydrate && (completedSteps.includes(6) || completedSteps.includes(7))) {
            el.innerHTML = `<div class="p-12 text-center bg-white rounded border border-kpmg-border shadow-xs text-xs text-slate-500">Loading Consolidated Matrix &amp; Step 6B Journal Entries...</div>`;
            _hydrateStep6AndRender(el);
            return;
        }
        el.innerHTML = `
            <div class="p-12 text-center bg-white rounded border border-kpmg-border shadow-xs">
                <svg class="w-12 h-12 text-kpmg-muted mx-auto mb-3 opacity-40" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"></path>
                </svg>
                <h4 class="font-bold text-sm text-kpmg-navy mb-1">Consolidated Trial Balance Matrix Unavailable</h4>
                <p class="text-xs text-kpmg-muted max-w-md mx-auto mb-4">Run the consolidation pipeline to view the consolidated matrix with individual entity eliminations.</p>
                <button onclick="triggerRunPipeline()" ${isFinalized ? 'disabled' : ''} class="h-8 px-4 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition shadow-xs inline-flex items-center space-x-1.5 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                    <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"></path></svg>
                    <span>Consolidate</span>
                </button>
            </div>
        `;
        return;
    }

    const { versions, activeVer, draftVer, activeSnap, isViewingFrozen } = _getAuditVersionMeta();
    const jeList = (pipelineData && pipelineData.journal_entries) || [];
    const jeCount = jeList.length;

    const step6TabBarHtml = `
        <div class="flex flex-wrap items-center justify-between gap-2 pb-1">
            <div class="flex items-center space-x-2">
                <button type="button" onclick="switchStep6Tab('CONSO_TB')"
                    class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile ${step6ActiveTab === 'CONSO_TB' ? 'bg-kpmg-blue text-white shadow-xs' : 'bg-white hover:bg-gray-100 text-kpmg-navy border border-kpmg-border'}">
                    6A Consolidated TB
                </button>
                <button type="button" onclick="switchStep6Tab('JOURNAL_ENTRIES')"
                    class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile inline-flex items-center space-x-1.5 ${step6ActiveTab === 'JOURNAL_ENTRIES' ? 'bg-kpmg-blue text-white shadow-xs' : 'bg-white hover:bg-gray-100 text-kpmg-navy border border-kpmg-border'}">
                    <span>6B Journal Entries</span>
                    ${jeCount > 0 ? `<span class="px-1.5 py-0.2 rounded-full text-[10px] font-mono font-bold ${step6ActiveTab === 'JOURNAL_ENTRIES' ? 'bg-white/20 text-white' : 'bg-blue-50 text-kpmg-blue border border-blue-200'}">${jeCount}</span>` : ''}
                </button>
            </div>
            ${_buildAuditVersionSwitcherHtml("step6")}
        </div>
    `;

    if (step6ActiveTab === 'JOURNAL_ENTRIES') {
        el.innerHTML = `
            <div class="space-y-3 w-full">
                ${step6TabBarHtml}
                <div id="step6-je-workspace-host" class="w-full"></div>
            </div>
        `;
        renderStep6JournalEntries(document.getElementById("step6-je-workspace-host"));
        return;
    }

    const isPostAuditView = versions.length > 0 && activeVer >= 1;
    const isComparing = versions.length > 0 && step6CompareVer !== 'NONE' && step6CompareMap && step6CompareMap.tb_by_code;
    const cmpTbMap = isComparing ? (step6CompareMap.tb_by_code || {}) : {};
    const cmpLabel = isComparing ? (step6CompareMap.against_label || `v${step6CompareVer}.0`) : "";
    const entCodes = ctb.entity_codes || [];
    const parentCode = ctb.parent_entity_code || (appStatus && appStatus.perimeter_entities ? appStatus.perimeter_entities.find(e => e.is_parent)?.entity_code : null) || (entCodes.find(e => /parent|^p$|^c2$/i.test(e)) || entCodes[0] || '');
    const subCodes = (ctb.subsidiary_codes && ctb.subsidiary_codes.length > 0)
        ? ctb.subsidiary_codes
        : entCodes.filter(e => e !== parentCode);

    // Order of Standalone Entity Columns: Parent first, then Subsidiaries
    const standaloneEnts = parentCode && entCodes.includes(parentCode)
        ? [parentCode, ...subCodes]
        : entCodes;

    // Order of Elimination Columns: Parent first, then each Subsidiary
    const elimEnts = parentCode && entCodes.includes(parentCode)
        ? [parentCode, ...subCodes]
        : entCodes;

    const allRows = ctb.rows || [];
    let filteredRows = allRows;

    if (step6ChangesOnly && isPostAuditView) {
        filteredRows = filteredRows.filter(r => {
            const hasTr = Math.abs(r.transactional_adjustments || 0) > 0.001;
            const hasRc = Math.abs(r.presentational_reclass || 0) > 0.001;
            const cmpV = isComparing ? (cmpTbMap[r.account_code] || 0.0) : (r.consolidated_total || 0.0);
            const hasCmp = isComparing && Math.abs((r.consolidated_total || 0.0) - cmpV) > 0.001;
            return hasTr || hasRc || hasCmp;
        });
    }

    if (step6ActiveOnly) {
        filteredRows = filteredRows.filter(r => {
            const hasEntBal = Object.values(r.entity_balances || {}).some(v => Math.abs(v) > 0.001);
            const hasElim = Object.values(r.entity_eliminations || {}).some(v => Math.abs(v) > 0.001) || Math.abs(r.eliminations || 0) > 0.001;
            const hasConso = Math.abs(r.consolidated_total || 0) > 0.001;
            return hasEntBal || hasElim || hasConso;
        });
    }

    const q = (step6SearchQuery || '').trim().toLowerCase();
    if (q) {
        filteredRows = filteredRows.filter(r =>
            (r.account_code && r.account_code.toLowerCase().includes(q)) ||
            (r.account_description && r.account_description.toLowerCase().includes(q))
        );
    }

    // Compute column-level totals for footer
    const colTotals = {
        entities: {},
        total_entities: 0.0,
        eliminations: {},
        entity_je: {},
        total_eliminations: 0.0,
        pre_audit_total: 0.0,
        transactional_adjustments: 0.0,
        presentational_reclass: 0.0,
        consolidated_total: 0.0,
        compare_delta: 0.0
    };
    standaloneEnts.forEach(e => { colTotals.entities[e] = 0.0; colTotals.entity_je[e] = 0.0; });
    elimEnts.forEach(e => { colTotals.eliminations[e] = 0.0; });

    allRows.forEach(r => {
        standaloneEnts.forEach(e => {
            colTotals.entities[e] += (r.entity_balances && r.entity_balances[e]) || 0.0;
            colTotals.entity_je[e] += (r.entity_journal_adjustments && r.entity_journal_adjustments[e]) || 0.0;
        });
        colTotals.total_entities += (r.total_entities || 0.0);
        elimEnts.forEach(e => {
            colTotals.eliminations[e] += (r.entity_eliminations && r.entity_eliminations[e]) || 0.0;
        });
        colTotals.total_eliminations += (r.eliminations || 0.0);
        const preVal = (r.pre_audit_consolidated_total != null) ? r.pre_audit_consolidated_total : (r.consolidated_total || 0.0);
        colTotals.pre_audit_total += preVal;
        colTotals.transactional_adjustments += (r.transactional_adjustments || 0.0);
        colTotals.presentational_reclass += (r.presentational_reclass || 0.0);
        colTotals.consolidated_total += (r.consolidated_total || 0.0);
        if (isComparing) {
            colTotals.compare_delta += ((r.consolidated_total || 0.0) - (cmpTbMap[r.account_code] || 0.0));
        }
    });

    // Standalone Entity Headers
    const entHeaders = standaloneEnts.map(e => {
        const isParent = (e === parentCode);
        return `
            <th class="num-cell min-w-[110px] px-3 py-2 bg-slate-100 border-r border-slate-200">
                <div class="text-xs font-bold text-kpmg-navy truncate" title="${escapeHtml(e)}">${escapeHtml(e)}</div>
                <div class="text-[9px] font-mono mt-0.5">
                    ${isParent ? '<span class="px-1 py-0.2 rounded bg-blue-100 text-kpmg-blue font-bold text-[9px]">PARENT</span>' : '<span class="px-1 py-0.2 rounded bg-slate-200/70 text-slate-600 font-semibold text-[9px]">SUB</span>'}
                </div>
                ${getDenominationHeaderSuffix()}
            </th>
        `;
    }).join("");

    // Elimination Headers: 1 for parent, 1 each for subsidiaries
    const elimHeaders = elimEnts.map(e => {
        const isParent = (e === parentCode);
        return `
            <th class="num-cell min-w-[115px] px-3 py-2 bg-amber-50/70 border-r border-amber-200/70">
                <div class="text-xs font-bold text-amber-950 truncate" title="${escapeHtml(e)} Elim">${escapeHtml(e)} Elim</div>
                <div class="text-[9px] font-mono mt-0.5">
                    ${isParent ? '<span class="px-1 py-0.2 rounded bg-amber-200/80 text-amber-900 font-bold text-[9px]">PARENT ELIM</span>' : '<span class="px-1 py-0.2 rounded bg-amber-100 text-amber-800 font-semibold text-[9px]">SUB ELIM</span>'}
                </div>
                ${getDenominationHeaderSuffix()}
            </th>
        `;
    }).join("");

    const isSingleEntityView = Boolean(step6SelectedEntity && step6SelectedEntity !== 'ALL' && standaloneEnts.includes(step6SelectedEntity));
    const selEnt = isSingleEntityView ? step6SelectedEntity : null;

    const displayRows = filteredRows;

    const entityOptionsHtml = standaloneEnts.map(e => {
        const isParent = (e === parentCode);
        const label = `${escapeHtml(e)} (${isParent ? 'Parent' : 'Subsidiary'})`;
        const isSel = (step6SelectedEntity === e);
        return `<option value="${escapeHtml(e)}" ${isSel ? 'selected' : ''}>${label}</option>`;
    }).join("");

    let headersHtml = "";
    let rowsHtml = "";
    let footersHtml = "";

    if (isSingleEntityView) {
        const singleJeColHdr = isPostAuditView ? `
                <th class="num-cell min-w-[130px] px-3 py-2 bg-blue-50 text-kpmg-blue font-bold border-r border-blue-200">
                    <div>${escapeHtml(selEnt)} Audit JEs</div>
                    ${getDenominationHeaderSuffix()}
                </th>
        ` : "";
        headersHtml = `
            <tr class="matrix-header-row bg-slate-100 border-b border-slate-200 text-xs font-bold text-kpmg-navy">
                <th class="col-account-code text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 0px; top: 0px; width: 120px; min-width: 120px; max-width: 120px; z-index: 50;">
                    Account Code
                </th>
                <th class="col-account-desc text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 120px; top: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 50;">
                    Account Description
                </th>
                <th class="num-cell min-w-[140px] px-3 py-2 bg-blue-50/70 text-kpmg-navy font-bold border-r border-slate-200">
                    <div>${escapeHtml(selEnt)} Standalone</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                <th class="num-cell min-w-[140px] px-3 py-2 bg-amber-100/70 text-amber-950 font-bold border-r border-amber-300">
                    <div>${escapeHtml(selEnt)} Eliminations</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                ${singleJeColHdr}
                <th class="num-cell min-w-[140px] px-3 py-2 bg-slate-900 text-[#ACEAFF] font-bold">
                    <div>${escapeHtml(selEnt)} Net Total</div>
                    ${getDenominationHeaderSuffix()}
                </th>
            </tr>
        `;

        rowsHtml = displayRows.length === 0
            ? `
                <tr>
                    <td colspan="${isPostAuditView ? 6 : 5}" class="p-8 text-center text-slate-400 text-xs">
                        No Level 0 accounts match query for ${escapeHtml(selEnt)}.
                        <button onclick="clearStep6Search()" class="ml-2 font-bold text-kpmg-blue hover:underline cursor-pointer">Clear Search</button>
                    </td>
                </tr>
            `
            : displayRows.map(r => {
                const valEnt = (r.entity_balances && r.entity_balances[selEnt] != null) ? r.entity_balances[selEnt] : 0.0;
                const valElim = (r.entity_eliminations && r.entity_eliminations[selEnt] != null) ? r.entity_eliminations[selEnt] : 0.0;
                const valJe = (r.entity_journal_adjustments && r.entity_journal_adjustments[selEnt] != null) ? Number(r.entity_journal_adjustments[selEnt]) : 0.0;
                const valNet = valEnt + valElim + valJe;
                const isNonZeroEnt = Math.abs(valEnt) > 0.001;
                const isNonZeroElim = Math.abs(valElim) > 0.001;
                const isNonZeroJe = Math.abs(valJe) > 0.001;

                const singleJeCell = isPostAuditView ? `
                        <td class="num-cell py-2 px-3 text-xs font-mono border-r border-blue-100 ${isNonZeroJe ? 'text-kpmg-blue font-bold bg-blue-50/70' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="=${escapeHtml(selEnt)}_Journal_Entries" data-formula-title="${escapeHtml(selEnt)} Step 6B Audit JEs">
                            ${formatNum(valJe)}
                        </td>
                ` : "";

                return `
                    <tr data-row-code="${escapeHtml(r.account_code)}" class="hover:bg-slate-50/80 border-b border-gray-100 transition cursor-pointer" title="Click row to inspect full Local GL -> Consolidated lineage">
                        <td class="col-account-code font-mono font-bold text-xs py-2 px-3 text-kpmg-navy bg-white" style="position: sticky; left: 0px; width: 120px; min-width: 120px; max-width: 120px;">
                            ${escapeHtml(r.account_code)}
                        </td>
                        <td class="col-account-desc py-2 px-3 text-xs text-gray-800 truncate bg-white" style="position: sticky; left: 120px; width: 260px; min-width: 260px; max-width: 260px;" title="${escapeHtml(r.account_description)}">
                            ${escapeHtml(r.account_description)}
                        </td>
                        <td class="num-cell py-2 px-3 text-xs font-mono border-r border-slate-100 ${isNonZeroEnt ? 'text-slate-900 font-semibold' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="=Translated_TB!${escapeHtml(selEnt)}" data-formula-title="${escapeHtml(selEnt)} Standalone Balance">
                            ${formatNum(valEnt)}
                        </td>
                        <td class="num-cell py-2 px-3 text-xs font-mono border-r border-amber-100 ${isNonZeroElim ? 'text-amber-900 font-bold bg-amber-50/60' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="=Elimination for ${escapeHtml(selEnt)}" data-formula-title="${escapeHtml(selEnt)} Elimination">
                            ${formatNum(valElim)}
                        </td>
                        ${singleJeCell}
                        <td class="num-cell py-2 px-3 text-xs font-mono font-bold text-kpmg-blue bg-blue-50/20 formula-interactive"
                            data-formula-expr="=${escapeHtml(selEnt)}_Standalone + ${escapeHtml(selEnt)}_Elim${isPostAuditView ? ` + ${escapeHtml(selEnt)}_AuditJEs` : ''}" data-formula-title="${escapeHtml(selEnt)} Net Total">
                            ${formatNum(valNet)}
                        </td>
                    </tr>
                `;
            }).join("");

        const totSingleEnt = colTotals.entities[selEnt] || 0.0;
        const totSingleElim = colTotals.eliminations[selEnt] || 0.0;
        const totSingleJe = colTotals.entity_je[selEnt] || 0.0;
        const singleJeFooter = isPostAuditView ? `
                    <td class="num-cell py-2.5 px-3 font-mono font-bold text-kpmg-blue bg-blue-50/70 border-r border-blue-200">
                        ${formatNum(totSingleJe)}
                    </td>
        ` : "";

        footersHtml = `
            <tfoot class="sticky bottom-0 z-20 bg-slate-100 border-t-2 border-kpmg-navy shadow-xs font-bold text-xs">
                <tr>
                    <td class="col-account-code py-2.5 px-3 font-mono font-bold text-kpmg-navy bg-slate-100" style="position: sticky; left: 0px; width: 120px; min-width: 120px; max-width: 120px;">
                        TOTAL
                    </td>
                    <td class="col-account-desc py-2.5 px-3 font-bold text-kpmg-navy bg-slate-100 truncate" style="position: sticky; left: 120px; width: 260px; min-width: 260px; max-width: 260px;" title="Total Balances for ${escapeHtml(selEnt)}">
                        Total Balances for ${escapeHtml(selEnt)}
                    </td>
                    <td class="num-cell py-2.5 px-3 font-mono font-bold text-kpmg-navy border-r border-slate-200">
                        ${formatNum(totSingleEnt)}
                    </td>
                    <td class="num-cell py-2.5 px-3 font-mono font-bold text-amber-900 border-r border-amber-300">
                        ${formatNum(totSingleElim)}
                    </td>
                    ${singleJeFooter}
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-slate-900 text-[#ACEAFF]">
                        ${formatNum(totSingleEnt + totSingleElim + totSingleJe)}
                    </td>
                </tr>
            </tfoot>
        `;
    } else {
        const postAuditHeaderCols = isPostAuditView ? `
                <th class="num-cell min-w-[125px] px-3 py-2 bg-slate-200/80 text-kpmg-navy font-bold border-l border-slate-300">
                    <div>Pre-Audit</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                <th class="num-cell min-w-[120px] px-3 py-2 bg-blue-50 text-kpmg-blue font-bold border-l border-blue-200">
                    <div>Trans. Adj</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                <th class="num-cell min-w-[120px] px-3 py-2 bg-teal-50 text-[#0D9488] font-bold border-l border-teal-200">
                    <div>Reclass</div>
                    ${getDenominationHeaderSuffix()}
                </th>
        ` : "";
        const compareHeaderCol = isComparing ? `
                <th class="num-cell min-w-[125px] px-3 py-2 bg-amber-50 text-amber-950 font-bold border-l border-amber-200">
                    <div class="truncate">&Delta; vs ${escapeHtml(cmpLabel)}</div>
                    ${getDenominationHeaderSuffix()}
                </th>
        ` : "";

        headersHtml = `
            <tr class="matrix-header-row bg-slate-100 border-b border-slate-200 text-xs font-bold text-kpmg-navy">
                <th class="col-account-code text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 0px; top: 0px; width: 120px; min-width: 120px; max-width: 120px; z-index: 50;">
                    Account Code
                </th>
                <th class="col-account-desc text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 120px; top: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 50;">
                    Account Description
                </th>
                ${entHeaders}
                <th class="num-cell min-w-[120px] px-3 py-2 bg-blue-50/70 text-kpmg-navy font-bold border-l border-r border-slate-200">
                    <div>Total Entities</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                ${elimHeaders}
                <th class="num-cell min-w-[125px] px-3 py-2 bg-amber-100/80 text-amber-950 font-bold border-l border-r border-amber-300">
                    <div>Total Eliminations</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                ${postAuditHeaderCols}
                <th class="num-cell min-w-[130px] px-3 py-2 bg-slate-900 text-[#ACEAFF] font-bold">
                    <div>${isPostAuditView ? `Post-Audit v${activeVer}.0` : 'Consolidated Total'}</div>
                    ${getDenominationHeaderSuffix()}
                </th>
                ${compareHeaderCol}
            </tr>
        `;

        rowsHtml = displayRows.length === 0
            ? `
                <tr>
                    <td colspan="${(isPostAuditView ? 7 : 4) + (isComparing ? 1 : 0) + standaloneEnts.length + elimEnts.length}" class="p-8 text-center text-slate-400 text-xs">
                        ${step6ChangesOnly ? 'No accounts modified by Step 6B adjustments.' : `No Level 0 accounts match search "${escapeHtml(step6SearchQuery)}".`}
                        <button onclick="step6ChangesOnly = false; clearStep6Search()" class="ml-2 font-bold text-kpmg-blue hover:underline cursor-pointer">Reset Filters</button>
                    </td>
                </tr>
            `
            : displayRows.map(r => {
                // Standalone Entity Cells
                const entCells = standaloneEnts.map(e => {
                    const val = (r.entity_balances && r.entity_balances[e] != null) ? r.entity_balances[e] : 0.0;
                    const isNonZero = Math.abs(val) > 0.001;
                    return `
                        <td class="num-cell py-2 px-3 text-xs font-mono border-r border-slate-100 ${isNonZero ? 'text-slate-900 font-semibold' : 'text-slate-300 font-normal'} formula-interactive"
                            data-formula-expr="=SUMIFS(Translated_TB!$G:$G, Translated_TB!$A:$A, '${escapeHtml(e)}', Translated_TB!$B:$B, '${escapeHtml(r.account_code)}')"
                            data-formula-title="${escapeHtml(e)} Standalone Translated Balance">
                            ${formatNum(val)}
                        </td>
                    `;
                }).join("");

                // Elimination Cells: 1 for parent, 1 each for subsidiaries
                const elimCells = elimEnts.map(e => {
                    const val = (r.entity_eliminations && r.entity_eliminations[e] != null) ? r.entity_eliminations[e] : 0.0;
                    const isNonZero = Math.abs(val) > 0.001;
                    const isParent = (e === parentCode);
                    const roleText = isParent ? "Parent" : "Subsidiary";
                    return `
                        <td class="num-cell py-2 px-3 text-xs font-mono border-r border-amber-100 ${isNonZero ? 'text-amber-900 font-bold bg-amber-50/60' : 'text-slate-300 font-normal'} formula-interactive"
                            data-formula-expr="=IC Elimination Allocation for ${escapeHtml(e)} on account ${escapeHtml(r.account_code)}"
                            data-formula-title="Step 4 Elimination: ${escapeHtml(e)} (${roleText})">
                            ${formatNum(val)}
                        </td>
                    `;
                }).join("");

                const totElim = (r.eliminations != null) ? r.eliminations : 0.0;
                const hasTotElim = Math.abs(totElim) > 0.001;
                const hasAdj = Math.abs(r.adjustments || 0.0) > 0.001;
                const preVal = (r.pre_audit_consolidated_total != null) ? r.pre_audit_consolidated_total : (r.consolidated_total || 0.0);
                const transAdj = Number(r.transactional_adjustments || 0.0);
                const reclassAdj = Number(r.presentational_reclass || 0.0);
                const hasTrans = Math.abs(transAdj) > 0.001;
                const hasReclass = Math.abs(reclassAdj) > 0.001;
                const cmpDelta = isComparing ? ((r.consolidated_total || 0.0) - (cmpTbMap[r.account_code] || 0.0)) : 0.0;
                const hasCmpDelta = isComparing && Math.abs(cmpDelta) > 0.001;
                const isJeModified = isPostAuditView && (hasTrans || hasReclass);
                const rowHighlightCls = isJeModified ? "bg-blue-50/40 hover:bg-blue-50/70" : "hover:bg-slate-50/80";
                const stickyBgCls = isJeModified ? "bg-blue-50/60" : "bg-white";

                const jeRefs = Array.isArray(r.journal_entry_refs) ? r.journal_entry_refs : [];
                const transRefsStr = jeRefs.filter(x => x.entry_type === "TRANSACTIONAL").map(x => `${x.entry_id} (${x.signed_amount >= 0 ? "+" : ""}${formatNum(x.signed_amount)})`).join(" | ") || "0.00";
                const reclassRefsStr = jeRefs.filter(x => x.entry_type === "PRESENTATIONAL").map(x => `${x.entry_id} (${x.signed_amount >= 0 ? "+" : ""}${formatNum(x.signed_amount)})`).join(" | ") || "0.00";

                const postAuditCellsHtml = isPostAuditView ? `
                        <td class="num-cell py-2 px-3 text-xs font-mono border-l border-slate-200 text-slate-700 font-semibold formula-interactive"
                            data-formula-expr="=Locked Pre-Audit Consolidated Balance" data-formula-title="Pre-Audit Baseline">
                            ${formatNum(preVal)}
                        </td>
                        <td class="num-cell py-2 px-3 text-xs font-mono border-l border-blue-100 ${hasTrans ? 'text-kpmg-blue font-bold bg-blue-100/50' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="${escapeHtml(transRefsStr)}" data-formula-title="Step 6B Transactional Entries (Net)">
                            ${formatNum(transAdj)}
                        </td>
                        <td class="num-cell py-2 px-3 text-xs font-mono border-l border-teal-100 ${hasReclass ? 'text-[#0D9488] font-bold bg-teal-50/80' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="${escapeHtml(reclassRefsStr)}" data-formula-title="Step 6B Presentational Reclass (Net)">
                            ${formatNum(reclassAdj)}
                        </td>
                ` : "";
                const compareCellHtml = isComparing ? `
                        <td class="num-cell py-2 px-3 text-xs font-mono border-l border-amber-100 ${hasCmpDelta ? 'text-amber-900 font-bold bg-amber-50/70' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="=Current - ${escapeHtml(cmpLabel)} (${formatNum(cmpTbMap[r.account_code] || 0.0)})" data-formula-title="Delta vs ${escapeHtml(cmpLabel)}">
                            ${cmpDelta > 0.001 ? '+' : ''}${formatNum(cmpDelta)}
                        </td>
                ` : "";

                return `
                    <tr data-row-code="${escapeHtml(r.account_code)}" class="${rowHighlightCls} border-b border-gray-100 transition cursor-pointer" title="Click row to inspect full Local GL -> Consolidated lineage">
                        <td class="col-account-code font-mono font-bold text-xs py-2 px-3 text-kpmg-navy ${stickyBgCls}" style="position: sticky; left: 0px; width: 120px; min-width: 120px; max-width: 120px;">
                            ${escapeHtml(r.account_code)}
                        </td>
                        <td class="col-account-desc py-2 px-3 text-xs text-gray-800 truncate ${stickyBgCls}" style="position: sticky; left: 120px; width: 260px; min-width: 260px; max-width: 260px;" title="${escapeHtml(r.account_description)}">
                            ${escapeHtml(r.account_description)}
                        </td>
                        ${entCells}
                        <td class="num-cell py-2 px-3 text-xs font-mono font-bold bg-blue-50/30 text-kpmg-navy border-l border-r border-slate-200 formula-interactive"
                            data-formula-expr="=SUM(${escapeHtml(standaloneEnts.join(", "))})" data-formula-title="Total Standalone Entities Rollup">
                            ${formatNum(r.total_entities)}
                        </td>
                        ${elimCells}
                        <td class="num-cell py-2 px-3 text-xs font-mono font-bold border-l border-r border-amber-300 ${hasTotElim ? 'text-amber-950 bg-amber-100/50' : 'text-slate-300'} formula-interactive"
                            data-formula-expr="=${escapeHtml(elimEnts.map(e => e + " Elim").join(" + "))}" data-formula-title="Total Intercompany Eliminations (Sum of 1 Parent + ${subCodes.length} Sub Eliminations)">
                            ${formatNum(totElim)}
                        </td>
                        ${postAuditCellsHtml}
                        <td class="num-cell py-2 px-3 text-xs font-mono font-bold text-kpmg-blue ${isJeModified ? 'bg-blue-100/70' : 'bg-blue-50/20'} formula-interactive"
                            data-formula-expr="=${isPostAuditView ? 'Pre_Audit + Trans_Adj + Reclass' : 'Total_Entities + Total_Eliminations' + (hasAdj ? ' + Adjustments' : '')}"
                            data-formula-title="${isPostAuditView ? `Post-Audit v${activeVer}.0 Final Balance` : 'Consolidated Final Balance'}">
                            ${formatNum(r.consolidated_total)}
                        </td>
                        ${compareCellHtml}
                    </tr>
                `;
            }).join("");

        // Standalone entity footer cells
        const entFooters = standaloneEnts.map(e => `
            <td class="num-cell py-2.5 px-3 font-mono font-bold text-xs text-kpmg-navy border-r border-slate-200">
                ${formatNum(colTotals.entities[e] || 0.0)}
            </td>
        `).join("");

        // Elimination footer cells
        const elimFooters = elimEnts.map(e => `
            <td class="num-cell py-2.5 px-3 font-mono font-bold text-xs text-amber-900 border-r border-amber-200/70">
                ${formatNum(colTotals.eliminations[e] || 0.0)}
            </td>
        `).join("");

        const postAuditFooterCols = isPostAuditView ? `
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-slate-200/70 text-kpmg-navy border-l border-slate-300">
                        ${formatNum(colTotals.pre_audit_total)}
                    </td>
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-blue-50 text-kpmg-blue border-l border-blue-200">
                        ${formatNum(colTotals.transactional_adjustments)}
                    </td>
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-teal-50 text-[#0D9488] border-l border-teal-200">
                        ${formatNum(colTotals.presentational_reclass)}
                    </td>
        ` : "";
        const compareFooterCol = isComparing ? `
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-amber-50 text-amber-950 border-l border-amber-200">
                        ${formatNum(colTotals.compare_delta)}
                    </td>
        ` : "";

        footersHtml = `
            <tfoot class="sticky bottom-0 z-20 bg-slate-100 border-t-2 border-kpmg-navy shadow-xs font-bold text-xs">
                <tr>
                    <td class="col-account-code py-2.5 px-3 font-mono font-bold text-kpmg-navy bg-slate-100" style="position: sticky; left: 0px; width: 120px; min-width: 120px; max-width: 120px;">
                        TOTAL
                    </td>
                    <td class="col-account-desc py-2.5 px-3 font-bold text-kpmg-navy bg-slate-100 truncate" style="position: sticky; left: 120px; width: 260px; min-width: 260px; max-width: 260px;" title="Total Consolidated Balances">
                        Total Consolidated Balances
                    </td>
                    ${entFooters}
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-blue-100/60 text-kpmg-navy border-l border-r border-slate-200">
                        ${formatNum(colTotals.total_entities)}
                    </td>
                    ${elimFooters}
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-amber-200/80 text-amber-950 border-l border-r border-amber-300">
                        ${formatNum(colTotals.total_eliminations)}
                    </td>
                    ${postAuditFooterCols}
                    <td class="num-cell py-2.5 px-3 font-mono font-bold bg-slate-900 text-[#ACEAFF]">
                        ${formatNum(colTotals.consolidated_total)}
                    </td>
                    ${compareFooterCol}
                </tr>
            </tfoot>
        `;
    }

    const compareOptsHtml = versions.length > 0
        ? versions
            .filter(v => Number(v.version_num) !== activeVer)
            .map(v => `<option value="${Number(v.version_num)}" ${String(step6CompareVer) === String(v.version_num) ? 'selected' : ''}>vs ${escapeHtml(v.version_label)}</option>`)
            .join("")
        : "";

    const versionBannerHtml = (versions.length > 0 && isViewingFrozen)
        ? `<div class="px-3.5 py-2 rounded-lg bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-700">
               <div class="flex items-center space-x-2">
                   <svg class="w-4 h-4 text-[#0D9488] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>
                   <span class="font-bold text-kpmg-navy">${escapeHtml(activeSnap?.version_label || 'Frozen Baseline')}</span>
                   <span>is locked and preserved (${activeSnap?.frozen_by ? `frozen by ${escapeHtml(activeSnap.frozen_by)} on ` : ''}${escapeHtml(activeSnap?.frozen_at || '')}).</span>
               </div>
               ${draftVer !== null ? `<button type="button" onclick="handleSelectAuditVersion(${Number(draftVer)})" class="text-[11px] font-semibold text-kpmg-blue hover:underline cursor-pointer">Switch to Draft v${Number(draftVer)}.0 &rarr;</button>` : ''}
           </div>`
        : "";

    el.innerHTML = `
        <div class="space-y-3 w-full">
            ${step6TabBarHtml}
            ${versionBannerHtml}
            <!-- Header Section -->
            <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-kpmg-border pb-3">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Consolidated Trial Balance Matrix</h3>
                    <p class="text-xs text-kpmg-muted">${isPostAuditView ? `Showing ${escapeHtml(activeSnap?.version_label || '')} with locked Pre-Audit baseline and Step 6B adjustments highlighted.` : 'Consolidated Level 0 trial balance matrix with parent &amp; subsidiary balances and linked Step 4 eliminations.'}</p>
                </div>
                <div class="flex flex-wrap items-center gap-1.5">
                    ${isPostAuditView ? `
                        <button type="button" onclick="step6ChangesOnly = !step6ChangesOnly; renderStep6(document.getElementById('step-content'));"
                            class="h-7 px-2.5 rounded text-[11px] font-semibold border transition cursor-pointer ${step6ChangesOnly ? 'bg-blue-50 text-kpmg-blue border-blue-200' : 'bg-white hover:bg-slate-50 text-kpmg-navy border-slate-300'}"
                            title="Show only accounts altered by Step 6B entries">
                            Changes Only
                        </button>
                    ` : ''}
                    <button type="button" onclick="toggleStep6ActiveOnly()"
                        class="h-7 px-2.5 rounded text-[11px] font-semibold border transition cursor-pointer ${step6ActiveOnly ? 'bg-kpmg-navy text-white border-kpmg-navy' : 'bg-white hover:bg-slate-50 text-kpmg-navy border-slate-300'}"
                        title="Hide accounts with zero balance">
                        Active Only
                    </button>
                    ${versions.length > 0 && compareOptsHtml ? `
                        <select id="step6-compare-select" onchange="onStep6CompareChange(this.value)"
                            class="h-7 px-2 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-300 cursor-pointer">
                            <option value="NONE" ${step6CompareVer === 'NONE' ? 'selected' : ''}>Compare: Off</option>
                            ${compareOptsHtml}
                        </select>
                    ` : ''}
                    <!-- Search Bar (Positioned identically to Step 2 & Step 3, left of Consolidate Group) -->
                    <div class="relative w-44 sm:w-56">
                        <input type="text"
                            id="step6-account-search"
                            value="${escapeHtml(step6SearchQuery)}"
                            oninput="onStep6Search(this.value)"
                            placeholder="Search L0 accounts..."
                            class="w-full h-7 pl-8 pr-6 text-xs bg-slate-100 border border-slate-200 rounded placeholder:text-slate-400 focus:bg-white focus:outline-none focus:ring-1 focus:ring-kpmg-blue transition font-mono">
                        <svg class="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                        </svg>
                        ${step6SearchQuery ? `
                            <button type="button" onclick="clearStep6Search()" class="absolute right-2 top-1.5 text-slate-400 hover:text-slate-600 text-xs font-bold cursor-pointer">&times;</button>
                        ` : ''}
                    </div>

                    <!-- Entity Scope Selector -->
                    <select id="step6-entity-filter" onchange="onStep6EntityFilterChange(this.value)"
                        class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-300 shadow-2xs transition cursor-pointer focus:outline-none focus:ring-1 focus:ring-kpmg-blue"
                        title="Filter by Entity or Consolidated Group">
                        <option value="ALL" ${step6SelectedEntity === 'ALL' ? 'selected' : ''}>Consolidated Group (All Entities)</option>
                        ${entityOptionsHtml}
                    </select>

                    <!-- Standardized Consolidate Primary Action Button -->
                    <button id="btn-run-pipeline" onclick="triggerRunPipeline()" ${isFinalized ? 'disabled' : ''}
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        title="${isFinalized ? 'Run is finalized and locked' : 'Consolidate'}">
                        <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Consolidate</span>
                    </button>
                </div>
            </div>

            <!-- Master Consolidated Table -->
            <div id="step6-conso-table-wrap" class="overflow-x-auto min-h-[460px] max-h-[calc(100vh-270px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                <table class="fin-table min-w-full conso-matrix-table">
                    <thead class="sticky top-0 bg-slate-100 z-10 shadow-xs">
                        ${headersHtml}
                    </thead>
                    <tbody class="divide-y divide-slate-100">
                        ${rowsHtml}
                    </tbody>
                    ${footersHtml}
                </table>
            </div>
        </div>
    `;
    const tbWrap = el.querySelector("#step6-conso-table-wrap");
    if (tbWrap) {
        _bindFormulaAttrDelegation(tbWrap);
        tbWrap.addEventListener("click", e => {
            const tr = e.target && e.target.closest ? e.target.closest("tr[data-row-code]") : null;
            if (tr && !e.target.closest("button,a,select,input")) {
                openStep6RowLineageDrawer(tr.dataset.rowCode);
            }
        });
    }
}

function toggleEntityCollapse() {
    collapseEntityColumns = !collapseEntityColumns;
    renderStep6(document.getElementById("step-content"));
}

// ============================================================================
// STEP 6B: AUDIT JOURNAL ENTRIES & PRE-AUDIT / POST-AUDIT VERSIONING
// ============================================================================

function _getRememberedJeAuthor() {
    try {
        return localStorage.getItem("fs_conso_je_author") || "";
    } catch (_) {
        return "";
    }
}

function _setRememberedJeAuthor(val) {
    try {
        if (val && val.trim()) localStorage.setItem("fs_conso_je_author", val.trim());
    } catch (_) {}
}

function _step6InputFactor() {
    if (step6InputScale === "DISPLAY" && activeDenominationFactor && activeDenominationFactor > 1.0) {
        return Number(activeDenominationFactor);
    }
    return 1.0;
}

function _step6ScaleLabel() {
    if (step6InputScale === "DISPLAY" && activeDenominationFactor && activeDenominationFactor > 1.0) {
        return (activeDenominationLabel || activeDenomination || "Units").replace(/\s*\([^)]*\)/g, "").trim();
    }
    return "Units";
}

function _step6ToRaw(inputNum) {
    const n = Number(inputNum || 0);
    if (!Number.isFinite(n)) return 0;
    return Math.round(n * _step6InputFactor() * 100) / 100;
}

function _step6FromRawInput(rawVal) {
    const n = Number(rawVal || 0);
    if (!Number.isFinite(n) || Math.abs(n) < 0.0001) return "";
    const scaled = n / _step6InputFactor();
    return String(Math.round(scaled * 10000) / 10000);
}

function _formatDrCrAmount(rawSigned, forceRaw = false) {
    const n = Number(rawSigned || 0);
    if (Math.abs(n) < 0.005) return "0.00";
    const absTxt = forceRaw ? formatRawAbsolute(Math.abs(n)) : formatNum(Math.abs(n));
    return `${absTxt} ${n > 0 ? "Dr" : "Cr"}`;
}

function toggleStep6InputScale() {
    const oldFactor = _step6InputFactor();
    step6InputScale = step6InputScale === "DISPLAY" ? "UNITS" : "DISPLAY";
    const newFactor = _step6InputFactor();
    const ratio = oldFactor / newFactor;
    const d = _ensureStep6Draft();
    const conv = v => {
        if (v === "" || v === null || v === undefined) return "";
        const n = Number(v);
        if (!Number.isFinite(n) || n === 0) return "";
        return String(Math.round(n * ratio * 10000) / 10000);
    };
    d.debit_amount = conv(d.debit_amount);
    d.credit_amount = conv(d.credit_amount);
    d.amount = conv(d.amount);
    (d.split_lines || []).forEach(l => {
        l.debit = conv(l.debit);
        l.credit = conv(l.credit);
    });
    (d.target_lines || []).forEach(l => {
        l.amount = conv(l.amount);
    });
    (d.source_lines || []).forEach(l => {
        l.amount = conv(l.amount);
    });
    renderStep6(document.getElementById("step-content"));
}

function _getActiveRunKey() {
    const cid = typeof activeCompanyId !== "undefined" ? (activeCompanyId || "") : "";
    const rid = (appStatus && appStatus.active_run_id) || "";
    return `${cid}::${rid}`;
}

function _getTransactionalDefaultScope() {
    const ents = (step6JeWorkspace && Array.isArray(step6JeWorkspace.entities)) ? step6JeWorkspace.entities : [];
    return ents.length > 0 ? ents[0] : "GROUP";
}

function _isTransactionalUnitScope(scope) {
    return Boolean(
        step6ComposerMode === "TRANSACTIONAL"
        && scope
        && scope !== "GROUP"
        && step6JeWorkspace
        && step6JeWorkspace.entity_tb_accounts
        && Array.isArray(step6JeWorkspace.entity_tb_accounts[scope])
    );
}

function _getEntityNativeCurrency(scope) {
    if (!scope || scope === "GROUP") {
        return (step6JeWorkspace && step6JeWorkspace.reporting_currency) || (appStatus && appStatus.reporting_currency) || "INR";
    }
    return (
        (step6JeWorkspace && step6JeWorkspace.entity_currencies && step6JeWorkspace.entity_currencies[scope])
        || (step6JeWorkspace && step6JeWorkspace.reporting_currency)
        || (appStatus && appStatus.reporting_currency)
        || "INR"
    );
}

function _resetStep6Draft() {
    step6EditingEntryId = null;
    step6SplitMode = false;
    step6PresentationalSplitMode = false;
    step6PresentationalMergeMode = false;
    const defaultScope = step6ComposerMode === "TRANSACTIONAL" ? _getTransactionalDefaultScope() : "GROUP";
    step6Draft = {
        entity_scope: defaultScope,
        created_by: _getRememberedJeAuthor(),
        audit_ref: "",
        rationale: "",
        debit_account_code: "",
        debit_amount: "",
        credit_account_code: "",
        credit_amount: "",
        split_lines: [
            { account_code: "", debit: "", credit: "" },
            { account_code: "", debit: "", credit: "" },
        ],
        source_account_code: "",
        source_lines: [
            { account_code: "", amount: "" },
            { account_code: "", amount: "" },
        ],
        target_account_code: "",
        target_lines: [
            { account_code: "", amount: "" },
            { account_code: "", amount: "" },
        ],
        move_mode: "PARTIAL",
        amount: "",
    };
}

function _ensureStep6Draft() {
    if (!step6Draft) _resetStep6Draft();
    return step6Draft;
}

async function _refreshStep6JeWorkspace() {
    const res = await fetch("/api/step6/journal-entries");
    const data = await res.json();
    if (!res.ok || !data.success) {
        throw new Error(data.detail || "Unable to load Step 6B Journal Entries.");
    }
    step6JeWorkspace = data;
    step6JeWorkspaceRunKey = _getActiveRunKey();
    if (step6Draft && step6ComposerMode === "TRANSACTIONAL" && !step6EditingEntryId) {
        const ents = Array.isArray(data.entities) ? data.entities : [];
        if (ents.length > 0 && (!step6Draft.entity_scope || step6Draft.entity_scope === "GROUP" || !ents.includes(step6Draft.entity_scope))) {
            step6Draft.entity_scope = ents[0];
        }
    }
    return data;
}

function _getScopeBalanceMap(scope) {
    const mapByScope = (step6JeWorkspace && step6JeWorkspace.balances_by_scope) || {};
    return mapByScope[scope || "GROUP"] || mapByScope["GROUP"] || {};
}

function _findCoaOption(code) {
    const opts = (step6JeWorkspace && step6JeWorkspace.coa_accounts) || [];
    return opts.find(o => o.account_code === code) || null;
}

function _findUnitTbOption(scope, code) {
    if (!scope || !code) return null;
    const rows = (step6JeWorkspace && step6JeWorkspace.entity_tb_accounts && step6JeWorkspace.entity_tb_accounts[scope]) || [];
    return rows.find(o => o.local_account_code === code || o.account_code === code) || null;
}

function _getActivePickerOptions(fieldKey) {
    const d = _ensureStep6Draft();
    const isTxnField = step6ComposerMode === "TRANSACTIONAL"
        && (fieldKey === "debit" || fieldKey === "credit" || String(fieldKey || "").startsWith("split_"));
    if (isTxnField && _isTransactionalUnitScope(d.entity_scope)) {
        return (step6JeWorkspace && step6JeWorkspace.entity_tb_accounts && step6JeWorkspace.entity_tb_accounts[d.entity_scope]) || [];
    }
    return (step6JeWorkspace && step6JeWorkspace.coa_accounts) || [];
}

function _evaluateStep6DraftChecks() {
    const d = _ensureStep6Draft();
    const balMap = _getScopeBalanceMap(d.entity_scope);
    const checks = [];
    let isValid = true;
    let presentationalPreview = null;
    let transactionalPreview = null;
    const repCurr = (step6JeWorkspace && step6JeWorkspace.reporting_currency) || (appStatus && appStatus.reporting_currency) || "INR";

    if (step6ComposerMode === "PRESENTATIONAL") {
        const srcOpt = _findCoaOption(d.source_account_code);
        const srcBal = srcOpt ? Number(balMap[srcOpt.account_code] ?? srcOpt.current_balance ?? 0) : 0;

        if (step6PresentationalMergeMode) {
            const tgtOpt = _findCoaOption(d.target_account_code);
            const tgtBal = tgtOpt ? Number(balMap[tgtOpt.account_code] ?? tgtOpt.current_balance ?? 0) : 0;
            const sLines = d.source_lines || [];
            const validSources = [];
            let sumSourceRaw = 0;
            let sourcesOk = sLines.length >= 2;
            const seenCodes = new Set();
            if (tgtOpt) seenCodes.add(tgtOpt.account_code);

            sLines.forEach(sl => {
                const sOpt = _findCoaOption(sl.account_code);
                const rawA = _step6ToRaw(sl.amount);
                if (!sOpt || seenCodes.has(sOpt.account_code) || !(rawA > 0.009)) {
                    sourcesOk = false;
                } else {
                    seenCodes.add(sOpt.account_code);
                }
                sumSourceRaw += Math.max(0, rawA);
                if (sOpt) {
                    const sBal = Number(balMap[sOpt.account_code] ?? sOpt.current_balance ?? 0);
                    validSources.push({ opt: sOpt, rawAmt: rawA, before: sBal });
                }
            });

            if (!tgtOpt || !sourcesOk) {
                checks.push({ label: "Merge Sources & Target", status: "FAIL", detail: "Pick >=2 distinct sources > 0 & 1 target" });
                isValid = false;
            } else {
                checks.push({ label: "Merge Sources", status: "PASS", detail: `${sLines.length} sources -> ${tgtOpt.account_code}` });
            }

            if (!(sumSourceRaw > 0.009)) {
                checks.push({ label: "Non-Zero Total", status: "FAIL", detail: "Enter source merge amounts" });
                isValid = false;
            } else {
                checks.push({ label: "Zero-Sum Merge", status: "PASS", detail: `${_formatDrCrAmount(sumSourceRaw)} net 0` });
            }

            if (tgtOpt && validSources.length > 0 && sumSourceRaw > 0.009) {
                const crossStmt = validSources.some(v => v.opt.fs_statement !== tgtOpt.fs_statement);
                checks.push(crossStmt
                    ? { label: "Same-Statement", status: "WARN", detail: "Cross-statement merge" }
                    : { label: "Same-Statement", status: "PASS", detail: tgtOpt.fs_statement });
                let netTargetSigned = 0;
                const prevSources = validSources.map(v => {
                    const sDir = Math.abs(v.before) >= 0.01 ? (v.before > 0 ? 1 : -1) : (["Liability", "Equity", "Income"].includes(v.opt.account_type) ? -1 : 1);
                    const movedSigned = sDir * v.rawAmt;
                    netTargetSigned += movedSigned;
                    return {
                        code: v.opt.account_code,
                        name: v.opt.account_name,
                        before: v.before,
                        after: v.before - movedSigned,
                    };
                });
                presentationalPreview = {
                    isMerge: true,
                    sources: prevSources,
                    targets: [{
                        code: tgtOpt.account_code,
                        name: tgtOpt.account_name,
                        before: tgtBal,
                        after: tgtBal + netTargetSigned,
                    }],
                };
            }
        } else if (step6PresentationalSplitMode) {
            const tLines = d.target_lines || [];
            const validTargets = [];
            let sumTargetRaw = 0;
            let targetsOk = tLines.length >= 2;
            const seenCodes = new Set();
            if (srcOpt) seenCodes.add(srcOpt.account_code);

            tLines.forEach(tl => {
                const tOpt = _findCoaOption(tl.account_code);
                const rawA = _step6ToRaw(tl.amount);
                if (!tOpt || seenCodes.has(tOpt.account_code) || !(rawA > 0.009)) {
                    targetsOk = false;
                } else {
                    seenCodes.add(tOpt.account_code);
                }
                sumTargetRaw += Math.max(0, rawA);
                if (tOpt) {
                    const tBal = Number(balMap[tOpt.account_code] ?? tOpt.current_balance ?? 0);
                    validTargets.push({ opt: tOpt, rawAmt: rawA, before: tBal });
                }
            });

            if (!srcOpt || !targetsOk) {
                checks.push({ label: "Split Accounts & Amounts", status: "FAIL", detail: "Pick source & >=2 distinct targets > 0" });
                isValid = false;
            } else {
                checks.push({ label: "Split Targets", status: "PASS", detail: `${tLines.length} targets` });
            }

            if (!(sumTargetRaw > 0.009)) {
                checks.push({ label: "Non-Zero Total", status: "FAIL", detail: "Enter target split amounts" });
                isValid = false;
            } else {
                checks.push({ label: "Zero-Sum Split", status: "PASS", detail: `${_formatDrCrAmount(sumTargetRaw)} net 0` });
            }

            const signDir = Math.abs(srcBal) >= 0.01 ? (srcBal > 0 ? 1 : -1) : ((srcOpt && ["Liability", "Equity", "Income"].includes(srcOpt.account_type)) ? -1 : 1);
            if (srcOpt && validTargets.length > 0 && sumTargetRaw > 0.009) {
                const crossStmt = validTargets.some(v => v.opt.fs_statement !== srcOpt.fs_statement);
                checks.push(crossStmt
                    ? { label: "Same-Statement", status: "WARN", detail: "Cross-statement split" }
                    : { label: "Same-Statement", status: "PASS", detail: srcOpt.fs_statement });
                presentationalPreview = {
                    srcCode: srcOpt.account_code,
                    srcName: srcOpt.account_name,
                    srcBefore: srcBal,
                    srcAfter: srcBal - (signDir * sumTargetRaw),
                    targets: validTargets.map(v => ({
                        code: v.opt.account_code,
                        name: v.opt.account_name,
                        before: v.before,
                        after: v.before + (signDir * v.rawAmt),
                    })),
                };
            }
        } else {
            const tgtOpt = _findCoaOption(d.target_account_code);
            if (!srcOpt || !tgtOpt) {
                checks.push({ label: "Valid COA Accounts", status: "FAIL", detail: "Pick Move Out Of & Move Into" });
                isValid = false;
            } else if (srcOpt.account_code === tgtOpt.account_code) {
                checks.push({ label: "Distinct Accounts", status: "FAIL", detail: "Source & Target cannot match" });
                isValid = false;
            } else {
                checks.push({ label: "Valid Distinct COA", status: "PASS", detail: `${srcOpt.account_code} -> ${tgtOpt.account_code}` });
            }

            const tgtBal = tgtOpt ? Number(balMap[tgtOpt.account_code] ?? tgtOpt.current_balance ?? 0) : 0;
            let movedSigned = 0;
            let amtRaw = 0;

            if (d.move_mode === "FULL") {
                movedSigned = srcBal;
                amtRaw = Math.abs(srcBal);
            } else {
                amtRaw = _step6ToRaw(d.amount);
                if (amtRaw > 0) {
                    if (Math.abs(srcBal) >= 0.01) {
                        movedSigned = srcBal > 0 ? amtRaw : -amtRaw;
                    } else {
                        const isCr = srcOpt && ["Liability", "Equity", "Income"].includes(srcOpt.account_type);
                        movedSigned = isCr ? -amtRaw : amtRaw;
                    }
                }
            }

            if (!(amtRaw > 0.009)) {
                checks.push({ label: "Non-Zero Amount", status: "FAIL", detail: d.move_mode === "FULL" ? "Source balance is 0.00" : "Enter amount > 0" });
                isValid = false;
            } else {
                checks.push({ label: "Non-Zero Amount", status: "PASS", detail: formatNum(amtRaw) });
                checks.push({ label: "Zero-Sum Reclass", status: "PASS", detail: "Net 0.00" });
            }

            if (srcOpt && tgtOpt && srcOpt.account_code !== tgtOpt.account_code && amtRaw > 0.009) {
                presentationalPreview = {
                    srcCode: srcOpt.account_code,
                    srcName: srcOpt.account_name,
                    srcBefore: srcBal,
                    srcAfter: srcBal - movedSigned,
                    targets: [{
                        code: tgtOpt.account_code,
                        name: tgtOpt.account_name,
                        before: tgtBal,
                        after: tgtBal + movedSigned,
                    }],
                };
            }
            if (srcOpt && tgtOpt) {
                if (srcOpt.fs_statement !== tgtOpt.fs_statement) {
                    checks.push({ label: "Same-Statement", status: "WARN", detail: `${srcOpt.fs_statement} <-> ${tgtOpt.fs_statement} cross-statement` });
                } else {
                    checks.push({ label: "Same-Statement", status: "PASS", detail: srcOpt.fs_statement });
                }
            }
        }
    } else {
        const isUnitTb = _isTransactionalUnitScope(d.entity_scope);
        const nativeCurr = _getEntityNativeCurrency(d.entity_scope);
        if (!isUnitTb) {
            checks.push({ label: "Unit TB Entity", status: "FAIL", detail: "Select a unit entity (Parent / Subsidiary)" });
            isValid = false;
        } else {
            checks.push({ label: "Unit TB Scope", status: "PASS", detail: `${d.entity_scope} (${nativeCurr})` });
        }

        if (step6SplitMode) {
            const lines = d.split_lines || [];
            let totDr = 0;
            let totCr = 0;
            let baseSignedNet = 0;
            let acctOk = lines.length >= 2;
            let amtOk = lines.length >= 2;
            const codes = new Set();
            const prevItems = [];

            lines.forEach(ln => {
                const opt = isUnitTb ? _findUnitTbOption(d.entity_scope, ln.account_code) : _findCoaOption(ln.account_code);
                if (!opt) acctOk = false;
                else codes.add(opt.local_account_code || opt.account_code);
                const dr = _step6ToRaw(ln.debit);
                const cr = _step6ToRaw(ln.credit);
                totDr += dr;
                totCr += cr;
                if (dr < 0 || cr < 0 || (dr > 0 && cr > 0) || (dr === 0 && cr === 0)) amtOk = false;
                if (opt && (dr > 0 || cr > 0)) {
                    const fxRate = Number(opt.fx_rate || 1.0);
                    const actualSigned = dr - cr;
                    const baseSigned = Math.round(actualSigned * fxRate * 100) / 100;
                    baseSignedNet = Math.round((baseSignedNet + baseSigned) * 100) / 100;
                    const bef = isUnitTb ? Number(opt.native_balance ?? 0) : Number(balMap[opt.account_code] ?? opt.current_balance ?? 0);
                    prevItems.push({
                        code: opt.local_account_code || opt.account_code,
                        name: opt.local_description || opt.account_name,
                        before: bef,
                        after: bef + actualSigned,
                        nativeCurr,
                        repCurr,
                        baseDelta: baseSigned,
                        fxRate,
                        fxType: opt.fx_rate_type || "Closing",
                        groupCode: opt.group_coa_code || opt.account_code,
                    });
                }
            });

            if (!acctOk || codes.size < 2) {
                checks.push({ label: "Valid Distinct TB Lines", status: "FAIL", detail: "Select >= 2 distinct TB accounts" });
                isValid = false;
            } else {
                checks.push({ label: "Valid Distinct TB Lines", status: "PASS", detail: `${lines.length} lines` });
            }
            if (!amtOk) {
                checks.push({ label: "Line Amounts > 0", status: "FAIL", detail: "Each line needs Dr or Cr > 0" });
                isValid = false;
            } else {
                checks.push({ label: "Line Amounts > 0", status: "PASS", detail: "Valid" });
            }
            const diff = Math.round((totDr - totCr) * 100) / 100;
            if (Math.abs(diff) >= 0.01 || totDr <= 0) {
                checks.push({ label: `Debit = Credit (${nativeCurr})`, status: "FAIL", detail: totDr <= 0 ? "Zero total" : `Diff ${formatNum(diff)}` });
                isValid = false;
            } else {
                checks.push({ label: `Debit = Credit (${nativeCurr})`, status: "PASS", detail: `${formatNum(totDr)} ${nativeCurr}` });
                if (prevItems.length > 0) {
                    transactionalPreview = {
                        items: prevItems,
                        nativeCurr,
                        repCurr,
                        fctrDelta: Math.abs(baseSignedNet) >= 0.01 ? -baseSignedNet : 0,
                    };
                }
            }
        } else {
            const drOpt = isUnitTb ? _findUnitTbOption(d.entity_scope, d.debit_account_code) : _findCoaOption(d.debit_account_code);
            const crOpt = isUnitTb ? _findUnitTbOption(d.entity_scope, d.credit_account_code) : _findCoaOption(d.credit_account_code);
            const drCode = drOpt ? (drOpt.local_account_code || drOpt.account_code) : "";
            const crCode = crOpt ? (crOpt.local_account_code || crOpt.account_code) : "";
            if (!drOpt || !crOpt) {
                checks.push({ label: "Valid TB Accounts", status: "FAIL", detail: "Pick Debit & Credit TB lines" });
                isValid = false;
            } else if (drCode === crCode) {
                checks.push({ label: "Distinct TB Lines", status: "FAIL", detail: "Debit & Credit cannot match" });
                isValid = false;
            } else {
                checks.push({ label: "Valid Distinct TB Lines", status: "PASS", detail: `${drCode} / ${crCode}` });
            }

            const drAmt = _step6ToRaw(d.debit_amount);
            const crAmt = _step6ToRaw(d.credit_amount !== "" ? d.credit_amount : d.debit_amount);
            if (!(drAmt > 0.009) || !(crAmt > 0.009)) {
                checks.push({ label: "Non-Zero Amount", status: "FAIL", detail: `Enter Dr & Cr (${nativeCurr}) > 0` });
                isValid = false;
            } else {
                checks.push({ label: "Non-Zero Amount", status: "PASS", detail: `${formatNum(drAmt)} ${nativeCurr}` });
            }
            const diff = Math.round((drAmt - crAmt) * 100) / 100;
            if (Math.abs(diff) >= 0.01 || !(drAmt > 0.009)) {
                checks.push({ label: `Debit = Credit (${nativeCurr})`, status: "FAIL", detail: Math.abs(diff) >= 0.01 ? `Out by ${formatNum(Math.abs(diff))}` : "Zero" });
                isValid = false;
            } else {
                checks.push({ label: `Debit = Credit (${nativeCurr})`, status: "PASS", detail: "Balanced" });
                if (drOpt && crOpt && drCode !== crCode) {
                    const drBef = isUnitTb ? Number(drOpt.native_balance ?? 0) : Number(balMap[drCode] ?? drOpt.current_balance ?? 0);
                    const crBef = isUnitTb ? Number(crOpt.native_balance ?? 0) : Number(balMap[crCode] ?? crOpt.current_balance ?? 0);
                    const drFx = Number(drOpt.fx_rate || 1.0);
                    const crFx = Number(crOpt.fx_rate || 1.0);
                    const drBase = Math.round(drAmt * drFx * 100) / 100;
                    const crBase = Math.round(-crAmt * crFx * 100) / 100;
                    const netBase = Math.round((drBase + crBase) * 100) / 100;
                    transactionalPreview = {
                        nativeCurr,
                        repCurr,
                        fctrDelta: Math.abs(netBase) >= 0.01 ? -netBase : 0,
                        items: [
                            {
                                code: drCode,
                                name: drOpt.local_description || drOpt.account_name,
                                before: drBef,
                                after: drBef + drAmt,
                                nativeCurr,
                                repCurr,
                                baseDelta: drBase,
                                fxRate: drFx,
                                fxType: drOpt.fx_rate_type || "Closing",
                                groupCode: drOpt.group_coa_code || drCode,
                            },
                            {
                                code: crCode,
                                name: crOpt.local_description || crOpt.account_name,
                                before: crBef,
                                after: crBef - crAmt,
                                nativeCurr,
                                repCurr,
                                baseDelta: crBase,
                                fxRate: crFx,
                                fxType: crOpt.fx_rate_type || "Closing",
                                groupCode: crOpt.group_coa_code || crCode,
                            },
                        ],
                    };
                }
            }
        }
    }

    const hasAuthor = Boolean((d.created_by || "").trim());
    const hasRationale = Boolean((d.rationale || "").trim());
    if (!hasAuthor || !hasRationale) {
        checks.push({ label: "Author & Rationale", status: "FAIL", detail: !hasAuthor ? "Enter Entered By" : "Enter Rationale" });
        isValid = false;
    } else {
        checks.push({ label: "Author & Rationale", status: "PASS", detail: d.created_by.trim() });
    }

    return { isValid, checks, presentationalPreview, transactionalPreview };
}

function _refreshStep6ValidationUi() {
    const strip = document.getElementById("step6-je-checks-strip");
    const previewEl = document.getElementById("step6-reclass-preview-bar");
    const transPreviewEl = document.getElementById("step6-trans-preview-bar");
    const saveBtn = document.getElementById("btn-step6-save-je");
    const splitBalEl = document.getElementById("step6-split-balance-bar");
    const equivEl = document.getElementById("step6-scale-equiv-hint");
    const { isValid, checks, presentationalPreview, transactionalPreview } = _evaluateStep6DraftChecks();

    if (strip) {
        strip.innerHTML = checks.map(c => {
            const cls = c.status === "PASS"
                ? "bg-emerald-50 text-emerald-800 border-emerald-200"
                : (c.status === "WARN" ? "bg-amber-50 text-amber-800 border-amber-200" : "bg-rose-50 text-rose-700 border-rose-200");
            const icon = c.status === "PASS" ? "✓" : (c.status === "WARN" ? "!" : "×");
            return `<span class="inline-flex items-center space-x-1 px-2 py-0.5 rounded border text-[10px] font-medium ${cls}"><strong>${icon}</strong><span>${escapeHtml(c.label)}:</span><span class="font-mono">${escapeHtml(c.detail)}</span></span>`;
        }).join("");
    }
    if (previewEl) {
        if (presentationalPreview) {
            previewEl.classList.remove("hidden");
            const tgtHtml = (presentationalPreview.targets || []).map(t => `
                <span class="text-slate-600"><strong class="text-[#0D9488]">${escapeHtml(t.code)} (${escapeHtml(t.name)}):</strong> ${_formatDrCrAmount(t.before)} &rarr; <span class="font-bold text-[#0D9488]">${_formatDrCrAmount(t.after)}</span></span>
            `).join('<span class="text-slate-300">|</span>');
            const srcHtml = presentationalPreview.isMerge
                ? (presentationalPreview.sources || []).map(s => `
                    <span class="text-slate-600"><strong class="text-kpmg-navy">${escapeHtml(s.code)} (${escapeHtml(s.name)}):</strong> ${_formatDrCrAmount(s.before)} &rarr; <span class="font-bold text-kpmg-blue">${_formatDrCrAmount(s.after)}</span></span>
                `).join('<span class="text-slate-300">|</span>')
                : `<span class="text-slate-600"><strong class="text-kpmg-navy">${escapeHtml(presentationalPreview.srcCode)} (${escapeHtml(presentationalPreview.srcName)}):</strong> ${_formatDrCrAmount(presentationalPreview.srcBefore)} &rarr; <span class="font-bold text-kpmg-blue">${_formatDrCrAmount(presentationalPreview.srcAfter)}</span></span>`;
            previewEl.innerHTML = `
                <div class="flex flex-wrap items-center gap-2.5 text-[11px] font-mono">
                    ${srcHtml}
                    <span class="text-slate-300">|</span>
                    ${tgtHtml}
                </div>
            `;
        } else {
            previewEl.classList.add("hidden");
            previewEl.innerHTML = "";
        }
    }
    if (transPreviewEl) {
        if (transactionalPreview && transactionalPreview.items && transactionalPreview.items.length > 0) {
            transPreviewEl.classList.remove("hidden");
            const fctr = Number(transactionalPreview.fctrDelta || 0);
            const itemsHtml = transactionalPreview.items.map(it => {
                const fxNote = it.nativeCurr !== it.repCurr
                    ? ` <span class="text-[10px] text-slate-500">[Base ${it.repCurr}: ${_formatDrCrAmount(it.baseDelta)} @ ${Number(it.fxRate).toFixed(4)} ${escapeHtml(it.fxType)} &rarr; L0 ${escapeHtml(it.groupCode)}]</span>`
                    : ` <span class="text-[10px] text-slate-500">[&rarr; L0 ${escapeHtml(it.groupCode)}]</span>`;
                return `<span class="text-slate-600"><strong class="text-kpmg-navy">${escapeHtml(it.code)} (${escapeHtml(it.name)}):</strong> ${_formatDrCrAmount(it.before)} &rarr; <span class="font-bold text-kpmg-blue">${_formatDrCrAmount(it.after)}</span> ${escapeHtml(it.nativeCurr)}${fxNote}</span>`;
            }).join('<span class="text-slate-300">|</span>');
            const fctrHtml = Math.abs(fctr) >= 0.01
                ? `<span class="text-slate-300">|</span><span class="px-1.5 py-0.5 rounded bg-amber-50 border border-amber-200 text-amber-900 font-semibold">Auto FCTR (O620102): ${_formatDrCrAmount(fctr)} ${escapeHtml(transactionalPreview.repCurr)}</span>`
                : "";
            transPreviewEl.innerHTML = `<div class="flex flex-wrap items-center gap-2.5 text-[11px] font-mono">${itemsHtml}${fctrHtml}</div>`;
        } else {
            transPreviewEl.classList.add("hidden");
            transPreviewEl.innerHTML = "";
        }
    }
    if (equivEl && step6Draft) {
        if (activeDenominationFactor && activeDenominationFactor > 1.0) {
            const sampleAmt = step6ComposerMode === "PRESENTATIONAL"
                ? (step6PresentationalMergeMode
                    ? (step6Draft.source_lines || []).reduce((s, l) => s + Number(l.amount || 0), 0)
                    : (step6PresentationalSplitMode
                        ? (step6Draft.target_lines || []).reduce((s, t) => s + Number(t.amount || 0), 0)
                        : Number(step6Draft.amount || 0)))
                : (step6SplitMode
                    ? (step6Draft.split_lines || []).reduce((s, l) => s + Number(l.debit || 0), 0)
                    : Number(step6Draft.debit_amount || 0));
            if (sampleAmt > 0) {
                const rawV = _step6ToRaw(sampleAmt);
                equivEl.textContent = step6InputScale === "DISPLAY"
                    ? `= ${formatRawAbsolute(rawV)} Units`
                    : `= ${formatNum(rawV)} ${(activeDenominationLabel || '').replace(/\s*\([^)]*\)/g, '').trim()}`;
            } else {
                equivEl.textContent = "";
            }
        } else {
            equivEl.textContent = "";
        }
    }
    if (splitBalEl && step6SplitMode && step6Draft) {
        const lines = step6Draft.split_lines || [];
        const dr = lines.reduce((s, l) => s + _step6ToRaw(l.debit), 0);
        const cr = lines.reduce((s, l) => s + _step6ToRaw(l.credit), 0);
        const diff = Math.round((dr - cr) * 100) / 100;
        const ok = Math.abs(diff) < 0.01 && dr > 0;
        const natC = _getEntityNativeCurrency(step6Draft.entity_scope);
        splitBalEl.innerHTML = `
            <span class="text-[11px] font-mono text-slate-600">Total Debit (${escapeHtml(natC)}): <strong class="text-kpmg-navy">${formatNum(dr)}</strong></span>
            <span class="text-[11px] font-mono text-slate-600">Total Credit (${escapeHtml(natC)}): <strong class="text-kpmg-navy">${formatNum(cr)}</strong></span>
            <span class="text-[11px] font-mono font-bold ${ok ? 'text-emerald-700' : 'text-rose-600'}">${ok ? 'Balanced ✓' : `Variance: ${formatNum(diff)}`}</span>
        `;
    }
    if (saveBtn) {
        saveBtn.disabled = !isValid;
    }
}

function _buildCoaPickerTriggerHtml(fieldKey, selectedCode, placeholder) {
    const d = _ensureStep6Draft();
    const isTxnField = step6ComposerMode === "TRANSACTIONAL"
        && (fieldKey === "debit" || fieldKey === "credit" || String(fieldKey || "").startsWith("split_"));
    const isUnitTb = isTxnField && _isTransactionalUnitScope(d.entity_scope);

    if (isUnitTb) {
        const tbOpt = _findUnitTbOption(d.entity_scope, selectedCode);
        if (!tbOpt) {
            return `
                <button type="button" onclick="openStep6CoaPicker('${escapeHtml(fieldKey)}', event)"
                    class="w-full h-8 px-2.5 rounded border border-slate-300 bg-white hover:border-kpmg-blue text-left text-xs text-slate-400 flex items-center justify-between transition cursor-pointer">
                    <span class="truncate">${escapeHtml(placeholder)}</span>
                    <svg class="w-3.5 h-3.5 text-slate-400 shrink-0 ml-1" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
                </button>
            `;
        }
        const natBal = Number(tbOpt.native_balance ?? 0);
        const repCurr = (step6JeWorkspace && step6JeWorkspace.reporting_currency) || (appStatus && appStatus.reporting_currency) || "INR";
        const fxTag = tbOpt.native_currency !== repCurr
            ? `${tbOpt.fx_rate_type} @ ${Number(tbOpt.fx_rate || 1).toFixed(4)} → L0 ${tbOpt.group_coa_code}`
            : `→ L0 ${tbOpt.group_coa_code} · ${tbOpt.group_coa_desc}`;
        return `
            <button type="button" onclick="openStep6CoaPicker('${escapeHtml(fieldKey)}', event)"
                title="${escapeHtml(tbOpt.rollup_path || '')}"
                class="w-full min-h-[32px] px-2.5 py-1 rounded border border-slate-300 bg-white hover:border-kpmg-blue text-left flex items-center justify-between gap-2 transition cursor-pointer">
                <div class="min-w-0">
                    <div class="text-[9px] text-slate-400 truncate leading-tight">${escapeHtml(fxTag)}</div>
                    <div class="text-[11px] font-semibold text-kpmg-navy truncate leading-tight"><span class="font-mono text-kpmg-blue">${escapeHtml(tbOpt.local_account_code)}</span> &middot; ${escapeHtml(tbOpt.local_description)}</div>
                </div>
                <div class="text-[10px] font-mono font-semibold text-slate-600 shrink-0">${_formatDrCrAmount(natBal)} ${escapeHtml(tbOpt.native_currency)}</div>
            </button>
        `;
    }

    const opt = _findCoaOption(selectedCode);
    const balMap = _getScopeBalanceMap(d.entity_scope);
    if (!opt) {
        return `
            <button type="button" onclick="openStep6CoaPicker('${escapeHtml(fieldKey)}', event)"
                class="w-full h-8 px-2.5 rounded border border-slate-300 bg-white hover:border-kpmg-blue text-left text-xs text-slate-400 flex items-center justify-between transition cursor-pointer">
                <span class="truncate">${escapeHtml(placeholder)}</span>
                <svg class="w-3.5 h-3.5 text-slate-400 shrink-0 ml-1" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
            </button>
        `;
    }
    const curBal = Number(balMap[opt.account_code] ?? opt.current_balance ?? 0);
    return `
        <button type="button" onclick="openStep6CoaPicker('${escapeHtml(fieldKey)}', event)"
            title="${escapeHtml(opt.rollup_path)}"
            class="w-full min-h-[32px] px-2.5 py-1 rounded border border-slate-300 bg-white hover:border-kpmg-blue text-left flex items-center justify-between gap-2 transition cursor-pointer">
            <div class="min-w-0">
                <div class="text-[9px] text-slate-400 truncate leading-tight">${escapeHtml(opt.rollup_prefix)}</div>
                <div class="text-[11px] font-semibold text-kpmg-navy truncate leading-tight"><span class="font-mono text-kpmg-blue">${escapeHtml(opt.account_code)}</span> &middot; ${escapeHtml(opt.account_name)}</div>
            </div>
            <div class="text-[10px] font-mono font-semibold text-slate-600 shrink-0">${_formatDrCrAmount(curBal)}</div>
        </button>
    `;
}

function closeStep6CoaPicker() {
    const pop = document.getElementById("step6-coa-picker-popover");
    if (pop) pop.remove();
    step6ActivePickerCtx = null;
    step6PickerHighlightIdx = 0;
}

function openStep6CoaPicker(fieldKey, event) {
    if (event) event.stopPropagation();
    const triggerBtn = event ? event.currentTarget : null;
    if (!triggerBtn) return;

    if (step6ActivePickerCtx && step6ActivePickerCtx.fieldKey === fieldKey) {
        closeStep6CoaPicker();
        return;
    }
    closeStep6CoaPicker();
    step6ActivePickerCtx = { fieldKey };
    step6PickerHighlightIdx = 0;

    const d = _ensureStep6Draft();
    const isTxnField = step6ComposerMode === "TRANSACTIONAL"
        && (fieldKey === "debit" || fieldKey === "credit" || String(fieldKey || "").startsWith("split_"));
    const isUnitTb = isTxnField && _isTransactionalUnitScope(d.entity_scope);

    const rect = triggerBtn.getBoundingClientRect();
    const popW = Math.min(460, Math.max(280, window.innerWidth - 16));
    const pop = document.createElement("div");
    pop.id = "step6-coa-picker-popover";
    pop.className = "fixed z-[120] bg-white border border-slate-300 rounded-lg shadow-2xl overflow-hidden popover-menu-spring";
    pop.style.width = `${popW}px`;
    const topPos = Math.min(window.innerHeight - 350, rect.bottom + 4);
    const leftPos = Math.min(window.innerWidth - popW - 8, Math.max(8, rect.left));
    pop.style.top = `${Math.max(8, topPos)}px`;
    pop.style.left = `${leftPos}px`;

    const searchPh = isUnitTb
        ? `Search ${escapeHtml(d.entity_scope)} local GL code, TB name, or Group COA (↑/↓/Enter)...`
        : "Search code, Level 0 name, or L1/L2/L3 rollup (↑/↓/Enter)...";

    pop.innerHTML = `
        <div class="p-2 border-b border-slate-200 bg-slate-50 space-y-1">
            <input type="text" id="step6-coa-picker-search" placeholder="${searchPh}"
                oninput="step6PickerHighlightIdx = 0; filterStep6CoaPickerList(this.value)"
                onkeydown="onStep6CoaSearchKeyDown(event)"
                class="w-full h-7 px-2.5 text-xs bg-white border border-slate-300 rounded focus:outline-none focus:ring-1 focus:ring-kpmg-blue font-mono">
            <div id="step6-coa-picker-meta" class="text-[10px] font-mono text-slate-400 px-0.5"></div>
        </div>
        <div id="step6-coa-picker-list" class="max-h-[265px] overflow-y-auto divide-y divide-slate-100"></div>
    `;
    pop.addEventListener("click", e => e.stopPropagation());
    document.body.appendChild(pop);
    filterStep6CoaPickerList("");
    setTimeout(() => {
        const inp = document.getElementById("step6-coa-picker-search");
        if (inp) inp.focus();
    }, 20);
}

function onStep6CoaSearchKeyDown(e) {
    const listEl = document.getElementById("step6-coa-picker-list");
    if (!listEl) return;
    const btns = listEl.querySelectorAll("button[data-coa-code]");
    if (e.key === "Escape") {
        e.preventDefault();
        closeStep6CoaPicker();
        return;
    }
    if (btns.length === 0) return;
    if (e.key === "ArrowDown") {
        e.preventDefault();
        step6PickerHighlightIdx = Math.min(btns.length - 1, step6PickerHighlightIdx + 1);
        _syncStep6PickerHighlight(btns);
    } else if (e.key === "ArrowUp") {
        e.preventDefault();
        step6PickerHighlightIdx = Math.max(0, step6PickerHighlightIdx - 1);
        _syncStep6PickerHighlight(btns);
    } else if (e.key === "Enter") {
        e.preventDefault();
        const targetBtn = btns[step6PickerHighlightIdx] || btns[0];
        if (targetBtn && targetBtn.dataset.coaCode) {
            selectStep6CoaOption(targetBtn.dataset.coaCode);
        }
    }
}

function _syncStep6PickerHighlight(btns) {
    btns.forEach((b, i) => {
        b.classList.toggle("bg-blue-50", i === step6PickerHighlightIdx);
        if (i === step6PickerHighlightIdx) b.scrollIntoView({ block: "nearest" });
    });
}

function filterStep6CoaPickerList(query) {
    const listEl = document.getElementById("step6-coa-picker-list");
    const metaEl = document.getElementById("step6-coa-picker-meta");
    if (!listEl || !step6JeWorkspace) return;
    const q = (query || "").trim().toLowerCase();
    const d = _ensureStep6Draft();
    const fk = (step6ActivePickerCtx && step6ActivePickerCtx.fieldKey) || "";
    const isTxnField = step6ComposerMode === "TRANSACTIONAL"
        && (fk === "debit" || fk === "credit" || String(fk).startsWith("split_"));
    const isUnitTb = isTxnField && _isTransactionalUnitScope(d.entity_scope);

    if (isUnitTb) {
        const allTb = _getActivePickerOptions(fk);
        const opts = allTb.filter(o => {
            if (!q) return true;
            return (
                (o.local_account_code || "").toLowerCase().includes(q)
                || (o.local_description || "").toLowerCase().includes(q)
                || (o.group_coa_code || "").toLowerCase().includes(q)
                || (o.group_coa_desc || "").toLowerCase().includes(q)
                || (o.rollup_path || "").toLowerCase().includes(q)
            );
        });
        if (metaEl) {
            metaEl.textContent = opts.length > 150
                ? `Showing first 150 of ${opts.length} ${d.entity_scope} TB lines — type to filter`
                : `${opts.length} ${d.entity_scope} TB line${opts.length === 1 ? '' : 's'} shown`;
        }
        if (opts.length === 0) {
            listEl.innerHTML = `<div class="p-4 text-center text-xs text-slate-400">No matching Step 1 TB accounts for ${escapeHtml(d.entity_scope)}.</div>`;
            return;
        }
        const shown = opts.slice(0, 150);
        const repCurr = (step6JeWorkspace && step6JeWorkspace.reporting_currency) || (appStatus && appStatus.reporting_currency) || "INR";
        listEl.innerHTML = shown.map((o, i) => {
            const bal = Number(o.native_balance ?? 0);
            const fxNote = o.native_currency !== repCurr
                ? `${o.fx_rate_type} @ ${Number(o.fx_rate || 1).toFixed(4)}`
                : "Base Currency";
            return `
                <button type="button" data-coa-code="${escapeHtml(o.local_account_code)}" onclick="selectStep6CoaOption('${escapeHtml(o.local_account_code)}')"
                    class="w-full px-3 py-2 text-left hover:bg-blue-50/70 transition flex items-center justify-between gap-2 cursor-pointer ${i === step6PickerHighlightIdx ? 'bg-blue-50' : ''}">
                    <div class="min-w-0">
                        <div class="text-[10px] text-slate-400 truncate">L0 ${escapeHtml(o.group_coa_code)} (${escapeHtml(o.group_coa_desc)}) &middot; ${escapeHtml(fxNote)}</div>
                        <div class="text-xs font-semibold text-kpmg-navy truncate">
                            <span class="font-mono text-kpmg-blue">${escapeHtml(o.local_account_code)}</span> &mdash; ${escapeHtml(o.local_description)}
                        </div>
                    </div>
                    <div class="text-[11px] font-mono font-semibold ${Math.abs(bal) > 0.009 ? 'text-slate-700' : 'text-slate-300'} shrink-0">
                        ${_formatDrCrAmount(bal)} ${escapeHtml(o.native_currency)}
                    </div>
                </button>
            `;
        }).join("");
        return;
    }

    const balMap = _getScopeBalanceMap(d.entity_scope);
    const allOpts = step6JeWorkspace.coa_accounts || [];
    const opts = allOpts.filter(o => {
        if (!q) return true;
        return (o.rollup_path || "").toLowerCase().includes(q) || (o.account_code || "").toLowerCase().includes(q);
    });
    if (metaEl) {
        metaEl.textContent = opts.length > 150
            ? `Showing first 150 of ${opts.length} COA accounts — type to filter`
            : `${opts.length} COA account${opts.length === 1 ? '' : 's'} shown`;
    }
    if (opts.length === 0) {
        listEl.innerHTML = `<div class="p-4 text-center text-xs text-slate-400">No matching COA accounts.</div>`;
        return;
    }
    const shown = opts.slice(0, 150);
    listEl.innerHTML = shown.map((o, i) => {
        const bal = Number(balMap[o.account_code] ?? o.current_balance ?? 0);
        return `
            <button type="button" data-coa-code="${escapeHtml(o.account_code)}" onclick="selectStep6CoaOption('${escapeHtml(o.account_code)}')"
                class="w-full px-3 py-2 text-left hover:bg-blue-50/70 transition flex items-center justify-between gap-2 cursor-pointer ${i === step6PickerHighlightIdx ? 'bg-blue-50' : ''}">
                <div class="min-w-0">
                    <div class="text-[10px] text-slate-400 truncate">${escapeHtml(o.rollup_prefix)}</div>
                    <div class="text-xs font-semibold text-kpmg-navy truncate">
                        <span class="font-mono text-kpmg-blue">${escapeHtml(o.account_code)}</span> &mdash; ${escapeHtml(o.account_name)}
                    </div>
                </div>
                <div class="text-[11px] font-mono font-semibold ${Math.abs(bal) > 0.009 ? 'text-slate-700' : 'text-slate-300'} shrink-0">
                    ${_formatDrCrAmount(bal)}
                </div>
            </button>
        `;
    }).join("");
}

function selectStep6CoaOption(code) {
    if (!step6ActivePickerCtx) return;
    const fk = step6ActivePickerCtx.fieldKey;
    const d = _ensureStep6Draft();
    if (fk === "debit") d.debit_account_code = code;
    else if (fk === "credit") d.credit_account_code = code;
    else if (fk === "source") d.source_account_code = code;
    else if (fk === "target") d.target_account_code = code;
    else if (fk.startsWith("split_")) {
        const idx = Number(fk.split("_")[1]);
        if (d.split_lines && d.split_lines[idx]) {
            d.split_lines[idx].account_code = code;
        }
    } else if (fk.startsWith("ptgt_")) {
        const idx = Number(fk.split("_")[1]);
        if (d.target_lines && d.target_lines[idx]) {
            d.target_lines[idx].account_code = code;
        }
    } else if (fk.startsWith("psrc_")) {
        const idx = Number(fk.split("_")[1]);
        if (d.source_lines && d.source_lines[idx]) {
            d.source_lines[idx].account_code = code;
        }
    }
    if (fk === "source" && d.move_mode === "FULL") {
        const balMap = _getScopeBalanceMap(d.entity_scope);
        const bal = Math.abs(Number(balMap[code] || 0));
        d.amount = bal > 0 ? _step6FromRawInput(bal) : "";
    }
    closeStep6CoaPicker();
    renderStep6(document.getElementById("step-content"));
}

document.addEventListener("click", () => {
    if (step6ActivePickerCtx) closeStep6CoaPicker();
});
window.addEventListener("resize", () => {
    if (step6ActivePickerCtx) closeStep6CoaPicker();
});
window.addEventListener("scroll", e => {
    if (!step6ActivePickerCtx) return;
    const pop = document.getElementById("step6-coa-picker-popover");
    if (pop && e.target && pop.contains(e.target)) return;
    closeStep6CoaPicker();
}, true);

function setStep6ComposerMode(mode) {
    step6ComposerMode = mode === "PRESENTATIONAL" ? "PRESENTATIONAL" : "TRANSACTIONAL";
    const d = _ensureStep6Draft();
    if (step6ComposerMode === "TRANSACTIONAL") {
        const ents = (step6JeWorkspace && Array.isArray(step6JeWorkspace.entities)) ? step6JeWorkspace.entities : [];
        if (ents.length > 0 && (!d.entity_scope || d.entity_scope === "GROUP" || !ents.includes(d.entity_scope))) {
            d.entity_scope = ents[0];
        }
    } else {
        d.entity_scope = "GROUP";
    }
    closeStep6CoaPicker();
    renderStep6(document.getElementById("step-content"));
}

function setStep6PresentationalMode(mode) {
    const d = _ensureStep6Draft();
    const m = String(mode || "ONE_TO_ONE").toUpperCase();
    step6PresentationalSplitMode = (m === "SPLIT");
    step6PresentationalMergeMode = (m === "CONSOLIDATE");
    if (step6PresentationalSplitMode && (!d.target_lines || d.target_lines.length < 2)) {
        d.target_lines = [
            { account_code: d.target_account_code || "", amount: d.amount || "" },
            { account_code: "", amount: "" },
        ];
    }
    if (step6PresentationalMergeMode && (!d.source_lines || d.source_lines.length < 2)) {
        d.source_lines = [
            { account_code: d.source_account_code || "", amount: d.amount || "" },
            { account_code: "", amount: "" },
        ];
    }
    closeStep6CoaPicker();
    renderStep6(document.getElementById("step-content"));
}

function setStep6PresentationalSplitMode(enabled) {
    setStep6PresentationalMode(enabled ? "SPLIT" : "ONE_TO_ONE");
}

function setStep6PresentationalMergeMode(enabled) {
    setStep6PresentationalMode(enabled ? "CONSOLIDATE" : "ONE_TO_ONE");
}

function addStep6TargetLine() {
    const d = _ensureStep6Draft();
    d.target_lines.push({ account_code: "", amount: "" });
    renderStep6(document.getElementById("step-content"));
}

function removeStep6TargetLine(idx) {
    const d = _ensureStep6Draft();
    if (d.target_lines.length <= 2) return;
    d.target_lines.splice(idx, 1);
    renderStep6(document.getElementById("step-content"));
}

function addStep6SourceLine() {
    const d = _ensureStep6Draft();
    if (!Array.isArray(d.source_lines)) d.source_lines = [];
    d.source_lines.push({ account_code: "", amount: "" });
    renderStep6(document.getElementById("step-content"));
}

function removeStep6SourceLine(idx) {
    const d = _ensureStep6Draft();
    if (!Array.isArray(d.source_lines) || d.source_lines.length <= 2) return;
    d.source_lines.splice(idx, 1);
    renderStep6(document.getElementById("step-content"));
}

function toggleStep6SplitMode() {
    const d = _ensureStep6Draft();
    step6SplitMode = !step6SplitMode;
    if (step6SplitMode && (!d.split_lines || d.split_lines.length < 2)) {
        d.split_lines = [
            { account_code: d.debit_account_code || "", debit: d.debit_amount || "", credit: "" },
            { account_code: d.credit_account_code || "", debit: "", credit: d.credit_amount || d.debit_amount || "" },
        ];
    }
    renderStep6(document.getElementById("step-content"));
}

function addStep6SplitLine() {
    const d = _ensureStep6Draft();
    d.split_lines.push({ account_code: "", debit: "", credit: "" });
    renderStep6(document.getElementById("step-content"));
}

function removeStep6SplitLine(idx) {
    const d = _ensureStep6Draft();
    if (d.split_lines.length <= 2) return;
    d.split_lines.splice(idx, 1);
    renderStep6(document.getElementById("step-content"));
}

function onStep6DraftFieldChange(field, value, splitIdx = null) {
    const d = _ensureStep6Draft();
    if (field === "ptgt_amount" && splitIdx !== null) {
        if (d.target_lines && d.target_lines[splitIdx]) {
            d.target_lines[splitIdx].amount = value;
        }
    } else if (field === "psrc_amount" && splitIdx !== null) {
        if (d.source_lines && d.source_lines[splitIdx]) {
            d.source_lines[splitIdx].amount = value;
        }
    } else if (splitIdx !== null) {
        if (d.split_lines[splitIdx]) {
            d.split_lines[splitIdx][field] = value;
            if (field === "debit" && Number(value) > 0) d.split_lines[splitIdx].credit = "";
            if (field === "credit" && Number(value) > 0) d.split_lines[splitIdx].debit = "";
        }
    } else {
        d[field] = value;
        if (field === "created_by") _setRememberedJeAuthor(value);
        if (field === "debit_amount" && step6ComposerMode === "TRANSACTIONAL" && !step6SplitMode) {
            if (!d._creditManuallyEdited) {
                d.credit_amount = value;
                const crInp = document.getElementById("step6-je-credit-amt");
                if (crInp) crInp.value = value;
            }
        }
        if (field === "credit_amount") d._creditManuallyEdited = Boolean(value);
        if (field === "amount") d.move_mode = "PARTIAL";
        if (field === "entity_scope") {
            if (step6ComposerMode === "TRANSACTIONAL") {
                d.debit_account_code = "";
                d.credit_account_code = "";
                (d.split_lines || []).forEach(l => { l.account_code = ""; });
            }
            closeStep6CoaPicker();
            renderStep6(document.getElementById("step-content"));
            return;
        }
    }
    _refreshStep6ValidationUi();
}

function applyStep6FullBalanceMove() {
    const d = _ensureStep6Draft();
    if (!d.source_account_code) {
        showToast("Select Source Account", "Pick the 'Move Out Of' COA account first.", "warning");
        return;
    }
    const balMap = _getScopeBalanceMap(d.entity_scope);
    const bal = Math.abs(Number(balMap[d.source_account_code] || 0));
    d.move_mode = "FULL";
    d.amount = bal > 0 ? _step6FromRawInput(bal) : "0";
    renderStep6(document.getElementById("step-content"));
}

function cancelStep6Edit() {
    _resetStep6Draft();
    renderStep6(document.getElementById("step-content"));
}

function _loadEntryIntoComposer(je, isClone = false) {
    step6EditingEntryId = isClone ? null : je.entry_id;
    const d = _ensureStep6Draft();
    d.entity_scope = je.entity_scope || (je.entry_type === "PRESENTATIONAL" ? "GROUP" : _getTransactionalDefaultScope());
    d.created_by = isClone ? (_getRememberedJeAuthor() || je.created_by || "") : (je.created_by || _getRememberedJeAuthor());
    d.audit_ref = je.audit_ref || "";
    d.rationale = isClone ? `Copy of ${je.entry_id}: ${je.rationale || ""}` : (je.rationale || "");

    if (je.entry_type === "PRESENTATIONAL" && je.presentational_meta) {
        step6ComposerMode = "PRESENTATIONAL";
        step6SplitMode = false;
        const mm = String(je.presentational_meta.move_mode || "PARTIAL").toUpperCase();
        if (mm === "CONSOLIDATE" && Array.isArray(je.presentational_meta.source_lines)) {
            step6PresentationalSplitMode = false;
            step6PresentationalMergeMode = true;
            d.target_account_code = je.presentational_meta.target_account_code || "";
            d.source_lines = je.presentational_meta.source_lines.map(s => ({
                account_code: s.account_code,
                amount: _step6FromRawInput(s.amount),
            }));
        } else if (mm === "SPLIT" && Array.isArray(je.presentational_meta.target_lines)) {
            step6PresentationalSplitMode = true;
            step6PresentationalMergeMode = false;
            d.source_account_code = je.presentational_meta.source_account_code || "";
            d.target_lines = je.presentational_meta.target_lines.map(t => ({
                account_code: t.account_code,
                amount: _step6FromRawInput(t.amount),
            }));
        } else {
            step6PresentationalSplitMode = false;
            step6PresentationalMergeMode = false;
            d.source_account_code = je.presentational_meta.source_account_code || "";
            d.target_account_code = je.presentational_meta.target_account_code || "";
            d.move_mode = je.presentational_meta.move_mode || "PARTIAL";
            d.amount = _step6FromRawInput(je.presentational_meta.amount || "");
        }
    } else {
        step6ComposerMode = "TRANSACTIONAL";
        step6PresentationalSplitMode = false;
        step6PresentationalMergeMode = false;
        if (d.entity_scope === "GROUP") {
            const defEnt = _getTransactionalDefaultScope();
            if (defEnt && defEnt !== "GROUP") d.entity_scope = defEnt;
        }
        // Filter out auto-generated FCTR balancing legs so re-saving recomputes FCTR cleanly
        const lns = (je.lines || []).filter(l => !(l.is_fctr_plug || l.is_auto_fctr));
        const lineCode = l => (l.local_account_code || l.account_code || "");
        const lineDr = l => (Number(l.actual_debit || 0) > 0 ? Number(l.actual_debit) : Number(l.debit || 0));
        const lineCr = l => (Number(l.actual_credit || 0) > 0 ? Number(l.actual_credit) : Number(l.credit || 0));
        if (lns.length === 2 && lineDr(lns[0]) > 0 && lineCr(lns[1]) > 0) {
            step6SplitMode = false;
            d.debit_account_code = lineCode(lns[0]);
            d.debit_amount = _step6FromRawInput(lineDr(lns[0]));
            d.credit_account_code = lineCode(lns[1]);
            d.credit_amount = _step6FromRawInput(lineCr(lns[1]));
            d._creditManuallyEdited = true;
        } else {
            step6SplitMode = true;
            d.split_lines = lns.map(l => ({
                account_code: lineCode(l),
                debit: lineDr(l) > 0 ? _step6FromRawInput(lineDr(l)) : "",
                credit: lineCr(l) > 0 ? _step6FromRawInput(lineCr(l)) : "",
            }));
        }
    }
    renderStep6(document.getElementById("step-content"));
}

function startEditStep6Entry(entryId) {
    const entries = (step6JeWorkspace && step6JeWorkspace.entries) || [];
    const je = entries.find(e => e.entry_id === entryId);
    if (!je || je.is_locked) return;
    _loadEntryIntoComposer(je, false);
}

async function cloneStep6Entry(entryId) {
    const entries = (step6JeWorkspace && step6JeWorkspace.entries) || [];
    const je = entries.find(e => e.entry_id === entryId);
    if (!je) return;
    const isFinalized = isRunFinalized();
    if (isFinalized) return;

    const { versions, activeVer, draftVer } = _getAuditVersionMeta();
    try {
        if (versions.length > 0 && draftVer === null) {
            const res = await fetch("/api/step6/versions/new", { method: "POST" });
            const data = await res.json();
            if (!res.ok || !data.success) throw new Error(data.detail || "Unable to open Draft version for cloning.");
            step6JeWorkspace = data;
            step6JeWorkspaceRunKey = _getActiveRunKey();
            await Promise.all([fetchStatus(), loadPipelineData()]);
        } else if (draftVer !== null && Number(draftVer) !== activeVer) {
            const res = await fetch("/api/step6/versions/select", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ version_num: Number(draftVer) }),
            });
            const data = await res.json();
            if (!res.ok || !data.success) throw new Error(data.detail || "Unable to switch to Draft version.");
            step6JeWorkspace = data;
            step6JeWorkspaceRunKey = _getActiveRunKey();
            await Promise.all([fetchStatus(), loadPipelineData()]);
        }
        _loadEntryIntoComposer(je, true);
        showToast("Entry Cloned to Composer", `Pre-filled fields from ${entryId} inside active Draft composer.`, "info");
    } catch (err) {
        showToast("Clone Failed", err.message || String(err), "error");
    }
}

async function saveStep6JournalEntry() {
    const d = _ensureStep6Draft();
    const { isValid } = _evaluateStep6DraftChecks();
    if (!isValid) return;

    const payload = {
        entry_type: step6ComposerMode,
        entity_scope: d.entity_scope || (step6ComposerMode === "PRESENTATIONAL" ? "GROUP" : _getTransactionalDefaultScope()),
        created_by: (d.created_by || "").trim(),
        audit_ref: (d.audit_ref || "").trim(),
        rationale: (d.rationale || "").trim(),
    };
    if (step6ComposerMode === "PRESENTATIONAL") {
        if (step6PresentationalMergeMode) {
            payload.move_mode = "CONSOLIDATE";
            payload.target_account_code = d.target_account_code;
            payload.source_lines = (d.source_lines || []).map(sl => ({
                account_code: sl.account_code,
                amount: _step6ToRaw(sl.amount),
            }));
        } else if (step6PresentationalSplitMode) {
            payload.source_account_code = d.source_account_code;
            payload.move_mode = "SPLIT";
            payload.target_lines = (d.target_lines || []).map(tl => ({
                account_code: tl.account_code,
                amount: _step6ToRaw(tl.amount),
            }));
        } else {
            payload.source_account_code = d.source_account_code;
            payload.target_account_code = d.target_account_code;
            payload.move_mode = d.move_mode || "PARTIAL";
            payload.amount = _step6ToRaw(d.amount);
        }
    } else if (step6SplitMode) {
        payload.lines = (d.split_lines || []).map(l => ({
            account_code: l.account_code,
            debit: _step6ToRaw(l.debit),
            credit: _step6ToRaw(l.credit),
        }));
    } else {
        payload.debit_account_code = d.debit_account_code;
        payload.debit_amount = _step6ToRaw(d.debit_amount);
        payload.credit_account_code = d.credit_account_code;
        payload.credit_amount = _step6ToRaw(d.credit_amount !== "" ? d.credit_amount : d.debit_amount);
    }

    const btn = document.getElementById("btn-step6-save-je");
    if (btn) btn.disabled = true;
    try {
        const url = step6EditingEntryId
            ? `/api/step6/journal-entries/${encodeURIComponent(step6EditingEntryId)}`
            : "/api/step6/journal-entries";
        const method = step6EditingEntryId ? "PUT" : "POST";
        const res = await fetch(url, {
            method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to save journal entry.");
        step6JeWorkspace = data;
        step6JeWorkspaceRunKey = _getActiveRunKey();
        _setRememberedJeAuthor(d.created_by);
        _resetStep6Draft();
        _cancelPendingStep7Autosaves();
        statementsData = null;
        cashFlowData = null;
        if (typeof cfsWorkspace !== "undefined" && cfsWorkspace) cfsWorkspace.state = null;
        if (typeof socieWorkspace !== "undefined" && socieWorkspace) socieWorkspace.state = null;
        if (typeof customDisclosureState !== "undefined") customDisclosureState.initialized = false;
        step7ShellSig = null;
        await Promise.all([fetchStatus(), loadPipelineData()]);
        renderStep6(document.getElementById("step-content"));
        showToast("Journal Entry Saved", "Post-Audit Consolidated TB and all 5 Step 7 Statements updated.", "success");
    } catch (err) {
        showToast("Save Failed", err.message || String(err), "error");
        if (btn) btn.disabled = false;
    }
}

function setStep6ReverseModalMode(mode) {
    if (!step6ModalCtx || !step6ModalCtx.reverseMeta) return;
    const m = String(mode || "FULL").toUpperCase() === "PARTIAL" ? "PARTIAL" : "FULL";
    step6ModalCtx.reverseMeta.mode = m;
    const fullBtn = document.getElementById("s6-modal-rev-full");
    const partBtn = document.getElementById("s6-modal-rev-partial");
    const amtWrap = document.getElementById("s6-modal-rev-amt-wrap");
    const amtInp = document.getElementById("s6-modal-rev-amt");
    if (fullBtn && partBtn) {
        fullBtn.className = `flex-1 h-7 rounded text-[11px] font-semibold cursor-pointer ${m === "FULL" ? "bg-kpmg-navy text-white border border-kpmg-navy" : "border border-slate-300 bg-white text-slate-600"}`;
        partBtn.className = `flex-1 h-7 rounded text-[11px] font-semibold cursor-pointer ${m === "PARTIAL" ? "bg-kpmg-navy text-white border border-kpmg-navy" : "border border-slate-300 bg-white text-slate-600"}`;
    }
    if (amtWrap) amtWrap.classList.toggle("hidden", m !== "PARTIAL");
    if (m === "PARTIAL" && amtInp && !amtInp.value) {
        const rem = Number(step6ModalCtx.reverseMeta.remaining || 0);
        amtInp.value = rem > 0 ? String(Math.round((rem / 2) * 100) / 100) : "";
    }
}

function openStep6AuditActionModal(cfg) {
    step6ModalCtx = cfg;
    const modal = document.getElementById("modal-step6-audit-action");
    if (!modal) return;
    document.getElementById("s6-modal-title").textContent = cfg.title || "Confirm Audit Action";
    document.getElementById("s6-modal-desc").textContent = cfg.description || "";
    const authorWrap = document.getElementById("s6-modal-author-wrap");
    const inputWrap = document.getElementById("s6-modal-input-wrap");
    const revWrap = document.getElementById("s6-modal-reverse-wrap");
    const authorEl = document.getElementById("s6-modal-author");
    const inputEl = document.getElementById("s6-modal-input");
    const confirmBtn = document.getElementById("s6-modal-confirm-btn");

    if (cfg.showAuthor) {
        authorWrap.classList.remove("hidden");
        authorEl.value = cfg.defaultAuthor || _getRememberedJeAuthor() || "Auditor";
    } else {
        authorWrap.classList.add("hidden");
    }
    if (revWrap) {
        if (cfg.reverseMeta) {
            revWrap.classList.remove("hidden");
            const rem = Number(cfg.reverseMeta.remaining || 0);
            const ccy = cfg.reverseMeta.currency || "";
            const maxEl = document.getElementById("s6-modal-rev-max");
            const amtInp = document.getElementById("s6-modal-rev-amt");
            if (maxEl) maxEl.textContent = `Max reversible: ${formatNum(rem)} ${ccy}`.trim();
            if (amtInp) {
                amtInp.max = String(rem);
                amtInp.value = "";
            }
            setStep6ReverseModalMode(cfg.reverseMeta.mode || "FULL");
        } else {
            revWrap.classList.add("hidden");
        }
    }
    if (cfg.showInput) {
        inputWrap.classList.remove("hidden");
        document.getElementById("s6-modal-input-label").textContent = cfg.inputLabel || "Notes / Rationale";
        inputEl.value = cfg.defaultInput || "";
    } else {
        inputWrap.classList.add("hidden");
    }
    confirmBtn.textContent = cfg.confirmLabel || "Confirm";
    confirmBtn.className = cfg.danger
        ? "h-8 px-4 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold transition shadow-xs btn-tactile cursor-pointer"
        : "h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition shadow-xs btn-tactile cursor-pointer";
    modal.classList.remove("hidden");
}

function closeStep6AuditActionModal() {
    const modal = document.getElementById("modal-step6-audit-action");
    if (modal) modal.classList.add("hidden");
    step6ModalCtx = null;
}

async function submitStep6AuditActionModal() {
    if (!step6ModalCtx) return;
    const cfg = step6ModalCtx;
    const authorVal = (document.getElementById("s6-modal-author")?.value || "").trim() || "Auditor";
    const inputVal = (document.getElementById("s6-modal-input")?.value || "").trim();
    let reverseMode = null;
    let partialAmount = null;
    if (cfg.reverseMeta) {
        reverseMode = cfg.reverseMeta.mode || "FULL";
        if (reverseMode === "PARTIAL") {
            partialAmount = Number(document.getElementById("s6-modal-rev-amt")?.value || 0);
            const maxRem = Number(cfg.reverseMeta.remaining || 0);
            if (!(partialAmount > 0.009) || (maxRem > 0 && partialAmount > maxRem + 0.01)) {
                showToast("Invalid Partial Amount", `Enter an amount between 0.01 and ${formatNum(maxRem)}.`, "warning");
                return;
            }
        }
    }
    if (cfg.showAuthor) _setRememberedJeAuthor(authorVal);
    closeStep6AuditActionModal();
    if (typeof cfg.onConfirm === "function") {
        await cfg.onConfirm({ author: authorVal, input: inputVal, reversal_mode: reverseMode, partial_amount: partialAmount });
    }
}

function deleteStep6Entry(entryId) {
    openStep6AuditActionModal({
        title: `Delete Draft Entry ${entryId}`,
        description: `Remove ${entryId} from the current Draft version? Post-Audit Consolidated TB and all 5 Step 7 statements will recalculate immediately.`,
        confirmLabel: "Delete Entry",
        danger: true,
        onConfirm: async () => {
            try {
                const res = await fetch(`/api/step6/journal-entries/${encodeURIComponent(entryId)}`, { method: "DELETE" });
                const data = await res.json();
                if (!res.ok || !data.success) throw new Error(data.detail || "Unable to delete entry.");
                step6JeWorkspace = data;
                step6JeWorkspaceRunKey = _getActiveRunKey();
                statementsData = null;
                cashFlowData = null;
                if (typeof cfsWorkspace !== "undefined" && cfsWorkspace) cfsWorkspace.state = null;
                if (typeof socieWorkspace !== "undefined" && socieWorkspace) socieWorkspace.state = null;
                if (typeof customDisclosureState !== "undefined") customDisclosureState.initialized = false;
                step7ShellSig = null;
                await Promise.all([fetchStatus(), loadPipelineData()]);
                renderStep6(document.getElementById("step-content"));
                showToast("Entry Deleted", "Draft entry removed and Post-Audit numbers recalculated.", "success");
            } catch (err) {
                showToast("Delete Failed", err.message || String(err), "error");
            }
        },
    });
}

function reverseStep6Entry(entryId) {
    const entries = (step6JeWorkspace && step6JeWorkspace.entries) || [];
    const je = entries.find(e => e.entry_id === entryId);
    const remaining = je ? Number(je.remaining_reversible_amount ?? je.original_magnitude ?? 0) : 0;
    const revCurr = je ? (je.actual_currency || (step6JeWorkspace && step6JeWorkspace.reporting_currency) || "") : "";
    openStep6AuditActionModal({
        title: `Reverse Frozen Entry ${entryId}`,
        description: `Post a full or partial reversal inside the active Draft version to offset ${entryId} without altering frozen history.`,
        showAuthor: true,
        defaultAuthor: _ensureStep6Draft().created_by || _getRememberedJeAuthor() || "Auditor",
        showInput: true,
        inputLabel: "Reversal Rationale *",
        defaultInput: `Reversal of ${entryId}`,
        reverseMeta: { mode: "FULL", remaining, currency: revCurr },
        confirmLabel: "Post Reversal",
        onConfirm: async ({ author, input, reversal_mode, partial_amount }) => {
            try {
                const body = {
                    created_by: author,
                    rationale: input || `Reversal of ${entryId}`,
                    reverse_mode: reversal_mode || "FULL",
                };
                if (reversal_mode === "PARTIAL" && partial_amount !== null) {
                    body.partial_amount = partial_amount;
                }
                const res = await fetch(`/api/step6/journal-entries/${encodeURIComponent(entryId)}/reverse`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(body),
                });
                const data = await res.json();
                if (!res.ok || !data.success) throw new Error(data.detail || "Unable to reverse entry.");
                step6JeWorkspace = data;
                step6JeWorkspaceRunKey = _getActiveRunKey();
                statementsData = null;
                cashFlowData = null;
                if (typeof cfsWorkspace !== "undefined" && cfsWorkspace) cfsWorkspace.state = null;
                if (typeof socieWorkspace !== "undefined" && socieWorkspace) socieWorkspace.state = null;
                if (typeof customDisclosureState !== "undefined") customDisclosureState.initialized = false;
                step7ShellSig = null;
                await Promise.all([fetchStatus(), loadPipelineData()]);
                renderStep6(document.getElementById("step-content"));
                showToast("Entry Reversed", `Created ${reversal_mode === "PARTIAL" ? "partial" : "full"} reversal for ${entryId} in active Draft version.`, "success");
            } catch (err) {
                showToast("Reverse Failed", err.message || String(err), "error");
            }
        },
    });
}

async function handleSelectAuditVersion(verNum) {
    _cancelPendingStep7Autosaves();
    try {
        const res = await fetch("/api/step6/versions/select", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ version_num: Number(verNum) }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to switch version.");
        step6JeWorkspace = data;
        step6JeWorkspaceRunKey = _getActiveRunKey();
        statementsData = null;
        cashFlowData = null;
        step6CompareVer = 'NONE';
        step6CompareMap = null;
        step7CompareVer = 'NONE';
        step7CompareMap = null;
        if (typeof cfsWorkspace !== "undefined" && cfsWorkspace) cfsWorkspace.state = null;
        if (typeof socieWorkspace !== "undefined" && socieWorkspace) socieWorkspace.state = null;
        if (typeof customDisclosureState !== "undefined") customDisclosureState.initialized = false;
        step7ShellSig = null;
        await Promise.all([fetchStatus(), loadPipelineData()]);
        const sc = document.getElementById("step-content");
        if (sc) {
            if (activeStep === 6) renderStep6(sc);
            else if (activeStep === 7) renderStep7(sc);
        }
    } catch (err) {
        showToast("Version Switch Failed", err.message || String(err), "error");
    }
}

function handleFreezeAuditVersion() {
    const { draftVer } = _getAuditVersionMeta();
    if (draftVer === null) return;
    openStep6AuditActionModal({
        title: `Freeze Post-Audit v${draftVer}.0`,
        description: `Freezing immutably locks Consolidated TB v${draftVer}.0 and all 5 Statement tabs (BS, P&L, Cash Flow, SOCIE, Disclosures) under this version snapshot.`,
        showAuthor: true,
        defaultAuthor: _getRememberedJeAuthor() || "Auditor",
        showInput: true,
        inputLabel: "Version Freeze Note (Optional)",
        defaultInput: `Approved Post-Audit v${draftVer}.0`,
        confirmLabel: `Freeze v${draftVer}.0`,
        onConfirm: async ({ author, input }) => {
            try {
                const res = await fetch("/api/step6/versions/freeze", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ frozen_by: author, freeze_note: input }),
                });
                const data = await res.json();
                if (!res.ok || !data.success) throw new Error(data.detail || "Unable to freeze version.");
                step6JeWorkspace = data;
                statementsData = null;
                cashFlowData = null;
                if (typeof cfsWorkspace !== "undefined" && cfsWorkspace) cfsWorkspace.state = null;
                if (typeof socieWorkspace !== "undefined" && socieWorkspace) socieWorkspace.state = null;
                if (typeof customDisclosureState !== "undefined") customDisclosureState.initialized = false;
                step7ShellSig = null;
                await Promise.all([fetchStatus(), loadPipelineData()]);
                const sc = document.getElementById("step-content");
                if (sc) {
                    if (activeStep === 6) renderStep6(sc);
                    else if (activeStep === 7) renderStep7(sc);
                }
                showToast("Version Frozen", `Post-Audit v${draftVer}.0 is now permanently locked.`, "success");
            } catch (err) {
                showToast("Freeze Failed", err.message || String(err), "error");
            }
        },
    });
}

function handleDiscardDraftVersion() {
    const { draftVer } = _getAuditVersionMeta();
    if (draftVer === null) return;
    openStep6AuditActionModal({
        title: `Discard Draft v${draftVer}.0`,
        description: `Permanently delete all unfrozen journal entries posted in Draft v${draftVer}.0 and revert to the previous Frozen baseline?`,
        confirmLabel: `Discard v${draftVer}.0`,
        danger: true,
        onConfirm: async () => {
            _cancelPendingStep7Autosaves();
            try {
                const res = await fetch("/api/step6/versions/discard-draft", { method: "POST" });
                const data = await res.json();
                if (!res.ok || !data.success) throw new Error(data.detail || "Unable to discard draft.");
                step6JeWorkspace = data;
                _resetStep6Draft();
                statementsData = null;
                cashFlowData = null;
                step6CompareVer = 'NONE';
                step6CompareMap = null;
                step7CompareVer = 'NONE';
                step7CompareMap = null;
                if (typeof cfsWorkspace !== "undefined" && cfsWorkspace) cfsWorkspace.state = null;
                if (typeof socieWorkspace !== "undefined" && socieWorkspace) socieWorkspace.state = null;
                if (typeof customDisclosureState !== "undefined") customDisclosureState.initialized = false;
                step7ShellSig = null;
                await Promise.all([fetchStatus(), loadPipelineData()]);
                const sc = document.getElementById("step-content");
                if (sc) {
                    if (activeStep === 6) renderStep6(sc);
                    else if (activeStep === 7) renderStep7(sc);
                }
                showToast("Draft Discarded", "Reverted cleanly to latest frozen version.", "success");
            } catch (err) {
                showToast("Discard Failed", err.message || String(err), "error");
            }
        },
    });
}

async function onStep6CompareChange(val) {
    step6CompareVer = val || 'NONE';
    if (step6CompareVer === 'NONE') {
        step6CompareMap = null;
        renderStep6(document.getElementById("step-content"));
        return;
    }
    try {
        const res = await fetch(`/api/step6/compare?against=${encodeURIComponent(step6CompareVer)}`);
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to compare version.");
        step6CompareMap = data;
        renderStep6(document.getElementById("step-content"));
    } catch (err) {
        step6CompareVer = 'NONE';
        step6CompareMap = null;
        showToast("Compare Failed", err.message || String(err), "error");
    }
}

async function openStep6RowLineageDrawer(accountCode) {
    const drawer = document.getElementById("step6-lineage-drawer");
    const body = document.getElementById("s6-lineage-body");
    if (!drawer || !body || !accountCode) return;
    document.getElementById("s6-lineage-title").textContent = `Account ${accountCode} — Full Consolidation Lineage`;
    document.getElementById("s6-lineage-subtitle").textContent = "Step 2 Local GLs -> Step 3 FX -> Step 4 Elims -> Step 5 Goodwill -> Step 6B JEs";
    body.innerHTML = `<div class="p-8 text-center text-slate-500">Loading lineage breakdown...</div>`;
    drawer.classList.remove("translate-x-full");
    try {
        const res = await fetch(`/api/step6/row-lineage/${encodeURIComponent(accountCode)}`);
        const d = await res.json();
        if (!res.ok || !d.success) throw new Error(d.detail || "Lineage unavailable.");
        document.getElementById("s6-lineage-title").textContent = `${d.account_code} — ${d.account_description}`;
        document.getElementById("s6-lineage-subtitle").textContent = `${d.rollup_path || d.account_description} | Final Net: ${_formatDrCrAmount(d.consolidated_total)}`;

        const rawGls = Array.isArray(d.local_gls) ? d.local_gls : (Array.isArray(d.local_gl_lines) ? d.local_gl_lines : []);
        const trMap = {};
        (Array.isArray(d.translated_rows) ? d.translated_rows : []).forEach(t => {
            trMap[String(t.entity_code || "").toUpperCase()] = t;
        });
        const localRows = rawGls.map(l => {
            const trEnt = trMap[String(l.entity_code || "").toUpperCase()];
            const dispAmt = trEnt ? trEnt.translated_amount : (l.translated_amount != null ? l.translated_amount : l.local_amount);
            const dispCcy = l.local_currency || l.source_currency || (trEnt && trEnt.source_currency) || "";
            return `
                <tr class="border-b border-slate-100">
                    <td class="py-1.5 px-2 font-semibold text-kpmg-navy">${escapeHtml(l.entity_code)}</td>
                    <td class="py-1.5 px-2 font-mono text-kpmg-blue">${escapeHtml(l.local_code)}</td>
                    <td class="py-1.5 px-2">${escapeHtml(l.local_description)}</td>
                    <td class="py-1.5 px-2 font-mono text-slate-500">${escapeHtml(dispCcy)}</td>
                    <td class="py-1.5 px-2 text-right font-mono">${_formatDrCrAmount(l.local_amount != null ? l.local_amount : dispAmt)}</td>
                </tr>
            `;
        }).join("") || `<tr><td colspan="5" class="py-3 text-center text-slate-400">No direct local GL lines mapped.</td></tr>`;

        const jeRows = (d.journal_entries || []).map(j => `
            <tr class="border-b border-slate-100">
                <td class="py-1.5 px-2 font-mono font-bold text-kpmg-navy">${escapeHtml(j.entry_id)}</td>
                <td class="py-1.5 px-2"><span class="px-1.5 py-0.5 rounded text-[10px] font-semibold ${j.entry_type === 'PRESENTATIONAL' ? 'bg-teal-50 text-[#0D9488]' : 'bg-blue-50 text-kpmg-blue'}">${escapeHtml(j.entry_type)}</span></td>
                <td class="py-1.5 px-2">${escapeHtml(j.entity_scope)}</td>
                <td class="py-1.5 px-2 text-right font-mono font-semibold">${_formatDrCrAmount(j.signed_amount)}</td>
                <td class="py-1.5 px-2 text-slate-600">${escapeHtml(j.rationale)}</td>
            </tr>
        `).join("") || `<tr><td colspan="5" class="py-3 text-center text-slate-400">No Step 6B journal entries affecting this account.</td></tr>`;

        const preAuditVal = d.pre_audit_total != null ? d.pre_audit_total : (d.pre_audit_consolidated_total != null ? d.pre_audit_consolidated_total : 0.0);
        const bridgeItems = [
            ["Total Entities (Translated)", d.total_entities],
            ["Total IC Eliminations (Step 4)", d.eliminations],
            ["Acq / GW Adj (Step 5)", d.adjustments],
            ["Pre-Audit Consolidated", preAuditVal],
            ["Transactional Adj (Step 6B)", d.transactional_adjustments],
            ["Presentational Reclass (Step 6B)", d.presentational_reclass],
            ["Active Consolidated Net", d.consolidated_total],
        ];
        body.innerHTML = `
            <div class="bg-white rounded-lg border border-slate-200 p-3 space-y-1.5">
                <div class="text-[11px] font-bold text-kpmg-navy uppercase tracking-wider mb-1">Consolidation Rollup Bridge</div>
                ${bridgeItems.map(([lbl, val], idx) => `
                    <div class="flex items-center justify-between py-1 ${idx === bridgeItems.length - 1 ? 'border-t-2 border-kpmg-navy pt-2 font-bold text-kpmg-navy' : 'border-b border-slate-100 text-slate-700'}">
                        <span>${escapeHtml(lbl)}</span>
                        <span class="font-mono">${_formatDrCrAmount(val)}</span>
                    </div>
                `).join("")}
            </div>
            <div class="bg-white rounded-lg border border-slate-200 overflow-hidden">
                <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 font-bold text-kpmg-navy text-[11px] uppercase">Mapped Local Entity GL Accounts (${rawGls.length})</div>
                <div class="overflow-x-auto"><table class="w-full text-[11px]"><thead class="bg-slate-50 text-slate-500"><tr><th class="text-left p-2">Entity</th><th class="text-left p-2">Local Code</th><th class="text-left p-2">Title</th><th class="text-left p-2">Ccy</th><th class="text-right p-2">Amount</th></tr></thead><tbody>${localRows}</tbody></table></div>
            </div>
            <div class="bg-white rounded-lg border border-slate-200 overflow-hidden">
                <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 font-bold text-kpmg-navy text-[11px] uppercase">Step 6B Journal &amp; Reclass Entries (${(d.journal_entries || []).length})</div>
                <div class="overflow-x-auto"><table class="w-full text-[11px]"><thead class="bg-slate-50 text-slate-500"><tr><th class="text-left p-2">ID</th><th class="text-left p-2">Type</th><th class="text-left p-2">Scope</th><th class="text-right p-2">Impact</th><th class="text-left p-2">Rationale</th></tr></thead><tbody>${jeRows}</tbody></table></div>
            </div>
        `;
    } catch (err) {
        body.innerHTML = `<div class="p-4 rounded bg-rose-50 text-rose-700 border border-rose-200">${escapeHtml(err.message || String(err))}</div>`;
    }
}

function closeStep6RowLineageDrawer() {
    const drawer = document.getElementById("step6-lineage-drawer");
    if (drawer) drawer.classList.add("translate-x-full");
}

async function handleStartNextAuditVersion() {
    try {
        const res = await fetch("/api/step6/versions/new", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to start new version.");
        step6JeWorkspace = data;
        step6JeWorkspaceRunKey = _getActiveRunKey();
        statementsData = null;
        await Promise.all([fetchStatus(), loadPipelineData()]);
        const sc = document.getElementById("step-content");
        if (sc) {
            if (activeStep === 6) renderStep6(sc);
            else if (activeStep === 7) renderStep7(sc);
        }
        showToast("New Version Opened", `Post-Audit v${data.new_version}.0 (Draft) is ready for entries.`, "success");
    } catch (err) {
        showToast("New Version Failed", err.message || String(err), "error");
    }
}

async function renderStep6JournalEntries(container) {
    if (!container) return;
    const expectedRunKey = _getActiveRunKey();
    if (!step6JeWorkspace || (step6JeWorkspaceRunKey && step6JeWorkspaceRunKey !== expectedRunKey)) {
        container.innerHTML = `<div class="p-10 text-center text-xs text-slate-500 bg-white border border-kpmg-border rounded-lg">Loading Step 6B Audit Journal Entries...</div>`;
        try {
            await _refreshStep6JeWorkspace();
        } catch (err) {
            container.innerHTML = `<div class="p-6 text-center text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg">${escapeHtml(err.message || String(err))}</div>`;
            return;
        }
    }

    const ws = step6JeWorkspace;
    const d = _ensureStep6Draft();
    const { versions, activeVer, draftVer, activeSnap, isViewingFrozen } = _getAuditVersionMeta();
    const isFinalized = isRunFinalized();
    const repCurr = ws.reporting_currency || (appStatus && appStatus.reporting_currency) || "INR";
    const entries = ws.entries || [];
    const entities = ws.entities || [];

    if (step6ComposerMode === "TRANSACTIONAL" && entities.length > 0 && (!d.entity_scope || d.entity_scope === "GROUP" || !entities.includes(d.entity_scope))) {
        d.entity_scope = entities[0];
    }

    // Can add/edit if run isn't finalized AND either no versions exist yet (auto-starts v1.0) or viewing an active draft
    const canManageJEs = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_6.journal_entries");
    const canCompose = canManageJEs && !isFinalized && (versions.length === 0 || (draftVer !== null && Number(draftVer) === activeVer));

    const totalPnlImpact = activeSnap ? Number(activeSnap.net_pnl_impact || 0) : 0;
    const totalReclassVol = activeSnap ? Number(activeSnap.reclass_volume || 0) : 0;
    const healthChecks = (ws.health_checks && ws.health_checks.checks) || [];
    const scaleLbl = _step6ScaleLabel();
    const nativeCurr = _getEntityNativeCurrency(d.entity_scope);
    const fxRatesObj = (ws.entity_fx_rates && ws.entity_fx_rates[d.entity_scope]) || null;
    const canToggleScale = Boolean(activeDenominationFactor && activeDenominationFactor > 1.0);
    const scaleToggleBtnHtml = canToggleScale
        ? `<button type="button" onclick="toggleStep6InputScale()" class="px-2 py-0.5 rounded bg-slate-100 hover:bg-blue-50 text-kpmg-navy hover:text-kpmg-blue border border-slate-200 font-mono text-[10px] font-semibold transition cursor-pointer" title="Switch entry input scale between Display Denomination and Raw Units">Input: ${escapeHtml(scaleLbl)} ⇄</button>`
        : `<span class="font-mono text-[10px]">Amounts in ${escapeHtml(step6ComposerMode === "TRANSACTIONAL" ? nativeCurr : repCurr)} (${escapeHtml(scaleLbl)})</span>`;

    const presentationalScopeOptionsHtml = `
        <option value="GROUP" ${d.entity_scope === "GROUP" ? "selected" : ""}>Consolidated Group</option>
        ${entities.map(e => `<option value="${escapeHtml(e)}" ${d.entity_scope === e ? "selected" : ""}>${escapeHtml(e)}</option>`).join("")}
    `;
    const unitScopeOptionsHtml = entities.length > 0
        ? entities.map(e => {
            const ccy = (ws.entity_currencies && ws.entity_currencies[e]) || repCurr;
            return `<option value="${escapeHtml(e)}" ${d.entity_scope === e ? "selected" : ""}>${escapeHtml(e)} (${escapeHtml(ccy)})</option>`;
        }).join("")
        : `<option value="">No unit TB entities loaded</option>`;

    const txnAmtUnit = nativeCurr !== repCurr
        ? `${nativeCurr}${canToggleScale ? ' · ' + scaleLbl : ''}`
        : scaleLbl;
    const fxBannerHtml = (step6ComposerMode === "TRANSACTIONAL" && nativeCurr !== repCurr && fxRatesObj)
        ? `<span class="px-2 py-0.5 rounded bg-blue-50 border border-blue-200 text-kpmg-blue font-mono text-[10px]" title="Ind AS 21 Rates applied automatically -> Base ${escapeHtml(repCurr)} + Auto FCTR">FX ${escapeHtml(nativeCurr)}→${escapeHtml(repCurr)}: Cls ${Number(fxRatesObj.closing_rate || 1).toFixed(4)} · Avg ${Number(fxRatesObj.average_rate || 1).toFixed(4)} · Hist ${Number(fxRatesObj.historical_rate || 1).toFixed(4)}</span>`
        : "";

    let composerBodyHtml = "";
    if (!canCompose) {
        const msg = isFinalized
            ? "Consolidation run is finalized and locked. Unlock or branch a revision from Step 7 to make further entries."
            : (draftVer !== null
                ? `You are viewing a locked snapshot (${escapeHtml(activeSnap?.version_label || "Pre-Audit")}). Switch to Draft v${Number(draftVer)}.0 to add or edit entries.`
                : `All existing Post-Audit versions are frozen. Click "New Version" above to start Post-Audit v${versions.length}.0 (or click Clone / Reverse on any row below to auto-open it).`);
        composerBodyHtml = `
            <div class="p-4 rounded-lg bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-3 text-xs text-slate-700">
                <div class="flex items-center space-x-2">
                    <svg class="w-4 h-4 text-[#0D9488] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>
                    <span>${escapeHtml(msg)}</span>
                </div>
                ${!isFinalized && draftVer !== null ? `<button type="button" onclick="handleSelectAuditVersion(${Number(draftVer)})" class="h-7 px-3 rounded bg-kpmg-blue text-white text-[11px] font-semibold cursor-pointer btn-tactile">Go to Draft v${Number(draftVer)}.0</button>` : ""}
            </div>
        `;
    } else {
        const presMode = step6PresentationalMergeMode ? "CONSOLIDATE" : (step6PresentationalSplitMode ? "SPLIT" : "ONE_TO_ONE");
        const modeSwitchHtml = `
            <div class="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-slate-100">
                <div class="flex flex-wrap items-center gap-1.5">
                    <button type="button" onclick="setStep6ComposerMode('TRANSACTIONAL')"
                        class="px-3 py-1 rounded text-[11px] font-semibold transition cursor-pointer ${step6ComposerMode === 'TRANSACTIONAL' ? 'bg-kpmg-navy text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}">
                        Transactional Entry
                    </button>
                    <button type="button" onclick="setStep6ComposerMode('PRESENTATIONAL')"
                        class="px-3 py-1 rounded text-[11px] font-semibold transition cursor-pointer ${step6ComposerMode === 'PRESENTATIONAL' ? 'bg-[#0D9488] text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}">
                        Presentational Reclass
                    </button>
                    ${step6ComposerMode === "TRANSACTIONAL" ? `
                        <button type="button" onclick="toggleStep6SplitMode()"
                            class="ml-2 px-2.5 py-1 rounded text-[11px] font-semibold border border-slate-200 ${step6SplitMode ? 'bg-blue-50 text-kpmg-blue border-blue-200' : 'bg-white text-slate-600 hover:bg-slate-50'} transition cursor-pointer">
                            ${step6SplitMode ? '1-Row Mode' : '+ Split Line'}
                        </button>
                    ` : `
                        <div class="ml-2 inline-flex rounded border border-slate-200 overflow-hidden bg-white">
                            <button type="button" onclick="setStep6PresentationalMode('ONE_TO_ONE')"
                                class="px-2.5 py-1 text-[11px] font-semibold transition cursor-pointer ${presMode === 'ONE_TO_ONE' ? 'bg-teal-50 text-[#0D9488]' : 'text-slate-600 hover:bg-slate-50'}">
                                1-to-1
                            </button>
                            <button type="button" onclick="setStep6PresentationalMode('SPLIT')"
                                class="px-2.5 py-1 text-[11px] font-semibold border-l border-slate-200 transition cursor-pointer ${presMode === 'SPLIT' ? 'bg-teal-50 text-[#0D9488]' : 'text-slate-600 hover:bg-slate-50'}">
                                1 → Many Split
                            </button>
                            <button type="button" onclick="setStep6PresentationalMode('CONSOLIDATE')"
                                class="px-2.5 py-1 text-[11px] font-semibold border-l border-slate-200 transition cursor-pointer ${presMode === 'CONSOLIDATE' ? 'bg-teal-50 text-[#0D9488]' : 'text-slate-600 hover:bg-slate-50'}">
                                Many → 1 Merge
                            </button>
                        </div>
                    `}
                </div>
                <div class="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                    ${fxBannerHtml}
                    ${scaleToggleBtnHtml}
                    <span id="step6-scale-equiv-hint" class="font-mono text-[10px] text-slate-400"></span>
                    ${step6EditingEntryId ? `<span class="px-2 py-0.5 rounded bg-amber-100 text-amber-900 font-bold">Editing ${escapeHtml(step6EditingEntryId)}</span>` : ""}
                </div>
            </div>
        `;

        let fieldsHtml = "";
        if (step6ComposerMode === "PRESENTATIONAL" && step6PresentationalMergeMode) {
            const sLinesHtml = (d.source_lines || []).map((sl, idx) => `
                <div class="grid grid-cols-12 gap-2 items-center">
                    <div class="col-span-7">${_buildCoaPickerTriggerHtml(`psrc_${idx}`, sl.account_code, `Source ${idx + 1}: Move Out Of COA...`)}</div>
                    <div class="col-span-3">
                        <input type="number" step="0.01" min="0" value="${escapeHtml(sl.amount)}"
                            oninput="onStep6DraftFieldChange('psrc_amount', this.value, ${idx})"
                            placeholder="Amount (${escapeHtml(scaleLbl)})"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="col-span-2 flex items-center justify-end">
                        ${(d.source_lines.length > 2) ? `<button type="button" onclick="removeStep6SourceLine(${idx})" class="w-7 h-7 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50 cursor-pointer text-xs font-bold">&times;</button>` : ""}
                    </div>
                </div>
            `).join("");
            fieldsHtml = `
                <div class="grid grid-cols-1 lg:grid-cols-12 gap-2.5 items-end pt-2.5">
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Scope</label>
                        <select onchange="onStep6DraftFieldChange('entity_scope', this.value)"
                            class="w-full h-8 px-2 rounded border border-slate-300 bg-white text-xs font-semibold text-kpmg-navy">
                            ${presentationalScopeOptionsHtml}
                        </select>
                    </div>
                    <div class="lg:col-span-5">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Move Into (1 Target COA)</label>
                        ${_buildCoaPickerTriggerHtml("target", d.target_account_code, "Select target COA account...")}
                    </div>
                    <div class="lg:col-span-3">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Audit Ref</label>
                        <input type="text" value="${escapeHtml(d.audit_ref)}"
                            oninput="onStep6DraftFieldChange('audit_ref', this.value)"
                            placeholder="e.g. WP-206"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-2 flex justify-end">
                        <button type="button" onclick="addStep6SourceLine()"
                            class="h-8 px-2.5 rounded bg-white hover:bg-teal-50 text-[#0D9488] border border-teal-200 text-[11px] font-semibold cursor-pointer">
                            + Add Source
                        </button>
                    </div>
                </div>
                <div class="mt-2 space-y-2 p-2.5 rounded bg-teal-50/40 border border-teal-200/70">
                    ${sLinesHtml}
                </div>
                <div id="step6-reclass-preview-bar" class="hidden mt-2 px-3 py-1.5 rounded bg-teal-50/60 border border-teal-200"></div>
            `;
        } else if (step6ComposerMode === "PRESENTATIONAL" && step6PresentationalSplitMode) {
            const tLinesHtml = (d.target_lines || []).map((tl, idx) => `
                <div class="grid grid-cols-12 gap-2 items-center">
                    <div class="col-span-7">${_buildCoaPickerTriggerHtml(`ptgt_${idx}`, tl.account_code, `Target ${idx + 1}: Move Into COA...`)}</div>
                    <div class="col-span-3">
                        <input type="number" step="0.01" min="0" value="${escapeHtml(tl.amount)}"
                            oninput="onStep6DraftFieldChange('ptgt_amount', this.value, ${idx})"
                            placeholder="Amount (${escapeHtml(scaleLbl)})"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="col-span-2 flex items-center justify-end">
                        ${(d.target_lines.length > 2) ? `<button type="button" onclick="removeStep6TargetLine(${idx})" class="w-7 h-7 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50 cursor-pointer text-xs font-bold">&times;</button>` : ""}
                    </div>
                </div>
            `).join("");
            fieldsHtml = `
                <div class="grid grid-cols-1 lg:grid-cols-12 gap-2.5 items-end pt-2.5">
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Scope</label>
                        <select onchange="onStep6DraftFieldChange('entity_scope', this.value)"
                            class="w-full h-8 px-2 rounded border border-slate-300 bg-white text-xs font-semibold text-kpmg-navy">
                            ${presentationalScopeOptionsHtml}
                        </select>
                    </div>
                    <div class="lg:col-span-5">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Move Out Of (1 Source COA)</label>
                        ${_buildCoaPickerTriggerHtml("source", d.source_account_code, "Select source COA account...")}
                    </div>
                    <div class="lg:col-span-3">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Audit Ref</label>
                        <input type="text" value="${escapeHtml(d.audit_ref)}"
                            oninput="onStep6DraftFieldChange('audit_ref', this.value)"
                            placeholder="e.g. WP-205"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-2 flex justify-end">
                        <button type="button" onclick="addStep6TargetLine()"
                            class="h-8 px-2.5 rounded bg-white hover:bg-teal-50 text-[#0D9488] border border-teal-200 text-[11px] font-semibold cursor-pointer">
                            + Add Target
                        </button>
                    </div>
                </div>
                <div class="mt-2 space-y-2 p-2.5 rounded bg-teal-50/40 border border-teal-200/70">
                    ${tLinesHtml}
                </div>
                <div id="step6-reclass-preview-bar" class="hidden mt-2 px-3 py-1.5 rounded bg-teal-50/60 border border-teal-200"></div>
            `;
        } else if (step6ComposerMode === "PRESENTATIONAL") {
            fieldsHtml = `
                <div class="grid grid-cols-1 lg:grid-cols-12 gap-2.5 items-end pt-2.5">
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Scope</label>
                        <select onchange="onStep6DraftFieldChange('entity_scope', this.value)"
                            class="w-full h-8 px-2 rounded border border-slate-300 bg-white text-xs font-semibold text-kpmg-navy">
                            ${presentationalScopeOptionsHtml}
                        </select>
                    </div>
                    <div class="lg:col-span-3">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Move Out Of (Source COA)</label>
                        ${_buildCoaPickerTriggerHtml("source", d.source_account_code, "Select source COA account...")}
                    </div>
                    <div class="lg:col-span-3">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Move Into (Target COA)</label>
                        ${_buildCoaPickerTriggerHtml("target", d.target_account_code, "Select target COA account...")}
                    </div>
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Amount (${escapeHtml(scaleLbl)})</label>
                        <div class="flex items-center space-x-1">
                            <input type="number" step="0.01" min="0" value="${escapeHtml(d.amount)}"
                                oninput="onStep6DraftFieldChange('amount', this.value)"
                                placeholder="0.00"
                                class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                            <button type="button" onclick="applyStep6FullBalanceMove()"
                                class="h-8 px-2 rounded bg-teal-50 hover:bg-teal-100 text-[#0D9488] border border-teal-200 text-[10px] font-bold shrink-0 cursor-pointer"
                                title="Move 100% of current Source account balance">
                                Full Bal
                            </button>
                        </div>
                    </div>
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Audit Ref</label>
                        <input type="text" value="${escapeHtml(d.audit_ref)}"
                            oninput="onStep6DraftFieldChange('audit_ref', this.value)"
                            placeholder="e.g. WP-204"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                </div>
                <div id="step6-reclass-preview-bar" class="hidden mt-2 px-3 py-1.5 rounded bg-teal-50/60 border border-teal-200"></div>
            `;
        } else if (step6SplitMode) {
            const splitRowsHtml = (d.split_lines || []).map((ln, idx) => `
                <div class="grid grid-cols-12 gap-2 items-center">
                    <div class="col-span-6">${_buildCoaPickerTriggerHtml(`split_${idx}`, ln.account_code, `Line ${idx + 1}: Select ${d.entity_scope} TB account...`)}</div>
                    <div class="col-span-2">
                        <input type="number" step="0.01" min="0" value="${escapeHtml(ln.debit)}"
                            oninput="onStep6DraftFieldChange('debit', this.value, ${idx})"
                            placeholder="Debit (${escapeHtml(txnAmtUnit)})"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="col-span-2">
                        <input type="number" step="0.01" min="0" value="${escapeHtml(ln.credit)}"
                            oninput="onStep6DraftFieldChange('credit', this.value, ${idx})"
                            placeholder="Credit (${escapeHtml(txnAmtUnit)})"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="col-span-2 flex items-center justify-end space-x-1">
                        ${(d.split_lines.length > 2) ? `<button type="button" onclick="removeStep6SplitLine(${idx})" class="w-7 h-7 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50 cursor-pointer text-xs font-bold">&times;</button>` : ""}
                    </div>
                </div>
            `).join("");
            fieldsHtml = `
                <div class="grid grid-cols-1 lg:grid-cols-12 gap-2.5 pt-2.5">
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Unit TB Entity</label>
                        <select onchange="onStep6DraftFieldChange('entity_scope', this.value)"
                            class="w-full h-8 px-2 rounded border border-slate-300 bg-white text-xs font-semibold text-kpmg-navy">
                            ${unitScopeOptionsHtml}
                        </select>
                    </div>
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Audit Ref</label>
                        <input type="text" value="${escapeHtml(d.audit_ref)}"
                            oninput="onStep6DraftFieldChange('audit_ref', this.value)"
                            placeholder="e.g. Case A / WP-12"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-8 flex items-end justify-end">
                        <button type="button" onclick="addStep6SplitLine()"
                            class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 text-kpmg-navy border border-slate-300 text-[11px] font-semibold cursor-pointer">
                            + Add Account Line
                        </button>
                    </div>
                </div>
                <div class="mt-2.5 space-y-2 p-2.5 rounded bg-slate-50/70 border border-slate-200">
                    ${splitRowsHtml}
                    <div id="step6-split-balance-bar" class="pt-1.5 border-t border-slate-200 flex flex-wrap items-center justify-end gap-4"></div>
                </div>
                <div id="step6-trans-preview-bar" class="hidden mt-2 px-3 py-1.5 rounded bg-blue-50/60 border border-blue-200"></div>
            `;
        } else {
            fieldsHtml = `
                <div class="grid grid-cols-1 lg:grid-cols-12 gap-2 items-end pt-2.5">
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Unit TB Entity</label>
                        <select onchange="onStep6DraftFieldChange('entity_scope', this.value)"
                            class="w-full h-8 px-2 rounded border border-slate-300 bg-white text-xs font-semibold text-kpmg-navy">
                            ${unitScopeOptionsHtml}
                        </select>
                    </div>
                    <div class="lg:col-span-3">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Debit TB Account (Dr.)</label>
                        ${_buildCoaPickerTriggerHtml("debit", d.debit_account_code, `Select ${d.entity_scope || ''} Debit TB line...`)}
                    </div>
                    <div class="lg:col-span-1">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Dr (${escapeHtml(txnAmtUnit)})</label>
                        <input type="number" step="0.01" min="0" value="${escapeHtml(d.debit_amount)}"
                            oninput="onStep6DraftFieldChange('debit_amount', this.value)"
                            placeholder="0.00"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-3">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Credit TB Account (Cr.)</label>
                        ${_buildCoaPickerTriggerHtml("credit", d.credit_account_code, `Select ${d.entity_scope || ''} Credit TB line...`)}
                    </div>
                    <div class="lg:col-span-1">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Cr (${escapeHtml(txnAmtUnit)})</label>
                        <input id="step6-je-credit-amt" type="number" step="0.01" min="0" value="${escapeHtml(d.credit_amount)}"
                            oninput="onStep6DraftFieldChange('credit_amount', this.value)"
                            placeholder="0.00"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs font-mono text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Audit Ref</label>
                        <input type="text" value="${escapeHtml(d.audit_ref)}"
                            oninput="onStep6DraftFieldChange('audit_ref', this.value)"
                            placeholder="e.g. WP-104"
                            class="w-full h-8 px-2 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                </div>
                <div id="step6-trans-preview-bar" class="hidden mt-2 px-3 py-1.5 rounded bg-blue-50/60 border border-blue-200"></div>
            `;
        }

        composerBodyHtml = `
            <div class="p-3.5 rounded-lg bg-white border border-kpmg-border shadow-2xs space-y-2.5">
                ${modeSwitchHtml}
                ${fieldsHtml}
                <div class="grid grid-cols-1 lg:grid-cols-12 gap-2 items-end pt-1">
                    <div class="lg:col-span-2">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Entered By *</label>
                        <input type="text" value="${escapeHtml(d.created_by)}"
                            oninput="onStep6DraftFieldChange('created_by', this.value)"
                            placeholder="Your name"
                            class="w-full h-8 px-2.5 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-8">
                        <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Audit Rationale / Narration *</label>
                        <input type="text" value="${escapeHtml(d.rationale)}"
                            oninput="onStep6DraftFieldChange('rationale', this.value)"
                            placeholder="Explain why this entry or reclassification is required..."
                            class="w-full h-8 px-2.5 rounded border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                    </div>
                    <div class="lg:col-span-2 flex items-center justify-end space-x-1.5">
                        ${step6EditingEntryId ? `<button type="button" onclick="cancelStep6Edit()" class="h-8 px-2.5 rounded bg-white hover:bg-slate-50 text-slate-600 border border-slate-300 text-xs font-semibold cursor-pointer">Cancel</button>` : ""}
                        <button id="btn-step6-save-je" type="button" onclick="saveStep6JournalEntry()"
                            class="h-8 px-3.5 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition shadow-xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                            ${step6EditingEntryId ? "Update Entry" : "Post Entry"}
                        </button>
                    </div>
                </div>
                <div id="step6-je-checks-strip" class="flex flex-wrap items-center gap-1.5 pt-1 border-t border-slate-100"></div>
            </div>
        `;
    }

    const qJe = (step6JeSearchQuery || "").trim().toLowerCase();
    const filteredEntries = entries.filter(e => {
        if (step6JeTypeFilter !== "ALL" && e.entry_type !== step6JeTypeFilter) return false;
        if (step6JeVersionFilter !== "ALL" && String(e.version) !== String(step6JeVersionFilter)) return false;
        if (qJe) {
            const hay = [
                e.entry_id,
                e.created_by,
                e.audit_ref,
                e.rationale,
                e.entity_scope,
                e.actual_currency || "",
                ...(e.lines || []).map(l => `${l.account_code} ${l.local_account_code || ""} ${l.account_description}`),
            ].join(" ").toLowerCase();
            if (!hay.includes(qJe)) return false;
        }
        return true;
    });

    const ledgerRowsHtml = filteredEntries.length === 0
        ? `<tr><td colspan="9" class="p-8 text-center text-xs text-slate-400">${entries.length === 0 ? 'No journal entries recorded yet. Pre-Audit Consolidated TB and all 5 Step 7 Statements remain untouched until the first entry is posted.' : 'No entries match your active filters/search.'}</td></tr>`
        : filteredEntries.slice().reverse().map(je => {
            const typeBadge = je.entry_type === "PRESENTATIONAL"
                ? `<span class="px-1.5 py-0.5 rounded bg-teal-50 text-[#0D9488] border border-teal-200 text-[10px] font-semibold">Presentational</span>`
                : `<span class="px-1.5 py-0.5 rounded bg-blue-50 text-kpmg-blue border border-blue-200 text-[10px] font-semibold">Transactional</span>`;
            const revTot = Number(je.reversed_amount_total || 0);
            const origMag = Number(je.original_magnitude || 0);
            const partialBadge = (!je.reversed_by_entry_id && revTot > 0.009)
                ? `<div class="mt-0.5"><span class="font-mono text-[9px] px-1 py-0.2 rounded bg-amber-50 text-amber-800 border border-amber-200">Part Rev ${formatNum(revTot)}/${formatNum(origMag)}</span></div>`
                : "";
            const verBadge = `<span class="font-mono text-[10px] px-1.5 py-0.5 rounded ${je.status === 'DRAFT' ? 'bg-amber-50 text-amber-800 border border-amber-200' : 'bg-slate-100 text-slate-600 border border-slate-200'}">v${Number(je.version)}.0 ${je.status === 'DRAFT' ? 'Draft' : (je.status === 'REVERSED' ? 'Reversed' : 'Locked')}</span>`;
            const jeCurr = je.actual_currency || repCurr;
            const hasFx = je.entry_type === "TRANSACTIONAL" && jeCurr !== repCurr;
            const scopeDisplay = je.entity_scope === "GROUP"
                ? "Group"
                : `${je.entity_scope}${je.actual_currency ? ` (${je.actual_currency})` : ""}`;

            const linesHtml = (je.lines || []).map(ln => {
                const isDr = Number(ln.debit || 0) > 0;
                const localTag = ln.local_account_code && ln.local_account_code !== ln.account_code
                    ? `<span class="text-[9px] font-mono text-slate-400">[Local ${escapeHtml(ln.local_account_code)}]</span> `
                    : "";
                const isFctr = Boolean(ln.is_fctr_plug || ln.is_auto_fctr);
                const fctrTag = isFctr
                    ? ` <span class="px-1 py-0.2 rounded bg-amber-50 text-amber-800 border border-amber-200 text-[9px] font-mono font-semibold">FCTR Auto</span>`
                    : "";
                const fxTag = (hasFx && ln.fx_rate_type && !isFctr)
                    ? ` <span class="text-[9px] font-mono text-slate-400">@ ${Number(ln.fx_rate || 1).toFixed(4)} ${escapeHtml(ln.fx_rate_type)}</span>`
                    : "";
                return `
                    <div class="flex items-center justify-between gap-2 text-[11px] leading-snug ${isDr ? '' : 'pl-3 text-slate-600'}">
                        <div class="min-w-0 truncate" title="${escapeHtml(ln.coa_rollup_path || '')}">
                            ${localTag}<span class="font-mono font-bold text-kpmg-navy">${escapeHtml(ln.account_code)}</span>
                            <span>${escapeHtml(ln.account_description)}</span>
                            <span class="text-[9px] text-slate-400 ml-1">${isDr ? 'Dr.' : 'Cr.'}</span>${fctrTag}${fxTag}
                        </div>
                    </div>
                `;
            }).join("");

            const drListHtml = (je.lines || []).map(ln => {
                const baseDr = Number(ln.debit || 0);
                const actDr = Number(ln.actual_debit || 0);
                if (baseDr <= 0 && actDr <= 0) return `<div class="font-mono text-[11px] text-slate-300">—</div>`;
                if (hasFx && !(ln.is_fctr_plug || ln.is_auto_fctr) && actDr > 0) {
                    return `<div class="font-mono text-[11px] leading-tight"><span class="text-kpmg-navy font-semibold">${formatNum(baseDr)}</span> <span class="text-[9px] text-slate-400">${escapeHtml(repCurr)}</span><span class="text-[9px] text-kpmg-blue ml-1">(${formatNum(actDr)} ${escapeHtml(jeCurr)})</span></div>`;
                }
                return `<div class="font-mono text-[11px] text-kpmg-navy font-semibold">${formatNum(baseDr)}${hasFx ? ` <span class="text-[9px] text-slate-400">${escapeHtml(repCurr)}</span>` : ''}</div>`;
            }).join("");

            const crListHtml = (je.lines || []).map(ln => {
                const baseCr = Number(ln.credit || 0);
                const actCr = Number(ln.actual_credit || 0);
                if (baseCr <= 0 && actCr <= 0) return `<div class="font-mono text-[11px] text-slate-300">—</div>`;
                if (hasFx && !(ln.is_fctr_plug || ln.is_auto_fctr) && actCr > 0) {
                    return `<div class="font-mono text-[11px] leading-tight"><span class="text-kpmg-navy font-semibold">${formatNum(baseCr)}</span> <span class="text-[9px] text-slate-400">${escapeHtml(repCurr)}</span><span class="text-[9px] text-kpmg-blue ml-1">(${formatNum(actCr)} ${escapeHtml(jeCurr)})</span></div>`;
                }
                return `<div class="font-mono text-[11px] text-kpmg-navy font-semibold">${formatNum(baseCr)}${hasFx ? ` <span class="text-[9px] text-slate-400">${escapeHtml(repCurr)}</span>` : ''}</div>`;
            }).join("");

            const cloneBtnHtml = !isFinalized
                ? `<button type="button" onclick="cloneStep6Entry('${escapeHtml(je.entry_id)}')" class="px-2 py-0.5 rounded bg-white hover:bg-blue-50 border border-slate-200 text-[10px] font-semibold text-kpmg-blue cursor-pointer" title="Clone this entry into active Draft Composer">Clone</button>`
                : "";
            let actionsHtml = `<div class="flex items-center justify-end space-x-1">${cloneBtnHtml}<span class="text-[10px] text-slate-400 font-mono">Locked</span></div>`;
            if (!je.is_locked) {
                actionsHtml = `
                    <div class="flex items-center justify-end space-x-1">
                        ${cloneBtnHtml}
                        <button type="button" onclick="startEditStep6Entry('${escapeHtml(je.entry_id)}')" class="px-2 py-0.5 rounded bg-white hover:bg-slate-100 border border-slate-200 text-[10px] font-semibold text-kpmg-navy cursor-pointer">Edit</button>
                        <button type="button" onclick="deleteStep6Entry('${escapeHtml(je.entry_id)}')" class="px-2 py-0.5 rounded bg-white hover:bg-rose-50 border border-slate-200 text-[10px] font-semibold text-rose-700 cursor-pointer">Delete</button>
                    </div>
                `;
            } else if (je.can_reverse) {
                actionsHtml = `<div class="flex items-center justify-end space-x-1">${cloneBtnHtml}<button type="button" onclick="reverseStep6Entry('${escapeHtml(je.entry_id)}')" class="px-2 py-0.5 rounded bg-amber-50 hover:bg-amber-100 border border-amber-200 text-[10px] font-semibold text-amber-900 cursor-pointer">Reverse</button></div>`;
            } else if (je.reversed_by_entry_id) {
                actionsHtml = `<div class="flex items-center justify-end space-x-1">${cloneBtnHtml}<span class="text-[10px] font-mono text-slate-500">Rev by ${escapeHtml(je.reversed_by_entry_id)}</span></div>`;
            }

            return `
                <tr class="hover:bg-slate-50/70 border-b border-slate-100 align-top">
                    <td class="py-2 px-2.5 text-xs font-mono font-bold text-kpmg-navy whitespace-nowrap">
                        <div>${escapeHtml(je.entry_id)}</div>
                        <div class="mt-0.5">${verBadge}</div>
                        ${partialBadge}
                    </td>
                    <td class="py-2 px-2.5 whitespace-nowrap">${typeBadge}</td>
                    <td class="py-2 px-2.5 text-[11px] font-semibold text-slate-700 whitespace-nowrap">${escapeHtml(scopeDisplay)}</td>
                    <td class="py-2 px-2.5 min-w-[260px] space-y-0.5">${linesHtml}</td>
                    <td class="py-2 px-2.5 text-right space-y-0.5 whitespace-nowrap">${drListHtml}</td>
                    <td class="py-2 px-2.5 text-right space-y-0.5 whitespace-nowrap">${crListHtml}</td>
                    <td class="py-2 px-2.5 text-[11px] text-slate-700 whitespace-nowrap">
                        <div class="font-semibold text-kpmg-navy">${escapeHtml(je.created_by)}</div>
                        <div class="text-[10px] font-mono text-slate-400">${escapeHtml(je.created_at)}</div>
                    </td>
                    <td class="py-2 px-2.5 text-xs text-slate-700 max-w-[260px]">
                        ${je.audit_ref ? `<span class="text-[10px] font-mono px-1 py-0.2 rounded bg-slate-100 text-slate-600 mr-1">${escapeHtml(je.audit_ref)}</span>` : ""}
                        <span>${escapeHtml(je.rationale)}</span>
                    </td>
                    <td class="py-2 px-2.5 text-right whitespace-nowrap">${actionsHtml}</td>
                </tr>
            `;
        }).join("");

    const healthStripHtml = healthChecks.length > 0
        ? `<div class="flex flex-wrap items-center gap-2 px-3 py-2 rounded-lg bg-slate-50 border border-slate-200">
               <span class="text-[10px] font-bold text-kpmg-navy uppercase tracking-wider">Tie-Out Health:</span>
               ${healthChecks.map(hc => {
                   const cls = hc.status === "PASS" ? "bg-emerald-50 text-emerald-800 border-emerald-200" : (hc.status === "WARN" ? "bg-amber-50 text-amber-800 border-amber-200" : "bg-rose-50 text-rose-700 border-rose-200");
                   const icon = hc.status === "PASS" ? "✓" : (hc.status === "WARN" ? "!" : "×");
                   return `<span class="inline-flex items-center space-x-1 px-2 py-0.5 rounded border text-[10px] font-medium ${cls}"><strong>${icon}</strong><span>${escapeHtml(hc.label)}:</span><span class="font-mono">${escapeHtml(hc.detail)}</span></span>`;
               }).join("")}
           </div>`
        : "";

    const postVersions = versions.filter(v => Number(v.version_num) >= 1);
    const verFilterOpts = postVersions.map(v => `<option value="${Number(v.version_num)}" ${String(step6JeVersionFilter) === String(v.version_num) ? 'selected' : ''}>v${Number(v.version_num)}.0</option>`).join("");

    container.innerHTML = `
        <div class="space-y-3 w-full">
            <div class="flex flex-wrap items-center justify-between gap-3 border-b border-kpmg-border pb-2.5">
                <div>
                    <h3 class="font-bold text-base text-kpmg-navy">Audit Journal Entries &amp; Reclassifications</h3>
                    <p class="text-xs text-kpmg-muted">Record post-close Transactional adjustments (unit TB in native currency with Ind AS 21 FX &amp; FCTR) or Presentational COA moves. Posting the first entry locks Pre-Audit and creates Post-Audit v1.0.</p>
                </div>
                <div class="flex flex-wrap items-center gap-2.5 text-xs font-mono">
                    <div class="px-2.5 py-1 rounded bg-slate-50 border border-slate-200"><span class="text-slate-500">Entries:</span> <strong class="text-kpmg-navy">${entries.length}</strong></div>
                    <div class="px-2.5 py-1 rounded bg-blue-50/70 border border-blue-200"><span class="text-slate-500">Net P&amp;L Impact:</span> <strong class="text-kpmg-blue">${totalPnlImpact >= 0 ? '+' : ''}${formatNum(totalPnlImpact)}</strong></div>
                    <div class="px-2.5 py-1 rounded bg-teal-50/70 border border-teal-200"><span class="text-slate-500">Reclass Volume:</span> <strong class="text-[#0D9488]">${formatNum(totalReclassVol)}</strong></div>
                </div>
            </div>

            ${healthStripHtml}
            ${composerBodyHtml}

            <div class="border border-kpmg-border rounded-lg bg-white shadow-2xs overflow-hidden">
                <div class="px-3 py-2 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
                    <span class="text-xs font-bold text-kpmg-navy">Journal Entry Audit Ledger</span>
                    <div class="flex flex-wrap items-center gap-2">
                        <input type="text" id="step6-je-search-input" value="${escapeHtml(step6JeSearchQuery)}"
                            oninput="step6JeSearchQuery = this.value; renderStep6(document.getElementById('step-content')); const el=document.getElementById('step6-je-search-input'); if(el){el.focus(); el.selectionStart=el.selectionEnd=el.value.length;}"
                            placeholder="Search ID, account, ref, author..."
                            class="h-7 w-44 px-2.5 rounded bg-white border border-slate-300 text-[11px] font-mono focus:outline-none focus:ring-1 focus:ring-kpmg-blue">
                        <select onchange="step6JeTypeFilter = this.value; renderStep6(document.getElementById('step-content'));"
                            class="h-7 px-2 rounded bg-white border border-slate-300 text-[11px] font-semibold text-kpmg-navy">
                            <option value="ALL" ${step6JeTypeFilter === 'ALL' ? 'selected' : ''}>All Types</option>
                            <option value="TRANSACTIONAL" ${step6JeTypeFilter === 'TRANSACTIONAL' ? 'selected' : ''}>Transactional Only</option>
                            <option value="PRESENTATIONAL" ${step6JeTypeFilter === 'PRESENTATIONAL' ? 'selected' : ''}>Presentational Only</option>
                        </select>
                        <select onchange="step6JeVersionFilter = this.value; renderStep6(document.getElementById('step-content'));"
                            class="h-7 px-2 rounded bg-white border border-slate-300 text-[11px] font-semibold text-kpmg-navy">
                            <option value="ALL" ${step6JeVersionFilter === 'ALL' ? 'selected' : ''}>All Versions</option>
                            ${verFilterOpts}
                        </select>
                    </div>
                </div>
                <div class="overflow-x-auto max-h-[380px]">
                    <table class="fin-table min-w-full">
                        <thead class="sticky top-0 bg-slate-100 z-10 text-[11px] font-bold text-kpmg-navy border-b border-slate-200">
                            <tr>
                                <th class="text-left py-2 px-2.5">Entry ID</th>
                                <th class="text-left py-2 px-2.5">Type</th>
                                <th class="text-left py-2 px-2.5">Scope</th>
                                <th class="text-left py-2 px-2.5">Accounts &amp; Rollup</th>
                                <th class="text-right py-2 px-2.5">Debit</th>
                                <th class="text-right py-2 px-2.5">Credit</th>
                                <th class="text-left py-2 px-2.5">Entered By</th>
                                <th class="text-left py-2 px-2.5">Rationale</th>
                                <th class="text-right py-2 px-2.5">Actions</th>
                            </tr>
                        </thead>
                        <tbody>${ledgerRowsHtml}</tbody>
                    </table>
                </div>
            </div>
        </div>
    `;
    if (canCompose) _refreshStep6ValidationUi();
}

// ============================================================================
// STEP 7: FINANCIAL STATEMENTS
// ============================================================================
let statementsData = null;
let cashFlowData = null;
let currentStatementTab = 'BS'; // 'BS' | 'PL' | 'CFS' | 'SOCIE' | 'DISCLOSURES'
let step7NotesStatusMap = {};
const STATEMENT_TAB_INDEX = { BS: 0, PL: 1, CFS: 2, SOCIE: 3, DISCLOSURES: 4 };
let step7ShellSig = null;
let lastStatementTabIndex = 0;
let _auditSealMetaRegistry = {};

function closeCfsCompanyFormatPopover() {
    const pop = document.getElementById("cfs-company-format-popover");
    if (pop) pop.classList.add("hidden");
}

function toggleCfsCompanyFormatPopover(e) {
    if (e) e.stopPropagation();
    closeAuditSealPopover();
    const pop = document.getElementById("cfs-company-format-popover");
    if (!pop) return;
    const willOpen = pop.classList.contains("hidden");
    if (willOpen) {
        _syncCfsTemplateToolbar();
        pop.classList.remove("hidden");
    } else {
        pop.classList.add("hidden");
    }
}

function closeAuditSealPopover() {
    const pop = document.getElementById("audit-seal-floating-popover");
    if (pop) {
        pop.classList.add("hidden");
        pop.dataset.activeKey = "";
    }
}

function closeStep7Popovers() {
    closeCfsCompanyFormatPopover();
    closeAuditSealPopover();
    if (typeof closeDisclosuresDropdown === 'function') closeDisclosuresDropdown();
    if (typeof closeSlashPalette === 'function') closeSlashPalette();
    if (typeof closeTokenChipInspector === 'function') closeTokenChipInspector();
}

function toggleAuditSealPopover(e, metaKey) {
    if (e) e.stopPropagation();
    closeCfsCompanyFormatPopover();
    const meta = _auditSealMetaRegistry[metaKey];
    const btn = e && e.currentTarget ? e.currentTarget : null;
    if (!meta || !btn) return;

    let pop = document.getElementById("audit-seal-floating-popover");
    if (!pop) {
        pop = document.createElement("div");
        pop.id = "audit-seal-floating-popover";
        pop.className = "hidden fixed z-[90] w-72 popover-menu-spring p-3 text-xs select-text";
        document.body.appendChild(pop);
    }

    if (!pop.classList.contains("hidden") && pop.dataset.activeKey === metaKey) {
        closeAuditSealPopover();
        return;
    }

    pop.dataset.activeKey = metaKey;
    pop.innerHTML = `
        <div class="flex items-center justify-between gap-2 pb-2 mb-2 border-b border-slate-100">
            <div class="flex items-center space-x-1.5">
                <span class="w-2 h-2 rounded-full bg-[#D4AF37]"></span>
                <span class="font-bold text-[#0F766E] text-[11px] uppercase tracking-wide">Locked by Auditor</span>
            </div>
            <span class="font-mono text-[10px] text-slate-400">${escapeHtml(meta.lockedAt || "")}</span>
        </div>
        <div class="space-y-1 text-[11px] text-slate-700">
            <div><span class="text-slate-400">Sealed by:</span> <strong class="text-kpmg-navy">${escapeHtml(meta.lockedBy || "Auditor")}</strong></div>
            ${meta.lockComment ? `<p class="text-slate-600 bg-teal-50/60 border border-teal-100 rounded-lg px-2.5 py-1.5 leading-relaxed">&ldquo;${escapeHtml(meta.lockComment)}&rdquo;</p>` : `<p class="text-slate-400 italic">Official permanent audit baseline.</p>`}
        </div>
    `;

    pop.classList.remove("hidden");
    const rect = btn.getBoundingClientRect();
    const popW = pop.offsetWidth || 288;
    const popH = pop.offsetHeight || 120;
    const left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.right - popW));
    const spaceBelow = window.innerHeight - rect.bottom;
    const top = spaceBelow >= popH + 12 ? (rect.bottom + 6) : Math.max(12, rect.top - popH - 6);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
}

function _buildCommentsGhostBtnHtml({ runId, count = 0, sizeClass = "w-8 h-8", iconClass = "w-4 h-4", idAttr = "", stopPropagation = false }) {
    if (!runId) return "";
    const n = Number(count || 0);
    const idStr = idAttr ? `id="${escapeHtml(idAttr)}"` : "";
    const stopStr = stopPropagation ? "event.stopPropagation(); " : "";
    const badgeCls = sizeClass === "w-7 h-7"
        ? "step7-comment-badge absolute -top-0.5 -right-0.5 min-w-[14px] h-[14px] px-0.5 rounded-full bg-kpmg-blue text-white font-mono text-[9px] font-bold flex items-center justify-center leading-none shadow-xs"
        : "step7-comment-badge absolute top-0.5 right-0.5 min-w-[14px] h-[14px] px-0.5 rounded-full bg-kpmg-blue text-white font-mono text-[9px] font-bold flex items-center justify-center leading-none shadow-xs";
    return `
        <button type="button" ${idStr} onclick="${stopStr}openRunCommentsDrawer('${escapeHtml(runId)}')"
            class="${sizeClass} shrink-0 rounded text-slate-500 hover:text-kpmg-navy hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
            title="Audit &amp; Review Comments${n > 0 ? ` (${n})` : ''}">
            <svg class="${iconClass}" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-5 5v-5z"/>
            </svg>
            <span class="${badgeCls} ${n > 0 ? '' : 'hidden'}">${n}</span>
        </button>
    `;
}

function _buildAuditLockGhostBtnHtml({
    runId,
    runName = "",
    isFinalized = false,
    isAuditLocked = false,
    lockedBy = "",
    lockedAt = "",
    lockComment = "",
    sizeClass = "w-8 h-8",
    iconClass = "w-4 h-4",
    idAttr = "",
    metaKey = "",
    stopPropagation = false,
}) {
    if (!runId) return "";
    const idStr = idAttr ? `id="${escapeHtml(idAttr)}"` : "";
    const stopStr = stopPropagation ? "event.stopPropagation(); " : "";
    const safeRunId = escapeHtml(runId);
    const safeRunName = escapeHtml(runName || runId);

    if (isAuditLocked) {
        const key = metaKey || `seal_${runId}`;
        _auditSealMetaRegistry[key] = {
            lockedBy: lockedBy || "Auditor",
            lockedAt: lockedAt || "",
            lockComment: lockComment || "",
        };
        return `
            <button type="button" ${idStr} data-audit-seal-btn="true" data-lock-state="AUDITOR"
                onclick="${stopStr}toggleAuditSealPopover(event, '${escapeHtml(key)}')"
                class="${sizeClass} shrink-0 rounded ghost-lock-auditor transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
                title="Locked by Auditor (${escapeHtml(lockedBy || 'Auditor')}) — Click for Seal Details">
                <svg class="${iconClass}" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/>
                </svg>
                <span class="absolute top-1 right-1 w-1.5 h-1.5 rounded-full bg-[#D4AF37] ring-1 ring-white"></span>
            </button>
        `;
    }

    if (isFinalized) {
        return `
            <button type="button" ${idStr} data-lock-state="EDITOR"
                onclick="${stopStr}openAuditLockModal('${safeRunId}', '${safeRunName}')"
                class="${sizeClass} shrink-0 rounded ghost-lock-editor transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
                title="Locked by Editor (Finish pressed) — Click to apply Auditor Seal">
                <svg class="${iconClass}" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/>
                </svg>
                <span class="absolute top-1 right-1 w-1.5 h-1.5 rounded-full bg-kpmg-blue ring-1 ring-white"></span>
            </button>
        `;
    }

    return `
        <button type="button" ${idStr} data-lock-state="UNLOCKED"
            onclick="${stopStr}openAuditLockModal('${safeRunId}', '${safeRunName}')"
            class="${sizeClass} shrink-0 rounded ghost-lock-unlocked transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
            title="Unlocked (Draft) — Click to apply Official Audit Lock Seal">
            <svg class="${iconClass}" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z"/>
            </svg>
        </button>
    `;
}

function _buildCfsCompanyFormatControlHtml() {
    const dotHidden = cfsWorkspace.hasCompanyTemplate ? "" : "hidden";
    return `
        <div class="relative inline-flex items-center" id="cfs-company-format-container">
            <button type="button" id="btn-cfs-company-format" onclick="toggleCfsCompanyFormatPopover(event)"
                class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-navy hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
                title="Company Cash Flow Format Options">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10"/>
                </svg>
                <span id="cfs-template-saved-dot" class="${dotHidden} absolute top-1 right-1 w-1.5 h-1.5 rounded-full bg-emerald-500 ring-1 ring-white"></span>
            </button>
            <div id="cfs-company-format-popover"
                class="hidden absolute right-0 top-full mt-1.5 w-60 popover-menu-spring py-1.5 z-50 text-xs select-none">
                <div class="px-3 py-1.5 text-[10px] font-bold text-slate-400 uppercase tracking-wider">Company Format</div>
                <div class="space-y-0.5 px-1">
                    <button type="button" id="btn-cfs-save-template" onclick="saveCfsAsCompanyTemplate()"
                        class="w-full text-left px-2.5 py-2 rounded-lg flex items-center space-x-2 text-xs font-medium text-kpmg-navy hover:bg-blue-50 hover:text-kpmg-blue transition cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                        title="Save this Cash Flow layout to Company Profile for future runs (past runs are never altered)">
                        <svg class="w-3.5 h-3.5 text-kpmg-blue shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 7H5a2 2 0 00-2 2v9a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-3m-1 4l-3 3m0 0l-3-3m3 3V4"/>
                        </svg>
                        <span id="lbl-cfs-save-template">Save Company Format</span>
                    </button>
                    <button type="button" id="btn-cfs-reload-template" onclick="reloadCfsFromCompanyTemplate()"
                        class="hidden w-full text-left px-2.5 py-2 rounded-lg flex items-center space-x-2 text-xs font-medium text-slate-700 hover:bg-slate-50 hover:text-kpmg-navy transition cursor-pointer"
                        title="Reload the saved Company Profile Cash Flow format into this run (keeps this run's numbers)">
                        <svg class="w-3.5 h-3.5 text-slate-500 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/>
                        </svg>
                        <span>Reload Company Format</span>
                    </button>
                </div>
            </div>
        </div>
    `;
}

function switchStatementTab(tab) {
    if (typeof hideFormula === 'function') hideFormula();
    closeStep7Popovers();
    const prevIdx = STATEMENT_TAB_INDEX[currentStatementTab] ?? 0;
    currentStatementTab = tab;
    lastStatementTabIndex = prevIdx;
    const el = document.getElementById("step-content");
    if (el) renderStep7(el, { animateBody: true, fromTabIdx: prevIdx });
}

async function refreshStep7NotesStatusMap() {
    try {
        const res = await fetch("/api/step7/notes");
        const data = await res.json();
        if (data && data.success && Array.isArray(data.notes)) {
            const nextMap = {};
            data.notes.forEach(n => {
                nextMap[n.line_item_tag] = n;
            });
            step7NotesStatusMap = nextMap;
        }
    } catch (err) {
        console.warn("Could not load Step 7 note status map:", err);
    }
}

async function renderStep7(el, renderOpts = {}) {
    if (typeof window.hasPerm === "function" && !window.hasPerm("pipeline.step_7.view")) {
        el.innerHTML = `<div class="p-10 text-center rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-500">Financial Statements &amp; Deliverables viewing is restricted for your active persona.</div>`;
        return;
    }
    const completedSteps = (appStatus && appStatus.completed_steps) || [];
    const needsRefreshFromPreview = Boolean(statementsData && statementsData.is_format_preview && completedSteps.includes(6));
    if (!statementsData || needsRefreshFromPreview) {
        try {
            const [res] = await Promise.all([
                fetch("/api/financial-statements"),
                refreshStep7NotesStatusMap()
            ]);
            statementsData = await res.json();
        } catch (err) {
            console.error("Failed to load statements:", err);
        }
    } else {
        await refreshStep7NotesStatusMap();
    }

    if (!statementsData || !statementsData.success) {
        step7ShellSig = null;
        const isFinalizedEmpty = isRunFinalized();
        const emptyActionHtml = isFinalizedEmpty
            ? `<button onclick="handleUnlockPrompt()" class="h-8 px-4 rounded bg-white hover:bg-slate-50 text-slate-700 hover:text-kpmg-navy text-xs font-semibold border border-slate-200 transition shadow-xs inline-flex items-center space-x-1.5 cursor-pointer">
                    <svg class="w-3.5 h-3.5 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z"></path></svg>
                    <span>Unlock as New Version</span>
                </button>`
            : `<button onclick="triggerRunPipeline()" class="h-8 px-4 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition shadow-xs inline-flex items-center space-x-1.5 cursor-pointer">
                    <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"></path></svg>
                    <span>Consolidate</span>
                </button>`;
        el.innerHTML = `
            <div class="p-12 text-center bg-white rounded border border-kpmg-border">
                <svg class="w-12 h-12 text-kpmg-muted mx-auto mb-3 opacity-40" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"></path></svg>
                <h4 class="font-bold text-sm text-kpmg-navy mb-1">Financial Statements Not Yet Generated</h4>
                <p class="text-xs text-kpmg-muted max-w-md mx-auto mb-4">${escapeHtml(statementsData?.message || 'Please execute the multi-agent consolidation pipeline to generate the IND AS Balance Sheet and Statement of Profit and Loss.')}</p>
                ${emptyActionHtml}
            </div>
        `;
        return;
    }

    const isBS = currentStatementTab === 'BS';
    const isPL = currentStatementTab === 'PL';
    const isCFS = currentStatementTab === 'CFS';
    const isSOCIE = currentStatementTab === 'SOCIE';
    const isDISCLOSURES = currentStatementTab === 'DISCLOSURES';
    const isFinalized = isRunFinalized();
    const isAuditLocked = isRunAuditLocked();
    const isPreview = Boolean(statementsData.is_format_preview);
    const activeRunIdCur = appStatus && appStatus.active_run_id;
    const commentCnt = Number((appStatus && appStatus.comment_count) || 0);

    const canStep7Finalize = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_7.finalize");
    const canStep7Export = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.step_7.export");
    const canAuditLockPerm = (typeof window.hasPerm !== "function") || window.hasPerm("audit.lock");
    const canAuditCommentsPerm = (typeof window.hasPerm !== "function") || window.hasPerm("audit.comments");

    const commentsGhostBtnHtml = (activeRunIdCur && canAuditCommentsPerm)
        ? _buildCommentsGhostBtnHtml({
            runId: activeRunIdCur,
            count: commentCnt,
            sizeClass: "w-8 h-8",
            iconClass: "w-4 h-4",
            idAttr: "btn-step7-comments",
        })
        : "";

    const auditLockBtnHtml = (!isPreview && activeRunIdCur && canAuditLockPerm)
        ? _buildAuditLockGhostBtnHtml({
            runId: activeRunIdCur,
            runName: appStatus?.active_run_name || activeRunIdCur,
            isFinalized,
            isAuditLocked,
            lockedBy: appStatus?.audit_locked_by || "",
            lockedAt: appStatus?.audit_locked_at || "",
            lockComment: appStatus?.audit_lock_comment || "",
            sizeClass: "w-8 h-8",
            iconClass: "w-4 h-4",
            idAttr: "btn-step7-audit-lock",
            metaKey: `step7_${activeRunIdCur}`,
        })
        : "";

    const finishButtonHtml = !canStep7Finalize ? "" : (isFinalized
        ? `<button id="btn-finish-pipeline" onclick="handleUnlockPrompt()"
               class="h-7 px-3 rounded bg-white hover:bg-slate-50 text-slate-700 hover:text-kpmg-navy text-[11px] font-semibold border border-slate-200 shadow-2xs transition flex items-center space-x-1.5 btn-tactile cursor-pointer"
               title="${isAuditLocked ? 'Audit-Locked Run is permanently preserved. Click to Branch a separate editable Draft Revision.' : 'Consolidation Finalized & Locked (Click to Unlock & Create Revision)'}">
               <svg class="w-3.5 h-3.5 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z" />
               </svg>
               <span>${isAuditLocked ? 'Branch Revision' : 'Unlock as New Version'}</span>
           </button>`
        : (isPreview
            ? `<button onclick="triggerRunPipeline()"
                   class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer"
                   title="Run consolidation pipeline to populate live numbers">
                   <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"></path></svg>
                   <span>Consolidate</span>
               </button>`
            : `<button id="btn-finish-pipeline" onclick="handleFinishPipeline()"
                   class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-xs btn-tactile cursor-pointer"
                   title="Finalize and Lock Consolidation">
                   <svg class="w-3.5 h-3.5 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                       <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
                   </svg>
                   <span>Finish</span>
               </button>`));

    const excelGhostButtonHtml = !canStep7Export ? "" : (isPreview
        ? `<button type="button" disabled
               class="w-8 h-8 rounded text-slate-300 flex items-center justify-center cursor-not-allowed select-none"
               title="Run consolidation first to export formula-linked Excel deliverable">
               <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
               </svg>
           </button>`
        : `<a href="/api/export-excel"
               class="w-8 h-8 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile relative select-none"
               title="Download 100% Formula Excel Deliverable">
               <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                   <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
               </svg>
           </a>`);

    const auditSealedBannerHtml = isAuditLocked
        ? `<div id="step7-audit-seal-banner" class="px-3.5 py-2 rounded-lg bg-teal-50/90 border border-teal-200 flex flex-wrap items-center justify-between gap-2 text-xs text-teal-900">
               <div class="flex items-center space-x-2">
                   <svg class="w-4 h-4 text-[#0D9488] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>
                   <span class="font-bold">Audit Sealed Baseline</span>
                   <span>by <strong>${escapeHtml(appStatus?.audit_locked_by || 'Auditor')}</strong> (${escapeHtml(appStatus?.audit_locked_at || '')}): &ldquo;${escapeHtml(appStatus?.audit_lock_comment || '')}&rdquo;</span>
               </div>
               <span class="text-[11px] font-mono text-teal-700">Financials permanently frozen</span>
           </div>`
        : "";

    const step7AuditVerMeta = _getAuditVersionMeta();
    const step7VersionControlsHtml = !isPreview
        ? _buildAuditVersionSwitcherHtml("step7")
        : "";
    const step7VersionBannerHtml = (!isPreview && !isAuditLocked && step7AuditVerMeta.versions.length > 0 && step7AuditVerMeta.isViewingFrozen)
        ? `<div class="px-3.5 py-2 rounded-lg bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-700">
               <div class="flex items-center space-x-2">
                   <svg class="w-4 h-4 text-[#0D9488] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/></svg>
                   <span class="font-bold text-kpmg-navy">${escapeHtml(step7AuditVerMeta.activeSnap?.version_label || 'Frozen Version')}</span>
                   <span>(All 5 statement tabs locked as of ${escapeHtml(step7AuditVerMeta.activeSnap?.frozen_at || '')})</span>
               </div>
               ${step7AuditVerMeta.draftVer !== null ? `<button type="button" onclick="handleSelectAuditVersion(${Number(step7AuditVerMeta.draftVer)})" class="text-[11px] font-semibold text-kpmg-blue hover:underline cursor-pointer">Switch to Draft v${Number(step7AuditVerMeta.draftVer)}.0 &rarr;</button>` : ''}
           </div>`
        : "";

    const previewBannerHtml = isPreview
        ? `<div class="px-3.5 py-2 rounded-lg bg-blue-50/80 border border-blue-200 flex flex-wrap items-center justify-between gap-2 text-xs text-kpmg-navy">
               <div class="flex items-center space-x-2">
                   <span class="px-2 py-0.5 rounded bg-kpmg-blue text-white font-mono text-[10px] font-bold">FORMAT VIEW</span>
                   <span>Previewing company statement formats (COA L3 &rarr; L2 &rarr; L1 &amp; Cash Flow layout) before consolidation completes.</span>
               </div>
               <span class="text-[11px] font-mono text-slate-500">Numbers populate after Step 6</span>
           </div>`
        : (auditSealedBannerHtml || step7VersionBannerHtml);

    const shellSig = [
        activeRunIdCur || "",
        isPreview ? "1" : "0",
        isFinalized ? "1" : "0",
        isAuditLocked ? "1" : "0",
        commentCnt,
        appStatus?.audit_locked_by || "",
        appStatus?.audit_locked_at || "",
        appStatus?.audit_lock_comment || "",
        step7AuditVerMeta.versions.length,
        step7AuditVerMeta.activeVer,
        step7AuditVerMeta.draftVer === null ? "NONE" : step7AuditVerMeta.draftVer,
        step7AuditVerMeta.isViewingFrozen ? "1" : "0",
    ].join("|");

    let shell = el.querySelector("#step7-persistent-shell");
    if (!shell || step7ShellSig !== shellSig) {
        el.innerHTML = `
            <div id="step7-persistent-shell" class="space-y-3 w-full min-w-0">
                <div id="step7-banner-slot">${previewBannerHtml}</div>
                <div id="step7-toolbar" class="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-kpmg-border pb-3 min-w-0">
                    <div id="step7-tab-bar" class="flex flex-wrap items-center gap-2 min-w-0">
                        <button type="button" data-stmt-tab="BS" onclick="switchStatementTab('BS')" class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile">
                            Consolidated Balance Sheet
                        </button>
                        <button type="button" data-stmt-tab="PL" onclick="switchStatementTab('PL')" class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile">
                            Statement of Profit and Loss
                        </button>
                        <button type="button" data-stmt-tab="CFS" onclick="switchStatementTab('CFS')" class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile">
                            Cash Flow Statement
                        </button>
                        <button type="button" data-stmt-tab="SOCIE" onclick="switchStatementTab('SOCIE')" class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile">
                            Statement of Changes in Equity
                        </button>
                        <div id="step7-disclosures-tab-wrap" class="relative inline-flex items-center shrink-0">
                            <button type="button" data-stmt-tab="DISCLOSURES" onclick="toggleDisclosuresDropdown(event)" class="px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile inline-flex items-center space-x-1.5 whitespace-nowrap">
                                <span id="disc-tab-btn-label">Disclosures</span>
                                <svg class="w-3.5 h-3.5 opacity-80 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                                </svg>
                            </button>
                            <div id="step7-disclosures-dropdown" class="hidden absolute left-0 top-full mt-1.5 w-80 popover-menu-spring z-[75] overflow-hidden"></div>
                        </div>
                    </div>
                    <div class="flex flex-wrap items-center justify-end gap-1.5 min-w-0">
                        <div id="step7-contextual-slot" class="flex flex-wrap items-center gap-1.5" data-ctx-mode="NONE"></div>
                        <div id="step7-toolbar-divider" class="hidden h-4 w-px bg-slate-200 mx-0.5"></div>
                        <div id="step7-persistent-actions" class="flex flex-wrap items-center gap-1.5">
                            ${step7VersionControlsHtml}
                            ${commentsGhostBtnHtml}
                            ${excelGhostButtonHtml}
                            ${auditLockBtnHtml}
                            ${finishButtonHtml}
                        </div>
                    </div>
                </div>
                <div id="step7-statement-body" class="w-full"></div>
            </div>
        `;
        shell = el.querySelector("#step7-persistent-shell");
        step7ShellSig = shellSig;
    }

    // Update active tab pill styling in-place without re-mounting toolbar
    const tabBar = shell.querySelector("#step7-tab-bar");
    if (tabBar) {
        tabBar.querySelectorAll("[data-stmt-tab]").forEach(btn => {
            const tabKey = btn.getAttribute("data-stmt-tab");
            const active = tabKey === currentStatementTab;
            const layoutCls = tabKey === "DISCLOSURES" ? "inline-flex items-center space-x-1.5 whitespace-nowrap" : "whitespace-nowrap";
            btn.className = `px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile ${layoutCls} ${active ? 'bg-kpmg-blue text-white shadow-xs' : 'bg-white hover:bg-gray-100 text-kpmg-navy border border-kpmg-border'}`;
        });
    }

    const ctxSlot = shell.querySelector("#step7-contextual-slot");
    const ctxDivider = shell.querySelector("#step7-toolbar-divider");
    const bodyEl = shell.querySelector("#step7-statement-body");

    if (renderOpts.animateBody && bodyEl && typeof renderOpts.fromTabIdx === "number") {
        const toIdx = STATEMENT_TAB_INDEX[currentStatementTab] ?? 0;
        if (toIdx !== renderOpts.fromTabIdx) {
            bodyEl.classList.remove("stmt-morph-forward", "stmt-morph-backward");
            void bodyEl.offsetWidth;
            bodyEl.classList.add(toIdx > renderOpts.fromTabIdx ? "stmt-morph-forward" : "stmt-morph-backward");
        }
    }

    if (!isDISCLOSURES && typeof restoreNoteWorkspaceToModal === "function") {
        restoreNoteWorkspaceToModal();
    }
    if (isCFS) {
        if (ctxSlot && ctxSlot.dataset.ctxMode !== "CFS_TOOLS") {
            ctxSlot.innerHTML = `
                <span id="cfs-autosave-indicator" class="hidden inline-flex items-center space-x-1.5 px-2 py-0.5 rounded bg-blue-50 text-kpmg-blue text-[11px] font-medium border border-blue-200">
                    <span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric animate-pulse"></span>
                    <span>Saving...</span>
                </span>
                ${_buildCfsCompanyFormatControlHtml()}
            `;
            ctxSlot.dataset.ctxMode = "CFS_TOOLS";
        }
        if (ctxDivider) ctxDivider.classList.remove("hidden");
        if (bodyEl) {
            bodyEl.innerHTML = `
                <div id="step7-cfs-container" class="w-full">
                    <div class="p-10 text-center text-xs text-slate-500 bg-white border border-kpmg-border rounded-lg">Loading Cash Flow Statement workspace...</div>
                </div>
            `;
            await renderStep7CashFlow(document.getElementById("step7-cfs-container"));
        }
        return;
    }

    if (isSOCIE) {
        if (ctxSlot && ctxSlot.dataset.ctxMode !== "SOCIE_TOOLS") {
            ctxSlot.innerHTML = typeof _buildSocieToolbarSlotHtml === "function" ? _buildSocieToolbarSlotHtml() : "";
            ctxSlot.dataset.ctxMode = "SOCIE_TOOLS";
        }
        if (ctxDivider) ctxDivider.classList.remove("hidden");
        if (bodyEl) {
            bodyEl.innerHTML = `
                <div id="step7-socie-container" class="w-full">
                    <div class="p-10 text-center text-xs text-slate-500 bg-white border border-kpmg-border rounded-lg">Loading Consolidated Statement of Changes in Equity...</div>
                </div>
            `;
            if (typeof renderStep7Socie === "function") {
                await renderStep7Socie(document.getElementById("step7-socie-container"));
            }
        }
        return;
    }

    if (isDISCLOSURES) {
        const slotHtml = typeof _buildDisclosuresToolbarSlotHtml === "function" ? _buildDisclosuresToolbarSlotHtml() : "";
        if (ctxSlot && ctxSlot.dataset.ctxMode !== "DISCLOSURES_TOOLS") {
            ctxSlot.innerHTML = slotHtml;
            ctxSlot.dataset.ctxMode = "DISCLOSURES_TOOLS";
        }
        if (ctxDivider) ctxDivider.classList.toggle("hidden", !slotHtml);
        if (bodyEl) {
            bodyEl.innerHTML = `
                <div id="step7-disclosures-container" class="w-full">
                    <div class="p-10 text-center text-xs text-slate-500 bg-white border border-kpmg-border rounded-lg">Loading Disclosures workspace...</div>
                </div>
            `;
            if (typeof renderStep7CustomDisclosures === "function") {
                await renderStep7CustomDisclosures(document.getElementById("step7-disclosures-container"));
                if (ctxSlot) {
                    const updatedSlotHtml = typeof _buildDisclosuresToolbarSlotHtml === "function" ? _buildDisclosuresToolbarSlotHtml() : "";
                    ctxSlot.innerHTML = updatedSlotHtml;
                    if (ctxDivider) ctxDivider.classList.toggle("hidden", !updatedSlotHtml);
                }
            }
        }
        return;
    }

    // Keep Disclosures tab count badge fresh in background when viewing other tabs
    if (typeof refreshCustomDisclosures === "function" && typeof customDisclosureState !== "undefined") {
        if (!customDisclosureState.initialized) {
            refreshCustomDisclosures().then(() => {
                if (typeof _updateDisclosuresTabLabel === "function") _updateDisclosuresTabLabel();
            });
        } else if (typeof _updateDisclosuresTabLabel === "function") {
            _updateDisclosuresTabLabel();
        }
    }

    if (isPreview) {
        if (ctxSlot) {
            ctxSlot.innerHTML = "";
            ctxSlot.dataset.ctxMode = "NONE";
        }
        if (ctxDivider) ctxDivider.classList.add("hidden");
        const previewSt = isBS ? statementsData.balance_sheet : statementsData.profit_and_loss;
        const previewBodyHtml = renderCoaStatementFormatTable(previewSt, isBS ? "BS" : "PL", step7NotesStatusMap, statementsData.company_id || null, "RUN_PREVIEW");
        if (bodyEl) bodyEl.innerHTML = previewBodyHtml;
        return;
    }

    const stData = isBS ? statementsData.balance_sheet : statementsData.profit_and_loss;
    if (!stData || !stData.rows) {
        if (bodyEl) bodyEl.innerHTML = `<div class="p-8 text-center text-kpmg-muted">Statement structure incomplete.</div>`;
        return;
    }

    const cols = stData.columns || [];
    const totalEntitiesIdx = cols.indexOf("Total Entities");
    const entities = totalEntitiesIdx !== -1 ? cols.slice(2, totalEntitiesIdx) : [];

    const isSingleEntityView = Boolean(step7SelectedEntity && step7SelectedEntity !== 'ALL' && entities.includes(step7SelectedEntity));
    const selEnt = isSingleEntityView ? step7SelectedEntity : null;

    const parentCode = (appStatus && appStatus.perimeter_entities ? appStatus.perimeter_entities.find(e => e.is_parent)?.entity_code : null) || (entities.find(e => /parent|^p$|^c2$/i.test(e)) || entities[0] || '');

    const entityOptionsHtml = entities.map(e => {
        const isParent = (e === parentCode);
        const label = `${escapeHtml(e)} (${isParent ? 'Parent' : 'Subsidiary'})`;
        const isSel = (step7SelectedEntity === e);
        return `<option value="${escapeHtml(e)}" ${isSel ? 'selected' : ''}>${label}</option>`;
    }).join("");

    const step7HasPostAuditCols = cols.includes("Pre-Audit") || cols.includes("Trans. Adj") || cols.includes("Reclass");
    const step7IsComparing = step7AuditVerMeta.versions.length > 0 && step7CompareVer !== 'NONE' && step7CompareMap;
    const step7CmpMap = step7IsComparing ? ((isBS ? step7CompareMap.bs_by_tag : step7CompareMap.pl_by_tag) || {}) : {};
    const step7CmpLabel = step7IsComparing ? (step7CompareMap.against_label || `v${step7CompareVer}.0`) : "";
    const step7CmpOpts = step7AuditVerMeta.versions
        .filter(v => Number(v.version_num) !== step7AuditVerMeta.activeVer)
        .map(v => `<option value="${Number(v.version_num)}" ${String(step7CompareVer) === String(v.version_num) ? 'selected' : ''}>vs ${escapeHtml(v.version_label)}</option>`)
        .join("");

    if (ctxSlot) {
        const entSig = [
            entities.join(","),
            step7HasPostAuditCols ? "1" : "0",
            step7ChangesOnly ? "1" : "0",
            step7CompareVer,
            step7AuditVerMeta.versions.length,
        ].join("|");
        if (ctxSlot.dataset.ctxMode !== "ENTITY_FILTER" || ctxSlot.dataset.entitySig !== entSig) {
            ctxSlot.innerHTML = `
                ${step7HasPostAuditCols ? `
                    <button type="button" onclick="step7ChangesOnly = !step7ChangesOnly; renderStep7(document.getElementById('step-content'));"
                        class="h-7 px-2.5 rounded text-[11px] font-semibold border transition cursor-pointer ${step7ChangesOnly ? 'bg-blue-50 text-kpmg-blue border-blue-200' : 'bg-white hover:bg-slate-50 text-kpmg-navy border-slate-300'}"
                        title="Show only statement lines impacted by Step 6B entries">
                        Changes Only
                    </button>
                ` : ""}
                ${step7CmpOpts ? `
                    <select id="step7-compare-select" onchange="onStep7CompareChange(this.value)"
                        class="h-7 px-2 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-300 cursor-pointer">
                        <option value="NONE" ${step7CompareVer === 'NONE' ? 'selected' : ''}>Compare: Off</option>
                        ${step7CmpOpts}
                    </select>
                ` : ""}
                <select id="step7-entity-filter" onchange="onStep7EntityFilterChange(this.value)"
                    class="h-7 px-2.5 rounded bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold border border-slate-300 shadow-2xs transition cursor-pointer focus:outline-none focus:ring-1 focus:ring-kpmg-blue"
                    title="Filter by Entity or Consolidated Group">
                    <option value="ALL" ${step7SelectedEntity === 'ALL' ? 'selected' : ''}>Consolidated Group (All Entities)</option>
                    ${entityOptionsHtml}
                </select>
            `;
            ctxSlot.dataset.ctxMode = "ENTITY_FILTER";
            ctxSlot.dataset.entitySig = entSig;
        } else {
            const selEl = document.getElementById("step7-entity-filter");
            if (selEl) selEl.value = isSingleEntityView ? step7SelectedEntity : "ALL";
        }
    }
    if (ctxDivider) ctxDivider.classList.remove("hidden");

    let headersHtml = "";
    if (isSingleEntityView) {
        headersHtml = `
            <th class="col-pinned-line-item text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 0px; top: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 55;">Line Item</th>
            <th class="col-pinned-note text-center px-2 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 260px; top: 0px; width: 60px; min-width: 60px; max-width: 60px; z-index: 55;">Note</th>
            <th class="num-cell min-w-[140px] px-3 py-2 bg-blue-50/70 text-kpmg-navy font-bold border-r border-slate-200">
                <div>${escapeHtml(selEnt)} Standalone</div>
                ${getDenominationHeaderSuffix()}
            </th>
            <th class="num-cell min-w-[140px] px-3 py-2 bg-amber-100/70 text-amber-950 font-bold border-r border-amber-300">
                <div>${escapeHtml(selEnt)} Elim</div>
                ${getDenominationHeaderSuffix()}
            </th>
            <th class="num-cell min-w-[140px] px-3 py-2 bg-slate-900 text-[#ACEAFF] font-bold">
                <div>${escapeHtml(selEnt)} Net Total</div>
                ${getDenominationHeaderSuffix()}
            </th>
        `;
    } else {
        headersHtml = cols.map((c, idx) => {
            if (idx === 0) return `<th class="col-pinned-line-item text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 0px; top: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 55;">Line Item</th>`;
            if (idx === 1) return `<th class="col-pinned-note text-center px-2 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 260px; top: 0px; width: 60px; min-width: 60px; max-width: 60px; z-index: 55;">Note</th>`;
            const isElim = c.includes("Elim");
            const isConso = c.includes("Consolidated");
            const isPreAuditCol = c === "Pre-Audit";
            const isTransCol = c === "Trans. Adj";
            const isReclassCol = c === "Reclass";
            const bgClass = isConso
                ? "bg-slate-900 text-[#ACEAFF]"
                : (isTransCol ? "bg-blue-50 text-kpmg-blue" : (isReclassCol ? "bg-teal-50 text-[#0D9488]" : (isPreAuditCol ? "bg-slate-200/80 text-kpmg-navy" : (isElim ? "bg-amber-100/70 text-amber-950" : "bg-slate-100 text-kpmg-navy"))));
            return `
                <th class="num-cell min-w-[120px] px-3 py-2 ${bgClass} font-bold border-r border-slate-200">
                    <div>${escapeHtml(c)}</div>
                    ${getDenominationHeaderSuffix()}
                </th>
            `;
        }).join("") + (step7IsComparing ? `<th class="num-cell min-w-[125px] px-3 py-2 bg-amber-50 text-amber-950 font-bold border-r border-amber-200"><div class="truncate">&Delta; vs ${escapeHtml(step7CmpLabel)}</div>${getDenominationHeaderSuffix()}</th>` : "");
    }

    const displayStRows = (step7ChangesOnly && step7HasPostAuditCols)
        ? stData.rows.filter(r => {
            if (r.is_header || r.is_total) return true;
            const tr = Number((r.values && (r.values["Trans. Adj"] ?? r.values["transactional_adjustments"])) || 0);
            const rc = Number((r.values && (r.values["Reclass"] ?? r.values["presentational_reclass"])) || 0);
            const cmpKey = String(r.tag || r.coa_code || r.title || "").trim();
            const curConso = Number((r.values && (r.values["Consolidated Net"] ?? r.values["consolidated_net"])) || 0);
            const hasCmp = step7IsComparing && Math.abs(curConso - (step7CmpMap[cmpKey] || 0)) > 0.001;
            return Math.abs(tr) > 0.001 || Math.abs(rc) > 0.001 || hasCmp;
        })
        : stData.rows;

    const rowsHtml = displayStRows.map(r => {
        if (r.is_header && !r.is_total && !r.is_inline_total) {
            return `
                <tr class="bg-slate-50 border-t border-b border-slate-200">
                    <td colspan="${isSingleEntityView ? 5 : cols.length + (step7IsComparing ? 1 : 0)}" class="py-2 pl-3 text-xs font-bold uppercase tracking-wider text-kpmg-navy border-l-4 border-kpmg-blue">
                        <span class="statement-sticky-header-span">${escapeHtml(r.title)}</span>
                    </td>
                </tr>
            `;
        }

        const isInlineRollup = Boolean(r.is_inline_total);
        const isTotal = Boolean(r.is_total) || isInlineRollup;
        const trAdjV = Number((r.values && (r.values["Trans. Adj"] ?? r.values["transactional_adjustments"])) || 0);
        const rcAdjV = Number((r.values && (r.values["Reclass"] ?? r.values["presentational_reclass"])) || 0);
        const rowJeImpacted = step7HasPostAuditCols && !isTotal && (Math.abs(trAdjV) > 0.001 || Math.abs(rcAdjV) > 0.001);
        const rowClass = isInlineRollup
            ? "bg-slate-100/90 font-bold border-t border-b border-slate-300"
            : (isTotal
                ? "bg-blue-50/40 font-bold border-t border-b-2 border-kpmg-navy"
                : (rowJeImpacted ? "bg-blue-50/35 hover:bg-blue-50/60 border-b border-gray-100 transition" : "hover:bg-slate-50/70 border-b border-gray-100 transition"));

        const titleCell = `
            <td class="col-pinned-line-item py-2 pl-${isTotal ? '3 font-bold text-kpmg-navy' : '6 text-gray-800'} text-xs bg-white" style="position: sticky; left: 0px; width: 260px; min-width: 260px; max-width: 260px; z-index: 20;">
                <div class="flex items-center justify-between group">
                    <span class="truncate" title="${escapeHtml(r.title)}">${escapeHtml(r.title)}</span>
                    ${!isTotal ? `
                        <button type="button" data-trace-title="${escapeHtml(r.title)}" onclick="inspectLineageFromStatement(this.dataset.traceTitle)" class="opacity-0 group-hover:opacity-100 text-[10px] text-kpmg-blue hover:text-kpmg-navy font-semibold px-1.5 py-0.5 rounded bg-blue-100 transition shrink-0 ml-2" title="Inspect complete lineage in Audit Console">
                            Trace &rarr;
                        </button>
                    ` : ''}
                </div>
            </td>
        `;

        let noteCellInner = '';
        if (r.note && r.tag) {
            const nMeta = step7NotesStatusMap[r.tag];
            const nStatus = nMeta ? nMeta.status : 'UNCONFIGURED';
            const pillClass = nStatus === 'FILLED' ? 'is-filled' : (nStatus === 'TEMPLATE_ATTACHED' ? 'is-template' : 'is-unconfigured');
            const tooltip = nMeta
                ? `${nMeta.nomenclature} (${nStatus === 'FILLED' ? 'Values Filled' : (nStatus === 'TEMPLATE_ATTACHED' ? 'Company Format Attached' : 'Click to Ingest or Copy Format')})`
                : `Click to attach Note ${r.note} disclosure`;
            noteCellInner = `
                <button type="button"
                    data-note-tag="${escapeHtml(r.tag)}" data-note-num="${escapeHtml(r.note)}" data-note-title="${escapeHtml(r.title)}"
                    onclick="openNoteWorkspace(this.dataset.noteTag, this.dataset.noteNum, this.dataset.noteTitle)"
                    class="note-pill-btn ${pillClass}"
                    title="${escapeHtml(tooltip)}">
                    <span class="note-status-dot"></span>
                    <span>${escapeHtml(r.note)}</span>
                </button>
            `;
        } else {
            noteCellInner = escapeHtml(r.note || '');
        }
        const noteCell = `<td class="col-pinned-note text-center font-mono text-[11px] text-gray-500 border-r border-slate-100 bg-white" style="position: sticky; left: 260px; width: 60px; min-width: 60px; max-width: 60px; z-index: 20;">${noteCellInner}</td>`;

        let valCells = "";
        if (isSingleEntityView) {
            const valStandalone = r.values ? (r.values[selEnt] || 0.0) : 0.0;
            const valElim = r.values ? (r.values[`${selEnt} Elim`] != null ? r.values[`${selEnt} Elim`] : (r.values[`${selEnt}_elim`] || 0.0)) : 0.0;
            let valNet = 0.0;
            if (r.values && r.values[`${selEnt}_net`] != null) {
                valNet = r.values[`${selEnt}_net`];
            } else {
                valNet = Math.round((valStandalone + valElim) * 100) / 100;
            }

            valCells = `
                <td class="num-cell py-2 px-3 text-xs font-mono border-r border-slate-100 ${isTotal ? 'font-bold text-kpmg-navy' : 'formula-interactive'}"
                    ${!isTotal ? `data-formula-expr="=Translated_TB!${escapeHtml(selEnt)}" data-formula-title="${escapeHtml(r.title)} [${escapeHtml(selEnt)}]"` : ''}>
                    ${formatNum(valStandalone)}
                </td>
                <td class="num-cell py-2 px-3 text-xs font-mono border-r border-amber-100 ${isTotal ? 'font-bold text-amber-950' : 'formula-interactive'}"
                    ${!isTotal ? `data-formula-expr="=Elimination for ${escapeHtml(selEnt)}" data-formula-title="${escapeHtml(r.title)} [${escapeHtml(selEnt)} Elim]"` : ''}>
                    ${formatNum(valElim)}
                </td>
                <td class="num-cell py-2 px-3 text-xs font-mono ${isTotal ? 'font-bold text-kpmg-blue bg-blue-50/20' : 'font-semibold text-kpmg-navy formula-interactive'}"
                    ${!isTotal ? `data-formula-expr="=${escapeHtml(selEnt)}_Standalone + ${escapeHtml(selEnt)}_Elim" data-formula-title="${escapeHtml(r.title)} [${escapeHtml(selEnt)} Net]"` : ''}>
                    ${formatNum(valNet)}
                </td>
            `;
        } else {
            valCells = cols.slice(2).map(c => {
                let val = 0.0;
                if (r.values) {
                    if (c === "Total Entities") val = r.values["total_entities"] || 0.0;
                    else if (c === "Total Eliminations") val = (r.values["total_eliminations"] != null ? r.values["total_eliminations"] : r.values["eliminations"]) || 0.0;
                    else if (c === "Pre-Audit") val = (r.values["Pre-Audit"] != null ? r.values["Pre-Audit"] : r.values["pre_audit_net"]) || 0.0;
                    else if (c === "Trans. Adj") val = (r.values["Trans. Adj"] != null ? r.values["Trans. Adj"] : r.values["transactional_adjustments"]) || 0.0;
                    else if (c === "Reclass") val = (r.values["Reclass"] != null ? r.values["Reclass"] : r.values["presentational_reclass"]) || 0.0;
                    else if (c === "Consolidated Net") val = (r.values["consolidated_net"] != null ? r.values["consolidated_net"] : r.values["Consolidated Net"]) || 0.0;
                    else if (r.values[c] != null) val = r.values[c];
                    else if (r.values[c.replace(' Elim', '_elim')] != null) val = r.values[c.replace(' Elim', '_elim')];
                    else if (r.values[c.replace(' Elim', ' Elim')] != null) val = r.values[c.replace(' Elim', ' Elim')];
                }
                const isElim = c.includes("Elim");
                const isConso = c.includes("Consolidated");
                const isPreA = c === "Pre-Audit";
                const isTr = c === "Trans. Adj";
                const isRc = c === "Reclass";
                let cellColorClass = '';
                if (isConso) cellColorClass = 'font-bold text-kpmg-blue bg-blue-50/20';
                else if (isTr) cellColorClass = Math.abs(val) > 0.001 ? 'text-kpmg-blue font-bold bg-blue-100/50' : 'text-slate-300';
                else if (isRc) cellColorClass = Math.abs(val) > 0.001 ? 'text-[#0D9488] font-bold bg-teal-50/80' : 'text-slate-300';
                else if (isPreA) cellColorClass = 'text-slate-700 font-semibold bg-slate-50/70';
                else if (isElim && Math.abs(val) > 0.001) cellColorClass = 'text-amber-900 font-bold bg-amber-50/60';
                return `
                    <td class="num-cell py-2 px-3 text-xs font-mono border-r border-slate-100 ${cellColorClass} ${isTotal ? 'font-bold text-kpmg-navy' : 'formula-interactive'}"
                        ${!isTotal ? `data-formula-expr="Consolidation value for ${escapeHtml(c)}" data-formula-title="${escapeHtml(r.title)} [${escapeHtml(c)}]"` : ''}>
                        ${formatNum(val)}
                    </td>
                `;
            }).join("");
            if (step7IsComparing) {
                const cmpKey = String(r.tag || r.coa_code || r.title || "").trim();
                const curConso = Number((r.values && (r.values["Consolidated Net"] ?? r.values["consolidated_net"])) || 0);
                const cmpBase = Number(step7CmpMap[cmpKey] || 0);
                const cmpDelta = curConso - cmpBase;
                const hasDelta = Math.abs(cmpDelta) > 0.001;
                valCells += `
                    <td class="num-cell py-2 px-3 text-xs font-mono border-r border-amber-100 ${hasDelta ? 'text-amber-900 font-bold bg-amber-50/70' : 'text-slate-300'} ${isTotal ? 'font-bold' : 'formula-interactive'}"
                        ${!isTotal ? `data-formula-expr="=Current - ${escapeHtml(step7CmpLabel)} (${formatNum(cmpBase)})" data-formula-title="${escapeHtml(r.title)} [vs ${escapeHtml(step7CmpLabel)}]"` : ''}>
                        ${cmpDelta > 0.001 ? '+' : ''}${formatNum(cmpDelta)}
                    </td>
                `;
            }
        }

        return `<tr class="${rowClass}">${titleCell}${noteCell}${valCells}</tr>`;
    }).join("");

    if (bodyEl) {
        bodyEl.innerHTML = `
            <div class="overflow-x-auto min-h-[320px] max-h-[calc(100vh-265px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
                <table class="fin-table">
                    <thead class="bg-slate-100 shadow-xs">
                        <tr>${headersHtml}</tr>
                    </thead>
                    <tbody>${rowsHtml}</tbody>
                </table>
            </div>

            <div class="flex items-center justify-between text-xs text-kpmg-muted pt-2">
                <span>Viewing: <strong>${isSingleEntityView ? escapeHtml(selEnt) + ' Standalone & Eliminations' : 'Consolidated Group (All Entities)'}</strong>. Dynamic columns with Ind AS 110/103/21 conformance.</span>
                <span class="font-mono text-slate-500 font-bold">${isSingleEntityView ? '5 Columns' : (cols.length + (step7IsComparing ? 1 : 0)) + ' Columns'}</span>
            </div>
        `;
        _bindFormulaAttrDelegation(bodyEl);
    }
}

function isRunFinalized() {
    return Boolean(appStatus && (appStatus.is_finalized || appStatus.is_audit_locked));
}

function isRunAuditLocked() {
    return Boolean(appStatus && appStatus.is_audit_locked);
}

async function onStep7CompareChange(val) {
    step7CompareVer = val || 'NONE';
    if (step7CompareVer === 'NONE') {
        step7CompareMap = null;
        renderStep7(document.getElementById("step-content"));
        return;
    }
    try {
        const res = await fetch(`/api/step6/compare?against=${encodeURIComponent(step7CompareVer)}`);
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to compare version.");
        step7CompareMap = data;
        renderStep7(document.getElementById("step-content"));
    } catch (err) {
        step7CompareVer = 'NONE';
        step7CompareMap = null;
        showToast("Compare Failed", err.message || String(err), "error");
    }
}

async function _executeFinishPipelineNow() {
    try {
        showToast("Finalizing", "Locking consolidation run...", "info");
        const res = await fetch("/api/pipeline/finalize", { method: "POST" });
        const data = await res.json();
        if (res.ok && data.success) {
            showToast("Run Finalized", "All consolidation steps are now locked. Editing is frozen.", "success");
            step6JeWorkspace = null;
            await fetchStatus();
            await loadPipelineData();
            const el = document.getElementById("step-content");
            if (el) renderStep7(el);
            renderStepperState();
        } else {
            showToast("Finalize Failed", data.detail || "Unable to finalize run.", "error");
        }
    } catch (err) {
        showToast("Error", "Finalize failed: " + err, "error");
    }
}

async function handleFinishPipeline() {
    const { draftVer } = _getAuditVersionMeta();
    if (draftVer !== null) {
        openStep6AuditActionModal({
            title: `Auto-Freeze Post-Audit v${draftVer}.0 & Finalize Run`,
            description: `Post-Audit v${draftVer}.0 is currently an open Draft. Finishing the run will automatically freeze Post-Audit v${draftVer}.0 and lock all steps. Continue?`,
            confirmLabel: `Freeze v${draftVer}.0 & Finish`,
            onConfirm: async () => { await _executeFinishPipelineNow(); },
        });
        return;
    }
    await _executeFinishPipelineNow();
}

async function handleUnlockPrompt() {
    const promptMsg = isRunAuditLocked()
        ? "This run carries an Official Audit Lock seal and will remain permanently frozen as your audited baseline. Branching creates a brand-new separate draft revision (without touching this sealed run). Continue?"
        : "This consolidation run is currently finalized and locked. Do you want to unlock it and create a new revision version for editing?";
    if (!confirm(promptMsg)) {
        return;
    }
    try {
        showToast("Branching Revision", "Creating new revision version for adjustments...", "info");
        const res = await fetch("/api/pipeline/unlock", { method: "POST" });
        const data = await res.json();
        if (res.ok && data.success) {
            const ver = data.version ? `v${data.version}` : "new revision";
            showToast("Revision Created", `Created ${escapeHtml(data.run_id || ver)}. Editing is unlocked for this version.`, "success");
            statementsData = null;
            goodwillScheduleData = null;
            step6JeWorkspace = null;
            await fetchStatus();
            await loadPipelineData();
            const el = document.getElementById("step-content");
            if (el) renderStep7(el);
            renderStepperState();
            if (typeof fetchAndRenderAuditRuns === "function") {
                fetchAndRenderAuditRuns();
            }
        } else {
            showToast("Unlock Failed", data.detail || "Unable to unlock run.", "error");
        }
    } catch (err) {
        showToast("Error", "Unlock failed: " + err, "error");
    }
}

function inspectLineageFromStatement(title) {
    switchSection('AUDIT');
    setTimeout(() => {
        const queryInput = document.getElementById("lineage-query-input");
        if (queryInput) {
            queryInput.value = title;
            executeLineageTrace(title);
        }
        const lineageEl = document.getElementById("lineage-results-container");
        if (lineageEl) {
            lineageEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
    }, 150);
}

// BATCH UPLOAD MODAL
let selectedBatchFiles = [];
let batchUploadMode = "append"; // "append" | "replace"

function setBatchUploadMode(mode) {
    batchUploadMode = mode === "replace" ? "replace" : "append";
    const appBtn = document.getElementById("btn-batch-mode-append");
    const repBtn = document.getElementById("btn-batch-mode-replace");
    if (appBtn && repBtn) {
        appBtn.className = `px-2.5 py-1 rounded-md font-semibold transition cursor-pointer ${batchUploadMode === "append" ? "bg-kpmg-blue text-white shadow-2xs" : "text-slate-600 hover:text-slate-900"}`;
        repBtn.className = `px-2.5 py-1 rounded-md font-semibold transition cursor-pointer ${batchUploadMode === "replace" ? "bg-kpmg-blue text-white shadow-2xs" : "text-slate-600 hover:text-slate-900"}`;
    }
}

function showBatchDuplicateAlert(msg) {
    const el = document.getElementById("batch-duplicate-alert");
    if (!el) return;
    if (msg) {
        el.textContent = msg;
        el.classList.remove("hidden");
    } else {
        el.textContent = "";
        el.classList.add("hidden");
    }
}

function addFilesToBatchSelection(fileListObj) {
    const incoming = Array.from(fileListObj || []);
    if (!incoming.length) return;
    const dupes = [];
    const oversized = [];
    const existingNames = new Set(selectedBatchFiles.map(f => (f.name || "").trim().toLowerCase()));
    incoming.forEach(f => {
        const key = (f.name || "").trim().toLowerCase();
        if (!key) return;
        if (f.size > 25 * 1024 * 1024) {
            oversized.push(f.name);
            return;
        }
        if (existingNames.has(key)) {
            dupes.push(f.name);
            return;
        }
        existingNames.add(key);
        selectedBatchFiles.push(f);
    });
    const alerts = [];
    if (dupes.length) {
        alerts.push(`Duplicate filename blocked: ${dupes.join(", ")}. Rename the file before uploading if it belongs to a different entity.`);
    }
    if (oversized.length) {
        alerts.push(`File exceeds 25 MB limit: ${oversized.join(", ")}.`);
    }
    showBatchDuplicateAlert(alerts.join(" "));
    renderBatchFilesList();
}

function clearBatchSelectedFiles() {
    selectedBatchFiles = [];
    const fileInput = document.getElementById("batch-file-input");
    if (fileInput) fileInput.value = "";
    showBatchDuplicateAlert("");
    renderBatchFilesList();
}

function updateBatchUploadPeriodDisplay() {
    const dispEl = document.getElementById("batch-upload-period-disp");
    const hiddenInput = document.getElementById("batch-upload-period");
    const formatBadge = document.getElementById("batch-upload-format-badge");

    const activePeriod = (appStatus && appStatus.current_period) || activeRunPeriod || "";
    if (hiddenInput) {
        hiddenInput.value = activePeriod;
    }
    if (dispEl) {
        dispEl.textContent = activePeriod ? formatDateOnly(activePeriod) : "—";
    }
    if (formatBadge) {
        let fmtName = "ISO";
        switch (currentDateFormat) {
            case "DD-MM-YYYY HH:mm": fmtName = "DD-MM-YYYY"; break;
            case "MM/DD/YYYY hh:mm A": fmtName = "MM/DD/YYYY"; break;
            case "DD MMM YYYY, HH:mm": fmtName = "DD MMM YYYY"; break;
            case "MMM DD, YYYY, hh:mm A": fmtName = "MMM DD, YYYY"; break;
            default: fmtName = "YYYY-MM-DD"; break;
        }
        formatBadge.textContent = fmtName;
    }
}

function openBatchUploadModal() {
    if (isRunFinalized()) {
        showToast("Run Finalized", "Cannot upload files: consolidation run is finalized and locked.", "warning");
        return;
    }
    const modal = document.getElementById("modal-batch-upload");
    if (modal) {
        modal.classList.remove("hidden");
        selectedBatchFiles = [];
        setBatchUploadMode("append");
        showBatchDuplicateAlert("");
        const fileInput = document.getElementById("batch-file-input");
        if (fileInput) fileInput.value = "";
        renderBatchFilesList();
        updateBatchUploadPeriodDisplay();
    }
}

function closeBatchUploadModal() {
    const modal = document.getElementById("modal-batch-upload");
    if (modal) modal.classList.add("hidden");
}

function handleBatchFilesSelected(input) {
    if (input && input.files && input.files.length > 0) {
        addFilesToBatchSelection(input.files);
    }
    if (input) input.value = "";
}

function renderBatchFilesList() {
    const listEl = document.getElementById("batch-selected-files-list");
    const lblEl = document.getElementById("batch-file-label");
    const clrBtn = document.getElementById("btn-batch-clear-all");
    if (lblEl) {
        lblEl.innerHTML = selectedBatchFiles.length > 0
            ? `<strong>Selected ${selectedBatchFiles.length} file(s)</strong> <span class="font-normal text-slate-500">— click or drop to add from other folders</span>`
            : `Drop batch files here or click to browse`;
    }
    if (clrBtn) {
        clrBtn.classList.toggle("hidden", selectedBatchFiles.length === 0);
    }
    if (!listEl) return;
    listEl.innerHTML = selectedBatchFiles.map((f, i) => `
        <div class="flex items-center justify-between p-2 rounded bg-slate-50 border border-gray-200 text-xs">
            <span class="font-mono text-gray-700 truncate max-w-xs">${escapeHtml(f.name)} (${(f.size / 1024).toFixed(1)} KB)</span>
            <button type="button" onclick="removeBatchFile(${i})" class="text-rose-500 hover:text-rose-700 font-bold text-sm leading-none">&times;</button>
        </div>
    `).join("");
}

function removeBatchFile(idx) {
    selectedBatchFiles.splice(idx, 1);
    showBatchDuplicateAlert("");
    renderBatchFilesList();
}

function initBatchDropZone() {
    const dropZone = document.getElementById("batch-drop-zone");
    if (!dropZone || dropZone.dataset.initialized) return;
    dropZone.dataset.initialized = "true";

    ['dragenter', 'dragover'].forEach(eventName => {
        dropZone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.add("dragover");
        }, false);
    });

    ['dragleave', 'drop'].forEach(eventName => {
        dropZone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.remove("dragover");
        }, false);
    });

    dropZone.addEventListener('drop', (e) => {
        const dt = e.dataTransfer;
        if (dt.files && dt.files.length > 0) {
            addFilesToBatchSelection(dt.files);
        }
    }, false);
}

async function submitBatchUpload(e) {
    e.preventDefault();
    if (!selectedBatchFiles || selectedBatchFiles.length === 0) {
        showToast("Missing Files", "Please select at least one file to upload.", "warning");
        return;
    }

    const period = document.getElementById("batch-upload-period").value.trim();
    const chkDet = document.getElementById("modal-chk-deterministic");
    const chkAI = document.getElementById("modal-chk-ai-agents");
    const useDet = chkDet ? chkDet.checked : true;
    const useAI = chkAI ? chkAI.checked : true;

    const btn = document.getElementById("btn-submit-batch");
    btn.disabled = true;
    btn.innerHTML = `<span>Ingesting & Classifying ${selectedBatchFiles.length} files...</span>`;

    const formData = new FormData();
    selectedBatchFiles.forEach(f => formData.append("files", f));
    if (period) formData.append("period", period);
    formData.append("use_deterministic", useDet ? "true" : "false");
    formData.append("use_ai", useAI ? "true" : "false");
    formData.append("mode", batchUploadMode || "append");

    try {
        const res = await fetch("/api/upload-batch", {
            method: "POST",
            body: formData
        });
        const data = await res.json();
        if (res.ok && data.success) {
            closeBatchUploadModal();
            if (data.approval_state) {
                step1ApprovalState = data.approval_state;
                openPerimeterApprovalModal(data.approval_state);
            } else {
                showToast("Batch Processed", `Successfully classified ${data.total_files} file(s).`, "success");
                await fetchStatus();
                await loadPipelineData();
                switchStep(1);
                const container = document.getElementById("step-content");
                if (container) renderStep1(container);
            }
        } else {
            showToast("Batch Ingestion Error", data.detail || "Failed to process files.", "error");
        }
    } catch (err) {
        showToast("Network Error", "Batch upload failed: " + err, "error");
    } finally {
        btn.disabled = false;
        btn.innerHTML = `<span>Upload</span>`;
    }
}

// HUMAN-IN-THE-LOOP (HITL) MAPPING REVIEW MODAL
let hitlPendingReviews = [];

function openHITLMappingModal(pendingReviews) {
    hitlPendingReviews = pendingReviews || [];
    const modal = document.getElementById("modal-hitl-mapping");
    const tbody = document.getElementById("hitl-mapping-tbody");
    if (!modal || !tbody) return;

    const perimeter = (appStatus && appStatus.perimeter_entities) ? appStatus.perimeter_entities : [];

    tbody.innerHTML = hitlPendingReviews.map((rev, idx) => {
        let entOptions = perimeter.map(p => `
            <option value="${escapeHtml(p.entity_code)}" ${p.entity_code === rev.assigned_entity ? 'selected' : ''}>
                ${escapeHtml(p.entity_name || p.entity_code)} (${escapeHtml(p.entity_code)})
            </option>
        `).join("");

        if (!entOptions) {
            entOptions = `<option value="${escapeHtml(rev.assigned_entity || '')}">${escapeHtml(rev.assigned_entity || 'Unknown')}</option>`;
        }

        const confPct = Math.round((rev.confidence || 0) * 100);
        const confBadge = confPct >= 85
            ? `<span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-100 text-emerald-800">${confPct}%</span>`
            : `<span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-100 text-amber-800">${confPct}% (Review)</span>`;

        const cols = rev.detected_columns || {};

        return `
            <tr data-index="${idx}" class="hover:bg-slate-50/70 transition">
                <td class="p-3 font-mono text-[11px] text-slate-700 max-w-[180px] truncate" title="${escapeHtml(rev.file_name)}">
                    ${escapeHtml(rev.file_name)}
                </td>
                <td class="p-3">
                    <select class="hitl-entity-select h-8 px-2 rounded border border-kpmg-border bg-white text-xs font-medium w-full">
                        ${entOptions}
                    </select>
                </td>
                <td class="p-3">
                    <input type="text" class="hitl-col-code h-8 px-2 rounded border border-kpmg-border bg-white text-xs font-mono w-full"
                        value="${escapeHtml(cols.account_code || '')}" placeholder="e.g. Account">
                </td>
                <td class="p-3">
                    <input type="text" class="hitl-col-desc h-8 px-2 rounded border border-kpmg-border bg-white text-xs font-mono w-full"
                        value="${escapeHtml(cols.account_desc || '')}" placeholder="e.g. Description">
                </td>
                <td class="p-3">
                    <input type="text" class="hitl-col-amt h-8 px-2 rounded border border-kpmg-border bg-white text-xs font-mono w-full"
                        value="${escapeHtml(cols.amount || cols.debit || '')}" placeholder="e.g. Debit / Amount">
                </td>
                <td class="p-3">
                    <input type="text" class="hitl-col-cred h-8 px-2 rounded border border-kpmg-border bg-white text-xs font-mono w-full"
                        value="${escapeHtml(cols.credit || '')}" placeholder="e.g. Credit">
                </td>
                <td class="p-3 text-center whitespace-nowrap">
                    ${confBadge}
                </td>
            </tr>
        `;
    }).join("");

    modal.classList.remove("hidden");
}

function closeHITLMappingModal() {
    const modal = document.getElementById("modal-hitl-mapping");
    if (modal) modal.classList.add("hidden");
}

async function confirmHITLMappings() {
    const tbody = document.getElementById("hitl-mapping-tbody");
    if (!tbody || !hitlPendingReviews || hitlPendingReviews.length === 0) {
        closeHITLMappingModal();
        return;
    }

    const rows = tbody.querySelectorAll("tr");
    const mappings = [];
    rows.forEach((row, i) => {
        const rev = hitlPendingReviews[i];
        if (!rev) return;
        const entSelect = row.querySelector(".hitl-entity-select");
        const colCode = row.querySelector(".hitl-col-code");
        const colDesc = row.querySelector(".hitl-col-desc");
        const colAmt = row.querySelector(".hitl-col-amt");
        const colCred = row.querySelector(".hitl-col-cred");

        mappings.push({
            file_name: rev.file_name,
            entity_code: entSelect ? entSelect.value : rev.assigned_entity,
            account_code_col: colCode ? colCode.value.trim() : null,
            account_desc_col: colDesc ? colDesc.value.trim() : null,
            amount_col: colAmt ? colAmt.value.trim() : null,
            credit_col: colCred ? colCred.value.trim() : null
        });
    });

    try {
        const res = await fetch("/api/confirm-ingestion-mappings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mappings })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            closeHITLMappingModal();
            showToast("Mappings Confirmed", `Successfully ingested ${data.ingested_tbs ? data.ingested_tbs.length : mappings.length} trial balance(s) with confirmed mappings.`, "success");
            await fetchStatus();
            await loadPipelineData();
            switchStep(1);
        } else {
            showToast("Confirmation Error", data.detail || "Failed to confirm mappings.", "error");
        }
    } catch (err) {
        showToast("Network Error", "Failed to confirm mappings: " + err, "error");
    }
}

// HUMAN-IN-THE-LOOP (HITL) WORKBENCH
async function toggleHITLDrawer(forceOpen = false) {
    const drawer = document.getElementById("hitl-drawer");
    if (!drawer) return;
    const willOpen = forceOpen || drawer.classList.contains("translate-x-full");
    if (forceOpen) {
        drawer.classList.remove("translate-x-full");
    } else {
        drawer.classList.toggle("translate-x-full");
    }

    if (willOpen) {
        await loadHITLPending();
    }
}

async function loadHITLPending() {
    const listEl = document.getElementById("hitl-list");
    const threshEl = document.getElementById("hitl-threshold-text");
    if (!listEl) return;

    listEl.innerHTML = `<div class="p-6 text-center text-kpmg-muted text-xs">Loading items requiring human review...</div>`;

    try {
        const res = await fetch("/api/hitl/pending");
        const data = await res.json();
        pendingHITLItems = data.pending_reviews || [];
        if (threshEl) threshEl.textContent = `${((data.threshold || 0.85) * 100).toFixed(0)}%`;

        if (pendingHITLItems.length === 0) {
            listEl.innerHTML = `
                <div class="p-8 text-center bg-emerald-50 border border-emerald-200 rounded-lg text-emerald-800 text-xs space-y-1">
                    <svg class="w-8 h-8 mx-auto text-emerald-600 mb-2" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
                    <strong class="block text-sm">All Items Confident</strong>
                    <p>Zero items below AI confidence threshold. No human intervention needed.</p>
                </div>
            `;
            return;
        }

        listEl.innerHTML = pendingHITLItems.map((item, idx) => {
            const rawCode = item.suggested_group_code || item.group_code || '';
            const isUnmappedException = !rawCode || rawCode === '999999' || item.method === 'UNMAPPED_EXCEPTION' || (item.confidence === 0 && (!rawCode || rawCode === '999999'));
            
            const suggestionBlock = isUnmappedException
                ? `
                <div class="p-2.5 rounded bg-rose-50 border border-rose-200 space-y-1">
                    <span class="text-[10px] text-rose-700 font-bold uppercase">Status: Unmapped Exception (No AI Match)</span>
                    <div class="text-xs text-rose-800">
                        ${escapeHtml(item.reasoning || "Account fell below threshold or AI was offline during ingestion. Click 'Retry AI Mapping' or assign a Level 0 code.")}
                    </div>
                </div>
                `
                : `
                <div class="p-2.5 rounded bg-white border border-gray-200 space-y-1">
                    <span class="text-[10px] text-gray-500 font-bold uppercase">Gemini Agent Suggestion:</span>
                    <div class="flex items-baseline space-x-2">
                        <strong class="font-mono text-xs text-kpmg-blue">${escapeHtml(rawCode)}</strong>
                        <span class="text-xs text-gray-600">${escapeHtml(item.suggested_group_desc || item.group_description || '')}</span>
                    </div>
                </div>
                `;

            const actionButtons = isUnmappedException
                ? `
                <div class="flex items-center space-x-2 pt-1">
                    <button onclick="promptOverrideHITL('${item.entity_code}', '${item.local_code}')" class="flex-1 h-8 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white font-semibold text-xs transition">
                        Assign Target Code
                    </button>
                    <button onclick="triggerRemapPipeline()" class="px-3 h-8 rounded bg-white border border-kpmg-border text-kpmg-navy text-xs font-medium hover:bg-gray-100 transition" title="Retry AI inference with active Gemini key">
                        Retry AI
                    </button>
                </div>
                `
                : `
                <div class="flex items-center space-x-2 pt-1">
                    <button onclick="approveHITLItem('${item.entity_code}', '${item.local_code}', '${rawCode}')" class="flex-1 h-8 rounded bg-emerald-600 hover:bg-emerald-700 text-white font-semibold text-xs transition">
                        Approve Suggestion
                    </button>
                    <button onclick="promptOverrideHITL('${item.entity_code}', '${item.local_code}')" class="px-3 h-8 rounded bg-white border border-kpmg-border text-kpmg-navy text-xs font-medium hover:bg-gray-100 transition">
                        Override Code
                    </button>
                </div>
                `;

            return `
            <div class="p-4 rounded-lg border ${isUnmappedException ? 'border-rose-200 bg-rose-50/30' : 'border-amber-200 bg-amber-50/50'} space-y-3">
                <div class="flex items-center justify-between">
                    <span class="font-bold text-kpmg-navy text-xs">${escapeHtml(item.entity_code || 'General')} &bull; <code class="font-mono text-kpmg-blue">${escapeHtml(item.local_code || '')}</code></span>
                    <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold ${isUnmappedException ? 'bg-rose-100 text-rose-800' : 'bg-amber-100 text-amber-800'}">${((item.confidence || 0) * 100).toFixed(0)}% Confidence</span>
                </div>
                <div class="text-[11px] text-gray-700 font-medium">
                    ${escapeHtml(item.local_description || '')}
                </div>
                ${suggestionBlock}
                ${actionButtons}
            </div>
            `;
        }).join("");
    } catch (err) {
        listEl.innerHTML = `<div class="p-4 text-center text-rose-600 text-xs">Failed to load HITL reviews: ${err}</div>`;
    }
}

async function approveHITLItem(entityCode, localCode, groupCode) {
    if (!groupCode || groupCode === '999999') {
        showToast("Invalid Group Code", "Cannot approve placeholder 999999. Please select a valid Level 0 account code.", "warning");
        return;
    }
    try {
        const res = await fetch("/api/hitl/resolve", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                entity_code: entityCode,
                local_code: localCode,
                group_code: groupCode,
                reasoning: "Approved by user in HITL workbench"
            })
        });
        const data = await res.json();
        if (data.success) {
            showToast("Saved to Learning Memory", `Mapping for ${localCode} -> ${groupCode} saved.`, "success");
            await loadHITLPending();
            await fetchStatus();
            await loadPipelineData();
        }
    } catch (err) {
        showToast("Error", "Failed to resolve item: " + err, "error");
    }
}

function promptOverrideHITL(entityCode, localCode) {
    const overrideCode = prompt(`Enter target Group COA code for ${localCode} (e.g. 1001, 2005, 3001):`);
    if (overrideCode && overrideCode.trim()) {
        approveHITLItem(entityCode, localCode, overrideCode.trim());
    }
}

function openHITLForCode(localCode) {
    toggleHITLDrawer(true);
}

// AUDIT & OBSERVABILITY CONSOLE
let expandedNodeId = null;
let currentLineageTrace = null;
let auditSearchQuery = '';
let auditAgentFilter = 'ALL';
let auditStatusFilter = 'ALL';

function toggleNodeTraceDetails(nodeId) {
    expandedNodeId = (expandedNodeId === nodeId) ? null : nodeId;
    if (activeSection === 'AUDIT') renderObservabilityConsole();
}

function onSelectLineagePreset(val) {
    if (!val) return;
    const input = document.getElementById("lineage-query-input");
    if (input) input.value = val;
    executeLineageTrace(val);
}

async function executeLineageTrace(overrideQuery) {
    const input = document.getElementById("lineage-query-input");
    const query = overrideQuery || (input ? input.value.trim() : "") || "Cash";
    const container = document.getElementById("lineage-results-container");
    if (!container) return;

    container.innerHTML = `<div class="p-6 text-center text-kpmg-muted text-xs"><svg class="w-4 h-4 mx-auto mb-1.5 animate-spin text-kpmg-blue" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path></svg>Tracing cell formula lineage for "${query}"...</div>`;

    try {
        const res = await fetch(`/api/lineage/${encodeURIComponent(query)}`);
        const data = await res.json();
        currentLineageTrace = data;
        renderLineageGraph(data);
    } catch (err) {
        container.innerHTML = `<div class="p-4 text-center text-red-500 text-xs">Lineage trace failed: ${err}</div>`;
    }
}

function renderLineageGraph(data) {
    const container = document.getElementById("lineage-results-container");
    if (!container) return;

    if (!data || !data.found || !data.lineage_graph || data.lineage_graph.length === 0) {
        const safeQuery = escapeHtml(data?.query || '');
        container.innerHTML = `
            <div class="p-6 text-center bg-amber-50 border border-amber-200 rounded text-amber-800 text-xs">
                <strong class="block mb-1">No Direct Lineage Found</strong>
                <span>Could not resolve backward lineage for query "<strong>${safeQuery}</strong>". Please verify the account code or statement description.</span>
            </div>
        `;
        return;
    }

    const target = data.target || {};
    const nodes = data.lineage_graph || [];

    const nodesHtml = nodes.map((n) => {
        let badgeColor = "bg-blue-100 text-kpmg-blue";
        if (n.tier === 1) badgeColor = "bg-purple-100 text-purple-800";
        if (n.tier === 2) badgeColor = "bg-amber-100 text-amber-800";
        if (n.tier === 3) badgeColor = "bg-rose-100 text-rose-800";
        if (n.tier === 4) badgeColor = "bg-emerald-100 text-emerald-800";
        if (n.tier === 5) badgeColor = "bg-blue-100 text-kpmg-navy";

        return `
            <div class="relative flex-1 min-w-[200px] border border-kpmg-border rounded p-3 bg-slate-50 shadow-xs">
                <div class="flex items-center justify-between mb-1">
                    <span class="text-[10px] font-bold px-2 py-0.5 rounded ${badgeColor}">Tier ${n.tier}: ${escapeHtml(n.stage)}</span>
                    <span class="text-[10px] font-mono font-bold text-gray-500">${escapeHtml(n.status)}</span>
                </div>
                <div class="text-xs font-bold text-kpmg-navy mt-1">${escapeHtml(n.source)}</div>
                <div class="text-[11px] text-gray-600 mb-1.5">${escapeHtml(n.description)}</div>
                <div class="p-1.5 bg-white rounded border border-gray-200 font-mono text-[10px] text-kpmg-blue break-all">
                    ${escapeHtml(n.formula || 'Direct Value')}
                </div>
                <div class="mt-1.5 text-right font-mono text-xs font-bold text-gray-800">
                    ${n.amount !== undefined ? '₹ ' + formatNum(n.amount) : ''}
                </div>
            </div>
        `;
    }).join(`
        <div class="flex items-center justify-center px-1 text-kpmg-muted shrink-0">
            <svg class="w-4 h-4 text-kpmg-blue" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14 5l7 7m0 0l-7 7m7-7H3"></path></svg>
        </div>
    `);

    container.innerHTML = `
        <div class="space-y-3">
            <div class="flex items-center justify-between text-xs">
                <div>
                    Target Account: <strong class="font-mono text-kpmg-navy">${escapeHtml(target.account_code || '')}</strong> - <strong class="text-gray-800">${escapeHtml(target.account_description || data.query || '')}</strong>
                </div>
                <div class="font-mono text-xs">
                    Consolidated Total: <strong class="text-emerald-700">₹ ${formatNum(target.consolidated_net)}</strong>
                </div>
            </div>
            <div class="flex items-stretch overflow-x-auto pb-2 gap-1.5">
                ${nodesHtml}
            </div>
        </div>
    `;
}

function onAuditSearch(val) {
    auditSearchQuery = val;
    if (activeSection === 'AUDIT') renderObservabilityConsole();
}

function onAuditAgentFilter(val) {
    auditAgentFilter = val;
    if (activeSection === 'AUDIT') renderObservabilityConsole();
}

function onAuditStatusFilter(val) {
    auditStatusFilter = val;
    if (activeSection === 'AUDIT') renderObservabilityConsole();
}

// -------------------------------------------------------------
// Preliminary Consolidation Run Launcher (Fresh Run Setup)
// -------------------------------------------------------------

async function populateLauncherCompanies() {
    const select = document.getElementById("launcher-company-select");
    if (!select) return;

    if (!availableCompanies || availableCompanies.length === 0) {
        await fetchCompanies();
    }

    const curVal = select.value;
    const comps = availableCompanies || [];
    select.innerHTML = '<option value="">Select client...</option>' +
        comps.map(c => {
            const clientName = c.company_name || c.company_id;
            return `<option value="${escapeHtml(c.company_id)}" ${c.company_id === curVal ? 'selected' : ''}>
                ${escapeHtml(clientName)}
            </option>`;
        }).join("");

    // Initialize date picker to today if empty
    const dateInput = document.getElementById("launcher-run-date");
    if (dateInput && !dateInput.value) {
        const today = new Date().toISOString().split("T")[0];
        dateInput.value = today;
    }
    const runNameInput = document.getElementById("launcher-run-name");
    if (runNameInput && isLauncherActive) {
        runNameInput.value = "";
        onLauncherRunNameInput("", { skipState: true });
    }
    updateLauncherState();
}

function normalizeRunNameInput(raw) {
    return String(raw || "").trim().replace(/\s+/g, " ");
}

function checkRunNameValidity(raw) {
    const rawStr = String(raw || "");
    if (/[\x00-\x1F\x7F]/.test(rawStr)) {
        return { valid: false, message: "Control characters or line breaks are not allowed." };
    }
    const norm = normalizeRunNameInput(rawStr);
    if (!norm) {
        return { valid: false, message: "Run name is required." };
    }
    if (norm.length < 3) {
        return { valid: false, message: "Run name must be at least 3 characters." };
    }
    if (norm.length > 80) {
        return { valid: false, message: "Run name cannot exceed 80 characters." };
    }
    if (/^[=+@-]/.test(norm)) {
        return { valid: false, message: "Run name cannot start with =, +, @, or -." };
    }
    if (/[<>:"\\|?*]/.test(norm)) {
        return { valid: false, message: 'Cannot contain < > : " \\ | ? * characters.' };
    }
    if (!/^[A-Za-z0-9][A-Za-z0-9 _.\-&/()]*$/.test(norm)) {
        return { valid: false, message: "Start with a letter or number; use only letters, numbers, spaces, and - _ . & / ( )." };
    }
    return { valid: true, normalized: norm };
}

function validateLauncherRunName(showErrorState = false) {
    const input = document.getElementById("launcher-run-name");
    const hint = document.getElementById("launcher-run-name-hint");
    const countEl = document.getElementById("launcher-run-name-count");
    if (!input) return { valid: false };

    const res = checkRunNameValidity(input.value);
    const normLen = normalizeRunNameInput(input.value).length;
    if (countEl) {
        countEl.textContent = `${normLen} / 80`;
        countEl.className = normLen > 80 ? "text-[10px] font-mono text-rose-600 font-semibold" : "text-[10px] font-mono text-slate-400";
    }

    const defaultHint = '3–80 chars; letters, numbers, spaces, and <code class="font-mono text-[10px]">- _ . &amp; / ( )</code>. Cannot be changed after creation.';
    if (res.valid || (!showErrorState && !input.value.trim())) {
        input.classList.remove("border-rose-400", "ring-2", "ring-rose-200");
        if (hint) {
            hint.innerHTML = defaultHint;
            hint.className = "text-[11px] text-slate-500";
        }
    } else if (showErrorState || input.value.trim().length > 0) {
        input.classList.add("border-rose-400", "ring-2", "ring-rose-200");
        if (hint) {
            hint.textContent = res.message;
            hint.className = "text-[11px] text-rose-600 font-medium";
        }
    }
    return res;
}

function onLauncherRunNameInput(val, opts = {}) {
    validateLauncherRunName(false);
    if (!opts.skipState) updateLauncherState();
}

function onLauncherCompanyChange(companyId) {
    updateLauncherState();
}

function onLauncherDateChange(dateVal) {
    updateLauncherState();
}

function updateLauncherState() {
    const compSelect = document.getElementById("launcher-company-select");
    const dateInput = document.getElementById("launcher-run-date");
    const nameInput = document.getElementById("launcher-run-name");
    const snapshotEl = document.getElementById("launcher-company-snapshot");
    const startBtn = document.getElementById("btn-start-run");

    const compId = compSelect ? compSelect.value : "";
    const runDate = dateInput ? dateInput.value : "";
    const nameCheck = nameInput ? checkRunNameValidity(nameInput.value) : { valid: true };

    const comps = availableCompanies || [];
    const selectedComp = comps.find(c => (c.company_id || "").toLowerCase() === compId.toLowerCase());

    if (selectedComp && snapshotEl) {
        const logoEl = document.getElementById("snapshot-company-logo");
        const codeEl = document.getElementById("snapshot-company-code");
        const currEl = document.getElementById("snapshot-reporting-curr");
        const subsEl = document.getElementById("snapshot-subs-count");
        const coaEl = document.getElementById("snapshot-coa-status");

        if (logoEl) {
            if (selectedComp.has_logo) {
                logoEl.src = `/api/companies/${encodeURIComponent(selectedComp.company_id)}/logo?v=${encodeURIComponent(selectedComp.logo_updated_at || "1")}`;
                logoEl.alt = selectedComp.company_name || "Company Logo";
                logoEl.classList.remove("hidden");
            } else {
                logoEl.classList.add("hidden");
                logoEl.removeAttribute("src");
            }
        }
        if (codeEl) codeEl.textContent = selectedComp.company_code || selectedComp.company_id.toUpperCase();
        if (currEl) currEl.textContent = selectedComp.reporting_currency || "INR";
        const subCount = selectedComp.subsidiaries ? selectedComp.subsidiaries.length : (selectedComp.number_of_subsidiaries || 0);
        if (subsEl) subsEl.textContent = `${subCount} ${subCount === 1 ? 'Subsidiary' : 'Subsidiaries'}`;

        const coaCount = selectedComp.coa_account_count || 0;
        if (coaEl) {
            coaEl.textContent = coaCount > 0 ? `${coaCount} GL Accounts` : "No COA";
            coaEl.className = coaCount > 0 ? "text-[11px] font-mono text-slate-500" : "text-[11px] font-mono text-amber-600";
        }
        snapshotEl.classList.remove("hidden");
    } else if (snapshotEl) {
        snapshotEl.classList.add("hidden");
    }

    if (startBtn) {
        const canCreateRun = (typeof window.hasPerm !== "function") || window.hasPerm("pipeline.run_lifecycle");
        startBtn.disabled = !canCreateRun || !(compId && runDate && nameCheck.valid);
        if (!canCreateRun) startBtn.title = "Creating consolidation runs is restricted for your persona";
    }
}

async function triggerStartFreshRun() {
    const compSelect = document.getElementById("launcher-company-select");
    const dateInput = document.getElementById("launcher-run-date");
    const nameInput = document.getElementById("launcher-run-name");
    const denomSelect = document.getElementById("launcher-denomination-select");
    const startBtn = document.getElementById("btn-start-run");

    const compId = compSelect ? compSelect.value : "";
    const runDate = dateInput ? dateInput.value : "";
    const denomVal = denomSelect ? denomSelect.value : "units";
    const nameCheck = nameInput ? validateLauncherRunName(true) : { valid: false, message: "Run name is required." };

    if (!nameCheck.valid) {
        if (nameInput) {
            nameInput.classList.remove("shake-error");
            void nameInput.offsetWidth;
            nameInput.classList.add("shake-error");
            nameInput.focus();
        }
        showToast("Invalid Run Name", nameCheck.message || "Please enter a valid Run Name.", "warning");
        return;
    }
    if (!compId) {
        showToast("Company Required", "Please select a client company from the dropdown.", "warning");
        return;
    }
    if (!runDate) {
        showToast("Run Date Required", "Please select a run cutoff date using the calendar.", "warning");
        return;
    }

    if (startBtn) {
        startBtn.disabled = true;
        startBtn.innerHTML = `<span>Starting...</span>`;
    }

    try {
        const res = await fetch("/api/runs/create", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                company_id: compId,
                run_date: runDate,
                run_name: nameCheck.normalized,
                denomination: denomVal
            })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            const errMsg = data.detail || "Failed to create fresh consolidation run.";
            if (nameInput && /run name/i.test(errMsg)) {
                const hint = document.getElementById("launcher-run-name-hint");
                nameInput.classList.add("border-rose-400", "ring-2", "ring-rose-200");
                nameInput.classList.remove("shake-error");
                void nameInput.offsetWidth;
                nameInput.classList.add("shake-error");
                if (hint) {
                    hint.textContent = errMsg;
                    hint.className = "text-[11px] text-rose-600 font-medium";
                }
                nameInput.focus();
            }
            showToast("Run Creation Error", errMsg, "error");
            if (startBtn) {
                startBtn.disabled = false;
                startBtn.innerHTML = `<span>Start Consolidation</span><svg class="w-4 h-4 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14 5l7 7m0 0l-7 7m7-7H3"/></svg>`;
            }
            return;
        }

        resetRunClientCaches();
        isLauncherActive = false;
        activeRunId = data.run.run_id;
        activeRunName = data.run.run_name;
        activeRunPeriod = runDate || data.run.run_date || "";
        activeDenomination = data.run.denomination || denomVal;
        activeDenominationFactor = data.run.denomination_factor || 1.0;
        activeDenominationLabel = data.run.denomination_label || 'Units';
        activeStep = 1;

        await fetchStatus();
        await loadPipelineData();

        isNavigatingDirectly = true;
        switchNavSection('PIPELINE');
        isNavigatingDirectly = false;

        switchStep(1);
        showToast("Consolidation Run Initialized", `Created ${data.run.run_name}`, "success");
    } catch (err) {
        showToast("Network Error", "Failed to start fresh run: " + err, "error");
    } finally {
        if (startBtn) {
            startBtn.disabled = false;
            startBtn.innerHTML = `<span>Start Consolidation</span><svg class="w-4 h-4 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14 5l7 7m0 0l-7 7m7-7H3"/></svg>`;
        }
    }
}

function returnToLauncher() {
    resetRunClientCaches();
    isLauncherActive = true;
    activeRunId = null;
    activeRunName = null;
    activeRunPeriod = null;
    try {
        fetch("/api/runs/launcher-mode", { method: "POST" });
    } catch (_) { }
    switchNavSection('PIPELINE');
}

let globalPipelineSteps = [
    { step_number: 1, name: "Ingestion", step_id: "ingestion", agent_role: "TBValidatorAgent" },
    { step_number: 2, name: "Mapping", step_id: "mapping", agent_role: "COAMappingAgent" },
    { step_number: 3, name: "Translation", step_id: "translation", agent_role: "IndAS21FXTranslatorAgent" },
    { step_number: 4, name: "Eliminations", step_id: "eliminations", agent_role: "IntercompanyMatchingAgent" },
    { step_number: 5, name: "Goodwill", step_id: "goodwill", agent_role: "GoodwillEngineAgent" },
    { step_number: 6, name: "Consolidation", step_id: "consolidation", agent_role: "ConsolidationAggregatorAgent" },
    { step_number: 7, name: "Statements", step_id: "statements", agent_role: "DeliverableBuilderAgent", is_terminal: true },
];

async function loadPipelineStepsMetadata() {
    try {
        const res = await fetch("/api/pipeline/steps");
        const data = await res.json();
        if (data.success && Array.isArray(data.steps) && data.steps.length > 0) {
            globalPipelineSteps = data.steps;
        }
    } catch (_) { }
}

function isFormatPreviewStep(step) {
    const s = globalPipelineSteps.find(item => item.step_number === step);
    return s ? Boolean(s.supports_format_preview || s.is_terminal) : (step === 7);
}

function getStepTitle(step) {
    const s = globalPipelineSteps.find(item => item.step_number === step);
    return s ? s.name : `Step ${step}`;
}

function getTotalPipelineSteps() {
    return globalPipelineSteps.length || 7;
}

function getTerminalStepTitle() {
    const term = globalPipelineSteps.find(s => s.is_terminal);
    return term ? term.name : (globalPipelineSteps[globalPipelineSteps.length - 1]?.name || "Statements");
}

// -------------------------------------------------------------
// Audit Consolidation Run Ledger & Resumption Hub
// -------------------------------------------------------------

let auditCompanyEventsList = [];
let activeAuditLedgerTab = "RUNS"; // 'RUNS' | 'COMPANY_EVENTS'

function switchAuditLedgerTab(tabKey) {
    activeAuditLedgerTab = tabKey === "COMPANY_EVENTS" ? "COMPANY_EVENTS" : "RUNS";
    const runsBtn = document.getElementById("audit-tab-btn-runs");
    const evBtn = document.getElementById("audit-tab-btn-company-events");
    const runsBox = document.getElementById("audit-runs-ledger-content");
    const evBox = document.getElementById("audit-company-events-content");
    const statusFilter = document.getElementById("audit-filter-status");
    if (runsBtn) runsBtn.classList.toggle("active", activeAuditLedgerTab === "RUNS");
    if (evBtn) evBtn.classList.toggle("active", activeAuditLedgerTab === "COMPANY_EVENTS");
    if (runsBox) runsBox.classList.toggle("hidden", activeAuditLedgerTab !== "RUNS");
    if (evBox) evBox.classList.toggle("hidden", activeAuditLedgerTab !== "COMPANY_EVENTS");
    if (statusFilter) statusFilter.classList.toggle("hidden", activeAuditLedgerTab !== "RUNS");
    if (activeAuditLedgerTab === "COMPANY_EVENTS") {
        renderCompanyAuditEventsTable();
    } else {
        renderAuditRunsTable();
    }
}

async function fetchAndRenderAuditRuns() {
    const container = document.getElementById("audit-runs-ledger-content");
    const evContainer = document.getElementById("audit-company-events-content");
    if (!container) return;

    try {
        const [resRuns, resEvents] = await Promise.all([
            fetch("/api/runs"),
            fetch("/api/audit/company-events").catch(() => null),
        ]);
        const data = await resRuns.json();
        auditRunsList = data.runs || [];
        if (resEvents && resEvents.ok) {
            const evData = await resEvents.json().catch(() => ({}));
            auditCompanyEventsList = evData.events || [];
        } else {
            auditCompanyEventsList = [];
        }
        const runsCntEl = document.getElementById("audit-runs-count");
        const evCntEl = document.getElementById("audit-company-events-count");
        if (runsCntEl) runsCntEl.textContent = String(auditRunsList.length);
        if (evCntEl) evCntEl.textContent = String(auditCompanyEventsList.length);
        populateAuditCompanyFilter();
        renderAuditRunsTable();
        renderCompanyAuditEventsTable();
    } catch (err) {
        container.innerHTML = `<div class="p-8 text-center text-red-500 text-xs">Failed to load consolidation runs: ${escapeHtml(err.message)}</div>`;
        if (evContainer) {
            evContainer.innerHTML = `<div class="p-8 text-center text-red-500 text-xs">Failed to load audit events: ${escapeHtml(err.message)}</div>`;
        }
    }
}

function populateAuditCompanyFilter() {
    const select = document.getElementById("audit-filter-company");
    if (!select) return;

    const companies = Array.from(new Set([
        ...auditRunsList.map(r => r.company_name),
        ...auditCompanyEventsList.map(e => e.company_name),
    ].filter(Boolean)));
    const curVal = select.value;
    select.innerHTML = '<option value="ALL">All Companies</option>' +
        companies.map(c => `<option value="${escapeHtml(c)}" ${c === curVal ? 'selected' : ''}>${escapeHtml(c)}</option>`).join("");
}

function handleRunSearch(val) {
    auditRunSearchQuery = (val || "").trim().toLowerCase();
    auditCurrentPage = 1;
    const clearBtn = document.getElementById("btn-clear-run-search");
    if (clearBtn) {
        if (auditRunSearchQuery) clearBtn.classList.remove("hidden");
        else clearBtn.classList.add("hidden");
    }
    if (activeAuditLedgerTab === "COMPANY_EVENTS") {
        renderCompanyAuditEventsTable();
    } else {
        renderAuditRunsTable();
    }
}

function clearRunSearch() {
    const input = document.getElementById("audit-runs-search");
    if (input) input.value = "";
    auditCurrentPage = 1;
    handleRunSearch("");
}

function handleRunCompanyFilter(val) {
    auditFilterCompany = val || "ALL";
    auditCurrentPage = 1;
    if (activeAuditLedgerTab === "COMPANY_EVENTS") {
        renderCompanyAuditEventsTable();
    } else {
        renderAuditRunsTable();
    }
}

function handleRunStatusFilter(val) {
    auditFilterStatus = val || "ALL";
    auditCurrentPage = 1;
    renderAuditRunsTable();
}

function renderAuditRunsTable() {
    const container = document.getElementById("audit-runs-ledger-content");
    if (!container) return;

    // Group runs into parent anchors and child revisions
    const childrenByParent = {};
    const childRunsList = [];

    auditRunsList.forEach(r => {
        if (r.parent_run_id) {
            if (!childrenByParent[r.parent_run_id]) {
                childrenByParent[r.parent_run_id] = [];
            }
            childrenByParent[r.parent_run_id].push(r);
            childRunsList.push(r);
        }
    });

    Object.keys(childrenByParent).forEach(pId => {
        childrenByParent[pId].sort((a, b) => (a.version || 1) - (b.version || 1));
    });

    // Build hierarchical ordered list
    const hierarchicalList = [];
    const visitedRuns = new Set();

    auditRunsList.forEach(r => {
        if (!r.parent_run_id) {
            hierarchicalList.push({ run: r, isChild: false, parentRunId: null });
            visitedRuns.add(r.run_id);
            const kids = childrenByParent[r.run_id] || [];
            kids.forEach(k => {
                hierarchicalList.push({ run: k, isChild: true, parentRunId: r.run_id });
                visitedRuns.add(k.run_id);
            });
        }
    });

    auditRunsList.forEach(r => {
        if (!visitedRuns.has(r.run_id)) {
            hierarchicalList.push({ run: r, isChild: Boolean(r.parent_run_id), parentRunId: r.parent_run_id });
            visitedRuns.add(r.run_id);
        }
    });

    let filtered = hierarchicalList.slice();

    if (auditRunSearchQuery) {
        filtered = filtered.filter(item => {
            const r = item.run;
            return (r.run_name || "").toLowerCase().includes(auditRunSearchQuery) ||
                (r.company_name || "").toLowerCase().includes(auditRunSearchQuery) ||
                (r.run_date || "").toLowerCase().includes(auditRunSearchQuery) ||
                (r.run_id || "").toLowerCase().includes(auditRunSearchQuery) ||
                (item.parentRunId || "").toLowerCase().includes(auditRunSearchQuery);
        });
    }

    if (auditFilterCompany !== "ALL") {
        filtered = filtered.filter(item => (item.run.company_name || "").toLowerCase() === auditFilterCompany.toLowerCase());
    }

    if (auditFilterStatus !== "ALL") {
        filtered = filtered.filter(item => (item.run.status || "").toUpperCase() === auditFilterStatus.toUpperCase());
    }

    if (filtered.length === 0) {
        container.innerHTML = `
            <div class="border border-slate-200 rounded-xl bg-slate-50/50 p-8 text-center space-y-2">
                <p class="text-xs text-slate-600 font-medium">No consolidation runs match ${auditRunSearchQuery ? `search query <strong class="text-kpmg-navy">"${escapeHtml(auditRunSearchQuery)}"</strong>` : 'current filter criteria'}.</p>
                <button onclick="clearAllRunFilters()" class="text-xs text-kpmg-blue font-semibold hover:underline cursor-pointer">Reset filters</button>
            </div>
        `;
        return;
    }

    const totalPages = Math.max(1, Math.ceil(filtered.length / auditPageSize));
    if (auditCurrentPage > totalPages) {
        auditCurrentPage = totalPages;
    }
    if (auditCurrentPage < 1) {
        auditCurrentPage = 1;
    }

    const startIndex = (auditCurrentPage - 1) * auditPageSize;
    const endIndex = Math.min(startIndex + auditPageSize, filtered.length);
    const pagedRuns = filtered.slice(startIndex, endIndex);

    const rowsHtml = pagedRuns.map(item => {
        const run = item.run;
        const isChild = item.isChild;
        const isFinalized = Boolean(run.is_finalized || run.status === "FINALIZED");
        const totalSteps = getTotalPipelineSteps();
        const terminalTitle = getTerminalStepTitle();
        const compSet = new Set(run.completed_steps || []);
        let allStepsDone = compSet.size >= totalSteps;
        if (allStepsDone) {
            for (let i = 1; i <= totalSteps; i++) {
                if (!compSet.has(i)) {
                    allStepsDone = false;
                    break;
                }
            }
        }
        const isDone = Boolean((run.is_completed && allStepsDone) || allStepsDone);
        const stepNum = run.current_step || 1;
        const stepTitle = getStepTitle(stepNum);

        const isAuditLockedRow = Boolean(run.is_audit_locked) && isDone;
        const rowCommentCnt = Number(run.comment_count || 0);

        // Plain-text Status Typography Invariant (no pill boxes/borders in Audit status column)
        let statusText = "";
        if (isAuditLockedRow) {
            statusText = isChild ? `Audit Sealed (v${run.version || 2})` : `Audit Sealed (Original)`;
        } else if (isFinalized && isDone) {
            statusText = isChild ? `Finalized (v${run.version || 2})` : `Finalized (Original)`;
        } else if (isDone) {
            statusText = isChild ? `${terminalTitle} (Draft Revision)` : `Step ${totalSteps}: ${terminalTitle} (Completed)`;
        } else {
            statusText = isChild
                ? `Step ${stepNum}: ${escapeHtml(stepTitle)} (Revision)`
                : `Step ${stepNum}: ${escapeHtml(stepTitle)} (In Progress)`;
        }

        const canTelemetry = (typeof window.hasPerm !== "function") || window.hasPerm("audit.telemetry");
        const canComments = (typeof window.hasPerm !== "function") || window.hasPerm("audit.comments");
        const canLock = (typeof window.hasPerm !== "function") || window.hasPerm("audit.lock");
        const canResume = (typeof window.hasPerm !== "function") || window.hasPerm("audit.resume");

        const commentRowBtn = canComments ? _buildCommentsGhostBtnHtml({
            runId: run.run_id,
            count: rowCommentCnt,
            sizeClass: "w-7 h-7",
            iconClass: "w-3.5 h-3.5",
            stopPropagation: true,
        }) : "";

        const sealRowBtn = (isDone && canLock)
            ? _buildAuditLockGhostBtnHtml({
                runId: run.run_id,
                runName: run.run_name || run.run_id,
                isFinalized,
                isAuditLocked: isAuditLockedRow,
                lockedBy: run.audit_locked_by || "",
                lockedAt: run.audit_locked_at || "",
                lockComment: run.audit_lock_comment || "",
                sizeClass: "w-7 h-7",
                iconClass: "w-3.5 h-3.5",
                metaKey: `audit_${run.run_id}`,
                stopPropagation: true,
            })
            : "";

        const inspectBtn = `
            ${canTelemetry ? `
            <button onclick="event.stopPropagation(); openRunTelemetryDrawer('${escapeHtml(run.run_id)}', event)"
                class="w-7 h-7 rounded text-slate-400 hover:text-kpmg-blue hover:bg-blue-50 transition flex items-center justify-center cursor-pointer btn-tactile"
                title="Inspect Step Telemetry & Token Cost">
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
                </svg>
            </button>` : ""}
            ${commentRowBtn}
            ${sealRowBtn}
        `;

        let actionButton = "";
        if (!canResume) {
            actionButton = `<div class="flex items-center space-x-1">${inspectBtn}</div>`;
        } else if (isFinalized && isDone) {
            actionButton = `
                <div class="flex items-center space-x-1">
                    ${inspectBtn}
                    <button onclick="event.stopPropagation(); triggerViewRun('${escapeHtml(run.run_id)}')"
                        class="h-7 px-3 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 hover:text-kpmg-navy text-[11px] font-semibold transition flex items-center space-x-1 border border-slate-200 shadow-2xs btn-tactile cursor-pointer"
                        title="View Final Deliverable (Read-Only)">
                        <svg class="w-3 h-3 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                        </svg>
                        <span>View</span>
                    </button>
                </div>
            `;
        } else if (isDone) {
            actionButton = `
                <div class="flex items-center space-x-1">
                    ${inspectBtn}
                    <button onclick="event.stopPropagation(); triggerViewRun('${escapeHtml(run.run_id)}')"
                        class="h-7 px-3 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 hover:text-kpmg-navy text-[11px] font-semibold transition flex items-center space-x-1 border border-slate-200 shadow-2xs btn-tactile cursor-pointer"
                        title="View & Edit Completed Statements (Step ${totalSteps})">
                        <svg class="w-3 h-3 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                        </svg>
                        <span>View / Edit</span>
                    </button>
                </div>
            `;
        } else {
            actionButton = `
                <div class="flex items-center space-x-1">
                    ${inspectBtn}
                    <button onclick="event.stopPropagation(); triggerResumeRun('${escapeHtml(run.run_id)}')"
                        class="h-7 px-3 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition flex items-center space-x-1 shadow-xs btn-tactile cursor-pointer"
                        title="Resume Consolidation Run at Step ${stepNum}">
                        <svg class="w-3 h-3 text-[#ACEAFF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                        </svg>
                        <span>${isChild ? 'Resume Revision' : 'Resume'}</span>
                    </button>
                </div>
            `;
        }

        const rowBg = isChild
            ? 'bg-slate-50/50 hover:bg-slate-100/70 border-b border-slate-100 cursor-pointer transition'
            : 'hover:bg-slate-50/80 transition-colors border-b border-slate-100 cursor-pointer';

        const runNameCell = isChild
            ? `
                <td class="py-2.5 px-3">
                    <div class="flex items-start space-x-2 pl-4 sm:pl-6">
                        <span class="text-slate-400 font-mono text-sm leading-tight select-none">↳</span>
                        <div class="min-w-0">
                            <div class="flex items-center space-x-1.5 flex-wrap">
                                <span class="font-bold text-xs text-kpmg-navy">${escapeHtml(run.run_name || run.run_id)}</span>
                                <span class="px-1.5 py-0.2 rounded text-[9px] font-mono bg-purple-50 text-purple-700 border border-purple-200 font-bold">v${run.version || 2} · Revision</span>
                            </div>
                            <div class="text-[10px] font-mono text-slate-400 flex items-center space-x-1 mt-0.5">
                                <span>${escapeHtml(run.run_id)}</span>
                                <span>·</span>
                                <span class="text-slate-500">Branched from <strong class="font-mono text-slate-600">${escapeHtml(run.parent_run_id || '')}</strong></span>
                            </div>
                        </div>
                    </div>
                </td>
            `
            : `
                <td class="py-2.5 px-3">
                    <div class="flex items-center space-x-1.5 flex-wrap">
                        <span class="font-bold text-xs text-kpmg-navy">${escapeHtml(run.run_name || run.run_id)}</span>
                        ${(childrenByParent[run.run_id] && childrenByParent[run.run_id].length > 0) || isFinalized ? `<span class="px-1.5 py-0.2 rounded text-[9px] font-mono bg-slate-100 text-slate-600 font-medium">Original (v1)</span>` : ''}
                    </div>
                    <div class="text-[10px] font-mono text-slate-400 mt-0.5">${escapeHtml(run.run_id)}</div>
                </td>
            `;

        return `
            <tr class="${rowBg}" onclick="openRunTelemetryDrawer('${escapeHtml(run.run_id)}', event)" title="Click to view deep step telemetry & AI token cost breakdown">
                ${runNameCell}
                <td class="py-2.5 px-3">
                    <div class="font-semibold text-xs text-slate-800">${escapeHtml(run.company_name || '—')}</div>
                    <div class="flex items-center space-x-1.5 mt-0.5">
                        <span class="px-1.5 py-0.2 rounded text-[9px] font-mono bg-slate-100 text-slate-600">${escapeHtml(run.company_code || '—')}</span>
                        <span class="px-1.5 py-0.2 rounded text-[9px] font-mono bg-blue-50 text-kpmg-blue font-bold">${escapeHtml(run.reporting_currency || 'INR')}</span>
                    </div>
                </td>
                <td class="py-2.5 px-3 font-mono text-xs text-slate-700 font-medium">
                    ${run.run_date ? escapeHtml(formatDateOnly(run.run_date)) : '—'}
                </td>
                <td class="py-2.5 px-3 text-xs text-slate-600">
                    <span class="font-semibold text-slate-800">${run.entity_count || 1}</span> Entities
                </td>
                <td class="py-2.5 px-3 font-medium text-xs text-slate-700 whitespace-nowrap">
                    ${statusText}
                </td>
                <td class="py-2.5 px-3 text-xs text-slate-500 whitespace-nowrap">
                    ${formatDateTime(run.created_at)}
                </td>
                <td class="py-2.5 px-3 text-right">
                    <div class="flex items-center justify-end">
                        ${actionButton}
                    </div>
                </td>
            </tr>
        `;
    }).join("");

    const paginationHtml = renderPaginationControls({
        idPrefix: "audit-page",
        currentPage: auditCurrentPage,
        totalItems: filtered.length,
        pageSize: auditPageSize,
        pageSizeOptions: [10, 25, 50, 100],
        itemLabelSingular: "consolidation run",
        itemLabelPlural: "consolidation runs",
        onPageChangeFnName: "goToAuditPage",
        onPageSizeChangeFnName: "changeAuditPageSize"
    });

    container.innerHTML = `
        <div class="rounded-xl border border-slate-200/90 shadow-2xs bg-white overflow-hidden">
            <div class="overflow-x-auto">
                <table class="w-full text-left border-collapse text-xs">
                    <thead class="bg-slate-50/90 border-b border-slate-200 text-[10px] font-bold text-slate-500 uppercase tracking-wider sticky top-0 z-10 select-none">
                        <tr>
                            <th class="py-2.5 px-3">Run Name / Code</th>
                            <th class="py-2.5 px-3">Client Company</th>
                            <th class="py-2.5 px-3">Run Date (Cutoff)</th>
                            <th class="py-2.5 px-3">Scope</th>
                            <th class="py-2.5 px-3">Progress / Status</th>
                            <th class="py-2.5 px-3">Created</th>
                            <th class="py-2.5 px-3 text-right">Action</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100 bg-white">
                        ${rowsHtml}
                    </tbody>
                </table>
            </div>
            ${paginationHtml}
        </div>
    `;
}

function goToAuditPage(page) {
    auditCurrentPage = Math.max(1, page);
    renderAuditRunsTable();
}

function changeAuditPageSize(newSize) {
    if (!newSize || newSize <= 0) return;
    const oldStartIndex = (auditCurrentPage - 1) * auditPageSize;
    auditPageSize = newSize;
    auditCurrentPage = Math.floor(oldStartIndex / newSize) + 1;
    renderAuditRunsTable();
}

function clearAllRunFilters() {
    auditRunSearchQuery = "";
    auditFilterCompany = "ALL";
    auditFilterStatus = "ALL";
    auditCurrentPage = 1;
    const searchInput = document.getElementById("audit-runs-search");
    if (searchInput) searchInput.value = "";
    const compSelect = document.getElementById("audit-filter-company");
    if (compSelect) compSelect.value = "ALL";
    const statusSelect = document.getElementById("audit-filter-status");
    if (statusSelect) statusSelect.value = "ALL";
    renderAuditRunsTable();
}

async function triggerResumeRun(runId) {
    try {
        const res = await fetch("/api/runs/resume", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ run_id: runId })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            showToast("Resume Failed", data.detail || "Unable to resume run", "error");
            return;
        }

        resetRunClientCaches();
        isLauncherActive = false;
        activeRunId = data.run_id;
        activeRunName = data.run_name;
        activeRunPeriod = data.run_date || (data.state && data.state.period) || "";
        if (data.denomination) {
            activeDenomination = data.denomination;
            activeDenominationFactor = data.denomination_factor || 1.0;
            activeDenominationLabel = data.denomination_label || 'Units';
        }

        const totalSteps = getTotalPipelineSteps();
        const targetStep = Math.max(1, Math.min(totalSteps, data.current_step || 1));
        activeStep = targetStep;

        await fetchStatus();
        await loadPipelineData();

        isNavigatingDirectly = true;
        switchNavSection('PIPELINE');
        isNavigatingDirectly = false;

        switchStep(targetStep);

        showToast("Run Resumed", `Resumed ${data.run_name} at Step ${targetStep}`, "success");
    } catch (err) {
        showToast("Resume Error", "Network error resuming run: " + err, "error");
    }
}

async function triggerViewRun(runId) {
    try {
        const res = await fetch("/api/runs/resume", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ run_id: runId })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            showToast("View Failed", data.detail || "Unable to view run", "error");
            return;
        }

        resetRunClientCaches();
        isLauncherActive = false;
        activeRunId = data.run_id;
        activeRunName = data.run_name;
        activeRunPeriod = data.run_date || (data.state && data.state.period) || "";
        if (data.denomination) {
            activeDenomination = data.denomination;
            activeDenominationFactor = data.denomination_factor || 1.0;
            activeDenominationLabel = data.denomination_label || 'Units';
        }

        const totalSteps = getTotalPipelineSteps();
        const targetStep = data.is_completed ? totalSteps : Math.max(1, Math.min(totalSteps, data.current_step || 1));
        activeStep = targetStep;

        await fetchStatus();
        await loadPipelineData();

        isNavigatingDirectly = true;
        switchNavSection('PIPELINE');
        isNavigatingDirectly = false;

        switchStep(targetStep);
        showToast("Viewing Run", `Loaded ${data.is_completed ? 'completed statements' : 'step ' + targetStep} for ${data.run_name}`, "info");
    } catch (err) {
        showToast("View Error", "Network error opening run: " + err, "error");
    }
}

async function openRunTelemetryDrawer(runId, event) {
    if (event && event.stopPropagation) event.stopPropagation();
    closeStep7Popovers();
    closeAllDrawers();
    const drawer = document.getElementById("telemetry-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    const container = document.getElementById("telemetry-drawer-content");
    const subTitle = document.getElementById("telemetry-run-subtitle");

    if (backdrop) backdrop.classList.remove("hidden");
    if (drawer) drawer.classList.remove("translate-x-full");

    if (container) {
        container.innerHTML = `
            <div class="p-12 text-center text-slate-500">
                <svg class="w-8 h-8 text-kpmg-blue animate-spin mx-auto mb-3" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path>
                </svg>
                <div class="text-xs font-semibold text-kpmg-navy">Loading execution telemetry & cost analysis...</div>
            </div>
        `;
    }

    try {
        const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/details`);
        const data = await res.json();
        if (!res.ok || !data.success) {
            if (container) container.innerHTML = `<div class="p-6 text-center text-rose-600">Failed to load run telemetry: ${escapeHtml(data.detail || 'Unknown error')}</div>`;
            return;
        }

        if (subTitle) {
            subTitle.textContent = `${data.company_name || data.company_code} · ${data.run_name || data.run_id}`;
        }

        const cost = data.total_cost || {};
        const steps = data.step_breakdowns || [];

        let stepCardsHtml = steps.map(s => {
            const tok = s.token_usage || {};
            const sCost = s.cost || {};
            const isCompleted = s.status === 'SUCCESS';
            const isWarning = s.status === 'WARNING';
            const isFailed = s.status === 'FAILED';

            const statusClass = isCompleted
                ? 'text-emerald-700 bg-emerald-50 border-emerald-200'
                : isWarning
                    ? 'text-amber-700 bg-amber-50 border-amber-200'
                    : isFailed
                        ? 'text-rose-700 bg-rose-50 border-rose-200'
                        : 'text-slate-600 bg-slate-100 border-slate-200';

            const detHtml = (s.deterministic_summary && s.deterministic_summary.length > 0)
                ? s.deterministic_summary.map(d => `<li class="flex items-start space-x-1.5"><span class="text-emerald-600 font-bold">✓</span><span>${escapeHtml(d)}</span></li>`).join("")
                : `<li class="text-slate-400 italic">No deterministic rules logged for this step.</li>`;

            const llmHtml = (s.llm_summary && s.llm_summary.length > 0)
                ? s.llm_summary.map(l => `<li class="flex items-start space-x-1.5"><span class="text-blue-500 font-bold">&bull;</span><span>${escapeHtml(l)}</span></li>`).join("")
                : `<li class="text-slate-400 italic">Deterministic execution only (Zero LLM queries needed).</li>`;

            return `
                <div class="border border-slate-200/90 rounded-xl bg-white shadow-2xs overflow-hidden">
                    <div class="px-4 py-3 bg-slate-50/80 border-b border-slate-200/80 flex items-center justify-between">
                        <div class="flex items-center space-x-2">
                            <span class="w-5 h-5 rounded-full bg-kpmg-navy text-white text-[10px] font-bold flex items-center justify-center">${s.step_number}</span>
                            <div>
                                <span class="font-bold text-xs text-kpmg-navy">${escapeHtml(s.name)}</span>
                                <span class="text-[10px] font-mono text-slate-400 ml-1.5">(${escapeHtml(s.agent_role)})</span>
                            </div>
                        </div>
                        <div class="flex items-center space-x-2">
                            <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold border ${statusClass}">${s.status}</span>
                            <span class="text-[10px] font-mono text-slate-500">${s.execution_time_ms ? s.execution_time_ms + 'ms' : '—'}</span>
                        </div>
                    </div>

                    <div class="p-4 space-y-3">
                        <!-- Cost & Token Metric Box -->
                        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 bg-slate-50 p-2.5 rounded-lg border border-slate-100">
                            <div>
                                <div class="text-[10px] text-slate-400 font-medium">Prompt Tokens</div>
                                <div class="font-mono font-bold text-slate-700 text-xs">${(tok.prompt_tokens || 0).toLocaleString()}</div>
                            </div>
                            <div>
                                <div class="text-[10px] text-slate-400 font-medium">Completion Tokens</div>
                                <div class="font-mono font-bold text-slate-700 text-xs">${(tok.completion_tokens || 0).toLocaleString()}</div>
                            </div>
                            <div>
                                <div class="text-[10px] text-slate-400 font-medium">Step Tokens</div>
                                <div class="font-mono font-bold text-kpmg-navy text-xs">${(tok.total_tokens || 0).toLocaleString()}</div>
                            </div>
                            <div>
                                <div class="text-[10px] text-slate-400 font-medium">Tentative Cost</div>
                                <div class="font-mono font-bold text-emerald-700 text-xs">${sCost.cost_usd_formatted || '$0.00'}</div>
                            </div>
                        </div>

                        <!-- Deterministic Actions -->
                        <div>
                            <div class="text-[11px] font-bold text-slate-700 mb-1 flex items-center space-x-1">
                                <svg class="w-3.5 h-3.5 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
                                <span>Deterministic Decisions (Accounting Rules & Formulas)</span>
                            </div>
                            <ul class="space-y-1 text-[11px] text-slate-600 pl-1">
                                ${detHtml}
                            </ul>
                        </div>

                        <!-- LLM Reasoning & Usage -->
                        <div>
                            <div class="text-[11px] font-bold text-slate-700 mb-1 flex items-center space-x-1">
                                <svg class="w-3.5 h-3.5 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
                                <span>LLM Reasoning & Attribution</span>
                            </div>
                            <ul class="space-y-1 text-[11px] text-slate-600 pl-1">
                                ${llmHtml}
                            </ul>
                        </div>

                        ${s.details ? `
                            <div class="text-[10px] font-mono text-slate-400 pt-1 border-t border-slate-100">
                                <strong>Telemetry:</strong> ${escapeHtml(s.details)}
                            </div>
                        ` : ''}
                    </div>
                </div>
            `;
        }).join("");

        if (container) {
            container.innerHTML = `
                <!-- Executive Summary KPI Card (Obsidian Lacquer Luxury Styling) -->
                <div class="rounded-xl p-4 bg-[#0B0F17] border border-white/10 text-white shadow-xl space-y-3">
                    <div class="flex items-center justify-between border-b border-white/10 pb-2.5">
                        <div>
                            <span class="text-[10px] uppercase font-bold tracking-wider text-slate-400">Active AI Model</span>
                            <div class="font-mono font-bold text-sm text-white">${escapeHtml(data.model || 'gemini-1.5-flash')}</div>
                        </div>
                        <div class="text-right">
                            <span class="text-[10px] uppercase font-bold tracking-wider text-slate-400">Consolidation Engine</span>
                            <div class="font-mono font-bold text-sm text-[#ACEAFF]">Dual-Path Multi-Agent</div>
                        </div>
                    </div>

                    <div class="grid grid-cols-2 gap-3 pt-1">
                        <div class="bg-white/5 rounded-lg p-3 border border-white/10">
                            <div class="text-[10px] text-slate-400 font-medium">Total Token Usage</div>
                            <div class="font-mono font-bold text-base text-white mt-0.5">${(cost.total_tokens || 0).toLocaleString()} <span class="text-[10px] font-normal text-slate-400">tokens</span></div>
                            <div class="text-[10px] font-mono text-slate-400 mt-0.5">Prompt: ${(cost.prompt_tokens || 0).toLocaleString()} · Comp: ${(cost.completion_tokens || 0).toLocaleString()}</div>
                        </div>
                        <div class="bg-white/5 rounded-lg p-3 border border-white/10">
                            <div class="text-[10px] text-slate-400 font-medium">Tentative Model Cost (USD)</div>
                            <div class="font-mono font-bold text-base text-[#ACEAFF] mt-0.5">${cost.cost_usd_formatted || '$0.00'}</div>
                            <div class="text-[10px] font-mono text-emerald-400 mt-0.5">Audited & Trace Verified</div>
                        </div>
                    </div>
                </div>

                <!-- Section Header -->
                <div class="flex items-center justify-between pt-1">
                    <h4 class="font-bold text-xs uppercase tracking-wider text-slate-500">Stepwise Execution Ledger (${steps.length} Steps)</h4>
                    <span class="text-[10px] font-mono text-slate-400">Total Events: ${data.audit_trail_count || 0}</span>
                </div>

                <!-- Step Cards -->
                <div class="space-y-3">
                    ${stepCardsHtml}
                </div>
            `;
        }
    } catch (err) {
        if (container) {
            container.innerHTML = `<div class="p-6 text-center text-rose-600">Network error fetching run telemetry: ${escapeHtml(String(err))}</div>`;
        }
    }
}

function renderCompanyAuditEventsTable() {
    const container = document.getElementById("audit-company-events-content");
    if (!container) return;

    let filtered = auditCompanyEventsList.slice();
    if (auditRunSearchQuery) {
        filtered = filtered.filter(ev =>
            (ev.company_name || "").toLowerCase().includes(auditRunSearchQuery) ||
            (ev.company_code || "").toLowerCase().includes(auditRunSearchQuery) ||
            (ev.action_label || "").toLowerCase().includes(auditRunSearchQuery) ||
            (ev.coa_filename || "").toLowerCase().includes(auditRunSearchQuery) ||
            (ev.actor_username || "").toLowerCase().includes(auditRunSearchQuery) ||
            (ev.provenance_label || "").toLowerCase().includes(auditRunSearchQuery)
        );
    }
    if (auditFilterCompany !== "ALL") {
        filtered = filtered.filter(ev => (ev.company_name || "").toLowerCase() === auditFilterCompany.toLowerCase());
    }

    if (filtered.length === 0) {
        container.innerHTML = `
            <div class="border border-slate-200 rounded-xl bg-slate-50/50 p-8 text-center space-y-2">
                <p class="text-xs text-slate-600 font-medium">No Company Profile or COA AI audit events recorded yet.</p>
                <p class="text-[11px] text-slate-400">Creating or updating a Company Profile records its governance changes and COA AI token/cost telemetry here automatically.</p>
            </div>
        `;
        return;
    }

    const canTelemetry = (typeof window.hasPerm !== "function") || window.hasPerm("audit.telemetry");
    let cumTokens = 0;
    let cumUsd = 0;
    let cumInr = 0;
    let coaChangedCount = 0;
    let anyRedacted = false;
    filtered.forEach((ev) => {
        if (ev.telemetry_redacted) anyRedacted = true;
        if (ev.coa_changed) coaChangedCount += 1;
        cumTokens += Number((ev.token_usage || {}).total_tokens || 0);
        cumUsd += Number(ev.cost_usd || 0);
        cumInr += Number(ev.cost_inr || 0);
    });
    const kpiHtml = `
        <div class="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-3">
            <div class="bg-white rounded-xl border border-slate-200/80 p-3 shadow-2xs">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Governance Events</div>
                <div class="font-mono font-bold text-base text-kpmg-navy mt-0.5">${filtered.length}</div>
            </div>
            <div class="bg-white rounded-xl border border-slate-200/80 p-3 shadow-2xs">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">COA Uploads / Changes</div>
                <div class="font-mono font-bold text-base text-kpmg-navy mt-0.5">${coaChangedCount}</div>
            </div>
            <div class="bg-white rounded-xl border border-slate-200/80 p-3 shadow-2xs">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">COA AI Tokens</div>
                <div class="font-mono font-bold text-base text-kpmg-navy mt-0.5">${anyRedacted ? "Restricted" : cumTokens.toLocaleString()}</div>
            </div>
            <div class="bg-white rounded-xl border border-slate-200/80 p-3 shadow-2xs">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Cumulative COA AI Cost</div>
                <div class="font-mono font-bold text-base text-emerald-700 mt-0.5">${anyRedacted ? "Restricted" : `$${cumUsd.toFixed(4)} <span class="text-xs font-normal text-slate-500">(₹${cumInr.toFixed(2)})</span>`}</div>
            </div>
        </div>
    `;

    const rowsHtml = filtered.map((ev) => {
        const tok = ev.token_usage || {};
        const totalTok = Number(tok.total_tokens || 0);
        const provenanceText = ev.provenance === "METADATA_ONLY"
            ? "Metadata Update"
            : (ev.provenance === "GEMINI_AI" ? "AI Agent" : "Deterministic Match");
        const statusText = `${ev.action_label || "Profile Event"} · ${provenanceText}`;
        const aiText = ev.telemetry_redacted
            ? "Restricted"
            : `${totalTok.toLocaleString()} tok · ${ev.cost_usd_formatted || "$0.00"}`;

        return `
            <tr class="hover:bg-slate-50/80 transition-colors border-b border-slate-100 cursor-pointer"
                onclick="openCompanyEventTelemetryDrawer('${escapeHtml(ev.event_id)}', event)"
                title="Click to inspect Company Profile change log and COA AI usage telemetry">
                <td class="py-2.5 px-3">
                    <div class="font-bold text-xs text-kpmg-navy">${escapeHtml(ev.action_label || "Company Profile Event")}</div>
                    <div class="text-[10px] font-mono text-slate-400 mt-0.5">${escapeHtml(ev.event_id || "")} · by ${escapeHtml(ev.actor_username || "system")}</div>
                </td>
                <td class="py-2.5 px-3">
                    <div class="font-semibold text-xs text-slate-800">${escapeHtml(ev.company_name || "—")}</div>
                    <div class="flex items-center space-x-1.5 mt-0.5">
                        <span class="px-1.5 py-0.2 rounded text-[9px] font-mono bg-slate-100 text-slate-600">${escapeHtml(ev.company_code || "—")}</span>
                        <span class="px-1.5 py-0.2 rounded text-[9px] font-mono bg-blue-50 text-kpmg-blue font-bold">${escapeHtml(ev.reporting_currency || "INR")}</span>
                    </div>
                </td>
                <td class="py-2.5 px-3 font-mono text-xs text-slate-700 font-medium whitespace-nowrap">
                    ${escapeHtml(ev.timestamp || "—")}
                </td>
                <td class="py-2.5 px-3 text-xs text-slate-600">
                    <span class="font-mono text-slate-800">${escapeHtml(ev.coa_filename || "COA Unchanged")}</span>
                    <div class="text-[10px] text-slate-400">${Number(ev.coa_account_count || 0)} accounts · ${Number(ev.entity_count || 1)} entities</div>
                </td>
                <td class="py-2.5 px-3 font-medium text-xs text-slate-700 whitespace-nowrap">
                    ${escapeHtml(statusText)}
                </td>
                <td class="py-2.5 px-3 font-mono text-xs text-slate-700 whitespace-nowrap">
                    ${escapeHtml(aiText)}
                </td>
                <td class="py-2.5 px-3 text-right">
                    ${canTelemetry ? `
                    <button onclick="event.stopPropagation(); openCompanyEventTelemetryDrawer('${escapeHtml(ev.event_id)}', event)"
                        class="w-7 h-7 rounded text-slate-400 hover:text-kpmg-blue hover:bg-blue-50 transition inline-flex items-center justify-center cursor-pointer btn-tactile"
                        title="Inspect Profile Audit & COA Telemetry">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
                        </svg>
                    </button>` : ""}
                </td>
            </tr>
        `;
    }).join("");

    container.innerHTML = `
        ${kpiHtml}
        <div class="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-x-auto">
            <table class="w-full text-left border-collapse">
                <thead>
                    <tr class="border-b border-slate-200/90 bg-slate-50/70 text-[10.5px] font-bold uppercase tracking-wider text-slate-500">
                        <th class="py-2.5 px-3">Audit Event</th>
                        <th class="py-2.5 px-3">Entity &amp; Currency</th>
                        <th class="py-2.5 px-3">Timestamp</th>
                        <th class="py-2.5 px-3">Base COA &amp; Perimeter</th>
                        <th class="py-2.5 px-3">Progress / Status</th>
                        <th class="py-2.5 px-3">AI Tokens &amp; Cost</th>
                        <th class="py-2.5 px-3 text-right">Inspect</th>
                    </tr>
                </thead>
                <tbody>${rowsHtml}</tbody>
            </table>
        </div>
    `;
}

async function openCompanyEventTelemetryDrawer(eventId, event) {
    if (event && event.stopPropagation) event.stopPropagation();
    closeStep7Popovers();
    closeAllDrawers();
    const drawer = document.getElementById("telemetry-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    const container = document.getElementById("telemetry-drawer-content");
    const subTitle = document.getElementById("telemetry-run-subtitle");
    if (backdrop) backdrop.classList.remove("hidden");
    if (drawer) drawer.classList.remove("translate-x-full");
    if (container) {
        container.innerHTML = `<div class="p-10 text-center text-xs text-slate-500">Loading Company Profile &amp; AI telemetry...</div>`;
    }
    try {
        const res = await fetch(`/api/audit/company-events/${encodeURIComponent(eventId)}`);
        const data = await res.json();
        if (!res.ok || !data.success) {
            if (container) container.innerHTML = `<div class="p-6 text-center text-rose-600 text-xs">${escapeHtml(data.detail || "Unable to load audit event.")}</div>`;
            return;
        }
        const ev = data.event;
        if (subTitle) {
            subTitle.textContent = `${ev.company_name || ev.company_code} · ${ev.action_label || "Company Profile Audit"}`;
        }
        const tok = ev.token_usage || {};
        const stages = ev.stages || [];
        const diff = ev.coa_diff || null;
        const changesHtml = (ev.changes || []).map(c => `<li class="flex items-start space-x-1.5"><span class="text-kpmg-blue font-bold">&bull;</span><span>${escapeHtml(c)}</span></li>`).join("");
        let coaDiffHtml = "";
        if (diff) {
            const addedList = (diff.added_samples || []).map(s => `<li class="font-mono text-[11px] text-emerald-800">+ ${escapeHtml(s)}</li>`).join("");
            const removedList = (diff.removed_samples || []).map(s => `<li class="font-mono text-[11px] text-rose-700">- ${escapeHtml(s)}</li>`).join("");
            const modList = (diff.modified_samples || []).map(s => `<li class="font-mono text-[11px] text-amber-800">~ ${escapeHtml(s)}</li>`).join("");
            coaDiffHtml = `
                <div class="border border-slate-200 rounded-xl bg-white p-4 space-y-2.5">
                    <div class="flex items-center justify-between">
                        <h4 class="font-bold text-xs uppercase tracking-wider text-slate-500">Base COA Change Audit</h4>
                        <span class="font-mono text-[11px] text-slate-600">${escapeHtml(diff.previous_filename || "None")} (${Number(diff.previous_count || 0)}) &rarr; ${escapeHtml(diff.new_filename || "Base COA")} (${Number(diff.new_count || 0)})</span>
                    </div>
                    <div class="flex flex-wrap gap-2 text-[11px] font-mono">
                        <span class="px-2 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200">+${Number(diff.added_count || 0)} Added</span>
                        <span class="px-2 py-0.5 rounded bg-rose-50 text-rose-700 border border-rose-200">-${Number(diff.removed_count || 0)} Removed</span>
                        <span class="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200">~${Number(diff.modified_count || 0)} Modified</span>
                    </div>
                    ${(addedList || removedList || modList) ? `<ul class="space-y-0.5 max-h-40 overflow-y-auto bg-slate-50 p-2.5 rounded-lg border border-slate-100">${addedList}${removedList}${modList}</ul>` : ""}
                </div>
            `;
        }
        const stagesHtml = stages.map((st, idx) => {
            const stTok = st.token_usage || {};
            const isOk = st.status === "PASSED" || st.status === "SUCCESS";
            const statusClass = isOk ? "text-emerald-700 bg-emerald-50 border-emerald-200" : "text-amber-700 bg-amber-50 border-amber-200";
            return `
                <div class="border border-slate-200/90 rounded-xl bg-white shadow-2xs overflow-hidden">
                    <div class="px-4 py-3 bg-slate-50/80 border-b border-slate-200/80 flex items-center justify-between">
                        <div class="flex items-center space-x-2">
                            <span class="w-5 h-5 rounded-full bg-kpmg-navy text-white text-[10px] font-bold flex items-center justify-center">${idx + 1}</span>
                            <div>
                                <span class="font-bold text-xs text-kpmg-navy">${escapeHtml(st.engine || st.agent_role || st.node_id || "")}</span>
                                <span class="text-[10px] font-mono text-slate-400 ml-1.5">(${escapeHtml(st.agent_role || "")})</span>
                            </div>
                        </div>
                        <div class="flex items-center space-x-2">
                            <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold border ${statusClass}">${escapeHtml(st.status || "")}</span>
                            <span class="text-[10px] font-mono text-slate-500">${Number(st.execution_time_ms || 0).toFixed(1)}ms</span>
                        </div>
                    </div>
                    <div class="p-4 space-y-2.5">
                        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 bg-slate-50 p-2.5 rounded-lg border border-slate-100">
                            <div><div class="text-[10px] text-slate-400">Prompt</div><div class="font-mono font-bold text-slate-700 text-xs">${Number(stTok.prompt_tokens || 0).toLocaleString()}</div></div>
                            <div><div class="text-[10px] text-slate-400">Completion</div><div class="font-mono font-bold text-slate-700 text-xs">${Number(stTok.completion_tokens || 0).toLocaleString()}</div></div>
                            <div><div class="text-[10px] text-slate-400">Stage Tokens</div><div class="font-mono font-bold text-kpmg-navy text-xs">${Number(stTok.total_tokens || 0).toLocaleString()}</div></div>
                            <div><div class="text-[10px] text-slate-400">Est. Cost</div><div class="font-mono font-bold text-emerald-700 text-xs">${escapeHtml(st.cost_usd_formatted || "$0.00")} (${escapeHtml(st.cost_inr_formatted || "₹0.00")})</div></div>
                        </div>
                        <div class="text-xs text-slate-700">${escapeHtml(st.details || "")}</div>
                    </div>
                </div>
            `;
        }).join("");

        if (container) {
            container.innerHTML = `
                <div class="bg-kpmg-navy rounded-xl p-4 text-white space-y-3 shadow-md border border-kpmg-blue/30">
                    <div class="flex items-center justify-between border-b border-white/10 pb-2.5">
                        <div>
                            <div class="text-[10px] font-bold uppercase tracking-widest text-[#ACEAFF]">Company Governance &amp; COA AI Telemetry</div>
                            <div class="font-bold text-sm mt-0.5">${escapeHtml(ev.action_label || "Company Profile Audit")} · ${escapeHtml(ev.provenance_label || "Deterministic Match")}</div>
                            <div class="text-[11px] font-mono text-slate-300 mt-0.5">${escapeHtml(ev.timestamp || "")} · Actor: ${escapeHtml(ev.actor_username || "system")}</div>
                        </div>
                        <div class="text-right">
                            <div class="text-[10px] text-slate-400">Active Engine</div>
                            <div class="font-mono font-bold text-xs text-[#ACEAFF]">${escapeHtml(ev.model || "Deterministic Rule Engine")}</div>
                        </div>
                    </div>
                    <div class="grid grid-cols-2 gap-3 pt-1">
                        <div class="bg-white/5 rounded-lg p-3 border border-white/10">
                            <div class="text-[10px] text-slate-400 font-medium">Total Token Usage</div>
                            <div class="font-mono font-bold text-base text-white mt-0.5">${Number(tok.total_tokens || 0).toLocaleString()} <span class="text-[10px] font-normal text-slate-400">tokens</span></div>
                            <div class="text-[10px] font-mono text-slate-400 mt-0.5">Prompt: ${Number(tok.prompt_tokens || 0).toLocaleString()} · Comp: ${Number(tok.completion_tokens || 0).toLocaleString()}</div>
                        </div>
                        <div class="bg-white/5 rounded-lg p-3 border border-white/10">
                            <div class="text-[10px] text-slate-400 font-medium">Tentative Model Cost</div>
                            <div class="font-mono font-bold text-base text-[#ACEAFF] mt-0.5">${escapeHtml(ev.cost_usd_formatted || "$0.00")} <span class="text-xs font-normal text-emerald-300">(${escapeHtml(ev.cost_inr_formatted || "₹0.00")})</span></div>
                            <div class="text-[10px] font-mono text-emerald-400 mt-0.5">Latency: ${Number(ev.execution_time_ms || 0).toFixed(1)} ms · BS: ${Number(ev.bs_account_count || 0)} · P&amp;L: ${Number(ev.pl_account_count || 0)}</div>
                        </div>
                    </div>
                </div>
                <div class="border border-slate-200 rounded-xl bg-white p-4 space-y-2">
                    <h4 class="font-bold text-xs uppercase tracking-wider text-slate-500">Profile Governance Change Log</h4>
                    <ul class="text-xs text-slate-700 space-y-1">${changesHtml}</ul>
                </div>
                ${coaDiffHtml}
                <div class="flex items-center justify-between pt-1">
                    <h4 class="font-bold text-xs uppercase tracking-wider text-slate-500">COA Ingestion &amp; Quality Gate Stages (${stages.length})</h4>
                </div>
                <div class="space-y-3">${stagesHtml}</div>
            `;
        }
    } catch (err) {
        if (container) container.innerHTML = `<div class="p-6 text-center text-rose-600 text-xs">${escapeHtml(String(err))}</div>`;
    }
}

function closeRunTelemetryDrawer() {
    const drawer = document.getElementById("telemetry-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    if (drawer) drawer.classList.add("translate-x-full");
    if (backdrop) backdrop.classList.add("hidden");
}

function renderObservabilityConsole() {
    fetchAndRenderAuditRuns();
}

// PIPELINE EXECUTION TRIGGER
async function triggerRunPipeline() {
    if (isRunFinalized()) {
        showToast("Run Finalized", "Consolidation run is finalized and locked. Click 'Finished' on Step 7 to unlock if adjustments are needed.", "warning");
        return;
    }
    // Gate Check 1: If files have not been uploaded at all
    const rawTbs = (pipelineData && pipelineData.raw_tbs) ? pipelineData.raw_tbs : [];
    const uploadedEntities = (appStatus && appStatus.uploaded_entities) ? appStatus.uploaded_entities : [];
    if (rawTbs.length === 0 && uploadedEntities.length === 0) {
        showToast("Upload Required", "Please upload entity trial balances before running consolidation.", "info");
        uploadTriggeredFromConsolidate = true;
        openBatchUploadModal();
        return;
    }

    // Gate Check 2: Perimeter Completeness Gating
    if (appStatus && appStatus.is_perimeter_complete === false) {
        const missing = (appStatus.missing_entities || []).join(", ");
        showToast("Perimeter Incomplete", `Cannot run consolidation: Trial balances missing for ${missing || 'pending entities'}. Please upload all perimeter entities.`, "warning");
        uploadTriggeredFromConsolidate = true;
        openBatchUploadModal();
        return;
    }

    const btn = document.getElementById("btn-run-pipeline");
    const progressModal = document.getElementById("pipeline-progress");
    const progressTitle = document.getElementById("progress-step-title");
    const progressSub = document.getElementById("progress-substep-text");

    if (btn) btn.disabled = true;
    if (progressModal) progressModal.classList.remove("hidden");

    let isFinished = false;
    const progressInterval = setInterval(async () => {
        if (isFinished) return;
        try {
            const stRes = await fetch("/api/status");
            const st = await stRes.json();
            if (st.is_running && st.current_stage) {
                if (progressTitle) progressTitle.textContent = `Executing: ${st.current_node || 'Orchestrator'}`;
                if (progressSub) progressSub.textContent = st.current_stage;
            }
        } catch (_) { }
    }, 400);

    try {
        const res = await fetch("/api/run-pipeline", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                proceed_despite_exceptions: !!(pipelineData && pipelineData.proceed_despite_exceptions)
            })
        });
        const data = await res.json();

        if (!res.ok || data.success === false) {
            const errDetail = data.error_message || data.detail || "Consolidation execution halted";
            if (res.status === 403 || errDetail.toLowerCase().includes("api key") || !appStatus.has_active_api_key) {
                showToast("Execution Blocked", errDetail || "Active Google Gemini API Key is required.", "error");
                if (res.status !== 403 && (typeof window.hasPerm !== "function" || window.hasPerm("settings.ai_engine"))) {
                    toggleSettingsDrawer(true, "ai");
                }
            } else if (data.halted_node === "mapper" || errDetail.toLowerCase().includes("mapping") || errDetail.toLowerCase().includes("review")) {
                showToast("Mapping Review Required", "Accounts standardized: human review is required in Step 2 before consolidation can proceed.", "warning");
            } else if (data.halted_node === "elimination" || errDetail.toLowerCase().includes("intercompany") || errDetail.toLowerCase().includes("variance exception")) {
                showToast("Intercompany Exceptions Flagged", "Variance exceptions exceed tolerance. Check 'Proceed despite exceptions' if authorized to proceed.", "warning");
            } else {
                showToast("Execution Halted", errDetail, "error");
            }
            statementsData = null;
            goodwillScheduleData = null;
            await fetchStatus();
            await loadPipelineData();
            const targetStep = data.current_step || (data.halted_node === "mapper" ? 2 : 1);
            switchStep(targetStep);
            if (activeSection === 'AUDIT') renderObservabilityConsole();
        } else {
            showToast("Consolidation Succeeded", `Auditor Score: ${data.teacher_score || 100}/100. Deliverable generated with 100% formulas.`, "success");
            statementsData = null;
            goodwillScheduleData = null;
            step6JeWorkspace = null;
            currentLineageTrace = null;
            await fetchStatus();
            await loadPipelineData();
            if (activeSection === 'RUN') {
                switchStep(getTotalPipelineSteps());
            } else {
                renderObservabilityConsole();
            }
        }
    } catch (err) {
        showToast("Network Error", "Pipeline invocation error: " + err, "error");
    } finally {
        isFinished = true;
        clearInterval(progressInterval);
        if (progressModal) progressModal.classList.add("hidden");
        if (btn) btn.disabled = false;
    }
}

// RESET BASELINE
async function triggerResetBaseline() {
    if (isRunFinalized()) {
        showToast("Run Finalized", "Cannot reset baseline: consolidation run is finalized and locked.", "warning");
        return;
    }
    if (!confirm("Reset consolidation workspace state back to baseline?")) return;
    try {
        const res = await fetch("/api/reset-baseline", { method: "POST" });
        const data = await res.json();
        if (data.success) {
            showToast("Reset Completed", "Consolidation workspace reset successfully.", "info");
            step1ApprovalState = null;
            selectedBatchFiles = [];
            statementsData = null;
            currentLineageTrace = null;
            await fetchStatus();
            await loadPipelineData();
            switchStep(1);
        }
    } catch (err) {
        showToast("Reset Error", "" + err, "error");
    }
}

// TOAST NOTIFICATIONS (Disabled per user request)
function showToast(title, message, type = "info") {
    // Pop-up notifications in bottom-right removed per user request
    return;
}

// SETTINGS DRAWER FUNCTIONS (Delegates to Claude-Style Tabbed Settings Modal)
function toggleSettingsDrawer(forceOpen = false, initialTab = null) {
    if (typeof window.openSettingsModal === "function") {
        window.openSettingsModal(forceOpen, initialTab);
        return;
    }
}

function _hasAnyOpenRightDrawer() {
    const ids = ["hitl-drawer", "telemetry-drawer", "company-disclosures-drawer", "run-comments-drawer"];
    const modalOpen = !document.getElementById("modal-settings-console")?.classList.contains("hidden");
    return modalOpen || ids.some(id => {
        const d = document.getElementById(id);
        return d && !d.classList.contains("translate-x-full");
    });
}

function closeAllDrawers() {
    const sModal = document.getElementById("modal-settings-console");
    const hDrawer = document.getElementById("hitl-drawer");
    const tDrawer = document.getElementById("telemetry-drawer");
    const dDrawer = document.getElementById("company-disclosures-drawer");
    const cDrawer = document.getElementById("run-comments-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    if (sModal) sModal.classList.add("hidden");
    if (typeof window.closeProfilePopover === "function") window.closeProfilePopover();
    if (hDrawer) hDrawer.classList.add("translate-x-full");
    if (tDrawer) tDrawer.classList.add("translate-x-full");
    if (dDrawer) dDrawer.classList.add("translate-x-full");
    if (cDrawer) cDrawer.classList.add("translate-x-full");
    activeCommentsRunId = null;
    if (typeof closeStep7Popovers === "function") closeStep7Popovers();
    if (backdrop) backdrop.classList.add("hidden");
}

function updateThresholdDisplay(val) {
    document.getElementById("disp-threshold-val").textContent = `${val}%`;
}

async function saveSettings() {
    const canAiSettings = (typeof window.hasPerm !== "function") || window.hasPerm("settings.ai_engine");
    const canCopilot = (typeof window.hasPerm !== "function") || window.hasPerm("settings.copilot");
    if (!canAiSettings) {
        if (canCopilot) {
            showToast("Copilot Settings Saved", "Ambient Copilot preferences updated.", "success");
            toggleSettingsDrawer(false);
        }
        return;
    }
    const keyInput = document.getElementById("input-api-key");
    const key = keyInput ? keyInput.value.trim() : "";
    const threshold = parseFloat(document.getElementById("slider-threshold").value) / 100.0;
    const absTol = parseFloat(document.getElementById("input-abs-tol").value);
    const pctTol = parseFloat(document.getElementById("input-pct-tol").value) / 100.0;

    try {
        const payload = {
            ai_confidence_threshold: threshold,
            ic_absolute_tolerance: absTol,
            ic_percent_tolerance: pctTol
        };
        if (key) payload.gemini_api_key = key;

        const res = await fetch("/api/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (data.success) {
            if (key) {
                try {
                    localStorage.setItem("fs_conso_gemini_key", key);
                } catch (_) { }
                if (keyInput) keyInput.value = "";
            }
            showToast("Settings Saved", "Parameters and API key saved permanently.", "success");
            toggleSettingsDrawer();
            fetchStatus();
        } else {
            showToast("Settings Error", data.detail || "Failed to update settings", "error");
        }
    } catch (err) {
        showToast("Settings Error", "" + err, "error");
    }
}

// SINGLE FILE DROPZONE FOR STANDALONE UPLOAD
function initDropZone() {
    const dropZone = document.getElementById("drop-zone");
    if (!dropZone || dropZone.dataset.initialized) return;
    dropZone.dataset.initialized = "true";

    ['dragenter', 'dragover'].forEach(eventName => {
        dropZone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.add("dragover");
        }, false);
    });

    ['dragleave', 'drop'].forEach(eventName => {
        dropZone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.remove("dragover");
        }, false);
    });
}

// FLOATING FORMULA INSPECTOR
function showFormula(e, expr, origin) {
    const pop = document.getElementById("formula-popover");
    if (!pop) return;
    pop.style.pointerEvents = "none";
    document.getElementById("formula-expr").textContent = expr;
    document.getElementById("formula-origin").textContent = origin;
    pop.classList.remove("hidden");

    const popWidth = 340;
    const popHeight = 100;
    let left = e.clientX + 15;
    let top = e.clientY + 15;

    // Viewport Boundary Clamping & Left Flipping for far-right financial columns
    if (left + popWidth > window.innerWidth - 20) {
        left = Math.max(10, e.clientX - popWidth - 15);
    }
    if (top + popHeight > window.innerHeight - 20) {
        top = Math.max(10, e.clientY - popHeight - 15);
    }

    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
}

function hideFormula() {
    const pop = document.getElementById("formula-popover");
    if (pop) pop.classList.add("hidden");
}

// Global out-of-bounds listener for formula popover auto-dismissal
if (typeof document !== 'undefined') {
    document.addEventListener("mousemove", (e) => {
        const pop = document.getElementById("formula-popover");
        if (pop && !pop.classList.contains("hidden")) {
            if (!e.target || !e.target.closest || !e.target.closest(".formula-interactive")) {
                hideFormula();
            }
        }
    });
}

function formatNum(val, isAbsolute = false) {
    if (val === undefined || val === null || isNaN(val)) return "0.00";
    let num = Number(val);
    if (!isAbsolute && activeDenominationFactor && activeDenominationFactor !== 1.0) {
        num = num / activeDenominationFactor;
    }
    return num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function formatRawAbsolute(val) {
    if (val === undefined || val === null || isNaN(val)) return "0.00";
    return Number(val).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function getDenominationHeaderSuffix() {
    if (!activeDenomination || activeDenomination === 'units' || activeDenominationFactor === 1.0) {
        return "";
    }
    const cleanLabel = (activeDenominationLabel || activeDenomination).replace(/\s*\([^)]*\)/g, '').trim();
    return `<div class="text-[10px] text-slate-400 font-normal font-sans tracking-normal mt-0.5 select-none leading-tight">in ${escapeHtml(cleanLabel)}</div>`;
}

function onStep6EntityFilterChange(val) {
    step6SelectedEntity = val;
    const container = document.getElementById("step-content");
    if (container) renderStep6(container);
}

function onStep7EntityFilterChange(val) {
    step7SelectedEntity = val;
    const container = document.getElementById("step-content");
    if (container) renderStep7(container);
}

function escapeHtml(str) {
    if (!str) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

// -------------------------------------------------------------
// Interactive Table Column & Dialog / Drawer Resizing Engine
// -------------------------------------------------------------

function initTableColumnResizers(root) {
    const scope = root || document;
    const tables = scope.querySelectorAll("table.fin-table");
    tables.forEach(table => {
        const ths = table.querySelectorAll("thead th");
        ths.forEach((th) => {
            if (th.querySelector(".col-resizer")) return;

            const resizer = document.createElement("div");
            resizer.className = "col-resizer";
            resizer.title = "Drag to resize column horizontally (double-click to auto-adjust)";
            th.appendChild(resizer);

            resizer.addEventListener("mousedown", (e) => {
                e.preventDefault();
                e.stopPropagation();
                resizer.classList.add("resizing");
                document.body.classList.add("table-col-resizing");

                const startX = e.clientX;
                const startWidth = th.getBoundingClientRect().width;

                const onMouseMove = (moveEvt) => {
                    const delta = moveEvt.clientX - startX;
                    const newWidth = Math.max(45, Math.round(startWidth + delta));
                    th.style.width = `${newWidth}px`;
                    th.style.minWidth = `${newWidth}px`;
                };

                const onMouseUp = () => {
                    resizer.classList.remove("resizing");
                    document.body.classList.remove("table-col-resizing");
                    document.removeEventListener("mousemove", onMouseMove);
                    document.removeEventListener("mouseup", onMouseUp);
                };

                document.addEventListener("mousemove", onMouseMove);
                document.addEventListener("mouseup", onMouseUp);
            });

            // Double-click resets to default auto-adjust
            resizer.addEventListener("dblclick", (e) => {
                e.preventDefault();
                e.stopPropagation();
                th.style.width = "";
                th.style.minWidth = "";
            });
        });
    });
}

function initTableObserver() {
    const observer = new MutationObserver((mutations) => {
        let shouldInit = false;
        for (const m of mutations) {
            if (m.addedNodes && m.addedNodes.length > 0) {
                for (const node of m.addedNodes) {
                    if (node.nodeType === 1 && (node.matches?.("table.fin-table") || node.querySelector?.("table.fin-table"))) {
                        shouldInit = true;
                        break;
                    }
                }
            }
            if (shouldInit) break;
        }
        if (shouldInit) {
            initTableColumnResizers();
        }
    });

    const target = document.getElementById("main-layout-container") || document.body;
    observer.observe(target, { childList: true, subtree: true });
}

function initDialogAndDrawerResizers() {
    // 1. Side Drawers: HITL Drawer (draggable left-edge bar)
    const drawers = [document.getElementById("hitl-drawer")];
    drawers.forEach(drawer => {
        if (!drawer || drawer.querySelector(".drawer-resizer-left")) return;
        const resizer = document.createElement("div");
        resizer.className = "drawer-resizer-left";
        resizer.title = "Drag to resize panel";
        drawer.prepend(resizer);

        resizer.addEventListener("mousedown", (e) => {
            e.preventDefault();
            e.stopPropagation();
            resizer.classList.add("resizing");
            document.body.classList.add("drawer-resizing");

            const onMouseMove = (moveEvt) => {
                const newWidth = Math.min(window.innerWidth - 60, Math.max(300, window.innerWidth - moveEvt.clientX));
                drawer.style.width = `${newWidth}px`;
                drawer.style.maxWidth = `${newWidth}px`;
            };

            const onMouseUp = () => {
                resizer.classList.remove("resizing");
                document.body.classList.remove("drawer-resizing");
                document.removeEventListener("mousemove", onMouseMove);
                document.removeEventListener("mouseup", onMouseUp);
            };

            document.addEventListener("mousemove", onMouseMove);
            document.addEventListener("mouseup", onMouseUp);
        });
    });

    // 2. Modal Dialogs: Batch File Upload Modal & New Company Modal
    const modalCards = document.querySelectorAll(".modal-dialog-card");
    modalCards.forEach(card => {
        if (!card || card.querySelector(".modal-resizer-corner")) return;

        // Right-edge horizontal resize bar
        const rightEdge = document.createElement("div");
        rightEdge.className = "modal-resizer-right";
        rightEdge.title = "Drag to resize dialog horizontally";
        card.appendChild(rightEdge);

        rightEdge.addEventListener("mousedown", (e) => {
            e.preventDefault();
            e.stopPropagation();
            rightEdge.classList.add("resizing");
            document.body.classList.add("drawer-resizing");

            const startX = e.clientX;
            const startWidth = card.getBoundingClientRect().width;

            const onMouseMove = (moveEvt) => {
                const newWidth = Math.max(360, Math.min(window.innerWidth - 40, startWidth + (moveEvt.clientX - startX)));
                card.style.width = `${newWidth}px`;
                card.style.maxWidth = `${newWidth}px`;
            };

            const onMouseUp = () => {
                rightEdge.classList.remove("resizing");
                document.body.classList.remove("drawer-resizing");
                document.removeEventListener("mousemove", onMouseMove);
                document.removeEventListener("mouseup", onMouseUp);
            };

            document.addEventListener("mousemove", onMouseMove);
            document.addEventListener("mouseup", onMouseUp);
        });

        // Bottom-right corner resize handle
        const corner = document.createElement("div");
        corner.className = "modal-resizer-corner";
        corner.title = "Drag to resize dialog";
        card.appendChild(corner);

        corner.addEventListener("mousedown", (e) => {
            e.preventDefault();
            e.stopPropagation();
            corner.classList.add("resizing");
            document.body.classList.add("modal-resizing");

            const startX = e.clientX;
            const startY = e.clientY;
            const startWidth = card.getBoundingClientRect().width;
            const startHeight = card.getBoundingClientRect().height;

            const onMouseMove = (moveEvt) => {
                const newWidth = Math.max(360, Math.min(window.innerWidth - 40, startWidth + (moveEvt.clientX - startX)));
                const newHeight = Math.max(260, Math.min(window.innerHeight - 40, startHeight + (moveEvt.clientY - startY)));
                card.style.width = `${newWidth}px`;
                card.style.maxWidth = `${newWidth}px`;
                card.style.height = `${newHeight}px`;
                card.style.maxHeight = `${newHeight}px`;
            };

            const onMouseUp = () => {
                corner.classList.remove("resizing");
                document.body.classList.remove("modal-resizing");
                document.removeEventListener("mousemove", onMouseMove);
                document.removeEventListener("mouseup", onMouseUp);
            };

            document.addEventListener("mousemove", onMouseMove);
            document.addEventListener("mouseup", onMouseUp);
        });
    });
}

// ============================================================================
// STEP 7 NOTE DISCLOSURES, INBUILT EXCEL GRID & COMPANY REPORT FORMATS
// ============================================================================

let noteWsState = {
    contextMode: "RUN", // "RUN" | "COMPANY_TEMPLATE"
    companyId: null,
    companyCode: "",
    lineItemTag: "",
    noteNumber: "",
    lineItemTitle: "",
    nomenclature: "",
    rows: [],
    merges: [],
    colWidths: [],
    totalCellRef: null,
    statementValue: null,
    sourceType: "MANUAL",
    sourceFilename: null,
    extractionMethod: "MANUAL",
    copiedFrom: null,
    isFinalized: false,
    selectedCell: { r: 0, c: 0 },
    editingCell: null,
    dirty: false,
    activePanel: "GRID", // "INGEST" | "COPY" | "GRID"
    pendingFile: null,
    availableSheets: [],
    selectedSheet: null,
    copyCatalog: [],
    noteCatalog: []
};

let activeDisclosuresDrawerCompanyId = null;

function _colIdxToLetter(idx) {
    let n = idx + 1;
    let str = "";
    while (n > 0) {
        const rem = (n - 1) % 26;
        str = String.fromCharCode(65 + rem) + str;
        n = Math.floor((n - 1) / 26);
    }
    return str;
}

function _letterToColIdx(letters) {
    let col = 0;
    const up = String(letters || "").toUpperCase();
    for (let i = 0; i < up.length; i++) {
        col = col * 26 + (up.charCodeAt(i) - 64);
    }
    return col - 1;
}

function _parseA1Ref(ref) {
    const m = String(ref || "").trim().match(/^\$?([A-Za-z]{1,3})\$?(\d{1,5})$/);
    if (!m) return null;
    const c = _letterToColIdx(m[1]);
    const r = parseInt(m[2], 10) - 1;
    if (r < 0 || c < 0) return null;
    return { r, c };
}

function _toA1Ref(r, c) {
    return `${_colIdxToLetter(c)}${r + 1}`;
}

function _parseClientNumeric(raw) {
    if (raw === null || raw === undefined || typeof raw === "boolean") return null;
    if (typeof raw === "number") return isNaN(raw) ? null : raw;
    let s = String(raw).trim();
    if (!s || ["-", "—", "–", "nil", "NIL", "N/A", "n/a"].includes(s)) return null;
    if (s.startsWith("=")) return null;
    let neg = false;
    if (s.startsWith("(") && s.endsWith(")")) {
        neg = true;
        s = s.slice(1, -1).trim();
    }
    s = s.replace(/[₹$€£¥,\s]/g, "");
    if (s.endsWith("-")) {
        neg = true;
        s = s.slice(0, -1).trim();
    }
    if (!/^[+-]?\d+(\.\d+)?$/.test(s)) return null;
    const v = parseFloat(s);
    if (isNaN(v)) return null;
    return neg ? -v : v;
}

function evaluateClientGridFormulas(rows) {
    const numRows = rows.length;
    if (!numRows) return rows;
    const numCols = Math.max(...rows.map(r => r.length), 1);
    rows.forEach(r => {
        while (r.length < numCols) {
            r.push({ value: null, computed_value: null, data_type: "blank", is_header: false, is_total: false, bold: false, align: "left" });
        }
    });

    const cache = new Map();
    const visiting = new Set();

    function getVal(r, c) {
        if (r < 0 || c < 0 || r >= numRows || c >= numCols) return 0;
        const key = `${r}:${c}`;
        if (cache.has(key)) return cache.get(key) ?? 0;
        if (visiting.has(key)) return 0;
        const cell = rows[r][c];
        if (cell.data_type === "number" || typeof cell.value === "number") {
            const num = _parseClientNumeric(cell.value) ?? 0;
            cell.computed_value = Math.round(num * 100) / 100;
            cache.set(key, num);
            return num;
        }
        if (typeof cell.value === "string" && cell.value.trim().startsWith("=")) {
            visiting.add(key);
            const val = evalFormula(cell.value.trim());
            visiting.delete(key);
            cell.computed_value = val !== null ? Math.round(val * 100) / 100 : null;
            cache.set(key, val);
            return val ?? 0;
        }
        const n = _parseClientNumeric(cell.value);
        if (n !== null) {
            cache.set(key, n);
            return n;
        }
        cache.set(key, 0);
        return 0;
    }

    function expandRange(a1, a2) {
        const p1 = _parseA1Ref(a1);
        const p2 = _parseA1Ref(a2);
        if (!p1 || !p2) return [];
        const r1 = Math.min(p1.r, p2.r), r2 = Math.max(p1.r, p2.r);
        const c1 = Math.min(p1.c, p2.c), c2 = Math.max(p1.c, p2.c);
        const vals = [];
        for (let rr = r1; rr <= r2; rr++) {
            for (let cc = c1; cc <= c2; cc++) {
                if (rr >= numRows || cc >= numCols) continue;
                const cell = rows[rr][cc];
                if (cell.data_type === "number" || cell.data_type === "formula" || _parseClientNumeric(cell.value) !== null) {
                    vals.push(getVal(rr, cc));
                }
            }
        }
        return vals;
    }

    function evalSafeArithmetic(exprStr) {
        const resolved = String(exprStr).replace(/\$?[A-Za-z]{1,3}\$?\d{1,5}/g, m => {
            const p = _parseA1Ref(m);
            return p ? String(getVal(p.r, p.c)) : m;
        });
        if (!/^[0-9eE.+\-*/()\s]+$/.test(resolved)) return null;
        try {
            // Tokenized shunting-yard parser (no eval)
            const tokens = resolved.match(/(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[+\-*/()])/g);
            if (!tokens) return null;
            const output = [];
            const ops = [];
            const prec = { "+": 1, "-": 1, "*": 2, "/": 2, "u-": 3 };
            let prevType = "op";
            for (const tok of tokens) {
                if (/^\d/.test(tok)) {
                    output.push(parseFloat(tok));
                    prevType = "num";
                } else if (tok === "(") {
                    ops.push(tok);
                    prevType = "op";
                } else if (tok === ")") {
                    while (ops.length && ops[ops.length - 1] !== "(") output.push(ops.pop());
                    ops.pop();
                    prevType = "num";
                } else {
                    let op = tok;
                    if (op === "-" && prevType === "op") op = "u-";
                    else if (op === "+" && prevType === "op") continue;
                    while (ops.length && ops[ops.length - 1] !== "(" && prec[ops[ops.length - 1]] >= prec[op]) {
                        output.push(ops.pop());
                    }
                    ops.push(op);
                    prevType = "op";
                }
            }
            while (ops.length) output.push(ops.pop());
            const stack = [];
            for (const item of output) {
                if (typeof item === "number") stack.push(item);
                else if (item === "u-") stack.push(-(stack.pop() || 0));
                else {
                    const b = stack.pop() ?? 0;
                    const a = stack.pop() ?? 0;
                    if (item === "+") stack.push(a + b);
                    else if (item === "-") stack.push(a - b);
                    else if (item === "*") stack.push(a * b);
                    else if (item === "/") stack.push(Math.abs(b) > 1e-12 ? a / b : 0);
                }
            }
            return stack.length === 1 && isFinite(stack[0]) ? stack[0] : null;
        } catch {
            return null;
        }
    }

    function evalFormula(f) {
        let expr = f.slice(1).trim();
        const fnRe = /\b(SUM|AVERAGE|AVG|MIN|MAX|ABS|ROUND|COUNT|COUNTA)\(([^()]*)\)/i;
        for (let iter = 0; iter < 30; iter++) {
            const m = fnRe.exec(expr);
            if (!m) break;
            const fn = m[1].toUpperCase();
            const vals = [];
            m[2].split(",").forEach(part => {
                const a = part.trim();
                if (!a) return;
                if (a.includes(":")) {
                    const [s1, s2] = a.split(":", 2);
                    vals.push(...expandRange(s1, s2));
                } else {
                    const p = _parseA1Ref(a);
                    if (p) vals.push(getVal(p.r, p.c));
                    else {
                        const sub = evalSafeArithmetic(a);
                        if (sub !== null) vals.push(sub);
                    }
                }
            });
            let res = 0;
            if (fn === "SUM") res = vals.reduce((a, b) => a + b, 0);
            else if (fn === "AVERAGE" || fn === "AVG") res = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
            else if (fn === "MIN") res = vals.length ? Math.min(...vals) : 0;
            else if (fn === "MAX") res = vals.length ? Math.max(...vals) : 0;
            else if (fn === "COUNT" || fn === "COUNTA") res = vals.length;
            else if (fn === "ABS") res = vals.length ? Math.abs(vals[0]) : 0;
            else if (fn === "ROUND") res = vals.length >= 2 ? Number(vals[0].toFixed(Math.max(0, Math.round(vals[1])))) : (vals.length ? Number(vals[0].toFixed(2)) : 0);
            expr = expr.slice(0, m.index) + `(${res})` + expr.slice(m.index + m[0].length);
        }
        return evalSafeArithmetic(expr);
    }

    for (let r = 0; r < numRows; r++) {
        for (let c = 0; c < numCols; c++) {
            const cell = rows[r][c];
            if (typeof cell.value === "string" && cell.value.trim().startsWith("=")) {
                cell.data_type = "formula";
                const v = getVal(r, c);
                cell.computed_value = Math.round(v * 100) / 100;
            } else if (cell.data_type === "number") {
                const n = _parseClientNumeric(cell.value);
                cell.computed_value = n !== null ? Math.round(n * 100) / 100 : null;
            }
        }
    }
    return rows;
}

function syncStatementsFromUnifiedApi(data) {
    if (!data) return;
    if (typeof statementsData === "object" && statementsData) {
        if (data.balance_sheet) statementsData.balance_sheet = data.balance_sheet;
        if (data.profit_and_loss) statementsData.profit_and_loss = data.profit_and_loss;
    }
    if (Array.isArray(data.sequence_items) && typeof step7NotesStatusMap === "object" && step7NotesStatusMap) {
        data.sequence_items.forEach(item => {
            if (item.item_kind === "STATEMENT_NOTE" && item.line_item_tag && step7NotesStatusMap[item.line_item_tag]) {
                step7NotesStatusMap[item.line_item_tag].note_number = item.note_number;
            }
        });
    }
}

function restoreNoteWorkspaceToModal() {
    const modal = document.getElementById("modal-note-workspace");
    const card = document.getElementById("note-ws-card");
    if (modal && card && card.parentElement !== modal) {
        modal.appendChild(card);
    }
    if (card) {
        card.classList.add("max-w-[1320px]", "h-[90vh]", "rounded-2xl");
        card.classList.remove("rounded-xl", "h-[680px]");
    }
    const hc = document.getElementById("btn-note-ws-header-close");
    const fc = document.getElementById("btn-note-ws-footer-close");
    if (hc) hc.classList.remove("hidden");
    if (fc) fc.classList.remove("hidden");
    noteWsState.targetContainerId = null;
}

async function openNoteWorkspace(lineItemTag, noteNumber, lineItemTitle, options = {}) {
    const modal = document.getElementById("modal-note-workspace");
    const card = document.getElementById("note-ws-card");
    if (!modal || !card) return;

    const contextMode = options.contextMode || "RUN";
    const companyId = options.companyId || null;
    const targetContainerId = options.targetContainerId || null;
    const targetEl = targetContainerId ? document.getElementById(targetContainerId) : null;

    if (targetEl) {
        modal.classList.add("hidden");
        targetEl.innerHTML = "";
        targetEl.appendChild(card);
        card.classList.remove("max-w-[1320px]", "h-[90vh]", "rounded-2xl");
        card.classList.add("rounded-xl", "h-[680px]");
        const hc = document.getElementById("btn-note-ws-header-close");
        const fc = document.getElementById("btn-note-ws-footer-close");
        if (hc) hc.classList.add("hidden");
        if (fc) fc.classList.add("hidden");
    } else {
        restoreNoteWorkspaceToModal();
    }

    noteWsState.contextMode = contextMode;
    noteWsState.companyId = companyId;
    noteWsState.targetContainerId = targetEl ? targetContainerId : null;
    noteWsState.lineItemTag = lineItemTag;
    noteWsState.noteNumber = noteNumber || "";
    noteWsState.lineItemTitle = lineItemTitle || "";
    noteWsState.pendingFile = null;
    noteWsState.pendingFiles = [];
    noteWsState.availableSheets = [];
    noteWsState.selectedSheet = null;
    noteWsState.editingCell = null;
    noteWsState.dirty = false;
    noteWsState.selectedCell = { r: 0, c: 0, end: { r: 0, c: 0 } };

    if (typeof ExcelGridEngine !== "undefined") {
        ExcelGridEngine.registerGrid("NOTE_GRID", {
            getRows: () => noteWsState.rows || [],
            setRows: (newRows) => {
                noteWsState.rows = newRows;
                evaluateClientGridFormulas(noteWsState.rows);
                _updateNoteReconciliationBanner();
                _updateDirtyIndicator(true);
            },
            getSelection: () => noteWsState.selectedCell || { r: 0, c: 0 },
            setSelection: (sel) => { noteWsState.selectedCell = sel; },
            getEditing: () => noteWsState.editingCell,
            setEditing: (ed) => { noteWsState.editingCell = ed; },
            isReadOnly: () => Boolean(noteWsState.isFinalized),
            getHostEl: () => document.getElementById("excel-grid-scroll"),
            applyCellRaw: (r, c, rawVal, opts) => {
                _applyCellValueUpdate(r, c, rawVal, { skipEval: opts && opts.silent });
            },
            commitActiveEdit: () => {
                if (!noteWsState.editingCell) return;
                const inp = document.getElementById("excel-inline-editor");
                if (inp) _applyCellValueUpdate(noteWsState.editingCell.r, noteWsState.editingCell.c, inp.value);
                noteWsState.editingCell = null;
            },
            onAfterBatchMutate: () => {
                evaluateClientGridFormulas(noteWsState.rows);
                _updateNoteReconciliationBanner();
                _updateDirtyIndicator(true);
            },
            onRender: () => renderNoteExcelGrid(),
        });
    }

    const statusEl = document.getElementById("note-ingest-status");
    if (statusEl) { statusEl.classList.add("hidden"); statusEl.innerHTML = ""; }
    const sheetRow = document.getElementById("note-ingest-sheet-row");
    if (sheetRow) sheetRow.classList.add("hidden");
    const fileLabel = document.getElementById("note-ingest-file-label");
    if (fileLabel) fileLabel.textContent = "Drop Excel, CSV, PDF, or Image here, or click to browse";
    const fileInput = document.getElementById("note-ingest-file-input");
    if (fileInput) fileInput.value = "";

    if (!targetEl) {
        modal.classList.remove("hidden");
    }

    try {
        if (contextMode === "COMPANY_TEMPLATE" && companyId) {
            const res = await fetch(`/api/companies/${encodeURIComponent(companyId)}/disclosures/${encodeURIComponent(lineItemTag)}`);
            if (res.ok) {
                const data = await res.json();
                const d = data.disclosure;
                _hydrateNoteWorkspaceState({
                    ...d,
                    statement_value: null,
                    is_finalized: false,
                    has_company_template: true
                });
            } else {
                const listRes = await fetch(`/api/companies/${encodeURIComponent(companyId)}/disclosures`);
                const listData = await listRes.json();
                const meta = (listData.note_catalog || []).find(n => n.line_item_tag === lineItemTag) || {};
                const code = listData.company_code || companyId.toUpperCase();
                _hydrateNoteWorkspaceState({
                    company_id: companyId,
                    company_code: code,
                    line_item_tag: lineItemTag,
                    note_number: noteNumber || meta.note_number || "",
                    line_item_title: lineItemTitle || meta.line_item_title || lineItemTag,
                    nomenclature: `${code}_${(meta.section_path || []).join("_")}_${meta.line_item_title || lineItemTitle}`,
                    rows: [],
                    merges: [],
                    col_widths: [],
                    is_finalized: false
                });
            }
        } else {
            const res = await fetch(`/api/step7/notes/${encodeURIComponent(lineItemTag)}`);
            const data = await res.json();
            _hydrateNoteWorkspaceState(data);
        }
    } catch (err) {
        console.error("Failed to open Note workspace:", err);
    }
}

function _hydrateNoteWorkspaceState(data) {
    noteWsState.companyId = data.company_id || noteWsState.companyId;
    noteWsState.companyCode = data.company_code || "";
    noteWsState.lineItemTag = data.line_item_tag || noteWsState.lineItemTag;
    noteWsState.noteNumber = data.note_number || noteWsState.noteNumber;
    noteWsState.lineItemTitle = data.line_item_title || noteWsState.lineItemTitle;
    noteWsState.nomenclature = data.nomenclature || "";
    noteWsState.rows = Array.isArray(data.rows) ? data.rows : [];
    noteWsState.merges = Array.isArray(data.merges) ? data.merges : [];
    noteWsState.colWidths = Array.isArray(data.col_widths) ? data.col_widths : [];
    noteWsState.totalCellRef = data.total_cell_ref || null;
    noteWsState.statementValue = (data.statement_value !== undefined) ? data.statement_value : null;
    noteWsState.sourceType = data.source_type || "MANUAL";
    noteWsState.sourceFilename = data.source_filename || null;
    noteWsState.extractionMethod = data.extraction_method || "MANUAL";
    noteWsState.copiedFrom = data.copied_from || null;
    noteWsState.isFinalized = Boolean(data.is_finalized) && noteWsState.contextMode === "RUN";

    if (noteWsState.rows.length > 0) {
        evaluateClientGridFormulas(noteWsState.rows);
    }

    document.getElementById("note-ws-badge").textContent = noteWsState.noteNumber ? String(noteWsState.noteNumber) : "—";
    document.getElementById("note-ws-title").textContent = noteWsState.lineItemTitle || noteWsState.lineItemTag;
    document.getElementById("note-ws-nomenclature").textContent = noteWsState.nomenclature || "—";
    document.getElementById("note-ws-company-lbl").textContent = noteWsState.companyCode || "Company Profile";

    const methodPill = document.getElementById("note-ws-method-pill");
    if (noteWsState.rows.length > 0) {
        const engineLbl = noteWsState.extractionMethod === "GEMINI_AI" ? "Gemini Multimodal" : (noteWsState.extractionMethod === "DETERMINISTIC" ? "Deterministic" : "Manual Grid");
        methodPill.textContent = `${noteWsState.sourceType} • ${engineLbl}`;
        methodPill.classList.remove("hidden");
    } else {
        methodPill.classList.add("hidden");
    }

    const chkSaveTpl = document.getElementById("chk-note-save-template");
    if (chkSaveTpl) {
        chkSaveTpl.checked = true;
        chkSaveTpl.disabled = (noteWsState.contextMode === "COMPANY_TEMPLATE");
    }

    const saveBtn = document.getElementById("btn-save-note-workspace");
    const saveLbl = document.getElementById("btn-save-note-label");
    if (saveBtn && saveLbl) {
        if (noteWsState.isFinalized) {
            saveBtn.disabled = true;
            saveBtn.classList.add("opacity-50", "cursor-not-allowed");
            saveLbl.textContent = "Run Finalized (Locked)";
        } else {
            saveBtn.disabled = false;
            saveBtn.classList.remove("opacity-50", "cursor-not-allowed");
            saveLbl.textContent = noteWsState.contextMode === "COMPANY_TEMPLATE" ? "Save Format Template" : "Save Note & Format";
        }
    }

    _updateNoteReconciliationBanner();
    _updateDirtyIndicator(false);

    if (noteWsState.rows.length === 0 && !noteWsState.isFinalized) {
        switchNoteWorkspacePanel("INGEST");
    } else {
        switchNoteWorkspacePanel("GRID");
        renderNoteExcelGrid();
    }
}

function closeNoteWorkspace() {
    restoreNoteWorkspaceToModal();
    const modal = document.getElementById("modal-note-workspace");
    if (modal) modal.classList.add("hidden");
    noteWsState.editingCell = null;
    const stmtModal = document.getElementById("modal-company-statement-formats");
    if (stmtModal && !stmtModal.classList.contains("hidden") && typeof companyStmtFormatsState !== "undefined" && companyStmtFormatsState.companyId) {
        openCompanyStatementFormatsModal(companyStmtFormatsState.companyId, companyStmtFormatsState.activeTab || "BS");
    }
}

function copyNoteNomenclature() {
    if (!noteWsState.nomenclature) return;
    if (navigator.clipboard) {
        navigator.clipboard.writeText(noteWsState.nomenclature).catch(() => {});
    }
    showToast("Copied", `Copied nomenclature: ${noteWsState.nomenclature}`, "info");
}

function switchNoteWorkspacePanel(panel) {
    noteWsState.activePanel = panel;
    const pIngest = document.getElementById("note-panel-ingest");
    const pCopy = document.getElementById("note-panel-copy");
    const pGrid = document.getElementById("note-panel-grid");
    const gridTools = document.getElementById("note-grid-toolbar-controls");

    [pIngest, pCopy, pGrid].forEach(el => { if (el) el.classList.add("hidden"); });

    const btnIngest = document.getElementById("btn-note-panel-ingest");
    const btnCopy = document.getElementById("btn-note-panel-copy");
    const btnGrid = document.getElementById("btn-note-panel-grid");
    [btnIngest, btnCopy, btnGrid].forEach(b => {
        if (!b) return;
        b.classList.remove("is-active");
    });

    if (panel === "INGEST") {
        pIngest.classList.remove("hidden");
        if (btnIngest) btnIngest.classList.add("is-active");
        if (gridTools) gridTools.classList.add("hidden");
        const actWrap = document.getElementById("note-ingest-action-wrap");
        if (actWrap) {
            const hasRows = Boolean(noteWsState.rows && noteWsState.rows.length > 0);
            actWrap.classList.toggle("hidden", !hasRows);
            if (!hasRows) {
                const rep = document.querySelector('input[name="note-ingest-action"][value="replace"]');
                if (rep) rep.checked = true;
            }
        }
        initNoteIngestDropzone();
    } else if (panel === "COPY") {
        pCopy.classList.remove("hidden");
        if (btnCopy) btnCopy.classList.add("is-active");
        if (gridTools) gridTools.classList.add("hidden");
        loadCrossCompanyCopyCatalog();
    } else {
        pGrid.classList.remove("hidden");
        if (btnGrid) btnGrid.classList.add("is-active");
        if (gridTools) gridTools.classList.remove("hidden");
        renderNoteExcelGrid();
    }
}

function initNoteIngestDropzone() {
    const dropZone = document.getElementById("note-ingest-dropzone");
    if (!dropZone || dropZone.dataset.initialized) return;
    dropZone.dataset.initialized = "true";
    ["dragenter", "dragover"].forEach(ev => {
        dropZone.addEventListener(ev, e => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.add("dragover");
        });
    });
    ["dragleave", "drop"].forEach(ev => {
        dropZone.addEventListener(ev, e => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.remove("dragover");
        });
    });
    dropZone.addEventListener("drop", e => {
        const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
        if (files.length > 0) {
            noteWsState.pendingFile = files[0];
            noteWsState.pendingFiles = files;
            noteWsState.selectedSheet = null;
            const lbl = document.getElementById("note-ingest-file-label");
            if (lbl) {
                lbl.textContent = files.length === 1
                    ? `${files[0].name} (${Math.max(1, Math.round(files[0].size / 1024))} KB)`
                    : `${files.length} pages selected: ${files.map(f => f.name).join(", ")}`;
            }
            const sheetRow = document.getElementById("note-ingest-sheet-row");
            if (sheetRow) sheetRow.classList.add("hidden");
        }
    });
}

function handleNoteIngestFileSelected(input) {
    const files = Array.from((input && input.files) || []);
    if (!files.length) return;
    noteWsState.pendingFile = files[0];
    noteWsState.pendingFiles = files;
    noteWsState.selectedSheet = null;
    const lbl = document.getElementById("note-ingest-file-label");
    if (lbl) {
        lbl.textContent = files.length === 1
            ? `${files[0].name} (${Math.max(1, Math.round(files[0].size / 1024))} KB)`
            : `${files.length} pages selected: ${files.map(f => f.name).join(", ")}`;
    }
    const sheetRow = document.getElementById("note-ingest-sheet-row");
    if (sheetRow) sheetRow.classList.add("hidden");
}

async function reingestSelectedNoteSheet(sheetName) {
    noteWsState.selectedSheet = sheetName;
    await submitNoteIngest();
}

async function submitNoteIngest() {
    const files = (noteWsState.pendingFiles && noteWsState.pendingFiles.length)
        ? noteWsState.pendingFiles
        : (noteWsState.pendingFile ? [noteWsState.pendingFile] : []);
    if (!files.length) {
        const statusEl = document.getElementById("note-ingest-status");
        if (statusEl) {
            statusEl.className = "p-3 rounded-lg text-xs bg-amber-50 border border-amber-200 text-amber-800";
            statusEl.textContent = "Please choose one or more Excel (.xlsx, .xls), CSV, PDF, or Image files first.";
            statusEl.classList.remove("hidden");
        }
        return;
    }

    const btn = document.getElementById("btn-run-note-ingest");
    const statusEl = document.getElementById("note-ingest-status");
    const modeEl = document.querySelector('input[name="note-ingest-mode"]:checked');
    const mode = modeEl ? modeEl.value : "keep_numbers";
    const actionEl = document.querySelector('input[name="note-ingest-action"]:checked');
    const ingestAction = actionEl ? actionEl.value : "replace";

    if (btn) { btn.disabled = true; btn.textContent = ingestAction === "append" ? "Appending & Stitching..." : "Extracting Table..."; }
    if (statusEl) {
        statusEl.className = "p-3 rounded-lg text-xs bg-blue-50 border border-blue-200 text-kpmg-navy";
        statusEl.textContent = ingestAction === "append"
            ? "Stitching continuation page(s) onto existing grid & rebuilding formulas..."
            : "Routing document(s) through Deterministic / Gemini Multimodal extraction engine...";
        statusEl.classList.remove("hidden");
    }

    try {
        const fd = new FormData();
        files.forEach(f => fd.append("files", f));
        fd.append("mode", noteWsState.contextMode === "COMPANY_TEMPLATE" ? "format_only" : mode);
        fd.append("ingest_action", ingestAction);
        if (noteWsState.selectedSheet) fd.append("sheet_name", noteWsState.selectedSheet);

        const endpoint = noteWsState.contextMode === "COMPANY_TEMPLATE"
            ? `/api/companies/${encodeURIComponent(noteWsState.companyId)}/disclosures/${encodeURIComponent(noteWsState.lineItemTag)}/ingest`
            : `/api/step7/notes/${encodeURIComponent(noteWsState.lineItemTag)}/ingest`;

        const res = await fetch(endpoint, { method: "POST", body: fd });
        const data = await res.json();

        if (!res.ok) {
            throw new Error(data.detail || "Extraction failed.");
        }

        if (noteWsState.contextMode === "COMPANY_TEMPLATE") {
            const d = data.disclosure;
            _hydrateNoteWorkspaceState({ ...d, statement_value: null, is_finalized: false });
        } else {
            _hydrateNoteWorkspaceState(data);
        }

        if (Array.isArray(data.available_sheets) && data.available_sheets.length > 1) {
            const sheetRow = document.getElementById("note-ingest-sheet-row");
            const sheetSel = document.getElementById("note-ingest-sheet-select");
            if (sheetRow && sheetSel) {
                sheetSel.innerHTML = data.available_sheets.map(sn =>
                    `<option value="${escapeHtml(sn)}" ${sn === data.selected_sheet ? "selected" : ""}>${escapeHtml(sn)}</option>`
                ).join("");
                sheetRow.classList.remove("hidden");
            }
        }

        if (statusEl) {
            statusEl.className = "p-3 rounded-lg text-xs bg-emerald-50 border border-emerald-200 text-emerald-900";
            statusEl.textContent = data.reasoning || "Schedule extracted and saved.";
            statusEl.classList.remove("hidden");
        }

        await refreshStep7NotesStatusMap();
        if (activeStep === 7) {
            const sc = document.getElementById("step-content");
            if (sc) renderStep7(sc);
        }
        if (typeof fetchCompanies === "function") fetchCompanies();
    } catch (err) {
        if (statusEl) {
            statusEl.className = "p-3 rounded-lg text-xs bg-rose-50 border border-rose-200 text-rose-800";
            statusEl.textContent = err.message || String(err);
            statusEl.classList.remove("hidden");
        }
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = "Ingest & Build Table"; }
    }
}

function createBlankNoteGrid() {
    if (noteWsState.isFinalized) return;
    const rows = [];
    for (let r = 0; r < 10; r++) {
        const row = [];
        for (let c = 0; c < 6; c++) {
            const isHdr = r === 0;
            const isTot = r === 9;
            let val = null;
            let dtype = "blank";
            let align = c === 0 ? "left" : "right";
            if (isHdr) {
                val = c === 0 ? "Particulars" : `Column ${c}`;
                dtype = "text";
                align = c === 0 ? "left" : "center";
            } else if (isTot && c === 0) {
                val = "Total";
                dtype = "text";
            } else if (isTot && c > 0) {
                const colL = _colIdxToLetter(c);
                val = `=SUM(${colL}2:${colL}9)`;
                dtype = "formula";
            }
            row.push({
                value: val,
                computed_value: null,
                data_type: dtype,
                number_format: "#,##0.00",
                is_header: isHdr,
                is_total: isTot,
                bold: isHdr || isTot,
                align
            });
        }
        rows.push(row);
    }
    noteWsState.rows = evaluateClientGridFormulas(rows);
    noteWsState.merges = [];
    noteWsState.colWidths = [220, 130, 130, 130, 130, 130];
    noteWsState.totalCellRef = "F10";
    noteWsState.sourceType = "MANUAL";
    noteWsState.extractionMethod = "MANUAL";
    _updateNoteReconciliationBanner();
    _updateDirtyIndicator(true);
    switchNoteWorkspacePanel("GRID");
}

async function loadCrossCompanyCopyCatalog() {
    const listEl = document.getElementById("note-copy-catalog-list");
    if (!listEl) return;
    listEl.innerHTML = `<div class="p-6 text-center text-xs text-slate-400">Loading saved formats across companies...</div>`;
    try {
        const res = await fetch("/api/disclosures/catalog");
        const data = await res.json();
        noteWsState.copyCatalog = data.disclosures || [];
        renderNoteCopyCatalog();
    } catch (err) {
        listEl.innerHTML = `<div class="p-4 text-xs text-rose-600">Failed to load catalog: ${escapeHtml(String(err))}</div>`;
    }
}

function renderNoteCopyCatalog() {
    const listEl = document.getElementById("note-copy-catalog-list");
    if (!listEl) return;
    const q = (document.getElementById("note-copy-search")?.value || "").trim().toLowerCase();
    const filtered = (noteWsState.copyCatalog || []).filter(item => {
        if (!q) return true;
        return (
            (item.nomenclature || "").toLowerCase().includes(q) ||
            (item.company_name || "").toLowerCase().includes(q) ||
            (item.company_code || "").toLowerCase().includes(q) ||
            (item.line_item_title || "").toLowerCase().includes(q)
        );
    });

    if (filtered.length === 0) {
        listEl.innerHTML = `
            <div class="p-8 text-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 text-xs text-slate-500">
                No saved Note formats match your filter yet. Ingest an Excel, PDF, or Image for any company first to build your reusable library.
            </div>
        `;
        return;
    }

    listEl.innerHTML = filtered.map(item => `
        <div class="p-3.5 rounded-xl border border-slate-200 bg-white hover:border-kpmg-electric/60 hover:bg-blue-50/20 transition flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div class="min-w-0 space-y-1">
                <div class="flex items-center space-x-2">
                    <span class="px-2 py-0.5 rounded bg-kpmg-navy text-white font-mono text-[10px] font-bold">${escapeHtml(item.company_code)}</span>
                    <span class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 font-mono text-[10px]">Note ${escapeHtml(item.note_number)}</span>
                    <span class="font-bold text-xs text-kpmg-navy truncate">${escapeHtml(item.line_item_title)}</span>
                </div>
                <div class="text-[11px] font-mono text-slate-500 truncate" title="${escapeHtml(item.nomenclature)}">${escapeHtml(item.nomenclature)}</div>
                <div class="text-[10px] text-slate-400">
                    ${item.row_count} rows &times; ${item.col_count} cols &bull; Source: ${escapeHtml(item.source_type)} (${escapeHtml(item.extraction_method)})
                </div>
            </div>
            <button type="button" onclick="copyDisclosureFromCompany('${escapeHtml(item.company_id)}', '${escapeHtml(item.line_item_tag)}')"
                class="h-8 px-3.5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition btn-tactile shrink-0 cursor-pointer">
                Copy Format Here
            </button>
        </div>
    `).join("");
}

async function copyDisclosureFromCompany(sourceCompanyId, sourceTag) {
    if (noteWsState.isFinalized) return;
    const includeValues = Boolean(document.getElementById("chk-copy-include-values")?.checked);
    try {
        const res = await fetch("/api/step7/notes/copy-from-company", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                source_company_id: sourceCompanyId,
                source_tag: sourceTag,
                target_tag: noteWsState.lineItemTag,
                include_values: includeValues
            })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Copy failed");
        _hydrateNoteWorkspaceState(data);
        await refreshStep7NotesStatusMap();
        if (activeStep === 7) {
            const sc = document.getElementById("step-content");
            if (sc) renderStep7(sc);
        }
        if (typeof fetchCompanies === "function") fetchCompanies();
        showToast("Format Cloned", `Imported format into ${data.nomenclature}`, "success");
    } catch (err) {
        alert("Failed to copy format: " + (err.message || err));
    }
}

function _buildMergeLookup(merges) {
    const spans = new Map();
    const covered = new Set();
    (merges || []).forEach(m => {
        const sr = Number(m.start_row), sc = Number(m.start_col);
        const er = Number(m.end_row), ec = Number(m.end_col);
        spans.set(`${sr}:${sc}`, { rowspan: er - sr + 1, colspan: ec - sc + 1 });
        for (let r = sr; r <= er; r++) {
            for (let c = sc; c <= ec; c++) {
                if (r !== sr || c !== sc) covered.add(`${r}:${c}`);
            }
        }
    });
    return { spans, covered };
}

function _formatExcelCellDisplay(cell) {
    if (!cell) return "";
    if (cell.data_type === "formula" || (typeof cell.value === "string" && cell.value.trim().startsWith("="))) {
        if (cell.computed_value !== null && cell.computed_value !== undefined && !isNaN(cell.computed_value)) {
            return Number(cell.computed_value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        }
        return cell.value || "";
    }
    if (cell.data_type === "number" && cell.value !== null && cell.value !== undefined && cell.value !== "") {
        const n = Number(cell.value);
        if (!isNaN(n)) {
            return n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        }
    }
    return cell.value !== null && cell.value !== undefined ? String(cell.value) : "";
}

function renderNoteExcelGrid() {
    const container = document.getElementById("excel-grid-container");
    if (!container) return;

    const rows = noteWsState.rows || [];
    if (rows.length === 0) {
        container.innerHTML = `
            <div class="p-12 text-center space-y-3">
                <div class="w-12 h-12 rounded-2xl bg-slate-100 border border-slate-200 flex items-center justify-center mx-auto text-slate-400">
                    <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M3 10h18M3 14h18m-9-4v8m-7 0h14a2 2 0 002-2V8a2 2 0 00-2-2H5a2 2 0 00-2 2v8a2 2 0 002 2z" />
                    </svg>
                </div>
                <h4 class="text-sm font-bold text-kpmg-navy">No Disclosure Format Attached Yet</h4>
                <p class="text-xs text-slate-500 max-w-md mx-auto">Ingest an Excel, CSV, PDF, or Image schedule, copy a saved format from another company, or create a blank grid.</p>
                <div class="flex items-center justify-center gap-2 pt-2">
                    <button type="button" onclick="switchNoteWorkspacePanel('INGEST')" class="h-8 px-4 rounded-lg bg-kpmg-blue text-white text-xs font-semibold cursor-pointer btn-tactile">Ingest File</button>
                    <button type="button" onclick="switchNoteWorkspacePanel('COPY')" class="h-8 px-4 rounded-lg bg-white border border-slate-300 text-kpmg-navy text-xs font-semibold cursor-pointer btn-tactile">Copy From Company</button>
                    <button type="button" onclick="createBlankNoteGrid()" class="h-8 px-4 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold cursor-pointer btn-tactile">Blank Grid</button>
                </div>
            </div>
        `;
        _syncFormulaBar();
        return;
    }

    const numCols = Math.max(...rows.map(r => r.length), 1);
    const { spans, covered } = _buildMergeLookup(noteWsState.merges);
    const sel = noteWsState.selectedCell || { r: 0, c: 0 };
    const rng = (typeof ExcelGridEngine !== "undefined")
        ? ExcelGridEngine.getNormalizedRange({ getSelection: () => sel })
        : { r1: sel.r, c1: sel.c, r2: sel.r, c2: sel.c };
    const totalRefParsed = _parseA1Ref(noteWsState.totalCellRef);

    let headHtml = `<tr><th class="excel-corner-th"></th>`;
    for (let c = 0; c < numCols; c++) {
        const w = (noteWsState.colWidths && noteWsState.colWidths[c]) || (c === 0 ? 220 : 130);
        const isSelCol = c >= rng.c1 && c <= rng.c2;
        headHtml += `<th class="excel-col-th ${isSelCol ? "is-selected-axis" : ""}" style="min-width:${w}px; width:${w}px;">${_colIdxToLetter(c)}</th>`;
    }
    headHtml += `</tr>`;

    let bodyHtml = "";
    for (let r = 0; r < rows.length; r++) {
        const isSelRow = r >= rng.r1 && r <= rng.r2;
        bodyHtml += `<tr><td class="excel-row-th ${isSelRow ? "is-selected-axis" : ""}">${r + 1}</td>`;
        for (let c = 0; c < numCols; c++) {
            const key = `${r}:${c}`;
            if (covered.has(key)) continue;

            const cell = rows[r][c] || { value: null, data_type: "blank" };
            const span = spans.get(key);
            const spanAttrs = span ? `${span.rowspan > 1 ? `rowspan="${span.rowspan}"` : ""} ${span.colspan > 1 ? `colspan="${span.colspan}"` : ""}` : "";

            const isSel = sel.r === r && sel.c === c;
            const inRange = r >= rng.r1 && r <= rng.r2 && c >= rng.c1 && c <= rng.c2;
            const isEditing = noteWsState.editingCell && noteWsState.editingCell.r === r && noteWsState.editingCell.c === c;
            const isTotalTarget = totalRefParsed && totalRefParsed.r === r && totalRefParsed.c === c;

            const cls = [
                "excel-grid-cell",
                cell.is_header ? "is-header-cell" : "",
                cell.is_total ? "is-total-cell" : "",
                isSel ? "is-selected-cell" : "",
                inRange ? "in-range" : "",
                isTotalTarget ? "is-target-total-cell" : ""
            ].filter(Boolean).join(" ");

            const alignCls = cell.align === "right" || cell.data_type === "number" || cell.data_type === "formula"
                ? "align-right"
                : (cell.align === "center" ? "align-center" : "");

            let inner = "";
            if (isEditing && !noteWsState.isFinalized) {
                const rawEdit = (noteWsState.editingCell && noteWsState.editingCell.seed !== null && noteWsState.editingCell.seed !== undefined)
                    ? noteWsState.editingCell.seed
                    : (cell.value !== null && cell.value !== undefined ? String(cell.value) : "");
                inner = `<input id="excel-inline-editor" data-excel-inline="true" data-excel-grid-id="NOTE_GRID" type="text" value="${escapeHtml(rawEdit)}"
                    class="excel-cell-input"
                    onfocus="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputFocus(event, 'NOTE_GRID')"
                    oninput="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputChange(event, 'NOTE_GRID')"
                    onkeydown="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleInlineInputKeyDown(event, 'NOTE_GRID', ${r}, ${c}); else handleInlineCellKeydown(event, ${r}, ${c});"
                    onblur="commitInlineCellEdit(${r}, ${c}, this.value)">`;
            } else {
                const disp = _formatExcelCellDisplay(cell);
                const fxTag = cell.data_type === "formula" ? `<span class="excel-formula-chip" title="${escapeHtml(String(cell.value || ""))}">fx</span>` : "";
                inner = `<div class="excel-cell-inner ${alignCls} ${cell.bold ? "font-bold" : ""}">${fxTag}<span>${escapeHtml(disp)}</span></div>`;
            }

            bodyHtml += `<td class="${cls}" ${spanAttrs}
                data-excel-r="${r}" data-excel-c="${c}"
                onmousedown="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleCellMouseDown(event, 'NOTE_GRID', ${r}, ${c}); else selectExcelCell(${r}, ${c});"
                onmouseenter="if (typeof ExcelGridEngine !== 'undefined') ExcelGridEngine.handleCellMouseEnter(event, 'NOTE_GRID', ${r}, ${c})"
                ondblclick="startInlineCellEdit(${r}, ${c})">${inner}</td>`;
        }
        bodyHtml += `</tr>`;
    }

    container.innerHTML = `<table class="excel-grid-table"><thead>${headHtml}</thead><tbody>${bodyHtml}</tbody></table>`;
    _syncFormulaBar();

    if (noteWsState.editingCell) {
        const inp = document.getElementById("excel-inline-editor");
        if (inp) {
            inp.focus();
            if (noteWsState.editingCell.seed !== null && noteWsState.editingCell.seed !== undefined && typeof inp.setSelectionRange === "function") {
                const len = inp.value.length;
                inp.setSelectionRange(len, len);
            } else {
                inp.select();
            }
        }
    }
}

function _syncFormulaBar() {
    const refBadge = document.getElementById("excel-selected-ref");
    const fInput = document.getElementById("excel-formula-input");
    const evalPrev = document.getElementById("excel-formula-eval-preview");
    if (!refBadge || !fInput) return;
    const sel = noteWsState.selectedCell || { r: 0, c: 0 };
    refBadge.textContent = _toA1Ref(sel.r, sel.c);
    const cell = noteWsState.rows[sel.r] && noteWsState.rows[sel.r][sel.c];
    if (!cell) {
        fInput.value = "";
        fInput.disabled = true;
        if (evalPrev) evalPrev.textContent = "";
        return;
    }
    fInput.disabled = noteWsState.isFinalized;
    fInput.value = cell.value !== null && cell.value !== undefined ? String(cell.value) : "";
    if (evalPrev) {
        if (cell.data_type === "formula" && cell.computed_value !== null && cell.computed_value !== undefined) {
            evalPrev.textContent = `= ${Number(cell.computed_value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        } else {
            evalPrev.textContent = "";
        }
    }
}

function selectExcelCell(r, c) {
    if (noteWsState.editingCell && (noteWsState.editingCell.r !== r || noteWsState.editingCell.c !== c)) {
        const inp = document.getElementById("excel-inline-editor");
        if (inp) {
            _applyCellValueUpdate(noteWsState.editingCell.r, noteWsState.editingCell.c, inp.value);
        }
        noteWsState.editingCell = null;
    }
    noteWsState.selectedCell = { r, c };
    renderNoteExcelGrid();
}

function startInlineCellEdit(r, c) {
    if (noteWsState.isFinalized) return;
    noteWsState.selectedCell = { r, c };
    noteWsState.editingCell = { r, c };
    renderNoteExcelGrid();
}

function _applyCellValueUpdate(r, c, rawVal, opts = {}) {
    const row = noteWsState.rows[r];
    if (!row || !row[c]) return;
    const cell = row[c];
    const trimmed = String(rawVal ?? "").trim();
    if (trimmed === "") {
        cell.value = null;
        cell.computed_value = null;
        cell.data_type = "blank";
    } else if (trimmed.startsWith("=")) {
        cell.value = trimmed;
        cell.data_type = "formula";
        cell.align = "right";
    } else {
        const num = !cell.is_header && !/^(19|20)\d{2}$/.test(trimmed) ? _parseClientNumeric(trimmed) : null;
        if (num !== null) {
            cell.value = num;
            cell.computed_value = num;
            cell.data_type = "number";
            cell.align = "right";
        } else {
            cell.value = trimmed;
            cell.computed_value = null;
            cell.data_type = "text";
        }
    }
    if (!opts.skipEval) {
        evaluateClientGridFormulas(noteWsState.rows);
        _updateNoteReconciliationBanner();
        _updateDirtyIndicator(true);
    }
}

function commitInlineCellEdit(r, c, val) {
    if (!noteWsState.editingCell) return;
    if (typeof ExcelGridEngine !== "undefined") {
        ExcelGridEngine.clearFormulaSession();
        ExcelGridEngine.pushUndo("NOTE_GRID");
    }
    noteWsState.editingCell = null;
    _applyCellValueUpdate(r, c, val);
    renderNoteExcelGrid();
}

function handleInlineCellKeydown(evt, r, c) {
    if (evt.key === "Enter") {
        evt.preventDefault();
        noteWsState.editingCell = null;
        _applyCellValueUpdate(r, c, evt.target.value);
        const nextR = Math.min(noteWsState.rows.length - 1, r + 1);
        noteWsState.selectedCell = { r: nextR, c };
        renderNoteExcelGrid();
    } else if (evt.key === "Tab") {
        evt.preventDefault();
        noteWsState.editingCell = null;
        _applyCellValueUpdate(r, c, evt.target.value);
        const maxC = (noteWsState.rows[0] || []).length - 1;
        const nextC = Math.min(maxC, c + 1);
        noteWsState.selectedCell = { r, c: nextC };
        renderNoteExcelGrid();
    } else if (evt.key === "Escape") {
        evt.preventDefault();
        noteWsState.editingCell = null;
        renderNoteExcelGrid();
    }
}

function handleFormulaBarInput(val) {
    if (noteWsState.isFinalized) return;
    const sel = noteWsState.selectedCell;
    if (!sel || !noteWsState.rows[sel.r]) return;
    _applyCellValueUpdate(sel.r, sel.c, val);
}

function handleFormulaBarKeydown(evt) {
    if (evt.key === "Enter") {
        evt.preventDefault();
        renderNoteExcelGrid();
    }
}

function noteGridAddRow() {
    if (noteWsState.isFinalized) return;
    if (noteWsState.rows.length === 0) { createBlankNoteGrid(); return; }
    const numCols = noteWsState.rows[0].length;
    const newRow = [];
    for (let c = 0; c < numCols; c++) {
        newRow.push({ value: null, computed_value: null, data_type: "blank", number_format: "#,##0.00", is_header: false, is_total: false, bold: false, align: c === 0 ? "left" : "right" });
    }
    noteWsState.rows.push(newRow);
    _updateDirtyIndicator(true);
    renderNoteExcelGrid();
}

function noteGridAddCol() {
    if (noteWsState.isFinalized) return;
    if (noteWsState.rows.length === 0) { createBlankNoteGrid(); return; }
    noteWsState.rows.forEach((r, idx) => {
        r.push({
            value: idx === 0 ? `Column ${r.length}` : null,
            computed_value: null,
            data_type: idx === 0 ? "text" : "blank",
            number_format: "#,##0.00",
            is_header: idx === 0,
            is_total: false,
            bold: idx === 0,
            align: idx === 0 ? "center" : "right"
        });
    });
    noteWsState.colWidths.push(130);
    _updateDirtyIndicator(true);
    renderNoteExcelGrid();
}

function noteGridDeleteSelectedRow() {
    if (noteWsState.isFinalized || noteWsState.rows.length <= 1) return;
    const r = noteWsState.selectedCell ? noteWsState.selectedCell.r : noteWsState.rows.length - 1;
    noteWsState.rows.splice(r, 1);
    noteWsState.merges = (noteWsState.merges || []).filter(m => m.end_row < r || m.start_row > r);
    if (noteWsState.selectedCell.r >= noteWsState.rows.length) {
        noteWsState.selectedCell.r = noteWsState.rows.length - 1;
    }
    evaluateClientGridFormulas(noteWsState.rows);
    _updateNoteReconciliationBanner();
    _updateDirtyIndicator(true);
    renderNoteExcelGrid();
}

function noteGridToggleSelectedStyle(kind) {
    if (noteWsState.isFinalized || !noteWsState.rows.length) return;
    const r = noteWsState.selectedCell ? noteWsState.selectedCell.r : 0;
    const row = noteWsState.rows[r];
    if (!row) return;
    if (kind === "header") {
        const next = !row[0].is_header;
        row.forEach(c => { c.is_header = next; c.bold = next || c.is_total; });
    } else if (kind === "total") {
        const next = !row[0].is_total;
        row.forEach(c => { c.is_total = next; c.bold = next || c.is_header; });
    }
    _updateDirtyIndicator(true);
    renderNoteExcelGrid();
}

function noteGridSetReconcileCell() {
    if (!noteWsState.rows.length) return;
    const sel = noteWsState.selectedCell || { r: 0, c: 0 };
    noteWsState.totalCellRef = _toA1Ref(sel.r, sel.c);
    _updateNoteReconciliationBanner();
    _updateDirtyIndicator(true);
    renderNoteExcelGrid();
}

function _updateNoteReconciliationBanner() {
    const pill = document.getElementById("note-ws-reconcile-pill");
    const stmtEl = document.getElementById("note-ws-stmt-val");
    const noteEl = document.getElementById("note-ws-note-val");
    const refLbl = document.getElementById("note-ws-total-ref-lbl");
    const diffBadge = document.getElementById("note-ws-diff-badge");
    if (!pill) return;

    if (noteWsState.statementValue === null || noteWsState.statementValue === undefined) {
        pill.classList.add("hidden");
        return;
    }
    pill.classList.remove("hidden");

    const denomFactor = (typeof activeDenominationFactor !== "undefined" && activeDenominationFactor) ? activeDenominationFactor : 1.0;
    const stmtDisplay = noteWsState.statementValue / denomFactor;
    if (stmtEl) stmtEl.textContent = formatNum(noteWsState.statementValue);
    if (refLbl) refLbl.textContent = noteWsState.totalCellRef ? `(${noteWsState.totalCellRef})` : "";

    const p = _parseA1Ref(noteWsState.totalCellRef);
    let noteVal = null;
    if (p && noteWsState.rows[p.r] && noteWsState.rows[p.r][p.c]) {
        const c = noteWsState.rows[p.r][p.c];
        noteVal = (c.computed_value !== null && c.computed_value !== undefined) ? Number(c.computed_value) : _parseClientNumeric(c.value);
    }

    if (noteVal === null || isNaN(noteVal)) {
        if (noteEl) noteEl.textContent = "—";
        if (diffBadge) {
            diffBadge.className = "px-2 py-0.5 rounded-md font-mono font-bold text-[10px] bg-white/15 text-blue-100";
            diffBadge.textContent = "Select Total Cell";
        }
        return;
    }

    if (noteEl) noteEl.textContent = noteVal.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const diffDisplay = Math.abs(noteVal - stmtDisplay);
    const diffRaw = Math.abs(noteVal - noteWsState.statementValue);
    const bestDiff = Math.min(diffDisplay, diffRaw);

    if (bestDiff < 0.05) {
        if (diffBadge) {
            diffBadge.className = "px-2 py-0.5 rounded-md font-mono font-bold text-[10px] bg-emerald-500/25 text-emerald-200 border border-emerald-400/40";
            diffBadge.textContent = "Reconciled";
        }
    } else {
        if (diffBadge) {
            diffBadge.className = "px-2 py-0.5 rounded-md font-mono font-bold text-[10px] bg-amber-500/25 text-amber-200 border border-amber-400/40";
            diffBadge.textContent = `Diff: ${bestDiff.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        }
    }
}

function _updateDirtyIndicator(isDirty) {
    noteWsState.dirty = isDirty;
    const b = document.getElementById("note-ws-dirty-badge");
    if (b) {
        if (isDirty) b.classList.remove("hidden");
        else b.classList.add("hidden");
    }
}

async function saveNoteWorkspace() {
    if (noteWsState.isFinalized) return;
    if (noteWsState.editingCell) {
        const inp = document.getElementById("excel-inline-editor");
        if (inp) _applyCellValueUpdate(noteWsState.editingCell.r, noteWsState.editingCell.c, inp.value);
        noteWsState.editingCell = null;
    }

    const btn = document.getElementById("btn-save-note-workspace");
    if (btn) btn.disabled = true;

    try {
        const saveTemplate = Boolean(document.getElementById("chk-note-save-template")?.checked);
        const endpoint = noteWsState.contextMode === "COMPANY_TEMPLATE"
            ? `/api/companies/${encodeURIComponent(noteWsState.companyId)}/disclosures/${encodeURIComponent(noteWsState.lineItemTag)}/save`
            : `/api/step7/notes/${encodeURIComponent(noteWsState.lineItemTag)}/save`;

        const res = await fetch(endpoint, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                rows: noteWsState.rows,
                merges: noteWsState.merges,
                col_widths: noteWsState.colWidths,
                total_cell_ref: noteWsState.totalCellRef,
                save_to_company_template: saveTemplate,
                source_type: noteWsState.sourceType,
                source_filename: noteWsState.sourceFilename,
                extraction_method: noteWsState.extractionMethod
            })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Save failed.");

        if (noteWsState.contextMode === "COMPANY_TEMPLATE") {
            _hydrateNoteWorkspaceState({ ...data.disclosure, statement_value: null, is_finalized: false });
            if (activeDisclosuresDrawerCompanyId) openCompanyDisclosuresDrawer(activeDisclosuresDrawerCompanyId);
        } else {
            _hydrateNoteWorkspaceState(data);
            await refreshStep7NotesStatusMap();
            if (typeof customDisclosureState !== "undefined" && Array.isArray(customDisclosureState.sequenceItems)) {
                const hit = customDisclosureState.sequenceItems.find(
                    it => it.item_kind === "STATEMENT_NOTE" && it.line_item_tag === noteWsState.lineItemTag
                );
                if (hit) {
                    hit.status = data.status || "TEMPLATE_ATTACHED";
                    hit.has_template = true;
                }
                if (typeof _renderUnifiedSequenceListHtml === "function") {
                    const rail = document.getElementById("disc-sequence-rail-list");
                    if (rail) rail.innerHTML = _renderUnifiedSequenceListHtml();
                    if (typeof _renderDisclosuresDropdownMenu === "function") _renderDisclosuresDropdownMenu();
                }
            }
            if (activeStep === 7 && !noteWsState.targetContainerId) {
                const sc = document.getElementById("step-content");
                if (sc) renderStep7(sc);
            }
        }
        if (typeof fetchCompanies === "function") fetchCompanies();
        showToast("Saved", `Saved ${noteWsState.nomenclature}`, "success");
    } catch (err) {
        alert("Failed to save Note disclosure: " + (err.message || err));
    } finally {
        if (btn) btn.disabled = false;
    }
}

function exportCurrentNoteXlsx() {
    if (!noteWsState.rows || noteWsState.rows.length === 0) return;
    const cidParam = noteWsState.companyId ? `?company_id=${encodeURIComponent(noteWsState.companyId)}` : "";
    window.location.href = `/api/step7/notes/${encodeURIComponent(noteWsState.lineItemTag)}/export-xlsx${cidParam}`;
}

// ============================================================================
// COMPANY PROFILE: REPORT FORMATS & DISCLOSURES DRAWER
// ============================================================================

async function openCompanyDisclosuresDrawer(companyId) {
    closeAllDrawers();
    activeDisclosuresDrawerCompanyId = companyId;
    const drawer = document.getElementById("company-disclosures-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    const content = document.getElementById("company-disclosures-content");
    const subtitle = document.getElementById("company-disclosures-subtitle");
    if (!drawer || !content) return;

    drawer.classList.remove("translate-x-full");
    if (backdrop) backdrop.classList.remove("hidden");
    content.innerHTML = `<div class="p-8 text-center text-xs text-slate-400">Loading saved Report Formats...</div>`;

    try {
        const res = await fetch(`/api/companies/${encodeURIComponent(companyId)}/disclosures`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Unable to load disclosures");

        if (subtitle) subtitle.textContent = `${data.company_name} (${data.company_code}) — ${data.disclosures.length} saved formats`;
        noteWsState.noteCatalog = data.note_catalog || [];

        const savedMap = {};
        (data.disclosures || []).forEach(d => { savedMap[d.line_item_tag] = d; });

        const bsItems = (data.disclosures || []).filter(d => d.statement_type === "BS");
        const plItems = (data.disclosures || []).filter(d => d.statement_type === "PL");

        const renderCard = (d) => `
            <div class="p-3.5 rounded-xl bg-white border border-slate-200 shadow-2xs space-y-2 hover:border-kpmg-electric/50 transition">
                <div class="flex items-start justify-between gap-2">
                    <div class="min-w-0">
                        <div class="flex items-center space-x-2">
                            <span class="px-1.5 py-0.5 rounded bg-kpmg-blue text-white font-mono text-[10px] font-bold">Note ${escapeHtml(d.note_number)}</span>
                            <span class="font-bold text-xs text-kpmg-navy truncate">${escapeHtml(d.line_item_title)}</span>
                        </div>
                        <div class="text-[11px] font-mono text-slate-500 mt-1 break-all">${escapeHtml(d.nomenclature)}</div>
                    </div>
                    <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-700 shrink-0">${escapeHtml(d.source_type)}</span>
                </div>
                <div class="flex items-center justify-between pt-2 border-t border-slate-100 text-[11px]">
                    <span class="text-slate-400 font-mono">${d.row_count} &times; ${d.col_count} &bull; ${escapeHtml(d.extraction_method)}${d.copied_from ? ` &bull; Cloned` : ""}</span>
                    <div class="flex items-center space-x-1.5">
                        <button type="button" onclick="openNoteWorkspace('${escapeHtml(d.line_item_tag)}', '${escapeHtml(d.note_number)}', '${escapeHtml(d.line_item_title)}', { contextMode: 'COMPANY_TEMPLATE', companyId: '${escapeHtml(companyId)}' })"
                            class="px-2.5 h-7 rounded bg-blue-50 hover:bg-blue-100 text-kpmg-blue font-semibold cursor-pointer">Edit Format</button>
                        <a href="/api/step7/notes/${encodeURIComponent(d.line_item_tag)}/export-xlsx?company_id=${encodeURIComponent(companyId)}"
                            class="px-2.5 h-7 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold inline-flex items-center">Export .xlsx</a>
                        <button type="button" onclick="deleteCompanyDisclosure('${escapeHtml(companyId)}', '${escapeHtml(d.line_item_tag)}')"
                            class="px-2 h-7 rounded hover:bg-rose-50 text-slate-400 hover:text-rose-600 font-semibold cursor-pointer">Delete</button>
                    </div>
                </div>
            </div>
        `;

        const quickAddOptions = (data.note_catalog || []).map(n => {
            const has = Boolean(savedMap[n.line_item_tag]);
            return `<option value="${escapeHtml(n.line_item_tag)}">Note ${escapeHtml(n.note_number)} — ${escapeHtml(n.line_item_title)} (${n.statement_type})${has ? " ✓" : ""}</option>`;
        }).join("");

        content.innerHTML = `
            <!-- Quick Attach / Create Format Section -->
            <div class="p-4 rounded-xl bg-white border border-slate-200 shadow-2xs space-y-2.5">
                <div class="font-bold text-xs text-kpmg-navy">Attach or Edit a Note Disclosure Format</div>
                <div class="flex items-center gap-2">
                    <select id="drawer-quick-note-select" class="flex-1 h-8 px-2.5 rounded-lg border border-slate-300 text-xs text-kpmg-navy bg-white">
                        ${quickAddOptions}
                    </select>
                    <button type="button" onclick="openSelectedCompanyDisclosureEditor('${escapeHtml(companyId)}')"
                        class="h-8 px-3.5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold cursor-pointer shrink-0 btn-tactile">
                        Open / Upload
                    </button>
                </div>
            </div>

            ${data.disclosures.length === 0 ? `
                <div class="p-8 text-center rounded-xl border border-dashed border-slate-200 bg-white text-xs text-slate-500">
                    No Report Formats saved for <strong>${escapeHtml(data.company_name)}</strong> yet.<br>
                    Select any Note above to upload an Excel, CSV, PDF, or Image format.
                </div>
            ` : `
                ${bsItems.length ? `<div class="space-y-2"><h4 class="text-[11px] font-bold uppercase tracking-wider text-slate-500">Consolidated Balance Sheet Disclosures (${bsItems.length})</h4>${bsItems.map(renderCard).join("")}</div>` : ""}
                ${plItems.length ? `<div class="space-y-2 pt-2"><h4 class="text-[11px] font-bold uppercase tracking-wider text-slate-500">Statement of Profit &amp; Loss Disclosures (${plItems.length})</h4>${plItems.map(renderCard).join("")}</div>` : ""}
            `}
        `;
    } catch (err) {
        content.innerHTML = `<div class="p-4 rounded bg-rose-50 text-rose-800 text-xs">${escapeHtml(err.message || String(err))}</div>`;
    }
}

function openSelectedCompanyDisclosureEditor(companyId) {
    const sel = document.getElementById("drawer-quick-note-select");
    if (!sel || !sel.value) return;
    const tag = sel.value;
    const meta = (noteWsState.noteCatalog || []).find(n => n.line_item_tag === tag) || {};
    openNoteWorkspace(tag, meta.note_number || "", meta.line_item_title || tag, {
        contextMode: "COMPANY_TEMPLATE",
        companyId
    });
}

async function deleteCompanyDisclosure(companyId, tag) {
    if (!confirm("Delete this saved Report Format from the Company Profile? Future consolidation runs will no longer pre-attach it.")) return;
    try {
        const res = await fetch(`/api/companies/${encodeURIComponent(companyId)}/disclosures/${encodeURIComponent(tag)}`, { method: "DELETE" });
        if (!res.ok) throw new Error("Failed to delete report format.");
        openCompanyDisclosuresDrawer(companyId);
        if (typeof fetchCompanies === "function") fetchCompanies();
        if (activeStep === 7) {
            await refreshStep7NotesStatusMap();
            const sc = document.getElementById("step-content");
            if (sc) renderStep7(sc);
        }
    } catch (err) {
        alert("Delete failed: " + (err.message || err));
    }
}

function closeCompanyDisclosuresDrawer() {
    const drawer = document.getElementById("company-disclosures-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    if (drawer) drawer.classList.add("translate-x-full");
    if (backdrop) backdrop.classList.add("hidden");
    activeDisclosuresDrawerCompanyId = null;
}


// ============================================================================
// STEP 7: INTERACTIVE CASH FLOW STATEMENT & MULTI-SHEET PICKER MODAL
// ============================================================================

const CFS_DEFAULT_DENOMS = [
    { key: "units", label: "Units" },
    { key: "tens", label: "Tens" },
    { key: "hundreds", label: "Hundreds" },
    { key: "thousand", label: "Thousands" },
    { key: "ten_thousand", label: "Ten Thousands" },
    { key: "lakh", label: "Lakhs" },
    { key: "million", label: "Millions" },
    { key: "crore", label: "Crores" },
    { key: "ten_crores", label: "Ten Crores" },
];

let cfsWorkspace = {
    contextMode: "RUN", // "RUN" | "COMPANY_PROFILE"
    companyId: null,
    containerId: "step7-cfs-container",
    saveBadgeId: "cfs-autosave-indicator",
    isFormatPreview: false,
    state: null,        // CashFlowStatementState from backend
    bsItems: [],
    plItems: [],
    priorBsItems: [],
    priorPlItems: [],
    baselineRuns: [],
    includeNonSealedBaselines: false,
    workbooks: [],      // summary list
    workbookCache: {},  // workbook_id -> full NonTBWorkbook
    noteGridCache: {},  // tag -> note payload
    runDenomination: "units",
    isFinalized: false,
    hasCompanyTemplate: false,
    companyTemplateUpdatedAt: null,
    saveTimer: null,
    saving: false,
    saveSeq: 0,
    dragPayload: null,  // { itemId, isParent }
};

let cfsPickerState = {
    targetKind: "ITEM", // "ITEM" | "OPENING"
    itemId: null,
    mode: "NON_TB",     // "NON_TB" | "SCHEDULE"
    workbookId: null,
    activeSheet: null,
    baseSheet: null,
    scheduleTag: null,
    formula: "",
    sourceDenomination: "units",
    aiSuggestion: null,
    evalValid: false,
    evalTimer: null,
    lastClickInsertedSingleRef: false,
};

function _cfsDenomChoices() {
    if (appStatus && Array.isArray(appStatus.denomination_choices) && appStatus.denomination_choices.length) {
        return appStatus.denomination_choices;
    }
    return CFS_DEFAULT_DENOMS;
}

function _cfsSetSaveBadge(status) {
    const el = document.getElementById(cfsWorkspace.saveBadgeId || "cfs-autosave-indicator");
    if (!el) return;
    const isModalBadge = el.id === "company-stmt-cfs-save-badge";
    if (status === "saving") {
        el.className = isModalBadge
            ? "inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-md bg-white/15 text-white text-[11px] font-medium border border-white/20"
            : "inline-flex items-center space-x-1.5 px-2 py-0.5 rounded bg-blue-50 text-kpmg-blue text-[11px] font-medium border border-blue-200";
        el.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-kpmg-electric animate-pulse"></span><span>Saving...</span>`;
    } else if (status === "error") {
        el.className = isModalBadge
            ? "inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-md bg-rose-500/25 text-white text-[11px] font-medium border border-rose-300/40"
            : "inline-flex items-center space-x-1.5 px-2 py-0.5 rounded bg-rose-50 text-rose-700 text-[11px] font-medium border border-rose-200";
        el.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-rose-500"></span><span>Save Failed</span>`;
    } else {
        el.classList.add("hidden");
    }
}

function _cfsGenId() {
    return "cf_" + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
}

function _cfsSortedNotesList() {
    const map = (cfsWorkspace.contextMode === "COMPANY_PROFILE" && typeof companyStmtFormatsState !== "undefined" && companyStmtFormatsState.data && companyStmtFormatsState.data.notes_status)
        ? companyStmtFormatsState.data.notes_status
        : (step7NotesStatusMap || {});
    const list = Object.values(map || {});
    const rank = { FILLED: 0, TEMPLATE_ATTACHED: 1, UNCONFIGURED: 2 };
    return list.slice().sort((a, b) => {
        const ra = rank[a.status] ?? 2;
        const rb = rank[b.status] ?? 2;
        if (ra !== rb) return ra - rb;
        return (parseInt(a.note_number, 10) || 999) - (parseInt(b.note_number, 10) || 999);
    });
}

function _syncCfsTemplateToolbar() {
    const reloadBtn = document.getElementById("btn-cfs-reload-template");
    const saveBtn = document.getElementById("btn-cfs-save-template");
    const saveLbl = document.getElementById("lbl-cfs-save-template");
    const savedDot = document.getElementById("cfs-template-saved-dot");
    const hasItems = Boolean(cfsWorkspace.state && Array.isArray(cfsWorkspace.state.items) && cfsWorkspace.state.items.length > 0);
    if (savedDot) {
        savedDot.classList.toggle("hidden", !cfsWorkspace.hasCompanyTemplate);
    }
    if (reloadBtn) {
        if (cfsWorkspace.hasCompanyTemplate && !cfsWorkspace.isFinalized) {
            reloadBtn.classList.remove("hidden");
        } else {
            reloadBtn.classList.add("hidden");
        }
    }
    if (saveBtn) {
        saveBtn.disabled = !hasItems;
    }
    if (saveLbl) {
        saveLbl.textContent = cfsWorkspace.hasCompanyTemplate ? "Update Company Format" : "Save Company Format";
    }
}

async function saveCfsAsCompanyTemplate() {
    closeCfsCompanyFormatPopover();
    if (!cfsWorkspace.state || !cfsWorkspace.state.items || cfsWorkspace.state.items.length === 0) {
        showToast("Empty Format", "Add at least one Cash Flow line item before saving as Company Format.", "info");
        return;
    }
    const msg = cfsWorkspace.hasCompanyTemplate
        ? "Update the saved Company Profile Cash Flow format? Future runs will inherit this layout. Past and existing runs remain unchanged."
        : "Save this Cash Flow layout to the Company Profile for all future runs?";
    if (cfsWorkspace.hasCompanyTemplate && !confirm(msg)) return;
    try {
        const res = await fetch("/api/step7/cash-flow/template/save", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Failed to save company format.");
        cfsWorkspace.hasCompanyTemplate = true;
        cfsWorkspace.companyTemplateUpdatedAt = data.updated_at;
        _syncCfsTemplateToolbar();
        showToast("Company Format Updated", `Saved ${data.item_count} line(s) to Company Profile for future runs.`, "success");
    } catch (err) {
        showToast("Save Failed", err.message || String(err), "error");
    }
}

async function reloadCfsFromCompanyTemplate() {
    closeCfsCompanyFormatPopover();
    if (cfsWorkspace.isFinalized) return;
    if (!confirm("Replace this run's Cash Flow layout with the saved Company Profile format? Numbers will populate strictly from this run.")) {
        return;
    }
    try {
        const res = await fetch("/api/step7/cash-flow/template/reload", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Failed to reload company format.");
        cashFlowData = data;
        cfsWorkspace.state = data.cash_flow;
        cfsWorkspace.hasCompanyTemplate = Boolean(data.has_company_template);
        cfsWorkspace.companyTemplateUpdatedAt = data.company_template_updated_at || null;
        _syncCfsTemplateToolbar();
        _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
        showToast("Format Reloaded", "Loaded Company Profile Cash Flow format with this run's figures.", "info");
    } catch (err) {
        showToast("Reload Failed", err.message || String(err), "error");
    }
}

async function renderStep7CashFlow(containerEl) {
    if (!containerEl) return;
    try {
        const [cfRes] = await Promise.all([
            fetch("/api/step7/cash-flow"),
            refreshStep7NotesStatusMap(),
        ]);
        const data = await cfRes.json();
        if (!data || !data.success) {
            containerEl.innerHTML = `<div class="p-8 text-center text-xs text-slate-500 bg-white border border-kpmg-border rounded-lg">${escapeHtml(data?.message || "Cash Flow Statement unavailable.")}</div>`;
            return;
        }
        const hasActiveRun = Boolean(appStatus && appStatus.active_run_id);
        const activeCompId = (appStatus && appStatus.active_company_id) || null;
        cashFlowData = data;
        cfsWorkspace.contextMode = (!hasActiveRun && data.is_format_preview && activeCompId) ? "COMPANY_PROFILE" : "RUN";
        cfsWorkspace.companyId = activeCompId;
        cfsWorkspace.containerId = containerEl.id || "step7-cfs-container";
        cfsWorkspace.saveBadgeId = "cfs-autosave-indicator";
        cfsWorkspace.isFormatPreview = Boolean(data.is_format_preview);
        cfsWorkspace.state = data.cash_flow;
        cfsWorkspace.bsItems = data.bs_items || [];
        cfsWorkspace.plItems = data.pl_items || [];
        cfsWorkspace.priorBsItems = data.prior_bs_items || [];
        cfsWorkspace.priorPlItems = data.prior_pl_items || [];
        cfsWorkspace.baselineRuns = data.baseline_runs || [];
        cfsWorkspace.workbooks = data.workbooks || [];
        cfsWorkspace.runDenomination = data.run_denomination || activeDenomination || "units";
        cfsWorkspace.isFinalized = Boolean(data.is_finalized || data.is_audit_locked || isRunFinalized());
        cfsWorkspace.hasCompanyTemplate = Boolean(data.has_company_template);
        cfsWorkspace.companyTemplateUpdatedAt = data.company_template_updated_at || null;

        _syncCfsTemplateToolbar();
        _paintStep7CashFlowTable(containerEl);
        if (data.auto_hydrated_now) {
            showToast("Company Format Loaded", "Applied your company's Cash Flow layout with this run's figures.", "info");
        }
    } catch (err) {
        console.error("Failed to load Cash Flow Statement:", err);
        containerEl.innerHTML = `<div class="p-8 text-center text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg">Unable to load Cash Flow Statement: ${escapeHtml(String(err))}</div>`;
    }
}

function _scheduleCfsSave(immediate = false, reRender = true) {
    if (cfsWorkspace.isFinalized || !cfsWorkspace.state) return;
    cfsWorkspace.saveSeq = (cfsWorkspace.saveSeq || 0) + 1;
    const seq = cfsWorkspace.saveSeq;
    _cfsSetSaveBadge("saving");
    if (cfsWorkspace.saveTimer) clearTimeout(cfsWorkspace.saveTimer);
    cfsWorkspace.saveTimer = setTimeout(() => _persistCfsState(seq, reRender), immediate ? 10 : 300);
}

async function _persistCfsState(seq, reRender = true) {
    if (!cfsWorkspace.state || cfsWorkspace.isFinalized) return;
    cfsWorkspace.saving = true;
    const isCompanyProfileMode = cfsWorkspace.contextMode === "COMPANY_PROFILE" && Boolean(cfsWorkspace.companyId);
    const endpoint = isCompanyProfileMode
        ? `/api/companies/${encodeURIComponent(cfsWorkspace.companyId)}/statement-formats/cash-flow`
        : "/api/step7/cash-flow";
    try {
        const res = await fetch(endpoint, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                items: cfsWorkspace.state.items || [],
                opening_cash: cfsWorkspace.state.opening_cash || {},
                prior_run_id: cfsWorkspace.state.prior_run_id || null,
            }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.detail || "Save failed");
        }
        // If user typed or edited again while this request was in-flight, do not clobber local state
        if (seq !== undefined && seq !== cfsWorkspace.saveSeq) {
            return;
        }
        cfsWorkspace.state = data.cash_flow;
        if (isCompanyProfileMode) {
            if (typeof companyStmtFormatsState !== "undefined") {
                companyStmtFormatsState.data = data;
            }
            cfsWorkspace.hasCompanyTemplate = Boolean(data.has_cash_flow_template);
            cfsWorkspace.companyTemplateUpdatedAt = data.cash_flow_updated_at || null;
        } else {
            cashFlowData = data;
            cfsWorkspace.bsItems = data.bs_items || cfsWorkspace.bsItems;
            cfsWorkspace.plItems = data.pl_items || cfsWorkspace.plItems;
            cfsWorkspace.priorBsItems = data.prior_bs_items || [];
            cfsWorkspace.priorPlItems = data.prior_pl_items || [];
            cfsWorkspace.baselineRuns = data.baseline_runs || cfsWorkspace.baselineRuns || [];
            cfsWorkspace.workbooks = data.workbooks || cfsWorkspace.workbooks;
            if (data.has_company_template !== undefined) {
                cfsWorkspace.hasCompanyTemplate = Boolean(data.has_company_template);
                cfsWorkspace.companyTemplateUpdatedAt = data.company_template_updated_at || null;
            }
        }
        _syncCfsTemplateToolbar();
        _cfsSetSaveBadge("saved");
        if (data.auto_saved_company_template) {
            showToast("Company Format Saved", "Cash Flow layout saved to Company Profile for future runs.", "success");
        }
        const activeId = document.activeElement ? document.activeElement.id : "";
        const isTypingText = activeId.startsWith("cfs-title-") || activeId.startsWith("cfs-rem-") || activeId.startsWith("cfs-sheet-") || activeId.startsWith("cfs-cell-");
        if (!reRender || isTypingText) {
            return;
        }
        const containerId = cfsWorkspace.containerId || "step7-cfs-container";
        const container = document.getElementById(containerId);
        const tabReady = containerId === "company-stmt-cfs-container"
            ? (typeof companyStmtFormatsState !== "undefined" && companyStmtFormatsState.activeTab === "CFS")
            : currentStatementTab === "CFS";
        if (container && tabReady) {
            const selStart = document.activeElement && typeof document.activeElement.selectionStart === "number" ? document.activeElement.selectionStart : null;
            _paintStep7CashFlowTable(container);
            if (activeId) {
                const restored = document.getElementById(activeId);
                if (restored && typeof restored.focus === "function") {
                    try { restored.focus({ preventScroll: true }); } catch (_) { restored.focus(); }
                    if (selStart !== null && typeof restored.setSelectionRange === "function") {
                        try { restored.setSelectionRange(selStart, selStart); } catch (_) {}
                    }
                }
            }
        }
    } catch (err) {
        console.error("Failed saving Cash Flow:", err);
        _cfsSetSaveBadge("error");
    } finally {
        cfsWorkspace.saving = false;
    }
}

function _cfsSvgGrip() {
    return `<svg class="w-3.5 h-3.5" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="5.5" cy="3.5" r="1.15"/><circle cx="10.5" cy="3.5" r="1.15"/><circle cx="5.5" cy="8" r="1.15"/><circle cx="10.5" cy="8" r="1.15"/><circle cx="5.5" cy="12.5" r="1.15"/><circle cx="10.5" cy="12.5" r="1.15"/></svg>`;
}

function _cfsSvgPlus() {
    return `<svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4" d="M12 5v14m-7-7h14"/></svg>`;
}

function _cfsSvgClose() {
    return `<svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M6 18L18 6M6 6l12 12"/></svg>`;
}

function _cfsSvgGridIcon() {
    return `<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M3 14h18m-9-4v8m-7 0h14a2 2 0 002-2V8a2 2 0 00-2-2H5a2 2 0 00-2 2v8a2 2 0 002 2z"/></svg>`;
}

function _cfsBuildMappingControlsHtml(obj, targetKind, isLocked) {
    const idKey = targetKind === "OPENING" ? "OPENING" : obj.id;
    const stype = obj.source_type || "BS";
    const disAttr = isLocked ? "disabled" : "";
    const denomChoices = _cfsDenomChoices();
    const notesSorted = _cfsSortedNotesList();
    const isTemplatePreview = Boolean(cfsWorkspace.isFormatPreview || cfsWorkspace.contextMode === "COMPANY_PROFILE");

    const _renderPeriodModeSelect = () => {
        const pm = obj.period_comparison || "CURRENT";
        return `
            <select id="cfs-pmode-${escapeHtml(idKey)}" ${disAttr} title="Period Comparison Rule"
                onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'period_comparison', this.value)"
                class="h-7 px-1.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-kpmg-navy w-[112px] shrink-0 focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                <option value="CURRENT" ${pm === "CURRENT" ? "selected" : ""}>Current Run</option>
                <option value="CURRENT_MINUS_PRIOR" ${pm === "CURRENT_MINUS_PRIOR" ? "selected" : ""}>Cur &minus; Prior</option>
                <option value="PRIOR_MINUS_CURRENT" ${pm === "PRIOR_MINUS_CURRENT" ? "selected" : ""}>Prior &minus; Cur</option>
                <option value="PRIOR_ONLY" ${pm === "PRIOR_ONLY" ? "selected" : ""}>Prior Only</option>
            </select>
        `;
    };

    if (stype === "BS") {
        const opts = (cfsWorkspace.bsItems || []).map(b =>
            `<option value="${escapeHtml(b.tag)}" ${obj.statement_tag === b.tag ? "selected" : ""}>${escapeHtml(b.title)}${isTemplatePreview ? (b.is_total ? " [Total]" : "") : ` (${formatNum(b.value)})`}</option>`
        ).join("");
        return `
            <div class="flex items-center gap-1.5 w-full">
                <select id="cfs-stmt-${escapeHtml(idKey)}" ${disAttr} onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'statement_tag', this.value)"
                    class="flex-1 min-w-0 h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    <option value="">-- Select Balance Sheet Line --</option>
                    ${opts}
                </select>
                ${_renderPeriodModeSelect()}
            </div>
        `;
    }

    if (stype === "PL") {
        const opts = (cfsWorkspace.plItems || []).map(p =>
            `<option value="${escapeHtml(p.tag)}" ${obj.statement_tag === p.tag ? "selected" : ""}>${escapeHtml(p.title)}${isTemplatePreview ? (p.is_total ? " [Total]" : "") : ` (${formatNum(p.value)})`}</option>`
        ).join("");
        return `
            <div class="flex items-center gap-1.5 w-full">
                <select id="cfs-stmt-${escapeHtml(idKey)}" ${disAttr} onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'statement_tag', this.value)"
                    class="flex-1 min-w-0 h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    <option value="">-- Select P&amp;L Line --</option>
                    ${opts}
                </select>
                ${_renderPeriodModeSelect()}
            </div>
        `;
    }

    if (stype === "PERIOD_FORMULA") {
        const pf = (obj.period_formula || "").trim();
        const chip = pf
            ? `<span class="flex-1 min-w-0 px-2 py-1 rounded bg-blue-50/70 border border-blue-200 font-mono text-[10px] text-kpmg-navy truncate" title="${escapeHtml(pf)}">${escapeHtml(pf)}</span>`
            : `<span class="flex-1 min-w-0 text-[11px] text-slate-400 italic truncate">No cross-period formula built yet</span>`;
        return `
            <div class="flex items-center gap-1.5 w-full">
                ${chip}
                <button type="button" ${disAttr} onclick="openCfsPeriodFormulaModal('${targetKind}', '${escapeHtml(idKey)}')"
                    class="h-7 px-2.5 rounded border border-slate-300 bg-white hover:bg-blue-50 hover:border-kpmg-blue text-kpmg-blue text-[11px] font-semibold inline-flex items-center space-x-1 transition cursor-pointer shrink-0 btn-tactile disabled:opacity-50">
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 7h6m0 10v-3m-3 3h.01M9 17h.01M9 14h.01M12 14h.01M15 11h.01M12 11h.01M9 11h.01M7 21h10a2 2 0 002-2V5a2 2 0 00-2-2H7a2 2 0 00-2 2v14a2 2 0 002 2z"/></svg>
                    <span>${pf ? "Edit Formula" : "Build Formula"}</span>
                </button>
            </div>
        `;
    }

    if (stype === "PRIOR_CLOSING_CASH") {
        const pName = cfsWorkspace.state?.prior_run_period || cfsWorkspace.state?.prior_run_name;
        return `<span class="text-[11px] text-[#0D9488] font-medium">${pName ? `Auto-linked to Closing Cash of ${escapeHtml(pName)}` : "Select a Prior Baseline Run above to pull Closing Cash"}</span>`;
    }

    if (stype === "NON_TB") {
        const wb = (cfsWorkspace.workbooks || []).find(w => w.workbook_id === obj.non_tb_workbook_id);
        if (!wb) {
            if (cfsWorkspace.contextMode === "COMPANY_PROFILE") {
                const activeDen = obj.source_denomination || cfsWorkspace.runDenomination || "units";
                const denomOpts = denomChoices.map(d =>
                    `<option value="${escapeHtml(d.key)}" ${activeDen === d.key ? "selected" : ""}>${escapeHtml(d.short_label || d.label)}</option>`
                ).join("");
                return `
                    <div class="flex items-center gap-1.5 w-full">
                        <input id="cfs-sheet-${escapeHtml(idKey)}" type="text" ${disAttr}
                            value="${escapeHtml(obj.non_tb_sheet || '')}"
                            placeholder="Sheet hint..."
                            title="Expected worksheet name in run Non-TB Excel"
                            oninput="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'non_tb_sheet', this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-kpmg-navy w-[110px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                        <input id="cfs-cell-${escapeHtml(idKey)}" type="text" ${disAttr}
                            value="${escapeHtml(obj.cell_formula || '')}"
                            placeholder="Cell / =B12"
                            title="Expected cell coordinate or formula"
                            oninput="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'cell_formula', this.value)"
                            class="h-7 px-2 rounded border border-slate-300 bg-white font-mono text-[11px] text-slate-900 w-[108px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                        <select id="cfs-wb-denom-${escapeHtml(idKey)}" ${disAttr} title="Source Scale / Denomination" onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'source_denomination', this.value)"
                            class="h-7 px-1.5 rounded border border-slate-300 bg-white text-[11px] text-slate-700 w-[86px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                            ${denomOpts}
                        </select>
                    </div>
                `;
            }
            const hintParts = [obj.non_tb_sheet, obj.cell_formula].filter(Boolean);
            const hintBadge = hintParts.length > 0
                ? `<span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 border border-slate-200 truncate max-w-[140px]" title="Expected template link: ${escapeHtml(hintParts.join(' • '))}">Expects: ${escapeHtml(hintParts.join(" • "))}</span>`
                : "";
            return `
                <div class="flex items-center gap-1.5 flex-wrap">
                    <button type="button" ${disAttr} onclick="openCfsGridPicker('${targetKind}', '${escapeHtml(idKey)}', 'NON_TB')"
                        class="h-7 px-3 rounded border border-dashed border-slate-300 hover:border-kpmg-blue bg-white hover:bg-blue-50/40 text-kpmg-blue text-[11px] font-semibold inline-flex items-center space-x-1.5 transition cursor-pointer btn-tactile disabled:opacity-50">
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                        <span>Upload Excel / Pick Cells</span>
                    </button>
                    ${hintBadge}
                </div>
            `;
        }
        const sheetOpts = (wb.sheet_names || []).map(sn =>
            `<option value="${escapeHtml(sn)}" ${(obj.non_tb_sheet || wb.sheet_names[0]) === sn ? "selected" : ""}>${escapeHtml(sn)}</option>`
        ).join("");
        const activeDen = obj.source_denomination || cfsWorkspace.runDenomination || "units";
        const denomOpts = denomChoices.map(d =>
            `<option value="${escapeHtml(d.key)}" ${activeDen === d.key ? "selected" : ""}>${escapeHtml(d.short_label || d.label)}</option>`
        ).join("");
        return `
            <div class="flex items-center gap-1.5 w-full">
                <select id="cfs-wb-sheet-${escapeHtml(idKey)}" ${disAttr} title="Worksheet" onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'non_tb_sheet', this.value)"
                    class="h-7 px-1.5 rounded border border-slate-300 bg-white text-[11px] text-kpmg-navy max-w-[110px] truncate focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    ${sheetOpts}
                </select>
                <input id="cfs-cell-${escapeHtml(idKey)}" type="text" ${disAttr}
                    value="${escapeHtml(obj.cell_formula || '')}"
                    placeholder="Cell / =A1-B2"
                    title="Cell coordinate or arithmetic formula (e.g. B12 or ='Sheet1'!A1-'Sheet2'!B2)"
                    oninput="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'cell_formula', this.value)"
                    class="h-7 px-2 rounded border border-slate-300 bg-white font-mono text-[11px] text-slate-900 w-[108px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                <select id="cfs-wb-denom-${escapeHtml(idKey)}" ${disAttr} title="Source Scale / Denomination" onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'source_denomination', this.value)"
                    class="h-7 px-1.5 rounded border border-slate-300 bg-white text-[11px] text-slate-700 w-[86px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    ${denomOpts}
                </select>
                <button type="button" ${disAttr} onclick="openCfsGridPicker('${targetKind}', '${escapeHtml(idKey)}', 'NON_TB')"
                    title="Open Multi-Sheet Excel Picker (${escapeHtml(wb.filename)})"
                    class="h-7 px-2 rounded border border-slate-300 bg-white hover:bg-blue-50 hover:border-kpmg-blue text-kpmg-blue text-[11px] font-semibold inline-flex items-center space-x-1 transition cursor-pointer shrink-0 btn-tactile disabled:opacity-50">
                    ${_cfsSvgGridIcon()}
                    <span>Grid</span>
                </button>
            </div>
        `;
    }

    if (stype === "SCHEDULE") {
        const noteOpts = notesSorted.map(n => {
            const tagLbl = n.status === "FILLED" ? "Filled" : (n.status === "TEMPLATE_ATTACHED" ? "Template" : "Empty");
            return `<option value="${escapeHtml(n.line_item_tag)}" ${obj.schedule_tag === n.line_item_tag ? "selected" : ""}>Note ${escapeHtml(n.note_number)} — ${escapeHtml(n.line_item_title)} [${tagLbl}]</option>`;
        }).join("");
        if (cfsWorkspace.contextMode === "COMPANY_PROFILE") {
            return `
                <div class="flex items-center gap-1.5 w-full">
                    <select id="cfs-sched-${escapeHtml(idKey)}" ${disAttr} onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'schedule_tag', this.value)"
                        class="flex-1 min-w-0 h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                        <option value="">-- Select Step 7 Schedule Note --</option>
                        ${noteOpts}
                    </select>
                    <input id="cfs-cell-${escapeHtml(idKey)}" type="text" ${disAttr}
                        value="${escapeHtml(obj.cell_formula || '')}"
                        placeholder="Cell / =D15"
                        title="Target schedule cell or formula"
                        oninput="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'cell_formula', this.value)"
                        class="h-7 px-2 rounded border border-slate-300 bg-white font-mono text-[11px] text-slate-900 w-[96px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                </div>
            `;
        }
        const formulaChip = obj.cell_formula ? `<span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 border border-slate-200 truncate max-w-[90px]" title="${escapeHtml(obj.cell_formula)}">${escapeHtml(obj.cell_formula)}</span>` : "";
        return `
            <div class="flex items-center gap-1.5 w-full">
                <select id="cfs-sched-${escapeHtml(idKey)}" ${disAttr} onchange="onCfsMappingFieldChange('${targetKind}', '${escapeHtml(idKey)}', 'schedule_tag', this.value)"
                    class="flex-1 min-w-0 h-7 px-2 rounded border border-slate-300 bg-white text-[11px] text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    <option value="">-- Select Step 7 Schedule Note --</option>
                    ${noteOpts}
                </select>
                ${formulaChip}
                <button type="button" ${disAttr} onclick="openCfsGridPicker('${targetKind}', '${escapeHtml(idKey)}', 'SCHEDULE')"
                    title="Open Schedule Grid &amp; Arithmetic Picker"
                    class="h-7 px-2.5 rounded border border-slate-300 bg-white hover:bg-blue-50 hover:border-kpmg-blue text-kpmg-blue text-[11px] font-semibold inline-flex items-center space-x-1 transition cursor-pointer shrink-0 btn-tactile disabled:opacity-50">
                    ${_cfsSvgGridIcon()}
                    <span>Pick Cells</span>
                </button>
            </div>
        `;
    }

    // MANUAL (available on Opening Cash)
    return `<span class="text-[11px] text-slate-500 italic">Direct numeric input in ${escapeHtml(activeDenominationLabel || "active scale")}</span>`;
}

function _buildCfsPriorBaselineBarHtml() {
    if (cfsWorkspace.contextMode === "COMPANY_PROFILE") {
        return "";
    }
    const cfs = cfsWorkspace.state || {};
    const selPriorId = cfs.prior_run_id || "";
    const allRuns = cfsWorkspace.baselineRuns || [];
    const showAll = Boolean(cfsWorkspace.includeNonSealedBaselines);
    const filteredRuns = allRuns.filter(r => r.is_audit_locked || showAll || r.run_id === selPriorId);
    const disAttr = cfsWorkspace.isFinalized ? "disabled" : "";

    const optsHtml = filteredRuns.map(r => {
        const tag = r.is_audit_locked ? "[Audit Sealed]" : (r.is_finalized ? "[Finalized]" : "[Completed]");
        const lbl = `${tag} ${r.run_name || r.run_id} (${r.run_date ? formatDateOnly(r.run_date) : ""})`;
        return `<option value="${escapeHtml(r.run_id)}" ${selPriorId === r.run_id ? "selected" : ""}>${escapeHtml(lbl)}</option>`;
    }).join("");

    const errBanner = (cashFlowData && cashFlowData.prior_run_error)
        ? `<span class="text-[11px] text-rose-700 font-medium">${escapeHtml(cashFlowData.prior_run_error)}</span>`
        : "";

    return `
        <div class="mb-2.5 px-3.5 py-2 rounded-lg bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div class="flex flex-wrap items-center gap-2.5">
                <label for="cfs-prior-baseline-select" class="text-[11px] font-bold text-kpmg-navy uppercase tracking-wide whitespace-nowrap">Prior Baseline Run:</label>
                <select id="cfs-prior-baseline-select" ${disAttr} onchange="_onCfsPriorBaselineChange(this.value)"
                    class="h-7 px-2.5 rounded border border-slate-300 bg-white text-[11px] font-semibold text-kpmg-navy min-w-[260px] max-w-[420px] focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                    <option value="">-- None (Current Period Only) --</option>
                    ${optsHtml}
                </select>
                <label class="inline-flex items-center space-x-1.5 text-[11px] text-slate-600 cursor-pointer select-none">
                    <input type="checkbox" ${showAll ? "checked" : ""} onchange="_onCfsBaselineScopeToggle(this.checked)"
                        class="rounded border-slate-300 text-kpmg-blue focus:ring-kpmg-blue cursor-pointer">
                    <span>Include non-sealed runs</span>
                </label>
            </div>
            ${errBanner}
        </div>
    `;
}

function _paintStep7CashFlowTable(containerEl, paintOpts = {}) {
    if (!containerEl) return;
    const preserveScroll = paintOpts.preserveScroll !== false;
    const savedWinX = window.scrollX || 0;
    const savedWinY = window.scrollY || 0;
    const prevInnerWrap = containerEl.querySelector(".cfs-scroll-wrap");
    const savedInnerTop = prevInnerWrap ? prevInnerWrap.scrollTop : 0;
    const savedInnerLeft = prevInnerWrap ? prevInnerWrap.scrollLeft : 0;
    const savedAncestors = [];
    if (preserveScroll) {
        let p = containerEl.parentElement;
        while (p && p !== document.body && p !== document.documentElement) {
            if (p.scrollTop > 0 || p.scrollLeft > 0 || p.scrollHeight > p.clientHeight) {
                savedAncestors.push({ el: p, top: p.scrollTop, left: p.scrollLeft });
            }
            p = p.parentElement;
        }
        const prevH = containerEl.offsetHeight;
        if (prevH > 0) containerEl.style.minHeight = `${prevH}px`;
    }
    const prevActive = document.activeElement;
    const prevActiveId = (prevActive && containerEl.contains(prevActive) && prevActive.id) ? prevActive.id : "";
    const prevSelStart = (prevActive && typeof prevActive.selectionStart === "number") ? prevActive.selectionStart : null;

    const cfs = cfsWorkspace.state || { items: [], opening_cash: {}, section_totals: {}, net_cash_flow: 0, closing_cash: 0, bs_cash_balance: 0, cash_variance: 0 };
    const isLocked = cfsWorkspace.isFinalized;
    const isBlankPreview = Boolean(cfsWorkspace.isFormatPreview || cfsWorkspace.contextMode === "COMPANY_PROFILE");
    const disAttr = isLocked ? "disabled" : "";
    const items = cfs.items || [];
    const showPeriodCols = cfsWorkspace.contextMode !== "COMPANY_PROFILE" && Boolean(cfs.has_period_comparison || cfs.prior_run_id);
    const totalColCount = showPeriodCols ? 7 : 5;
    const priorLblShort = cfs.prior_run_period || "Prior";
    const curLblShort = (appStatus && appStatus.current_period) || "Current";

    const sections = [
        { id: "CFO", title: "I. Cash Flow from Operating Activities", subtotalLabel: "Net Cash Flow from Operating Activities (A)" },
        { id: "CFI", title: "II. Cash Flow from Investing Activities", subtotalLabel: "Net Cash Flow from Investing Activities (B)" },
        { id: "CFF", title: "III. Cash Flow from Financing Activities", subtotalLabel: "Net Cash Flow from Financing Activities (C)" },
    ];

    const childrenMap = {};
    const parentsBySec = { CFO: [], CFI: [], CFF: [], OPENING: [] };
    items.forEach(it => {
        if (it.parent_id) {
            if (!childrenMap[it.parent_id]) childrenMap[it.parent_id] = [];
            childrenMap[it.parent_id].push(it);
        } else if (parentsBySec[it.section]) {
            parentsBySec[it.section].push(it);
        }
    });

    const renderSourceSelect = (obj, targetKind, hasChildren) => {
        if (hasChildren) {
            const cnt = (childrenMap[obj.id] || []).length;
            return `<span class="inline-flex items-center px-2 py-0.5 rounded bg-blue-50 text-kpmg-blue border border-blue-200 text-[10px] font-semibold">Sum of ${cnt} child${cnt === 1 ? "" : "ren"}</span>`;
        }
        const idKey = targetKind === "OPENING" ? "OPENING" : obj.id;
        const st = obj.source_type || "BS";
        const allowOpeningOpts = targetKind === "OPENING" || (obj && obj.section === "OPENING");
        const openingOpts = allowOpeningOpts
            ? `<option value="PRIOR_CLOSING_CASH" ${st === "PRIOR_CLOSING_CASH" ? "selected" : ""}>Prior Closing Cash</option>
               <option value="MANUAL" ${st === "MANUAL" ? "selected" : ""}>Manual Input</option>`
            : "";
        return `
            <select id="cfs-src-${escapeHtml(idKey)}" ${disAttr} onchange="onCfsSourceTypeChange('${targetKind}', '${escapeHtml(idKey)}', this.value)"
                class="w-full h-7 px-2 rounded border border-slate-300 bg-white text-[11px] font-semibold text-kpmg-navy focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                <option value="BS" ${st === "BS" ? "selected" : ""}>Balance Sheet</option>
                <option value="PL" ${st === "PL" ? "selected" : ""}>Profit &amp; Loss</option>
                <option value="PERIOD_FORMULA" ${st === "PERIOD_FORMULA" ? "selected" : ""}>Period Formula</option>
                <option value="NON_TB" ${st === "NON_TB" ? "selected" : ""}>Non-TB</option>
                <option value="SCHEDULE" ${st === "SCHEDULE" ? "selected" : ""}>Schedule</option>
                ${openingOpts}
            </select>
        `;
    };

    const renderPriorCurrentCells = (obj, hasChildren) => {
        if (!showPeriodCols) return "";
        if (isBlankPreview) {
            return `<td class="num-cell py-2 px-3 font-mono text-xs text-slate-400">&mdash;</td>
                    <td class="num-cell py-2 px-3 font-mono text-xs text-slate-400">&mdash;</td>`;
        }
        const pAmt = obj.prior_amount !== null && obj.prior_amount !== undefined ? formatNum(Number(obj.prior_amount)) : "&mdash;";
        const cAmt = obj.current_amount !== null && obj.current_amount !== undefined ? formatNum(Number(obj.current_amount)) : "&mdash;";
        const weightCls = hasChildren ? "font-semibold text-slate-700" : "text-slate-600";
        return `
            <td class="num-cell py-2 px-3 font-mono text-xs ${weightCls} border-l border-slate-100">${pAmt}</td>
            <td class="num-cell py-2 px-3 font-mono text-xs ${weightCls} border-l border-slate-100">${cAmt}</td>
        `;
    };

    const renderAmountCell = (obj, targetKind, hasChildren) => {
        const refPairHtml = renderPriorCurrentCells(obj, hasChildren);
        const isManualLeaf = !hasChildren && ((targetKind === "OPENING" && (obj.source_type || "MANUAL") === "MANUAL") || (obj && obj.section === "OPENING" && obj.source_type === "MANUAL"));
        if (isManualLeaf) {
            if (isBlankPreview) {
                return refPairHtml + `
                    <td class="num-cell py-2 px-3 font-mono text-xs text-slate-400" title="Opening balance populates during consolidation runs">&mdash;</td>
                `;
            }
            const idKey = targetKind === "OPENING" ? "OPENING" : obj.id;
            const inputId = targetKind === "OPENING" ? "cfs-opening-manual-input" : `cfs-manual-${escapeHtml(idKey)}`;
            const rawVal = obj.manual_amount != null ? obj.manual_amount : 0;
            return refPairHtml + `
                <td class="num-cell py-1.5 px-3">
                    <input id="${inputId}" type="number" step="any" ${disAttr}
                        value="${rawVal}"
                        oninput="onCfsManualInput('${targetKind}', '${escapeHtml(idKey)}', this.value)"
                        class="num-cell w-full h-7 px-2 rounded border border-slate-300 bg-white font-mono text-xs font-semibold text-kpmg-navy text-right focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                </td>
            `;
        }
        if (isBlankPreview) {
            return refPairHtml + `
                <td class="num-cell py-2 px-3 font-mono text-xs text-slate-400" title="Populates dynamically from run consolidated statements">&mdash;</td>
            `;
        }
        const amt = Number(obj.resolved_amount || 0);
        const errHtml = obj.resolution_error
            ? `<div class="text-[10px] text-rose-600 font-sans truncate max-w-[140px]" title="${escapeHtml(obj.resolution_error)}">${escapeHtml(obj.resolution_error)}</div>`
            : "";
        const valColor = amt < 0 ? "text-rose-700" : (hasChildren ? "text-kpmg-navy font-bold" : "text-slate-900 font-semibold");
        return refPairHtml + `
            <td class="num-cell py-2 px-3 font-mono text-xs ${valColor}">
                <div>${formatNum(amt)}</div>
                ${errHtml}
            </td>
        `;
    };

    const renderRow = (item, isChild) => {
        const kids = !isChild ? (childrenMap[item.id] || []) : [];
        const hasChildren = kids.length > 0;
        const rowCls = isChild ? "cfs-child-row border-b border-slate-200/80" : "cfs-parent-row border-b border-slate-200";
        const errTitle = item.resolution_error ? `title="${escapeHtml(item.resolution_error)}"` : "";

        const actionControls = `
            <div class="flex items-center space-x-1 shrink-0">
                <button type="button" ${disAttr}
                    class="cfs-drag-handle disabled:opacity-40 disabled:cursor-not-allowed"
                    title="${isLocked ? 'Run finalized' : 'Drag to reorder or move across sections (Alt+Up / Alt+Down)'}"
                    aria-label="Reorder ${escapeHtml(item.title || 'line item')}"
                    onpointerdown="cfsArmRowDrag(event, '${escapeHtml(item.id)}')"
                    onkeydown="cfsHandleGripKeydown(event, '${escapeHtml(item.id)}')">
                    ${_cfsSvgGrip()}
                </button>
                <button type="button" ${disAttr} onclick="deleteCfsLineItem('${escapeHtml(item.id)}')"
                    class="w-5 h-5 rounded hover:bg-rose-50 text-slate-400 hover:text-rose-600 inline-flex items-center justify-center transition cursor-pointer disabled:opacity-40"
                    title="Delete line item">
                    ${_cfsSvgClose()}
                </button>
                ${!isChild ? `
                    <button type="button" ${disAttr} onclick="addCfsLineItem('${escapeHtml(item.section)}', '${escapeHtml(item.id)}')"
                        class="w-5 h-5 rounded bg-blue-50 hover:bg-kpmg-blue text-kpmg-blue hover:text-white border border-blue-200 inline-flex items-center justify-center transition cursor-pointer btn-tactile ml-1 disabled:opacity-40"
                        title="Add indented child line under this parent">
                        ${_cfsSvgPlus()}
                    </button>
                ` : ""}
            </div>
        `;

        const titleInput = `
            <input id="cfs-title-${escapeHtml(item.id)}" type="text" ${disAttr}
                value="${escapeHtml(item.title || '')}"
                placeholder="${isChild ? 'Child line item description...' : 'Parent line item description...'}"
                oninput="onCfsTitleInput('${escapeHtml(item.id)}', this.value)"
                class="flex-1 min-w-0 h-7 px-2 rounded border border-transparent hover:border-slate-300 focus:border-kpmg-blue bg-transparent focus:bg-white text-xs ${isChild ? 'text-slate-700 font-medium' : 'text-kpmg-navy font-semibold'} focus:outline-none disabled:opacity-70">
        `;

        const mappingCell = hasChildren
            ? `<span class="text-[11px] text-slate-500 italic">Automatically aggregated from child items</span>`
            : _cfsBuildMappingControlsHtml(item, "ITEM", isLocked);

        return `
            <tr id="cfs-row-${escapeHtml(item.id)}"
                data-cfs-id="${escapeHtml(item.id)}"
                data-cfs-section="${escapeHtml(item.section)}"
                data-cfs-parent="${escapeHtml(item.parent_id || '')}"
                class="${rowCls}"
                ${errTitle}
                ondragstart="cfsOnDragStart(event, '${escapeHtml(item.id)}')"
                ondragend="cfsOnDragEnd(event)"
                ondragover="cfsOnRowDragOver(event, '${escapeHtml(item.id)}')"
                ondragleave="cfsOnRowDragLeave(event)"
                ondrop="cfsOnRowDrop(event, '${escapeHtml(item.id)}')">
                <td class="col-pinned-line-item py-1.5 px-3 bg-inherit" style="position: sticky; left: 0px; width: 265px; min-width: 265px; max-width: 265px; z-index: 20;">
                    <div class="flex items-center gap-1.5 ${isChild ? 'cfs-tree-branch' : ''}">
                        ${actionControls}
                        ${titleInput}
                    </div>
                </td>
                <td class="py-1.5 px-2 w-[148px] min-w-[148px]">
                    ${renderSourceSelect(item, "ITEM", hasChildren)}
                </td>
                <td class="py-1.5 px-2 min-w-[285px]">
                    ${mappingCell}
                </td>
                <td class="py-1.5 px-2 w-[140px] min-w-[140px]">
                    <input id="cfs-rem-${escapeHtml(item.id)}" type="text" ${disAttr}
                        value="${escapeHtml(item.remarks || '')}"
                        placeholder="Remarks..."
                        oninput="onCfsRemarksInput('ITEM', '${escapeHtml(item.id)}', this.value)"
                        class="w-full h-7 px-2 rounded border border-slate-200 bg-white text-[11px] text-slate-700 focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                </td>
                ${renderAmountCell(item, "ITEM", hasChildren)}
            </tr>
        `;
    };

    let bodyHtml = "";
    sections.forEach(sec => {
        const parents = parentsBySec[sec.id] || [];
        const secVal = Number((cfs.section_totals && cfs.section_totals[sec.id]) || 0);

        const pSecVal = Number((cfs.prior_section_totals && cfs.prior_section_totals[sec.id]) || 0);
        const cSecVal = Number((cfs.current_section_totals && cfs.current_section_totals[sec.id]) || 0);
        const subRefCells = showPeriodCols
            ? `<td class="num-cell py-2 px-3 text-xs font-mono text-slate-600">${isBlankPreview ? '&mdash;' : formatNum(pSecVal)}</td>
               <td class="num-cell py-2 px-3 text-xs font-mono text-slate-600">${isBlankPreview ? '&mdash;' : formatNum(cSecVal)}</td>`
            : "";

        bodyHtml += `
            <tr data-cfs-section-header="${sec.id}"
                class="bg-slate-50 border-t border-b border-slate-200"
                ondragover="cfsOnSectionDragOver(event, '${sec.id}')"
                ondragleave="cfsOnSectionDragLeave(event)"
                ondrop="cfsOnSectionDrop(event, '${sec.id}')">
                <td colspan="${totalColCount}" class="py-2 px-3 border-l-4 border-kpmg-blue">
                    <div class="flex items-center justify-between gap-3">
                        <span class="text-xs font-bold uppercase tracking-wider text-kpmg-navy">${escapeHtml(sec.title)}</span>
                        <button type="button" ${disAttr} onclick="addCfsLineItem('${sec.id}', null)"
                            class="h-6 px-2.5 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold inline-flex items-center space-x-1 transition shadow-2xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                            ${_cfsSvgPlus()}
                            <span>Add Line</span>
                        </button>
                    </div>
                </td>
            </tr>
        `;

        if (parents.length === 0) {
            bodyHtml += `
                <tr class="border-b border-slate-100 bg-white"
                    ondragover="cfsOnSectionDragOver(event, '${sec.id}')"
                    ondragleave="cfsOnSectionDragLeave(event)"
                    ondrop="cfsOnSectionDrop(event, '${sec.id}')">
                    <td colspan="${totalColCount}" class="py-3 px-6 text-xs text-slate-400">
                        No cash flow lines in this section yet &mdash; click <strong class="text-kpmg-blue">+ Add Line</strong> above to link Balance Sheet, P&amp;L, Period Formula, Non-TB Excel, or Schedule items (or drag a line here).
                    </td>
                </tr>
            `;
        } else {
            parents.forEach(p => {
                bodyHtml += renderRow(p, false);
                (childrenMap[p.id] || []).forEach(ch => {
                    bodyHtml += renderRow(ch, true);
                });
            });
        }

        bodyHtml += `
            <tr class="bg-slate-100/80 font-bold border-t border-b border-slate-300">
                <td colspan="4" class="py-2 px-3 text-xs text-kpmg-navy">${escapeHtml(sec.subtotalLabel)}</td>
                ${subRefCells}
                <td class="num-cell py-2 px-3 text-xs font-mono ${isBlankPreview ? 'text-slate-400 font-normal' : (secVal < 0 ? 'text-rose-700' : 'text-kpmg-navy')}">${isBlankPreview ? '&mdash;' : formatNum(secVal)}</td>
            </tr>
        `;
    });

    // Bottom 3 Summary Lines
    const netCf = Number(cfs.net_cash_flow || 0);
    const opening = cfs.opening_cash || { source_type: "MANUAL", manual_amount: 0, resolved_amount: 0, remarks: "" };
    const closing = Number(cfs.closing_cash || 0);
    const bsCash = Number(cfs.bs_cash_balance || 0);
    const variance = Number(cfs.cash_variance || 0);
    const isReconciled = Math.abs(variance) < 0.05;

    const reconBadgeHtml = isBlankPreview
        ? `<span class="text-[10px] font-medium text-slate-400">Populates &amp; reconciles per consolidation run</span>`
        : (isReconciled
            ? `<span class="inline-flex items-center space-x-1 px-2 py-0.5 rounded-md bg-teal-50 text-[#0D9488] border border-teal-200 text-[10px] font-semibold">
                   <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M5 13l4 4L19 7"/></svg>
                   <span>Reconciled with BS Cash (Note 8: ${formatNum(bsCash)})</span>
               </span>`
            : `<span class="inline-flex items-center space-x-1 px-2 py-0.5 rounded-md bg-amber-50 text-amber-800 border border-amber-200 text-[10px] font-semibold">
                   <span>BS Cash (Note 8): ${formatNum(bsCash)} &bull; Variance: ${formatNum(variance)}</span>
               </span>`);

    const pNetCf = Number(cfs.prior_net_cash_flow || 0);
    const cNetCf = Number(cfs.current_net_cash_flow || 0);
    const pCloseCf = Number(cfs.prior_closing_cash || 0);
    const cCloseCf = Number(cfs.current_closing_cash || 0);
    const netRefCells = showPeriodCols
        ? `<td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-600">${isBlankPreview ? '&mdash;' : formatNum(pNetCf)}</td>
           <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-600">${isBlankPreview ? '&mdash;' : formatNum(cNetCf)}</td>`
        : "";
    const closeRefCells = showPeriodCols
        ? `<td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-600">${isBlankPreview ? '&mdash;' : formatNum(pCloseCf)}</td>
           <td class="num-cell py-2.5 px-3 text-xs font-mono text-slate-600">${isBlankPreview ? '&mdash;' : formatNum(cCloseCf)}</td>`
        : "";

    bodyHtml += `
        <tr class="bg-blue-50/40 font-bold border-t-2 border-slate-300 border-b border-slate-200">
            <td colspan="4" class="py-2.5 px-3 text-xs text-kpmg-navy">Net Increase / (Decrease) in Cash &amp; Cash Equivalents (A + B + C)</td>
            ${netRefCells}
            <td class="num-cell py-2.5 px-3 text-xs font-mono ${isBlankPreview ? 'text-slate-400 font-normal' : (netCf < 0 ? 'text-rose-700' : 'text-kpmg-blue')}">${isBlankPreview ? '&mdash;' : formatNum(netCf)}</td>
        </tr>
    `;

    const openingParents = parentsBySec.OPENING || [];
    if (openingParents.length > 0) {
        bodyHtml += `
            <tr data-cfs-section-header="OPENING"
                class="bg-slate-50 border-t border-b border-slate-200"
                ondragover="cfsOnSectionDragOver(event, 'OPENING')"
                ondragleave="cfsOnSectionDragLeave(event)"
                ondrop="cfsOnSectionDrop(event, 'OPENING')">
                <td colspan="${totalColCount}" class="py-2 px-3 border-l-4 border-kpmg-blue">
                    <div class="flex items-center justify-between gap-3">
                        <span class="text-xs font-bold uppercase tracking-wider text-kpmg-navy">IV. Opening Cash &amp; Cash Equivalents &mdash; Components</span>
                        <button type="button" ${disAttr} onclick="addCfsLineItem('OPENING', null)"
                            class="h-6 px-2.5 rounded bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold inline-flex items-center space-x-1 transition shadow-2xs btn-tactile cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                            ${_cfsSvgPlus()}
                            <span>Add Line</span>
                        </button>
                    </div>
                </td>
            </tr>
        `;
        openingParents.forEach(p => {
            bodyHtml += renderRow(p, false);
            (childrenMap[p.id] || []).forEach(ch => {
                bodyHtml += renderRow(ch, true);
            });
        });
        const openAmt = Number(opening.resolved_amount || 0);
        const openRefCells = showPeriodCols
            ? `<td class="num-cell py-2 px-3 text-xs font-mono text-slate-600">${isBlankPreview || opening.prior_amount == null ? '&mdash;' : formatNum(Number(opening.prior_amount))}</td>
               <td class="num-cell py-2 px-3 text-xs font-mono text-slate-600">${isBlankPreview || opening.current_amount == null ? '&mdash;' : formatNum(Number(opening.current_amount))}</td>`
            : "";
        bodyHtml += `
            <tr class="bg-slate-100/80 font-bold border-t border-b border-slate-300">
                <td class="col-pinned-line-item py-2 px-3 text-xs font-bold text-kpmg-navy bg-inherit" style="position: sticky; left: 0px; width: 265px; min-width: 265px; max-width: 265px; z-index: 20;">
                    Opening Cash &amp; Cash Equivalents
                </td>
                <td class="py-2 px-2 w-[148px] min-w-[148px]">
                    <span class="inline-flex items-center px-2 py-0.5 rounded bg-blue-50 text-kpmg-blue border border-blue-200 text-[10px] font-semibold">Sum of ${openingParents.length} parent${openingParents.length === 1 ? "" : "s"}</span>
                </td>
                <td colspan="2" class="py-2 px-2 text-[11px] text-slate-500 italic">Automatically aggregated from Opening Cash components above</td>
                ${openRefCells}
                <td class="num-cell py-2 px-3 text-xs font-mono ${isBlankPreview ? 'text-slate-400 font-normal' : (openAmt < 0 ? 'text-rose-700' : 'text-kpmg-navy')}">${isBlankPreview ? '&mdash;' : formatNum(openAmt)}</td>
            </tr>
        `;
    } else {
        bodyHtml += `
            <tr class="bg-white border-b border-slate-200"
                ondragover="cfsOnSectionDragOver(event, 'OPENING')"
                ondragleave="cfsOnSectionDragLeave(event)"
                ondrop="cfsOnSectionDrop(event, 'OPENING')">
                <td class="col-pinned-line-item py-2 px-3 text-xs font-semibold text-kpmg-navy bg-white" style="position: sticky; left: 0px; width: 265px; min-width: 265px; max-width: 265px; z-index: 20;">
                    <div class="flex items-center justify-between gap-2">
                        <span class="truncate">Opening Cash &amp; Cash Equivalents</span>
                        <button type="button" id="btn-cfs-add-opening-line" ${disAttr} onclick="addCfsLineItem('OPENING', null)"
                            class="w-5 h-5 rounded bg-blue-50 hover:bg-kpmg-blue text-kpmg-blue hover:text-white border border-blue-200 inline-flex items-center justify-center transition cursor-pointer btn-tactile shrink-0 disabled:opacity-40"
                            title="Add Parent &amp; Child breakdown lines under Opening Cash &amp; Cash Equivalents">
                            ${_cfsSvgPlus()}
                        </button>
                    </div>
                </td>
                <td class="py-1.5 px-2 w-[148px] min-w-[148px]">
                    ${renderSourceSelect(opening, "OPENING", false)}
                </td>
                <td class="py-1.5 px-2 min-w-[285px]">
                    ${_cfsBuildMappingControlsHtml(opening, "OPENING", isLocked)}
                </td>
                <td class="py-1.5 px-2 w-[140px] min-w-[140px]">
                    <input id="cfs-rem-OPENING" type="text" ${disAttr}
                        value="${escapeHtml(opening.remarks || '')}"
                        placeholder="Opening balance remarks..."
                        oninput="onCfsRemarksInput('OPENING', 'OPENING', this.value)"
                        class="w-full h-7 px-2 rounded border border-slate-200 bg-white text-[11px] text-slate-700 focus:outline-none focus:ring-1 focus:ring-kpmg-blue disabled:opacity-60">
                </td>
                ${renderAmountCell(opening, "OPENING", false)}
            </tr>
        `;
    }

    bodyHtml += `
        <tr class="bg-blue-50/60 font-bold border-t border-b-2 border-kpmg-navy">
            <td colspan="4" class="py-2.5 px-3 text-xs text-kpmg-navy">
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <span>Closing Cash &amp; Cash Equivalents</span>
                    ${reconBadgeHtml}
                </div>
            </td>
            ${closeRefCells}
            <td class="num-cell py-2.5 px-3 text-xs font-mono ${isBlankPreview ? 'text-slate-400 font-normal' : (closing < 0 ? 'text-rose-700' : 'text-kpmg-navy')}">${isBlankPreview ? '&mdash;' : formatNum(closing)}</td>
        </tr>
    `;

    const periodHdrCols = showPeriodCols
        ? `<th class="num-cell px-3 py-2 text-xs font-bold text-slate-700 bg-slate-100 border-r border-slate-200 min-w-[125px]">
               <div>Prior</div>
               <div class="text-[10px] font-normal text-slate-500">${escapeHtml(priorLblShort)}</div>
           </th>
           <th class="num-cell px-3 py-2 text-xs font-bold text-slate-700 bg-slate-100 border-r border-slate-200 min-w-[125px]">
               <div>Current</div>
               <div class="text-[10px] font-normal text-slate-500">${escapeHtml(curLblShort)}</div>
           </th>`
        : "";

    containerEl.innerHTML = `
        ${_buildCfsPriorBaselineBarHtml()}
        <div class="cfs-scroll-wrap overflow-x-auto min-h-[320px] max-h-[calc(100vh-285px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
            <table class="fin-table">
                <thead class="bg-slate-100 shadow-xs">
                    <tr>
                        <th class="col-pinned-line-item text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 0px; top: 0px; width: 265px; min-width: 265px; max-width: 265px; z-index: 55;">Line Item</th>
                        <th class="text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200 w-[148px] min-w-[148px]">Source</th>
                        <th class="text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200 min-w-[285px]">Reference / Mapping</th>
                        <th class="text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200 w-[140px] min-w-[140px]">Remarks</th>
                        ${periodHdrCols}
                        <th class="num-cell px-3 py-2 bg-slate-900 text-[#ACEAFF] font-bold min-w-[140px]">
                            <div>${showPeriodCols ? "Cash Flow" : "Amount"}</div>
                            ${getDenominationHeaderSuffix()}
                        </th>
                    </tr>
                </thead>
                <tbody>${bodyHtml}</tbody>
            </table>
        </div>
        <div class="flex items-center justify-between text-xs text-kpmg-muted pt-2">
            <span>Consolidated Cash Flow Statement (IND AS 7). Drag rows via the left grip across CFO, CFI, and CFF; all subtotals recalculate automatically.</span>
            <span class="font-mono text-slate-500 font-bold">${items.length} Line Item${items.length === 1 ? "" : "s"}</span>
        </div>
    `;

    if (preserveScroll) {
        const applyScrollRestore = () => {
            const newWrap = containerEl.querySelector(".cfs-scroll-wrap");
            if (newWrap) {
                newWrap.scrollTop = savedInnerTop;
                newWrap.scrollLeft = savedInnerLeft;
            }
            for (const rec of savedAncestors) {
                rec.el.scrollTop = rec.top;
                rec.el.scrollLeft = rec.left;
            }
            window.scrollTo(savedWinX, savedWinY);
        };
        applyScrollRestore();
        if (prevActiveId) {
            const restoredEl = document.getElementById(prevActiveId);
            if (restoredEl && typeof restoredEl.focus === "function") {
                try { restoredEl.focus({ preventScroll: true }); } catch (_) { restoredEl.focus(); }
                if (prevSelStart !== null && typeof restoredEl.setSelectionRange === "function") {
                    try { restoredEl.setSelectionRange(prevSelStart, prevSelStart); } catch (_) {}
                }
            }
        }
        requestAnimationFrame(() => {
            applyScrollRestore();
            containerEl.style.minHeight = "";
        });
    } else {
        containerEl.style.minHeight = "";
    }
}

// --- Line Item CRUD & Field Handlers ---

function addCfsLineItem(section, parentId = null) {
    if (cfsWorkspace.isFinalized || !cfsWorkspace.state) return;
    const newItem = {
        id: _cfsGenId(),
        section,
        parent_id: parentId || null,
        order: (cfsWorkspace.state.items || []).length,
        title: "",
        source_type: "BS",
        statement_tag: null,
        non_tb_workbook_id: null,
        non_tb_sheet: null,
        schedule_tag: null,
        cell_formula: null,
        source_denomination: cfsWorkspace.runDenomination || "units",
        manual_amount: null,
        period_comparison: "CURRENT",
        period_formula: null,
        prior_amount: null,
        current_amount: null,
        raw_extracted_amount: null,
        resolved_amount: 0.0,
        has_children: false,
        remarks: "",
    };
    const items = cfsWorkspace.state.items || [];
    if (parentId) {
        // Insert right after parent's existing children
        let insertIdx = items.findIndex(i => i.id === parentId);
        if (insertIdx === -1) {
            items.push(newItem);
        } else {
            insertIdx += 1;
            while (insertIdx < items.length && items[insertIdx].parent_id === parentId) {
                insertIdx += 1;
            }
            items.splice(insertIdx, 0, newItem);
        }
    } else {
        items.push(newItem);
    }
    cfsWorkspace.state.items = items;
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    const inp = document.getElementById(`cfs-title-${newItem.id}`);
    if (inp) {
        try { inp.focus({ preventScroll: true }); } catch (_) { inp.focus(); }
        try { inp.scrollIntoView({ block: "nearest", inline: "nearest" }); } catch (_) {}
    }
    _scheduleCfsSave(true);
}

function deleteCfsLineItem(itemId) {
    if (cfsWorkspace.isFinalized || !cfsWorkspace.state) return;
    cfsWorkspace.state.items = (cfsWorkspace.state.items || []).filter(
        it => it.id !== itemId && it.parent_id !== itemId
    );
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

function _getCfsTargetObj(targetKind, idKey) {
    if (!cfsWorkspace.state) return null;
    if (targetKind === "OPENING") return cfsWorkspace.state.opening_cash;
    return (cfsWorkspace.state.items || []).find(i => i.id === idKey) || null;
}

function onCfsTitleInput(itemId, val) {
    const it = _getCfsTargetObj("ITEM", itemId);
    if (!it) return;
    it.title = val;
    _scheduleCfsSave(false, false);
}

function onCfsRemarksInput(targetKind, idKey, val) {
    const obj = _getCfsTargetObj(targetKind, idKey);
    if (!obj) return;
    obj.remarks = val;
    _scheduleCfsSave(false, false);
}

function onCfsManualInput(targetKind, idKey, val) {
    const obj = _getCfsTargetObj(targetKind, idKey);
    if (!obj) return;
    const n = parseFloat(val);
    obj.source_type = "MANUAL";
    obj.manual_amount = isNaN(n) ? 0.0 : n;
    _scheduleCfsSave(false);
}

function onCfsOpeningManualInput(val) {
    onCfsManualInput("OPENING", "OPENING", val);
}

function onCfsSourceTypeChange(targetKind, idKey, newType) {
    const obj = _getCfsTargetObj(targetKind, idKey);
    if (!obj) return;
    obj.source_type = newType;
    obj.resolution_error = null;
    if (newType === "NON_TB" && !obj.non_tb_workbook_id && cfsWorkspace.workbooks.length > 0) {
        obj.non_tb_workbook_id = cfsWorkspace.workbooks[0].workbook_id;
        obj.non_tb_sheet = cfsWorkspace.workbooks[0].sheet_names[0] || null;
    }
    if (!obj.source_denomination) {
        obj.source_denomination = cfsWorkspace.runDenomination || "units";
    }
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

function onCfsMappingFieldChange(targetKind, idKey, field, val) {
    const obj = _getCfsTargetObj(targetKind, idKey);
    if (!obj) return;
    obj[field] = val;

    // Auto-fill blank row title when user picks a BS, PL, or Schedule line
    if (targetKind === "ITEM" && !String(obj.title || "").trim()) {
        if (field === "statement_tag" && val) {
            const pool = obj.source_type === "BS" ? cfsWorkspace.bsItems : cfsWorkspace.plItems;
            const match = pool.find(x => x.tag === val);
            if (match) obj.title = match.title;
        } else if (field === "schedule_tag" && val) {
            const notesMap = (cfsWorkspace.contextMode === "COMPANY_PROFILE" && typeof companyStmtFormatsState !== "undefined" && companyStmtFormatsState.data && companyStmtFormatsState.data.notes_status)
                ? companyStmtFormatsState.data.notes_status
                : (step7NotesStatusMap || {});
            const nMeta = notesMap[val];
            if (nMeta) obj.title = nMeta.line_item_title;
        }
    }

    const immediate = field !== "cell_formula" && field !== "non_tb_sheet";
    _scheduleCfsSave(immediate);
}

// --- Grip-Scoped Drag-and-Drop & Keyboard Reorder ---

function cfsArmRowDrag(evt, itemId) {
    if (cfsWorkspace.isFinalized) return;
    const row = document.getElementById(`cfs-row-${itemId}`);
    if (row) row.setAttribute("draggable", "true");
}

function cfsOnDragStart(evt, itemId) {
    const it = _getCfsTargetObj("ITEM", itemId);
    if (!it) { evt.preventDefault(); return; }
    cfsWorkspace.dragPayload = { itemId, isParent: !it.parent_id };
    evt.dataTransfer.effectAllowed = "move";
    evt.dataTransfer.setData("text/plain", itemId);
    const row = document.getElementById(`cfs-row-${itemId}`);
    if (row) row.classList.add("cfs-row-dragging");
}

function cfsOnDragEnd() {
    document.querySelectorAll("[data-cfs-id]").forEach(el => {
        el.removeAttribute("draggable");
        el.classList.remove("cfs-row-dragging", "cfs-drop-before", "cfs-drop-after", "cfs-drop-into");
    });
    document.querySelectorAll("[data-cfs-section-header]").forEach(el => el.classList.remove("cfs-drop-section"));
    cfsWorkspace.dragPayload = null;
}

function cfsOnRowDragOver(evt, targetId) {
    const drag = cfsWorkspace.dragPayload;
    if (!drag || drag.itemId === targetId) return;
    const target = _getCfsTargetObj("ITEM", targetId);
    if (!target) return;
    // Prevent dropping a parent onto its own child
    if (target.parent_id === drag.itemId) return;

    evt.preventDefault();
    const row = document.getElementById(`cfs-row-${targetId}`);
    if (!row) return;
    row.classList.remove("cfs-drop-before", "cfs-drop-after", "cfs-drop-into");

    const rect = row.getBoundingClientRect();
    const relY = (evt.clientY - rect.top) / Math.max(1, rect.height);
    if (!drag.isParent && !target.parent_id && relY > 0.25 && relY < 0.75) {
        row.classList.add("cfs-drop-into");
    } else if (relY < 0.5) {
        row.classList.add("cfs-drop-before");
    } else {
        row.classList.add("cfs-drop-after");
    }
}

function cfsOnRowDragLeave(evt) {
    const tr = evt.currentTarget;
    if (tr) tr.classList.remove("cfs-drop-before", "cfs-drop-after", "cfs-drop-into");
}

function cfsOnRowDrop(evt, targetId) {
    evt.preventDefault();
    const drag = cfsWorkspace.dragPayload;
    if (!drag || drag.itemId === targetId || !cfsWorkspace.state) {
        cfsOnDragEnd();
        return;
    }
    const row = document.getElementById(`cfs-row-${targetId}`);
    const mode = row && row.classList.contains("cfs-drop-into")
        ? "INTO"
        : (row && row.classList.contains("cfs-drop-before") ? "BEFORE" : "AFTER");

    const items = (cfsWorkspace.state.items || []).slice();
    const src = items.find(i => i.id === drag.itemId);
    const tgt = items.find(i => i.id === targetId);
    if (!src || !tgt || tgt.parent_id === src.id) {
        cfsOnDragEnd();
        return;
    }

    // Extract dragged block (Parent + its Children, or single Child)
    const movingIds = new Set([src.id]);
    if (!src.parent_id) {
        items.filter(i => i.parent_id === src.id).forEach(k => movingIds.add(k.id));
    }
    const movingBlock = items.filter(i => movingIds.has(i.id));
    const remaining = items.filter(i => !movingIds.has(i.id));

    if (!src.parent_id) {
        // Dragging a Parent: moves Parent + all Children to target's section (2-layer invariant)
        const targetAnchorId = tgt.parent_id || tgt.id;
        movingBlock.forEach(m => { m.section = tgt.section; });
        let idx = remaining.findIndex(i => i.id === targetAnchorId);
        if (idx === -1) {
            remaining.push(...movingBlock);
        } else {
            if (mode === "AFTER") {
                idx += 1;
                while (idx < remaining.length && remaining[idx].parent_id === targetAnchorId) idx += 1;
            }
            remaining.splice(idx, 0, ...movingBlock);
        }
    } else {
        // Dragging a Child
        if (mode === "INTO" && !tgt.parent_id) {
            src.section = tgt.section;
            src.parent_id = tgt.id;
            let idx = remaining.findIndex(i => i.id === tgt.id);
            idx += 1;
            while (idx < remaining.length && remaining[idx].parent_id === tgt.id) idx += 1;
            remaining.splice(idx, 0, src);
        } else if (tgt.parent_id) {
            // Dropped next to another Child -> join that Parent
            src.section = tgt.section;
            src.parent_id = tgt.parent_id;
            let idx = remaining.findIndex(i => i.id === tgt.id);
            if (mode === "AFTER") idx += 1;
            remaining.splice(idx, 0, src);
        } else {
            // Dropped before/after a top-level Parent -> promote to top-level Parent in target section
            src.section = tgt.section;
            src.parent_id = null;
            let idx = remaining.findIndex(i => i.id === tgt.id);
            if (mode === "AFTER") {
                idx += 1;
                while (idx < remaining.length && remaining[idx].parent_id === tgt.id) idx += 1;
            }
            remaining.splice(idx, 0, src);
        }
    }

    cfsWorkspace.state.items = remaining;
    cfsOnDragEnd();
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

function cfsOnSectionDragOver(evt, sectionId) {
    if (!cfsWorkspace.dragPayload) return;
    evt.preventDefault();
    const tr = evt.currentTarget;
    if (tr) tr.classList.add("cfs-drop-section");
}

function cfsOnSectionDragLeave(evt) {
    const tr = evt.currentTarget;
    if (tr) tr.classList.remove("cfs-drop-section");
}

function cfsOnSectionDrop(evt, sectionId) {
    evt.preventDefault();
    const drag = cfsWorkspace.dragPayload;
    if (!drag || !cfsWorkspace.state) {
        cfsOnDragEnd();
        return;
    }
    const items = (cfsWorkspace.state.items || []).slice();
    const src = items.find(i => i.id === drag.itemId);
    if (!src) {
        cfsOnDragEnd();
        return;
    }
    const movingIds = new Set([src.id]);
    if (!src.parent_id) {
        items.filter(i => i.parent_id === src.id).forEach(k => movingIds.add(k.id));
    } else {
        // Dropping a Child onto a Section header promotes it to a Parent in that section
        src.parent_id = null;
    }
    const movingBlock = items.filter(i => movingIds.has(i.id));
    movingBlock.forEach(m => { m.section = sectionId; });
    const remaining = items.filter(i => !movingIds.has(i.id));
    remaining.push(...movingBlock);

    cfsWorkspace.state.items = remaining;
    cfsOnDragEnd();
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

function cfsHandleGripKeydown(evt, itemId) {
    if (!evt.altKey || (evt.key !== "ArrowUp" && evt.key !== "ArrowDown")) return;
    evt.preventDefault();
    if (cfsWorkspace.isFinalized || !cfsWorkspace.state) return;

    const items = (cfsWorkspace.state.items || []).slice();
    const item = items.find(i => i.id === itemId);
    if (!item) return;

    // Reorder within siblings (same section + same parent_id)
    const dir = evt.key === "ArrowUp" ? -1 : 1;
    const siblings = items.filter(i => i.section === item.section && (i.parent_id || null) === (item.parent_id || null));
    const sIdx = siblings.findIndex(i => i.id === itemId);
    const swapIdx = sIdx + dir;
    if (swapIdx < 0 || swapIdx >= siblings.length) return;

    const other = siblings[swapIdx];
    const idxA = items.findIndex(i => i.id === item.id);
    const idxB = items.findIndex(i => i.id === other.id);

    if (!item.parent_id) {
        const blockA = items.filter(i => i.id === item.id || i.parent_id === item.id);
        const blockB = items.filter(i => i.id === other.id || i.parent_id === other.id);
        const rem = items.filter(i => !blockA.includes(i) && !blockB.includes(i));
        const insertAt = Math.min(idxA, idxB);
        const ordered = dir < 0 ? [...blockA, ...blockB] : [...blockB, ...blockA];
        // Rebuild cleanly around earliest position
        const before = rem.slice(0, Math.min(insertAt, rem.length));
        const after = rem.slice(Math.min(insertAt, rem.length));
        cfsWorkspace.state.items = [...before, ...ordered, ...after];
    } else {
        items[idxA] = other;
        items[idxB] = item;
        cfsWorkspace.state.items = items;
    }

    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

// --- Shared Multi-Sheet Non-TB & Schedule Excel Grid Picker Modal ---

async function openCfsGridPicker(targetKind, idKey, mode) {
    const modal = document.getElementById("modal-cfs-grid-picker");
    if (!modal || !cfsWorkspace.state) return;

    const obj = _getCfsTargetObj(targetKind, idKey);
    if (!obj) return;

    cfsPickerState.targetKind = targetKind;
    cfsPickerState.itemId = idKey;
    cfsPickerState.mode = mode;
    cfsPickerState.workbookId = obj.non_tb_workbook_id || (cfsWorkspace.workbooks[0]?.workbook_id || null);
    cfsPickerState.baseSheet = obj.non_tb_sheet || null;
    cfsPickerState.activeSheet = obj.non_tb_sheet || null;
    cfsPickerState.scheduleTag = obj.schedule_tag || (_cfsSortedNotesList()[0]?.line_item_tag || null);
    cfsPickerState.formula = obj.cell_formula || "";
    cfsPickerState.sourceDenomination = obj.source_denomination || cfsWorkspace.runDenomination || "units";
    cfsPickerState.aiSuggestion = obj.ai_suggestion || null;
    cfsPickerState.lastClickInsertedSingleRef = false;

    const badge = document.getElementById("cfs-picker-mode-badge");
    const titleEl = document.getElementById("cfs-picker-line-title");
    const nonTbBar = document.getElementById("cfs-picker-nontb-bar");
    const schedBar = document.getElementById("cfs-picker-schedule-bar");
    const sheetTabs = document.getElementById("cfs-picker-sheet-tabs");

    if (badge) badge.textContent = mode === "SCHEDULE" ? "Step 7 Schedule" : "Non-TB Excel";
    if (titleEl) titleEl.textContent = targetKind === "OPENING" ? "Opening Cash & Cash Equivalents" : (obj.title || "Cash Flow Line Item");

    if (mode === "SCHEDULE") {
        if (nonTbBar) nonTbBar.classList.add("hidden");
        if (schedBar) schedBar.classList.remove("hidden");
        if (sheetTabs) sheetTabs.classList.add("hidden");
        _populateCfsPickerScheduleSelect();
    } else {
        if (nonTbBar) nonTbBar.classList.remove("hidden");
        if (schedBar) schedBar.classList.add("hidden");
        _populateCfsPickerWorkbookSelect();
        _renderCfsPickerAiBanner();
    }

    // Populate Source Denomination select
    const denomSel = document.getElementById("cfs-picker-denom-select");
    if (denomSel) {
        denomSel.innerHTML = _cfsDenomChoices().map(d =>
            `<option value="${escapeHtml(d.key)}" ${cfsPickerState.sourceDenomination === d.key ? "selected" : ""}>${escapeHtml(d.label || d.short_label)}</option>`
        ).join("");
    }
    const fInput = document.getElementById("cfs-picker-formula-input");
    if (fInput) fInput.value = cfsPickerState.formula;
    const runLbl = document.getElementById("cfs-picker-run-denom-lbl");
    if (runLbl) runLbl.textContent = `Run (${activeDenominationLabel || cfsWorkspace.runDenomination})`;

    modal.classList.remove("hidden");
    await _loadAndRenderCfsPickerGrid();
    _evaluateCfsPickerFormulaNow();
}

function closeCfsGridPicker() {
    const modal = document.getElementById("modal-cfs-grid-picker");
    if (modal) modal.classList.add("hidden");
}

function _populateCfsPickerWorkbookSelect() {
    const sel = document.getElementById("cfs-picker-wb-select");
    if (!sel) return;
    if (!cfsWorkspace.workbooks || cfsWorkspace.workbooks.length === 0) {
        sel.innerHTML = `<option value="">No workbook uploaded yet</option>`;
        return;
    }
    sel.innerHTML = cfsWorkspace.workbooks.map(w =>
        `<option value="${escapeHtml(w.workbook_id)}" ${w.workbook_id === cfsPickerState.workbookId ? "selected" : ""}>${escapeHtml(w.filename)} (${(w.sheet_names || []).length} sheet${(w.sheet_names || []).length === 1 ? "" : "s"})</option>`
    ).join("");
}

function _populateCfsPickerScheduleSelect() {
    const sel = document.getElementById("cfs-picker-schedule-select");
    if (!sel) return;
    const notesSorted = _cfsSortedNotesList();
    sel.innerHTML = notesSorted.map(n => {
        const tagLbl = n.status === "FILLED" ? "Filled" : (n.status === "TEMPLATE_ATTACHED" ? "Template" : "Empty");
        return `<option value="${escapeHtml(n.line_item_tag)}" ${n.line_item_tag === cfsPickerState.scheduleTag ? "selected" : ""}>Note ${escapeHtml(n.note_number)} — ${escapeHtml(n.line_item_title)} [${tagLbl}]</option>`;
    }).join("");
}

function _renderCfsPickerAiBanner() {
    const banner = document.getElementById("cfs-picker-ai-banner");
    const txt = document.getElementById("cfs-picker-ai-text");
    if (!banner || !txt) return;
    const ai = cfsPickerState.aiSuggestion;
    if (ai && ai.reasoning) {
        banner.classList.remove("hidden");
        const prefix = ai.ai_available ? `AI Pre-filled (${ai.sheet_name || ''} • ${ai.cell_formula || '—'} • ${ai.denomination}): ` : "";
        txt.textContent = prefix + ai.reasoning;
        txt.title = txt.textContent;
    } else {
        banner.classList.add("hidden");
    }
}

async function onCfsPickerWorkbookChange(wbId) {
    cfsPickerState.workbookId = wbId || null;
    cfsPickerState.activeSheet = null;
    cfsPickerState.baseSheet = null;
    await _loadAndRenderCfsPickerGrid();
    _evaluateCfsPickerFormulaNow();
}

async function onCfsPickerScheduleChange(tag) {
    cfsPickerState.scheduleTag = tag || null;
    await _loadAndRenderCfsPickerGrid();
    _evaluateCfsPickerFormulaNow();
}

async function handleCfsNonTbFileUpload(input) {
    const file = input.files && input.files[0];
    if (!file) return;
    const btn = document.getElementById("btn-cfs-picker-upload");
    if (btn) { btn.disabled = true; btn.querySelector("span").textContent = "Analyzing..."; }

    try {
        const obj = _getCfsTargetObj(cfsPickerState.targetKind, cfsPickerState.itemId);
        const fd = new FormData();
        fd.append("file", file);
        fd.append("line_title", (obj && obj.title) || (cfsPickerState.targetKind === "OPENING" ? "Opening Cash & Cash Equivalents" : ""));
        fd.append("section", (obj && obj.section) || "CFO");
        if (obj && obj.non_tb_sheet) fd.append("hint_sheet", obj.non_tb_sheet);
        if (obj && obj.cell_formula) fd.append("hint_formula", obj.cell_formula);

        const res = await fetch("/api/step7/cash-flow/non-tb/upload", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.detail || "Upload failed.");
        }

        const wb = data.workbook;
        const ai = data.ai_suggestion;
        cfsWorkspace.workbookCache[wb.workbook_id] = wb;
        if (!cfsWorkspace.workbooks.some(w => w.workbook_id === wb.workbook_id)) {
            cfsWorkspace.workbooks.unshift({
                workbook_id: wb.workbook_id,
                filename: wb.filename,
                uploaded_at: wb.uploaded_at,
                sheet_names: wb.sheet_names,
            });
        }

        cfsPickerState.workbookId = wb.workbook_id;
        cfsPickerState.aiSuggestion = ai;
        if (data.template_hint_matched && data.matched_sheet && data.matched_formula) {
            cfsPickerState.activeSheet = data.matched_sheet;
            cfsPickerState.baseSheet = data.matched_sheet;
            cfsPickerState.formula = data.matched_formula;
            const fInput = document.getElementById("cfs-picker-formula-input");
            if (fInput) fInput.value = cfsPickerState.formula;
        } else {
            cfsPickerState.activeSheet = (ai && ai.sheet_name) || wb.sheet_names[0] || null;
            cfsPickerState.baseSheet = cfsPickerState.activeSheet;
            if (ai && ai.cell_formula) {
                cfsPickerState.formula = ai.cell_formula;
                const fInput = document.getElementById("cfs-picker-formula-input");
                if (fInput) fInput.value = cfsPickerState.formula;
            }
        }
        if (ai && ai.denomination && !data.template_hint_matched) {
            cfsPickerState.sourceDenomination = ai.denomination;
            const denomSel = document.getElementById("cfs-picker-denom-select");
            if (denomSel) denomSel.value = ai.denomination;
        }

        _populateCfsPickerWorkbookSelect();
        _renderCfsPickerAiBanner();
        await _loadAndRenderCfsPickerGrid();
        _evaluateCfsPickerFormulaNow();
    } catch (err) {
        const errEl = document.getElementById("cfs-picker-formula-error");
        if (errEl) {
            errEl.textContent = err.message || String(err);
            errEl.classList.remove("hidden");
        }
    } finally {
        input.value = "";
        if (btn) { btn.disabled = false; btn.querySelector("span").textContent = "Upload Excel / CSV"; }
    }
}

async function _loadAndRenderCfsPickerGrid() {
    const container = document.getElementById("cfs-picker-grid-container");
    const sheetTabsEl = document.getElementById("cfs-picker-sheet-tabs");
    if (!container) return;

    if (cfsPickerState.mode === "SCHEDULE") {
        const tag = cfsPickerState.scheduleTag;
        if (!tag) {
            container.innerHTML = `<div class="p-10 text-center text-xs text-slate-500">Select a Step 7 Schedule Note above to view its cells.</div>`;
            return;
        }
        let payload = cfsWorkspace.noteGridCache[tag];
        if (!payload) {
            const res = await fetch(`/api/step7/notes/${encodeURIComponent(tag)}`);
            payload = await res.json();
            cfsWorkspace.noteGridCache[tag] = payload;
        }
        const statusLbl = document.getElementById("cfs-picker-schedule-status");
        if (statusLbl) statusLbl.textContent = `Status: ${payload.status || "UNCONFIGURED"} • Source: ${payload.source_type || "MANUAL"}`;
        _renderReadOnlyPickerGrid(container, payload.rows || [], payload.merges || [], payload.col_widths || []);
        return;
    }

    // NON_TB mode
    const wbId = cfsPickerState.workbookId;
    if (!wbId) {
        if (sheetTabsEl) sheetTabsEl.classList.add("hidden");
        container.innerHTML = `
            <div class="p-12 text-center space-y-3">
                <div class="w-12 h-12 rounded-2xl bg-slate-100 border border-slate-200 flex items-center justify-center mx-auto text-kpmg-blue">
                    <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                </div>
                <h4 class="text-sm font-bold text-kpmg-navy">Upload a Non-TB Excel or CSV Workbook</h4>
                <p class="text-xs text-slate-500 max-w-md mx-auto">Gemini AI will automatically inspect all sheets, pre-populate Sheet, Cell, and Denomination, and let you build cross-sheet arithmetic by clicking cells.</p>
                <button type="button" onclick="document.getElementById('cfs-picker-file-input').click()"
                    class="h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold cursor-pointer btn-tactile">
                    Choose Excel / CSV File
                </button>
            </div>
        `;
        return;
    }

    let wb = cfsWorkspace.workbookCache[wbId];
    if (!wb) {
        const res = await fetch(`/api/step7/cash-flow/non-tb/${encodeURIComponent(wbId)}`);
        const data = await res.json();
        wb = data.workbook;
        if (wb) cfsWorkspace.workbookCache[wbId] = wb;
    }
    if (!wb || !wb.sheet_names || wb.sheet_names.length === 0) {
        container.innerHTML = `<div class="p-8 text-center text-xs text-rose-600">Workbook data unavailable.</div>`;
        return;
    }

    if (!cfsPickerState.activeSheet || !wb.sheets[cfsPickerState.activeSheet]) {
        cfsPickerState.activeSheet = wb.sheet_names[0];
    }
    if (!cfsPickerState.baseSheet) {
        cfsPickerState.baseSheet = cfsPickerState.activeSheet;
    }

    if (sheetTabsEl) {
        sheetTabsEl.classList.remove("hidden");
        sheetTabsEl.innerHTML = wb.sheet_names.map(sn => `
            <button type="button" onclick="switchCfsPickerSheet('${escapeHtml(sn)}')"
                class="cfs-sheet-tab ${sn === cfsPickerState.activeSheet ? 'is-active' : ''}">
                ${escapeHtml(sn)}
            </button>
        `).join("");
    }

    const sh = wb.sheets[cfsPickerState.activeSheet];
    _renderReadOnlyPickerGrid(container, sh.rows || [], sh.merges || [], sh.col_widths || []);
}

function switchCfsPickerSheet(sheetName) {
    cfsPickerState.activeSheet = sheetName;
    if (!cfsPickerState.formula.trim()) {
        cfsPickerState.baseSheet = sheetName;
    }
    _loadAndRenderCfsPickerGrid();
}

let _cfsPickerSelection = { r: 0, c: 0, end: { r: 0, c: 0 } };

function _renderReadOnlyPickerGrid(container, rows, merges, colWidths) {
    if (!rows || rows.length === 0) {
        container.innerHTML = `<div class="p-10 text-center text-xs text-slate-500">No tabular data saved in this sheet yet.</div>`;
        return;
    }
    if (typeof ExcelGridEngine !== "undefined") {
        ExcelGridEngine.registerGrid("CFS_PICKER", {
            getRows: () => rows,
            setRows: () => {},
            getSelection: () => _cfsPickerSelection,
            setSelection: (sel) => { _cfsPickerSelection = sel; },
            getEditing: () => null,
            setEditing: () => {},
            isReadOnly: () => true,
            getHostEl: () => container,
            onReadOnlyPickEnter: (rng) => {
                onCfsPickerCellClick(null, rng.active.r, rng.active.c);
            },
            onRender: () => _renderReadOnlyPickerGrid(container, rows, merges, colWidths),
        });
        container.setAttribute("tabindex", "0");
        container.classList.add("excel-grid-host");
        container.onkeydown = (evt) => ExcelGridEngine.handleGridKeyDown(evt, "CFS_PICKER");
    }

    const numCols = Math.max(...rows.map(r => r.length), 1);
    const { spans, covered } = _buildMergeLookup(merges || []);
    const rng = (typeof ExcelGridEngine !== "undefined")
        ? ExcelGridEngine.getNormalizedRange({ getSelection: () => _cfsPickerSelection })
        : { r1: -1, c1: -1, r2: -1, c2: -1, active: { r: -1, c: -1 } };

    let headHtml = `<tr><th class="excel-corner-th"></th>`;
    for (let c = 0; c < numCols; c++) {
        const w = (colWidths && colWidths[c]) || (c === 0 ? 220 : 130);
        headHtml += `<th class="excel-col-th" style="min-width:${w}px; width:${w}px;">${_colIdxToLetter(c)}</th>`;
    }
    headHtml += `</tr>`;

    let bodyHtml = "";
    for (let r = 0; r < rows.length; r++) {
        bodyHtml += `<tr><td class="excel-row-th">${r + 1}</td>`;
        for (let c = 0; c < numCols; c++) {
            const key = `${r}:${c}`;
            if (covered.has(key)) continue;
            const cell = rows[r][c] || { value: null, data_type: "blank" };
            const span = spans.get(key);
            const spanAttrs = span ? `${span.rowspan > 1 ? `rowspan="${span.rowspan}"` : ""} ${span.colspan > 1 ? `colspan="${span.colspan}"` : ""}` : "";
            const isSel = rng.active.r === r && rng.active.c === c;
            const inRange = r >= rng.r1 && r <= rng.r2 && c >= rng.c1 && c <= rng.c2;
            const cls = [
                "excel-grid-cell cursor-pointer hover:bg-blue-50/70",
                cell.is_header ? "is-header-cell" : "",
                cell.is_total ? "is-total-cell" : "",
                isSel ? "is-selected-cell" : "",
                inRange ? "in-range" : "",
            ].filter(Boolean).join(" ");
            const alignCls = cell.align === "right" || cell.data_type === "number" || cell.data_type === "formula"
                ? "align-right"
                : (cell.align === "center" ? "align-center" : "");
            const disp = _formatExcelCellDisplay(cell);
            const fxTag = cell.data_type === "formula" ? `<span class="excel-formula-chip" title="${escapeHtml(String(cell.value || ""))}">fx</span>` : "";
            bodyHtml += `
                <td class="${cls}" ${spanAttrs} data-excel-r="${r}" data-excel-c="${c}" onclick="_cfsPickerSelection = { r: ${r}, c: ${c}, end: { r: ${r}, c: ${c} } }; onCfsPickerCellClick(this, ${r}, ${c})">
                    <div class="excel-cell-inner ${alignCls} ${cell.bold ? 'font-bold' : ''}">${fxTag}<span>${escapeHtml(disp)}</span></div>
                </td>
            `;
        }
        bodyHtml += `</tr>`;
    }
    container.innerHTML = `<table class="excel-grid-table"><thead>${headHtml}</thead><tbody>${bodyHtml}</tbody></table>`;
}

function onCfsPickerCellClick(tdEl, r, c) {
    const a1 = _toA1Ref(r, c);
    let refToken = a1;
    if (cfsPickerState.mode === "NON_TB" && cfsPickerState.activeSheet && cfsPickerState.baseSheet && cfsPickerState.activeSheet !== cfsPickerState.baseSheet) {
        const escapedSheet = cfsPickerState.activeSheet.replace(/'/g, "''");
        refToken = `'${escapedSheet}'!${a1}`;
    }

    const input = document.getElementById("cfs-picker-formula-input");
    if (!input) return;

    const cur = (input.value || "").trim();
    if (!cur || cfsPickerState.lastClickInsertedSingleRef) {
        input.value = `=${refToken}`;
        cfsPickerState.lastClickInsertedSingleRef = true;
    } else {
        const pos = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
        const end = typeof input.selectionEnd === "number" ? input.selectionEnd : pos;
        const left = input.value.slice(0, pos);
        const right = input.value.slice(end);
        const needsOp = left.trim() !== "" && !/[+\-*/(,=]\s*$/.test(left);
        const insertStr = needsOp ? ` + ${refToken}` : refToken;
        input.value = left + insertStr + right;
        cfsPickerState.lastClickInsertedSingleRef = false;
    }
    cfsPickerState.formula = input.value;
    if (tdEl) {
        tdEl.classList.add("cfs-cell-flash");
        setTimeout(() => tdEl.classList.remove("cfs-cell-flash"), 180);
    }
    _evaluateCfsPickerFormulaNow();
}

function insertCfsFormulaToken(token) {
    const input = document.getElementById("cfs-picker-formula-input");
    if (!input) return;
    cfsPickerState.lastClickInsertedSingleRef = false;
    if (!input.value.trim()) {
        input.value = "=";
    } else if (!input.value.trim().startsWith("=")) {
        input.value = "=" + input.value.trim();
    }
    const pos = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
    const end = typeof input.selectionEnd === "number" ? input.selectionEnd : pos;
    input.value = input.value.slice(0, pos) + token + input.value.slice(end);
    input.focus();
    const newPos = pos + token.length;
    try { input.setSelectionRange(newPos, newPos); } catch (_) {}
    cfsPickerState.formula = input.value;
    _evaluateCfsPickerFormulaNow();
}

function wrapCfsFormulaSum() {
    const input = document.getElementById("cfs-picker-formula-input");
    if (!input) return;
    cfsPickerState.lastClickInsertedSingleRef = false;
    const cur = (input.value || "").trim().replace(/^=/, "");
    input.value = cur ? `=SUM(${cur})` : `=SUM()`;
    input.focus();
    cfsPickerState.formula = input.value;
    _evaluateCfsPickerFormulaNow();
}

function clearCfsFormulaInput() {
    const input = document.getElementById("cfs-picker-formula-input");
    if (input) input.value = "";
    cfsPickerState.formula = "";
    cfsPickerState.lastClickInsertedSingleRef = false;
    _evaluateCfsPickerFormulaNow();
}

function onCfsPickerFormulaInput(val) {
    cfsPickerState.formula = val;
    cfsPickerState.lastClickInsertedSingleRef = false;
    if (cfsPickerState.evalTimer) clearTimeout(cfsPickerState.evalTimer);
    cfsPickerState.evalTimer = setTimeout(() => _evaluateCfsPickerFormulaNow(), 140);
}

function onCfsPickerDenomChange(val) {
    cfsPickerState.sourceDenomination = val;
    _evaluateCfsPickerFormulaNow();
}

async function _evaluateCfsPickerFormulaNow() {
    const errEl = document.getElementById("cfs-picker-formula-error");
    const rawEl = document.getElementById("cfs-picker-raw-val");
    const convEl = document.getElementById("cfs-picker-converted-val");
    const applyBtn = document.getElementById("btn-cfs-picker-apply");

    const expr = (cfsPickerState.formula || "").trim();
    if (!expr) {
        if (errEl) errEl.classList.add("hidden");
        if (rawEl) rawEl.textContent = "—";
        if (convEl) convEl.textContent = "—";
        if (applyBtn) applyBtn.disabled = true;
        cfsPickerState.evalValid = false;
        return;
    }

    try {
        const res = await fetch("/api/step7/cash-flow/evaluate-formula", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                mode: cfsPickerState.mode,
                workbook_id: cfsPickerState.workbookId,
                sheet_name: cfsPickerState.baseSheet || cfsPickerState.activeSheet,
                schedule_tag: cfsPickerState.scheduleTag,
                formula: expr,
                source_denomination: cfsPickerState.sourceDenomination,
            }),
        });
        const data = await res.json();
        if (!data.success) {
            if (errEl) {
                errEl.textContent = data.error || "Invalid formula.";
                errEl.classList.remove("hidden");
            }
            if (rawEl) rawEl.textContent = "Err";
            if (convEl) convEl.textContent = "Err";
            if (applyBtn) applyBtn.disabled = true;
            cfsPickerState.evalValid = false;
            return;
        }
        if (errEl) errEl.classList.add("hidden");
        if (rawEl) rawEl.textContent = formatRawAbsolute(data.raw_value);
        if (convEl) convEl.textContent = formatRawAbsolute(data.display_value);
        if (applyBtn) applyBtn.disabled = false;
        cfsPickerState.evalValid = true;
    } catch (err) {
        if (errEl) {
            errEl.textContent = String(err);
            errEl.classList.remove("hidden");
        }
        if (applyBtn) applyBtn.disabled = true;
        cfsPickerState.evalValid = false;
    }
}

function applyCfsGridPicker() {
    if (!cfsPickerState.evalValid) return;
    const obj = _getCfsTargetObj(cfsPickerState.targetKind, cfsPickerState.itemId);
    if (!obj) return;

    if (cfsPickerState.mode === "SCHEDULE") {
        obj.source_type = "SCHEDULE";
        obj.schedule_tag = cfsPickerState.scheduleTag;
        obj.cell_formula = cfsPickerState.formula.trim();
        obj.source_denomination = cfsPickerState.sourceDenomination;
        if (cfsPickerState.targetKind === "ITEM" && !String(obj.title || "").trim() && obj.schedule_tag) {
            const nMeta = step7NotesStatusMap[obj.schedule_tag];
            if (nMeta) obj.title = nMeta.line_item_title;
        }
    } else {
        obj.source_type = "NON_TB";
        obj.non_tb_workbook_id = cfsPickerState.workbookId;
        obj.non_tb_sheet = cfsPickerState.baseSheet || cfsPickerState.activeSheet;
        obj.cell_formula = cfsPickerState.formula.trim();
        obj.source_denomination = cfsPickerState.sourceDenomination;
        obj.ai_suggestion = cfsPickerState.aiSuggestion;
    }

    closeCfsGridPicker();
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

// ============================================================================
// COA STATEMENT FORMAT PREVIEW & COMPANY STATEMENT FORMATS WORKSPACE MODAL
// ============================================================================

let companyStmtFormatsState = {
    companyId: null,
    data: null,
    activeTab: "BS",
};

function renderCoaStatementFormatTable(stmtData, stmtType, notesMap, companyId, contextMode) {
    const rows = (stmtData && Array.isArray(stmtData.rows)) ? stmtData.rows : [];
    const safeNotes = notesMap || {};
    const isCompanyProfile = contextMode === "COMPANY_PROFILE" && Boolean(companyId);

    if (rows.length === 0) {
        return `
            <div class="p-10 text-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 space-y-2">
                <p class="text-sm font-semibold text-kpmg-navy">No Group Chart of Accounts Uploaded</p>
                <p class="text-xs text-slate-500 max-w-lg mx-auto">
                    Upload a Base COA workbook (with L3 &rarr; L2 &rarr; L1 rollup classifications) on the Company Profile to pre-populate the ${stmtType === "BS" ? "Consolidated Balance Sheet" : "Statement of Profit and Loss"} format hierarchy.
                </p>
            </div>
        `;
    }

    const maxLvl = Math.max(3, Number((stmtData && stmtData.max_level) || 3));
    const bodyHtml = rows.map(r => {
        const isTotal = Boolean(r.is_total);
        const isHeader = Boolean(r.is_header);
        const isInline = Boolean(r.is_inline_total);
        const lvl = Number(r.level || 1);
        const depth = Math.max(0, maxLvl - lvl);
        const padLeftPx = 12 + Math.min(depth, 6) * 14;

        let trCls = "bg-white hover:bg-blue-50/30 border-b border-slate-200";
        let tdCls = "py-2 px-3 text-xs text-slate-700 font-medium";
        let codeCell = r.coa_code ? `<span class="font-mono text-[11px] text-slate-500">${escapeHtml(String(r.coa_code))}</span>` : `<span class="text-slate-300">&mdash;</span>`;

        if (isTotal) {
            trCls = "bg-slate-100/90 border-t border-b border-slate-300 font-bold";
            tdCls = "py-2 px-3 text-xs font-bold text-kpmg-navy";
            codeCell = "";
        } else if (isHeader && lvl >= maxLvl) {
            trCls = "bg-slate-50 border-t border-b border-slate-200";
            tdCls = "py-2 px-3 text-xs font-bold uppercase tracking-wider text-kpmg-navy border-l-4 border-kpmg-blue";
        } else if (isHeader) {
            trCls = "bg-slate-50/60 border-b border-slate-200/80";
            tdCls = "py-2 px-3 text-xs font-semibold text-kpmg-navy";
        } else if (lvl > 1) {
            trCls = "bg-white hover:bg-blue-50/30 border-b border-slate-200";
            tdCls = "py-2 px-3 text-xs font-semibold text-slate-800";
        }

        const inlineTag = isInline ? `<span class="ml-2 px-1.5 py-0.5 rounded bg-blue-50 text-kpmg-blue border border-blue-200 text-[9px] font-mono uppercase">Top Rollup</span>` : "";

        let noteCellHtml = `<span class="text-slate-300 text-[11px]">&mdash;</span>`;
        if (!isTotal && r.tag && r.note) {
            const nMeta = safeNotes[r.tag];
            const st = nMeta ? nMeta.status : "UNCONFIGURED";
            const onclickExpr = isCompanyProfile
                ? `openNoteWorkspace('${escapeHtml(r.tag)}', '${escapeHtml(r.note)}', '${escapeHtml(r.title)}', { contextMode: 'COMPANY_TEMPLATE', companyId: '${escapeHtml(companyId)}' })`
                : `openNoteWorkspace('${escapeHtml(r.tag)}', '${escapeHtml(r.note)}', '${escapeHtml(r.title)}')`;

            if (st === "FILLED") {
                noteCellHtml = `
                    <button type="button" onclick="${onclickExpr}"
                        class="inline-flex items-center space-x-1 px-2 py-0.5 rounded bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 text-[11px] font-mono font-semibold cursor-pointer transition">
                        <span>Note ${escapeHtml(r.note)}</span>
                        <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4" d="M5 13l4 4L19 7"/></svg>
                    </button>`;
            } else if (st === "TEMPLATE_ATTACHED") {
                noteCellHtml = `
                    <button type="button" onclick="${onclickExpr}"
                        title="Saved Company Report Format attached"
                        class="inline-flex items-center space-x-1 px-2 py-0.5 rounded bg-blue-50 hover:bg-blue-100 text-kpmg-blue border border-blue-200 text-[11px] font-mono font-semibold cursor-pointer transition">
                        <span>Note ${escapeHtml(r.note)}</span>
                        <span class="text-[9px] uppercase font-sans font-bold">Tpl</span>
                    </button>`;
            } else {
                noteCellHtml = `
                    <button type="button" onclick="${onclickExpr}"
                        title="Click to configure Note ${escapeHtml(r.note)} Disclosure Format"
                        class="inline-flex items-center space-x-1 px-2 py-0.5 rounded bg-white hover:bg-slate-50 text-slate-600 border border-dashed border-slate-300 text-[11px] font-mono cursor-pointer transition">
                        <span>Note ${escapeHtml(r.note)}</span>
                    </button>`;
            }
        } else if (!isTotal && r.note) {
            noteCellHtml = `<span class="font-mono text-[11px] text-slate-500">Note ${escapeHtml(r.note)}</span>`;
        }

        return `
            <tr class="${trCls}">
                <td class="col-pinned-line-item ${tdCls} bg-inherit" style="position: sticky; left: 0px; width: 380px; min-width: 380px; max-width: 380px; padding-left: ${padLeftPx}px; z-index: 20;">
                    <span>${escapeHtml(r.title || "")}</span>${inlineTag}
                </td>
                <td class="py-2 px-3 text-center w-[110px] min-w-[110px] border-r border-slate-100">
                    ${codeCell}
                </td>
                <td class="py-2 px-3 text-center w-[150px] min-w-[150px] border-r border-slate-100">
                    ${noteCellHtml}
                </td>
                <td class="num-cell py-2 px-3 font-mono text-xs ${isInline ? 'text-kpmg-blue font-semibold' : 'text-slate-400'}" title="${isInline ? 'Inline rollup total at header' : 'Populates automatically during consolidation runs'}">
                    ${isHeader && !isTotal && !isInline ? "" : "&mdash;"}
                </td>
            </tr>
        `;
    }).join("");

    const leafCount = rows.filter(r => !r.is_header && !r.is_total).length;
    return `
        <div class="overflow-x-auto min-h-[280px] max-h-[calc(100vh-280px)] border border-kpmg-border rounded-lg bg-white shadow-2xs">
            <table class="fin-table">
                <thead class="bg-slate-100 shadow-xs">
                    <tr>
                        <th class="col-pinned-line-item text-left px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200" style="position: sticky; left: 0px; top: 0px; width: 380px; min-width: 380px; max-width: 380px; z-index: 55;">
                            Line Item (L3 &rarr; L2 &rarr; L1 Format)
                        </th>
                        <th class="text-center px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200 w-[110px] min-w-[110px]">
                            COA Code
                        </th>
                        <th class="text-center px-3 py-2 text-xs font-bold text-kpmg-navy bg-slate-100 border-r border-slate-200 w-[150px] min-w-[150px]">
                            Note
                        </th>
                        <th class="num-cell px-3 py-2 bg-slate-900 text-[#ACEAFF] font-bold min-w-[160px]">
                            <div>Consolidated</div>
                            <div class="text-[10px] font-normal text-slate-300">(Format Preview)</div>
                        </th>
                    </tr>
                </thead>
                <tbody>${bodyHtml}</tbody>
            </table>
        </div>
        <div class="flex items-center justify-between text-xs text-kpmg-muted pt-2">
            <span>Pre-populated from Base Chart of Accounts hierarchy (L3 &rarr; L2 &rarr; L1, excluding L0 TB accounts). Figures populate per run.</span>
            <span class="font-mono text-slate-500 font-bold">${leafCount} Level 1 Line${leafCount === 1 ? "" : "s"}</span>
        </div>
    `;
}

async function openCompanyStatementFormatsModal(companyId, initialTab = "BS") {
    const modal = document.getElementById("modal-company-statement-formats");
    const bodyEl = document.getElementById("company-stmt-formats-body");
    if (!modal || !bodyEl) return;

    companyStmtFormatsState.companyId = companyId;
    companyStmtFormatsState.activeTab = initialTab || companyStmtFormatsState.activeTab || "BS";

    modal.classList.remove("hidden");
    bodyEl.innerHTML = `
        <div class="p-12 text-center text-xs text-slate-500 space-y-2">
            <div class="animate-spin inline-block w-5 h-5 border-2 border-kpmg-blue border-t-transparent rounded-full"></div>
            <div>Loading Statement Formats from Group COA &amp; Company Profile...</div>
        </div>
    `;

    try {
        const res = await fetch(`/api/companies/${encodeURIComponent(companyId)}/statement-formats`);
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.detail || "Unable to load statement formats.");
        }
        companyStmtFormatsState.data = data;

        const titleEl = document.getElementById("company-stmt-fmt-title");
        const codeEl = document.getElementById("company-stmt-fmt-code");
        const subEl = document.getElementById("company-stmt-fmt-subtitle");
        if (titleEl) titleEl.textContent = `${data.company_name || companyId} — Statement Formats`;
        if (codeEl) codeEl.textContent = data.company_code || String(companyId).toUpperCase();
        if (subEl) {
            const coaStatus = data.has_coa ? "COA Hierarchy Connected" : "No Group COA Uploaded";
            const cfsStatus = data.has_cash_flow_template ? "Cash Flow Format Saved" : "Cash Flow Unconfigured";
            subEl.textContent = `${data.reporting_currency || "INR"} • ${coaStatus} • ${cfsStatus}`;
        }
        const rollupSel = document.getElementById("company-stmt-rollup-placement");
        if (rollupSel) {
            rollupSel.value = (data.rollup_total_placement === "top_inline") ? "top_inline" : "bottom";
        }

        switchCompanyStatementFormatTab(companyStmtFormatsState.activeTab);
    } catch (err) {
        bodyEl.innerHTML = `<div class="p-6 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">${escapeHtml(err.message || String(err))}</div>`;
    }
}

async function onChangeCompanyStmtRollupPlacement(val) {
    const cid = companyStmtFormatsState.companyId;
    if (!cid) return;
    try {
        const res = await fetch(`/api/companies/${encodeURIComponent(cid)}/statement-formats/rollup-placement`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rollup_total_placement: val === "top_inline" ? "top_inline" : "bottom" })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            showToast("Update Failed", data.detail || "Could not update rollup total placement.", "error");
            return;
        }
        companyStmtFormatsState.data = data;
        switchCompanyStatementFormatTab(companyStmtFormatsState.activeTab);
        showToast("Rollup Format Saved", `New runs will place subtotals as ${val === "top_inline" ? "Top Header Inline Rollup" : "Bottom Total Row"}.`, "success");
        if (typeof fetchCompanies === "function") fetchCompanies();
    } catch (err) {
        showToast("Network Error", err?.message || "Failed to save rollup placement.", "error");
    }
}

function switchCompanyStatementFormatTab(tab) {
    companyStmtFormatsState.activeTab = tab || "BS";
    const data = companyStmtFormatsState.data;
    const bodyEl = document.getElementById("company-stmt-formats-body");
    const badgeEl = document.getElementById("company-stmt-cfs-save-badge");

    ["BS", "PL", "CFS", "SOCIE"].forEach(t => {
        const btn = document.getElementById(`btn-comp-stmt-tab-${t}`);
        if (!btn) return;
        if (t === companyStmtFormatsState.activeTab) {
            btn.className = "px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile bg-kpmg-blue text-white shadow-xs";
        } else {
            btn.className = "px-3.5 py-1.5 rounded text-xs font-semibold transition cursor-pointer btn-tactile bg-white hover:bg-gray-100 text-kpmg-navy border border-kpmg-border";
        }
    });

    if (badgeEl) {
        badgeEl.classList.add("hidden");
    }

    if (!bodyEl || !data) return;

    if (companyStmtFormatsState.activeTab === "BS") {
        bodyEl.innerHTML = renderCoaStatementFormatTable(
            data.balance_sheet,
            "BS",
            data.notes_status || {},
            data.company_id,
            "COMPANY_PROFILE"
        );
        return;
    }

    if (companyStmtFormatsState.activeTab === "PL") {
        bodyEl.innerHTML = renderCoaStatementFormatTable(
            data.profit_and_loss,
            "PL",
            data.notes_status || {},
            data.company_id,
            "COMPANY_PROFILE"
        );
        return;
    }

    if (companyStmtFormatsState.activeTab === "SOCIE") {
        if (typeof renderCompanySocieFormatTab === "function") {
            renderCompanySocieFormatTab(bodyEl, data);
        }
        return;
    }

    // CFS tab: real-time reusable Cash Flow designer saved directly to Company Profile
    bodyEl.innerHTML = `
        <div class="mb-3 px-4 py-2.5 rounded-lg bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span>Build or edit this company&rsquo;s reusable <strong class="text-kpmg-navy">Cash Flow Statement</strong> layout below. Changes auto-save directly to the Company Profile and populate into every new run.</span>
            <span class="font-mono text-[11px] text-slate-500">${data.cash_flow_updated_at ? `Updated: ${escapeHtml(data.cash_flow_updated_at)}` : "New Format"}</span>
        </div>
        <div id="company-stmt-cfs-container" class="w-full"></div>
    `;

    cfsWorkspace.contextMode = "COMPANY_PROFILE";
    cfsWorkspace.companyId = data.company_id;
    cfsWorkspace.containerId = "company-stmt-cfs-container";
    cfsWorkspace.saveBadgeId = "company-stmt-cfs-save-badge";
    cfsWorkspace.isFormatPreview = true;
    cfsWorkspace.state = data.cash_flow;
    cfsWorkspace.bsItems = data.bs_items || [];
    cfsWorkspace.plItems = data.pl_items || [];
    cfsWorkspace.workbooks = [];
    cfsWorkspace.runDenomination = "units";
    cfsWorkspace.isFinalized = false;
    cfsWorkspace.hasCompanyTemplate = Boolean(data.has_cash_flow_template);
    cfsWorkspace.companyTemplateUpdatedAt = data.cash_flow_updated_at || null;

    _cfsSetSaveBadge("saved");
    _paintStep7CashFlowTable(document.getElementById("company-stmt-cfs-container"));
}

function closeCompanyStatementFormatsModal() {
    const modal = document.getElementById("modal-company-statement-formats");
    if (modal) modal.classList.add("hidden");

    // Flush any pending Cash Flow workspace context back to Step 7 Run mode
    cfsWorkspace.contextMode = "RUN";
    cfsWorkspace.containerId = "step7-cfs-container";
    cfsWorkspace.saveBadgeId = "cfs-autosave-indicator";
    if (typeof socieWorkspace !== "undefined") {
        socieWorkspace.contextMode = "RUN";
        socieWorkspace.containerId = "step7-socie-container";
    }

    if (typeof fetchCompanies === "function") {
        fetchCompanies();
    }
    if (activeStep === 7) {
        const sc = document.getElementById("step-content");
        if (sc) renderStep7(sc);
    }
}


// ============================================================================
// AUDIT LOCK SEAL, PERSISTENT RUN COMMENTS & PERIOD-OVER-PERIOD CASH FLOW UI
// ============================================================================

let activeAuditLockRunId = null;
let activeCommentsRunId = null;

function openAuditLockModal(runId, runName) {
    const modal = document.getElementById("modal-audit-lock");
    if (!modal || !runId) return;
    if (typeof closeStep7Popovers === "function") closeStep7Popovers();
    if (typeof closeAllDrawers === "function") closeAllDrawers();
    activeAuditLockRunId = runId;
    const lbl = document.getElementById("audit-lock-run-label");
    const aud = document.getElementById("audit-lock-auditor-input");
    const cmt = document.getElementById("audit-lock-comment-input");
    const err = document.getElementById("audit-lock-error");
    if (lbl) lbl.textContent = runName || runId;
    if (aud) aud.value = "";
    if (cmt) cmt.value = "";
    if (err) err.classList.add("hidden");
    modal.classList.remove("hidden");
    setTimeout(() => { if (aud) aud.focus(); }, 60);
}

function closeAuditLockModal() {
    const modal = document.getElementById("modal-audit-lock");
    if (modal) modal.classList.add("hidden");
    activeAuditLockRunId = null;
}

async function submitAuditLockRun() {
    if (!activeAuditLockRunId) return;
    const aud = (document.getElementById("audit-lock-auditor-input")?.value || "").trim();
    const cmt = (document.getElementById("audit-lock-comment-input")?.value || "").trim();
    const errEl = document.getElementById("audit-lock-error");
    const btn = document.getElementById("btn-confirm-audit-lock");
    if (!aud || !cmt) {
        if (errEl) {
            errEl.textContent = "Please enter both an Auditor / Sign-Off name and a short Sign-Off Note.";
            errEl.classList.remove("hidden");
        }
        return;
    }
    if (errEl) errEl.classList.add("hidden");
    if (btn) btn.disabled = true;
    try {
        const res = await fetch(`/api/runs/${encodeURIComponent(activeAuditLockRunId)}/audit-lock`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ auditor_name: aud, comment: cmt }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Audit Lock failed.");
        const sealedId = activeAuditLockRunId;
        closeAuditLockModal();
        showToast("Audit Sealed", "Run permanently Audit-Locked as an official period baseline.", "success");
        await fetchStatus();
        if (activeStep === 7 && appStatus && appStatus.active_run_id === sealedId) {
            const sc = document.getElementById("step-content");
            if (sc) renderStep7(sc);
            renderStepperState();
        }
        if (typeof fetchAndRenderAuditRuns === "function") {
            fetchAndRenderAuditRuns();
        }
    } catch (err) {
        if (errEl) {
            errEl.textContent = err.message || String(err);
            errEl.classList.remove("hidden");
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function openRunCommentsDrawer(runId) {
    if (!runId) return;
    const drawer = document.getElementById("run-comments-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    const listEl = document.getElementById("run-comments-list");
    if (!drawer || !listEl) return;
    if (typeof closeStep7Popovers === "function") closeStep7Popovers();
    if (typeof closeAllDrawers === "function") closeAllDrawers();
    activeCommentsRunId = runId;
    if (backdrop) backdrop.classList.remove("hidden");
    drawer.classList.remove("translate-x-full");
    listEl.innerHTML = `<div class="text-xs text-slate-500 p-4 text-center">Loading comments...</div>`;
    try {
        const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/comments`);
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Unable to load comments.");
        _renderRunCommentsDrawerPayload(data);
    } catch (err) {
        listEl.innerHTML = `<div class="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">${escapeHtml(err.message || String(err))}</div>`;
    }
}

function closeRunCommentsDrawer() {
    const drawer = document.getElementById("run-comments-drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    if (drawer) drawer.classList.add("translate-x-full");
    activeCommentsRunId = null;
    if (backdrop && !_hasAnyOpenRightDrawer()) {
        backdrop.classList.add("hidden");
    }
}

function _renderRunCommentsDrawerPayload(data) {
    const subEl = document.getElementById("run-comments-subtitle");
    const sealEl = document.getElementById("run-comments-seal-banner");
    const listEl = document.getElementById("run-comments-list");
    if (subEl) subEl.textContent = `${data.run_name || data.run_id} (${data.run_date ? formatDateOnly(data.run_date) : ""})`;
    if (sealEl) {
        if (data.is_audit_locked) {
            sealEl.classList.remove("hidden");
            sealEl.innerHTML = `<strong>Audit Sealed</strong> by ${escapeHtml(data.audit_locked_by || "Auditor")} on ${escapeHtml(data.audit_locked_at || "")}`;
        } else {
            sealEl.classList.add("hidden");
        }
    }
    if (!listEl) return;
    const cmts = data.comments || [];
    if (cmts.length === 0) {
        listEl.innerHTML = `<div class="p-8 text-center text-xs text-slate-400 bg-white rounded-xl border border-dashed border-slate-200">No review comments recorded yet. Add an audit note below anytime.</div>`;
        return;
    }
    listEl.innerHTML = cmts.slice().reverse().map(c => {
        const ctxLbl = c.context === "AUDIT_LOCK" ? "Audit Seal" : (c.context === "CASH_FLOW" ? "Cash Flow" : "Audit Review");
        const ctxCls = c.context === "AUDIT_LOCK"
            ? "bg-teal-50 text-[#0D9488] border-teal-200"
            : "bg-blue-50 text-kpmg-blue border-blue-200";
        return `
            <div class="p-3.5 rounded-xl bg-white border border-slate-200 shadow-2xs space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                    <span class="text-xs font-bold text-kpmg-navy">${escapeHtml(c.author || "Reviewer")}</span>
                    <span class="px-2 py-0.5 rounded border text-[10px] font-semibold ${ctxCls}">${escapeHtml(ctxLbl)}</span>
                </div>
                <p class="text-xs text-slate-700 whitespace-pre-wrap leading-relaxed">${escapeHtml(c.message || "")}</p>
                <div class="text-[10px] font-mono text-slate-400">${escapeHtml(c.created_at || "")}</div>
            </div>
        `;
    }).join("");
}

async function submitRunComment() {
    if (!activeCommentsRunId) return;
    const msgInput = document.getElementById("run-comment-message");
    const authorInput = document.getElementById("run-comment-author");
    const ctxSel = document.getElementById("run-comment-context");
    const btn = document.getElementById("btn-post-run-comment");
    const msg = (msgInput?.value || "").trim();
    if (!msg) return;
    const author = (authorInput?.value || "").trim() || "Auditor";
    const ctx = (ctxSel?.value || "AUDIT");
    if (btn) btn.disabled = true;
    try {
        const res = await fetch(`/api/runs/${encodeURIComponent(activeCommentsRunId)}/comments`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ author, message: msg, context: ctx }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.detail || "Failed to post comment.");
        if (msgInput) msgInput.value = "";
        await openRunCommentsDrawer(activeCommentsRunId);
        await fetchStatus();
        if (activeStep === 7 && appStatus && appStatus.active_run_id === activeCommentsRunId) {
            const cBtn = document.getElementById("btn-step7-comments");
            const cnt = Number(data.comment_count || 0);
            if (cBtn) {
                cBtn.title = `Audit & Review Comments${cnt > 0 ? ` (${cnt})` : ''}`;
                const badge = cBtn.querySelector(".step7-comment-badge");
                if (badge) {
                    badge.textContent = String(cnt);
                    badge.classList.toggle("hidden", cnt <= 0);
                }
            }
        }
        if (typeof fetchAndRenderAuditRuns === "function") {
            fetchAndRenderAuditRuns();
        }
    } catch (err) {
        showToast("Comment Failed", err.message || String(err), "error");
    } finally {
        if (btn) btn.disabled = false;
    }
}

function _onCfsPriorBaselineChange(priorRunId) {
    if (!cfsWorkspace.state || cfsWorkspace.isFinalized) return;
    cfsWorkspace.state.prior_run_id = priorRunId || null;
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

function _onCfsBaselineScopeToggle(checked) {
    cfsWorkspace.includeNonSealedBaselines = Boolean(checked);
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
}

// --- Multi-Period Cross-Statement Formula Builder Modal ---
let cfsPeriodFormulaState = {
    targetKind: "ITEM",
    itemId: null,
    formula: "",
    evalTimer: null,
    lastSingleInsert: false,
};

function openCfsPeriodFormulaModal(targetKind, idKey) {
    const modal = document.getElementById("modal-cfs-period-formula");
    const obj = _getCfsTargetObj(targetKind, idKey);
    if (!modal || !obj) return;

    cfsPeriodFormulaState.targetKind = targetKind;
    cfsPeriodFormulaState.itemId = idKey;
    cfsPeriodFormulaState.formula = obj.period_formula || "";
    cfsPeriodFormulaState.lastSingleInsert = false;

    const titleEl = document.getElementById("cfs-pf-line-title");
    const fInput = document.getElementById("cfs-pf-formula-input");
    const priorHdr = document.getElementById("cfs-pf-prior-hdr");
    const searchCur = document.getElementById("cfs-pf-search-cur");
    const searchPrev = document.getElementById("cfs-pf-search-prev");
    if (titleEl) titleEl.textContent = targetKind === "OPENING" ? "Opening Cash — Cross-Period Formula" : (obj.title || "Line Item — Cross-Period Formula");
    if (fInput) fInput.value = cfsPeriodFormulaState.formula;
    if (searchCur) searchCur.value = "";
    if (searchPrev) searchPrev.value = "";
    if (priorHdr) {
        const pName = cfsWorkspace.state?.prior_run_period || cfsWorkspace.state?.prior_run_name;
        priorHdr.textContent = pName ? `Prior Baseline (${pName})` : "Prior Baseline (Select above first)";
    }

    modal.classList.remove("hidden");
    renderCfsPeriodFormulaLists();
    _evaluateCfsPeriodFormulaNow();
}

function closeCfsPeriodFormulaModal() {
    const modal = document.getElementById("modal-cfs-period-formula");
    if (modal) modal.classList.add("hidden");
}

function renderCfsPeriodFormulaLists() {
    const curEl = document.getElementById("cfs-pf-list-cur");
    const prevEl = document.getElementById("cfs-pf-list-prev");
    const qCur = (document.getElementById("cfs-pf-search-cur")?.value || "").trim().toLowerCase();
    const qPrev = (document.getElementById("cfs-pf-search-prev")?.value || "").trim().toLowerCase();
    const isPrevBlank = Boolean(cfsWorkspace.isFormatPreview || cfsWorkspace.contextMode === "COMPANY_PROFILE");

    const buildButtons = (scope, bsPool, plPool, q, showZeroAsDash) => {
        const rows = [];
        const appendPool = (stmtKind, label, pool) => {
            const matched = (pool || []).filter(x => !q || String(x.title || "").toLowerCase().includes(q) || String(x.tag || "").toLowerCase().includes(q));
            if (!matched.length) return;
            rows.push(`<div class="text-[10px] font-bold uppercase tracking-wider text-slate-400 px-1 pt-1.5">${label}</div>`);
            matched.forEach(item => {
                const valTxt = showZeroAsDash ? "&mdash;" : formatNum(Number(item.value || 0));
                rows.push(`
                    <button type="button" onclick="insertCfsPfLineRef('${scope}', '${stmtKind}', '${escapeHtml(item.tag)}')"
                        class="w-full text-left px-2.5 py-1.5 rounded-lg border border-slate-200 hover:border-kpmg-blue hover:bg-blue-50/50 transition flex items-center justify-between gap-2 cursor-pointer">
                        <span class="text-[11px] ${item.is_total ? 'font-bold text-kpmg-navy' : 'font-medium text-slate-700'} truncate">${escapeHtml(item.title)}</span>
                        <span class="font-mono text-[10px] text-slate-500 shrink-0">${valTxt}</span>
                    </button>
                `);
            });
        };
        appendPool("BS", "Balance Sheet", bsPool);
        appendPool("PL", "Profit &amp; Loss", plPool);
        if (!rows.length) {
            return `<div class="p-6 text-center text-xs text-slate-400">${scope === "PREV" && !cfsWorkspace.state?.prior_run_id ? "Select a Prior Baseline Run in the Cash Flow toolbar (or pick from Current lines and assign Prior later)." : "No matching lines."}</div>`;
        }
        return rows.join("");
    };

    if (curEl) {
        curEl.innerHTML = buildButtons("CUR", cfsWorkspace.bsItems, cfsWorkspace.plItems, qCur, isPrevBlank);
    }
    if (prevEl) {
        const prevBs = (cfsWorkspace.priorBsItems && cfsWorkspace.priorBsItems.length) ? cfsWorkspace.priorBsItems : cfsWorkspace.bsItems;
        const prevPl = (cfsWorkspace.priorPlItems && cfsWorkspace.priorPlItems.length) ? cfsWorkspace.priorPlItems : cfsWorkspace.plItems;
        const noPrevSelected = !cfsWorkspace.state?.prior_run_id;
        prevEl.innerHTML = buildButtons("PREV", prevBs, prevPl, qPrev, noPrevSelected);
    }
}

function insertCfsPfLineRef(scope, stmtKind, tag) {
    const token = `${scope}[${stmtKind}:${tag}]`;
    const input = document.getElementById("cfs-pf-formula-input");
    if (!input) return;
    const cur = (input.value || "").trim();
    if (!cur) {
        input.value = `=${token}`;
        cfsPeriodFormulaState.lastSingleInsert = true;
    } else {
        const pos = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
        const end = typeof input.selectionEnd === "number" ? input.selectionEnd : pos;
        const left = input.value.slice(0, pos);
        const right = input.value.slice(end);
        const needsOp = left.trim() !== "" && !/[+\-*/(,=]\s*$/.test(left);
        input.value = left + (needsOp ? ` - ${token}` : token) + right;
        cfsPeriodFormulaState.lastSingleInsert = false;
    }
    cfsPeriodFormulaState.formula = input.value;
    _evaluateCfsPeriodFormulaNow();
}

function insertCfsPfToken(tok) {
    const input = document.getElementById("cfs-pf-formula-input");
    if (!input) return;
    if (!input.value.trim()) input.value = "=";
    else if (!input.value.trim().startsWith("=")) input.value = "=" + input.value.trim();
    const pos = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
    const end = typeof input.selectionEnd === "number" ? input.selectionEnd : pos;
    input.value = input.value.slice(0, pos) + tok + input.value.slice(end);
    input.focus();
    cfsPeriodFormulaState.formula = input.value;
    _evaluateCfsPeriodFormulaNow();
}

function clearCfsPfInput() {
    const input = document.getElementById("cfs-pf-formula-input");
    if (input) input.value = "";
    cfsPeriodFormulaState.formula = "";
    _evaluateCfsPeriodFormulaNow();
}

function onCfsPeriodFormulaInput(val) {
    cfsPeriodFormulaState.formula = val;
    if (cfsPeriodFormulaState.evalTimer) clearTimeout(cfsPeriodFormulaState.evalTimer);
    cfsPeriodFormulaState.evalTimer = setTimeout(() => _evaluateCfsPeriodFormulaNow(), 150);
}

async function _evaluateCfsPeriodFormulaNow() {
    const errEl = document.getElementById("cfs-pf-error");
    const valEl = document.getElementById("cfs-pf-preview-val");
    const expr = (cfsPeriodFormulaState.formula || "").trim();
    if (!expr) {
        if (errEl) errEl.classList.add("hidden");
        if (valEl) valEl.innerHTML = "&mdash;";
        return;
    }
    if (cfsWorkspace.contextMode === "COMPANY_PROFILE") {
        if (errEl) errEl.classList.add("hidden");
        if (valEl) valEl.textContent = "Ready (Format Rule)";
        return;
    }
    try {
        const res = await fetch("/api/step7/cash-flow/evaluate-period-formula", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                prior_run_id: cfsWorkspace.state?.prior_run_id || null,
                formula: expr,
            }),
        });
        const data = await res.json();
        if (!data.success) {
            if (errEl) {
                errEl.textContent = data.error || "Invalid period formula.";
                errEl.classList.remove("hidden");
            }
            if (valEl) valEl.textContent = data.is_preview ? "Preview Mode" : "Err";
            return;
        }
        if (errEl) errEl.classList.add("hidden");
        if (valEl) valEl.textContent = formatRawAbsolute(data.display_value);
    } catch (err) {
        if (errEl) {
            errEl.textContent = String(err);
            errEl.classList.remove("hidden");
        }
    }
}

function applyCfsPeriodFormulaModal() {
    const obj = _getCfsTargetObj(cfsPeriodFormulaState.targetKind, cfsPeriodFormulaState.itemId);
    if (!obj) return;
    obj.source_type = "PERIOD_FORMULA";
    obj.period_formula = (cfsPeriodFormulaState.formula || "").trim();
    closeCfsPeriodFormulaModal();
    _paintStep7CashFlowTable(document.getElementById(cfsWorkspace.containerId || "step7-cfs-container"));
    _scheduleCfsSave(true);
}

// Additive Dashboard Navigation Bridges (never mutates existing pipeline behavior)
window.dashboardSwitchCompany = async function (companyId) {
    if (!companyId || (appStatus && companyId === appStatus.active_company_id)) return;
    try {
        const res = await fetch("/api/companies/switch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ company_id: companyId })
        });
        const data = await res.json();
        if (data.success) {
            resetRunClientCaches();
            if (typeof window.bootstrapAuthSession === "function") {
                await window.bootstrapAuthSession();
            }
            await fetchCompanies();
            await fetchStatus();
        }
    } catch (_) { }
};

window.dashboardNavigateToRunStep = async function (companyId, runId, targetStep, openHitl) {
    if (!runId) return;
    if (companyId) {
        await window.dashboardSwitchCompany(companyId);
    }
    await triggerResumeRun(runId);
    const totalSteps = getTotalPipelineSteps();
    const stepNum = Math.max(1, Math.min(totalSteps, Number(targetStep || 1)));
    switchStep(stepNum);
    if (openHitl && typeof toggleHITLDrawer === "function") {
        setTimeout(() => { try { toggleHITLDrawer(); } catch (_) { } }, 200);
    }
};
