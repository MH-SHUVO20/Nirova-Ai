"""
NirovaAI — Dedicated Admin Panel API
====================================
Isolated from patient authentication:
- Uses dedicated ADMIN_EMAIL / ADMIN_PASSWORD from environment (fails closed if unset)
- Issues a separate HttpOnly cookie (admin_token) with audience 'nirovaai-admin'
- Rate-limited login with constant-time credential verification
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from jose import JWTError, jwt
from pydantic import BaseModel, EmailStr

from app.ai.llm_router import (
    get_llm_status,
    get_recent_llm_events,
    probe_providers,
    reset_provider_cooldowns,
)
from app.core import redis_client as redis_mod
from app.core.config import settings
from app.core.database import chat_sessions, llm_logs, users
from app.core.redis_client import blacklist_token, is_rate_limited, is_token_blacklisted

log = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["Admin"])
ADMIN_JWT_AUDIENCE = "nirovaai-admin"
RATE_LIMIT_WINDOW_SECONDS = 3600


class AdminLoginRequest(BaseModel):
    email: EmailStr
    password: str


def _client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _cookie_secure_flag(request: Request) -> bool:
    if settings.COOKIE_SECURE:
        return True
    if settings.DEBUG:
        return False
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").lower().strip()
    if forwarded_proto:
        return forwarded_proto == "https"
    return request.url.scheme == "https"


def _create_admin_token(email: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ADMIN_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": email,
        "role": "admin",
        "aud": ADMIN_JWT_AUDIENCE,
        "exp": expire,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _decode_admin_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            audience=ADMIN_JWT_AUDIENCE,
        )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin session invalid or expired.",
        )
    if payload.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return payload


async def require_admin(request: Request) -> dict:
    """Require a valid dedicated admin_token cookie (separate from user accounts)."""
    token = request.cookies.get(settings.ADMIN_COOKIE_NAME)
    if not token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required.",
        )

    payload = _decode_admin_token(token)
    token_jti = payload.get("jti")
    if token_jti and await is_token_blacklisted(token_jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin session has been revoked. Please sign in again.",
        )

    return {"email": payload.get("sub"), "role": "admin", "jti": token_jti}


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


@router.post("/login")
async def admin_login(data: AdminLoginRequest, request: Request):
    """Sign in to the dedicated Admin Panel using ADMIN_EMAIL / ADMIN_PASSWORD."""
    ip_key = _client_ip(request)
    if await is_rate_limited(
        f"rl:admin:login:{ip_key}",
        settings.ADMIN_LOGIN_LIMIT_PER_HOUR,
        RATE_LIMIT_WINDOW_SECONDS,
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many admin login attempts. Please try again later.",
        )

    configured_email = (settings.ADMIN_EMAIL or "").strip().lower()
    configured_password = settings.ADMIN_PASSWORD or ""
    if not configured_email or not configured_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin panel is not configured. Set ADMIN_EMAIL and ADMIN_PASSWORD in the backend environment.",
        )

    supplied_email = data.email.strip().lower()
    email_ok = hmac.compare_digest(supplied_email, configured_email)
    password_ok = hmac.compare_digest(data.password, configured_password)
    if not (email_ok and password_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin email or password.",
        )

    token = _create_admin_token(configured_email)
    response = JSONResponse({"email": configured_email, "role": "admin", "message": "Signed in"})
    response.set_cookie(
        key=settings.ADMIN_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=_cookie_secure_flag(request),
        samesite=settings.COOKIE_SAMESITE,
        path="/",
        max_age=settings.ADMIN_TOKEN_EXPIRE_MINUTES * 60,
    )
    return response


@router.post("/logout")
async def admin_logout(request: Request):
    """Sign out of the Admin Panel and revoke the admin cookie."""
    token = request.cookies.get(settings.ADMIN_COOKIE_NAME)
    if token:
        try:
            payload = _decode_admin_token(token)
            jti = payload.get("jti")
            if jti:
                await blacklist_token(jti, int(settings.ADMIN_TOKEN_EXPIRE_MINUTES * 60))
        except Exception:
            pass

    response = JSONResponse({"message": "Admin signed out"})
    response.delete_cookie(
        key=settings.ADMIN_COOKIE_NAME,
        httponly=True,
        secure=_cookie_secure_flag(request),
        samesite=settings.COOKIE_SAMESITE,
        path="/",
    )
    return response


@router.get("/me")
async def admin_me(admin: dict = Depends(require_admin)):
    """Verify current dedicated admin session."""
    return {"email": admin["email"], "role": "admin"}


@router.get("/overview")
async def admin_overview(
    request: Request,
    _: dict = Depends(require_admin),
):
    """System health, LLM provider status, and 24-hour usage/error summary."""
    mongo_ok = bool(getattr(request.app.state, "mongo_connected", False))
    redis_ok = redis_mod._redis is not None

    since_24h = datetime.now(timezone.utc) - timedelta(hours=24)
    total_24h = 0
    errors_24h = 0
    fallbacks_24h = 0
    avg_ms_24h = 0
    total_chats = 0
    total_users = 0

    try:
        total_users = await users().count_documents({})
        total_chats = await chat_sessions().count_documents({})
        pipeline = [
            {"$match": {"created_at": {"$gte": since_24h}}},
            {
                "$group": {
                    "_id": "$status",
                    "count": {"$sum": 1},
                    "avg_ms": {"$avg": "$latency_ms"},
                }
            },
        ]
        ms_weighted = 0.0
        ok_count = 0
        async for row in llm_logs().aggregate(pipeline):
            cnt = int(row.get("count", 0))
            st = row.get("_id")
            total_24h += cnt
            if st == "error":
                errors_24h += cnt
            elif st == "fallback":
                fallbacks_24h += cnt
            elif st == "ok":
                ok_count += cnt
                ms_weighted += float(row.get("avg_ms") or 0) * cnt
        if ok_count:
            avg_ms_24h = round(ms_weighted / ok_count)
    except Exception as exc:
        log.warning(f"Admin overview aggregation failed: {exc}")

    return {
        "system": {
            "mongo_connected": mongo_ok,
            "redis_connected": redis_ok,
            "total_users": total_users,
            "total_chat_sessions": total_chats,
            "smtp_configured": bool(
                settings.SMTP_HOST
                and settings.SMTP_USERNAME
                and settings.SMTP_PASSWORD
                and settings.SMTP_FROM_EMAIL
            ),
        },
        "summary_24h": {
            "total_calls": total_24h,
            "errors": errors_24h,
            "fallbacks": fallbacks_24h,
            "success_rate": round(((total_24h - errors_24h - fallbacks_24h) / total_24h) * 100, 1)
            if total_24h
            else 100.0,
            "avg_latency_ms": avg_ms_24h,
        },
        "llm": get_llm_status(),
    }


@router.get("/llm-logs")
async def admin_llm_logs(
    provider: str = Query("all"),
    status_filter: str = Query("all", alias="status"),
    limit: int = Query(100, ge=1, le=300),
    _: dict = Depends(require_admin),
):
    """Recent LLM routing events (persisted in MongoDB, falls back to in-memory buffer)."""
    query: dict = {}
    if provider and provider != "all":
        query["provider"] = provider.strip().lower()
    if status_filter and status_filter != "all":
        query["status"] = status_filter.strip().lower()

    items: list[dict] = []
    source = "mongodb"
    try:
        cursor = llm_logs().find(query, {"_id": 0}).sort("created_at", -1).limit(limit)
        async for doc in cursor:
            doc["timestamp"] = _iso(doc.get("timestamp") or doc.get("created_at"))
            doc.pop("created_at", None)
            items.append(doc)
    except Exception as exc:
        log.warning(f"Falling back to in-memory LLM logs: {exc}")
        source = "memory"

    if not items and source == "memory":
        mem = get_recent_llm_events(300)
        for ev in mem:
            if query.get("provider") and ev.get("provider") != query["provider"]:
                continue
            if query.get("status") and ev.get("status") != query["status"]:
                continue
            items.append(ev)
            if len(items) >= limit:
                break

    return {"source": source, "count": len(items), "logs": items}


@router.get("/chat-logs")
async def admin_chat_logs(
    q: str = Query(""),
    agent_mode: str = Query("all"),
    limit: int = Query(50, ge=1, le=150),
    _: dict = Depends(require_admin),
):
    """Recent user chat logs for debugging LLM responses and errors."""
    query: dict = {}
    if agent_mode and agent_mode != "all":
        query["agent_mode"] = agent_mode.strip().lower()

    sessions: list[dict] = []
    try:
        cursor = chat_sessions().find(query).sort("updated_at", -1).limit(limit)
        raw_docs = [doc async for doc in cursor]

        user_emails: dict[str, str] = {}
        try:
            async for u in users().find({}, {"email": 1}):
                user_emails[str(u["_id"])] = u.get("email", "")
        except Exception:
            pass

        needle = (q or "").strip().lower()
        for doc in raw_docs:
            messages = doc.get("messages") or []
            uid = str(doc.get("user_id", ""))
            email = user_emails.get(uid, uid[:8] if uid else "unknown")
            last_user = ""
            last_assistant = ""
            for msg in reversed(messages):
                role = (msg.get("role") or "").lower()
                content = str(msg.get("content") or "")
                if not last_assistant and role == "assistant":
                    last_assistant = content[:500]
                elif not last_user and role == "user":
                    last_user = content[:400]
                if last_user and last_assistant:
                    break

            entry = {
                "session_id": str(doc.get("_id", "")),
                "user_email": email,
                "agent_mode": doc.get("agent_mode") or "chat",
                "message_count": len(messages),
                "last_user_message": last_user,
                "last_assistant_message": last_assistant,
                "updated_at": _iso(doc.get("updated_at") or doc.get("created_at")),
                "created_at": _iso(doc.get("created_at")),
            }

            if needle:
                blob = f"{email} {entry['agent_mode']} {last_user} {last_assistant}".lower()
                if needle not in blob:
                    continue
            sessions.append(entry)
    except Exception as exc:
        log.warning(f"Admin chat logs fetch failed: {exc}")
        raise HTTPException(status_code=500, detail="Could not load chat logs.")

    return {"count": len(sessions), "chats": sessions}


@router.post("/providers/reset")
async def admin_reset_providers(_: dict = Depends(require_admin)):
    """Clear cooldowns on Groq, Gemini, and Hugging Face immediately."""
    reset_provider_cooldowns()
    return {"message": "All provider cooldowns cleared.", "llm": get_llm_status()}


@router.post("/providers/test")
async def admin_test_providers(_: dict = Depends(require_admin)):
    """Run live lightweight ping checks against all configured LLM providers."""
    results = await probe_providers()
    return {"results": results, "llm": get_llm_status()}
