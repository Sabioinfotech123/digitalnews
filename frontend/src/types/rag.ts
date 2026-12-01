/**
 * TypeScript definitions for AK News AI Legal Assistant (Company RAG).
 * Aligned strictly with backend FastAPI schemas in app.schemas.rag.
 */

export type RetrievalMode = 'lexical_ilike' | 'legacy_vector_diagnostic' | 'disabled'

export interface RAGSearchRequest {
    query: string
    top_k?: number
    similarity_threshold?: number | null
    mode?: RetrievalMode | null
}

export interface RAGSearchResultItem {
    chunk_id: number
    source_record_id: number
    chunk_text: string
    page_number?: number | null
    chunk_index?: number | null
    similarity_score?: number | null
    distance?: number | null
    lexical_score?: number | null
    match_type?: string | null
    matched_terms: string[]
    clean_excerpt?: string | null
    rank?: number | null
    document_id?: string | null
    case_id?: string | null
    source_schema?: string | null
    source_table?: string | null
    source_url?: string | null
    title?: string | null
    date?: string | null
    metadata: Record<string, unknown>
}

export interface RAGSearchResponse {
    query: string
    result_count: number
    execution_time_ms: number
    embedding_time_ms: number
    retrieval_time_ms: number
    retrieval_method: string
    warning?: string | null
    matched_query_terms: string[]
    results: RAGSearchResultItem[]
}

export interface RAGHealthResponse {
    status: 'connected' | 'unconfigured' | 'unavailable' | string
    database: string
    user: string
    schema_name: string
    host: string
    port: number
    pgvector_installed: boolean
    pgvector_version?: string | null
    message: string
}

export interface LegalCitationItem {
    citation_id: string
    chunk_id?: number | null
    document_id?: string | null
    case_id?: string | null
    source_title?: string | null
    source_url?: string | null
    source_table?: string | null
    clean_excerpt?: string | null
}

export interface LegalAnswerRequest {
    question: string
    top_k?: number
}

export interface LegalAnswerResponse {
    question: string
    answer: string
    citations: LegalCitationItem[]
    retrieval_method: string
    evidence_sufficient: boolean
    disclaimer: string
    warning?: string | null
    execution_time_ms: number
    retrieval_time_ms: number
    llm_generation_time_ms: number
}

export interface ChatMessage {
  id: string
  sender: 'user' | 'assistant'
  text: string
  question?: string
  timestamp: number
  citations?: LegalCitationItem[]
  evidenceSufficient?: boolean
  disclaimer?: string
  warning?: string | null
  metrics?: {
    executionTimeMs: number
    retrievalTimeMs: number
    llmGenerationTimeMs: number
  }
  error?: string | null
  isLoading?: boolean
}

