"""Application settings loaded from environment variables / .env file."""
from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI providers (optional). Gemini takes priority because of its generous free tier.
    gemini_api_key: str = ""
    openai_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    openai_model: str = "gpt-4o-mini"

    # Affiliate
    shopee_affiliate_sub_id: str = ""
    accesstrade_publisher_id: str = ""

    # Server / storage
    host: str = "0.0.0.0"
    port: int = 8000
    storage_dir: Path = Field(default=Path("storage"))

    # Defaults for the renderer
    default_voice: str = "vi-VN-HoaiMyNeural"
    default_rate: str = "+0%"
    width: int = 1080
    height: int = 1920
    fps: int = 30


settings = Settings()
settings.storage_dir.mkdir(parents=True, exist_ok=True)
