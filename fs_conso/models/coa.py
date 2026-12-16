"""Chart of Accounts (COA) domain models."""

from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple
from pydantic import BaseModel, Field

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
    level_4: Optional[str] = None  # Top statement group (e.g. Balance Sheet, Income Statement)
    level_3: Optional[str] = None  # Assets, Liabilities, Equity, Income, Expenses
    level_2: Optional[str] = None  # Non-Current Assets, Current Assets
    level_1: Optional[str] = None  # Property, Plant & Equipment
    level_0_account: Optional[str] = None  # Land, Buildings, Cash
    account_type: AccountClassification = AccountClassification.ASSET
    rollup_operator: RollUpOperator = RollUpOperator.ADDITION
    fs_statement: str = "BS"  # "BS" for Balance Sheet, "PL" for Profit & Loss
    fs_line: Optional[str] = None

    @property
    def is_level_0(self) -> bool:
        """Returns True only if this account is a leaf Level 0 account, not a Level 1/2/3/4 rollup header."""
        # Pure statement divider rows (e.g. Level 4 = 'Balance Sheet' / 'Income Statement') are not Level 0 leaf accounts
        if bool(self.level_1 or self.level_2 or self.level_3 or self.level_4):
            if self.level_0_account and str(self.level_0_account).strip():
                higher_names = {
                    str(h).strip().lower()
                    for h in (self.level_1, self.level_2, self.level_3, self.level_4)
                    if h
                }
                if str(self.level_0_account).strip().lower() not in higher_names:
                    return True
            return False
        if (self.account_code or "").strip().upper() in {"BS", "IS", "PL", "P&L"}:
            return False
        return bool(self.level_0_account and str(self.level_0_account).strip()) or bool(self.account_code)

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

    def add_item(self, item: COAItem) -> None:
        self.items[item.account_code] = item

    def get_item(self, code: str) -> Optional[COAItem]:
        return self.items.get(code)

    def get_level_0_items(self) -> List[COAItem]:
        """Returns only leaf Level 0 accounts eligible for mapping for this company."""
        l0_list = [item for item in self.items.values() if item.is_level_0]
        return l0_list if l0_list else list(self.items.values())

    def get_level_0_codes(self) -> Set[str]:
        """Set of valid Level 0 account codes."""
        return {item.account_code for item in self.get_level_0_items()}

    def find_by_name(self, name: str) -> Optional[COAItem]:
        normalized = name.strip().lower()
        for item in self.items.values():
            if item.account_name.strip().lower() == normalized:
                return item
        return None

    @staticmethod
    def _infer_classification_from_labels(
        label_text: str,
        raw_type: Optional[AccountClassification] = None,
        code: str = "",
    ) -> Tuple[AccountClassification, str]:
        """Infers (AccountClassification, fs_statement) from L3/L2/L1 labels, code prefix, and item type."""
        lbl = (label_text or "").strip().lower()
        c_up = (code or "").strip().upper()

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
        if c_up.startswith("E") and len(c_up) >= 4 and c_up[1:2].isdigit():
            return AccountClassification.EQUITY, "BS"

        # 2. Hierarchy / L3 / L4 text context
        if c_up in ("IS", "PL", "P&L"):
            return AccountClassification.INCOME, "PL"
        if any(k in lbl for k in ("other comprehensive", "oci")):
            return AccountClassification.EQUITY, "BS"
        if any(k in lbl for k in ("income", "revenue", "profit for the year", "profit and loss", "profit & loss", "statement of profit")):
            return AccountClassification.INCOME, "PL"
        if any(k in lbl for k in ("expense", "cost", "tax")):
            return AccountClassification.EXPENSE, "PL"
        if "balance sheet" in lbl:
            return AccountClassification.ASSET, "BS"
        if "equity" in lbl and "liabilit" not in lbl:
            return AccountClassification.EQUITY, "BS"
        if "liabilit" in lbl:
            return AccountClassification.LIABILITY, "BS"
        if "asset" in lbl:
            return AccountClassification.ASSET, "BS"

        if raw_type is not None:
            stmt = "PL" if raw_type in (AccountClassification.INCOME, AccountClassification.EXPENSE) else "BS"
            return raw_type, stmt
        return AccountClassification.ASSET, "BS"

    def get_hierarchy_tree(self) -> Dict[str, Any]:
        """Builds an ordered L3 -> L2 -> L1 -> [L0 codes] tree from the COA.

        Supports both sequential rollup COAs (where L3/L2/L1 appear as separate header rows
        above L0 leaf rows) and denormalized COAs (where L3/L2/L1 columns appear on L0 rows).
        """
        trees: Dict[str, List[Dict[str, Any]]] = {"BS": [], "PL": []}
        l0_to_meta: Dict[str, Dict[str, Any]] = {}
        cur_stmt = "BS"
        cur_l3: Optional[Dict[str, Any]] = None
        cur_l2: Optional[Dict[str, Any]] = None
        cur_l1: Optional[Dict[str, Any]] = None
        in_pl_umbrella = False
        has_hierarchy = False

        def _ensure_l3(stmt: str, title: str, code: str = "", cls_val: AccountClassification = AccountClassification.ASSET) -> Dict[str, Any]:
            for node in trees[stmt]:
                if node["title"].lower() == title.lower():
                    return node
            node = {
                "title": title,
                "code": code,
                "account_type": cls_val.value,
                "l2_groups": [],
                "direct_l1": [],
            }
            trees[stmt].append(node)
            return node

        def _ensure_l2(l3_node: Dict[str, Any], title: str, code: str = "") -> Dict[str, Any]:
            for g in l3_node["l2_groups"]:
                if g["title"].lower() == title.lower():
                    return g
            g = {"title": title, "code": code, "l1_items": []}
            l3_node["l2_groups"].append(g)
            return g

        def _ensure_l1(parent_list: List[Dict[str, Any]], title: str, code: str, cls_val: AccountClassification, stmt: str, l3_lbl: str, l2_lbl: str) -> Dict[str, Any]:
            for item in parent_list:
                if item["title"].lower() == title.lower():
                    return item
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
            return entry

        def _is_pl_container_title(title: str) -> bool:
            t = (title or "").strip().lower()
            return any(k in t for k in ("profit for the year", "income statement", "profit and loss", "profit & loss", "statement of profit"))

        for item in self.items.values():
            is_rollup = not item.is_level_0
            has_h_cols = bool(item.level_4 or item.level_3 or item.level_2 or item.level_1)
            if has_h_cols:
                has_hierarchy = True

            if is_rollup:
                if item.level_4:
                    _, l4_stmt = self._infer_classification_from_labels(item.level_4, item.account_type, item.account_code)
                    cur_stmt = "PL" if (item.fs_statement or "").upper() == "PL" else l4_stmt
                    in_pl_umbrella = cur_stmt == "PL"
                    cur_l3 = None
                    cur_l2 = None
                    cur_l1 = None
                if item.level_3:
                    l3_title = item.level_3.strip()
                    cls_val, inferred_stmt = self._infer_classification_from_labels(l3_title, item.account_type, item.account_code)
                    explicit_stmt = (item.fs_statement or "").strip().upper()
                    # Keep OCI under BS Equity presentation so Consolidated Assets == Equity + Liabilities
                    if cls_val in (AccountClassification.ASSET, AccountClassification.LIABILITY, AccountClassification.EQUITY):
                        cur_stmt = "BS"
                    elif explicit_stmt == "PL":
                        cur_stmt = "PL"
                    else:
                        cur_stmt = inferred_stmt
                    if cur_stmt == "PL" and _is_pl_container_title(l3_title):
                        # Container row like 'Profit for the Year' resets context so child Income/Expenses promote to clean PL L3s
                        in_pl_umbrella = True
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
                            # Split Income and Expenses as dedicated top-level L3s in PL when nested under a reset PL container
                            cur_l3 = _ensure_l3("PL", l2_title, item.account_code, cls_l2)
                            cur_l2 = None
                        else:
                            cur_l3 = _ensure_l3(cur_stmt, "Balance Sheet", "", cls_l2)
                            cur_l2 = _ensure_l2(cur_l3, l2_title, item.account_code)
                    else:
                        cur_l2 = _ensure_l2(cur_l3, l2_title, item.account_code)
                    cur_l1 = None
                if item.level_1 or (not item.level_4 and not item.level_3 and not item.level_2 and item.account_name):
                    l1_title = (item.level_1 or item.account_name or "").strip()
                    if not l1_title or l1_title.upper() in ("BS", "IS", "BALANCE SHEET", "INCOME STATEMENT"):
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
            elif has_h_cols and item.level_1:
                l3_lbl = (item.level_3 or ("Balance Sheet" if item.fs_statement != "PL" else "Profit & Loss")).strip()
                l2_lbl = (item.level_2 or "").strip()
                l1_lbl = item.level_1.strip()
                cls_val, stmt_h = self._infer_classification_from_labels(f"{l3_lbl} {l2_lbl} {l1_lbl}", item.account_type, item.account_code)
                if (item.fs_statement or "").strip().upper() == "PL" and cls_val not in (AccountClassification.EQUITY,):
                    stmt_h = "PL"
                l3_node = _ensure_l3(stmt_h, l3_lbl, "", cls_val)
                target_list = _ensure_l2(l3_node, l2_lbl)["l1_items"] if l2_lbl else l3_node["direct_l1"]
                l1_entry = _ensure_l1(target_list, l1_lbl, item.account_code, cls_val, stmt_h, l3_lbl, l2_lbl)
                if item.account_code not in l1_entry["l0_codes"]:
                    l1_entry["l0_codes"].append(item.account_code)
                l0_to_meta[item.account_code] = {
                    "account_type": cls_val,
                    "fs_statement": stmt_h,
                    "l3": l3_lbl,
                    "l2": l2_lbl,
                    "l1": l1_lbl,
                    "l1_code": l1_entry["coa_code"],
                }
            else:
                # Leaf L0 row following sequential rollup headers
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
                    }

        return {
            "has_hierarchy": has_hierarchy and bool(trees["BS"] or trees["PL"]),
            "BS": trees["BS"],
            "PL": trees["PL"],
            "l0_to_meta": l0_to_meta,
        }

    def get_effective_classification(self, code: str) -> Optional[AccountClassification]:
        """Returns the context-aware AccountClassification for a COA code (fixing legacy parser heuristics)."""
        item = self.get_item(code)
        if not item:
            return None
        tree = self.get_hierarchy_tree()
        meta = tree["l0_to_meta"].get(code)
        if meta and meta.get("account_type"):
            return meta["account_type"]
        cls_val, _ = self._infer_classification_from_labels(
            f"{item.level_3 or ''} {item.level_2 or ''} {item.level_1 or ''} {item.account_name}",
            item.account_type,
            item.account_code,
        )
        return cls_val
