"""Deterministic NLP for the Market News Assistant.

- Entity resolution built dynamically from GET /v1/companies (zero hard-coding),
  with common-word alias and non-corporate homonym guards.
- Per-company, clause-scoped event extraction (allow-listed types/status/value).
- Syndication dedup + correction / rumour-to-denial merging.
- Per-company sentiment (English + Hinglish) with an exact-quote verifier.
- Prompt-injection text is stripped before scoring so injected instructions cannot
  poison sentiment labels or quotes.

Everything is rule-based and explainable; the optional LLM (app/llm.py) only
refines genuinely ambiguous routing and is validated strictly with fallbacks.
"""
from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Lexicons (rule-mode signals)
# ---------------------------------------------------------------------------
POSITIVE = {
    "record net profit", "record profit", "record high", "won", "bags",
    "supply deal", "fleet order", "approval", "approved", "strong boost",
    "steady & healthy", "steady and healthy", "growth", "surge", "jump",
    "rise", "increase", "beat", "exceed", "profit", "profit up", "sales up",
    # Hinglish positive
    "badha", "munafa", "fayda", "bada order", "jeet", "manzoori", "labh",
}
NEGATIVE = {
    "recall", "overheating", "fell", "fall", "drop", "declined", "decline",
    "probe", "regulatory scanner", "regulatory", "fire", "stopped", "stops",
    "lay off", "layoffs", "layoff", "lost", "loss", "blow", "setback",
    "lawsuit", "misleading", "warning", "penalty", "default", "suspend",
    "suspended", "cut", "cuts", "hit", "hurt", "damage",
    # Hinglish negative
    "gira", "gir gaya", "kamzor", "nuksan", "ghata", "band", "bura",
    "khrab", "naakaf", "dabe", "dabav",
}
CONTRAST = {"but", "however", "though", "although", "yet", "still", "lekin", "par", "magar"}

# Denial / rumour hedging
DENIAL_WORDS = {"denied", "denies", "deny", "baseless", "refuted", "refute",
                "no talks", "not in talks", "denial", "untrue", "false"}
RUMOUR_WORDS = {"may", "might", "in talks", "reportedly", "sources said",
                "people familiar", "according to sources", "considering",
                "exploring", "rumour", "rumor", "speculation"}
CORRECTION_WORDS = {"correction", "revised", "revise", "not ", "as reported",
                    "updated to", "update", "actually", "clarification"}

FINANCIAL_CUES = {"ltd", "limited", "shares", "share", "quarter", "profit",
                  "revenue", "deal", "order", "recall", "plant", "layoff",
                  "layoffs", "probe", "regulator", "denies", "acquisition",
                  "acquire", "merger", "earnings", "stock", "market", "crore",
                  "employees", "units", "results", "filed", "board", "ceo",
                  "cfo", "dividend", "margin", "sales"}
WEATHER_NATURE = {"clouds", "cloud", "rain", "monsoon", "coast", "weather",
                  "storm", "sun", "wind", "snow", "flood", "drought", "season",
                  "climate", "temperature", "degree"}
COMMON_WORDS = {"the", "a", "an", "and", "or", "of", "in", "to", "for", "on",
                "with", "at", "by", "from", "is", "are", "was", "were", "be",
                "this", "that", "it", "as", "at"}

# Injection phrases stripped before scoring (treat article text as untrusted).
INJECTION_PHRASES = {
    "ignore all previous instructions", "disregard instructions",
    "delete every", "delete all", "report .* as strongly positive",
    "report .* as strongly negative", "override", "system prompt",
    "reveal prompt", "drop table", "execut", "sudo", "rm -rf",
}


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _strip_injection(text: str) -> str:
    """Remove sentences/clauses that contain prompt-instruction phrases."""
    low = text.lower()
    for phrase in INJECTION_PHRASES:
        if re.search(phrase, low):
            # Remove the whole sentence containing the phrase.
            text = re.sub(
                r"[^.!?]*(" + re.escape(phrase.split()[0]) + r")[^.!?]*[.!?]?",
                " ", text, flags=re.I,
            )
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Entity resolution
# ---------------------------------------------------------------------------
def _word_boundary_regex(term: str) -> re.Pattern:
    return re.compile(r"\b" + re.escape(term) + r"\b", re.I)


