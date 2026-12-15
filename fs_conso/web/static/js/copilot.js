/**
 * Option 4: Living Chromatic Header Seam, Auto-Tucking Whisper Pill & Liquid Glass Companion
 * Purely additive zero-interference overlay layer (0 lines modified in existing JS/CSS/engines).
 */
(function () {
    "use strict";

    const LS_KEY = "fs_conso_copilot_settings_v1";
    const MAX_ARC_ITEMS = 5;
    const MAX_HISTORY_TURNS = 6;
    const WHISPER_AUTO_TUCK_MS = 5500;
    const BLOCKER_DWELL_MS = 25000;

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
    let conversationHistory = [];
    let askLoading = false;
    let activeScopeKey = "";

    let sessionArc = [];
    let lastLocationLabel = "";
    let prevSnapshot = null;
    let pendingDelta = null;
    let tabSwitchTimestamps = [];
    let hitlOpenPendingCount = null;

    let observeTimer = null;
    let whisperTimer = null;
    let surgeTimer = null;
    let dwellTimer = null;
    let whisperHovered = false;
    let trailOpen = false;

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
            closeFlyout({ instant: true });
            tuckWhisperImmediate();
            clearDwellTimer();
        }
    }

    function updateWorkspaceAnchor() {
        const main = document.getElementById("main-layout-container");
        if (!main) return;
        const rect = main.getBoundingClientRect();
        if (!rect || rect.width <= 0) return;
        const centerX = Math.round(rect.left + rect.width / 2);
        const maxW = Math.min(560, Math.max(260, Math.floor(rect.width - 24)));
        document.documentElement.style.setProperty("--copilot-center-x", `${centerX}px`);
        document.documentElement.style.setProperty("--copilot-max-w", `${maxW}px`);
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

    function _describeCurrentLocation(ctx) {
        if (ctx.screen === "PIPELINE") {
            if (ctx.launcher_active) return "Launcher";
            return ctx.subtab ? `Step ${ctx.step} (${ctx.subtab})` : `Step ${ctx.step}`;
        }
        if (ctx.screen === "COMPANIES") return "Company Profile";
        if (ctx.screen === "AUDIT") return "Audit Ledger";
        if (ctx.screen === "MULTI_PERIOD") return "Multi-Period";
        return "Dashboards";
    }

    function recordTransition(ctx, label) {
        const loc = _describeCurrentLocation(ctx);
        const now = Date.now();
        if (lastLocationLabel && lastLocationLabel !== loc) {
            sessionArc.unshift({
                from_location: lastLocationLabel,
                to_location: loc,
                ts: now,
                summary: String(label || `Moved from ${lastLocationLabel} to ${loc}`).slice(0, 96),
            });
            if (sessionArc.length > MAX_ARC_ITEMS) {
                sessionArc = sessionArc.slice(0, MAX_ARC_ITEMS);
            }
        }
        lastLocationLabel = loc;
    }

    function computeStateDelta(ctx, statusObj) {
        const snap = {
            screen: ctx.screen,
            step: ctx.step,
            subtab: ctx.subtab,
            denomination: ctx.denomination,
            company_id: ctx.company_id,
            run_id: ctx.run_id,
            audit_version: ctx.audit_version,
            completed_steps: Array.isArray(statusObj.completed_steps) ? [...statusObj.completed_steps] : [],
            hitl_count: Array.isArray(statusObj.hitl_pending_reviews) ? statusObj.hitl_pending_reviews.length : 0,
            is_blocked: Boolean(statusObj.is_blocked),
        };

        let delta = pendingDelta;
        pendingDelta = null;

        if (!delta && prevSnapshot && prevSnapshot.company_id === snap.company_id) {
            if (prevSnapshot.denomination && snap.denomination && prevSnapshot.denomination !== snap.denomination) {
                const pretty = snap.denomination === "crore" ? "Crores"
                    : snap.denomination === "lakh" ? "Lakhs"
                    : snap.denomination === "million" ? "Millions"
                    : snap.denomination === "thousand" ? "Thousands"
                    : "Units";
                delta = {
                    kind: "denomination_changed",
                    summary: `Switched display scale to ${pretty}.`,
                };
            } else if (prevSnapshot.run_id === snap.run_id && prevSnapshot.hitl_count > 0 && snap.hitl_count === 0) {
                delta = {
                    kind: "blocker_cleared",
                    summary: "That cleared the remaining mapping review items.",
                };
            } else if (
                prevSnapshot.run_id === snap.run_id
                && snap.completed_steps.length > prevSnapshot.completed_steps.length
            ) {
                const newlyDone = snap.completed_steps.filter((s) => !prevSnapshot.completed_steps.includes(s));
                if (newlyDone.length) {
                    const maxDone = Math.max(...newlyDone);
                    delta = {
                        kind: "step_unlocked",
                        summary: `Step ${maxDone} completed and ready for the next stage.`,
                    };
                }
            } else if (prevSnapshot.run_id === snap.run_id && prevSnapshot.audit_version !== snap.audit_version && snap.audit_version !== null) {
                delta = {
                    kind: "audit_version_changed",
                    summary: snap.audit_version === 0
                        ? "Switched view to Pre-Audit (v0)."
                        : `Switched view to Post-Audit v${snap.audit_version}.0.`,
                };
            }
        }

        prevSnapshot = snap;
        return delta;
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

        const baseCtx = {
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

        // Reset conversational Q&A thread automatically if company, run, or Client-Safe boundary changes
        const nextScopeKey = `${baseCtx.company_id || ""}|${baseCtx.run_id || ""}|${effectiveClientSafeSignal}`;
        if (activeScopeKey && nextScopeKey !== activeScopeKey) {
            conversationHistory = [];
            renderConversationThread();
        }
        activeScopeKey = nextScopeKey;

        recordTransition(baseCtx);
        const stateDelta = computeStateDelta(baseCtx, statusObj);
        const now = Date.now();

        return {
            ...baseCtx,
            state_delta: stateDelta,
            session_arc: sessionArc.map((m) => ({
                from_location: m.from_location,
                to_location: m.to_location,
                seconds_ago: Math.min(86400, Math.max(0, Math.round((now - m.ts) / 1000))),
                summary: m.summary,
            })),
        };
    }

    // ------------------------------------------------------------------
    // DOM Construction: Chromatic Seam + Handle + Whisper + Liquid Glass Sheet
    // ------------------------------------------------------------------

    function ensureSeamHost() {
        const host = document.getElementById("copilot-host");
        if (!host) return null;
        updateWorkspaceAnchor();

        if (!document.getElementById("copilot-chromatic-seam")) {
            host.innerHTML = `
                <div id="copilot-chromatic-seam" aria-hidden="true">
                    <div class="copilot-seam-track">
                        <div class="copilot-seam-gradient"></div>
                    </div>
                    <div class="copilot-seam-aura"></div>
                </div>
                <button type="button" id="copilot-seam-handle" aria-label="Expand AI Companion" aria-expanded="false">
                    <span id="copilot-handle-orb" class="copilot-living-orb"></span>
                    <span id="copilot-handle-label">Companion</span>
                    <span class="copilot-kbd-chip">⌘J</span>
                </button>
                <div id="copilot-whisper-pill" data-state="tucked" role="status" aria-live="polite">
                    <button type="button" id="copilot-whisper-trigger" class="copilot-whisper-trigger" aria-label="Expand companion insights">
                        <span id="copilot-whisper-orb" class="copilot-living-orb"></span>
                        <span id="copilot-whisper-text" class="copilot-whisper-text">Watching your consolidation workspace</span>
                    </button>
                    <div id="copilot-whisper-action-slot" class="flex items-center"></div>
                    <button type="button" id="copilot-whisper-expand-btn" class="copilot-whisper-expand" aria-expanded="false">
                        <span>Ask</span>
                        <span class="copilot-kbd-chip">⌘J</span>
                    </button>
                </div>
            `;

            const handle = document.getElementById("copilot-seam-handle");
            const whisperPill = document.getElementById("copilot-whisper-pill");
            const whisperTrig = document.getElementById("copilot-whisper-trigger");
            const expandBtn = document.getElementById("copilot-whisper-expand-btn");
            const actionSlot = document.getElementById("copilot-whisper-action-slot");

            if (handle) {
                handle.addEventListener("click", () => openFlyout({ triggerEl: handle }));
                handle.addEventListener("mouseenter", () => {
                    if (!flyoutOpen && lastResponse) showWhisper();
                });
            }
            if (whisperTrig) {
                whisperTrig.addEventListener("click", () => openFlyout({ triggerEl: whisperPill }));
            }
            if (expandBtn) {
                expandBtn.addEventListener("click", () => openFlyout({ triggerEl: expandBtn }));
            }
            if (whisperPill) {
                whisperPill.addEventListener("mouseenter", () => {
                    whisperHovered = true;
                    if (whisperTimer) {
                        clearTimeout(whisperTimer);
                        whisperTimer = null;
                    }
                });
                whisperPill.addEventListener("mouseleave", () => {
                    whisperHovered = false;
                    scheduleWhisperTuck();
                });
            }
            if (actionSlot) {
                actionSlot.addEventListener("click", (e) => {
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
        panel.setAttribute("data-state", "closed");
        panel.setAttribute("role", "dialog");
        panel.setAttribute("aria-label", "Ambient Consolidation Companion");
        panel.innerHTML = `
            <div class="copilot-sheet-top-glow"></div>
            <div class="copilot-sheet-header">
                <div class="copilot-sheet-location">
                    <span id="copilot-sheet-orb" class="copilot-living-orb orb-lg"></span>
                    <span id="copilot-sheet-location-text" class="truncate">Workspace</span>
                </div>
                <div class="flex items-center gap-1 flex-shrink-0">
                    <span id="copilot-sheet-status" class="copilot-sheet-status-text mr-1">Watching</span>
                    <button type="button" id="copilot-flyout-refresh-btn" class="copilot-icon-btn" title="Refresh context" aria-label="Refresh companion context">
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                            <path d="M21 12a9 9 0 11-2.64-6.36" /><polyline points="21 3 21 9 15 9" />
                        </svg>
                    </button>
                    <button type="button" id="copilot-flyout-close-btn" class="copilot-icon-btn" title="Shrink to seam" aria-label="Collapse companion sheet">
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                            <line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" />
                        </svg>
                    </button>
                </div>
            </div>

            <div class="copilot-sheet-body">
                <div id="copilot-cross-screen-banner" class="copilot-cross-banner hidden"></div>
                <div id="copilot-flyout-headline" class="copilot-sheet-headline">Observing your live consolidation workspace.</div>
                <ul id="copilot-flyout-bullets" class="copilot-observations"></ul>
                <div id="copilot-flyout-actions-wrap" class="copilot-inline-actions hidden"></div>
                <div>
                    <button type="button" id="copilot-trail-toggle-btn" class="copilot-trail-toggle" aria-expanded="false">
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                            <polyline points="6 9 12 15 18 9" />
                        </svg>
                        <span id="copilot-trail-label">Session trail</span>
                    </button>
                    <div id="copilot-trail-drawer" class="copilot-trail-drawer">
                        <div id="copilot-recent-moves" class="copilot-trail-items pt-1.5"></div>
                    </div>
                </div>
            </div>

            <div class="copilot-ask-zone">
                <div id="copilot-thread" class="copilot-thread hidden"></div>
                <div id="copilot-suggested-prompts" class="copilot-prompt-chips"></div>
                <form id="copilot-ask-form" class="copilot-ask-form">
                    <input id="copilot-ask-input" type="text" maxlength="500" class="copilot-ask-input" placeholder="Ask about what's on screen..." aria-label="Ask your consolidation companion" />
                    <button id="copilot-ask-submit" type="submit" class="copilot-ask-submit" aria-label="Send question">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <line x1="22" y1="2" x2="11" y2="13" /><polygon points="22 2 15 22 11 13 2 9 22 2" />
                        </svg>
                    </button>
                </form>
            </div>

            <div class="copilot-sheet-footer">
                <span id="copilot-provenance-note">Verified figures · Advisory only</span>
                <div class="flex items-center gap-3">
                    <button type="button" id="copilot-open-settings-link" class="hover:text-[#001D48] font-medium cursor-pointer">Settings</button>
                    <button type="button" id="copilot-collapse-sheet-btn" class="copilot-collapse-pill" title="Shrink back into top seam">
                        <span>Shrink</span>
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <polyline points="18 15 12 9 6 15" />
                        </svg>
                    </button>
                </div>
            </div>
        `;
        document.body.appendChild(panel);

        document.getElementById("copilot-flyout-close-btn")?.addEventListener("click", () => closeFlyout());
        document.getElementById("copilot-collapse-sheet-btn")?.addEventListener("click", () => closeFlyout());
        document.getElementById("copilot-flyout-refresh-btn")?.addEventListener("click", () => {
            lastObserveHash = "";
            observeAndNarrate("manual_refresh", true);
        });
        document.getElementById("copilot-open-settings-link")?.addEventListener("click", () => {
            closeFlyout({ instant: true });
            if (typeof window.toggleSettingsDrawer === "function") {
                window.toggleSettingsDrawer(true, "copilot");
            }
        });
        document.getElementById("copilot-trail-toggle-btn")?.addEventListener("click", () => {
            trailOpen = !trailOpen;
            const drw = document.getElementById("copilot-trail-drawer");
            const btn = document.getElementById("copilot-trail-toggle-btn");
            if (drw) drw.classList.toggle("is-open", trailOpen);
            if (btn) btn.setAttribute("aria-expanded", trailOpen ? "true" : "false");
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
            input.value = "";
            submitAskQuestion(q);
        });
        return panel;
    }

    function triggerSeamSurge(durationMs = 2400) {
        const seam = document.getElementById("copilot-chromatic-seam");
        if (!seam) return;
        seam.classList.add("is-surging");
        if (surgeTimer) clearTimeout(surgeTimer);
        surgeTimer = setTimeout(() => {
            seam.classList.remove("is-surging");
            surgeTimer = null;
        }, durationMs);
    }

    function scheduleWhisperTuck() {
        if (whisperTimer) clearTimeout(whisperTimer);
        if (whisperHovered || flyoutOpen) return;
        whisperTimer = setTimeout(() => {
            whisperTimer = null;
            if (!whisperHovered && !flyoutOpen) {
                tuckWhisperImmediate();
            }
        }, WHISPER_AUTO_TUCK_MS);
    }

    function showWhisper() {
        if (!copilotSettings.enabled || flyoutOpen) return;
        const pill = document.getElementById("copilot-whisper-pill");
        const handle = document.getElementById("copilot-seam-handle");
        if (pill) pill.setAttribute("data-state", "visible");
        if (handle) handle.classList.add("is-hidden");
        scheduleWhisperTuck();
    }

    function tuckWhisperImmediate() {
        if (whisperTimer) {
            clearTimeout(whisperTimer);
            whisperTimer = null;
        }
        const pill = document.getElementById("copilot-whisper-pill");
        const handle = document.getElementById("copilot-seam-handle");
        if (pill) pill.setAttribute("data-state", "tucked");
        if (handle && !flyoutOpen) handle.classList.remove("is-hidden");
    }

    function _applyOriginFromTrigger(panel, triggerEl) {
        if (!panel) return;
        if (!triggerEl || typeof triggerEl.getBoundingClientRect !== "function") {
            panel.style.setProperty("--copilot-origin", "top center");
            return;
        }
        const tRect = triggerEl.getBoundingClientRect();
        const pRect = panel.getBoundingClientRect();
        const relX = pRect.width > 0 ? Math.max(24, Math.min(pRect.width - 24, (tRect.left + tRect.width / 2) - pRect.left)) : "50%";
        panel.style.setProperty("--copilot-origin", typeof relX === "number" ? `${Math.round(relX)}px top` : "top center");
    }

    function openFlyout(opts = {}) {
        if (!copilotSettings.enabled) return;
        const panel = ensureFlyoutPanel();
        if (!panel) return;
        updateWorkspaceAnchor();
        tuckWhisperImmediate();
        flyoutOpen = true;
        clearDwellTimer();

        if (opts.instant) {
            panel.setAttribute("data-instant", "true");
        } else {
            panel.removeAttribute("data-instant");
        }
        panel.setAttribute("data-state", "open");
        _applyOriginFromTrigger(panel, opts.triggerEl);
        if (opts.instant) {
            requestAnimationFrame(() => panel.removeAttribute("data-instant"));
        }

        const handle = document.getElementById("copilot-seam-handle");
        if (handle) {
            handle.classList.add("is-hidden");
            handle.setAttribute("aria-expanded", "true");
        }
        renderSessionTrail();
        renderConversationThread();
    }

    function closeFlyout(opts = {}) {
        flyoutOpen = false;
        const panel = document.getElementById("copilot-flyout-panel");
        if (panel) {
            if (opts.instant) panel.setAttribute("data-instant", "true");
            else panel.removeAttribute("data-instant");
            panel.setAttribute("data-state", "closed");
            if (opts.instant) {
                requestAnimationFrame(() => panel.removeAttribute("data-instant"));
            }
        }
        const handle = document.getElementById("copilot-seam-handle");
        if (handle) {
            handle.classList.remove("is-hidden");
            handle.setAttribute("aria-expanded", "false");
        }
        scheduleBlockerDwell();
    }

    function toggleFlyout(opts = {}) {
        if (flyoutOpen) closeFlyout(opts);
        else openFlyout(opts);
    }

    function clearDwellTimer() {
        if (dwellTimer) {
            clearTimeout(dwellTimer);
            dwellTimer = null;
        }
    }

    function scheduleBlockerDwell() {
        clearDwellTimer();
        if (!copilotSettings.enabled || flyoutOpen || !lastResponse || lastResponse.severity !== "blocker") return;
        dwellTimer = setTimeout(() => {
            dwellTimer = null;
            if (!copilotSettings.enabled || flyoutOpen || !lastResponse || lastResponse.severity !== "blocker") return;
            const wText = document.getElementById("copilot-whisper-text");
            if (wText) {
                triggerCrossfade(wText, () => {
                    wText.textContent = "Still checking this blocker? Click to walk through it together.";
                });
            }
            triggerSeamSurge(2000);
            showWhisper();
        }, BLOCKER_DWELL_MS);
    }

    function triggerCrossfade(el, mutateFn) {
        if (!el) {
            mutateFn();
            return;
        }
        el.classList.add("is-crossfading");
        mutateFn();
        requestAnimationFrame(() => {
            requestAnimationFrame(() => {
                el.classList.remove("is-crossfading");
            });
        });
    }

    function renderSessionTrail() {
        const el = document.getElementById("copilot-recent-moves");
        const lbl = document.getElementById("copilot-trail-label");
        if (lbl) lbl.textContent = sessionArc.length ? `Session trail (${sessionArc.length})` : "Session trail";
        if (!el) return;
        if (!sessionArc.length) {
            el.innerHTML = `<div>No screen transitions recorded yet in this session.</div>`;
            return;
        }
        const now = Date.now();
        el.innerHTML = sessionArc.map((m) => {
            const sec = Math.max(0, Math.round((now - m.ts) / 1000));
            const ago = sec < 60 ? `${sec}s ago` : `${Math.round(sec / 60)}m ago`;
            return `<div>${escHtml(m.from_location)} to ${escHtml(m.to_location)} (${escHtml(ago)})</div>`;
        }).join("");
    }

    function _renderPhrasesHtml(text) {
        const words = String(text || "").split(" ");
        const chunks = [];
        for (let i = 0; i < words.length; i += 3) {
            chunks.push(words.slice(i, i + 3).join(" "));
        }
        return chunks.map((chunk, idx) =>
            `<span class="copilot-phrase" style="animation-delay:${Math.min(idx * 24, 360)}ms">${escHtml(chunk)}${idx < chunks.length - 1 ? " " : ""}</span>`
        ).join("");
    }

    function renderConversationThread() {
        const box = document.getElementById("copilot-thread");
        if (!box) return;
        if (!conversationHistory.length && !askLoading) {
            box.classList.add("hidden");
            box.innerHTML = "";
            return;
        }
        box.classList.remove("hidden");
        box.innerHTML = conversationHistory.map((turn, idx) => {
            if (turn.role === "user") {
                return `<div class="copilot-turn-user">${escHtml(turn.text)}</div>`;
            }
            const isLast = idx === conversationHistory.length - 1;
            const bodyHtml = (isLast && turn.animate) ? _renderPhrasesHtml(turn.text) : escHtml(turn.text);
            turn.animate = false;
            const facts = Array.isArray(turn.cited_facts) && turn.cited_facts.length
                ? `<details class="copilot-cited-details"><summary>Sources on screen (${turn.cited_facts.length})</summary><ul class="list-disc pl-4 mt-1 space-y-0.5">${turn.cited_facts.map((f) => `<li>${escHtml(f)}</li>`).join("")}</ul></details>`
                : "";
            return `<div class="copilot-turn-assistant">${bodyHtml}${facts}</div>`;
        }).join("");
        box.scrollTop = box.scrollHeight;
    }

    function renderCopilotResponse(data, opts = {}) {
        if (!data || !data.enabled) {
            applyEnabledBodyClass();
            return;
        }
        lastResponse = data;
        activeContextSignature = data.context_signature || "";
        ensureSeamHost();
        ensureFlyoutPanel();
        applyEnabledBodyClass();
        updateWorkspaceAnchor();

        const seam = document.getElementById("copilot-chromatic-seam");
        const handleOrb = document.getElementById("copilot-handle-orb");
        const whisperOrb = document.getElementById("copilot-whisper-orb");
        const sheetOrb = document.getElementById("copilot-sheet-orb");
        const panel = document.getElementById("copilot-flyout-panel");

        const isSafe = Boolean(data.effective_client_safe);
        [seam, handleOrb, whisperOrb, sheetOrb, panel].forEach((el) => {
            if (!el) return;
            el.classList.remove("severity-attention", "severity-blocker", "is-running", "is-client-safe");
            if (data.severity === "attention") el.classList.add("severity-attention");
            if (data.severity === "blocker") el.classList.add("severity-blocker");
            if (data.is_running || data.ai_status === "PENDING") el.classList.add("is-running");
            if (isSafe) el.classList.add("is-client-safe");
        });

        const handleLabel = document.getElementById("copilot-handle-label");
        if (handleLabel) {
            handleLabel.textContent = data.severity === "blocker" ? "Needs review" : (isSafe ? "Brief" : "Companion");
        }

        const wText = document.getElementById("copilot-whisper-text");
        const nextStrip = data.strip_text || data.ticker_text || data.headline || "";
        if (wText && wText.textContent !== nextStrip) {
            triggerCrossfade(wText, () => {
                wText.textContent = nextStrip;
            });
        }

        const actions = Array.isArray(data.quick_actions) ? data.quick_actions : [];
        const wActSlot = document.getElementById("copilot-whisper-action-slot");
        if (wActSlot) {
            if (actions.length > 0) {
                const first = actions[0];
                wActSlot.innerHTML = `<button type="button" class="copilot-whisper-action" data-copilot-action-type="${escHtml(first.action_type)}" data-copilot-action-target="${escHtml(first.target)}">${escHtml(first.label)}</button>`;
            } else {
                wActSlot.innerHTML = "";
            }
        }

        const sheetLoc = document.getElementById("copilot-sheet-location-text");
        if (sheetLoc) sheetLoc.textContent = data.location_label || "Workspace";

        const sheetStatus = document.getElementById("copilot-sheet-status");
        if (sheetStatus) {
            const map = {
                READY: isSafe ? "Verified" : "Live",
                CACHED: isSafe ? "Verified" : "Watching",
                PENDING: "Listening...",
                OFFLINE: isSafe ? "Verified" : "Offline",
                RUNNING: "Running...",
                DISABLED: "Off",
            };
            sheetStatus.textContent = map[data.ai_status] || "Watching";
        }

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

        const hlEl = document.getElementById("copilot-flyout-headline");
        if (hlEl && hlEl.textContent !== (data.headline || "")) {
            triggerCrossfade(hlEl, () => {
                hlEl.textContent = data.headline || "";
            });
        }

        const bulletsEl = document.getElementById("copilot-flyout-bullets");
        if (bulletsEl) {
            const bullets = Array.isArray(data.bullets) ? data.bullets : [];
            bulletsEl.innerHTML = bullets.map((b, i) =>
                `<li class="copilot-brief-item" style="--i:${i}">${escHtml(b)}</li>`
            ).join("");
        }

        const flyActWrap = document.getElementById("copilot-flyout-actions-wrap");
        if (flyActWrap) {
            if (actions.length > 0) {
                flyActWrap.classList.remove("hidden");
                flyActWrap.innerHTML = actions.map((a) =>
                    `<button type="button" class="copilot-action-link" data-copilot-action-type="${escHtml(a.action_type)}" data-copilot-action-target="${escHtml(a.target)}">${escHtml(a.label)}</button>`
                ).join("");
            } else {
                flyActWrap.classList.add("hidden");
                flyActWrap.innerHTML = "";
            }
        }

        const promptsWrap = document.getElementById("copilot-suggested-prompts");
        if (promptsWrap) {
            const prompts = Array.isArray(data.suggested_prompts) ? data.suggested_prompts : [];
            promptsWrap.innerHTML = prompts.map((p, i) =>
                `<button type="button" class="copilot-prompt-chip" style="--i:${i}" data-copilot-prompt="${escHtml(p)}">${escHtml(p)}</button>`
            ).join("");
        }

        const provNote = document.getElementById("copilot-provenance-note");
        if (provNote) {
            const modelSuffix = (!isSafe && data.model) ? ` · ${data.model}` : "";
            provNote.textContent = `${data.provenance_badge || "Verified Figures"} · Advisory only${modelSuffix}`;
        }

        const askInput = document.getElementById("copilot-ask-input");
        if (askInput && !askInput.value) {
            askInput.placeholder = data.severity === "blocker"
                ? "Ask what's holding this step or how to resolve it..."
                : "Ask about anything on this screen...";
        }

        renderSessionTrail();

        if (opts.triggerWhisper) {
            triggerSeamSurge(2400);
            if (!flyoutOpen) showWhisper();
        }
        scheduleBlockerDwell();
    }

    function executeQuickAction(actionType, target) {
        if (!actionType) return;
        closeFlyout();
        tuckWhisperImmediate();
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
                window.toggleSettingsDrawer(true, "ai");
            }
        } catch (_) { }
    }

    // ------------------------------------------------------------------
    // Two-Phase Network Cycle (/observe -> async /narrate) & Streaming /ask
    // ------------------------------------------------------------------

    function hasCopilotPerm() {
        return typeof window.hasPerm === "function" ? window.hasPerm("settings.copilot") : true;
    }

    async function observeAndNarrate(recentEvent, forceRefresh) {
        if (!hasCopilotPerm()) {
            document.body.classList.remove("copilot-enabled");
            return;
        }
        if (!copilotSettings.enabled) {
            applyEnabledBodyClass();
            return;
        }
        const ctx = buildContextSnapshot(recentEvent);
        const hashCheck = JSON.stringify({ ...ctx, recent_event: null, session_arc: null });
        if (!forceRefresh && !ctx.state_delta && hashCheck === lastObserveHash && lastResponse) {
            return;
        }
        lastObserveHash = hashCheck;

        const shouldWhisper = Boolean(
            forceRefresh
            || ctx.state_delta
            || (recentEvent && ["step_switch", "denomination_change", "audit_version_change", "pipeline_settled", "pipeline_running", "nav_switch", "hitl_dismissed"].includes(recentEvent))
        );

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

            renderCopilotResponse(data, { triggerWhisper: shouldWhisper });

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
                        renderCopilotResponse(nData, { triggerWhisper: false });
                    })
                    .catch(() => { });
            }
        } catch (_) { }
    }

    function scheduleObserve(recentEvent, delayMs = 120) {
        if (!hasCopilotPerm() || !copilotSettings.enabled) return;
        if (observeTimer) clearTimeout(observeTimer);
        observeTimer = setTimeout(() => {
            observeTimer = null;
            observeAndNarrate(recentEvent, false);
        }, delayMs);
    }

    async function submitAskQuestion(question) {
        if (!hasCopilotPerm() || !copilotSettings.enabled || askLoading) return;
        const thread = document.getElementById("copilot-thread");
        const submitBtn = document.getElementById("copilot-ask-submit");
        if (!thread) return;

        if (askAbort) askAbort.abort();
        askAbort = new AbortController();
        const myAskSeq = ++askSeq;
        askLoading = true;
        if (submitBtn) submitBtn.disabled = true;

        const cleanHistory = conversationHistory.slice(-MAX_HISTORY_TURNS).map((t) => ({
            role: t.role,
            text: String(t.text || "").slice(0, 700),
        }));
        conversationHistory.push({ role: "user", text: question });
        if (conversationHistory.length > MAX_HISTORY_TURNS) {
            conversationHistory = conversationHistory.slice(-MAX_HISTORY_TURNS);
        }
        renderConversationThread();

        const thinkingNode = document.createElement("div");
        thinkingNode.className = "copilot-turn-assistant text-slate-600";
        const thinkingText = (lastResponse && lastResponse.severity === "blocker")
            ? "Checking the blocked items on your screen..."
            : "Checking what is on your screen...";
        thinkingNode.textContent = thinkingText;
        thread.classList.remove("hidden");
        thread.appendChild(thinkingNode);
        thread.scrollTop = thread.scrollHeight;

        triggerSeamSurge(3000);

        try {
            const ctx = buildContextSnapshot("manual_refresh");
            const payload = { question, context: ctx, history: cleanHistory };
            const res = await fetch("/api/copilot/ask/stream", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
                signal: askAbort.signal,
            });

            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                if (myAskSeq !== askSeq) return;
                thinkingNode.textContent = errData.detail || "Unable to answer right now.";
                return;
            }

            if (res.body && typeof res.body.getReader === "function") {
                const reader = res.body.getReader();
                const decoder = new TextDecoder("utf-8");
                let buffer = "";
                let streamedText = "";
                let finalPayload = null;
                thinkingNode.textContent = "";

                while (true) {
                    const { value, done } = await reader.read();
                    if (done) break;
                    if (myAskSeq !== askSeq) return;
                    buffer += decoder.decode(value, { stream: true });
                    const parts = buffer.split(/\r?\n\r?\n/);
                    buffer = parts.pop() || "";
                    for (const part of parts) {
                        const lines = part.split(/\r?\n/);
                        let evType = "message";
                        let dataStr = "";
                        for (const line of lines) {
                            if (line.startsWith("event:")) evType = line.slice(6).trim();
                            else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
                        }
                        if (!dataStr) continue;
                        try {
                            const parsed = JSON.parse(dataStr);
                            if (evType === "delta" && parsed.text) {
                                streamedText += parsed.text;
                                const span = document.createElement("span");
                                span.className = "copilot-phrase";
                                span.textContent = parsed.text;
                                thinkingNode.appendChild(span);
                                thread.scrollTop = thread.scrollHeight;
                            } else if (evType === "done") {
                                finalPayload = parsed;
                            }
                        } catch (_) { }
                    }
                }

                if (myAskSeq !== askSeq) return;
                const finalAns = (finalPayload && finalPayload.answer)
                    ? finalPayload.answer
                    : (streamedText || "The AI Agent is currently not accessible.");
                if (!streamedText && finalAns) {
                    thinkingNode.textContent = finalAns;
                }
                const facts = (finalPayload && Array.isArray(finalPayload.cited_facts)) ? finalPayload.cited_facts : [];
                conversationHistory.push({
                    role: "assistant",
                    text: finalAns,
                    cited_facts: facts,
                    animate: false,
                });
                if (conversationHistory.length > MAX_HISTORY_TURNS) {
                    conversationHistory = conversationHistory.slice(-MAX_HISTORY_TURNS);
                }
                if (facts.length) {
                    const det = document.createElement("details");
                    det.className = "copilot-cited-details";
                    det.innerHTML = `<summary>Sources on screen (${facts.length})</summary><ul class="list-disc pl-4 mt-1 space-y-0.5">${facts.map((f) => `<li>${escHtml(f)}</li>`).join("")}</ul>`;
                    thinkingNode.appendChild(det);
                }
            } else {
                const data = await res.json();
                if (myAskSeq !== askSeq) return;
                conversationHistory.push({
                    role: "assistant",
                    text: data.answer || "",
                    cited_facts: Array.isArray(data.cited_facts) ? data.cited_facts : [],
                    animate: true,
                });
                if (conversationHistory.length > MAX_HISTORY_TURNS) {
                    conversationHistory = conversationHistory.slice(-MAX_HISTORY_TURNS);
                }
                renderConversationThread();
            }
        } catch (err) {
            if (err && err.name === "AbortError") return;
            thinkingNode.textContent = "Unable to reach companion endpoint right now.";
        } finally {
            askLoading = false;
            if (submitBtn) submitBtn.disabled = false;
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
            slot.className = "settings-group";
            slot.innerHTML = `
                <div class="settings-row">
                    <div class="min-w-0">
                        <label for="setting-copilot-enabled" class="text-xs font-medium text-slate-800 block">Ambient companion</label>
                        <span class="text-[11px] text-slate-500">Header seam and quick insights across screens</span>
                    </div>
                    <label class="inline-flex items-center cursor-pointer select-none flex-shrink-0">
                        <input id="setting-copilot-enabled" type="checkbox" class="sr-only peer" />
                        <div class="w-[34px] h-[18px] bg-slate-300 rounded-full peer peer-checked:bg-kpmg-blue relative transition-colors after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-3.5 after:w-3.5 after:shadow-xs after:transition-transform peer-checked:after:translate-x-[16px]"></div>
                    </label>
                </div>
                <div class="settings-row">
                    <label for="setting-copilot-detail" class="text-xs font-medium text-slate-800">Narrative style</label>
                    <select id="setting-copilot-detail" class="w-56 h-8 px-2.5 rounded-lg border border-slate-200 text-xs text-slate-800 bg-white focus:ring-2 focus:ring-kpmg-electric/40 focus:border-kpmg-blue focus:outline-none">
                        <option value="guided">Guided recommendations</option>
                        <option value="concise">Concise 1-liner</option>
                    </select>
                </div>
                <div class="settings-row">
                    <div class="min-w-0">
                        <label for="setting-copilot-client-safe" class="text-xs font-medium text-slate-800 block">Client-safe mode</label>
                        <span class="text-[11px] text-slate-500">Hide AI costs, models, and internal scores</span>
                    </div>
                    <label class="inline-flex items-center cursor-pointer select-none flex-shrink-0">
                        <input id="setting-copilot-client-safe" type="checkbox" class="sr-only peer" />
                        <div class="w-[34px] h-[18px] bg-slate-300 rounded-full peer peer-checked:bg-kpmg-blue relative transition-colors after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-3.5 after:w-3.5 after:shadow-xs after:transition-transform peer-checked:after:translate-x-[16px]"></div>
                    </label>
                </div>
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
        if (!hasCopilotPerm()) {
            document.body.classList.remove("copilot-enabled");
            return;
        }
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
            ensureSeamHost();
            ensureFlyoutPanel();
            observeAndNarrate("nav_switch", true);
        }
    }

    // ------------------------------------------------------------------
    // Non-Destructive Synchronous Wrappers (Installed Before DOMContentLoaded)
    // ------------------------------------------------------------------

    function wrapGlobalFn(fnName, onAfter, onBefore) {
        const orig = window[fnName];
        if (typeof orig !== "function" || orig.__copilotWrapped) return;
        const wrapped = function () {
            if (typeof onBefore === "function") {
                try { onBefore.apply(this, arguments); } catch (_) { }
            }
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

    function _checkOscillation() {
        const now = Date.now();
        tabSwitchTimestamps = tabSwitchTimestamps.filter((t) => now - t < 25000);
        tabSwitchTimestamps.push(now);
        if (tabSwitchTimestamps.length >= 3) {
            tabSwitchTimestamps = [];
            pendingDelta = {
                kind: "subtab_oscillation",
                summary: "Comparing tabs back and forth? Ask me for a quick reconciliation summary.",
            };
        }
    }

    function installWrappers() {
        wrapGlobalFn("switchNavSection", () => {
            closeFlyout();
            scheduleObserve("nav_switch", 80);
        });
        wrapGlobalFn("switchStep", () => {
            scheduleObserve("step_switch", 90);
        });
        wrapGlobalFn("switchStep6Tab", () => {
            _checkOscillation();
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("switchStatementTab", () => {
            _checkOscillation();
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("openStep6JournalEntryComposer", () => {
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("switchStep2EntityTab", () => scheduleObserve("entity_switch", 90));
        wrapGlobalFn("switchStep3EntityTab", () => scheduleObserve("entity_switch", 90));
        wrapGlobalFn("switchStep4Tab", () => {
            _checkOscillation();
            scheduleObserve("tab_switch", 90);
        });
        wrapGlobalFn("onStep7EntityFilterChange", () => scheduleObserve("entity_switch", 90));
        wrapGlobalFn("handleSelectAuditVersion", () => scheduleObserve("audit_version_change", 120));
        wrapGlobalFn("handleFreezeAuditVersion", () => {
            pendingDelta = { kind: "audit_version_changed", summary: "Froze this audit version cleanly." };
            scheduleObserve("audit_version_change", 150);
        });
        wrapGlobalFn("handleStartNextAuditVersion", () => {
            pendingDelta = { kind: "audit_version_changed", summary: "Started a fresh Post-Audit draft version." };
            scheduleObserve("audit_version_change", 150);
        });
        wrapGlobalFn("handleDiscardDraftVersion", () => scheduleObserve("audit_version_change", 150));
        wrapGlobalFn("onTopNavDenominationChange", () => scheduleObserve("denomination_change", 100));
        wrapGlobalFn("dashboardSwitchCompany", () => scheduleObserve("entity_switch", 140));
        wrapGlobalFn("dashboardNavigateToRunStep", () => scheduleObserve("step_switch", 140));
        wrapGlobalFn("selectCustomDisclosureNote", () => scheduleObserve("tab_switch", 100));
        wrapGlobalFn("createNewCustomDisclosureNote", () => scheduleObserve("tab_switch", 120));
        wrapGlobalFn("deleteCustomDisclosureNote", () => scheduleObserve("tab_switch", 120));
        wrapGlobalFn("approveAllMappedAccountsForActiveEntity", () => {
            pendingDelta = { kind: "blocker_cleared", summary: "Batch-approved the suggested Step 2 mappings." };
            scheduleObserve("pipeline_settled", 140);
        });
        wrapGlobalFn("approveMappingItem", () => scheduleObserve("pipeline_settled", 140));
        wrapGlobalFn("approveHITLItem", () => {
            hitlOpenPendingCount = null;
            scheduleObserve("pipeline_settled", 140);
        });
        wrapGlobalFn("loadPipelineData", () => {
            if (copilotSettings.enabled) scheduleObserve("pipeline_settled", 120);
        });
        wrapGlobalFn("triggerStartFreshRun", () => scheduleObserve("step_switch", 150));
        wrapGlobalFn("returnToLauncher", () => scheduleObserve("nav_switch", 120));
        wrapGlobalFn("triggerResumeRun", () => scheduleObserve("step_switch", 150));
        wrapGlobalFn("triggerViewRun", () => scheduleObserve("step_switch", 150));

        // Detect HITL drawer open -> close with unresolved items
        wrapGlobalFn("toggleHITLDrawer", () => {
            const hDrawer = document.getElementById("hitl-drawer");
            const st = (typeof appStatus !== "undefined" && appStatus) ? appStatus : {};
            const cnt = Array.isArray(st.hitl_pending_reviews) ? st.hitl_pending_reviews.length : 0;
            if (hDrawer && !hDrawer.classList.contains("translate-x-full")) {
                hitlOpenPendingCount = cnt;
                closeFlyout({ instant: true });
            } else if (hitlOpenPendingCount !== null && cnt > 0 && cnt === hitlOpenPendingCount) {
                hitlOpenPendingCount = null;
                pendingDelta = {
                    kind: "hitl_dismissed",
                    summary: `Closed review with ${cnt} item(s) still waiting. Ask me about any line.`,
                };
                scheduleObserve("hitl_dismissed", 120);
            } else {
                hitlOpenPendingCount = null;
            }
        });

        wrapGlobalFn("fetchStatus", () => {
            const st = (typeof appStatus !== "undefined" && appStatus) ? appStatus : {};
            const nowRunning = Boolean(st.is_running);
            if (isPipelinePolling && !nowRunning) {
                isPipelinePolling = false;
                pendingDelta = {
                    kind: "pipeline_settled",
                    summary: st.is_blocked
                        ? `Paused at ${st.halted_stage || `Step ${st.current_step}`} for your review.`
                        : "Consolidation finished cleanly through the active steps.",
                };
                if (copilotSettings.enabled) scheduleObserve("pipeline_settled", 80);
            } else if (copilotSettings.enabled && !nowRunning) {
                scheduleObserve("nav_switch", 160);
            }
        });

        wrapGlobalFn("triggerRunPipeline", () => {
            isPipelinePolling = false;
            if (pollWatchTimer) {
                clearInterval(pollWatchTimer);
                pollWatchTimer = null;
            }
            if (copilotSettings.enabled) scheduleObserve("pipeline_settled", 100);
        }, () => {
            isPipelinePolling = true;
            if (copilotSettings.enabled) {
                observeAndNarrate("pipeline_running", true);
            }
            if (pollWatchTimer) clearInterval(pollWatchTimer);
            pollWatchTimer = setInterval(() => {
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

        wrapGlobalFn("toggleSettingsDrawer", () => {
            const modal = document.getElementById("modal-settings-console");
            const isOpen = modal && !modal.classList.contains("hidden");
            if (isOpen) {
                closeFlyout({ instant: true });
                tuckWhisperImmediate();
                syncSettingsDrawerControls();
            }
        });
        wrapGlobalFn("closeAllDrawers", () => {
            closeFlyout({ instant: true });
        });

        const origSaveSettings = window.saveSettings;
        if (typeof origSaveSettings === "function" && !origSaveSettings.__copilotWrapped) {
            const wrappedSave = async function () {
                const canCopilot = (typeof window.hasPerm !== "function") || window.hasPerm("settings.copilot");
                const pending = readPendingSettingsFromDrawer();
                const ret = await origSaveSettings.apply(this, arguments);
                if (!canCopilot) return ret;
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
                        if (copilotSettings.enabled) {
                            lastObserveHash = "";
                            ensureSeamHost();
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

        if (window.mpActions && typeof window.mpActions === "object") {
            Object.keys(window.mpActions).forEach((key) => {
                const fn = window.mpActions[key];
                if (typeof fn === "function" && !fn.__copilotWrapped) {
                    const w = function () {
                        const r = fn.apply(this, arguments);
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
                    closeFlyout({ instant: true });
                    tuckWhisperImmediate();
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

        const mainLayout = document.getElementById("main-layout-container");
        if (mainLayout) {
            if (typeof ResizeObserver === "function") {
                const ro = new ResizeObserver(() => updateWorkspaceAnchor());
                ro.observe(mainLayout);
            }
            mainLayout.addEventListener("transitionend", () => updateWorkspaceAnchor());
        }
        window.addEventListener("resize", () => updateWorkspaceAnchor());

        document.addEventListener("click", (e) => {
            if (!flyoutOpen) return;
            const panel = document.getElementById("copilot-flyout-panel");
            const host = document.getElementById("copilot-host");
            if (panel && panel.contains(e.target)) return;
            if (host && host.contains(e.target)) return;
            closeFlyout();
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && flyoutOpen) {
                closeFlyout({ instant: true });
                return;
            }
            if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "j") {
                if (!hasCopilotPerm() || !copilotSettings.enabled || e.isComposing) return;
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
                if (document.querySelector("#dash-fullscreen-host:not(.hidden), #drawer-backdrop:not(.hidden), #modal-settings-console:not(.hidden)")) {
                    return;
                }
                e.preventDefault();
                toggleFlyout({ instant: true });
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
                    if (hasCopilotPerm() && copilotSettings.enabled) scheduleObserve("settings_saved", 80);
                } catch (_) { }
            }
        });
    }

    installWrappers();
    window.__syncCopilotSettingsControls = syncSettingsDrawerControls;

    document.addEventListener("DOMContentLoaded", async () => {
        if (window.rbacReadyPromise) {
            await window.rbacReadyPromise;
        }
        if (typeof window.hasPerm === "function" && !window.hasPerm("settings.copilot")) {
            document.body.classList.remove("copilot-enabled");
            return;
        }
        updateWorkspaceAnchor();
        ensureSettingsSlot();
        applyEnabledBodyClass();
        if (copilotSettings.enabled) {
            ensureSeamHost();
            ensureFlyoutPanel();
        }
        installPassiveObservers();
        loadAuthoritativeSettings();
    });
})();
