# Rule 9: Generalized Multi-Step Pipeline, Run-to-Blocker Orchestration & Deep Telemetry Invariant

## 1. Generalized Multi-Step Architecture (1..N Steps)
- Never hardcode fixed step bounds (such as `6` or `7`) anywhere in the pipeline, orchestrator, state machine, or UI.
- All steps must register dynamically in `fs_conso.core.step_registry.PIPELINE_STEPS`.
- Adding any future step (e.g. Step 8: Multi-GAAP Adjustments, Step 9: Segment Reporting, Step 10: Regulatory XBRL / ESEF Export) must seamlessly inherit completion checks, stepper resolution, and resumption bounds without modifying core orchestrator logic.
- **Completion Check Invariant**: A run is marked `COMPLETED` if and only if all registered steps in `PIPELINE_STEPS` are present in `state.completed_steps`.

## 2. Universal "Run-to-Blocker" Consolidation Orchestration
- Whenever "Consolidate" is triggered at any step, the engine executes sequentially through all remaining pipeline steps toward the terminal deliverable.
- Execution halts **only** where human intervention is required:
  - **Step 1 (Ingestion & Validation)**: Missing files, imbalanced TB (`Debit != Credit`), missing foreign FX exchange rates, or missing API key.
  - **Step 2 (COA Mapping)**: Unmapped local GL accounts or mappings requiring human review (`needs_review = True`).
  - **Step 3 (FX Translation)**: Unresolved currency translation discrepancies or missing spot rates.
  - **Step 4 (Intercompany Elimination)**: Intercompany exceptions exceeding variance tolerance (`exception_count > 0`).
  - **Step 5 (Goodwill & Investment Elimination)**: Subsidiary investment accounts unmapped or requiring human review (`needs_hitl = True` or unmapped investment code).
  - **Step 6 (Aggregation & Trial Balance Matrix)**: Consolidated Trial Balance Matrix imbalanced (`abs(net_consolidated_total) >= 0.05`).
- If no human intervention is required, the run completes 100% all the way through to the terminal step (Step 7: Statements & 100% Formula Workbook).

## 3. Plain-Text Status Typography Invariant in Audit
- In the Audit section, the Progress / Status column must ALWAYS be rendered as simple, unboxed institutional text (matching the Run Date and Scope columns).
- Under no circumstances should colored pill boxes, borders, or badge backgrounds (green, yellow, purple) be used for run status in the Audit Ledger table.

## 4. Deep Step Telemetry & Cost Drill-Down Invariant
- Every execution step must log deep telemetry via `AgentNodeTrace` and `_log_event`:
  - **Token Consumption**: Exact prompt tokens, completion tokens, and total tokens.
  - **Tentative Cost Attribution**: Calculated dynamically in USD and ₹ INR against active model pricing (e.g., Gemini Flash vs Pro rates).
  - **Deterministic vs LLM Categorization**: Explicit separation of accounting rules/formulas evaluated deterministically vs semantic reasoning performed by the LLM.
  - **Execution Latency**: Milliseconds (`ms`).
- Clicking or inspecting any run in the Audit view must open the interactive Telemetry Drawer displaying the executive cost KPI summary and step-by-step breakdown across all registered steps.