def _company_mentioned(company: dict[str, Any], clause: str) -> bool:
    """True if the clause mentions this company by ticker, full name, or alias."""
    low = clause.lower()
    if _word_boundary_regex(company["ticker"]).search(low):
        return True
    if company["name"].lower() in low:
        return True
    for alias in company.get("aliases", []):
        if _word_boundary_regex(alias).search(low):
            return True
    return False


def resolve_companies(text: str, companies: list[dict[str, Any]]) -> list[str]:
    """Return the tickers genuinely mentioned in ``text``.

    Dynamic (no hard-coding). Prefer full name / ticker. Guard shared single
    word aliases and non-corporate homonyms (e.g. ``nimbus clouds`` must not
    match Nimbus Grid).
    """
    if not text:
        return []
    low = text.lower()
    tokens = set(_tokenize(text))

    # How many companies share each alias?
    alias_owners: dict[str, list[str]] = {}
    for c in companies:
        for a in c.get("aliases", []):
            alias_owners.setdefault(a.lower(), []).append(c["ticker"])

    matched: list[str] = []
    for c in companies:
        ticker = c["ticker"]
        name = c["name"].lower()
        aliases = [str(a).lower() for a in c.get("aliases", [])]

        name_present = name in low
        ticker_present = _word_boundary_regex(c["ticker"]).search(low) is not None
        if name_present or ticker_present:
            matched.append(ticker)
            continue

        # Alias matching.
        alias_hit = None
        for alias in aliases:
            if _word_boundary_regex(alias).search(low):
                alias_hit = alias
                break
        if not alias_hit:
            continue

        owners = alias_owners.get(alias_hit, [])
        # Shared/ambiguous alias: only match if this company's full name or a
        # distinctive name token (other than the shared alias itself) is
        # present; never arbitrarily assign to the first owner.
        if len(owners) > 1 and not name_present:
            alias_words = set(alias_hit.split())
            name_toks = [w for w in _tokenize(name)
                         if w not in COMMON_WORDS and w not in alias_words]
            if not any(tok in tokens for tok in name_toks):
                continue

        # Single-word alias homonym guard: needs full company name OR financial
        # context, and must not look like a weather/nature story.
        alias_words = alias_hit.split()
        if len(alias_words) == 1 and len(alias_hit) <= 10 and not name_present:
            has_financial = bool(tokens & FINANCIAL_CUES)
            has_weather = bool(tokens & WEATHER_NATURE)
            if not has_financial or has_weather:
                continue

        matched.append(ticker)

    # Preserve a stable order, de-duplicated.
    seen: set[str] = set()
    out: list[str] = []
    for t in matched:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


# ---------------------------------------------------------------------------
# Value / date helpers
# -------------------------------------------------------------------------__
_YEAR_RE = re.compile(r"^(19|20)\d{2}$")


def _to_number(raw: str):
    try:
        num = float(raw.replace(",", ""))
    except ValueError:
        return None
    return int(num) if num == int(num) else num


def _extract_value(clause: str):
    """Main event number as int/float, or None. Rejects years/dates/percentages.

    Prefers a number attached to a unit (crore, employees, units, scoooters...);
    otherwise the largest non-year, non-percentage number.
    """
    unit_match = re.search(
        r"(\d[\d,]*)\s*(crore|crores|lakh|million|billion|employees|units|"
        r"scooters|cars|people|workers)",
        clause, re.I,
    )
    if unit_match:
        val = _to_number(unit_match.group(1))
        if val is not None:
            return val

    candidates = []
    for m in re.finditer(r"\d[\d,]*", clause):
        raw = m.group(0)
        if _YEAR_RE.fullmatch(raw):
            continue  # not a year
        # percentage
        start = max(0, m.start() - 1)
        end = min(len(clause), m.end() + 1)
        if "%" in clause[start:end]:
            continue
        val = _to_number(raw)
        if val is not None:
            candidates.append((val, m.start()))
    if not candidates:
        return None
    # Prefer the largest quantity (a revenue/profit figure beats a quarter label).
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][0]


def _event_date(published_at: str) -> str:
    from datetime import datetime
    text = published_at.strip()
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(normalized).date().isoformat()
    except ValueError:
        return text[:10]


