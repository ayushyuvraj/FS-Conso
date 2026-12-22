"""Chart of Accounts (COA) domain models."""

from enum import Enum
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from pydantic import BaseModel, Field, PrivateAttr, model_validator

class AccountClassification(str, Enum):
    ASSET = "Asset"
    LIABILITY = "Liability"
    EQUITY = "Equity"
    INCOME = "Income"
    EXPENSE = "Expense"

class RollUpOperator(str, Enum):
    ADDITION = "Addition"
    SUBTRACTION = "Subtraction"

class COAItem(BaseModel):
    """An individual line item within the Group Chart of Accounts."""
    account_code: str = Field(..., description="Unique standardized GL code (e.g. 100000, A110101)")
    account_name: str = Field(..., description="Standardized account description")
    levels: Dict[int, str] = Field(default_factory=dict, description="Dynamic hierarchy levels keyed by level number (>=1, e.g. 1..N)")
    level_4: Optional[str] = None  # Top statement group or Level 4
    level_3: Optional[str] = None  # Assets, Liabilities, Equity, Income, Expenses
    level_2: Optional[str] = None  # Non-Current Assets, Current Assets
    level_1: Optional[str] = None  # Property, Plant & Equipment
    level_0_account: Optional[str] = None  # Land, Buildings, Cash
    account_type: AccountClassification = AccountClassification.ASSET
    rollup_operator: RollUpOperator = RollUpOperator.ADDITION
    fs_statement: str = "BS"  # "BS" for Balance Sheet, "PL" for Profit & Loss
    fs_line: Optional[str] = None
    _levels_cache: Optional[Tuple[Tuple[Any, ...], Dict[int, str]]] = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _sync_levels(self) -> "COAItem":
        """Synchronizes dynamic `levels` dict (1..N) with legacy `level_1`..`level_4` fields."""
        cleaned: Dict[int, str] = {}
        for k, v in (self.levels or {}).items():
            try:
                lvl_num = int(k)
            except (TypeError, ValueError):
                continue
            if lvl_num >= 1 and v is not None:
                s = str(v).strip()
                if s and s.lower() != "nan":
                    cleaned[lvl_num] = s
        for lvl_num, attr in ((4, "level_4"), (3, "level_3"), (2, "level_2"), (1, "level_1")):
            val = getattr(self, attr, None)
            if val is not None and str(val).strip() and str(val).strip().lower() != "nan":
                cleaned.setdefault(lvl_num, str(val).strip())
            elif lvl_num in cleaned:
                setattr(self, attr, cleaned[lvl_num])
        self.levels = dict(sorted(cleaned.items(), reverse=True))
        return self

    def get_levels_map(self) -> Dict[int, str]:
        """Returns ordered {level_num: label} for all non-empty structural levels >= 1."""
        cache_key = (
            self.level_4,
            self.level_3,
            self.level_2,
            self.level_1,
            len(self.levels or {}),
            tuple((self.levels or {}).items()),
        )
        if self._levels_cache is not None and self._levels_cache[0] == cache_key:
            return self._levels_cache[1]
        out: Dict[int, str] = {}
        for k, v in (self.levels or {}).items():
            try:
                ln = int(k)
            except (TypeError, ValueError):
                continue
            if ln >= 1 and v is not None and str(v).strip():
                out[ln] = str(v).strip()
        for ln, val in ((4, self.level_4), (3, self.level_3), (2, self.level_2), (1, self.level_1)):
            if val is not None and str(val).strip():
                out.setdefault(ln, str(val).strip())
        res = dict(sorted(out.items(), reverse=True))
        self._levels_cache = (cache_key, res)
        return res

    def max_level(self) -> int:
        lvls = self.get_levels_map()
        return max(lvls.keys(), default=0)

    @property
    def is_level_0(self) -> bool:
        """Returns True only if this account is a leaf Level 0 account, not a Level 1..N rollup header."""
        code_up = (self.account_code or "").strip().upper()
        if code_up in {"BS", "IS", "PL", "P&L", "OCI", "PBT", "PAT"}:
            return False
        if self.level_0_account and str(self.level_0_account).strip():
            return True
        lvls = self.get_levels_map()
        if lvls:
            # When higher hierarchy levels exist and Level 0 is blank, keep strictly at lowest uploaded level
            return False
        return bool(code_up)

    @property
    def is_debit_natural(self) -> bool:
        """Assets and Expenses are debit-natural (positive in standardized import)."""
        return self.account_type in (AccountClassification.ASSET, AccountClassification.EXPENSE)

    @property
    def is_credit_natural(self) -> bool:
        """Liabilities, Equity, and Income are credit-natural (negative in standardized import)."""
        return self.account_type in (AccountClassification.LIABILITY, AccountClassification.EQUITY, AccountClassification.INCOME)

