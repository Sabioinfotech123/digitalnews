"""Dedicated LangChain Google Gemini client for AK News RAG Legal Assistant.

Provides isolated, lazily-initialized Gemini text generation exclusively for
the LegalAnswerService using langchain-google-genai and langchain-core.
"""

from __future__ import annotations

import logging
from typing import Any, List, Optional, Union

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from app.core.config import Settings, get_settings

logger = logging.getLogger("aknews.rag.langchain_gemini")


class RAGLangChainGeminiClient:
    """Isolated LangChain Gemini client for RAG Legal Assistant."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        llm: Optional[Any] = None,
    ) -> None:
        """Initialize the client.

        Args:
            settings: Optional application settings. If omitted, fetched via get_settings().
            llm: Optional pre-initialized ChatGoogleGenerativeAI instance (used for testing).
        """
        self.settings = settings or get_settings()
        self._llm = llm

    @property
    def api_key(self) -> str:
        """Read dedicated RAG Gemini API key."""
        return getattr(self.settings, "rag_gemini_api_key", "").strip()

    @property
    def model_name(self) -> str:
        """Read dedicated RAG Gemini model name."""
        return getattr(self.settings, "rag_gemini_model", "").strip() or "gemini-3.5-flash-lite"

    @property
    def temperature(self) -> float:
        """Read RAG LLM temperature."""
        return getattr(self.settings, "rag_llm_temperature", 0.1)

    @property
    def max_output_tokens(self) -> int:
        """Read RAG LLM max output tokens."""
        return getattr(self.settings, "rag_llm_max_output_tokens", 1024)

    @property
    def timeout_seconds(self) -> float:
        """Read RAG LLM timeout seconds."""
        return getattr(self.settings, "rag_llm_timeout_seconds", 15.0)

    @property
    def is_configured(self) -> bool:
        """Check if dedicated RAG Gemini key is present."""
        return bool(self.api_key)

    def _sanitize(self, message: str) -> str:
        """Sanitize error message to ensure no API key appears in logs or exceptions."""
        key = self.api_key
        if key and len(key) > 4:
            message = message.replace(key, "******")
        return message

    def _get_or_create_llm(self) -> Any:
        """Lazily initialize ChatGoogleGenerativeAI instance."""
        if self._llm is not None:
            return self._llm

        key = self.api_key
        if not key:
            # Import exception lazily from answer_service to prevent circular import
            from app.services.rag.answer_service import LLMNotConfiguredError

            raise LLMNotConfiguredError(
                "RAG_GEMINI_API_KEY is not configured. "
                "Add your dedicated Gemini API key to RAG_GEMINI_API_KEY in backend/.env."
            )

        from langchain_google_genai import ChatGoogleGenerativeAI

        logger.info(
            "Initializing LangChain ChatGoogleGenerativeAI: model=%s, temp=%.2f, max_tokens=%d, timeout=%.1fs",
            self.model_name,
            self.temperature,
            self.max_output_tokens,
            self.timeout_seconds,
        )

        # Pass google_api_key for langchain_google_genai compatibility
        self._llm = ChatGoogleGenerativeAI(
            model=self.model_name,
            google_api_key=key,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            timeout=self.timeout_seconds,
        )
        return self._llm

    def _normalize_content(self, content: Union[str, List[Any], Any]) -> str:
        """Normalize various AIMessage content formats into a clean string."""
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: List[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and "text" in item:
                    parts.append(str(item["text"]))
                elif hasattr(item, "text"):
                    parts.append(str(item.text))
                else:
                    parts.append(str(item))
            return "".join(parts).strip()
        return str(content or "").strip()

    def generate(self, prompt: str, system_prompt: str) -> str:
        """Execute synchronous completion via ChatGoogleGenerativeAI.invoke().

        Args:
            prompt: User question with retrieved legal evidence.
            system_prompt: Strict legal grounding instructions.

        Returns:
            Validated, normalized string response.

        Raises:
            LLMNotConfiguredError: If RAG_GEMINI_API_KEY is missing.
            LLMTimeoutError: If Gemini request times out.
            LLMProviderError: If Gemini provider returns an error or empty content.
        """
        # Import exceptions from answer_service
        from app.services.rag.answer_service import (
            LLMNotConfiguredError,
            LLMProviderError,
            LLMTimeoutError,
        )

        if not self.is_configured and self._llm is None:
            raise LLMNotConfiguredError(
                "RAG_GEMINI_API_KEY is not configured. "
                "Add your dedicated Gemini API key to RAG_GEMINI_API_KEY in backend/.env."
            )

        llm = self._get_or_create_llm()
        messages: List[BaseMessage] = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=prompt),
        ]

        try:
            response = llm.invoke(messages)
        except Exception as exc:
            err_msg = self._sanitize(str(exc))
            err_lower = err_msg.lower()

            # Detect timeout / deadline conditions
            if (
                "timed out" in err_lower
                or "timeout" in err_lower
                or "deadline" in err_lower
                or "504" in err_lower
                or isinstance(exc, TimeoutError)
            ):
                logger.warning("LangChain Gemini request timed out: %s", err_msg)
                raise LLMTimeoutError(f"LangChain Gemini request timed out: {err_msg}") from exc

            logger.error("LangChain Gemini provider error: %s", err_msg)
            raise LLMProviderError(f"LangChain Gemini provider error: {err_msg}") from exc

        # Extract and validate content
        raw_content = getattr(response, "content", None)
        text = self._normalize_content(raw_content)

        if not text:
            raise LLMProviderError("LangChain Gemini returned an empty or unparseable response.")

        return text
