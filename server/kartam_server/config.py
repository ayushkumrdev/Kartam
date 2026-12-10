from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables prefixed KARTAM_ (e.g. KARTAM_PLANNER_URL)."""

    model_config = SettingsConfigDict(env_prefix="KARTAM_", env_file=".env", extra="ignore")

    host: str = "0.0.0.0"
    port: int = 8765
    auth_token: str | None = None  # required in production; clients send it as ?token=

    planner_url: str | None = None  # Mancha: https://llm-dev-mancha.bharatgen.dev
    planner_model: str = "bharatgen-param"
    planner_api_key: str = "EMPTY"  # set via KARTAM_PLANNER_API_KEY; never commit it
    asr_url: str | None = None  # Mancha, same base URL
    asr_model: str = "shrutam-2.5"
    asr_language: str | None = "hi"  # Shrutam language hint; empty to auto-detect
    asr_api_key: str = "EMPTY"  # set via KARTAM_ASR_API_KEY; never commit it

    action_timeout_s: float = 10.0
    confirm_timeout_s: float = 20.0
    max_planner_steps: int = 15


settings = Settings()
