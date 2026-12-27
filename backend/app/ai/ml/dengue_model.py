"""
NirovaAI — Dengue Classifier (Model 2)
========================================
Trained on real Bangladesh hospital data (kawsarahmad dataset):
- 1000 real Dhaka patients
- Binary: Dengue Positive or Negative
doctors use to diagnose dengue in clinical practice.

Features needed:
- NS1: NS1 antigen test result (0 or 1)
- IgG: IgG antibody test result (0 or 1)
- IgM: IgM antibody test result (0 or 1)
- Age: patient age (number)
- Gender: 0=female, 1=male
- Area, AreaType, HouseType, District: location info (0-indexed)

NOTE: Symptoms are NOT model features — they are collected for context,
LLM verification, and patient history only. The dengue classifier uses
lab values and demographics exclusively.

Files needed in backend/app/models/:
- dengue_classifier.pkl
- dengue_feature_columns.json
"""

import numpy as np
import json
import os
import logging
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

_model = None
_feature_columns = None
_is_loaded = False


def _resolve_models_dir(required_files: list[str]) -> str:
    here = Path(__file__).resolve()

    candidates = [
        here.parents[2] / "models",
        here.parents[3] / "models",
        Path("/app/models"),
        Path.cwd() / "models",
    ]

    for cand in candidates:
        try:
            if cand.exists() and all((cand / f).exists() for f in required_files):
                return str(cand)
        except Exception:
            continue

    return str(candidates[0])


def load_dengue_model():
    """Load the dengue classifier from disk"""
    global _model, _feature_columns, _is_loaded

    models_dir = _resolve_models_dir([
        "dengue_classifier.pkl",
        "dengue_feature_columns.json",
    ])

    pkl_path  = os.path.join(models_dir, "dengue_classifier.pkl")
    cols_path = os.path.join(models_dir, "dengue_feature_columns.json")

    if not os.path.exists(pkl_path):
        raise FileNotFoundError(f"dengue_classifier.pkl not found in {models_dir}")

    import joblib
    _model = joblib.load(pkl_path)

    with open(cols_path) as f:
        _feature_columns = json.load(f)

    _is_loaded = True
    log.info(f"Dengue model loaded: features={_feature_columns}")


def predict_dengue(feature_values: dict) -> dict:
    """
    Predict dengue from lab test results and demographics.

    Args:
        feature_values: dict with keys matching dengue_feature_columns.json
                       e.g. {"NS1": 1, "IgG": 0, "IgM": 0, "Age": 25, "Gender": 1, ...}

    Returns:
        Prediction result with probability and recommended action
    """
    if _is_loaded and _model:
        try:
            return _run_model(feature_values)
        except Exception as e:
            log.warning(f"Dengue model failed: {e}, using rule-based fallback")

    return _rule_based(feature_values)


def predict_dengue_raw(feature_values: dict) -> Optional[dict]:
    """
    Run the ML model only (no fallback). Returns None if model unavailable.
    Used by the LLM verification layer to get raw ML output.
    """
    if _is_loaded and _model:
        try:
            return _run_model(feature_values)
        except Exception as e:
            log.warning(f"Raw dengue model prediction failed: {e}")
    return None


def _to_float_feature(col: str, val) -> float:
    if val is None:
        return 0.0
    if col == "Gender" and isinstance(val, str):
        low = val.strip().lower()
        if low in {"f", "female", "woman", "0"}:
            return 0.0
        if low in {"m", "male", "man", "1"}:
            return 1.0
        return 1.0
    return float(val)


DENGUE_CLINICAL_NOTE = (
    "NS1 (days 1-5) and IgM (day 5+) indicate acute dengue; IgG alone may indicate past exposure "
    "or a possible secondary dengue infection (higher risk of severe dengue). "
    "Always confirm with CBC/platelets and a doctor. "
    "Hydrate with ORS and oral fluids. Strictly AVOID NSAIDs and aspirin "
    "(ibuprofen, diclofenac, naproxen, ketorolac, mefenamic acid, aspirin) due to bleeding risk. "
    "Seek emergency care immediately (call 999 or Shastho Batayon 16263) for WHO/DGHS warning signs: "
    "severe abdominal pain, persistent vomiting, mucosal/gum/nose bleeding, lethargy or restlessness, "
    "cold extremities, or reduced urine output."
)


