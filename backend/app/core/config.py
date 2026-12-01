from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Digital News Platform API"
    app_version: str = "0.1.0"
    debug: bool = True

    database_url: str = "postgresql+psycopg2://digitalnews:digitalnews@localhost:5433/digitalnews"

    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    # S3-only media storage
    storage_backend: str = "s3"
    max_image_size_mb: int = 5
    max_video_size_mb: int = 100

    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_region: str = "us-east-1"
    aws_s3_bucket: str = "digitalnews-media-prod"
    aws_s3_public_base_url: str = "https://digitalnews-media-prod.s3.us-east-1.amazonaws.com"

    # Listen / read-aloud — uses Polly when True and AWS keys are set
    read_aloud_polly_enabled: bool = True

    admin_email: str = "admin@example.com"
    admin_password: str = "Admin@12345"
    admin_full_name: str = "Site Admin"

    # Local news — Google News RSS by default; set NEWS_API_KEY to use NewsAPI.org
    news_api_key: str = ""
    local_news_placeholder_image: str = (
        "https://placehold.co/1200x675/111111/ffffff/png?text=Local+News"
    )

    # AI verify (Local feed → Verified news). Provider: gemini | openai
    ai_verify_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Company RAG database settings (PostgreSQL 16.15 + pgvector on EC2)
    rag_db_host: str = "127.0.0.1"
    rag_db_port: int = 55433
    rag_db_name: str = "company_rag"
    rag_db_user: str = "rag_developer_readonly"
    rag_db_password: str = ""
    rag_db_schema: str = "rag"
    rag_db_sslmode: str = "prefer"
    rag_db_connect_timeout: int = 10
    rag_expected_embedding_dimension: int = 384
    rag_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    rag_default_top_k: int = 5
    rag_max_top_k: int = 50

    # RAG Retrieval Mode and Lexical Search Settings
    rag_retrieval_mode: str = "disabled"  # Options: 'lexical_ilike' | 'legacy_vector_diagnostic' | 'disabled'
    rag_lexical_timeout_seconds: float = 4.0
    rag_max_lexical_results: int = 5
    rag_max_query_length: int = 500
    rag_lexical_cache_size: int = 100
    rag_lexical_cache_ttl_seconds: int = 300

    # RAG Legal AI Assistant LLM Settings
    rag_llm_provider: str = "gemini"  # Options: 'gemini' | 'openai'
    rag_llm_temperature: float = 0.1
    rag_llm_timeout_seconds: float = 15.0
    rag_llm_max_output_tokens: int = 1024
    rag_gemini_api_key: str = ""
    rag_gemini_model: str = "gemini-3.5-flash-lite"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
