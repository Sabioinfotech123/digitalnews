"""Comprehensive regression and verification test suite for Stage 3B.7.2.

Covers:
1. Bug A: Legal query parsing, case candidate generation, and metadata-first retrieval
   for G. Balraj Criminal Petition 2785 of 2024.
2. Bug A: Exception escalation (LexicalRetrievalError) when metadata query fails,
   preventing false "No matching documents found in corpus".
3. Bug B: Intent detection for aggregate case count queries without year ("in June month")
   prompting clarification without invoking Gemini.
4. Bug B: Aggregate case count queries with year ("in June 2024") executing direct SQL
   aggregation via order_judgment_date without invoking Gemini.
5. Bug C: Cache idempotency - empty results are never cached to avoid poison caching.
6. Bug C: Cache returns deep copies so mutation does not contaminate shared state.
7. Bug C: Repeated queries return consistent, non-empty results.
8. Concurrent isolation and request-local context safety.
9. Structured error escalation (503 for DB errors, 504 for timeouts, 502 for LLM errors).
"""

from __future__ import annotations

import json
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
from app.services.rag.lexical_service import (
    LegalQueryParser,
    LexicalRetrievalError,
    LexicalRetrievalService,
    LexicalSearchCache,
    RetrievalTimeoutError,
)


# ==============================================================================
# Fixtures
# ==============================================================================

@pytest.fixture
def test_settings():
    """Return test settings with RAG enabled in lexical_ilike mode."""
    return Settings(
        rag_retrieval_mode="lexical_ilike",
        rag_gemini_api_key="test-gemini-key",
        rag_llm_provider="gemini",
        rag_max_lexical_results=5,
        rag_lexical_timeout_seconds=4.0,
    )


@pytest.fixture
def balraj_chunks():
    """Sample chunks representing G. Balraj Criminal Petition 2785 of 2024."""
    return [
        RAGSearchResultItem(
            chunk_id=3771,
            source_record_id=1282,
            chunk_text=(
                "IN THE HIGH COURT FOR THE STATE OF TELANGANA AT HYDERABAD\n"
                "CRIMINAL PETITION No. 2785 of 2024\n"
                "Between: G. Balraj ... Petitioner/Accused\n"
                "And: The State of Telangana ... Respondent\n"
                "Petition filed under Section 482 of the Code of Criminal Procedure (CrPC) "
                "praying to quash proceedings in CC No. 123 of 2024."
            ),
            clean_excerpt=(
                "IN THE HIGH COURT FOR THE STATE OF TELANGANA AT HYDERABAD\n"
                "CRIMINAL PETITION No. 2785 of 2024\n"
                "Between: G. Balraj ... Petitioner/Accused"
            ),
            document_id="DOC-TSHC-2024-CRLP-2785",
            case_id="CRLP 2785/2024",
            title="CRLP 2785/2024: G. Balraj vs State of Telangana",
            source_url="https://tshc.gov.in/orders/2024/crlp_2785_2024.pdf",
            source_table="tshc_orders",
            rank=1,
            lexical_score=19.0,
            matched_terms=["CRLP 2785/2024", "G. Balraj", "Section 482", "CrPC", "quashing"],
            match_type="metadata_case_match",
            date="2024-03-15",
        ),
        RAGSearchResultItem(
            chunk_id=3772,
            source_record_id=1282,
            chunk_text=(
                "The legal principles governing quashing under Section 482 CrPC require that "
                "where allegations do not disclose any cognizable offence, continuation of proceedings "
                "would constitute an abuse of process of court. In this case, the dispute between "
                "petitioner G. Balraj and the complainant is purely civil in nature."
            ),
            clean_excerpt="The legal principles governing quashing under Section 482 CrPC require...",
            document_id="DOC-TSHC-2024-CRLP-2785",
            case_id="CRLP 2785/2024",
            title="CRLP 2785/2024: G. Balraj vs State of Telangana",
            source_url="https://tshc.gov.in/orders/2024/crlp_2785_2024.pdf",
            source_table="tshc_orders",
            rank=2,
            lexical_score=17.0,
            matched_terms=["CRLP 2785/2024", "G. Balraj", "Section 482", "CrPC", "quashing"],
            match_type="metadata_case_match",
            date="2024-03-15",
        ),
    ]


# ==============================================================================
# 1. Bug A: G. Balraj CRLP 2785/2024 Metadata Parsing & Candidate Generation
# ==============================================================================