class ChartOfAccounts(BaseModel):
    """Complete Group Chart of Accounts structure."""
    items: Dict[str, COAItem] = Field(default_factory=dict)
    _mutation_seq: int = PrivateAttr(default=0)
    _tree_cache: Optional[Tuple[Tuple[Any, ...], Dict[str, Any]]] = PrivateAttr(default=None)
    _name_cache: Optional[Tuple[Tuple[Any, ...], Dict[str, COAItem], Dict[str, COAItem], Dict[str, COAItem]]] = PrivateAttr(default=None)

    def _items_cache_key(self) -> Tuple[Any, ...]:
        return (self._mutation_seq, len(self.items), tuple(map(id, self.items.values())))

    def add_item(self, item: COAItem) -> None:
        self.items[item.account_code] = item
        self._mutation_seq += 1
        self._tree_cache = None
        self._name_cache = None

    def get_item(self, code: str) -> Optional[COAItem]:
        return self.items.get(code)

    def get_level_0_items(self) -> List[COAItem]:
        """Returns only leaf Level 0 accounts eligible for mapping for this company."""
        return [item for item in self.items.values() if item.is_level_0]

    def get_level_0_codes(self) -> Set[str]:
        """Set of valid Level 0 account codes."""
        return {item.account_code for item in self.get_level_0_items()}

    @staticmethod
    def _normalize_match_text(text: str) -> str:
        s = (text or "").strip().lower()
        s = s.replace("&", " and ")
        s = re.sub(r"[^a-z0-9\s]", " ", s)
        return re.sub(r"\s+", " ", s).strip()

    def find_by_name(self, name: str) -> Optional[COAItem]:
        raw_norm = (name or "").strip().lower()
        if not raw_norm:
            return None
        ck = self._items_cache_key()
        if self._name_cache is None or self._name_cache[0] != ck:
            raw_l0: Dict[str, COAItem] = {}
            canon_l0: Dict[str, COAItem] = {}
            raw_any: Dict[str, COAItem] = {}
            for item in self.items.values():
                an_raw = item.account_name.strip().lower()
                if an_raw:
                    raw_any.setdefault(an_raw, item)
                if item.is_level_0:
                    if an_raw:
                        raw_l0.setdefault(an_raw, item)
                    if item.level_0_account:
                        l0_raw = item.level_0_account.strip().lower()
                        if l0_raw:
                            raw_l0.setdefault(l0_raw, item)
                    an_canon = self._normalize_match_text(item.account_name)
                    if an_canon:
                        canon_l0.setdefault(an_canon, item)
                    if item.level_0_account:
                        l0_canon = self._normalize_match_text(item.level_0_account)
                        if l0_canon:
                            canon_l0.setdefault(l0_canon, item)
            self._name_cache = (ck, raw_l0, canon_l0, raw_any)
        _, raw_l0, canon_l0, raw_any = self._name_cache
        hit = raw_l0.get(raw_norm)
        if hit is not None:
            return hit
        canon = self._normalize_match_text(name)
        if canon:
            hit = canon_l0.get(canon)
            if hit is not None:
                return hit
        return raw_any.get(raw_norm)

    @staticmethod
    def _infer_classification_from_labels(
        label_text: str,
        raw_type: Optional[AccountClassification] = None,
        code: str = "",
        own_label: Optional[str] = None,
    ) -> Tuple[AccountClassification, str]:
        """Infers (AccountClassification, fs_statement) from hierarchy labels, code prefix, and item type."""
        lbl = (label_text or "").strip().lower()
        own = (own_label or "").strip().lower()
        c_up = (code or "").strip().upper()
        has_oci = bool(re.search(r"\bother\s+comprehensive\b|\boci\b", lbl))

        # 1. Explicit code-prefix authority for canonical codes (A*, L*, E*, I*, X*, O*)
        if c_up.startswith("I") and len(c_up) >= 4 and c_up[1:2].isdigit():
            return AccountClassification.INCOME, "PL"
        if c_up.startswith("X") and len(c_up) >= 4 and c_up[1:2].isdigit():
            return AccountClassification.EXPENSE, "PL"
        if c_up.startswith("O") and len(c_up) >= 4 and c_up[1:2].isdigit():
            return AccountClassification.EQUITY, "BS"
        if c_up.startswith("A") and len(c_up) >= 4 and c_up[1:2].isdigit():
            return AccountClassification.ASSET, "BS"
        if c_up.startswith("L") and len(c_up) >= 4 and c_up[1:2].isdigit():
            return AccountClassification.LIABILITY, "BS"
        if c_up.startswith("E") and len(c_up) >= 4 and c_up[1:2].isdigit() and (raw_type is None or raw_type == AccountClassification.EQUITY or len(c_up) >= 7):
            return AccountClassification.EQUITY, "BS"

        # 2. Explicit P&L profit subtotals & equity-accounted investee lines (must precede BS 'equity' match)
        if c_up in ("IS", "PL", "P&L", "PBT", "PAT"):
            return AccountClassification.INCOME, "PL"
        if any(k in (own or lbl) for k in ("profit for the year", "profit after tax", "profit before tax", "profit before ", "share of loss", "share of profit", "equity accounted", "exceptional item")):
            if raw_type in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                return raw_type, "PL"
            if any(k in (own or lbl) for k in ("share of loss", "exceptional item")) and "profit before" not in (own or lbl):
                return AccountClassification.EXPENSE, "PL"
            return AccountClassification.INCOME, "PL"

        # 3. Own-label BS disambiguation (prevents ancestor 'Total Equity and Liabilities' from overriding 'Equity')
        if own:
            own_oci = bool(re.search(r"\bother\s+comprehensive\b|\boci\b", own))
            if own_oci:
                return AccountClassification.EQUITY, "BS"
            if ("equity" in own or "non-controlling" in own or "non controlling" in own) and "liabilit" not in own and "equity accounted" not in own:
                return AccountClassification.EQUITY, "BS"
            if "liabilit" in own:
                return AccountClassification.LIABILITY, "BS"
            if "asset" in own:
                return AccountClassification.ASSET, "BS"

        # 4. Hierarchy / L3 / L4 text context (check Asset/Liability/Equity before generic 'tax'/'income')
        if has_oci:
            return AccountClassification.EQUITY, "BS"
        if "balance sheet" in lbl:
            return AccountClassification.ASSET, "BS"
        if "equity" in lbl and "liabilit" not in lbl and "equity accounted" not in lbl:
            return AccountClassification.EQUITY, "BS"
        if "liabilit" in lbl or "deferred revenue" in lbl or "unearned income" in lbl:
            return AccountClassification.LIABILITY, "BS"
        if "asset" in lbl:
            return AccountClassification.ASSET, "BS"
        if any(k in lbl for k in ("income tax", "current tax", "deferred tax", "tax expense", "provision for tax")):
            return AccountClassification.EXPENSE, "PL"
        if any(k in lbl for k in ("income", "revenue", "profit for the year", "profit and loss", "profit & loss", "statement of profit")):
            return AccountClassification.INCOME, "PL"
        if any(k in lbl for k in ("expense", "cost", "tax")):
            return AccountClassification.EXPENSE, "PL"

        if raw_type is not None:
            stmt = "PL" if raw_type in (AccountClassification.INCOME, AccountClassification.EXPENSE) else "BS"
            return raw_type, stmt
        return AccountClassification.ASSET, "BS"

    def max_level(self) -> int:
        """Returns the highest structural level number present across all items."""
        return max((it.max_level() for it in self.items.values()), default=0)

    @staticmethod
    def _clone_nlevel_nodes(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for nd in nodes:
            c = dict(nd)
            c["section_path"] = list(nd.get("section_path") or [])
            c["direct_l0_codes"] = list(nd.get("direct_l0_codes") or [])
            c["children"] = ChartOfAccounts._clone_nlevel_nodes(nd.get("children") or [])
            out.append(c)
        return out

    @staticmethod
    def _clone_legacy_nodes(l3_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for l3 in l3_list:
            c3 = dict(l3)
            c3["direct_l0_codes"] = list(l3.get("direct_l0_codes") or [])
            c3["direct_l1"] = [dict(x, l0_codes=list(x.get("l0_codes") or [])) for x in (l3.get("direct_l1") or [])]
            l2_out: List[Dict[str, Any]] = []
            for l2 in (l3.get("l2_groups") or []):
                c2 = dict(l2)
                c2["direct_l0_codes"] = list(l2.get("direct_l0_codes") or [])
                c2["l1_items"] = [dict(x, l0_codes=list(x.get("l0_codes") or [])) for x in (l2.get("l1_items") or [])]
                l2_out.append(c2)
            c3["l2_groups"] = l2_out
            out.append(c3)
        return out

    def _get_hierarchy_tree_cached(self) -> Dict[str, Any]:
        """Builds or returns the memoized internal hierarchy tree (read-only)."""
        ck = self._items_cache_key()
        if self._tree_cache is not None and self._tree_cache[0] == ck:
            return self._tree_cache[1]
        built = self._build_hierarchy_tree_uncached()
        self._tree_cache = (ck, built)
        return built

    def get_hierarchy_tree(self) -> Dict[str, Any]:
        """Builds an ordered N-level (Level N -> ... -> Level 1 -> [L0 codes]) tree AND backward-compatible L3/L2/L1 projection.

        Supports arbitrary levels (0..N), sparse/skipped intermediate levels (e.g. L2 -> L0 directly),
        sequential rollup COAs, and denormalized COAs without promoting Level 0 accounts to Level 1.
        """
        cached = self._get_hierarchy_tree_cached()
        return {
            "has_hierarchy": cached["has_hierarchy"],
            "has_bs_hierarchy": cached["has_bs_hierarchy"],
            "has_pl_hierarchy": cached["has_pl_hierarchy"],
            "max_level": cached["max_level"],
            "BS": self._clone_legacy_nodes(cached["BS"]),
            "PL": self._clone_legacy_nodes(cached["PL"]),
            "nlevel_BS": self._clone_nlevel_nodes(cached["nlevel_BS"]),
            "nlevel_PL": self._clone_nlevel_nodes(cached["nlevel_PL"]),
            "l0_to_meta": cached["l0_to_meta"],
        }

    def _build_hierarchy_tree_uncached(self) -> Dict[str, Any]:
        trees: Dict[str, List[Dict[str, Any]]] = {"BS": [], "PL": []}
        nlevel_trees: Dict[str, List[Dict[str, Any]]] = {"BS": [], "PL": []}
        l0_to_meta: Dict[str, Dict[str, Any]] = {}
        cur_stmt = "BS"
        cur_l3: Optional[Dict[str, Any]] = None
        cur_l2: Optional[Dict[str, Any]] = None
        cur_l1: Optional[Dict[str, Any]] = None
        ctx_nodes: Dict[int, Dict[str, Any]] = {}
        ctx_stmt = "BS"
        in_pl_umbrella = False
        has_bs_hierarchy = False
        has_pl_hierarchy = False
        max_lvl_seen = 0

        l3_idx: Dict[str, Dict[str, Dict[str, Any]]] = {"BS": {}, "PL": {}}
        l2_idx: Dict[int, Dict[str, Dict[str, Any]]] = {}
        l1_idx: Dict[int, Dict[str, Dict[str, Any]]] = {}
        nlevel_idx: Dict[int, Dict[Tuple[int, str], Dict[str, Any]]] = {}
        existing_nlevel_keys: Dict[str, Set[Tuple[int, str]]] = {"BS": set(), "PL": set()}

        def _ensure_l3(stmt: str, title: str, code: str = "", cls_val: AccountClassification = AccountClassification.ASSET) -> Dict[str, Any]:
            tl = title.lower()
            hit = l3_idx[stmt].get(tl)
            if hit is not None:
                return hit
            node = {
                "title": title,
                "code": code,
                "account_type": cls_val.value,
                "l2_groups": [],
                "direct_l1": [],
                "direct_l0_codes": [],
            }
            trees[stmt].append(node)
            l3_idx[stmt][tl] = node
            return node

        def _ensure_l2(l3_node: Dict[str, Any], title: str, code: str = "") -> Dict[str, Any]:
            tl = title.lower()
            bucket = l2_idx.setdefault(id(l3_node), {})
            hit = bucket.get(tl)
            if hit is not None:
                return hit
            g = {"title": title, "code": code, "l1_items": [], "direct_l0_codes": []}
            l3_node["l2_groups"].append(g)
            bucket[tl] = g
            return g

        def _ensure_l1(parent_list: List[Dict[str, Any]], title: str, code: str, cls_val: AccountClassification, stmt: str, l3_lbl: str, l2_lbl: str) -> Dict[str, Any]:
            tl = title.lower()
            bucket = l1_idx.setdefault(id(parent_list), {})
            hit = bucket.get(tl)
            if hit is not None:
                return hit
            entry = {
                "title": title,
                "coa_code": code,
                "account_type": cls_val.value,
                "fs_statement": stmt,
                "l3": l3_lbl,
                "l2": l2_lbl,
                "l0_codes": [],
            }
            parent_list.append(entry)
            bucket[tl] = entry
            return entry

        def _ensure_nlevel_node(
            sibling_list: List[Dict[str, Any]],
            lvl: int,
            title: str,
            code: str,
            cls_val: AccountClassification,
            stmt: str,
            ancestors: List[str],
        ) -> Dict[str, Any]:
            key = (lvl, title.lower())
            bucket = nlevel_idx.setdefault(id(sibling_list), {})
            hit = bucket.get(key)
            if hit is not None:
                if code and not hit.get("code"):
                    hit["code"] = code
                return hit
            node = {
                "level": lvl,
                "title": title,
                "code": code,
                "account_type": cls_val.value,
                "fs_statement": stmt,
                "section_path": list(ancestors),
                "children": [],
                "direct_l0_codes": [],
            }
            sibling_list.append(node)
            bucket[key] = node
            existing_nlevel_keys[stmt].add(key)
            return node

        def _is_pl_container_title(title: str) -> bool:
            t = re.sub(r"\s+", " ", (title or "").strip().lower())
            if "reclassified" in t or "other comprehensive" in t:
                return False
            return any(k in t for k in ("profit for the year", "income statement", "profit and loss", "profit & loss", "statement of profit"))

        def _is_statement_divider_title(title: str) -> bool:
            t = re.sub(r"\s+", " ", (title or "").strip().lower())
            return t in ("bs", "is", "pl", "p&l", "balance sheet", "income statement", "profit and loss", "profit & loss", "statement of profit and loss")

        for item in self.items.values():
            lvls = item.get_levels_map()
            is_rollup = not item.is_level_0
            has_h_cols = bool(lvls)
            if has_h_cols:
                max_lvl_seen = max(max_lvl_seen, max(lvls.keys()))

            if is_rollup:
                # --- A. Update generalized N-level tree ---
                if lvls or item.account_name:
                    eff_lvls = dict(lvls)
                    if not eff_lvls and item.account_name and not _is_statement_divider_title(item.account_name):
                        eff_lvls = {1: item.account_name.strip()}
                    sorted_lvl_keys = sorted(eff_lvls.keys(), reverse=True)
                    lowest_lvl = sorted_lvl_keys[-1] if sorted_lvl_keys else None

                    for lvl_num in sorted_lvl_keys:
                        lbl_txt = eff_lvls[lvl_num].strip()
                        if not lbl_txt:
                            continue
                        # Clear context at and below this level
                        for k in list(ctx_nodes.keys()):
                            if k <= lvl_num:
                                ctx_nodes.pop(k, None)

                        if _is_statement_divider_title(lbl_txt):
                            _, div_stmt = self._infer_classification_from_labels(lbl_txt, item.account_type, item.account_code, own_label=lbl_txt)
                            ctx_stmt = "PL" if (item.fs_statement or "").upper() == "PL" else div_stmt
                            continue

                        explicit_stmt = (item.fs_statement or "").strip().upper()
                        cls_n, inf_stmt_n = self._infer_classification_from_labels(lbl_txt, item.account_type, item.account_code if lvl_num == lowest_lvl else "", own_label=lbl_txt)
                        has_higher_ctx = any(k > lvl_num for k in ctx_nodes)
                        if lvl_num >= 3 or not has_higher_ctx:
                            if explicit_stmt == "PL":
                                ctx_stmt = "PL"
                            elif cls_n in (AccountClassification.ASSET, AccountClassification.LIABILITY, AccountClassification.EQUITY):
                                ctx_stmt = "BS"
                            elif cls_n in (AccountClassification.INCOME, AccountClassification.EXPENSE):
                                ctx_stmt = "PL"
                            elif explicit_stmt in ("BS", "PL"):
                                ctx_stmt = explicit_stmt
                            else:
                                ctx_stmt = inf_stmt_n

                        # Prevent cross-statement ancestor leakage (e.g. BS Equity node must never wrap PL Income/Expenses/OCI)
                        if any(nd.get("fs_statement") != ctx_stmt for nd in ctx_nodes.values()):
                            ctx_nodes.clear()

                        ancestors_keys = sorted((k for k in ctx_nodes.keys() if k > lvl_num), reverse=True)
                        parent_node = ctx_nodes[ancestors_keys[-1]] if ancestors_keys else None
                        ancestors_titles = [ctx_nodes[k]["title"] for k in ancestors_keys]
                        target_siblings = parent_node["children"] if parent_node is not None else nlevel_trees[ctx_stmt]
                        node_code = item.account_code if lvl_num == lowest_lvl else ""
                        anc_ctx = " ".join(ancestors_titles + [lbl_txt])
                        cls_eff, _ = self._infer_classification_from_labels(anc_ctx, item.account_type, node_code, own_label=lbl_txt)
                        n_node = _ensure_nlevel_node(
                            target_siblings, lvl_num, lbl_txt, node_code, cls_eff, ctx_stmt, ancestors_titles
                        )
                        ctx_nodes[lvl_num] = n_node
                        if ctx_stmt == "PL":
                            has_pl_hierarchy = True
                        else:
                            has_bs_hierarchy = True

                # --- B. Update backward-compatible L3 -> L2 -> L1 tree ---
                top_higher = [lvls[k] for k in sorted(lvls.keys(), reverse=True) if k >= 4]
                if top_higher:
                    _, l4_stmt = self._infer_classification_from_labels(" ".join(top_higher), item.account_type, item.account_code)
                    cur_stmt = "PL" if (item.fs_statement or "").upper() == "PL" else l4_stmt
                    in_pl_umbrella = cur_stmt == "PL"
                    cur_l3 = None
                    cur_l2 = None
                    cur_l1 = None
                if item.level_3:
                    l3_title = item.level_3.strip()
                    cls_val, inferred_stmt = self._infer_classification_from_labels(l3_title, item.account_type, item.account_code)
                    explicit_stmt = (item.fs_statement or "").strip().upper()
                    if explicit_stmt == "PL" and not bool(re.search(r"\bother\s+comprehensive\b|\boci\b", l3_title.lower())):
                        cur_stmt = "PL"
                    elif cls_val in (AccountClassification.ASSET, AccountClassification.LIABILITY, AccountClassification.EQUITY):
                        cur_stmt = "BS"
                    elif explicit_stmt == "PL":
                        cur_stmt = "PL"
                    else:
                        cur_stmt = inferred_stmt
                    if _is_pl_container_title(l3_title):
                        in_pl_umbrella = True
                        cur_stmt = "PL"
                        cur_l3 = None
                    else:
                        in_pl_umbrella = False
                        cur_l3 = _ensure_l3(cur_stmt, l3_title, item.account_code, cls_val)
                    cur_l2 = None
                    cur_l1 = None
                if item.level_2:
                    l2_title = item.level_2.strip()
                    if cur_l3 is None or (in_pl_umbrella and cur_stmt == "PL"):
                        cls_l2, stmt_l2 = self._infer_classification_from_labels(l2_title, item.account_type, item.account_code)
                        cur_stmt = "PL" if (item.fs_statement or "").upper() == "PL" else stmt_l2
                        if cur_stmt == "PL":
                            cur_l3 = _ensure_l3("PL", l2_title, item.account_code, cls_l2)
                            cur_l2 = None
                        else:
                            cur_l3 = _ensure_l3(cur_stmt, "Balance Sheet", "", cls_l2)
                            cur_l2 = _ensure_l2(cur_l3, l2_title, item.account_code)
                            in_pl_umbrella = False
                    else:
                        cur_l2 = _ensure_l2(cur_l3, l2_title, item.account_code)
                    cur_l1 = None
                if item.level_1 or (not lvls and item.account_name):
                    l1_title = (item.level_1 or item.account_name or "").strip()
                    if not l1_title or _is_statement_divider_title(l1_title):
                        continue
                    if cur_l3 is None:
                        cls_val, inferred_stmt = self._infer_classification_from_labels(l1_title, item.account_type, item.account_code)
                        cur_stmt = "PL" if (item.fs_statement or "").upper() == "PL" else inferred_stmt
                        cur_l3 = _ensure_l3(cur_stmt, "Balance Sheet" if cur_stmt == "BS" else "Profit & Loss", "", cls_val)
                    l3_lbl = cur_l3["title"]
                    l2_lbl = cur_l2["title"] if cur_l2 else ""
                    cls_val, _ = self._infer_classification_from_labels(f"{l3_lbl} {l2_lbl} {l1_title}", item.account_type, item.account_code)
                    target_list = cur_l2["l1_items"] if cur_l2 is not None else cur_l3["direct_l1"]
                    cur_l1 = _ensure_l1(target_list, l1_title, item.account_code, cls_val, cur_stmt, l3_lbl, l2_lbl)
            elif has_h_cols:
                # Denormalized L0 row with inline Level columns (any levels N..1, even if Level 1 is skipped)
                explicit_stmt = (item.fs_statement or "").strip().upper()
                all_lbls = " ".join(lvls[k] for k in sorted(lvls.keys(), reverse=True))
                cls_val, stmt_h = self._infer_classification_from_labels(all_lbls, item.account_type, item.account_code)
                if explicit_stmt in ("BS", "PL") and (explicit_stmt == "PL" or cls_val not in (AccountClassification.INCOME, AccountClassification.EXPENSE)):
                    stmt_h = explicit_stmt
                if stmt_h == "PL":
                    has_pl_hierarchy = True
                else:
                    has_bs_hierarchy = True

                # Populate N-level tree: prefer matching an existing branch anywhere in nlevel_trees[stmt_h] so denormalized L0s don't duplicate N-level subtrees
                sorted_keys = sorted(lvls.keys(), reverse=True)
                filtered_pairs = [
                    (k, lvls[k].strip())
                    for k in sorted_keys
                    if lvls[k].strip()
                    and not _is_statement_divider_title(lvls[k].strip())
                    and not (stmt_h == "PL" and _is_pl_container_title(lvls[k].strip()))
                ]

                def _match_existing_chain(nodes_list: List[Dict[str, Any]], pairs: List[Tuple[int, str]]) -> Optional[Dict[str, Any]]:
                    if not pairs:
                        return None
                    target_lvl, target_lbl = pairs[0]
                    target_low = target_lbl.lower()
                    if (target_lvl, target_low) not in existing_nlevel_keys[stmt_h]:
                        return None
                    for nd in nodes_list:
                        if nd["level"] == target_lvl and nd["title"].lower() == target_low:
                            if len(pairs) == 1:
                                return nd
                            deeper = _match_existing_chain(nd.get("children") or [], pairs[1:])
                            if deeper is not None:
                                return deeper
                        deeper_nested = _match_existing_chain(nd.get("children") or [], pairs)
                        if deeper_nested is not None:
                            return deeper_nested
                    return None

                matched_leaf = _match_existing_chain(nlevel_trees[stmt_h], filtered_pairs)
                if matched_leaf is not None:
                    anc_titles = list(matched_leaf.get("section_path") or []) + [matched_leaf["title"]]
                    if item.account_code not in matched_leaf["direct_l0_codes"]:
                        matched_leaf["direct_l0_codes"].append(item.account_code)
                else:
                    parent_n: Optional[Dict[str, Any]] = None
                    anc_titles = []
                    for k, lbl_k in filtered_pairs:
                        sib_list = parent_n["children"] if parent_n is not None else nlevel_trees[stmt_h]
                        n_node = _ensure_nlevel_node(
                            sib_list, k, lbl_k, "", cls_val, stmt_h, anc_titles
                        )
                        anc_titles.append(lbl_k)
                        parent_n = n_node
                    if parent_n is not None and item.account_code not in parent_n["direct_l0_codes"]:
                        parent_n["direct_l0_codes"].append(item.account_code)

                # Populate legacy L3/L2/L1 projection
                l3_lbl = (item.level_3 or ("Balance Sheet" if stmt_h != "PL" else "Profit & Loss")).strip()
                l2_lbl = (item.level_2 or "").strip()
                l1_lbl = (item.level_1 or "").strip()
                l3_node = _ensure_l3(stmt_h, l3_lbl, "", cls_val)
                if l1_lbl:
                    target_list = _ensure_l2(l3_node, l2_lbl)["l1_items"] if l2_lbl else l3_node["direct_l1"]
                    l1_entry = _ensure_l1(target_list, l1_lbl, item.account_code, cls_val, stmt_h, l3_lbl, l2_lbl)
                    if item.account_code not in l1_entry["l0_codes"]:
                        l1_entry["l0_codes"].append(item.account_code)
                    l1_code_out = l1_entry["coa_code"]
                elif l2_lbl:
                    l2_node = _ensure_l2(l3_node, l2_lbl)
                    if item.account_code not in l2_node["direct_l0_codes"]:
                        l2_node["direct_l0_codes"].append(item.account_code)
                    l1_code_out = l2_node.get("code") or ""
                    l1_lbl = l2_lbl
                else:
                    if item.account_code not in l3_node["direct_l0_codes"]:
                        l3_node["direct_l0_codes"].append(item.account_code)
                    l1_code_out = l3_node.get("code") or ""
                    l1_lbl = l3_lbl

                l0_to_meta[item.account_code] = {
                    "account_type": cls_val,
                    "fs_statement": stmt_h,
                    "l3": l3_lbl,
                    "l2": l2_lbl,
                    "l1": l1_lbl,
                    "l1_code": l1_code_out,
                    "levels_path": anc_titles,
                }
            else:
                # Leaf L0 row following sequential rollup headers
                if ctx_nodes:
                    deepest_lvl = min(ctx_nodes.keys())
                    deepest_node = ctx_nodes[deepest_lvl]
                    if item.account_code not in deepest_node["direct_l0_codes"]:
                        deepest_node["direct_l0_codes"].append(item.account_code)
                    anc_path = list(deepest_node.get("section_path") or []) + [deepest_node["title"]]
                else:
                    anc_path = []

                if cur_l1 is not None:
                    if item.account_code not in cur_l1["l0_codes"]:
                        cur_l1["l0_codes"].append(item.account_code)
                    cls_val, stmt_eff = self._infer_classification_from_labels(
                        f"{cur_l1['l3']} {cur_l1['l2']} {cur_l1['title']}",
                        item.account_type,
                        item.account_code,
                    )
                    l0_to_meta[item.account_code] = {
                        "account_type": cls_val,
                        "fs_statement": stmt_eff,
                        "l3": cur_l1["l3"],
                        "l2": cur_l1["l2"],
                        "l1": cur_l1["title"],
                        "l1_code": cur_l1["coa_code"],
                        "levels_path": anc_path,
                    }
                elif cur_l2 is not None:
                    if item.account_code not in cur_l2["direct_l0_codes"]:
                        cur_l2["direct_l0_codes"].append(item.account_code)
                    l3_lbl = cur_l3["title"] if cur_l3 else ""
                    cls_val, stmt_eff = self._infer_classification_from_labels(
                        f"{l3_lbl} {cur_l2['title']}",
                        item.account_type,
                        item.account_code,
                    )
                    l0_to_meta[item.account_code] = {
                        "account_type": cls_val,
                        "fs_statement": stmt_eff,
                        "l3": l3_lbl,
                        "l2": cur_l2["title"],
                        "l1": cur_l2["title"],
                        "l1_code": cur_l2.get("code") or "",
                        "levels_path": anc_path,
                    }
                elif cur_l3 is not None:
                    if item.account_code not in cur_l3["direct_l0_codes"]:
                        cur_l3["direct_l0_codes"].append(item.account_code)
                    cls_val, stmt_eff = self._infer_classification_from_labels(
                        cur_l3["title"],
                        item.account_type,
                        item.account_code,
                    )
                    l0_to_meta[item.account_code] = {
                        "account_type": cls_val,
                        "fs_statement": stmt_eff,
                        "l3": cur_l3["title"],
                        "l2": "",
                        "l1": cur_l3["title"],
                        "l1_code": cur_l3.get("code") or "",
                        "levels_path": anc_path,
                    }
                else:
                    cls_val, stmt_eff = self._infer_classification_from_labels(item.account_name, item.account_type, item.account_code)
                    l0_to_meta[item.account_code] = {
                        "account_type": cls_val,
                        "fs_statement": stmt_eff,
                        "l3": "",
                        "l2": "",
                        "l1": "",
                        "l1_code": "",
                        "levels_path": [],
                    }

        has_h_any = bool(nlevel_trees["BS"] or nlevel_trees["PL"] or trees["BS"] or trees["PL"]) and (has_bs_hierarchy or has_pl_hierarchy or max_lvl_seen > 0)
        return {
            "has_hierarchy": has_h_any,
            "has_bs_hierarchy": bool(nlevel_trees["BS"] or trees["BS"]),
            "has_pl_hierarchy": bool(nlevel_trees["PL"] or trees["PL"]),
            "max_level": max_lvl_seen,
            "BS": trees["BS"],
            "PL": trees["PL"],
            "nlevel_BS": nlevel_trees["BS"],
            "nlevel_PL": nlevel_trees["PL"],
            "l0_to_meta": l0_to_meta,
        }

    def get_effective_classification(self, code: str) -> Optional[AccountClassification]:
        """Returns the context-aware AccountClassification for a COA code (fixing legacy parser heuristics)."""
        item = self.get_item(code)
        if not item:
            return None
        tree = self._get_hierarchy_tree_cached()
        meta = tree["l0_to_meta"].get(code)
        if meta and meta.get("account_type"):
            return meta["account_type"]
        lvls = item.get_levels_map()
        lbls = " ".join(lvls[k] for k in sorted(lvls.keys(), reverse=True))
        cls_val, _ = self._infer_classification_from_labels(
            f"{lbls} {item.account_name}",
            item.account_type,
            item.account_code,
        )
        return cls_val
