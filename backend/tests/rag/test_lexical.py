"""Comprehensive unit and integration tests for read-only legal lexical retrieval.

Covers:
- LegalQueryParser (statutory sections, act names, procedures, stopwords, wildcard escaping, length limit).
- LexicalSearchCache (cache hit, miss, TTL expiration, capacity eviction).
- LexicalRetrievalService (explainable scoring, ranking tiebreaker, statement timeout, concurrency control).
- API Route Dispatch (disabled -> 503, legacy_vector_diagnostic -> vector + warning, lexical_ilike -> lexical).
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.rag import RAGSearchResultItem
from app.services.rag.lexical_service import (
    LegalQueryParser,
    LexicalRetrievalError,
    LexicalRetrievalService,
    LexicalSearchCache,
    ParsedLegalQuery,
    RetrievalTimeoutError,
    get_lexical_retrieval_service,
)
from app.services.rag.retrieval_service import (
    RetrievalServiceError,
    VectorRetrievalService,
    get_retrieval_service,
)


# ==============================================================================
# 1. LegalQueryParser Tests
# ==============================================================================

class TestLegalQueryParser:
    """Unit tests for LegalQueryParser extraction and sanitization."""

    def setup_method(self):
        self.parser = LegalQueryParser()

    def test_extract_statutory_sections(self):
        """Verify extraction of statutory sections with different prefixes."""
        queries = [
            ("quashing petition under section 482 CrPC", ["482"]),
            ("charges under Sec. 498A and 302 IPC", ["498A", "302"]),
            ("dishonour of cheque under section 138 of NI Act", ["138"]),
            ("maintenance petition under sec 125 crpc", ["125"]),
            ("land acquisition compensation under Section 24(2)", ["24"]),
        ]
        for q, expected_sections in queries:
            parsed = self.parser.parse(q)
            for sec in expected_sections:
                assert any(sec in s for s in parsed.statutory_sections), f"Failed to extract section {sec} from '{q}'"

    def test_extract_act_names(self):
        """Verify recognition of legal acts and code names."""
        parsed_ipc = self.parser.parse("quashing FIR under 498A Indian Penal Code")
        assert "IPC" in parsed_ipc.act_names

        parsed_crpc = self.parser.parse("bail application under Code of Criminal Procedure")
        assert "CrPC" in parsed_crpc.act_names

        parsed_ni = self.parser.parse("cheque bounce negotiable instruments act")
        assert "Negotiable Instruments Act" in parsed_ni.act_names

        parsed_la = self.parser.parse("land acquisition rehabilitation compensation")
        assert "Land Acquisition Act" in parsed_la.act_names

        parsed_ghmc = self.parser.parse("unauthorized construction GHMC municipal act demolition")
        assert "GHMC Act" in parsed_ghmc.act_names

    def test_extract_legal_procedures_and_remedies(self):
        """Verify extraction of legal procedures, remedies, and bail types."""
        parsed = self.parser.parse("anticipatory bail petition in matrimonial dispute")
        assert "anticipatory bail" in parsed.remedies

        parsed_quash = self.parser.parse("quashing of criminal proceedings and FIR")
        assert "quashing" in parsed_quash.remedies

        parsed_demo = self.parser.parse("demolition notice injunction illegal construction")
        assert "demolition" in parsed_demo.remedies

        parsed_comp = self.parser.parse("compassionate appointment rejection in government service")
        assert "compassionate appointment" in parsed_comp.remedies

    def test_wildcard_escaping(self):
        """Verify that raw SQL wildcard characters (% and _) are properly escaped."""
        raw_query = "100% compensation under section_482 for 50% loss"
        parsed = self.parser.parse(raw_query)

        # Ensure no search pattern contains unescaped % or _ from user input
        for pattern in parsed.search_patterns:
            # Strip the surrounding % added by the ILIKE builder
            inner = pattern[1:-1]
            assert "100%" not in inner
            assert "\\%" in inner or "%" not in inner
            assert "\\_" in inner or "_" not in inner

    def test_stopword_filtering(self):
        """Verify that legal stopwords and generic English words are filtered out."""
        query = "what is the procedure to file for quashing under section 482"
        parsed = self.parser.parse(query)

        assert "what" not in parsed.keywords
        assert "is" not in parsed.keywords
        assert "the" not in parsed.keywords
        assert "procedure" not in parsed.keywords
        assert "to" not in parsed.keywords
        assert "file" not in parsed.keywords

    def test_case_identifier_extraction_and_no_statutory_false_positive(self):
        """Verify case type, number, year, party are extracted and NOT treated as sections."""
        query = "G. Balraj Criminal Petition 2785 of 2024"
        parsed = self.parser.parse(query)

        assert "CRIMINAL PETITION" in parsed.case_types
        assert "2785" in parsed.case_numbers
        assert "2024" in parsed.case_years
        assert "CRLP 2785/2024" in parsed.canonical_case_ids
        assert any("balraj" in p.lower() for p in parsed.parties)
        # Crucial: 2785 and 2024 MUST NOT be classified as statutory sections!
        assert len(parsed.statutory_sections) == 0
        assert parsed.has_case_identifier is True

    def test_case_and_party_variations(self):
        """Verify extraction across multiple standard Indian court case formats."""
        variations = [
            ("W.P. No. 12345 of 2023", "WRIT PETITION", "12345", "2023", "WP 12345/2023"),
            ("Crl.P. 5432 of 2022", "CRIMINAL PETITION", "5432", "2022", "CRLP 5432/2022"),
            ("Civil Revision Petition 100/2021", "CIVIL REVISION PETITION", "100", "2021", "CRP 100/2021"),
            ("Writ Appeal 45 of 2020", "WRIT APPEAL", "45", "2020", "WA 45/2020"),
        ]
        for q, expected_type, expected_num, expected_year, expected_canon in variations:
            parsed = self.parser.parse(q)
            assert expected_type in parsed.case_types
            assert expected_num in parsed.case_numbers
            assert expected_year in parsed.case_years
            assert expected_canon in parsed.canonical_case_ids
            assert parsed.has_case_identifier is True

    def test_legal_text_sanitizer_removes_ingestion_artifacts(self):
        """Verify LegalTextSanitizer deterministic removal of ingestion headers and Windows paths."""
        from app.services.rag.lexical_service import LegalTextSanitizer

        raw_with_windows_path = (
            '{"_raw_storage_reference": "C:\\\\AK_NEWS\\\\TSHC\\\\2024\\\\CRLP_2785_2024.pdf", '
            '"_source_pk": 1282, "_source_schema": "rag", "_source_url": "https://indiankanoon.org/doc/121771458/"}\n\n'
            'This Criminal Petition is filed under Section 482 of Cr.P.C. by petitioner-accused No.2.'
        )
        cleaned = LegalTextSanitizer.sanitize(raw_with_windows_path)
        assert "C:\\AK_NEWS" not in cleaned
        assert "_raw_storage_reference" not in cleaned
        assert cleaned.startswith("This Criminal Petition is filed under Section 482")

        # Test unclosed ingestion metadata header
        unclosed = (
            '{"_source_pk": 9999, "_raw_storage_reference": "D:\\\\files\\\\judgment.pdf"\n\n'
            'HONOURABLE SRI JUSTICE K.LAKSHMAN\n'
            'ORDER: Heard learned counsel.'
        )
        cleaned_unclosed = LegalTextSanitizer.sanitize(unclosed)
        assert "_source_pk" not in cleaned_unclosed
        assert "HONOURABLE SRI JUSTICE" in cleaned_unclosed

        # Test clean text remains untouched
        clean_text = "HONOURABLE SRI JUSTICE K.LAKSHMAN\nORDER: Heard learned counsel."
        assert LegalTextSanitizer.sanitize(clean_text) == clean_text

        # Test empty or None
        assert LegalTextSanitizer.sanitize("") == ""
        assert LegalTextSanitizer.sanitize(None) == ""

    def test_max_query_length_truncation(self):
        """Verify queries exceeding max_length are safely truncated."""
        long_query = "section 482 " + ("extra words " * 200)
        parsed = self.parser.parse(long_query, max_length=100)
        assert len(parsed.raw_query) == 100
        assert "482" in parsed.statutory_sections

    def test_statutory_patterns_section_138_ni_act_excludes_enactment_year(self):
        """Verify Question A: enactment year 1881 is strictly excluded from patterns and keywords."""
        query = "What is Section 138 of the Negotiable Instruments Act, 1881?"
        parsed = self.parser.parse(query)

        assert parsed.statutory_sections == ["138"]
        assert "Negotiable Instruments Act" in parsed.act_names
        assert parsed.search_patterns == ["%138%", "%Negotiable Instruments%"]
        assert "1881" not in parsed.keywords
        assert not any("1881" in p for p in parsed.search_patterns)

    def test_statutory_patterns_section_482_crpc_quashing_excludes_conversational_meta_words(self):
        """Verify Question D: meta-words like 'essential', 'grounds', 'proceedings' are filtered out."""
        query = "What are the essential grounds for quashing proceedings under Section 482 CrPC?"
        parsed = self.parser.parse(query)

        assert parsed.statutory_sections == ["482"]
        assert "CrPC" in parsed.act_names
        assert "quashing" in parsed.remedies
        assert parsed.search_patterns == ["%482%", "%CrPC%", "%quash%"]
        assert "essential" not in parsed.keywords
        assert "grounds" not in parsed.keywords
        assert "proceedings" not in parsed.keywords
        assert not any("essential" in p for p in parsed.search_patterns)

    def test_statutory_patterns_section_138_ni_act_short_excludes_enactment_year(self):
        """Verify Question 4: Section 138 NI Act, 1881 excludes enactment year 1881."""
        query = "Section 138 NI Act, 1881"
        parsed = self.parser.parse(query)

        assert parsed.statutory_sections == ["138"]
        assert "Negotiable Instruments Act" in parsed.act_names
        assert parsed.search_patterns == ["%138%", "%Negotiable Instruments%"]
        assert "1881" not in parsed.keywords
        assert not any("1881" in p for p in parsed.search_patterns)

    def test_statutory_patterns_cheque_dishonour_excludes_essentials(self):
        """Verify cheque dishonour query excludes 'essentials' and targets Section 138, cheque, dishonour."""
        query = "What are the essentials of cheque dishonour under Section 138?"
        parsed = self.parser.parse(query)

        assert parsed.statutory_sections == ["138"]
        assert "essentials" not in parsed.keywords
        assert not any("essentials" in p for p in parsed.search_patterns)
        assert "%138%" in parsed.search_patterns
        assert any("dishonour" in p for p in parsed.search_patterns)
        assert any("cheque" in p for p in parsed.search_patterns)


# ==============================================================================
# 2. LexicalSearchCache Tests
# ==============================================================================

class TestLexicalSearchCache:
    """Unit tests for the thread-safe LexicalSearchCache."""

    def test_cache_hit_and_miss(self):
        """Verify cache returns stored value for identical query and top_k."""
        cache = LexicalSearchCache(max_size=10, ttl_seconds=60)
        item = RAGSearchResultItem(
            chunk_id=1,
            source_record_id=10,
            chunk_text="Test chunk text",
            lexical_score=5.0,
        )

        assert cache.get("section 482 quashing", 5) is None

        cache.set("section 482 quashing", 5, [item], 12.5)
        cached = cache.get("section 482 quashing", 5)
        assert cached is not None
        results, latency = cached
        assert len(results) == 1
        assert results[0].chunk_id == 1
        assert latency == 12.5

    def test_cache_ttl_expiration(self):
        """Verify entries expire and return None after TTL."""
        cache = LexicalSearchCache(max_size=10, ttl_seconds=0.05)  # 50ms TTL
        item = RAGSearchResultItem(chunk_id=1, source_record_id=10, chunk_text="Text")
        cache.set("query", 5, [item], 10.0)

        # Immediate get succeeds
        assert cache.get("query", 5) is not None

        # Wait for TTL to pass
        time.sleep(0.08)
        assert cache.get("query", 5) is None

    def test_cache_capacity_eviction(self):
        """Verify least recently added entry is evicted when max_size is exceeded."""
        cache = LexicalSearchCache(max_size=2, ttl_seconds=60)
        item = RAGSearchResultItem(chunk_id=1, source_record_id=10, chunk_text="Text")

        cache.set("query1", 5, [item], 10.0)
        time.sleep(0.01)
        cache.set("query2", 5, [item], 10.0)
        time.sleep(0.01)
        # Adding 3rd item should evict query1
        cache.set("query3", 5, [item], 10.0)

        assert cache.get("query1", 5) is None
        assert cache.get("query2", 5) is not None
        assert cache.get("query3", 5) is not None


# ==============================================================================
# 3. LexicalRetrievalService Unit Tests
# ==============================================================================

class TestLexicalRetrievalService:
    """Unit tests for candidate scoring, ranking, tiebreaking, and timeouts."""

    def test_normalize_chunk_text_strips_json(self):
        """Verify unclosed JSON metadata prefix is stripped from chunk text."""
        raw = '{"source": "tshc", "date": "2024-01-01"\n\nThis is the clean legal judgment text.'
        clean = LexicalRetrievalService.normalize_chunk_text(raw)
        assert clean == "This is the clean legal judgment text."

        normal = "Standard legal judgment without JSON prefix."
        assert LexicalRetrievalService.normalize_chunk_text(normal) == normal

    def test_candidate_scoring_and_classification(self):
        """Verify statutory phrase and section matches yield expected scores and classifications."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("quashing under section 482 CrPC")

        row_strong = {
            "chunk_text": "The petitioner filed criminal petition under Section 482 of CrPC seeking quashing of FIR.",
        }
        score, match_type, terms, excerpt = service._score_and_rank_candidate(row_strong, parsed)

        # Section 482 (+4.0) + CrPC (+3.0) + quashing (+3.0) + density (+2.0) = 12.0
        assert score >= 10.0
        assert match_type == "statutory_phrase"
        assert "Section 482" in terms
        assert "CrPC" in terms
        assert "quashing" in terms
        assert excerpt.startswith("The petitioner filed")

    def test_deterministic_tiebreaker_sorting(self):
        """Verify deterministic ranking: score DESC, chunk_id ASC."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("section 482 CrPC quashing")

        mock_rows = [
            {"chunk_id": 200, "source_record_id": 1, "chunk_text": "Mention of Section 482 here.", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 100, "source_record_id": 2, "chunk_text": "Mention of Section 482 here.", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 300, "source_record_id": 3, "chunk_text": "Section 482 with extra CrPC and quashing.", "source_payload": None, "chunk_metadata": None},
        ]

        scored = []
        for r in mock_rows:
            sc, mt, mt_terms, exc = service._score_and_rank_candidate(r, parsed)
            scored.append({"row": r, "score": sc, "match_type": mt, "matched_terms": mt_terms, "clean_excerpt": exc})

        scored.sort(key=lambda x: (x["score"], -x["row"]["chunk_id"]), reverse=True)

        # chunk 300 has highest score
        assert scored[0]["row"]["chunk_id"] == 300
        # chunk 100 and chunk 200 tie on score, so chunk_id 100 must come before 200 (ASC)
        assert scored[1]["row"]["chunk_id"] == 100
        assert scored[2]["row"]["chunk_id"] == 200

    def test_statement_timeout_raises_retrieval_timeout_error(self):
        """Verify PostgreSQL statement timeout raises RetrievalTimeoutError and resets timeout."""
        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()

        # Simulate statement timeout error
        mock_cur.execute.side_effect = [
            None,  # SET statement_timeout
            Exception("canceling statement due to statement timeout"),  # query execution
            None,  # RESET statement_timeout in finally
        ]
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_db.get_connection.return_value.__enter__.return_value = mock_conn

        service = LexicalRetrievalService(db=mock_db, cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        with pytest.raises(RetrievalTimeoutError) as exc_info:
            service.search_lexical_chunks("quashing section 482", top_k=5)

        assert "statement timeout" in str(exc_info.value).lower()
        # Verify RESET statement_timeout was executed
        assert any("RESET statement_timeout" in str(call) for call in mock_cur.execute.call_args_list)

    def test_concurrency_semaphore_limits_parallel_scans(self):
        """Verify acquiring lock blocks or rejects secondary concurrent lexical scan."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        # Acquire the semaphore to simulate active scan
        service._concurrency_lock.acquire()
        try:
            # A concurrent search should time out acquiring the semaphore
            with patch.object(service.settings, "rag_lexical_timeout_seconds", 0.05):
                with pytest.raises(RetrievalTimeoutError) as exc_info:
                    service.search_lexical_chunks("section 138 negotiable instruments", top_k=5)
                assert "already in progress" in str(exc_info.value).lower()
        finally:
            service._concurrency_lock.release()

    def test_empty_query_patterns_returns_empty_results(self):
        """Verify queries with no recognizable search terms return empty list immediately."""
        mock_db = MagicMock()
        service = LexicalRetrievalService(db=mock_db, cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        results, emb_time, db_time = service.search_lexical_chunks("what is the", top_k=5)
        assert results == []
        assert emb_time == 0.0
        assert db_time == 0.0
        mock_db.get_connection.assert_not_called()

    def test_document_diversity_capping_limits_per_record_chunks(self):
        """Verify candidate selection caps at max 2 chunks per record initially to diversify sources."""
        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()

        # Provide 4 chunks from record 10, 2 chunks from record 20, 2 chunks from record 30
        mock_raw_rows = [
            {"chunk_id": 1, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act details 1", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 2, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act details 2", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 3, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act details 3", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 4, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act details 4", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 5, "source_record_id": 20, "chunk_text": "Section 138 Negotiable Instruments Act details 5", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 6, "source_record_id": 20, "chunk_text": "Section 138 Negotiable Instruments Act details 6", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 7, "source_record_id": 30, "chunk_text": "Section 138 Negotiable Instruments Act details 7", "source_payload": None, "chunk_metadata": None},
        ]

        mock_cur.fetchall.return_value = mock_raw_rows
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_db.get_connection.return_value.__enter__.return_value = mock_conn

        service = LexicalRetrievalService(db=mock_db, cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        # Request top_k = 4
        results, _, _ = service.search_lexical_chunks("Section 138 Negotiable Instruments", top_k=4)

        assert len(results) == 4
        # Record 10 should have exactly 2 chunks (not 4), and Record 20 should have 2 chunks
        rec10_chunks = [r for r in results if r.source_record_id == 10]
        rec20_chunks = [r for r in results if r.source_record_id == 20]
        assert len(rec10_chunks) == 2
        assert len(rec20_chunks) == 2

    def test_document_diversity_fallback_when_fewer_records_available(self):
        """Verify fallback pass fills requested top_k from same record if not enough distinct records exist."""
        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()

        # Only record 10 has 4 chunks
        mock_raw_rows = [
            {"chunk_id": 1, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act 1", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 2, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act 2", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 3, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act 3", "source_payload": None, "chunk_metadata": None},
            {"chunk_id": 4, "source_record_id": 10, "chunk_text": "Section 138 Negotiable Instruments Act 4", "source_payload": None, "chunk_metadata": None},
        ]

        mock_cur.fetchall.return_value = mock_raw_rows
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_db.get_connection.return_value.__enter__.return_value = mock_conn

        service = LexicalRetrievalService(db=mock_db, cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        results, _, _ = service.search_lexical_chunks("Section 138 Negotiable Instruments", top_k=4)

        # All 4 chunks are returned via fallback
        assert len(results) == 4
        assert all(r.source_record_id == 10 for r in results)


# ==============================================================================
# 4. API Route Dispatch Tests
# ==============================================================================

class TestRAGSearchAPIDispatch:
    """Integration tests for /api/v1/rag/search retrieval mode dispatch."""

    @pytest.fixture
    def client(self):
        return TestClient(app)

    def test_api_mode_disabled_returns_503(self, client):
        """Verify requests with mode='disabled' return 503 Service Unavailable."""
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="disabled")
        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "quashing section 482", "mode": "disabled"},
            )
            assert response.status_code == 503
            assert "disabled in configuration" in response.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_settings, None)

    def test_api_client_override_cannot_bypass_disabled_setting(self, client):
        """Verify that when server RAG is disabled, client cannot bypass via mode override."""
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="disabled")
        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "quashing section 482", "mode": "lexical_ilike"},
            )
            assert response.status_code == 503
            assert "disabled in configuration" in response.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_settings, None)

    def test_api_mode_default_disabled_returns_503(self, client):
        """Verify request without explicit mode returns 503 when setting is disabled."""
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="disabled")
        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "quashing section 482"},
            )
            assert response.status_code == 503
            assert "disabled in configuration" in response.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_settings, None)

    def test_api_mode_invalid_returns_422(self, client):
        """Verify invalid retrieval mode returns 422 Unprocessable Entity when RAG is enabled."""
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="lexical_ilike")
        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "quashing section 482", "mode": "magic_vector_mode"},
            )
            assert response.status_code == 422
            assert "Unsupported retrieval mode" in response.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_settings, None)

    def test_api_mode_legacy_vector_diagnostic_returns_warning(self, client):
        """Verify legacy_vector_diagnostic returns vector results with diagnostic warning."""
        mock_retrieval_svc = MagicMock()
        mock_item = RAGSearchResultItem(
            chunk_id=101,
            source_record_id=202,
            chunk_text="Diagnostic vector search chunk",
            similarity_score=0.12,
            distance=0.88,
        )
        mock_retrieval_svc.search.return_value = ([mock_item], 15.0, 20.0)

        app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="lexical_ilike")

        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "quashing section 482", "mode": "legacy_vector_diagnostic"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["retrieval_method"] == "legacy_vector_diagnostic"
            assert data["warning"] is not None
            assert "statistically incompatible" in data["warning"]
            assert len(data["results"]) == 1
            assert data["results"][0]["similarity_score"] == 0.12
        finally:
            app.dependency_overrides.pop(get_retrieval_service, None)
            app.dependency_overrides.pop(get_settings, None)

    def test_api_mode_lexical_ilike_dispatches_correctly(self, client):
        """Verify lexical_ilike dispatches to search_lexical_chunks and populates matched terms."""
        mock_retrieval_svc = MagicMock()
        mock_item = RAGSearchResultItem(
            chunk_id=505,
            source_record_id=606,
            chunk_text="Judgment regarding Section 482 CrPC quashing",
            lexical_score=11.0,
            match_type="statutory_phrase",
            matched_terms=["Section 482", "CrPC", "quashing"],
            clean_excerpt="Judgment regarding Section 482 CrPC quashing",
            rank=1,
            source_table="judgments",
            source_schema="tshc",
        )
        mock_retrieval_svc.search_lexical_chunks.return_value = ([mock_item], 0.0, 450.0)

        app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="lexical_ilike")

        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "quashing under section 482 CrPC", "mode": "lexical_ilike"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["retrieval_method"] == "lexical_ilike"
            assert data["warning"] is None
            assert "Section 482" in data["matched_query_terms"]
            assert len(data["results"]) == 1
            res = data["results"][0]
            assert res["chunk_id"] == 505
            assert res["lexical_score"] == 11.0
            assert res["match_type"] == "statutory_phrase"
            assert res["rank"] == 1
            assert res["similarity_score"] is None
        finally:
            app.dependency_overrides.pop(get_retrieval_service, None)
            app.dependency_overrides.pop(get_settings, None)

    def test_api_top_k_capped_warning_in_lexical_mode(self, client):
        """Verify requesting top_k > rag_max_lexical_results returns explanatory warning."""
        mock_retrieval_svc = MagicMock()
        mock_retrieval_svc.search_lexical_chunks.return_value = ([], 0.0, 50.0)

        app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc
        app.dependency_overrides[get_settings] = lambda: Settings(
            rag_retrieval_mode="lexical_ilike",
            rag_max_lexical_results=5,
        )

        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "land acquisition compensation", "top_k": 20},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["warning"] is not None
            assert "capped at server lexical limit" in data["warning"]
            assert "5" in data["warning"]
        finally:
            app.dependency_overrides.pop(get_retrieval_service, None)
            app.dependency_overrides.pop(get_settings, None)

    def test_api_lexical_timeout_returns_504(self, client):
        """Verify statement timeout during lexical search returns 504 Gateway Timeout."""
        mock_retrieval_svc = MagicMock()
        mock_retrieval_svc.search_lexical_chunks.side_effect = RetrievalTimeoutError(
            "Database lexical search exceeded statement timeout of 4.0s."
        )

        app.dependency_overrides[get_retrieval_service] = lambda: mock_retrieval_svc
        app.dependency_overrides[get_settings] = lambda: Settings(rag_retrieval_mode="lexical_ilike")

        try:
            response = client.post(
                "/api/v1/rag/search",
                json={"query": "complex slow query", "top_k": 5},
            )
            assert response.status_code == 504
            assert "statement timeout" in response.json()["detail"].lower()
        finally:
            app.dependency_overrides.pop(get_retrieval_service, None)
            app.dependency_overrides.pop(get_settings, None)


