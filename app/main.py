"""FastAPI application wiring for the Market News Assistant.

Commit 1 wires GET /health and POST /reset. Subsequent commits add POST /ingest,
GET /companies/{ticker}/timeline, GET /companies/{ticker}/sentiment and POST /chat.
"""
from __future__ import annotations

from fastapi import FastAPI

from app.config import get_config
from app.db import (
    init_db, reset_all, get_events_for_ticker, get_sentiments_for_ticker,
    is_deleted_ticker,
)
from app.ingest import ingest_feed
from app.chat import chat_response
from app.schemas import ChatResponse, IngestResponse, ResetResponse, SentimentResponse, TimelineResponse


def create_app() -> FastAPI:
    app = FastAPI(title="Market News Assistant", version="0.1.0")

    # Ensure the SQLite schema exists as soon as the app object is created so
    # both `uvicorn` and FastAPI TestClient see the tables without relying on
    # the (sometimes unreliable under TestClient) @app.on_event("startup").
    init_db()

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        """Container readiness probe. Always returns 200 when the process is up."""
        return {"status": "ok"}

    @app.post("/reset", response_model=dict, tags=["ops"])
    def reset() -> dict[str, str]:
        """Wipes all companies, articles, events, sentiments, deleted-ticker
        flags and chat sessions. Returns {"status": "ok"}."""
        reset_all()
        return {"status": "ok"}

    @app.post("/ingest", response_model=IngestResponse, tags=["ingest"])
    def ingest(body: dict) -> IngestResponse:
        """Reliably ingest the full feed: pagination, rate limits, errors,
        timeouts, truncated JSON, overlap dedup, validation, version resolution,
        HTML cleaning. Returns {"stored": n, "rejected": [ids]}."""
        feed_url = body.get("feed_url") or get_config().FEED_BASE_URL
        result = ingest_feed(feed_url)
        return IngestResponse(stored=result["stored"], rejected=result["rejected"])

    @app.get("/companies/{ticker}/timeline", response_model=TimelineResponse, tags=["companies"])
    def timeline(ticker: str) -> TimelineResponse:
        """Deduplicated, merged events for a company (chronological). Unknown or
        deleted tickers return an empty events list."""
        if is_deleted_ticker(ticker):
            return TimelineResponse(ticker=ticker.upper(), events=[])
        events = get_events_for_ticker(ticker)
        return TimelineResponse(ticker=ticker.upper(), events=events)

    @app.get("/companies/{ticker}/sentiment", response_model=SentimentResponse, tags=["companies"])
    def sentiment(ticker: str) -> SentimentResponse:
        """Per-company sentiment with exact quotes. Unknown or deleted tickers
        return an empty articles list."""
        if is_deleted_ticker(ticker):
            return SentimentResponse(ticker=ticker.upper(), articles=[])
        articles = get_sentiments_for_ticker(ticker)
        return SentimentResponse(ticker=ticker.upper(), articles=articles)

    @app.post("/chat", response_model=ChatResponse, tags=["chat"])
    def chat(body: dict) -> ChatResponse:
        """Route a user message: timeline / sentiment / compare / delete /
        cancelled / clarify / refuse / out_of_scope, with per-session memory
        and two-step delete confirmation."""
        session_id = body.get("session_id") or "default"
        message = body.get("message") or ""
        return chat_response(session_id, message)

    return app


app = create_app()
