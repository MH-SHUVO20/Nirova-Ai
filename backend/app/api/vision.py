"""Vision API - image analysis endpoints

This module handles AI analysis of medical images:
- Skin conditions (dermatology analysis)
- Lab reports (test result interpretation)
- Prescriptions (medicine extraction and safety)

All endpoints use Gemini Vision for multimodal analysis with
medical safety considerations and clean degraded responses.
"""

import asyncio
import base64
from datetime import datetime, timezone
import json
import logging
import re
from typing import Optional

import fitz
import google.generativeai as genai
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.ai.vision.skin_model import analyze_skin_image
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import vision_analyses

router = APIRouter(prefix="/vision", tags=["Vision - AI Image Analysis"])
log = logging.getLogger(__name__)

MAX_FILE_SIZE = 10 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 1024 * 1024
MAX_FILENAME_LENGTH = 255
MAX_PDF_RENDER_PX = 2400

_ALLOWED_IMAGE_TYPES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp"})
_ALLOWED_DOC_TYPES = _ALLOWED_IMAGE_TYPES | {"application/pdf"}

_OCR_UNAVAILABLE_ERROR = "OCR service temporarily unavailable. Please retry or consult a doctor."
_OCR_UNAVAILABLE_NOTE_BN = (
    "OCR সেবাটি সাময়িকভাবে অনুপলব্ধ। অনুগ্রহ করে পরে আবার চেষ্টা করুন অথবা মূল কাগজটি নিবন্ধিত চিকিৎসক বা ফার্মাসিস্টকে দেখান।"
)

_SAFETY_NOTICE_SKIN = (
    "AI-supported analysis only; not a medical diagnosis. Consult a registered dermatologist. "
    "For spreading rash with fever, blisters, or swelling, call 999 or 16263. | "
    "এটি কেবল এআই-ভিত্তিক প্রাথমিক সহায়তা, রোগ নির্ণয় নয়। সঠিক চিকিৎসার জন্য চিকিৎসকের পরামর্শ নিন; "
    "জ্বরসহ দ্রুত ছড়ানো র‍্যাশ, ফোসকা বা মুখ ফুলে গেলে ৯৯৯ বা ১৬২৬৩ নম্বরে কল করুন।"
)
_SAFETY_NOTICE_LAB = (
    "AI-assisted interpretation only. Always review original lab reports with your doctor. "
    "For critical or urgent symptoms, call 999 or 16263. | "
    "এটি কেবল এআই-ভিত্তিক ব্যাখ্যা। সর্বদা মূল ল্যাব রিপোর্ট নিবন্ধিত চিকিৎসককে দেখিয়ে নিশ্চিত হন। "
    "জরুরি লক্ষণে অবিলম্বে ৯৯৯ বা ১৬২৬৩ নম্বরে কল করুন।"
)
_SAFETY_NOTICE_PRESCRIPTION = (
    "IMPORTANT: Handwriting and decimal doses (e.g., 0.5 mg vs 5 mg) can be misread by AI. "
    "Always verify medicine names and exact dosages with your pharmacist or doctor before taking. "
    "For suspected overdose or severe reaction, call 999 or 16263. | "
    "সতর্কতা: হাতের লেখা ও দশমিক মাত্রা (যেমন ০.৫ মিগ্রা বনাম ৫ মিগ্রা) এআই ভুল পড়তে পারে। "
    "ওষুধ খাওয়ার আগে অবশ্যই ফার্মাসিস্ট বা চিকিৎসকের সাথে নাম ও মাত্রা যাচাই করুন। "
    "অতিরিক্ত মাত্রা বা মারাত্মক পার্শ্বপ্রতিক্রিয়ায় ৯৯৯ বা ১৬২৬৩ নম্বরে কল করুন।"
)


