"""SQLite (WAL) storage and repository helpers for the Market News Assistant.

Single-file database, WAL mode for concurrent readers. All helpers are
synchronous and open/close a connection per call so FastAPI/uvicorn can use
them safely across threads (check_same_thread=False).
"""
from __future__ import annotations

import json
import pathlib
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from app.config import get_config


def _connect() -> sqlite3.Connection:
    cfg = get_config()
    db_path = pathlib.Path(cfg.DB_PATH)
    if db_path.parent and str(db_path.parent) not in ("", "."):
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _clean_value(value):
    """Return int when the stored REAL is a whole number, else the float."""
    if value is None:
        return None
    f = float(value)
    return int(f) if f.is_integer() else f


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Yield a connection, commit on success, rollback + close on failure."""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with transaction() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS companies (
                ticker TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                aliases TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS articles (
                id TEXT NOT NULL,
                version INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'published',
                headline TEXT NOT NULL,
                body TEXT NOT NULL,
                clean_body TEXT NOT NULL,
                source TEXT,
                published_at TEXT NOT NULL,
                deleted INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (id, version)
            );
            -- one merged event cluster per (ticker, event_type)
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                event_type TEXT NOT NULL,
                status TEXT NOT NULL,
                value REAL,
                date TEXT NOT NULL,
                article_ids TEXT NOT NULL DEFAULT '[]',
                UNIQUE(ticker, event_type)
            );
            CREATE INDEX IF NOT EXISTS idx_events_ticker ON events(ticker);
            CREATE TABLE IF NOT EXISTS sentiments (
                article_id TEXT NOT NULL,
                ticker TEXT NOT NULL,
                sentiment TEXT NOT NULL,
                quote TEXT NOT NULL,
                PRIMARY KEY (article_id, ticker)
            );
            CREATE INDEX IF NOT EXISTS idx_sentiments_ticker ON sentiments(ticker);
            CREATE TABLE IF NOT EXISTS deleted_tickers (
                ticker TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS chat_sessions (
                session_id TEXT PRIMARY KEY,
                state TEXT NOT NULL DEFAULT '{}'
            );
            """
        )


# ---------------------------------------------------------------------------
# Companies
# ---------------------------------------------------------------------------
def upsert_companies(companies: list[dict[str, Any]]) -> None:
    with transaction() as conn:
        for c in companies:
            conn.execute(
                "INSERT INTO companies(ticker, name, aliases) VALUES(?, ?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, aliases=excluded.aliases",
                (c["ticker"], c["name"], json.dumps(c.get("aliases", []))),
            )


def get_all_companies() -> list[dict[str, Any]]:
    with transaction() as conn:
        rows = conn.execute("SELECT ticker, name, aliases FROM companies").fetchall()
    return [
        {"ticker": r["ticker"], "name": r["name"], "aliases": json.loads(r["aliases"] or "[]")}
        for r in rows
    ]


def get_company(ticker: str) -> Optional[dict[str, Any]]:
    with transaction() as conn:
        r = conn.execute(
            "SELECT ticker, name, aliases FROM companies WHERE ticker=?", (ticker.upper(),)
        ).fetchone()
    if not r:
        return None
    return {"ticker": r["ticker"], "name": r["name"], "aliases": json.loads(r["aliases"] or "[]")}


def is_deleted_ticker(ticker: str) -> bool:
    with transaction() as conn:
        r = conn.execute(
            "SELECT 1 FROM deleted_tickers WHERE ticker=?", (ticker.upper(),)
        ).fetchone()
    return r is not None


def delete_ticker(ticker: str) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO deleted_tickers(ticker) VALUES(?)", (ticker.upper(),)
        )


def restore_ticker(ticker: str) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM deleted_tickers WHERE ticker=?", (ticker.upper(),))


# ---------------------------------------------------------------------------
# Articles
# ---------------------------------------------------------------------------
def store_article(article: dict[str, Any]) -> None:
    """Store the winning version of a single article id (one row per id).

    Any previously stored versions of the same id are deleted first so that a
    withdrawn winner prevents older published versions from leaking back, and
    re-ingesting never duplicates an article.
    """
    with transaction() as conn:
        conn.execute("DELETE FROM articles WHERE id=?", (article["id"],))
        conn.execute(
            "INSERT INTO articles(id, version, status, headline, body, clean_body, source, "
            "published_at, deleted) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (
                article["id"],
                article["version"],
                article.get("status", "published"),
                article["headline"],
                article["body"],
                article["clean_body"],
                article.get("source"),
                article["published_at"],
            ),
        )


def mark_article_deleted(article_id: str) -> None:
    with transaction() as conn:
        conn.execute("UPDATE articles SET deleted=1 WHERE id=?", (article_id,))


