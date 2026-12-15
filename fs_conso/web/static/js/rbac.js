/* ============================================================================
 * Enterprise RBAC, Claude-Style Profile Popover, Tabbed Settings & Toggle Tree
 * ============================================================================ */

(function () {
    "use strict";

    const rbacState = {
        initialized: true,
        authenticated: false,
        csrfToken: null,
        user: null,
        preview: { active: false, company_id: null, persona_id: null, persona_name: null },
        effectivePermissions: {},
        allowedCompanies: [],
        catalog: null,
        studio: {
            subtab: "personas", // personas | users | master | audit
            selectedCompanyId: null,
            personas: [],
            selectedPersonaId: null,
            draftPermissions: {},
            savedPermissions: {},
            expandedKeys: new Set(["pipeline", "pipeline.step_1", "pipeline.step_2"]),
            searchQuery: "",
            users: [],
            auditEvents: [],
            auditFilter: "",
            editingUserId: null,
            editingUserBindings: [],
        },
        activeSettingsTab: "account",
    };

    let _authResolved = false;
    let _authResolveFn = null;
    window.rbacReadyPromise = new Promise((resolve) => {
        _authResolveFn = resolve;
    });

    function esc(v) {
        return String(v ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function initialsFromName(name) {
        const parts = String(name || "U").trim().split(/\s+/).filter(Boolean);
        if (parts.length === 0) return "U";
        if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
        return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
    }

    // ------------------------------------------------------------------
    // Global Permission Helpers (Fail-Closed)
    // ------------------------------------------------------------------

    window.hasPerm = function (key) {
        if (!rbacState.authenticated) return false;
        return Boolean(rbacState.effectivePermissions && rbacState.effectivePermissions[key]);
    };

    window.hasAnyPerm = function (...keys) {
        if (!rbacState.authenticated) return false;
        return keys.some((k) => Boolean(rbacState.effectivePermissions && rbacState.effectivePermissions[k]));
    };

    window.isMasterControllerActive = function () {
        return Boolean(
            rbacState.authenticated &&
            rbacState.user &&
            rbacState.user.is_master_controller &&
            !(rbacState.preview && rbacState.preview.active)
        );
    };

    window.getRbacState = function () {
        return rbacState;
    };

    // Wrap fetch cleanly to attach CSRF token on mutating /api/ calls and catch 401 session expiry
    const _origFetch = window.fetch.bind(window);
    window.fetch = async function (input, init) {
        let finalInit = init;
        try {
            const url = typeof input === "string" ? input : (input && input.url) || "";
            const method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
            if (url.includes("/api/") && rbacState.csrfToken && ["POST", "PUT", "DELETE", "PATCH"].includes(method)) {
                const headers = new Headers((init && init.headers) || {});
                if (!headers.has("X-CSRF-Token")) {
                    headers.set("X-CSRF-Token", rbacState.csrfToken);
                }
                finalInit = Object.assign({}, init || {}, { headers });
            }
        } catch (_) { }

        const res = await _origFetch(input, finalInit);
        try {
            const url = typeof input === "string" ? input : (input && input.url) || "";
            if (
                res.status === 401 &&
                url.includes("/api/") &&
                !url.includes("/api/auth/")
            ) {
                rbacState.authenticated = false;
                showAuthGate(rbacState.initialized ? "login" : "setup");
            }
        } catch (_) { }
        return res;
    };

    // ------------------------------------------------------------------
    // Auth Gate & Session Lifecycle
    // ------------------------------------------------------------------

    function showAuthGate(mode) {
        const overlay = document.getElementById("auth-gate-overlay");
        const loading = document.getElementById("auth-gate-loading");
        const setupForm = document.getElementById("auth-setup-form");
        const loginForm = document.getElementById("auth-login-form");
        const title = document.getElementById("auth-gate-title");
        const sub = document.getElementById("auth-gate-subtitle");
        if (!overlay) return;

        overlay.classList.remove("hidden");
        if (loading) loading.classList.add("hidden");

        if (mode === "setup") {
            if (setupForm) setupForm.classList.remove("hidden");
            if (loginForm) loginForm.classList.add("hidden");
            if (title) title.textContent = "Initialize Product Controller (CFO)";
            if (sub) sub.textContent = "First-boot master account setup";
        } else {
            if (setupForm) setupForm.classList.add("hidden");
            if (loginForm) loginForm.classList.remove("hidden");
            if (title) title.textContent = "Enterprise Consolidation Portal";
            if (sub) sub.textContent = "Sign in with your assigned persona credentials";
        }
    }

    function hideAuthGate() {
        const overlay = document.getElementById("auth-gate-overlay");
        if (overlay) overlay.classList.add("hidden");
    }

    function applyAuthPayload(data) {
        rbacState.initialized = Boolean(data.initialized);
        rbacState.authenticated = Boolean(data.authenticated);
        rbacState.csrfToken = data.csrf_token || null;
        rbacState.user = data.user || null;
        rbacState.preview = data.preview || { active: false };
        rbacState.effectivePermissions = data.effective_permissions || {};
        rbacState.allowedCompanies = data.allowed_companies || [];

        if (!rbacState.authenticated) {
            showAuthGate(rbacState.initialized ? "login" : "setup");
            return false;
        }

        hideAuthGate();
        syncProfileAnchorAndPopover();
        syncPreviewBanner();
        syncSettingsTabsVisibility();
        window.applyRBACEnforcement();

        if (!_authResolved) {
            _authResolved = true;
            if (_authResolveFn) _authResolveFn(rbacState);
        }
        return true;
    }

    window.bootstrapAuthSession = async function () {
        try {
            const res = await _origFetch("/api/auth/status", { credentials: "same-origin" });
            const data = await res.json();
            applyAuthPayload(data);
            return data;
        } catch (err) {
            showAuthGate("login");
            return { authenticated: false };
        }
    };

    window.submitMasterSetup = async function (ev) {
        ev.preventDefault();
        const errBox = document.getElementById("auth-setup-error");
        const btn = document.getElementById("btn-auth-setup-submit");
        if (errBox) errBox.classList.add("hidden");
        if (btn) btn.disabled = true;

        try {
            const payload = {
                display_name: (document.getElementById("setup-display-name")?.value || "").trim(),
                username: (document.getElementById("setup-username")?.value || "").trim(),
                email: (document.getElementById("setup-email")?.value || "").trim(),
                password: document.getElementById("setup-password")?.value || "",
            };
            const res = await _origFetch("/api/auth/setup", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (!res.ok) {
                throw new Error(data.detail || "Setup failed");
            }
            applyAuthPayload(data);
        } catch (err) {
            if (errBox) {
                errBox.textContent = err.message || String(err);
                errBox.classList.remove("hidden");
            }
        } finally {
            if (btn) btn.disabled = false;
        }
    };

    window.submitLogin = async function (ev) {
        ev.preventDefault();
        const errBox = document.getElementById("auth-login-error");
        const btn = document.getElementById("btn-auth-login-submit");
        if (errBox) errBox.classList.add("hidden");
        if (btn) btn.disabled = true;

        try {
            const payload = {
                identifier: (document.getElementById("login-identifier")?.value || "").trim(),
                password: document.getElementById("login-password")?.value || "",
            };
            const res = await _origFetch("/api/auth/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (!res.ok) {
                throw new Error(data.detail || "Invalid credentials");
            }
            // Reload cleanly after login so every page state & cache matches the new user
            if (_authResolved) {
                window.location.reload();
                return;
            }
            applyAuthPayload(data);
        } catch (err) {
            if (errBox) {
                errBox.textContent = err.message || String(err);
                errBox.classList.remove("hidden");
            }
        } finally {
            if (btn) btn.disabled = false;
        }
    };

    window.signOutUser = async function () {
        closeProfilePopover();
        try {
            const headers = {};
            if (rbacState.csrfToken) headers["X-CSRF-Token"] = rbacState.csrfToken;
            await _origFetch("/api/auth/logout", { method: "POST", headers });
        } catch (_) { }
        try {
            sessionStorage.removeItem("fs_conso_session_active");
        } catch (_) { }
        window.location.reload();
    };

    window.submitChangeOwnPassword = async function (ev) {
        ev.preventDefault();
        const msgEl = document.getElementById("acct-password-msg");
        const currEl = document.getElementById("acct-curr-password");
        const newEl = document.getElementById("acct-new-password");
        if (msgEl) msgEl.classList.add("hidden");
        try {
            const res = await fetch("/api/auth/change-password", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    current_password: currEl?.value || "",
                    new_password: newEl?.value || "",
                }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "Failed to update password");
            if (currEl) currEl.value = "";
            if (newEl) newEl.value = "";
            if (msgEl) {
                msgEl.className = "text-[11px] text-emerald-700 font-medium";
                msgEl.textContent = "✓ Password updated successfully.";
                msgEl.classList.remove("hidden");
            }
        } catch (err) {
            if (msgEl) {
                msgEl.className = "text-[11px] text-rose-700 font-medium";
                msgEl.textContent = err.message || String(err);
                msgEl.classList.remove("hidden");
            }
        }
    };

    // ------------------------------------------------------------------
    // Claude-Style Bottom-Left Profile Circle, Non-Occluding Popover & Avatars
    // ------------------------------------------------------------------

    function renderAvatarInto(el, u) {
        if (!el) return;
        const init = initialsFromName((u && (u.display_name || u.username)) || "U");
        if (u && u.avatar_url) {
            el.innerHTML = `<img src="${esc(u.avatar_url)}" alt="${esc(u.display_name || u.username || "User")}" class="w-full h-full object-cover rounded-full block">`;
            const img = el.querySelector("img");
            if (img) {
                img.addEventListener("error", () => {
                    el.textContent = init;
                }, { once: true });
            }
        } else {
            el.textContent = init;
        }
    }

    function positionProfilePopover() {
        const menu = document.getElementById("profile-popover-menu");
        const trig = document.getElementById("sidebar-profile-trigger");
        const aside = document.getElementById("sidebar-nav");
        if (!menu || !trig || menu.classList.contains("hidden")) return;

        const rect = trig.getBoundingClientRect();
        const isCollapsed = Boolean(aside && aside.classList.contains("collapsed"));
        const vw = window.innerWidth || 1440;
        const vh = window.innerHeight || 900;

        if (isCollapsed) {
            // Keep the bottom-left circle visible on the left; anchor menu cleanly to its right
            const leftPos = Math.min(rect.right + 10, Math.max(8, vw - 268));
            const bottomPos = Math.max(8, vh - rect.bottom);
            menu.style.left = `${Math.round(leftPos)}px`;
            menu.style.bottom = `${Math.round(bottomPos)}px`;
            menu.style.transformOrigin = "bottom left";
        } else {
            // Keep expanded trigger row visible underneath; anchor menu directly above it
            const leftPos = Math.min(Math.max(8, rect.left), Math.max(8, vw - 268));
            const bottomPos = Math.max(8, vh - rect.top + 8);
            menu.style.left = `${Math.round(leftPos)}px`;
            menu.style.bottom = `${Math.round(bottomPos)}px`;
            menu.style.transformOrigin = "bottom left";
        }
    }

    function syncProfileAnchorAndPopover() {
        const u = rbacState.user;
        if (!u) return;
        const subLabel = rbacState.preview?.active
            ? `Preview: ${rbacState.preview.persona_name}`
            : (u.email || `@${u.username}`);

        renderAvatarInto(document.getElementById("sidebar-profile-avatar"), u);
        renderAvatarInto(document.getElementById("popover-profile-avatar"), u);

        const setEl = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
        setEl("sidebar-profile-name", u.display_name || u.username);
        setEl("sidebar-profile-role", subLabel);
        setEl("popover-profile-name", u.display_name || u.username);
        setEl("popover-profile-email", u.email || `@${u.username}`);

        const personasBtn = document.getElementById("btn-popover-personas-shortcut");
        if (personasBtn) {
            const showPersonas = Boolean(u.is_master_controller && !(rbacState.preview && rbacState.preview.active));
            personasBtn.classList.toggle("hidden", !showPersonas);
        }
    }

    function syncPreviewBanner() {
        const banner = document.getElementById("rbac-preview-banner");
        const lbl = document.getElementById("rbac-preview-banner-label");
        if (!banner) return;
        if (rbacState.preview && rbacState.preview.active) {
            const compName = (rbacState.allowedCompanies[0] && rbacState.allowedCompanies[0].company_name) || rbacState.preview.company_id;
            if (lbl) lbl.textContent = `${compName} — ${rbacState.preview.persona_name}`;
            banner.classList.remove("hidden");
        } else {
            banner.classList.add("hidden");
        }
    }

    window.toggleProfilePopover = async function (ev) {
        if (ev) ev.stopPropagation();
        const menu = document.getElementById("profile-popover-menu");
        const trig = document.getElementById("sidebar-profile-trigger");
        if (!menu) return;
        const willOpen = menu.classList.contains("hidden");
        if (willOpen) {
            menu.classList.remove("hidden");
            if (trig) trig.setAttribute("aria-expanded", "true");
            positionProfilePopover();
        } else {
            closeProfilePopover();
        }
    };

    window.closeProfilePopover = function () {
        const menu = document.getElementById("profile-popover-menu");
        const trig = document.getElementById("sidebar-profile-trigger");
        if (menu) menu.classList.add("hidden");
        if (trig) trig.setAttribute("aria-expanded", "false");
    };

    window.addEventListener("resize", () => positionProfilePopover());
    document.addEventListener("DOMContentLoaded", () => {
        const aside = document.getElementById("sidebar-nav");
        if (aside && typeof MutationObserver === "function") {
            new MutationObserver(() => positionProfilePopover()).observe(aside, {
                attributes: true,
                attributeFilter: ["class"],
            });
        }
    });

    window.exitPersonaPreview = async function () {
        try {
            const res = await fetch("/api/rbac/preview", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ clear: true }),
            });
            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                alert(err.detail || "Unable to exit preview mode.");
                return;
            }
            closeProfilePopover();
            window.location.reload();
        } catch (err) {
            alert("Unable to exit preview mode: " + (err.message || err));
        }
    };

    window.openSettingsConsoleFromPopover = function (initialTab = null) {
        closeProfilePopover();
        if (typeof window.toggleSettingsDrawer === "function") {
            window.toggleSettingsDrawer(true, initialTab);
        }
    };

    // Close popover / modal cleanly on outside click or Escape key
    document.addEventListener("click", (ev) => {
        const menu = document.getElementById("profile-popover-menu");
        const trig = document.getElementById("sidebar-profile-trigger");
        if (menu && !menu.classList.contains("hidden")) {
            if (!menu.contains(ev.target) && (!trig || !trig.contains(ev.target))) {
                closeProfilePopover();
            }
        }
        const modal = document.getElementById("modal-settings-console");
        if (modal && !modal.classList.contains("hidden") && ev.target === modal) {
            window.openSettingsModal(false);
        }
    });

    document.addEventListener("keydown", (ev) => {
        if (ev.key !== "Escape") return;
        const menu = document.getElementById("profile-popover-menu");
        if (menu && !menu.classList.contains("hidden")) {
            closeProfilePopover();
            return;
        }
        const modal = document.getElementById("modal-settings-console");
        if (modal && !modal.classList.contains("hidden")) {
            window.openSettingsModal(false);
        }
    });

    // ------------------------------------------------------------------
    // Tabbed Settings Modal Controller (Replaces Right Settings Drawer)
    // ------------------------------------------------------------------

    function renderAccountSummaryCard() {
        const card = document.getElementById("account-summary-card");
        const u = rbacState.user;
        if (!card || !u) return;
        const bindingsHtml = u.is_master_controller
            ? `<span class="inline-flex items-center px-2.5 py-1 rounded-md bg-blue-50 text-kpmg-blue border border-blue-200 font-semibold text-[11px]">Global Master Controller — Unrestricted Access Across All Companies</span>`
            : (rbacState.allowedCompanies.length
                ? rbacState.allowedCompanies.map((c) => {
                    const bind = (u.assignments || []).find((a) => a.company_id === c.company_id);
                    const isActive = c.company_id === u.active_company_id;
                    return `<span class="inline-flex items-center px-2.5 py-1 rounded-md text-[11px] border ${isActive ? "bg-blue-50 border-kpmg-blue text-kpmg-navy font-semibold" : "bg-white border-slate-200 text-slate-700"}">${esc(c.company_name)}${isActive && u.active_persona_name ? ` · ${esc(u.active_persona_name)}` : ""}</span>`;
                }).join(" ")
                : `<span class="text-slate-500 italic">No company workspaces assigned yet. Contact your Product Controller (CFO).</span>`);

        card.innerHTML = `
            <div class="flex flex-wrap items-center justify-between gap-4">
                <div class="flex items-center space-x-3.5 min-w-0">
                    <div id="account-avatar-preview"
                        class="w-14 h-14 rounded-full overflow-hidden bg-kpmg-navy text-white flex items-center justify-center text-base font-bold ring-2 ring-blue-100 flex-shrink-0"></div>
                    <div class="min-w-0">
                        <div class="text-sm font-bold text-kpmg-navy truncate">${esc(u.display_name || u.username)}</div>
                        <div class="text-[11px] font-mono text-slate-500 truncate">@${esc(u.username)}${u.email ? ` · ${esc(u.email)}` : ""}</div>
                        <div class="flex flex-wrap items-center gap-2 mt-2">
                            <input id="account-avatar-file-input" type="file" accept="image/png,image/jpeg,image/webp"
                                class="hidden" onchange="handleAccountAvatarUpload(this)">
                            <button type="button" onclick="document.getElementById('account-avatar-file-input')?.click()"
                                class="h-7 px-2.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-kpmg-navy text-[11px] font-semibold transition">
                                ${u.avatar_url ? "Change Photo" : "Upload Photo"}
                            </button>
                            ${u.avatar_url ? `
                                <button type="button" onclick="handleAccountAvatarRemove()"
                                    class="h-7 px-2.5 rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 text-[11px] font-medium transition">
                                    Remove
                                </button>
                            ` : ""}
                        </div>
                        <div id="account-avatar-msg" class="hidden text-[11px] mt-1"></div>
                    </div>
                </div>
            </div>
            <div class="pt-3 border-t border-slate-200/80 space-y-1.5">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-500">Company Access Scope</div>
                <div class="flex flex-wrap gap-1.5">${bindingsHtml}</div>
            </div>
        `;
        renderAvatarInto(document.getElementById("account-avatar-preview"), u);
    }

    window.handleAccountAvatarUpload = async function (inputEl) {
        const file = inputEl && inputEl.files && inputEl.files[0];
        if (!file) return;
        const msgEl = document.getElementById("account-avatar-msg");
        if (msgEl) msgEl.classList.add("hidden");
        try {
            const fd = new FormData();
            fd.append("file", file);
            const res = await fetch("/api/auth/avatar", { method: "POST", body: fd });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.detail || "Failed to upload profile photo");
            applyAuthPayload(data);
            renderAccountSummaryCard();
        } catch (err) {
            if (msgEl) {
                msgEl.className = "text-[11px] text-rose-700 font-medium mt-1";
                msgEl.textContent = err.message || String(err);
                msgEl.classList.remove("hidden");
            }
        } finally {
            if (inputEl) inputEl.value = "";
        }
    };

    window.handleAccountAvatarRemove = async function () {
        const msgEl = document.getElementById("account-avatar-msg");
        if (msgEl) msgEl.classList.add("hidden");
        try {
            const res = await fetch("/api/auth/avatar", { method: "DELETE" });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.detail || "Failed to remove profile photo");
            applyAuthPayload(data);
            renderAccountSummaryCard();
        } catch (err) {
            if (msgEl) {
                msgEl.className = "text-[11px] text-rose-700 font-medium mt-1";
                msgEl.textContent = err.message || String(err);
                msgEl.classList.remove("hidden");
            }
        }
    };

    function syncSettingsTabsVisibility() {
        const showGen = window.hasPerm("settings.general");
        const showAi = window.hasPerm("settings.ai_engine");
        const showCop = window.hasPerm("settings.copilot");
        const showRbac = window.isMasterControllerActive();

        const toggleTabBtn = (id, visible) => {
            const el = document.getElementById(id);
            if (el) el.classList.toggle("hidden", !visible);
        };
        toggleTabBtn("tab-btn-settings-general", showGen);
        toggleTabBtn("tab-btn-settings-ai", showAi);
        toggleTabBtn("tab-btn-settings-copilot", showCop);
        toggleTabBtn("tab-btn-settings-personas", showRbac);

        // Ensure active tab is permitted
        const tabAllowed = {
            account: true,
            general: showGen,
            ai: showAi,
            copilot: showCop,
            personas: showRbac,
        };
        if (!tabAllowed[rbacState.activeSettingsTab]) {
            window.switchSettingsTab("account");
        }
    }

    window.switchSettingsTab = async function (tabName) {
        const allowed = {
            account: true,
            general: window.hasPerm("settings.general"),
            ai: window.hasPerm("settings.ai_engine"),
            copilot: window.hasPerm("settings.copilot"),
            personas: window.isMasterControllerActive(),
        };
        const target = allowed[tabName] ? tabName : "account";
        rbacState.activeSettingsTab = target;

        document.querySelectorAll(".settings-rail-tab").forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.settingsTab === target);
        });
        document.querySelectorAll(".settings-tab-pane").forEach((pane) => {
            pane.classList.toggle("hidden", pane.id !== `settings-pane-${target}`);
        });

        if (target === "account") {
            renderAccountSummaryCard();
        } else if (target === "personas" && window.isMasterControllerActive()) {
            await loadRbacStudio();
        }
    };

    window.openSettingsModal = async function (forceOpen = false, initialTab = null) {
        const modal = document.getElementById("modal-settings-console");
        if (!modal) return;
        const isCurrentlyHidden = modal.classList.contains("hidden");
        const willOpen = forceOpen ? true : isCurrentlyHidden;

        if (!willOpen) {
            if (countPendingChanges().dirty && !window.confirm("You have unsaved persona permission changes. Close anyway and discard edits?")) {
                return;
            }
            modal.classList.add("hidden");
            rbacState.activeSettingsTab = "account";
            return;
        }

        if (initialTab) {
            rbacState.activeSettingsTab = initialTab;
        } else if (isCurrentlyHidden) {
            rbacState.activeSettingsTab = "account";
        }
        syncSettingsTabsVisibility();
        modal.classList.remove("hidden");

        // Sync AI Key placeholder & Copilot slot
        const inputKey = document.getElementById("input-api-key");
        if (inputKey && typeof appStatus !== "undefined" && appStatus) {
            if (appStatus.has_active_api_key && appStatus.masked_api_key && appStatus.masked_api_key !== "[NOT CONFIGURED]" && appStatus.masked_api_key !== "[RESTRICTED]") {
                inputKey.placeholder = `Active: ${appStatus.masked_api_key} (saved in .env)`;
            } else {
                inputKey.placeholder = "AIzaSy... (persisted permanently)";
            }
        }
        if (typeof window.__syncCopilotSettingsControls === "function") {
            window.__syncCopilotSettingsControls();
        }

        const requestedTab = initialTab || rbacState.activeSettingsTab || "account";
        await window.switchSettingsTab(requestedTab);
    };

    // ------------------------------------------------------------------
    // CFO Personas & Access Studio (Hierarchical Toggle Tree + Users + Audit)
    // ------------------------------------------------------------------

    window.switchRbacSubtab = async function (subtab) {
        rbacState.studio.subtab = subtab;
        document.querySelectorAll(".rbac-subtab-btn").forEach((btn) => {
            const active = btn.dataset.rbacSubtab === subtab;
            btn.className = active
                ? "rbac-subtab-btn px-3 py-1.5 rounded-md text-[11px] font-semibold bg-white text-kpmg-navy shadow-2xs"
                : "rbac-subtab-btn px-3 py-1.5 rounded-md text-[11px] font-medium text-slate-600 hover:text-kpmg-navy";
        });
        await renderRbacStudioBody();
    };

    async function loadRbacStudio() {
        try {
            const catRes = await fetch("/api/rbac/catalog");
            if (catRes.ok) rbacState.catalog = await catRes.json();
            const compRes = await fetch("/api/companies");
            if (compRes.ok) {
                const cData = await compRes.json();
                rbacState.allowedCompanies = (cData.companies || []).map((c) => ({
                    company_id: c.company_id,
                    company_name: c.company_name,
                    company_code: c.company_code,
                }));
                if (!rbacState.studio.selectedCompanyId && rbacState.allowedCompanies.length) {
                    rbacState.studio.selectedCompanyId = cData.active_company_id || rbacState.allowedCompanies[0].company_id;
                }
            }
            await renderRbacStudioBody();
        } catch (err) {
            const host = document.getElementById("rbac-studio-body");
            if (host) host.innerHTML = `<div class="p-4 rounded-lg bg-rose-50 text-rose-700 text-xs">Unable to load RBAC Studio: ${esc(err.message)}</div>`;
        }
    }

    async function renderRbacStudioBody() {
        const host = document.getElementById("rbac-studio-body");
        if (!host) return;
        const sub = rbacState.studio.subtab;

        if (sub === "master") {
            renderMasterOverview(host);
        } else if (sub === "users") {
            await loadAndRenderUsersTab(host);
        } else if (sub === "audit") {
            await loadAndRenderAuditTab(host);
        } else {
            await loadAndRenderPersonasTab(host);
        }
    }

    function renderMasterOverview(host) {
        const totalKeys = (rbacState.catalog?.all_keys || []).length;
        host.innerHTML = `
            <div class="p-5 rounded-2xl border border-blue-200/80 bg-gradient-to-br from-blue-50/70 to-white space-y-4">
                <div class="flex items-start justify-between gap-4">
                    <div>
                        <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider bg-kpmg-navy text-white">Immutable Super-Admin</span>
                        <h4 class="text-base font-bold text-kpmg-navy mt-2">Product Controller (CFO)</h4>
                        <p class="text-xs text-slate-600 mt-1 max-w-2xl">
                            The Master Controller persona permanently holds unrestricted access across every company workspace, every consolidation step (1..N), all financial statements, AI controls, and persona governance.
                        </p>
                    </div>
                    <div class="text-right flex-shrink-0">
                        <div class="text-2xl font-mono font-bold text-kpmg-blue">${totalKeys + 1}/${totalKeys + 1}</div>
                        <div class="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Controls Active</div>
                    </div>
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-2">
                    <div class="p-3 rounded-xl bg-white border border-slate-200">
                        <div class="font-bold text-kpmg-navy text-xs">All Companies &amp; Entities</div>
                        <p class="text-[11px] text-slate-500 mt-0.5">Create, edit, rename, and delete any company workspace and its master COA/FX.</p>
                    </div>
                    <div class="p-3 rounded-xl bg-white border border-slate-200">
                        <div class="font-bold text-kpmg-navy text-xs">Company-Wise Personas</div>
                        <p class="text-[11px] text-slate-500 mt-0.5">Create unlimited custom personas per company with recursive page/step toggle trees.</p>
                    </div>
                    <div class="p-3 rounded-xl bg-white border border-slate-200">
                        <div class="font-bold text-kpmg-navy text-xs">Live Persona Preview</div>
                        <p class="text-[11px] text-slate-500 mt-0.5">Test any company persona live via the bottom-left avatar menu and exit in one click.</p>
                    </div>
                </div>
            </div>
        `;
    }

    // ------------------------------------------------------------------
    // Hierarchical Permission Tree Engine
    // ------------------------------------------------------------------

    function buildNodeIndex(tree) {
        const map = {};
        const walk = (nodes) => {
            for (const n of nodes || []) {
                map[n.key] = n;
                if (n.children && n.children.length) walk(n.children);
            }
        };
        walk(tree);
        return map;
    }

    function countSubtreeLeafOrChildStates(node, permsMap) {
        if (!node.children || !node.children.length) {
            const on = Boolean(permsMap[node.key]);
            return { total: 1, enabled: on ? 1 : 0 };
        }
        let total = 0;
        let enabled = 0;
        const walk = (children, ancOn) => {
            for (const ch of children) {
                total += 1;
                const chOn = Boolean(ancOn && permsMap[ch.key]);
                if (chOn) enabled += 1;
                if (ch.children && ch.children.length) walk(ch.children, chOn);
            }
        };
        walk(node.children, Boolean(permsMap[node.key]));
        return { total, enabled };
    }

    function computeNodeVisualState(node, permsMap, parentEnabled) {
        const hasChildren = Boolean(node.children && node.children.length);
        const stats = countSubtreeLeafOrChildStates(node, permsMap);
        if (!parentEnabled) return { selfOn: false, ariaChecked: "false", mode: "LOCKED", enabled: 0, total: stats.total };
        const selfOn = Boolean(permsMap[node.key]);
        if (!hasChildren) {
            return { selfOn, ariaChecked: selfOn ? "true" : "false", mode: selfOn ? "ON" : "OFF", enabled: selfOn ? 1 : 0, total: 1 };
        }
        if (!selfOn) {
            return { selfOn: false, ariaChecked: "false", mode: "OFF", enabled: 0, total: stats.total };
        }
        if (stats.enabled === 0) {
            return { selfOn: true, ariaChecked: "true", mode: "EMPTY_PARENT", enabled: 0, total: stats.total };
        }
        if (stats.enabled === stats.total) {
            return { selfOn: true, ariaChecked: "true", mode: "ALL", enabled: stats.enabled, total: stats.total };
        }
        return { selfOn: true, ariaChecked: "true", mode: "PARTIAL", enabled: stats.enabled, total: stats.total };
    }

    function setSubtreeState(node, val, permsMap) {
        permsMap[node.key] = Boolean(val);
        for (const ch of node.children || []) {
            setSubtreeState(ch, Boolean(val), permsMap);
        }
    }

    window.toggleRbacTreeNode = function (key) {
        const tree = rbacState.catalog?.tree || [];
        const nodeMap = buildNodeIndex(tree);
        const node = nodeMap[key];
        if (!node) return;

        // Check if any ancestor is OFF -> locked
        let cur = node;
        while (cur && cur.parent_key) {
            if (!rbacState.studio.draftPermissions[cur.parent_key]) return;
            cur = nodeMap[cur.parent_key];
        }

        const nextVal = !Boolean(rbacState.studio.draftPermissions[key]);
        if (node.children && node.children.length) {
            // Parent toggle cascades ON/OFF across entire subtree
            setSubtreeState(node, nextVal, rbacState.studio.draftPermissions);
            if (nextVal) rbacState.studio.expandedKeys.add(key);
        } else {
            rbacState.studio.draftPermissions[key] = nextVal;
        }
        paintPermissionTreeAndFooter();
    };

    window.setChildrenInsideParent = function (parentKey, enabledVal) {
        const tree = rbacState.catalog?.tree || [];
        const nodeMap = buildNodeIndex(tree);
        const parentNode = nodeMap[parentKey];
        if (!parentNode) return;

        // Ensure parent and its ancestors are ON so the parent remains accessible while clearing/selecting children
        let ancKey = parentNode.parent_key;
        while (ancKey) {
            rbacState.studio.draftPermissions[ancKey] = true;
            ancKey = nodeMap[ancKey]?.parent_key || null;
        }
        rbacState.studio.draftPermissions[parentKey] = true;
        for (const ch of parentNode.children || []) {
            setSubtreeState(ch, Boolean(enabledVal), rbacState.studio.draftPermissions);
        }
        rbacState.studio.expandedKeys.add(parentKey);
        paintPermissionTreeAndFooter();
    };

    window.toggleRbacExpand = function (key) {
        if (rbacState.studio.expandedKeys.has(key)) rbacState.studio.expandedKeys.delete(key);
        else rbacState.studio.expandedKeys.add(key);
        paintPermissionTreeAndFooter();
    };

    window.expandAllRbacNodes = function (expand) {
        if (expand) {
            const walk = (nodes) => {
                for (const n of nodes || []) {
                    if (n.children && n.children.length) {
                        rbacState.studio.expandedKeys.add(n.key);
                        walk(n.children);
                    }
                }
            };
            walk(rbacState.catalog?.tree || []);
        } else {
            rbacState.studio.expandedKeys.clear();
        }
        paintPermissionTreeAndFooter();
    };

    window.onRbacTreeSearch = function (val) {
        rbacState.studio.searchQuery = String(val || "").trim().toLowerCase();
        paintPermissionTreeAndFooter();
    };

    function nodeMatchesQuery(node, q) {
        if (!q) return true;
        if (`${node.label} ${node.description} ${node.key}`.toLowerCase().includes(q)) return true;
        return (node.children || []).some((ch) => nodeMatchesQuery(ch, q));
    }

    function renderTreeNodesHtml(nodes, parentEnabled, depth = 0) {
        const q = rbacState.studio.searchQuery;
        const perms = rbacState.studio.draftPermissions;
        let html = "";

        for (const node of nodes || []) {
            if (!nodeMatchesQuery(node, q)) continue;
            const hasChildren = Boolean(node.children && node.children.length);
            const isExpanded = q ? true : rbacState.studio.expandedKeys.has(node.key);
            const st = computeNodeVisualState(node, perms, parentEnabled);
            const lockedAttr = !parentEnabled ? "disabled" : "";
            const lockClass = !parentEnabled ? "rbac-node-locked" : "";

            let statePill = "";
            if (hasChildren) {
                if (!parentEnabled || st.mode === "OFF") {
                    statePill = `<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-slate-100 text-slate-500">Off (0/${st.total})</span>`;
                } else if (st.mode === "ALL") {
                    statePill = `<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-50 text-emerald-700 border border-emerald-200">All (${st.enabled}/${st.total})</span>`;
                } else if (st.mode === "EMPTY_PARENT") {
                    statePill = `<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-50 text-amber-800 border border-amber-200">Parent Only (0/${st.total})</span>`;
                } else {
                    statePill = `<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-blue-50 text-kpmg-blue border border-blue-200">Partial (${st.enabled}/${st.total})</span>`;
                }
            }

            const quickGroupActions = hasChildren && parentEnabled ? `
                <div class="hidden sm:flex items-center space-x-1.5 mr-1">
                    <button type="button" onclick="setChildrenInsideParent('${esc(node.key)}', true)"
                        class="text-[10px] font-medium text-kpmg-blue hover:underline px-1">Enable all</button>
                    <span class="text-slate-300">|</span>
                    <button type="button" onclick="setChildrenInsideParent('${esc(node.key)}', false)"
                        class="text-[10px] font-medium text-slate-500 hover:text-rose-700 hover:underline px-1"
                        title="Keep this parent enabled while disabling every toggle inside so you can hand-pick specific items">Clear all inside</button>
                </div>
            ` : "";

            html += `
                <div role="treeitem" aria-level="${depth + 1}" ${hasChildren ? `aria-expanded="${String(isExpanded)}"` : ""}
                    class="rbac-node-card rounded-xl border ${depth === 0 ? "border-slate-200 bg-white" : "border-slate-200/80 bg-slate-50/40"} ${lockClass} mb-2">
                    <div class="px-3 py-2.5 flex items-center justify-between gap-2">
                        <div class="flex items-center space-x-2 min-w-0 flex-1">
                            ${hasChildren
                                ? `<button type="button" onclick="toggleRbacExpand('${esc(node.key)}')" aria-label="Expand or collapse ${esc(node.label)}"
                                    class="w-5 h-5 rounded hover:bg-slate-100 text-slate-500 flex items-center justify-center flex-shrink-0 transition">
                                    <svg class="w-3.5 h-3.5 transition-transform ${isExpanded ? "rotate-90" : ""}" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                                    </svg>
                                   </button>`
                                : `<span class="w-5 h-5 flex-shrink-0"></span>`
                            }
                            <div class="min-w-0 flex-1">
                                <div class="flex items-center gap-2 flex-wrap">
                                    <span class="font-semibold ${depth === 0 ? "text-kpmg-navy text-xs" : "text-slate-800 text-[11.5px]"}">${esc(node.label)}</span>
                                    ${statePill}
                                    ${!parentEnabled ? `<span class="text-[10px] text-slate-400 italic">Locked by parent</span>` : ""}
                                </div>
                                ${node.description ? `<p class="text-[10.5px] text-slate-500 truncate mt-0.5">${esc(node.description)}</p>` : ""}
                            </div>
                        </div>
                        <div class="flex items-center space-x-2 flex-shrink-0">
                            ${quickGroupActions}
                            <button type="button" role="switch" aria-checked="${st.selfOn ? "true" : "false"}" aria-label="${esc(node.label)}" ${lockedAttr}
                                onclick="toggleRbacTreeNode('${esc(node.key)}')"
                                class="rbac-switch ${!parentEnabled ? "is-locked" : ""}"
                                title="${!parentEnabled ? "Enable parent toggle first" : esc(node.label)}">
                                <span class="rbac-switch-thumb"></span>
                            </button>
                        </div>
                    </div>
                    ${hasChildren && isExpanded ? `
                        <div role="group" class="rbac-tree-children pb-2.5 pr-3 pt-1">
                            ${renderTreeNodesHtml(node.children, Boolean(parentEnabled && st.selfOn), depth + 1)}
                        </div>
                    ` : ""}
                </div>
            `;
        }
        return html;
    }

    function countPendingChanges() {
        const keys = rbacState.catalog?.all_keys || [];
        let added = 0;
        let removed = 0;
        for (const k of keys) {
            const before = Boolean(rbacState.studio.savedPermissions[k]);
            const after = Boolean(rbacState.studio.draftPermissions[k]);
            if (!before && after) added += 1;
            else if (before && !after) removed += 1;
        }
        return { added, removed, dirty: (added + removed) > 0 };
    }

    function paintPermissionTreeAndFooter() {
        const treeEl = document.getElementById("rbac-tree-container");
        const diffEl = document.getElementById("rbac-pending-diff");
        const saveBtn = document.getElementById("btn-save-persona-perms");
        if (treeEl) {
            treeEl.innerHTML = renderTreeNodesHtml(rbacState.catalog?.tree || [], true, 0) ||
                `<div class="p-6 text-center text-slate-400 text-xs">No permissions match your filter.</div>`;
        }
        const diff = countPendingChanges();
        if (diffEl) {
            diffEl.innerHTML = diff.dirty
                ? `<span class="text-amber-700 font-semibold">Unsaved changes:</span> <span class="font-mono text-emerald-700">+${diff.added}</span> / <span class="font-mono text-rose-700">-${diff.removed}</span>`
                : `<span class="text-slate-400">All changes saved</span>`;
        }
        if (saveBtn) {
            saveBtn.disabled = !diff.dirty;
            saveBtn.classList.toggle("opacity-50", !diff.dirty);
        }
    }

    async function loadAndRenderPersonasTab(host) {
        const comps = rbacState.allowedCompanies || [];
        if (!comps.length) {
            host.innerHTML = `<div class="p-6 rounded-xl border border-dashed border-slate-300 text-center text-slate-500 text-xs">Create a Company Profile first before defining company-specific personas.</div>`;
            return;
        }
        if (!rbacState.studio.selectedCompanyId || !comps.some((c) => c.company_id === rbacState.studio.selectedCompanyId)) {
            rbacState.studio.selectedCompanyId = comps[0].company_id;
        }

        const cid = rbacState.studio.selectedCompanyId;
        const pRes = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas`);
        const pData = await pRes.json().catch(() => ({}));
        if (!pRes.ok) {
            host.innerHTML = `<div class="p-4 rounded-xl bg-rose-50 text-rose-700 text-xs border border-rose-200">${esc(pData.detail || "Unable to load company personas.")}</div>`;
            return;
        }
        rbacState.studio.personas = pData.personas || [];

        let activePersona = rbacState.studio.personas.find((p) => p.persona_id === rbacState.studio.selectedPersonaId) || rbacState.studio.personas[0] || null;
        rbacState.studio.selectedPersonaId = activePersona ? activePersona.persona_id : null;
        rbacState.studio.savedPermissions = activePersona ? { ...(activePersona.permissions || {}) } : {};
        rbacState.studio.draftPermissions = activePersona ? { ...(activePersona.permissions || {}) } : {};

        const presets = rbacState.catalog?.presets || [];

        host.innerHTML = `
            <div class="lg:flex-1 lg:min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4">
                <!-- Left Column: Company Picker & Persona List -->
                <div class="lg:col-span-4 flex flex-col border border-slate-200 rounded-xl bg-slate-50/50 overflow-hidden max-h-[290px] lg:max-h-none">
                    <div class="p-3 border-b border-slate-200 bg-white space-y-2.5">
                        <div>
                            <label class="block text-[10px] font-bold uppercase tracking-wider text-slate-500 mb-1">Target Company</label>
                            <select id="rbac-company-select" onchange="onRbacStudioCompanyChange(this.value)"
                                class="w-full h-8 px-2.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-kpmg-navy focus:outline-none focus:border-kpmg-blue">
                                ${comps.map((c) => `<option value="${esc(c.company_id)}" ${c.company_id === cid ? "selected" : ""}>${esc(c.company_name)} (${esc(c.company_code)})</option>`).join("")}
                            </select>
                        </div>
                        <div class="flex items-center justify-between pt-1">
                            <span class="text-[11px] font-bold text-slate-700">Personas (${rbacState.studio.personas.length})</span>
                            <button type="button" onclick="openInlineNewPersonaBox()"
                                class="h-7 px-2.5 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-[11px] font-semibold transition">+ New Persona</button>
                        </div>
                        <div id="rbac-new-persona-box" class="hidden p-2.5 rounded-lg bg-blue-50/70 border border-blue-200 space-y-2">
                            <input id="rbac-new-persona-name" type="text" placeholder="Persona Name (e.g. Statutory Auditor)"
                                class="w-full h-8 px-2.5 rounded border border-slate-300 bg-white text-xs focus:outline-none focus:border-kpmg-blue">
                            <select id="rbac-new-persona-preset"
                                class="w-full h-8 px-2 rounded border border-slate-300 bg-white text-[11px] text-slate-700">
                                ${presets.map((pr) => `<option value="${esc(pr.id)}">${esc(pr.name)}</option>`).join("")}
                            </select>
                            <div class="flex items-center justify-end space-x-1.5">
                                <button type="button" onclick="document.getElementById('rbac-new-persona-box').classList.add('hidden')"
                                    class="h-7 px-2.5 rounded border border-slate-300 bg-white text-slate-600 text-[11px]">Cancel</button>
                                <button type="button" onclick="createCompanyPersonaAction()"
                                    class="h-7 px-3 rounded bg-kpmg-blue text-white text-[11px] font-semibold">Create</button>
                            </div>
                        </div>
                    </div>

                    <div class="flex-1 overflow-y-auto p-2 space-y-1.5">
                        ${rbacState.studio.personas.length ? rbacState.studio.personas.map((p) => {
                            const isSel = p.persona_id === rbacState.studio.selectedPersonaId;
                            const onCount = Object.values(p.permissions || {}).filter(Boolean).length;
                            return `
                                <div onclick="selectRbacPersona('${esc(p.persona_id)}')"
                                    class="p-2.5 rounded-lg border cursor-pointer transition ${isSel ? "bg-white border-kpmg-blue shadow-2xs ring-1 ring-blue-100" : "bg-white/70 border-slate-200 hover:bg-white"}">
                                    <div class="flex items-center justify-between gap-2">
                                        <span class="font-semibold text-xs ${isSel ? "text-kpmg-navy" : "text-slate-800"} truncate">${esc(p.name)}</span>
                                        <span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">${onCount} on</span>
                                    </div>
                                    ${p.description ? `<p class="text-[10.5px] text-slate-500 truncate mt-0.5">${esc(p.description)}</p>` : ""}
                                </div>
                            `;
                        }).join("") : `<div class="p-4 text-center text-[11px] text-slate-500">No personas defined for this company yet. Click <strong>+ New Persona</strong> to create one.</div>`}
                    </div>
                </div>

                <!-- Right Column: Selected Persona Permission Tree -->
                <div class="lg:col-span-8 flex flex-col border border-slate-200 rounded-xl bg-white overflow-hidden min-h-[340px] lg:min-h-0">
                    ${activePersona ? `
                        <div class="p-3 border-b border-slate-200 bg-slate-50/70 space-y-2.5">
                            <div class="flex flex-wrap items-center justify-between gap-2">
                                <div class="min-w-0">
                                    <div class="flex items-center space-x-2">
                                        <h4 class="font-bold text-sm text-kpmg-navy truncate">${esc(activePersona.name)}</h4>
                                        <button type="button" onclick="renameActivePersonaPrompt()" class="text-[11px] text-kpmg-blue hover:underline">Rename</button>
                                    </div>
                                    <div class="text-[10.5px] font-mono text-slate-400">ID: ${esc(activePersona.persona_id)}</div>
                                </div>
                                <div class="flex flex-wrap items-center gap-1.5">
                                    <button type="button" onclick="previewActivePersonaLive()"
                                        class="h-7 px-2.5 rounded-lg border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-900 text-[11px] font-semibold transition">Preview Live</button>
                                    <button type="button" onclick="cloneActivePersonaPrompt()"
                                        class="h-7 px-2.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-[11px] font-medium transition">Clone</button>
                                    <button type="button" onclick="deleteActivePersonaAction()"
                                        class="h-7 px-2.5 rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 text-[11px] font-medium transition">Delete</button>
                                </div>
                            </div>
                            <div class="flex flex-wrap items-center justify-between gap-2">
                                <input id="rbac-tree-search-input" type="text" value="${esc(rbacState.studio.searchQuery)}"
                                    oninput="onRbacTreeSearch(this.value)" placeholder="Search pages, steps, or facilities..."
                                    class="flex-1 min-w-[180px] h-8 px-3 rounded-lg border border-slate-300 bg-white text-xs focus:outline-none focus:border-kpmg-blue">
                                <div class="flex items-center space-x-1.5">
                                    <button type="button" onclick="expandAllRbacNodes(true)" class="h-8 px-2.5 rounded-lg border border-slate-200 bg-white text-[11px] text-slate-600 hover:bg-slate-50">Expand All</button>
                                    <button type="button" onclick="expandAllRbacNodes(false)" class="h-8 px-2.5 rounded-lg border border-slate-200 bg-white text-[11px] text-slate-600 hover:bg-slate-50">Collapse All</button>
                                </div>
                            </div>
                        </div>

                        <div id="rbac-tree-container" role="tree" aria-label="Persona Permissions Tree" aria-multiselectable="true"
                            class="flex-1 min-h-0 overflow-y-auto p-3.5 bg-slate-50/30"></div>

                        <div class="px-4 py-2.5 border-t border-slate-200 bg-white flex items-center justify-between gap-3">
                            <div id="rbac-pending-diff" class="text-[11px]"></div>
                            <div class="flex items-center space-x-2">
                                <button type="button" onclick="discardPersonaPermissionDraft()"
                                    class="h-8 px-3 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium">Reset</button>
                                <button id="btn-save-persona-perms" type="button" onclick="saveActivePersonaPermissions()"
                                    class="h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition">Save Permissions</button>
                            </div>
                        </div>
                    ` : `
                        <div class="flex-1 flex items-center justify-center p-8 text-center text-slate-500 text-xs">
                            Select or create a persona on the left to configure its page-wise and step-wise toggles.
                        </div>
                    `}
                </div>
            </div>
        `;

        if (activePersona) {
            paintPermissionTreeAndFooter();
        }
    }

    window.onRbacStudioCompanyChange = async function (cid) {
        if (countPendingChanges().dirty && !window.confirm("Discard unsaved permission changes for this persona?")) {
            const sel = document.getElementById("rbac-company-select");
            if (sel) sel.value = rbacState.studio.selectedCompanyId || "";
            return;
        }
        rbacState.studio.selectedCompanyId = cid;
        rbacState.studio.selectedPersonaId = null;
        await renderRbacStudioBody();
    };

    window.selectRbacPersona = function (pid) {
        if (pid === rbacState.studio.selectedPersonaId) return;
        if (countPendingChanges().dirty && !window.confirm("Discard unsaved permission changes before switching persona?")) {
            return;
        }
        rbacState.studio.selectedPersonaId = pid;
        renderRbacStudioBody();
    };

    window.openInlineNewPersonaBox = function () {
        const box = document.getElementById("rbac-new-persona-box");
        if (box) {
            box.classList.remove("hidden");
            const inp = document.getElementById("rbac-new-persona-name");
            if (inp) inp.focus();
        }
    };

    window.createCompanyPersonaAction = async function () {
        const cid = rbacState.studio.selectedCompanyId;
        const name = (document.getElementById("rbac-new-persona-name")?.value || "").trim();
        const presetId = document.getElementById("rbac-new-persona-preset")?.value || "blank";
        if (!name) return;
        const res = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, preset_id: presetId }),
        });
        const data = await res.json();
        if (!res.ok) {
            alert(data.detail || "Failed to create persona");
            return;
        }
        rbacState.studio.selectedPersonaId = data.persona.persona_id;
        await renderRbacStudioBody();
    };

    window.saveActivePersonaPermissions = async function () {
        const cid = rbacState.studio.selectedCompanyId;
        const pid = rbacState.studio.selectedPersonaId;
        if (!cid || !pid) return;
        const res = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas/${encodeURIComponent(pid)}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ permissions: rbacState.studio.draftPermissions }),
        });
        const data = await res.json();
        if (!res.ok) {
            alert(data.detail || "Failed to save permissions");
            return;
        }
        await renderRbacStudioBody();
    };

    window.discardPersonaPermissionDraft = function () {
        rbacState.studio.draftPermissions = { ...rbacState.studio.savedPermissions };
        paintPermissionTreeAndFooter();
    };

    window.renameActivePersonaPrompt = async function () {
        const cid = rbacState.studio.selectedCompanyId;
        const pid = rbacState.studio.selectedPersonaId;
        const cur = rbacState.studio.personas.find((p) => p.persona_id === pid);
        if (!cur) return;
        const nextName = window.prompt("Enter new persona name:", cur.name);
        if (!nextName || !nextName.trim()) return;
        const res = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas/${encodeURIComponent(pid)}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: nextName.trim() }),
        });
        const data = await res.json();
        if (!res.ok) {
            alert(data.detail || "Failed to rename persona");
            return;
        }
        await renderRbacStudioBody();
    };

    window.cloneActivePersonaPrompt = async function () {
        const cid = rbacState.studio.selectedCompanyId;
        const pid = rbacState.studio.selectedPersonaId;
        const cur = rbacState.studio.personas.find((p) => p.persona_id === pid);
        if (!cur) return;
        const nextName = window.prompt("Clone persona name:", `${cur.name} (Copy)`);
        if (!nextName || !nextName.trim()) return;
        const res = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas/${encodeURIComponent(pid)}/clone`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target_company_id: cid, new_name: nextName.trim() }),
        });
        const data = await res.json();
        if (!res.ok) {
            alert(data.detail || "Failed to clone persona");
            return;
        }
        rbacState.studio.selectedPersonaId = data.persona.persona_id;
        await renderRbacStudioBody();
    };

    window.deleteActivePersonaAction = async function () {
        const cid = rbacState.studio.selectedCompanyId;
        const pid = rbacState.studio.selectedPersonaId;
        const cur = rbacState.studio.personas.find((p) => p.persona_id === pid);
        if (!cur) return;
        if (!window.confirm(`Delete persona "${cur.name}"?`)) return;
        let res = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas/${encodeURIComponent(pid)}`, { method: "DELETE" });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            if (String(err.detail || "").includes("assigned")) {
                if (!window.confirm(`${err.detail}\n\nProceed and detach this persona from assigned users?`)) return;
                res = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas/${encodeURIComponent(pid)}?force=true`, { method: "DELETE" });
                if (!res.ok) {
                    const err2 = await res.json().catch(() => ({}));
                    alert(err2.detail || "Failed to delete persona");
                    return;
                }
            } else {
                alert(err.detail || "Failed to delete persona");
                return;
            }
        }
        rbacState.studio.selectedPersonaId = null;
        await renderRbacStudioBody();
    };

    window.previewActivePersonaLive = async function () {
        const cid = rbacState.studio.selectedCompanyId;
        const pid = rbacState.studio.selectedPersonaId;
        if (!cid || !pid) return;
        if (countPendingChanges().dirty && !window.confirm("You have unsaved permission edits. Preview currently saved permissions anyway?")) {
            return;
        }
        try {
            const res = await fetch("/api/rbac/preview", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ company_id: cid, persona_id: pid }),
            });
            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                alert(err.detail || "Failed to start persona preview");
                return;
            }
            window.location.reload();
        } catch (err) {
            alert("Failed to start persona preview: " + (err.message || err));
        }
    };

    // ------------------------------------------------------------------
    // Users & Assignments Tab
    // ------------------------------------------------------------------

    async function ensurePersonasLoadedForCompany(cid) {
        if (!cid) return [];
        const pMap = rbacState.studio._personasByComp || {};
        if (pMap[cid]) return pMap[cid];
        try {
            const r = await fetch(`/api/rbac/companies/${encodeURIComponent(cid)}/personas`);
            const d = await r.json().catch(() => ({}));
            pMap[cid] = r.ok ? (d.personas || []) : [];
        } catch (_) {
            pMap[cid] = [];
        }
        rbacState.studio._personasByComp = pMap;
        return pMap[cid];
    }

    async function loadAndRenderUsersTab(host) {
        const res = await fetch("/api/rbac/users");
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            host.innerHTML = `<div class="p-4 rounded-xl bg-rose-50 text-rose-700 text-xs border border-rose-200">${esc(data.detail || "Unable to load users.")}</div>`;
            return;
        }
        rbacState.studio.users = data.users || [];

        host.innerHTML = `
            <div class="space-y-4">
                <div class="flex items-center justify-between">
                    <div>
                        <h4 class="font-bold text-xs text-kpmg-navy">User Logins &amp; Company Persona Assignments</h4>
                        <p class="text-[11px] text-slate-500">Create credentials and bind each user to either Product Controller (CFO) or specific (Company, Persona) pairs.</p>
                    </div>
                    <button type="button" onclick="openUserEditorForm(null)"
                        class="h-8 px-3 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold transition">+ New User</button>
                </div>

                <div id="rbac-user-editor-card" class="hidden p-4 rounded-xl border border-blue-200 bg-blue-50/40 space-y-3"></div>

                <div class="border border-slate-200 rounded-xl overflow-hidden">
                    <table class="w-full text-left border-collapse text-xs">
                        <thead>
                            <tr class="bg-slate-50 border-b border-slate-200 text-[10px] font-bold uppercase tracking-wider text-slate-500">
                                <th class="px-3 py-2.5">User</th>
                                <th class="px-3 py-2.5">Role / Company Personas</th>
                                <th class="px-3 py-2.5">Status</th>
                                <th class="px-3 py-2.5 text-right">Actions</th>
                            </tr>
                        </thead>
                        <tbody class="divide-y divide-slate-100">
                            ${rbacState.studio.users.map((u) => {
                                const isSelf = rbacState.user && rbacState.user.user_id === u.user_id;
                                const roleHtml = u.is_master_controller
                                    ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-kpmg-navy text-white">Product Controller (CFO)</span>`
                                    : ((u.assignments && u.assignments.length)
                                        ? u.assignments.map((a) => `<span class="inline-flex items-center px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-[10.5px] mr-1 mb-1 border border-slate-200"><strong>${esc(a.company_name)}</strong>: ${esc(a.persona_name)}</span>`).join("")
                                        : `<span class="text-slate-400 italic text-[11px]">No company bindings</span>`);
                                return `
                                    <tr class="hover:bg-slate-50/60">
                                        <td class="px-3 py-2.5">
                                            <div class="font-semibold text-kpmg-navy">${esc(u.display_name)}${isSelf ? ` <span class="text-[10px] text-kpmg-blue">(You)</span>` : ""}</div>
                                            <div class="text-[11px] font-mono text-slate-500">@${esc(u.username)}${u.email ? ` · ${esc(u.email)}` : ""}</div>
                                        </td>
                                        <td class="px-3 py-2.5">${roleHtml}</td>
                                        <td class="px-3 py-2.5">
                                            <span class="text-[11px] font-semibold ${u.is_active ? "text-emerald-700" : "text-slate-400"}">${u.is_active ? "Active" : "Disabled"}</span>
                                        </td>
                                        <td class="px-3 py-2.5 text-right whitespace-nowrap space-x-1.5">
                                            <button type="button" onclick="openUserEditorForm('${esc(u.user_id)}')" class="text-[11px] font-semibold text-kpmg-blue hover:underline">Edit</button>
                                            ${!isSelf ? `<button type="button" onclick="deleteRbacUserAction('${esc(u.user_id)}', '${esc(u.username)}')" class="text-[11px] font-semibold text-rose-600 hover:underline">Delete</button>` : ""}
                                        </td>
                                    </tr>
                                `;
                            }).join("")}
                        </tbody>
                    </table>
                </div>
            </div>
        `;
    }

    window.openUserEditorForm = async function (userId) {
        const card = document.getElementById("rbac-user-editor-card");
        if (!card) return;
        const existing = userId ? rbacState.studio.users.find((u) => u.user_id === userId) : null;
        rbacState.studio.editingUserId = userId;
        rbacState.studio.editingUserBindings = existing
            ? (existing.assignments || []).map((a) => ({ company_id: a.company_id, persona_id: a.persona_id }))
            : [];

        // Lazy-load personas only for already-bound companies (plus default studio company) so 50+ companies remain fast
        const comps = rbacState.allowedCompanies || [];
        rbacState.studio._personasByComp = {};
        const cidsToLoad = new Set(rbacState.studio.editingUserBindings.map((b) => b.company_id).filter(Boolean));
        if (!cidsToLoad.size && comps.length) cidsToLoad.add(rbacState.studio.selectedCompanyId || comps[0].company_id);
        await Promise.all([...cidsToLoad].map((cid) => ensurePersonasLoadedForCompany(cid)));

        card.classList.remove("hidden");
        card.innerHTML = `
            <div class="flex items-center justify-between">
                <h5 class="font-bold text-xs text-kpmg-navy">${existing ? `Edit User: @${esc(existing.username)}` : "Create New User Account"}</h5>
                <button type="button" onclick="document.getElementById('rbac-user-editor-card').classList.add('hidden')" class="text-slate-400 hover:text-slate-700 font-bold">&times;</button>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                    <label class="block text-[11px] font-semibold text-slate-700 mb-1">Display Name *</label>
                    <input id="usr-ed-display" type="text" value="${esc(existing?.display_name || "")}" placeholder="e.g. Jane Doe"
                        class="w-full h-8 px-2.5 rounded-lg border border-slate-300 bg-white text-xs">
                </div>
                <div>
                    <label class="block text-[11px] font-semibold text-slate-700 mb-1">Username *</label>
                    <input id="usr-ed-username" type="text" value="${esc(existing?.username || "")}" ${existing ? "disabled" : ""} placeholder="e.g. jane.auditor"
                        class="w-full h-8 px-2.5 rounded-lg border border-slate-300 ${existing ? "bg-slate-100 text-slate-500" : "bg-white"} font-mono text-xs">
                </div>
                <div>
                    <label class="block text-[11px] font-semibold text-slate-700 mb-1">Email</label>
                    <input id="usr-ed-email" type="email" value="${esc(existing?.email || "")}" placeholder="jane@company.com"
                        class="w-full h-8 px-2.5 rounded-lg border border-slate-300 bg-white text-xs">
                </div>
                <div>
                    <label class="block text-[11px] font-semibold text-slate-700 mb-1">${existing ? "Reset Password (optional)" : "Initial Password * (min 6 chars)"}</label>
                    <input id="usr-ed-password" type="password" placeholder="${existing ? "Leave blank to keep existing" : "Min 6 characters"}"
                        class="w-full h-8 px-2.5 rounded-lg border border-slate-300 bg-white text-xs">
                </div>
            </div>
            <div class="flex flex-wrap items-center gap-4 pt-1">
                <label class="inline-flex items-center space-x-2 cursor-pointer">
                    <input id="usr-ed-master" type="checkbox" ${existing?.is_master_controller ? "checked" : ""} onchange="toggleUserEditorMaster()"
                        class="accent-kpmg-blue">
                    <span class="font-semibold text-xs text-kpmg-navy">Grant Global Product Controller (CFO) Access</span>
                </label>
                ${existing ? `
                    <label class="inline-flex items-center space-x-2 cursor-pointer">
                        <input id="usr-ed-active" type="checkbox" ${existing.is_active ? "checked" : ""} class="accent-kpmg-blue">
                        <span class="text-xs text-slate-700">Account Active</span>
                    </label>
                ` : ""}
            </div>

            <div id="usr-ed-bindings-wrap" class="${existing?.is_master_controller ? "hidden" : ""} space-y-2 pt-2 border-t border-blue-200/70">
                <div class="flex items-center justify-between">
                    <span class="text-[11px] font-bold text-slate-700">Company &amp; Persona Bindings</span>
                    <button type="button" onclick="addUserBindingRow()" class="text-[11px] font-semibold text-kpmg-blue hover:underline">+ Add Company Binding</button>
                </div>
                <div id="usr-ed-bindings-list" class="space-y-2"></div>
            </div>

            <div id="usr-ed-error" class="hidden text-[11px] text-rose-700 font-medium"></div>
            <div class="flex justify-end space-x-2">
                <button type="button" onclick="document.getElementById('rbac-user-editor-card').classList.add('hidden')"
                    class="h-8 px-3 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs">Cancel</button>
                <button type="button" onclick="saveUserEditorForm()"
                    class="h-8 px-4 rounded-lg bg-kpmg-blue hover:bg-kpmg-navy text-white text-xs font-semibold">${existing ? "Save User" : "Create User"}</button>
            </div>
        `;
        renderUserBindingRows();
    };

    window.toggleUserEditorMaster = function () {
        const isMaster = Boolean(document.getElementById("usr-ed-master")?.checked);
        const wrap = document.getElementById("usr-ed-bindings-wrap");
        if (wrap) wrap.classList.toggle("hidden", isMaster);
    };

    function renderUserBindingRows() {
        const listEl = document.getElementById("usr-ed-bindings-list");
        if (!listEl) return;
        const comps = rbacState.allowedCompanies || [];
        const pMap = rbacState.studio._personasByComp || {};
        const rows = rbacState.studio.editingUserBindings || [];

        if (!rows.length) {
            listEl.innerHTML = `<div class="text-[11px] text-slate-500 italic">No company bindings yet. Click "+ Add Company Binding" to assign this user to a company persona.</div>`;
            return;
        }

        listEl.innerHTML = rows.map((row, idx) => {
            const pList = pMap[row.company_id] || [];
            return `
                <div class="flex flex-wrap sm:flex-nowrap items-center gap-2">
                    <select onchange="updateUserBindingCompany(${idx}, this.value)"
                        class="flex-1 h-8 px-2 rounded border border-slate-300 bg-white text-xs">
                        ${comps.map((c) => `<option value="${esc(c.company_id)}" ${c.company_id === row.company_id ? "selected" : ""}>${esc(c.company_name)}</option>`).join("")}
                    </select>
                    <select onchange="updateUserBindingPersona(${idx}, this.value)"
                        class="flex-1 h-8 px-2 rounded border border-slate-300 bg-white text-xs">
                        ${pList.length
                            ? pList.map((p) => `<option value="${esc(p.persona_id)}" ${p.persona_id === row.persona_id ? "selected" : ""}>${esc(p.name)}</option>`).join("")
                            : `<option value="">No personas in company</option>`
                        }
                    </select>
                    <button type="button" onclick="removeUserBindingRow(${idx})" class="h-8 px-2 rounded text-rose-600 hover:bg-rose-50 text-xs font-bold">&times;</button>
                </div>
            `;
        }).join("");
    }

    window.addUserBindingRow = async function () {
        const comps = rbacState.allowedCompanies || [];
        const used = new Set((rbacState.studio.editingUserBindings || []).map((b) => b.company_id));
        const nextComp = comps.find((c) => !used.has(c.company_id)) || comps[0];
        if (!nextComp) return;
        const pList = await ensurePersonasLoadedForCompany(nextComp.company_id);
        rbacState.studio.editingUserBindings.push({
            company_id: nextComp.company_id,
            persona_id: pList[0] ? pList[0].persona_id : "",
        });
        renderUserBindingRows();
    };

    window.updateUserBindingCompany = async function (idx, cid) {
        const pList = await ensurePersonasLoadedForCompany(cid);
        rbacState.studio.editingUserBindings[idx] = {
            company_id: cid,
            persona_id: pList[0] ? pList[0].persona_id : "",
        };
        renderUserBindingRows();
    };

    window.updateUserBindingPersona = function (idx, pid) {
        if (rbacState.studio.editingUserBindings[idx]) {
            rbacState.studio.editingUserBindings[idx].persona_id = pid;
        }
    };

    window.removeUserBindingRow = function (idx) {
        rbacState.studio.editingUserBindings.splice(idx, 1);
        renderUserBindingRows();
    };

    window.saveUserEditorForm = async function () {
        const errEl = document.getElementById("usr-ed-error");
        if (errEl) errEl.classList.add("hidden");
        const uid = rbacState.studio.editingUserId;
        const isMaster = Boolean(document.getElementById("usr-ed-master")?.checked);
        const password = document.getElementById("usr-ed-password")?.value || "";
        const payload = {
            display_name: (document.getElementById("usr-ed-display")?.value || "").trim(),
            email: (document.getElementById("usr-ed-email")?.value || "").trim(),
            is_master_controller: isMaster,
            assignments: isMaster ? [] : (rbacState.studio.editingUserBindings || []).filter((b) => b.company_id && b.persona_id),
        };
        if (!uid) {
            payload.username = (document.getElementById("usr-ed-username")?.value || "").trim();
            payload.password = password;
        } else {
            if (password) payload.password = password;
            const actEl = document.getElementById("usr-ed-active");
            if (actEl) payload.is_active = Boolean(actEl.checked);
        }

        try {
            const url = uid ? `/api/rbac/users/${encodeURIComponent(uid)}` : "/api/rbac/users";
            const res = await fetch(url, {
                method: uid ? "PUT" : "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "Failed to save user");
            await renderRbacStudioBody();
        } catch (err) {
            if (errEl) {
                errEl.textContent = err.message || String(err);
                errEl.classList.remove("hidden");
            }
        }
    };

    window.deleteRbacUserAction = async function (uid, uname) {
        if (!window.confirm(`Delete user "@${uname}"?`)) return;
        const res = await fetch(`/api/rbac/users/${encodeURIComponent(uid)}`, { method: "DELETE" });
        const data = await res.json();
        if (!res.ok) {
            alert(data.detail || "Failed to delete user");
            return;
        }
        await renderRbacStudioBody();
    };

    // ------------------------------------------------------------------
    // RBAC Audit Log Tab
    // ------------------------------------------------------------------

    async function loadAndRenderAuditTab(host) {
        const filter = rbacState.studio.auditFilter || "";
        const url = `/api/rbac/audit-log${filter ? `?action=${encodeURIComponent(filter)}` : ""}`;
        const res = await fetch(url);
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            host.innerHTML = `<div class="p-4 rounded-xl bg-rose-50 text-rose-700 text-xs border border-rose-200">${esc(data.detail || "Unable to load RBAC audit log.")}</div>`;
            return;
        }
        rbacState.studio.auditEvents = data.events || [];

        host.innerHTML = `
            <div class="space-y-3">
                <div class="flex items-center justify-between gap-2">
                    <div class="text-xs font-bold text-kpmg-navy">RBAC Governance &amp; Security Audit Log</div>
                    <select onchange="onRbacAuditFilterChange(this.value)" class="h-8 px-2.5 rounded-lg border border-slate-300 bg-white text-xs">
                        <option value="" ${filter === "" ? "selected" : ""}>All Events</option>
                        <option value="ACCESS_DENIED" ${filter === "ACCESS_DENIED" ? "selected" : ""}>Access Denied (403)</option>
                        <option value="CREATE_PERSONA" ${filter === "CREATE_PERSONA" ? "selected" : ""}>Create Persona</option>
                        <option value="UPDATE_PERSONA" ${filter === "UPDATE_PERSONA" ? "selected" : ""}>Update Persona</option>
                        <option value="DELETE_PERSONA" ${filter === "DELETE_PERSONA" ? "selected" : ""}>Delete Persona</option>
                        <option value="CREATE_USER" ${filter === "CREATE_USER" ? "selected" : ""}>Create User</option>
                        <option value="PREVIEW_START" ${filter === "PREVIEW_START" ? "selected" : ""}>Preview Mode</option>
                    </select>
                </div>
                <div class="border border-slate-200 rounded-xl overflow-hidden max-h-[420px] overflow-y-auto">
                    <table class="w-full text-left border-collapse text-[11px]">
                        <thead class="sticky top-0 bg-slate-50 border-b border-slate-200 text-[10px] uppercase text-slate-500">
                            <tr>
                                <th class="px-3 py-2">Timestamp</th>
                                <th class="px-3 py-2">Actor</th>
                                <th class="px-3 py-2">Action</th>
                                <th class="px-3 py-2">Target</th>
                                <th class="px-3 py-2">Details</th>
                            </tr>
                        </thead>
                        <tbody class="divide-y divide-slate-100">
                            ${rbacState.studio.auditEvents.length ? rbacState.studio.auditEvents.map((ev) => `
                                <tr>
                                    <td class="px-3 py-2 font-mono text-slate-500 whitespace-nowrap">${esc(ev.timestamp)}</td>
                                    <td class="px-3 py-2 font-mono text-slate-700">${esc(ev.actor_username)}</td>
                                    <td class="px-3 py-2 font-mono font-semibold ${ev.action === "ACCESS_DENIED" ? "text-rose-700" : "text-kpmg-blue"}">${esc(ev.action)}</td>
                                    <td class="px-3 py-2 font-mono text-slate-600">${esc(ev.target)}</td>
                                    <td class="px-3 py-2 text-slate-600">${esc(ev.details)}</td>
                                </tr>
                            `).join("") : `<tr><td colspan="5" class="px-3 py-6 text-center text-slate-400">No RBAC events recorded yet.</td></tr>`}
                        </tbody>
                    </table>
                </div>
            </div>
        `;
    }

    window.onRbacAuditFilterChange = async function (val) {
        rbacState.studio.auditFilter = val || "";
        await renderRbacStudioBody();
    };

    // ------------------------------------------------------------------
    // UI Enforcement Hook (Pages, Stepper, Copilot, Settings Dot)
    // ------------------------------------------------------------------

    window.getFirstPermittedNavSection = function () {
        const order = [
            ["DASHBOARDS", "dashboards.view"],
            ["COMPANIES", "companies.view"],
            ["PIPELINE", "pipeline.view"],
            ["AUDIT", "audit.view"],
            ["MULTI_PERIOD", "multi_period.view"],
        ];
        for (const [sec, key] of order) {
            if (window.hasPerm(key)) return sec;
        }
        return null;
    };

    window.applyRBACEnforcement = function () {
        if (!rbacState.authenticated) return;

        // 1. Sidebar Nav Items
        const navChecks = [
            ["nav-item-dashboards", "dashboards.view"],
            ["nav-item-companies", "companies.view"],
            ["nav-item-pipeline", "pipeline.view"],
            ["nav-item-audit", "audit.view"],
            ["nav-item-multi-period", "multi_period.view"],
        ];
        for (const [elId, permKey] of navChecks) {
            const el = document.getElementById(elId);
            if (el) el.classList.toggle("hidden", !window.hasPerm(permKey));
        }

        // 2. Top-Right Gemini Dot stays strictly passive API status indicator
        const keyPill = document.getElementById("key-pill");
        if (keyPill) {
            keyPill.style.pointerEvents = "";
            keyPill.style.opacity = "";
        }

        // 3. Ambient AI Copilot Host
        const copilotHost = document.getElementById("copilot-host");
        if (copilotHost) {
            copilotHost.classList.toggle("hidden", !window.hasPerm("settings.copilot"));
        }

        // 4. Company Profile Create Button
        const btnCreateComp = document.getElementById("btn-create-profile");
        if (btnCreateComp) {
            btnCreateComp.classList.toggle("hidden", !window.hasPerm("companies.create"));
        }

        // 5. Pipeline Stepper Locks
        const totalSteps = (typeof getTotalPipelineSteps === "function") ? getTotalPipelineSteps() : 7;
        for (let s = 1; s <= totalSteps; s++) {
            const btn = document.getElementById(`step-btn-${s}`);
            if (!btn) continue;
            if (btn.dataset.rbacOrigTitle === undefined) {
                btn.dataset.rbacOrigTitle = btn.title || "";
            }
            const permitted = window.hasPerm(`pipeline.step_${s}`);
            btn.classList.toggle("rbac-restricted", !permitted);
            btn.dataset.rbacLocked = permitted ? "false" : "true";
            btn.title = permitted ? btn.dataset.rbacOrigTitle : `Step ${s} is restricted by your active persona`;
        }
    };
})();