def _detect_allowed_mime(file_bytes: bytes, *, allow_pdf: bool = False) -> Optional[str]:
    """Validate uploaded bytes via magic headers (blocks SVG and spoofed MIME types)."""
    if not file_bytes or len(file_bytes) < 12:
        return None
    if allow_pdf and file_bytes.startswith(b"%PDF-"):
        return "application/pdf"
    if file_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


async def _read_upload_capped(file: UploadFile, max_size: int = MAX_FILE_SIZE) -> bytes:
    """Read an upload in chunks and fail fast with HTTP 413 if it exceeds max_size."""
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining = (max_size + 1) - total
        if remaining <= 0:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="File is too large. Maximum size is 10MB.",
            )
        chunk = await file.read(min(UPLOAD_CHUNK_SIZE, remaining))
        if not chunk:
            break
        total += len(chunk)
        if total > max_size:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="File is too large. Maximum size is 10MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _store_analysis(
    *,
    current_user: dict,
    analysis_type: str,
    filename: str,
    content_type: str,
    file_size: int,
    analysis: dict,
    source_type: str,
) -> tuple[bool, Optional[str]]:
    """
    Persist analysis output for user history and downstream chat context.
    Logs errors but doesn't fail the primary response.
    """
    try:
        safe_filename = (filename or "upload")[:MAX_FILENAME_LENGTH]
        result = await vision_analyses().insert_one(
            {
                "user_id": current_user["_id"],
                "analysis_type": analysis_type,
                "filename": safe_filename,
                "content_type": content_type,
                "source_type": source_type,
                "file_size": file_size,
                "analysis": analysis,
                "created_at": datetime.now(timezone.utc),
            }
        )
        log.info(f"Saved {analysis_type} analysis for user {current_user['_id']}: {result.inserted_id}")
        return True, str(result.inserted_id)
    except Exception as exc:
        log.warning(f"Could not save {analysis_type} analysis: {exc}", exc_info=True)
        return False, None


def _prepare_gemini_input(file_bytes: bytes, detected_mime: str) -> tuple[str, str, int, Optional[str]]:
    """Convert file to Gemini-compatible format (PDF page 1 rendered as JPEG with MediaBox cap)."""
    if detected_mime == "application/pdf":
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            page_count = len(doc)
            if page_count == 0:
                raise ValueError("PDF has no pages")

            page = doc.load_page(0)
            rect = page.mediabox
            width_pt = float(rect.width)
            height_pt = float(rect.height)
            if width_pt <= 0 or height_pt <= 0:
                raise ValueError("Invalid PDF page dimensions")
            max_pt = max(width_pt, height_pt)
            default_zoom = 220.0 / 72.0
            zoom = min(default_zoom, MAX_PDF_RENDER_PX / max_pt)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            if pix.width * pix.height > MAX_PDF_RENDER_PX * MAX_PDF_RENDER_PX:
                raise ValueError("PDF page renders beyond safe pixel limit")
            image_bytes = pix.tobytes("jpeg")

        page_warning = None
        if page_count > 1:
            page_warning = (
                f"This PDF has {page_count} pages. Only page 1 was scanned — "
                "please upload the remaining pages separately for a complete review."
            )
        return "image/jpeg", base64.b64encode(image_bytes).decode(), page_count, page_warning

    if detected_mime in {"image/jpeg", "image/png", "image/webp"}:
        return detected_mime, base64.b64encode(file_bytes).decode(), 1, None

    raise ValueError("Unsupported file type")


def _extract_json_block(text: str) -> dict:
    """Extract JSON from potentially wrapped fenced response."""
    cleaned = (text or "").strip()
    if "```json" in cleaned:
        cleaned = cleaned.split("```json", 1)[1].split("```", 1)[0]
    elif "```" in cleaned:
        cleaned = cleaned.split("```", 1)[1].split("```", 1)[0]
    try:
        return json.loads(cleaned.strip())
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if not match:
            raise
        return json.loads(match.group(0))


