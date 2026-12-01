"""RAG retrieval API routes for Company RAG integration.

Exposes:
- POST /api/v1/rag/search : Safe legal document retrieval supporting lexical and diagnostic vector modes.
- GET  /api/v1/rag/health : Database and pgvector health status.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.config import Settings, get_settings
from app.core.dependencies import OptionalUser
from app.core.rag_database import rag_db_manager
from app.schemas.rag import (
    LegalAnswerRequest,
    LegalAnswerResponse,
    RAGHealthResponse,
    RAGSearchRequest,
    RAGSearchResponse,
)
from app.services.rag.answer_service import (
    LegalAnswerService,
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
    RetrievalTimeoutError,
)
from app.services.rag.retrieval_service import (
    RetrievalServiceError,
    VectorRetrievalService,
    get_retrieval_service,
)

logger = logging.getLogger("aknews.api.rag")

router = APIRouter(prefix="/rag", tags=["rag"])


@router.post(
    "/search",
    response_model=RAGSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Legal document search via Company RAG",
    description=(
        "Retrieves relevant legal judgments and court news. "
        "Supports 'lexical_ilike' (safe SQL ILIKE retrieval with explainable scoring), "
        "'legacy_vector_diagnostic' (diagnostic vector retrieval), and 'disabled'."
    ),
)
def search_rag(
    request: RAGSearchRequest,
    _user: OptionalUser,
    retrieval_service: VectorRetrievalService = Depends(get_retrieval_service),
    settings: Settings = Depends(get_settings),
) -> RAGSearchResponse:
    """Execute legal document retrieval across Company RAG documents."""
    start_time = time.perf_counter()

    # Strict operational enforcement: when globally disabled in server configuration,
    # no client-side per-request override is permitted to bypass the killswitch.
    if settings.rag_retrieval_mode == "disabled":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RAG retrieval is disabled in configuration. Set RAG_RETRIEVAL_MODE to 'lexical_ilike' or 'legacy_vector_diagnostic'.",
        )

    # Determine retrieval mode: request-level override allowed only when RAG is enabled on server
    mode = (request.mode or settings.rag_retrieval_mode).lower().strip()

    valid_modes = {"lexical_ilike", "legacy_vector_diagnostic", "disabled"}
    if mode not in valid_modes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported retrieval mode: '{mode}'. Valid modes are 'lexical_ilike', 'legacy_vector_diagnostic', 'disabled'.",
        )

    if mode == "disabled":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RAG retrieval is disabled for this request.",
        )

    warning: Optional[str] = None
    matched_query_terms: List[str] = []
    embedding_time_ms = 0.0
    retrieval_time_ms = 0.0
    results = []

    try:
        if mode == "legacy_vector_diagnostic":
            warning = (
                "Legacy vector embeddings are statistically incompatible with query embedding models; "
                "results are for diagnostic evaluation only."
            )
            results, embedding_time_ms, retrieval_time_ms = retrieval_service.search(
                query=request.query,
                top_k=request.top_k,
                similarity_threshold=request.similarity_threshold,
            )
        elif mode == "lexical_ilike":
            # If requested top_k exceeds server lexical cap, notify client via warning field
            if request.top_k > settings.rag_max_lexical_results:
                warning = (
                    f"Requested top_k ({request.top_k}) was capped at server lexical limit "
                    f"({settings.rag_max_lexical_results})."
                )

            # Extract high-signal legal query terms for explainability
            parser = LegalQueryParser()
            parsed = parser.parse(request.query)
            matched_query_terms = parsed.all_target_terms

            results, embedding_time_ms, retrieval_time_ms = retrieval_service.search_lexical_chunks(
                query=request.query,
                top_k=request.top_k,
            )
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(val_err),
        ) from val_err
    except RetrievalTimeoutError as timeout_err:
        logger.warning("RAG retrieval timed out: %s", timeout_err)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(timeout_err),
        ) from timeout_err
    except (RetrievalServiceError, LexicalRetrievalError) as ret_err:
        logger.error("RAG retrieval failed: %s", ret_err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Company RAG database retrieval unavailable: {ret_err}",
        ) from ret_err
    except Exception as exc:
        logger.exception("Unexpected error during RAG search: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred during document retrieval.",
        ) from exc

    total_time_ms = round((time.perf_counter() - start_time) * 1000, 2)

    return RAGSearchResponse(
        query=request.query,
        result_count=len(results),
        execution_time_ms=total_time_ms,
        embedding_time_ms=embedding_time_ms,
        retrieval_time_ms=retrieval_time_ms,
        retrieval_method=mode,
        warning=warning,
        matched_query_terms=matched_query_terms,
        results=results,
    )


@router.get(
    "/health",
    response_model=RAGHealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Company RAG database and pgvector health status",
)
def rag_health() -> RAGHealthResponse:
    """Check connectivity and extension status of the Company RAG pgvector database."""
    health_data = rag_db_manager.check_database_health()
    return RAGHealthResponse(**health_data)


@router.post(
    "/answer",
    response_model=LegalAnswerResponse,
    status_code=status.HTTP_200_OK,
    summary="Grounded AI Legal Assistant answer generation",
    description=(
        "Answers legal questions grounded strictly on retrieved Telangana High Court judgments "
        "and court records using the verified lexical retrieval service and configured LLM."
    ),
)
def generate_legal_answer(
    request: LegalAnswerRequest,
    _user: OptionalUser,
    answer_service: LegalAnswerService = Depends(get_legal_answer_service),
) -> LegalAnswerResponse:
    """Generate grounded AI answer to a legal question with source citations."""
    correlation_id = uuid.uuid4().hex[:8]
    try:
        user_id = str(getattr(_user, "id", None)) if _user else None
        return answer_service.generate_answer(request, user_id=user_id, correlation_id=correlation_id)
    except RAGDisabledError as dis_err:
        logger.warning("[%s] RAG disabled: %s", correlation_id, dis_err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(dis_err),
        ) from dis_err
    except RAGModeError as mode_err:
        logger.warning("[%s] RAG mode invalid: %s", correlation_id, mode_err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(mode_err),
        ) from mode_err
    except LLMNotConfiguredError as cfg_err:
        logger.error("[%s] LLM not configured: %s", correlation_id, cfg_err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(cfg_err),
        ) from cfg_err
    except RetrievalTimeoutError as timeout_err:
        logger.warning("[%s] Database retrieval timed out: %s", correlation_id, timeout_err)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"Database lexical search exceeded statement timeout: {timeout_err}",
        ) from timeout_err
    except LLMTimeoutError as llm_timeout:
        logger.warning("[%s] LLM provider timed out: %s", correlation_id, llm_timeout)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"LLM provider request timed out: {llm_timeout}",
        ) from llm_timeout
    except (RetrievalServiceError, LexicalRetrievalError) as db_err:
        logger.error("[%s] Database retrieval service error: %s", correlation_id, db_err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Company RAG database connection error: {db_err}",
        ) from db_err
    except LLMProviderError as prov_err:
        logger.error("[%s] LLM provider error: %s", correlation_id, prov_err)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Legal answer generation provider error: {prov_err}",
        ) from prov_err
    except ValueError as val_err:
        logger.warning("[%s] Validation error: %s", correlation_id, val_err)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(val_err),
        ) from val_err
    except Exception as exc:
        logger.exception("[%s] Unexpected error during legal answer generation: %s", correlation_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred during answer generation (ref: {correlation_id}).",
        ) from exc