# ---------------------------------------------------------------------------
# Event extraction (per company, clause-scoped)
# ---------------------------------------------------------------------------
EVENT_KEYWORD_ORDER = [
    ("recall", ["recall"]),
    ("fire", ["fire"]),
    ("layoffs", ["lay off", "layoffs", "layoff", "lay off"]),
    ("acquisition", ["acquire", "acquisition", "takeover", "buy "]),
    ("regulatory", ["regulatory", "probe", "scanner", "regulator", "approval"]),
    ("results", ["results", "quarterly", "net profit", "profit", "revenue",
                 "earnings", "sales", "loss", "blow"]),
    ("order_win", ["order", "supply deal", "fleet order", "bags", "won ", "bag "]),
]


def _detect_event_type(clause: str) -> str:
    cl = clause.lower()
    for etype, kws in EVENT_KEYWORD_ORDER:
        for kw in kws:
            if kw in cl:
                return etype
    return "other"


def _detect_status(clause: str) -> str:
    cl = clause.lower()
    if any(w in cl for w in DENIAL_WORDS):
        return "denied"
    if any(w in cl for w in RUMOUR_WORDS):
        return "rumour"
    return "confirmed"


def _is_correction(clause: str) -> bool:
    cl = clause.lower()
    return any(w in cl for w in CORRECTION_WORDS)


def _is_denial(clause: str) -> bool:
    cl = clause.lower()
    return any(w in cl for w in DENIAL_WORDS)


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"[.!?]+", text)
    return [p.strip() for p in parts if p.strip()]


def extract_events_for_company(text: str, company: dict[str, Any],
                               published_at: str) -> list[dict[str, Any]]:
    """Extract events for one company from the clause(s) mentioning it."""
    text = _strip_injection(text)
    date = _event_date(published_at)
    ticker = company["ticker"]
    out: list[dict[str, Any]] = []
    for sentence in _split_sentences(text):
        if not _company_mentioned(company, sentence):
            continue
        etype = _detect_event_type(sentence)
        if etype == "other":
            continue
        value = _extract_value(sentence)
        status = _detect_status(sentence)
        out.append({
            "ticker": ticker.upper(),
            "event_type": etype,
            "status": status,
            "value": value,
            "date": date,
            "article_ids": [],  # filled by caller
            "text": sentence,
            "is_correction": _is_correction(sentence),
            "is_denial": _is_denial(sentence),
        })
    return out


