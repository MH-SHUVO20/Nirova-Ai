# Disease prediction model using XGBoost

import json
import logging
import os
from typing import Dict, List, Optional

import numpy as np

from app.ai.llm_router import get_llm_response

log = logging.getLogger(__name__)

_model = None
_class_names: Optional[List[str]] = None
_symptom_columns: Optional[List[str]] = None
_symptom_index: Optional[Dict[str, int]] = None  # O(1) lookup map
_is_loaded = False

# Shared list of valid Gemini model names (used across the codebase)
GEMINI_MODEL_CANDIDATES = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]


def load_disease_model():
    """Load disease classifier from disk"""
    global _model, _class_names, _symptom_columns, _symptom_index, _is_loaded

    here = os.path.dirname(__file__)
    candidate_dirs = [
        os.path.abspath(os.path.join(here, "../../models")),   # backend/app/models (current layout)
        os.path.abspath(os.path.join(here, "../../../models")),  # backend/models (legacy layout)
    ]

    models_dir = None
    for path in candidate_dirs:
        classes_path = os.path.join(path, "class_names.json")
        columns_path = os.path.join(path, "symptom_columns.json")
        if os.path.exists(classes_path) and os.path.exists(columns_path):
            models_dir = path
            break

    if not models_dir:
        raise FileNotFoundError(
            "Missing class_names.json or symptom_columns.json in expected model directories: "
            + ", ".join(candidate_dirs)
        )

    pkl_path     = os.path.join(models_dir, "disease_classifier.pkl")
    classes_path = os.path.join(models_dir, "class_names.json")
    columns_path = os.path.join(models_dir, "symptom_columns.json")

    with open(classes_path) as f:
        _class_names = json.load(f)

    with open(columns_path) as f:
        _symptom_columns = json.load(f)

    # Build O(1) lookup index: symptom_name -> column_index
    _symptom_index = {col: idx for idx, col in enumerate(_symptom_columns)}

    if not os.path.exists(pkl_path):
        raise FileNotFoundError(f"disease_classifier.pkl not found in {models_dir}")

    import joblib
    _model = joblib.load(pkl_path)
    _is_loaded = True
    log.info(f"Disease model loaded: {len(_class_names)} diseases, {len(_symptom_columns)} symptoms")


async def predict_disease(symptoms: List[str]) -> dict:
    """Predict disease from list of symptoms (async to support LLM fallback)."""
    if _is_loaded and _model:
        try:
            return _run_model(symptoms)
        except Exception as e:
            log.warning(f"Model prediction failed: {e}, using LLM fallback")

    # Use LLM for fallback/emergency suggestions (async-safe)
    return await _llm_fallback(symptoms)


def predict_disease_raw(symptoms: List[str]) -> Optional[dict]:
    """
    Run the ML model only (no LLM fallback). Returns None if model unavailable.
    Used by the LLM verification layer to get raw ML output.
    """
    if _is_loaded and _model:
        try:
            return _run_model(symptoms)
        except Exception as e:
            log.warning(f"Raw model prediction failed: {e}")
    return None


def _apply_acuity_floor(disease: str, triage: str, action: str) -> tuple[str, str]:
    """Ensure high-risk conditions never downgrade to green and mild ones avoid panic-red."""
    low = (disease or "").strip().lower()
    red_floor = {
        "heart attack",
        "paralysis (brain hemorrhage)",
    }
    yellow_floor = {
        "pneumonia",
        "hypoglycemia",
        "tuberculosis",
        "dengue",
        "jaundice",
        "hepatitis e",
    }
    low_acuity_cap = {
        "common cold",
        "acne",
        "fungal infection",
    }

    if low in red_floor:
        return (
            "red",
            "Urgent warning: seek emergency medical care immediately. Call 999 or Shastho Batayon 16263.",
        )
    if low in yellow_floor and triage == "green":
        return (
            "yellow",
            "Potentially serious condition — please consult a doctor promptly. Call 999 or 16263 if symptoms worsen or become severe.",
        )
    if low in low_acuity_cap and triage == "red":
        return (
            "yellow",
            "Usually mild, but consult a doctor if symptoms persist, worsen, or feel severe.",
        )
    return triage, action


