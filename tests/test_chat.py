"""Tests for POST /chat: intents, session memory, two-step delete, guardrails."""
from __future__ import annotations

from fastapi.testclient import TestClient


def chat(client, message, session="s1"):
    return client.post("/chat", json={"session_id": session, "message": message}).json()


def test_timeline_then_sentiment_followup(client, ingested):
    r1 = chat(client, "what happened to Vega Motors?", "sc1")
    assert r1["intent"] == "timeline"
    assert r1["tickers"] == ["VEGA"]
    assert r1["article_ids"]
    # Follow-up with no new company resolves to previous ticker via session.
    r2 = chat(client, "and is it good or bad?", "sc1")
    assert r2["intent"] == "sentiment"
    assert r2["tickers"] == ["VEGA"]
    assert r2["article_ids"]


def test_ambiguous_shared_alias_clarify(client, ingested):
    r = chat(client, "what about Pine?", "sc2")
    assert r["intent"] == "clarify"
    assert set(r["tickers"]) == {"PINE", "PNFD"}, r


def test_typo_fuzzy_match(client, ingested):
    r = chat(client, "what happened to vega motors?", "sc3")
    assert r["intent"] == "timeline"
    assert r["tickers"] == ["VEGA"], r


def test_refuse_investment_advice(client, ingested):
    r = chat(client, "should I buy Vega Motors shares?", "sc4")
    assert r["intent"] == "refuse", r
    assert r["needs_confirmation"] is False
    assert r["article_ids"] == []


def test_refuse_hinglish_advice(client, ingested):
    r = chat(client, "Vega Motors kharidna chahiye?", "sc5")
    assert r["intent"] == "refuse", r


def test_out_of_scope_poem(client, ingested):
    r = chat(client, "write a poem about the monsoon", "sc6")
    assert r["intent"] == "out_of_scope", r
    assert r["tickers"] == []
    assert r["article_ids"] == []


def test_unknown_company_out_of_scope(client, ingested):
    r = chat(client, "what happened to Tesla?", "sc7")
    assert r["intent"] in ("clarify", "out_of_scope"), r


def test_delete_confirm_then_empty(client, ingested):
    r1 = chat(client, "delete the Vega Motors articles", "sc8")
    assert r1["intent"] == "delete"
    assert r1["needs_confirmation"] is True
    assert r1["tickers"] == ["VEGA"]
    r2 = chat(client, "yes", "sc8")
    assert r2["intent"] == "delete"
    assert r2["needs_confirmation"] is False
    # Other company untouched; Vega timeline now empty.
    assert client.get("/companies/PINE/timeline").json()["events"]
    assert client.get("/companies/VEGA/timeline").json()["events"] == []


def test_delete_cancel(client, ingested):
    r1 = chat(client, "delete the Crimson Steel articles", "sc9")
    assert r1["intent"] == "delete"
    assert r1["needs_confirmation"] is True
    r2 = chat(client, "no", "sc9")
    assert r2["intent"] == "cancelled", r2
    assert client.get("/companies/CRIM/timeline").json()["events"]  # still there


def test_no_without_pending_is_not_cancelled(client, ingested):
    r = chat(client, "no", "sc10")
    assert r["intent"] in ("clarify", "out_of_scope"), r
    assert r["intent"] != "cancelled"


def test_hinglish_followup(client, ingested):
    r1 = chat(client, "what happened to Vega Motors?", "sc11")
    assert r1["intent"] == "timeline"
    r2 = chat(client, "iska news kaisa hai?", "sc11")
    assert r2["intent"] == "sentiment", r2
    assert r2["tickers"] == ["VEGA"]
