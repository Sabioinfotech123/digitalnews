"""Unit and API route tests for /api/v1/rag endpoints."""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.rag import RAGSearchResultItem
from app.services.rag.retrieval_service import (
    RetrievalServiceError,
    get_retrieval_service,
)


@pytest.fixture
def client():
    """Create FastAPI TestClient with legacy_vector_diagnostic mode for backward compatibility."""
    app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="legacy_vector_diagnostic")
    yield TestClient(app)
    app.dependency_overrides.pop(get_settings, None)


def test_rag_search_success_with_mock_service(client):
    """Test successful RAG search returns 200 with complete RAGSearchResponse schema."""
    mock_retrieval_svc = MagicMock()
    mock_item = RAGSearchResultItem(
        chunk_id=123,
        source_record_id=456,
        chunk_text="The antitrust tribunal concluded that horizontal price fixing was proven.",
        page_number=12,
        chunk_index=3,
        similarity_score=0.8842,
        distance=0.1158,
        document_id="DOC-991",
        case_id="COMPETITION-2023-09",
        source_schema="legal",
        source_table="judgments",
        source_url="https://tribunal.gov/cases/991",
        title="Competition Commission v. Sector Cartel",
        date="2023-11-15",
        metadata={"token_count": 45},
    )
    mock_retrieval_svc.search.return_value = ([mock_item], 14.5, 22.3)

    app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc

    try:
        response = client.post(
            "/api/v1/rag/search",
            json={"query": "price fixing antitrust tribunal", "top_k": 3},
        )
        assert response.status_code == 200
        data = response.json()

        assert data["query"] == "price fixing antitrust tribunal"
        assert data["result_count"] == 1
        assert data["embedding_time_ms"] == 14.5
        assert data["retrieval_time_ms"] == 22.3
        assert data["execution_time_ms"] >= 0
        assert len(data["results"]) == 1

        res = data["results"][0]
        assert res["chunk_id"] == 123
        assert res["source_record_id"] == 456
        assert res["similarity_score"] == 0.8842
        assert res["distance"] == 0.1158
        assert res["title"] == "Competition Commission v. Sector Cartel"
        assert res["case_id"] == "COMPETITION-2023-09"
    finally:
        app.dependency_overrides.pop(get_retrieval_service, None)


def test_rag_search_numeric_identifier_serialization(client):
    """Test that numeric IDs are returned as strings in JSON API response."""
    mock_retrieval_svc = MagicMock()
    mock_item = RAGSearchResultItem(
        chunk_id=999,
        source_record_id=888,
        chunk_text="Test excerpt with numeric document_id.",
        page_number=1,
        chunk_index=0,
        similarity_score=0.92,
        distance=0.08,
        document_id=16278,  # coerced by schema validator
        case_id=48086,      # coerced by schema validator
        source_schema="tshc",
        source_table="judgments",
    )
    mock_retrieval_svc.search.return_value = ([mock_item], 10.0, 15.0)
    app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc

    try:
        response = client.post(
            "/api/v1/rag/search",
            json={"query": "test numeric identifier coercion", "top_k": 1},
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["results"]) == 1
        item = data["results"][0]
        assert item["document_id"] == "16278"
        assert isinstance(item["document_id"], str)
        assert item["case_id"] == "48086"
        assert isinstance(item["case_id"], str)
    finally:
        app.dependency_overrides.pop(get_retrieval_service, None)


def test_rag_search_validation_empty_query(client):
    """Test that empty query returns 422 Unprocessable Entity."""
    response = client.post("/api/v1/rag/search", json={"query": ""})
    assert response.status_code == 422


def test_rag_search_validation_top_k_under_minimum(client):
    """Test that top_k < 1 returns 422 Unprocessable Entity."""
    response = client.post("/api/v1/rag/search", json={"query": "test query", "top_k": 0})
    assert response.status_code == 422


def test_rag_search_validation_top_k_over_maximum(client):
    """Test that top_k > 50 returns 422 Unprocessable Entity."""
    response = client.post("/api/v1/rag/search", json={"query": "test query", "top_k": 51})
    assert response.status_code == 422


def test_rag_search_validation_query_too_long(client):
    """Test that query > 1000 characters returns 422 Unprocessable Entity."""
    long_query = "x" * 1001
    response = client.post("/api/v1/rag/search", json={"query": long_query})
    assert response.status_code == 422


def test_rag_search_db_unavailable_returns_503(client):
    """Test that retrieval service errors return 503 Service Unavailable."""
    mock_retrieval_svc = MagicMock()
    mock_retrieval_svc.search.side_effect = RetrievalServiceError("SSM Tunnel down")

    app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc

    try:
        response = client.post(
            "/api/v1/rag/search",
            json={"query": "test legal cases", "top_k": 5},
        )
        assert response.status_code == 503
        data = response.json()
        assert "unavailable" in data["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_retrieval_service, None)


def test_rag_health_endpoint(client):
    """Test GET /api/v1/rag/health returns 200 with sanitized health response."""
    with patch("app.core.rag_database.rag_db_manager.check_database_health") as mock_health:
        mock_health.return_value = {
            "status": "connected",
            "database": "company_rag",
            "user": "rag_developer_readonly",
            "schema_name": "rag",
            "host": "127.0.0.1",
            "port": 55433,
            "version": "PostgreSQL 16.15",
            "pgvector_installed": True,
            "pgvector_version": "0.8.7",
            "message": "Connected",
        }

        response = client.get("/api/v1/rag/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "connected"
        assert data["pgvector_installed"] is True
        assert data["pgvector_version"] == "0.8.7"
