"""
NirovaAI — Symptoms API
========================
Endpoints:
- POST /symptoms/log      → log daily symptoms + instant ML prediction
- POST /symptoms/predict  → predict disease (with optional dengue lab values)
- GET  /symptoms/history  → get your symptom history with pagination
- GET  /symptoms/latest   → get your most recent log
- GET  /symptoms/timeline → get aggregated trends and health timeline
"""

from fastapi import APIRouter, Depends, Request, Query, Path
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import List, Optional
from app.core.database import symptom_logs, alerts, users, symptom_analyses
from app.core.auth import get_current_user
from app.core.redis_client import cache_get, cache_set
from app.ai.ml.disease_model import predict_disease
from app.ai.ml.dengue_model import predict_dengue
from app.ai.llm_verifier import verify_disease_prediction, verify_dengue_prediction
from app.core.rate_limit import limiter
from app.tasks.health_timeline import get_user_health_timeline
from datetime import datetime, timezone
import asyncio
import hashlib
import json
import logging
import os

router = APIRouter(prefix="/symptoms", tags=["Symptoms"])
log = logging.getLogger(__name__)

SYMPTOM_ALIASES = {
    "diarrhea": "diarrhoea",
    "shortness_of_breath": "breathlessness",
    "rash": "skin_rash",
}

RED_FLAG_SYMPTOMS = {
    "chest_pain",
    "breathlessness",
    "coma",
    "altered_sensorium",
    "stomach_bleeding",
    "bloody_stool",
    "slurred_speech",
    "weakness_of_one_body_side",
    "stiff_neck",
}


def _safe_iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


def _apply_red_flag_override(prediction: dict, symptoms: List[str]) -> dict:
    """Prevent exclusions or low model confidence from hiding emergency symptoms."""
    matched_red_flags = sorted(s for s in (symptoms or []) if s in RED_FLAG_SYMPTOMS)
    if not matched_red_flags or not isinstance(prediction, dict):
        return prediction
    updated = {**prediction}
    updated["triage_color"] = "red"
    updated["red_flag_symptoms"] = matched_red_flags
    warning = (
        f"Emergency red-flag symptom(s) detected ({', '.join(matched_red_flags)}). "
        "Seek immediate emergency care — call 999 or Shastho Batayon 16263."
    )
    updated["red_flag_warning"] = warning
    existing_action = str(updated.get("recommended_action") or "").strip()
    if "999" not in existing_action:
        updated["recommended_action"] = warning
    return updated


def _normalize_symptoms(symptoms: List[str]) -> List[str]:
    normalized = []
    for symptom in symptoms:
        clean = symptom.strip().lower().replace(" ", "_")
        if not clean:
            continue
        normalized.append(SYMPTOM_ALIASES.get(clean, clean))
    # Preserve order while removing duplicates.
    return list(dict.fromkeys(normalized))


def _validate_and_filter_symptoms(symptoms: List[str]) -> List[str]:
    normalized = _normalize_symptoms(symptoms)
    if not normalized:
        raise ValueError("Please provide at least one symptom")

    if not VALID_SYMPTOMS:
        return normalized

    invalid = [s for s in normalized if s not in VALID_SYMPTOMS]
    valid = [s for s in normalized if s in VALID_SYMPTOMS]

    if not valid:
        raise ValueError(
            "Invalid symptoms. Please use recognized symptom names such as high_fever, headache, cough, nausea."
        )

    if invalid:
        log.info(f"Ignoring unsupported symptoms: {invalid}")

    return valid


def _normalize_disease_name(name: str) -> str:
    return str(name or "").strip().lower()


