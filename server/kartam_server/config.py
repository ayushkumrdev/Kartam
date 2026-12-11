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
    # Tried in order when the planner/chat model fails (models.py); a failed model is skipped
    # for a minute. 2026-12-11: Param stopped answering while these two kept working.
    text_fallback_models: str = "gemma-4-31b,Qwen3.8-27B"
    asr_url: str | None = None  # Mancha, same base URL
    # Indic Conformer, called once per language in asr_languages (the user's first) at the same
    # time; the matcher picks the transcript. Measured in asr.py: 35/40 commands right, against
    # 22/40 for shrutam-2.5 on auto-detect. Empty asr_languages = one call, auto-detect.
    asr_model: str = "indic-transcribe-flex"
    asr_languages: str = "hi,en"
    asr_fallback_model: str = "shrutam-2.5"  # only when every pinned call failed; "" = none
    asr_timeout_s: float = 8.0
    asr_api_key: str = "EMPTY"  # set via KARTAM_ASR_API_KEY; never commit it
    # Chosen by scripts/bench_mancha.py on 2026-12-10: Patram read and located controls on a
    # screen better and 3x faster than Kimi-VL-A3B-Thinking (whose thinking can't be disabled).
    vision_model: str = "Patram1.5-7B"
    vision_fallback_models: str = "Qwen3.8-27B"  # also 5/5 pointing, ~2.4 s (2026-12-11)
    translate_model: str = "param-translate"  # then the text models (text_fallback_models)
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
