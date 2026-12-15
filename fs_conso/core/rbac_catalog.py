"""Canonical Hierarchical Permission Tree, Presets & Effective Resolution Engine.

Dynamically synchronizes with StepRegistry.PIPELINE_STEPS so future steps (8, 9, 10...)
automatically inherit hierarchical RBAC toggles without core changes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple
from fs_conso.core.step_registry import step_registry
from fs_conso.models.rbac import PermissionNode


MASTER_CONTROLLER_ROLE_NAME = "Product Controller (CFO)"


def _step_children_spec(step_num: int, step_id: str, step_name: str) -> List[PermissionNode]:
    """Builds granular facility sub-toggles for each registered pipeline step."""
    prefix = f"pipeline.step_{step_num}"
    if step_num == 1 or step_id == "ingestion":
        return [
            PermissionNode(key=f"{prefix}.view", label="View Step 1 Workspace & TB Grid", description="Inspect uploaded entity trial balances, readiness summary, and perimeter completeness.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.upload", label="Upload Batch / Single-Entity TB", description="Upload batch trial balances or individual entity workbooks.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.review_approve", label="Review & Approve Ingestion / FX", description="Inspect classification preview, update FX spot/average rates, and confirm ingestion.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.reset", label="Reset Baseline / Clear Data", description="Reset portal baseline or clear ingested TBs for the active run.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.consolidate", label="Trigger Consolidate / Run Pipeline", description="Execute automated multi-step consolidation from Step 1 onward.", category="FACILITY", parent_key=prefix),
        ]
    if step_num == 2 or step_id == "mapping":
        return [
            PermissionNode(key=f"{prefix}.view", label="View COA Mapping & Provenance", description="Inspect standardized GL mappings, confidence scores, and AI provenance.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.run_ai", label="Run AI Auto-Mapping / Remap", description="Invoke Gemini COA mapping agent or re-run auto-mapping.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.resolve_single", label="Resolve / Override Single Account", description="Manually assign target Group COA code or resolve HITL exception.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.batch_approve", label="Batch Approve Suggested Mappings", description="Approve all candidate mappings in a single batch action.", category="FACILITY", parent_key=prefix),
        ]
    if step_num == 3 or step_id == "translation":
        return [
            PermissionNode(key=f"{prefix}.view", label="View FX Translation & FCTR Grid", description="Inspect Ind AS 21 translated entity balances and FCTR CTA lines.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.manage", label="Confirm / Re-run Translation", description="Re-run or advance multi-currency FX translation.", category="FACILITY", parent_key=prefix),
        ]
    if step_num == 4 or step_id == "eliminations":
        return [
            PermissionNode(key=f"{prefix}.view", label="View IC Matching & Eliminations", description="Inspect matched intercompany pairs, variances, and elimination entries.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.override", label="Override IC Match & Resolve Exceptions", description="Override IC match pairs and resolve intercompany HITL exceptions.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.export", label="Download IC Exception Report", description="Export Excel intercompany exception report.", category="FACILITY", parent_key=prefix),
        ]
    if step_num == 5 or step_id == "goodwill":
        return [
            PermissionNode(key=f"{prefix}.view", label="View Goodwill & NCI Schedule", description="Inspect acquisition consideration, net assets, goodwill, and NCI.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.edit", label="Edit Goodwill Inputs & Adjustments", description="Update acquisition parameters and add/delete manual goodwill adjustments.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.confirm", label="Confirm Goodwill Step", description="Confirm goodwill schedule and advance consolidation.", category="FACILITY", parent_key=prefix),
        ]
    if step_num == 6 or step_id == "consolidation":
        return [
            PermissionNode(key=f"{prefix}.view", label="View Consolidated Matrix & Lineage", description="Inspect the Consolidated Trial Balance matrix and row-level lineage.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.journal_entries", label="Manage Consolidated Journal Entries", description="Create, edit, delete, and reverse post-consolidation journal entries.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.versions", label="Manage Audit Versions (Freeze / Draft)", description="Freeze audit versions, branch new draft versions, discard drafts, and compare.", category="FACILITY", parent_key=prefix),
        ]
    if step_num == 7 or step_id == "statements":
        return [
            PermissionNode(key=f"{prefix}.view", label="View Financial Statements & Notes", description="View Balance Sheet, P&L, Cash Flow, SOCIE, and Note Disclosures.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.edit_statements", label="Edit CFS, SOCIE, Notes & Disclosures", description="Edit Cash Flow formulas, SOCIE grids, Note schedules, and Custom Disclosures.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.finalize", label="Finalize Run / Unlock Revision", description="Finalize consolidation run or unlock as a new editable revision.", category="FACILITY", parent_key=prefix),
            PermissionNode(key=f"{prefix}.export", label="Export Consolidated Excel & Notes", description="Download formula-hydrated Excel workbook and Note XLSX exports.", category="FACILITY", parent_key=prefix),
        ]

    # Generalized fallback for future dynamic steps (Step 8, 9, 10...)
    return [
        PermissionNode(key=f"{prefix}.view", label=f"View Step {step_num}: {step_name}", description=f"Inspect {step_name} outputs.", category="FACILITY", parent_key=prefix),
        PermissionNode(key=f"{prefix}.execute", label=f"Execute / Edit Step {step_num}: {step_name}", description=f"Run or modify {step_name} actions.", category="FACILITY", parent_key=prefix),
    ]


def build_permission_tree() -> List[PermissionNode]:
    """Builds the authoritative page-wise and step-wise hierarchical permission tree."""
    step_nodes: List[PermissionNode] = [
        PermissionNode(
            key="pipeline.view",
            label="Access Consolidation Workspace & Launcher",
            description="Open the Consolidation section, run launcher, and active run header.",
            category="FACILITY",
            parent_key="pipeline",
        ),
        PermissionNode(
            key="pipeline.run_lifecycle",
            label="Create, Resume & Switch Run Lifecycle",
            description="Create fresh runs, resume saved runs, change presentation denomination, and reset runs.",
            category="FACILITY",
            parent_key="pipeline",
        ),
    ]

    for st in step_registry.get_all_steps():
        s_key = f"pipeline.step_{st.step_number}"
        step_nodes.append(
            PermissionNode(
                key=s_key,
                label=f"Step {st.step_number}: {st.name}",
                description=st.description,
                category="STEP",
                parent_key="pipeline",
                children=_step_children_spec(st.step_number, st.step_id, st.name),
            )
        )

    return [
        PermissionNode(
            key="dashboards",
            label="Dashboards",
            description="Executive consolidation KPIs, charts, portfolio views, and studio widgets.",
            category="PAGE",
            children=[
                PermissionNode(key="dashboards.view", label="View Company Dashboards & KPIs", description="View dashboards and analytics for assigned companies.", category="FACILITY", parent_key="dashboards"),
                PermissionNode(key="dashboards.portfolio", label="View Portfolio Cross-Company Rollup", description="View multi-company portfolio dashboard scope.", category="FACILITY", parent_key="dashboards"),
                PermissionNode(key="dashboards.manage", label="Create, Edit, Clone & Pin Dashboards", description="Customize dashboard widgets, themes, clones, and pins.", category="FACILITY", parent_key="dashboards"),
                PermissionNode(key="dashboards.delete", label="Delete Dashboards", description="Delete custom dashboards.", category="FACILITY", parent_key="dashboards"),
                PermissionNode(key="dashboards.ai_brief", label="Generate AI Executive Brief", description="Invoke Gemini executive brief synthesis on dashboards.", category="FACILITY", parent_key="dashboards"),
                PermissionNode(key="dashboards.denomination", label="Switch Dashboard Denomination", description="Change display denomination (Units, Lakhs, Millions, Crores).", category="FACILITY", parent_key="dashboards"),
            ],
        ),
        PermissionNode(
            key="companies",
            label="Company Profile",
            description="Master entity perimeter, COA, FX tables, logos, formats, and disclosure templates.",
            category="PAGE",
            children=[
                PermissionNode(key="companies.view", label="View Assigned Company Profiles", description="Browse assigned company profiles, entity hierarchies, and summaries.", category="FACILITY", parent_key="companies"),
                PermissionNode(key="companies.create", label="Create Company & Import Master", description="Create new company profiles or import master workbooks.", category="FACILITY", parent_key="companies"),
                PermissionNode(key="companies.edit", label="Edit Profile, Subsidiaries, Logo & COA", description="Modify company metadata, subsidiaries, logos, and COA master.", category="FACILITY", parent_key="companies"),
                PermissionNode(key="companies.delete", label="Delete Company Profile", description="Permanently delete a company workspace.", category="FACILITY", parent_key="companies"),
                PermissionNode(key="companies.formats", label="Manage Statement Formats (BS/PL/CFS/SOCIE)", description="Edit company-level statement layout templates and formats.", category="FACILITY", parent_key="companies"),
                PermissionNode(key="companies.disclosures", label="Manage Company Disclosure Templates", description="Ingest, edit, and delete company-level note disclosure templates.", category="FACILITY", parent_key="companies"),
            ],
        ),
        PermissionNode(
            key="pipeline",
            label="Consolidation Pipeline",
            description="End-to-end multi-step consolidation workflow (Steps 1..N).",
            category="PAGE",
            children=step_nodes,
        ),
        PermissionNode(
            key="audit",
            label="Audit",
            description="Run history ledger, deep step telemetry, comments, and statutory audit lock.",
            category="PAGE",
            children=[
                PermissionNode(key="audit.view", label="View Audit Ledger", description="Browse historical consolidation runs, search, and filter.", category="FACILITY", parent_key="audit"),
                PermissionNode(key="audit.telemetry", label="Inspect Run Telemetry & AI Cost Drawer", description="View token consumption, USD/INR cost attribution, and step traces.", category="FACILITY", parent_key="audit"),
                PermissionNode(key="audit.comments", label="View & Post Review Comments", description="Read and add review comments on runs.", category="FACILITY", parent_key="audit"),
                PermissionNode(key="audit.lock", label="Apply Statutory Audit Lock", description="Permanently seal a finalized run with an audit lock.", category="FACILITY", parent_key="audit"),
                PermissionNode(key="audit.resume", label="Resume Historical Run", description="Load a saved run from Audit back into the Consolidation workspace.", category="FACILITY", parent_key="audit"),
                PermissionNode(key="audit.export", label="Export Audit Trail", description="Download full audit trail logs and traces.", category="FACILITY", parent_key="audit"),
            ],
        ),
        PermissionNode(
            key="multi_period",
            label="Multi-Period",
            description="Cross-period comparative statements, external ingestion, reconciliation, and export.",
            category="PAGE",
            children=[
                PermissionNode(key="multi_period.view", label="View Multi-Period Comparisons", description="Inspect saved multi-period comparative statements.", category="FACILITY", parent_key="multi_period"),
                PermissionNode(key="multi_period.create_edit", label="Create, Edit & Reconcile Comparisons", description="Create comparisons, add/reorder columns, and edit section mappings.", category="FACILITY", parent_key="multi_period"),
                PermissionNode(key="multi_period.upload", label="Upload & Commit External Statements", description="Upload prior-period Excel/PDF statements into a comparison.", category="FACILITY", parent_key="multi_period"),
                PermissionNode(key="multi_period.delete", label="Delete Comparisons", description="Delete multi-period comparisons.", category="FACILITY", parent_key="multi_period"),
                PermissionNode(key="multi_period.export", label="Export Multi-Period Excel", description="Download multi-period comparative Excel workbook.", category="FACILITY", parent_key="multi_period"),
            ],
        ),
        PermissionNode(
            key="settings",
            label="Settings & AI Controls",
            description="Segregated configuration tabs inside the Profile Settings dialog.",
            category="SETTINGS",
            children=[
                PermissionNode(key="settings.general", label="General & Date Formatting Settings", description="Access and update date/timestamp formatting preferences.", category="SETTINGS", parent_key="settings"),
                PermissionNode(key="settings.ai_engine", label="AI & Matching Engine Settings", description="View/update Gemini API key status, confidence threshold, and IC tolerances.", category="SETTINGS", parent_key="settings"),
                PermissionNode(key="settings.copilot", label="Ambient AI Copilot & Settings", description="Use the Ambient AI Copilot strip/chat and adjust Copilot preferences.", category="SETTINGS", parent_key="settings"),
            ],
        ),
    ]


def collect_node_map(tree: Optional[List[PermissionNode]] = None) -> Dict[str, PermissionNode]:
    """Flattens the permission tree into key -> PermissionNode."""
    nodes = tree if tree is not None else build_permission_tree()
    out: Dict[str, PermissionNode] = {}

    def _walk(items: List[PermissionNode]) -> None:
        for item in items:
            out[item.key] = item
            if item.children:
                _walk(item.children)

    _walk(nodes)
    return out


def get_all_permission_keys() -> List[str]:
    """Returns all permission keys in deterministic preorder."""
    return list(collect_node_map().keys())


def get_parent_chain(key: str, node_map: Optional[Dict[str, PermissionNode]] = None) -> List[str]:
    """Returns ancestor keys from root down to immediate parent."""
    nmap = node_map or collect_node_map()
    chain: List[str] = []
    cur = nmap.get(key)
    seen: Set[str] = set()
    while cur and cur.parent_key and cur.parent_key not in seen:
        seen.add(cur.parent_key)
        chain.append(cur.parent_key)
        cur = nmap.get(cur.parent_key)
    chain.reverse()
    return chain


def normalize_permissions_map(raw_permissions: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    """Normalizes a permission map against the canonical tree:
    - Drops unknown/injected keys.
    - Forces all descendants False whenever any ancestor is False (fail-closed top-down).
    """
    raw = raw_permissions or {}
    normalized: Dict[str, bool] = {}

    def _walk(items: List[PermissionNode], parent_enabled: bool) -> None:
        for item in items:
            raw_val = bool(raw.get(item.key, False))
            effective = bool(parent_enabled and raw_val)
            normalized[item.key] = effective
            if item.children:
                _walk(item.children, effective)

    _walk(build_permission_tree(), True)
    return normalized


def resolve_effective_permissions(
    is_master_controller: bool,
    persona_permissions: Optional[Dict[str, bool]] = None,
    is_preview_active: bool = False,
) -> Dict[str, bool]:
    """Computes final runtime permission map for the active user/session."""
    all_keys = get_all_permission_keys()
    if is_master_controller and not is_preview_active:
        eff = {k: True for k in all_keys}
        eff["rbac.manage"] = True
        return eff

    eff = normalize_permissions_map(persona_permissions or {})
    eff["rbac.manage"] = False
    return eff


def build_preset_permissions(preset_id: str) -> Dict[str, bool]:
    """Generates normalized permission maps for optional starter persona templates."""
    all_keys = get_all_permission_keys()
    pid = (preset_id or "blank").strip().lower()

    if pid == "full_company_controller":
        perms = {k: True for k in all_keys}
        perms["audit.telemetry"] = False
        perms["settings.ai_engine"] = False
        return normalize_permissions_map(perms)

    if pid == "blank":
        return {k: False for k in all_keys}

    if pid == "preparer":
        # Can run Steps 1..6 + view/edit Step 7 statements & export, view company/dashboards/audit, no delete/lock/API key
        allowed = {
            "dashboards", "dashboards.view", "dashboards.denomination",
            "companies", "companies.view", "companies.formats", "companies.disclosures",
            "pipeline", "pipeline.view", "pipeline.run_lifecycle",
            "pipeline.step_1", "pipeline.step_1.view", "pipeline.step_1.upload", "pipeline.step_1.review_approve", "pipeline.step_1.consolidate",
            "pipeline.step_2", "pipeline.step_2.view", "pipeline.step_2.run_ai", "pipeline.step_2.resolve_single", "pipeline.step_2.batch_approve",
            "pipeline.step_3", "pipeline.step_3.view", "pipeline.step_3.manage",
            "pipeline.step_4", "pipeline.step_4.view", "pipeline.step_4.override", "pipeline.step_4.export",
            "pipeline.step_5", "pipeline.step_5.view", "pipeline.step_5.edit", "pipeline.step_5.confirm",
            "pipeline.step_6", "pipeline.step_6.view", "pipeline.step_6.journal_entries", "pipeline.step_6.versions",
            "pipeline.step_7", "pipeline.step_7.view", "pipeline.step_7.edit_statements", "pipeline.step_7.export",
            "audit", "audit.view", "audit.comments", "audit.resume",
            "multi_period", "multi_period.view", "multi_period.create_edit", "multi_period.upload", "multi_period.export",
            "settings", "settings.general", "settings.copilot",
        }
        for s in step_registry.get_all_steps():
            if s.step_number > 7:
                allowed.update({
                    f"pipeline.step_{s.step_number}",
                    f"pipeline.step_{s.step_number}.view",
                    f"pipeline.step_{s.step_number}.execute",
                })
        return normalize_permissions_map({k: (k in allowed) for k in all_keys})

    if pid == "auditor":
        allowed = {
            "dashboards", "dashboards.view", "dashboards.denomination",
            "companies", "companies.view",
            "pipeline", "pipeline.view",
            "pipeline.step_1", "pipeline.step_1.view",
            "pipeline.step_2", "pipeline.step_2.view",
            "pipeline.step_3", "pipeline.step_3.view",
            "pipeline.step_4", "pipeline.step_4.view", "pipeline.step_4.export",
            "pipeline.step_5", "pipeline.step_5.view",
            "pipeline.step_6", "pipeline.step_6.view",
            "pipeline.step_7", "pipeline.step_7.view", "pipeline.step_7.export",
            "audit", "audit.view", "audit.comments", "audit.lock", "audit.export",
            "multi_period", "multi_period.view", "multi_period.export",
            "settings", "settings.general",
        }
        for s in step_registry.get_all_steps():
            if s.step_number > 7:
                allowed.update({
                    f"pipeline.step_{s.step_number}",
                    f"pipeline.step_{s.step_number}.view",
                })
        return normalize_permissions_map({k: (k in allowed) for k in all_keys})

    if pid == "viewer":
        allowed = {
            "dashboards", "dashboards.view", "dashboards.denomination",
            "pipeline", "pipeline.view",
            "pipeline.step_7", "pipeline.step_7.view",
            "multi_period", "multi_period.view",
            "settings", "settings.general",
        }
        return normalize_permissions_map({k: (k in allowed) for k in all_keys})

    return {k: False for k in all_keys}


PERSONA_PRESETS: List[Dict[str, str]] = [
    {"id": "blank", "name": "Blank Custom (All Disabled)", "description": "Start with every toggle disabled and hand-pick specific pages and facilities."},
    {"id": "full_company_controller", "name": "Full Company Controller", "description": "All operational pages, steps, and exports enabled (AI Engine credentials & Telemetry remain OFF by default unless explicitly granted)."},
    {"id": "preparer", "name": "Consolidation Preparer", "description": "Upload TBs, resolve mappings, post JEs, edit statements & export; cannot delete company, audit-lock, or edit AI keys."},
    {"id": "auditor", "name": "Statutory Auditor", "description": "Read-only pipeline inspection plus Audit Ledger, Comments, Audit Lock, and Exports (Telemetry OFF by default)."},
    {"id": "viewer", "name": "Executive Viewer", "description": "Read-only Dashboards, Step 7 Financial Statements, and Multi-Period comparisons."},
]


def get_catalog_payload() -> Dict[str, Any]:
    """Serializable permission tree + preset metadata for frontend RBAC studio."""
    tree = build_permission_tree()
    return {
        "master_role_name": MASTER_CONTROLLER_ROLE_NAME,
        "tree": [n.model_dump() for n in tree],
        "presets": [
            {
                **p,
                "permissions": build_preset_permissions(p["id"]),
            }
            for p in PERSONA_PRESETS
        ],
        "all_keys": get_all_permission_keys(),
    }
