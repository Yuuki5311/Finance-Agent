from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://fa:fa@localhost:5432/finance_agent"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-me-in-production-32chars"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7
    market: str = "CN"
    data_provider_market: str = "baostock"
    data_provider_fundamentals: str = "akshare"
    data_provider_announcements: str = "akshare"
    # DeepSeek API (OpenAI-compatible). Legacy deepseek-chat / deepseek-reasoner
    # were retired 2026-07-24; use deepseek-flash or deepseek-v4-pro.
    llm_lite_base_url: str = "https://api.deepseek.com"
    llm_lite_model: str = "deepseek-flash"
    llm_lite_api_key: str = ""
    llm_reasoner_base_url: str = "https://api.deepseek.com"
    llm_reasoner_model: str = "deepseek-v4-pro"
    llm_reasoner_api_key: str = ""
    llm_coder_base_url: str = "https://api.deepseek.com"
    llm_coder_model: str = "deepseek-flash"
    llm_coder_api_key: str = ""
    # Admin low-balance banner when latest USD snapshot is below this.
    llm_balance_alert_usd: float = 5.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
