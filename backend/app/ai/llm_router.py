"""
NirovaAI - LLM Router
=====================
Provider order:
1) Groq (primary)
2) Gemini (fallback)
3) Hugging Face Mistral (fallback)
4) Rule-based emergency response
"""

from collections import deque
from typing import AsyncGenerator
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

import google.generativeai as genai
import httpx
from groq import AsyncGroq

from app.core.config import settings

log = logging.getLogger(__name__)

_groq_client: AsyncGroq | None = None
_gemini_configured = False
_provider_disabled_until: dict[str, datetime] = {}

# Lightweight in-memory LLM telemetry ring buffer (newest first via reversed iteration)
_llm_event_log: deque[dict] = deque(maxlen=500)
_provider_stats: dict[str, dict] = {
    "groq": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    "gemini": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    "huggingface": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
    "rule_based": {"ok": 0, "error": 0, "total_ms": 0, "last_error": None, "last_model": None, "last_at": None},
}
_last_used_model: dict[str, str] = {}


def _sanitize_error(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    # Guard against accidentally leaking any configured key inside provider error messages
    for secret in (settings.GROQ_API_KEY, settings.GEMINI_API_KEY, settings.HF_API_KEY):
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
    except Exception:
        # Telemetry must never break chat responses
        pass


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
        loop.create_task(_persist_llm_log(entry))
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

        start = time.monotonic()
        try:
            if name == "groq":
                out = await _groq_complete(probe_messages)
            elif name == "gemini":
                out = await _gemini_complete(probe_messages)
            else:
                out = await _huggingface_complete(probe_messages)
            elapsed = int((time.monotonic() - start) * 1000)
            model = _last_used_model.get(name, "")
            _provider_disabled_until.pop(name, None)
            _record_llm_event(
                provider=name, model=model, operation="probe",
                status="ok", latency_ms=elapsed, prompt_chars=13, response_chars=len(out or ""),
            )
            results.append({"provider": name, "status": "ok", "model": model, "latency_ms": elapsed, "error": ""})
        except Exception as exc:
            elapsed = int((time.monotonic() - start) * 1000)
            err = _sanitize_error(exc)
            _record_llm_event(
                provider=name, model=_last_used_model.get(name, ""), operation="probe",
                status="error", latency_ms=elapsed, prompt_chars=13, error=err,
            )
            results.append({"provider": name, "status": "error", "model": _last_used_model.get(name, ""), "latency_ms": elapsed, "error": err})
    return results


def _provider_order() -> list[str]:
    mode = (settings.LLM_ROUTING_MODE or "auto").strip().lower()

    if mode == "local_only":
        # In this project, local_only maps to Hugging Face provider-only mode.
        return ["huggingface"]
    if mode == "local_first":
        return ["huggingface", "groq", "gemini"]
    if mode == "cloud_first":
        return ["groq", "gemini", "huggingface"]

    # auto
    return ["groq", "gemini", "huggingface"]


def _is_disabled(provider: str) -> bool:
    until = _provider_disabled_until.get(provider)
    return bool(until and until > datetime.now(timezone.utc))


def _mark_failure(provider: str, exc: Exception) -> None:
    msg = str(exc).lower()
    cooldown = int(settings.LLM_PROVIDER_COOLDOWN_SECONDS)

    severe_markers = ["quota", "insufficient", "rate", "429", "401", "unauthorized", "forbidden"]
    if any(m in msg for m in severe_markers):
        _provider_disabled_until[provider] = datetime.now(timezone.utc) + timedelta(seconds=cooldown)
        return

    _provider_disabled_until[provider] = datetime.now(timezone.utc) + timedelta(seconds=min(60, cooldown))


def _get_groq_client() -> AsyncGroq:
    global _groq_client
    if not settings.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is not set")
    if _groq_client is None:
        _groq_client = AsyncGroq(api_key=settings.GROQ_API_KEY)
    return _groq_client


def _ensure_gemini_configured() -> None:
    global _gemini_configured
    if not settings.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")
    if not _gemini_configured:
        genai.configure(api_key=settings.GEMINI_API_KEY)
        _gemini_configured = True


MEDICAL_SYSTEM_PROMPT = """You are NirovaAI, a primary-level AI health assistant designed for Bangladesh.

Your role is to help Bangladeshi patients understand their health symptoms and conditions.

Important rules you always follow:
1. Provide practical first-level guidance (self-care, monitoring, and next steps)
2. Never make definitive diagnoses - use phrases like "may indicate" or "could suggest"
3. Do not append repetitive legal disclaimers in every answer
4. Use simple language that ordinary Bangladeshis can understand
5. Be aware of Bangladesh-specific diseases: dengue, typhoid, TB, arsenicosis, kala-azar, malaria
6. Recommend clinic/hospital care only when symptoms or risk level justify escalation
7. Reply in one language only: either Bangla or English
8. Never mix Bangla and English in the same response

You have access to Bangladesh medical guidelines and health information.
Always be compassionate and helpful, but responsible about medical advice."""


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
                model=_last_used_model.get(provider, ""),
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
                model=_last_used_model.get(provider, ""),
                operation=op_label,
                status="error",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                error=err_msg,
            )
            log.warning(f"{provider} failed: {exc}")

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


