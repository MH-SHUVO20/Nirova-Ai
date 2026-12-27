"""
NirovaAI — LLM Verification Layer
===================================
Cross-validates every ML model prediction with an LLM before showing results.

The verification flow:
1. ML model produces a prediction (disease/dengue)
2. This module sends the prediction + original symptoms to the LLM
3. LLM reviews and provides: agreement level, justification, safety flags
4. Combined result is returned to the user

This ensures predictions are medically reasonable and adds an extra
layer of safety before patients act on AI-generated guidance.
"""

import json
import logging
import re
from typing import Any, List

from app.ai.llm_router import get_llm_response

log = logging.getLogger(__name__)

_AGREEMENT_VALUES = frozenset({"agree", "partially_agree", "disagree"})
_CONFIDENCE_VALUES = frozenset({"appropriate", "too_high", "too_low"})
_DENGUE_HINT_VALUES = frozenset({"primary", "secondary", "uncertain"})

_HIGH_RISK_CONDITION_KEYWORDS = (
    "heart attack",
    "myocardial",
    "stroke",
    "brain hemorrhage",
    "paralysis",
    "sepsis",
    "meningitis",
    "pulmonary embolism",
    "anaphylaxis",
    "preeclampsia",
    "eclampsia",
    "ectopic",
    "hemorrhagic",
    "dengue shock",
    "dengue",
    "severe pneumonia",
    "poison",
    "overdose",
    "kidney failure",
    "acute abdomen",
)


def _language_rule(language: str) -> str:
    lang = (language or "en").strip().lower()
    if lang in {"bn", "bangla", "bengali"}:
        return "Bangla (Bengali script only)"
    return "simple English"


def _parse_strict_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no", ""}:
            return False
    return default


def _parse_enum(value: Any, allowed: frozenset[str], default: str) -> str:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in allowed:
            return lowered
    return default


def _parse_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if isinstance(item, (str, int, float)) and str(item).strip()]


def _is_high_risk_ml_prediction(ml_prediction: dict) -> bool:
    label = str(
        ml_prediction.get("predicted_disease")
        or ml_prediction.get("result")
        or ""
    ).strip().lower()
    if not label:
        return False
    if ml_prediction.get("is_dengue_positive") is True:
        return True
    return any(kw in label for kw in _HIGH_RISK_CONDITION_KEYWORDS)


async def verify_disease_prediction(
    *,
    symptoms: List[str],
    ml_prediction: dict,
    language: str = "en",
) -> dict:
    """
    Verify a disease prediction from the ML model using an LLM.

    Args:
        symptoms: List of symptom strings the user reported
        ml_prediction: Raw output from predict_disease()
        language: Output language code ("en" or "bn")

    Returns:
        Verification result with agreement level and justification
    """
    predicted_disease = ml_prediction.get("predicted_disease", "Unknown")
    confidence = ml_prediction.get("confidence", 0.0)
    top3 = ml_prediction.get("top3_predictions", [])
    lang_text = _language_rule(language)

    top3_text = ", ".join(
        f"{p.get('disease', '?')} ({round(p.get('probability', 0) * 100)}%)"
        for p in top3
    ) if top3 else "None"

    prompt = [
        {
            "role": "system",
            "content": (
                "You are a medical AI verification system for NirovaAI, a health platform in Bangladesh. "
                "An ML model has predicted a disease from patient symptoms. Your job is to verify whether "
                "this prediction is medically reasonable.\n\n"
                "Rules:\n"
                "1. Evaluate whether the symptoms logically support the predicted disease\n"
                "2. Be conservative — if unsure, recommend doctor consultation\n"
                "3. Consider Bangladesh-specific diseases (dengue, typhoid, TB, malaria)\n"
                "4. Flag any emergency symptoms the ML model may have missed\n"
                "5. Do not recommend specific antibiotic, steroid, or NSAID/aspirin doses\n"
                "6. Respond ONLY with valid JSON, no other text\n\n"
                "Response format:\n"
                "{\n"
                '  "agreement": "agree" | "partially_agree" | "disagree",\n'
                f'  "justification": "brief explanation in {lang_text} (2-3 sentences)",\n'
                '  "confidence_assessment": "appropriate" | "too_high" | "too_low",\n'
                '  "safety_flags": ["list of any safety concerns"],\n'
                '  "additional_diseases_to_consider": ["other diseases to rule out"],\n'
                f'  "recommended_action": "specific next step for the patient in {lang_text}",\n'
                '  "emergency_warning": true | false\n'
                "}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Patient symptoms: {', '.join(symptoms)}\n"
                f"ML Model prediction: {predicted_disease}\n"
                f"ML confidence: {round(confidence * 100)}%\n"
                f"Top 3 predictions: {top3_text}\n\n"
                "Please verify this prediction."
            ),
        },
    ]

    try:
        response = await get_llm_response(prompt, task="verify")
        verification = _parse_verification_response(response)
        verification["verified"] = True
        verification["verifier"] = "LLM"
        return verification
    except Exception as e:
        log.warning(f"LLM disease verification failed: {e}")
        return _fallback_verification(ml_prediction)


