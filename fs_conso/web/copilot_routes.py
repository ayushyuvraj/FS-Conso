"""Isolated FastAPI router for the purely additive Ambient AI Copilot layer."""

from __future__ import annotations

from collections import deque
import json
import threading
import time
from typing import Any, Deque, Dict, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from fs_conso.core.ambient_copilot import ambient_copilot_engine, sanitize_copilot_text
from fs_conso.models.copilot import (
    CopilotAskRequest,
    CopilotContextRequest,
    CopilotSettingsUpdate,
)


router = APIRouter(prefix="/api/copilot", tags=["copilot"])

_MAX_BYTES_CONTEXT = 16 * 1024
_MAX_BYTES_ASK = 12 * 1024
_MAX_BYTES_SMALL = 4 * 1024

_RATE_LIMITS = {
    "observe": (90, 60.0),
    "narrate": (12, 60.0),
    "ask": (8, 60.0),
    "settings": (30, 60.0),
}
_rate_lock = threading.Lock()
_rate_buckets: Dict[str, Deque[float]] = {}

_ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


def _get_session() -> Any:
    try:
        from fs_conso.web import app as web_app
        sess = getattr(web_app, "session", None)
        if sess is not None and hasattr(sess, "_target"):
            return sess._target()
        return sess
    except Exception:
        return None


def _get_auth_ctx() -> Any:
    try:
        from fs_conso.web.rbac_deps import get_current_auth_ctx_var
        return get_current_auth_ctx_var()
    except Exception:
        return None


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return str(request.client.host)
    return "127.0.0.1"


def _check_rate_limit(bucket_name: str, request: Request) -> None:
    limit, window = _RATE_LIMITS.get(bucket_name, (60, 60.0))
    key = f"{bucket_name}:{_client_ip(request)}"
    now = time.monotonic()
    with _rate_lock:
        dq = _rate_buckets.setdefault(key, deque())
        while dq and (now - dq[0]) > window:
            dq.popleft()
        if len(dq) >= limit:
            raise HTTPException(status_code=429, detail="Copilot rate limit exceeded. Please wait briefly.")
        dq.append(now)


def _verify_local_origin(request: Request) -> None:
    sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site POST requests are forbidden.")

    for hdr in ("origin", "referer"):
        raw = (request.headers.get(hdr) or "").strip()
        if not raw:
            continue
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        if host and host not in _ALLOWED_LOCAL_HOSTS:
            raise HTTPException(status_code=403, detail="Origin not permitted for Copilot endpoint.")


async def _parse_json_body(request: Request, max_bytes: int, model_cls: Any) -> Any:
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" not in ctype:
        raise HTTPException(status_code=415, detail="Content-Type must be application/json.")
    raw = await request.body()
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail="Request payload exceeds allowed size limit.")
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed JSON request body.")
    try:
        return model_cls(**data)
    except ValidationError as ve:
        raise HTTPException(status_code=422, detail=sanitize_copilot_text(str(ve), 300))


@router.get("/settings")
async def get_copilot_settings() -> Dict[str, Any]:
    """Returns persisted Copilot settings (zero secrets)."""
    try:
        return ambient_copilot_engine.get_settings().model_dump()
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to load Copilot settings.")


@router.post("/settings")
async def update_copilot_settings(request: Request) -> Dict[str, Any]:
    """Updates and persists Copilot settings atomically."""
    _verify_local_origin(request)
    _check_rate_limit("settings", request)
    patch = await _parse_json_body(request, _MAX_BYTES_SMALL, CopilotSettingsUpdate)
    try:
        updated = ambient_copilot_engine.update_settings(patch)
        return {"success": True, **updated.model_dump()}
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to persist Copilot settings.")


@router.get("/usage")
async def get_copilot_usage(client_safe_mode: bool = Query(default=False)) -> Dict[str, Any]:
    """Returns isolated Copilot token/cost stats (suppressed in Client-Safe Mode or non-CFO restricted scope)."""
    try:
        from fs_conso.web.rbac_deps import get_current_auth_ctx_var
        ctx = get_current_auth_ctx_var()
        effective_safe = bool(client_safe_mode)
        if ctx is not None and not (ctx.is_master_controller and not ctx.is_preview_active):
            effective_safe = True
        return ambient_copilot_engine.get_usage_stats(client_safe_mode=effective_safe)
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to read Copilot usage telemetry.")


@router.post("/observe")
async def observe_context(request: Request) -> Dict[str, Any]:
    """0ms Layer 1 deterministic digest + LRU cache check."""
    _verify_local_origin(request)
    _check_rate_limit("observe", request)
    ctx_req = await _parse_json_body(request, _MAX_BYTES_CONTEXT, CopilotContextRequest)
    try:
        resp = ambient_copilot_engine.observe(ctx_req, _get_session())
        return resp.model_dump()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to evaluate Copilot context.")


@router.post("/narrate")
async def narrate_context(request: Request) -> Dict[str, Any]:
    """Async cached Gemini enrichment on top of Layer 1 deterministic digest."""
    _verify_local_origin(request)
    _check_rate_limit("narrate", request)
    ctx_req = await _parse_json_body(request, _MAX_BYTES_CONTEXT, CopilotContextRequest)
    try:
        resp = await ambient_copilot_engine.narrate(ctx_req, _get_session())
        return resp.model_dump()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to generate Copilot narrative.")


@router.post("/ask")
async def ask_copilot(request: Request) -> Dict[str, Any]:
    """Scoped multi-turn contextual Q&A grounded strictly in verified screen + run facts."""
    _verify_local_origin(request)
    _check_rate_limit("ask", request)
    ask_req = await _parse_json_body(request, _MAX_BYTES_ASK, CopilotAskRequest)
    try:
        resp = await ambient_copilot_engine.ask(ask_req, _get_session(), auth_ctx=_get_auth_ctx())
        return resp.model_dump()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to answer Copilot query.")


@router.post("/ask/stream")
async def ask_copilot_stream(request: Request) -> StreamingResponse:
    """Streams validated, sanitized phrase chunks over SSE for organic conversational reveal."""
    _verify_local_origin(request)
    _check_rate_limit("ask", request)
    ask_req = await _parse_json_body(request, _MAX_BYTES_ASK, CopilotAskRequest)
    # Capture per-request session & auth context before BaseHTTPMiddleware resets ContextVars
    resolved_session = _get_session()
    resolved_auth = _get_auth_ctx()
    return StreamingResponse(
        ambient_copilot_engine.ask_stream(ask_req, resolved_session, auth_ctx=resolved_auth),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
