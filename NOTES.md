# Engineering Notes — Market News Assistant

## 1. Three Decisions and What Was Rejected

### Decision A: SQLite (WAL mode) over Postgres / in-memory dicts
- **Chosen:** Single-file SQLite (`data/market_news.db`) with `PRAGMA journal_mode=WAL` and `synchronous=NORMAL`, parameterized SQL, and explicit tables (`companies`, `articles`, `events`, `sentiments`, `deleted_tickers`, `chat_sessions`).
- **Rejected:**
  - *In-memory Python dicts:* Loses state on restart, breaks Docker persistence across container restarts, and cannot demonstrate clean relational constraints (`PRIMARY KEY`, `UNIQUE`, foreign-key semantics).
  - *Postgres / Redis:* Overkill for a lean single-service backend; adds operational dependencies, slower local startup, and harder reviewer setup.

### Decision B: Rule-first hybrid over pure LLM pipeline
- **Chosen:** Deterministic Python rules for ingestion validation, versioning, HTML cleaning, entity resolution, event extraction, exact-quote sentiment, safety guardrails, and two-step delete confirmations. Optional raw-`httpx` REST adapter (`app/llm.py`) for Gemini/OpenAI is only invoked as a fallback when rules cannot resolve a chat query and an API key is configured.
- **Rejected:**
  - *Pure LLM pipeline:* Non-deterministic, susceptible to prompt injection inside article bodies and user messages, cannot guarantee exact `clean_body` substring quotes without post-verification, incurs per-request latency/cost, and fails completely when run without an API key.
  - *Heavy LLM SDKs / LangChain:* Adds dependency bloat and obscures simple HTTP retry/timeout/fallback control flow.

### Decision C: Deterministic clause + token clustering over vector embeddings
- **Chosen:** Dynamic regex entity matcher (built from `/v1/companies` with zero hard-coding), sentence/clause scoping for multi-company articles, and token-overlap / correction / rumour-to-denial merging grouped by `(ticker, event_type)`.
- **Rejected:**
  - *Vector DB + embeddings:* Requires an embedding model or external API, adds memory/disk overhead, complicates Docker builds, and is unnecessary when the core contract centers on structured entity, date-window, and correction merging.

**Note on re-ingest after delete:** User-confirmed deleted tickers are stored in `deleted_tickers` and preserved across re-ingests so a user's explicit deletion is not silently undone by the next `POST /ingest`. Only `POST /reset` clears `deleted_tickers`.

---

## 2. When We Call the LLM vs. When We Do Not

| Task | LLM called? | Why |
|---|---|---|
| Feed validation, retries, pagination, version resolution | **No** | Must be 100% deterministic, fast, and contract-strict |
| HTML stripping & entity decoding | **No** | Deterministic parsing via `html.unescape` + regex |
| Exact-quote verification (`quote in clean_body`) | **No** | Programmatic substring guarantee; never trust a model's quote verbatim |
| Investment-advice & prompt-injection refusals | **No** | Security boundary must never depend on a probabilistic model |
| Two-step delete confirmation & cancel state | **No** | Destructive mutations require strict session-state transitions |
| High-confidence timeline / sentiment / compare / typo chat | **No** | Rules already resolve in ~28 ms at \$0 cost with 30/30 eval accuracy |
| Ambiguous chat queries rules cannot resolve (when key is set) | **Yes (fallback)** | Wrapped in `<user>...</user>` delimiters, `timeout=8.0s`, allowlist-validated JSON, silent fallback to rules on `429` / `5xx` / timeout / invalid JSON |

---

## 3. One Case Where an AI Tool Was Wrong (and How It Was Caught)

During development and verification of this repository, **three concrete bugs** introduced in the initial generated code were caught by running `pytest` and inspecting `app/`:

1. **Case-insensitive ticker match broke shared-alias disambiguation (`app/chat.py`).**
   - The initial shared-alias ambiguity guard checked `_word_boundary_regex(ticker).search(message)`, reusing a helper compiled with `re.I`. When a company's ticker happened to match the lowercase/titlecase shared alias (e.g. ticker `PINE` vs shared alias `"Pine"` owned by both `PINE` and `PNFD`), `"what about Pine?"` resolved silently to `PINE` instead of returning `clarify` for `["PINE", "PNFD"]`.
   - **Caught by:** `tests/test_chat.py::test_ambiguous_shared_alias_clarify`.
   - **Fix:** Switched the exact-ticker check inside `_shared_alias_ambiguity()` to a case-sensitive word-boundary regex (`re.search(r"\b" + re.escape(ticker) + r"\b", message)`), so only explicit uppercase `"PINE"` (or full name `"Pine Pharma"`) disambiguates.

