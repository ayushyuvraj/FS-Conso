# Enterprise Frontend Design & Engineering Rules

This repository incorporates five core design and interaction skills installed in `.agent/skills/` (and `.agents/skills/`). All frontend, UI/UX, styling, and animation development must strictly adhere to their principles:

## 1. Emil Kowalski (`.agent/skills/emil-kowalski/SKILL.md`)
- **Animation Physics**: Use natural spring physics and custom easings (`cubic-bezier(0.16, 1, 0.3, 1)` or Apple-tier fluid spring curves). Never use generic `ease` or linear timers for interactive surfaces.
- **Micro-Interactions**: Active click scaling (`scale(0.97)` / `scale(0.98)`), tactile spring responses on buttons and toggles.
- **Frequency Rule**: Never animate frequent keyboard actions (e.g., `Ctrl+B`, command palette). Animate state changes, toasts, modals, and spatial transitions with clear directional intent.

## 2. Impeccable (`.agent/skills/impeccable/SKILL.md`)
- **Visual Hierarchy & Craft**: Out-of-distribution design craft. No cookie-cutter templates or timid designs.
- **Luxury Color Harmony**:
  - Primary Corporate: KPMG Royal Navy (`#001D48`), KPMG Blue (`#00338D`), KPMG Electric (`#0091DA`).
  - High-Finance Accents: Neo Kinpaku Gold (`#D4AF37`, `rgba(212, 175, 55, 0.2)`), Verdigris Patina (`#0D9488`).
  - Dark Surfaces: Obsidian Lacquer (`#0B0F17`, `#05070B`, `#111827`).
- **Surface Elevation**: Frosted glassmorphism (`backdrop-filter: blur(8px)`), subtle translucent white borders (`rgba(255, 255, 255, 0.1)`), and layered elevation shadows.

## 3. Taste (`.agent/skills/taste/SKILL.md`)
- **Anti-Slop Discipline**: Never generate generic AI tropes (purple gradients, generic centered hero cards, uniform rounded boxes, unstyled Inter text).
- **Typography & Restraint**: Strict editorial restraint, intentional font pairings, high contrast ratios, and deliberate breathing room.
- **Design Read**: Always assess the context (institutional high-finance consolidation portal for audit and executive finance leaders) before selecting component styles.

## 4. UI/UX Pro Max (`.agent/skills/ui-ux-pro-max/SKILL.md`)
- **Financial Data Density**: High-information density with tabular figures (`font-variant-numeric: tabular-nums; font-family: 'JetBrains Mono', monospace`).
- **Complex Financial Tables**: Sticky headers (`position: sticky; top: 0`), high-legibility zebra stripes, clear alignment (text left, numbers right, codes centered).
- **Accessible & Responsive**: WCAG AA color contrast (4.5:1 minimum), clear focus states, keyboard shortcuts, and responsive collapsed states.

## 5. Frontend Design by Anthropic (`.agent/skills/frontend-design/SKILL.md`)
- **Subject-Matter Grounding**: Interface design tailored specifically to multi-entity consolidation accounting, legal perimeter governance, and multi-agent observability.
- **Design Token Discipline**: Centralized CSS variables in `style.css` rather than scattered arbitrary inline styles.
- **Resilient Component Architecture**: Clear state management, robust DOM handling, zero console errors, and graceful degradations.

---

## 6. Autonomous Verification, Production Hardening & Git Checkpoint Rule (MANDATORY)

In every implementation task, the agent MUST autonomously execute exhaustive end-to-end verifications before completing the turn:
1. **Security**: Validate against formula injection (`=`, `@`, `+`, `-`), path traversal (`..`), XSS (`escapeHtml`), and sensitive credential/API key leakage.
2. **Robustness & Defensiveness**:
   - Case-insensitive lookups and slug tolerance for all identifiers, codes, and company names.
   - Comprehensive error handling: never return raw 500s or unhandled exceptions to the user.
   - Resilient date and number parsing supporting international formats, blank placeholders, and regional variations.
3. **Exhaustive Edge Cases**:
   - Zero, single, and high-volume subsidiaries (0, 1, 3, 50+ entities).
   - In-place renaming, casing alterations (e.g. `CLient_one` vs `client_one`), and code updates.
   - Preserving master structures (Base COA, FX tables, entity hierarchies) across partial edits.
