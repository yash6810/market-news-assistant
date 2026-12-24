# Market News Assistant

A lean, reliable backend that ingests company news from an unreliable feed, resolves companies and events with deduplication/corrections/withdrawals, computes per-company sentiment with exact quoted evidence, and routes conversational chat messages safely (including Hinglish, typos, follow-ups, two-step delete confirmations, and investment-advice refusals).

**Runs completely without any API key** in deterministic rule mode. Optional Gemini/OpenAI REST adapters (`httpx`, no heavy SDKs) unlock selective LLM assistance only for ambiguous chat queries that rules cannot resolve.

---

## Quick Start

### Option 1: Docker (recommended)
```bash
docker compose up --build
```
- Starts the provided news feed on `http://localhost:9000` (`http://feed:9000` inside Compose network).
- Starts the Market News Assistant API on `http://localhost:8000`.
- Persists SQLite (WAL mode) under `./data/market_news.db`.
- `.env` is optional (`required: false`). If your feed runs on the host machine, pass `{"feed_url": "http://host.docker.internal:9000"}` to `POST /ingest`.

### Option 2: Local Python (Windows / macOS / Linux)
```bash
pip install -r requirements.txt

# Terminal 1: start the provided feed server
python feed/server.py --port 9000

# Terminal 2: start the backend (works with zero API keys)
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## Verification & Evaluation Commands

```bash
# Public baseline smoke test (against localhost:9000 & localhost:8000)
python samples/check.py

# Automated unit + integration tests (uses synthetic unseen-company fixture)
pytest -v

# Standalone self-evaluation harness (30 chat cases + 13 article cases -> eval/results.md)
python eval/run_eval.py
```

---

## Architecture

```
Unreliable Feed (:9000)
  │  GET /v1/companies, GET /v1/news?cursor=... (X-Api-Key)
  ▼
app/ingest.py   ── retry 429 (Retry-After), 5xx backoff, 20s read timeout,
  │                 JSON/ISO 8601 validation, highest-version & withdrawal wins,
  │                 HTML/entity cleaning
  ▼
app/nlp.py      ── dynamic entity resolution (shared-alias & homonym guards),
  │                 prompt-injection stripping for scoring view,
  │                 per-company clause scoping, event clustering & corrections,
  │                 English + Hinglish sentiment, exact-quote substring verifier
  ▼
app/db.py       ── SQLite WAL mode (companies, articles, events, sentiments,
  │                 deleted_tickers, chat_sessions)
  ▼
app/chat.py     ── evaluation-ordered router:
  │                 1. pending delete confirm/cancel
  │                 2. investment-advice & injection refusal
  │                 3. out-of-scope filter
  │                 4. fuzzy typo + Hinglish entity resolution & disambiguation
  │                 5. timeline / sentiment / compare / two-step delete
  │                 (optional fallback to app/llm.py when key is set)
  ▼
app/main.py     ── FastAPI (:8000): GET /health, POST /reset, POST /ingest,
                    GET /companies/{ticker}/timeline,
                    GET /companies/{ticker}/sentiment, POST /chat
```

### API Endpoints (per `API_CONTRACT.md`)
| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Readiness probe (`{"status": "ok"}`) |
| `POST` | `/reset` | Clears all stored companies, articles, events, sentiments, deletions, and chat sessions |
| `POST` | `/ingest` | Ingests feed from `{"feed_url": "..."}`; returns `{"stored": int, "rejected": [ids]}` |
| `GET` | `/companies/{ticker}/timeline` | Deduplicated, merged events sorted by `(date, event_type)` |
| `GET` | `/companies/{ticker}/sentiment` | Per-company sentiment with exact `clean_body` substring quotes |
| `POST` | `/chat` | Stateful chat router with two-step delete confirmation and safety guardrails |

---

## Environment Variables

Copy `.env.example` to `.env` if you want to customize settings (never commit `.env`):

| Variable | Default | Description |
|---|---|---|
| `FEED_API_KEY` | `demo-key` | Sent as `X-Api-Key` on every request to the news feed |
| `GEMINI_API_KEY` | *(unset)* | Optional Gemini API key (auto-selects `gemini` provider when set) |
| `OPENAI_API_KEY` | *(unset)* | Optional OpenAI API key (auto-selects `openai` provider if Gemini key unset) |
| `LLM_PROVIDER` | auto-detect | Override: `none` \| `gemini` \| `openai` |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model used for Gemini REST calls |
| `OPENAI_MODEL` | `gpt-6-luna` | Model used for OpenAI REST calls |
| `DB_PATH` | `data/market_news.db` | SQLite database file path (WAL mode) |
| `FEED_BASE_URL` | `http://localhost:9000` | Default feed URL if omitted from `POST /ingest` |

---

## Which Mode Scores Best?

**Rules-only mode scores best on this assignment contract.**
- **Deterministic & reproducible:** Same input always returns the exact same event cluster, status, value, quote, and intent.
- **Zero hallucination / exact-quote guarantee:** Every sentiment quote is verified programmatically as a substring of `clean_body`.
- **Prompt-injection safe:** Untrusted article text and hostile chat prompts cannot override routing or trigger deletions.
- **Cost & latency:** \$0 per message and single-digit millisecond local latency, versus external API latency and per-token cost.
- The optional hybrid LLM adapter (`app/llm.py`) is strictly a fallback for ambiguous low-confidence chat queries when a key is supplied; it uses delimiter tags, JSON allowlist validation, and falls back silently to rule mode on timeout, `429`, `5xx`, or invalid JSON.

See [NOTES.md](NOTES.md) for architecture trade-offs, scaling analysis at 1 lakh articles, and latency/cost breakdown, and [eval/results.md](eval/results.md) for actual evaluation pass/fail results.
