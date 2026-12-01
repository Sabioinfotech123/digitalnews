"""Unit and integration tests for grounded AI legal answer generation service.

Covers:
- Successful answer generation with citation extraction and validation.
- Direct lexical retrieval integration.
- No-result handling (skips LLM call).
- Insufficient evidence handling and detection.
- RAG disabled rejection (503).
- Legacy vector diagnostic mode rejection (503).
- LLM unconfigured error handling (503).
- LLM timeout error handling (504).
- LLM provider error handling (502).
- Fabricated citation identifier filtering ([C99] ignored).
- Exact source URL preservation in citations.
- Request validation (question length limits).
- Concurrency semaphore protection.
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.rag import (
    LegalAnswerRequest,
    LegalAnswerResponse,
    RAGSearchResultItem,
)
from app.services.rag.answer_service import (
    LegalAnswerService,
    LLMClient,
    LLMNotConfiguredError,
    LLMProviderError,
    LLMTimeoutError,
    RAGDisabledError,
    RAGModeError,
    get_legal_answer_service,
)
from app.services.rag.lexical_service import LexicalRetrievalService


@pytest.fixture
def sample_chunk_items():
    """Create sample RAGSearchResultItem list for grounded answers."""
    item1 = RAGSearchResultItem(
        chunk_id=101,
        source_record_id=1001,
        chunk_text="Inherent powers under Section 482 CrPC can be exercised to quash FIR to prevent abuse of process.",
        clean_excerpt="Inherent powers under Section 482 CrPC can be exercised to quash FIR to prevent abuse of process.",
        document_id="DOC-482",
        case_id="CRLP-2025-101",
        title="State of Telangana v. Accused",
        source_url="https://indiankanoon.org/doc/123456/",
        source_table="tshc_cases",
        rank=1,
        lexical_score=11.5,
        matched_terms=["Section 482", "CrPC", "quashing"],
        match_type="statutory_phrase",
    )
    item2 = RAGSearchResultItem(
        chunk_id=102,
        source_record_id=1002,
        chunk_text="Where matrimonial dispute is settled amicably, criminal proceedings under Section 498A IPC may be quashed.",
        clean_excerpt="Where matrimonial dispute is settled amicably, criminal proceedings under Section 498A IPC may be quashed.",
        document_id="DOC-498A",
        case_id="CRLP-2025-102",
        title="Husband v. State",
        source_url="https://indian-high-court-judgments.s3.amazonaws.com/data/pdf/year=2025/test.pdf",
        source_table="tshc_documents",
        rank=2,
        lexical_score=10.0,
        matched_terms=["Section 498A", "IPC", "quashing"],
        match_type="statutory_phrase",
    )
    return [item1, item2]


class TestLegalAnswerServiceUnit:
    """Unit tests for LegalAnswerService logic."""

    def test_successful_grounded_answer_generation(self, sample_chunk_items):
        """Verify answer generation extracts citations and preserves exact URLs."""
        mock_retrieval = MagicMock(spec=LexicalRetrievalService)
        mock_retrieval.search_lexical_chunks.return_value = (sample_chunk_items, 0.0, 150.0)

        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.generate.return_value = (
            "Under Section 482 CrPC, the High Court possesses inherent powers to quash criminal proceedings "
            "to prevent abuse of the process of the court [C1]. In matrimonial disputes under Section 498A IPC, "
            "amicable settlement between parties constitutes valid grounds for quashing [C2].",
            "gemini",
        )

        settings = Settings(
            rag_retrieval_mode="lexical_ilike",
            rag_gemini_api_key="mock_key",
        )
        service = LegalAnswerService(
            retrieval_service=mock_retrieval,
            llm_client=mock_llm,
            settings=settings,
        )

        req = LegalAnswerRequest(question="What are the grounds for quashing an FIR?")
        response = service.generate_answer(req)

        assert isinstance(response, LegalAnswerResponse)
        assert response.evidence_sufficient is True
        assert len(response.citations) == 2
        assert response.citations[0].citation_id == "C1"
        assert response.citations[0].source_url == "https://indiankanoon.org/doc/123456/"
        assert response.citations[0].document_id == "DOC-482"
        assert response.citations[1].citation_id == "C2"
        assert response.citations[1].source_url == "https://indian-high-court-judgments.s3.amazonaws.com/data/pdf/year=2025/test.pdf"
        assert response.retrieval_method == "lexical_ilike"
        assert response.llm_generation_time_ms >= 0

    def test_no_results_skips_llm_call(self):
        """Verify that when no chunks match, LLM is never called and helpful response is returned."""
        mock_retrieval = MagicMock(spec=LexicalRetrievalService)
        mock_retrieval.search_lexical_chunks.return_value = ([], 0.0, 50.0)

        mock_llm = MagicMock(spec=LLMClient)

        settings = Settings(
            rag_retrieval_mode="lexical_ilike",
            rag_gemini_api_key="mock_key",
        )
        service = LegalAnswerService(
            retrieval_service=mock_retrieval,
            llm_client=mock_llm,
            settings=settings,
        )

        req = LegalAnswerRequest(question="Non-existent legal concept xyz123")
        response = service.generate_answer(req)

        mock_llm.generate.assert_not_called()
        assert response.evidence_sufficient is False
        assert len(response.citations) == 0
        assert "No relevant judgments" in response.answer
        assert response.warning == "No matching documents found in corpus."

    def test_insufficient_evidence_detected(self, sample_chunk_items):
        """Verify that LLM stating insufficient evidence sets evidence_sufficient=False."""
        mock_retrieval = MagicMock(spec=LexicalRetrievalService)
        mock_retrieval.search_lexical_chunks.return_value = (sample_chunk_items, 0.0, 100.0)

        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.generate.return_value = (
            "The available Telangana High Court documents provide insufficient evidence to answer "
            "whether tax deductions apply under this section. [C1]",
            "gemini",
        )

        settings = Settings(
            rag_retrieval_mode="lexical_ilike",
            rag_gemini_api_key="mock_key",
        )
        service = LegalAnswerService(
            retrieval_service=mock_retrieval,
            llm_client=mock_llm,
            settings=settings,
        )

        req = LegalAnswerRequest(question="Tax deduction rules under section 482")
        response = service.generate_answer(req)

        assert response.evidence_sufficient is False
        assert "insufficient evidence" in response.answer.lower()
        assert len(response.citations) == 1

    def test_fabricated_citation_ids_filtered(self, sample_chunk_items):
        """Verify that hallucinated citation IDs like [C99] are ignored and filtered out."""
        mock_retrieval = MagicMock(spec=LexicalRetrievalService)
        mock_retrieval.search_lexical_chunks.return_value = (sample_chunk_items, 0.0, 100.0)

        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.generate.return_value = (
            "The court held in [C1] that Section 482 applies. It also held in [C99] and [C55] that other rules apply.",
            "gemini",
        )

        settings = Settings(
            rag_retrieval_mode="lexical_ilike",
            rag_gemini_api_key="mock_key",
        )
        service = LegalAnswerService(
            retrieval_service=mock_retrieval,
            llm_client=mock_llm,
            settings=settings,
        )

        req = LegalAnswerRequest(question="Quashing guidelines")
        response = service.generate_answer(req)

        # Only C1 was in context (only 2 chunks supplied: C1 and C2). C99 and C55 must be rejected!
        cids = [c.citation_id for c in response.citations]
        assert "C1" in cids
        assert "C99" not in cids
        assert "C55" not in cids
        assert len(response.citations) == 1

    def test_llm_context_formatting_sanitizes_metadata_and_uses_full_content(self):
        """Verify _format_llm_context sanitizes Windows paths/JSON headers and includes full content."""
        long_legal_text = (
            "This Criminal Petition is filed under Section 482 of Cr.P.C. by petitioner-accused No.2 "
            "seeking to quash the order dated 23.12.2023 passed in Crl.M.P.No.22 of 2023 in Criminal Appeal No.45 of 2022. "
            "The learned Special Judge dismissed the application without appreciating the material on record. "
            "Heard Sri C. Sharan Reddy, learned counsel for the petitioner and Sri S. Ganesh, learned Assistant Public Prosecutor. "
            "This Court finds that the impugned order suffers from legal infirmity and is liable to be set aside."
        )
        raw_chunk = (
            '{"_raw_storage_reference": "C:\\\\AK_NEWS\\\\TSHC\\\\2024\\\\CRLP_2785_2024.pdf", '
            '"_source_pk": 1282, "_source_schema": "rag", "_source_url": "https://indiankanoon.org/doc/121771458/"}\n\n'
            + long_legal_text
        )

        item = RAGSearchResultItem(
            chunk_id=3771,
            source_record_id=1282,
            chunk_text=raw_chunk,
            clean_excerpt=long_legal_text[:300],
            document_id="1282",
            case_id="CRLP 2785/2024",
            title="G. Balraj v. State of Telangana",
            source_url="https://indiankanoon.org/doc/121771458/",
            source_table="source_records",
            rank=1,
            lexical_score=15.0,
        )

        service = LegalAnswerService(settings=Settings(rag_retrieval_mode="lexical_ilike", rag_gemini_api_key="mock"))
        prompt, citation_map = service._format_llm_context(
            question="What relief is sought in Criminal Petition 2785 of 2024?",
            results=[item],
        )

        # Ingestion paths MUST NOT be in the prompt
        assert "C:\\AK_NEWS" not in prompt
        assert "_raw_storage_reference" not in prompt
        # Full content beyond 300 characters MUST be preserved for LLM reasoning
        assert "impugned order suffers from legal infirmity" in prompt
        assert citation_map["C1"].chunk_id == 3771

    def test_aggregate_context_budget_enforcement(self):
        """Verify context budget includes high-rank chunks and omits low-rank chunks when budget is exceeded."""
        chunk1_text = "Sentence one of chunk 1. " * 30  # ~750 chars
        chunk2_text = "Sentence two of chunk 2. " * 30  # ~750 chars
        chunk3_text = "Sentence three of chunk 3. " * 30  # ~810 chars

        item1 = RAGSearchResultItem(chunk_id=1, source_record_id=101, chunk_text=chunk1_text, rank=1, lexical_score=15.0)
        item2 = RAGSearchResultItem(chunk_id=2, source_record_id=102, chunk_text=chunk2_text, rank=2, lexical_score=12.0)
        item3 = RAGSearchResultItem(chunk_id=3, source_record_id=103, chunk_text=chunk3_text, rank=3, lexical_score=10.0)

        service = LegalAnswerService(settings=Settings(rag_retrieval_mode="lexical_ilike", rag_gemini_api_key="mock"))
        # Budget of 1200 chars allows chunk1 (~750) and sentence-truncated chunk2, but omits chunk3 completely
        context_res = service._format_llm_context(
            question="Legal issue?",
            results=[item1, item2, item3],
            max_context_chars=1200,
        )

        assert "C1" in context_res.citation_map
        assert "C2" in context_res.citation_map
        assert "C3" not in context_res.citation_map
        assert 3 in context_res.omitted_chunk_ids
        assert 1 in context_res.included_chunk_ids
        assert context_res.context_truncated is True
        assert "Sentence one of chunk 1" in context_res.prompt_context
        assert "[C1]" in context_res.prompt_context
        assert "[C2]" in context_res.prompt_context
        assert "[C3]" not in context_res.prompt_context
        # Confirm singleton service does NOT store request-specific mutable context attributes
        assert not hasattr(service, "last_omitted_chunk_ids")
        assert not hasattr(service, "last_included_chunk_ids")

    def test_concurrent_context_formatting_isolation(self):
        """Verify concurrent requests formatting different contexts remain completely isolated without shared state."""
        import threading

        service = LegalAnswerService(settings=Settings(rag_retrieval_mode="lexical_ilike", rag_gemini_api_key="mock"))

        # Request A data: chunks 101, 102
        chunk_a1 = RAGSearchResultItem(chunk_id=101, source_record_id=1, chunk_text="Context for Request A chunk 1. " * 30, rank=1, lexical_score=10.0)
        chunk_a2 = RAGSearchResultItem(chunk_id=102, source_record_id=1, chunk_text="Context for Request A chunk 2. " * 30, rank=2, lexical_score=8.0)

        # Request B data: chunks 201, 202
        chunk_b1 = RAGSearchResultItem(chunk_id=201, source_record_id=2, chunk_text="Context for Request B chunk 1. " * 30, rank=1, lexical_score=10.0)
        chunk_b2 = RAGSearchResultItem(chunk_id=202, source_record_id=2, chunk_text="Context for Request B chunk 2. " * 30, rank=2, lexical_score=8.0)

        results_a = None
        results_b = None

        def run_a():
            nonlocal results_a
            results_a = service._format_llm_context(
                question="Question A?",
                results=[chunk_a1, chunk_a2],
                max_context_chars=1000,
            )

        def run_b():
            nonlocal results_b
            results_b = service._format_llm_context(
                question="Question B?",
                results=[chunk_b1, chunk_b2],
                max_context_chars=1000,
            )

        t_a = threading.Thread(target=run_a)
        t_b = threading.Thread(target=run_b)
        t_a.start()
        t_b.start()
        t_a.join()
        t_b.join()

        assert results_a is not None
        assert results_b is not None

        # Verify Request A isolation
        assert results_a.included_chunk_ids == [101]
        assert results_a.omitted_chunk_ids == [102]
        assert "C1" in results_a.citation_map
        assert results_a.citation_map["C1"].chunk_id == 101
        assert "Request A" in results_a.prompt_context
        assert "Request B" not in results_a.prompt_context

        # Verify Request B isolation
        assert results_b.included_chunk_ids == [201]
        assert results_b.omitted_chunk_ids == [202]
        assert "C1" in results_b.citation_map
        assert results_b.citation_map["C1"].chunk_id == 201
        assert "Request B" in results_b.prompt_context
        assert "Request A" not in results_b.prompt_context

        # No shared state on singleton
        assert not hasattr(service, "last_included_chunk_ids")
        assert not hasattr(service, "last_omitted_chunk_ids")

    def test_rag_disabled_raises_error(self):
        """Verify service raises RAGDisabledError when RAG_RETRIEVAL_MODE is disabled."""
        settings = Settings(rag_retrieval_mode="disabled", rag_gemini_api_key="mock_key")
        service = LegalAnswerService(settings=settings)

        with pytest.raises(RAGDisabledError) as exc_info:
            service.generate_answer(LegalAnswerRequest(question="Test question"))
        assert "disabled in configuration" in str(exc_info.value).lower()

    def test_legacy_vector_mode_raises_error(self):
        """Verify service raises RAGModeError when RAG_RETRIEVAL_MODE is legacy_vector_diagnostic."""
        settings = Settings(rag_retrieval_mode="legacy_vector_diagnostic", rag_gemini_api_key="mock_key")
        service = LegalAnswerService(settings=settings)

        with pytest.raises(RAGModeError) as exc_info:
            service.generate_answer(LegalAnswerRequest(question="Test question"))
        assert "legacy_vector_diagnostic" in str(exc_info.value)

    def test_unconfigured_llm_raises_error(self):
        """Verify service raises LLMNotConfiguredError when neither key is provided."""
        settings = Settings(rag_retrieval_mode="lexical_ilike", rag_gemini_api_key="", openai_api_key="")
        service = LegalAnswerService(settings=settings)

        with pytest.raises(LLMNotConfiguredError) as exc_info:
            service.generate_answer(LegalAnswerRequest(question="Test question"))
        assert "requires an llm api key" in str(exc_info.value).lower()


class TestLegalAnswerAPIIntegration:
    """Integration tests for POST /api/v1/rag/answer endpoint."""

    @pytest.fixture
    def client(self):
        return TestClient(app)

    def test_api_answer_success(self, client, sample_chunk_items):
        """Verify successful answer generation returns 200 with complete LegalAnswerResponse."""
        mock_answer_svc = MagicMock(spec=LegalAnswerService)
        mock_response = LegalAnswerResponse(
            question="What are grounds for quashing an FIR?",
            answer="Under Section 482 CrPC, FIR can be quashed to prevent abuse of process [C1].",
            citations=[
                {
                    "citation_id": "C1",
                    "chunk_id": 101,
                    "document_id": "DOC-482",
                    "source_title": "State of Telangana v. Accused",
                    "source_url": "https://indiankanoon.org/doc/123456/",
                    "clean_excerpt": "Section 482 CrPC powers to quash FIR...",
                }
            ],
            retrieval_method="lexical_ilike",
            evidence_sufficient=True,
            disclaimer="Test legal disclaimer",
            execution_time_ms=250.0,
            retrieval_time_ms=100.0,
            llm_generation_time_ms=150.0,
        )
        mock_answer_svc.generate_answer.return_value = mock_response

        app.dependency_overrides[get_legal_answer_service] = lambda: mock_answer_svc

        try:
            response = client.post(
                "/api/v1/rag/answer",
                json={"question": "What are grounds for quashing an FIR?", "top_k": 3},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["question"] == "What are grounds for quashing an FIR?"
            assert "prevent abuse of process" in data["answer"]
            assert len(data["citations"]) == 1
            assert data["citations"][0]["citation_id"] == "C1"
            assert data["citations"][0]["source_url"] == "https://indiankanoon.org/doc/123456/"
            assert data["evidence_sufficient"] is True
            assert data["retrieval_method"] == "lexical_ilike"
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_api_answer_disabled_returns_503(self, client):
        """Verify disabled RAG retrieval returns 503 Service Unavailable."""
        mock_answer_svc = MagicMock(spec=LegalAnswerService)
        mock_answer_svc.generate_answer.side_effect = RAGDisabledError("RAG retrieval is disabled in configuration.")

        app.dependency_overrides[get_legal_answer_service] = lambda: mock_answer_svc

        try:
            response = client.post(
                "/api/v1/rag/answer",
                json={"question": "What are grounds for quashing an FIR?"},
            )
            assert response.status_code == 503
            assert "disabled in configuration" in response.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_api_answer_llm_timeout_returns_504(self, client):
        """Verify LLM timeout returns 504 Gateway Timeout."""
        mock_answer_svc = MagicMock(spec=LegalAnswerService)
        mock_answer_svc.generate_answer.side_effect = LLMTimeoutError("LLM provider request timed out")

        app.dependency_overrides[get_legal_answer_service] = lambda: mock_answer_svc

        try:
            response = client.post(
                "/api/v1/rag/answer",
                json={"question": "What are grounds for quashing an FIR?"},
            )
            assert response.status_code == 504
            assert "timed out" in response.json()["detail"].lower()
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_api_answer_llm_provider_error_returns_502(self, client):
        """Verify LLM provider error returns 502 Bad Gateway."""
        mock_answer_svc = MagicMock(spec=LegalAnswerService)
        mock_answer_svc.generate_answer.side_effect = LLMProviderError("Gemini returned 503 High Demand")

        app.dependency_overrides[get_legal_answer_service] = lambda: mock_answer_svc

        try:
            response = client.post(
                "/api/v1/rag/answer",
                json={"question": "What are grounds for quashing an FIR?"},
            )
            assert response.status_code == 502
            assert "provider error" in response.json()["detail"].lower()
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_api_answer_validation_too_short(self, client):
        """Verify question < 3 characters returns 422 Unprocessable Entity."""
        response = client.post("/api/v1/rag/answer", json={"question": "ab"})
        assert response.status_code == 422

    def test_api_answer_validation_too_long(self, client):
        """Verify question > 500 characters returns 422 Unprocessable Entity."""
        response = client.post("/api/v1/rag/answer", json={"question": "x" * 501})
        assert response.status_code == 422