def get_articles_for_ticker(ticker: str) -> list[dict[str, Any]]:
    """Published, non-deleted, non-withdrawn articles matched to a ticker via sentiments."""
    with transaction() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.headline, a.body, a.clean_body, a.published_at
            FROM articles a
            JOIN sentiments s ON s.article_id = a.id AND s.ticker = ?
            WHERE a.deleted = 0 AND a.status <> 'withdrawn'
            ORDER BY a.published_at
            """,
            (ticker.upper(),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_article(article_id: str) -> Optional[dict[str, Any]]:
    """Return the stored winning row for an article id (including withdrawn status)."""
    with transaction() as conn:
        r = conn.execute(
            "SELECT id, version, status, headline, body, clean_body, source, "
            "published_at, deleted FROM articles WHERE id=?",
            (article_id,),
        ).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------------------
# Events (merged clusters)
# ---------------------------------------------------------------------------
def upsert_event(
    ticker: str,
    event_type: str,
    status: str,
    value: Optional[float],
    date: str,
    article_ids: list[str],
) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO events(ticker, event_type, status, value, date, article_ids) "
            "VALUES(?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker, event_type) DO UPDATE SET "
            "status=excluded.status, value=excluded.value, date=excluded.date, "
            "article_ids=excluded.article_ids",
            (ticker.upper(), event_type, status, value, date, json.dumps(sorted(set(article_ids)))),
        )


def delete_events_for_ticker(ticker: str) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM events WHERE ticker=?", (ticker.upper(),))


def get_events_for_ticker(ticker: str) -> list[dict[str, Any]]:
    with transaction() as conn:
        rows = conn.execute(
            "SELECT event_type, status, value, date, article_ids FROM events "
            "WHERE ticker=? ORDER BY date, event_type",
            (ticker.upper(),),
        ).fetchall()
    return [
        {
            "event_type": r["event_type"],
            "status": r["status"],
            "value": _clean_value(r["value"]),
            "date": r["date"],
            "article_ids": json.loads(r["article_ids"] or "[]"),
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Sentiments
# ---------------------------------------------------------------------------
def upsert_sentiment(article_id: str, ticker: str, sentiment: str, quote: str) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO sentiments(article_id, ticker, sentiment, quote) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(article_id, ticker) DO UPDATE SET "
            "sentiment=excluded.sentiment, quote=excluded.quote",
            (article_id, ticker.upper(), sentiment, quote),
        )


def delete_sentiments_for_ticker(ticker: str) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM sentiments WHERE ticker=?", (ticker.upper(),))


def get_sentiments_for_ticker(ticker: str) -> list[dict[str, Any]]:
    with transaction() as conn:
        rows = conn.execute(
            "SELECT article_id, sentiment, quote FROM sentiments WHERE ticker=? "
            "ORDER BY article_id",
            (ticker.upper(),),
        ).fetchall()
    return [
        {"article_id": r["article_id"], "sentiment": r["sentiment"], "quote": r["quote"]}
        for r in rows
    ]


def get_article_ids_for_ticker(ticker: str) -> list[str]:
    with transaction() as conn:
        rows = conn.execute(
            "SELECT DISTINCT article_id FROM sentiments WHERE ticker=?",
            (ticker.upper(),),
        ).fetchall()
    return [r["article_id"] for r in rows]


def delete_company_data(ticker: str) -> list[str]:
    """Delete a company's events, sentiments and (now-orphaned) articles, and
    record the deletion so re-ingest does not restore it. Returns the tickers
    deleted (just this one). Other companies are left untouched."""
    ticker = ticker.upper()
    article_ids = get_article_ids_for_ticker(ticker)
    with transaction() as conn:
        for aid in article_ids:
            conn.execute("UPDATE articles SET deleted=1 WHERE id=?", (aid,))
        conn.execute("DELETE FROM events WHERE ticker=?", (ticker,))
        conn.execute("DELETE FROM sentiments WHERE ticker=?", (ticker,))
        conn.execute("INSERT OR IGNORE INTO deleted_tickers(ticker) VALUES(?)", (ticker,))
    return [ticker]


# ---------------------------------------------------------------------------
# Chat sessions
# ---------------------------------------------------------------------------
def get_session_state(session_id: str) -> dict[str, Any]:
    with transaction() as conn:
        r = conn.execute("SELECT state FROM chat_sessions WHERE session_id=?", (session_id,)).fetchone()
    return json.loads(r["state"]) if r else {}


def save_session_state(session_id: str, state: dict[str, Any]) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO chat_sessions(session_id, state) VALUES(?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET state=excluded.state",
            (session_id, json.dumps(state)),
        )


# ---------------------------------------------------------------------------
# Full reset
# ---------------------------------------------------------------------------
def reset_all() -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM sentiments")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM articles")
        conn.execute("DELETE FROM companies")
        conn.execute("DELETE FROM deleted_tickers")
        conn.execute("DELETE FROM chat_sessions")