2. **`get_article()` hid withdrawn rows and omitted `version`/`status` (`app/db.py`).**
   - `get_article()` only selected `id, clean_body` and filtered `status <> 'withdrawn'`. Both `test_version_update_wins` (`KeyError: 'version'`) and `test_withdrawal_excludes_older_published` (`None`) failed even though ingestion actually stored the right winning version.
   - **Fix:** Updated `get_article()` to return the full winning row (`id`, `version`, `status`, `headline`, `body`, `clean_body`, `source`, `published_at`, `deleted`).

3. **Broken evaluation script assumptions (`eval/run_eval.py`).**
   - The initial eval script called `GET /reset` instead of `POST /reset`, used mismatched `session_id`s across multi-turn follow-up cases, had a 3-tuple instead of a 2-tuple in `article_cases`, and used a 10s ingest timeout against a feed that intentionally sleeps 8s+ and returns 429/500.
   - **Fix:** Fixed HTTP methods/timeouts, aligned multi-turn session IDs, logged subprocess output to the temp directory, and added real latency measurements.

---

## 4. What Breaks at 1 Lakh (100,000) Articles

| Bottleneck | Why it breaks at 100k articles | Production fix |
|---|---|---|
| **SQLite single-writer lock** | Concurrent ingestion + chat session writes serialize on the database file lock and hit `SQLITE_BUSY` | Move to Postgres (or partitioned storage) with connection pooling and WAL/read replicas |
| **Synchronous blocking `POST /ingest`** | Ingesting 100k articles over a paginated API inside one HTTP request times out clients/proxies | Return `202 Accepted` with a job ID; process pages asynchronously in a worker queue with checkpointed cursors |
| **Pairwise event deduplication (O(N²) per ticker)** | Comparing every article against every prior article of the same ticker degrades quadratically | Bucket candidates by `(ticker, event_type, 14-day window)` and use MinHash/LSH or inverted token indices |
| **Full-table regex entity matching** | Running every company regex across every article body scales as `O(articles × companies)` | Build an Aho-Corasick automaton once per company snapshot for linear-time multi-pattern matching |
| **Unbounded timeline/sentiment responses & session rows** | Returning thousands of events or storing stale chat sessions indefinitely inflates latency and DB size | Add pagination (`limit`/`cursor`), date-range filters, covering indexes, and TTL cleanup for inactive `chat_sessions` |

---

## 5. Cost and Response Time per Message

### Measured: Rules-Only Mode (Active Default, Zero API Keys)
Measured on Windows 11 / Python 3.11.9 against `uvicorn app.main:app --host 127.0.0.1 --port 8000` with a persistent `httpx.Client` across **27 chat requests** (timeline, sentiment follow-up, clarify, advice refusal, out-of-scope, Hinglish/typo, compare, delete prompt, cancel):
- **p50 latency:** **28.36 ms**
- **p95 latency:** **38.78 ms**
- **max latency:** **41.45 ms**
- **API cost per message:** **\$0.00**

*(Note: In `eval/run_eval.py`, creating a brand-new `httpx.Client` against `http://localhost:8000` on Windows adds ~2.5s per request due to IPv6 `::1` → IPv4 `127.0.0.1` fallback. Using `127.0.0.1` or a persistent HTTP client reflects true service latency.)*

### Estimated: Optional Hybrid LLM Fallback (When API Key Is Set)
Because no live LLM key was configured during this run, LLM numbers are **estimates**, not live measurements:
- **Trigger rate:** Only ambiguous chat messages that rules cannot resolve (0% on the 30-case eval set, typically ~5–15% in open-ended traffic).
- **Estimated per-call tokens:** ~350–500 input tokens (system instruction + known company list + delimited user message) + ~20–40 output tokens (compact JSON `{"intent": ..., "tickers": [...]}`).
- **Estimated per-call latency:** ~300–900 ms round-trip (capped at `timeout=8.0s` before falling back to rules).
- **Estimated per-call cost:** Fractions of a cent per fallback call with lightweight tiers (`gemini-3.5-flash-lite` or `gpt-6-luna`); at 10% fallback rate, amortized cost remains negligible relative to pure-LLM routing.

---

## 6. Known Limitations & Resolved Eval Findings

- **Latest evaluation (`eval/results.md`):** **43/43 passed** (30/30 chat cases, 13/13 article cases).
- **Bug fixed during eval review:** `events` originally had `UNIQUE(ticker, event_type)`, so a later `results` event (`ZENF` `n022`, `value=None`) silently overwrote the earlier merged `n001`/`n004` cluster (`value=120`). Replaced with `UNIQUE(ticker, event_type, date, article_ids)` and per-ticker replacement inside `app/ingest.py`.
- **Contradictory eval assertion fixed:** `SAHT` `n010` v2 is genuinely withdrawn, so `eval/run_eval.py` now verifies `n010` is excluded rather than expecting it to appear as an `order_win`.
- **Remaining rule-mode limitations:** Heavily paraphrased rumour denials, unseen regional Hinglish slang, and deeply nested multi-company clauses may still require the optional LLM fallback.