def _apply_disease_exclusions(prediction: dict, excluded_diseases: List[str]) -> dict:
    """Filter predicted diseases against user exclusions and pick next best non-excluded disease."""
    if not prediction or not excluded_diseases:
        return prediction

    excluded = {_normalize_disease_name(d) for d in excluded_diseases if d}
    if not excluded:
        return prediction

    top3 = prediction.get("top3_predictions") or []
    filtered_top = [
        item for item in top3
        if _normalize_disease_name(item.get("disease")) not in excluded
    ]

    current_disease = _normalize_disease_name(prediction.get("predicted_disease"))
    current_excluded = current_disease in excluded

    updated = {**prediction}
    updated["excluded_diseases_applied"] = sorted(excluded)
    updated["top3_predictions"] = filtered_top[:3]

    if not current_excluded:
        return updated

    if filtered_top:
        replacement = filtered_top[0]
        new_conf = float(replacement.get("probability", 0.0))
        updated["predicted_disease"] = replacement.get("disease", prediction.get("predicted_disease"))
        updated["confidence"] = round(new_conf, 3)
        if new_conf >= 0.7:
            updated["triage_color"] = "red"
            updated["recommended_action"] = "Please see a doctor today"
        elif new_conf >= 0.5:
            updated["triage_color"] = "yellow"
            updated["recommended_action"] = "Monitor your symptoms and see a doctor if they worsen"
        else:
            updated["triage_color"] = "green"
            updated["recommended_action"] = "Rest, stay hydrated, and monitor your symptoms"
        return updated

    updated["predicted_disease"] = "No non-excluded disease matched"
    updated["confidence"] = 0.0
    updated["triage_color"] = "green"
    updated["recommended_action"] = "Monitor symptoms and consult a doctor if needed"
    return updated


async def _get_excluded_diseases(user_id) -> List[str]:
    user = await users().find_one({"_id": user_id}, {"excluded_diseases": 1})
    raw = (user or {}).get("excluded_diseases") or []
    return [d for d in raw if isinstance(d, str) and d.strip()]


async def _store_symptom_analysis(
    *,
    user_id,
    symptoms: List[str],
    analysis_mode: str,
    disease_prediction: Optional[dict],
    dengue_prediction: Optional[dict],
    extra: Optional[dict] = None,
) -> tuple[bool, Optional[str]]:
    """Persist every symptom analysis result for longitudinal chat context."""
    try:
        payload = {
            "user_id": user_id,
            "analysis_mode": analysis_mode,
            "symptoms": symptoms or [],
            "disease_prediction": disease_prediction,
            "dengue_prediction": dengue_prediction,
            "created_at": datetime.now(timezone.utc),
        }
        if extra:
            payload["meta"] = extra
        inserted = await symptom_analyses().insert_one(payload)
        return True, str(inserted.inserted_id)
    except Exception as exc:
        log.warning(f"Could not save symptom analysis history: {exc}")
        return False, None


# Load valid symptoms
try:
    symptom_file = os.path.join(os.path.dirname(__file__), "..", "models", "symptom_columns.json")
    with open(symptom_file, "r") as f:
        VALID_SYMPTOMS = set(json.load(f))
except Exception as e:
    import logging
    logging.getLogger(__name__).warning(f"Failed to load symptom_columns.json: {e}")
    VALID_SYMPTOMS = set()

# ── Request Models ──

class SymptomLogRequest(BaseModel):
    symptoms: List[str]               # e.g. ["fever", "headache", "joint_pain"]
    severity: int = Field(5, ge=1, le=10) # 1-10 scale (1=mild, 10=severe)
    notes: str = ""                   # any additional notes from the patient
    district: Optional[str] = None   # patient's district for geographic tracking

    @field_validator('symptoms')
    def validate_symptoms(cls, v):
        return _validate_and_filter_symptoms(v)

class PredictRequest(BaseModel):
    symptoms: List[str]
    # Optional dengue lab values — triggers Model 2 if provided
    ns1_result: Optional[int] = None  # NS1 antigen test: 0=negative, 1=positive
    igg_result: Optional[int] = None  # IgG antibody: 0=negative, 1=positive
    igm_result: Optional[int] = None  # IgM antibody: 0=negative, 1=positive
    age: Optional[int] = None
    district: Optional[str] = None

    @field_validator('symptoms')
    def validate_symptoms(cls, v):
        return _validate_and_filter_symptoms(v)

    @field_validator("ns1_result", "igg_result", "igm_result")
    def validate_binary_values(cls, v):
        if v is None:
            return v
        if v not in (0, 1):
            raise ValueError("Lab values must be 0 or 1")
        return v


