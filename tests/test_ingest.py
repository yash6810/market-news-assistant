"""Unit + integration tests for POST /ingest against the in-process feed."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_health(client: TestClient):
    assert client.get("/health").json() == {"status": "ok"}


def test_reset(client: TestClient):
    assert client.post("/reset").json() == {"status": "ok"}


def test_ingest_stores_and_rejects(client: TestClient, ingested):
    # u16 empty headline, u17 non-ISO slash date, u18 missing body are rejected.
    assert set(ingested["rejected"]) == {"u16", "u17", "u18"}
    assert ingested["stored"] >= 1


def test_ingest_idempotent(client: TestClient, ingested, feed_base_url):
    r2 = client.post("/ingest", json={"feed_url": feed_base_url})
    assert r2.status_code == 200
    assert r2.json()["stored"] == ingested["stored"]
    assert r2.json()["rejected"] == ingested["rejected"]


def test_version_update_wins(client: TestClient, ingested):
    """u05 v2 (250 crore) must win over v1 (200 crore)."""
    from app.db import get_article
    a = get_article("u05")
    assert a is not None
    assert a["version"] == 2
    assert "250 crore" in a["clean_body"]


def test_withdrawal_excludes_older_published(client: TestClient, ingested):
    """u08 v2 withdrawn must win over v1; Oceanic Logistics has no events."""
    from app.db import get_article
    a = get_article("u08")
    assert a is not None
    assert a["status"] == "withdrawn"
    r = client.get("/companies/OCEA/timeline")
    assert r.json()["events"] == []


def test_correction_uses_new_value(client: TestClient, ingested):
    """u04 correction: Vega recall value = 15000 (new), never 8000 (old)."""
    r = client.get("/companies/VEGA/timeline")
    events = r.json()["events"]
    recalls = [e for e in events if e["event_type"] == "recall"]
    assert recalls, events
    assert recalls[0]["value"] == 15000, recalls
    assert recalls[0]["article_ids"] == ["u02", "u03", "u04"], recalls


def test_pine_acquisition_rumour_to_denied(client: TestClient, ingested):
    r = client.get("/companies/PINE/timeline")
    events = r.json()["events"]
    acqs = [e for e in events if e["event_type"] == "acquisition"]
    assert acqs, events
    assert acqs[0]["status"] == "denied"
    assert set(acqs[0]["article_ids"]) == {"u06", "u07"}, acqs


def test_rejected_preserves_order_unique(client: TestClient, ingested):
    assert ingested["rejected"] == list(dict.fromkeys(ingested["rejected"]))
