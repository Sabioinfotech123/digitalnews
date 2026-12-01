"""Vector retrieval service for Company RAG.

Executes cosine distance vector search (<=>) on rag.text_chunks joined with
rag.source_records using pgvector and the HNSW index on PostgreSQL 16.15.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import get_settings
from app.core.rag_database import RAGDatabaseManager, rag_db_manager
from app.schemas.rag import RAGSearchResultItem
from app.services.rag.embedding_service import QueryEmbeddingService, get_embedding_service

logger = logging.getLogger("aknews.rag_retrieval")


class RetrievalServiceError(Exception):
    """Raised when vector retrieval fails."""


class VectorRetrievalService:
    """Service for orchestrating semantic vector search over pgvector text chunks."""

    def __init__(
        self,
        db: Optional[RAGDatabaseManager] = None,
        embedding_service: Optional[QueryEmbeddingService] = None,
    ) -> None:
        self.settings = get_settings()
        self.db = db or rag_db_manager
        self.embedding_service = embedding_service or get_embedding_service()

    @staticmethod
    def _format_vector_for_pgvector(vector: List[float]) -> str:
        """Convert a list of floats into pgvector string representation: [0.1,0.2,...]."""
        return "[" + ",".join(f"{val:.8f}" for val in vector) + "]"

    @staticmethod
    def _normalize_optional_str(val: Any) -> Optional[str]:
        """Normalize an identifier or text field to string or None.

        Converts numeric identifiers (e.g. integer 16278 -> '16278'),
        strips whitespace from strings, and preserves None.
        """
        if val is None:
            return None
        val_str = str(val).strip()
        return val_str if val_str else None

    @staticmethod
    def _normalize_optional_int(val: Any) -> Optional[int]:
        """Normalize integer fields safely, returning None if null or invalid."""
        if val is None or val == "":
            return None
        try:
            return int(val)
        except (ValueError, TypeError):
            return None

    @classmethod
    def _extract_title(cls, payload: Optional[Dict[str, Any]], sr_row: Dict[str, Any]) -> Optional[str]:
        """Extract a readable title or headline from source payload or row identifiers."""
        if isinstance(payload, dict):
            for candidate in ("title", "headline", "case_title", "case_name", "article_title", "name"):
                val = payload.get(candidate)
                if val is not None:
                    val_str = str(val).strip()
                    if val_str:
                        return val_str

        # Fallback to case_id or document_id if available
        case_id = sr_row.get("case_id")
        if case_id is not None and str(case_id).strip():
            return f"Case: {case_id}"
        doc_id = sr_row.get("document_id")
        if doc_id is not None and str(doc_id).strip():
            return f"Document: {doc_id}"
        return None

    @staticmethod
    def _extract_date(payload: Optional[Dict[str, Any]]) -> Optional[str]:
        """Extract date information from source payload."""
        if isinstance(payload, dict):
            for candidate in (
                "date",
                "judgment_date",
                "publication_date",
                "published_at",
                "decision_date",
                "created_at",
                "filing_date",
            ):
                val = payload.get(candidate)
                if val is not None:
                    val_str = str(val).strip()
                    if val_str:
                        return val_str
        return None

    @staticmethod
    def normalize_chunk_text(raw_chunk_text: str) -> str:
        """Extract clean document text by separating prepended JSON metadata headers.

        The Company RAG database text chunks were stored with an unclosed JSON metadata
        prefix separated from the actual document body by a double newline ('\\n\\n').

        This normalization method strips the metadata header and returns clean readable
        legal document text, while preserving the original legal content intact.
        If no header is present or if the text does not start with '{', the original
        text is returned unchanged.
        """
        if not raw_chunk_text:
            return ""
        if raw_chunk_text.startswith("{"):
            parts = raw_chunk_text.split("\n\n", 1)
            # The JSON metadata header is under 500 characters
            if len(parts) == 2 and len(parts[0]) <= 500:
                return parts[1].strip()
        return raw_chunk_text.strip()

    @staticmethod
    def _calculate_similarity(distance: float) -> float:
        """Convert raw cosine distance to raw cosine similarity score.

        For unit-normalized vectors:
            Cosine distance d = 1 - cos(theta) where d in [0.0, 2.0].
            Cosine similarity = 1.0 - d where cos(theta) in [-1.0, +1.0].
            Preserves the full range [-1.0, 1.0] without clamping negative values to zero.
        """
        raw_sim = 1.0 - distance
        return max(-1.0, min(1.0, round(raw_sim, 4)))

    def search(
        self,
        query: str,
        top_k: int = 5,
        similarity_threshold: Optional[float] = None,
    ) -> Tuple[List[RAGSearchResultItem], float, float]:
        """Execute semantic search against the Company RAG database.

        Args:
            query: User search query text.
            top_k: Maximum number of chunks to return (1-50).
            similarity_threshold: Minimum cosine similarity score cutoff (optional).

        Returns:
            Tuple of:
                - List of RAGSearchResultItem
                - Embedding generation latency in ms
                - Database retrieval latency in ms
        """
        if not query or not query.strip():
            raise ValueError("Query string cannot be empty.")

        top_k = max(1, min(self.settings.rag_max_top_k, top_k))

        # 1. Generate normalized query embedding
        t0_emb = time.perf_counter()
        query_vector = self.embedding_service.generate_query_embedding(query)
        embedding_time_ms = round((time.perf_counter() - t0_emb) * 1000, 2)

        # 2. Format vector literal for PostgreSQL pgvector
        vector_str = self._format_vector_for_pgvector(query_vector)

        # 3. Construct parameterized SQL query using <=> cosine distance operator
        # Joining rag.text_chunks with rag.source_records on foreign key
        sql = """
            SELECT
                tc.chunk_id,
                tc.source_record_id,
                tc.chunk_text,
                tc.page_number,
                tc.chunk_index,
                tc.metadata AS chunk_metadata,
                tc.embedding <=> %s::vector AS distance,
                sr.source_schema,
                sr.source_table,
                sr.source_pk,
                sr.document_id,
                sr.case_id,
                sr.source_url,
                sr.source_payload
            FROM rag.text_chunks tc
            JOIN rag.source_records sr ON tc.source_record_id = sr.record_id
            WHERE tc.embedding IS NOT NULL
            ORDER BY tc.embedding <=> %s::vector
            LIMIT %s;
        """

        t0_db = time.perf_counter()
        try:
            raw_rows = self.db.execute_query(sql, (vector_str, vector_str, top_k))
            retrieval_time_ms = round((time.perf_counter() - t0_db) * 1000, 2)
        except Exception as exc:
            retrieval_time_ms = round((time.perf_counter() - t0_db) * 1000, 2)
            logger.error("Vector retrieval query execution failed: %s", exc)
            raise RetrievalServiceError(f"Database vector retrieval error: {exc}") from exc

        # 4. Map results into typed schema items without exposing bulky raw payloads
        results: List[RAGSearchResultItem] = []
        for row in raw_rows:
            dist = float(row.get("distance", 1.0))
            sim = self._calculate_similarity(dist)

            # Check similarity threshold if specified
            if similarity_threshold is not None and sim < similarity_threshold:
                continue

            payload = row.get("source_payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:
                    payload = {}

            meta = row.get("chunk_metadata") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}

            title = self._extract_title(payload, row)
            date_str = self._extract_date(payload)

            item = RAGSearchResultItem(
                chunk_id=int(row["chunk_id"]),
                source_record_id=int(row["source_record_id"]),
                chunk_text=str(row.get("chunk_text") or ""),
                page_number=self._normalize_optional_int(row.get("page_number")),
                chunk_index=self._normalize_optional_int(row.get("chunk_index")),
                similarity_score=sim,
                distance=round(dist, 4),
                document_id=self._normalize_optional_str(row.get("document_id")),
                case_id=self._normalize_optional_str(row.get("case_id")),
                source_schema=self._normalize_optional_str(row.get("source_schema")),
                source_table=self._normalize_optional_str(row.get("source_table")),
                source_url=self._normalize_optional_str(row.get("source_url")),
                title=self._normalize_optional_str(title),
                date=self._normalize_optional_str(date_str),
                metadata=meta if isinstance(meta, dict) else {},
            )
            results.append(item)

        return results, embedding_time_ms, retrieval_time_ms

    def search_lexical_chunks(
        self,
        query: str,
        top_k: int = 5,
    ) -> Tuple[List[RAGSearchResultItem], float, float]:
        """Execute bounded read-only lexical search over stored text chunks.

        Args:
            query: User search query text.
            top_k: Maximum number of chunks to return (1-5).

        Returns:
            Tuple of:
                - List of RAGSearchResultItem
                - Embedding generation latency (always 0.0 ms for lexical)
                - Database retrieval latency in ms
        """
        from app.services.rag.lexical_service import get_lexical_retrieval_service
        lexical_svc = get_lexical_retrieval_service()
        return lexical_svc.search_lexical_chunks(query=query, top_k=top_k)

    def count_cases_by_month_year(self, month: int, year: int) -> Dict[str, Any]:
        """Aggregate total court cases decided or ordered in a given month and year."""
        from app.services.rag.lexical_service import get_lexical_retrieval_service
        lexical_svc = get_lexical_retrieval_service()
        return lexical_svc.count_cases_by_month_year(month=month, year=year)

    def list_cases_by_month_year(self, month: int, year: int, limit: int = 20) -> Dict[str, Any]:
        """List court cases decided or ordered in a given month and year up to limit."""
        from app.services.rag.lexical_service import get_lexical_retrieval_service
        lexical_svc = get_lexical_retrieval_service()
        return lexical_svc.list_cases_by_month_year(month=month, year=year, limit=limit)


# Module-level instance helper
_retrieval_service_instance: Optional[VectorRetrievalService] = None


def get_retrieval_service() -> VectorRetrievalService:
    """Return default VectorRetrievalService instance."""
    global _retrieval_service_instance
    if _retrieval_service_instance is None:
        _retrieval_service_instance = VectorRetrievalService()
    return _retrieval_service_instance
