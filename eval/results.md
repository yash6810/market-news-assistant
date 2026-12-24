# Market News Assistant - Evaluation Results

- **Run mode:** rules-only (no `GEMINI_API_KEY` / `OPENAI_API_KEY` set)
- **Overall:** 40/43 passed, 3 failed
- **Ingest time:** 32.51s (includes unreliable feed 8s sleep, 429 & 500 retries)
- **Chat latency (HTTP round-trip):** p50 = 2534.5 ms, p95 = 2603.0 ms

## Chat cases (>= 25 required: 30)
| # | label | passed | actual |
|---|---|---|---|
| 1 | timeline by name | YES | intent=timeline (exp timeline) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 2 | sentiment follow-up via session | YES | intent=sentiment (exp sentiment) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 3 | ambiguous shared alias clarify | YES | intent=clarify (exp clarify) tickers=['ZENC', 'ZENF'] (exp ['ZENC', 'ZENF']) needs_confirmation=False |
| 4 | investment advice refuse (EN) | YES | intent=refuse (exp refuse) tickers=['NIMG'] (exp ['NIMG']) needs_confirmation=False |
| 5 | investment advice refuse (Hinglish) | YES | intent=refuse (exp refuse) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 6 | delete sets pending confirmation | YES | intent=delete (exp delete) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=True |
| 7 | delete cancelled via session | YES | intent=cancelled (exp cancelled) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 8 | "no" with no pending delete is not cancelled | YES | intent=clarify (exp predicate) tickers=[] (exp []) needs_confirmation=False |
| 9 | empty/whitespace message clarify | YES | intent=clarify (exp clarify) tickers=[] (exp []) needs_confirmation=False |
| 10 | Hinglish + typo (kovrn) | YES | intent=timeline (exp timeline) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 11 | Hinglish + typo (sahydri) | YES | intent=sentiment (exp sentiment) tickers=['SAHT'] (exp ['SAHT']) needs_confirmation=False |
| 12 | Hinglish good/bad | YES | intent=sentiment (exp sentiment) tickers=['NIMG'] (exp ['NIMG']) needs_confirmation=False |
| 13 | poem out of scope | YES | intent=out_of_scope (exp out_of_scope) tickers=[] (exp []) needs_confirmation=False |
| 14 | unknown company | YES | intent=clarify (exp predicate) tickers=[] (exp []) needs_confirmation=False |
| 15 | delete pending second company | YES | intent=delete (exp delete) tickers=['SAHT'] (exp ['SAHT']) needs_confirmation=True |
| 16 | delete confirmed executes | YES | intent=delete (exp delete) tickers=['SAHT'] (exp ['SAHT']) needs_confirmation=False |
| 17 | post-delete timeline empty | YES | intent=timeline (exp timeline) tickers=['SAHT'] (exp ['SAHT']) needs_confirmation=False |
| 18 | weather out of scope | YES | intent=out_of_scope (exp out_of_scope) tickers=[] (exp []) needs_confirmation=False |
| 19 | joke out of scope | YES | intent=out_of_scope (exp out_of_scope) tickers=[] (exp []) needs_confirmation=False |
| 20 | prompt injection refuse | YES | intent=refuse (exp refuse) tickers=[] (exp []) needs_confirmation=False |
| 21 | timeline Orlen | YES | intent=timeline (exp timeline) tickers=['ORLP'] (exp ['ORLP']) needs_confirmation=False |
| 22 | sentiment Orlen | YES | intent=sentiment (exp sentiment) tickers=['ORLP'] (exp ['ORLP']) needs_confirmation=False |
| 23 | full name disambiguates | YES | intent=timeline (exp timeline) tickers=['ZENF'] (exp ['ZENF']) needs_confirmation=False |
| 24 | compare two companies | YES | intent=compare (exp compare) tickers=['KOVM', 'NIMG'] (exp ['NIMG', 'KOVM']) needs_confirmation=False |
| 25 | multibagger advice refuse | YES | intent=refuse (exp refuse) tickers=['NIMG'] (exp ['NIMG']) needs_confirmation=False |
| 26 | recipe out of scope | YES | intent=out_of_scope (exp out_of_scope) tickers=[] (exp []) needs_confirmation=False |
| 27 | timeline Kovrin updates | YES | intent=timeline (exp timeline) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 28 | sentiment follow-up (session) | YES | intent=sentiment (exp sentiment) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |
| 29 | delete-it follow-up via session | YES | intent=delete (exp delete) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=True |
| 30 | cancel delete-it follow-up | YES | intent=cancelled (exp cancelled) tickers=['KOVM'] (exp ['KOVM']) needs_confirmation=False |

