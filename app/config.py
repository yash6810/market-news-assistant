"""Environment configuration for the Market News Assistant.

Reads GEMINI_API_KEY / OPENAI_API_KEY (optional) and FEED_API_KEY from the
environment. The service starts and serves every endpoint without any API key
using deterministic rules; keys only unlock selective LLM assistance.
"""
from __future__ import annotations

import os
from functools import lru_cache


class Config:
    # --- Feed access -----------------------------------------------------
    # API key sent as X-Api-Key on every feed request (default demo-key).
    FEED_API_KEY: str = os.environ.get("FEED_API_KEY") or "demo-key"

    # Optional LLM keys (never committed).
    GEMINI_API_KEY: str | None = os.environ.get("GEMINI_API_KEY") or None
    OPENAI_API_KEY: str | None = os.environ.get("OPENAI_API_KEY") or None
    GEMINI_MODEL: str = os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    OPENAI_MODEL: str = os.environ.get("OPENAI_MODEL") or "gpt-6-luna"
    LLM_PROVIDER: str = (
        os.environ.get("LLM_PROVIDER")
        or ("gemini" if os.environ.get("GEMINI_API_KEY") else
            "openai" if os.environ.get("OPENAI_API_KEY") else "none")
    )  # none | gemini | openai

    # --- Database --------------------------------------------------------
    DB_PATH: str = os.environ.get("DB_PATH") or "data/market_news.db"

    # --- Feed client tuning ---------------------------------------------
    FEED_BASE_URL: str = os.environ.get("FEED_BASE_URL") or "http://localhost:9000"
    REQUEST_TIMEOUT_CONNECT: float = 5.0
    REQUEST_TIMEOUT_READ: float = 20.0      # feed can sleep 8s on a page
    REQUEST_TIMEOUT_WRITE: float = 10.0
    REQUEST_TIMEOUT_POOL: float = 5.0
    PAGE_PACE_SECONDS: float = 0.55          # gentle pacing under 4 req / 2s
    MAX_RETRIES: int = 5                     # per request (5xx / network)
    RETRY_BACKOFF_BASE: float = 0.5
    RETRY_BACKOFF_CAP: float = 30.0
    RETRY_AFTER_DEFAULT: float = 2.0
    RETRY_AFTER_CAP: float = 60.0
    VISITED_CURSOR_LIMIT: int = 200          # guard against infinite cursor loops

    @classmethod
    def llm_enabled(cls) -> bool:
        """True only when a provider is selected AND a key is present."""
        return cls.LLM_PROVIDER in {"gemini", "openai"} and bool(
            cls.GEMINI_API_KEY or cls.OPENAI_API_KEY
        )


@lru_cache(maxsize=1)
def get_config() -> Config:
    return Config()