async def verify_dengue_prediction(
    *,
    symptoms: List[str],
    lab_values: dict,
    ml_prediction: dict,
    language: str = "en",
) -> dict:
    """
    Verify a dengue prediction from the ML model using an LLM.

    Args:
        symptoms: List of symptom strings (for context)
        lab_values: Dict with NS1, IgG, IgM values
        ml_prediction: Raw output from predict_dengue()
        language: Output language code ("en" or "bn")

    Returns:
        Verification result with agreement level and justification
    """
    result_label = ml_prediction.get("result", "Unknown")
    probability = ml_prediction.get("probability", 0.0)
    is_positive = ml_prediction.get("is_dengue_positive", False)
    lang_text = _language_rule(language)

    lab_text = ", ".join(
        f"{k}={'Positive' if v else 'Negative'}"
        for k, v in lab_values.items()
        if k in ("NS1", "IgG", "IgM") and v is not None
    )

    symptoms_text = ", ".join(symptoms) if symptoms else "None reported"

    prompt = [
        {
            "role": "system",
            "content": (
                "You are a medical AI verification system for NirovaAI, a health platform in Bangladesh. "
                "An ML model has predicted a dengue result from patient lab values. Your job is to verify "
                "whether this prediction is medically reasonable based on clinical guidelines.\n\n"
                "Bangladesh dengue clinical knowledge:\n"
                "- NS1 antigen is most reliable in first 5 days of fever\n"
                "- IgM appears after day 5, indicates current/recent infection\n"
                "- IgG indicates past infection or secondary dengue\n"
                "- NS1+ alone is strong evidence for dengue\n"
                "- IgM+ with symptoms is moderate evidence\n"
                "- IgG+ alone may be past infection\n"
                "- Aspirin and NSAIDs MUST be avoided in suspected dengue due to bleeding risk\n\n"
                "Rules:\n"
                "1. Evaluate if lab values support the ML prediction\n"
                "2. Consider the symptoms alongside lab values\n"
                "3. Flag dangerous dengue warning signs\n"
                "4. Respond ONLY with valid JSON\n\n"
                "Response format:\n"
                "{\n"
                '  "agreement": "agree" | "partially_agree" | "disagree",\n'
                f'  "justification": "brief explanation in {lang_text} (2-3 sentences)",\n'
                '  "confidence_assessment": "appropriate" | "too_high" | "too_low",\n'
                '  "safety_flags": ["list of safety concerns"],\n'
                '  "dengue_type_hint": "primary" | "secondary" | "uncertain",\n'
                f'  "recommended_action": "specific next step in {lang_text}",\n'
                '  "emergency_warning": true | false\n'
                "}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Lab results: {lab_text}\n"
                f"Patient symptoms: {symptoms_text}\n"
                f"ML Model prediction: {result_label}\n"
                f"ML probability: {round(probability * 100)}%\n"
                f"ML says dengue positive: {is_positive}\n\n"
                "Please verify this dengue prediction."
            ),
        },
    ]

    try:
        response = await get_llm_response(prompt, task="verify")
        verification = _parse_verification_response(response)
        verification["verified"] = True
        verification["verifier"] = "LLM"
        return verification
    except Exception as e:
        log.warning(f"LLM dengue verification failed: {e}")
        return _fallback_verification(ml_prediction)


def _parse_verification_response(response: str) -> dict:
    """Parse LLM verification response strictly, handling JSON extraction and type validation."""
    text = (response or "").strip()

    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0]
    elif "```" in text:
        text = text.split("```", 1)[1].split("```", 1)[0]

    try:
        parsed = json.loads(text.strip())
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            parsed = json.loads(match.group(0))
        else:
            raise ValueError("No JSON found in LLM verification response")

    if not isinstance(parsed, dict):
        raise ValueError("LLM verification response JSON must be an object")

    raw_hint = parsed.get("dengue_type_hint")
    dengue_hint = (
        _parse_enum(raw_hint, _DENGUE_HINT_VALUES, "uncertain")
        if raw_hint is not None
        else None
    )

    justification = parsed.get("justification")
    recommended_action = parsed.get("recommended_action")

    return {
        "agreement": _parse_enum(parsed.get("agreement"), _AGREEMENT_VALUES, "partially_agree"),
        "justification": str(justification).strip() if isinstance(justification, str) and justification.strip() else "Verification completed.",
        "confidence_assessment": _parse_enum(parsed.get("confidence_assessment"), _CONFIDENCE_VALUES, "appropriate"),
        "safety_flags": _parse_str_list(parsed.get("safety_flags")),
        "additional_diseases_to_consider": _parse_str_list(parsed.get("additional_diseases_to_consider")),
        "dengue_type_hint": dengue_hint,
        "recommended_action": str(recommended_action).strip() if isinstance(recommended_action, str) and recommended_action.strip() else "Consult a doctor.",
        "emergency_warning": _parse_strict_bool(parsed.get("emergency_warning"), default=False),
    }


def _fallback_verification(ml_prediction: dict) -> dict:
    """
    Fallback verification when LLM is unavailable.
    Returns a cautious response that recommends doctor consultation.
    """
    raw_conf = ml_prediction.get("confidence", ml_prediction.get("probability", 0.0))
    try:
        confidence = float(raw_conf)
    except (TypeError, ValueError):
        confidence = 0.0

    is_high_risk = _is_high_risk_ml_prediction(ml_prediction)

    return {
        "verified": False,
        "verifier": "fallback",
        "agreement": "partially_agree",
        "justification": (
            "AI verification is temporarily unavailable. "
            "The ML model prediction is shown but has not been cross-validated. "
            "Please consult a healthcare provider for confirmation."
        ),
        "confidence_assessment": "appropriate" if confidence < 0.5 else "too_high",
        "safety_flags": ["LLM verification unavailable — treat results with extra caution"],
        "additional_diseases_to_consider": [],
        "recommended_action": "Consult a doctor to confirm this assessment.",
        "emergency_warning": is_high_risk and confidence >= 0.7,
    }
