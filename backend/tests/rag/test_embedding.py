"""Unit tests for QueryEmbeddingService."""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import numpy as np
import pytest

from app.services.rag.embedding_service import (
    EmbeddingServiceError,
    QueryEmbeddingService,
    get_embedding_service,
)


def test_singleton_instance():
    """Verify that get_instance returns the same singleton instance."""
    svc1 = QueryEmbeddingService.get_instance()
    svc2 = get_embedding_service()
    assert svc1 is svc2


def test_empty_query_raises_value_error():
    """Verify that empty or whitespace query raises ValueError."""
    svc = QueryEmbeddingService.get_instance()
    with pytest.raises(ValueError, match="empty or whitespace-only"):
        svc.generate_query_embedding("")

    with pytest.raises(ValueError, match="empty or whitespace-only"):
        svc.generate_query_embedding("    \t\n")


def test_embedding_generation_with_mocked_model():
    """Verify embedding generation, dimension check, and unit norm with mocked model."""
    mock_model = MagicMock()
    # Generate 384 random numbers and normalize to unit L2 norm
    raw_vec = np.random.randn(384).astype(np.float32)
    unit_vec = raw_vec / np.linalg.norm(raw_vec)
    mock_model.encode.return_value = unit_vec

    service = QueryEmbeddingService(model_name="dummy-model", expected_dimension=384)
    service._model = mock_model

    result = service.generate_query_embedding("antitrust litigation against tech firms")

    assert len(result) == 384
    assert isinstance(result, list)
    norm = np.linalg.norm(np.array(result))
    assert np.isclose(norm, 1.0, atol=1e-3)
    mock_model.encode.assert_called_once_with(
        "antitrust litigation against tech firms",
        normalize_embeddings=True,
        show_progress_bar=False,
    )


def test_embedding_dimension_mismatch_raises_error():
    """Verify that mismatched dimension raises EmbeddingServiceError."""
    mock_model = MagicMock()
    # Return 512 dimensions instead of expected 384
    mock_model.encode.return_value = np.random.randn(512).astype(np.float32)

    service = QueryEmbeddingService(model_name="dummy-model", expected_dimension=384)
    service._model = mock_model

    with pytest.raises(EmbeddingServiceError, match="does not match expected dimension"):
        service.generate_query_embedding("test query")


def test_embedding_consistency_with_mock():
    """Verify embedding consistency: same input gives exact same vector."""
    mock_model = MagicMock()
    fixed_vec = np.ones(384, dtype=np.float32) / np.sqrt(384)
    mock_model.encode.return_value = fixed_vec

    service = QueryEmbeddingService(model_name="dummy-model", expected_dimension=384)
    service._model = mock_model

    vec1 = service.generate_query_embedding("merger acquisition ruling")
    vec2 = service.generate_query_embedding("merger acquisition ruling")

    assert vec1 == vec2
    assert len(vec1) == 384