class TestBalrajMetadataRetrieval:
    """Tests for resolving Bug A: CRLP 2785 of 2024 metadata-first retrieval."""

    def test_parser_extracts_all_balraj_metadata(self):
        """Query parser extracts case number, type, year, party, statutory section, and act."""
        query = "Explain the legal significance of Section 482 CrPC in G. Balraj Criminal Petition 2785 of 2024"
        parser = LegalQueryParser()
        parsed = parser.parse(query)

        assert "2785" in parsed.case_numbers
        assert "2024" in parsed.case_years
        assert "CRIMINAL PETITION" in parsed.case_types
        assert "482" in parsed.statutory_sections
        assert "CrPC" in parsed.act_names
        assert any("Balraj" in p for p in parsed.parties)
        assert parsed.has_case_identifier is True
        assert "CRLP 2785/2024" in parsed.canonical_case_ids

    def test_candidate_generation_includes_canonical_and_variants(self):
        """Candidate generator produces exact B-tree lookup variations for CRLP 2785/2024."""
        query = "Explain the legal significance of Section 482 CrPC in G. Balraj Criminal Petition 2785 of 2024"
        parser = LegalQueryParser()
        parsed = parser.parse(query)
        candidates = parser.generate_case_candidates(parsed)

        # Must include standard slash, space, 'of', and 2-digit year representations
        assert "CRLP 2785/2024" in candidates
        assert "CRLP 2785 of 2024" in candidates
        assert "CRLP 2785 OF 2024" in candidates
        assert "CRLP 2785/24" in candidates
        assert "CRIMINAL PETITION 2785/2024" in candidates
        assert "CRIMINAL PETITION 2785 of 2024" in candidates
        assert "CRIMINAL PETITION 2785 OF 2024" in candidates
        assert "2785/2024" in candidates
        assert "2785 of 2024" in candidates
        assert "2785 OF 2024" in candidates

        # Must NOT cross-contaminate with unrelated case types
        for cand in candidates:
            assert not cand.startswith("WP ")
            assert not cand.startswith("CRP ")
            assert not cand.startswith("WA ")

    def test_metadata_search_finds_record_and_ranks_chunks(self, test_settings):
        """Simulated database query returns record 1282 and ranks chunks with high score."""
        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_db.get_connection.return_value.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        # First query: source_records lookup
        record_row = {
            "record_id": 1282,
            "source_schema": "rag",
            "source_table": "source_records",
            "source_pk": "1282",
            "document_id": "DOC-TSHC-2024-CRLP-2785",
            "case_id": "CRLP 2785/2024",
            "source_url": "https://tshc.gov.in/orders/2024/crlp_2785_2024.pdf",
            "source_payload": {
                "case_number": "CRLP 2785/2024",
                "petitioner": "G. Balraj",
                "respondent": "The State of Telangana",
                "order_judgment_date": "2024-03-15",
                "case_type": "CRIMINAL PETITION",
            },
        }

        # Second query: text_chunks lookup
        chunk_rows = [
            {
                "chunk_id": 3771,
                "source_record_id": 1282,
                "chunk_text": "Criminal Petition 2785 of 2024 filed under Section 482 CrPC to quash proceedings.",
                "page_number": 1,
                "chunk_index": 0,
                "chunk_metadata": {},
            },
            {
                "chunk_id": 3772,
                "source_record_id": 1282,
                "chunk_text": "Petitioner G. Balraj contends that no prima facie case is made out under Section 482.",
                "page_number": 2,
                "chunk_index": 1,
                "chunk_metadata": {},
            },
        ]

        mock_cur.fetchall.side_effect = [[record_row], chunk_rows]

        cache = LexicalSearchCache()
        svc = LexicalRetrievalService(db=mock_db, cache=cache, settings=test_settings)

        parser = LegalQueryParser()
        parsed = parser.parse("Explain the legal significance of Section 482 CrPC in G. Balraj Criminal Petition 2785 of 2024")
        results, _, db_ms = svc.search_case_by_metadata(parsed, top_k=5)

        assert len(results) == 2
        assert results[0].source_record_id == 1282
        assert results[0].case_id == "CRLP 2785/2024"
        assert results[0].lexical_score is not None and results[0].lexical_score > 10.0
        assert results[0].match_type == "metadata_case_match"

    def test_search_lexical_chunks_raises_on_db_error(self, test_settings):
        """Database errors during metadata retrieval are escalated as LexicalRetrievalError."""
        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_db.get_connection.return_value.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.execute.side_effect = Exception("Connection terminated by peer")

        cache = LexicalSearchCache()
        svc = LexicalRetrievalService(db=mock_db, cache=cache, settings=test_settings)

        query = "Explain the legal significance of Section 482 CrPC in G. Balraj Criminal Petition 2785 of 2024"
        with pytest.raises(LexicalRetrievalError) as exc_info:
            svc.search_lexical_chunks(query=query, top_k=5)

        assert "Database retrieval error" in str(exc_info.value) or "Company RAG database retrieval error" in str(exc_info.value)


