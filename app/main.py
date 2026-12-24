"""FastAPI application wiring for the Market News Assistant.

Commit 1 wires GET /health and POST /reset. Subsequent commits add POST /ingest,
GET /companies/{ticker}/timeline, GET /companies/{ticker}/sentiment and POST /chat.
"""
from __future__ import annotations

from fastapi import FastAPI

from app.db import init_db, reset_all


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

    return app


app = create_app()