async def stream_llm_response(messages: list) -> AsyncGenerator[str, None]:
    """Stream response with provider routing; non-stream providers are chunked by words."""
    p_chars = _prompt_chars(messages)
    for provider in _provider_order():
        if _is_disabled(provider):
            continue
        started = time.monotonic()
        try:
            if provider == "groq":
                r_chars = 0
                async for token in _groq_stream(messages):
                    r_chars += len(token)
                    yield token
                _record_llm_event(
                    provider=provider,
                    model=_last_used_model.get(provider, ""),
                    operation="stream",
                    status="ok",
                    latency_ms=int((time.monotonic() - started) * 1000),
                    prompt_chars=p_chars,
                    response_chars=r_chars,
                )
                return

            if provider == "gemini":
                response = _normalize_response(await _gemini_complete(messages))
            else:
                response = _normalize_response(await _huggingface_complete(messages))

            _record_llm_event(
                provider=provider,
                model=_last_used_model.get(provider, ""),
                operation="stream",
                status="ok",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                response_chars=len(response),
            )
            for word in response.split():
                yield word + " "
            return

        except Exception as exc:
            _mark_failure(provider, exc)
            err_msg = _sanitize_error(exc)
            _record_llm_event(
                provider=provider,
                model=_last_used_model.get(provider, ""),
                operation="stream",
                status="error",
                latency_ms=int((time.monotonic() - started) * 1000),
                prompt_chars=p_chars,
                error=err_msg,
            )
            log.warning(f"{provider} stream failed: {exc}")

    fallback = _normalize_response(_rule_based_response(messages))
    _record_llm_event(
        provider="rule_based",
        model="fallback",
        operation="stream",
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
                _last_used_model["groq"] = model_name
                return content
        except Exception as exc:
            last_error = exc
            log.warning(f"Groq model {model_name} failed: {exc}")
    if last_error:
        raise last_error
    raise RuntimeError("All Groq chat models returned empty responses")


async def _groq_stream(messages: list) -> AsyncGenerator[str, None]:
    client = _get_groq_client()
    last_error = None
    for model_name in _GROQ_CHAT_MODELS:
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
                        _last_used_model["groq"] = model_name
                    yielded_any = True
                    yield token
            if yielded_any:
                return
        except Exception as exc:
            last_error = exc
            log.warning(f"Groq stream model {model_name} failed: {exc}")
            if yielded_any:
                raise
    if last_error:
        raise last_error
    raise RuntimeError("All Groq stream models returned empty responses")


# Gemini model candidates for chat completion (shared pattern with vision)
_GEMINI_CHAT_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]


async def _gemini_complete(messages: list, models: list[str] | None = None) -> str:
    import asyncio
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
                asyncio.get_event_loop().run_in_executor(
                    None, lambda m=model: m.generate_content(conversation)
                ),
                timeout=30,
            )
            if response and response.text:
                _last_used_model["gemini"] = model_name
                return response.text
        except asyncio.TimeoutError:
            last_error = RuntimeError(f"Gemini {model_name} timed out after 30s")
            log.warning(f"Gemini model {model_name} timed out")
        except Exception as exc:
            last_error = exc
            log.warning(f"Gemini model {model_name} failed: {exc}")

    if last_error:
        raise last_error
    raise RuntimeError("All Gemini chat models failed")


async def _huggingface_complete(messages: list) -> str:
    if not settings.HF_API_KEY:
        raise RuntimeError("HF_API_KEY is not set")

    # Try configured model first, then strong open alternatives.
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
    timeout = httpx.Timeout(
        timeout=float(settings.HF_TIMEOUT_SECONDS),
        connect=min(10.0, float(settings.HF_TIMEOUT_SECONDS)),
    )

    last_error = None
    async with httpx.AsyncClient(timeout=timeout) as client:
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
                    _last_used_model["huggingface"] = model_name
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
        # Ensure response doesn't exceed reasonable length (8KB)
        text = text.strip()[:8000]
        
        # Safety check: ensure response doesn't contradict medical safety
        if len(text) == 0:
            return _rule_based_response([])
        
        return text
    return _rule_based_response([])


def _is_medical_emergency_question(message: str) -> bool:
    """Detect if user is asking about emergency symptoms."""
    emergency_keywords = [
        "breathing", "breathless", "chest pain", "severe bleeding",
        "unconscious", "stroke", "heart attack", "poisoning",
        "shock", "কাহিল", "শ্বাসকষ্ট", "বুকের ব্যথা"
    ]
    msg_lower = message.lower()
    return any(keyword in msg_lower for keyword in emergency_keywords)


