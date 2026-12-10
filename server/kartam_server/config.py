from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables prefixed KARTAM_ (e.g. KARTAM_PLANNER_URL)."""

    model_config = SettingsConfigDict(env_prefix="KARTAM_", env_file=".env", extra="ignore")

    host: str = "0.0.0.0"
    port: int = 8765
    # Per-device auth (see devices.py). Unset = no auth: for local development only.
    devices_file: str | None = None  # e.g. devices.json; manage with python -m ...devices
    token_secret: str | None = None  # signs session tokens; random per start if unset
    token_ttl_s: int = 900  # session tokens are only needed to open the WebSocket

    planner_url: str | None = None  # Mancha: https://llm-dev-mancha.bharatgen.dev
    planner_model: str = "bharatgen-param"
    planner_thinking: bool = False  # Param's reasoning mode: far too slow for live commands
    planner_api_key: str = "EMPTY"  # set via KARTAM_PLANNER_API_KEY; never commit it
    asr_url: str | None = None  # Mancha, same base URL
    asr_model: str = "shrutam-2.5"
    # Empty = auto-detect. shrutam-2.5 handles Hindi, Hinglish and English on auto
    # (2026-12-10); shrutam2 wrote English in Devanagari, so don't use it for commands.
    asr_language: str | None = None
    asr_api_key: str = "EMPTY"  # set via KARTAM_ASR_API_KEY; never commit it
    # Chosen by scripts/bench_mancha.py on 2026-12-10: Patram read and located controls on a
    # screen better and 3x faster than Kimi-VL-A3B-Thinking (whose thinking can't be disabled).
    vision_model: str = "Patram1.5-7B"
    # Conversation ("hi", questions, jokes, advice). Empty = the planner model.
    chat_model: str = ""
    # Intent router's LLM member (router.py). Empty = the planner model.
    router_model: str = ""
    route_timeout_s: float = 3.0  # then the planner takes it
    # Start the planner's first step while the router decides: hides ~0.6 s on tasks, costs
    # one extra planner call per utterance that turns out to be chat.
    speculate_planner: bool = True
    tts_model: str = "sooktam2"  # Mancha /v1/audio/speech; ~8 s per sentence today

    action_timeout_s: float = 10.0
    confirm_timeout_s: float = 20.0
    max_planner_steps: int = 15


settings = Settings()
