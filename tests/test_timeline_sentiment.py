"""Tests for timeline and sentiment endpoints (exact-quote guarantee)."""
from __future__ import annotations

from fastapi.testclient import TestClient


def _article_sentiments(client: TestClient, ticker: str):
    return client.get(f"/companies/{ticker}/sentiment").json()["articles"]


def test_vega_timeline(client: TestClient, ingested):
    r = client.get("/companies/VEGA/timeline")
    assert r.status_code == 200
    events = r.json()["events"]
    by_type = {e["event_type"]: e for e in events}
    assert by_type["recall"]["value"] == 15000
    assert by_type["recall"]["status"] == "confirmed"
    assert by_type["recall"]["date"] == "2026-10-02"
    assert set(by_type["recall"]["article_ids"]) == {"u02", "u03", "u04"}
    assert by_type["results"]["status"] == "confirmed"


def test_pine_acquisition_denied(client: TestClient, ingested):
    r = client.get("/companies/PINE/timeline")
    events = r.json()["events"]
    acqs = [e for e in events if e["event_type"] == "acquisition"]
    assert acqs[0]["status"] == "denied"
    assert acqs[0]["date"] == "2026-10-05"


def test_oceanic_withdrawn_empty(client: TestClient, ingested):
    assert client.get("/companies/OCEA/timeline").json()["events"] == []
    assert client.get("/companies/OCEA/sentiment").json()["articles"] == []


def test_unknown_ticker_empty(client: TestClient, ingested):
    assert client.get("/companies/NOPE/timeline").json() == {"ticker": "NOPE", "events": []}
    assert client.get("/companies/NOPE/sentiment").json() == {"ticker": "NOPE", "articles": []}


def test_lotus_mixed_sentiment(client: TestClient, ingested):
    arts = _article_sentiments(client, "LOTU")
    mixed = [a for a in arts if a["sentiment"] == "mixed"]
    assert mixed, arts
    assert mixed[0]["quote"]


def test_hinglish_negative(client: TestClient, ingested):
    arts = _article_sentiments(client, "PINE")
    neg = [a for a in arts if a["sentiment"] == "negative"]
    assert neg, arts


def test_exact_quote_guarantee(client: TestClient, ingested):
    """Every sentiment quote must be an exact substring of the cleaned body."""
    from app.db import get_article
    for ticker in ["VEGA", "PINE", "OCEA", "CRIM", "LOTU"]:
        for a in _article_sentiments(client, ticker):
            body = (get_article(a["article_id"]) or {}).get("clean_body") or ""
            assert a["quote"] in body, (ticker, a)
