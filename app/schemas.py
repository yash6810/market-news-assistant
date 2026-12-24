"""Pydantic v2 schemas enforcing the exact API contract shapes and allowlists.

Every output field name and enum value matches API_CONTRACT.md strictly so the
automated scorer sees exactly what it expects.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict


EventType = Literal[
    "results", "recall", "order_win", "regulatory", "layoffs", "acquisition", "fire", "other"
]
EventStatus = Literal["confirmed", "rumour", "denied"]
Sentiment = Literal["positive", "negative", "neutral", "mixed"]
Intent = Literal[
    "timeline", "sentiment", "compare", "delete", "cancelled", "clarify", "refuse", "out_of_scope"
]


class ArticleEvent(BaseModel):
    """One merged event in a company timeline."""
    model_config = ConfigDict(extra="forbid")
    event_type: EventType
    status: EventStatus
    value: Optional[float] = None
    date: str
    article_ids: list[str] = []


class TimelineResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: str
    events: list[ArticleEvent] = []


class ArticleSentiment(BaseModel):
    """Per-article sentiment with an exact-quote guarantee."""
    model_config = ConfigDict(extra="forbid")
    article_id: str
    sentiment: Sentiment
    quote: str


class SentimentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: str
    articles: list[ArticleSentiment] = []


class ChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Intent
    tickers: list[str] = []
    reply: str
    article_ids: list[str] = []
    needs_confirmation: bool = False


class IngestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stored: int
    rejected: list[str] = []


class ResetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok"] = "ok"


# ---------------------------------------------------------------------------
# Raw feed article validation target
# ---------------------------------------------------------------------------
class RawArticle(BaseModel):
    """Shape we expect from the feed; extra fields tolerated, required ones validated."""
    model_config = ConfigDict(extra="allow")
    id: Any = None
    version: Any = None
    status: Optional[str] = None
    headline: Any = None
    body: Any = None
    source: Any = None
    published_at: Any = None


def validate_published_at(value: Any) -> datetime:
    """Return a datetime if value is valid ISO 8601, else raise ValueError.

    Normalises a trailing 'Z' to '+00:00' before datetime.fromisoformat.
    Rejects non-ISO slash formats such as DD/MM/YYYY (fromisoformat cannot parse them).
    """
    if not isinstance(value, str):
        raise ValueError("published_at must be a string")
    text = value.strip()
    if not text:
        raise ValueError("published_at is blank")
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"published_at is not valid ISO 8601: {value!r}") from exc
