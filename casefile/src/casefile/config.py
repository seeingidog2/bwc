from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Config from env (prefix CASEFILE_) or a gitignored .env file. Never commit secrets."""

    model_config = SettingsConfigDict(env_prefix="CASEFILE_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://casefile:casefile@localhost:5432/casefile"
    test_database_url: str = "postgresql+psycopg://casefile:casefile@localhost:5432/casefile_test"

    default_max_open_per_agency: int = 3
    default_max_new_per_week: int = 5

    # Request drafting. Florida allows anonymous requests, so requester_name is optional;
    # reply_to is required so the agency can respond (use a dedicated mailbox).
    requester_name: str | None = None
    reply_to: str | None = None
    fee_estimate_threshold: int = 25  # "send an estimate first if over $N"

    follow_up_days: int = 10  # follow-up reminder after submit / each agency reply
    approved_stale_days: int = 2  # `request due` nags about approved-but-unsubmitted
    timezone: str = "America/New_York"
    operator_name: str | None = None  # recorded on human events; defaults to $USER

    # LLM via OpenRouter (OpenAI-compatible). Key read from OPENROUTER_API_KEY.
    openrouter_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENROUTER_API_KEY", "CASEFILE_OPENROUTER_API_KEY"),
    )
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "anthropic/claude-sonnet-5.5"
    llm_timeout_s: float = 60.0

    # Email ingestion
    classify_threshold: float = 0.85  # below this, the email goes to the review queue
    auto_apply: bool = True  # False = every email goes to review
    gmail_label: str = "casefile"
    gmail_client_secrets: str = ".secrets/gmail_client.json"
    gmail_token: str = ".secrets/gmail_token.json"
    data_dir: str = "data"  # raw .eml + attachments under data/inbox/, media under data/media/

    # Footage pre-production (all local; models download once from the Hugging Face hub)
    whisper_model: str = "large-v3-turbo"  # faster-whisper name; "small.en" for quick tests
    whisper_device: str = "auto"  # CTranslate2 has no Metal backend: CPU on macOS
    whisper_compute_type: str = "int8"
    asr_language: str | None = None  # None = auto-detect per file ("en", "es", ...)
    asr_prompt_names: bool = True  # prime Whisper with the case's names (better spelling)
    hf_token: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("HF_TOKEN", "CASEFILE_HF_TOKEN")
    )
    diarize_model: str = "pyannote/speaker-diarization-community-1"
    diarize_device: str = "auto"  # torch device: auto = Apple GPU (mps) if present, else cpu
    ner_model: str = "en_core_web_sm"  # spaCy model for PERSON detection; "" disables
    profanity_wordlist: str | None = None  # path; default is the packaged profanity_en.txt
    flag_pad_profanity_s: float = 0.1  # mute padding around each word (Whisper timing jitter)
    flag_pad_pii_s: float = 0.25
    sync_min_peak_ratio: float = 2.0  # below this, an offset is stored as not confident
    sync_max_lag_s: float | None = None  # bound the search if you know the clips are close
    fetch_max_bytes: int = 20 * 1024**3
    proxy_height: int = 720

    # Narration voice (M7). ElevenLabs is paid: every take is cached by (text, voice, model,
    # format) so the same line is never billed twice. Key read from ELEVENLABS_API_KEY.
    elevenlabs_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("ELEVENLABS_API_KEY", "CASEFILE_ELEVENLABS_API_KEY"),
    )
    elevenlabs_base_url: str = "https://api.elevenlabs.io"
    elevenlabs_voice_id: str | None = None  # pick a voice in the ElevenLabs library
    elevenlabs_model: str = "eleven_multilingual_v2"
    elevenlabs_output_format: str = "mp3_44100_128"
    elevenlabs_timeout_s: float = 120.0

    # Render (M7): the Remotion project with the Episode composition
    remotion_dir: str = "../style-guide"

    # Redaction (M8): local ONNX detectors, pinned by sha256. Default: <data_dir>/models
    models_dir: str | None = None
    redact_coreml: bool = True  # Apple Neural Engine for the face model; CPU fallback

    # YouTube (M9): read-only Data + Analytics APIs. The OAuth client defaults to the Gmail one
    # (same GCP project; enable YouTube Data API v3 and YouTube Analytics API there).
    youtube_client_secrets: str | None = None
    youtube_token: str = ".secrets/youtube_token.json"
    youtube_refetch_days: int = 35  # analytics are revised for days (revenue for weeks)
    youtube_window_days: int = 28  # "first N days" views: compares old and new videos fairly

    @property
    def youtube_client_secrets_path(self) -> Path:
        return Path(self.youtube_client_secrets or self.gmail_client_secrets)

    @property
    def models_path(self) -> Path:
        return Path(self.models_dir) if self.models_dir else Path(self.data_dir) / "models"

    @field_validator("openrouter_api_key", "hf_token", "elevenlabs_api_key", mode="before")
    @classmethod
    def _blank_secret_is_unset(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