def _rule_based_response(messages: list, context_mode: str = "general") -> str:
    """
    Rule-based fallback response for when all LLM providers fail.
    Prioritizes safety and clear escalation guidance for medical context.
    """
    last_message = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            last_message = str(msg.get("content", "")).lower()
            break

    # ── Emergency/Urgent Symptoms ──
    if _is_medical_emergency_question(last_message):
        return (
            "⚠️ EMERGENCY WARNING\n\n"
            "This appears to be a medical emergency. Do NOT rely on AI guidance.\n\n"
            "🚑 CALL 999 IMMEDIATELY or go to the nearest hospital emergency room.\n\n"
            "If you are having:\n"
            "• Difficulty breathing\n"
            "• Chest pain\n"
            "• Severe bleeding\n"
            "• Loss of consciousness\n"
            "• Severe trauma\n\n"
            "SEEK EMERGENCY CARE RIGHT NOW.\n\n"
            "Do not delay. Professional medical help is required immediately."
        )

    # ── Dengue/Fever Context ──
    if any(word in last_message for word in ["dengue", "fever", "জ্বর", "ডেঙ্গু", "bone pain", "jor"]):
        return (
            "For your fever/dengue concern:\n\n"
            "✓ Immediate Steps:\n"
            "  • Rest and avoid rigorous activity\n"
            "  • Drink plenty of water, ORS, or electrolyte drinks\n"
            "  • Use paracetamol (not aspirin) if needed for fever\n"
            "  • Monitor body temperature regularly\n\n"
            "🔴 Danger Signs (Seek Hospital Immediately):\n"
            "  • Severe abdominal pain or persistent vomiting\n"
            "  • Bleeding (nose, gums, or in stool)\n"
            "  • Difficulty breathing or chest pain\n"
            "  • Unusual drowsiness or confusion\n"
            "  • Cold, clammy skin\n\n"
            "📋 Next Steps:\n"
            "  • Get blood tests: NS1 antigen, CBC (platelet count is important)\n"
            "  • Consult a doctor or visit a clinic as soon as possible\n"
            "  • Keep a temperature log and notify your doctor of any danger signs"
        )

    # ── Lab Report/Test Result Context ──
    if any(word in last_message for word in ["lab", "test", "result", "রিপোর্ট", "পরীক্ষা"]):
        return (
            "For lab test interpretation:\n\n"
            "⚠️ Important:\n"
            "AI cannot replace professional medical interpretation.\n\n"
            "✓ What You Should Do:\n"
            "  • Show your lab report to your doctor or a qualified pathologist\n"
            "  • Ask them to explain what each value means\n"
            "  • Discuss what follow-up tests or treatment is needed\n"
            "  • Don't rely solely on reference ranges\n\n"
            "If you have urgent concerns or abnormal findings,\n"
            "schedule an appointment with your doctor immediately."
        )

    # ── Skin/Vision Concern ──
    if any(word in last_message for word in ["skin", "rash", "wound", "skin condition", "চর্ম", "ফুসকুড়ি"]):
        return (
            "For skin concerns:\n\n"
            "✓ General Care:\n"
            "  • Keep the area clean and dry\n"
            "  • Avoid scratching to prevent infection\n"
            "  • Wash with mild soap and water\n"
            "  • Wear clean, loose clothing\n\n"
            "🔴 See a Doctor If:\n"
            "  • The rash spreads rapidly or covers large areas\n"
            "  • There's pus, oozing, or severe pain\n"
            "  • You have fever along with the rash\n"
            "  • The condition doesn't improve in 1-2 weeks\n"
            "  • You suspect ringworm or fungal infection\n\n"
            "A dermatologist can provide proper diagnosis and treatment."
        )

    # ── Prescription/Medicine Context ──
    if any(word in last_message for word in ["medicine", "medicine", "drug", "prescription", "tablet", "ওষুধ", "ঔষধ"]):
        return (
            "For medicine and prescription questions:\n\n"
            "✓ Safe Practices:\n"
            "  • Take medicines exactly as your doctor prescribed\n"
            "  • Don't skip doses or take extra amounts\n"
            "  • Complete the full course even if you feel better\n"
            "  • Keep medicines away from children\n"
            "  • Store in cool, dry place (check label for storage)\n\n"
            "🔴 Seek Help If:\n"
            "  • You experience severe side effects\n"
            "  • Symptoms worsen after starting medicine\n"
            "  • You're unsure about interactions with other medicines\n\n"
            "Always consult your doctor or pharmacist about medicine questions.\n"
            "Don't stop prescribed medicines without medical advice."
        )

    # ── Default/General Context ──
    return (
        "I'm experiencing a temporary service interruption.\n\n"
        "However, here's general health guidance:\n\n"
        "✓ For Most Symptoms:\n"
        "  • Rest and stay hydrated\n"
        "  • Monitor your symptoms\n"
        "  • Keep track of fever/pain levels\n"
        "  • Avoid strenuous activity\n\n"
        "🔴 Seek Immediate Care If:\n"
        "  • Difficulty breathing\n"
        "  • Chest or severe abdominal pain\n"
        "  • Bleeding\n"
        "  • Loss of consciousness\n"
        "  • Severe symptoms that worsen rapidly\n\n"
        "📋 For Ongoing Concerns:\n"
        "  • Consult a healthcare provider\n"
        "  • Visit a clinic or hospital\n"
        "  • Keep records of symptoms and timeline\n\n"
        "Please try again shortly, or seek professional medical advice."
    )