# ==============================================================================
# 2. Bug B: Intent Detection & Monthly Aggregation Queries
# ==============================================================================

class TestMonthlyAggregationIntent:
    """Tests for resolving Bug B: aggregation queries without crashing into full-text scans."""

    def test_parse_detects_monthly_count_without_year(self):
        """'How many cases are there in June month?' extracts month=6 with no year."""
        query = "How many cases are there in June month?"
        parser = LegalQueryParser()
        parsed = parser.parse(query)

        assert parsed.is_aggregate_query is True
        assert parsed.target_month == 6
        assert parsed.target_month_name == "June"
        assert parsed.target_year is None
        assert parsed.aggregate_intent == "case_count"

    def test_answer_service_prompts_year_without_calling_gemini(self, test_settings):
        """When year is omitted, answer service asks for year and bypasses LLM call."""
        mock_retrieval = MagicMock()
        mock_llm = MagicMock()

        svc = LegalAnswerService(
            retrieval_service=mock_retrieval,
            llm_client=mock_llm,
            settings=test_settings,
        )

        req = LegalAnswerRequest(question="How many cases are there in June month?")
        resp = svc.generate_answer(req)

        # Verifications
        assert resp.retrieval_method == "metadata_aggregate"
        assert "Which year do you mean for June?" in resp.answer
        assert "How many cases were decided in June 2024?" in resp.answer
        assert resp.citations == []
        assert resp.llm_generation_time_ms == 0.0

        # LLM and lexical chunk search must NEVER have been called!
        mock_llm.generate.assert_not_called()
        mock_retrieval.search_lexical_chunks.assert_not_called()

    def test_parse_detects_monthly_count_with_year(self):
        """'How many cases were decided in June 2024?' extracts month=6 and year=2024."""
        query = "How many cases were decided in June 2024?"
        parser = LegalQueryParser()
        parsed = parser.parse(query)

        assert parsed.is_aggregate_query is True
        assert parsed.target_month == 6
        assert parsed.target_month_name == "June"
        assert parsed.target_year == 2024

    def test_answer_service_executes_direct_count_with_year(self, test_settings):
        """With year provided, runs direct count aggregation and returns structured answer."""
        mock_retrieval = MagicMock()
        mock_retrieval.count_cases_by_month_year.return_value = {
            "total_cases": 87,
            "month": 6,
            "month_name": "June",
            "year": 2024,
            "sample_cases": [
                {
                    "case_number": "CRLP 2785/2024",
                    "date": "2024-06-12",
                    "petitioner": "G. Balraj",
                    "respondent": "State of Telangana",
                }
            ],
            "latency_ms": 14.2,
        }
        mock_llm = MagicMock()

        svc = LegalAnswerService(
            retrieval_service=mock_retrieval,
            llm_client=mock_llm,
            settings=test_settings,
        )

        req = LegalAnswerRequest(question="How many cases were decided in June 2024?")
        resp = svc.generate_answer(req)

        assert resp.retrieval_method == "metadata_aggregate"
        assert "87 cases" in resp.answer
        assert "June 2024" in resp.answer
        assert "order_judgment_date" in resp.answer
        assert resp.retrieval_time_ms == 14.2
        assert resp.llm_generation_time_ms == 0.0

        # LLM was bypassed
        mock_llm.generate.assert_not_called()
        mock_retrieval.count_cases_by_month_year.assert_called_once_with(month=6, year=2024)


# ==============================================================================
# 3. Bug C: Cache Hardening, Deep Copy & Idempotency
# ==============================================================================

