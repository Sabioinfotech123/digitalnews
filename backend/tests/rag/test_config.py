"""Unit tests for RAG configuration settings."""

from __future__ import annotations

import pytest
from app.core.config import Settings, get_settings


def test_rag_settings_defaults():
    """Verify default values for Company RAG settings."""
    settings = get_settings()

    assert settings.rag_db_host == "127.0.0.1"
    assert settings.rag_db_port == 55433
    assert settings.rag_db_name == "company_rag"
    assert settings.rag_db_user == "rag_developer_readonly"
    assert settings.rag_db_schema == "rag"
    assert settings.rag_db_sslmode == "prefer"
    assert settings.rag_db_connect_timeout == 10
    assert settings.rag_expected_embedding_dimension == 384
    assert settings.rag_embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.rag_default_top_k == 5
    assert settings.rag_max_top_k == 50
    assert settings.rag_retrieval_mode == "disabled"
    assert settings.rag_lexical_timeout_seconds == 4.0
    assert settings.rag_max_lexical_results == 5
    assert settings.rag_max_query_length == 500
    assert settings.rag_lexical_cache_size == 100
    assert settings.rag_lexical_cache_ttl_seconds == 300
    assert settings.rag_llm_provider == "gemini"
    assert settings.rag_llm_temperature == 0.1
    assert settings.rag_llm_timeout_seconds == 15.0
    assert settings.rag_llm_max_output_tokens == 1024
    assert isinstance(settings.rag_gemini_api_key, str)
    assert Settings(_env_file=None).rag_gemini_api_key == ""
    assert settings.rag_gemini_model == "gemini-3.5-flash-lite"


def test_rag_settings_custom_override():
    """Verify settings can be initialized with custom overrides."""
    custom = Settings(
        rag_db_host="10.0.0.5",
        rag_db_port=55432,
        rag_db_name="company_rag_prod",
        rag_db_password="dummy_password",
        rag_default_top_k=10,
        rag_retrieval_mode="lexical_ilike",
        rag_lexical_timeout_seconds=5.0,
        rag_llm_provider="openai",
        rag_llm_temperature=0.2,
        rag_llm_timeout_seconds=20.0,
        rag_llm_max_output_tokens=2048,
        rag_gemini_api_key="custom_gemini_key",
        rag_gemini_model="gemini-3.5-flash-lite",
    )

    assert custom.rag_db_host == "10.0.0.5"
    assert custom.rag_db_port == 55432
    assert custom.rag_db_name == "company_rag_prod"
    assert custom.rag_db_password == "dummy_password"
    assert custom.rag_default_top_k == 10
    assert custom.rag_retrieval_mode == "lexical_ilike"
    assert custom.rag_lexical_timeout_seconds == 5.0
    assert custom.rag_llm_provider == "openai"
    assert custom.rag_llm_temperature == 0.2
    assert custom.rag_llm_timeout_seconds == 20.0
    assert custom.rag_llm_max_output_tokens == 2048
    assert custom.rag_gemini_api_key == "custom_gemini_key"
    assert custom.rag_gemini_model == "gemini-3.5-flash-lite"
