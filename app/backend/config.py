"""
InformaticaProjectAnalysis — Application settings.

All configuration is read from environment variables (and an optional .env
file in the repo root).  Import the singleton:

    from app.backend.config import settings
    print(settings.port)
"""
from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Anthropic / Claude -------------------------------------------------
    anthropic_api_key: str = ""
    claude_model: str = "claude-sonnet-4-20250514"
    agent_timeout_secs: int = 60

    # --- Server -------------------------------------------------------------
    port: int = 8090
    host: str = "127.0.0.1"

    # --- Database -----------------------------------------------------------
    db_path: str = "app/data/jobs.db"

    # --- Watcher ------------------------------------------------------------
    watcher_enabled: bool = False
    watcher_dir: str = "./watch"
    watcher_poll_interval_secs: int = 30

    # --- Output -------------------------------------------------------------
    output_dir: str = "./output"

    # --- Security -----------------------------------------------------------
    secret_key: str = "change-this-to-a-random-secret"
    cors_origins: list[str] = Field(default_factory=list)
    https_mode: bool = False
    api_key: str = ""  # CI/CD API key; empty = disabled
    max_upload_size_mb: int = 100

    # --- Auth (v1.6) --------------------------------------------------------
    auth_enabled: bool = False                      # Set True to enforce JWT login
    jwt_secret: str = "change-this-jwt-secret"      # Override in production .env
    jwt_algorithm: str = "HS256"

    # --- Notifications ------------------------------------------------------
    webhook_url: str = ""
    webhook_secret: str = ""
    webhook_timeout_secs: int = 10

    # --- Logging ------------------------------------------------------------
    log_level: str = "INFO"

    # --- Auth ---------------------------------------------------------------
    auth_enabled: bool = False
    jwt_secret: str = "change-this-jwt-secret"

    # --- v1.8 AI Feature Flags ----------------------------------------------
    # Intelligence layer
    ai_risk_analysis: bool = True         # semantic risk detection
    ai_group_naming: bool = True          # human-readable group names
    ai_effort_calibration: bool = True    # expression-aware effort calibration
    ai_duplicate_detection: bool = True   # semantic duplicate detection
    ai_anomaly_detection: bool = True     # statistical outlier detection
    # Narrative layer
    ai_reviewer_brief: bool = True        # pre-review AI summary for Tech Lead
    ai_strategy_narrative: bool = True    # executive paragraph for Manager PDF
    # Chat
    chat_enabled: bool = True             # team chat against project strategy
    chat_history_limit: int = 50          # max messages to include as context


settings = Settings()
