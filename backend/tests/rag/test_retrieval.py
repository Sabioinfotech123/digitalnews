"""Unit tests for VectorRetrievalService."""

from __future__ import annotations

from unittest.mock import MagicMock
import pytest

from app.schemas.rag import RAGSearchResultItem
from app.services.rag.retrieval_service import (
    RetrievalServiceError,
    VectorRetrievalService,
)


@pytest.fixture
def mock_embedding_service():
    """Mock QueryEmbeddingService returning a 384-dimensional unit vector."""
    mock_svc = MagicMock()
    mock_svc.generate_query_embedding.return_value = [0.05] * 384
    return mock_svc


@pytest.fixture
def mock_database_manager():
    """Mock RAGDatabaseManager returning simulated query rows."""
    mock_db = MagicMock()
    return mock_db


def test_distance_to_similarity_conversion():
    """Test raw cosine distance conversion to cosine similarity score across [-1.0, 1.0]."""
    assert VectorRetrievalService._calculate_similarity(0.0) == 1.0
    assert VectorRetrievalService._calculate_similarity(0.5) == 0.5
    assert VectorRetrievalService._calculate_similarity(1.0) == 0.0
    assert VectorRetrievalService._calculate_similarity(1.2) == -0.2
    assert VectorRetrievalService._calculate_similarity(2.0) == -1.0


def test_metadata_extraction_title_and_date():
    """Test extraction of title and date from diverse payload schemas."""
    # Legal case payload
    legal_payload = {
        "case_title": "Smith v. State Antitrust Commission",
        "judgment_date": "2023-11-20",
        "court": "Federal District Court",
    }
    title = VectorRetrievalService._extract_title(legal_payload, {"case_id": "C-123"})
    date = VectorRetrievalService._extract_date(legal_payload)
    assert title == "Smith v. State Antitrust Commission"
    assert date == "2023-11-20"

    # News article payload
    news_payload = {
        "headline": "Tech Giant Announces Acquisition of AI Startup",
        "publication_date": "2024-01-15",
        "source": "Financial Chronicle",
    }
    title = VectorRetrievalService._extract_title(news_payload, {})
    date = VectorRetrievalService._extract_date(news_payload)
    assert title == "Tech Giant Announces Acquisition of AI Startup"
    assert date == "2024-01-15"

    # Fallback to case_id when title is missing
    fallback_title = VectorRetrievalService._extract_title({}, {"case_id": "CASE-999"})
    assert fallback_title == "Case: CASE-999"

    # Fallback to document_id when case_id missing
    doc_fallback = VectorRetrievalService._extract_title(None, {"document_id": "DOC-777"})
    assert doc_fallback == "Document: DOC-777"


def test_search_with_mocked_db(mock_embedding_service, mock_database_manager):
    """Test complete search flow with mocked database response."""
    mock_database_manager.execute_query.return_value = [
        {
            "chunk_id": 101,
            "source_record_id": 501,
            "chunk_text": "The court held that the licensing restrictions violated Section 2.",
            "page_number": 4,
            "chunk_index": 1,
            "chunk_metadata": {"char_count": 78},
            "distance": 0.1850,
            "source_schema": "legal",
            "source_table": "cases",
            "source_pk": "rec_501",
            "document_id": "DOC-2023-01",
            "case_id": "CIVIL-2023-882",
            "source_url": "https://cases.example.com/2023-882",
            "source_payload": {
                "case_title": "Antitrust Enforcement v. Tech MegaCorp",
                "judgment_date": "2023-10-12",
            },
        },
        {
            "chunk_id": 102,
            "source_record_id": 502,
            "chunk_text": "Press Release: Regulators impose sanctions on market manipulation.",
            "page_number": 1,
            "chunk_index": 0,
            "chunk_metadata": {},
            "distance": 0.4200,
            "source_schema": "news",
            "source_table": "articles",
            "source_pk": "rec_502",
            "document_id": "NEWS-99",
            "case_id": None,
            "source_url": "https://news.example.com/item99",
            "source_payload": {"headline": "Sanctions Imposed on Sector"},
        },
    ]

    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    results, emb_time, ret_time = retrieval_svc.search(
        query="monopolization and antitrust violations",
        top_k=5,
    )

    assert len(results) == 2
    assert emb_time >= 0
    assert ret_time >= 0

    first = results[0]
    assert first.chunk_id == 101
    assert first.source_record_id == 501
    assert first.similarity_score == 0.815  # 1.0 - 0.185
    assert first.distance == 0.185
    assert first.title == "Antitrust Enforcement v. Tech MegaCorp"
    assert first.case_id == "CIVIL-2023-882"
    assert first.date == "2023-10-12"

    second = results[1]
    assert second.chunk_id == 102
    assert second.similarity_score == 0.58  # 1.0 - 0.42
    assert second.distance == 0.42
    assert second.title == "Sanctions Imposed on Sector"