async def _run_gemini_vision_models(
    model_candidates: list[str],
    mime_type: str,
    file_b64: str,
    prompt: str,
) -> Optional[str]:
    """Call Gemini Vision models off the FastAPI event loop via asyncio.to_thread."""
    for model_name in model_candidates:
        try:
            model = genai.GenerativeModel(model_name)
            response = await asyncio.to_thread(
                model.generate_content,
                [
                    {"mime_type": mime_type, "data": file_b64},
                    prompt,
                ],
                request_options={"timeout": 30},
            )
            if response and getattr(response, "text", None):
                return response.text
        except Exception as exc:
            log.warning(f"Model {model_name} failed: {exc}")
            continue
    return None


@router.post("/skin")
async def analyze_skin(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """
    Analyze a skin condition from an uploaded image using Gemini Vision.

    Returns: Skin condition analysis with severity, possible causes, and care recommendations.
    """
    if not file.content_type or file.content_type.lower() not in _ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a valid JPEG, PNG, or WebP image file.",
        )

    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must have a name",
        )

    try:
        image_bytes = await _read_upload_capped(file, MAX_FILE_SIZE)
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Failed to read uploaded file: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read file",
        )

    if len(image_bytes) < 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image is too small or corrupted",
        )

    detected_mime = _detect_allowed_mime(image_bytes, allow_pdf=False)
    if not detected_mime:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image content. Only JPEG, PNG, and WebP images are allowed (SVG is not supported).",
        )

    try:
        result = await analyze_skin_image(image_bytes, detected_mime)

        if result.get("analyzer") == "unavailable":
            raise RuntimeError("Skin analyzer unavailable")

        context_saved, context_record_id = await _store_analysis(
            current_user=current_user,
            analysis_type="skin",
            filename=file.filename,
            content_type=detected_mime,
            file_size=len(image_bytes),
            analysis=result,
            source_type="image",
        )

        return {
            "success": True,
            "analysis_type": "skin",
            "filename": file.filename[:MAX_FILENAME_LENGTH],
            "analysis": result,
            "context_saved": context_saved,
            "context_record_id": context_record_id,
            "safety_notice": _SAFETY_NOTICE_SKIN,
        }
    except Exception as e:
        log.error(f"Skin analysis error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Skin analysis service temporarily unavailable. Please try again later or consult a doctor.",
        )


