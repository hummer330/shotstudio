from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "local"
    cors_origins: str = "http://localhost:5173"
    database_url: str = "postgresql+psycopg://shotstudio:shotstudio@localhost:55432/shotstudio"
    anthropic_api_key: str | None = Field(default=None, repr=False)
    agent_writer_model: str = "claude-opus-4-8"
    agent_critic_model: str = "claude-opus-4-8"
    runway_api_key: str | None = Field(default=None, repr=False)
    google_ai_api_key: str | None = Field(default=None, repr=False)
    tiktok_client_key: str | None = Field(default=None, repr=False)
    tiktok_client_secret: str | None = Field(default=None, repr=False)

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
