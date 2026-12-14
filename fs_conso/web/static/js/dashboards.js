/**
 * Enterprise Dashboards Workspace
 *
 * Purely additive analytical & observability layer built on top of existing
 * Consolidation, Audit, Company Profile, and Multi-Period engines.
 * - Dual-Scope: Firm Portfolio (Internal) + Company-Scoped (Certified + N Custom)
 * - 12-Col Responsive Bento Grid with Drag-Reorder & Width/Height Resizing
 * - Scoped CSS-Variable Color Scheme Studio with Live WCAG AA (4.5:1) Validation
 * - Zero-Dependency SVG Charts, Cross-Filtering, Client-Safe Mode, & Honest AI Brief
 */

(function () {
    "use strict";

    const CHART_PALETTES = {
        corporate_blue: ["#00338D", "#0091DA", "#0D9488", "#6366F1", "#475569", "#0EA5E9"],
        patina_gold: ["#0D9488", "#D4AF37", "#00338D", "#0EA5E9", "#B45309", "#64748B"],
        cvd_safe: ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00"],
        monochrome: ["#0F172A", "#334155", "#64748B", "#94A3B8", "#475569", "#CBD5E1"],
    };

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

    const state = {
        initialized: false,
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
        aiBriefByKey: {}, // cache key -> { loading, status, summary, bullets, error, model }
        statusBanner: null, // { type: "info"|"error"|"success", text }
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
            return { text_primary: "#0F172A", text_muted: "#475569", mode: "light" };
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
        if (abs >= 1e7) return `${sign}${(abs / 1e7).toFixed(1)}Cr`;
        if (abs >= 1e5) return `${sign}${(abs / 1e5).toFixed(1)}L`;
        if (abs >= 1e3) return `${sign}${(abs / 1e3).toFixed(1)}K`;
        return `${sign}${abs.toFixed(0)}`;
    }

    function fmtKpiVal(curr, val) {
        if (val === null || val === undefined || isNaN(val)) return `${curr} —`;
        const full = `${curr} ${fmtNum(val)}`;
        if (full.length <= 16) return full;
        return `${curr} ${fmtCompact(val)}`;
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
            canvas_bg: safeHex(src.canvas_bg, "#F8FAFC"),
            card_bg: safeHex(src.card_bg, "#FFFFFF"),
            text_primary: safeHex(src.text_primary, "#0F172A"),
            text_muted: safeHex(src.text_muted, "#475569"),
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
            }, 3200);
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
        const W = 540;
        const H = 205;
        const padL = 52;
        const padR = 52;
        const padT = 22;
        const padB = 34;
        const plotW = W - padL - padR;
        const plotH = H - padT - padB;

        const maxRev = Math.max(1, ...points.map((p) => Math.abs(Number(p.revenue || 0))));
        const patVals = points.map((p) => Number(p.pat || 0));
        const minPat = Math.min(0, ...patVals);
        const maxPat = Math.max(1, ...patVals);
        const patSpan = Math.max(1, maxPat - minPat);

        const slotW = plotW / points.length;
        const barW = Math.min(44, Math.max(18, slotW * 0.5));
        const barCol = palette[0] || "#00338D";
        const lineCol = palette[2] || "#0D9488";

        const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = padT + plotH * (1 - t);
            const lbl = fmtCompact(maxRev * t);
            return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--dash-border)" stroke-dasharray="3 3" stroke-width="1"/>
                    <text x="${padL - 6}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="var(--dash-muted)" font-size="9.5" font-family="JetBrains Mono, monospace">${esc(lbl)}</text>`;
        }).join("");

        const bars = points.map((p, i) => {
            const rev = Math.max(0, Number(p.revenue || 0));
            const h = (rev / maxRev) * plotH;
            const x = padL + i * slotW + (slotW - barW) / 2;
            const y = padT + plotH - h;
            const lbl = String(p.label || "").slice(0, 11);
            return `<g>
                <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, h).toFixed(1)}" rx="5" fill="${esc(barCol)}" opacity="0.88">
                    <title>${esc(p.run_name)}: Revenue ${esc(fmtNum(p.revenue))} | PAT ${esc(fmtNum(p.pat))}</title>
                </rect>
                <text x="${(x + barW / 2).toFixed(1)}" y="${(y - 5).toFixed(1)}" text-anchor="middle" fill="var(--dash-text)" font-size="9" font-weight="600" font-family="JetBrains Mono, monospace">${esc(fmtCompact(p.revenue))}</text>
                <text x="${(x + barW / 2).toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="var(--dash-muted)" font-size="9.5">${esc(lbl)}</text>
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
            <svg viewBox="0 0 ${W} ${H}" class="w-full h-full max-h-[230px]" preserveAspectRatio="xMidYMid meet">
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
        const ringColor = s >= 95 ? "#10B981" : (s >= 75 ? "#F59E0B" : accent);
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

        // Portfolio Widgets
        if (type === "portfolio_kpis") {
            const pk = d.portfolio_kpis || {};
            const tiles = [
                { label: "Active Clients", val: fmtNum(pk.total_clients || 0, 0), sub: `${pk.total_runs || 0} total runs` },
                { label: "Completed Runs", val: fmtNum(pk.completed_runs || 0, 0), sub: `${pk.audit_locked_runs || 0} audit-locked` },
                { label: "Open Blockers", val: fmtNum(pk.total_open_blockers || 0, 0), sub: `${pk.clients_with_blockers || 0} clients needing action`, alert: (pk.total_open_blockers || 0) > 0 },
            ];
            if (!state.clientSafeMode) {
                tiles.push({ label: "Portfolio AI Spend", val: `$${Number(pk.total_cost_usd || 0).toFixed(4)}`, sub: `₹${Number(pk.total_cost_inr || 0).toFixed(2)} | ${fmtCompact(pk.total_tokens || 0)} tok` });
            }
            return `<div class="grid grid-cols-2 lg:grid-cols-4 gap-3 my-auto">
                ${tiles.map((t) => `<div class="p-3 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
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
                <input type="text" data-dash-input="portfolioSearch" value="${esc(state.portfolioSearch)}" placeholder="Filter client engagements..."
                    class="px-2.5 py-1 text-xs rounded-lg border w-56 focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)"/>
                <span class="text-[11px] dash-muted">${esc(clients.length)} clients</span>
            </div>
            <div class="dash-scroll-area">
                <table class="dash-table">
                    <thead><tr>
                        <th>Client</th><th>Entities</th><th>Latest Run</th><th>Period</th><th>Status</th><th class="text-right">Blockers</th><th class="text-right">Score</th>
                        ${state.clientSafeMode ? "" : `<th class="text-right">AI Cost</th>`}
                        <th></th>
                    </tr></thead>
                    <tbody>
                        ${clients.length ? clients.map((c) => `<tr class="dash-clickable-row" data-dash-action="open-client" data-company-id="${esc(c.company_id)}">
                            <td><div class="font-semibold">${esc(c.company_name)}</div><div class="text-[10px] dash-num dash-muted">${esc(c.company_code)} · ${esc(c.reporting_currency)}</div></td>
                            <td class="dash-num">${esc(c.entity_count)}</td>
                            <td>${esc(c.latest_run_name)}</td>
                            <td class="dash-num">${esc(c.latest_period)}</td>
                            <td><span class="text-[11px] font-semibold" style="color:${c.latest_status === "FINALIZED" || c.latest_status === "COMPLETED" ? "#10B981" : (c.latest_status === "HALTED" ? "#EF4444" : "#F59E0B")}">${esc(c.latest_status)}</span></td>
                            <td class="text-right dash-num font-semibold" style="color:${c.open_blockers > 0 ? "#EF4444" : "#10B981"}">${esc(c.open_blockers)}</td>
                            <td class="text-right dash-num">${c.teacher_score ? esc(c.teacher_score) : "—"}</td>
                            ${state.clientSafeMode ? "" : `<td class="text-right dash-num text-[11px]">$${Number(c.ai_cost_usd || 0).toFixed(4)}</td>`}
                            <td class="text-right"><button type="button" class="px-2 py-0.5 rounded text-[11px] font-semibold dash-accent-bg">Open →</button></td>
                        </tr>`).join("") : `<tr><td colspan="9" class="text-center py-6 dash-muted">No client profiles matched.</td></tr>`}
                    </tbody>
                </table>
            </div>`;
        }

        // Custom Commentary Card (works in both Company and Portfolio scopes)
        if (type === "custom_note_card") {
            const body = (widget.options && widget.options.markdown_body) || "Click Customize → Edit on this card to record CFO commentary, board notes, or close checklist reminders.";
            return `<div class="flex-1 overflow-y-auto text-xs leading-relaxed whitespace-pre-wrap">${esc(body)}</div>`;
        }

        // Company-Scoped Guards
        if (!d.company_found) {
            return `<div class="flex-1 flex flex-col items-center justify-center text-center p-4 space-y-2">
                <p class="text-xs dash-muted">${esc(d.notice || "Select or create a Company Profile to populate live metrics.")}</p>
                <button type="button" data-dash-action="go-companies" class="px-3 py-1.5 rounded-lg text-xs font-semibold dash-accent-bg dash-btn">Go to Company Profile</button>
            </div>`;
        }

        const k = d.kpis || {};
        const pre = d.pre_audit_kpis || null;
        const ck = d.close_kpis || {};
        const exc = d.exceptions || {};

        if (type === "kpi_strip_financials") {
            const cards = [
                { lbl: "Revenue", val: k.revenue, delta: pre ? k.revenue - pre.revenue : null },
                { lbl: "Profit Before Tax", val: k.pbt, delta: pre ? k.pbt - pre.pbt : null },
                { lbl: "Net Profit (PAT)", val: k.pat, delta: pre ? k.pat - pre.pat : null, sub: `Owners ${fmtCompact(k.pat_owners)} · NCI ${fmtCompact(k.pat_nci)}` },
                { lbl: "Total Assets", val: k.total_assets, delta: pre ? k.total_assets - pre.total_assets : null },
                { lbl: "Equity & Liabilities", val: k.total_equity_and_liabilities, sub: `Equity ${fmtCompact(k.total_equity)}` },
                { lbl: "Cash & Equivalents", val: k.cash, sub: k.is_balanced ? "BS Balanced" : (k.has_statements ? `Var ${fmtNum(k.balance_variance)}` : "No BS yet") },
            ];
            return `<div class="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2.5 my-auto">
                ${cards.map((c) => {
                    const hasDelta = c.delta !== null && Math.abs(c.delta) >= 0.01;
                    const deltaColor = hasDelta ? (c.delta > 0 ? "#10B981" : "#EF4444") : "var(--dash-muted)";
                    return `<div class="p-2.5 rounded-xl border min-w-0" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10.5px] font-medium dash-muted truncate">${esc(c.lbl)}${esc(denomLbl)}</div>
                        <div class="text-base lg:text-lg font-bold dash-num mt-0.5 truncate" title="${esc(curr)} ${esc(fmtNum(c.val))}">${esc(fmtKpiVal(curr, c.val))}</div>
                        <div class="text-[10px] mt-0.5 truncate" style="color:${deltaColor}">
                            ${hasDelta ? `${c.delta > 0 ? "+" : ""}${esc(fmtNum(c.delta))} vs Pre-Audit` : esc(c.sub || (d.audit_version_meta && d.audit_version_meta.label) || "")}
                        </div>
                    </div>`;
                }).join("")}
            </div>`;
        }

        if (type === "kpi_strip_close") {
            const pct = Number(ck.overall_completion_pct || 0);
            return `<div class="grid grid-cols-2 lg:grid-cols-4 gap-3 my-auto">
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Total Entities</div>
                    <div class="text-xl font-bold dash-num">${esc(ck.total_entities || 0)}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Consolidated</div>
                    <div class="text-xl font-bold dash-num" style="color:#10B981">${esc(ck.consolidated_entities || 0)}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Pending / Attention</div>
                    <div class="text-xl font-bold dash-num" style="color:${(ck.pending_entities || 0) > 0 ? "#F59E0B" : "#10B981"}">${esc(ck.pending_entities || 0)}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="flex items-center justify-between text-[10.5px] dash-muted"><span>Pipeline Completion</span><span class="dash-num font-bold" style="color:var(--dash-text)">${esc(pct)}%</span></div>
                    <div class="w-full h-2 rounded-full mt-2 overflow-hidden" style="background:var(--dash-border)">
                        <div class="h-full rounded-full transition-all duration-300" style="width:${pct}%;background:${pct === 100 ? "#10B981" : "var(--dash-accent)"}"></div>
                    </div>
                </div>
            </div>`;
        }

        if (type === "single_kpi_tile") {
            const key = (widget.options && widget.options.metric_key) || "revenue";
            const map = {
                revenue: { label: "Consolidated Revenue", val: `${curr} ${fmtNum(k.revenue)}` },
                pbt: { label: "Profit Before Tax (PBT)", val: `${curr} ${fmtNum(k.pbt)}` },
                pat: { label: "Net Profit (PAT)", val: `${curr} ${fmtNum(k.pat)}` },
                pat_owners: { label: "PAT — Owners", val: `${curr} ${fmtNum(k.pat_owners)}` },
                pat_nci: { label: "PAT — NCI", val: `${curr} ${fmtNum(k.pat_nci)}` },
                total_assets: { label: "Total Assets", val: `${curr} ${fmtNum(k.total_assets)}` },
                total_equity: { label: "Total Equity", val: `${curr} ${fmtNum(k.total_equity)}` },
                total_liabilities: { label: "Total Liabilities", val: `${curr} ${fmtNum(k.total_liabilities)}` },
                cash: { label: "Cash & Equivalents", val: `${curr} ${fmtNum(k.cash)}` },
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
            return `<div class="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 my-auto">
                ${stages.map((s) => {
                    const stColor = s.status === "COMPLETED" ? "#10B981" : (s.status === "BLOCKED" ? "#EF4444" : (s.status === "IN_PROGRESS" ? "#0091DA" : "#94A3B8"));
                    return `<button type="button" data-dash-action="jump-step" data-step="${esc(s.step_number)}"
                        class="p-2.5 rounded-xl border text-left hover:shadow-sm transition dash-btn"
                        style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="flex items-center justify-between text-[10px] font-bold">
                            <span class="dash-num">S${esc(s.step_number)}</span>
                            <span class="px-1.5 py-0.5 rounded-full text-[9.5px] text-white" style="background:${stColor}">${esc(s.pct)}%</span>
                        </div>
                        <div class="text-xs font-semibold mt-1 truncate">${esc(s.name)}</div>
                        <div class="text-[10px] dash-muted dash-num mt-0.5">${esc(s.passed_entities)}/${esc(s.total_entities)} ent</div>
                    </button>`;
                }).join("")}
            </div>`;
        }

        if (type === "exceptions_alerts_panel") {
            const items = exc.items || [];
            return `<div class="dash-scroll-area space-y-2 pr-0.5">
                ${items.map((it) => {
                    const col = it.count > 0 ? (it.severity === "warning" ? "#F59E0B" : "#EF4444") : "#10B981";
                    return `<button type="button" data-dash-action="jump-step" data-step="${esc(it.target_step)}" data-open-hitl="${it.open_hitl ? "1" : "0"}"
                        class="w-full flex items-center justify-between px-3 py-2 rounded-xl border text-left dash-btn"
                        style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="min-w-0 pr-2">
                            <div class="text-xs font-semibold truncate">${esc(it.label)}</div>
                            <div class="text-[10px] dash-muted">${it.count > 0 ? `Jump to Step ${esc(it.target_step)}` : "Clear"}</div>
                        </div>
                        <span class="px-2 py-0.5 rounded-full text-xs font-bold dash-num text-white flex-shrink-0" style="background:${col}">${esc(it.count)}</span>
                    </button>`;
                }).join("")}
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
                    <span class="font-semibold dash-num" style="color:${k.is_balanced ? "#10B981" : (k.has_statements ? "#EF4444" : "var(--dash-muted)")}">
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
                                <td><span class="text-[11px] font-semibold" style="color:${r.status === "Consolidated" ? "#10B981" : (r.status === "Blocked" ? "#EF4444" : "#F59E0B")}">${esc(r.status)}</span></td>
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
                <input type="text" data-dash-input="entityMatrixSearch" value="${esc(state.entityMatrixSearch)}" placeholder="Search entities..."
                    class="px-2.5 py-1 text-xs rounded-lg border w-48 focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)"/>
                <span class="text-[11px] dash-muted">${esc(rows.length)} entities</span>
            </div>
            <div class="dash-scroll-area">
                <table class="dash-table">
                    <thead><tr>
                        <th>Entity</th><th>Curr</th><th>TB</th><th class="text-right">Map %</th><th class="text-right">FCTR Plug</th><th class="text-right">IC Exc</th><th>Status</th>
                    </tr></thead>
                    <tbody>
                        ${rows.map((r) => `<tr class="dash-clickable-row" data-dash-action="cross-filter-entity" data-entity-code="${esc(r.entity_code)}">
                            <td><span class="font-semibold">${esc(r.entity_code)}</span> <span class="dash-muted text-[11px]">${esc(r.entity_name)}</span></td>
                            <td class="dash-num">${esc(r.input_currency)}</td>
                            <td>${r.tb_tallied ? `<span style="color:#10B981">Tallied</span>` : (r.tb_uploaded ? `<span style="color:#EF4444">Unbalanced</span>` : `<span class="dash-muted">Missing</span>`)}</td>
                            <td class="text-right dash-num">${esc(r.mapping_pct)}%</td>
                            <td class="text-right dash-num">${esc(fmtNum(r.fctr_plug))}</td>
                            <td class="text-right dash-num" style="color:${r.ic_exceptions > 0 ? "#EF4444" : "#10B981"}">${esc(r.ic_exceptions)}</td>
                            <td><span class="text-[11px] font-semibold" style="color:${r.status === "Consolidated" ? "#10B981" : (r.status === "Blocked" ? "#EF4444" : "#F59E0B")}">${esc(r.status)}</span></td>
                        </tr>`).join("")}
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
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Matched Pairs</div>
                    <div class="text-lg font-bold dash-num" style="color:#10B981">${esc(ic.matched_count || 0)}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Tolerance Warn</div>
                    <div class="text-lg font-bold dash-num" style="color:#F59E0B">${esc(ic.tolerance_warning_count || 0)}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Exceptions</div>
                    <div class="text-lg font-bold dash-num" style="color:${(ic.exception_count || 0) > 0 ? "#EF4444" : "#10B981"}">${esc(ic.exception_count || 0)}</div>
                </div>
                <div class="col-span-3 flex items-center justify-between text-xs pt-1">
                    <span class="dash-muted">Eliminated Volume: <strong class="dash-num" style="color:var(--dash-text)">${esc(curr)} ${esc(fmtNum(ic.total_eliminated || 0))}</strong></span>
                    <span class="dash-muted">Variance: <strong class="dash-num" style="color:${Math.abs(ic.total_uneliminated_variance || 0) > 0.01 ? "#EF4444" : "#10B981"}">${esc(fmtNum(ic.total_uneliminated_variance || 0))}</strong></span>
                </div>
            </div>`;
        }

        if (type === "pre_post_audit_bridge") {
            const vm = d.audit_version_meta || {};
            return `<div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5 my-auto">
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Active Version</div>
                    <div class="text-sm font-bold truncate">${esc(vm.label || "Pre-Audit")}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Posted JEs</div>
                    <div class="text-lg font-bold dash-num">${esc(vm.entry_count || 0)}</div>
                    <div class="text-[10px] dash-muted">${esc(vm.transactional_count || 0)} Trans · ${esc(vm.presentational_count || 0)} Reclass</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                    <div class="text-[10.5px] dash-muted">Net P&L Impact</div>
                    <div class="text-sm font-bold dash-num">${esc(curr)} ${esc(fmtNum(vm.net_pnl_impact || 0))}</div>
                </div>
                <div class="p-2.5 rounded-xl border" style="border-color:var(--dash-border);background:var(--dash-bg)">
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
                        return `<div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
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
                    <div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10.5px] dash-muted">Deterministic Match</div>
                        <div class="font-bold dash-num mt-0.5">${esc(p.deterministic_count)} <span class="text-[10px] font-normal">(${esc(p.deterministic_pct)}%)</span></div>
                    </div>
                    <div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10.5px] dash-muted">AI Agent</div>
                        <div class="font-bold dash-num mt-0.5">${esc(p.ai_agent_count)} <span class="text-[10px] font-normal">(${esc(p.ai_agent_pct)}%)</span></div>
                    </div>
                    <div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10.5px] dash-muted">Unmapped Exception</div>
                        <div class="font-bold dash-num mt-0.5" style="color:${p.unmapped_count > 0 ? "#EF4444" : "#10B981"}">${esc(p.unmapped_count)}</div>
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
                    <div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10px] dash-muted">Tokens (${esc(t.model)})</div>
                        <div class="text-sm font-bold dash-num">${esc(fmtCompact(t.total_tokens))}</div>
                    </div>
                    <div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10px] dash-muted">Est. Cost (USD / INR)</div>
                        <div class="text-sm font-bold dash-num">${esc(t.cost_usd_formatted)} · ${esc(t.cost_inr_formatted)}</div>
                    </div>
                    <div class="p-2 rounded-lg border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                        <div class="text-[10px] dash-muted">Total Latency</div>
                        <div class="text-sm font-bold dash-num">${esc(Math.round(t.total_latency_ms || 0))} ms</div>
                    </div>
                </div>
                <div class="dash-scroll-area space-y-1.5 pr-1">
                    ${steps.length ? steps.map((s) => `<div class="flex items-center gap-2 text-[11px]">
                        <span class="w-24 truncate font-medium">${esc(s.label)}</span>
                        <div class="flex-1 h-2 rounded-full overflow-hidden" style="background:var(--dash-border)"><div class="h-full rounded-full" style="width:${Math.max(4, (s.execution_time_ms / maxMs) * 100)}%;background:${esc(palette[1])}"></div></div>
                        <span class="dash-num w-16 text-right dash-muted">${esc(Math.round(s.execution_time_ms))}ms</span>
                    </div>`).join("") : `<div class="text-xs dash-muted">No agent node traces recorded for this run yet.</div>`}
                </div>
            </div>`;
        }

        if (type === "ai_executive_brief") {
            const cacheKey = `${state.companyId}|${state.runId}|${state.auditVersion}|${state.entityScope}|${state.denomination}`;
            const brief = state.aiBriefByKey[cacheKey];
            if (!brief) {
                return `<div class="flex-1 flex flex-col items-center justify-center text-center p-3 space-y-2.5">
                    <p class="text-xs dash-muted">Generate an on-demand Gemini narrative grounded strictly in verified figures for this run.</p>
                    <button type="button" data-dash-action="generate-ai-brief" class="px-3.5 py-1.5 rounded-lg text-xs font-semibold dash-accent-bg dash-btn">Generate AI Brief</button>
                </div>`;
            }
            if (brief.loading) {
                return `<div class="flex-1 flex items-center justify-center text-xs dash-muted">Querying Gemini over verified consolidation metrics...</div>`;
            }
            if (brief.status !== "OK") {
                return `<div class="flex-1 flex flex-col justify-between p-2.5 rounded-xl border" style="border-color:rgba(239,68,68,0.35);background:rgba(239,68,68,0.06)">
                    <div class="text-xs font-semibold" style="color:#EF4444">AI Insights Offline / Unavailable</div>
                    <p class="text-[11px] dash-muted my-1">${esc(brief.error || "Unable to fetch Gemini narrative.")}</p>
                    <div><button type="button" data-dash-action="generate-ai-brief" class="px-2.5 py-1 rounded text-[11px] font-semibold border dash-btn" style="border-color:var(--dash-border)">Retry AI</button></div>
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
    // Shell, Drawers & Modals Renderers
    // ------------------------------------------------------------------
    function renderContextBar() {
        if (state.scope === "PORTFOLIO") {
            return `<div class="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 border-b" style="border-color:var(--dash-border);background:var(--dash-card)">
                <div class="text-xs dash-muted">Internal Cross-Client Engagement Overview</div>
                <div class="text-xs dash-muted">${esc((state.dataPayload && state.dataPayload.portfolio_kpis && state.dataPayload.portfolio_kpis.total_clients) || 0)} registered client profiles</div>
            </div>`;
        }

        const d = state.dataPayload || {};
        const comps = getAvailableCompanies();
        const runs = d.runs || [];
        const versions = d.available_audit_versions || [];
        const entities = d.entities || [];

        return `<div class="flex flex-wrap items-center gap-2.5 px-4 py-2.5 border-b" style="border-color:var(--dash-border);background:var(--dash-card)">
            <label class="flex items-center gap-1.5 text-[11px] font-medium dash-muted">
                <span>Company</span>
                <select data-dash-select="companyId" class="px-2 py-1 rounded-lg border text-xs font-semibold focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)">
                    ${comps.length ? comps.map((c) => `<option value="${esc(c.company_id)}" ${c.company_id === state.companyId ? "selected" : ""}>${esc(c.company_name)} (${esc(c.company_code)})</option>`).join("") : `<option value="">No Companies</option>`}
                </select>
            </label>
            <label class="flex items-center gap-1.5 text-[11px] font-medium dash-muted">
                <span>Run / Period</span>
                <select data-dash-select="runId" class="px-2 py-1 rounded-lg border text-xs font-semibold focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)">
                    ${runs.length ? runs.map((r) => `<option value="${esc(r.run_id)}" ${r.run_id === state.runId ? "selected" : ""}>${esc(r.run_name)} (${esc(r.run_date)})</option>`).join("") : `<option value="">No runs yet</option>`}
                </select>
            </label>
            <label class="flex items-center gap-1.5 text-[11px] font-medium dash-muted">
                <span>Version</span>
                <select data-dash-select="auditVersion" class="px-2 py-1 rounded-lg border text-xs font-semibold focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)">
                    ${versions.map((v) => `<option value="${esc(v.version_num)}" ${Number(v.version_num) === Number(state.auditVersion) ? "selected" : ""}>${esc(v.label)}</option>`).join("")}
                </select>
            </label>
            <label class="flex items-center gap-1.5 text-[11px] font-medium dash-muted">
                <span>Scope</span>
                <select data-dash-select="entityScope" class="px-2 py-1 rounded-lg border text-xs font-semibold focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)">
                    <option value="ALL" ${state.entityScope === "ALL" ? "selected" : ""}>Group Consolidated</option>
                    ${entities.map((e) => `<option value="${esc(e.entity_code)}" ${state.entityScope === e.entity_code ? "selected" : ""}>${esc(e.entity_code)} — ${esc(e.entity_name)}</option>`).join("")}
                </select>
            </label>
            <label class="flex items-center gap-1.5 text-[11px] font-medium dash-muted">
                <span>Units</span>
                <select data-dash-select="denomination" class="px-2 py-1 rounded-lg border text-xs font-semibold focus:outline-none" style="border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)">
                    ${DENOM_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${state.denomination === o.value ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
                </select>
            </label>
            ${state.entityScope !== "ALL" ? `<button type="button" data-dash-action="clear-entity-filter" class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-semibold dash-accent-bg dash-btn">
                Filtered: ${esc(state.entityScope)} <span>✕</span>
            </button>` : ""}
        </div>`;
    }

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

        return `<div class="fixed inset-y-0 right-0 w-96 max-w-full bg-white border-l border-slate-200 shadow-2xl z-[85] flex flex-col text-slate-900">
            <div class="px-4 py-3 border-b border-slate-200 flex items-center justify-between bg-slate-50">
                <div>
                    <div class="text-sm font-bold text-kpmg-navy">Dashboard Studio</div>
                    <div class="text-[11px] text-slate-500">${esc(dash.name)}</div>
                </div>
                <button type="button" data-dash-action="close-studio" class="p-1.5 rounded-lg hover:bg-slate-200 text-slate-500">✕</button>
            </div>
            <div class="flex border-b border-slate-200 text-xs font-semibold">
                <button type="button" data-dash-action="studio-tab" data-tab="WIDGETS" class="flex-1 py-2.5 ${state.studioTab === "WIDGETS" ? "text-kpmg-blue border-b-2 border-kpmg-blue bg-blue-50/40" : "text-slate-500"}">Widget Catalog</button>
                <button type="button" data-dash-action="studio-tab" data-tab="THEME" class="flex-1 py-2.5 ${state.studioTab === "THEME" ? "text-kpmg-blue border-b-2 border-kpmg-blue bg-blue-50/40" : "text-slate-500"}">Colors & Theme</button>
            </div>
            ${state.studioTab === "WIDGETS" ? `<div class="flex-1 overflow-y-auto p-4 space-y-4">
                ${dash.is_certified ? `<div class="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900 flex items-center justify-between gap-2">
                    <span>Certified preset is locked. Clone it to add or resize widgets.</span>
                    <button type="button" data-dash-action="clone-active" class="px-2 py-1 rounded bg-kpmg-blue text-white font-semibold flex-shrink-0">Clone</button>
                </div>` : ""}
                <input type="text" data-dash-input="catalogSearch" value="${esc(state.catalogSearch)}" placeholder="Search widgets by metric or intent..."
                    class="w-full px-3 py-1.5 text-xs border border-slate-300 rounded-lg focus:outline-none focus:border-kpmg-blue"/>
                ${Object.keys(grouped).map((cat) => `<div class="space-y-2">
                    <div class="text-[10.5px] font-bold uppercase tracking-wider text-slate-400">${esc(cat)}</div>
                    ${grouped[cat].map((w) => `<div class="p-2.5 rounded-xl border border-slate-200 hover:border-kpmg-pacific bg-white flex items-start justify-between gap-2">
                        <div class="min-w-0">
                            <div class="text-xs font-semibold text-slate-800">${esc(w.title)}</div>
                            <div class="text-[11px] text-slate-500 leading-snug mt-0.5">${esc(w.description)}</div>
                        </div>
                        <button type="button" data-dash-action="add-widget" data-widget-type="${esc(w.widget_type)}" ${dash.is_certified ? "disabled" : ""}
                            class="px-2.5 py-1 rounded-lg text-[11px] font-semibold flex-shrink-0 ${dash.is_certified ? "bg-slate-100 text-slate-400 cursor-not-allowed" : "bg-kpmg-blue text-white hover:bg-kpmg-navy dash-btn"}">+ Add</button>
                    </div>`).join("")}
                </div>`).join("")}
            </div>` : `<div class="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
                ${dash.is_certified ? `<div class="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900 flex items-center justify-between gap-2">
                    <span>Certified preset theme is locked. Clone to customize colors.</span>
                    <button type="button" data-dash-action="clone-active" class="px-2 py-1 rounded bg-kpmg-blue text-white font-semibold flex-shrink-0">Clone</button>
                </div>` : ""}
                <div>
                    <div class="text-[10.5px] font-bold uppercase tracking-wider text-slate-400 mb-2">Curated Institutional Presets</div>
                    <div class="grid grid-cols-2 gap-2">
                        ${(state.themePresets || []).map((p) => `<button type="button" data-dash-action="apply-theme-preset" data-preset-id="${esc(p.id)}" ${dash.is_certified ? "disabled" : ""}
                            class="p-2 rounded-xl border text-left transition ${t.preset_id === p.id ? "border-kpmg-blue ring-1 ring-kpmg-blue" : "border-slate-200"} ${dash.is_certified ? "opacity-60 cursor-not-allowed" : "hover:bg-slate-50"}">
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
                    ${!wcagPass && !dash.is_certified ? `<button type="button" data-dash-action="auto-fix-contrast" class="mt-2 px-2.5 py-1 rounded bg-rose-700 text-white text-[11px] font-semibold">Auto-Fix Text Contrast</button>` : ""}
                </div>
                ${state.themeError ? `<div class="text-[11px] text-rose-600 font-medium">${esc(state.themeError)}</div>` : ""}
                ${!dash.is_certified ? `<button type="button" data-dash-action="save-theme" ${!wcagPass ? "disabled" : ""}
                    class="w-full py-2 rounded-lg font-semibold ${wcagPass ? "bg-kpmg-blue text-white hover:bg-kpmg-navy dash-btn" : "bg-slate-200 text-slate-400 cursor-not-allowed"}">Apply & Save Color Scheme</button>` : ""}
            </div>`}
        </div>`;
    }

    function renderCreateModal() {
        if (!state.createModalOpen) return "";
        const templates = getActiveList();
        return `<div class="fixed inset-0 bg-slate-900/50 backdrop-blur-xs z-[90] flex items-center justify-center p-4">
            <div class="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-md p-5 space-y-4 text-slate-900">
                <div class="flex items-center justify-between">
                    <h3 class="text-sm font-bold text-kpmg-navy">Create New Dashboard</h3>
                    <button type="button" data-dash-action="close-create-modal" class="text-slate-400 hover:text-slate-700">✕</button>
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
                    <button type="button" data-dash-action="close-create-modal" class="px-3.5 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700">Cancel</button>
                    <button type="button" data-dash-action="submit-create" class="px-4 py-1.5 rounded-lg bg-kpmg-blue text-white text-xs font-semibold hover:bg-kpmg-navy dash-btn">Create Dashboard</button>
                </div>
            </div>
        </div>`;
    }

    function renderEditWidgetModal(dash) {
        if (!state.editWidgetId || !dash) return "";
        const w = (dash.widgets || []).find((x) => x.widget_id === state.editWidgetId);
        if (!w) return "";
        const catalogMeta = (state.widgetCatalog || []).find((c) => c.widget_type === w.widget_type) || {};
        return `<div class="fixed inset-0 bg-slate-900/50 backdrop-blur-xs z-[90] flex items-center justify-center p-4">
            <div class="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-md p-5 space-y-4 text-slate-900">
                <div class="flex items-center justify-between">
                    <h3 class="text-sm font-bold text-kpmg-navy">Configure Widget</h3>
                    <button type="button" data-dash-action="close-widget-modal" class="text-slate-400 hover:text-slate-700">✕</button>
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
                    <button type="button" data-dash-action="close-widget-modal" class="px-3.5 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700">Cancel</button>
                    <button type="button" data-dash-action="save-widget-modal" class="px-4 py-1.5 rounded-lg bg-kpmg-blue text-white text-xs font-semibold hover:bg-kpmg-navy dash-btn">Save Widget</button>
                </div>
            </div>
        </div>`;
    }

    function applyScopedThemeTokens(dash) {
        const root = document.getElementById("dash-canvas-root");
        if (!root || !dash) return;
        const t = (state.studioOpen && state.studioTab === "THEME" && state.themeDraft) ? state.themeDraft : pickSafeTheme(dash.theme);
        root.setAttribute("data-dash-mode", t.mode === "dark" ? "dark" : "light");
        root.style.setProperty("--dash-bg", safeHex(t.canvas_bg, "#F8FAFC"));
        root.style.setProperty("--dash-card", safeHex(t.card_bg, "#FFFFFF"));
        root.style.setProperty("--dash-text", safeHex(t.text_primary, "#0F172A"));
        root.style.setProperty("--dash-muted", safeHex(t.text_muted, "#475569"));
        const accentHex = safeHex(t.primary_accent, "#00338D");
        const accentFg = wcagContrast(accentHex, "#FFFFFF") >= wcagContrast(accentHex, "#0F172A") ? "#FFFFFF" : "#0F172A";
        root.style.setProperty("--dash-accent", accentHex);
        root.style.setProperty("--dash-accent-fg", accentFg);
        root.style.setProperty("--dash-accent-2", safeHex(t.secondary_accent, "#0091DA"));
        root.style.setProperty("--dash-border", safeHex(t.border_color, "#E2E8F0"));
    }

    // ------------------------------------------------------------------
    // Primary Render
    // ------------------------------------------------------------------
    function render() {
        const container = document.getElementById("view-dashboards");
        if (!container) return;
        bindEventsOnce(container);

        const activeDash = getActiveDashboard();
        const list = getActiveList();
        const noticeText = (state.dataPayload && state.dataPayload.notice) || "";

        const html = `<div id="dash-workspace" class="${state.fullscreen ? "dash-fullscreen" : "w-full"}">
            <div id="dash-canvas-root" class="min-h-[calc(100vh-4rem)] flex flex-col">
                <!-- Unified Top Hub: Scope, All Dashboard Tabs, Pin/Clone/Customize/Client-Safe/Fullscreen -->
                <div class="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-3" style="border-color:var(--dash-border);background:var(--dash-card)">
                    <div class="flex flex-wrap items-center gap-2 min-w-0">
                        ${!state.clientSafeMode ? `<div class="inline-flex rounded-lg p-0.5 border" style="border-color:var(--dash-border);background:var(--dash-bg)">
                            <button type="button" data-dash-action="set-scope" data-scope="COMPANY" class="px-2.5 py-1 rounded-md text-xs font-semibold dash-tab-pill ${state.scope === "COMPANY" ? "dash-accent-bg" : "dash-muted"}">Company</button>
                            <button type="button" data-dash-action="set-scope" data-scope="PORTFOLIO" class="px-2.5 py-1 rounded-md text-xs font-semibold dash-tab-pill ${state.scope === "PORTFOLIO" ? "dash-accent-bg" : "dash-muted"}">Firm Portfolio</button>
                        </div>` : ""}
                        <div class="flex flex-wrap items-center gap-1.5">
                            ${list.map((d) => {
                                const isActive = activeDash && d.dashboard_id === activeDash.dashboard_id;
                                return `<button type="button" data-dash-action="select-dashboard" data-dashboard-id="${esc(d.dashboard_id)}"
                                    class="dash-tab-pill inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border ${isActive ? "dash-accent-bg border-transparent" : ""}"
                                    style="${isActive ? "" : "border-color:var(--dash-border);background:var(--dash-bg);color:var(--dash-text)"}">
                                    ${d.is_pinned ? `<span title="Pinned as landing dashboard">📌</span>` : ""}
                                    <span>${esc(d.name)}</span>
                                    ${d.is_certified ? `<span class="text-[9.5px] opacity-75 uppercase tracking-wider">Certified</span>` : ""}
                                </button>`;
                            }).join("")}
                            <button type="button" data-dash-action="open-create-modal" class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border border-dashed dash-btn" style="border-color:var(--dash-accent-2);color:var(--dash-accent)">+ New</button>
                        </div>
                    </div>

                    <div class="flex flex-wrap items-center gap-1.5">
                        ${activeDash ? `
                            <button type="button" data-dash-action="pin-active" title="Pin as default landing dashboard"
                                class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border dash-btn" style="border-color:var(--dash-border);background:var(--dash-bg)">
                                ${activeDash.is_pinned ? "Pinned" : "Pin"}
                            </button>
                            <button type="button" data-dash-action="clone-active" title="Clone into an editable custom dashboard"
                                class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border dash-btn" style="border-color:var(--dash-border);background:var(--dash-bg)">
                                Clone
                            </button>
                            <button type="button" data-dash-action="toggle-customize"
                                class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border dash-btn ${state.customizeMode ? "dash-accent-bg border-transparent" : ""}"
                                style="${state.customizeMode ? "" : "border-color:var(--dash-border);background:var(--dash-bg)"}">
                                ${state.customizeMode ? "Done Editing" : "Customize"}
                            </button>
                            <button type="button" data-dash-action="open-studio" data-tab="THEME"
                                class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border dash-btn" style="border-color:var(--dash-border);background:var(--dash-bg)">
                                Colors & Widgets
                            </button>
                            ${!activeDash.is_certified ? `<button type="button" data-dash-action="delete-active" class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border text-rose-600 dash-btn" style="border-color:var(--dash-border);background:var(--dash-bg)">Delete</button>` : ""}
                        ` : ""}
                        <button type="button" data-dash-action="toggle-client-safe" title="Hide internal AI token & cost telemetry for client presentation"
                            class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border dash-btn ${state.clientSafeMode ? "bg-emerald-600 text-white border-transparent" : ""}"
                            style="${state.clientSafeMode ? "" : "border-color:var(--dash-border);background:var(--dash-bg)"}">
                            ${state.clientSafeMode ? "Client-Safe: ON" : "Client-Safe"}
                        </button>
                        <button type="button" data-dash-action="toggle-fullscreen" title="Boardroom Fullscreen"
                            class="px-2.5 py-1.5 rounded-lg text-xs font-semibold border dash-btn" style="border-color:var(--dash-border);background:var(--dash-bg)">
                            ${state.fullscreen ? "Exit Fullscreen" : "Boardroom"}
                        </button>
                    </div>
                </div>

                <!-- Context Filters -->
                ${renderContextBar()}

                <!-- Status / Notice Strip -->
                ${state.statusBanner ? `<div class="mx-4 mt-3 px-3.5 py-2 rounded-xl text-xs font-medium flex items-center justify-between border" style="border-color:${state.statusBanner.type === "error" ? "#FCA5A5" : "#93C5FD"};background:${state.statusBanner.type === "error" ? "rgba(239,68,68,0.08)" : "rgba(59,130,246,0.08)"}">
                    <span>${esc(state.statusBanner.text)}</span>
                    <button type="button" data-dash-action="dismiss-banner" class="ml-3 font-bold">✕</button>
                </div>` : ""}
                ${noticeText ? `<div class="mx-4 mt-3 px-3.5 py-2 rounded-xl text-xs border" style="border-color:var(--dash-border);background:var(--dash-card)">${esc(noticeText)}</div>` : ""}

                <!-- Bento Canvas -->
                <div class="p-4 flex-1 ${state.customizeMode ? "dash-customize-active" : ""}">
                    ${state.loading && !state.dataPayload ? `<div class="py-16 text-center text-xs dash-muted">Loading live consolidation metrics...</div>` : ""}
                    ${activeDash && activeDash.widgets && activeDash.widgets.length ? `<div class="dash-bento-grid">
                        ${activeDash.widgets.map((w) => {
                            const canMutate = state.customizeMode && !activeDash.is_certified;
                            return `<section class="dash-widget-card" data-widget-id="${esc(w.widget_id)}" draggable="${canMutate ? "true" : "false"}"
                                style="--dash-w:${Number(w.w || 6)};--dash-h:${Number(w.h || 2)};">
                                <header class="flex items-start justify-between gap-2 mb-2.5 flex-shrink-0">
                                    <div class="min-w-0">
                                        <h3 class="text-xs font-bold tracking-tight truncate">${esc(w.title)}</h3>
                                        ${w.subtitle ? `<p class="text-[10.5px] dash-muted truncate">${esc(w.subtitle)}</p>` : ""}
                                    </div>
                                    ${canMutate ? `<div class="flex items-center gap-1 flex-shrink-0 text-[10.5px]">
                                        <button type="button" data-dash-action="nudge-widget" data-dir="-1" data-widget-id="${esc(w.widget_id)}" title="Move Earlier" class="px-1.5 py-0.5 rounded border" style="border-color:var(--dash-border)">←</button>
                                        <button type="button" data-dash-action="nudge-widget" data-dir="1" data-widget-id="${esc(w.widget_id)}" title="Move Later" class="px-1.5 py-0.5 rounded border" style="border-color:var(--dash-border)">→</button>
                                        <button type="button" data-dash-action="cycle-width" data-widget-id="${esc(w.widget_id)}" title="Resize Width (Cols)" class="px-1.5 py-0.5 rounded border dash-num" style="border-color:var(--dash-border)">W:${Number(w.w)}</button>
                                        <button type="button" data-dash-action="cycle-height" data-widget-id="${esc(w.widget_id)}" title="Resize Height (Rows)" class="px-1.5 py-0.5 rounded border dash-num" style="border-color:var(--dash-border)">H:${Number(w.h)}</button>
                                        <button type="button" data-dash-action="edit-widget" data-widget-id="${esc(w.widget_id)}" title="Configure Widget" class="px-1.5 py-0.5 rounded border" style="border-color:var(--dash-border)">Edit</button>
                                        <button type="button" data-dash-action="remove-widget" data-widget-id="${esc(w.widget_id)}" title="Remove Widget" class="px-1.5 py-0.5 rounded border text-rose-600" style="border-color:var(--dash-border)">✕</button>
                                    </div>` : ""}
                                </header>
                                <div class="dash-widget-body">
                                    ${renderWidgetBody(w, activeDash)}
                                </div>
                            </section>`;
                        }).join("")}
                    </div>` : `<div class="py-16 text-center rounded-2xl border border-dashed space-y-3" style="border-color:var(--dash-border);background:var(--dash-card)">
                        <p class="text-sm font-semibold">This dashboard canvas is empty.</p>
                        <p class="text-xs dash-muted">Open the Widget Catalog to add financial KPIs, trends, close funnels, or commentary cards.</p>
                        <button type="button" data-dash-action="open-studio" data-tab="WIDGETS" class="px-4 py-2 rounded-lg text-xs font-semibold dash-accent-bg dash-btn">+ Add Widgets</button>
                    </div>`}
                </div>
            </div>
            ${renderStudioDrawer(activeDash)}
            ${renderCreateModal()}
            ${renderEditWidgetModal(activeDash)}
        </div>`;

        container.innerHTML = html;
        applyScopedThemeTokens(activeDash);
    }

    // ------------------------------------------------------------------
    // Delegated Event Handlers (Zero Inline JS Interpolation)
    // ------------------------------------------------------------------
    function bindEventsOnce(container) {
        if (container.dataset.dashBound === "1") return;
        container.dataset.dashBound = "1";

        container.addEventListener("click", async (e) => {
            const btn = e.target.closest("[data-dash-action]");
            if (!btn) return;
            const action = btn.dataset.dashAction;
            const activeDash = getActiveDashboard();

            if (action === "dismiss-banner") {
                state.statusBanner = null;
                render();
                return;
            }
            if (action === "set-scope") {
                state.scope = btn.dataset.scope === "PORTFOLIO" ? "PORTFOLIO" : "COMPANY";
                state.customizeMode = false;
                state.studioOpen = false;
                await refreshAll(false);
                return;
            }
            if (action === "select-dashboard") {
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
                    if (typeof window.dashboardSwitchCompany === "function") {
                        await window.dashboardSwitchCompany(cid);
                    }
                    await refreshAll(false);
                }
                return;
            }
            if (action === "go-companies") {
                if (typeof switchNavSection === "function") switchNavSection("COMPANIES");
                return;
            }
            if (action === "jump-step") {
                const stepNum = parseInt(btn.dataset.step || "1", 10);
                const openHitl = btn.dataset.openHitl === "1";
                if (typeof window.dashboardNavigateToRunStep === "function" && state.companyId && state.runId) {
                    state.fullscreen = false;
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
                state.fullscreen = !state.fullscreen;
                render();
                return;
            }
            if (action === "pin-active" && activeDash) {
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
            if (action === "delete-active" && activeDash && !activeDash.is_certified) {
                try {
                    const qs = new URLSearchParams({ scope: activeDash.scope });
                    if (activeDash.scope === "COMPANY" && state.companyId) qs.set("company_id", state.companyId);
                    await apiFetch(`/api/dashboards/${encodeURIComponent(activeDash.dashboard_id)}?${qs.toString()}`, { method: "DELETE" });
                    state.customizeMode = false;
                    state.studioOpen = false;
                    await loadDashboardsList(false);
                    showBanner("success", `Deleted '${activeDash.name}'.`);
                } catch (err) {
                    showBanner("error", err.message);
                }
                return;
            }
            if (action === "toggle-customize" && activeDash) {
                if (activeDash.is_certified && !state.customizeMode) {
                    showBanner("info", "Certified presets are read-only. Click 'Clone' to create your editable copy.");
                    state.studioOpen = true;
                    state.studioTab = "WIDGETS";
                    render();
                    return;
                }
                state.customizeMode = !state.customizeMode;
                if (state.customizeMode) state.studioOpen = true;
                render();
                return;
            }
            if (action === "open-studio") {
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
                if (field === "companyId") {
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
                    await loadDashboardData();
                    render();
                } else if (field === "entityScope") {
                    state.entityScope = sel.value || "ALL";
                    await loadDashboardData();
                    render();
                } else if (field === "denomination") {
                    state.denomination = sel.value || "units";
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
                render();
                // Restore focus to input after render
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
                    const dash = getActiveDashboard();
                    applyScopedThemeTokens(dash);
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

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && state.fullscreen) {
                state.fullscreen = false;
                render();
            }
        });
    }

    window.renderDashboardWorkspace = async function () {
        state.companyId = resolveInitialCompanyId() || state.companyId;
        await refreshAll(true);
    };
})();