def test_search_with_similarity_threshold(mock_embedding_service, mock_database_manager):
    """Test search with similarity cutoff threshold filters lower-scoring items."""
    mock_database_manager.execute_query.return_value = [
        {
            "chunk_id": 1,
            "source_record_id": 10,
            "chunk_text": "High relevance text chunk",
            "distance": 0.15,  # sim = 0.85
            "source_payload": {"title": "Close Match"},
        },
        {
            "chunk_id": 2,
            "source_record_id": 11,
            "chunk_text": "Low relevance text chunk",
            "distance": 0.60,  # sim = 0.40
            "source_payload": {"title": "Distant Match"},
        },
    ]

    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    results, _, _ = retrieval_svc.search(
        query="test query",
        top_k=5,
        similarity_threshold=0.70,
    )

    assert len(results) == 1
    assert results[0].chunk_id == 1
    assert results[0].similarity_score == 0.85


def test_empty_query_raises_value_error(mock_embedding_service, mock_database_manager):
    """Test that empty query raises ValueError."""
    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    with pytest.raises(ValueError, match="cannot be empty"):
        retrieval_svc.search("   ")


def test_db_failure_raises_retrieval_service_error(mock_embedding_service, mock_database_manager):
    """Test that database errors raise RetrievalServiceError."""
    mock_database_manager.execute_query.side_effect = Exception("DB connection dropped")

    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    with pytest.raises(RetrievalServiceError, match="Database vector retrieval error"):
        retrieval_svc.search("query that fails on db")


def test_identifier_normalization_numeric_string_and_null(mock_embedding_service, mock_database_manager):
    """Test normalization of numeric, string, and null identifiers in search results."""
    mock_database_manager.execute_query.return_value = [
        # Item 1: Numeric integer document_id and case_id from PostgreSQL bigint
        {
            "chunk_id": 201,
            "source_record_id": 601,
            "chunk_text": "Court holds company liable for monopolistic distribution practices.",
            "page_number": 3,
            "chunk_index": 0,
            "chunk_metadata": {"tokens": 12},
            "distance": 0.12,
            "source_schema": "tshc",
            "source_table": "judgments",
            "source_pk": "16278",
            "document_id": 16278,  # int
            "case_id": 15052,       # int
            "source_url": "https://court.gov/doc/16278",
            "source_payload": {"title": "State vs. Distributor Corp"},
        },
        # Item 2: String document_id and case_id
        {
            "chunk_id": 202,
            "source_record_id": 602,
            "chunk_text": "Antitrust investigation initiated by federal competition authorities.",
            "page_number": "12",   # string page_number
            "chunk_index": "2",    # string chunk_index
            "chunk_metadata": {},
            "distance": 0.25,
            "source_schema": "news",
            "source_table": "articles",
            "source_pk": "rec_88",
            "document_id": "DOC-STR-999",
            "case_id": "CIVIL-2024-X",
            "source_url": None,
            "source_payload": None,
        },
        # Item 3: NULL document_id and NULL case_id
        {
            "chunk_id": 203,
            "source_record_id": 603,
            "chunk_text": "General statement on regulatory policies.",
            "page_number": None,
            "chunk_index": 5,
            "chunk_metadata": {},
            "distance": 0.35,
            "source_schema": "gov",
            "source_table": "reports",
            "source_pk": "pk_777",
            "document_id": None,
            "case_id": None,
            "source_url": None,
            "source_payload": {"headline": "Policy Summary"},
        },
        # Item 4: Integer document_id (48086), NULL case_id, fallback title from document_id
        {
            "chunk_id": 204,
            "source_record_id": 604,
            "chunk_text": "High court appellate judgment text block.",
            "page_number": None,
            "chunk_index": 1,
            "chunk_metadata": {},
            "distance": 0.18,
            "source_schema": "tshc",
            "source_table": "tshc_document_content_blocks",
            "source_pk": "48086",
            "document_id": 48086,  # int
            "case_id": None,
            "source_url": None,
            "source_payload": {},  # empty payload triggers fallback
        },
    ]

    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    results, _, _ = retrieval_svc.search(query="antitrust and competition", top_k=5)

    assert len(results) == 4

    # Item 1: Numeric int coerced to str
    res1 = results[0]
    assert res1.document_id == "16278"
    assert isinstance(res1.document_id, str)
    assert res1.case_id == "15052"
    assert isinstance(res1.case_id, str)
    assert res1.page_number == 3
    assert isinstance(res1.page_number, int)
    assert res1.chunk_index == 0
    assert res1.similarity_score == 0.88
    assert res1.title == "State vs. Distributor Corp"

    # Item 2: String IDs preserved, string page_number and chunk_index coerced to int
    res2 = results[1]
    assert res2.document_id == "DOC-STR-999"
    assert res2.case_id == "CIVIL-2024-X"
    assert res2.page_number == 12
    assert isinstance(res2.page_number, int)
    assert res2.chunk_index == 2
    assert isinstance(res2.chunk_index, int)
    assert res2.title == "Case: CIVIL-2024-X"  # Fallback to case_id

    # Item 3: NULL IDs remain NULL
    res3 = results[2]
    assert res3.document_id is None
    assert res3.case_id is None
    assert res3.page_number is None
    assert res3.chunk_index == 5
    assert res3.title == "Policy Summary"

    # Item 4: Integer 48086 coerced, fallback title uses stringified doc id
    res4 = results[3]
    assert res4.document_id == "48086"
    assert res4.case_id is None
    assert res4.title == "Document: 48086"


