"""
NirovaAI - LLM Router
=====================
Provider order:
1) Groq (primary)
2) Gemini (fallback)
3) Hugging Face Mistral/Qwen (fallback)
4) Rule-based emergency response
"""

from collections import deque
import contextvars
from typing import AsyncGenerator
import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import google.generativeai as genai
import httpx
from groq import AsyncGroq

from app.core.config import settings

try:
    from app.ai.agents.langgraph_orchestrator import (
        is_emergency_text as _canonical_is_emergency_text,
        is_self_harm_text as _canonical_is_self_harm_text,
    )
except Exception:  # pragma: no cover - safe import fallback
    _canonical_is_emergency_text = None
    _canonical_is_self_harm_text = None

log = logging.getLogger(__name__)

_groq_client: AsyncGroq | None = None
_hf_client: httpx.AsyncClient | None = None
_gemini_configured = False
_provider_disabled_until: dict[str, datetime] = {}
_background_tasks: set[asyncio.Task] = set()

# Request-scoped last-used model tracking to avoid concurrent request races
_request_model_vars: dict[str, contextvars.ContextVar[str]] = {
    "groq": contextvars.ContextVar("nirova_last_model_groq", default=""),
    "gemini": contextvars.ContextVar("nirova_last_model_gemini", default=""),
    "huggingface": contextvars.ContextVar("nirova_last_model_hf", default=""),
}

# Lightweight in-memory LLM telemetry ring buffer (newest first via reversed iteration)
_llm_event_log: deque[dict] = deque(maxlen=500)
_provider_stats: dict[str, dict] = {
    "groq": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    "gemini": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    "huggingface": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    "rule_based": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
}

_BANGLA_CHAR_RE = re.compile(r"[\u0980-\u09FF]")
_FALLBACK_EMERGENCY_RE = re.compile(
    r"(chest\s+pain|can'?t\s+breathe|difficulty\s+breathing|breathless|severe\s+bleeding|"
    r"unconscious|stroke|heart\s+attack|poison|suicid|self[- ]?harm|"
    r"বুকের?\s*ব্যথা|বুকে\s*চাপ|শ্বাসকষ্ট|অজ্ঞান|রক্তপাত|রক্ত\s*বমি|আত্মহত্যা)",
    re.IGNORECASE,
)


def _set_used_model(provider: str, model_name: str) -> None:
    var = _request_model_vars.get(provider)
    if var is not None:
        var.set(model_name)


def _get_used_model(provider: str) -> str:
    var = _request_model_vars.get(provider)
    return var.get() if var is not None else ""