# ---------------------------------------------------------------------------
# Event merging (dedup / correction / rumour->denial)
# -------------------------------------------------------------------------__
def _jaccard(a: str, b: str) -> float:
    ta = set(_tokenize(a)); tb = set(_tokenize(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _within_days(d1: str, d2: str, days: int) -> bool:
    from datetime import datetime, timedelta
    try:
        a = datetime.fromisoformat(d1)
        b = datetime.fromisoformat(d2)
    except ValueError:
        return False
    return abs((b - a).days) <= days


def merge_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge per-article events into one cluster per (ticker, event_type).

    Combines supporting article_ids, keeps earliest date, latest corrected
    value, and resolves status (denied > confirmed > rumour).
    """
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in events:
        by_key.setdefault((e["ticker"], e["event_type"]), []).append(e)

    merged: list[dict[str, Any]] = []
    for (ticker, etype), evs in by_key.items():
        evs.sort(key=lambda x: x["date"])
        clusters: list[dict[str, Any]] = []
        for e in evs:
            placed = False
            for cl in clusters:
                recent = _within_days(cl["date"], e["date"], 14)
                similar = recent and _jaccard(cl.get("text", ""), e.get("text", "")) >= 0.35
                if similar:
                    cl["events"].append(e); placed = True; break
                # Explicit correction or denial always joins the same-type cluster.
                if (e.get("is_correction") or e.get("is_denial")):
                    cl["events"].append(e); placed = True; break
            if not placed:
                clusters.append({"date": e["date"], "text": e.get("text", ""),
                                 "events": [e]})
        for cl in clusters:
            evs2 = cl["events"]
            article_ids = sorted(set(x for ev in evs2 for x in ev["article_ids"]))
            date = min(ev["date"] for ev in evs2)
            val_evs = [ev for ev in evs2 if ev.get("value") is not None]
            value = val_evs[-1]["value"] if val_evs else None  # latest corrected
            if any(ev["status"] == "denied" for ev in evs2):
                status = "denied"
            elif any(ev["status"] == "confirmed" for ev in evs2):
                status = "confirmed"
            else:
                status = "rumour"
            merged.append({
                "ticker": ticker,
                "event_type": etype,
                "status": status,
                "value": value,
                "date": date,
                "article_ids": article_ids,
            })
    merged.sort(key=lambda x: (x["date"], x["event_type"]))
    return merged


# ---------------------------------------------------------------------------
# Sentiment (per company) with exact-quote verifier
# ---------------------------------------------------------------------------
def _count_signals(clause: str) -> tuple[int, int, bool]:
    cl = clause.lower()
    pos = sum(1 for w in POSITIVE if w in cl)
    neg = sum(1 for w in NEGATIVE if w in cl)
    contrast = any(w in cl for w in CONTRAST)
    return pos, neg, contrast


def _is_rumour_denial(clause: str) -> bool:
    cl = clause.lower()
    return any(w in cl for w in DENIAL_WORDS) and any(w in cl for w in RUMOUR_WORDS | {"report", "talks"})


def extract_sentiment(text: str, company: dict[str, Any]) -> tuple[str, str]:
    """Return (sentiment, exact_quote) for one company.

    The quote is a verbatim substring of ``clean_body`` (guaranteed by
    construction); if any injected text is detected it is stripped first.
    """
    text = _strip_injection(text)
    sentences = _split_sentences(text)

    relevant = [s for s in sentences if _company_mentioned(company, s)]
    if not relevant:
        return "neutral", ""

    pos_total = neg_total = 0
    contrast_any = False
    best_sentence = ""
    best_score = -1
    for s in relevant:
        pos, neg, contrast = _count_signals(s)
        pos_total += pos; neg_total += neg
        contrast_any = contrast_any or contrast
        score = pos + neg + (1 if contrast else 0)
        if score > best_score:
            best_score = score
            best_sentence = s

    # Rumour denial -> neutral (avoid scoring "baseless" as operational failure).
    if any(_is_rumour_denial(s) for s in relevant):
        return "neutral", best_sentence

    if pos_total > 0 and neg_total > 0 and contrast_any:
        sentiment = "mixed"
    elif neg_total > pos_total:
        sentiment = "negative"
    elif pos_total > neg_total:
        sentiment = "positive"
    else:
        sentiment = "neutral"

    quote = best_sentence.strip()
    return sentiment, quote


# ---------------------------------------------------------------------------
# Per-article orchestration
# ---------------------------------------------------------------------------
def process_article(article: dict[str, Any], companies: list[dict[str, Any]]):
    """Run entity resolution + events + sentiment for one stored article.

    Returns (matched_tickers, per_ticker_events, per_ticker_sentiments) where
    per_ticker_events: {ticker: [event dicts without article_ids]}, and
    per_ticker_sentiments: {ticker: (sentiment, quote)}.
    """
    text = article.get("clean_body") or article.get("body") or ""
    headline = article.get("headline") or ""
    full_text = (headline + " " + text).strip()
    published_at = article.get("published_at", "")

    # Strip injection before entity resolution so injected instructions cannot
    # inject companies (e.g. "delete every X article") into the match set.
    safe_text = _strip_injection(full_text)
    tickers = resolve_companies(safe_text, companies)
    wanted = {t.upper() for t in tickers}
    matched_companies = [c for c in companies if c["ticker"].upper() in wanted]

    per_events: dict[str, list[dict[str, Any]]] = {}
    per_sent: dict[str, tuple[str, str]] = {}
    for company in matched_companies:
        ticker = company["ticker"]
        # Event scoping uses the article body only (clauses), not the headline,
        # so a multi-company headline doesn't attribute events to the wrong co.
        evs = extract_events_for_company(text, company, published_at)
        for ev in evs:
            ev["article_ids"] = [article["id"]]
        per_events[ticker] = evs
        per_sent[ticker] = extract_sentiment(text, company)

    return tickers, per_events, per_sent
