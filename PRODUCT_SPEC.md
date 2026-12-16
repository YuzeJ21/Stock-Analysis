# Product Spec

## Product Purpose

This project is a stock research command center with online, user-requested company evidence and separately qualified saved research. A company lookup does not require per-company CSV preparation. Saved CSV inputs remain a distinct, inspectable baseline for historical models, journals and readiness; online observations do not promote that baseline.

The product is not a trading bot. It does not place orders, connect to brokers, recommend options trades, or fabricate missing market, fundamentals, earnings, or analyst-estimate data.

The supported workflow is `Research Desk -> Discover -> Company Workbench -> Monitor`. Operator-only legacy compatibility utilities are retained for deterministic regression and historical file contracts, not as current investing capability.

## Private daily research

The Mac launcher resumes a verified local list in Monitor. Discover is the entry point for an empty list. A shortlist is optional, owner-provided configuration. Only an explicit check and confirmation can turn a proposed match into a tracked issuer. The application must keep profile, CIK and ticker together throughout the workflow.

Store each source’s attempt, successful observation and failure separately. Preserve verified evidence across a failed attempt, label older observations, and suppress changes when price history is incomplete or stale. Revalidate the list scope and prior file revision before publishing a check. Membership changes invalidate derived check history. No check may overwrite the canonical price series or a saved Workbench observation.

Group local research activity by filing, save or journal date. Keep upcoming supported events and scheduled reviews separate. A thesis review records the owner’s conclusion, rationale and next review. A contradiction can reopen the question without changing the conclusion. Forecasts require independent time-qualified evidence. Personal notes and market observations have separate export rules.

## In-App Reviewed Research Records

The valuation section also supports an explicit online annual diluted P/E comparison for Personal Research. It requires source-bound issuer/class identity, a completed matched price, directly filed annual GAAP EPS and at least three references passing the disclosed industry and fiscal-calendar rules. Actual dates, field definitions and exclusion reasons remain visible; no saved readiness or record is promoted. See [Online Peer Valuation](docs/ONLINE_PEER_VALUATION.md).

Company Workbench has five sections: **概览、财务趋势、估值与同行、研究记录、数据来源**. Only the selected section renders. **更新财报与价格** requests both existing source adapters; separate financial and price actions remain available. Ordinary section changes reuse successful or unavailable session attempts without fetching. The overview shows directly reported fields and dated prices; annual, direct-quarter and native-currency histories retain their existing source and duration rules. The valuation section reuses saved scenarios and explains missing per-metric peer evidence. The notes section retains thesis, evidence, catalyst, outcome and offline HTML brief tools. Sources retains exact filings, security-type context, raw references and independent readiness/observation evidence. Same-symbol online candidates cannot enter saved models or authoring without separate identity reconciliation.

Thesis, evidence, catalyst, and outcome records are all available in the collapsed Company Workbench composer. It appears inside **研究记录**.
A valid record requires an exact preview and explicit confirmation before save.
Final integrity commit `e3a090dba` ensures confirmation appends only the receipt-matched recomputed record and enforces one readable active thesis lineage: revisions must supersede the exact active entry and preserve its thesis ID. The Company Workbench locks and explains that relationship, with temporary-ledger create -> revise -> reload coverage.
Confirmation-integrity commit `5a6c55921` binds every displayed preview field, preview time, and destination label to the exact receipt. If an append raises after it may have written, confirmation returns one-shot `save_pending_reload` with the exact record ID unless the locked ledger is provably unchanged; it never invites a blind duplicate retry.
Drafts are untrusted and preview receipts are session-only.
Production tests never append repository ledgers; persistence tests use temporary ledgers.
A saved record cannot change readiness, forecasts, probabilities, recommendations, or any other ledger.

Priority 4's local validator is frozen; its permitted real-data exit gate remains externally incomplete.
Priority 6's provider-neutral authorization contract is complete locally; hosted implementation remains environment-dependent.
Check release gates for the exact branch head before distribution; local product development follows the Product Decision outcome order in `ROADMAP.md`. Remote synchronization, draft-PR updates, and exact-head CI require separate owner authorization. Modal modifiers and active exposure fail closed. Broad-review repairs must be evaluated only through direct current-head local and exact-head CI evidence; their presence alone establishes neither gate.

## Target User

The target user is an individual investor or research reviewer who wants a deterministic local workflow for:

- maintaining a broad market universe;
- narrowing that universe into an active research list;
- reviewing one company and its source-backed research record;
- tracking readiness by analysis feature;
- monitoring a focused cohort without ranking companies for action;
- seeing exact data blockers and next import actions.

## Non-Goals

- Broker integration.
- Auto-trading.
- Buy/sell/option-trade recommendations.
- Bloomberg-style full-provider coverage.
- Fabricated prices, fundamentals, earnings, analyst estimates, peers, or tickers.
- Hiding missing data behind unsupported rankings.
- Running expensive full-market analysis on every dashboard refresh.

## Core Product Principle

The product order is:

1. Data readiness first.
2. Analysis second.
3. Research decision last.

Operationally:

