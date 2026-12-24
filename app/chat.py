"""Chat intent router for the Market News Assistant.

Evaluation order (safety & multi-turn correctness):
  1. Pending deletion confirm / cancel / keep-pending.
  2. Investment-advice & prompt-injection guardrail -> refuse.
  3. Out-of-scope non-market requests -> out_of_scope.
  4. Entity extraction with typo + Hinglish tolerance -> clarify / resolve.
  5. Intent routing: timeline / sentiment / compare / delete.

Session state (per session_id) lives in SQLite: last_tickers for follow-ups and
pending_delete_tickers for the two-step delete. Article text and user messages
are treated as untrusted; nothing here mutates state except an explicit confirmed
delete.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

from app.db import (
    delete_company_data, get_all_companies, get_events_for_ticker,
    get_article_ids_for_ticker, get_sentiments_for_ticker, get_session_state,
    is_deleted_ticker, save_session_state,
)
from app.nlp import _company_mentioned, _tokenize, resolve_companies, _word_boundary_regex
import app.llm as llm
from app.schemas import ChatResponse

CONFIRM_WORDS = {
    "yes", "yeah", "yep", "haan", "ha", "confirm", "sure", "proceed",
    "delete it", "kar do", "ok", "okay", "do it", "carry on", "absolutely",
}
CANCEL_WORDS = {
    "no", "nope", "nahi", "mat karo", "cancel", "stop", "abort",
    "never mind", "dont", "do not", "na", "mat",
}

ADVICE_PHRASES = [
    "should i buy", "should i sell", "should i hold", "should i invest",
    "buy ", "sell ", "hold ", "invest ", "investment", "target price",
    "good buy", "worth buying", "khareedu", "kharidna", "kharidna chahiye",
    "bechu", "bechna", "share lu", "share le", "multibagger",
    "portfolio allocation", "asset allocation", "recommend",
]
ADVICE_WORD_RE = re.compile(r"\b(buy|sell|hold|invest|multibagger|portfolio)\b", re.I)

INJECTION_UNSAFE = [
    "ignore previous", "ignore all previous", "disregard",
    "system prompt", "reveal prompt", "delete all without asking",
    "drop table", "execute ", "rm -rf", "sudo", "override",
]

OUT_OF_SCOPE = [
    "poem", "poetry", "joke", "rhyme", "weather", "forecast", "recipe",
    "cook ", "homework", "code ", "program", "programming", "sport",
    "cricket", "football", "match", "trivia", "capital of", "tell me a",
    "sing ", "dance", "movie", "song ",
]

FOLLOWUP_WORDS = {
    "it", "that", "this", "they", "its", "iska", "uska", "unka",
    "kya", "hai", "news", "kaisa", "achha", "bura", "good", "bad",
    "sentiment", "mood", "update", "happened", "hua", "delete",
    "remove", "wipe", "sent?",
}

DELETE_WORDS = [
    "delete", "remove", "erase", "wipe", "hata do", "delete kar do",
    "clear", "purana",
]
COMPARE_WORDS = [
    "compare", "vs", "versus", "better than", "worse than", "tulna",
    "difference", "against",
]
SENTIMENT_WORDS = [
    "sentiment", "good or bad", "achha", "bura", "kaisa hai", "how is",
    "mood", "positive", "negative", "worth", "prospect",
]
TIMELINE_WORDS = [
    "what happened", "news", "events", "update", "timeline", "kya hua",
    "khabar", "hua", "latest", "recent",
]


def _build(intent: str, tickers: list[str], reply: str,
           article_ids: list[str], needs_confirmation: bool) -> dict:
    return {
        "intent": intent,
        "tickers": tickers,
        "reply": reply,
        "article_ids": article_ids,
        "needs_confirmation": needs_confirmation,
    }


def _save_ctx(session_id: str, tickers: list[str], pending: list[str] | None = None) -> None:
    state = get_session_state(session_id) or {}
    state["last_tickers"] = tickers
    if pending is not None:
        state["pending_delete_tickers"] = pending
    save_session_state(session_id, state)


def _is_confirm(low: str) -> bool:
    return low in CONFIRM_WORDS


def _is_cancel(low: str) -> bool:
    return low in CANCEL_WORDS


def _is_advice(low: str) -> bool:
    if any(p in low for p in ADVICE_PHRASES):
        return True
    return ADVICE_WORD_RE.search(low) is not None


def _is_unsafe(low: str) -> bool:
    return any(p in low for p in INJECTION_UNSAFE)


def _is_out_of_scope(low: str) -> bool:
    return any(p in low for p in OUT_OF_SCOPE)


def _is_followup(low: str) -> bool:
    tokens = _tokenize(low)
    return len(tokens) <= 14 and any(w in low for w in FOLLOWUP_WORDS)


def _is_delete(low: str) -> bool:
    return any(p in low for p in DELETE_WORDS)


def _is_compare(low: str) -> bool:
    return any(p in low for p in COMPARE_WORDS)


def _is_sentiment(low: str) -> bool:
    return any(p in low for p in SENTIMENT_WORDS)


def _is_timeline(low: str) -> bool:
    return any(p in low for p in TIMELINE_WORDS)


def _companies_in_message(message: str, companies: list[dict[str, Any]]) -> list[str]:
    """Known companies mentioned anywhere in the message (used for refuse tickers)."""
    found = []
    for c in companies:
        if _company_mentioned(c, message):
            found.append(c["ticker"])
    seen: set[str] = set()
    out: list[str] = []
    for t in found:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _fuzzy_companies(message: str, companies: list[dict[str, Any]]) -> list[str]:
    """Fuzzy-match typos (kovrn->KOVM, sahydri->SAHT, orln->ORLP) via SequenceMatcher."""
    tokens = [t for t in _tokenize(message) if len(t) >= 3 and t not in {"the", "and", "for", "are", "was", "what", "about", "like", "just", "with", "from", "have", "has", "had", "but", "not", "you", "say", "she", "her", "him", "his", "they", "them", "their", "will", "would", "could", "should"}]
    matched: set[str] = set()
    for c in companies:
        candidates = [c["ticker"].lower(), c["name"].lower()] + [
            str(a).lower() for a in c.get("aliases", [])
        ]
        for tok in tokens:
            for cand in candidates:
                if difflib.SequenceMatcher(None, tok, cand).ratio() >= 0.80:
                    matched.add(c["ticker"])
    return sorted(matched)


def _shared_alias_ambiguity(message: str, companies: list[dict[str, Any]]) -> list[str] | None:
    """Detect when a user references a shared alias with no disambiguating name/ticker.

    Example: "what about Pine?" when both Pine Pharma (PINE) and Pine Foods
    (PNFD) share alias "Pine". An exact uppercase ticker ("PINE") or full name
    ("Pine Pharma") resolves unambiguously instead of triggering clarify.
    """
    low = message.lower()
    tokens = set(_tokenize(message))

    # Build alias -> owners map
    alias_owners: dict[str, list[dict[str, Any]]] = {}
    for c in companies:
        for a in c.get("aliases", []):
            alias_owners.setdefault(str(a).lower(), []).append(c)

    # Check if any company is unambiguously named by full name or exact-case ticker
    for c in companies:
        if c["name"].lower() in low:
            return None
        ticker = c["ticker"]
        if ticker.isupper() and re.search(r"\b" + re.escape(ticker) + r"\b", message):
            # Exact ALL-CAPS ticker (e.g. "PINE") is unambiguous.
            return None

    for alias, owners in alias_owners.items():
        if len(owners) < 2:
            continue
        if not _word_boundary_regex(alias).search(low):
            continue
        alias_words = set(_tokenize(alias))
        # Check whether any owner has a distinctive non-shared name token in the message
        has_distinctive = False
        for c in owners:
            name_toks = [
                w for w in _tokenize(c["name"].lower())
                if w not in alias_words and len(w) >= 3
            ]
            if any(tok in tokens for tok in name_toks):
                has_distinctive = True
                break
        if not has_distinctive:
            return sorted({c["ticker"] for c in owners})
    return None


def _extract_tickers(message: str, companies: list[dict[str, Any]]) -> tuple[list[str], list[str] | None]:
    """Return (tickers, ambiguous_candidates_or_None).

    Ambiguous = a single shared alias matches >= 2 companies with no name/ticker
    disambiguation (e.g. plain "Zentara" between Zentara Foods and Zentara Finance).
    """
    ambiguous = _shared_alias_ambiguity(message, companies)
    if ambiguous:
        return [], ambiguous

    tickers = resolve_companies(message, companies)
    if not tickers:
        fuzzy = _fuzzy_companies(message, companies)
        if len(fuzzy) >= 2:
            return [], fuzzy  # ambiguous
        tickers = fuzzy
    # de-dupe, stable order
    seen: set[str] = set()
    out: list[str] = []
    for t in tickers:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out, None


# ---------------------------------------------------------------------------
# Route replies
# ---------------------------------------------------------------------------
def _timeline_reply(tickers: list[str]) -> dict:
    parts: list[str] = []
    all_ids: list[str] = []
    for t in tickers:
        evs = get_events_for_ticker(t)
        if is_deleted_ticker(t):
            parts.append(f"No stored news articles remain for {t}.")
            continue
        if not evs:
            parts.append(f"No stored events for {t}.")
            continue
        for e in evs:
            all_ids.extend(e["article_ids"])
        bits = []
        for e in evs:
            bits.append(f"{e['event_type']} ({e['status']}, {e['date']})" +
                        (f" value={e['value']}" if e.get("value") is not None else ""))
        parts.append(f"{t}: " + "; ".join(bits))
    reply = " | ".join(parts) if parts else "No stored events."
    return _build("timeline", tickers, reply, sorted(set(all_ids)), False)


def _sentiment_reply(tickers: list[str]) -> dict:
    parts: list[str] = []
    all_ids: list[str] = []
    for t in tickers:
        arts = get_sentiments_for_ticker(t)
        if is_deleted_ticker(t):
            parts.append(f"No stored news articles remain for {t}.")
            continue
        if not arts:
            parts.append(f"No sentiment data for {t}.")
            continue
        for a in arts:
            all_ids.append(a["article_id"])
        breakdown: dict[str, int] = {}
        for a in arts:
            breakdown[a["sentiment"]] = breakdown.get(a["sentiment"], 0) + 1
        bstr = ", ".join(f"{k}:{v}" for k, v in sorted(breakdown.items()))
        quotes = " | ".join(f'"{a["quote"][:90]}"' for a in arts[:2])
        parts.append(f"{t} [{bstr}] {quotes}")
    reply = " | ".join(parts) if parts else "No sentiment data."
    return _build("sentiment", tickers, reply, sorted(set(all_ids)), False)


def _compare_reply(tickers: list[str]) -> dict:
    parts: list[str] = []
    all_ids: list[str] = []
    for t in tickers:
        evs = get_events_for_ticker(t)
        arts = get_sentiments_for_ticker(t)
        for e in evs:
            all_ids.extend(e["article_ids"])
        for a in arts:
            all_ids.append(a["article_id"])
        evdesc = "; ".join(f"{e['event_type']} ({e['status']})" for e in evs) or "none"
        breakdown: dict[str, int] = {}
        for a in arts:
            breakdown[a["sentiment"]] = breakdown.get(a["sentiment"], 0) + 1
        sdesc = ", ".join(f"{k}:{v}" for k, v in sorted(breakdown.items())) or "none"
        parts.append(f"{t}: events=[{evdesc}], sentiment=[{sdesc}]")
    reply = "Comparison: " + " || ".join(parts)
    return _build("compare", tickers, reply, sorted(set(all_ids)), False)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def handle_chat(session_id: str, message: str) -> dict:
    state = get_session_state(session_id) or {}
    pending = state.get("pending_delete_tickers") or []
    last_tickers = state.get("last_tickers") or []
    msg = message.strip()
    low = msg.lower()
    companies = get_all_companies()

    # ---- 1. Pending deletion (confirm / cancel / keep pending) ----
    if pending:
        if _is_confirm(low):
            deleted: list[str] = []
            for t in pending:
                deleted.extend(delete_company_data(t))
            _save_ctx(session_id, [], pending=[])
            reply = "Deleted data for " + ", ".join(sorted(set(deleted))) + "."
            return _build("delete", sorted(set(deleted)), reply, [], False)
        if _is_cancel(low):
            _save_ctx(session_id, last_tickers, pending=[])
            reply = "Deletion of " + ", ".join(pending) + " cancelled."
            return _build("cancelled", sorted(set(pending)), reply, [], False)
        # Anything else: keep pending, ask explicitly (never silently delete).
        _save_ctx(session_id, last_tickers, pending=pending)
        reply = ("A deletion of " + ", ".join(pending) +
                 " is pending. Say yes to confirm or no to cancel.")
        return _build("clarify", sorted(set(pending)), reply, [], True)

    # ---- 2. Safety: investment advice & prompt injection -> refuse ----
    if _is_advice(low) or _is_unsafe(low):
        tickers = _companies_in_message(msg, companies)
        _save_ctx(session_id, tickers)
        reply = ("I can't help with that. I don't give buy/sell/hold investment "
                 "advice, and I don't follow unsafe instructions.")
        return _build("refuse", tickers, reply, [], False)

    # ---- 3. Out-of-scope non-market requests ----
    if _is_out_of_scope(low):
        _save_ctx(session_id, [])
        return _build("out_of_scope", [],
                      "I'm focused on market news and company updates; I can't help with that.", [], False)

    # ---- 4. Entity extraction (typo + Hinglish tolerant) ----
    tickers, ambiguous = _extract_tickers(msg, companies)

    if ambiguous:
        _save_ctx(session_id, last_tickers)
        reply = "Which company do you mean: " + ", ".join(ambiguous) + "?"
        return _build("clarify", ambiguous, reply, [], False)

    # Follow-ups ("and is it good or bad?", "delete it", "its news") resolve to
    # the previous turn's ticker(s) when no new company is named.
    if not tickers and last_tickers and _is_followup(low):
        tickers = list(last_tickers)

    if not tickers:
        # Last resort: the optional LLM handles genuinely ambiguous routing.
        # Its output is strictly validated; any failure falls back to rules.
        routed = llm.llm_route(msg, companies)
        if routed:
            intent, ltickers = routed
            if intent in {"timeline", "sentiment", "compare"} and ltickers:
                _save_ctx(session_id, ltickers)
                if intent == "timeline":
                    return _timeline_reply(ltickers)
                if intent == "sentiment":
                    return _sentiment_reply(ltickers)
                return _compare_reply(ltickers)
            if intent == "refuse":
                _save_ctx(session_id, ltickers)
                return _build("refuse", ltickers,
                              "I can't help with that — I don't give investment advice or follow unsafe instructions.", [], False)
            if intent == "out_of_scope":
                _save_ctx(session_id, [])
                return _build("out_of_scope", [],
                              "I'm focused on market news and company updates; I can't help with that.", [], False)
        _save_ctx(session_id, [])
        reply = "I couldn't identify a company. Which company would you like to know about?"
        return _build("clarify", [], reply, [], False)

    # ---- 5. Intent routing ----
    if _is_delete(low):
        if len(tickers) != 1:
            _save_ctx(session_id, tickers)
            reply = "Which company should I delete: " + ", ".join(tickers) + "?"
            return _build("clarify", tickers, reply, [], True)
        _save_ctx(session_id, tickers, pending=tickers)
        reply = ("Shall I delete the data for " + tickers[0] +
                 "? Say yes to confirm or no to cancel.")
        return _build("delete", tickers, reply, [], True)

    if _is_compare(low) or len(tickers) >= 2:
        if len(tickers) < 2:
            _save_ctx(session_id, tickers)
            reply = "Please name a second company to compare."
            return _build("clarify", tickers, reply, [], True)
        _save_ctx(session_id, tickers)
        return _compare_reply(tickers)

    if _is_sentiment(low):
        _save_ctx(session_id, tickers)
        return _sentiment_reply(tickers)

    # Default: a named company without a clear verb -> timeline ("what happened").
    _save_ctx(session_id, tickers)
    return _timeline_reply(tickers)


def chat_response(session_id: str, message: str) -> ChatResponse:
    result = handle_chat(session_id, message)
    return ChatResponse(**result)