def _run_model(feature_values: dict) -> dict:
    """Run the XGBoost dengue classifier"""
    # Build feature vector in correct order
    features = np.zeros(len(_feature_columns), dtype=np.float32)
    for i, col in enumerate(_feature_columns):
        if col in feature_values:
            features[i] = _to_float_feature(col, feature_values[col])

    probabilities = _model.predict_proba([features])[0]
    prediction = int(_model.predict([features])[0])
    dengue_probability = float(probabilities[1])  # probability of being positive

    return _format_result(prediction, dengue_probability, feature_values)



def _rule_based(feature_values: dict) -> dict:
    """Fallback without external APIs."""
    ns1 = int(bool(feature_values.get("NS1", 0)))
    igm = int(bool(feature_values.get("IgM", 0)))
    igg = int(bool(feature_values.get("IgG", 0)))

    is_positive = bool(ns1 or igm)
    igg_only = bool(igg and not ns1 and not igm)
    probability = 0.85 if ns1 else (0.7 if igm else (0.45 if igg_only else 0.15))

    if is_positive and probability >= 0.8:
        urgency = "urgent"
        action = "High suspicion of acute dengue. See a doctor today and get CBC/platelets follow-up."
    elif is_positive:
        urgency = "high"
        action = "Possible acute dengue from positive test results. See a doctor promptly for CBC/platelets monitoring."
    elif igg_only:
        urgency = "high"
        action = (
            "IgG-only positive: may indicate past exposure or a possible secondary dengue infection "
            "(which carries higher risk of severe dengue). Please consult a doctor promptly for CBC/platelets "
            "evaluation and monitor for warning signs."
        )
    else:
        urgency = "low"
        action = "Low dengue likelihood from provided values; monitor symptoms and seek care if worsening."

    return {
        "result": "Dengue Positive" if is_positive else ("Possible Secondary/Past Dengue (IgG Only)" if igg_only else "Dengue Negative"),
        "is_dengue_positive": is_positive,
        "probability": round(float(probability), 3),
        "probability_percent": f"{round(float(probability) * 100, 1)}%",
        "urgency": urgency,
        "recommended_action": action,
        "clinical_note": f"Rule-based fallback (model unavailable). {DENGUE_CLINICAL_NOTE}",
        "model": "Rule-based fallback",
        "disclaimer": "This does not replace professional medical consultation, diagnosis, or treatment",
    }


def _format_result(prediction: int, probability: float, feature_values: Optional[dict] = None) -> dict:
    """Format dengue prediction into consistent response"""
    is_positive = prediction == 1
    fv = feature_values or {}
    ns1 = int(bool(fv.get("NS1", 0)))
    igm = int(bool(fv.get("IgM", 0)))
    igg = int(bool(fv.get("IgG", 0)))
    has_acute_positive = bool(ns1 or igm)
    igg_only = bool(igg and not ns1 and not igm)

    if is_positive and probability >= 0.8:
        action = "High probability of dengue. See a doctor TODAY and request CBC/platelet blood tests."
        urgency = "urgent"
    elif is_positive:
        if has_acute_positive:
            action = "Possible acute dengue based on positive NS1/IgM. See a doctor promptly and monitor CBC/platelets."
        else:
            action = "Possible dengue. Please visit a doctor and consider NS1/IgM testing plus CBC/platelets."
        urgency = "high"
    elif igg_only:
        action = (
            "IgG-only positive: may indicate past exposure or a possible secondary dengue infection "
            "(higher severe dengue risk). Consult a doctor promptly for CBC/platelets monitoring."
        )
        urgency = "high"
    else:
        action = "Low dengue probability. Continue monitoring symptoms and seek care if worsening."
        urgency = "low"

    return {
        "result": "Dengue Positive" if is_positive else ("Possible Secondary/Past Dengue (IgG Only)" if igg_only else "Dengue Negative"),
        "is_dengue_positive": is_positive,
        "probability": round(probability, 3),
        "probability_percent": f"{round(probability * 100, 1)}%",
        "urgency": urgency,
        "recommended_action": action,
        "clinical_note": DENGUE_CLINICAL_NOTE,
        "model": "XGBoost model" if _is_loaded else "Rule-based fallback",
        "disclaimer": "এই সেবা কেবল তথ্যগত সহায়তা দেয়; এটি নিবন্ধিত চিকিৎসকের পরামর্শ, রোগ নির্ণয় বা চিকিৎসার বিকল্প নয়। "
                  "This does not replace professional medical consultation, diagnosis, or treatment"
    }
