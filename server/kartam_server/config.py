from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables prefixed KARTAM_ (e.g. KARTAM_PLANNER_URL)."""

    model_config = SettingsConfigDict(env_prefix="KARTAM_", env_file=".env", extra="ignore")

    host: str = "0.0.0.0"
    port: int = 8765
    auth_token: str | None = None  # required in production; clients send it as ?token=

    planner_url: str | None = None  # e.g. http://gpu-node-1:8000 (vLLM serving Param2)
    planner_model: str = "param2-17b"
    planner_api_key: str = "EMPTY"  # set via KARTAM_PLANNER_API_KEY; never commit it
    asr_url: str | None = None  # e.g. http://gpu-node-2:8001
    asr_model: str = "whisper-large-v3-turbo"
    asr_api_key: str = "EMPTY"  # set via KARTAM_ASR_API_KEY; never commit it

    action_timeout_s: float = 10.0
    confirm_timeout_s: float = 20.0
    max_planner_steps: int = 15


settings = Settings()