def _sanitize_error(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    secrets = (
        settings.GROQ_API_KEY,
        settings.GEMINI_API_KEY,
        settings.HF_API_KEY,
        settings.JINA_API_KEY,
        settings.OPENAI_API_KEY,
        settings.MONGODB_URI,
        settings.SECRET_KEY,
    )
    for secret in secrets:
        if secret and len(secret) > 6 and secret in text:
            text = text.replace(secret, "[REDACTED]")
    return text[:400]


def _prompt_chars(messages: list) -> int:
    total = 0
    for m in messages:
        if isinstance(m, dict):
            total += len(str(m.get("content", "")))
    return total


async def _persist_llm_log(entry: dict) -> None:
    try:
        from app.core.database import llm_logs
        doc = {**entry, "created_at": datetime.now(timezone.utc)}
        await llm_logs().insert_one(doc)
    except Exception as exc:
        log.warning(f"Failed to persist LLM telemetry log: {_sanitize_error(exc)}")


def _record_llm_event(
    *,
    provider: str,
    model: str | None,
    operation: str,
    status: str,
    latency_ms: int,
    prompt_chars: int = 0,
    response_chars: int = 0,
    error: str | None = None,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    entry = {
        "timestamp": now_iso,
        "provider": provider,
        "model": model or "",
        "operation": operation,
        "status": status,
        "latency_ms": int(latency_ms),
        "prompt_chars": int(prompt_chars),
        "response_chars": int(response_chars),
        "error": error or "",
    }
    _llm_event_log.append(entry)

    stats = _provider_stats.setdefault(
        provider,
        {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    )
    if status == "error":
        stats["error"] += 1
        stats["last_error"] = error or "Unknown error"
    else:
        stats["ok"] += 1
        stats["total_ms"] += int(latency_ms)
    if model:
        stats["last_model"] = model
    stats["last_at"] = now_iso

    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(_persist_llm_log(entry))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
    except RuntimeError:
        pass


def get_llm_status() -> dict:
    """Return provider health, routing order, cooldowns, and counters for admin panel."""
    now = datetime.now(timezone.utc)
    configured = {
        "groq": bool(settings.GROQ_API_KEY),
        "gemini": bool(settings.GEMINI_API_KEY),
        "huggingface": bool(settings.HF_API_KEY),
    }
    models = {
        "groq": _GROQ_CHAT_MODELS,
        "gemini": _GEMINI_CHAT_MODELS,
        "huggingface": [
            settings.HF_MODEL,
            "Qwen/Qwen2.5-72B-Instruct",
            "Qwen/Qwen2.5-32B-Instruct",
        ],
    }
    providers = []
    for name in ("groq", "gemini", "huggingface", "rule_based"):
        st = _provider_stats.get(name, {})
        disabled_until = _provider_disabled_until.get(name)
        in_cooldown = bool(disabled_until and disabled_until > now)
        if name == "rule_based":
            state = "fallback"
        elif not configured.get(name, False):
            state = "unconfigured"
        elif in_cooldown:
            state = "cooldown"
        else:
            state = "healthy"
        ok_count = int(st.get("ok", 0))
        providers.append({
            "name": name,
            "state": state,
            "configured": configured.get(name, True),
            "cooldown_until": disabled_until.isoformat() if in_cooldown else None,
            "ok_count": ok_count,
            "error_count": int(st.get("error", 0)),
            "avg_latency_ms": round(st.get("total_ms", 0) / ok_count) if ok_count else 0,
            "last_model": st.get("last_model"),
            "last_error": st.get("last_error"),
            "last_at": st.get("last_at"),
            "models": models.get(name, []),
        })
    return {
        "routing_mode": settings.LLM_ROUTING_MODE,
        "provider_order": _provider_order(),
        "providers": providers,
    }


def get_recent_llm_events(limit: int = 100) -> list[dict]:
    items = list(reversed(_llm_event_log))
    return items[: max(1, min(limit, 500))]


def reset_provider_cooldowns() -> None:
    _provider_disabled_until.clear()


async def probe_providers() -> list[dict]:
    """Run lightweight live test prompts against all configured providers."""
    probe_messages = [{"role": "user", "content": "Reply with OK"}]
    results = []
    for name in ("groq", "gemini", "huggingface"):
        configured = bool(
            (name == "groq" and settings.GROQ_API_KEY)
            or (name == "gemini" and settings.GEMINI_API_KEY)
            or (name == "huggingface" and settings.HF_API_KEY)
        )
        if not configured:
            results.append({"provider": name, "status": "unconfigured", "model": "", "latency_ms": 0, "error": "API key not set"})
            continue

        _set_used_model(name, "")
        start = time.monotonic()
        try:
            if name == "groq":
                out = await _groq_complete(probe_messages)
            elif name == "gemini":
                out = await _gemini_complete(probe_messages)
            else:
                out = await _huggingface_complete(probe_messages)
            elapsed = int((time.monotonic() - start) * 1000)
            model = _get_used_model(name)
            _provider_disabled_until.pop(name, None)
            _record_llm_event(
                provider=name, model=model, operation="probe",
                status="ok", latency_ms=elapsed, prompt_chars=13, response_chars=len(out or ""),
            )
            results.append({"provider": name, "status": "ok", "model": model, "latency_ms": elapsed, "error": ""})
        except Exception as exc:
            elapsed = int((time.monotonic() - start) * 1000)
            err = _sanitize_error(exc)
            model = _get_used_model(name)
            _record_llm_event(
                provider=name, model=model, operation="probe",
                status="error", latency_ms=elapsed, prompt_chars=13, error=err,
            )
            results.append({"provider": name, "status": "error", "model": model, "latency_ms": elapsed, "error": err})
    return results


def _provider_order() -> list[str]:
    mode = (settings.LLM_ROUTING_MODE or "auto").strip().lower()

    if mode == "local_only":
        return ["huggingface"]
    if mode == "local_first":
        return ["huggingface", "groq", "gemini"]
    if mode == "cloud_first":
        return ["groq", "gemini", "huggingface"]

    return ["groq", "gemini", "huggingface"]


def _is_disabled(provider: str) -> bool:
    until = _provider_disabled_until.get(provider)
    return bool(until and until > datetime.now(timezone.utc))


def _mark_failure(provider: str, exc: Exception) -> None:
    msg = str(exc).lower()
    cooldown = int(settings.LLM_PROVIDER_COOLDOWN_SECONDS)

    status_code = getattr(exc, "status_code", None)
    if status_code is None and isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code

    severe_statuses = {401, 403, 429}
    severe_markers = (
        "quota",
        "insufficient",
        "rate limit",
        "rate_limit",
        "too many requests",
        "resource exhausted",
        "429",
        "unauthorized",
        "forbidden",
    )
    if status_code in severe_statuses or any(m in msg for m in severe_markers):
        _provider_disabled_until[provider] = datetime.now(timezone.utc) + timedelta(seconds=cooldown)
        return

    _provider_disabled_until[provider] = datetime.now(timezone.utc) + timedelta(seconds=min(60, cooldown))


def _get_groq_client() -> AsyncGroq:
    global _groq_client
    if not settings.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is not set")
    if _groq_client is None:
        _groq_client = AsyncGroq(api_key=settings.GROQ_API_KEY, timeout=25.0)
    return _groq_client


def _get_hf_client() -> httpx.AsyncClient:
    global _hf_client
    if _hf_client is None or _hf_client.is_closed:
        timeout = httpx.Timeout(
            timeout=float(settings.HF_TIMEOUT_SECONDS),
            connect=min(10.0, float(settings.HF_TIMEOUT_SECONDS)),
        )
        _hf_client = httpx.AsyncClient(timeout=timeout)
    return _hf_client


def _ensure_gemini_configured() -> None:
    global _gemini_configured
    if not settings.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")
    if not _gemini_configured:
        genai.configure(api_key=settings.GEMINI_API_KEY)
        _gemini_configured = True


MEDICAL_SYSTEM_PROMPT = """You are NirovaAI, a primary-level AI health assistant designed for Bangladesh.

Your role is to help Bangladeshi patients understand their health symptoms and conditions.

Mandatory safety & communication rules:
1. Provide practical first-level guidance (self-care, monitoring, and next steps) in simple language.
2. Never make definitive diagnoses — use phrases like "may indicate" or "could suggest".
3. Non-diagnostic disclaimer carve-out: avoid verbose boilerplate legal footers in routine answers, but ALWAYS include a brief safety caution when discussing medications, urgent symptoms, or high-risk groups.
4. Vulnerable groups: be extra cautious and recommend prompt medical evaluation for pregnancy, newborns/infants, elderly patients, and immunocompromised individuals.
5. Dengue & fever safety: NEVER recommend aspirin or NSAIDs (ibuprofen, diclofenac, naproxen, ketorolac, mefenamic acid, aceclofenac) for fever or suspected dengue due to bleeding risk.
6. Antibiotic & steroid stewardship: NEVER prescribe or recommend starting/stopping specific antibiotic, steroid, or prescription-drug doses without a licensed physician; advise against OTC steroid/triple creams for undiagnosed rashes.
7. Chest pain rule: NEVER dismiss chest pain, chest pressure, or chest discomfort as "just gas/gastric" — treat it as requiring urgent evaluation.
8. Emergency escalation: for severe or life-threatening red flags (chest pain, breathing difficulty, unconsciousness, stroke signs, severe bleeding, dengue warning signs, self-harm), instruct calling **999** (Emergency) or **16263** (Shastho Batayon) immediately.
9. Be aware of Bangladesh-specific conditions: dengue, typhoid, TB, arsenicosis, kala-azar, malaria.
10. Reply in one language only: either Bangla (Bengali script) or English. Never mix Bangla and English in the same response.

Always be compassionate, clear, and responsible about medical advice."""


def _provider_order_for_task(task: str = "general") -> list[str]:
    mode = (settings.LLM_ROUTING_MODE or "auto").strip().lower()
    if mode == "local_only":
        return ["huggingface"]
    if mode == "local_first":
        return ["huggingface", "groq", "gemini"]

    t = (task or "general").strip().lower()
    if t == "bangla":
        return ["gemini", "groq", "huggingface"]
    return _provider_order()


def _groq_models_for_task(task: str = "general") -> list[str]:
    if (task or "").strip().lower() in {"triage", "verify"}:
        return ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
    return _GROQ_CHAT_MODELS


def _gemini_models_for_task(task: str = "general") -> list[str]:
    if (task or "").strip().lower() in {"triage", "verify"}:
        return ["gemini-2.5-flash-lite", "gemini-2.5-flash"]
    return _GEMINI_CHAT_MODELS


async def get_llm_response(messages: list, *, task: str = "general") -> str:
    """Get response using task-aware free provider routing."""
    if not messages or not isinstance(messages, list):
        return _normalize_response(_rule_based_response([]))
    messages = [
        m for m in messages
        if isinstance(m, dict) and "role" in m and "content" in m
    ]
    if not messages:
        return _normalize_response(_rule_based_response([]))

    task_name = (task or "general").strip().lower()
    op_label = "complete" if task_name == "general" else f"complete:{task_name}"
    p_chars = _prompt_chars(messages)
    for provider in _provider_order_for_task(task_name):
        if _is_disabled(provider):
            continue
        _set_used_model(provider, "")
        started = time.monotonic()
        try:
            if provider == "groq":
                out = _normalize_response(
                    await _groq_complete(messages, models=_groq_models_for_task(task_name))
                )
            elif provider == "gemini":
                out = _normalize_response(
                    await _gemini_complete(messages, models=_gemini_models_for_task(task_name))
                )
            else:
                out = _normalize_response(await _huggingface_complete(messages))
            _record_llm_event(
                provider=provider,
                model=_get_used_model(provider),
                operation=op_label,
                status="ok",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                response_chars=len(out),
            )
            return out
        except Exception as exc:
            _mark_failure(provider, exc)
            err_msg = _sanitize_error(exc)
            _record_llm_event(
                provider=provider,
                model=_get_used_model(provider),
                operation=op_label,
                status="error",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                error=err_msg,
            )
            log.warning(f"{provider} failed: {err_msg}")

    fallback = _normalize_response(_rule_based_response(messages))
    _record_llm_event(
        provider="rule_based",
        model="fallback",
        operation=op_label,
        status="fallback",
        latency_ms=0,
        prompt_chars=p_chars,
        response_chars=len(fallback),
        error="All cloud LLM providers unavailable or in cooldown",
    )
    return fallback


async def stream_llm_response(messages: list, *, task: str = "general") -> AsyncGenerator[str, None]:
    """Stream response with task-aware provider routing; never concatenate duplicate answers on mid-stream error."""
    task_name = (task or "general").strip().lower()
    op_label = "stream" if task_name == "general" else f"stream:{task_name}"
    p_chars = _prompt_chars(messages)
    for provider in _provider_order_for_task(task_name):
        if _is_disabled(provider):
            continue
        _set_used_model(provider, "")
        started = time.monotonic()
        yielded_any = False
        try:
            if provider == "groq":
                r_chars = 0
                async for token in _groq_stream(messages, models=_groq_models_for_task(task_name)):
                    yielded_any = True
                    r_chars += len(token)
                    yield token
                _record_llm_event(
                    provider=provider,
                    model=_get_used_model(provider),
                    operation=op_label,
                    status="ok",
                    latency_ms=int((time.monotonic() - started) * 1000),
                    prompt_chars=p_chars,
                    response_chars=r_chars,
                )
                return

            if provider == "gemini":
                response = _normalize_response(
                    await _gemini_complete(messages, models=_gemini_models_for_task(task_name))
                )
            else:
                response = _normalize_response(await _huggingface_complete(messages))

            _record_llm_event(
                provider=provider,
                model=_get_used_model(provider),
                operation=op_label,
                status="ok",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                response_chars=len(response),
            )
            for word in response.split():
                yielded_any = True
                yield word + " "
            return

        except Exception as exc:
            _mark_failure(provider, exc)
            err_msg = _sanitize_error(exc)
            _record_llm_event(
                provider=provider,
                model=_get_used_model(provider),
                operation=op_label,
                status="error",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                error=err_msg,
            )
            log.warning(f"{provider} stream failed: {err_msg}")
            if yielded_any:
                if task_name == "bangla":
                    yield "\n\n[উত্তরটি সম্পূর্ণ হওয়ার আগেই সংযোগ বিচ্ছিন্ন হয়েছে — অনুগ্রহ করে আবার চেষ্টা করুন।]"
                else:
                    yield "\n\n[Response interrupted before completion — please retry.]"
                return

    fallback = _normalize_response(_rule_based_response(messages))
    _record_llm_event(
        provider="rule_based",
        model="fallback",
        operation=op_label,
        status="fallback",
        latency_ms=0,
        prompt_chars=p_chars,
        response_chars=len(fallback),
        error="All cloud LLM providers unavailable or in cooldown",
    )
    yield fallback


_GROQ_CHAT_MODELS = [
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
]


async def _groq_complete(messages: list, models: list[str] | None = None) -> str:
    client = _get_groq_client()
    last_error = None
    for model_name in (models or _GROQ_CHAT_MODELS):
        try:
            completion = await client.chat.completions.create(
                model=model_name,
                messages=messages,
                max_tokens=1024,
                temperature=0.3,
            )
            content = completion.choices[0].message.content or ""
            if content:
                _set_used_model("groq", model_name)
                return content
        except Exception as exc:
            last_error = exc
            log.warning(f"Groq model {model_name} failed: {_sanitize_error(exc)}")
    if last_error:
        raise last_error
    raise RuntimeError("All Groq chat models returned empty responses")


async def _groq_stream(messages: list, models: list[str] | None = None) -> AsyncGenerator[str, None]:
    client = _get_groq_client()
    last_error = None
    for model_name in (models or _GROQ_CHAT_MODELS):
        yielded_any = False
        try:
            stream = await client.chat.completions.create(
                model=model_name,
                messages=messages,
                max_tokens=1024,
                temperature=0.3,
                stream=True,
            )
            async for chunk in stream:
                token = chunk.choices[0].delta.content
                if token:
                    if not yielded_any:
                        _set_used_model("groq", model_name)
                    yielded_any = True
                    yield token
            if yielded_any:
                return
        except Exception as exc:
            last_error = exc
            log.warning(f"Groq stream model {model_name} failed: {_sanitize_error(exc)}")
            if yielded_any:
                raise
    if last_error:
        raise last_error
    raise RuntimeError("All Groq stream models returned empty responses")


_GEMINI_CHAT_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]


async def _gemini_complete(messages: list, models: list[str] | None = None) -> str:
    _ensure_gemini_configured()
    system_parts = [str(m.get("content", "")).strip() for m in messages if m.get("role") == "system" and m.get("content")]
    system_text = "\n\n".join(system_parts)
    conversation = "\n".join(
        [f"{m['role'].upper()}: {m['content']}" for m in messages if m.get("role") != "system"]
    )

    last_error = None
    for model_name in (models or _GEMINI_CHAT_MODELS):
        try:
            model = (
                genai.GenerativeModel(model_name, system_instruction=system_text)
                if system_text
                else genai.GenerativeModel(model_name)
            )
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    model.generate_content,
                    conversation,
                    request_options={"timeout": 30},
                ),
                timeout=35,
            )
            if response and response.text:
                _set_used_model("gemini", model_name)
                return response.text
        except asyncio.TimeoutError:
            last_error = RuntimeError(f"Gemini {model_name} timed out after 30s")
            log.warning(f"Gemini model {model_name} timed out")
        except Exception as exc:
            last_error = exc
            log.warning(f"Gemini model {model_name} failed: {_sanitize_error(exc)}")

    if last_error:
        raise last_error
    raise RuntimeError("All Gemini chat models failed")


