from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://recon:recon_dev_pass@localhost:55432/reconledger"
    database_sync_url: str = "postgresql://recon:recon_dev_pass@localhost:55432/reconledger"
    erp_readonly_database_url: str = "postgresql://erp_readonly:erp_readonly_pass@localhost:55432/reconledger"

    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "dev-only-jwt-secret-change-in-production-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480
    approval_hmac_secret: str = "dev-only-approval-hmac-secret-change-in-prod-32bytes"
    pii_redaction_enabled: bool = True

    default_materiality_usd: float = 250.00
    default_confidence_threshold: float = 0.90
    max_retrieval_attempts: int = 2
    max_token_budget: int = 24000

    litellm_mode: str = "auto"
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    groq_api_key: str = ""
    gemini_api_key: str = ""
    slm_model: str = "groq/llama-3.3-70b-versatile"
    frontier_model: str = "anthropic/claude-3-5-sonnet-20241022"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 384

    otel_service_name: str = "reconledger-ai"
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"
    langfuse_host: str = "http://localhost:3001"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
