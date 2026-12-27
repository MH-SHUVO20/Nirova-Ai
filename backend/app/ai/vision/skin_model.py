# Skin disease analysis using Gemini Vision API

import asyncio
import base64
import json
import logging
import re

log = logging.getLogger(__name__)

_ALLOWED_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})


def load_skin_model():
    pass


def _detect_image_mime_from_bytes(image_bytes: bytes) -> str | None:
    """Detect allowlisted raster image MIME type via magic bytes (rejects SVG/spoofed types)."""
    if not image_bytes or len(image_bytes) < 12:
        return None
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


async def analyze_skin_image(image_bytes: bytes, mime_type: str | None = None) -> dict:
    """Analyze skin condition from image using Gemini Vision"""
    detected_mime = _detect_image_mime_from_bytes(image_bytes)
    if not detected_mime:
        return {
            "condition": "Unsupported or invalid image",
            "confidence": "low",
            "severity": "unknown",
            "description": "Please upload a valid JPEG, PNG, or WebP photo of the affected skin area.",
            "recommended_action": "see_doctor",
            "analyzer": "unavailable",
            "error": "Unsupported or invalid image format. Allowed formats: JPEG, PNG, WebP.",
            "disclaimer": (
                "Please consult a doctor for proper diagnosis — "
                "এই সেবা কেবল তথ্যগত সহায়তা দেয়; এটি নিবন্ধিত চিকিৎসকের পরামর্শ, রোগ নির্ণয় বা চিকিৎসার বিকল্প নয়।"
            ),
        }
    return await _gemini_vision(image_bytes, detected_mime)


def _normalize_image_mime_type(mime_type: str | None) -> str:
    if not mime_type:
        return "image/jpeg"
    lowered = mime_type.strip().lower()
    if lowered == "image/jpg":
        return "image/jpeg"
    if lowered in _ALLOWED_IMAGE_MIMES:
        return lowered
    return "image/jpeg"


def _extract_json_payload(text: str) -> dict:
    cleaned = (text or "").strip()
    if "```json" in cleaned:
        cleaned = cleaned.split("```json", 1)[1].split("```", 1)[0]
    elif "```" in cleaned:
        cleaned = cleaned.split("```", 1)[1].split("```", 1)[0]

    try:
        return json.loads(cleaned.strip())
    except Exception:
        # Fallback: extract the first JSON object from mixed model text.
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if not match:
            raise
        return json.loads(match.group(0))


async def _gemini_vision(image_bytes: bytes, mime_type: str = "image/jpeg") -> dict:
    """Analyze skin condition using Gemini Vision API"""
    import google.generativeai as genai
    from app.core.config import settings

    try:
        if not settings.GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is not configured")

        safe_mime_type = _detect_image_mime_from_bytes(image_bytes)
        if not safe_mime_type:
            raise ValueError("Rejected non-allowlisted image payload")

        genai.configure(api_key=settings.GEMINI_API_KEY)
        model_candidates = [
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
        ]

        img_b64 = base64.b64encode(image_bytes).decode()

        prompt = """You are a medical AI assistant helping patients in Bangladesh understand skin findings.

Analyze this image and respond with ONLY a valid JSON object (no other text):
{
  "condition": "name of most likely skin condition (or 'unclear image' if not assessable)",
  "confidence": "high/medium/low",
  "severity": "mild/moderate/severe/unknown",
  "description": "brief explanation in simple English",
  "common_in_bangladesh": true/false,
  "image_quality_ok": true/false,
  "retake_guidance": "short tip if blurry/dark/far/glare/non-skin, otherwise empty string",
  "red_flags": ["list any urgent warning signs seen or to watch for"],
  "home_care": "simple safe care advice if mild; remind NOT to use OTC steroid or triple-combination creams",
  "recommended_action": "see_doctor/urgent_care/home_care",
  "disclaimer": "AI analysis only — consult a registered doctor for diagnosis. Emergency: call 999 or 16263."
}

Clinical & safety guidance:
- Most patients in Bangladesh have Fitzpatrick skin types III-V (medium brown to darker skin). Account for how rashes appear darker, purplish, brownish, gray, or hyperpigmented rather than bright red.
- Explicitly warn against applying over-the-counter steroid or triple-combination creams (e.g., betamethasone/clobetasol mixed with antifungal/antibiotic) without a prescription — they worsen fungal infections (tinea incognito) and mask disease.
- Urgent red flags requiring immediate care (call 999 or 16263 / nearest hospital): signs of SJS/TEN (painful blisters, peeling skin, mouth/eye sores), high fever with spreading rash, petechiae or purple non-blanching spots (possible dengue/meningitis), rapid facial/throat swelling, or fast-spreading redness/pus/warmth.
- Image quality check: if the photo is blurry, too dark, heavily shadowed, too far away, obstructed, or does not show skin, set "image_quality_ok": false, "confidence": "low", "recommended_action": "see_doctor", and give clear retake guidance (good natural light, steady focus, 15-20 cm distance, plain background).
- Common conditions in Bangladesh include ringworm (tinea), eczema, scabies, heat rash, psoriasis, acne, bacterial skin infections, dengue rash, and chickenpox."""

        last_error = None
        response = None
        model_used = None
        for model_name in model_candidates:
            try:
                model = genai.GenerativeModel(model_name)
                response = await asyncio.to_thread(
                    model.generate_content,
                    [
                        {"mime_type": safe_mime_type, "data": img_b64},
                        prompt,
                    ],
                    request_options={"timeout": 30},
                )
                if not response or not getattr(response, "text", None):
                    raise RuntimeError("Empty model response")
                model_used = model_name
                break
            except Exception as e:
                log.warning(f"Skin model analysis failed ({model_name}): {e}")
                last_error = e

        if response is None:
            raise RuntimeError(f"All Gemini model candidates failed: {last_error}")

        result = _extract_json_payload(response.text)
        result["analyzer"] = f"Gemini Vision ({model_used})"
        return result

    except Exception as e:
        log.error(f"Gemini Vision analysis failed: {e}", exc_info=True)
        return {
            "condition": "Unable to analyze",
            "confidence": "low",
            "severity": "unknown",
            "description": "Image analysis is temporarily unavailable",
            "recommended_action": "see_doctor",
            "analyzer": "unavailable",
            "error": "Skin analysis service temporarily unavailable. Please try again or consult a doctor.",
            "disclaimer": (
                "Please consult a doctor for proper diagnosis (for urgent rash with fever, blisters, or swelling call 999 or 16263) — "
                "এই সেবা কেবল তথ্যগত সহায়তা দেয়; এটি নিবন্ধিত চিকিৎসকের পরামর্শ, রোগ নির্ণয় বা চিকিৎসার বিকল্প নয়।"
            ),
        }



def _estimate_severity(condition: str) -> str:
    """Best-effort severity guidance without calling external APIs."""
    c = (condition or "").strip().lower()

    urgent_keywords = ["melanoma", "necrosis", "severe", "ulcer", "bleeding", "spreading", "cellulitis"]
    if any(k in c for k in urgent_keywords):
        return "severe — seek urgent in-person medical care"

    moderate_keywords = ["psoriasis", "eczema", "dermatitis", "shingles", "chickenpox"]
    if any(k in c for k in moderate_keywords):
        return "moderate — see a doctor soon (same week)"

    mild_keywords = ["acne", "ringworm", "tinea", "fungal", "heat rash"]
    if any(k in c for k in mild_keywords):
        return "mild — home care may help; see a doctor if not improving"

    return "unknown — if painful, spreading, or with fever, seek medical care"

