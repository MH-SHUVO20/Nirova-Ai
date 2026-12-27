"""
NirovaAI — Dedicated Admin Panel API
====================================
Isolated from patient authentication:
- Uses dedicated ADMIN_EMAIL / ADMIN_PASSWORD from environment (fails closed if unset)
- Issues a separate HttpOnly cookie (admin_token) with audience 'nirovaai-admin'
- Rate-limited login with constant-time credential verification
- Full user management, LLM diagnostics, chat logs, and admin audit trail
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hmac
import logging
import re
import time
import uuid

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import JSONResponse
from jose import JWTError, jwt
from pydantic import BaseModel, EmailStr

from app.ai.llm_router import (
    get_llm_status,
    get_recent_llm_events,
    probe_providers,
    reset_provider_cooldowns,
)
from app.ai.rag.embedder import embed_passages_async, jina_enabled
from app.core import redis_client as redis_mod
from app.core.config import settings
from app.core.database import (
    admin_audit_logs,
    alerts,
    chat_sessions,
    knowledge,
    llm_logs,
    symptom_analyses,
    symptom_logs,
    users,
    vision_analyses,
)
from app.core.redis_client import blacklist_token, is_rate_limited, is_token_blacklisted

log = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["Admin"])
ADMIN_JWT_AUDIENCE = "nirovaai-admin"
RATE_LIMIT_WINDOW_SECONDS = 3600
ADMIN_LOCKOUT_MAX_FAILURES = 5
ADMIN_LOCKOUT_SECONDS = 900  # 15 minutes
MAX_KNOWLEDGE_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_KNOWLEDGE_PDF_PAGES = 150
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_local_admin_failures: dict[str, dict] = {}


def _admin_signing_key() -> str:
    return settings.ADMIN_SECRET_KEY or settings.SECRET_KEY


async def _is_admin_locked(email: str) -> bool:
    key = f"admin:lock:{email[:120]}"
    if redis_mod._redis is not None:
        try:
            return bool(await redis_mod._redis.get(key))
        except Exception as exc:
            log.warning(f"Redis admin lockout check failed: {exc}")
    entry = _local_admin_failures.get(key)
    if not entry:
        return False
    if entry.get("locked_until", 0.0) > time.time():
        return True
    if entry.get("expires_at", 0.0) <= time.time():
        _local_admin_failures.pop(key, None)
    return False


async def _record_admin_failure(email: str) -> bool:
    """Increment failed login counter; returns True if account is now locked."""
    fail_key = f"admin:fail:{email[:120]}"
    lock_key = f"admin:lock:{email[:120]}"
    if redis_mod._redis is not None:
        try:
            pipe = redis_mod._redis.pipeline()
            pipe.incr(fail_key)
            pipe.expire(fail_key, ADMIN_LOCKOUT_SECONDS)
            results = await pipe.execute()
            count = int(results[0]) if results else 1
            if count >= ADMIN_LOCKOUT_MAX_FAILURES:
                await redis_mod._redis.setex(lock_key, ADMIN_LOCKOUT_SECONDS, "1")
                return True
            return False
        except Exception as exc:
            log.warning(f"Redis admin failure counter failed: {exc}")

    now = time.time()
    configured_email = (settings.ADMIN_EMAIL or "").strip().lower()
    # Only track the real configured admin email in fallback mode so random-email spraying cannot evict its lockout
    if not configured_email or email != configured_email:
        return False

    entry = _local_admin_failures.get(lock_key)
    if not entry or entry.get("expires_at", 0.0) <= now:
        entry = {"count": 1, "expires_at": now + ADMIN_LOCKOUT_SECONDS, "locked_until": 0.0}
        _local_admin_failures[lock_key] = entry
        return False

    entry["count"] = int(entry.get("count", 0)) + 1
    if entry["count"] >= ADMIN_LOCKOUT_MAX_FAILURES:
        entry["locked_until"] = now + ADMIN_LOCKOUT_SECONDS
        entry["expires_at"] = entry["locked_until"]
        return True
    return False


async def _clear_admin_failures(email: str) -> None:
    fail_key = f"admin:fail:{email[:120]}"
    lock_key = f"admin:lock:{email[:120]}"
    _local_admin_failures.pop(lock_key, None)
    if redis_mod._redis is not None:
        try:
            await redis_mod._redis.delete(fail_key, lock_key)
        except Exception as exc:
            log.warning(f"Redis admin failure reset failed: {exc}")


def _extract_pdf_text(raw_bytes: bytes, max_pages: int) -> str:
    import fitz
    doc = fitz.open(stream=raw_bytes, filetype="pdf")
    try:
        limit = min(len(doc), max_pages)
        return "\n\n".join(doc[i].get_text("text") for i in range(limit))
    finally:
        doc.close()


class AdminLoginRequest(BaseModel):
    email: EmailStr
    password: str


class AdminUserStatusRequest(BaseModel):
    is_disabled: bool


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
    return jwt.encode(payload, _admin_signing_key(), algorithm=settings.ALGORITHM)


def _decode_admin_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            _admin_signing_key(),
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
    configured_email = (settings.ADMIN_EMAIL or "").strip().lower()
    token_sub = str(payload.get("sub") or "").strip().lower()
    if not configured_email or not hmac.compare_digest(
        token_sub.encode("utf-8"), configured_email.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin session invalid or expired.",
        )

    token_jti = payload.get("jti")
    if token_jti and await is_token_blacklisted(token_jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin session has been revoked. Please sign in again.",
        )

    return {"email": token_sub, "role": "admin", "jti": token_jti}


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


def _parse_object_id(raw_id: str, label: str = "ID") -> ObjectId:
    try:
        return ObjectId(raw_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=400, detail=f"Invalid {label}.")


async def _record_audit(admin_email: str, action: str, target: str = "", details: str = "") -> None:
    try:
        await admin_audit_logs().insert_one({
            "admin_email": admin_email,
            "action": action,
            "target": target,
            "details": details[:300],
            "created_at": datetime.now(timezone.utc),
        })
    except Exception as exc:
        log.warning(f"Failed to record admin audit log ({action}): {exc}")


# ── Auth Endpoints ────────────────────────────────────────────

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
    if await _is_admin_locked(supplied_email):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Admin account temporarily locked due to repeated failed attempts. Try again in 15 minutes.",
        )

    email_ok = hmac.compare_digest(
        supplied_email.encode("utf-8"), configured_email.encode("utf-8")
    )
    password_ok = hmac.compare_digest(
        data.password.encode("utf-8"), configured_password.encode("utf-8")
    )
    if not (email_ok and password_ok):
        locked = await _record_admin_failure(supplied_email)
        if locked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed admin login attempts. Account locked for 15 minutes.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin email or password.",
        )

    await _clear_admin_failures(supplied_email)

    token = _create_admin_token(configured_email)
    await _record_audit(configured_email, "admin_login", ip_key, "Signed in to Admin Console")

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


# ── Overview & Platform KPIs ──────────────────────────────────

@router.get("/overview")
async def admin_overview(
    request: Request,
    _: dict = Depends(require_admin),
):
    """System health, user/activity counts, LLM provider status, and 24h KPIs."""
    mongo_ok = bool(getattr(request.app.state, "mongo_connected", False))
    redis_ok = redis_mod._redis is not None

    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)
    since_7d = now - timedelta(days=7)

    total_users = 0
    disabled_users = 0
    new_users_7d = 0
    total_chats = 0
    total_symptoms = 0
    total_vision = 0
    total_alerts = 0
    total_24h = 0
    errors_24h = 0
    fallbacks_24h = 0
    avg_ms_24h = 0

    try:
        total_users = await users().count_documents({})
        disabled_users = await users().count_documents({"is_disabled": True})
        new_users_7d = await users().count_documents({"created_at": {"$gte": since_7d}})
        total_chats = await chat_sessions().count_documents({})
        total_symptoms = await symptom_logs().count_documents({})
        total_vision = await vision_analyses().count_documents({})
        total_alerts = await alerts().count_documents({"resolved": False})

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
            "active_users": max(0, total_users - disabled_users),
            "disabled_users": disabled_users,
            "new_users_7d": new_users_7d,
            "total_chat_sessions": total_chats,
            "total_symptom_logs": total_symptoms,
            "total_vision_analyses": total_vision,
            "unresolved_alerts": total_alerts,
            "smtp_configured": bool(
                settings.SMTP_HOST
                and settings.SMTP_USERNAME
                and settings.SMTP_PASSWORD
                and settings.SMTP_FROM_EMAIL
            ),
            "jina_embed_configured": jina_enabled(),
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


# ── User Management ───────────────────────────────────────────

@router.get("/users")
async def admin_list_users(
    q: str = Query(""),
    status_filter: str = Query("all", alias="status"),
    limit: int = Query(50, ge=1, le=200),
    skip: int = Query(0, ge=0),
    _: dict = Depends(require_admin),
):
    """List platform users with activity counts (never returns password/reset hashes)."""
    query: dict = {}
    if status_filter == "disabled":
        query["is_disabled"] = True
    elif status_filter == "active":
        query["is_disabled"] = {"$ne": True}

    needle = (q or "").strip()[:80]
    if needle:
        safe_needle = re.escape(needle)
        query["$or"] = [
            {"email": {"$regex": safe_needle, "$options": "i"}},
            {"name": {"$regex": safe_needle, "$options": "i"}},
            {"district": {"$regex": safe_needle, "$options": "i"}},
        ]

    projection = {
        "hashed_password": 0,
        "password_reset_otp_hash": 0,
        "password_reset_token_hash": 0,
        "password_reset_expires_at": 0,
        "password_reset_attempts": 0,
    }

    total = await users().count_documents(query)
    raw_users = [doc async for doc in users().find(query, projection).sort("created_at", -1).skip(skip).limit(limit)]

    page_oids = [u["_id"] for u in raw_users]
    page_ids_match = page_oids + [str(oid) for oid in page_oids]

    # Aggregate counts only for users on the current page
    async def _counts_by_user(col):
        out: dict[str, int] = {}
        if not page_oids:
            return out
        try:
            async for row in col.aggregate([
                {"$match": {"user_id": {"$in": page_ids_match}}},
                {"$group": {"_id": "$user_id", "n": {"$sum": 1}}},
            ]):
                out[str(row["_id"])] = int(row["n"])
        except Exception as exc:
            log.warning(f"Admin user count aggregation failed: {exc}")
        return out

    sym_counts = await _counts_by_user(symptom_logs())
    chat_counts = await _counts_by_user(chat_sessions())
    vis_counts = await _counts_by_user(vision_analyses())

    items = []
    for u in raw_users:
        uid = str(u["_id"])
        items.append({
            "id": uid,
            "name": u.get("name") or "",
            "email": u.get("email") or "",
            "age": u.get("age"),
            "district": u.get("district") or "",
            "language": u.get("language") or "en",
            "is_disabled": bool(u.get("is_disabled", False)),
            "created_at": _iso(u.get("created_at")),
            "symptom_count": sym_counts.get(uid, 0),
            "chat_count": chat_counts.get(uid, 0),
            "vision_count": vis_counts.get(uid, 0),
        })

    return {"total": total, "count": len(items), "users": items}


@router.get("/users/{user_id}")
async def admin_get_user(user_id: str, _: dict = Depends(require_admin)):
    """Get detailed profile and recent activity for one user."""
    oid = _parse_object_id(user_id, "user ID")
    user = await users().find_one(
        {"_id": oid},
        {
            "hashed_password": 0,
            "password_reset_otp_hash": 0,
            "password_reset_token_hash": 0,
            "password_reset_expires_at": 0,
            "password_reset_attempts": 0,
        },
    )
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    uid_filter = {"$in": [oid, user_id]}
    recent_symptoms = []
    async for doc in symptom_logs().find({"user_id": uid_filter}).sort("date", -1).limit(5):
        recent_symptoms.append({
            "id": str(doc["_id"]),
            "symptoms": doc.get("symptoms") or [],
            "predicted_disease": doc.get("predicted_disease") or doc.get("prediction") or "",
            "created_at": _iso(doc.get("date") or doc.get("created_at")),
        })

    recent_chats = []
    async for doc in chat_sessions().find({"user_id": uid_filter}).sort("updated_at", -1).limit(5):
        msgs = doc.get("messages") or []
        last_user = ""
        for m in reversed(msgs):
            if (m.get("role") or "").lower() == "user":
                last_user = str(m.get("content") or "")[:160]
                break
        recent_chats.append({
            "session_id": str(doc["_id"]),
            "agent_mode": doc.get("agent_mode") or "chat",
            "message_count": len(msgs),
            "preview": last_user,
            "updated_at": _iso(doc.get("updated_at") or doc.get("created_at")),
        })

    recent_vision = []
    async for doc in vision_analyses().find({"user_id": uid_filter}).sort("created_at", -1).limit(5):
        recent_vision.append({
            "id": str(doc["_id"]),
            "analysis_type": doc.get("analysis_type") or "",
            "created_at": _iso(doc.get("created_at")),
        })

    return {
        "user": {
            "id": str(user["_id"]),
            "name": user.get("name") or "",
            "email": user.get("email") or "",
            "age": user.get("age"),
            "district": user.get("district") or "",
            "language": user.get("language") or "en",
            "is_disabled": bool(user.get("is_disabled", False)),
            "created_at": _iso(user.get("created_at")),
        },
        "recent_symptoms": recent_symptoms,
        "recent_chats": recent_chats,
        "recent_vision": recent_vision,
    }


@router.patch("/users/{user_id}/status")
async def admin_update_user_status(
    user_id: str,
    data: AdminUserStatusRequest,
    admin: dict = Depends(require_admin),
):
    """Enable or disable a user account."""
    oid = _parse_object_id(user_id, "user ID")
    user = await users().find_one({"_id": oid}, {"email": 1})
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    await users().update_one({"_id": oid}, {"$set": {"is_disabled": data.is_disabled}})
    action = "user_disabled" if data.is_disabled else "user_enabled"
    await _record_audit(admin["email"], action, user.get("email", user_id), f"is_disabled={data.is_disabled}")
    return {
        "id": user_id,
        "is_disabled": data.is_disabled,
        "message": "User disabled." if data.is_disabled else "User re-enabled.",
    }


@router.delete("/users/{user_id}")
async def admin_delete_user(user_id: str, admin: dict = Depends(require_admin)):
    """Delete a user and all associated health/chat records."""
    oid = _parse_object_id(user_id, "user ID")
    user = await users().find_one({"_id": oid}, {"email": 1})
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    uid_filter = {"$in": [oid, user_id]}
    await symptom_logs().delete_many({"user_id": uid_filter})
    await symptom_analyses().delete_many({"user_id": uid_filter})
    await chat_sessions().delete_many({"user_id": uid_filter})
    await alerts().delete_many({"user_id": uid_filter})
    await vision_analyses().delete_many({"user_id": uid_filter})
    await users().delete_one({"_id": oid})

    await _record_audit(admin["email"], "user_deleted", user.get("email", user_id), "Deleted user and associated data")
    return {"message": f"Deleted user {user.get('email', user_id)} and related data."}


# ── LLM Logs & Providers ──────────────────────────────────────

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


@router.delete("/llm-logs")
async def admin_clear_llm_logs(admin: dict = Depends(require_admin)):
    """Clear stored LLM telemetry logs."""
    res = await llm_logs().delete_many({})
    await _record_audit(admin["email"], "llm_logs_cleared", "llm_logs", f"deleted={res.deleted_count}")
    return {"deleted": res.deleted_count, "message": f"Cleared {res.deleted_count} LLM log entries."}


@router.post("/providers/reset")
async def admin_reset_providers(admin: dict = Depends(require_admin)):
    """Clear cooldowns on Groq, Gemini, and Hugging Face immediately."""
    reset_provider_cooldowns()
    await _record_audit(admin["email"], "providers_reset", "all", "Cleared LLM cooldowns")
    return {"message": "All provider cooldowns cleared.", "llm": get_llm_status()}


@router.post("/providers/test")
async def admin_test_providers(admin: dict = Depends(require_admin)):
    """Run live lightweight ping checks against all configured LLM providers."""
    results = await probe_providers()
    await _record_audit(admin["email"], "providers_probed", "all", "Ran live LLM provider probe")
    return {"results": results, "llm": get_llm_status()}


# ── Chat Logs ─────────────────────────────────────────────────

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

        page_user_oids: list[ObjectId] = []
        seen_oids: set[str] = set()
        for doc in raw_docs:
            raw_uid = doc.get("user_id")
            if isinstance(raw_uid, ObjectId):
                uid_str = str(raw_uid)
                if uid_str not in seen_oids:
                    seen_oids.add(uid_str)
                    page_user_oids.append(raw_uid)
            elif isinstance(raw_uid, str) and raw_uid not in seen_oids:
                try:
                    parsed = ObjectId(raw_uid)
                    seen_oids.add(str(parsed))
                    page_user_oids.append(parsed)
                except (InvalidId, TypeError):
                    pass

        user_emails: dict[str, str] = {}
        if page_user_oids:
            try:
                async for u in users().find({"_id": {"$in": page_user_oids}}, {"email": 1}):
                    user_emails[str(u["_id"])] = u.get("email", "")
            except Exception as exc:
                log.warning(f"Admin chat log user email lookup failed: {exc}")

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


@router.delete("/chat-logs/{session_id}")
async def admin_delete_chat_log(session_id: str, admin: dict = Depends(require_admin)):
    """Delete a single chat session."""
    oid = _parse_object_id(session_id, "session ID")
    res = await chat_sessions().delete_one({"_id": oid})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Chat session not found.")
    await _record_audit(admin["email"], "chat_deleted", session_id, "Deleted chat session")
    return {"message": "Chat session deleted."}


class AdminKnowledgeTextRequest(BaseModel):
    source: str
    category: str = "general"
    content: str


def _chunk_text(text: str, chunk_size: int = 650, overlap: int = 100) -> list[str]:
    """Split text cleanly into overlapping chunks preserving paragraphs/sentences."""
    cleaned = " ".join((text or "").replace("\r", "\n").split())
    if not cleaned:
        return []
    chunks: list[str] = []
    start = 0
    total = len(cleaned)
    while start < total:
        end = min(total, start + chunk_size)
        if end < total:
            # Prefer cutting at sentence boundary or whitespace
            cut = max(cleaned.rfind(". ", start + 200, end), cleaned.rfind("। ", start + 200, end), cleaned.rfind(" ", start + 200, end))
            if cut > start:
                end = cut + 1
        piece = cleaned[start:end].strip()
        if len(piece) >= 40:
            chunks.append(piece)
        if end >= total:
            break
        start = max(end - overlap, start + 1)
    return chunks


# ── Audit Trail ───────────────────────────────────────────────

@router.get("/audit-logs")
async def admin_get_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    _: dict = Depends(require_admin),
):
    """Recent admin actions for accountability and debugging."""
    items = []
    try:
        cursor = admin_audit_logs().find({}, {"_id": 0}).sort("created_at", -1).limit(limit)
        async for doc in cursor:
            doc["created_at"] = _iso(doc.get("created_at"))
            items.append(doc)
    except Exception as exc:
        log.warning(f"Admin audit log fetch failed: {exc}")
    return {"count": len(items), "logs": items}


# ── RAG Knowledge Base Manager ────────────────────────────────

@router.get("/knowledge")
async def admin_list_knowledge(_: dict = Depends(require_admin)):
    """List loaded RAG medical guideline sources and chunk counts."""
    total_chunks = 0
    sources: list[dict] = []
    try:
        total_chunks = await knowledge().count_documents({})
        pipeline = [
            {
                "$group": {
                    "_id": {"source": "$source", "category": "$category"},
                    "chunk_count": {"$sum": 1},
                    "sample": {"$first": "$content"},
                    "updated_at": {"$max": "$created_at"},
                }
            },
            {"$sort": {"chunk_count": -1}},
        ]
        async for row in knowledge().aggregate(pipeline):
            key = row.get("_id") or {}
            sources.append({
                "source": key.get("source") or "Unknown",
                "category": key.get("category") or "general",
                "chunk_count": int(row.get("chunk_count", 0)),
                "sample": str(row.get("sample") or "")[:200],
                "updated_at": _iso(row.get("updated_at")),
            })
    except Exception as exc:
        log.warning(f"Knowledge base list failed: {exc}")
    return {"total_chunks": total_chunks, "sources": sources}


@router.post("/knowledge/upload")
async def admin_upload_knowledge(
    file: UploadFile = File(...),
    source: str = Form(""),
    category: str = Form("guideline"),
    admin: dict = Depends(require_admin),
):
    """Upload a PDF, TXT, or MD medical guideline and index chunks into MongoDB."""
    filename = (file.filename or "").strip()
    lower_name = filename.lower()
    if not lower_name.endswith((".pdf", ".txt", ".md")):
        raise HTTPException(status_code=400, detail="Only .pdf, .txt, and .md files are supported.")

    chunks_buf = bytearray()
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        chunks_buf.extend(chunk)
        if len(chunks_buf) > MAX_KNOWLEDGE_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="File too large (max 15 MB).",
            )
    raw_bytes = bytes(chunks_buf)

    extracted_text = ""
    if lower_name.endswith(".pdf"):
        if not raw_bytes.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="Invalid PDF file header.")
        try:
            extracted_text = await asyncio.to_thread(
                _extract_pdf_text, raw_bytes, MAX_KNOWLEDGE_PDF_PAGES
            )
        except Exception as exc:
            log.warning(f"PDF text extraction failed: {exc}")
            raise HTTPException(status_code=400, detail="Could not read text from this PDF.")
    else:
        try:
            extracted_text = raw_bytes.decode("utf-8", errors="ignore")
        except Exception:
            raise HTTPException(status_code=400, detail="Could not decode text file.")

    chunks = _chunk_text(extracted_text)
    if not chunks:
        raise HTTPException(status_code=400, detail="No readable text found in file (scanned PDFs need OCR first).")
    # Safety cap per upload so one huge book doesn't bloat free Atlas M0 storage
    chunks = chunks[:800]

    clean_source = (source or filename.rsplit(".", 1)[0]).strip()[:120]
    clean_category = (category or "guideline").strip().lower()[:60]
    now = datetime.now(timezone.utc)
    header_texts = [f"[{clean_source} | {clean_category}] {piece}" for piece in chunks]
    vectors: list[list[float]] = []
    embed_spec: dict = {"provider": "none", "model": "", "dimensions": 0}
    try:
        vectors, embed_spec = await embed_passages_async(header_texts)
    except Exception as exc:
        log.warning(f"Jina embedding failed during upload, storing text-only chunks: {exc}")

    docs = []
    for idx, piece in enumerate(chunks):
        entry = {
            "source": clean_source,
            "category": clean_category,
            "content": piece,
            "created_at": now,
        }
        if idx < len(vectors):
            entry["embedding"] = vectors[idx]
            entry["embedding_provider"] = embed_spec["provider"]
            entry["embedding_model"] = embed_spec["model"]
        docs.append(entry)

    await knowledge().insert_many(docs)
    await _record_audit(
        admin["email"],
        "knowledge_uploaded",
        clean_source,
        f"{len(docs)} chunks ({clean_category}, embed={embed_spec['provider']})",
    )
    return {
        "source": clean_source,
        "category": clean_category,
        "chunks_added": len(docs),
        "embedding_provider": embed_spec["provider"],
    }


@router.post("/knowledge/text")
async def admin_add_knowledge_text(
    data: AdminKnowledgeTextRequest,
    admin: dict = Depends(require_admin),
):
    """Add a pasted medical guideline or healthcare note to the RAG knowledge base."""
    clean_source = data.source.strip()[:120]
    clean_category = (data.category or "guideline").strip().lower()[:60]
    if not clean_source:
        raise HTTPException(status_code=400, detail="Source title is required.")
    chunks = _chunk_text(data.content)[:200]
    if not chunks:
        raise HTTPException(status_code=400, detail="Please enter at least 40 characters of guideline text.")

    now = datetime.now(timezone.utc)
    header_texts = [f"[{clean_source} | {clean_category}] {piece}" for piece in chunks]
    vectors: list[list[float]] = []
    embed_spec: dict = {"provider": "none", "model": "", "dimensions": 0}
    try:
        vectors, embed_spec = await embed_passages_async(header_texts)
    except Exception as exc:
        log.warning(f"Jina embedding failed during text add, storing text-only chunks: {exc}")

    docs = []
    for idx, piece in enumerate(chunks):
        entry = {
            "source": clean_source,
            "category": clean_category,
            "content": piece,
            "created_at": now,
        }
        if idx < len(vectors):
            entry["embedding"] = vectors[idx]
            entry["embedding_provider"] = embed_spec["provider"]
            entry["embedding_model"] = embed_spec["model"]
        docs.append(entry)

    await knowledge().insert_many(docs)
    await _record_audit(
        admin["email"],
        "knowledge_added",
        clean_source,
        f"{len(docs)} chunks ({clean_category}, embed={embed_spec['provider']})",
    )
    return {
        "source": clean_source,
        "category": clean_category,
        "chunks_added": len(docs),
        "embedding_provider": embed_spec["provider"],
    }


@router.delete("/knowledge")
async def admin_delete_knowledge(
    source: str = Query(...),
    admin: dict = Depends(require_admin),
):
    """Delete all knowledge chunks for a given source."""
    res = await knowledge().delete_many({"source": source})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Knowledge source not found.")
    await _record_audit(admin["email"], "knowledge_deleted", source, f"deleted={res.deleted_count} chunks")
    return {"deleted": res.deleted_count, "message": f"Deleted {res.deleted_count} chunks from {source}."}
