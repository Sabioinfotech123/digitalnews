"""Regression tests ensuring existing AK News endpoints and services remain unaffected."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.ai_verify_service import VERIFY_SYSTEM, _extract_verdict


@pytest.fixture
def client():
    return TestClient(app)


def test_existing_health_endpoint(client):
    """Verify existing /api/v1/health endpoint responds correctly."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert "version" in data


def test_openapi_schema_contains_both_existing_and_rag(client):
    """Verify OpenAPI schema includes existing routes and new rag routes."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    paths = schema["paths"]

    # Verify existing routes remain intact
    assert "/api/v1/health" in paths
    assert "/api/v1/news" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/blogs" in paths

    # Verify new RAG routes are present
    assert "/api/v1/rag/search" in paths
    assert "/api/v1/rag/health" in paths


def test_existing_ai_verify_service_preserved():
    """Verify that existing ai_verify_service functions and prompts are preserved."""
    assert "news credibility assistant" in VERIFY_SYSTEM

    sample_json = '{"verdict": "likely_real", "confidence": 85, "summary": "Verified from credible local source."}'
    verdict = _extract_verdict(sample_json)
    assert verdict["verdict"] == "likely_real"
    assert verdict["confidence"] == 85
    assert "Verified" in verdict["summary"]
