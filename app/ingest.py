"""Resilient news-feed client for POST /ingest.

Handles the traps an unreliable feed can set (rate limits, 5xx, slow pages,
truncated JSON, overlapping pagination windows, network drops) without
hard-coding any feed-specific values. Rejects invalid records, resolves the
highest version per article id, stores companies + articles with HTML-cleaned
bodies, and keeps withdrawn winners so older published versions never leak back.
"""
from __future__ import annotations

import html
import json
import random
import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_config
import app.db as db
import app.nlp as nlp
from app.schemas import validate_published_at

_FEED_COMPANIES_PATH = "/v1/companies"
_FEED_NEWS_PATH = "/v1/news"


def _clean_html(text: str) -> str:
    """Decode HTML entities and strip tags, preserving punctuation/quotes.

    Whitespace is normalised but never aggressive enough to destroy exact-quote
    substrings; quotes are extracted from this same cleaned string so
    `quote in clean_body` holds by construction.
    """
    if not isinstance(text, str):
        return text
    unescaped = html.unescape(text)
    stripped = re.sub(r"<[^>]+>", " ", unescaped)
    return re.sub(r"\s+", " ", stripped).strip()


def _parse_retry_after(resp: httpx.Response, default: float, cap: float) -> float:
    try:
        return min(float(resp.headers.get("Retry-After", default)), cap)
    except (TypeError, ValueError):
        return default


def _backoff(attempt: int, base: float, cap: float) -> float:
    return min(base * (2 ** attempt) + random.uniform(0, 0.5), cap)


def _fetch_json(client: httpx.Client, url: str, params=None) -> Any:
    """Fetch one feed page with retries for 5xx/429/network errors and
    recovery from truncated JSON returned with HTTP 200."""
    cfg = get_config()
    last_error: Exception | None = None
    for attempt in range(cfg.MAX_RETRIES):
        try:
            resp = client.get(url, params=params,
                              headers={"X-Api-Key": cfg.FEED_API_KEY})
        except httpx.RequestError as exc:
            # Network drop -> retry with backoff + jitter.
            last_error = exc
            time.sleep(_backoff(attempt, cfg.RETRY_BACKOFF_BASE, cfg.RETRY_BACKOFF_CAP))
            continue

        status = resp.status_code
        if status == 429:
            # Sliding-window rate limit -> honour Retry-After (default + cap).
            time.sleep(_parse_retry_after(resp, cfg.RETRY_AFTER_DEFAULT, cfg.RETRY_AFTER_CAP))
            last_error = Exception("rate limited")
            continue
        if status == 401:
            raise Exception(f"feed rejected X-Api-Key (HTTP 401): {resp.text[:200]}")
        if 500 <= status < 600:
            # Transient server error -> exponential backoff + jitter.
            last_error = Exception(f"feed HTTP {status}")
            time.sleep(_backoff(attempt, cfg.RETRY_BACKOFF_BASE, cfg.RETRY_BACKOFF_CAP))
            continue
        if status == 200:
            try:
                return resp.json()
            except (json.JSONDecodeError, ValueError):
                # Truncated/malformed JSON despite HTTP 200 -> retry the page.
                last_error = Exception("malformed JSON")
                time.sleep(_backoff(attempt, cfg.RETRY_BACKOFF_BASE, cfg.RETRY_BACKOFF_CAP))
                continue
        # Non-retryable 4xx (other than 429/401).
        raise Exception(f"feed HTTP {status}: {resp.text[:200]}")

    raise last_error or Exception("feed request failed after retries")


def _validate_record(rec: Any) -> tuple[bool, str | None, str | None]:
    """Return (is_valid, rejected_id_or_none, reason).

    A record is valid only if id, headline and body are non-blank strings and
    published_at is valid ISO 8601. The rejected id is returned only when it is
    a non-empty string (caller decides whether to append it).
    """
    if not isinstance(rec, dict):
        return False, None, "not an object"
    rid = rec.get("id")
    rid_str = rid.strip() if isinstance(rid, str) and rid.strip() else None
    for field in ("headline", "body"):
        v = rec.get(field)
        if not isinstance(v, str) or v.strip() == "":
            return False, rid_str, f"missing or blank {field}"
    try:
        validate_published_at(rec.get("published_at"))
    except ValueError:
        return False, rid_str, "invalid published_at"
    return True, rid_str, None


def _timeout() -> httpx.Timeout:
    cfg = get_config()
    return httpx.Timeout(
        connect=cfg.REQUEST_TIMEOUT_CONNECT,
        read=cfg.REQUEST_TIMEOUT_READ,       # feed can sleep 8s on a page
        write=cfg.REQUEST_TIMEOUT_WRITE,
        pool=cfg.REQUEST_TIMEOUT_POOL,
    )


