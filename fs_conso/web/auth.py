"""Certified Personnel Authentication Gate & Serverless Session Serialization.

Provides HMAC-SHA256 signed HttpOnly cookie authentication when APP_ACCESS_CODE
or AUTHORIZED_USERS is configured in the environment. When neither is configured
(e.g., local development), authentication is disabled transparently.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, Body, HTTPException, Request, Response

from fs_conso.agent.state import ConsolidationState
from fs_conso.config import config

AUTH_COOKIE_NAME = "fs_auth"
SESSION_COOKIE_NAME = "fs_session_id"
AUTH_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days

auth_router = APIRouter(prefix="/api/auth", tags=["auth"])


def _parse_authorized_users() -> Dict[str, str]:
    """Parses AUTHORIZED_USERS env var (JSON object or 'user1:pass1,user2:pass2')."""
    raw = (os.getenv("AUTHORIZED_USERS") or config.authorized_users_raw or "").strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return {
                    str(k).strip().lower(): str(v).strip()
                    for k, v in parsed.items()
                    if str(k).strip() and str(v).strip()
                }
        except Exception:
            return {}
    users: Dict[str, str] = {}
    for entry in raw.split(","):
        if ":" in entry:
            u, p = entry.split(":", 1)
            u_clean = u.strip().lower()
            p_clean = p.strip()
            if u_clean and p_clean:
                users[u_clean] = p_clean
    return users


def _get_shared_passcode() -> str:
    return (os.getenv("APP_ACCESS_CODE") or config.app_access_code or "").strip().strip("'\"")


def is_auth_enabled() -> bool:
    return bool(_get_shared_passcode() or _parse_authorized_users())


def requires_username() -> bool:
    users = _parse_authorized_users()
    return bool(users) and not bool(_get_shared_passcode())


def _get_signing_secret() -> bytes:
    explicit = (os.getenv("SESSION_SECRET") or config.session_secret or "").strip()
    if explicit:
        return hashlib.sha256(explicit.encode("utf-8")).digest()
    seed = f"fs-conso-auth:{_get_shared_passcode()}:{(os.getenv('AUTHORIZED_USERS') or config.authorized_users_raw or '')}"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def _sign_token(username: str, ttl_seconds: int = AUTH_TTL_SECONDS) -> str:
    payload = {
        "sub": username,
        "exp": int(time.time()) + ttl_seconds,
    }
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    sig = hmac.new(_get_signing_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_auth_token(token: Optional[str]) -> Optional[str]:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_get_signing_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return str(payload.get("sub") or "Authorized Personnel")
    except Exception:
        return None


def verify_credentials(username: Optional[str], passcode: Optional[str]) -> Optional[str]:
    """Verifies personnel credentials in constant time; returns authenticated identity or None."""
    clean_pass = str(passcode or "").strip()
    clean_user = str(username or "").strip().lower()
    if not clean_pass:
        return None

    users = _parse_authorized_users()
    if users:
        expected = users.get(clean_user)
        if expected and hmac.compare_digest(clean_pass, expected):
            return clean_user

    shared = _get_shared_passcode()
    if shared and hmac.compare_digest(clean_pass, shared):
        return clean_user or "Certified Personnel"

    return None


def get_authenticated_user(request: Request) -> Optional[str]:
    if not is_auth_enabled():
        return "local"
    token = request.cookies.get(AUTH_COOKIE_NAME)
    return verify_auth_token(token)


def get_or_create_session_id(request: Request) -> Tuple[str, bool]:
    raw = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if raw and re.match(r"^[a-zA-Z0-9_-]{8,64}$", raw):
        return raw, False
    return uuid.uuid4().hex, True


def serialize_session(session_obj: Any) -> Dict[str, Any]:
    state_dump = None
    if getattr(session_obj, "state", None) is not None:
        state_dump = session_obj.state.model_dump(mode="json")
    return {
        "active_company_id": session_obj.active_company_id,
        "active_run_id": session_obj.active_run_id,
        "active_run_name": session_obj.active_run_name,
        "is_launcher_active": bool(session_obj.is_launcher_active),
        "state": state_dump,
        "pending_approval_state": session_obj.pending_approval_state,
    }


def hydrate_session(session_obj: Any, data: Optional[Dict[str, Any]]) -> None:
    if not data:
        return
    session_obj.active_company_id = data.get("active_company_id")
    session_obj.active_run_id = data.get("active_run_id")
    session_obj.active_run_name = data.get("active_run_name")
    session_obj.is_launcher_active = bool(data.get("is_launcher_active", True))
    session_obj.pending_approval_state = data.get("pending_approval_state")
    state_dict = data.get("state")
    if isinstance(state_dict, dict):
        try:
            session_obj.state = ConsolidationState(**state_dict)
        except Exception:
            session_obj.state = None
    else:
        session_obj.state = None


@auth_router.get("/status")
async def auth_status(request: Request):
    enabled = is_auth_enabled()
    user = get_authenticated_user(request) if enabled else "local"
    return {
        "auth_required": enabled,
        "authenticated": bool(user),
        "user": user if enabled else None,
        "requires_username": requires_username(),
    }


@auth_router.post("/login")
async def auth_login(request: Request, response: Response, payload: Dict[str, Any] = Body(...)):
    if not is_auth_enabled():
        return {"success": True, "auth_required": False, "user": "local"}

    username = payload.get("username")
    passcode = payload.get("passcode")
    authed_user = verify_credentials(username, passcode)
    if not authed_user:
        raise HTTPException(status_code=401, detail="Invalid certified personnel credentials or passcode.")

    token = _sign_token(authed_user)
    is_https = request.url.scheme == "https" or config.is_vercel or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=AUTH_TTL_SECONDS,
        httponly=True,
        secure=is_https,
        samesite="lax",
        path="/",
    )
    return {"success": True, "auth_required": True, "authenticated": True, "user": authed_user}


@auth_router.post("/logout")
async def auth_logout(response: Response):
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
    return {"success": True}
