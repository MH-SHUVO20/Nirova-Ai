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
from typing import Dict, List, Optional

from app.ai.llm_router import get_llm_response

log = logging.getLogger(__name__)


async def verify_disease_prediction(
    *,
    symptoms: List[str],
    ml_prediction: dict,
) -> dict:
    """
    Verify a disease prediction from the ML model using an LLM.

    Args:
        symptoms: List of symptom strings the user reported
        ml_prediction: Raw output from predict_disease()

    Returns:
        Verification result with agreement level and justification
    """
    predicted_disease = ml_prediction.get("predicted_disease", "Unknown")
    confidence = ml_prediction.get("confidence", 0.0)
    top3 = ml_prediction.get("top3_predictions", [])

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
                "5. Respond ONLY with valid JSON, no other text\n\n"
                "Response format:\n"
                "{\n"
                '  "agreement": "agree" | "partially_agree" | "disagree",\n'
                '  "justification": "brief explanation in simple English (2-3 sentences)",\n'
                '  "confidence_assessment": "appropriate" | "too_high" | "too_low",\n'
                '  "safety_flags": ["list of any safety concerns"],\n'
                '  "additional_diseases_to_consider": ["other diseases to rule out"],\n'
                '  "recommended_action": "specific next step for the patient",\n'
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
        response = await get_llm_response(prompt)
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
) -> dict:
    """
    Verify a dengue prediction from the ML model using an LLM.

    Args:
        symptoms: List of symptom strings (for context)
        lab_values: Dict with NS1, IgG, IgM values
        ml_prediction: Raw output from predict_dengue()

    Returns:
        Verification result with agreement level and justification
    """
    result_label = ml_prediction.get("result", "Unknown")
    probability = ml_prediction.get("probability", 0.0)
    is_positive = ml_prediction.get("is_dengue_positive", False)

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
                "- IgG+ alone may be past infection\n\n"
                "Rules:\n"
                "1. Evaluate if lab values support the ML prediction\n"
                "2. Consider the symptoms alongside lab values\n"
                "3. Flag dangerous dengue warning signs\n"
                "4. Respond ONLY with valid JSON\n\n"
                "Response format:\n"
                "{\n"
                '  "agreement": "agree" | "partially_agree" | "disagree",\n'
                '  "justification": "brief explanation (2-3 sentences)",\n'
                '  "confidence_assessment": "appropriate" | "too_high" | "too_low",\n'
                '  "safety_flags": ["list of safety concerns"],\n'
                '  "dengue_type_hint": "primary" | "secondary" | "uncertain",\n'
                '  "recommended_action": "specific next step",\n'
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
        response = await get_llm_response(prompt)
        verification = _parse_verification_response(response)
        verification["verified"] = True
        verification["verifier"] = "LLM"
        return verification
    except Exception as e:
        log.warning(f"LLM dengue verification failed: {e}")
        return _fallback_verification(ml_prediction)


def _parse_verification_response(response: str) -> dict:
    """Parse LLM verification response, handling JSON extraction."""
    text = (response or "").strip()

    # Handle fenced JSON blocks
    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0]
    elif "```" in text:
        text = text.split("```", 1)[1].split("```", 1)[0]

    try:
        parsed = json.loads(text.strip())
    except json.JSONDecodeError:
        # Try to find JSON object in the text
        import re
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            parsed = json.loads(match.group(0))
        else:
            raise ValueError("No JSON found in LLM verification response")

    # Validate required fields with defaults
    return {
        "agreement": parsed.get("agreement", "partially_agree"),
        "justification": parsed.get("justification", "Verification completed."),
        "confidence_assessment": parsed.get("confidence_assessment", "appropriate"),
        "safety_flags": parsed.get("safety_flags", []),
        "additional_diseases_to_consider": parsed.get("additional_diseases_to_consider", []),
        "dengue_type_hint": parsed.get("dengue_type_hint"),
        "recommended_action": parsed.get("recommended_action", "Consult a doctor."),
        "emergency_warning": bool(parsed.get("emergency_warning", False)),
    }


def _fallback_verification(ml_prediction: dict) -> dict:
    """
    Fallback verification when LLM is unavailable.
    Returns a cautious response that recommends doctor consultation.
    """
    confidence = ml_prediction.get("confidence", ml_prediction.get("probability", 0.0))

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
        "emergency_warning": confidence >= 0.8,
    }