4. **Deployment & Runtime Hardening**:
   - Detect and prevent stale server processes or locked ports (8000).
   - Ensure server auto-reloading (`reload=True` with WatchFiles) is active and running cleanly.
   - Verify all static assets and JavaScript functions parse and execute without console errors.
5. **Continuous Verification Ledger (`EVENTS.md`)**:
   - Record all production audits, edge case verifications, and architectural changes in `EVENTS.md`.
6. **Git Checkpoint & Push**:
   - Create clean, atomic commits for every milestone.
   - Push verified changes directly to the remote repository (`git push origin <branch>`).
7. **Autonomous Live Browser E2E Verification (MANDATORY — NEVER WAIT FOR A REMINDER)**:
   - After every UI, frontend, or full-stack feature change, the agent MUST autonomously take control of Chrome (via the `browser` subagent on `http://127.0.0.1:8000`) before reporting completion.
   - Verify every new and adjacent interactive workflow end-to-end (button clicks, modals/drawers, form saves, reloads, cross-screen navigation), inspect desktop (`1440px`) and tablet (`768px`) viewports (`scrollWidth <= clientWidth`, zero overlapping elements), and confirm `0` application JS console errors and `0` unexpected HTTP 4xx/5xx network responses.

---

## 7. Immutable Preservation Rule (MANDATORY)

Once a UX interaction, styling choice, button layout, or component behavior is established and verified, the agent MUST NEVER touch, rewrite, alter, or remove it in subsequent tasks unless the user explicitly requests that specific change.
1. **Zero Unsolicited Mutations**: Only change what is strictly required to fulfill the user's immediate request. Working, existing code and UI patterns are frozen.
2. **Design Continuity & Unification**: Always match established button sizes, typography scales, paddings, and interaction physics (e.g., standard action buttons, morphing brand toggles, navigation persistence).
3. **Strict Scope Discipline**: Never make unauthorized aesthetic or functional assumptions. If in doubt, ask before modifying working features.

---

## 8. Accounting Nature Gating, Provenance Truth & Mapping Invariants (MANDATORY)

1. **Balance Sheet Nature Gating**:
   - Accounts must strictly map within their fundamental accounting nature (Liabilities/Equity <-> Liabilities/Equity, Assets <-> Assets, Income <-> Income, Expense <-> Expense).
   - Under no circumstances may a Liability line (e.g., Lease Liability, Provision, Borrowing, Payable) be matched or suggested to an Asset account (e.g., Deposit to Related Party, Prepayments), and vice versa.
2. **Pure Two-Path Provenance Invariant (Deterministic Match vs AI Agent) & Cross-Run Persistence**:
   - All account mappings in Step 2, HITL drawers, and provenance popovers must strictly belong to one of EXACTLY TWO top-level categories:
     a. **Deterministic Match** (`DETERMINISTIC`): Matches via **Direct Code Match** (local GL code directly equals a leaf Level 0 Group COA code) or **Exact Normalized Name Match** (local title directly equals a leaf Level 0 Group COA title). Hardcoded canonical synonym tables are strictly prohibited.
     b. **AI Agent** (`AI_AGENT` / `GEMINI_AI`): Any account with a differing code or description is routed to the Gemini LLM judge (cached per company + Group COA signature + normalized description to prevent contender drift across identical runs).
   - **Persisted Prior-Run User Inputs**: When an auditor accepts or manually maps an account in Step 2 (`USER_APPROVED_RULE`), that decision persists on the company profile (guarded by `(entity_code, local_code, normalized_description)` with a changed-code exact `normalized_description` fallback). Subsequent runs auto-apply it at `100%` confidence (`needs_review = False`) while retaining the existing two-path badge (`Deterministic Match` / `AI Agent` + `Auditor Confirmed`) and showing *"Previous run input provided by user — auto-applied"* in the `(i)` provenance popover.
   - Under no circumstances shall third top-level provenance categories (such as `LLM as a Judge` or `Fallback Mechanism`) be displayed or introduced into the UI, filters, or badges.
   - If the AI agent is offline or encounters an API error, the account is tagged as `Unmapped Exception (Review Required)` with zero confidence, never as a third category.
3. **Step 2 Popover Zero-Scrollbar Constraint**:
   - The provenance popover must be concise and compact, fitting comfortably within viewport height without internal vertical scrolling (<240px).
   - Eliminate redundant narrative boilerplate text; present clear, high-density candidate cards (`Opt 1`, Account Code, Title, Confidence %).
