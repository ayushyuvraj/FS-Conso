"""Enterprise RBAC Persistence, Cryptography, Session & Company-Persona Manager."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fs_conso.config import config
from fs_conso.core.company_manager import company_manager
from fs_conso.core.rbac_catalog import (
    MASTER_CONTROLLER_ROLE_NAME,
    build_preset_permissions,
    normalize_permissions_map,
    resolve_effective_permissions,
)
from fs_conso.models.rbac import (
    AuthContext,
    AuthSessionRecord,
    CompanyPersona,
    RBACAuditEvent,
    UserAccount,
    UserCompanyBinding,
)


SESSION_COOKIE_NAME = "fs_conso_session"
SESSION_TTL_HOURS = 12
PBKDF2_ITERATIONS = 310_000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        s = str(ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:8]}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(str(tmp_path), str(path))


def _redact_secrets(msg: str) -> str:
    if not msg:
        return ""
    out = re.sub(r"AIza[A-Za-z0-9_-]{15,60}", "[REDACTED_KEY]", str(msg))
    out = re.sub(r"(key|api_key|token|password)=([^&\s]+)", r"\1=[REDACTED]", out, flags=re.IGNORECASE)
    return out


class RBACManager:
    """Thread-safe, fail-closed RBAC storage and authentication manager."""

    def __init__(self, rbac_dir: Optional[Path] = None, company_mgr=None):
        self.rbac_dir = Path(rbac_dir) if rbac_dir else (config.inputs_dir / "_rbac")
        self._explicit_company_mgr = company_mgr
        self._lock = threading.RLock()
        self._secret_key_cache: Optional[bytes] = None
        self._users_cache: Optional[Tuple[int, Dict[str, UserAccount]]] = None
        self._sessions_cache: Optional[Tuple[int, Dict[str, AuthSessionRecord]]] = None
        self._personas_cache: Dict[str, Tuple[int, Dict[str, CompanyPersona]]] = {}
        self._has_master_cache: Optional[Tuple[int, bool]] = None

    @staticmethod
    def _mtime_ns(p: Path) -> int:
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return 0

    @property
    def company_mgr(self):
        if self._explicit_company_mgr is not None:
            return self._explicit_company_mgr
        web_app = sys.modules.get("fs_conso.web.app")
        if web_app is not None and hasattr(web_app, "company_manager"):
            return web_app.company_manager
        return company_manager

    @company_mgr.setter
    def company_mgr(self, value) -> None:
        self._explicit_company_mgr = value

    @property
    def users_file(self) -> Path:
        return self.rbac_dir / "users.json"

    @property
    def sessions_file(self) -> Path:
        return self.rbac_dir / "sessions.json"

    @property
    def secret_file(self) -> Path:
        return self.rbac_dir / "secret.key"

    @property
    def audit_log_file(self) -> Path:
        return self.rbac_dir / "audit_log.jsonl"

    @property
    def avatars_dir(self) -> Path:
        return self.rbac_dir / "avatars"

    def set_rbac_dir(self, new_dir: Path) -> None:
        """Re-points RBAC directory (used by test isolation fixtures)."""
        with self._lock:
            self.rbac_dir = Path(new_dir)
            self._secret_key_cache = None
            self._users_cache = None
            self._sessions_cache = None
            self._personas_cache.clear()
            self._has_master_cache = None

    # ------------------------------------------------------------------
    # Password & Cookie Cryptography
    # ------------------------------------------------------------------

    @staticmethod
    def hash_password(password: str) -> str:
        if not password or len(password) < 6:
            raise ValueError("Password must be at least 6 characters long.")
        salt = secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
        return "pbkdf2_sha256$%d$%s$%s" % (
            PBKDF2_ITERATIONS,
            base64.urlsafe_b64encode(salt).decode("ascii"),
            base64.urlsafe_b64encode(dk).decode("ascii"),
        )

    @staticmethod
    def verify_password(password: str, stored_hash: str) -> bool:
        try:
            parts = str(stored_hash or "").split("$")
            if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
                return False
            iters = int(parts[1])
            salt = base64.urlsafe_b64decode(parts[2].encode("ascii"))
            expected = base64.urlsafe_b64decode(parts[3].encode("ascii"))
            actual = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, iters)
            return hmac.compare_digest(actual, expected)
        except Exception:
            return False

    def _get_signing_secret(self) -> bytes:
        with self._lock:
            if self._secret_key_cache:
                return self._secret_key_cache
            self.rbac_dir.mkdir(parents=True, exist_ok=True)
            if self.secret_file.exists():
                raw = self.secret_file.read_text(encoding="utf-8").strip()
                if len(raw) >= 32:
                    self._secret_key_cache = raw.encode("utf-8")
                    return self._secret_key_cache
            generated = secrets.token_urlsafe(48)
            _atomic_write_text(self.secret_file, generated)
            self._secret_key_cache = generated.encode("utf-8")
            return self._secret_key_cache

    def sign_session_id(self, session_id: str) -> str:
        secret = self._get_signing_secret()
        sig = hmac.new(secret, session_id.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{session_id}.{sig}"

    def verify_session_cookie(self, cookie_val: Optional[str]) -> Optional[str]:
        if not cookie_val or "." not in cookie_val:
            return None
        try:
            session_id, sig = cookie_val.rsplit(".", 1)
            if not session_id or not sig:
                return None
            secret = self._get_signing_secret()
            expected_sig = hmac.new(secret, session_id.encode("utf-8"), hashlib.sha256).hexdigest()
            if hmac.compare_digest(sig, expected_sig):
                return session_id
            return None
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Low-Level JSON Store Helpers
    # ------------------------------------------------------------------

    def _load_users_unlocked(self) -> Dict[str, UserAccount]:
        if not self.users_file.exists():
            self._users_cache = None
            return {}
        mt = self._mtime_ns(self.users_file)
        if self._users_cache is not None and self._users_cache[0] == mt:
            return dict(self._users_cache[1])
        try:
            raw = json.loads(self.users_file.read_text(encoding="utf-8"))
            out: Dict[str, UserAccount] = {}
            for uid, udata in (raw.get("users") or {}).items():
                try:
                    u = UserAccount(**udata)
                    out[u.user_id] = u
                except Exception:
                    continue
            self._users_cache = (mt, out)
            return dict(out)
        except Exception:
            return {}

    def _save_users_unlocked(self, users: Dict[str, UserAccount]) -> None:
        payload = {"users": {uid: u.model_dump() for uid, u in users.items()}}
        _atomic_write_text(self.users_file, json.dumps(payload, indent=2))
        self._users_cache = (self._mtime_ns(self.users_file), dict(users))
        self._has_master_cache = None

    def _load_sessions_unlocked(self) -> Dict[str, AuthSessionRecord]:
        if not self.sessions_file.exists():
            self._sessions_cache = None
            return {}
        mt = self._mtime_ns(self.sessions_file)
        if self._sessions_cache is not None and self._sessions_cache[0] == mt:
            now = _utc_now()
            return {
                sid: rec
                for sid, rec in self._sessions_cache[1].items()
                if (_parse_iso(rec.expires_at) or now) > now
            }
        try:
            raw = json.loads(self.sessions_file.read_text(encoding="utf-8"))
            now = _utc_now()
            all_recs: Dict[str, AuthSessionRecord] = {}
            for sid, sdata in (raw.get("sessions") or {}).items():
                try:
                    rec = AuthSessionRecord(**sdata)
                    all_recs[rec.session_id] = rec
                except Exception:
                    continue
            self._sessions_cache = (mt, all_recs)
            return {
                sid: rec
                for sid, rec in all_recs.items()
                if (_parse_iso(rec.expires_at) or now) > now
            }
        except Exception:
            return {}

    def _save_sessions_unlocked(self, sessions: Dict[str, AuthSessionRecord]) -> None:
        payload = {"sessions": {sid: s.model_dump() for sid, s in sessions.items()}}
        _atomic_write_text(self.sessions_file, json.dumps(payload, indent=2))
        self._sessions_cache = (self._mtime_ns(self.sessions_file), dict(sessions))

    def _personas_file(self, company_id: str) -> Path:
        prof = self.company_mgr.get_company(company_id)
        if not prof:
            raise ValueError(f"Company '{company_id}' not found.")
        cdir = self.company_mgr._company_dir(prof.company_id)
        return cdir / "rbac_personas.json"

    def _load_company_personas_unlocked(self, company_id: str) -> Dict[str, CompanyPersona]:
        pfile = self._personas_file(company_id)
        if not pfile.exists():
            self._personas_cache.pop(str(pfile), None)
            return {}
        mt = self._mtime_ns(pfile)
        cached = self._personas_cache.get(str(pfile))
        if cached is not None and cached[0] == mt:
            return dict(cached[1])
        try:
            raw = json.loads(pfile.read_text(encoding="utf-8"))
            out: Dict[str, CompanyPersona] = {}
            for pid, pdata in (raw.get("personas") or {}).items():
                try:
                    p = CompanyPersona(**pdata)
                    p.permissions = normalize_permissions_map(p.permissions)
                    out[p.persona_id] = p
                except Exception:
                    continue
            self._personas_cache[str(pfile)] = (mt, out)
            return dict(out)
        except Exception:
            return {}

    def _save_company_personas_unlocked(self, company_id: str, personas: Dict[str, CompanyPersona]) -> None:
        pfile = self._personas_file(company_id)
        payload = {"personas": {pid: p.model_dump() for pid, p in personas.items()}}
        _atomic_write_text(pfile, json.dumps(payload, indent=2))
        self._personas_cache[str(pfile)] = (self._mtime_ns(pfile), dict(personas))

    # ------------------------------------------------------------------
    # Audit Log
    # ------------------------------------------------------------------

    def record_audit_event(
        self,
        action: str,
        actor_user_id: str = "system",
        actor_username: str = "system",
        target: str = "",
        company_id: Optional[str] = None,
        details: str = "",
    ) -> None:
        ev = RBACAuditEvent(
            event_id=f"rbac_{uuid.uuid4().hex[:12]}",
            timestamp=_utc_iso(),
            actor_user_id=actor_user_id,
            actor_username=actor_username,
            action=action,
            target=_redact_secrets(target),
            company_id=company_id,
            details=_redact_secrets(details),
        )
        with self._lock:
            self.rbac_dir.mkdir(parents=True, exist_ok=True)
            with self.audit_log_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev.model_dump()) + "\n")

    def list_audit_events(self, limit: int = 200, action_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if not self.audit_log_file.exists():
                return []
            lines = self.audit_log_file.read_text(encoding="utf-8").splitlines()
            events: List[Dict[str, Any]] = []
            for line in reversed(lines):
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                    if action_filter and ev.get("action") != action_filter:
                        continue
                    events.append(ev)
                    if len(events) >= max(1, min(limit, 1000)):
                        break
                except Exception:
                    continue
            return events

    # ------------------------------------------------------------------
    # Bootstrap & Master Controller Initialization
    # ------------------------------------------------------------------

    def has_master_controller(self) -> bool:
        with self._lock:
            mt = self._mtime_ns(self.users_file)
            if self._has_master_cache is not None and self._has_master_cache[0] == mt and mt > 0:
                return self._has_master_cache[1]
            users = self._load_users_unlocked()
            res = any(u.is_master_controller and u.is_active for u in users.values())
            if mt > 0:
                self._has_master_cache = (mt, res)
            return res

    def ensure_env_bootstrap(self) -> None:
        """Auto-provisions initial CFO from .env if no Master Controller exists yet."""
        mt = self._mtime_ns(self.users_file)
        if self._has_master_cache is not None and self._has_master_cache[0] == mt and self._has_master_cache[1]:
            return
        with self._lock:
            if self.has_master_controller():
                return
            env_user = (os.getenv("FS_CONSO_ADMIN_USERNAME") or os.getenv("FS_CONSO_ADMIN_EMAIL") or "").strip()
            env_pass = (os.getenv("FS_CONSO_ADMIN_PASSWORD") or "").strip()
            env_name = (os.getenv("FS_CONSO_ADMIN_NAME") or "Product Controller (CFO)").strip()
            if env_user and len(env_pass) >= 6:
                email = env_user if "@" in env_user else (os.getenv("FS_CONSO_ADMIN_EMAIL") or "")
                username = env_user.split("@")[0] if "@" in env_user else env_user
                self.setup_master_controller(
                    username=username,
                    password=env_pass,
                    display_name=env_name,
                    email=email,
                )

    def setup_master_controller(
        self,
        username: str,
        password: str,
        display_name: str = "Product Controller (CFO)",
        email: str = "",
    ) -> UserAccount:
        with self._lock:
            if self.has_master_controller():
                raise PermissionError("A Product Controller (CFO) account is already initialized.")
            clean_user = (username or "").strip().lower()
            clean_email = (email or "").strip().lower()
            users = self._load_users_unlocked()
            if any(u.username == clean_user for u in users.values()):
                raise ValueError(f"Username '{clean_user}' already exists.")
            now = _utc_iso()
            uid = f"usr_{uuid.uuid4().hex[:10]}"
            acct = UserAccount(
                user_id=uid,
                username=clean_user,
                email=clean_email,
                display_name=display_name or "Product Controller (CFO)",
                password_hash=self.hash_password(password),
                is_master_controller=True,
                is_active=True,
                assignments=[],
                created_at=now,
                updated_at=now,
            )
            users[uid] = acct
            self._save_users_unlocked(users)
            self.record_audit_event(
                action="SETUP_CFO",
                actor_user_id=uid,
                actor_username=acct.username,
                target=acct.username,
                details="Initialized immutable Product Controller (CFO) master account.",
            )
            return acct

    # ------------------------------------------------------------------
    # Authentication & Session Lifecycle
    # ------------------------------------------------------------------

    def authenticate_and_create_session(self, identifier: str, password: str) -> Tuple[UserAccount, AuthSessionRecord, str]:
        ident = (identifier or "").strip().lower()
        with self._lock:
            users = self._load_users_unlocked()
            matched: Optional[UserAccount] = None
            for u in users.values():
                if u.username == ident or (u.email and u.email.lower() == ident):
                    matched = u
                    break
            if not matched or not matched.is_active or not self.verify_password(password, matched.password_hash):
                self.record_audit_event(
                    action="LOGIN_FAILED",
                    actor_username=ident or "unknown",
                    target=ident or "unknown",
                    details="Invalid credentials or inactive account.",
                )
                raise ValueError("Invalid username/email or password.")

            now = _utc_now()
            matched.last_login_at = _utc_iso(now)
            matched.updated_at = _utc_iso(now)
            users[matched.user_id] = matched
            self._save_users_unlocked(users)

            rec = self._create_session_unlocked(matched.user_id)
            cookie_val = self.sign_session_id(rec.session_id)
            self.record_audit_event(
                action="LOGIN",
                actor_user_id=matched.user_id,
                actor_username=matched.username,
                target=matched.username,
                details="User signed in.",
            )
            return matched, rec, cookie_val

    def _create_session_unlocked(
        self,
        user_id: str,
        preview_company_id: Optional[str] = None,
        preview_persona_id: Optional[str] = None,
    ) -> AuthSessionRecord:
        sessions = self._load_sessions_unlocked()
        now = _utc_now()
        sid = secrets.token_urlsafe(24)
        rec = AuthSessionRecord(
            session_id=sid,
            user_id=user_id,
            csrf_token=secrets.token_urlsafe(24),
            created_at=_utc_iso(now),
            expires_at=_utc_iso(now + timedelta(hours=SESSION_TTL_HOURS)),
            preview_company_id=preview_company_id,
            preview_persona_id=preview_persona_id,
        )
        sessions[sid] = rec
        self._save_sessions_unlocked(sessions)
        return rec

    def invalidate_session(self, session_id: Optional[str], actor_username: str = "system") -> None:
        if not session_id:
            return
        with self._lock:
            sessions = self._load_sessions_unlocked()
            rec = sessions.pop(session_id, None)
            if rec:
                self._save_sessions_unlocked(sessions)
                self.record_audit_event(
                    action="LOGOUT",
                    actor_user_id=rec.user_id,
                    actor_username=actor_username,
                    target=session_id[:10],
                    details="Session terminated.",
                )

    def invalidate_user_sessions(self, user_id: str, keep_session_id: Optional[str] = None) -> List[str]:
        removed: List[str] = []
        with self._lock:
            sessions = self._load_sessions_unlocked()
            kept: Dict[str, AuthSessionRecord] = {}
            for sid, s in sessions.items():
                if s.user_id == user_id and sid != keep_session_id:
                    removed.append(sid)
                else:
                    kept[sid] = s
            if removed:
                self._save_sessions_unlocked(kept)
        return removed

    def rotate_session_for_preview(
        self,
        old_session_id: str,
        user_id: str,
        preview_company_id: Optional[str],
        preview_persona_id: Optional[str],
    ) -> Tuple[AuthSessionRecord, str]:
        """Regenerates session ID when entering or exiting preview mode (anti-fixation)."""
        with self._lock:
            sessions = self._load_sessions_unlocked()
            sessions.pop(old_session_id, None)
            self._save_sessions_unlocked(sessions)
            rec = self._create_session_unlocked(
                user_id=user_id,
                preview_company_id=preview_company_id,
                preview_persona_id=preview_persona_id,
            )
            return rec, self.sign_session_id(rec.session_id)

    # ------------------------------------------------------------------
    # Dynamic Request-Time AuthContext Resolution (Zero Stale Cache)
    # ------------------------------------------------------------------

    def resolve_auth_context(
        self,
        cookie_val: Optional[str],
        requested_company_id: Optional[str] = None,
    ) -> Optional[AuthContext]:
        session_id = self.verify_session_cookie(cookie_val)
        if not session_id:
            return None

        with self._lock:
            sessions = self._load_sessions_unlocked()
            rec = sessions.get(session_id)
            if not rec:
                return None

            users = self._load_users_unlocked()
            user = users.get(rec.user_id)
            if not user or not user.is_active:
                return None

            all_companies = self.company_mgr.list_companies()
            valid_company_ids = [c["company_id"] for c in all_companies]
            valid_company_set = set(valid_company_ids)

            # Preview mode (CFO only) — fail-closed if preview company/persona was deleted
            if user.is_master_controller and (rec.preview_company_id or rec.preview_persona_id):
                prof = self.company_mgr.get_company(rec.preview_company_id) if rec.preview_company_id else None
                persona = None
                if prof and rec.preview_persona_id:
                    personas = self._load_company_personas_unlocked(prof.company_id)
                    persona = personas.get(rec.preview_persona_id)
                if prof and persona:
                    eff = resolve_effective_permissions(
                        is_master_controller=False,
                        persona_permissions=persona.permissions,
                        is_preview_active=True,
                    )
                    return AuthContext(
                        user_id=user.user_id,
                        username=user.username,
                        email=user.email,
                        display_name=user.display_name,
                        is_master_controller=True,
                        is_preview_active=True,
                        session_id=rec.session_id,
                        csrf_token=rec.csrf_token,
                        active_company_id=prof.company_id,
                        active_persona_id=persona.persona_id,
                        active_persona_name=persona.name,
                        allowed_company_ids=[prof.company_id],
                        assignments=user.assignments,
                        avatar_updated_at=user.avatar_updated_at,
                        effective_permissions=eff,
                    )
                # Stale preview target: stay in fail-closed preview mode rather than silently re-escalating to CFO
                return AuthContext(
                    user_id=user.user_id,
                    username=user.username,
                    email=user.email,
                    display_name=user.display_name,
                    is_master_controller=True,
                    is_preview_active=True,
                    session_id=rec.session_id,
                    csrf_token=rec.csrf_token,
                    active_company_id=None,
                    active_persona_id=rec.preview_persona_id,
                    active_persona_name="Preview Unavailable (Removed)",
                    allowed_company_ids=[],
                    assignments=user.assignments,
                    avatar_updated_at=user.avatar_updated_at,
                    effective_permissions=resolve_effective_permissions(False, {}, is_preview_active=True),
                )

            # Standard Master Controller (CFO)
            if user.is_master_controller:
                active_cid = None
                if requested_company_id:
                    p = self.company_mgr.get_company(requested_company_id)
                    if p:
                        active_cid = p.company_id
                if not active_cid and valid_company_ids:
                    active_cid = valid_company_ids[0]
                return AuthContext(
                    user_id=user.user_id,
                    username=user.username,
                    email=user.email,
                    display_name=user.display_name,
                    is_master_controller=True,
                    is_preview_active=False,
                    session_id=rec.session_id,
                    csrf_token=rec.csrf_token,
                    active_company_id=active_cid,
                    active_persona_id="__master_cfo__",
                    active_persona_name=MASTER_CONTROLLER_ROLE_NAME,
                    allowed_company_ids=valid_company_ids,
                    assignments=user.assignments,
                    avatar_updated_at=user.avatar_updated_at,
                    effective_permissions=resolve_effective_permissions(True),
                )

            # Standard Company-Scoped User
            clean_bindings: List[UserCompanyBinding] = []
            allowed_ids: List[str] = []
            binding_map: Dict[str, str] = {}
            for b in user.assignments:
                prof = self.company_mgr.get_company(b.company_id)
                if not prof or prof.company_id not in valid_company_set:
                    continue
                if prof.company_id in binding_map:
                    continue
                clean_bindings.append(UserCompanyBinding(company_id=prof.company_id, persona_id=b.persona_id))
                allowed_ids.append(prof.company_id)
                binding_map[prof.company_id] = b.persona_id

            active_cid = None
            if requested_company_id:
                req_prof = self.company_mgr.get_company(requested_company_id)
                if req_prof and req_prof.company_id in binding_map:
                    active_cid = req_prof.company_id
            if not active_cid and allowed_ids:
                active_cid = allowed_ids[0]

            active_persona: Optional[CompanyPersona] = None
            if active_cid:
                personas = self._load_company_personas_unlocked(active_cid)
                active_persona = personas.get(binding_map.get(active_cid, ""))

            eff = resolve_effective_permissions(
                is_master_controller=False,
                persona_permissions=active_persona.permissions if active_persona else {},
                is_preview_active=False,
            )
            return AuthContext(
                user_id=user.user_id,
                username=user.username,
                email=user.email,
                display_name=user.display_name,
                is_master_controller=False,
                is_preview_active=False,
                session_id=rec.session_id,
                csrf_token=rec.csrf_token,
                active_company_id=active_cid,
                active_persona_id=active_persona.persona_id if active_persona else None,
                active_persona_name=active_persona.name if active_persona else "Unassigned / Restricted",
                allowed_company_ids=allowed_ids,
                assignments=clean_bindings,
                avatar_updated_at=user.avatar_updated_at,
                effective_permissions=eff,
            )

    # ------------------------------------------------------------------
    # Company-Scoped Persona CRUD
    # ------------------------------------------------------------------

    def list_company_personas(self, company_id: str) -> List[CompanyPersona]:
        prof = self.company_mgr.get_company(company_id)
        if not prof:
            raise ValueError(f"Company '{company_id}' not found.")
        with self._lock:
            personas = self._load_company_personas_unlocked(prof.company_id)
            return sorted(personas.values(), key=lambda p: p.name.lower())

    def get_company_persona(self, company_id: str, persona_id: str) -> Optional[CompanyPersona]:
        prof = self.company_mgr.get_company(company_id)
        if not prof:
            return None
        with self._lock:
            personas = self._load_company_personas_unlocked(prof.company_id)
            return personas.get(persona_id)

    def create_company_persona(
        self,
        company_id: str,
        name: str,
        description: str = "",
        preset_id: Optional[str] = None,
        permissions: Optional[Dict[str, bool]] = None,
        actor: Optional[AuthContext] = None,
    ) -> CompanyPersona:
        prof = self.company_mgr.get_company(company_id)
        if not prof:
            raise ValueError(f"Company '{company_id}' not found.")
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Persona name is required.")

        with self._lock:
            personas = self._load_company_personas_unlocked(prof.company_id)
            if any(p.name.lower() == clean_name.lower() for p in personas.values()):
                raise ValueError(f"A persona named '{clean_name}' already exists for {prof.company_name}.")

            if permissions is not None:
                norm_perms = normalize_permissions_map(permissions)
            else:
                norm_perms = build_preset_permissions(preset_id or "blank")

            now = _utc_iso()
            pid = f"per_{uuid.uuid4().hex[:10]}"
            persona = CompanyPersona(
                persona_id=pid,
                company_id=prof.company_id,
                name=clean_name,
                description=(description or "").strip(),
                preset_id=preset_id,
                permissions=norm_perms,
                created_by=actor.username if actor else "system",
                created_at=now,
                updated_at=now,
            )
            personas[pid] = persona
            self._save_company_personas_unlocked(prof.company_id, personas)
            self.record_audit_event(
                action="CREATE_PERSONA",
                actor_user_id=actor.user_id if actor else "system",
                actor_username=actor.username if actor else "system",
                target=f"{prof.company_id}:{persona.name}",
                company_id=prof.company_id,
                details=f"Created persona '{persona.name}' (preset={preset_id or 'custom'}).",
            )
            return persona

    def update_company_persona(
        self,
        company_id: str,
        persona_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        permissions: Optional[Dict[str, bool]] = None,
        actor: Optional[AuthContext] = None,
    ) -> CompanyPersona:
        prof = self.company_mgr.get_company(company_id)
        if not prof:
            raise ValueError(f"Company '{company_id}' not found.")
        with self._lock:
            personas = self._load_company_personas_unlocked(prof.company_id)
            persona = personas.get(persona_id)
            if not persona:
                raise ValueError(f"Persona '{persona_id}' not found in company '{prof.company_id}'.")

            if name is not None:
                clean_name = name.strip()
                if not clean_name:
                    raise ValueError("Persona name cannot be blank.")
                if any(p.persona_id != persona_id and p.name.lower() == clean_name.lower() for p in personas.values()):
                    raise ValueError(f"Another persona named '{clean_name}' already exists in {prof.company_name}.")
                persona.name = clean_name
            if description is not None:
                persona.description = description.strip()
            if permissions is not None:
                persona.permissions = normalize_permissions_map(permissions)
            persona.updated_at = _utc_iso()
            personas[persona_id] = persona
            self._save_company_personas_unlocked(prof.company_id, personas)
            self.record_audit_event(
                action="UPDATE_PERSONA",
                actor_user_id=actor.user_id if actor else "system",
                actor_username=actor.username if actor else "system",
                target=f"{prof.company_id}:{persona.name}",
                company_id=prof.company_id,
                details=f"Updated permissions/metadata for '{persona.name}'.",
            )
            return persona

    def clone_company_persona(
        self,
        source_company_id: str,
        source_persona_id: str,
        target_company_id: str,
        new_name: str,
        actor: Optional[AuthContext] = None,
    ) -> CompanyPersona:
        src = self.get_company_persona(source_company_id, source_persona_id)
        if not src:
            raise ValueError("Source persona not found.")
        return self.create_company_persona(
            company_id=target_company_id,
            name=new_name,
            description=src.description,
            preset_id=src.preset_id,
            permissions=dict(src.permissions),
            actor=actor,
        )

    def delete_company_persona(
        self,
        company_id: str,
        persona_id: str,
        force: bool = False,
        actor: Optional[AuthContext] = None,
    ) -> int:
        prof = self.company_mgr.get_company(company_id)
        if not prof:
            raise ValueError(f"Company '{company_id}' not found.")
        with self._lock:
            personas = self._load_company_personas_unlocked(prof.company_id)
            persona = personas.get(persona_id)
            if not persona:
                raise ValueError(f"Persona '{persona_id}' not found.")

            users = self._load_users_unlocked()
            assigned_users = [
                u for u in users.values()
                if any(b.company_id == prof.company_id and b.persona_id == persona_id for b in u.assignments)
            ]
            if assigned_users and not force:
                names = ", ".join(u.username for u in assigned_users[:5])
                raise ValueError(
                    f"Persona '{persona.name}' is currently assigned to {len(assigned_users)} user(s) ({names}). "
                    "Reassign them first or confirm force deletion."
                )

            # Cleanly detach from assigned users when forced
            detached_count = 0
            if assigned_users:
                for u in assigned_users:
                    u.assignments = [
                        b for b in u.assignments
                        if not (b.company_id == prof.company_id and b.persona_id == persona_id)
                    ]
                    u.updated_at = _utc_iso()
                    users[u.user_id] = u
                    detached_count += 1
                self._save_users_unlocked(users)

            del personas[persona_id]
            self._save_company_personas_unlocked(prof.company_id, personas)
            self.record_audit_event(
                action="DELETE_PERSONA",
                actor_user_id=actor.user_id if actor else "system",
                actor_username=actor.username if actor else "system",
                target=f"{prof.company_id}:{persona.name}",
                company_id=prof.company_id,
                details=f"Deleted persona '{persona.name}' (detached_users={detached_count}).",
            )
            return detached_count

    def cleanup_deleted_company_bindings(self, company_id: str) -> None:
        """Removes stale company assignments from users when a company workspace is deleted."""
        clean_cid = str(company_id or "").strip().lower()
        with self._lock:
            users = self._load_users_unlocked()
            changed = False
            for u in users.values():
                orig_len = len(u.assignments)
                u.assignments = [b for b in u.assignments if b.company_id.lower() != clean_cid]
                if len(u.assignments) != orig_len:
                    u.updated_at = _utc_iso()
                    changed = True
            if changed:
                self._save_users_unlocked(users)

    # ------------------------------------------------------------------
    # User Account CRUD
    # ------------------------------------------------------------------

    def _sanitize_user_public(self, u: UserAccount, company_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        if company_map is None:
            company_map = {c["company_id"]: c.get("company_name", c["company_id"]) for c in self.company_mgr.list_companies()}
        persona_cache: Dict[str, Dict[str, CompanyPersona]] = {}
        enriched_bindings = []
        for b in u.assignments:
            c_name = company_map.get(b.company_id, b.company_id)
            p_name = b.persona_id
            if b.company_id in company_map:
                if b.company_id not in persona_cache:
                    persona_cache[b.company_id] = self._load_company_personas_unlocked(b.company_id)
                p_obj = persona_cache[b.company_id].get(b.persona_id)
                if p_obj:
                    p_name = p_obj.name
            enriched_bindings.append({
                "company_id": b.company_id,
                "company_name": c_name,
                "persona_id": b.persona_id,
                "persona_name": p_name,
            })
        return {
            "user_id": u.user_id,
            "username": u.username,
            "email": u.email,
            "display_name": u.display_name,
            "is_master_controller": u.is_master_controller,
            "is_active": u.is_active,
            "assignments": enriched_bindings,
            "avatar_updated_at": u.avatar_updated_at,
            "avatar_url": (f"/api/auth/avatar/{u.user_id}?v={u.avatar_updated_at}" if u.avatar_updated_at else None),
            "created_at": u.created_at,
            "updated_at": u.updated_at,
            "last_login_at": u.last_login_at,
        }

    def list_users(self) -> List[Dict[str, Any]]:
        with self._lock:
            users = self._load_users_unlocked()
            company_map = {c["company_id"]: c.get("company_name", c["company_id"]) for c in self.company_mgr.list_companies()}
            return [
                self._sanitize_user_public(u, company_map=company_map)
                for u in sorted(users.values(), key=lambda x: (not x.is_master_controller, x.username))
            ]

    def _validate_bindings_unlocked(self, bindings: List[Dict[str, str]]) -> List[UserCompanyBinding]:
        seen_companies = set()
        validated: List[UserCompanyBinding] = []
        for item in bindings or []:
            cid = str(item.get("company_id") or "").strip()
            pid = str(item.get("persona_id") or "").strip()
            if not cid or not pid:
                raise ValueError("Each assignment must specify both company_id and persona_id.")
            prof = self.company_mgr.get_company(cid)
            if not prof:
                raise ValueError(f"Company '{cid}' does not exist.")
            if prof.company_id in seen_companies:
                raise ValueError(f"Duplicate assignment for company '{prof.company_name}'.")
            personas = self._load_company_personas_unlocked(prof.company_id)
            if pid not in personas:
                raise ValueError(f"Persona '{pid}' does not exist in company '{prof.company_name}'.")
            seen_companies.add(prof.company_id)
            validated.append(UserCompanyBinding(company_id=prof.company_id, persona_id=pid))
        return validated

    def create_user(
        self,
        username: str,
        password: str,
        display_name: str,
        email: str = "",
        is_master_controller: bool = False,
        assignments: Optional[List[Dict[str, str]]] = None,
        actor: Optional[AuthContext] = None,
    ) -> Dict[str, Any]:
        clean_user = (username or "").strip().lower()
        clean_email = (email or "").strip().lower()
        with self._lock:
            users = self._load_users_unlocked()
            if any(u.username == clean_user for u in users.values()):
                raise ValueError(f"Username '{clean_user}' already exists.")
            if clean_email and any(u.email and u.email.lower() == clean_email for u in users.values()):
                raise ValueError(f"Email '{clean_email}' is already registered.")

            validated_bindings = [] if is_master_controller else self._validate_bindings_unlocked(assignments or [])
            now = _utc_iso()
            uid = f"usr_{uuid.uuid4().hex[:10]}"
            acct = UserAccount(
                user_id=uid,
                username=clean_user,
                email=clean_email,
                display_name=display_name,
                password_hash=self.hash_password(password),
                is_master_controller=bool(is_master_controller),
                is_active=True,
                assignments=validated_bindings,
                created_at=now,
                updated_at=now,
            )
            users[uid] = acct
            self._save_users_unlocked(users)
            self.record_audit_event(
                action="CREATE_USER",
                actor_user_id=actor.user_id if actor else "system",
                actor_username=actor.username if actor else "system",
                target=acct.username,
                details=f"Created user '{acct.username}' (master={acct.is_master_controller}, companies={len(validated_bindings)}).",
            )
            return self._sanitize_user_public(acct)

    def update_user(
        self,
        user_id: str,
        display_name: Optional[str] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        is_master_controller: Optional[bool] = None,
        is_active: Optional[bool] = None,
        assignments: Optional[List[Dict[str, str]]] = None,
        actor: Optional[AuthContext] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            users = self._load_users_unlocked()
            target = users.get(user_id)
            if not target:
                raise ValueError("User not found.")

            active_cfos = [u for u in users.values() if u.is_master_controller and u.is_active]
            will_be_cfo = target.is_master_controller if is_master_controller is None else bool(is_master_controller)
            will_be_active = target.is_active if is_active is None else bool(is_active)

            if target.is_master_controller and target.is_active and (not will_be_cfo or not will_be_active):
                if len(active_cfos) <= 1:
                    raise ValueError("Cannot demote or deactivate the last active Product Controller (CFO).")
                if actor and actor.user_id == user_id:
                    raise ValueError("You cannot demote or deactivate your own active CFO account.")

            if display_name is not None:
                clean_dn = display_name.strip()
                if not clean_dn:
                    raise ValueError("Display name cannot be blank.")
                target.display_name = clean_dn
            if email is not None:
                clean_em = email.strip().lower()
                if clean_em and any(u.user_id != user_id and u.email and u.email.lower() == clean_em for u in users.values()):
                    raise ValueError(f"Email '{clean_em}' is already in use.")
                target.email = clean_em
            if password:
                target.password_hash = self.hash_password(password)
            if is_master_controller is not None:
                target.is_master_controller = bool(is_master_controller)
            if is_active is not None:
                target.is_active = bool(is_active)
            if assignments is not None:
                target.assignments = [] if target.is_master_controller else self._validate_bindings_unlocked(assignments)
            elif target.is_master_controller:
                target.assignments = []

            target.updated_at = _utc_iso()
            users[user_id] = target
            self._save_users_unlocked(users)
            if not target.is_active or password or is_master_controller is not None:
                self.invalidate_user_sessions(user_id)
            self.record_audit_event(
                action="UPDATE_USER",
                actor_user_id=actor.user_id if actor else "system",
                actor_username=actor.username if actor else "system",
                target=target.username,
                details=f"Updated user '{target.username}' (active={target.is_active}, master={target.is_master_controller}).",
            )
            return self._sanitize_user_public(target)

    def delete_user(self, user_id: str, actor: Optional[AuthContext] = None) -> None:
        with self._lock:
            users = self._load_users_unlocked()
            target = users.get(user_id)
            if not target:
                raise ValueError("User not found.")
            if actor and actor.user_id == user_id:
                raise ValueError("You cannot delete your own currently signed-in account.")
            if target.is_master_controller and target.is_active:
                active_cfos = [u for u in users.values() if u.is_master_controller and u.is_active]
                if len(active_cfos) <= 1:
                    raise ValueError("Cannot delete the last active Product Controller (CFO).")
            del users[user_id]
            self._save_users_unlocked(users)
            self._delete_avatar_files_unlocked(user_id)
            self.invalidate_user_sessions(user_id)
            self.record_audit_event(
                action="DELETE_USER",
                actor_user_id=actor.user_id if actor else "system",
                actor_username=actor.username if actor else "system",
                target=target.username,
                details=f"Deleted user '{target.username}'.",
            )

    def change_own_password(
        self,
        user_id: str,
        current_password: str,
        new_password: str,
        keep_session_id: Optional[str] = None,
    ) -> None:
        with self._lock:
            users = self._load_users_unlocked()
            u = users.get(user_id)
            if not u or not u.is_active:
                raise ValueError("User account not found.")
            if not self.verify_password(current_password, u.password_hash):
                raise ValueError("Current password is incorrect.")
            u.password_hash = self.hash_password(new_password)
            u.updated_at = _utc_iso()
            users[user_id] = u
            self._save_users_unlocked(users)
            self.invalidate_user_sessions(user_id, keep_session_id=keep_session_id)
            self.record_audit_event(
                action="CHANGE_PASSWORD",
                actor_user_id=u.user_id,
                actor_username=u.username,
                target=u.username,
                details="User updated password.",
            )


    # ------------------------------------------------------------------
    # Profile Avatar Storage (Strict Magic-Byte Validation & Containment)
    # ------------------------------------------------------------------

    _MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MB
    _AVATAR_EXT_TO_MIME = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".webp": "image/webp",
    }

    @staticmethod
    def _safe_avatar_stem(user_id: str) -> str:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "", str(user_id or ""))
        if not safe:
            raise ValueError("Invalid user identifier.")
        return safe

    @classmethod
    def _detect_avatar_ext(cls, content: bytes) -> str:
        if not content:
            raise ValueError("Uploaded image is empty.")
        if len(content) > cls._MAX_AVATAR_BYTES:
            raise ValueError("Profile photo must be 2 MB or smaller.")
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if content.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return ".webp"
        raise ValueError("Only PNG, JPEG, or WebP images are permitted for profile photos.")

    def _delete_avatar_files_unlocked(self, user_id: str) -> None:
        try:
            stem = self._safe_avatar_stem(user_id)
        except ValueError:
            return
        if not self.avatars_dir.exists():
            return
        root = self.avatars_dir.resolve()
        for ext in self._AVATAR_EXT_TO_MIME:
            cand = (root / f"{stem}{ext}").resolve()
            if cand.is_relative_to(root) and cand.exists():
                try:
                    cand.unlink()
                except Exception:
                    pass

    def get_user_avatar_path(self, user_id: str) -> Optional[Tuple[Path, str]]:
        try:
            stem = self._safe_avatar_stem(user_id)
        except ValueError:
            return None
        if not self.avatars_dir.exists():
            return None
        root = self.avatars_dir.resolve()
        for ext, mime in self._AVATAR_EXT_TO_MIME.items():
            cand = (root / f"{stem}{ext}").resolve()
            if cand.is_relative_to(root) and cand.is_file():
                return cand, mime
        return None

    def set_user_avatar(self, user_id: str, content: bytes) -> str:
        ext = self._detect_avatar_ext(content)
        stem = self._safe_avatar_stem(user_id)
        with self._lock:
            users = self._load_users_unlocked()
            u = users.get(user_id)
            if not u or not u.is_active:
                raise ValueError("User account not found.")
            self.avatars_dir.mkdir(parents=True, exist_ok=True)
            root = self.avatars_dir.resolve()
            self._delete_avatar_files_unlocked(user_id)
            dest = (root / f"{stem}{ext}").resolve()
            if not dest.is_relative_to(root):
                raise ValueError("Invalid avatar path.")
            tmp = dest.with_suffix(ext + f".{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_bytes(content)
            os.replace(tmp, dest)
            version_tag = str(int(_utc_now().timestamp() * 1000))
            u.avatar_updated_at = version_tag
            u.updated_at = _utc_iso()
            users[user_id] = u
            self._save_users_unlocked(users)
            self.record_audit_event(
                action="UPDATE_AVATAR",
                actor_user_id=u.user_id,
                actor_username=u.username,
                target=u.username,
                details=f"Updated profile photo ({ext}).",
            )
            return version_tag

    def delete_user_avatar(self, user_id: str) -> None:
        with self._lock:
            users = self._load_users_unlocked()
            u = users.get(user_id)
            if not u or not u.is_active:
                raise ValueError("User account not found.")
            self._delete_avatar_files_unlocked(user_id)
            u.avatar_updated_at = None
            u.updated_at = _utc_iso()
            users[user_id] = u
            self._save_users_unlocked(users)
            self.record_audit_event(
                action="DELETE_AVATAR",
                actor_user_id=u.user_id,
                actor_username=u.username,
                target=u.username,
                details="Removed profile photo.",
            )


rbac_manager = RBACManager()