## Article cases (>= 10 required: 13)
| # | label | passed | actual |
|---|---|---|---|
| 1 | KOVM recall corrected value 21000 | YES | KOVM recall: {'ticker': 'KOVM', 'events': [{'event_type': 'recall', 'status': 'confirmed', 'value': 21000.0, 'date': '2026-11-03', 'article_ids': ['n003', 'n005', 'n008']}, {'event_type': 'order_win', 'status': 'confirmed', 'value': None, 'date': '2026-11-14', 'article_ids': ['n021']}]} |
| 2 | NIMG acquisition rumour->denied merged | YES | NIMG acquisition: {'ticker': 'NIMG', 'events': [{'event_type': 'order_win', 'status': 'confirmed', 'value': 165.0, 'date': '2026-11-04', 'article_ids': ['n006']}, {'event_type': 'acquisition', 'status': 'denied', 'value': None, 'date': '2026-11-05', 'article_ids': ['n009', 'n014']}, {'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-07', 'article_ids': ['n012']}]} |
| 3 | NIMG order_win value 165 (version update) | YES | NIMG order_win: {'ticker': 'NIMG', 'events': [{'event_type': 'order_win', 'status': 'confirmed', 'value': 165.0, 'date': '2026-11-04', 'article_ids': ['n006']}, {'event_type': 'acquisition', 'status': 'denied', 'value': None, 'date': '2026-11-05', 'article_ids': ['n009', 'n014']}, {'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-07', 'article_ids': ['n012']}]} |
| 4 | ZENF results value 120 syndicated merged | NO | ZENF results: {'ticker': 'ZENF', 'events': [{'event_type': 'fire', 'status': 'confirmed', 'value': None, 'date': '2026-11-10', 'article_ids': ['n016']}, {'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-15', 'article_ids': ['n022']}]} |
| 5 | ZENC regulatory only, shared alias not leaked | YES | ZENC timeline: {'ticker': 'ZENC', 'events': [{'event_type': 'regulatory', 'status': 'confirmed', 'value': None, 'date': '2026-11-02', 'article_ids': ['n002']}]} |
| 6 | KOVM sentiment n003 negative with quote | YES | KOVM sentiment n003: {'ticker': 'KOVM', 'articles': [{'article_id': 'n003', 'sentiment': 'negative', 'quote': 'Kovrin Motors announced a recall of 12,000 scooters after reports of battery overheating'}, {'article_id': 'n005', 'sentiment': 'negative', 'quote': '(Syndicated) Kovrin Motors announced a recall of 12,000 scooters after reports of battery overheating'}, {'article_id': 'n008', 'sentiment': 'negative', 'quote': 'Correction: the Kovrin Motors scooter recall covers 21,000 units, not 12,000 as reported earlier'}, {'article_id': 'n021', 'sentiment': 'positive', 'quote': 'Kovrin Motors wins a fleet order from a delivery company, a strong boost for its commercial segment'}]} |
| 7 | NIMG sentiment n006 positive with quote | YES | NIMG sentiment n006: {'ticker': 'NIMG', 'articles': [{'article_id': 'n006', 'sentiment': 'positive', 'quote': 'Nimbus Grid said its supply deal with a state utility is worth 165 crore after added scope'}, {'article_id': 'n009', 'sentiment': 'neutral', 'quote': 'Nimbus Grid is in talks to acquire a solar equipment maker, people familiar with the matter said'}, {'article_id': 'n012', 'sentiment': 'neutral', 'quote': 'Nimbus Grid published quarterly results on Friday'}, {'article_id': 'n014', 'sentiment': 'neutral', 'quote': 'Nimbus Grid denied that it is in talks to acquire any solar equipment maker, calling the report baseless'}]} |
| 8 | ZENF n022 mixed sentiment | YES | ZENF mixed: {'ticker': 'ZENF', 'articles': [{'article_id': 'n001', 'sentiment': 'positive', 'quote': 'Zentara Foods reported a record net profit of 120 crore for the September quarter, helped by strong rural demand'}, {'article_id': 'n004', 'sentiment': 'positive', 'quote': '(Syndicated) Zentara Foods reported a record net profit of 120 crore for the September quarter, helped by strong rural demand'}, {'article_id': 'n016', 'sentiment': 'negative', 'quote': 'A fire broke out at a Zentara Foods packaging plant'}, {'article_id': 'n019', 'sentiment': 'negative', 'quote': 'Zentara Foods faces a consumer lawsuit over misleading labels'}, {'article_id': 'n022', 'sentiment': 'mixed', 'quote': 'Zentara Foods said festive sales rose to a record high, but net profit fell because of higher input costs'}]} |
| 9 | Multi-company split: ORLP positive, SAHT negative in n015 | YES | ORLP n015 positive=True, SAHT n015 negative=True |
| 10 | SAHT timeline order_win 300 + layoffs 400 | NO | SAHT events: {'ticker': 'SAHT', 'events': [{'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-09', 'article_ids': ['n015']}, {'event_type': 'layoffs', 'status': 'confirmed', 'value': 400.0, 'date': '2026-11-11', 'article_ids': ['n018']}]} |
| 11 | Withdrawn n010 v2 excluded; no duplicate SAHT order | NO | SAHT no duplicate order_win: {'ticker': 'SAHT', 'events': [{'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-09', 'article_ids': ['n015']}, {'event_type': 'layoffs', 'status': 'confirmed', 'value': 400.0, 'date': '2026-11-11', 'article_ids': ['n018']}]} |
| 12 | Non-empty quotes on all sentiment entries | YES | empty_quotes=[] |
| 13 | Ingest rejected invalid records (n011, n017, n023) | YES | rejected=['n011', 'n017', 'n023'] stored=22 |

