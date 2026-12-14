/**
 * Ambient AI Pulse Strip & Proactive Cross-Screen Copilot (Purely Additive Overlay)
 * Zero mutations to existing app.js / dashboards.js / multi_period.js / engines.
 */
(function () {
    "use strict";

    const LS_KEY = "fs_conso_copilot_settings_v1";
    const MAX_RECENT_MOVES = 5;

    let copilotSettings = {
        enabled: true,
        detail_level: "guided",
        client_safe_mode: false,
        auto_client_safe: true,
    };

    try {
        const cached = localStorage.getItem(LS_KEY);
        if (cached) {
            const parsed = JSON.parse(cached);
            if (parsed && typeof parsed === "object") {
                copilotSettings = {
                    enabled: parsed.enabled !== false,
                    detail_level: parsed.detail_level === "concise" ? "concise" : "guided",
                    client_safe_mode: Boolean(parsed.client_safe_mode),
                    auto_client_safe: parsed.auto_client_safe !== false,
                };
            }
        }
    } catch (_) { }

    let dashClientSafeSignal = false;
    let flyoutOpen = false;
    let activeContextSignature = "";
    let lastResponse = null;
    let lastAskResponse = null;
    let askLoading = false;
    let recentMoves = [];

    let observeTimer = null;
    let observeSeq = 0;
    let narrateSeq = 0;
    let askSeq = 0;
    let observeAbort = null;
    let narrateAbort = null;
    let askAbort = null;
    let lastObserveHash = "";
    let isPipelinePolling = false;
    let pollWatchTimer = null;

    function escHtml(v) {
        if (v === null || v === undefined) return "";
        return String(v)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function saveSettingsHintToLocalStorage(s) {
        try {
            localStorage.setItem(LS_KEY, JSON.stringify({
                enabled: Boolean(s.enabled),
                detail_level: s.detail_level === "concise" ? "concise" : "guided",
                client_safe_mode: Boolean(s.client_safe_mode),
                auto_client_safe: s.auto_client_safe !== false,
            }));
        } catch (_) { }
    }

    function applyEnabledBodyClass() {
        if (!document.body) return;
        if (copilotSettings.enabled) {
            document.body.classList.add("copilot-bar-active");
        } else {
            document.body.classList.remove("copilot-bar-active");
            closeFlyout();
        }
    }

    function pushMove(label) {
        if (!label) return;
        const now = new Date();
        const hh = String(now.getHours()).padStart(2, "0");
        const mm = String(now.getMinutes()).padStart(2, "0");
        const ss = String(now.getSeconds()).padStart(2, "0");
        const entry = `${hh}:${mm}:${ss} · ${String(label).slice(0, 72)}`;
        if (recentMoves.length > 0 && recentMoves[0].endsWith(`· ${String(label).slice(0, 72)}`)) {
            return;
        }
        recentMoves.unshift(entry);
        if (recentMoves.length > MAX_RECENT_MOVES) {
            recentMoves = recentMoves.slice(0, MAX_RECENT_MOVES);
        }
    }

    function _getDashContainer() {
        const fsHost = document.getElementById("dash-fullscreen-host");
        if (fsHost && !fsHost.classList.contains("hidden") && fsHost.innerHTML.trim()) {
            return fsHost;
        }
        return document.getElementById("view-dashboards");
    }

    function _syncDashClientSafeSignal() {
        const dashEl = _getDashContainer();
        if (!dashEl) return;
        const btn = dashEl.querySelector('[data-dash-action="toggle-client-safe"]');
        if (btn) {
            dashClientSafeSignal = btn.classList.contains("bg-emerald-50");
        }
    }

    function buildContextSnapshot(recentEvent) {
        const screen = (typeof activeNavSection !== "undefined" && activeNavSection) ? String(activeNavSection) : "DASHBOARDS";
        const step = (typeof activeStep !== "undefined" && activeStep) ? Number(activeStep) : 1;
        const launcher = (typeof isLauncherActive !== "undefined") ? Boolean(isLauncherActive) : true;
        const statusObj = (typeof appStatus !== "undefined" && appStatus) ? appStatus : {};
        let companyId = statusObj.active_company_id || null;
        let runId = (typeof activeRunId !== "undefined" && activeRunId) ? activeRunId : (statusObj.active_run_id || null);
        let denom = (typeof activeDenomination !== "undefined" && activeDenomination) ? activeDenomination : (statusObj.denomination || "units");
        let subtab = null;
        let auditVer = (typeof statusObj.active_audit_version === "number") ? statusObj.active_audit_version : null;
        let entityScope = "ALL";
        let activeEntity = null;
        let isFormatPreview = false;

        if (screen === "DASHBOARDS") {
            _syncDashClientSafeSignal();
            const dashEl = _getDashContainer();
            if (dashEl) {
                const scopeSel = dashEl.querySelector('[data-dash-select="scope"]');
                const compSel = dashEl.querySelector('[data-dash-select="companyId"]');
                const runSel = dashEl.querySelector('[data-dash-select="runId"]');
                const verSel = dashEl.querySelector('[data-dash-select="auditVersion"]');
                const entSel = dashEl.querySelector('[data-dash-select="entityScope"]');
                if (scopeSel && scopeSel.value) subtab = String(scopeSel.value).slice(0, 32);
                else if (dashClientSafeSignal) subtab = "COMPANY";
                if (compSel && compSel.value) companyId = compSel.value;
                else if (subtab === "PORTFOLIO") companyId = null;
                if (runSel && runSel.value) runId = runSel.value;
                if (verSel && verSel.value !== "" && !isNaN(Number(verSel.value))) auditVer = Number(verSel.value);
                if (entSel && entSel.value) entityScope = String(entSel.value).slice(0, 64);
            }
            const topDenom = document.getElementById("top-nav-denomination-select");
            if (topDenom && topDenom.value) denom = topDenom.value;
        } else if (screen === "MULTI_PERIOD") {
            const mpEl = document.getElementById("view-multi-period");
            if (mpEl) {
                const setupComp = mpEl.querySelector("#mp-setup-company");
                const hubSel = mpEl.querySelector('select[onchange*="onHubCompanyFilter"]');
                if (setupComp && setupComp.value) companyId = setupComp.value;
                else if (hubSel && hubSel.value) companyId = hubSel.value;

                const activeTabBtn = mpEl.querySelector('button[onclick*="switchStmtTab"].bg-kpmg-blue');
                if (activeTabBtn) {
                    const txt = (activeTabBtn.textContent || "").trim().toUpperCase();
                    if (txt.includes("P&L") || txt.includes("PL")) subtab = "PL";
                    else if (txt.includes("BALANCE") || txt.includes("BS")) subtab = "BS";
                }
            }
        } else if (screen === "PIPELINE" && !launcher) {
            if (step === 2 && typeof activeStep2Entity !== "undefined" && activeStep2Entity) {
                activeEntity = String(activeStep2Entity).slice(0, 64);
            } else if (step === 3 && typeof activeStep3Entity !== "undefined" && activeStep3Entity) {
                activeEntity = String(activeStep3Entity).slice(0, 64);
            } else if (step === 4 && typeof step4ActiveTab !== "undefined" && step4ActiveTab) {
                subtab = String(step4ActiveTab).slice(0, 32);
            } else if (step === 6 && typeof step6ActiveTab !== "undefined" && step6ActiveTab) {
                subtab = String(step6ActiveTab).slice(0, 32);
            } else if (step === 7) {
                subtab = (typeof currentStatementTab !== "undefined" && currentStatementTab) ? String(currentStatementTab).slice(0, 32) : "BS";
                const compSteps = Array.isArray(statusObj.completed_steps) ? statusObj.completed_steps : [];
                const stData = (typeof statementsData !== "undefined") ? statementsData : null;
                isFormatPreview = Boolean((stData && stData.is_format_preview) || !compSteps.includes(6));
                if (typeof step7SelectedEntity !== "undefined" && step7SelectedEntity) {
                    entityScope = String(step7SelectedEntity).slice(0, 64);
                }
            }
        }

        const effectiveClientSafeSignal = Boolean(
            copilotSettings.client_safe_mode ||
            (copilotSettings.auto_client_safe && dashClientSafeSignal)
        );

        return {
            screen: ["DASHBOARDS", "COMPANIES", "PIPELINE", "AUDIT", "MULTI_PERIOD"].includes(screen) ? screen : "DASHBOARDS",
            step: step >= 1 && step <= 50 ? step : 1,
            subtab: subtab || null,
            run_id: runId ? String(runId).slice(0, 120) : null,
            company_id: companyId ? String(companyId).slice(0, 120) : null,
            active_entity: activeEntity || null,
            audit_version: auditVer,
            entity_scope: entityScope || "ALL",
            is_format_preview: Boolean(isFormatPreview),
            launcher_active: Boolean(launcher),
            client_safe_mode: effectiveClientSafeSignal,
            denomination: denom ? String(denom).slice(0, 32) : "units",
            recent_event: recentEvent || null,
            stakeholder_lens: "unified",
        };
    }

    // ------------------------------------------------------------------
    // DOM Construction & Rendering (XSS-Safe, Zero Inline onclick)
    // ------------------------------------------------------------------

    function ensureStripHost() {
        const host = document.getElementById("copilot-host");
        if (!host) return null;
        if (!document.getElementById("copilot-pulse-strip")) {
            host.innerHTML = `
                <div id="copilot-pulse-strip" role="region" aria-label="Ambient AI Copilot Status Strip">
                    <div class="copilot-strip-left">
                        <span id="copilot-pulse-dot" class="copilot-pulse-dot"></span>
                        <span class="copilot-brand-tag">AI Pulse</span>
                        <span id="copilot-location-pill" class="copilot-location-pill">Initializing...</span>
                        <span id="copilot-client-safe-pill" class="copilot-client-safe-tag hidden">Client-Safe</span>
                        <span id="copilot-ticker-text" class="copilot-ticker-text" title="Click to inspect full executive brief & ask questions">Analyzing live workspace state...</span>
                    </div>
                    <div class="copilot-strip-right">
                        <div id="copilot-strip-action-wrap" class="flex items-center"></div>
                        <button type="button" id="copilot-flyout-toggle-btn" class="copilot-toggle-btn" aria-expanded="false">
                            <span>Brief &amp; Ask</span>
                            <span class="copilot-kbd-hint">⌘J</span>
                            <span id="copilot-chevron-glyph">▾</span>
                        </button>
                    </div>
                </div>
            `;
            const ticker = document.getElementById("copilot-ticker-text");
            const toggleBtn = document.getElementById("copilot-flyout-toggle-btn");
            if (ticker) ticker.addEventListener("click", () => toggleFlyout());
            if (toggleBtn) toggleBtn.addEventListener("click", () => toggleFlyout());
            const actionWrap = document.getElementById("copilot-strip-action-wrap");
            if (actionWrap) {
                actionWrap.addEventListener("click", (e) => {
                    const btn = e.target.closest("[data-copilot-action-type]");
                    if (!btn) return;
                    executeQuickAction(
                        btn.getAttribute("data-copilot-action-type"),
                        btn.getAttribute("data-copilot-action-target")
                    );
                });
            }
        }
        return host;
    }

    function ensureFlyoutPanel() {
        let panel = document.getElementById("copilot-flyout-panel");
        if (panel) return panel;
        panel = document.createElement("div");
        panel.id = "copilot-flyout-panel";
        panel.className = "copilot-flyout-hidden";
        panel.setAttribute("role", "dialog");
        panel.setAttribute("aria-label", "Ambient AI Executive Brief & Contextual Q&A");
        panel.innerHTML = `
            <div class="copilot-flyout-header">
                <div class="min-w-0">
                    <div class="flex items-center gap-2">
                        <span class="text-xs font-bold tracking-tight text-white">Ambient Consolidation Copilot</span>
                        <span id="copilot-flyout-status-badge" class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/15 text-blue-100">Ready</span>
                    </div>
                    <div id="copilot-flyout-location" class="text-[11px] text-blue-100/85 font-mono truncate mt-0.5">—</div>
                </div>
                <div class="flex items-center gap-1.5 flex-shrink-0">
                    <button type="button" id="copilot-flyout-refresh-btn" class="px-2 py-1 rounded text-[11px] bg-white/10 hover:bg-white/20 text-white transition cursor-pointer" title="Refresh context">↻ Refresh</button>
                    <button type="button" id="copilot-flyout-close-btn" class="w-7 h-7 rounded hover:bg-white/15 text-white/85 hover:text-white flex items-center justify-center text-base font-bold cursor-pointer" aria-label="Close Copilot Brief">&times;</button>
                </div>
            </div>
            <div class="copilot-flyout-body">
                <div id="copilot-cross-screen-banner" class="hidden rounded-lg px-3 py-2 bg-amber-50 border border-amber-200 text-amber-900 text-[11.5px] font-medium"></div>
                <div class="copilot-section-card">
                    <div class="copilot-section-title">
                        <span>Verified Ledger Facts &amp; Situation</span>
                        <span id="copilot-provenance-badge" class="font-mono text-[10px] text-[#00338D] bg-blue-50 border border-blue-200 px-1.5 py-0.5 rounded">Deterministic State</span>
                    </div>
                    <div id="copilot-flyout-headline" class="font-semibold text-xs text-[#001D48] leading-snug mb-2">Analyzing context...</div>
                    <ul id="copilot-flyout-bullets" class="copilot-bullet-list"></ul>
                </div>
                <div id="copilot-flyout-actions-wrap" class="hidden flex flex-wrap gap-1.5"></div>
                <div class="copilot-section-card">
                    <div class="copilot-section-title"><span>Recent Observed Moves</span></div>
                    <div id="copilot-recent-moves" class="copilot-moves-list"></div>
                </div>
                <div class="copilot-section-card">
                    <div class="copilot-section-title">
                        <span>Ask Copilot (Scoped to Current Run &amp; Screen)</span>
                        <span id="copilot-model-badge" class="font-mono text-[9.5px] text-slate-400"></span>
                    </div>
                    <div id="copilot-suggested-prompts" class="flex flex-wrap gap-1.5 mb-2"></div>
                    <form id="copilot-ask-form" class="flex items-center gap-2">
                        <input id="copilot-ask-input" type="text" maxlength="500" placeholder="Ask about this stage, blockers, or figures..." class="flex-1 h-8 px-2.5 rounded-md border border-slate-300 bg-white text-xs text-slate-800 focus:outline-none focus:border-[#0091DA] focus:ring-1 focus:ring-[#0091DA]" />
                        <button id="copilot-ask-submit" type="submit" class="h-8 px-3 rounded-md bg-[#00338D] hover:bg-[#001D48] text-white text-xs font-semibold transition cursor-pointer">Ask</button>
                    </form>
                    <div id="copilot-ask-answer-box" class="hidden mt-2.5 p-2.5 rounded-md bg-white border border-slate-200 text-[11.5px] text-slate-800 space-y-1.5"></div>
                </div>
            </div>
            <div class="copilot-flyout-footer">
                <span>Read-Only Advisory · Does not alter statutory audit trail</span>
                <button type="button" id="copilot-open-settings-link" class="text-[#00338D] hover:underline font-semibold cursor-pointer">Settings</button>
            </div>
        `;
        document.body.appendChild(panel);

        document.getElementById("copilot-flyout-close-btn")?.addEventListener("click", () => closeFlyout());
        document.getElementById("copilot-flyout-refresh-btn")?.addEventListener("click", () => {
            lastObserveHash = "";
            observeAndNarrate("manual_refresh", true);
        });
        document.getElementById("copilot-open-settings-link")?.addEventListener("click", () => {
            closeFlyout();
            if (typeof window.toggleSettingsDrawer === "function") {
                window.toggleSettingsDrawer(true);
            }
        });
        document.getElementById("copilot-flyout-actions-wrap")?.addEventListener("click", (e) => {
            const btn = e.target.closest("[data-copilot-action-type]");
            if (!btn) return;
            executeQuickAction(
                btn.getAttribute("data-copilot-action-type"),
                btn.getAttribute("data-copilot-action-target")
            );
        });
        document.getElementById("copilot-suggested-prompts")?.addEventListener("click", (e) => {
            const btn = e.target.closest("[data-copilot-prompt]");
            if (!btn) return;
            const q = btn.getAttribute("data-copilot-prompt");
            const input = document.getElementById("copilot-ask-input");
            if (input && q) {
                input.value = q;
                submitAskQuestion(q);
            }
        });
        document.getElementById("copilot-ask-form")?.addEventListener("submit", (e) => {
            e.preventDefault();
            const input = document.getElementById("copilot-ask-input");
            if (!input) return;
            const q = input.value.trim();
            if (!q) return;
            submitAskQuestion(q);
        });
        return panel;
    }

    function positionFlyout() {
        const panel = document.getElementById("copilot-flyout-panel");
        const strip = document.getElementById("copilot-pulse-strip");
        if (!panel || !strip || !flyoutOpen) return;
        const rect = strip.getBoundingClientRect();
        const width = Math.min(540, Math.max(280, rect.width - 16), window.innerWidth - 24);
        const top = Math.max(64, rect.bottom + 4);
        let left = rect.right - width;
        const minLeft = Math.max(12, rect.left + 8);
        if (left < minLeft) left = minLeft;
        if (left + width > window.innerWidth - 12) left = Math.max(12, window.innerWidth - width - 12);
        const maxH = Math.max(220, window.innerHeight - top - 16);

        panel.style.top = `${Math.round(top)}px`;
        panel.style.left = `${Math.round(left)}px`;
        panel.style.width = `${Math.round(width)}px`;
        panel.style.maxHeight = `${Math.round(maxH)}px`;
    }

    function openFlyout() {
        if (!copilotSettings.enabled) return;
        const panel = ensureFlyoutPanel();
        if (!panel) return;
        flyoutOpen = true;
        panel.classList.remove("copilot-flyout-hidden");
        positionFlyout();
        const toggleBtn = document.getElementById("copilot-flyout-toggle-btn");
        const chev = document.getElementById("copilot-chevron-glyph");
        if (toggleBtn) toggleBtn.setAttribute("aria-expanded", "true");
        if (chev) chev.textContent = "▴";
        renderRecentMoves();
    }

    function closeFlyout() {
        flyoutOpen = false;
        const panel = document.getElementById("copilot-flyout-panel");
        if (panel) panel.classList.add("copilot-flyout-hidden");
        const toggleBtn = document.getElementById("copilot-flyout-toggle-btn");
        const chev = document.getElementById("copilot-chevron-glyph");
        if (toggleBtn) toggleBtn.setAttribute("aria-expanded", "false");
        if (chev) chev.textContent = "▾";
    }

    function toggleFlyout() {
        if (flyoutOpen) closeFlyout();
        else openFlyout();
    }

    function renderRecentMoves() {
        const el = document.getElementById("copilot-recent-moves");
        if (!el) return;
        if (!recentMoves.length) {
            el.innerHTML = `<div class="text-slate-400">Observing navigation &amp; run transitions...</div>`;
            return;
        }
        el.innerHTML = recentMoves.map((m) => `<div>${escHtml(m)}</div>`).join("");
    }

    function renderCopilotResponse(data) {
        if (!data || !data.enabled) {
            applyEnabledBodyClass();
            return;
        }
        lastResponse = data;
        activeContextSignature = data.context_signature || "";
        ensureStripHost();
        ensureFlyoutPanel();
        applyEnabledBodyClass();

        const dot = document.getElementById("copilot-pulse-dot");
        if (dot) {
            dot.classList.remove("severity-attention", "severity-blocker", "is-running");
            if (data.severity === "attention") dot.classList.add("severity-attention");
            if (data.severity === "blocker") dot.classList.add("severity-blocker");
            if (data.is_running || data.ai_status === "PENDING") dot.classList.add("is-running");
        }

        const locPill = document.getElementById("copilot-location-pill");
        if (locPill) locPill.textContent = data.location_label || "Workspace";

        const csPill = document.getElementById("copilot-client-safe-pill");
        if (csPill) {
            if (data.effective_client_safe) csPill.classList.remove("hidden");
            else csPill.classList.add("hidden");
        }

        const ticker = document.getElementById("copilot-ticker-text");
        if (ticker) ticker.textContent = data.ticker_text || data.headline || "";

        const stripActWrap = document.getElementById("copilot-strip-action-wrap");
        const actions = Array.isArray(data.quick_actions) ? data.quick_actions : [];
        if (stripActWrap) {
            if (actions.length > 0) {
                const first = actions[0];
                stripActWrap.innerHTML = `<button type="button" class="copilot-action-chip" data-copilot-action-type="${escHtml(first.action_type)}" data-copilot-action-target="${escHtml(first.target)}">${escHtml(first.label)} →</button>`;
            } else {
                stripActWrap.innerHTML = "";
            }
        }

        const statusBadge = document.getElementById("copilot-flyout-status-badge");
        if (statusBadge) {
            const labelMap = {
                READY: "Gemini Live",
                CACHED: "Verified Cache",
                PENDING: "Refining...",
                OFFLINE: data.effective_client_safe ? "Verified State" : "Deterministic Mode",
                RUNNING: "Running",
                DISABLED: "Off",
            };
            statusBadge.textContent = labelMap[data.ai_status] || "Ready";
        }

        const flyLoc = document.getElementById("copilot-flyout-location");
        if (flyLoc) flyLoc.textContent = data.location_label || "";

        const csBanner = document.getElementById("copilot-cross-screen-banner");
        if (csBanner) {
            if (data.cross_screen_note) {
                csBanner.textContent = data.cross_screen_note;
                csBanner.classList.remove("hidden");
            } else {
                csBanner.classList.add("hidden");
                csBanner.textContent = "";
            }
        }

        const provBadge = document.getElementById("copilot-provenance-badge");
        if (provBadge) provBadge.textContent = data.provenance_badge || "Deterministic State";

        const hlEl = document.getElementById("copilot-flyout-headline");
        if (hlEl) hlEl.textContent = data.headline || "";

        const bulletsEl = document.getElementById("copilot-flyout-bullets");
        if (bulletsEl) {
            const bullets = Array.isArray(data.bullets) ? data.bullets : [];
            bulletsEl.innerHTML = bullets.map((b) => `<li>${escHtml(b)}</li>`).join("");
        }

        const flyActWrap = document.getElementById("copilot-flyout-actions-wrap");
        if (flyActWrap) {
            if (actions.length > 0) {
                flyActWrap.classList.remove("hidden");
                flyActWrap.innerHTML = actions.map((a) =>
                    `<button type="button" class="copilot-action-chip" data-copilot-action-type="${escHtml(a.action_type)}" data-copilot-action-target="${escHtml(a.target)}">${escHtml(a.label)} →</button>`
                ).join("");
            } else {
                flyActWrap.classList.add("hidden");
                flyActWrap.innerHTML = "";
            }
        }

        const promptsWrap = document.getElementById("copilot-suggested-prompts");
        if (promptsWrap) {
            const prompts = Array.isArray(data.suggested_prompts) ? data.suggested_prompts : [];
            promptsWrap.innerHTML = prompts.map((p) =>
                `<button type="button" class="copilot-prompt-chip" data-copilot-prompt="${escHtml(p)}">${escHtml(p)}</button>`
            ).join("");
        }

        const modelBadge = document.getElementById("copilot-model-badge");
        if (modelBadge) {
            modelBadge.textContent = (!data.effective_client_safe && data.model) ? data.model : "";
        }

        renderRecentMoves();
        if (flyoutOpen) positionFlyout();
    }

    function executeQuickAction(actionType, target) {
        if (!actionType) return;
        closeFlyout();
        try {
            if (actionType === "NAVIGATE_STEP" && typeof window.switchStep === "function") {
                const s = parseInt(target, 10);
                if (!isNaN(s) && s >= 1) window.switchStep(s);
            } else if (actionType === "NAVIGATE_NAV" && typeof window.switchNavSection === "function") {
                if (["DASHBOARDS", "COMPANIES", "PIPELINE", "AUDIT", "MULTI_PERIOD"].includes(target)) {
                    window.switchNavSection(target);
                }
            } else if (actionType === "OPEN_HITL" && typeof window.toggleHITLDrawer === "function") {
                window.toggleHITLDrawer();
            } else if (actionType === "SWITCH_STEP6_TAB" && typeof window.switchStep6Tab === "function") {
                if (target === "CONSO_TB" || target === "JOURNAL_ENTRIES") {
                    window.switchStep6Tab(target);
                }
            } else if (actionType === "SWITCH_STMT_TAB" && typeof window.switchStatementTab === "function") {
                if (["BS", "PL", "CFS", "SOCIE", "DISCLOSURES"].includes(target)) {
                    window.switchStatementTab(target);
                }
            } else if (actionType === "OPEN_SETTINGS" && typeof window.toggleSettingsDrawer === "function") {
                window.toggleSettingsDrawer(true);
            }
        } catch (_) { }
    }

    // ------------------------------------------------------------------
    // Two-Phase Network Cycle (/observe -> async /narrate) & /ask
    // ------------------------------------------------------------------

    async function observeAndNarrate(recentEvent, forceRefresh) {
        if (!copilotSettings.enabled) {
            applyEnabledBodyClass();
            return;
        }
        const ctx = buildContextSnapshot(recentEvent);
        const hashCheck = JSON.stringify({ ...ctx, recent_event: null });
        if (!forceRefresh && hashCheck === lastObserveHash && lastResponse) {
            return;
        }
        lastObserveHash = hashCheck;

        if (observeAbort) observeAbort.abort();
        if (narrateAbort) narrateAbort.abort();
        observeAbort = new AbortController();
        const myObserveSeq = ++observeSeq;

        try {
            const res = await fetch("/api/copilot/observe", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(ctx),
                signal: observeAbort.signal,
            });
            if (!res.ok) return;
            const data = await res.json();
            if (myObserveSeq !== observeSeq) return;

            if (data.enabled === false) {
                copilotSettings.enabled = false;
                saveSettingsHintToLocalStorage(copilotSettings);
                syncSettingsDrawerControls();
                applyEnabledBodyClass();
                return;
            }

            renderCopilotResponse(data);

            if (data.ai_status === "PENDING") {
                narrateAbort = new AbortController();
                const myNarrateSeq = ++narrateSeq;
                const expectedSig = data.context_signature;
                fetch("/api/copilot/narrate", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(ctx),
                    signal: narrateAbort.signal,
                })
                    .then((r) => (r.ok ? r.json() : null))
                    .then((nData) => {
                        if (!nData || myNarrateSeq !== narrateSeq) return;
                        if (nData.context_signature !== activeContextSignature || nData.context_signature !== expectedSig) return;
                        renderCopilotResponse(nData);
                    })
                    .catch(() => { });
            }
        } catch (_) { }
    }

    function scheduleObserve(recentEvent, delayMs = 120) {
        if (!copilotSettings.enabled) return;
        if (observeTimer) clearTimeout(observeTimer);
        observeTimer = setTimeout(() => {
            observeTimer = null;
            observeAndNarrate(recentEvent, false);
        }, delayMs);
    }

    async function submitAskQuestion(question) {
        if (!copilotSettings.enabled || askLoading) return;
        const box = document.getElementById("copilot-ask-answer-box");
        const submitBtn = document.getElementById("copilot-ask-submit");
        if (!box) return;

        if (askAbort) askAbort.abort();
        askAbort = new AbortController();
        const myAskSeq = ++askSeq;
        askLoading = true;
        if (submitBtn) {
            submitBtn.disabled = true;
            submitBtn.textContent = "...";
        }
        box.classList.remove("hidden");
        box.innerHTML = `<div class="text-slate-500 font-mono text-[11px]">Analyzing verified context...</div>`;

        try {
            const ctx = buildContextSnapshot("manual_refresh");
            const res = await fetch("/api/copilot/ask", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ question, context: ctx }),
                signal: askAbort.signal,
            });
            const data = await res.json();
            if (myAskSeq !== askSeq) return;
            if (!res.ok) {
                box.innerHTML = `<div class="text-rose-700">${escHtml(data.detail || "Unable to answer right now.")}</div>`;
                return;
            }
            lastAskResponse = data;
            const facts = Array.isArray(data.cited_facts) ? data.cited_facts : [];
            const factsHtml = facts.length
                ? `<ul class="list-disc pl-4 text-[10.5px] text-slate-600 space-y-0.5">${facts.map((f) => `<li>${escHtml(f)}</li>`).join("")}</ul>`
                : "";
            box.innerHTML = `
                <div class="text-slate-900 leading-relaxed">${escHtml(data.answer || "")}</div>
                ${factsHtml}
                <div class="text-[10px] font-mono text-slate-400 pt-1 border-t border-slate-100 flex justify-between">
                    <span>${escHtml(data.provenance_badge || "Verified State")}</span>
                    <span>${(!data.effective_client_safe && data.model) ? escHtml(data.model) : ""}</span>
                </div>
            `;
        } catch (err) {
            if (err && err.name === "AbortError") return;
            box.innerHTML = `<div class="text-rose-700">Unable to reach Copilot endpoint.</div>`;
        } finally {
            askLoading = false;
            if (submitBtn) {
                submitBtn.disabled = false;
                submitBtn.textContent = "Ask";
            }
        }
    }

    // ------------------------------------------------------------------
    // Settings Slot Rendering & Save-Only Semantics
    // ------------------------------------------------------------------

    function ensureSettingsSlot() {
        const slot = document.getElementById("copilot-settings-slot");
        if (!slot) return null;
        if (!slot.dataset.rendered) {
            slot.dataset.rendered = "true";
            slot.className = "space-y-3 pt-4 border-t border-slate-200";
            slot.innerHTML = `
                <div class="flex items-center justify-between">
                    <div>
                        <label class="font-bold text-kpmg-navy block">Ambient AI Copilot Strip</label>
                        <span class="text-[11px] text-slate-500">Proactive top-bar brief across all 7+ stages &amp; screens</span>
                    </div>
                    <label class="inline-flex items-center cursor-pointer select-none">
                        <input id="setting-copilot-enabled" type="checkbox" class="sr-only peer" />
                        <div class="w-9 h-5 bg-slate-200 rounded-full peer peer-checked:bg-kpmg-blue relative transition-colors after:content-[''] after:absolute after:top-0.5 after:left-0.5 after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:after:translate-x-4"></div>
                    </label>
                </div>
                <div>
                    <label for="setting-copilot-detail" class="font-semibold text-kpmg-text block mb-1">Narrative Detail Level</label>
                    <select id="setting-copilot-detail" class="w-full h-9 px-3 rounded border border-kpmg-border text-xs text-kpmg-text bg-white focus:ring-2 focus:ring-kpmg-electric focus:outline-none">
                        <option value="guided">Guided + Recommendations (Default)</option>
                        <option value="concise">Concise Executive 1-Liner</option>
                    </select>
                </div>
                <label class="flex items-start gap-2 cursor-pointer select-none pt-1">
                    <input id="setting-copilot-client-safe" type="checkbox" class="mt-0.5 rounded border-slate-300 text-kpmg-blue focus:ring-kpmg-electric" />
                    <span class="text-[11px] text-slate-600 leading-snug">
                        <strong class="text-slate-800">Client-Safe Presentation Mode</strong> — Redact internal AI models, token/INR costs, teacher scores, and cross-client summaries across all screens.
                    </span>
                </label>
            `;
        }
        return slot;
    }

    function syncSettingsDrawerControls() {
        ensureSettingsSlot();
        const chkEnabled = document.getElementById("setting-copilot-enabled");
        const selDetail = document.getElementById("setting-copilot-detail");
        const chkSafe = document.getElementById("setting-copilot-client-safe");
        if (chkEnabled) chkEnabled.checked = Boolean(copilotSettings.enabled);
        if (selDetail) selDetail.value = copilotSettings.detail_level === "concise" ? "concise" : "guided";
        if (chkSafe) chkSafe.checked = Boolean(copilotSettings.client_safe_mode);
    }

    function readPendingSettingsFromDrawer() {
        const chkEnabled = document.getElementById("setting-copilot-enabled");
        const selDetail = document.getElementById("setting-copilot-detail");
        const chkSafe = document.getElementById("setting-copilot-client-safe");
        return {
            enabled: chkEnabled ? Boolean(chkEnabled.checked) : copilotSettings.enabled,
            detail_level: (selDetail && selDetail.value === "concise") ? "concise" : "guided",
            client_safe_mode: chkSafe ? Boolean(chkSafe.checked) : copilotSettings.client_safe_mode,
        };
    }

    async function loadAuthoritativeSettings() {
        try {
            const res = await fetch("/api/copilot/settings");
            if (res.ok) {
                const data = await res.json();
                copilotSettings = {
                    enabled: data.enabled !== false,
                    detail_level: data.detail_level === "concise" ? "concise" : "guided",
                    client_safe_mode: Boolean(data.client_safe_mode),
                    auto_client_safe: data.auto_client_safe !== false,
                };
                saveSettingsHintToLocalStorage(copilotSettings);
            }
        } catch (_) { }
        syncSettingsDrawerControls();
        applyEnabledBodyClass();
        if (copilotSettings.enabled) {
            ensureStripHost();
            ensureFlyoutPanel();
            scheduleObserve("nav_switch", 80);
        }
    }

    // ------------------------------------------------------------------
    // Non-Destructive Synchronous Wrappers (Installed Before DOMContentLoaded)
    // ------------------------------------------------------------------

    function wrapGlobalFn(fnName, onAfter) {
        const orig = window[fnName];
        if (typeof orig !== "function" || orig.__copilotWrapped) return;
        const wrapped = function () {
            let ret;
            try {
                ret = orig.apply(this, arguments);
            } finally {
                try {
                    if (ret && typeof ret.then === "function") {
                        ret.then(
                            () => { try { onAfter.apply(this, arguments); } catch (_) { } },
                            () => { try { onAfter.apply(this, arguments); } catch (_) { } }
                        );
                    } else {
                        onAfter.apply(this, arguments);
                    }
                } catch (_) { }
            }
            return ret;
        };
        wrapped.__copilotWrapped = true;
        window[fnName] = wrapped;
    }

    function installWrappers() {
        wrapGlobalFn("switchNavSection", (section) => {
            pushMove(`Switched view → ${section}`);
            closeFlyout();
            scheduleObserve("nav_switch", 80);
        });
        wrapGlobalFn("switchStep", (step) => {
            pushMove(`Opened Step ${step}`);
            scheduleObserve("step_switch", 90);
        });
        wrapGlobalFn("switchStep6Tab", (tab) => {
            pushMove(`Step 6 tab → ${tab}`);
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("switchStatementTab", (tab) => {
            pushMove(`Step 7 tab → ${tab}`);
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("openStep6JournalEntryComposer", () => {
            pushMove("Opened Step 6B Journal Composer");
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("switchStep2EntityTab", (ent) => {
            pushMove(`Step 2 entity → ${ent}`);
            scheduleObserve("entity_switch", 90);
        });
        wrapGlobalFn("switchStep3EntityTab", (ent) => {
            pushMove(`Step 3 entity → ${ent}`);
            scheduleObserve("entity_switch", 90);
        });
        wrapGlobalFn("switchStep4Tab", (tab) => {
            pushMove(`Step 4 view → ${tab}`);
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("onStep7EntityFilterChange", () => {
            pushMove("Filtered Step 7 entity scope");
            scheduleObserve("entity_switch", 90);
        });
        wrapGlobalFn("handleSelectAuditVersion", (ver) => {
            pushMove(`Selected Audit Version v${ver}`);
            scheduleObserve("audit_version_change", 120);
        });
        wrapGlobalFn("handleFreezeAuditVersion", () => {
            pushMove("Froze Audit Version");
            scheduleObserve("audit_version_change", 150);
        });
        wrapGlobalFn("handleStartNextAuditVersion", () => {
            pushMove("Started next Audit Draft");
            scheduleObserve("audit_version_change", 150);
        });
        wrapGlobalFn("handleDiscardDraftVersion", () => {
            pushMove("Discarded Audit Draft");
            scheduleObserve("audit_version_change", 150);
        });
        wrapGlobalFn("onTopNavDenominationChange", (val) => {
            pushMove(`Scale → ${val}`);
            scheduleObserve("denomination_change", 100);
        });
        wrapGlobalFn("dashboardSwitchCompany", (cid) => {
            pushMove(`Switched company → ${cid}`);
            scheduleObserve("entity_switch", 140);
        });
        wrapGlobalFn("dashboardNavigateToRunStep", (_cid, _rid, step) => {
            pushMove(`Jumped from Dashboard → Step ${step}`);
            scheduleObserve("step_switch", 140);
        });
        wrapGlobalFn("selectCustomDisclosureNote", () => {
            pushMove("Opened Custom Disclosure Note");
            scheduleObserve("tab_switch", 100);
        });
        wrapGlobalFn("createNewCustomDisclosureNote", () => {
            pushMove("Created Custom Disclosure Note");
            scheduleObserve("tab_switch", 120);
        });
        wrapGlobalFn("deleteCustomDisclosureNote", () => {
            pushMove("Deleted Custom Disclosure Note");
            scheduleObserve("tab_switch", 120);
        });
        wrapGlobalFn("approveAllMappedAccountsForActiveEntity", () => {
            pushMove("Batch approved Step 2 mappings");
            scheduleObserve("pipeline_settled", 140);
        });
        wrapGlobalFn("approveMappingItem", () => {
            pushMove("Approved mapping decision");
            scheduleObserve("pipeline_settled", 140);
        });
        wrapGlobalFn("approveHITLItem", () => {
            pushMove("Resolved HITL item");
            scheduleObserve("pipeline_settled", 140);
        });
        wrapGlobalFn("loadPipelineData", () => {
            if (copilotSettings.enabled) scheduleObserve("pipeline_settled", 120);
        });
        wrapGlobalFn("triggerStartFreshRun", () => {
            pushMove("Started fresh consolidation run");
            scheduleObserve("step_switch", 150);
        });
        wrapGlobalFn("returnToLauncher", () => {
            pushMove("Returned to Consolidation Launcher");
            scheduleObserve("nav_switch", 120);
        });
        wrapGlobalFn("triggerResumeRun", () => {
            pushMove("Resumed consolidation run");
            scheduleObserve("step_switch", 150);
        });
        wrapGlobalFn("triggerViewRun", () => {
            pushMove("Opened consolidation run");
            scheduleObserve("step_switch", 150);
        });

        wrapGlobalFn("fetchStatus", () => {
            const st = (typeof appStatus !== "undefined" && appStatus) ? appStatus : {};
            const nowRunning = Boolean(st.is_running);
            if (isPipelinePolling && !nowRunning) {
                isPipelinePolling = false;
                pushMove("Pipeline run settled");
                if (copilotSettings.enabled) scheduleObserve("pipeline_settled", 80);
            } else if (copilotSettings.enabled && !nowRunning) {
                scheduleObserve("nav_switch", 160);
            }
        });

        wrapGlobalFn("triggerRunPipeline", () => {
            isPipelinePolling = true;
            pushMove("Started Run-to-Blocker consolidation");
            if (copilotSettings.enabled) {
                observeAndNarrate("pipeline_running", true);
            }
            if (pollWatchTimer) clearInterval(pollWatchTimer);
            pollWatchTimer = setInterval(async () => {
                if (!isPipelinePolling) {
                    clearInterval(pollWatchTimer);
                    pollWatchTimer = null;
                    return;
                }
                const st = (typeof appStatus !== "undefined" && appStatus) ? appStatus : {};
                if (!st.is_running) {
                    isPipelinePolling = false;
                    clearInterval(pollWatchTimer);
                    pollWatchTimer = null;
                    if (copilotSettings.enabled) scheduleObserve("pipeline_settled", 120);
                }
            }, 650);
        });

        // Save-Only Settings semantics: sync pending controls on open, save on Save & Apply Settings click
        wrapGlobalFn("toggleSettingsDrawer", () => {
            const drawer = document.getElementById("settings-drawer");
            if (drawer && !drawer.classList.contains("translate-x-full")) {
                closeFlyout();
                syncSettingsDrawerControls();
            }
        });
        wrapGlobalFn("closeAllDrawers", () => {
            closeFlyout();
        });

        const origSaveSettings = window.saveSettings;
        if (typeof origSaveSettings === "function" && !origSaveSettings.__copilotWrapped) {
            const wrappedSave = async function () {
                const pending = readPendingSettingsFromDrawer();
                const ret = await origSaveSettings.apply(this, arguments);
                try {
                    const res = await fetch("/api/copilot/settings", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(pending),
                    });
                    if (res.ok) {
                        const saved = await res.json();
                        copilotSettings = {
                            enabled: saved.enabled !== false,
                            detail_level: saved.detail_level === "concise" ? "concise" : "guided",
                            client_safe_mode: Boolean(saved.client_safe_mode),
                            auto_client_safe: saved.auto_client_safe !== false,
                        };
                        saveSettingsHintToLocalStorage(copilotSettings);
                        applyEnabledBodyClass();
                        pushMove(`Copilot Settings saved (${copilotSettings.enabled ? "ON" : "OFF"})`);
                        if (copilotSettings.enabled) {
                            lastObserveHash = "";
                            ensureStripHost();
                            ensureFlyoutPanel();
                            setTimeout(() => {
                                if (copilotSettings.enabled) observeAndNarrate("settings_saved", true);
                            }, 180);
                        }
                    }
                } catch (_) { }
                return ret;
            };
            wrappedSave.__copilotWrapped = true;
            window.saveSettings = wrappedSave;
        }

        // Wrap window.mpActions methods if present
        if (window.mpActions && typeof window.mpActions === "object") {
            Object.keys(window.mpActions).forEach((key) => {
                const fn = window.mpActions[key];
                if (typeof fn === "function" && !fn.__copilotWrapped) {
                    const w = function () {
                        const r = fn.apply(this, arguments);
                        pushMove(`Multi-Period · ${key}`);
                        scheduleObserve("tab_switch", 180);
                        return r;
                    };
                    w.__copilotWrapped = true;
                    window.mpActions[key] = w;
                }
            });
        }
    }

    function installPassiveObservers() {
        const dashIds = ["view-dashboards", "dash-fullscreen-host", "view-multi-period"];
        dashIds.forEach((id) => {
            const el = document.getElementById(id);
            if (!el) return;
            const mo = new MutationObserver(() => {
                if (!copilotSettings.enabled) return;
                if (id === "dash-fullscreen-host" && !el.classList.contains("hidden")) {
                    closeFlyout();
                }
                if (id === "view-dashboards" || id === "dash-fullscreen-host") {
                    _syncDashClientSafeSignal();
                }
                scheduleObserve("tab_switch", 140);
            });
            mo.observe(el, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });

            el.addEventListener("change", (e) => {
                if (!copilotSettings.enabled) return;
                if (e.target && (e.target.matches("[data-dash-select]") || e.target.closest("#view-multi-period"))) {
                    scheduleObserve("entity_switch", 100);
                }
            });
            el.addEventListener("click", (e) => {
                if (!copilotSettings.enabled) return;
                const act = e.target && e.target.closest("[data-dash-action]");
                if (act) {
                    const name = act.getAttribute("data-dash-action");
                    if (name === "toggle-client-safe" || name === "select-dashboard" || name === "toggle-fullscreen") {
                        setTimeout(() => {
                            _syncDashClientSafeSignal();
                            scheduleObserve("tab_switch", 80);
                        }, 40);
                    }
                }
            });
        });

        // Auto-close flyout when drawers/modals open or sidebar transitions
        const mainLayout = document.getElementById("main-layout-container");
        if (mainLayout) {
            mainLayout.addEventListener("transitionend", () => {
                if (flyoutOpen) positionFlyout();
            });
        }
        window.addEventListener("resize", () => {
            if (flyoutOpen) positionFlyout();
        });
        window.addEventListener("scroll", () => {
            if (flyoutOpen) positionFlyout();
        }, { passive: true });

        document.addEventListener("click", (e) => {
            if (!flyoutOpen) return;
            const panel = document.getElementById("copilot-flyout-panel");
            const strip = document.getElementById("copilot-pulse-strip");
            if (panel && panel.contains(e.target)) return;
            if (strip && strip.contains(e.target)) return;
            closeFlyout();
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && flyoutOpen) {
                closeFlyout();
                return;
            }
            if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "j") {
                if (!copilotSettings.enabled || e.isComposing) return;
                const tgt = e.target;
                if (tgt && (
                    tgt.tagName === "INPUT" ||
                    tgt.tagName === "TEXTAREA" ||
                    tgt.tagName === "SELECT" ||
                    tgt.isContentEditable ||
                    (tgt.closest && tgt.closest("[contenteditable='true']"))
                )) {
                    return;
                }
                if (document.querySelector("#dash-fullscreen-host:not(.hidden), #drawer-backdrop:not(.hidden), .fixed.inset-0:not(.hidden)")) {
                    return;
                }
                e.preventDefault();
                toggleFlyout();
            }
        });

        window.addEventListener("storage", (e) => {
            if (e.key === LS_KEY && e.newValue) {
                try {
                    const parsed = JSON.parse(e.newValue);
                    copilotSettings.enabled = parsed.enabled !== false;
                    copilotSettings.detail_level = parsed.detail_level === "concise" ? "concise" : "guided";
                    copilotSettings.client_safe_mode = Boolean(parsed.client_safe_mode);
                    syncSettingsDrawerControls();
                    applyEnabledBodyClass();
                    if (copilotSettings.enabled) scheduleObserve("settings_saved", 80);
                } catch (_) { }
            }
        });
    }

    // Install function wrappers immediately at script evaluation (before DOMContentLoaded!)
    installWrappers();

    document.addEventListener("DOMContentLoaded", () => {
        ensureSettingsSlot();
        applyEnabledBodyClass();
        if (copilotSettings.enabled) {
            ensureStripHost();
            ensureFlyoutPanel();
        }
        installPassiveObservers();
        loadAuthoritativeSettings();
    });
})();