- No data, no conclusion.
- Insufficient data, show exactly what is missing.
- Sufficient data, run the relevant analysis.
- Completed analysis, generate research decisions.
- Blocked analysis must not be rendered as an unsupported recommendation.

## Market-Wide Expansion Goal

The product should grow from a small watchlist workflow into a market-wide research system. Market-wide support means the product can store and report on a large master universe, while scoped analysis remains efficient and explicit.

Large-universe rules:

- Do not require all master tickers to have data.
- Do not analyze all master tickers by default.
- Support active-universe, selected-sector, selected-ticker, missing-only, and ready-only scopes.
- Keep human-readable CSV outputs.
- Keep active-watchlist workflows fast even when the master universe is large.

## Universe Layers

`master market universe`

All known tickers the product can reference. It is broad metadata, not a promise of analysis coverage.

`active research universe`

The smaller set the user currently wants to research. This preserves compatibility with the old `data/universe.csv` workflow.

`portfolio universe`

Tickers currently present in `data/holdings.csv`.

`watchlist`

Ticker-level research outputs from analysis and decision layers.

`analysis-ready subset`

The per-feature subset of tickers with enough data for a specific module, such as momentum, DCF, liquidity, or earnings.

## Core User Decisions

- What should I research now?
- What should I monitor?
- What is blocked by missing data?
- What should I exclude because the analysis does not apply?
- What data should I import next?
- Which analyses are trustworthy today?

## Current Product Surfaces

The product is now organized around a few research-facing surfaces:

- `Home`: workflow question, one primary next action, stop rule, and then readiness context before deeper counts or examples.
- `Stock Selector`: readiness-backed queue with the next reading path before filters, plus selected-ticker handoff into one report or Data Health proof.
- `Single-Stock Report`: ticker-level visitor scan cue, At A Glance status, Reader Guide, Evaluation Snapshot, Proof Checklist, Best Review Path, data-confidence cue, methodology cue, analysis quality, valuation state, source readiness check, and read-only proof steps.
- `Data Health`: one lane answer first, then trusted local data paths, import validation, rejected-row reports, and proof review paths behind public/advanced or operator detail.
- `Proof History`: evidence-only page for reviewed outcomes; it does not refresh data, apply imports, or unlock blocked inputs.
- Markdown reports under `outputs/stock_reports/`: small visitor-readable examples of richer company, standalone DCF, price/setup gated, monitor-only, and blocked-data modes.

The primary public path is: Home workflow start -> Stock Selector -> Single-Stock Report -> Data Health lane answer -> Proof History evidence.

## Legacy Compatibility Boundary

`Monthly Picks`, `Momentum Leaders`, `Portfolio Review`, `Value / Re-rating`, and `Final Watchlist` are Operator-only compatibility utilities. Every retained page is labeled **Legacy research utility — not part of Personal Research Mode**, and its detailed output is hidden behind an explicit collapsed compatibility control.

These utilities preserve historical algorithms, regression checks, and output filenames only. They cannot feed Research Decision Lab, cannot change readiness, and cannot produce recommendations, sizing, or transaction behavior. Public and Personal Research routes cannot open them. Retained position, cost-basis, disposition, ranked-candidate, or action-like fields are not supported product claims.

These surfaces must show supported, blocked, partial, and excluded states before showing detailed tables. Broad-universe tables, command blocks, route maps, and proof ledgers should stay filtered, row-limited, collapsed, or operator-scoped by default.

## MVP Definition

The MVP is successful when:

- the app can run locally from CSV files;
- master and active universe concepts exist;
- readiness is reported per ticker and per feature;
- blocked and excluded states are visible;
- final research decisions are readiness-aware;
- preview-first manual import files are available;
- invalid import rows are rejected into CSV files;
- dashboard smoke passes with missing credentials and empty import-draft folders.

## Public Share Definition

The public-facing project is shareable only when:

- the README has a short demo path and dashboard preview;
- sample reports show a visitor scan cue, `At A Glance`, `Reader Guide`, `Evaluation Snapshot`, `Proof Checklist`, `Best Review Path`, data-confidence cues, methodology, evaluation function checks, source readiness, and read-only proof steps;
- public docs explain that project code provides readiness gates, DCF math, peer boundaries, and report wording;
- `make public-check` passes;
- generated CSV/JSON churn is reviewed before staging and is not committed by default;
- no public surface contains broker, order-routing, auto-trading, options recommendation, or direct buy/sell instruction language.

## Future Research Enhancements Not Implemented Yet

These items may fit the product if they preserve the readiness-first, research-only model:

- Paid or licensed data-provider integrations for trusted research inputs.
- Full SEC financial-statement modeling beyond preview-first fundamentals imports.
- Full market-scale background job scheduling for local refresh/import workflows.
- Parquet or SQLite caches for very large local datasets.
- Automated peer suggestions only when clearly labeled as fallback, not trusted manual peer data.

## Permanently Out Of Scope

These items do not fit the product purpose:

- Broker connections.
- Automated order routing.
- Auto-trading.
- Direct buy/sell/hold recommendations.
- Options trade recommendations.
- Fabricated prices, fundamentals, peers, earnings, analyst estimates, valuation inputs, or research conclusions.
