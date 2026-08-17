from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration.

    Defaults assume a process running outside Docker against the Postgres
    port published by docker-compose.yml (localhost:5432). Inside the
    backend container, docker-compose.yml's `env_file: .env` overrides
    POSTGRES_HOST to the "postgres" service hostname. No .env is loaded
    here automatically so local/test runs never accidentally pick up the
    container-only hostname.
    """

    postgres_user: str = "incident_commander"
    postgres_password: str = "change_me"
    postgres_db: str = "incident_commander"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    # "mock" requires no API key and makes no network calls -- the default,
    # so the project always runs at ₹0 without any configuration. Set to
    # "gemini" (and GEMINI_API_KEY) to use the real provider.
    llm_provider: Literal["mock", "gemini"] = "mock"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-2.0-flash"

    model_config = SettingsConfigDict(extra="ignore")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