# ==============================================================================
# 5. Metadata-First Case Retrieval Tests
# ==============================================================================

class TestMetadataFirstRetrieval:
    """Unit tests for metadata-first case resolution using source_records."""

    def test_search_case_by_metadata_finds_record_and_chunks(self):
        """Verify metadata search identifies record and retrieves all associated chunks."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("G. Balraj Criminal Petition 2785 of 2024")

        mock_record_rows = [
            {
                "record_id": 1282,
                "document_id": "1282",
                "case_id": "CRLP 2785/2024",
                "source_url": "https://indiankanoon.org/doc/121771458/",
                "source_payload": {
                    "case_number": "CRLP 2785/2024",
                    "petitioner": "G. Balraj",
                    "respondent": "State of Telangana",
                },
                "source_schema": "rag",
                "source_table": "source_records",
            }
        ]
        mock_chunk_rows = [
            {
                "chunk_id": 3771,
                "source_record_id": 1282,
                "chunk_index": 0,
                "chunk_text": (
                    '{"_raw_storage_reference": "C:\\\\AK_NEWS\\\\test.pdf"}\n\n'
                    'This Criminal Petition is filed under Section 482 of Cr.P.C. by petitioner-accused No.2 G. Balraj.'
                ),
                "page_number": 1,
                "chunk_metadata": {"section": "482"},
            },
            {
                "chunk_id": 3772,
                "source_record_id": 1282,
                "chunk_index": 1,
                "chunk_text": "Heard Sri C. Sharan Reddy, learned counsel for the petitioner.",
                "page_number": 1,
                "chunk_metadata": {},
            },
        ]

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.side_effect = [mock_record_rows, mock_chunk_rows]

        with patch.object(service.db, "get_connection") as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn

            results, _, _ = service.search_case_by_metadata(parsed, top_k=5)

            assert len(results) == 2
            first = results[0]
            assert first.chunk_id == 3771
            assert first.source_record_id == 1282
            assert first.case_id == "CRLP 2785/2024"
            assert first.match_type == "metadata_case_match"
            assert "C:\\AK_NEWS" not in first.clean_excerpt
            assert first.clean_excerpt.startswith("This Criminal Petition is filed under Section 482")
            assert first.source_url == "https://indiankanoon.org/doc/121771458/"
            assert "G. Balraj" in first.title

    def test_search_lexical_chunks_dispatches_to_metadata_first(self):
        """Verify search_lexical_chunks routes queries with case identifiers to metadata search."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        with patch.object(service, "search_case_by_metadata") as mock_meta_search:
            mock_item = RAGSearchResultItem(
                chunk_id=3771,
                source_record_id=1282,
                chunk_text="G. Balraj case judgment chunk",
                lexical_score=15.0,
                case_id="CRLP 2785/2024",
                rank=1,
            )
            mock_meta_search.return_value = ([mock_item], 0.0, 50.0)

            results, cache_hit, latency = service.search_lexical_chunks(
                query="G. Balraj Criminal Petition 2785 of 2024",
                top_k=5,
            )

            assert mock_meta_search.called
            assert len(results) == 1
            assert results[0].chunk_id == 3771
            assert results[0].case_id == "CRLP 2785/2024"

    def test_case_candidate_generation_and_no_type_cross_contamination(self):
        """Verify candidate generation produces all canonical representations without cross-type bleed."""
        parser = LegalQueryParser()
        crlp_parsed = parser.parse("Criminal Petition No. 2785 of 2024")
        crlp_cands = parser.generate_case_candidates(crlp_parsed)

        # Expected Criminal Petition variants
        assert "CRLP 2785/2024" in crlp_cands
        assert "CRLP/2785/2024" in crlp_cands
        assert "CRLP 2785 of 2024" in crlp_cands
        assert "Crl.P. No. 2785 of 2024" in crlp_cands
        assert "Criminal Petition No. 2785 of 2024" in crlp_cands
        assert "2785/2024" in crlp_cands

        # Crucial: WP or CRP prefixes must NEVER appear for a Criminal Petition!
        assert not any("WP" in c for c in crlp_cands)
        assert not any("CRP" in c for c in crlp_cands)
        assert not any("WA" in c for c in crlp_cands)

        # Expected Writ Petition variants
        wp_parsed = parser.parse("W.P. No. 12345 of 2023")
        wp_cands = parser.generate_case_candidates(wp_parsed)
        assert "WP 12345/2023" in wp_cands
        assert "W.P. No. 12345 of 2023" in wp_cands
        assert "Writ Petition No. 12345 of 2023" in wp_cands
        assert not any("CRLP" in c for c in wp_cands)

    def test_sanitizer_no_newline_separator(self):
        """Verify LegalTextSanitizer raw_decode safely strips JSON prefix immediately preceding text."""
        from app.services.rag.lexical_service import LegalTextSanitizer

        raw = '{"_raw_storage_reference": "C:\\\\AK_NEWS\\\\case.pdf", "_source_pk": 1282}This is legal text immediately following JSON.'
        cleaned = LegalTextSanitizer.sanitize(raw)
        assert "C:\\AK_NEWS" not in cleaned
        assert "_raw_storage_reference" not in cleaned
        assert cleaned == "This is legal text immediately following JSON."

    def test_sanitizer_legal_json_preserved(self):
        """Verify LegalTextSanitizer does not strip valid legal or contract JSON."""
        from app.services.rag.lexical_service import LegalTextSanitizer

        legal_json = '{"section": "482", "act": "CrPC"}This is legitimate legal analysis.'
        cleaned = LegalTextSanitizer.sanitize(legal_json)
        assert cleaned == legal_json

    def test_sanitizer_unsafe_malformed_chunk_suppressed(self):
        """Verify malformed JSON containing ingestion keys without separator is suppressed as unsafe."""
        from app.services.rag.lexical_service import LegalTextSanitizer

        malformed_unsafe = '{"_raw_storage_reference": "C:\\\\AK_NEWS\\\\unclosed_path.pdf", unparseable junk'
        cleaned = LegalTextSanitizer.sanitize(malformed_unsafe)
        assert cleaned == ""
        assert "C:\\AK_NEWS" not in cleaned

    def test_extract_date_distinguishes_judgment_from_filing_and_ingestion(self):
        """Verify _extract_date accurately prioritizes order_judgment_date and rejects filing/ingestion."""
        # Record with order_judgment_date
        payload_full = {
            "order_judgment_date": "2026-09-15",
            "filing_date": "2024-03-01",
            "created_at": "2024-04-01T10:00:00Z",
        }
        assert LexicalRetrievalService._extract_date(payload_full) == "2026-09-15"

        # Record with only filing and ingestion timestamps (must not masquerade as judgment date)
        payload_no_judgment = {
            "filing_date": "2024-03-01",
            "created_at": "2024-04-01T10:00:00Z",
            "ingested_at": "2024-04-02T10:00:00Z",
        }
        assert LexicalRetrievalService._extract_date(payload_no_judgment) is None

    def test_deterministic_metadata_candidate_selection(self):
        """Verify candidate scoring prioritizes case type match and uses record_id tiebreaker."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("Criminal Petition 2785 of 2024")

        # Two records with case_number '2785/2024' but different case_types
        rec_wp = {
            "record_id": 100,
            "document_id": "100",
            "case_id": "WP 2785/2024",
            "source_payload": {"case_number": "2785/2024", "case_type": "WRIT PETITION"},
            "source_schema": "rag",
            "source_table": "source_records",
            "source_url": "https://example.com/wp",
        }
        rec_crlp = {
            "record_id": 200,
            "document_id": "200",
            "case_id": "CRLP 2785/2024",
            "source_payload": {"case_number": "CRLP 2785/2024", "case_type": "CRIMINAL PETITION"},
            "source_schema": "rag",
            "source_table": "source_records",
            "source_url": "https://example.com/crlp",
        }
        mock_chunks = [
            {
                "chunk_id": 1,
                "source_record_id": 200,
                "chunk_index": 0,
                "chunk_text": "This Criminal Petition 2785 of 2024 is allowed.",
                "page_number": 1,
                "chunk_metadata": {},
            }
        ]

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.side_effect = [[rec_wp, rec_crlp], mock_chunks]

        with patch.object(service.db, "get_connection") as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            results, _, _ = service.search_case_by_metadata(parsed, top_k=3)

            assert len(results) == 1
            assert results[0].source_record_id == 200
            assert results[0].case_id == "CRLP 2785/2024"

    def test_case_query_metadata_miss_avoids_expensive_global_scan(self):
        """Verify when metadata search finds 0 rows for a case query, it does NOT trigger chunk ILIKE."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        with patch.object(service, "search_case_by_metadata") as mock_meta:
            mock_meta.return_value = ([], 0.0, 150.0)

            with patch.object(service.db, "get_connection") as mock_db:
                results, _, latency = service.search_lexical_chunks(
                    query="CRLP 99999 of 2024 NonExistent Case",
                    top_k=5,
                )

                # Metadata search called, but DB full text scan NEVER invoked
                assert mock_meta.called
                assert results == []
                assert not mock_db.called

    def test_case_type_normalization_canonical_forms(self):
        """Verify normalize_case_type correctly maps all abbreviations and full names."""
        parser = LegalQueryParser()
        assert parser.normalize_case_type("CRLP") == "CRIMINAL PETITION"
        assert parser.normalize_case_type("crl.p") == "CRIMINAL PETITION"
        assert parser.normalize_case_type("Criminal Petition") == "CRIMINAL PETITION"
        assert parser.normalize_case_type("WP") == "WRIT PETITION"
        assert parser.normalize_case_type("W.P.") == "WRIT PETITION"
        assert parser.normalize_case_type("Writ Petition") == "WRIT PETITION"
        assert parser.normalize_case_type("CRP") == "CIVIL REVISION PETITION"
        assert parser.normalize_case_type("C.R.P.") == "CIVIL REVISION PETITION"
        assert parser.normalize_case_type("Civil Revision Petition") == "CIVIL REVISION PETITION"
        assert parser.normalize_case_type("WA") == "WRIT APPEAL"
        assert parser.normalize_case_type("Writ Appeal") == "WRIT APPEAL"
        assert parser.normalize_case_type("CRLA") == "CRIMINAL APPEAL"
        assert parser.normalize_case_type("CCCA") == "CITY CIVIL COURT APPEAL"
        assert parser.normalize_case_type("CC") == "CONTEMPT CASE"
        assert parser.normalize_case_type(None) is None
        assert parser.normalize_case_type("unrecognized format") is None

    def test_strict_case_type_isolation_crlp_rejects_wp_crp_wa(self):
        """Verify CRLP query strictly excludes WP, CRP, and WA records even with same number and year."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("Criminal Petition 2785 of 2024")

        # Database returns WP, CRP, WA records sharing the same number
        rec_wp = {"record_id": 101, "document_id": "101", "source_payload": {"case_number": "WP 2785/2024", "case_type": "WRIT PETITION"}}
        rec_crp = {"record_id": 102, "document_id": "102", "source_payload": {"case_number": "CRP 2785/2024", "case_type": "CIVIL REVISION PETITION"}}
        rec_wa = {"record_id": 103, "document_id": "103", "source_payload": {"case_number": "WA 2785/2024", "case_type": "WRIT APPEAL"}}

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [rec_wp, rec_crp, rec_wa]

        with patch.object(service.db, "get_connection") as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            results, _, _ = service.search_case_by_metadata(parsed, top_k=3)

            # All non-CRLP records MUST be strictly excluded
            assert results == []

    def test_case_type_inferred_from_prefix_when_field_absent(self):
        """Verify case type is positively established from case_number prefix when case_type field is absent."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("Criminal Petition 2785 of 2024")

        rec_crlp_no_field = {
            "record_id": 201,
            "document_id": "201",
            "case_id": "CRLP 2785/2024",
            "source_payload": {"case_number": "CRLP 2785/2024", "case_type": None},
        }
        mock_chunk = {
            "chunk_id": 1,
            "source_record_id": 201,
            "chunk_index": 0,
            "chunk_text": "Order in CRLP 2785 of 2024.",
        }

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.side_effect = [[rec_crlp_no_field], [mock_chunk]]

        with patch.object(service.db, "get_connection") as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            results, _, _ = service.search_case_by_metadata(parsed, top_k=3)

            assert len(results) == 1
            assert results[0].source_record_id == 201

    def test_case_type_ambiguous_when_both_field_and_prefix_missing_rejected(self):
        """Verify candidate with bare number and no case_type is rejected as ambiguous for typed query."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("Criminal Petition 2785 of 2024")

        rec_ambiguous = {
            "record_id": 301,
            "document_id": "301",
            "case_id": "2785/2024",
            "source_payload": {"case_number": "2785/2024", "case_type": None},
        }

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [rec_ambiguous]

        with patch.object(service.db, "get_connection") as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            results, _, _ = service.search_case_by_metadata(parsed, top_k=3)

            assert results == []

    def test_wp_query_rejects_crlp_record(self):
        """Verify Writ Petition query strictly rejects Criminal Petition records."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("W.P. No. 2785 of 2024")

        rec_crlp = {
            "record_id": 401,
            "document_id": "401",
            "case_id": "CRLP 2785/2024",
            "source_payload": {"case_number": "CRLP 2785/2024", "case_type": "CRIMINAL PETITION"},
        }

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [rec_crlp]

        with patch.object(service.db, "get_connection") as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            results, _, _ = service.search_case_by_metadata(parsed, top_k=3)

            assert results == []

    def test_party_matching_genuine_vs_mismatch(self):
        """Verify party matching matches on word boundaries and does not match unrelated names."""
        # Genuine match
        assert LexicalRetrievalService._matches_party(["G. Balraj"], "G. Balraj", "State of Telangana") is True
        # Token substring inside longer word (raj in devarajan) must NOT match
        assert LexicalRetrievalService._matches_party(["G. Raj"], "Sri Devarajan", "State of Telangana") is False
        # Mismatched name
        assert LexicalRetrievalService._matches_party(["Kusuri Satyanarayana"], "G. Balraj", "State of Telangana") is False
        # Empty fields
        assert LexicalRetrievalService._matches_party(["G. Balraj"], "", "") is False
        assert LexicalRetrievalService._matches_party([], "G. Balraj", "State of Telangana") is False

    def test_minimum_budget_guard_thresholds(self):
        """Verify execution budget guard enforces 250ms minimum and raises RetrievalTimeoutError when below."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))

        # 1. Budget of 249ms (< 250ms) before lock acquire must raise RetrievalTimeoutError immediately
        with patch.object(service.settings, "rag_lexical_timeout_seconds", 0.249):
            with pytest.raises(RetrievalTimeoutError) as exc_info:
                service.search_lexical_chunks("Section 138 Negotiable Instruments", top_k=5)
            assert "insufficient" in str(exc_info.value).lower() or "budget exhausted" in str(exc_info.value).lower()

        # 2. Budget of 10ms (< 250ms) must raise RetrievalTimeoutError
        with patch.object(service.settings, "rag_lexical_timeout_seconds", 0.010):
            with pytest.raises(RetrievalTimeoutError) as exc_info:
                service.search_lexical_chunks("Section 138 Negotiable Instruments", top_k=5)
            assert "statement timeout" in str(exc_info.value).lower()

        # 3. Budget of 0ms (expired) must raise RetrievalTimeoutError
        with patch.object(service.settings, "rag_lexical_timeout_seconds", 0.0):
            with pytest.raises(RetrievalTimeoutError):
                service.search_lexical_chunks("Section 138 Negotiable Instruments", top_k=5)

    def test_chunk_fetch_refused_when_remaining_budget_below_250ms(self):
        """Verify targeted chunk fetch raises RetrievalTimeoutError when metadata scan leaves < 250ms."""
        service = LexicalRetrievalService(cache=LexicalSearchCache(max_size=5, ttl_seconds=10))
        parsed = service.parser.parse("Criminal Petition 2785 of 2024")

        rec_crlp = {
            "record_id": 501,
            "document_id": "501",
            "source_payload": {"case_number": "CRLP 2785/2024", "case_type": "CRIMINAL PETITION"},
        }

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [rec_crlp]

        # Simulate remaining time: 4.0s during metadata record lookup, but 0.15s (150ms < 250ms) before chunk fetch
        call_count = 0
        def fake_perf_counter():
            nonlocal call_count
            call_count += 1
            if call_count <= 4:
                return 0.0   # 4.0s - 0.0s = 4.0s remaining during record lookup
            else:
                return 3.85  # 4.0s - 3.85s = 0.15s (150ms) remaining (< 250ms) before chunk fetch

        with patch("time.perf_counter", side_effect=fake_perf_counter):
            with patch.object(service.db, "get_connection") as mock_get_conn:
                mock_get_conn.return_value.__enter__.return_value = mock_conn
                with pytest.raises(RetrievalTimeoutError) as exc_info:
                    service.search_case_by_metadata(parsed, top_k=3)
                assert "chunk fetch" in str(exc_info.value).lower()


