"""Pytest configuration: an in-process unreliable feed server + a TestClient.

A fresh temp SQLite DB is used for every session. The feed server is started
once per session (port 9117); each test function resets the app via POST /reset
and re-ingests, so traps (500 / slow page / truncated JSON) re-arm on every
ingest because they trigger on cursor 0.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading

import pytest
from http.server import ThreadingHTTPServer
from fastapi.testclient import TestClient

# Add repo root and force a throwaway DB *before* importing feed/app modules.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ["DB_PATH"] = str(pathlib.Path(tempfile.gettempdir()) / "mna_test.db")
os.environ.setdefault("FEED_API_KEY", "demo-key")

import feed.server as fs  # noqa: E402
from app.main import create_app  # noqa: E402

FEED_PORT = 9117
FIXTURE = pathlib.Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "unseen_data.json"


@pytest.fixture(scope="session")
def feed_base_url():
    fs.DATA.update(json.loads(FIXTURE.read_text()))
    srv = ThreadingHTTPServer(("127.0.0.1", FEED_PORT), fs.Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{FEED_PORT}"
    srv.shutdown()


@pytest.fixture
def client(feed_base_url):
    c = TestClient(create_app())
    c.post("/reset")
    yield c


@pytest.fixture
def ingested(client, feed_base_url):
    r = client.post("/ingest", json={"feed_url": feed_base_url})
    assert r.status_code == 200, r.text
    return r.json()