def test_schema_direct_instantiation_coercion():
    """Test that RAGSearchResultItem schema directly coerces numeric IDs without error."""
    # Test integer document_id (such as 16278, 48086, 49325)
    item = RAGSearchResultItem(
        chunk_id=1,
        source_record_id=10,
        chunk_text="Test excerpt text",
        similarity_score=0.91,
        distance=0.09,
        document_id=16278,  # int input
        case_id=48086,      # int input
        page_number="4",    # string int
        chunk_index=0,
    )
    assert item.document_id == "16278"
    assert isinstance(item.document_id, str)
    assert item.case_id == "48086"
    assert isinstance(item.case_id, str)
    assert item.page_number == 4
    assert isinstance(item.page_number, int)

    # Test None inputs
    null_item = RAGSearchResultItem(
        chunk_id=2,
        source_record_id=11,
        chunk_text="Another test",
        similarity_score=0.80,
        distance=0.20,
        document_id=None,
        case_id=None,
    )
    assert null_item.document_id is None
    assert null_item.case_id is None
    assert null_item.page_number is None


def test_retrieval_normalization_helpers():
    """Test unit normalization static helper methods."""
    # String normalization
    assert VectorRetrievalService._normalize_optional_str(None) is None
    assert VectorRetrievalService._normalize_optional_str("") is None
    assert VectorRetrievalService._normalize_optional_str("   ") is None
    assert VectorRetrievalService._normalize_optional_str(16278) == "16278"
    assert VectorRetrievalService._normalize_optional_str(0) == "0"
    assert VectorRetrievalService._normalize_optional_str("  DOC-100  ") == "DOC-100"

    # Integer normalization
    assert VectorRetrievalService._normalize_optional_int(None) is None
    assert VectorRetrievalService._normalize_optional_int("") is None
    assert VectorRetrievalService._normalize_optional_int(0) == 0
    assert VectorRetrievalService._normalize_optional_int(42) == 42
    assert VectorRetrievalService._normalize_optional_int("7") == 7
    assert VectorRetrievalService._normalize_optional_int("invalid") is None


def test_hnsw_sql_predicate_presence(mock_embedding_service, mock_database_manager):
    """Test that the vector search query includes WHERE tc.embedding IS NOT NULL for HNSW partial index."""
    mock_database_manager.execute_query.return_value = []

    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    retrieval_svc.search(query="test query for sql predicate verification", top_k=5)

    assert mock_database_manager.execute_query.called
    called_sql, called_params = mock_database_manager.execute_query.call_args[0]
    
    # Assert partial index predicate is explicitly present
    assert "WHERE tc.embedding IS NOT NULL" in called_sql
    # Assert join condition is preserved
    assert "JOIN rag.source_records sr ON tc.source_record_id = sr.record_id" in called_sql
    # Assert cosine distance ordering is preserved
    assert "ORDER BY tc.embedding <=> %s::vector" in called_sql
    # Assert LIMIT is parameterized
    assert "LIMIT %s;" in called_sql