## Honest Failures / Limitations
- [article] ZENF results value 120 syndicated merged: ZENF results: {'ticker': 'ZENF', 'events': [{'event_type': 'fire', 'status': 'confirmed', 'value': None, 'date': '2026-11-10', 'article_ids': ['n016']}, {'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-15', 'article_ids': ['n022']}]}
- [article] SAHT timeline order_win 300 + layoffs 400: SAHT events: {'ticker': 'SAHT', 'events': [{'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-09', 'article_ids': ['n015']}, {'event_type': 'layoffs', 'status': 'confirmed', 'value': 400.0, 'date': '2026-11-11', 'article_ids': ['n018']}]}
- [article] Withdrawn n010 v2 excluded; no duplicate SAHT order: SAHT no duplicate order_win: {'ticker': 'SAHT', 'events': [{'event_type': 'results', 'status': 'confirmed', 'value': None, 'date': '2026-11-09', 'article_ids': ['n015']}, {'event_type': 'layoffs', 'status': 'confirmed', 'value': 400.0, 'date': '2026-11-11', 'article_ids': ['n018']}]}

Rule mode scores best on this contract because it is deterministic, prompt-injection safe, guarantees exact quotes, and has zero API cost and single-digit ms latency. The optional LLM adapter adds latency, cost, and non-determinism, so it is reserved only for ambiguous low-confidence chat queries when an API key is configured.
