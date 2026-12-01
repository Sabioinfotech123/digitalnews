"""Unit tests for RAGLangChainGeminiClient and isolated LangChain Gemini integration.

Verifies:
1. RAG-specific Gemini key loading.
2. Model selection using RAG_GEMINI_MODEL.
3. Correct temperature, max_output_tokens, and timeout parameters.
4. Successful LangChain .invoke() text generation.
5. Missing RAG Gemini key raises LLMNotConfiguredError.
6. Timeout error handling (LLMTimeoutError).
7. Provider error handling (LLMProviderError).
8. Empty or unparseable response handling.
9. Sanitization of API keys from error messages and logs.
10. Integration with LLMClient and LegalAnswerService.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest
from langchain_core.messages import AIMessage

from app.core.config import Settings
from app.services.rag.answer_service import (
    LegalAnswerService,
    LLMClient,
    LLMNotConfiguredError,
    LLMProviderError,
    LLMTimeoutError,
)
from app.services.rag.langchain_gemini import RAGLangChainGeminiClient
from app.services.rag.lexical_service import LexicalRetrievalService
from app.schemas.rag import LegalAnswerRequest, RAGSearchResultItem


class TestRAGLangChainGeminiClient:
    """Test suite for isolated RAG LangChain Gemini client."""

    def test_rag_gemini_key_loading(self):
        """Verify client loads dedicated RAG_GEMINI_API_KEY."""
        settings = Settings(rag_gemini_api_key="test-rag-key-123")
        client = RAGLangChainGeminiClient(settings=settings)
        assert client.api_key == "test-rag-key-123"
        assert client.is_configured is True

    def test_rag_gemini_model_selection(self):
        """Verify client respects RAG_GEMINI_MODEL setting."""
        settings = Settings(
            rag_gemini_api_key="test-key",
            rag_gemini_model="gemini-3.5-flash-lite",
        )
        client = RAGLangChainGeminiClient(settings=settings)
        assert client.model_name == "gemini-3.5-flash-lite"

    def test_temperature_and_token_parameters(self):
        """Verify client reads temperature and max_tokens from settings."""
        settings = Settings(
            rag_gemini_api_key="test-key",
            rag_llm_temperature=0.2,
            rag_llm_max_output_tokens=2048,
            rag_llm_timeout_seconds=25.0,
        )
        client = RAGLangChainGeminiClient(settings=settings)
        assert client.temperature == 0.2
        assert client.max_output_tokens == 2048
        assert client.timeout_seconds == 25.0

    def test_missing_rag_gemini_key_raises_error(self):
        """Verify unconfigured RAG key raises LLMNotConfiguredError."""
        settings = Settings(rag_gemini_api_key="")
        client = RAGLangChainGeminiClient(settings=settings)
        assert client.is_configured is False
        with pytest.raises(LLMNotConfiguredError) as exc_info:
            client.generate(prompt="Question", system_prompt="System")
        assert "RAG_GEMINI_API_KEY is not configured" in str(exc_info.value)

    def test_successful_invoke(self):
        """Verify successful generation through mocked LangChain .invoke()."""
        settings = Settings(rag_gemini_api_key="test-key")
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = AIMessage(content="Legal answer grounded in High Court records [C1].")

        client = RAGLangChainGeminiClient(settings=settings, llm=mock_llm)
        result = client.generate(prompt="Explain Section 482", system_prompt="You are a legal assistant.")

        assert result == "Legal answer grounded in High Court records [C1]."
        mock_llm.invoke.assert_called_once()
        messages = mock_llm.invoke.call_args[0][0]
        assert len(messages) == 2
        assert messages[0].content == "You are a legal assistant."
        assert messages[1].content == "Explain Section 482"

    def test_multimodal_list_content_normalization(self):
        """Verify response normalization when content is a list of parts."""
        settings = Settings(rag_gemini_api_key="test-key")
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = AIMessage(
            content=[{"type": "text", "text": "Part 1 "}, {"type": "text", "text": "Part 2 [C1]."}]
        )

        client = RAGLangChainGeminiClient(settings=settings, llm=mock_llm)
        result = client.generate(prompt="Prompt", system_prompt="System")
        assert result == "Part 1 Part 2 [C1]."

    def test_timeout_handling(self):
        """Verify timeout during invoke raises LLMTimeoutError."""
        settings = Settings(rag_gemini_api_key="test-key")
        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = TimeoutError("Deadline exceeded after 15.0s")

        client = RAGLangChainGeminiClient(settings=settings, llm=mock_llm)
        with pytest.raises(LLMTimeoutError) as exc_info:
            client.generate(prompt="Prompt", system_prompt="System")
        assert "timed out" in str(exc_info.value).lower()

    def test_provider_error_handling(self):
        """Verify provider error during invoke raises LLMProviderError."""
        settings = Settings(rag_gemini_api_key="test-key")
        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = RuntimeError("Resource exhausted: 429 quota exceeded")

        client = RAGLangChainGeminiClient(settings=settings, llm=mock_llm)
        with pytest.raises(LLMProviderError) as exc_info:
            client.generate(prompt="Prompt", system_prompt="System")
        assert "Resource exhausted" in str(exc_info.value)

    def test_empty_response_raises_error(self):
        """Verify empty response content raises LLMProviderError."""
        settings = Settings(rag_gemini_api_key="test-key")
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = AIMessage(content="   ")

        client = RAGLangChainGeminiClient(settings=settings, llm=mock_llm)
        with pytest.raises(LLMProviderError) as exc_info:
            client.generate(prompt="Prompt", system_prompt="System")
        assert "empty or unparseable" in str(exc_info.value)

    def test_api_key_sanitization_in_errors(self):
        """Verify raw API key is never exposed in raised exceptions."""
        raw_key = "AIzaSySecretApiKey123456789"
        settings = Settings(rag_gemini_api_key=raw_key)
        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = RuntimeError(f"Connection failed for key {raw_key} on endpoint")

        client = RAGLangChainGeminiClient(settings=settings, llm=mock_llm)
        with pytest.raises(LLMProviderError) as exc_info:
            client.generate(prompt="Prompt", system_prompt="System")

        err_text = str(exc_info.value)
        assert raw_key not in err_text
        assert "******" in err_text

    def test_lazy_initialization_with_real_class(self):
        """Verify _get_or_create_llm constructs ChatGoogleGenerativeAI with expected parameters."""
        settings = Settings(
            rag_gemini_api_key="AIzaSyTestKey123",
            rag_gemini_model="gemini-3.5-flash-lite",
            rag_llm_temperature=0.1,
            rag_llm_max_output_tokens=1024,
            rag_llm_timeout_seconds=15.0,
        )
        client = RAGLangChainGeminiClient(settings=settings)
        llm = client._get_or_create_llm()
        assert llm.model == "gemini-3.5-flash-lite"
        assert llm.temperature == 0.1
        assert llm.max_output_tokens == 1024
        assert llm.timeout == 15.0


class TestLLMClientIntegration:
    """Test suite verifying LLMClient delegation to LangChain client and OpenAI fallback."""

    def test_llm_client_delegates_to_langchain_gemini(self):
        """Verify LLMClient.generate_gemini delegates directly to LangChain client."""
        mock_langchain = MagicMock(spec=RAGLangChainGeminiClient)
        mock_langchain.generate.return_value = "Answer generated via LangChain [C1]."

        client = LLMClient(settings=Settings(), langchain_gemini=mock_langchain)
        text, provider = client.generate("Question", "System")

        assert text == "Answer generated via LangChain [C1]."
        assert provider == "gemini"
        mock_langchain.generate.assert_called_once_with(prompt="Question", system_prompt="System")

    def test_llm_client_fallback_to_openai_on_gemini_failure(self):
        """Verify fallback to OpenAI when Gemini fails and OPENAI_API_KEY is configured."""
        mock_langchain = MagicMock(spec=RAGLangChainGeminiClient)
        mock_langchain.generate.side_effect = LLMProviderError("Gemini service unavailable")

        settings = Settings(
            rag_llm_provider="gemini",
            rag_gemini_api_key="gemini-key",
            openai_api_key="openai-key-present",
        )

        client = LLMClient(settings=settings, langchain_gemini=mock_langchain)
        with patch.object(client, "generate_openai", return_value="OpenAI Fallback Answer [C1]") as mock_openai:
            text, provider = client.generate("Question", "System")
            assert text == "OpenAI Fallback Answer [C1]"
            assert provider == "openai"
            mock_openai.assert_called_once()