def test_search_with_negative_similarity_threshold(mock_embedding_service, mock_database_manager):
    """Test that similarity threshold filtering works correctly with negative similarity values."""
    mock_database_manager.execute_query.return_value = [
        {
            "chunk_id": 1,
            "source_record_id": 10,
            "chunk_text": "Slightly correlated text",
            "distance": 1.10,  # sim = -0.10
            "source_payload": {"title": "Mild negative"},
        },
        {
            "chunk_id": 2,
            "source_record_id": 11,
            "chunk_text": "Strongly opposing text",
            "distance": 1.60,  # sim = -0.60
            "source_payload": {"title": "Strong negative"},
        },
    ]

    retrieval_svc = VectorRetrievalService(
        db=mock_database_manager,
        embedding_service=mock_embedding_service,
    )

    # Threshold -0.20: should retain item 1 (-0.10 >= -0.20) and drop item 2 (-0.60 < -0.20)
    results, _, _ = retrieval_svc.search(
        query="test query",
        top_k=5,
        similarity_threshold=-0.20,
    )

    assert len(results) == 1
    assert results[0].chunk_id == 1
    assert results[0].similarity_score == -0.10
    assert results[0].distance == 1.10


def test_chunk_text_normalization():
    """Test normalize_chunk_text separates malformed JSON metadata headers without losing legal content."""
    # Representative sample 1: tshc_documents with unclosed JSON reference
    raw_sample_1 = (
        '{"_raw_storage_reference": "C:\\\\AK_NEWS\\\\AK_NEWS_SOURCE_RAW\\\\expansion_20261023_10000\\\\'
        'pdfs\\\\HBHC010076322025_1_2025-02-11.pdf", "_source_pk": "48720", "_source_schema": "tsh\n\n'
        'A person charged with or guilty of an offence under Section 186 and 187 of IPC shall be punished.'
    )
    clean_1 = VectorRetrievalService.normalize_chunk_text(raw_sample_1)
    assert clean_1 == 'A person charged with or guilty of an offence under Section 186 and 187 of IPC shall be punished.'

    # Representative sample 2: tshc_cases with bench judge header
    raw_sample_2 = (
        '{"_source_pk": "2970", "_source_schema": "tshc", "_source_table": "tshc_cases", '
        '"_source_url": "https://indiankanoon.org/doc/21448494/", "bench_judge": "NAGESH BHEEMAPAKA",\n\n'
        'Kundharapu Kistaiah vs Muniganti Narsimha Chary on 21 April, 2026. '
        'CIVIL REVISION PETITION No. 594 OF 2026.'
    )
    clean_2 = VectorRetrievalService.normalize_chunk_text(raw_sample_2)
    assert clean_2 == (
        'Kundharapu Kistaiah vs Muniganti Narsimha Chary on 21 April, 2026. '
        'CIVIL REVISION PETITION No. 594 OF 2026.'
    )

    # Representative sample 3: tshc_document_pages with page pk header
    raw_sample_3 = (
        '{"_source_pk": "480:27", "_source_schema": "tshc", "_source_table": "tshc_document_pages", '
        '"_source_url": "https://tshc.gov.in/documents/currentsection_2026_04_17T11_07_29.\n\n'
        'Supplies Bhavan, 3rd Floor, Somajiguda, Hyderabad, Telangana State.'
    )
    clean_3 = VectorRetrievalService.normalize_chunk_text(raw_sample_3)
    assert clean_3 == 'Supplies Bhavan, 3rd Floor, Somajiguda, Hyderabad, Telangana State.'

    # Representative sample 4: Normal legal text with no header (should remain unchanged)
    raw_sample_4 = 'In the High Court of Judicature for the State of Telangana at Hyderabad. Writ Petition No. 1234.'
    clean_4 = VectorRetrievalService.normalize_chunk_text(raw_sample_4)
    assert clean_4 == raw_sample_4

    # Empty and None input handling
    assert VectorRetrievalService.normalize_chunk_text("") == ""
    assert VectorRetrievalService.normalize_chunk_text(None) == ""
