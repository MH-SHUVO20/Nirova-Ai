"""Minimal smoke tests for liveness (/health) and readiness (/ready) endpoints.

These tests intentionally avoid live MongoDB/Redis credentials and do not
enter the FastAPI lifespan context so they run fast and deterministically in CI.
"""

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

# Ensure backend/ is importable when pytest is launched from repo root or backend/.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MONGODB_URI", "")
os.environ.setdefault("REDIS_URL", "")
os.environ.setdefault("SECRET_KEY", "ci-smoke-test-secret-key-not-real-0000")

from app.main import app  # noqa: E402

client = TestClient(app)


def test_health_endpoint_returns_status_and_service():
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, dict)
    assert "status" in body
    assert "service" in body


def test_ready_endpoint_returns_200_or_503_without_live_deps():
    response = client.get("/ready")
    assert response.status_code in (200, 503), (
        f"Expected /ready to return 200 or 503 without live DB/Redis, got {response.status_code}"
    )
