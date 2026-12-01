"""Query embedding service for Company RAG.

Provides thread-safe singleton embedding generation using
sentence-transformers/all-MiniLM-L6-v2 with L2 unit normalization.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import List, Optional

import numpy as np

from app.core.config import get_settings

logger = logging.getLogger("aknews.rag_embedding")


class EmbeddingServiceError(Exception):
    """Raised when query embedding generation fails."""


class QueryEmbeddingService:
    """Thread-safe singleton service for generating query vector embeddings."""

    _instance: Optional[QueryEmbeddingService] = None
    _lock = threading.Lock()

    def __init__(
        self,
        model_name: Optional[str] = None,
        expected_dimension: Optional[int] = None,
    ) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.rag_embedding_model
        self.expected_dimension = expected_dimension or settings.rag_expected_embedding_dimension
        self._model = None
        self._model_lock = threading.Lock()

    @classmethod
    def get_instance(
        cls,
        model_name: Optional[str] = None,
        expected_dimension: Optional[int] = None,
    ) -> QueryEmbeddingService:
        """Thread-safe singleton accessor."""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls(
                        model_name=model_name,
                        expected_dimension=expected_dimension,
                    )
        return cls._instance

    def is_model_loaded(self) -> bool:
        """Check whether the embedding model is already loaded in memory."""
        return self._model is not None

    def _load_model(self) -> None:
        """Load the SentenceTransformer model into memory."""
        if self._model is not None:
            return

        with self._model_lock:
            if self._model is not None:
                return

            logger.info("Loading query embedding model '%s'...", self.model_name)
            try:
                os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
                from sentence_transformers import SentenceTransformer

                try:
                    # Attempt to load with local cache first to avoid network delays
                    self._model = SentenceTransformer(self.model_name, model_kwargs={"local_files_only": True})
                except Exception:
                    # Fallback to standard resolution
                    self._model = SentenceTransformer(self.model_name)

                logger.info(
                    "Embedding model '%s' loaded successfully (expected dim: %d).",
                    self.model_name,
                    self.expected_dimension,
                )
            except Exception as exc:
                logger.error("Failed to load embedding model '%s': %s", self.model_name, exc)
                raise EmbeddingServiceError(
                    f"Failed to load embedding model '{self.model_name}': {exc}"
                ) from exc

    def generate_query_embedding(self, query: str) -> List[float]:
        """Generate a 384-dimensional normalized vector for a search query.

        Args:
            query: The text query to encode.

        Returns:
            List of 384 float values with unit Euclidean norm.

        Raises:
            ValueError: If the query is empty or whitespace-only.
            EmbeddingServiceError: If model fails to load or inference fails.
        """
        if not query or not query.strip():
            raise ValueError("Query cannot be empty or whitespace-only.")

        cleaned_query = query.strip()

        if self._model is None:
            self._load_model()

        try:
            # Generate embedding with normalize_embeddings=True (L2 unit normalization)
            embedding_np: np.ndarray = self._model.encode(
                cleaned_query,
                normalize_embeddings=True,
                show_progress_bar=False,
            )

            # Validate dimensions
            if embedding_np.shape[-1] != self.expected_dimension:
                raise EmbeddingServiceError(
                    f"Generated embedding dimension {embedding_np.shape[-1]} "
                    f"does not match expected dimension {self.expected_dimension}."
                )

            # Verify L2 unit normalization (norm should be ~1.0)
            norm = float(np.linalg.norm(embedding_np))
            if not np.isclose(norm, 1.0, atol=1e-3):
                logger.warning("Embedding norm is not 1.0 (actual: %.4f); re-normalizing.", norm)
                embedding_np = embedding_np / (norm + 1e-12)

            return embedding_np.tolist()
        except Exception as exc:
            if isinstance(exc, (ValueError, EmbeddingServiceError)):
                raise
            logger.error("Inference failed for query: %s", exc)
            raise EmbeddingServiceError(f"Embedding inference failed: {exc}") from exc


def get_embedding_service() -> QueryEmbeddingService:
    """Return the singleton instance of QueryEmbeddingService."""
    return QueryEmbeddingService.get_instance()