@router.post("/lab-report")
async def analyze_lab_report(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """
    Analyze a lab report (image or PDF) for AI-assisted interpretation.

    Returns: Test results with values, ranges, status, and simple explanations.
    """
    if not file.content_type or file.content_type.lower() not in _ALLOWED_DOC_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a JPEG, PNG, WebP image or PDF of your lab report.",
        )

    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must have a name",
        )

    try:
        file_bytes = await _read_upload_capped(file, MAX_FILE_SIZE)
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Failed to read lab report file: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read file",
        )

    if len(file_bytes) < 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File is too small or corrupted",
        )

    detected_mime = _detect_allowed_mime(file_bytes, allow_pdf=True)
    if not detected_mime:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file content. Only JPEG, PNG, WebP, and PDF files are allowed (SVG is not supported).",
        )

    source_type = "pdf" if detected_mime == "application/pdf" else "image"
    page_warning: Optional[str] = None

    try:
        if not settings.GEMINI_API_KEY:
            log.error("GEMINI_API_KEY not configured")
            raise RuntimeError("GEMINI_API_KEY not configured")

        genai.configure(api_key=settings.GEMINI_API_KEY)
        model_candidates = [
            "models/gemini-2.5-flash",
            "models/gemini-2.5-flash-lite",
        ]

        mime_type, file_b64, page_count, page_warning = await asyncio.to_thread(
            _prepare_gemini_input, file_bytes, detected_mime
        )

        prompt = """Analyze this medical lab report image and respond ONLY with a valid JSON object (no additional text):
{
  "tests": [
    {
      "name": "test name",
      "value": "numeric result or value",
      "unit": "measurement unit",
      "normal_range": "reference/normal range",
      "status": "normal/high/low/abnormal",
      "interpretation": "simple patient-friendly explanation"
    }
  ],
  "overall_assessment": "brief summary of results",
  "concerning_findings": "any critical values or abnormal results",
  "recommended_action": "normal/monitor/consult_doctor/urgent",
  "notes": "important patient guidance"
}

Rules:
- ONLY output valid JSON
- Use clear, patient-friendly language
- Double-check decimal points, units, and negative signs
- Flag any abnormal or critical values
- If unable to read clearly, note it in 'notes' field"""

        response_text = await _run_gemini_vision_models(model_candidates, mime_type, file_b64, prompt)

        if not response_text:
            result = {
                "error": _OCR_UNAVAILABLE_ERROR,
                "tests": [],
                "notes": f"{_OCR_UNAVAILABLE_ERROR} {_OCR_UNAVAILABLE_NOTE_BN}",
                "recommended_action": "consult_doctor",
            }
        else:
            result = _extract_json_block(response_text)
            if page_warning:
                existing_notes = str(result.get("notes") or "").strip()
                result["notes"] = f"{page_warning} {existing_notes}".strip()
                result["page_warning"] = page_warning
                result["pages_total"] = page_count

    except json.JSONDecodeError as e:
        log.error(f"Failed to parse lab report analysis JSON: {e}")
        result = {
            "error": "Could not parse lab report format",
            "tests": [],
            "notes": f"Please make sure the lab report image is clear and complete. {_OCR_UNAVAILABLE_NOTE_BN}",
            "recommended_action": "consult_doctor",
        }
    except Exception as exc:
        log.error(f"Lab report analysis error: {exc}", exc_info=True)
        result = {
            "error": _OCR_UNAVAILABLE_ERROR,
            "tests": [],
            "notes": f"{_OCR_UNAVAILABLE_ERROR} {_OCR_UNAVAILABLE_NOTE_BN}",
            "recommended_action": "consult_doctor",
        }

    context_saved, context_record_id = await _store_analysis(
        current_user=current_user,
        analysis_type="lab",
        filename=file.filename,
        content_type=detected_mime,
        file_size=len(file_bytes),
        analysis=result,
        source_type=source_type,
    )

    payload = {
        "success": result.get("error") is None,
        "analysis_type": "lab_report",
        "filename": file.filename[:MAX_FILENAME_LENGTH],
        "analysis": result,
        "source_type": source_type,
        "context_saved": context_saved,
        "context_record_id": context_record_id,
        "safety_notice": _SAFETY_NOTICE_LAB,
    }
    if page_warning:
        payload["page_warning"] = page_warning
    if result.get("error") is not None:
        payload["error"] = result["error"]
        payload["recommended_action"] = "consult_doctor"
    return payload