async def _huggingface_complete(messages: list) -> str:
    if not settings.HF_API_KEY:
        raise RuntimeError("HF_API_KEY is not set")

    model_candidates = [
        settings.HF_MODEL,
        "Qwen/Qwen2.5-72B-Instruct",
        "Qwen/Qwen2.5-32B-Instruct",
        "mistralai/Mixtral-8x7B-Instruct-v0.1",
    ]
    headers = {
        "Authorization": f"Bearer {settings.HF_API_KEY}",
        "Content-Type": "application/json",
    }
    client = _get_hf_client()

    last_error = None
    for model_name in model_candidates:
        if not model_name:
            continue
        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": 1024,
        }
        try:
            response = await client.post(
                "https://router.huggingface.co/v1/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
            choices = data.get("choices") or []
            if choices:
                _set_used_model("huggingface", model_name)
                return choices[0].get("message", {}).get("content", "")
        except Exception as exc:
            last_error = exc
            continue

    if last_error:
        raise last_error
    return ""


def _normalize_response(text: str) -> str:
    """Normalize and validate LLM response for safety."""
    if isinstance(text, str) and text.strip():
        text = text.strip()[:8000]
        if len(text) == 0:
            return _rule_based_response([])
        return text
    return _rule_based_response([])


def _is_medical_emergency_question(message: str) -> bool:
    """Detect emergency symptoms via canonical LangGraph detector (with safe fallback)."""
    text = message or ""
    if _canonical_is_emergency_text is not None:
        return bool(_canonical_is_emergency_text(text))
    return bool(_FALLBACK_EMERGENCY_RE.search(text))


def _is_self_harm_question(message: str) -> bool:
    text = message or ""
    if _canonical_is_self_harm_text is not None:
        return bool(_canonical_is_self_harm_text(text))
    return bool(re.search(r"(suicid|self[- ]?harm|kill\s+myself|want\s+to\s+die|আত্মহত্যা|মরে\s*যেতে\s*চাই|বাঁচতে\s*চাই\s*না)", text, re.IGNORECASE))


def _rule_based_response(messages: list, context_mode: str = "general") -> str:
    """
    Rule-based fallback response for when all LLM providers fail.
    Prioritizes safety, Bangla support, and Bangladesh 999 / 16263 escalation.
    """
    last_message_raw = ""
    for msg in reversed(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            last_message_raw = str(msg.get("content", ""))
            break
    last_message = last_message_raw.lower()
    is_bn = bool(_BANGLA_CHAR_RE.search(last_message_raw))

    if _is_self_harm_question(last_message_raw):
        if is_bn:
            return (
                "আপনি খুব কঠিন সময়ের মধ্য দিয়ে যাচ্ছেন, এবং আপনি একা নন।\n\n"
                "এখনই যা করুন:\n"
                "• নিজেকে নিরাপদ রাখুন এবং একজন বিশ্বস্ত পরিবার বা বন্ধুর সাথে কথা বলুন।\n"
                "• তাৎক্ষণিক সাহায্যের জন্য **৯৯৯** (জাতীয় জরুরি সেবা) নম্বরে কল করুন বা নিকটস্থ হাসপাতালে যান।\n"
                "• সরকারি স্বাস্থ্য বাতায়ন: **১৬২৬৩**।"
            )
        return (
            "I'm sorry you're going through this much pain — you do not have to face it alone.\n\n"
            "Please do this right now:\n"
            "• Reach out to a trusted family member, friend, or someone nearby — do not stay alone.\n"
            "• Call **999** (Bangladesh National Emergency Service) or go to the nearest hospital emergency department.\n"
            "• Government health helpline (Shastho Batayon): **16263**."
        )

    if _is_medical_emergency_question(last_message_raw):
        if is_bn:
            return (
                "জরুরি সতর্কতা:\n\n"
                "আপনার বর্ণিত লক্ষণগুলো গুরুতর হতে পারে। এআই উত্তরের ওপর নির্ভর করবেন না।\n\n"
                "অবিলম্বে **৯৯৯** (বাংলাদেশ জাতীয় জরুরি সেবা) নম্বরে কল করুন অথবা নিকটস্থ হাসপাতালের জরুরি বিভাগে যান।\n"
                "বুকে ব্যথা বা চাপকে গ্যাস্ট্রিক ভেবে অবহেলা করবেন না।\n"
                "সরকারি স্বাস্থ্য বাতায়ন: **১৬২৬৩**।"
            )
        return (
            "EMERGENCY WARNING\n\n"
            "This appears to be a medical emergency. Do NOT rely on AI guidance.\n\n"
            "CALL **999** IMMEDIATELY or go to the nearest hospital emergency room.\n"
            "Do not dismiss chest pain or chest pressure as gas.\n\n"
            "For urgent medical advice on the way, Shastho Batayon: **16263**."
        )

    if any(word in last_message for word in ["dengue", "fever", "জ্বর", "ডেঙ্গু", "bone pain", "jor"]):
        if is_bn:
            return (
                "জ্বর বা ডেঙ্গুর আশঙ্কায় প্রাথমিক করণীয়:\n\n"
                "• পর্যাপ্ত বিশ্রাম নিন এবং প্রচুর পানি, ওরস্যালাইন (ORS) বা তরল খাবার পান করুন।\n"
                "• জ্বরে অ্যাসপিরিন বা NSAID (ইবুপ্রোফেন, ডাইক্লোফেনাক, ন্যাপ্রক্সেন) কখনোই খাবেন না।\n"
                "• চিকিৎসকের পরামর্শে NS1 অ্যান্টিজেন ও CBC (প্লেটলেট) পরীক্ষা করান।\n\n"
                "বিপজ্জনক লক্ষণ (অবিলম্বে ৯৯৯ বা ১৬২৬৩ / হাসপাতালে যান):\n"
                "• পেটে তীব্র ব্যথা বা ক্রমাগত বমি\n"
                "• নাক, মাড়ি বা মলের সাথে রক্তপাত\n"
                "• শ্বাসকষ্ট, বুকে ব্যথা, অতিরিক্ত ঝিমুনি বা ঠান্ডা ঘাম"
            )
        return (
            "For your fever/dengue concern:\n\n"
            "Immediate Steps:\n"
            "  • Rest and drink plenty of water, ORS, or electrolyte fluids\n"
            "  • Do NOT take aspirin or NSAIDs (ibuprofen, diclofenac, naproxen) for fever or suspected dengue\n"
            "  • Monitor temperature regularly\n\n"
            "Danger Signs (Go to Hospital / Call 999 or 16263):\n"
            "  • Severe abdominal pain or persistent vomiting\n"
            "  • Bleeding (nose, gums, or stool)\n"
            "  • Difficulty breathing, chest pain, drowsiness, or cold clammy skin\n\n"
            "Next Steps:\n"
            "  • Consult a doctor promptly for NS1 antigen and CBC (platelet count)"
        )

    if any(word in last_message for word in ["lab", "test", "result", "রিপোর্ট", "পরীক্ষা"]):
        if is_bn:
            return (
                "ল্যাব রিপোর্ট সম্পর্কে:\n\n"
                "এই মুহূর্তে এআই সেবাটি সাময়িকভাবে অনুপলব্ধ। সঠিক ব্যাখ্যার জন্য মূল রিপোর্টটি নিবন্ধিত চিকিৎসককে দেখান।\n"
                "জরুরি বা অস্বাভাবিক লক্ষণ থাকলে **৯৯৯** বা **১৬২৬৩** নম্বরে যোগাযোগ করুন।"
            )
        return (
            "For lab test interpretation:\n\n"
            "AI cannot replace professional medical interpretation.\n"
            "  • Show your original lab report to your doctor or a qualified pathologist\n"
            "  • Do not rely solely on reference ranges\n"
            "For urgent symptoms, call **999** or **16263**."
        )

    if any(word in last_message for word in ["skin", "rash", "wound", "চর্ম", "ত্বক", "ফুসকুড়ি"]):
        if is_bn:
            return (
                "ত্বকের সমস্যায় প্রাথমিক যত্ন:\n\n"
                "• আক্রান্ত স্থান পরিষ্কার ও শুকনো রাখুন এবং চুলকাবেন না।\n"
                "• চিকিৎসকের পরামর্শ ছাড়া স্টেরয়েড বা ট্রিপল ক্রিম ব্যবহার করবেন না।\n"
                "• জ্বরসহ র‍্যাশ, ফোসকা, পুঁজ বা দ্রুত ছড়িয়ে পড়লে চিকিৎসকের কাছে যান (জরুরি ক্ষেত্রে ৯৯৯ বা ১৬২৬৩)।"
            )
        return (
            "For skin concerns:\n\n"
            "  • Keep the area clean and dry, and avoid scratching\n"
            "  • Avoid OTC steroid or triple-combination creams without a prescription\n"
            "  • Seek care promptly for spreading rash, pus, blisters, or fever (urgent: **999** or **16263**)."
        )

    if any(word in last_message for word in ["medicine", "drug", "prescription", "tablet", "ওষুধ", "ঔষধ"]):
        if is_bn:
            return (
                "ওষুধ ও প্রেসক্রিপশন সম্পর্কে:\n\n"
                "• চিকিৎসকের পরামর্শ অনুযায়ী নির্ধারিত মাত্রা ও মেয়াদ মেনে ওষুধ খান।\n"
                "• প্রেসক্রিপশন ছাড়া অ্যান্টিবায়োটিক বা স্টেরয়েড শুরু বা বন্ধ করবেন না।\n"
                "• তীব্র পার্শ্বপ্রতিক্রিয়ায় অবিলম্বে **৯৯৯** বা **১৬২৬৩** নম্বরে কল করুন।"
            )
        return (
            "For medicine and prescription questions:\n\n"
            "  • Take medicines only as prescribed by a licensed doctor or confirmed by a pharmacist\n"
            "  • Do not start or stop antibiotics or steroids without medical advice\n"
            "  • For severe reactions or suspected overdose, call **999** or **16263** immediately."
        )

    if is_bn:
        return (
            "এই মুহূর্তে এআই সেবাটি সাময়িকভাবে বিঘ্নিত রয়েছে।\n\n"
            "সাধারণ পরামর্শ:\n"
            "• বিশ্রাম নিন, পর্যাপ্ত পানি পান করুন এবং লক্ষণগুলো লক্ষ্য করুন।\n"
            "• শ্বাসকষ্ট, বুকে ব্যথা, রক্তপাত, অজ্ঞান হওয়া বা দ্রুত অবস্থা খারাপ হলে অবিলম্বে **৯৯৯** বা **১৬২৬৩** নম্বরে কল করুন অথবা নিকটস্থ হাসপাতালে যান।\n"
            "অনুগ্রহ করে কিছুক্ষণ পর আবার চেষ্টা করুন।"
        )
    return (
        "I'm experiencing a temporary service interruption.\n\n"
        "General guidance:\n"
        "  • Rest, stay hydrated, and monitor your symptoms\n"
        "  • Seek immediate care (**999** or **16263**) for difficulty breathing, chest pain, bleeding, fainting, or rapidly worsening symptoms\n"
        "  • Consult a qualified healthcare provider for ongoing concerns.\n\n"
        "Please try again shortly."
    )