4. **Batch Approval Capability**:
   - Provide an "Approve All" action for accounts that have proposed Level 0 candidates, allowing auditors to rapidly accept unambiguous suggestions while preserving true exceptions (`999999`) for manual review.
5. **Absolute Prohibition of Dummy Error Codes as AI Suggestions**:
   - Under no circumstances may an unmapped exception code (such as `999999` or `UNMAPPED_EXCEPTION`) be labeled or rendered as an "AI Agent Suggestion" or "Gemini Suggestion" in any UI view, drawer, table, or ledger.
   - If an account failed to map due to AI connectivity or key absence, it must be explicitly labeled as `Unmapped Exception (AI Offline / Review Required)`.
   - The UI must NEVER offer an "Approve Suggestion" action for `999999`; it must only offer "Assign Target Code" or "Retry AI".
6. **Permanent Credential Hygiene & Dual-Layer Persistence**:
   - All API key inputs, `.env` parsers, and regex validators MUST defensively strip leading and trailing quotes (`'` and `"`) in addition to whitespace.
   - Never overwrite or wipe an existing valid API key with blank or whitespace payloads.
   - Synchronize validated keys across both project-level `.env` and user home `~/.env` to preserve credentials across Git branch changes, stashes, and clean resets.

---

## 9. Generalized Multi-Step Pipeline, Run-to-Blocker Orchestration & Deep Telemetry Invariant (MANDATORY)

1. **Generalized Multi-Step Architecture (1..N Steps)**:
   - Never hardcode fixed step bounds (such as `6` or `7`) anywhere in the pipeline, orchestrator, state machine, or UI.
   - All steps must register dynamically in `fs_conso.core.step_registry.PIPELINE_STEPS`.
   - Adding any future step (e.g. Step 8, 9, 10) must seamlessly inherit completion checks, stepper resolution, and resumption bounds without modifying core orchestrator logic.
   - Completion check invariant: A run is marked `COMPLETED` if and only if all registered steps in `PIPELINE_STEPS` are present in `state.completed_steps`.

2. **Universal "Run-to-Blocker" Consolidation Orchestration**:
   - Whenever "Consolidate" is triggered at any step, the engine executes sequentially through all remaining pipeline steps toward the terminal deliverable.
   - Execution halts **only** where human intervention is required:
     - **Step 1**: Missing files, imbalanced TB (`Debit != Credit`), missing foreign FX exchange rates, or missing API key.
     - **Step 2**: Unmapped local GL accounts or mappings requiring human review (`needs_review = True`).
     - **Step 3**: Unresolved currency translation discrepancies or missing spot rates.
     - **Step 4**: Intercompany exceptions exceeding variance tolerance (`exception_count > 0`).
     - **Step 5**: Subsidiary investment accounts unmapped or requiring human review (`needs_hitl = True` or unmapped investment code).
     - **Step 6**: Consolidated Trial Balance Matrix imbalanced (`abs(net_consolidated_total) >= 0.05`).
   - If no human intervention is required, the run completes 100% all the way through to the terminal step (Step 7: Statements & 100% Formula Workbook).

3. **Plain-Text Status Typography Invariant in Audit**:
   - In the Audit section, the Progress / Status column must ALWAYS be rendered as simple, unboxed institutional text (matching the Run Date and Scope columns).
   - Under no circumstances should colored pill boxes, borders, or badge backgrounds (green, yellow, purple) be used for run status in the Audit Ledger table.

4. **Deep Step Telemetry & Cost Drill-Down Invariant**:
   - Every execution step must log deep telemetry via `AgentNodeTrace` and `_log_event`:
     - **Token Consumption**: Exact prompt tokens, completion tokens, and total tokens.
     - **Tentative Cost Attribution**: Calculated dynamically in USD and ₹ INR against active model pricing (e.g., Gemini Flash vs Pro rates).
     - **Deterministic vs LLM Categorization**: Explicit separation of accounting rules/formulas evaluated deterministically vs semantic reasoning performed by the LLM.
     - **Execution Latency**: Milliseconds (`ms`).
   - Clicking or inspecting any run in the Audit view must open the interactive Telemetry Drawer displaying the executive cost KPI summary and step-by-step breakdown across all registered steps.