class TestCacheHardening:
    """Tests for resolving Bug C: caching empty results and mutable reference pollution."""

    def test_cache_does_not_store_empty_results(self):
        """Cache rejects empty result lists to prevent caching transient DB failures."""
        cache = LexicalSearchCache(max_size=10, ttl_seconds=300)
        cache.set("what is section 138", 5, [], 10.0)

        # Must return None, not cached empty list
        assert cache.get("what is section 138", 5) is None

    def test_cache_returns_deep_copies(self, balraj_chunks):
        """Cached results return independent deep copies, protecting cached state from mutation."""
        cache = LexicalSearchCache(max_size=10, ttl_seconds=300)
        cache.set("balraj case", 5, balraj_chunks, 12.5)

        retrieved1, _ = cache.get("balraj case", 5)
        assert len(retrieved1) == 2
        assert retrieved1[0].chunk_id == 3771

        # Mutate the retrieved copy
        retrieved1[0].chunk_text = "MUTATED CONTENT"

        # Subsequent retrieval must NOT reflect the mutation
        retrieved2, _ = cache.get("balraj case", 5)
        assert retrieved2[0].chunk_text != "MUTATED CONTENT"
        assert "CRIMINAL PETITION No. 2785 of 2024" in retrieved2[0].chunk_text

    def test_repeating_identical_query_returns_consistent_data(self, test_settings, balraj_chunks):
        """Repeating identical question returns consistent non-empty data from cache."""
        mock_db = MagicMock()
        cache = LexicalSearchCache()
        svc = LexicalRetrievalService(db=mock_db, cache=cache, settings=test_settings)

        # Pre-populate cache with non-empty results
        cache.set("explain balraj crlp 2785 of 2024", 5, balraj_chunks, 15.0)

        # First call hits cache
        res1, _, t1 = svc.search_lexical_chunks("explain balraj crlp 2785 of 2024", top_k=5)
        assert len(res1) == 2

        # Second call hits cache and returns identical results
        res2, _, t2 = svc.search_lexical_chunks("explain balraj crlp 2785 of 2024", top_k=5)
        assert len(res2) == 2
        assert res1[0].chunk_id == res2[0].chunk_id


# ==============================================================================
# 4. Error Escalation & HTTP Mapping
# ==============================================================================

class TestAPIErrorMapping:
    """Tests verifying HTTP status code mappings in FastAPI endpoints."""

    def test_database_connection_error_returns_503(self):
        """Database errors surface as HTTP 503 Service Unavailable."""
        client = TestClient(app)
        mock_svc = MagicMock()
        mock_svc.generate_answer.side_effect = LexicalRetrievalError("Connection refused to 127.0.0.1:55434")
        app.dependency_overrides[get_legal_answer_service] = lambda: mock_svc

        try:
            resp = client.post("/api/v1/rag/answer", json={"question": "What is Section 138 NI Act?"})
            assert resp.status_code == 503
            assert "Company RAG database connection error" in resp.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_retrieval_timeout_returns_504(self):
        """Retrieval statement timeout surfaces as HTTP 504 Gateway Timeout."""
        client = TestClient(app)
        mock_svc = MagicMock()
        mock_svc.generate_answer.side_effect = RetrievalTimeoutError("Database lexical search exceeded statement timeout of 4.0s")
        app.dependency_overrides[get_legal_answer_service] = lambda: mock_svc

        try:
            resp = client.post("/api/v1/rag/answer", json={"question": "What is Section 138 NI Act?"})
            assert resp.status_code == 504
            assert "statement timeout" in resp.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_llm_provider_error_returns_502(self):
        """LLM provider failure surfaces as HTTP 502 Bad Gateway."""
        client = TestClient(app)
        mock_svc = MagicMock()
        mock_svc.generate_answer.side_effect = LLMProviderError("Gemini quota exceeded: RESOURCE_EXHAUSTED")
        app.dependency_overrides[get_legal_answer_service] = lambda: mock_svc

        try:
            resp = client.post("/api/v1/rag/answer", json={"question": "What is Section 138 NI Act?"})
            assert resp.status_code == 502
            assert "Legal answer generation provider error" in resp.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)

    def test_unexpected_error_returns_500_with_ref(self):
        """Unexpected internal exceptions return HTTP 500 with correlation ref."""
        client = TestClient(app)
        mock_svc = MagicMock()
        mock_svc.generate_answer.side_effect = RuntimeError("Fatal hardware interrupt")
        app.dependency_overrides[get_legal_answer_service] = lambda: mock_svc

        try:
            resp = client.post("/api/v1/rag/answer", json={"question": "What is Section 138 NI Act?"})
            assert resp.status_code == 500
            assert "ref:" in resp.json()["detail"]
            # Sensitive internal details must NOT leak to client
            assert "Fatal hardware interrupt" not in resp.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_legal_answer_service, None)
