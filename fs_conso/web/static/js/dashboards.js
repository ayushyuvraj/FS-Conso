/**
 * Enterprise Dashboards Workspace
 *
 * Harmonized 100% with the KPMG Executive White Portal Look & Feel (Step 7 & Multi-Period):
 * - Single quiet unified toolbar with Step-7 tabs + Custom ▾ dropdown + compact Ghost Icon Rail
 * - Units synced strictly with top-right navbar (#top-nav-denomination-select)
 * - True body-level Full-Screen Pop-Out (#dash-fullscreen-host)
 * - Certified Presets + N Custom Dashboards, Bento Grid Resize/Reorder, & WCAG Theme Studio
 */

(function () {
    "use strict";

    const CHART_PALETTES = {
        corporate_blue: ["#00338D", "#0091DA", "#0091DA", "#001D48", "#475569", "#64748B"],
        patina_gold: ["#0D9488", "#D4AF37", "#00338D", "#0EA5E9", "#B45309", "#64748B"],
        cvd_safe: ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00"],
        monochrome: ["#0F172A", "#334155", "#64748B", "#94A3B8", "#475569", "#CBD5E1"],
    };

    const SHORT_TAB_NAMES = {
        preset_conso_overview: "Overview",
        preset_cfo_executive: "Group CFO",
        preset_close_controller: "Command Center",
        preset_finance_controller: "Finance Controller",
        preset_audit_telemetry: "Audit & Telemetry",
        preset_portfolio_overview: "Firm Portfolio",
    };

    const PRIMARY_COMPANY_TAB_ID = "preset_close_controller";

    const state = {
        loading: false,
        scope: "COMPANY", // "COMPANY" | "PORTFOLIO"
        companyId: "",
        runId: "",
        auditVersion: 0,
        entityScope: "ALL",
        denomination: "units",
        clientSafeMode: false,
        fullscreen: false,
        customizeMode: false,
        openPopover: null, // null | "CUSTOM_TABS" | "FILTERS" | "ACTIONS"

        dashboards: [],
        portfolioDashboards: [],
        activeDashboardId: "",
        pinnedDashboardId: "",
        pinnedPortfolioId: "",
        widgetCatalog: [],
        themePresets: [],
        dataPayload: null,

        studioOpen: false,
        studioTab: "WIDGETS", // "WIDGETS" | "THEME"
        catalogSearch: "",
        createModalOpen: false,
        createForm: { name: "", description: "", templateId: "preset_cfo_executive", presetTheme: "kpmg_light", pin: false },
        editWidgetId: null,
        themeDraft: null,
        themeError: "",
        dragWidgetId: null,
        entityMatrixSearch: "",
        portfolioSearch: "",
        aiBriefByKey: {},
        statusBanner: null,
        docListenersBound: false,
    };

    function esc(val) {
        if (val === null || val === undefined) return "";
        return String(val)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function isValidHex(hex) {
        return /^#[0-9A-Fa-f]{6}$/.test(String(hex || "").trim());
    }

    function safeHex(hex, fallback) {
        const clean = String(hex || "").trim();
        return isValidHex(clean) ? clean.toUpperCase() : fallback;
    }

    function relLuminance(hex) {
        const clean = safeHex(hex, "#000000").slice(1);
        const vals = [0, 2, 4].map((i) => {
            const c = parseInt(clean.slice(i, i + 2), 16) / 255;
            return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2];
    }

    function wcagContrast(hexA, hexB) {
        if (!isValidHex(hexA) || !isValidHex(hexB)) return 1.0;
        const l1 = relLuminance(hexA);
        const l2 = relLuminance(hexB);
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    }

    function autoFixTextContrast(cardBg, canvasBg) {
        const cDark = Math.min(wcagContrast(cardBg, "#0F172A"), wcagContrast(canvasBg, "#0F172A"));
        const cLight = Math.min(wcagContrast(cardBg, "#F8FAFC"), wcagContrast(canvasBg, "#F8FAFC"));
        if (cDark >= cLight) {
            return { text_primary: "#0F172A", text_muted: "#64748B", mode: "light" };
        }
        return { text_primary: "#F8FAFC", text_muted: "#94A3B8", mode: "dark" };
    }

    function fmtNum(val, decimals = 2) {
        if (val === null || val === undefined || isNaN(val)) return "—";
        const n = Number(val);
        const absStr = Math.abs(n).toLocaleString("en-IN", {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
        });
        return n < -0.004 ? `(${absStr})` : absStr;
    }

    function fmtCompact(val) {
        if (val === null || val === undefined || isNaN(val)) return "0";
        const n = Number(val);
        const sign = n < 0 ? "-" : "";
        const abs = Math.abs(n);
        if (abs >= 1e7) return `${sign}${(abs / 1e7).toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 2 })}Cr`;
        if (abs >= 1e5) return `${sign}${(abs / 1e5).toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 2 })}L`;
        if (abs >= 1e3) return `${sign}${(abs / 1e3).toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}K`;
        return `${sign}${abs.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
    }

    function fmtKpiVal(curr, val) {
        if (val === null || val === undefined || isNaN(val)) return `${curr} —`;
        return `${curr} ${fmtNum(val)}`;
    }

    function getActiveList() {
        return state.scope === "PORTFOLIO" ? state.portfolioDashboards : state.dashboards;
    }

    function getActiveDashboard() {
        const list = getActiveList();
        return list.find((d) => d.dashboard_id === state.activeDashboardId) || list[0] || null;
    }

    function getPaletteColors(dash) {
        const pid = (dash && dash.theme && dash.theme.chart_palette) || "corporate_blue";
        const base = CHART_PALETTES[pid] || CHART_PALETTES.corporate_blue;
        if (dash && dash.theme && isValidHex(dash.theme.primary_accent)) {
            return [safeHex(dash.theme.primary_accent, base[0]), safeHex(dash.theme.secondary_accent, base[1]), ...base.slice(2)];
        }
        return base;
    }

    function pickSafeTheme(raw) {
        const src = raw && typeof raw === "object" ? raw : {};
        return {
            preset_id: String(src.preset_id || "kpmg_light"),
            mode: src.mode === "dark" ? "dark" : "light",
            canvas_bg: safeHex(src.canvas_bg, "#FFFFFF"),
            card_bg: safeHex(src.card_bg, "#FFFFFF"),
            text_primary: safeHex(src.text_primary, "#0F172A"),
            text_muted: safeHex(src.text_muted, "#64748B"),
            primary_accent: safeHex(src.primary_accent, "#00338D"),
            secondary_accent: safeHex(src.secondary_accent, "#0091DA"),
            border_color: safeHex(src.border_color, "#E2E8F0"),
            chart_palette: CHART_PALETTES[src.chart_palette] ? src.chart_palette : "corporate_blue",
        };
    }

    function showBanner(type, text) {
        state.statusBanner = { type, text: String(text || "") };
        render();
        if (type === "success") {
            setTimeout(() => {
                if (state.statusBanner && state.statusBanner.text === text) {
                    state.statusBanner = null;
                    render();
                }
            }, 3000);
        }
    }

    function getAvailableCompanies() {
        if (typeof availableCompanies !== "undefined" && Array.isArray(availableCompanies) && availableCompanies.length) {
            return availableCompanies;
        }
        return [];
    }

    function resolveInitialCompanyId() {
        const comps = getAvailableCompanies();
        if (typeof appStatus !== "undefined" && appStatus && appStatus.active_company_id) {
            return appStatus.active_company_id;
        }
        if (state.companyId && comps.some((c) => c.company_id === state.companyId)) {
            return state.companyId;
        }
        return comps.length ? comps[0].company_id : "";
    }

    function syncTopNavbarHeader() {
        if (typeof activeNavSection === "undefined" || activeNavSection !== "DASHBOARDS") return;
        const dispPeriod = document.getElementById("disp-period");
        const dispCurr = document.getElementById("disp-curr");
        const topDenomSelect = document.getElementById("top-nav-denomination-select");
        const d = state.dataPayload || {};
        if (state.scope === "PORTFOLIO") {
            if (dispPeriod) dispPeriod.textContent = "Portfolio";
            if (dispCurr) dispCurr.textContent = "Multi-Curr";
        } else {
            const runDate = (d.active_run && d.active_run.run_date) || (d.company && d.company.current_period) || "No Run";
            const curr = (d.company && d.company.reporting_currency) || "—";
            if (dispPeriod) dispPeriod.textContent = typeof formatDateOnly === "function" && d.active_run ? formatDateOnly(runDate) : runDate;
            if (dispCurr) dispCurr.textContent = curr;
        }
        if (topDenomSelect) {
            topDenomSelect.disabled = false;
            topDenomSelect.value = state.denomination || "units";
            topDenomSelect.title = "Display Presentation Denomination";
        }
    }

    async function apiFetch(url, opts = {}) {
        const res = await fetch(url, opts);
        let data = {};
        try {
            data = await res.json();
        } catch (_) {
            data = {};
        }
        if (!res.ok) {
            throw new Error(data.detail || data.error || `HTTP ${res.status}`);
        }
        return data;
    }

    async function loadDashboardsList(preserveActiveId = true) {
        const qs = state.companyId ? `?company_id=${encodeURIComponent(state.companyId)}` : "";
        const res = await apiFetch(`/api/dashboards${qs}`);
        state.dashboards = Array.isArray(res.dashboards) ? res.dashboards : [];
        state.portfolioDashboards = Array.isArray(res.portfolio_dashboards) ? res.portfolio_dashboards : [];
        state.pinnedDashboardId = res.pinned_dashboard_id || "";
        state.pinnedPortfolioId = res.pinned_portfolio_id || "";
        state.widgetCatalog = Array.isArray(res.widget_catalog) ? res.widget_catalog : [];
        state.themePresets = Array.isArray(res.theme_presets) ? res.theme_presets : [];

        if (!state.companyId && state.scope === "COMPANY") {
            state.scope = "PORTFOLIO";
        }

        const activeList = getActiveList();
        const exists = preserveActiveId && activeList.some((d) => d.dashboard_id === state.activeDashboardId);
        if (!exists) {
            const pinnedId = state.scope === "PORTFOLIO" ? state.pinnedPortfolioId : state.pinnedDashboardId;
            state.activeDashboardId = pinnedId || (activeList[0] ? activeList[0].dashboard_id : "");
        }
        const activeDash = getActiveDashboard();
        if (activeDash) {
            state.themeDraft = pickSafeTheme(activeDash.theme);
        }
    }

    async function loadDashboardData() {
        const params = new URLSearchParams();
        params.set("scope", state.scope);
        if (state.scope === "COMPANY" && state.companyId) {
            params.set("company_id", state.companyId);
            if (state.runId) params.set("run_id", state.runId);
            params.set("audit_version", String(state.auditVersion || 0));
            params.set("entity_scope", state.entityScope || "ALL");
            params.set("denomination", state.denomination || "units");
        }
        params.set("client_safe_mode", state.clientSafeMode ? "true" : "false");
        const data = await apiFetch(`/api/dashboards/data?${params.toString()}`);
        state.dataPayload = data;
        if (state.scope === "COMPANY" && data && data.company_found) {
            if (data.active_run && data.active_run.run_id && !state.runId) {
                state.runId = data.active_run.run_id;
            }
            if (typeof data.audit_version === "number") {
                state.auditVersion = data.audit_version;
            }
            if (data.entity_scope) {
                state.entityScope = data.entity_scope;
            }
        }
        syncTopNavbarHeader();
    }

    async function refreshAll(preserveActiveDash = true) {
        state.loading = true;
        render();
        try {
            if (!state.companyId) {
                state.companyId = resolveInitialCompanyId();
            }
            await loadDashboardsList(preserveActiveDash);
            await loadDashboardData();
        } catch (err) {
            showBanner("error", err.message || "Failed to load dashboard workspace.");
        } finally {
            state.loading = false;
            render();
        }
    }

    async function saveActiveDashboardPatch(patch) {
        const dash = getActiveDashboard();
        if (!dash || dash.is_certified) return;
        const qs = new URLSearchParams({ scope: dash.scope });
        if (dash.scope === "COMPANY" && state.companyId) qs.set("company_id", state.companyId);
        const body = { company_id: dash.scope === "COMPANY" ? state.companyId : null, ...patch };
        try {
            const res = await apiFetch(`/api/dashboards/${encodeURIComponent(dash.dashboard_id)}?${qs.toString()}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            const updated = res.dashboard;
            if (updated) {
                const list = getActiveList();
                const idx = list.findIndex((d) => d.dashboard_id === updated.dashboard_id);
                if (idx >= 0) list[idx] = updated;
                state.themeDraft = pickSafeTheme(updated.theme);
            }
            render();
        } catch (err) {
            showBanner("error", err.message || "Could not save dashboard changes.");
        }
    }

    // ------------------------------------------------------------------
    // SVG Visualization Helpers
    // ------------------------------------------------------------------
    function renderComboTrendSvg(points, palette) {
        if (!points || points.length === 0) {
            return `<div class="flex-1 flex flex-col items-center justify-center text-center p-4">
                <p class="text-xs font-medium dash-muted">No completed consolidation runs yet to chart multi-run trends.</p>
            </div>`;
        }
        const W = 560;
        const H = 198;
        const padL = 74;
        const padR = 24;
        const padT = 22;
        const padB = 30;
        const plotW = W - padL - padR;
        const plotH = H - padT - padB;

        const maxRev = Math.max(1, ...points.map((p) => Math.abs(Number(p.revenue || 0))));
        const patVals = points.map((p) => Number(p.pat || 0));
        const minPat = Math.min(0, ...patVals);
        const maxPat = Math.max(1, ...patVals);
        const patSpan = Math.max(1, maxPat - minPat);

        const slotW = plotW / points.length;
        const barW = Math.min(42, Math.max(16, slotW * 0.5));
        const barCol = palette[0] || "#00338D";
        const lineCol = palette[1] || "#0091DA";

        const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padT + plotH * (1 - t);
            const lbl = fmtCompact(maxRev * t);
            return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--dash-border)" stroke-dasharray="3 3" stroke-width="1"/>
                    <text x="${padL - 8}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="var(--dash-muted)" font-size="9.5" font-family="JetBrains Mono, monospace">${esc(lbl)}</text>`;
        }).join("");

        const bars = points.map((p, i) => {
            const rev = Math.max(0, Number(p.revenue || 0));
            const h = (rev / maxRev) * plotH;
            const x = padL + i * slotW + (slotW - barW) / 2;
            const y = padT + plotH - h;
            const lbl = String(p.label || "").slice(0, 10);
            return `<g>
                <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, h).toFixed(1)}" rx="4" fill="${esc(barCol)}" opacity="0.88">
                    <title>${esc(p.run_name)}: Revenue ${esc(fmtNum(p.revenue))} | PAT ${esc(fmtNum(p.pat))}</title>
                </rect>
                <text x="${(x + barW / 2).toFixed(1)}" y="${(y - 5).toFixed(1)}" text-anchor="middle" fill="var(--dash-text)" font-size="8.5" font-weight="600" font-family="JetBrains Mono, monospace">${esc(fmtCompact(p.revenue))}</text>
                <text x="${(x + barW / 2).toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="var(--dash-muted)" font-size="9.5">${esc(lbl)}</text>
            </g>`;
        }).join("");

        const lineCoords = points.map((p, i) => {
            const x = padL + i * slotW + slotW / 2;
            const y = padT + plotH - ((Number(p.pat || 0) - minPat) / patSpan) * plotH;
            return { x, y, pat: p.pat, name: p.run_name };
        });

        const pathD = lineCoords.map((pt, i) => `${i === 0 ? "M" : "L"}${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`).join(" ");
        const dots = lineCoords.map((pt) =>
            `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="4" fill="${esc(lineCol)}" stroke="var(--dash-card)" stroke-width="2">
                <title>${esc(pt.name)} PAT: ${esc(fmtNum(pt.pat))}</title>
            </circle>`
        ).join("");

        return `<div class="flex flex-col flex-1 min-h-0">
            <div class="flex items-center justify-end gap-4 text-[11px] mb-1">
                <span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-sm inline-block" style="background:${esc(barCol)}"></span>Revenue</span>
                <span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full inline-block" style="background:${esc(lineCol)}"></span>Net Profit (PAT)</span>
            </div>
            <svg viewBox="0 0 ${W} ${H}" class="w-full h-full max-h-[225px]" preserveAspectRatio="xMidYMid meet">
                ${gridLines}
                ${bars}
                ${lineCoords.length > 1 ? `<path d="${pathD}" fill="none" stroke="${esc(lineCol)}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>` : ""}
                ${dots}
            </svg>
        </div>`;
    }

    function renderDonutSvg(segments, centerTop, centerBottom) {
        const total = segments.reduce((acc, s) => acc + Math.max(0, Number(s.value || 0)), 0);
        if (total <= 0) {
            return `<div class="flex-1 flex items-center justify-center text-xs dash-muted">Awaiting statement balances</div>`;
        }
        const R = 52;
        const C = 2 * Math.PI * R;
        let offset = 0;
        const arcs = segments.map((seg) => {
            const val = Math.max(0, Number(seg.value || 0));
            const len = (val / total) * C;
            const dash = `${len.toFixed(2)} ${(C - len).toFixed(2)}`;
            const el = `<circle cx="72" cy="72" r="${R}" fill="none" stroke="${esc(seg.color)}" stroke-width="18"
                stroke-dasharray="${dash}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 72 72)">
                <title>${esc(seg.label)}: ${esc(fmtNum(seg.value))}</title>
            </circle>`;
            offset += len;
            return el;
        }).join("");

        return `<div class="flex items-center gap-4 flex-1 min-h-0">
            <svg viewBox="0 0 144 144" class="w-32 h-32 flex-shrink-0">
                <circle cx="72" cy="72" r="${R}" fill="none" stroke="var(--dash-border)" stroke-width="18"/>
                ${arcs}
                <text x="72" y="68" text-anchor="middle" fill="var(--dash-muted)" font-size="9.5" font-weight="600">${esc(centerTop)}</text>
                <text x="72" y="84" text-anchor="middle" fill="var(--dash-text)" font-size="11.5" font-weight="700" font-family="JetBrains Mono, monospace">${esc(centerBottom)}</text>
            </svg>
            <div class="flex-1 space-y-2 min-w-0">
                ${segments.map((seg) => {
                    const pct = total > 0 ? ((Math.max(0, seg.value) / total) * 100).toFixed(1) : "0.0";
                    return `<div class="flex items-center justify-between text-xs gap-2">
                        <span class="flex items-center gap-1.5 truncate"><span class="w-2.5 h-2.5 rounded-sm flex-shrink-0" style="background:${esc(seg.color)}"></span><span class="truncate">${esc(seg.label)}</span></span>
                        <span class="dash-num font-semibold flex-shrink-0">${esc(pct)}%</span>
                    </div>`;
                }).join("")}
            </div>
        </div>`;
    }

    function renderScoreRingSvg(score, passed, accent) {
        const s = Math.max(0, Math.min(100, Number(score || 0)));
        const R = 36;
        const C = 2 * Math.PI * R;
        const fill = (s / 100) * C;
        const ringColor = s >= 95 ? (accent || "#00338D") : (s >= 75 ? "#D97706" : accent);
        return `<svg viewBox="0 0 92 92" class="w-20 h-20 flex-shrink-0">
            <circle cx="46" cy="46" r="${R}" fill="none" stroke="var(--dash-border)" stroke-width="8"/>
            <circle cx="46" cy="46" r="${R}" fill="none" stroke="${esc(ringColor)}" stroke-width="8" stroke-linecap="round"
                stroke-dasharray="${fill.toFixed(1)} ${(C - fill).toFixed(1)}" transform="rotate(-90 46 46)"/>
            <text x="46" y="44" text-anchor="middle" fill="var(--dash-text)" font-size="16" font-weight="700" font-family="JetBrains Mono, monospace">${esc(s.toFixed(0))}</text>
            <text x="46" y="57" text-anchor="middle" fill="var(--dash-muted)" font-size="8.5">${passed ? "PASSED" : "/ 100"}</text>
        </svg>`;
    }

    // ------------------------------------------------------------------
    // Widget Renderers
    // ------------------------------------------------------------------
    function renderWidgetBody(widget, dash) {
        const d = state.dataPayload || {};
        const palette = getPaletteColors(dash);
        const type = widget.widget_type;
        const curr = (d.company && d.company.reporting_currency) || "";
        const denomLbl = d.denomination_label && d.denomination !== "units" ? ` (${d.denomination_label})` : "";

        if (type === "portfolio_kpis") {
            const pk = d.portfolio_kpis || {};
            const tiles = [
                { label: "Active Clients", val: fmtNum(pk.total_clients || 0, 0), sub: `${pk.total_runs || 0} total runs` },
                { label: "Completed Runs", val: fmtNum(pk.completed_runs || 0, 0), sub: `${pk.audit_locked_runs || 0} audit-locked` },
                { label: "Open Blockers", val: fmtNum(pk.total_open_blockers || 0, 0), sub: `${pk.clients_with_blockers || 0} clients needing action`, alert: (pk.total_open_blockers || 0) > 0 },
            ];
            if (!state.clientSafeMode) {
                tiles.push({ label: "Portfolio AI Spend", val: `$${Number(pk.total_cost_usd || 0).toFixed(4)}`, sub: `₹${fmtNum(pk.total_cost_inr || 0, 2)} · ${fmtNum(pk.total_tokens || 0, 0)} tok` });
            }
            return `<div class="grid grid-cols-2 lg:grid-cols-4 gap-3 my-auto">
                ${tiles.map((t) => `<div class="p-3 dash-subtile">
                    <div class="text-[11px] font-medium dash-muted">${esc(t.label)}</div>
                    <div class="text-xl font-bold dash-num mt-0.5" style="${t.alert ? "color:#EF4444" : ""}">${esc(t.val)}</div>
                    <div class="text-[10.5px] dash-muted mt-0.5">${esc(t.sub)}</div>
                </div>`).join("")}
            </div>`;
        }

        if (type === "portfolio_clients_table") {
            const clients = (d.clients || []).filter((c) => {
                if (!state.portfolioSearch) return true;
                const q = state.portfolioSearch.toLowerCase();
                return String(c.company_name || "").toLowerCase().includes(q) || String(c.company_code || "").toLowerCase().includes(q);
            });
            return `<div class="flex items-center justify-between gap-2 mb-2">
                <input type="text" data-dash-input="portfolioSearch" data-dash-filter-target="dash-portfolio-tbody" value="${esc(state.portfolioSearch)}" placeholder="Filter client engagements..."
                    class="px-2.5 py-1 text-xs rounded border w-56 focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-subcard);color:var(--dash-text)"/>
                <span class="text-[11px] dash-muted" data-dash-filter-count="dash-portfolio-tbody">${esc(clients.length)} clients</span>
            </div>
            <div class="dash-scroll-area">
                <table class="dash-table">
                    <thead><tr>
                        <th>Client</th><th>Entities</th><th>Latest Run</th><th>Period</th><th>Status</th><th class="text-right">Blockers</th><th class="text-right">Score</th>
                        ${state.clientSafeMode ? "" : `<th class="text-right">AI Cost</th>`}
                        <th></th>
                    </tr></thead>
                    <tbody id="dash-portfolio-tbody">
                        ${clients.length ? clients.map((c) => `<tr class="dash-clickable-row" data-dash-filter-text="${esc(`${c.company_name || ""} ${c.company_code || ""}`.toLowerCase())}" data-dash-action="open-client" data-company-id="${esc(c.company_id)}">
                            <td><div class="font-semibold">${esc(c.company_name)}</div><div class="text-[10px] dash-num dash-muted">${esc(c.company_code)} · ${esc(c.reporting_currency)}</div></td>
                            <td class="dash-num">${esc(c.entity_count)}</td>
                            <td>${esc(c.latest_run_name)}</td>
                            <td class="dash-num">${esc(c.latest_period)}</td>
                            <td><span class="text-[11px] font-semibold" style="color:${c.latest_status === "FINALIZED" || c.latest_status === "COMPLETED" ? "var(--dash-accent)" : (c.latest_status === "HALTED" ? "#DC2626" : "#D97706")}">${esc(c.latest_status)}</span></td>
                            <td class="text-right dash-num font-semibold" style="color:${c.open_blockers > 0 ? "#DC2626" : "var(--dash-muted)"}">${esc(c.open_blockers)}</td>
                            <td class="text-right dash-num">${c.teacher_score ? esc(c.teacher_score) : "—"}</td>
                            ${state.clientSafeMode ? "" : `<td class="text-right dash-num text-[11px]">$${Number(c.ai_cost_usd || 0).toFixed(4)}</td>`}
                            <td class="text-right"><button type="button" class="px-2 py-0.5 rounded text-[11px] font-semibold dash-accent-bg">Open →</button></td>
                        </tr>`).join("") : `<tr><td colspan="9" class="text-center py-6 dash-muted">No client profiles matched.</td></tr>`}
                    </tbody>
                </table>
            </div>`;
        }

        if (type === "custom_note_card") {
            const body = (widget.options && widget.options.markdown_body) || "Use Actions → Edit Layout to add CFO commentary, board notes, or close reminders.";
            return `<div class="flex-1 overflow-y-auto text-xs leading-relaxed whitespace-pre-wrap">${esc(body)}</div>`;
        }

        if (!d.company_found) {
            return `<div class="flex-1 flex flex-col items-center justify-center text-center p-4 space-y-2">
                <p class="text-xs dash-muted">${esc(d.notice || "Select or create a Company Profile to populate live metrics.")}</p>
                <button type="button" data-dash-action="go-companies" class="px-3 py-1.5 rounded text-xs font-semibold dash-accent-bg btn-tactile">Go to Company Profile</button>
            </div>`;
        }

        const k = d.kpis || {};
        const pre = d.pre_audit_kpis || null;
        const ck = d.close_kpis || {};
        const exc = d.exceptions || {};
        const deliv = d.deliverables || {};
        const ca = d.close_automation || {};
        const gw = d.goodwill_summary || {};
        const ar = d.audit_readiness || {};
        const vm = d.audit_version_meta || {};

        if (type === "command_hero_strip") {
            const pbtMargin = k.revenue ? ((k.pbt / k.revenue) * 100).toFixed(1) : "0.0";
            const patMargin = k.revenue ? ((k.pat / k.revenue) * 100).toFixed(1) : "0.0";
            const revStr = fmtKpiVal(curr, k.revenue);
            const patStr = fmtKpiVal(curr, k.pat);
            const assetsStr = fmtKpiVal(curr, k.total_assets);
            const pct = Number(ck.overall_completion_pct || 0);
            const score = Number(ar.teacher_score || 0);
            const sealLabel = ar.is_audit_locked ? "Audit-Locked" : (ar.is_finalized ? "Finalized" : (vm.label || "Working"));
            const tel = d.telemetry || {};
            const totalMs = Number(ca.total_latency_ms || tel.total_latency_ms || 0);
            const speedTxt = totalMs >= 1000 ? `${(totalMs / 1000).toFixed(2)}s` : `${Math.round(totalMs)}ms`;

            const szCls = (s) => (s.length > 16 ? "text-xs lg:text-[13px]" : "text-sm lg:text-[15px]");
            const heroTiles = [
                {
                    lbl: `Revenue${denomLbl}`,
                    val: revStr,
                    sub: k.has_statements ? `PBT Margin ${pbtMargin}%` : "Awaiting Statements",
                    subColor: "var(--dash-muted)",
                },
                {
                    lbl: `Net Profit (PAT)${denomLbl}`,
                    val: patStr,
                    sub: k.has_statements ? `Margin ${patMargin}% · NCI ${fmtNum(k.pat_nci || 0)}` : "Awaiting Statements",
                    subColor: "var(--dash-muted)",
                },
                {
                    lbl: `Balance Sheet Tie-Out${denomLbl}`,
                    val: assetsStr,
                    sub: k.has_statements ? (k.is_balanced ? "BS Balanced (0.00)" : `Variance ${fmtNum(k.balance_variance)}`) : "Pending Step 6/7",
                    subColor: k.is_balanced ? "#0D9488" : (k.has_statements ? "#DC2626" : "var(--dash-muted)"),
                },
                {
                    lbl: "Perimeter Close",
                    val: `${ck.consolidated_entities || 0} / ${ck.total_entities || 0} Entities`,
                    sub: `${pct}% Complete · ${exc.total_open || 0} Blockers`,
                    subColor: (exc.total_open || 0) > 0 ? "#D97706" : "var(--dash-accent)",
                },
                {
                    lbl: "Audit Quality & Seal",
                    val: `${score.toFixed(0)} / 100`,
                    sub: `${sealLabel} · ${vm.label || "Pre-Audit"}`,
                    subColor: score >= 95 ? "#0D9488" : (score >= 75 ? "#D97706" : "var(--dash-muted)"),
                },
                state.clientSafeMode || !d.telemetry
                    ? {
                        lbl: "Automation & Speed",
                        val: `${ca.touchless_pct || 0}% Touchless`,
                        sub: `Close Run Speed: ${speedTxt}`,
                        subColor: "var(--dash-accent)",
                    }
                    : {
                        lbl: "AI Run Spend & Speed",
                        val: `${tel.cost_inr_formatted || "₹0.00"} · ${tel.cost_usd_formatted || "$0.00"}`,
                        sub: `${fmtNum(tel.total_tokens || 0, 0)} tok · ${speedTxt}`,
                        subColor: "var(--dash-muted)",
                    },
            ];

            return `<div class="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2.5 my-auto">
                ${heroTiles.map((t) => `<div class="p-2.5 dash-subtile min-w-0">
                    <div class="text-[10.5px] font-medium dash-muted truncate">${esc(t.lbl)}</div>
                    <div class="${szCls(t.val)} font-bold dash-num mt-0.5 truncate" title="${esc(t.val)}">${esc(t.val)}</div>
                    <div class="text-[10px] font-semibold mt-0.5 truncate" style="color:${t.subColor}" title="${esc(t.sub)}">${esc(t.sub)}</div>
                </div>`).join("")}
            </div>`;
        }

        if (type === "stage_cost_roi_card") {
            const stages = (!state.clientSafeMode && d.telemetry && Array.isArray(d.telemetry.step_latencies))
                ? d.telemetry.step_latencies
                : (ca.stage_modes || []);
            const prov = d.provenance || null;
            const tel = d.telemetry || null;

            return `<div class="flex flex-col flex-1 min-h-0 gap-2.5">
                <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 flex-shrink-0">
                    <div class="p-2 dash-subtile">
                        <div class="text-[10px] dash-muted">Touchless Close</div>
                        <div class="text-sm font-bold dash-num" style="color:var(--dash-accent)">${esc(ca.touchless_pct || 0)}%</div>
                    </div>
                    ${prov ? `
                        <div class="p-2 dash-subtile">
                            <div class="text-[10px] dash-muted">Deterministic Match</div>
                            <div class="text-sm font-bold dash-num">${esc(prov.deterministic_pct)}% <span class="text-[10px] font-normal dash-muted">(${esc(prov.deterministic_count)}${prov.prior_user_applied_count ? ` · ${esc(prov.prior_user_applied_count)} rule` : ""})</span></div>
                        </div>
                        <div class="p-2 dash-subtile">
                            <div class="text-[10px] dash-muted">AI Agent</div>
                            <div class="text-sm font-bold dash-num">${esc(prov.ai_agent_pct)}% <span class="text-[10px] font-normal dash-muted">(${esc(prov.ai_agent_count)})</span></div>
                        </div>
                        <div class="p-2 dash-subtile">
                            <div class="text-[10px] dash-muted">Total Spend (${esc((tel && tel.model) || "Gemini")})</div>
                            <div class="text-sm font-bold dash-num">${esc((tel && tel.cost_inr_formatted) || "₹0.00")} <span class="text-[10px] font-normal dash-muted">(${esc((tel && tel.cost_usd_formatted) || "$0.00")})</span></div>
                        </div>
                    ` : `
                        <div class="p-2 dash-subtile col-span-3 flex items-center justify-between">
                            <div>
                                <div class="text-[10px] dash-muted">Presentation Mode</div>
                                <div class="text-xs font-semibold">Client-Safe Active (Internal AI token &amp; billing hidden)</div>
                            </div>
                            <span class="text-xs font-bold dash-num" style="color:var(--dash-accent)">${esc(Math.round(ca.total_latency_ms || 0))} ms</span>
                        </div>
                    `}
                </div>
                <div class="dash-scroll-area">
                    <table class="dash-table">
                        <thead><tr>
                            <th>Stage</th><th>Execution Mode</th><th class="text-right">Latency</th>
                            ${!state.clientSafeMode ? `<th class="text-right">Tokens</th><th class="text-right">Cost (₹ / $)</th>` : ""}
                            <th>Status</th>
                        </tr></thead>
                        <tbody>
                            ${stages.length ? stages.map((st) => {
                                const isHybrid = st.execution_mode === "HYBRID" || st.execution_mode === "AI_AGENT";
                                const stepPrefix = st.step_number ? `Step ${st.step_number} · ` : "";
                                const msTxt = Number(st.execution_time_ms || 0) >= 1000
                                    ? `${(Number(st.execution_time_ms || 0) / 1000).toFixed(2)}s`
                                    : `${Math.round(st.execution_time_ms || 0)}ms`;
                                return `<tr>
                                    <td class="font-semibold">${esc(stepPrefix)}${esc(st.label)}</td>
                                    <td><span class="text-[10.5px] font-semibold" style="color:${isHybrid ? "var(--dash-accent-2)" : "var(--dash-accent)"}">${isHybrid ? "Hybrid (Rules + AI)" : "Deterministic Rules"}</span></td>
                                    <td class="text-right dash-num">${esc(msTxt)}</td>
                                    ${!state.clientSafeMode ? `<td class="text-right dash-num">${esc(fmtNum(st.total_tokens || 0, 0))}</td><td class="text-right dash-num font-semibold">${esc(st.cost_inr_formatted || "₹0.00")} <span class="text-[10px] dash-muted font-normal">(${esc(st.cost_usd_formatted || "$0.00")})</span></td>` : ""}
                                    <td><span class="text-[10.5px] font-semibold" style="color:${st.status === "SUCCESS" ? "#0D9488" : (st.status === "BLOCKED" || st.status === "WARNING" ? "#D97706" : "var(--dash-muted)")}">${esc(st.status || "PENDING")}</span></td>
                                </tr>`;
                            }).join("") : `<tr><td colspan="${state.clientSafeMode ? 4 : 6}" class="text-center py-4 dash-muted">Execute a run to capture stage-by-stage telemetry.</td></tr>`}
                        </tbody>
                    </table>
                </div>
            </div>`;
        }

        if (type === "audit_deliverables_card") {
            const pillars = ar.pillars || {};
            const pillarKeys = Object.keys(pillars);
            const delivItems = [
                { label: "BS & P&L", ready: deliv.bs_pl_ready && deliv.bs_balanced, warn: deliv.bs_pl_ready && !deliv.bs_balanced, step: 7 },
                { label: "Cash Flow", ready: deliv.cash_flow_ready, step: 7 },
                { label: "SOCIE", ready: deliv.socie_ready, step: 7 },
                { label: `Notes (${deliv.notes_configured_count || 0})`, ready: (deliv.notes_configured_count || 0) > 0, step: 7 },
                { label: "Adjustments", ready: deliv.goodwill_ready, step: 5 },
                { label: "Formula .xlsx", ready: deliv.excel_ready, step: 7 },
            ];
            return `<div class="flex flex-col justify-between flex-1 min-h-0 gap-2.5">
                <div class="flex items-center gap-3">
                    ${renderScoreRingSvg(ar.teacher_score || 0, ar.passed, palette[0])}
                    <div class="min-w-0 flex-1 space-y-1 text-xs">
                        <div class="font-semibold truncate">${ar.is_audit_locked ? `Audit-Locked by ${esc(ar.audit_locked_by || "Partner")}` : (ar.is_finalized ? "Finalized Baseline" : "Working Consolidation")}</div>
                        <div class="text-[11px] dash-muted truncate">${esc(vm.label || "Pre-Audit")} · ${esc(vm.entry_count || 0)} JEs · Net P&L ${esc(curr)} ${esc(fmtNum(vm.net_pnl_impact || 0))}</div>
                        <div class="text-[10.5px] dash-muted truncate">${esc(ar.audit_trail_count || 0)} trail events · ${esc(ar.comment_count || 0)} review notes</div>
                    </div>
                </div>
                <div class="grid grid-cols-2 gap-1.5">
                    ${pillarKeys.length ? pillarKeys.map((pk) => {
                        const val = Number(pillars[pk] || 0);
                        return `<div class="p-1.5 dash-subtile">
                            <div class="flex justify-between text-[10px]"><span class="truncate capitalize dash-muted">${esc(pk.replace(/_/g, " "))}</span><span class="dash-num font-bold">${esc(val)}/25</span></div>
                            <div class="w-full h-1.5 rounded-full mt-1" style="background:var(--dash-border)"><div class="h-full rounded-full" style="width:${Math.min(100, (val / 25) * 100)}%;background:${esc(palette[0])}"></div></div>
                        </div>`;
                    }).join("") : `<div class="col-span-2 p-2 dash-subtile text-[11px] dash-muted">StrictTeacherAuditor evaluates all 4 pillars upon Step 7 completion.</div>`}
                </div>
                <div>
                    <div class="text-[10px] font-bold uppercase tracking-wider dash-muted mb-1">Statutory Deliverable Pack</div>
                    <div class="grid grid-cols-3 gap-1.5">
                        ${delivItems.map((it) => {
                            const dotCol = it.ready ? "#0D9488" : (it.warn ? "#D97706" : "#94A3B8");
                            return `<button type="button" data-dash-action="jump-step" data-step="${esc(it.step)}"
                                class="px-2 py-1 dash-subtile flex items-center gap-1.5 text-[10.5px] font-semibold truncate btn-tactile cursor-pointer">
                                <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:${dotCol}"></span>
                                <span class="truncate">${esc(it.label)}</span>
                            </button>`;
                        }).join("")}
                    </div>
                </div>
            </div>`;
        }

        if (type === "consolidation_adjustments_card") {
            const ic = d.ic_summary || {};
            const frows = d.fctr_rows || [];
            return `<div class="flex flex-col justify-between flex-1 min-h-0 gap-2.5">
                <div class="space-y-1.5">
                    <div class="text-[10px] font-bold uppercase tracking-wider dash-muted">Intercompany Eliminations (Ind AS 110)</div>
                    <div class="grid grid-cols-3 gap-1.5">
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">Matched</div><div class="text-sm font-bold dash-num" style="color:var(--dash-accent)">${esc(ic.matched_count || 0)}</div></div>
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">Warn</div><div class="text-sm font-bold dash-num" style="color:#D97706">${esc(ic.tolerance_warning_count || 0)}</div></div>
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">Exceptions</div><div class="text-sm font-bold dash-num" style="color:${(ic.exception_count || 0) > 0 ? "#DC2626" : "var(--dash-text)"}">${esc(ic.exception_count || 0)}</div></div>
                    </div>
                    <div class="flex items-center justify-between text-[10.5px] dash-muted">
                        <span>Eliminated: <strong class="dash-num" style="color:var(--dash-text)">${esc(curr)} ${esc(fmtNum(ic.total_eliminated || 0))}</strong></span>
                        <span>Var: <strong class="dash-num" style="color:${Math.abs(ic.total_uneliminated_variance || 0) > 0.01 ? "#DC2626" : "#0D9488"}">${esc(fmtNum(ic.total_uneliminated_variance || 0))}</strong></span>
                    </div>
                </div>
                <div class="space-y-1.5 pt-2 border-t" style="border-color:var(--dash-border)">
                    <div class="text-[10px] font-bold uppercase tracking-wider dash-muted">Acquisition &amp; NCI (Ind AS 103)</div>
                    <div class="grid grid-cols-2 gap-1.5">
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">Goodwill</div><div class="text-xs font-bold dash-num truncate">${esc(curr)} ${esc(fmtNum(gw.total_goodwill || 0))}</div></div>
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">Capital Reserve</div><div class="text-xs font-bold dash-num truncate">${esc(curr)} ${esc(fmtNum(gw.total_capital_reserve || 0))}</div></div>
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">NCI Equity</div><div class="text-xs font-bold dash-num truncate">${esc(curr)} ${esc(fmtNum(gw.total_nci_equity || 0))}</div></div>
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">PAT (NCI)</div><div class="text-xs font-bold dash-num truncate">${esc(curr)} ${esc(fmtNum(k.pat_nci || 0))}</div></div>
                    </div>
                </div>
                <div class="pt-2 border-t text-[10.5px] flex items-center justify-between" style="border-color:var(--dash-border)">
                    <span class="dash-muted">FX Translation (Ind AS 21)</span>
                    ${frows.length
                        ? `<span class="font-semibold dash-num">${esc(frows.length)} FX entit${frows.length === 1 ? "y" : "ies"} · FCTR ${esc(fmtNum(frows.reduce((a, r) => a + Number(r.fctr_plug || 0), 0)))}</span>`
                        : `<span class="dash-muted font-medium">Domestic Currency (${esc(curr)}) — Zero FCTR</span>`}
                </div>
            </div>`;
        }

        if (type === "kpi_strip_financials") {
            const pbtMargin = k.revenue ? ((k.pbt / k.revenue) * 100).toFixed(1) : "0.0";
            const patMargin = k.revenue ? ((k.pat / k.revenue) * 100).toFixed(1) : "0.0";
            const eqLiabTot = Number(k.total_equity || 0) + Number(k.total_liabilities || 0);
            const eqPct = eqLiabTot > 0 ? ((Number(k.total_equity || 0) / eqLiabTot) * 100).toFixed(1) : "0.0";
            const cashPct = k.total_assets ? ((Number(k.cash || 0) / Number(k.total_assets || 1)) * 100).toFixed(1) : "0.0";

            const cards = [
                { lbl: "Revenue", val: k.revenue, delta: pre ? k.revenue - pre.revenue : null, sub: k.has_statements ? `PBT Margin ${pbtMargin}%` : "Awaiting Statements" },
                { lbl: "Profit Before Tax", val: k.pbt, delta: pre ? k.pbt - pre.pbt : null, sub: k.has_statements ? `Tax ${fmtNum(k.tax_expense)}` : "—" },
                { lbl: "Net Profit (PAT)", val: k.pat, delta: pre ? k.pat - pre.pat : null, sub: k.has_statements ? `Margin ${patMargin}% · NCI ${fmtNum(k.pat_nci)}` : "—" },
                { lbl: "Total Assets", val: k.total_assets, delta: pre ? k.total_assets - pre.total_assets : null, sub: k.has_statements ? (k.is_balanced ? "BS Balanced" : `Tie-out Var ${fmtNum(k.balance_variance)}`) : "—" },
                { lbl: "Equity & Liabilities", val: k.total_equity_and_liabilities, sub: k.has_statements ? `Equity ${eqPct}% · ${fmtNum(k.total_equity)}` : "—" },
                { lbl: "Cash & Equivalents", val: k.cash, sub: k.has_statements ? `${cashPct}% of Total Assets` : "—" },
            ];
            return `<div class="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2.5 my-auto">
                ${cards.map((c) => {
                    const hasDelta = c.delta !== null && Math.abs(c.delta) >= 0.01;
                    const deltaColor = hasDelta ? (c.delta > 0 ? "#10B981" : "#EF4444") : "var(--dash-muted)";
                    const kpiStr = fmtKpiVal(curr, c.val);
                    const kpiSizeCls = kpiStr.length > 15 ? "text-xs lg:text-[13px]" : "text-base lg:text-[17px]";
                    return `<div class="p-2.5 dash-subtile min-w-0">
                        <div class="text-[10.5px] font-medium dash-muted truncate">${esc(c.lbl)}${esc(denomLbl)}</div>
                        <div class="${kpiSizeCls} font-bold dash-num mt-0.5 truncate" title="${esc(kpiStr)}">${esc(kpiStr)}</div>
                        <div class="text-[10px] mt-0.5 truncate" style="color:${deltaColor}" title="${esc(c.sub)}">
                            ${hasDelta ? `${c.delta > 0 ? "+" : ""}${esc(fmtNum(c.delta))} vs Pre-Audit` : esc(c.sub)}
                        </div>
                    </div>`;
                }).join("")}
            </div>`;
        }

        if (type === "kpi_strip_close") {
            const pct = Number(ck.overall_completion_pct || 0);
            const pend = Number(ck.pending_entities || 0);
            return `<div class="grid grid-cols-2 lg:grid-cols-4 gap-3 my-auto">
                <div class="p-2.5 dash-subtile flex items-center gap-3">
                    <div class="w-9 h-9 rounded-lg flex items-center justify-center shrink-0" style="background:rgba(0,51,141,0.08);color:var(--dash-accent)">
                        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4"/></svg>
                    </div>
                    <div class="min-w-0">
                        <div class="text-xl font-bold dash-num leading-none">${esc(ck.total_entities || 0)}</div>
                        <div class="text-[10.5px] dash-muted mt-1">Total Entities</div>
                    </div>
                </div>
                <div class="p-2.5 dash-subtile flex items-center gap-3">
                    <div class="w-9 h-9 rounded-lg flex items-center justify-center shrink-0" style="background:rgba(0,145,218,0.10);color:var(--dash-accent-2)">
                        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                    </div>
                    <div class="min-w-0">
                        <div class="text-xl font-bold dash-num leading-none" style="color:var(--dash-accent)">${esc(ck.consolidated_entities || 0)}</div>
                        <div class="text-[10.5px] dash-muted mt-1">Consolidated</div>
                    </div>
                </div>
                <div class="p-2.5 dash-subtile flex items-center gap-3">
                    <div class="w-9 h-9 rounded-lg flex items-center justify-center shrink-0" style="background:${pend > 0 ? "rgba(245,158,11,0.12)" : "rgba(100,116,139,0.10)"};color:${pend > 0 ? "#D97706" : "var(--dash-muted)"}">
                        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                    </div>
                    <div class="min-w-0">
                        <div class="text-xl font-bold dash-num leading-none" style="color:${pend > 0 ? "#D97706" : "var(--dash-text)"}">${esc(pend)}</div>
                        <div class="text-[10.5px] dash-muted mt-1">Pending</div>
                    </div>
                </div>
                <div class="p-2.5 dash-subtile flex flex-col justify-center">
                    <div class="flex items-center justify-between text-[10.5px] dash-muted">
                        <span class="font-bold text-base dash-num" style="color:var(--dash-accent)">${esc(pct)}%</span>
                        <span>Overall Completion</span>
                    </div>
                    <div class="w-full h-2.5 rounded-full mt-2 overflow-hidden" style="background:var(--dash-border)">
                        <div class="h-full rounded-full transition-all duration-300" style="width:${pct}%;background:var(--dash-accent)"></div>
                    </div>
                </div>
            </div>`;
        }

        if (type === "financial_highlights_card") {
            const pbtMargin = k.revenue ? ((k.pbt / k.revenue) * 100).toFixed(1) : "0.0";
            const patMargin = k.revenue ? ((k.pat / k.revenue) * 100).toFixed(1) : "0.0";
            return `<div class="flex flex-col justify-between flex-1 gap-2.5 my-auto">
                <div class="grid grid-cols-2 gap-2.5">
                    <div class="p-2.5 dash-subtile flex items-start gap-2 min-w-0">
                        <div class="w-7 h-7 rounded-md flex items-center justify-center shrink-0 mt-0.5" style="background:rgba(0,51,141,0.08);color:var(--dash-accent)">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6"/></svg>
                        </div>
                        <div class="min-w-0">
                            <div class="text-sm font-bold dash-num truncate" title="${esc(curr)} ${esc(fmtNum(k.revenue))}">${esc(fmtKpiVal(curr, k.revenue))}</div>
                            <div class="text-[10px] dash-muted">Revenue${esc(denomLbl)}</div>
                            <div class="text-[10px] font-semibold mt-0.5" style="color:var(--dash-accent-2)">PBT Margin ${esc(pbtMargin)}%</div>
                        </div>
                    </div>
                    <div class="p-2.5 dash-subtile flex items-start gap-2 min-w-0">
                        <div class="w-7 h-7 rounded-md flex items-center justify-center shrink-0 mt-0.5" style="background:rgba(0,145,218,0.10);color:var(--dash-accent-2)">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                        </div>
                        <div class="min-w-0">
                            <div class="text-sm font-bold dash-num truncate" title="${esc(curr)} ${esc(fmtNum(k.pat))}">${esc(fmtKpiVal(curr, k.pat))}</div>
                            <div class="text-[10px] dash-muted">Net Profit (PAT)</div>
                            <div class="text-[10px] font-semibold mt-0.5" style="color:var(--dash-accent)">Margin ${esc(patMargin)}%</div>
                        </div>
                    </div>
                </div>
                <div class="grid grid-cols-3 gap-2">
                    <div class="p-2 dash-subtile min-w-0">
                        <div class="text-xs font-bold dash-num truncate" title="${esc(curr)} ${esc(fmtNum(k.total_assets))}">${esc(fmtKpiVal(curr, k.total_assets))}</div>
                        <div class="text-[10px] dash-muted truncate">Total Assets</div>
                    </div>
                    <div class="p-2 dash-subtile min-w-0">
                        <div class="text-xs font-bold dash-num truncate" title="${esc(curr)} ${esc(fmtNum(k.total_liabilities))}">${esc(fmtKpiVal(curr, k.total_liabilities))}</div>
                        <div class="text-[10px] dash-muted truncate">Total Liabilities</div>
                    </div>
                    <div class="p-2 dash-subtile min-w-0">
                        <div class="text-xs font-bold dash-num truncate" title="${esc(curr)} ${esc(fmtNum(k.total_equity))}">${esc(fmtKpiVal(curr, k.total_equity))}</div>
                        <div class="text-[10px] dash-muted truncate">Equity</div>
                    </div>
                </div>
            </div>`;
        }

        if (type === "single_kpi_tile") {
            const key = (widget.options && widget.options.metric_key) || "revenue";
            const map = {
                revenue: { label: "Consolidated Revenue", val: fmtKpiVal(curr, k.revenue) },
                pbt: { label: "Profit Before Tax (PBT)", val: fmtKpiVal(curr, k.pbt) },
                pat: { label: "Net Profit (PAT)", val: fmtKpiVal(curr, k.pat) },
                pat_owners: { label: "PAT — Owners", val: fmtKpiVal(curr, k.pat_owners) },
                pat_nci: { label: "PAT — NCI", val: fmtKpiVal(curr, k.pat_nci) },
                total_assets: { label: "Total Assets", val: fmtKpiVal(curr, k.total_assets) },
                total_equity: { label: "Total Equity", val: fmtKpiVal(curr, k.total_equity) },
                total_liabilities: { label: "Total Liabilities", val: fmtKpiVal(curr, k.total_liabilities) },
                cash: { label: "Cash & Equivalents", val: fmtKpiVal(curr, k.cash) },
                completion_pct: { label: "Close Completion", val: `${ck.overall_completion_pct || 0}%` },
                teacher_score: { label: "Audit Quality Score", val: `${(d.audit_readiness && d.audit_readiness.teacher_score) || 0} / 100` },
            };
            const item = map[key] || map.revenue;
            return `<div class="my-auto">
                <div class="text-xs dash-muted">${esc(item.label)}${esc(denomLbl)}</div>
                <div class="text-2xl font-bold dash-num mt-1 dash-accent-text truncate">${esc(item.val)}</div>
            </div>`;
        }

        if (type === "pipeline_stage_funnel") {
            const stages = d.stages || [];
            if (!stages.length) return `<div class="text-xs dash-muted my-auto">No pipeline stages configured.</div>`;
            return `<div class="flex items-start justify-between gap-1 overflow-x-auto py-2 my-auto">
                ${stages.map((s, idx) => {
                    const isDone = s.status === "COMPLETED";
                    const isBlocked = s.status === "BLOCKED";
                    const isProg = s.status === "IN_PROGRESS";
                    const stColor = isDone ? "var(--dash-accent)" : (isBlocked ? "#DC2626" : (isProg ? "var(--dash-accent-2)" : "#94A3B8"));
                    const pillStyle = isDone
                        ? "background:var(--dash-chip-bg);color:var(--dash-accent);border:1px solid var(--dash-border)"
                        : (isBlocked ? "background:#DC2626;color:#FFFFFF" : (isProg ? "background:var(--dash-accent-2);color:#FFFFFF" : "background:var(--dash-border);color:var(--dash-muted)"));
                    const iconSvg = isDone
                        ? `<svg class="w-4 h-4" style="color:var(--dash-accent-fg)" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7"/></svg>`
                        : (isBlocked
                            ? `<svg class="w-4 h-4 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M12 9v2m0 4h.01M12 3a9 9 0 110 18 9 9 0 010-18z"/></svg>`
                            : `<span class="text-[10px] font-bold text-white dash-num">${esc(s.step_number)}</span>`);
                    const connector = idx < stages.length - 1
                        ? `<div class="flex-1 h-0.5 mt-4 min-w-[12px]" style="background:${isDone ? "var(--dash-accent-2)" : "var(--dash-border)"}"></div>`
                        : "";
                    return `<button type="button" data-dash-action="jump-step" data-step="${esc(s.step_number)}" title="${esc(s.description || s.name)}"
                        class="flex flex-col items-center text-center min-w-[76px] max-w-[110px] px-1 group cursor-pointer btn-tactile">
                        <div class="w-8 h-8 rounded-full flex items-center justify-center shadow-xs transition-transform group-hover:scale-105" style="background:${stColor}">
                            ${iconSvg}
                        </div>
                        <div class="text-[11px] font-semibold mt-1.5 leading-tight truncate w-full">${esc(s.name)}</div>
                        <span class="mt-1 px-2 py-0.5 rounded-full text-[9.5px] font-bold dash-num" style="${pillStyle}">${esc(s.pct)}%</span>
                        <span class="text-[10px] dash-muted dash-num mt-0.5">${esc(s.passed_entities)} / ${esc(s.total_entities)}</span>
                    </button>${connector}`;
                }).join("")}
            </div>`;
        }

        if (type === "exceptions_alerts_panel") {
            const items = exc.items || [];
            const activeItems = items.filter((it) => Number(it.count || 0) > 0);
            const iconByKey = {
                unmapped_accounts: `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>`,
                ic_exceptions: `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M13.828 10.172a4 4 0 00-5.656 0l-4 4a4 4 0 105.656 5.656l1.102-1.101m-.758-4.899a4 4 0 005.656 0l4-4a4 4 0 00-5.656-5.656l-1.1 1.1"/></svg>`,
                missing_tbs: `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M4 7v10c0 2.21 3.582 4 8 4s8-1.79 8-4V7M4 7c0 2.21 3.582 4 8 4s8-1.79 8-4M4 7c0-2.21 3.582-4 8-4s8 1.79 8 4"/></svg>`,
                validation_issues: `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0"/></svg>`,
                goodwill_hitl: `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/></svg>`,
            };
            if (!activeItems.length) {
                return `<div class="flex-1 flex flex-col justify-between gap-2 my-auto">
                    <div class="p-3 dash-subtile flex items-center gap-3" style="border-color:rgba(13,148,136,0.3);background:rgba(13,148,136,0.06)">
                        <div class="w-8 h-8 rounded-full flex items-center justify-center shrink-0" style="background:#0D9488;color:#FFFFFF">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7"/></svg>
                        </div>
                        <div class="min-w-0">
                            <div class="text-xs font-bold" style="color:#0F766E">All ${esc(items.length || 5)} Close Gates Clear</div>
                            <div class="text-[10.5px] dash-muted">Zero unmapped GLs, IC variances, or tie-out errors.</div>
                        </div>
                    </div>
                    <div class="grid grid-cols-2 gap-2 text-[11px]">
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">Monetary Risk Exposure</div><div class="font-bold dash-num" style="color:#0D9488">${esc(curr)} 0.00</div></div>
                        <div class="p-2 dash-subtile"><div class="text-[10px] dash-muted">BS Tie-Out Variance</div><div class="font-bold dash-num" style="color:${k.is_balanced ? "#0D9488" : "var(--dash-text)"}">${k.has_statements ? esc(fmtNum(k.balance_variance || 0)) : "—"}</div></div>
                    </div>
                </div>`;
            }
            const clearCount = Math.max(0, items.length - activeItems.length);
            return `<div class="dash-scroll-area space-y-2 pr-0.5">
                ${activeItems.map((it) => {
                    const col = it.severity === "warning" ? "#D97706" : "#DC2626";
                    const ico = iconByKey[it.key] || iconByKey.validation_issues;
                    const expVal = Number(it.monetary_exposure || 0);
                    const expTxt = expVal > 0.004 ? ` · ${curr} ${fmtNum(expVal)} at risk` : "";
                    return `<button type="button" data-dash-action="jump-step" data-step="${esc(it.target_step)}" data-open-hitl="${it.open_hitl ? "1" : "0"}"
                        class="w-full flex items-center justify-between px-3 py-2 dash-subtile text-left btn-tactile cursor-pointer">
                        <div class="flex items-center gap-2.5 min-w-0 pr-2">
                            <span class="shrink-0" style="color:${col}">${ico}</span>
                            <div class="min-w-0">
                                <div class="text-xs font-semibold truncate">${esc(it.label)}</div>
                                <div class="text-[10px] dash-muted truncate">Jump to Step ${esc(it.target_step)}${esc(expTxt)}</div>
                            </div>
                        </div>
                        <span class="px-2 py-0.5 rounded-full text-xs font-bold dash-num flex-shrink-0" style="background:${col};color:#FFFFFF">${esc(it.count)}</span>
                    </button>`;
                }).join("")}
                ${clearCount > 0 ? `<div class="text-[10.5px] dash-muted px-1 pt-0.5">${esc(clearCount)} other validation gate${clearCount === 1 ? "" : "s"} clear · Total exposure: <span class="dash-num font-semibold">${esc(curr)} ${esc(fmtNum(exc.total_monetary_exposure || 0))}</span></div>` : ""}
            </div>`;
        }

        if (type === "revenue_pat_trend") {
            return renderComboTrendSvg(d.trend_points || [], palette);
        }

        if (type === "bs_composition_donut") {
            const segs = [
                { label: "Total Equity", value: Math.max(0, Number(k.total_equity || 0)), color: palette[0] },
                { label: "Total Liabilities", value: Math.max(0, Number(k.total_liabilities || 0)), color: palette[1] },
            ];
            return `<div class="flex flex-col flex-1 justify-between min-h-0">
                ${renderDonutSvg(segs, "ASSETS", fmtCompact(k.total_assets || 0))}
                <div class="flex items-center justify-between text-[11px] pt-2 border-t" style="border-color:var(--dash-border)">
                    <span class="dash-muted">Balance Tie-Out Check</span>
                    <span class="font-semibold dash-num" style="color:${k.is_balanced ? "var(--dash-accent)" : (k.has_statements ? "#DC2626" : "var(--dash-muted)")}">
                        ${k.has_statements ? (k.is_balanced ? "Balanced (0.00)" : `Variance ${fmtNum(k.balance_variance)}`) : "Pending Step 6/7"}
                    </span>
                </div>
            </div>`;
        }

        if (type === "subsidiary_contribution_table") {
            const rows = d.entity_rows || [];
            return `<div class="dash-scroll-area">
                <table class="dash-table">
                    <thead><tr>
                        <th>Entity</th><th class="text-right">Own %</th><th class="text-right">Revenue</th><th class="text-right">PAT</th><th>% Group Rev</th><th>Status</th>
                    </tr></thead>
                    <tbody>
                        ${rows.length ? rows.map((r) => {
                            const selected = state.entityScope === r.entity_code;
                            return `<tr class="dash-clickable-row" data-dash-action="cross-filter-entity" data-entity-code="${esc(r.entity_code)}" style="${selected ? "background:var(--dash-chip-bg);" : ""}">
                                <td><div class="font-semibold">${esc(r.entity_name)}</div><div class="text-[10px] dash-num dash-muted">${esc(r.entity_code)} ${r.is_parent ? "(Parent)" : ""}</div></td>
                                <td class="text-right dash-num">${esc(r.ownership_pct)}%</td>
                                <td class="text-right dash-num">${esc(fmtNum(r.revenue))}</td>
                                <td class="text-right dash-num">${esc(fmtNum(r.pat))}</td>
                                <td class="w-32">
                                    <div class="flex items-center gap-1.5">
                                        <div class="flex-1 h-2 rounded-full overflow-hidden" style="background:var(--dash-border)"><div class="h-full rounded-full" style="width:${esc(r.revenue_share_pct)}%;background:${esc(palette[0])}"></div></div>
                                        <span class="text-[10.5px] dash-num w-9 text-right">${esc(r.revenue_share_pct)}%</span>
                                    </div>
                                </td>
                                <td><span class="text-[11px] font-semibold" style="color:${r.status === "Consolidated" ? "var(--dash-accent)" : (r.status === "Blocked" ? "#DC2626" : "#D97706")}">${esc(r.status)}</span></td>
                            </tr>`;
                        }).join("") : `<tr><td colspan="6" class="text-center py-4 dash-muted">No entities found.</td></tr>`}
                    </tbody>
                </table>
            </div>`;
        }

        if (type === "entity_close_matrix") {
            const rows = (d.entity_rows || []).filter((r) => {
                if (!state.entityMatrixSearch) return true;
                const q = state.entityMatrixSearch.toLowerCase();
                return String(r.entity_name || "").toLowerCase().includes(q) || String(r.entity_code || "").toLowerCase().includes(q);
            });
            return `<div class="flex items-center justify-between gap-2 mb-2">
                <input type="text" data-dash-input="entityMatrixSearch" data-dash-filter-target="dash-entity-matrix-tbody" value="${esc(state.entityMatrixSearch)}" placeholder="Search entities..."
                    class="px-2.5 py-1 text-xs rounded border w-48 focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-subcard);color:var(--dash-text)"/>
                <span class="text-[11px] dash-muted" data-dash-filter-count="dash-entity-matrix-tbody">${esc(rows.length)} entities</span>
            </div>
            <div class="dash-scroll-area">
                <table class="dash-table dash-table-compact">
                    <thead><tr>
                        <th>Entity</th><th>Curr</th><th>TB</th><th class="text-right">Map %</th><th class="text-right">Revenue</th><th class="text-right">PAT</th><th class="text-right">Share</th><th class="text-right">FCTR Plug</th><th class="text-right">IC</th><th>Status</th>
                    </tr></thead>
                    <tbody id="dash-entity-matrix-tbody">
                        ${rows.map((r) => {
                            const selected = state.entityScope === r.entity_code;
                            return `<tr class="dash-clickable-row" data-dash-filter-text="${esc(`${r.entity_name || ""} ${r.entity_code || ""}`.toLowerCase())}" data-dash-action="cross-filter-entity" data-entity-code="${esc(r.entity_code)}" style="${selected ? "background:var(--dash-chip-bg);" : ""}">
                                <td class="w-[120px] max-w-[120px]"><div class="w-[108px] min-w-0"><div class="font-semibold leading-tight truncate">${esc(r.entity_code)}</div><div class="dash-muted text-[10px] truncate" title="${esc(r.entity_name)}">${esc(r.entity_name)}</div></div></td>
                                <td class="dash-num whitespace-nowrap">${esc(r.input_currency)}</td>
                                <td class="whitespace-nowrap">${r.tb_tallied ? `<span style="color:var(--dash-accent)">Tallied</span>` : (r.tb_uploaded ? `<span style="color:#DC2626">Unbalanced</span>` : `<span class="dash-muted">Missing</span>`)}</td>
                                <td class="text-right dash-num whitespace-nowrap">${esc(r.mapping_pct)}%</td>
                                <td class="text-right dash-num whitespace-nowrap">${esc(fmtNum(r.revenue))}</td>
                                <td class="text-right dash-num whitespace-nowrap">${esc(fmtNum(r.pat))}</td>
                                <td class="text-right dash-num whitespace-nowrap">${esc(r.revenue_share_pct)}%</td>
                                <td class="text-right dash-num whitespace-nowrap">${esc(fmtNum(r.fctr_plug))}</td>
                                <td class="text-right dash-num whitespace-nowrap" style="color:${r.ic_exceptions > 0 ? "#DC2626" : "var(--dash-muted)"}">${esc(r.ic_exceptions)}</td>
                                <td class="whitespace-nowrap"><span class="text-[11px] font-semibold" style="color:${r.status === "Consolidated" ? "var(--dash-accent)" : (r.status === "Blocked" ? "#DC2626" : "#D97706")}">${esc(r.status)}</span></td>
                            </tr>`;
                        }).join("")}
                    </tbody>
                </table>
            </div>`;
        }

        if (type === "fctr_currency_breakdown") {
            const frows = d.fctr_rows || [];
            if (!frows.length) {
                return `<div class="flex-1 flex items-center justify-center text-xs dash-muted">All entities report in ${esc(curr)} or FX translation has not run yet.</div>`;
            }
            return `<div class="dash-scroll-area">
                <table class="dash-table">
                    <thead><tr><th>Entity</th><th>FX Pair</th><th class="text-right">Translated Total</th><th class="text-right">FCTR Plug (O620102)</th></tr></thead>
                    <tbody>${frows.map((f) => `<tr>
                        <td class="font-semibold">${esc(f.entity_code)} <span class="dash-muted font-normal">${esc(f.entity_name)}</span></td>
                        <td class="dash-num">${esc(f.source_currency)} → ${esc(f.reporting_currency)}</td>
                        <td class="text-right dash-num">${esc(fmtNum(f.total_translated))}</td>
                        <td class="text-right dash-num font-semibold">${esc(fmtNum(f.fctr_plug))}</td>
                    </tr>`).join("")}</tbody>
                </table>
            </div>`;
        }

        if (type === "ic_elimination_summary") {
            const ic = d.ic_summary || {};
            return `<div class="grid grid-cols-3 gap-2.5 my-auto">
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Matched Pairs</div>
                    <div class="text-lg font-bold dash-num" style="color:var(--dash-accent)">${esc(ic.matched_count || 0)}</div>
                </div>
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Tolerance Warn</div>
                    <div class="text-lg font-bold dash-num" style="color:#D97706">${esc(ic.tolerance_warning_count || 0)}</div>
                </div>
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Exceptions</div>
                    <div class="text-lg font-bold dash-num" style="color:${(ic.exception_count || 0) > 0 ? "#DC2626" : "var(--dash-text)"}">${esc(ic.exception_count || 0)}</div>
                </div>
                <div class="col-span-3 flex items-center justify-between text-xs pt-1">
                    <span class="dash-muted">Eliminated Volume: <strong class="dash-num" style="color:var(--dash-text)">${esc(curr)} ${esc(fmtNum(ic.total_eliminated || 0))}</strong></span>
                    <span class="dash-muted">Variance: <strong class="dash-num" style="color:${Math.abs(ic.total_uneliminated_variance || 0) > 0.01 ? "#DC2626" : "var(--dash-accent)"}">${esc(fmtNum(ic.total_uneliminated_variance || 0))}</strong></span>
                </div>
            </div>`;
        }

        if (type === "pre_post_audit_bridge") {
            const vm = d.audit_version_meta || {};
            return `<div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5 my-auto">
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Active Version</div>
                    <div class="text-sm font-bold truncate">${esc(vm.label || "Pre-Audit")}</div>
                </div>
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Posted JEs</div>
                    <div class="text-lg font-bold dash-num">${esc(vm.entry_count || 0)}</div>
                    <div class="text-[10px] dash-muted">${esc(vm.transactional_count || 0)} Trans · ${esc(vm.presentational_count || 0)} Reclass</div>
                </div>
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Net P&L Impact</div>
                    <div class="text-sm font-bold dash-num">${esc(curr)} ${esc(fmtNum(vm.net_pnl_impact || 0))}</div>
                </div>
                <div class="p-2.5 dash-subtile">
                    <div class="text-[10.5px] dash-muted">Reclass Volume</div>
                    <div class="text-sm font-bold dash-num">${esc(curr)} ${esc(fmtNum(vm.reclass_volume || 0))}</div>
                </div>
            </div>`;
        }

        if (type === "audit_readiness_card") {
            const ar = d.audit_readiness || {};
            const pillars = ar.pillars || {};
            const pillarKeys = Object.keys(pillars);
            return `<div class="flex flex-col justify-between flex-1 gap-3">
                <div class="flex items-center gap-4">
                    ${renderScoreRingSvg(ar.teacher_score || 0, ar.passed, palette[0])}
                    <div class="space-y-1 text-xs">
                        <div class="font-semibold">${ar.is_audit_locked ? `Audit-Locked by ${esc(ar.audit_locked_by || "Partner")}` : (ar.is_finalized ? "Finalized (Unlocked)" : "Working / In Progress")}</div>
                        <div class="dash-muted">${esc(ar.audit_trail_count || 0)} audit trail events · ${esc(ar.comment_count || 0)} review comments</div>
                        ${ar.audit_locked_at ? `<div class="text-[10.5px] dash-muted dash-num">Sealed: ${esc(ar.audit_locked_at)}</div>` : ""}
                    </div>
                </div>
                <div class="grid grid-cols-2 gap-2">
                    ${pillarKeys.length ? pillarKeys.map((pk) => {
                        const val = Number(pillars[pk] || 0);
                        return `<div class="p-2 dash-subtile">
                            <div class="flex justify-between text-[10.5px]"><span class="truncate capitalize dash-muted">${esc(pk.replace(/_/g, " "))}</span><span class="dash-num font-bold">${esc(val)}/25</span></div>
                            <div class="w-full h-1.5 rounded-full mt-1" style="background:var(--dash-border)"><div class="h-full rounded-full" style="width:${Math.min(100, (val / 25) * 100)}%;background:${esc(palette[0])}"></div></div>
                        </div>`;
                    }).join("") : `<div class="col-span-2 text-xs dash-muted">StrictTeacherAuditor runs automatically upon Step 7 completion.</div>`}
                </div>
            </div>`;
        }

        if (type === "mapping_provenance_split") {
            if (state.clientSafeMode || !d.provenance) {
                return `<div class="flex-1 flex items-center justify-center text-xs dash-muted">Hidden in Client-Safe Presentation Mode.</div>`;
            }
            const p = d.provenance;
            return `<div class="flex flex-col justify-center flex-1 space-y-3">
                <div class="w-full h-3.5 rounded-full overflow-hidden flex" style="background:var(--dash-border)">
                    <div style="width:${esc(p.deterministic_pct)}%;background:${esc(palette[0])}" title="Deterministic Match"></div>
                    <div style="width:${esc(p.ai_agent_pct)}%;background:${esc(palette[1])}" title="AI Agent"></div>
                    <div style="width:${esc(p.unmapped_pct)}%;background:#EF4444" title="Unmapped Exception"></div>
                </div>
                <div class="grid grid-cols-3 gap-2 text-xs">
                    <div class="p-2 dash-subtile">
                        <div class="text-[10.5px] dash-muted">Deterministic Match</div>
                        <div class="font-bold dash-num mt-0.5">${esc(p.deterministic_count)} <span class="text-[10px] font-normal">(${esc(p.deterministic_pct)}%)</span></div>
                    </div>
                    <div class="p-2 dash-subtile">
                        <div class="text-[10.5px] dash-muted">AI Agent</div>
                        <div class="font-bold dash-num mt-0.5">${esc(p.ai_agent_count)} <span class="text-[10px] font-normal">(${esc(p.ai_agent_pct)}%)</span></div>
                    </div>
                    <div class="p-2 dash-subtile">
                        <div class="text-[10.5px] dash-muted">Unmapped Exception</div>
                        <div class="font-bold dash-num mt-0.5" style="color:${p.unmapped_count > 0 ? "#DC2626" : "var(--dash-text)"}">${esc(p.unmapped_count)}</div>
                    </div>
                </div>
            </div>`;
        }

        if (type === "ai_telemetry_cost_card") {
            if (state.clientSafeMode || !d.telemetry) {
                return `<div class="flex-1 flex items-center justify-center text-xs dash-muted">Internal AI token & cost telemetry is suppressed in Client-Safe Mode.</div>`;
            }
            const t = d.telemetry;
            const steps = t.step_latencies || [];
            const maxMs = Math.max(1, ...steps.map((s) => Number(s.execution_time_ms || 0)));
            return `<div class="flex flex-col flex-1 min-h-0 gap-2.5">
                <div class="grid grid-cols-3 gap-2">
                    <div class="p-2 dash-subtile">
                        <div class="text-[10px] dash-muted">Tokens (${esc(t.model)})</div>
                        <div class="text-sm font-bold dash-num">${esc(fmtNum(t.total_tokens || 0, 0))}</div>
                    </div>
                    <div class="p-2 dash-subtile">
                        <div class="text-[10px] dash-muted">Est. Cost (USD / INR)</div>
                        <div class="text-sm font-bold dash-num">${esc(t.cost_usd_formatted)} · ${esc(t.cost_inr_formatted)}</div>
                    </div>
                    <div class="p-2 dash-subtile">
                        <div class="text-[10px] dash-muted">Total Latency</div>
                        <div class="text-sm font-bold dash-num">${esc(Math.round(t.total_latency_ms || 0))} ms</div>
                    </div>
                </div>
                <div class="dash-scroll-area space-y-1.5 pr-1">
                    ${steps.length ? steps.map((s) => `<div class="flex items-center gap-2 text-[11px]">
                        <span class="w-40 truncate font-medium" title="${esc(s.label)}">${esc(s.label)}</span>
                        <div class="flex-1 h-2 rounded-full overflow-hidden" style="background:var(--dash-border)"><div class="h-full rounded-full" style="width:${Math.max(4, (s.execution_time_ms / maxMs) * 100)}%;background:${esc(palette[1])}"></div></div>
                        <span class="dash-num w-16 text-right dash-muted">${esc(Math.round(s.execution_time_ms))}ms</span>
                    </div>`).join("") : `<div class="text-xs dash-muted">No agent node traces recorded for this run yet.</div>`}
                </div>
            </div>`;
        }

        if (type === "ai_executive_brief") {
            const canAiBrief = (typeof window.hasPerm !== "function") || window.hasPerm("dashboards.ai_brief");
            const cacheKey = `${state.companyId}|${state.runId}|${state.auditVersion}|${state.entityScope}|${state.denomination}`;
            const brief = state.aiBriefByKey[cacheKey];
            if (!canAiBrief && !brief) {
                return `<div class="flex-1 flex flex-col items-center justify-center text-center p-3 space-y-1.5">
                    <p class="text-xs dash-muted">AI Executive Brief generation is restricted for your persona.</p>
                </div>`;
            }
            if (!brief) {
                return `<div class="flex-1 flex flex-col items-center justify-center text-center p-3 space-y-2.5">
                    <p class="text-xs dash-muted">Generate an on-demand Gemini narrative grounded strictly in verified run figures.</p>
                    <button type="button" data-dash-action="generate-ai-brief" class="px-3.5 py-1.5 rounded text-xs font-semibold dash-accent-bg btn-tactile cursor-pointer">Generate AI Brief</button>
                </div>`;
            }
            if (brief.loading) {
                return `<div class="flex-1 flex items-center justify-center text-xs dash-muted">Querying Gemini over verified consolidation metrics...</div>`;
            }
            if (brief.status !== "OK") {
                return `<div class="flex-1 flex flex-col justify-between p-2.5 rounded-lg border" style="border-color:rgba(239,68,68,0.35);background:rgba(239,68,68,0.06)">
                    <div class="text-xs font-semibold" style="color:#EF4444">AI Insights Offline / Unavailable</div>
                    <p class="text-[11px] dash-muted my-1">${esc(brief.error || "Unable to fetch Gemini narrative.")}</p>
                    <div><button type="button" data-dash-action="generate-ai-brief" class="px-2.5 py-1 rounded text-[11px] font-semibold border btn-tactile cursor-pointer" style="border-color:var(--dash-border)">Retry AI</button></div>
                </div>`;
            }
            return `<div class="dash-scroll-area space-y-2 text-xs">
                <div class="font-semibold leading-snug">${esc(brief.summary)}</div>
                <ul class="list-disc pl-4 space-y-1 dash-muted">
                    ${(brief.bullets || []).map((b) => `<li>${esc(b)}</li>`).join("")}
                </ul>
                <div class="pt-1 flex items-center justify-between text-[10px] dash-muted">
                    <span>Model: ${esc(brief.model || "Gemini")}</span>
                    <button type="button" data-dash-action="generate-ai-brief" class="underline cursor-pointer">Refresh</button>
                </div>
            </div>`;
        }

        return `<div class="text-xs dash-muted">Unsupported widget type: ${esc(type)}</div>`;
    }

    // ------------------------------------------------------------------
    // Single Quiet Step-7-Aligned Toolbar & Popovers
    // ------------------------------------------------------------------
    function renderTabsHtml(activeDash) {
        const list = getActiveList();
        const certified = list.filter((d) => d.is_certified);
        const custom = list.filter((d) => !d.is_certified);
        const topCertified = state.scope === "COMPANY"
            ? (certified.filter((d) => d.dashboard_id === PRIMARY_COMPANY_TAB_ID).length
                ? certified.filter((d) => d.dashboard_id === PRIMARY_COMPANY_TAB_ID)
                : certified.slice(0, 1))
            : certified;
        const topTabIds = new Set(topCertified.map((d) => d.dashboard_id));
        const dropdownCertified = certified.filter((d) => !topTabIds.has(d.dashboard_id));
        const activeInDropdown = Boolean(activeDash && !topTabIds.has(activeDash.dashboard_id));

        const certTabs = topCertified.map((d) => {
            const active = activeDash && d.dashboard_id === activeDash.dashboard_id;
            const shortLbl = SHORT_TAB_NAMES[d.dashboard_id] || d.name;
            return `<button type="button" data-dash-action="select-dashboard" data-dashboard-id="${esc(d.dashboard_id)}"
                class="px-2.5 py-1 rounded text-[11px] font-semibold transition cursor-pointer btn-tactile whitespace-nowrap inline-flex items-center space-x-1 ${active ? "dash-accent-bg shadow-xs" : "hover:opacity-90 border"}"
                style="${active ? "" : "border-color:var(--dash-border);background:var(--dash-card);color:var(--dash-text)"}">
                ${d.is_pinned ? `<span title="Pinned as landing dashboard" class="text-[10px]">📌</span>` : ""}
                <span>${esc(shortLbl)}</span>
            </button>`;
        }).join("");

        const activeDropdownName = activeInDropdown ? (SHORT_TAB_NAMES[activeDash.dashboard_id] || activeDash.name) : "";
        const customLabel = activeInDropdown
            ? `${activeDash.is_pinned ? "📌 " : ""}${activeDropdownName}`
            : `Custom${(custom.length + dropdownCertified.length) ? ` (${custom.length + dropdownCertified.length})` : ""}`;
        const customMenuOpen = state.openPopover === "CUSTOM_TABS";

        const canPortfolio = (typeof window.hasPerm !== "function") || window.hasPerm("dashboards.portfolio");
        const canManageDash = (typeof window.hasPerm !== "function") || window.hasPerm("dashboards.manage");
        const canDeleteDash = (typeof window.hasPerm !== "function") || window.hasPerm("dashboards.delete");
        if (!canPortfolio && state.scope === "PORTFOLIO") state.scope = "COMPANY";

        return `<div class="flex flex-wrap xl:flex-nowrap items-center gap-1 min-w-0">
            ${(!state.clientSafeMode && canPortfolio) ? `<select data-dash-select="scope" aria-label="Dashboard Scope"
                class="h-7 px-2 rounded border text-[11px] font-semibold focus:outline-none cursor-pointer shrink-0"
                style="border-color:var(--dash-border);background:var(--dash-subcard);color:var(--dash-text)">
                <option value="COMPANY" ${state.scope === "COMPANY" ? "selected" : ""}>Company</option>
                <option value="PORTFOLIO" ${state.scope === "PORTFOLIO" ? "selected" : ""}>Firm Portfolio</option>
            </select>` : ""}
            ${certTabs}
            <div class="relative inline-flex items-center shrink-0" data-dash-popover-scope="true">
                <button type="button" data-dash-action="toggle-popover" data-popover="CUSTOM_TABS"
                    class="px-2.5 py-1 rounded text-[11px] font-semibold transition cursor-pointer btn-tactile inline-flex items-center space-x-1 whitespace-nowrap ${activeInDropdown ? "dash-accent-bg shadow-xs" : "border"}"
                    style="${activeInDropdown ? "" : "border-color:var(--dash-border);background:var(--dash-card);color:var(--dash-text)"}">
                    <span>${esc(customLabel)}</span>
                    <svg class="w-3 h-3 opacity-80 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                    </svg>
                </button>
                ${customMenuOpen ? `<div class="absolute left-0 top-full mt-1.5 w-64 bg-white border border-slate-200 rounded-xl shadow-xl py-1.5 z-[80] text-xs text-slate-800">
                    ${canManageDash ? `<button type="button" data-dash-action="open-create-modal"
                        class="w-full text-left px-3 py-2 flex items-center space-x-2 font-semibold text-kpmg-blue hover:bg-blue-50 transition cursor-pointer">
                        <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                        <span>+ Create new dashboard</span>
                    </button>` : ""}
                    ${dropdownCertified.length ? `${canManageDash ? `<div class="my-1 border-t border-slate-100"></div>` : ""}
                        <div class="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Standard Dashboards</div>
                        <div class="px-1 space-y-0.5">
                            ${dropdownCertified.map((sd) => `<div class="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 ${activeDash && sd.dashboard_id === activeDash.dashboard_id ? "bg-blue-50/70 font-semibold text-kpmg-blue" : ""}">
                                <button type="button" data-dash-action="select-dashboard" data-dashboard-id="${esc(sd.dashboard_id)}" class="flex-1 text-left truncate cursor-pointer">
                                    ${sd.is_pinned ? "📌 " : ""}${esc(SHORT_TAB_NAMES[sd.dashboard_id] || sd.name)}
                                </button>
                            </div>`).join("")}
                        </div>` : ""}
                    ${custom.length ? `<div class="my-1 border-t border-slate-100"></div>
                        <div class="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Custom Dashboards</div>
                        <div class="max-h-56 overflow-y-auto px-1 space-y-0.5">
                            ${custom.map((cd) => `<div class="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 ${activeDash && cd.dashboard_id === activeDash.dashboard_id ? "bg-blue-50/70 font-semibold text-kpmg-blue" : ""}">
                                <button type="button" data-dash-action="select-dashboard" data-dashboard-id="${esc(cd.dashboard_id)}" class="flex-1 text-left truncate cursor-pointer">
                                    ${cd.is_pinned ? "📌 " : ""}${esc(cd.name)}
                                </button>
                                ${canDeleteDash ? `<button type="button" data-dash-action="delete-by-id" data-dashboard-id="${esc(cd.dashboard_id)}" title="Delete" class="ml-2 text-slate-400 hover:text-rose-600 cursor-pointer">✕</button>` : ""}
                            </div>`).join("")}
                        </div>` : (!dropdownCertified.length ? `<div class="px-3 py-2 text-[11px] text-slate-400">No custom dashboards yet.</div>` : "")}
                </div>` : ""}
            </div>
        </div>`;
    }

    function renderRightControlsHtml(activeDash) {
        const d = state.dataPayload || {};
        const comps = getAvailableCompanies();
        const runs = d.runs || [];
        const versions = d.available_audit_versions || [];
        const entities = d.entities || [];
        const hasFilter = Number(state.auditVersion || 0) !== 0 || (state.entityScope && state.entityScope !== "ALL");
        const isPinned = Boolean(activeDash && activeDash.is_pinned);

        const ghostBtnCls = "w-7 h-7 rounded text-slate-500 hover:text-kpmg-blue hover:bg-slate-100 transition flex items-center justify-center cursor-pointer btn-tactile shrink-0";

        return `<div class="flex flex-wrap xl:flex-nowrap items-center justify-end gap-1 min-w-0">
            ${state.scope === "COMPANY" ? `
                <select data-dash-select="companyId" aria-label="Company"
                    class="h-7 px-2 rounded border text-[11px] font-medium focus:outline-none cursor-pointer max-w-[132px]"
                    style="border-color:var(--dash-border);background:var(--dash-subcard);color:var(--dash-text)">
                    ${comps.length ? comps.map((c) => `<option value="${esc(c.company_id)}" ${c.company_id === state.companyId ? "selected" : ""}>${esc(c.company_name)} (${esc(c.company_code)})</option>`).join("") : `<option value="">No Companies</option>`}
                </select>
                <select data-dash-select="runId" aria-label="Run Period"
                    class="h-7 px-2 rounded border text-[11px] font-medium focus:outline-none cursor-pointer max-w-[148px]"
                    style="border-color:var(--dash-border);background:var(--dash-subcard);color:var(--dash-text)">
                    ${runs.length ? runs.map((r) => `<option value="${esc(r.run_id)}" ${r.run_id === state.runId ? "selected" : ""}>${esc(r.run_name)}</option>`).join("") : `<option value="">No runs yet</option>`}
                </select>
                <div class="relative inline-flex items-center shrink-0" data-dash-popover-scope="true">
                    <button type="button" data-dash-action="toggle-popover" data-popover="FILTERS"
                        class="h-7 px-2 rounded border text-[11px] font-medium inline-flex items-center space-x-1 cursor-pointer btn-tactile whitespace-nowrap"
                        style="border-color:${hasFilter ? "var(--dash-accent)" : "var(--dash-border)"};background:var(--dash-subcard);color:var(--dash-text)">
                        <span>Scope${hasFilter ? " •" : ""}</span>
                        <svg class="w-3 h-3 opacity-70" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
                    </button>
                    ${state.openPopover === "FILTERS" ? `<div class="absolute right-0 top-full mt-1.5 w-64 bg-white border border-slate-200 rounded-xl shadow-xl p-3 z-[80] text-xs text-slate-800 space-y-2.5">
                        <div>
                            <label class="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">Audit Version</label>
                            <select data-dash-select="auditVersion" class="w-full h-8 px-2 rounded border border-slate-200 bg-slate-50 text-xs font-medium">
                                ${versions.map((v) => `<option value="${esc(v.version_num)}" ${Number(v.version_num) === Number(state.auditVersion) ? "selected" : ""}>${esc(v.label)}</option>`).join("")}
                            </select>
                        </div>
                        <div>
                            <label class="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">Entity Scope</label>
                            <select data-dash-select="entityScope" class="w-full h-8 px-2 rounded border border-slate-200 bg-slate-50 text-xs font-medium">
                                <option value="ALL" ${state.entityScope === "ALL" ? "selected" : ""}>Group Consolidated</option>
                                ${entities.map((e) => `<option value="${esc(e.entity_code)}" ${state.entityScope === e.entity_code ? "selected" : ""}>${esc(e.entity_code)} — ${esc(e.entity_name)}</option>`).join("")}
                            </select>
                        </div>
                    </div>` : ""}
                </div>
            ` : ""}

            <div class="h-4 w-px bg-slate-200 mx-0.5 hidden sm:block"></div>

            <!-- 4-Button Ghost Icon Rail (Matches Step 7 & SOCIE) -->
            ${(activeDash && (typeof window.hasPerm !== "function" || window.hasPerm("dashboards.manage"))) ? `<button type="button" data-dash-action="pin-active"
                class="${ghostBtnCls} ${isPinned ? "text-kpmg-blue bg-blue-50" : ""}"
                title="${isPinned ? "Pinned as default landing dashboard" : "Pin as landing dashboard"}" aria-label="Pin dashboard">
                <svg class="w-4 h-4" fill="${isPinned ? "currentColor" : "none"}" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 5a2 2 0 012-2h10a2 2 0 012 2v16l-7-3.5L5 21V5z"/>
                </svg>
            </button>` : ""}

            <button type="button" data-dash-action="toggle-client-safe"
                class="${ghostBtnCls} ${state.clientSafeMode ? "text-emerald-700 bg-emerald-50" : ""}"
                title="${state.clientSafeMode ? "Client-Safe Mode ON (internal AI telemetry hidden)" : "Enable Client-Safe Presentation Mode"}" aria-label="Toggle Client-Safe Mode">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/>
                </svg>
            </button>

            ${(activeDash && ((typeof window.hasPerm !== "function") || window.hasPerm("dashboards.manage") || window.hasPerm("dashboards.delete"))) ? `<div class="relative inline-flex items-center" data-dash-popover-scope="true">
                <button type="button" data-dash-action="toggle-popover" data-popover="ACTIONS"
                    class="${ghostBtnCls} ${state.customizeMode ? "text-kpmg-blue bg-blue-50" : ""}"
                    title="Customize Dashboard, Widgets &amp; Color Scheme" aria-label="Dashboard studio & actions">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6V4m0 2a2 2 0 100 4m0-4a2 2 0 110 4m-6 8a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4m6 6v10m6-2a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4"/>
                    </svg>
                </button>
                ${state.openPopover === "ACTIONS" ? `<div class="absolute right-0 top-full mt-1.5 w-60 bg-white border border-slate-200 rounded-xl shadow-xl py-1.5 z-[80] text-xs text-slate-800">
                    <div class="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Dashboard Studio</div>
                    <div class="px-1 space-y-0.5">
                        ${(typeof window.hasPerm !== "function" || window.hasPerm("dashboards.manage")) ? `
                        <button type="button" data-dash-action="open-create-modal" class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-blue-50 hover:text-kpmg-blue font-medium flex items-center space-x-2 cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-kpmg-blue shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                            <span>New Dashboard</span>
                        </button>
                        <button type="button" data-dash-action="clone-active" class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-blue-50 hover:text-kpmg-blue font-medium flex items-center space-x-2 cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-[#0091DA] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 7v8a2 2 0 002 2h6M8 7V5a2 2 0 012-2h4.586a1 1 0 01.707.293l4.414 4.414a1 1 0 01.293.707V15a2 2 0 01-2 2h-2"/></svg>
                            <span>Clone &amp; Customize</span>
                        </button>
                        ${!activeDash.is_certified ? `<button type="button" data-dash-action="toggle-customize" class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-blue-50 hover:text-kpmg-blue font-medium flex items-center space-x-2 cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-slate-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h7"/></svg>
                            <span>${state.customizeMode ? "Done Editing Layout" : "Edit Layout & Resize"}</span>
                        </button>` : ""}
                        <button type="button" data-dash-action="open-studio" data-tab="WIDGETS" class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-100 font-medium flex items-center space-x-2 cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-slate-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 5a1 1 0 011-1h4a1 1 0 011 1v5a1 1 0 01-1 1H5a1 1 0 01-1-1V5zM14 5a1 1 0 011-1h4a1 1 0 011 1v5a1 1 0 01-1 1h-4a1 1 0 01-1-1V5z"/></svg>
                            <span>Widget Catalog</span>
                        </button>
                        <button type="button" data-dash-action="open-studio" data-tab="THEME" class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-100 font-medium flex items-center space-x-2 cursor-pointer">
                            <svg class="w-3.5 h-3.5 text-[#0D9488] shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 21a4 4 0 01-4-4V5a2 2 0 012-2h4a2 2 0 012 2v12a4 4 0 01-4 4zm0 0h12a2 2 0 002-2v-4a2 2 0 00-2-2h-2.343M11 7.343l1.657-1.657a2 2 0 012.828 0l2.829 2.829a2 2 0 010 2.828l-8.486 8.485M7 17h.01"/></svg>
                            <span>Colors &amp; Theme</span>
                        </button>` : ""}
                        ${(!activeDash.is_certified && (typeof window.hasPerm !== "function" || window.hasPerm("dashboards.delete"))) ? `<div class="my-1 border-t border-slate-100"></div>
                        <button type="button" data-dash-action="delete-active" class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-rose-50 text-rose-600 font-medium flex items-center space-x-2 cursor-pointer">
                            <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
                            <span>Delete Dashboard</span>
                        </button>` : ""}
                    </div>
                </div>` : ""}
            </div>` : ""}

            <button type="button" data-dash-action="toggle-fullscreen"
                class="${ghostBtnCls}"
                title="${state.fullscreen ? "Exit Full-Screen (Esc)" : "Pop Out Full-Screen View"}" aria-label="Toggle Full-Screen">
                ${state.fullscreen ? `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>` : `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 8V4m0 0h4M4 4l5 5m11-5h-4m4 0v4m0-4l-5 5M4 16v4m0 0h4m-4 0l5-5m11 5l-5-5m5 5v-4m0 4h-4"/></svg>`}
            </button>
        </div>`;
    }

    // ------------------------------------------------------------------
    // Studio Drawer & Modals
    // ------------------------------------------------------------------
    function renderStudioDrawer(dash) {
        if (!state.studioOpen || !dash) return "";
        const catalog = (state.widgetCatalog || []).filter((w) => {
            if (!w.scopes.includes(dash.scope)) return false;
            if (!state.catalogSearch) return true;
            const q = state.catalogSearch.toLowerCase();
            return w.title.toLowerCase().includes(q) || w.category.toLowerCase().includes(q) || w.description.toLowerCase().includes(q);
        });
        const grouped = {};
        catalog.forEach((w) => {
            if (!grouped[w.category]) grouped[w.category] = [];
            grouped[w.category].push(w);
        });

        const t = state.themeDraft || pickSafeTheme(dash.theme);
        const cardRatio = wcagContrast(t.card_bg, t.text_primary);
        const canvasRatio = wcagContrast(t.canvas_bg, t.text_primary);
        const minRatio = Math.min(cardRatio, canvasRatio);
        const wcagPass = minRatio >= 4.5;

        return `<div class="fixed inset-y-0 right-0 w-96 max-w-full bg-white border-l border-slate-200 shadow-2xl z-[96] flex flex-col text-slate-900">
            <div class="px-4 py-3 border-b border-slate-200 flex items-center justify-between bg-slate-50">
                <div>
                    <div class="text-sm font-bold text-kpmg-navy">Dashboard Studio</div>
                    <div class="text-[11px] text-slate-500">${esc(dash.name)}</div>
                </div>
                <button type="button" data-dash-action="close-studio" class="p-1.5 rounded-lg hover:bg-slate-200 text-slate-500 cursor-pointer">✕</button>
            </div>
            <div class="flex border-b border-slate-200 text-xs font-semibold">
                <button type="button" data-dash-action="studio-tab" data-tab="WIDGETS" class="flex-1 py-2.5 cursor-pointer ${state.studioTab === "WIDGETS" ? "text-kpmg-blue border-b-2 border-kpmg-blue bg-blue-50/40" : "text-slate-500"}">Widget Catalog</button>
                <button type="button" data-dash-action="studio-tab" data-tab="THEME" class="flex-1 py-2.5 cursor-pointer ${state.studioTab === "THEME" ? "text-kpmg-blue border-b-2 border-kpmg-blue bg-blue-50/40" : "text-slate-500"}">Colors & Theme</button>
            </div>
            ${state.studioTab === "WIDGETS" ? `<div class="flex-1 overflow-y-auto p-4 space-y-4">
                ${dash.is_certified ? `<div class="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900 flex items-center justify-between gap-2">
                    <span>Certified preset is locked. Clone it to add or resize widgets.</span>
                    <button type="button" data-dash-action="clone-active" class="px-2 py-1 rounded bg-kpmg-blue text-white font-semibold flex-shrink-0 cursor-pointer">Clone</button>
                </div>` : ""}
                <input type="text" data-dash-input="catalogSearch" data-dash-filter-target="dash-studio-catalog-list" value="${esc(state.catalogSearch)}" placeholder="Search widgets by metric or intent..."
                    class="w-full px-3 py-1.5 text-xs border border-slate-300 rounded-lg focus:outline-none focus:border-kpmg-blue"/>
                <div id="dash-studio-catalog-list" class="space-y-4">
                ${Object.keys(grouped).map((cat) => `<div class="space-y-2" data-dash-cat-group="true">
                    <div class="text-[10.5px] font-bold uppercase tracking-wider text-slate-400">${esc(cat)}</div>
                    ${grouped[cat].map((w) => `<div data-dash-filter-text="${esc(`${w.title || ""} ${w.description || ""} ${w.category || ""}`.toLowerCase())}" class="p-2.5 rounded-xl border border-slate-200 hover:border-kpmg-pacific bg-white flex items-start justify-between gap-2">
                        <div class="min-w-0">
                            <div class="text-xs font-semibold text-slate-800">${esc(w.title)}</div>
                            <div class="text-[11px] text-slate-500 leading-snug mt-0.5">${esc(w.description)}</div>
                        </div>
                        <button type="button" data-dash-action="add-widget" data-widget-type="${esc(w.widget_type)}" ${dash.is_certified ? "disabled" : ""}
                            class="px-2.5 py-1 rounded-lg text-[11px] font-semibold flex-shrink-0 ${dash.is_certified ? "bg-slate-100 text-slate-400 cursor-not-allowed" : "bg-kpmg-blue text-white hover:bg-kpmg-navy btn-tactile cursor-pointer"}">+ Add</button>
                    </div>`).join("")}
                </div>`).join("")}
                </div>
            </div>` : `<div class="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
                ${dash.is_certified ? `<div class="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900 flex items-center justify-between gap-2">
                    <span>Certified preset theme is locked. Clone to customize colors.</span>
                    <button type="button" data-dash-action="clone-active" class="px-2 py-1 rounded bg-kpmg-blue text-white font-semibold flex-shrink-0 cursor-pointer">Clone</button>
                </div>` : ""}
                <div>
                    <div class="text-[10.5px] font-bold uppercase tracking-wider text-slate-400 mb-2">Curated Institutional Presets</div>
                    <div class="grid grid-cols-2 gap-2">
                        ${(state.themePresets || []).map((p) => `<button type="button" data-dash-action="apply-theme-preset" data-preset-id="${esc(p.id)}" ${dash.is_certified ? "disabled" : ""}
                            class="p-2 rounded-xl border text-left transition ${t.preset_id === p.id ? "border-kpmg-blue ring-1 ring-kpmg-blue" : "border-slate-200"} ${dash.is_certified ? "opacity-60 cursor-not-allowed" : "hover:bg-slate-50 cursor-pointer"}">
                            <div class="flex items-center gap-1.5 mb-1">
                                <span class="w-3.5 h-3.5 rounded-full border border-slate-300" style="background:${esc(p.theme.canvas_bg)}"></span>
                                <span class="w-3.5 h-3.5 rounded-full" style="background:${esc(p.theme.primary_accent)}"></span>
                                <span class="w-3.5 h-3.5 rounded-full" style="background:${esc(p.theme.secondary_accent)}"></span>
                            </div>
                            <div class="font-semibold text-slate-800 truncate">${esc(p.name)}</div>
                        </button>`).join("")}
                    </div>
                </div>
                <div class="space-y-2.5 pt-2 border-t border-slate-200">
                    <div class="text-[10.5px] font-bold uppercase tracking-wider text-slate-400">Custom Color Tokens</div>
                    ${[
                        { key: "canvas_bg", label: "Canvas Background" },
                        { key: "card_bg", label: "Widget Card Surface" },
                        { key: "text_primary", label: "Primary Text" },
                        { key: "text_muted", label: "Secondary / Muted Text" },
                        { key: "primary_accent", label: "Primary Brand Accent" },
                        { key: "secondary_accent", label: "Secondary Chart Accent" },
                        { key: "border_color", label: "Card Border" },
                    ].map((cf) => `<div class="flex items-center justify-between gap-2">
                        <span class="text-slate-700 font-medium">${esc(cf.label)}</span>
                        <div class="flex items-center gap-1.5">
                            <input type="color" data-dash-theme-color="${esc(cf.key)}" value="${esc(t[cf.key])}" ${dash.is_certified ? "disabled" : ""} class="w-7 h-7 rounded border border-slate-300 cursor-pointer"/>
                            <input type="text" data-dash-theme-hex="${esc(cf.key)}" value="${esc(t[cf.key])}" ${dash.is_certified ? "disabled" : ""} class="w-20 px-2 py-1 text-[11px] font-mono border border-slate-300 rounded"/>
                        </div>
                    </div>`).join("")}
                    <div class="flex items-center justify-between gap-2 pt-1">
                        <span class="text-slate-700 font-medium">Surface Mode</span>
                        <select data-dash-theme-select="mode" ${dash.is_certified ? "disabled" : ""} class="px-2 py-1 border border-slate-300 rounded text-xs">
                            <option value="light" ${t.mode === "light" ? "selected" : ""}>Light</option>
                            <option value="dark" ${t.mode === "dark" ? "selected" : ""}>Dark</option>
                        </select>
                    </div>
                    <div class="flex items-center justify-between gap-2">
                        <span class="text-slate-700 font-medium">Chart Palette</span>
                        <select data-dash-theme-select="chart_palette" ${dash.is_certified ? "disabled" : ""} class="px-2 py-1 border border-slate-300 rounded text-xs">
                            <option value="corporate_blue" ${t.chart_palette === "corporate_blue" ? "selected" : ""}>Corporate Blue</option>
                            <option value="patina_gold" ${t.chart_palette === "patina_gold" ? "selected" : ""}>Patina & Kinpaku Gold</option>
                            <option value="cvd_safe" ${t.chart_palette === "cvd_safe" ? "selected" : ""}>CVD-Safe High Contrast</option>
                            <option value="monochrome" ${t.chart_palette === "monochrome" ? "selected" : ""}>Monochrome Print</option>
                        </select>
                    </div>
                </div>
                <div class="p-3 rounded-xl border ${wcagPass ? "bg-emerald-50 border-emerald-200 text-emerald-900" : "bg-rose-50 border-rose-200 text-rose-900"}">
                    <div class="flex items-center justify-between font-semibold">
                        <span>WCAG AA Contrast Check</span>
                        <span class="dash-num">${minRatio.toFixed(2)}:1 ${wcagPass ? "PASS" : "FAIL (< 4.5:1)"}</span>
                    </div>
                    ${!wcagPass && !dash.is_certified ? `<button type="button" data-dash-action="auto-fix-contrast" class="mt-2 px-2.5 py-1 rounded bg-rose-700 text-white text-[11px] font-semibold cursor-pointer">Auto-Fix Text Contrast</button>` : ""}
                </div>
                ${state.themeError ? `<div class="text-[11px] text-rose-600 font-medium">${esc(state.themeError)}</div>` : ""}
                ${!dash.is_certified ? `<button type="button" data-dash-action="save-theme" ${!wcagPass ? "disabled" : ""}
                    class="w-full py-2 rounded-lg font-semibold ${wcagPass ? "bg-kpmg-blue text-white hover:bg-kpmg-navy btn-tactile cursor-pointer" : "bg-slate-200 text-slate-400 cursor-not-allowed"}">Apply & Save Color Scheme</button>` : ""}
            </div>`}
        </div>`;
    }

    function renderCreateModal() {
        if (!state.createModalOpen) return "";
        const templates = getActiveList();
        return `<div class="fixed inset-0 bg-slate-900/50 backdrop-blur-xs z-[98] flex items-center justify-center p-4">
            <div class="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-md p-5 space-y-4 text-slate-900">
                <div class="flex items-center justify-between">
                    <h3 class="text-sm font-bold text-kpmg-navy">Create New Dashboard</h3>
                    <button type="button" data-dash-action="close-create-modal" class="text-slate-400 hover:text-slate-700 cursor-pointer">✕</button>
                </div>
                <div class="space-y-3 text-xs">
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Dashboard Name</label>
                        <input type="text" data-dash-create="name" value="${esc(state.createForm.name)}" placeholder="e.g., Q4 Boardroom Review"
                            class="w-full px-3 py-2 border border-slate-300 rounded-lg focus:outline-none focus:border-kpmg-blue"/>
                    </div>
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Description (Optional)</label>
                        <input type="text" data-dash-create="description" value="${esc(state.createForm.description)}" placeholder="Focused KPIs & variance highlights"
                            class="w-full px-3 py-2 border border-slate-300 rounded-lg focus:outline-none focus:border-kpmg-blue"/>
                    </div>
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Starting Layout</label>
                        <select data-dash-create="templateId" class="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white">
                            <option value="" ${!state.createForm.templateId ? "selected" : ""}>Blank Bento Canvas (Add widgets yourself)</option>
                            ${templates.map((t) => `<option value="${esc(t.dashboard_id)}" ${state.createForm.templateId === t.dashboard_id ? "selected" : ""}>Start from: ${esc(t.name)}</option>`).join("")}
                        </select>
                    </div>
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Initial Color Theme</label>
                        <select data-dash-create="presetTheme" class="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white">
                            ${(state.themePresets || []).map((p) => `<option value="${esc(p.id)}" ${state.createForm.presetTheme === p.id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}
                        </select>
                    </div>
                    <label class="flex items-center gap-2 pt-1 cursor-pointer">
                        <input type="checkbox" data-dash-create-check="pin" ${state.createForm.pin ? "checked" : ""}/>
                        <span class="font-medium text-slate-700">Pin as default landing dashboard</span>
                    </label>
                </div>
                <div class="flex justify-end gap-2 pt-2 border-t border-slate-100">
                    <button type="button" data-dash-action="close-create-modal" class="px-3.5 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 cursor-pointer">Cancel</button>
                    <button type="button" data-dash-action="submit-create" class="px-4 py-1.5 rounded-lg bg-kpmg-blue text-white text-xs font-semibold hover:bg-kpmg-navy btn-tactile cursor-pointer">Create Dashboard</button>
                </div>
            </div>
        </div>`;
    }

    function renderEditWidgetModal(dash) {
        if (!state.editWidgetId || !dash) return "";
        const w = (dash.widgets || []).find((x) => x.widget_id === state.editWidgetId);
        if (!w) return "";
        const catalogMeta = (state.widgetCatalog || []).find((c) => c.widget_type === w.widget_type) || {};
        return `<div class="fixed inset-0 bg-slate-900/50 backdrop-blur-xs z-[98] flex items-center justify-center p-4">
            <div class="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-md p-5 space-y-4 text-slate-900">
                <div class="flex items-center justify-between">
                    <h3 class="text-sm font-bold text-kpmg-navy">Configure Widget</h3>
                    <button type="button" data-dash-action="close-widget-modal" class="text-slate-400 hover:text-slate-700 cursor-pointer">✕</button>
                </div>
                <div class="space-y-3 text-xs">
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Widget Title</label>
                        <input id="dash-edit-w-title" type="text" value="${esc(w.title)}" class="w-full px-3 py-1.5 border border-slate-300 rounded-lg"/>
                    </div>
                    <div>
                        <label class="block font-semibold text-slate-700 mb-1">Subtitle</label>
                        <input id="dash-edit-w-subtitle" type="text" value="${esc(w.subtitle)}" class="w-full px-3 py-1.5 border border-slate-300 rounded-lg"/>
                    </div>
                    <div class="grid grid-cols-2 gap-3">
                        <div>
                            <label class="block font-semibold text-slate-700 mb-1">Width (12-Col Grid)</label>
                            <select id="dash-edit-w-w" class="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white">
                                ${[3, 4, 5, 6, 7, 8, 9, 12].map((cols) => `<option value="${cols}" ${Number(w.w) === cols ? "selected" : ""}>${cols} / 12 cols</option>`).join("")}
                            </select>
                        </div>
                        <div>
                            <label class="block font-semibold text-slate-700 mb-1">Height (Rows)</label>
                            <select id="dash-edit-w-h" class="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white">
                                ${[1, 2, 3, 4].map((rows) => `<option value="${rows}" ${Number(w.h) === rows ? "selected" : ""}>${rows}x Height</option>`).join("")}
                            </select>
                        </div>
                    </div>
                    ${catalogMeta.configurable_metrics ? `<div>
                        <label class="block font-semibold text-slate-700 mb-1">KPI Metric</label>
                        <select id="dash-edit-w-metric" class="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white">
                            ${catalogMeta.configurable_metrics.map((m) => `<option value="${esc(m.key)}" ${(w.options && w.options.metric_key) === m.key ? "selected" : ""}>${esc(m.label)}</option>`).join("")}
                        </select>
                    </div>` : ""}
                    ${w.widget_type === "custom_note_card" ? `<div>
                        <label class="block font-semibold text-slate-700 mb-1">Commentary Body</label>
                        <textarea id="dash-edit-w-body" rows="4" class="w-full px-3 py-2 border border-slate-300 rounded-lg">${esc((w.options && w.options.markdown_body) || "")}</textarea>
                    </div>` : ""}
                </div>
                <div class="flex justify-end gap-2 pt-2 border-t border-slate-100">
                    <button type="button" data-dash-action="close-widget-modal" class="px-3.5 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 cursor-pointer">Cancel</button>
                    <button type="button" data-dash-action="save-widget-modal" class="px-4 py-1.5 rounded-lg bg-kpmg-blue text-white text-xs font-semibold hover:bg-kpmg-navy btn-tactile cursor-pointer">Save Widget</button>
                </div>
            </div>
        </div>`;
    }

    function applyScopedThemeTokens(dash) {
        const root = document.getElementById("dash-canvas-root");
        const fsHost = document.getElementById("dash-fullscreen-host");
        if (!root || !dash) return;
        const t = (state.studioOpen && state.studioTab === "THEME" && state.themeDraft) ? state.themeDraft : pickSafeTheme(dash.theme);
        const modeVal = t.mode === "dark" ? "dark" : "light";
        const accentHex = safeHex(t.primary_accent, "#00338D");
        const accentFg = wcagContrast(accentHex, "#FFFFFF") >= wcagContrast(accentHex, "#0F172A") ? "#FFFFFF" : "#0F172A";
        const bgHex = safeHex(t.canvas_bg, "#FFFFFF");

        root.setAttribute("data-dash-mode", modeVal);
        root.style.setProperty("--dash-bg", bgHex);
        root.style.setProperty("--dash-card", safeHex(t.card_bg, "#FFFFFF"));
        root.style.setProperty("--dash-text", safeHex(t.text_primary, "#0F172A"));
        root.style.setProperty("--dash-muted", safeHex(t.text_muted, "#64748B"));
        root.style.setProperty("--dash-accent", accentHex);
        root.style.setProperty("--dash-accent-fg", accentFg);
        root.style.setProperty("--dash-accent-2", safeHex(t.secondary_accent, "#0091DA"));
        root.style.setProperty("--dash-border", safeHex(t.border_color, "#E2E8F0"));
        if (fsHost) {
            fsHost.style.setProperty("--dash-bg", bgHex);
        }
    }

    // ------------------------------------------------------------------
    // Primary Render (Renders into #view-dashboards OR #dash-fullscreen-host)
    // ------------------------------------------------------------------
    function render() {
        const normalContainer = document.getElementById("view-dashboards");
        const fsHost = document.getElementById("dash-fullscreen-host");
        if (!normalContainer) return;

        bindEventsOnce(normalContainer);
        if (fsHost) bindEventsOnce(fsHost);
        bindDocumentListenersOnce();

        const targetContainer = (state.fullscreen && fsHost) ? fsHost : normalContainer;
        if (fsHost) {
            if (state.fullscreen) {
                fsHost.classList.remove("hidden");
                normalContainer.innerHTML = "";
            } else {
                fsHost.classList.add("hidden");
                fsHost.innerHTML = "";
            }
        }

        const activeDash = getActiveDashboard();
        const noticeText = (state.dataPayload && state.dataPayload.notice) || "";
        const d = state.dataPayload || {};
        const verLabel = (d.audit_version_meta && d.audit_version_meta.label) || "Pre-Audit";

        const html = `<div id="dash-workspace" class="w-full min-w-0">
            <div id="dash-canvas-root" class="${state.fullscreen ? "min-h-screen px-6 py-4" : "min-h-[calc(100vh-7rem)]"} flex flex-col space-y-3.5">
                <!-- Single Quiet Step-7-Aligned Toolbar -->
                <div class="flex flex-wrap xl:flex-nowrap items-center justify-between gap-2 border-b pb-2.5 min-w-0" style="border-color:var(--dash-border)">
                    ${renderTabsHtml(activeDash)}
                    ${renderRightControlsHtml(activeDash)}
                </div>

                <!-- Active Filter / Context Micro-Strip (only shown when cross-filtered or in customize mode or Post-Audit) -->
                ${(state.entityScope !== "ALL" || Number(state.auditVersion || 0) > 0 || state.customizeMode) ? `<div class="flex flex-wrap items-center gap-2 text-[11px]">
                    ${Number(state.auditVersion || 0) > 0 ? `<span class="px-2 py-0.5 rounded bg-blue-50 text-kpmg-blue border border-blue-200 font-semibold">${esc(verLabel)}</span>` : ""}
                    ${state.entityScope !== "ALL" ? `<button type="button" data-dash-action="clear-entity-filter" class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full font-semibold dash-accent-bg cursor-pointer">
                        Entity: ${esc(state.entityScope)} <span>✕</span>
                    </button>` : ""}
                    ${state.customizeMode ? `<span class="px-2.5 py-0.5 rounded bg-blue-50 text-kpmg-blue border border-blue-200 font-medium">Editing Mode — Drag cards to reorder or use W/H controls</span>
                    <button type="button" data-dash-action="toggle-customize" class="px-2.5 py-0.5 rounded bg-kpmg-blue text-white font-semibold cursor-pointer">Done Editing</button>` : ""}
                </div>` : ""}

                <!-- Status / Notice Strip -->
                ${state.statusBanner ? `<div class="px-3.5 py-2 rounded-lg text-xs font-medium flex items-center justify-between border" style="border-color:${state.statusBanner.type === "error" ? "#FCA5A5" : "#93C5FD"};background:${state.statusBanner.type === "error" ? "rgba(239,68,68,0.08)" : "rgba(59,130,246,0.08)"}">
                    <span>${esc(state.statusBanner.text)}</span>
                    <button type="button" data-dash-action="dismiss-banner" class="ml-3 font-bold cursor-pointer">✕</button>
                </div>` : ""}
                ${noticeText ? `<div class="px-3.5 py-2 rounded-lg text-xs border" style="border-color:var(--dash-border);background:var(--dash-subcard)">${esc(noticeText)}</div>` : ""}

                <!-- Bento Canvas -->
                <div class="flex-1 ${state.customizeMode ? "dash-customize-active" : ""}">
                    ${state.loading && !state.dataPayload ? `<div class="py-16 text-center text-xs dash-muted">Loading live consolidation metrics...</div>` : ""}
                    ${activeDash && activeDash.widgets && activeDash.widgets.length ? `<div class="dash-bento-grid">
                        ${activeDash.widgets.map((w) => {
                            const canMutate = state.customizeMode && !activeDash.is_certified;
                            const wNum = Number(w.w || 6);
                            const wTab = wNum <= 3 ? 3 : 6;
                            return `<section class="dash-widget-card" data-widget-id="${esc(w.widget_id)}" draggable="${canMutate ? "true" : "false"}"
                                style="--dash-w:${wNum};--dash-w-tab:${wTab};--dash-h:${Number(w.h || 2)};">
                                <header class="flex items-start justify-between gap-2 mb-2 flex-shrink-0">
                                    <div class="min-w-0">
                                        <h3 class="text-xs font-bold tracking-tight truncate">${esc(w.title)}</h3>
                                        ${w.subtitle ? `<p class="text-[10.5px] dash-muted truncate">${esc(w.subtitle)}</p>` : ""}
                                    </div>
                                    ${canMutate ? `<div class="flex items-center gap-1 flex-shrink-0 text-[10.5px]">
                                        <button type="button" data-dash-action="nudge-widget" data-dir="-1" data-widget-id="${esc(w.widget_id)}" title="Move Earlier" class="px-1.5 py-0.5 rounded border cursor-pointer" style="border-color:var(--dash-border)">←</button>
                                        <button type="button" data-dash-action="nudge-widget" data-dir="1" data-widget-id="${esc(w.widget_id)}" title="Move Later" class="px-1.5 py-0.5 rounded border cursor-pointer" style="border-color:var(--dash-border)">→</button>
                                        <button type="button" data-dash-action="cycle-width" data-widget-id="${esc(w.widget_id)}" title="Resize Width (Cols)" class="px-1.5 py-0.5 rounded border dash-num cursor-pointer" style="border-color:var(--dash-border)">W:${Number(w.w)}</button>
                                        <button type="button" data-dash-action="cycle-height" data-widget-id="${esc(w.widget_id)}" title="Resize Height (Rows)" class="px-1.5 py-0.5 rounded border dash-num cursor-pointer" style="border-color:var(--dash-border)">H:${Number(w.h)}</button>
                                        <button type="button" data-dash-action="edit-widget" data-widget-id="${esc(w.widget_id)}" title="Configure Widget" class="px-1.5 py-0.5 rounded border cursor-pointer" style="border-color:var(--dash-border)">Edit</button>
                                        <button type="button" data-dash-action="remove-widget" data-widget-id="${esc(w.widget_id)}" title="Remove Widget" class="px-1.5 py-0.5 rounded border text-rose-600 cursor-pointer" style="border-color:var(--dash-border)">✕</button>
                                    </div>` : ""}
                                </header>
                                <div class="dash-widget-body">
                                    ${renderWidgetBody(w, activeDash)}
                                </div>
                            </section>`;
                        }).join("")}
                    </div>` : `<div class="py-16 text-center rounded-xl border border-dashed space-y-3" style="border-color:var(--dash-border);background:var(--dash-subcard)">
                        <p class="text-sm font-semibold">This dashboard canvas is empty.</p>
                        <p class="text-xs dash-muted">Open Dashboard Studio → Widget Catalog to add financial KPIs, trends, close funnels, or commentary cards.</p>
                        <button type="button" data-dash-action="open-studio" data-tab="WIDGETS" class="px-4 py-2 rounded text-xs font-semibold dash-accent-bg btn-tactile cursor-pointer">+ Add Widgets</button>
                    </div>`}
                </div>
            </div>
            ${renderStudioDrawer(activeDash)}
            ${renderCreateModal()}
            ${renderEditWidgetModal(activeDash)}
        </div>`;

        targetContainer.innerHTML = html;
        applyScopedThemeTokens(activeDash);
    }

    // ------------------------------------------------------------------
    // Delegated Event Handlers (Bound on both #view-dashboards & #dash-fullscreen-host)
    // ------------------------------------------------------------------
    function bindDocumentListenersOnce() {
        if (state.docListenersBound) return;
        state.docListenersBound = true;

        document.addEventListener("click", (e) => {
            if (!state.openPopover) return;
            if (!e.target.closest("[data-dash-popover-scope='true']")) {
                state.openPopover = null;
                render();
            }
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") {
                if (state.openPopover) {
                    state.openPopover = null;
                    render();
                } else if (state.fullscreen) {
                    state.fullscreen = false;
                    render();
                }
            }
        });
    }

    function bindEventsOnce(container) {
        if (!container || container.dataset.dashBound === "1") return;
        container.dataset.dashBound = "1";

        container.addEventListener("click", async (e) => {
            const btn = e.target.closest("[data-dash-action]");
            if (!btn) return;
            const action = btn.dataset.dashAction;
            const activeDash = getActiveDashboard();

            if (action === "toggle-popover") {
                e.stopPropagation();
                const target = btn.dataset.popover || null;
                state.openPopover = (state.openPopover === target) ? null : target;
                render();
                return;
            }
            if (action === "dismiss-banner") {
                state.statusBanner = null;
                render();
                return;
            }
            if (action === "select-dashboard") {
                state.openPopover = null;
                state.activeDashboardId = btn.dataset.dashboardId || "";
                const d = getActiveDashboard();
                if (d) state.themeDraft = pickSafeTheme(d.theme);
                if (d && d.is_certified) state.customizeMode = false;
                render();
                return;
            }
            if (action === "open-client") {
                const cid = btn.dataset.companyId;
                if (cid) {
                    state.scope = "COMPANY";
                    state.companyId = cid;
                    state.runId = "";
                    state.entityScope = "ALL";
                    state.openPopover = null;
                    if (typeof window.dashboardSwitchCompany === "function") {
                        await window.dashboardSwitchCompany(cid);
                    }
                    await refreshAll(false);
                }
                return;
            }
            if (action === "go-companies") {
                state.fullscreen = false;
                if (typeof switchNavSection === "function") switchNavSection("COMPANIES");
                return;
            }
            if (action === "jump-step") {
                const stepNum = parseInt(btn.dataset.step || "1", 10);
                const openHitl = btn.dataset.openHitl === "1";
                if (typeof window.dashboardNavigateToRunStep === "function" && state.companyId && state.runId) {
                    state.fullscreen = false;
                    render();
                    await window.dashboardNavigateToRunStep(state.companyId, state.runId, stepNum, openHitl);
                } else {
                    showBanner("info", "No active consolidation run selected yet. Create a run in Consolidation first.");
                }
                return;
            }
            if (action === "cross-filter-entity") {
                const ec = btn.dataset.entityCode || "ALL";
                state.entityScope = state.entityScope === ec ? "ALL" : ec;
                await loadDashboardData();
                render();
                return;
            }
            if (action === "clear-entity-filter") {
                state.entityScope = "ALL";
                await loadDashboardData();
                render();
                return;
            }
            if (action === "toggle-client-safe") {
                state.openPopover = null;
                state.clientSafeMode = !state.clientSafeMode;
                if (state.clientSafeMode && state.scope === "PORTFOLIO") {
                    state.scope = "COMPANY";
                    await refreshAll(false);
                } else {
                    await loadDashboardData();
                    render();
                }
                return;
            }
            if (action === "toggle-fullscreen") {
                state.openPopover = null;
                state.fullscreen = !state.fullscreen;
                render();
                return;
            }
            if (action === "pin-active" && activeDash) {
                state.openPopover = null;
                try {
                    await apiFetch(`/api/dashboards/${encodeURIComponent(activeDash.dashboard_id)}/pin`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ scope: activeDash.scope, company_id: activeDash.scope === "COMPANY" ? state.companyId : null }),
                    });
                    await loadDashboardsList(true);
                    showBanner("success", `'${activeDash.name}' pinned as landing dashboard.`);
                } catch (err) {
                    showBanner("error", err.message);
                }
                return;
            }
            if (action === "clone-active" && activeDash) {
                state.openPopover = null;
                try {
                    const qs = new URLSearchParams({ scope: activeDash.scope });
                    if (activeDash.scope === "COMPANY" && state.companyId) qs.set("company_id", state.companyId);
                    const res = await apiFetch(`/api/dashboards/${encodeURIComponent(activeDash.dashboard_id)}/clone?${qs.toString()}`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ company_id: activeDash.scope === "COMPANY" ? state.companyId : null }),
                    });
                    await loadDashboardsList(false);
                    if (res.dashboard) state.activeDashboardId = res.dashboard.dashboard_id;
                    state.customizeMode = true;
                    showBanner("success", `Cloned '${activeDash.name}' — ready to customize.`);
                } catch (err) {
                    showBanner("error", err.message);
                }
                return;
            }
            if ((action === "delete-active" || action === "delete-by-id")) {
                const targetId = action === "delete-by-id" ? btn.dataset.dashboardId : (activeDash && activeDash.dashboard_id);
                const targetDash = getActiveList().find((x) => x.dashboard_id === targetId);
                if (!targetDash || targetDash.is_certified) return;
                state.openPopover = null;
                try {
                    const qs = new URLSearchParams({ scope: targetDash.scope });
                    if (targetDash.scope === "COMPANY" && state.companyId) qs.set("company_id", state.companyId);
                    await apiFetch(`/api/dashboards/${encodeURIComponent(targetDash.dashboard_id)}?${qs.toString()}`, { method: "DELETE" });
                    state.customizeMode = false;
                    state.studioOpen = false;
                    await loadDashboardsList(false);
                    showBanner("success", `Deleted '${targetDash.name}'.`);
                } catch (err) {
                    showBanner("error", err.message);
                }
                return;
            }
            if (action === "toggle-customize" && activeDash) {
                state.openPopover = null;
                if (activeDash.is_certified && !state.customizeMode) {
                    showBanner("info", "Certified presets are read-only. Use 'Clone & Customize' from the menu.");
                    return;
                }
                state.customizeMode = !state.customizeMode;
                if (state.customizeMode && !state.studioOpen) state.studioOpen = true;
                render();
                return;
            }
            if (action === "open-studio") {
                state.openPopover = null;
                state.studioOpen = true;
                state.studioTab = btn.dataset.tab === "THEME" ? "THEME" : "WIDGETS";
                if (activeDash) state.themeDraft = pickSafeTheme(activeDash.theme);
                render();
                return;
            }
            if (action === "close-studio") {
                state.studioOpen = false;
                state.themeError = "";
                render();
                return;
            }
            if (action === "studio-tab") {
                state.studioTab = btn.dataset.tab === "THEME" ? "THEME" : "WIDGETS";
                if (activeDash) state.themeDraft = pickSafeTheme(activeDash.theme);
                render();
                return;
            }
            if (action === "open-create-modal") {
                state.openPopover = null;
                const list = getActiveList();
                state.createForm = {
                    name: "",
                    description: "",
                    templateId: list[0] ? list[0].dashboard_id : "",
                    presetTheme: "kpmg_light",
                    pin: false,
                };
                state.createModalOpen = true;
                render();
                return;
            }
            if (action === "close-create-modal") {
                state.createModalOpen = false;
                render();
                return;
            }
            if (action === "submit-create") {
                const cleanName = String(state.createForm.name || "").trim();
                if (!cleanName) {
                    showBanner("error", "Please enter a Dashboard Name.");
                    return;
                }
                try {
                    const presetObj = (state.themePresets || []).find((p) => p.id === state.createForm.presetTheme);
                    const res = await apiFetch("/api/dashboards", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            scope: state.scope,
                            company_id: state.scope === "COMPANY" ? state.companyId : null,
                            name: cleanName,
                            description: state.createForm.description || "",
                            template_id: state.createForm.templateId || null,
                            theme: presetObj ? presetObj.theme : null,
                            pin_as_default: Boolean(state.createForm.pin),
                        }),
                    });
                    state.createModalOpen = false;
                    await loadDashboardsList(false);
                    if (res.dashboard) state.activeDashboardId = res.dashboard.dashboard_id;
                    state.customizeMode = true;
                    showBanner("success", `Created dashboard '${cleanName}'.`);
                } catch (err) {
                    showBanner("error", err.message);
                }
                return;
            }
            if (action === "add-widget" && activeDash && !activeDash.is_certified) {
                const wt = btn.dataset.widgetType;
                const cat = (state.widgetCatalog || []).find((c) => c.widget_type === wt);
                if (!cat) return;
                const nextWidgets = (activeDash.widgets || []).map((w) => ({ ...w }));
                nextWidgets.push({
                    widget_id: `w_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
                    widget_type: cat.widget_type,
                    title: cat.title,
                    subtitle: "",
                    x: 0,
                    y: nextWidgets.length * 2,
                    w: cat.default_w || 6,
                    h: cat.default_h || 2,
                    options: { metric_key: "revenue", row_limit: 10, show_delta: true, markdown_body: "", hide_in_client_safe: !cat.client_safe },
                });
                await saveActiveDashboardPatch({ widgets: nextWidgets });
                return;
            }
            if (action === "remove-widget" && activeDash && !activeDash.is_certified) {
                const wid = btn.dataset.widgetId;
                const nextWidgets = (activeDash.widgets || []).filter((w) => w.widget_id !== wid);
                await saveActiveDashboardPatch({ widgets: nextWidgets });
                return;
            }
            if (action === "nudge-widget" && activeDash && !activeDash.is_certified) {
                const wid = btn.dataset.widgetId;
                const dir = parseInt(btn.dataset.dir || "1", 10);
                const listW = (activeDash.widgets || []).slice();
                const idx = listW.findIndex((w) => w.widget_id === wid);
                const target = idx + dir;
                if (idx >= 0 && target >= 0 && target < listW.length) {
                    const tmp = listW[idx];
                    listW[idx] = listW[target];
                    listW[target] = tmp;
                    await saveActiveDashboardPatch({ widgets: listW });
                }
                return;
            }
            if (action === "cycle-width" && activeDash && !activeDash.is_certified) {
                const wid = btn.dataset.widgetId;
                const steps = [3, 4, 6, 8, 12];
                const nextWidgets = (activeDash.widgets || []).map((w) => {
                    if (w.widget_id !== wid) return w;
                    const idx = steps.indexOf(Number(w.w));
                    const nextW = steps[(idx + 1) % steps.length];
                    return { ...w, x: 0, w: nextW };
                });
                await saveActiveDashboardPatch({ widgets: nextWidgets });
                return;
            }
            if (action === "cycle-height" && activeDash && !activeDash.is_certified) {
                const wid = btn.dataset.widgetId;
                const steps = [1, 2, 3, 4];
                const nextWidgets = (activeDash.widgets || []).map((w) => {
                    if (w.widget_id !== wid) return w;
                    const idx = steps.indexOf(Number(w.h));
                    const nextH = steps[(idx + 1) % steps.length];
                    return { ...w, h: nextH };
                });
                await saveActiveDashboardPatch({ widgets: nextWidgets });
                return;
            }
            if (action === "edit-widget" && activeDash && !activeDash.is_certified) {
                state.editWidgetId = btn.dataset.widgetId || null;
                render();
                return;
            }
            if (action === "close-widget-modal") {
                state.editWidgetId = null;
                render();
                return;
            }
            if (action === "save-widget-modal" && activeDash && !activeDash.is_certified && state.editWidgetId) {
                const ttlEl = document.getElementById("dash-edit-w-title");
                const subEl = document.getElementById("dash-edit-w-subtitle");
                const wEl = document.getElementById("dash-edit-w-w");
                const hEl = document.getElementById("dash-edit-w-h");
                const metEl = document.getElementById("dash-edit-w-metric");
                const bodyEl = document.getElementById("dash-edit-w-body");

                const nextWidgets = (activeDash.widgets || []).map((w) => {
                    if (w.widget_id !== state.editWidgetId) return w;
                    const opts = { ...(w.options || {}) };
                    if (metEl) opts.metric_key = metEl.value;
                    if (bodyEl) opts.markdown_body = bodyEl.value;
                    return {
                        ...w,
                        title: (ttlEl && ttlEl.value.trim()) || w.title,
                        subtitle: subEl ? subEl.value.trim() : w.subtitle,
                        w: wEl ? parseInt(wEl.value, 10) : w.w,
                        h: hEl ? parseInt(hEl.value, 10) : w.h,
                        x: 0,
                        options: opts,
                    };
                });
                state.editWidgetId = null;
                await saveActiveDashboardPatch({ widgets: nextWidgets });
                return;
            }
            if (action === "apply-theme-preset" && activeDash && !activeDash.is_certified) {
                const pid = btn.dataset.presetId;
                const found = (state.themePresets || []).find((p) => p.id === pid);
                if (found) {
                    state.themeDraft = pickSafeTheme(found.theme);
                    state.themeError = "";
                    render();
                }
                return;
            }
            if (action === "auto-fix-contrast" && state.themeDraft) {
                const fixed = autoFixTextContrast(state.themeDraft.card_bg, state.themeDraft.canvas_bg);
                state.themeDraft.text_primary = fixed.text_primary;
                state.themeDraft.text_muted = fixed.text_muted;
                state.themeDraft.mode = fixed.mode;
                state.themeDraft.preset_id = "custom";
                state.themeError = "";
                render();
                return;
            }
            if (action === "save-theme" && activeDash && !activeDash.is_certified && state.themeDraft) {
                state.themeError = "";
                await saveActiveDashboardPatch({ theme: state.themeDraft });
                showBanner("success", "Color scheme saved.");
                return;
            }
            if (action === "generate-ai-brief") {
                const cacheKey = `${state.companyId}|${state.runId}|${state.auditVersion}|${state.entityScope}|${state.denomination}`;
                state.aiBriefByKey[cacheKey] = { loading: true };
                render();
                try {
                    const res = await apiFetch("/api/dashboards/ai-brief", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            scope: "COMPANY",
                            company_id: state.companyId,
                            run_id: state.runId || null,
                            audit_version: Number(state.auditVersion || 0),
                            entity_scope: state.entityScope || "ALL",
                            denomination: state.denomination || "units",
                            client_safe_mode: state.clientSafeMode,
                        }),
                    });
                    state.aiBriefByKey[cacheKey] = { loading: false, ...res };
                } catch (err) {
                    state.aiBriefByKey[cacheKey] = { loading: false, status: "OFFLINE", error: err.message || "AI Insights Offline" };
                }
                render();
            }
        });

        container.addEventListener("change", async (e) => {
            const sel = e.target.closest("[data-dash-select]");
            if (sel) {
                const field = sel.dataset.dashSelect;
                if (field === "scope") {
                    state.scope = sel.value === "PORTFOLIO" ? "PORTFOLIO" : "COMPANY";
                    state.customizeMode = false;
                    state.studioOpen = false;
                    state.openPopover = null;
                    await refreshAll(false);
                } else if (field === "companyId") {
                    state.companyId = sel.value;
                    state.runId = "";
                    state.auditVersion = 0;
                    state.entityScope = "ALL";
                    if (typeof window.dashboardSwitchCompany === "function" && state.companyId) {
                        await window.dashboardSwitchCompany(state.companyId);
                    }
                    await refreshAll(false);
                } else if (field === "runId") {
                    state.runId = sel.value;
                    state.auditVersion = 0;
                    await loadDashboardData();
                    render();
                } else if (field === "auditVersion") {
                    state.auditVersion = parseInt(sel.value || "0", 10);
                    state.openPopover = null;
                    await loadDashboardData();
                    render();
                } else if (field === "entityScope") {
                    state.entityScope = sel.value || "ALL";
                    state.openPopover = null;
                    await loadDashboardData();
                    render();
                }
                return;
            }

            const crSel = e.target.closest("[data-dash-create]");
            if (crSel) {
                state.createForm[crSel.dataset.dashCreate] = crSel.value;
                return;
            }
            const crChk = e.target.closest("[data-dash-create-check]");
            if (crChk) {
                state.createForm[crChk.dataset.dashCreateCheck] = crChk.checked;
                return;
            }
            const thSel = e.target.closest("[data-dash-theme-select]");
            if (thSel && state.themeDraft) {
                state.themeDraft[thSel.dataset.dashThemeSelect] = thSel.value;
                state.themeDraft.preset_id = "custom";
                render();
                return;
            }
            const thColor = e.target.closest("[data-dash-theme-color]");
            if (thColor && state.themeDraft && isValidHex(thColor.value)) {
                state.themeDraft[thColor.dataset.dashThemeColor] = thColor.value.toUpperCase();
                state.themeDraft.preset_id = "custom";
                render();
            }
        });

        container.addEventListener("input", (e) => {
            const inp = e.target.closest("[data-dash-input]");
            if (inp) {
                state[inp.dataset.dashInput] = inp.value;
                const tgtId = inp.dataset.dashFilterTarget;
                const tgtEl = tgtId ? container.querySelector(`#${tgtId}`) : null;
                if (tgtEl) {
                    const q = String(inp.value || "").trim().toLowerCase();
                    let visible = 0;
                    tgtEl.querySelectorAll("[data-dash-filter-text]").forEach(rowEl => {
                        const match = !q || (rowEl.dataset.dashFilterText || "").includes(q);
                        rowEl.style.display = match ? "" : "none";
                        if (match) visible++;
                    });
                    tgtEl.querySelectorAll("[data-dash-cat-group]").forEach(grpEl => {
                        const hasVis = Array.from(grpEl.querySelectorAll("[data-dash-filter-text]")).some(x => x.style.display !== "none");
                        grpEl.style.display = hasVis ? "" : "none";
                    });
                    const cntEl = container.querySelector(`[data-dash-filter-count="${tgtId}"]`);
                    if (cntEl) {
                        const suffix = tgtId.includes("portfolio") ? "clients" : "entities";
                        cntEl.textContent = `${visible} ${suffix}`;
                    }
                    return;
                }
                render();
                const nextInp = container.querySelector(`[data-dash-input="${inp.dataset.dashInput}"]`);
                if (nextInp) {
                    nextInp.focus();
                    const len = nextInp.value.length;
                    try { nextInp.setSelectionRange(len, len); } catch (_) {}
                }
                return;
            }
            const crInp = e.target.closest("[data-dash-create]");
            if (crInp) {
                state.createForm[crInp.dataset.dashCreate] = crInp.value;
                return;
            }
            const thHex = e.target.closest("[data-dash-theme-hex]");
            if (thHex && state.themeDraft) {
                const v = thHex.value.trim();
                if (isValidHex(v)) {
                    state.themeDraft[thHex.dataset.dashThemeHex] = v.toUpperCase();
                    state.themeDraft.preset_id = "custom";
                    state.themeError = "";
                    applyScopedThemeTokens(getActiveDashboard());
                }
            }
        });

        // Drag-and-Drop Reordering in Customize Mode
        container.addEventListener("dragstart", (e) => {
            const card = e.target.closest(".dash-widget-card[draggable='true']");
            if (!card) return;
            state.dragWidgetId = card.dataset.widgetId;
            card.classList.add("dash-dragging");
            if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
        });
        container.addEventListener("dragover", (e) => {
            const card = e.target.closest(".dash-widget-card");
            if (!card || !state.dragWidgetId || card.dataset.widgetId === state.dragWidgetId) return;
            e.preventDefault();
            card.classList.add("dash-drag-over");
        });
        container.addEventListener("dragleave", (e) => {
            const card = e.target.closest(".dash-widget-card");
            if (card) card.classList.remove("dash-drag-over");
        });
        container.addEventListener("drop", async (e) => {
            const card = e.target.closest(".dash-widget-card");
            if (!card || !state.dragWidgetId) return;
            e.preventDefault();
            card.classList.remove("dash-drag-over");
            const targetId = card.dataset.widgetId;
            const dash = getActiveDashboard();
            if (!dash || dash.is_certified || targetId === state.dragWidgetId) return;
            const listW = (dash.widgets || []).slice();
            const fromIdx = listW.findIndex((w) => w.widget_id === state.dragWidgetId);
            const toIdx = listW.findIndex((w) => w.widget_id === targetId);
            if (fromIdx >= 0 && toIdx >= 0) {
                const [moved] = listW.splice(fromIdx, 1);
                listW.splice(toIdx, 0, moved);
                await saveActiveDashboardPatch({ widgets: listW });
            }
        });
        container.addEventListener("dragend", () => {
            state.dragWidgetId = null;
            container.querySelectorAll(".dash-dragging, .dash-drag-over").forEach((el) => {
                el.classList.remove("dash-dragging", "dash-drag-over");
            });
        });
    }

    window.onDashboardDenominationChange = async function (val) {
        state.denomination = val || "units";
        await loadDashboardData();
        render();
    };

    window.renderDashboardWorkspace = async function () {
        state.companyId = resolveInitialCompanyId() || state.companyId;
        await refreshAll(true);
    };
})();