@router.post("/prescription")
async def analyze_prescription(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """
    Analyze a prescription (image or PDF) for medicine extraction and safety information.

    Returns: Medication list, schedule, dosage instructions, and safety warnings.
    """
    if not file.content_type or file.content_type.lower() not in _ALLOWED_DOC_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a JPEG, PNG, WebP image or PDF of your prescription.",
        )

    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must have a name",
        )

    try:
        file_bytes = await _read_upload_capped(file, MAX_FILE_SIZE)
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Failed to read prescription file: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read file",
        )

    if len(file_bytes) < 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File is too small or corrupted",
        )

    detected_mime = _detect_allowed_mime(file_bytes, allow_pdf=True)
    if not detected_mime:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file content. Only JPEG, PNG, WebP, and PDF files are allowed (SVG is not supported).",
        )

    source_type = "pdf" if detected_mime == "application/pdf" else "image"
    page_warning: Optional[str] = None

    try:
        if not settings.GEMINI_API_KEY:
            log.error("GEMINI_API_KEY not configured")
            raise RuntimeError("GEMINI_API_KEY not configured")

        genai.configure(api_key=settings.GEMINI_API_KEY)
        model_candidates = [
            "models/gemini-2.5-flash",
            "models/gemini-2.5-flash-lite",
        ]

        mime_type, file_b64, page_count, page_warning = await asyncio.to_thread(
            _prepare_gemini_input, file_bytes, detected_mime
        )

        prompt = """Analyze this medical prescription image and respond ONLY with a valid JSON object (no additional text):
{
  "medications": [
    {
      "name": "medicine name",
      "strength": "dosage strength (e.g., 500mg)",
      "dose_instruction": "dose per use (e.g., 1 tablet)",
      "frequency": "how often (e.g., twice daily, three times daily)",
      "duration": "treatment duration (e.g., 5 days, 2 weeks)",
      "with_food": "yes/no/unknown",
      "purpose": "why this medicine (if visible)"
    }
  ],
  "medication_schedule": [
    {"time": "morning/noon/evening/night", "medicines": ["medicine names"]}
  ],
  "special_instructions": ["specific patient instructions if any"],
  "safety_warnings": ["important warnings, illegible items, or decimal-dose checks"],
  "doctor_name": "doctor name if visible",
  "patient_name": "patient name if visible",
  "prescription_date": "date if visible",
  "clarity": "high/medium/low"
}

Rules:
- ONLY output valid JSON
- Never guess illegible handwritten medicine names or doses; mark them as "unclear — verify with pharmacist"
- Flag decimal doses (e.g., 0.5 mg vs 5 mg, 0.25 mg vs 2.5 mg) in safety_warnings for manual pharmacist check"""

        response_text = await _run_gemini_vision_models(model_candidates, mime_type, file_b64, prompt)

        if not response_text:
            result = {
                "error": _OCR_UNAVAILABLE_ERROR,
                "medications": [],
                "recommended_action": "consult_doctor",
                "safety_warnings": [
                    f"{_OCR_UNAVAILABLE_ERROR} {_OCR_UNAVAILABLE_NOTE_BN}"
                ],
            }
        else:
            result = _extract_json_block(response_text)
            if page_warning:
                warnings = result.get("safety_warnings")
                if not isinstance(warnings, list):
                    warnings = []
                warnings.insert(0, page_warning)
                result["safety_warnings"] = warnings
                result["page_warning"] = page_warning
                result["pages_total"] = page_count

    except json.JSONDecodeError as e:
        log.error(f"Failed to parse prescription analysis JSON: {e}")
        result = {
            "error": "Could not parse prescription format",
            "medications": [],
            "recommended_action": "consult_doctor",
            "safety_warnings": [
                f"Could not read prescription clearly. Please confirm with your pharmacist. {_OCR_UNAVAILABLE_NOTE_BN}"
            ],
        }
    except Exception as exc:
        log.error(f"Prescription analysis error: {exc}", exc_info=True)
        result = {
            "error": _OCR_UNAVAILABLE_ERROR,
            "medications": [],
            "recommended_action": "consult_doctor",
            "safety_warnings": [
                f"{_OCR_UNAVAILABLE_ERROR} {_OCR_UNAVAILABLE_NOTE_BN}"
            ],
        }

    context_saved, context_record_id = await _store_analysis(
        current_user=current_user,
        analysis_type="prescription",
        filename=file.filename,
        content_type=detected_mime,
        file_size=len(file_bytes),
        analysis=result,
        source_type=source_type,
    )

    payload = {
        "success": result.get("error") is None,
        "analysis_type": "prescription",
        "filename": file.filename[:MAX_FILENAME_LENGTH],
        "analysis": result,
        "source_type": source_type,
        "context_saved": context_saved,
        "context_record_id": context_record_id,
        "safety_notice": _SAFETY_NOTICE_PRESCRIPTION,
    }
    if page_warning:
        payload["page_warning"] = page_warning
    if result.get("error") is not None:
        payload["error"] = result["error"]
        payload["recommended_action"] = "consult_doctor"
    return payload