def ingest_feed(feed_url: str) -> dict[str, Any]:
    """Ingest the full feed. Returns {"stored": n, "rejected": [ids]}."""
    cfg = get_config()
    feed_url = feed_url.rstrip("/")
    base = f"{urlparse(feed_url).scheme}://{urlparse(feed_url).netloc}"

    rejected: list[str] = []
    seen_rejected: set[str] = set()

    all_valid: list[dict[str, Any]] = []

    with httpx.Client(timeout=_timeout()) as client:
        # 1) Companies (stored first; entity index is built dynamically from here).
        companies_payload = _fetch_json(client, base + _FEED_COMPANIES_PATH)
        comp_list = companies_payload.get("companies", []) if isinstance(companies_payload, dict) else []
        db.upsert_companies(comp_list)
        time.sleep(cfg.PAGE_PACE_SECONDS)

        # 2) News pages, cursor-paginated until next_cursor is None.
        cursor = 0
        visited: set[int] = set()
        while True:
            if cursor in visited or len(visited) > cfg.VISITED_CURSOR_LIMIT:
                break  # guard against accidental infinite cursor loops
            visited.add(cursor)

            data = _fetch_json(client, feed_url + _FEED_NEWS_PATH, params={"cursor": cursor})
            time.sleep(cfg.PAGE_PACE_SECONDS)

            if not isinstance(data, dict):
                break
            articles = data.get("articles") or []
            next_cursor = data.get("next_cursor")

            for rec in articles:
                valid, rid, _reason = _validate_record(rec)
                if valid:
                    all_valid.append(rec)
                elif rid and rid not in seen_rejected:
                    seen_rejected.add(rid)
                    rejected.append(rid)

            if next_cursor is None:
                break
            try:
                cursor = int(next_cursor)
            except (TypeError, ValueError):
                break

    # 3) Version resolution: collect ALL valid records first, then pick the
    #    highest numeric version per id (ties -> later-seen record wins).
    winners: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for rec in all_valid:
        rid = str(rec["id"]).strip()
        try:
            version = int(rec.get("version", 0))
        except (TypeError, ValueError):
            version = 0
        if rid not in winners:
            winners[rid] = rec
            order.append(rid)
        else:
            cur_version = int(winners[rid].get("version", 0))
            if version >= cur_version:   # higher wins; equal -> later seen wins
                winners[rid] = rec

    # 4) Store winning versions (one row per id; old versions deleted so a
    #    withdrawn winner prevents older published versions from leaking back).
    # Store winning versions (one row per id; old versions deleted so a
    # withdrawn winner prevents older published versions from leaking back),
    # then run NLP for events + per-company sentiment.
    cleaned: dict[str, dict[str, Any]] = {}
    stored = 0
    for rid in order:
        rec = winners[rid]
        status = str(rec.get("status") or "published").strip().lower()
        article = {
            "id": rid,
            "version": int(rec.get("version", 0)),
            "status": status,
            "headline": rec["headline"].strip(),
            "body": rec["body"].strip(),
            "clean_body": _clean_html(rec["body"]),
            "source": rec.get("source"),
            "published_at": str(rec["published_at"]).strip(),
        }
        db.store_article(article)
        cleaned[rid] = article
        stored += 1

    # Per-company events + sentiment for published (non-withdrawn) articles.
    # User-confirmed deleted tickers are preserved: no events/sentiments are
    # recreated for them on re-ingest.
    companies = db.get_all_companies()
    all_events: list[dict[str, Any]] = []
    for rid in order:
        if cleaned[rid]["status"] == "withdrawn":
            continue
        article = cleaned[rid]
        tickers, per_events, per_sent = nlp.process_article(article, companies)
        for ticker in tickers:
            if db.is_deleted_ticker(ticker):
                continue
            sentiment, quote = per_sent[ticker]
            db.upsert_sentiment(rid, ticker, sentiment, quote)
            for ev in per_events[ticker]:
                all_events.append(ev)

    # Replace merged event clusters per ticker (idempotent on re-ingest and
    # preserves multiple distinct events of the same event_type).
    merged_events = nlp.merge_events(all_events)
    for t in {m["ticker"] for m in merged_events}:
        if not db.is_deleted_ticker(t):
            db.delete_events_for_ticker(t)
    for m in merged_events:
        if not db.is_deleted_ticker(m["ticker"]):
            db.upsert_event(m["ticker"], m["event_type"], m["status"],
                            m["value"], m["date"], m["article_ids"])

    return {"stored": stored, "rejected": rejected}