async def _llm_fallback(symptoms: List[str]) -> dict:
    """LLM-based disease prediction when the ML model is unavailable."""
    prompt = [
        {
            "role": "system",
            "content": (
                "You are a medical triage informational assistant for Bangladesh. "
                "Do NOT prescribe medications or suggest specific drugs. "
                "Given a list of symptoms, provide the most likely disease, triage color "
                "(red/yellow/green), confidence (0-1), and a safe recommended action "
                "(for emergencies advise calling 999 or Shastho Batayon 16263). "
                "Respond in JSON with keys: predicted_disease, confidence, triage_color, "
                "recommended_action, disclaimer."
            ),
        },
        {"role": "user", "content": f"Symptoms: {', '.join(symptoms)}"},
    ]
    default_disclaimer = (
        "এই সেবা কেবল তথ্যগত সহায়তা দেয়; এটি নিবন্ধিত চিকিৎসকের পরামর্শ, রোগ নির্ণয় বা চিকিৎসার বিকল্প নয়। "
        "This does not replace professional medical consultation, diagnosis, or treatment"
    )
    try:
        llm_result = await get_llm_response(prompt, task="verify")
        cleaned = (llm_result or "").strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json", 1)[1].split("```", 1)[0].strip()
        elif "```" in cleaned:
            cleaned = cleaned.split("```", 1)[1].split("```", 1)[0].strip()
        if not cleaned.startswith("{"):
            import re
            match = re.search(r"\{[\s\S]*\}", cleaned)
            if match:
                cleaned = match.group(0)
        data = json.loads(cleaned)
        if not isinstance(data, dict):
            raise ValueError("LLM fallback response is not a JSON object")

        predicted_disease = str(data.get("predicted_disease") or "Unable to predict").strip()[:120]
        try:
            confidence = float(data.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))

        raw_triage = str(data.get("triage_color") or "").strip().lower()
        triage_color = raw_triage if raw_triage in {"red", "yellow", "green"} else "yellow"
        recommended_action = str(
            data.get("recommended_action")
            or "Please consult a licensed doctor for proper evaluation."
        ).strip()[:500]
        triage_color, recommended_action = _apply_acuity_floor(
            predicted_disease, triage_color, recommended_action
        )

        return {
            "predicted_disease": predicted_disease,
            "confidence": round(confidence, 3),
            "triage_color": triage_color,
            "recommended_action": recommended_action,
            "disclaimer": str(data.get("disclaimer") or default_disclaimer).strip()[:500],
        }
    except Exception as e:
        log.error(f"LLM fallback failed: {e}")
        return {
            "predicted_disease": "Unable to predict",
            "confidence": 0.0,
            "triage_color": "red",
            "recommended_action": "Please consult a licensed doctor for proper evaluation. For emergencies call 999 or 16263.",
            "disclaimer": default_disclaimer,
        }


def _run_model(symptoms: List[str]) -> dict:
    """Run the ML model to predict disease"""
    features = np.zeros(len(_symptom_columns), dtype=np.float32)
    matched_symptoms = []

    for symptom in symptoms:
        clean = symptom.lower().strip().replace(" ", "_")

        # O(1) exact match using the index dict
        if clean in _symptom_index:
            features[_symptom_index[clean]] = 1.0
            matched_symptoms.append(clean)
        else:
            # Try suffix/prefix matching for close variations only
            # e.g. "high_fever" matches "high_fever" but "pain" does NOT match "abdominal_pain"
            # Only match if the symptom is a substantial part of the column name
            best_match = None
            for col in _symptom_columns:
                # Only match if one is a suffix/prefix of the other with underscore boundary
                if col.endswith(f"_{clean}") or clean.endswith(f"_{col}"):
                    best_match = col
                    break
            if best_match and best_match not in matched_symptoms:
                features[_symptom_index[best_match]] = 1.0
                matched_symptoms.append(best_match)
                log.info(f"Fuzzy symptom match: '{clean}' → '{best_match}'")

    if not matched_symptoms:
        return {
            "predicted_disease": "Insufficient recognized symptoms",
            "confidence": 0.0,
            "triage_color": "green",
            "recommended_action": "Please select or describe specific symptoms (e.g., high fever, headache, cough, nausea) or consult a doctor.",
            "top3_predictions": [],
            "symptoms_recognized": [],
            "model": "XGBoost model" if _is_loaded else "Rule-based fallback",
            "disclaimer": "এই সেবা কেবল তথ্যগত সহায়তা দেয়; এটি নিবন্ধিত চিকিৎসকের পরামর্শ, রোগ নির্ণয় বা চিকিৎসার বিকল্প নয়। "
                          "This does not replace professional medical consultation, diagnosis, or treatment",
        }

    probabilities = _model.predict_proba([features])[0]
    predicted_idx = int(np.argmax(probabilities))
    confidence = float(probabilities[predicted_idx])
    top3_indices = np.argsort(probabilities)[::-1][:3]
    top3 = [
        {"disease": _class_names[i], "probability": round(float(probabilities[i]), 3)}
        for i in top3_indices
        if i < len(_class_names)
    ]

    disease_name = _class_names[predicted_idx] if predicted_idx < len(_class_names) else "Unknown"
    return _format_result(disease_name, confidence, top3, matched_symptoms)

def _format_result(disease: str, confidence: float, top3: list, matched: list) -> dict:
    """Format prediction into standard response"""
    if confidence >= 0.7:
        triage = "red"
        action = "Please see a doctor today"
    elif confidence >= 0.5:
        triage = "yellow"
        action = "Monitor your symptoms and see a doctor if they worsen"
    else:
        triage = "green"
        action = "Rest, stay hydrated, and monitor your symptoms"

    triage, action = _apply_acuity_floor(disease, triage, action)

    return {
        "predicted_disease": disease,
        "confidence": round(confidence, 3),
        "triage_color": triage,
        "recommended_action": action,
        "top3_predictions": top3,
        "symptoms_recognized": matched,
        "model": "XGBoost model" if _is_loaded else "Rule-based fallback",
        "disclaimer": "এই সেবা কেবল তথ্যগত সহায়তা দেয়; এটি নিবন্ধিত চিকিৎসকের পরামর্শ, রোগ নির্ণয় বা চিকিৎসার বিকল্প নয়। "
                  "This does not replace professional medical consultation, diagnosis, or treatment"
    }

