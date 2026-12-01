"""Pydantic schemas for Company RAG semantic retrieval engine."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


class RAGSearchRequest(BaseModel):
    """Request payload for semantic vector or lexical search."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Search query for legal document retrieval",
        examples=["Section 498A IPC quashing"],
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Number of most relevant text chunks to retrieve (1 to 50 for vector; lexical retrieval is bounded by server setting rag_max_lexical_results, default 5)",
        examples=[5],
    )
    similarity_threshold: Optional[float] = Field(
        default=None,
        ge=-1.0,
        le=1.0,
        description="Optional minimum cosine similarity cutoff for vector retrieval (-1.0 to 1.0)",
        examples=[0.65],
    )
    mode: Optional[str] = Field(
        default=None,
        description="Optional retrieval mode override (when server RAG is enabled): lexical_ilike | legacy_vector_diagnostic | disabled",
        examples=["lexical_ilike"],
    )


class RAGSearchResultItem(BaseModel):
    """Individual retrieved text chunk and associated source record metadata."""

    chunk_id: int = Field(..., description="Unique ID of the text chunk in rag.text_chunks")
    source_record_id: int = Field(..., description="Foreign key to rag.source_records.record_id")
    chunk_text: str = Field(..., description="Text content of the retrieved chunk")
    page_number: Optional[int] = Field(None, description="Document page number if available")
    chunk_index: Optional[int] = Field(None, description="Ordinal index of the chunk in the document")
    similarity_score: Optional[float] = Field(
        None,
        description="Cosine similarity score for vector search (-1.0 to 1.0). Null for lexical retrieval.",
    )
    distance: Optional[float] = Field(
        None,
        description="Raw cosine distance for vector search (0.0 to 2.0). Null for lexical retrieval.",
    )
    lexical_score: Optional[float] = Field(
        None,
        description="Explainable heuristic match score for lexical retrieval based on statutory and procedural term weights (not cosine similarity or probabilistic confidence; higher indicates stronger keyword/statutory match).",
    )
    match_type: Optional[str] = Field(
        None,
        description="Type of lexical match: statutory_phrase | statutory_reference | legal_procedure | keyword_match",
    )
    matched_terms: List[str] = Field(
        default_factory=list,
        description="Query terms or phrases verified present in this chunk",
    )
    clean_excerpt: Optional[str] = Field(
        None,
        description="Clean, human-readable excerpt with unclosed JSON prefix stripped",
    )
    rank: Optional[int] = Field(
        None,
        description="1-based ordinal rank of the result within the response",
    )
    document_id: Optional[str] = Field(None, description="Source document identifier")
    case_id: Optional[str] = Field(None, description="Legal case identifier if applicable")
    source_schema: Optional[str] = Field(None, description="Original source schema")
    source_table: Optional[str] = Field(None, description="Original source table")
    source_url: Optional[str] = Field(None, description="URL reference to original document")
    title: Optional[str] = Field(None, description="Document title or headline extracted from payload")
    date: Optional[str] = Field(None, description="Publication or judgment date extracted from payload")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Chunk-level metadata")

    @field_validator(
        "document_id",
        "case_id",
        "source_schema",
        "source_table",
        "source_url",
        "title",
        "date",
        mode="before",
    )
    @classmethod
    def _coerce_optional_str(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        v_str = str(v).strip()
        return v_str if v_str else None

    @field_validator("page_number", "chunk_index", "rank", mode="before")
    @classmethod
    def _coerce_optional_int(cls, v: Any) -> Optional[int]:
        if v is None or v == "":
            return None
        try:
            return int(v)
        except (ValueError, TypeError):
            return None


class RAGSearchResponse(BaseModel):
    """Response payload for RAG retrieval."""

    query: str = Field(..., description="Echoed input search query")
    result_count: int = Field(..., description="Number of results returned")
    execution_time_ms: float = Field(..., description="Total processing time in milliseconds")
    embedding_time_ms: float = Field(default=0.0, description="Time taken to generate query embedding in ms (0.0 for lexical)")
    retrieval_time_ms: float = Field(..., description="Time taken to execute database query in ms")
    retrieval_method: str = Field(
        default="lexical_ilike",
        description="Retrieval engine used: lexical_ilike | legacy_vector_diagnostic | disabled",
    )
    warning: Optional[str] = Field(
        None,
        description="Diagnostic warning or limitation notice regarding retrieval quality",
    )
    matched_query_terms: List[str] = Field(
        default_factory=list,
        description="High-signal legal terms identified and searched from the input query",
    )
    results: List[RAGSearchResultItem] = Field(
        default_factory=list,
        description="List of retrieved items ranked by relevance",
    )


class RAGHealthResponse(BaseModel):
    """Sanitized health check response for Company RAG database."""

    status: str = Field(..., description="Connection status: connected | unconfigured | unavailable")
    database: str = Field(..., description="Target database name")
    user: str = Field(..., description="Database user identity")
    schema_name: str = Field(..., description="Active schema")
    host: str = Field(..., description="Target database host")
    port: int = Field(..., description="Target database port")
    pgvector_installed: bool = Field(..., description="Whether pgvector extension is installed")
    pgvector_version: Optional[str] = Field(None, description="Installed pgvector version")
    message: str = Field(..., description="Health status summary message")


class LegalCitationItem(BaseModel):
    """Structured verifiable citation reference extracted from retrieved legal evidence."""

    citation_id: str = Field(..., description="Unique reference ID within response, e.g. C1, C2")
    chunk_id: Optional[int] = Field(None, description="Database chunk identifier")
    document_id: Optional[str] = Field(None, description="Source document identifier")
    case_id: Optional[str] = Field(None, description="Legal case identifier if applicable")
    source_title: Optional[str] = Field(None, description="Document title or headline")
    source_url: Optional[str] = Field(None, description="Verifiable external URL to original judgment/document")
    source_table: Optional[str] = Field(None, description="Source database table (e.g. tshc_documents, tshc_cases)")
    clean_excerpt: Optional[str] = Field(None, description="Verbatim clean text excerpt used as factual grounding")

    @field_validator("document_id", "case_id", "source_title", "source_url", "source_table", mode="before")
    @classmethod
    def _coerce_optional_str(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        v_str = str(v).strip()
        return v_str if v_str else None


class LegalAnswerRequest(BaseModel):
    """Request payload for grounded legal question answering."""

    question: str = Field(
        ...,
        min_length=3,
        max_length=500,
        description="Legal question regarding Telangana High Court judgments or Indian law (3 to 500 characters)",
        examples=["What are the legal grounds for quashing an FIR under Section 482 CrPC?"],
    )
    top_k: Optional[int] = Field(
        default=5,
        ge=1,
        le=5,
        description="Maximum number of evidence documents to retrieve for grounding (1 to 5, default 5)",
        examples=[5],
    )


class LegalAnswerResponse(BaseModel):
    """Structured response payload for grounded AI legal assistant."""

    question: str = Field(..., description="Echoed input user question")
    answer: str = Field(..., description="Grounded answer text generated by the AI assistant")
    citations: List[LegalCitationItem] = Field(
        default_factory=list,
        description="Verified citations corresponding to source documents used in the answer",
    )
    retrieval_method: str = Field(
        default="lexical_ilike",
        description="Retrieval engine used to gather evidence (always lexical_ilike)",
    )
    evidence_sufficient: bool = Field(
        ...,
        description="Whether retrieved documents contained sufficient factual basis to answer",
    )
    disclaimer: str = Field(
        default=(
            "This response is generated by AI based strictly on retrieved Telangana State High Court judgments "
            "and court records. It is provided for legal informational purposes only and does not constitute formal "
            "or individualized legal advice."
        ),
        description="Standard legal information disclaimer",
    )
    warning: Optional[str] = Field(
        None,
        description="Optional insufficiency or diagnostic notice",
    )
    execution_time_ms: float = Field(..., description="Total endpoint execution time in milliseconds")
    retrieval_time_ms: float = Field(..., description="Time taken to retrieve documents in milliseconds")
    llm_generation_time_ms: float = Field(
        default=0.0,
        description="Time taken for LLM answer generation in milliseconds (0.0 if LLM was skipped)",
    )