class DenguePredictRequest(BaseModel):
    symptoms: List[str] = []
    ns1_result: Optional[int] = None
    igg_result: Optional[int] = None
    igm_result: Optional[int] = None
    age: Optional[int] = None
    district: Optional[str] = None

    @field_validator('symptoms')
    def validate_symptoms(cls, v):
        if not v:
            return []
        return _validate_and_filter_symptoms(v)

    @field_validator("ns1_result", "igg_result", "igm_result")
    def validate_binary_values(cls, v):
        if v is None:
            return v
        if v not in (0, 1):
            raise ValueError("Lab values must be 0 or 1")
        return v

    @model_validator(mode="after")
    def require_any_lab_value(self):
        if self.ns1_result is None and self.igg_result is None and self.igm_result is None:
            raise ValueError("Provide at least one lab value (NS1, IgG, or IgM)")
        return self


# ── Endpoints ──

@router.post("/log")
@limiter.limit("10/minute")
async def log_symptoms(
    request: Request,
    data: SymptomLogRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Log today's symptoms and get an instant disease prediction.
    This is the core feature — called every day by active users.
    """
    user_id = current_user["_id"]

    # Run ML prediction immediately, then apply user's disease exclusions and red-flag guard.
    excluded_diseases = await _get_excluded_diseases(user_id)
    prediction = _apply_disease_exclusions(await predict_disease(data.symptoms), excluded_diseases)
    prediction = _apply_red_flag_override(prediction, data.symptoms)

    # Save to MongoDB
    log_entry = {
        "user_id": user_id,
        "symptoms": data.symptoms,
        "severity": data.severity,
        "notes": data.notes,
        "district": data.district or current_user.get("district", "Dhaka"),
        "risk_score": prediction.get("confidence", 0.0),
        "predicted_disease": prediction.get("predicted_disease"),
        "triage_color": prediction.get("triage_color", "green"),
        "ai_analysis": {
            "analysis_mode": "log",
            "disease_prediction": prediction,
            "saved_at": datetime.now(timezone.utc),
        },
        "date": datetime.now(timezone.utc)
    }

    result = await symptom_logs().insert_one(log_entry)
    log_id = str(result.inserted_id)

    # Create a health alert if risk is high or a red-flag symptom is present
    is_high_risk = prediction.get("confidence", 0) >= 0.7 or prediction.get("triage_color") == "red"
    if is_high_risk:
        await alerts().insert_one({
            "user_id": user_id,
            "disease": prediction.get("predicted_disease"),
            "probability": prediction.get("confidence"),
            "recommended_action": prediction.get("recommended_action"),
            "resolved": False,
            "created_at": datetime.now(timezone.utc)
        })
        log.info(f"High-risk alert created for user {user_id}: {prediction.get('predicted_disease')}")

    # Update user's total log count
    await users().update_one(
        {"_id": user_id},
        {"$inc": {"total_symptom_logs": 1}}
    )

    context_saved, context_record_id = await _store_symptom_analysis(
        user_id=user_id,
        symptoms=data.symptoms,
        analysis_mode="log",
        disease_prediction=prediction,
        dengue_prediction=None,
        extra={"severity": data.severity, "district": log_entry["district"]},
    )

    # LLM verification — cross-validate the ML prediction
    llm_verification = await verify_disease_prediction(
        symptoms=data.symptoms,
        ml_prediction=prediction,
    )

    return {
        "success": True,
        "log_id": log_id,
        "message": "Symptoms logged successfully",
        "prediction": prediction,
        "llm_verification": llm_verification,
        "high_risk_alert": is_high_risk,
        "context_saved": context_saved,
        "context_record_id": context_record_id,
    }


@router.post("/predict")
@limiter.limit("10/minute")
async def predict(
    request: Request,
    data: PredictRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Get a disease prediction without saving to history.
    If NS1/IgG/IgM values are provided, also runs the dengue-specific model.
    """
    # Resolve demographics (preserve explicit age=0 for infants).
    normalized_symptoms = sorted(_normalize_symptoms(data.symptoms))
    excluded_diseases = await _get_excluded_diseases(current_user["_id"])
    user_gender = current_user.get("gender")  # 0=female, 1=male
    resolved_gender = user_gender if user_gender is not None else 1
    current_age = current_user.get("age")
    resolved_age = data.age if data.age is not None else (current_age if current_age is not None else 25)

    # Cache key must include all model- and verification-affecting inputs.
    cache_payload = {
        "user_id": str(current_user["_id"]),
        "symptoms": normalized_symptoms,
        "ns1_result": data.ns1_result,
        "igg_result": data.igg_result,
        "igm_result": data.igm_result,
        "age": resolved_age,
        "gender": resolved_gender,
        "district": data.district,
        "excluded_diseases": sorted({_normalize_disease_name(d) for d in excluded_diseases if d}),
    }
    cache_key = f"predict:{hashlib.sha256(json.dumps(cache_payload, sort_keys=True).encode()).hexdigest()[:24]}"
    cached = await cache_get(cache_key)
    if cached:
        cached_payload = cached.get("prediction") if isinstance(cached, dict) and "prediction" in cached else cached
        cached_disease = _apply_disease_exclusions(cached_payload.get("disease_prediction") or {}, excluded_diseases)
        cached_disease = _apply_red_flag_override(cached_disease, normalized_symptoms)
        cached_prediction = {
            **cached_payload,
            "disease_prediction": cached_disease,
        }
        context_saved, context_record_id = await _store_symptom_analysis(
            user_id=current_user["_id"],
            symptoms=normalized_symptoms,
            analysis_mode="predict",
            disease_prediction=cached_prediction.get("disease_prediction"),
            dengue_prediction=cached_prediction.get("dengue_prediction"),
            extra={"age": resolved_age, "district": data.district, "has_lab_values": cached_prediction.get("has_lab_values"), "from_cache": True},
        )
        return {
            "prediction": cached_prediction,
            "llm_verification": cached.get("llm_verification") if isinstance(cached, dict) else None,
            "from_cache": True,
            "context_saved": context_saved,
            "context_record_id": context_record_id,
        }

    # Always run general disease classifier
    disease_result = _apply_disease_exclusions(await predict_disease(normalized_symptoms), excluded_diseases)
    disease_result = _apply_red_flag_override(disease_result, normalized_symptoms)

    # Run dengue-specific model if lab values were provided
    dengue_result = None
    has_lab_values = any([
        data.ns1_result is not None,
        data.igg_result is not None,
        data.igm_result is not None
    ])

    if has_lab_values:
        dengue_inputs = {
            "NS1": data.ns1_result or 0,
            "IgG": data.igg_result or 0,
            "IgM": data.igm_result or 0,
            "Age": resolved_age,
            "Gender": resolved_gender,
            "Area": 0,
            "AreaType": 0,
            "HouseType": 0,
            "District": 0
        }
        dengue_result = predict_dengue(dengue_inputs)

    response = {
        "disease_prediction": disease_result,
        "dengue_prediction": dengue_result,
        "has_lab_values": has_lab_values,
        "symptoms_analyzed": normalized_symptoms
    }

    context_saved, context_record_id = await _store_symptom_analysis(
        user_id=current_user["_id"],
        symptoms=normalized_symptoms,
        analysis_mode="predict",
        disease_prediction=disease_result,
        dengue_prediction=dengue_result,
        extra={"age": resolved_age, "district": data.district, "has_lab_values": has_lab_values},
    )

    # LLM verification — cross-validate the ML predictions in parallel
    disease_coro = verify_disease_prediction(
        symptoms=normalized_symptoms,
        ml_prediction=disease_result,
    )
    if dengue_result:
        dengue_coro = verify_dengue_prediction(
            symptoms=normalized_symptoms,
            lab_values={"NS1": data.ns1_result, "IgG": data.igg_result, "IgM": data.igm_result},
            ml_prediction=dengue_result,
        )
        disease_verification, dengue_verification = await asyncio.gather(disease_coro, dengue_coro)
    else:
        disease_verification = await disease_coro
        dengue_verification = None

    llm_verification_bundle = {
        "disease": disease_verification,
        "dengue": dengue_verification,
    }
    # Cache prediction + verification together so cached hits stay complete
    await cache_set(
        cache_key,
        {"prediction": response, "llm_verification": llm_verification_bundle},
        ttl_seconds=3600,
    )

    return {
        "prediction": response,
        "llm_verification": llm_verification_bundle,
        "from_cache": False,
        "context_saved": context_saved,
        "context_record_id": context_record_id,
    }


@router.get("/excluded-diseases")
async def get_excluded_diseases(current_user: dict = Depends(get_current_user)):
    excluded_diseases = await _get_excluded_diseases(current_user["_id"])
    return {
        "excluded_diseases": sorted(set(excluded_diseases), key=lambda x: x.lower())
    }


class ExcludedDiseaseRequest(BaseModel):
    disease: str = Field(..., min_length=1, max_length=120)

    @field_validator("disease")
    def validate_disease(cls, v):
        value = str(v or "").strip()
        if not value:
            raise ValueError("Disease name cannot be empty")
        return value


@router.post("/excluded-diseases")
async def add_excluded_disease(
    data: ExcludedDiseaseRequest,
    current_user: dict = Depends(get_current_user)
):
    disease = data.disease.strip()
    await users().update_one(
        {"_id": current_user["_id"]},
        {"$addToSet": {"excluded_diseases": disease}}
    )
    excluded_diseases = await _get_excluded_diseases(current_user["_id"])
    return {
        "success": True,
        "excluded_diseases": sorted(set(excluded_diseases), key=lambda x: x.lower())
    }


@router.delete("/excluded-diseases/{disease}")
async def remove_excluded_disease(
    disease: str = Path(..., min_length=1),
    current_user: dict = Depends(get_current_user)
):
    await users().update_one(
        {"_id": current_user["_id"]},
        {"$pull": {"excluded_diseases": disease}}
    )
    excluded_diseases = await _get_excluded_diseases(current_user["_id"])
    return {
        "success": True,
        "excluded_diseases": sorted(set(excluded_diseases), key=lambda x: x.lower())
    }


@router.post("/predict-dengue")
@limiter.limit("10/minute")
async def predict_dengue_only(
    request: Request,
    data: DenguePredictRequest,
    current_user: dict = Depends(get_current_user)
):
    """Dedicated dengue prediction endpoint for dengue feature page."""
    sorted_symptoms = sorted(data.symptoms)
    current_age = current_user.get("age")
    resolved_age = data.age if data.age is not None else (current_age if current_age is not None else 25)
    resolved_gender = current_user.get("gender") if current_user.get("gender") is not None else 1
    cache_payload = {
        "user_id": str(current_user["_id"]),
        "symptoms": sorted_symptoms,
        "ns1_result": data.ns1_result,
        "igg_result": data.igg_result,
        "igm_result": data.igm_result,
        "age": resolved_age,
        "gender": resolved_gender,
        "district": data.district,
    }
    cache_key = f"predict_dengue:{hashlib.sha256(json.dumps(cache_payload, sort_keys=True).encode()).hexdigest()[:24]}"
    cached = await cache_get(cache_key)
    if cached:
        cached_payload = cached.get("prediction") if isinstance(cached, dict) and "prediction" in cached else cached
        context_saved, context_record_id = await _store_symptom_analysis(
            user_id=current_user["_id"],
            symptoms=sorted_symptoms,
            analysis_mode="dengue_only",
            disease_prediction=None,
            dengue_prediction=cached_payload.get("dengue_prediction"),
            extra={
                "lab_inputs_used": cached_payload.get("lab_inputs_used"),
                "age": resolved_age,
                "district": data.district,
                "from_cache": True,
            },
        )
        return {
            "prediction": cached_payload,
            "llm_verification": cached.get("llm_verification") if isinstance(cached, dict) else None,
            "from_cache": True,
            "context_saved": context_saved,
            "context_record_id": context_record_id,
        }

    dengue_inputs = {
        "NS1": data.ns1_result or 0,
        "IgG": data.igg_result or 0,
        "IgM": data.igm_result or 0,
        "Age": resolved_age,
        "Gender": resolved_gender,
        "Area": 0,
        "AreaType": 0,
        "HouseType": 0,
        "District": 0
    }
    dengue_result = predict_dengue(dengue_inputs)
    response = {
        "dengue_prediction": dengue_result,
        "symptoms_considered": data.symptoms,
        "lab_inputs_used": {
            "ns1_result": data.ns1_result,
            "igg_result": data.igg_result,
            "igm_result": data.igm_result,
        },
    }

    context_saved, context_record_id = await _store_symptom_analysis(
        user_id=current_user["_id"],
        symptoms=data.symptoms,
        analysis_mode="dengue_only",
        disease_prediction=None,
        dengue_prediction=dengue_result,
        extra={"lab_inputs_used": response["lab_inputs_used"], "age": resolved_age, "district": data.district},
    )
    # LLM verification — cross-validate the dengue prediction
    dengue_verification = await verify_dengue_prediction(
        symptoms=data.symptoms,
        lab_values={"NS1": data.ns1_result, "IgG": data.igg_result, "IgM": data.igm_result},
        ml_prediction=dengue_result,
    )

    await cache_set(
        cache_key,
        {"prediction": response, "llm_verification": dengue_verification},
        ttl_seconds=3600,
    )
    return {
        "prediction": response,
        "llm_verification": dengue_verification,
        "from_cache": False,
        "context_saved": context_saved,
        "context_record_id": context_record_id,
    }


@router.get("/history")
async def get_history(
    skip: int = Query(default=0, ge=0, description="Number of records to skip"),
    limit: int = Query(default=20, ge=1, le=100, description="Number of records per page (max 100)"),
    current_user: dict = Depends(get_current_user)
):
    """
    Get your symptom history with pagination (most recent first).
    
    Query Parameters:
    - skip: Number of records to skip (default 0)
    - limit: Records per page (default 20, max 100)
    """
    try:
        # Get total count for pagination metadata
        total_count = await symptom_logs().count_documents({"user_id": current_user["_id"]})
        
        # Fetch paginated records
        cursor = symptom_logs().find(
            {"user_id": current_user["_id"]}
        ).sort("date", -1).skip(skip).limit(limit)

        history = []
        async for entry in cursor:
            history.append({
                "id": str(entry["_id"]),
                "symptoms": entry.get("symptoms", []),
                "severity": entry.get("severity", 0),
                "risk_score": entry.get("risk_score", 0.0),
                "predicted_disease": entry.get("predicted_disease"),
                "triage_color": entry.get("triage_color", "green"),
                "notes": entry.get("notes", ""),
                "date": _safe_iso(entry.get("created_at") or entry.get("date"))
            })

        return {
            "total": total_count,
            "returned": len(history),
            "skip": skip,
            "limit": limit,
            "hasMore": skip + len(history) < total_count,
            "history": history
        }
    except Exception as e:
        log.error(f"Error fetching symptom history: {e}")
        return {
            "error": True,
            "message": "Unable to fetch history. Please try again.",
            "history": []
        }


@router.get("/latest")
async def get_latest(current_user: dict = Depends(get_current_user)):
    """Get your most recent symptom log"""
    latest = await symptom_logs().find_one(
        {"user_id": current_user["_id"]},
        sort=[("date", -1)]
    )

    if not latest:
        return {"message": "No symptoms logged yet. Start tracking your health!"}

    return {
        "id": str(latest["_id"]),
        "symptoms": latest.get("symptoms", []),
        "severity": latest.get("severity", 0),
        "risk_score": latest.get("risk_score", 0.0),
        "predicted_disease": latest.get("predicted_disease"),
        "triage_color": latest.get("triage_color", "green"),
        "date": _safe_iso(latest.get("date") or latest.get("created_at"))
    }


@router.get("/timeline")
@limiter.limit("20/minute")
async def get_timeline(
    request: Request,
    period: str = Query(default="30d", regex="^(7d|30d|90d)$"),
    current_user: dict = Depends(get_current_user)
):
    """
    Get your health timeline with aggregated trends and statistics.
    
    Query Parameters:
    - period: "7d" (last week), "30d" (last month, default), or "90d" (last quarter)
    
    Returns: Symptom trends, frequency analysis, severity changes, and health insights.
    """
    try:
        timeline = await get_user_health_timeline(current_user["_id"], period=period)
        return timeline
    except Exception as e:
        log.error(f"Error retrieving timeline for user {current_user['_id']}: {e}")
        return {
            "error": True,
            "message": "Unable to retrieve health timeline",
            "period": period
        }
