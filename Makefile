.PHONY: help help-full next-stage profile-context research-change-snapshot research-change-monitor research-review-queue research-event-review-record demo demo-data-build demo-data-check demo-dashboard demo-dashboard-smoke demo-dashboard-render-smoke local-profile-seed linkedin-share-check public-performance-contract public-performance-gate public-ux-review-checklist public-ux-review-checklist-json public-ux-review-notes public-ux-review-notes-check public-ux-review-note pilot-review-feedback pilot-feedback-closeout browser-qa-evidence browser-qa-capture-plan hosted-demo-readiness pilot-readiness-check pilot-readiness-packet pilot-share-brief trusted-data-pilot trusted-data-pilot-candidates trusted-data-pilot-packet trusted-data-pilot-lane trusted-data-pilot-board trusted-data-pilot-evidence reviewed-data-proof reviewed-data-proof-record reviewed-batch-proof reviewed-batch-proof-record reviewed-batch-compare reviewed-batch-preflight proof-readiness-reconciliation auto-refresh-plan auto-refresh-daily auto-refresh-weekly auto-refresh-optional auto-refresh-runbook auto-refresh-status scheduler-activation-checklist auto-apply-gate lane-outcome-history price-reviewed-run fundamentals-batch-proof peer-batch-proof peer-mapping-source-review peer-mapping-writeback-guard public-demo-readiness-pack readiness-ops-center readiness-queue data-coverage-proof-queues coverage-frontier data-coverage-planner coverage-expansion-loop readiness-ops-evidence reviewed-batch decision-proof-queue metric-readiness metric-readiness-board benchmark-risk-review diff-hygiene diff-hygiene-summary diff-hygiene-files data-release-decision public-release-package public-release-handoff license-status session-source-preflight source-activation-guide provider-setup-checklist provider-smoke fmp-smoke alpha-vantage-smoke finnhub-smoke universe-scope fundamentals-source-ladder fundamentals-source-ladder-queue optional-context-source-ladder optional-context-source-ladder-queue fmp-stage alpha-vantage-stage finnhub-stage yfinance-stage sec-filing-share-stage staged-hygiene-check public-wording-check public-check status status-check test pipeline stock-report stock-report-md local-tickers monthly track-record validate-data data-sources-check data-sources research-health research-health-check risk-context action-queue action-queue-check project-status project-status-check verify validate-all daily dashboard dashboard-smoke sec-stage sec-validate sec-preview sec-apply imports-validate imports-preview imports-apply import-staging universe-preview universe-preview-summary universe-stage universe-apply universe-refresh universe-report universe-active coverage data-wizard unlock-ladder unlock-summary command-bundles command-bundle-details command-bundle-runbook bundle-prices bundle-fundamentals bundle-peers bundle-prices-broader bundle-fundamentals-broader bundle-peers-broader detail-prices detail-fundamentals detail-peers detail-prices-broader detail-fundamentals-broader detail-peers-broader runbook-prices runbook-fundamentals runbook-peers runbook-prices-broader runbook-fundamentals-broader runbook-peers-broader focus-price focus-fundamentals focus-peers onboarding templates price-status price-worklist fundamentals-peer-worklist optional-context-worklist sec-stage-queue peer-mapping-queue dcf-input-proof-queue dcf-input-proof-handoff dcf-input-source-review dcf-input-source-command-plan dcf-input-source-guard share-count-proof-queue price-history-proof-queue price-validate price-preview price-apply price-refresh price-refresh-loop price-normalize import-prices price-coverage dcf-readiness import-fundamentals optional-context-summary optional-context-readiness import-earnings import-analyst-estimates readiness readiness-preview readiness-evidence-remediation golden-evidence-cohort golden-price-lineage-proof readiness-release-review readiness-release-record readiness-release-guard readiness-materialize readiness-snapshot research-decisions earnings-nowcast-pilot earnings-nowcast-walkthrough earnings-nowcast-templates earnings-nowcast-validate earnings-nowcast-preview earnings-nowcast-readiness earnings-nowcast-prospective-plan

.PHONY: thesis-journal thesis-journal-preview thesis-journal-record
.PHONY: prospective-field-proof-status prospective-field-proof-audit prospective-field-proof-preview prospective-field-proof-record
.PHONY: refresh-operations-status refresh-operations-runbook
.PHONY: earnings-nowcast-sec-actuals-stage
.PHONY: earnings-nowcast-cohort-readiness earnings-consensus-source-status earnings-consensus-source-review earnings-consensus-collection-plan earnings-consensus-collection-status earnings-consensus-collection-preview earnings-consensus-collection-record research-outcome-review research-outcome-review-preview research-outcome-review-record catalyst-evidence-timeline catalyst-evidence-preview catalyst-evidence-record
EARNINGS_NOWCAST_COHORT ?= NVDA,AMD,AVGO,MU,QCOM
.PHONY: commercial-source-rights commercial-beta-check commercial-beta-release-check
.PHONY: private-beta-readiness
.PHONY: point-in-time-universe-status point-in-time-universe-preview
.PHONY: release-baseline-audit us-listing-receipt-audit issuer-security-bridge
.PHONY: calibration-evidence-bundle-preview

DEFAULT_TRUSTED_PILOT_TICKERS := MU,CRDO,HOOD,TSLA,META,A,APLD
DEFAULT_TRUSTED_PILOT_EVIDENCE_TICKERS := MU,CRDO
DEFAULT_METRIC_BENCHMARKS := SPY,QQQ
NO_WRITE_GUARD = PYTHONDONTWRITEBYTECODE=1 python3 -m src.no_write_artifact_guard --project-root . --

help:
	@echo "Stock Research Command Center"
	@echo ""
	@echo "Start here:"
	@echo "  make next-stage                 Print the current next-stage decision ladder"
	@echo "  make demo                       Print the clean visitor walkthrough"
	@echo "  make dashboard                  Open the dashboard"
	@echo "  make project-status-check       Read current coverage, blockers, and executable next steps"
	@echo "  make provider-setup-checklist   Review optional key setup without exposing secrets"
	@echo "  make hosted-demo-readiness      Check hosted-app readiness without deploying"
	@echo "  make commercial-beta-check      Run the read-only commercial-beta contract checks"
	@echo "  make point-in-time-universe-status MANIFEST=<path> [REGISTRY=<path>] Validate one immutable universe package"
	@echo "  make point-in-time-universe-preview MANIFEST=<path> [REGISTRY=<path>] [TOP_N=20] Preview one immutable universe package"
	@echo "  make pilot-review-feedback      Print the controlled 10-20 reviewer feedback capture guide"
	@echo "  make pilot-feedback-closeout    Print the reviewer feedback closeout and fix/defer checklist"
	@echo "  make scheduler-activation-checklist Print the safe scheduler activation checklist"
	@echo "  make public-check / public-release-handoff Verify sharing and terminal steps"
	@echo "  make company-workbench-html-browser-check Verify offline research-brief bytes in a real browser"
	@echo "Useful next paths:"
	@echo "  Review one stock:        make stock-report-md TICKER=NVDA"
	@echo "  Check lane truth:        make readiness-ops-center"
	@echo "  Inspect saved snapshot:  make status-check TOP_N=5  # can be stale"
	@echo "  Share on LinkedIn:       make public-check && make linkedin-share-check"
	@echo "  Verify public hygiene:   make diff-hygiene-summary && make staged-hygiene-check"
	@echo ""
	@echo "For the full local command catalog, run: make help-full"

.PHONY: dashboard-render-smoke research-dashboard-render-smoke commercial-beta-performance-contract commercial-beta-performance-gate research-accessibility-browser-check workspace-visual-browser-check company-workbench-html-browser-check
.PHONY: price-history-batch-closeout

next-stage:
	@python3 -m src.next_stage

profile-context:
	@python3 -m src.profile_context --root .

research-change-snapshot:
	@python3 -m src.research_change_snapshot --root . $(if $(OUTPUT),--output "$(OUTPUT)",)

research-change-monitor:
ifndef AFTER
	$(error AFTER is required, for example: make research-change-monitor BEFORE=<prior.json> AFTER=<current.json>)
endif
	@python3 -m src.research_change_monitor $(if $(BEFORE),--before "$(BEFORE)",) --after "$(AFTER)" $(if $(JSON),--json,)

research-review-queue:
ifndef AFTER
	$(error AFTER is required, for example: make research-review-queue BEFORE=<prior.json> AFTER=<current.json>)
endif
	@python3 -m src.research_review_queue $(if $(BEFORE),--before "$(BEFORE)",) --after "$(AFTER)" --top-n $(or $(TOP_N),25) --ledger "$(or $(LEDGER),data/reviewed_research_events.csv)"

research-event-review-record:
	@python3 -m src.research_review_queue --record --ledger "$(or $(LEDGER),data/reviewed_research_events.csv)" --event-id "$(EVENT_ID)" --profile-key "$(PROFILE_KEY)" --ticker "$(TICKER)" --status "$(STATUS)" --reviewed-at "$(REVIEWED_AT)" --reviewer "$(REVIEWER)" --resolution-note "$(RESOLUTION_NOTE)" --source-ref "$(SOURCE_REF)" --prior-snapshot-identity "$(PRIOR_SNAPSHOT_IDENTITY)" --current-snapshot-identity "$(CURRENT_SNAPSHOT_IDENTITY)"

THESIS_JOURNAL_ENTRY_ARGS = --schema-version "$(or $(SCHEMA_VERSION),research-thesis-journal-v1)" --entry-id "$(ENTRY_ID)" --profile-key "$(or $(PROFILE_KEY),default)" --ticker "$(TICKER)" --thesis-id "$(THESIS_ID)" --entry-type "$(ENTRY_TYPE)" --recorded-at "$(RECORDED_AT)" --effective-at "$(EFFECTIVE_AT)" --reviewer "$(REVIEWER)" --summary "$(SUMMARY)" --evidence-direction "$(EVIDENCE_DIRECTION)" --source "$(SOURCE)" --source-ref "$(SOURCE_REF)" --source-published-at "$(SOURCE_PUBLISHED_AT)" --confidence "$(CONFIDENCE)" --review-due-date "$(REVIEW_DUE_DATE)" --supersedes-entry-id "$(SUPERSEDES_ENTRY_ID)"

thesis-journal:
ifndef TICKER
	$(error TICKER is required, for example: make thesis-journal TICKER=NVDA)
endif
	@python3 -m src.research_thesis_journal --ledger "$(or $(LEDGER),data/research_thesis_journal.csv)" --profile-key "$(or $(PROFILE_KEY),default)" --ticker "$(TICKER)" $(if $(AS_OF),--as-of "$(AS_OF)",)

thesis-journal-preview:
	@python3 -m src.research_thesis_journal --preview --ledger "$(or $(LEDGER),data/research_thesis_journal.csv)" $(THESIS_JOURNAL_ENTRY_ARGS)

thesis-journal-record:
ifneq ($(CONFIRM_REVIEWED),1)
	$(error CONFIRM_REVIEWED=1 is required after preview and source review)
endif
	@python3 -m src.research_thesis_journal --record --confirm-reviewed --ledger "$(or $(LEDGER),data/research_thesis_journal.csv)" $(THESIS_JOURNAL_ENTRY_ARGS)

help-full:
	@echo "Stock Research Command Center convenience commands"
	@echo ""
	@echo "First-time path:"
	@echo "  make demo             Print the clean visitor walkthrough"
	@echo "  make trusted-data-pilot TOP_N=10"
	@echo "                        Print the company-focused trusted-data pilot path"
	@echo "  make trusted-data-pilot-candidates TOP_N=10"
	@echo "                        Rank current company candidates for the next trusted-data pilot"
	@echo "  make trusted-data-pilot-packet TICKER=CRDO"
	@echo "                        Print one company's read-only evidence packet"
	@echo "  make trusted-data-pilot-lane LANE=fundamentals_dcf"
	@echo "                        Print one lane group's ordered proof steps and evidence summary"
	@echo "  make reviewed-data-proof"
	@echo "  make reviewed-batch-proof"
	@echo "  make proof-readiness-reconciliation TOP_N=20"
	@echo "                        Compare historical proof outcomes with current saved readiness without writing files"
	@echo "  make reviewed-batch-compare"
	@echo "  make reviewed-batch-preflight"
	@echo "                        Print the durable reviewed data proof ledger"
	@echo "  make fundamentals-batch-proof"
	@echo "                        Write the reviewed fundamentals/DCF batch proof packet"
	@echo "  make dcf-input-proof-queue"
	@echo "                        Show exact DCF input blockers and the safest proof path"
	@echo "  make dcf-input-proof-handoff"
	@echo "                        Show copy-only packet, gate, compare, and proof-record scaffold for a DCF input family"
	@echo "  make dcf-input-source-review"
	@echo "                        Show fillable source-review fields before DCF import rows or proof records"
	@echo "  make dcf-input-source-command-plan"
	@echo "                        Show copy-only DCF source-review, guard, validate, preview, and proof commands"
	@echo "  make dcf-input-source-guard"
	@echo "                        Validate reviewed DCF source fields and preview the import row without applying data"
	@echo "  make share-count-proof-queue"
	@echo "                        Show DCF blockers that specifically need shares-outstanding proof"
	@echo "  make price-history-proof-queue"
	@echo "                        Show short local price-history proof blockers after broad price coverage"
	@echo "  make price-history-batch-closeout"
	@echo "                        Print a read-only grouped still-blocked proof-record scaffold"
	@echo "  make lane-outcome-history"
	@echo "                        Summarize lane outcomes from the durable proof ledger"
	@echo "  make price-reviewed-run"
	@echo "                        Print the controlled reviewed capped price run workflow"
	@echo "  make data-release-decision"
	@echo "                        Print keep-local, reviewed-data-release, and cleanup choices after local data-output changes"
	@echo "  make public-release-package"
	@echo "                        Print exact product staging, generated exclusion, final checks, commit, and push steps"
	@echo "  make public-release-handoff"
	@echo "                        Print the copy-ready terminal handoff for verify, stage, commit, and push"
	@echo "  make license-status"
	@echo "                        Print the read-only license/reuse gate before public sharing"
	@echo "  make point-in-time-universe-status MANIFEST=<path> [REGISTRY=<path>]"
	@echo "                        Print deterministic validation truth for one immutable universe package"
	@echo "  make point-in-time-universe-preview MANIFEST=<path> [REGISTRY=<path>] [TOP_N=20]"
	@echo "                        Preview reproduction digests and capped canonical exclusions without writing"
	@echo "  make release-baseline-audit INVENTORY=<path> DISPOSITION=<path> REVIEWED_HISTORY=<path>"
	@echo "                        Verify inherited release bytes and reviewed branch history"
	@echo "  make us-listing-receipt-audit SNAPSHOT_DIR=<path>"
	@echo "                        Verify a dated, saved listing directory pair without importing"
	@echo "  make issuer-security-bridge DIRECTORY_SNAPSHOT=<path> SEC_CAPTURE=<path> [TOP_N=10]"
	@echo "                        Inspect same-date symbol association leads or report a cutoff mismatch"
	@echo "  make calibration-evidence-bundle-preview BUNDLE=<path>"
	@echo "                        Preview aggregate calibration evidence consistency without writing"
	@echo "  make session-source-preflight [SEC_USER_AGENT='Name email@example.com']"
	@echo "                        Check one session's SEC/yfinance/local-fundamentals path before retrying source-backed coverage work"
	@echo "  make source-activation-guide"
	@echo "                        Print read-only provider setup, source boundaries, and validate/preview/apply gates without exposing keys"
	@echo "  make provider-setup-checklist"
	@echo "                        Print checklist-style provider setup states without exposing keys"
	@echo "  make provider-smoke PROVIDER=fmp TICKER=NVDA"
	@echo "                        Validate/preview one keyed provider ticker without applying rows"
	@echo "  make hosted-demo-readiness"
	@echo "                        Print repo-side hosted Streamlit readiness without deploying or exposing secrets"
	@echo "  make universe-scope [TICKERS=NVDA,META] [SECTOR=Technology] [THEME=AI] [TOP_N=10]"
	@echo "                        Print active, ticker-list, sector/theme, ready-only, and missing-data scope commands without broad analysis"
	@echo "  make public-demo-readiness-pack"
	@echo "                        Print the small shareable public demo proof set"
	@echo "  make linkedin-share-check"
	@echo "                        Print the final LinkedIn Featured-card checklist"
	@echo "  make browser-qa-evidence"
	@echo "                        Check real dashboard screenshot assets and route expectations"
	@echo "  make browser-qa-capture-plan"
	@echo "                        Print the copy-ready real-screenshot capture and review sequence"
	@echo "  make public-ux-review-checklist"
	@echo "                        Print the read-only five-page desktop/mobile UX review checklist"
	@echo "  make public-ux-review-checklist-json"
	@echo "                        Print the machine-readable five-page desktop/mobile UX review checklist"
	@echo "  make public-ux-review-notes"
	@echo "                        Write the local Markdown note template for a normal-browser UX review"
	@echo "  make public-ux-review-notes-check"
	@echo "                        Summarize local UX review notes as pending, resolved, or environment-limited"
	@echo "  make public-ux-review-note"
	@echo "                        Record one local UX review note row without staging or refreshing data"
	@echo "  make pilot-review-feedback"
	@echo "                        Print the controlled 10-20 reviewer feedback capture guide"
	@echo "  make pilot-feedback-closeout"
	@echo "                        Print the reviewer feedback closeout and fix/defer checklist"
	@echo "  make readiness-ops-center"
	@echo "                        Print the broad lane-level readiness operations center"
	@echo "  make readiness-queue"
	@echo "                        Print fundamentals, peer, optional, and metric blocker queues"
	@echo "  make data-coverage-proof-queues"
	@echo "                        Print DCF, share-count, fundamentals, peer mapping, and peer valuation proof queues"
	@echo "  make pilot-readiness-check"
	@echo "                        Print sync, hygiene, freshness, proof-gate, public-check, and guardrail status"
	@echo "  make pilot-share-brief"
	@echo "                        Write the concise public/demo share brief without refreshing or applying data"
	@echo "  make pilot-readiness-packet"
	@echo "                        Write the reviewer-ready pilot packet without refreshing or applying data"
	@echo "  make coverage-frontier"
	@echo "                        Rank batch coverage opportunities by unlock impact"
	@echo "  make data-coverage-planner"
	@echo "                        Print repeatable coverage expansion lanes without changing local data"
	@echo "  make coverage-expansion-loop"
	@echo "                        Print the next reviewed coverage loop from planner to proof"
	@echo "  make readiness-ops-evidence"
	@echo "                        Print the broad lane operations evidence checklist"
	@echo "  make reviewed-batch"
	@echo "                        Preview or write a reviewed batch run packet for a selected lane"
	@echo "  make decision-proof-queue"
	@echo "                        Preview or write the compact decision proof queue from current readiness outputs"
	@echo "  make status-check TOP_N=5"
	@echo "  make stock-report-md TICKER=NVDA"
	@echo "  make dashboard-smoke"
	@echo "  make dashboard"
	@echo "  make public-check     Run before sharing the GitHub link"
	@echo ""
	@echo "Core:"
	@echo "  make demo             Print a short visitor workflow path without refreshing broad local data"
	@echo "  make trusted-data-pilot [TICKERS=NVDA,AVGO,AMD,MU,CRDO] [TOP_N=10] Print a read-only company-focused trusted-data pilot plan"
	@echo "  make trusted-data-pilot-candidates [TICKERS=NVDA,CRDO,META] [TOP_N=10] Rank read-only company candidates for the next trusted-data pilot"
	@echo "  make trusted-data-pilot-packet TICKER=CRDO Print one company's read-only before-report/review/validate/rejected-row/rebuild evidence packet"
	@echo "  make trusted-data-pilot-lane LANE=fundamentals_dcf [TICKERS=MU,CRDO,HOOD] [TOP_N=10] Print a read-only lane-group runbook and evidence summary"
	@echo "  make trusted-data-pilot-board [TICKERS=MU,CRDO,HOOD] [TOP_N=10] Print a read-only multi-ticker outcome board without writing CSVs"
	@echo "  make trusted-data-pilot-evidence [TICKERS=MU,CRDO] [OUTPUT=outputs/trusted_data_pilot_evidence.csv] Write current before-state proof paths"
	@echo "  make reviewed-data-proof [LEDGER=data/reviewed_data_proofs.csv] Print the durable reviewed data proof ledger"
	@echo "  make lane-outcome-history [LEDGER=data/reviewed_data_proofs.csv] Print lane outcome history from reviewed proof rows"
	@echo "  make reviewed-data-proof-record LANE=<lane> PROOF_ID=<id> PROOF_DATE=<yyyy-mm-dd> FINAL_OUTCOME=<supported|candidate_context_only|still_blocked|skipped|excluded> Record an intentional reviewed proof row"
	@echo "  make reviewed-batch-proof [LEDGER=data/reviewed_batch_proofs.csv] Print durable reviewed batch proof rows"
	@echo "  make proof-readiness-reconciliation [TOP_N=20] [TICKERS=ARCT] [JSON=1] Compare historical proof with current saved readiness"
	@echo "  make reviewed-batch-proof-record BATCH_ID=<id> LANE=<lane> REVIEW_DATE=<yyyy-mm-dd> FINAL_OUTCOME=<auto_supported|human_reviewed_supported|candidate_context_only|still_blocked|skipped|excluded> Record a reviewed or auto-gated batch outcome"
	@echo "  make reviewed-batch-preflight [LANE=prices] [TOP_N=100] [MAX_CANDIDATES=3500] Check snapshot, dry-run, compare, proof, and artifact gates"
	@echo "  make auto-refresh-plan       Print scheduler-ready source-backed auto-refresh lanes and auto gates"
	@echo "  make auto-refresh-daily      Print daily price, SEC filing/share-count, and fundamentals refresh commands"
	@echo "  make auto-refresh-runbook    Print compact scheduler runbook for SCHEDULE=daily|weekly|optional|all"
	@echo "  make auto-refresh-status     Print source activation, setup gaps, next command, and runbook pointer"
	@echo "  make refresh-operations-status Print read-only provider/retry planning status"
	@echo "  make refresh-operations-runbook Print the read-only refresh operations runbook"
	@echo "  make private-beta-readiness Print the read-only nine-area private-beta readiness contract"
	@echo "  make scheduler-activation-checklist Print the safe scheduler activation checklist"
	@echo "  make auto-apply-gate         Evaluate deterministic auto-apply gate fields for one staged slice"
	@echo "  make fundamentals-batch-proof [DRY_RUN=1] [TOP_N=10] [TICKERS=NVDA,MSFT] Preview or write the SEC/manual fundamentals proof packet with validate, preview, rejected-row, compare, and proof-record gates"
	@echo "  make share-count-proof-queue [TOP_N=10] [TICKERS=HOOD,ABNB] Show read-only DCF share-count proof blockers without applying data"
	@echo "  make price-history-proof-queue [TOP_N=10] [TICKERS=AIAI,AMAN] [INCLUDE_REVIEWED=1] Show unreviewed executable blockers by default, or reviewed wait-only rows in audit mode"
	@echo "  make price-history-batch-closeout [TOP_N=10] [TICKERS=AIAI,AMAN] Print a read-only grouped still-blocked proof-record scaffold"
	@echo "  make peer-batch-proof [DRY_RUN=1] [TOP_N=10] [TICKERS=NVDA,MSFT] Preview or write the peer mapping and mapped-peer valuation-input proof packet without inferring peers"
	@echo "  make peer-mapping-source-review [DRY_RUN=1] [TOP_N=10] [TICKERS=NVDA,MSFT] Preview or write a fillable source-review packet before editing data/imports/peers.csv"
	@echo "  make peer-mapping-writeback-guard TICKER=<ticker> PEER_TICKER=<peer> PEER_GROUP=<group> PEER_ROLE=<role> COMPARABILITY_BASIS=<basis> VALUATION_ANCHOR_ELIGIBLE=<yes|no> SOURCE=<url> AS_OF_DATE=<yyyy-mm-dd> REVIEWER=<name> REVIEW_DATE=<yyyy-mm-dd> Preview one reviewed peer import row; blocks incomplete evidence, duplicates, self-peers, placeholders, and stale readiness"
	@echo "  make price-reviewed-run [MAX_CANDIDATES=3500] [TOP_N=100] [PROVIDER=auto] Print reviewed capped price-run execution, diff, and rollback plan"
	@echo "  make public-demo-readiness-pack Print the small shareable public demo proof set"
	@echo "  make readiness-ops-center Print lane-level ready/partial/blocked/excluded operations without refreshing data"
	@echo "  make readiness-queue [TOP_N=10] Print fundamentals, peer, optional, and SPY/QQQ metric blocker queues"
	@echo "  make data-coverage-proof-queues [TOP_N=10] Print DCF, share-count, fundamentals, peer mapping, and peer valuation proof queues"
	@echo "  make coverage-frontier [TOP_N=10] Rank broad batch opportunities by unlock impact and safe command"
	@echo "  make data-coverage-planner [TOP_N=10] Print repeatable coverage expansion lanes with dry-run, proof, stop, and churn gates"
	@echo "  make coverage-expansion-loop [LANE=auto] [TOP_N=10] Print one copy-only planner -> preflight -> packet -> proof loop"
	@echo "  make readiness-ops-evidence [TOP_N=10] Print proof, churn, locked-lane, and exclusion evidence for readiness operations"
	@echo "  make reviewed-batch [DRY_RUN=1] [LANE=prices|fundamentals|share_count|peers|metrics|optional_context] [TOP_N=10] [TICKERS=NVDA,MSFT] Preview or write outputs/reviewed_batch_packet.md and .csv"
	@echo "  make decision-proof-queue [DRY_RUN=1] [TOP_N=12] [OUTPUT=outputs/decision_proof_queue.csv] [MD_OUTPUT=outputs/decision_proof_queue.md] Preview or write a copy-only proof queue from current decision/readiness outputs"
	@echo "  make benchmark-risk-review TICKER=NVDA [BENCHMARK=SPY] [RISK_FREE_RATE=0.04] Print one ticker's readiness-gated benchmark, risk, fundamentals, valuation, and peer review metrics"
	@echo "  make metric-readiness [TICKERS=NVDA,META] [TOP_N=10] [BENCHMARK=SPY] [RISK_FREE_RATE=0.04] Print the capped metric-readiness queue with freshness context"
	@echo "  make metric-readiness-board [TICKERS=NVDA,META] [TOP_N=10] [BENCHMARKS=SPY,QQQ] [OUTPUT=outputs/metric_readiness_board.csv] Print or optionally export the combined benchmark metric-readiness board"
	@echo "  make diff-hygiene     Print a read-only staging guide that separates product files from local data changes"
	@echo "  make diff-hygiene-summary Print a short read-only staging summary for public checks"
	@echo "  make pr-range-hygiene-check BASE_SHA=<sha> HEAD_SHA=<sha> Inspect committed PR paths for generated churn"
	@echo "  make diff-hygiene-files Write local pathspec files under outputs/staging for safer reviewed staging"
	@echo "  make data-release-decision Print read-only post-batch keep-local, reviewed-data-release, and cleanup guidance"
	@echo "  make public-release-package Print read-only product staging, generated exclusion, final checks, commit, and push guidance"
	@echo "  make staged-hygiene-check Fail if staged files include unreviewed local data/report changes"
	@echo "  make public-wording-check Scan public docs, dashboard copy, and sample reports for unsupported advice/execution wording"
	@echo "  make public-check     Run share-safe checks before posting the repo link; does not refresh broad local data"
	@echo "  make status [TOP_N=5] Refresh supporting artifacts, then print read-only local project status"
	@echo "  make status-check [TICKERS=NVDA,MSFT] [TOP_N=5] Print saved generated-snapshot local project status without refreshing artifacts; context can be stale"
	@echo "  make test             Run unit tests"
	@echo "  make pipeline         Generate core CSV outputs"
	@echo "  make stock-report-md TICKER=NVDA [MD_OUTPUT=outputs/stock_reports/nvda.md] Generate a readable Markdown report for demos and review"
	@echo "  make stock-report TICKER=NVDA [OUTPUT=outputs/nvda_stock_report.json] [MD_OUTPUT=outputs/stock_reports/nvda.md] Generate the report plus optional report data for inspection"
	@echo "  make local-tickers    List tickers discoverable from local CSV datasets"
	@echo "  make verify           Run deterministic local verification"
	@echo "  make validate-all     Run extended local validation and dashboard smoke check"
	@echo "  make daily            Optional broader end-to-end local workflow refresh"
	@echo "  make dashboard        Open the Streamlit dashboard"
	@echo "  make dashboard-smoke  Start dashboard headless and check Streamlit health"
	@echo "  make data-sources-check [TICKERS=NVDA,MSFT] [TOP_N=10] Validate local source availability and gap status without rewriting outputs"
	@echo "  make data-sources    Refresh source status and gap report outputs only"
	@echo "  make status now prints the top data gap, suggested check, guided batch, then verify/smoke steps"
	@echo "  Use make status first, then the printed focused check or guided batch, then verify/smoke, then dashboard review"
	@echo ""
	@echo "Research outputs:"
	@echo "  make monthly          Generate monthly research candidates"
	@echo "  make track-record     Generate local monthly picks track record"
	@echo "  make research-health-check [TICKERS=NVDA,MSFT] [TOP_N=10] Print the current read-only research health summary"
	@echo "  make risk-context     Print read-only liquidity, correlation, and proxy-risk readiness cards"
	@echo "  make research-health  Generate data quality, liquidity, and correlation outputs"
	@echo "  make project-status-check Print project status without writing dashboard snapshot files"
	@echo "  make project-status   Write the dashboard-ready project status summary"
	@echo "  make action-queue-check [TICKERS=NVDA,MSFT] [TOP_N=10] Print the current read-only action queue summary"
	@echo "  make action-queue     Generate prioritized data/research actions"
	@echo ""
	@echo "Data onboarding:"
	@echo "  make onboarding       Write source status, coverage, research-health, action queue, and project status outputs"
	@echo "  make coverage [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker-level local data coverage"
	@echo "  make data-wizard [TICKERS=NVDA,MSFT] [TOP_N=10] Show prioritized data coverage proof steps"
	@echo "  make unlock-ladder [TICKERS=NVDA,MSFT] [TOP_N=10] Show one next proof stage per ticker"
	@echo "  make unlock-summary [TICKERS=NVDA,MSFT] [TOP_N=10] Show grouped proof priorities by holdings, theme, and sector ETF"
	@echo "  make command-bundles [TICKERS=NVDA,MSFT] [TOP_N=10] Show holdings-first guided data batches for prices, SEC, and peers"
	@echo "  make command-bundle-details [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker-level rows for the current guided data batches"
	@echo "  make command-bundle-runbook [TICKERS=NVDA,MSFT] [TOP_N=10] Show ordered steps for the current guided data batches"
	@echo "  make bundle-prices [TICKERS=NVDA,MSFT] [TOP_N=10] Show the holdings-first price guided batch when available"
	@echo "  make bundle-fundamentals [TICKERS=NVDA,MSFT] [TOP_N=10] Show the holdings-first SEC fundamentals guided batch"
	@echo "  make bundle-peers [TICKERS=NVDA,MSFT] [TOP_N=10] Show the holdings-first peer-mapping guided batch"
	@echo "  make bundle-prices-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show the broader-queue price guided batch"
	@echo "  make bundle-fundamentals-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show the broader-queue SEC fundamentals guided batch"
	@echo "  make bundle-peers-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show the broader-queue peer-mapping guided batch"
	@echo "  make detail-prices [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker rows for the holdings-first price guided batch"
	@echo "  make detail-fundamentals [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker rows for the holdings-first SEC fundamentals guided batch"
	@echo "  make detail-peers [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker rows for the holdings-first peer-mapping guided batch"
	@echo "  make detail-prices-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker rows for the broader-queue price guided batch"
	@echo "  make detail-fundamentals-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker rows for the broader-queue SEC guided batch"
	@echo "  make detail-peers-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker rows for the broader-queue peer guided batch"
	@echo "  make runbook-prices [TICKERS=NVDA,MSFT] [TOP_N=10] Show step-by-step price checks for the holdings-first batch"
	@echo "  make runbook-fundamentals [TICKERS=NVDA,MSFT] [TOP_N=10] Show step-by-step SEC fundamentals checks for the holdings-first batch"
	@echo "  make runbook-peers [TICKERS=NVDA,MSFT] [TOP_N=10] Show step-by-step peer checks for the holdings-first batch"
	@echo "  make runbook-prices-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show step-by-step price checks for the broader queue"
	@echo "  make runbook-fundamentals-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show step-by-step SEC checks for the broader queue"
	@echo "  make runbook-peers-broader [TICKERS=NVDA,MSFT] [TOP_N=10] Show step-by-step peer checks for the broader queue"
	@echo "  make focus-price TICKER=AMD Show one ticker's price detail and next local checks"
	@echo "  make focus-fundamentals TICKER=NVDA Show one ticker's SEC/fundamentals detail and next local checks"
	@echo "  make focus-peers TICKER=NVDA Show one ticker's peer detail and next local checks"
	@echo "  make price-worklist [TICKERS=NVDA,MSFT] [TOP_N=10] Show ticker-by-ticker local price-history gaps"
	@echo "  make fundamentals-peer-worklist [TICKERS=NVDA,MSFT] [TOP_N=10] Show DCF and peer-relative local blockers"
	@echo "  make optional-context-worklist [TICKERS=NVDA,MSFT] [TOP_N=10] Show optional earnings and estimate gaps"
	@echo "  make sec-stage-queue [TICKERS=NVDA,MSFT] [TOP_N=10] Show prioritized SEC fundamentals staging candidates"
	@echo "  make peer-mapping-queue [TICKERS=NVDA,MSFT] [TOP_N=10] Show prioritized manual peer-mapping candidates"
	@echo "  Most read-only onboarding views also accept TOP_N=10 for a shorter local summary"
	@echo "  make templates        Write local CSV templates for peers, earnings, estimates, and manual fallbacks"
	@echo "  make import-staging   Write header-only staging CSV files under data/imports"
	@echo "  make validate-data    Validate local CSV datasets"
	@echo ""
	@echo "Advanced readiness boundaries:"
	@echo "  make readiness-preview [TOP_N=20] In-memory preview: stable readiness impact, change causes, and promotion evidence without writing files"
	@echo "  make readiness-evidence-remediation [TOP_N=20] [JSON=1] Closest-first inspection-only evidence queue; stdout only"
	@echo "  make golden-evidence-cohort [TOP_N=5] [JSON=1] Five-role inspection-only evidence packet; stdout only"
	@echo "  make golden-price-lineage-proof [LIVE=1] [REVIEW_CUTOFF=<iso>] [JSON=1] Four-name public price candidate proof; stdout only and no apply path"
	@echo "  make readiness-release-review [TOP_N=20] [JSON=1] Review the exact default readiness candidate without writing"
	@echo "  make readiness-release-record PREVIEW_RECEIPT=<receipt> REVIEWER=<name> REVIEW_DATE=<yyyy-mm-dd> TECHNICAL_DECISION=<approved|rejected> DISTRIBUTION_DECISION=<approved|rejected|external_review_required> CONFIRM_REVIEWED=1 Record one exact named review"
	@echo "  make readiness-release-guard RECORD_ID=<record_id> Revalidate one record and print exact named staging paths"
	@echo "  make readiness-snapshot PROFILE=<default|demo|local> Required profile; write one profile-specific prior snapshot from in-memory readiness"
	@echo "  make reviewed-batch-compare PROFILE=<default|demo|local> [BATCH_ID=<id>] [LANE=prices] [REVIEW_DATE=<yyyy-mm-dd>] Compare a profile-bound prior snapshot; current readiness is composed in memory and no current report is written; Required profile"
	@echo "  make readiness        Deprecated no-write guard; exits 2"
	@echo "  CONFIRM_MATERIALIZE=1 make readiness-materialize PROFILE=<default|demo|local> Confirmed ignored local materialization; write one ignored full readiness package"
	@echo ""
	@echo "Price fallback:"
	@echo "  make price-refresh-loop DRY_RUN=1 Preview the scalable capped refresh plan without changing local CSV files"
	@echo "  make price-refresh-loop DRY_RUN=1 MAX_CANDIDATES=3500 TOP_N=100 Preview a broad capped plan without calculating batches manually"
	@echo "  make price-refresh-loop [MAX_CANDIDATES=3500] [TOP_N=100] [PROVIDER=auto] [SLEEP_SECONDS=30] Run calculated capped batches after reviewing the dry run; avoids repeating 25-ticker refreshes manually"
	@echo "  make price-refresh [TOP_N=25] [PROVIDER=auto|yahoo|stooq|ibkr|fmp|alpha_vantage|finnhub] Attempt a capped missing-price remote refresh with configured fallback"
	@echo "  make price-refresh TICKERS=NVDA,MSFT [PROVIDER=auto] Attempt a targeted research-grade remote price refresh"
	@echo "  make price-status [TICKERS=NVDA,MSFT] [TOP_N=10] Show latest price update status"
	@echo "  make import-prices    Import verified CSVs from data/staged/prices/ into data/prices.csv"
	@echo "  make price-coverage   Write data/price_coverage_report.csv with rows per universe ticker"
	@echo "  Start with make status, then the printed price check or guided batch"
	@echo "  make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=yahoo_manual"
	@echo "  make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=<source_id> SOURCE_REF=<durable_reference> RETRIEVED_AT=<timezone-aware-timestamp> AS_OF=<review-cutoff>"
	@echo "  make price-validate TICKERS=NVDA AS_OF=<review-cutoff> && make price-preview TICKERS=NVDA AS_OF=<same-cutoff>"
	@echo "  After reviewing changes, use price-apply with the same TICKERS and AS_OF values."
	@echo ""
	@echo "Preview-first fundamentals and universe imports:"
	@echo "  export SEC_USER_AGENT='Name email@example.com'"
	@echo "  make sec-stage TICKERS=NVDA,MSFT"
	@echo "  make sec-fundamentals-preview TICKERS=AAPL,NVDA,AMD Official SEC annual comparison; max five explicit tickers; no cache, staging, or apply writes"
	@echo "  make sec-fundamentals-patch-preview SEC_PREVIEW=/tmp/reviewed-sec-preview.json EXPECTED_SEC_PREVIEW_SHA256=<sha256> EXPECTED_CANONICAL_SHA256=<sha256> Exact reviewed-cell projection; drift fails closed; no writes or apply"
	@echo "  make yfinance-stage TICKERS=NVDA"
	@echo "  make fundamentals-source-ladder TICKERS=NVDA"
	@echo "                        Try SEC, yfinance, FMP, Alpha Vantage, then Finnhub before stopping at reviewed blocker evidence"
	@echo "  make fundamentals-source-ladder-queue TOP_N=10"
	@echo "                        Run the source ladder against top DCF blockers without manually collecting ticker symbols"
	@echo "  make fmp-stage TICKERS=NVDA / make alpha-vantage-stage TICKERS=NVDA / make finnhub-stage TICKERS=NVDA"
	@echo "                        Stage provider-assisted fundamentals through data/imports/fundamentals.csv"
	@echo "  make optional-context-source-ladder TICKERS=NVDA"
	@echo "                        Try yfinance, FMP, Alpha Vantage, then Finnhub for optional earnings/estimate rows"
	@echo "  make optional-context-source-ladder-queue TOP_N=10"
	@echo "                        Dry-run optional-context source ladder against top locked earnings/estimate rows"
	@echo "  make dcf-readiness   Write data/dcf_readiness.csv"
	@echo "  make import-fundamentals Import verified CSVs from data/staged/fundamentals/ into data/imports/fundamentals.csv"
	@echo "  make import-earnings Import verified CSVs from data/staged/earnings/ into data/imports/earnings.csv"
	@echo "  make import-analyst-estimates Import verified CSVs from data/staged/analyst_estimates/ into data/imports/analyst_estimates.csv"
	@echo "  make optional-context-summary [TOP_N=10] Read-only optional earnings/analyst readiness summary without writing CSVs"
	@echo "  make optional-context-readiness Write data/earnings_readiness.csv and data/analyst_estimates_readiness.csv"
	@echo "  make imports-validate IMPORT_TICKERS=NVDA && make imports-preview IMPORT_TICKERS=NVDA"
	@echo "  make imports-apply IMPORT_TICKERS=NVDA only after validation passes, preview scope is intended, rejected rows are zero, and source provenance is present"
	@echo "                        Use IMPORT_TICKERS for narrow reviewed slices; broad imports-apply requires ALLOW_BROAD_IMPORT_APPLY=1 after full staged-scope review"
	@echo "  make universe-preview"
	@echo "  make universe-preview-summary"
	@echo "  make universe-stage [OVERWRITE=1]  Stage reviewed universe rows without applying them"
	@echo "  make universe-apply  Apply staged universe rows after review"
	@echo "  make universe-refresh Refresh master/active universe reports"
	@echo "  make universe-report  Write data/reports/universe_coverage_report.csv"
	@echo "  make universe-active  Ensure data/universe_active.csv exists"

demo:
	@echo "Stock Research Command Center visitor workflow"
	@echo "Read-only guide: this target prints the external reviewer path only. It does not refresh data, import rows, or rewrite reports."
	@echo "Full share-ready walkthrough: docs/PUBLIC_DEMO_WALKTHROUGH.md"
	@echo "Run these from the repository root so make can find the project targets."
	@echo ""
	@echo "External Reviewer Start Here"
	@echo ""
	@echo "Visitor workflow path:"
	@echo "   Home -> Stock Selector -> Single-Stock Report -> Data Health -> Proof History"
	@echo "   Optional state examples: NVDA DCF/peer ready, ACIC DCF-gated, AACI fundamentals-blocked, QQQ excluded, MU peer-ready"
	@echo "What this proves: readiness-backed selection comes first, ready data is analyzed, blocked data stays visible, and non-applicable methods are excluded instead of forced."
	@echo "Data-confidence note: data confidence describes readiness and review routing, not investment conviction."
	@echo ""
	@echo "1. Open the README preview and public walkthrough:"
	@echo "   docs/PUBLIC_DEMO_WALKTHROUGH.md"
	@echo ""
	@echo "2. Open the clean dashboard path:"
	@echo "   make demo-dashboard"
	@echo ""
	@echo "3. Follow one ticker in the app before using terminal proof:"
	@echo "   Start with Stock Selector, open NVDA or another readiness-backed row, then use Data Health only if an input is blocked."
	@echo ""
	@echo "4. Optional current selected-profile readiness and lane truth:"
	@echo "   make readiness-ops-center"
	@echo "   Proves: current selected-profile readiness and lane truth without changing local files."
	@echo "   make status-check TOP_N=5"
	@echo "   Saved generated-snapshot counts and blockers only; this context can be stale."
	@echo ""
	@echo "5. Optional sample reports after the app flow is clear:"
	@echo "   make stock-report-md TICKER=NVDA  # DCF-ready company example"
	@echo "   make stock-report-md TICKER=ACIC  # price context with DCF gated"
	@echo "   make stock-report-md TICKER=QQQ   # ETF/index monitor context"

	@echo ""
	@echo "6. Smoke-test the dashboard:"
	@echo "   make dashboard-smoke"
	@echo "   Proves: the Streamlit app can boot and answer its local health check."
	@echo ""
	@echo "7. If you are asking what to do next:"
	@echo "   make next-stage"
	@echo "   Proves: the current package answer, hosted-demo state, provider-key state, source-proof queue status, and decision ladder without refreshing data, importing rows, staging files, pushing, deploying, or exposing secrets."
	@echo ""
	@echo "Advanced source-proof follow-up, only after project-status says it is executable:"
	@echo "   make project-status-check"
	@echo "   make provider-setup-checklist  # use when project-status-check says source-proof queues are exhausted"
	@echo "   Do not open broad proof queues unless project-status-check shows executable source-backed candidates."
	@echo ""
	@echo "Before sharing or committing:"
	@echo "   make public-check"
	@echo "   make browser-qa-evidence"
	@echo "   make diff-hygiene-summary"
	@echo "   make staged-hygiene-check # after staging, before commit"
	@echo ""
	@echo "This target only prints a visitor path. Optional stock-report-md commands write local Markdown reports under outputs/stock_reports/."
	@echo "Share-safe story: start with the connected workflow, then use NVDA, ACIC, AACI, QQQ, and MU only as optional state examples."

demo-data-build:
	@python3 -m src.demo_data_builder --overwrite

demo-data-check:
	@python3 -m src.demo_data_builder --check

local-profile-seed:
	@python3 -m src.local_profile_seed --overwrite

browser-qa-evidence:
	@python3 -m src.browser_qa_evidence --strict

browser-qa-capture-plan:
	@python3 -m src.browser_qa_evidence --capture-plan

public-performance-contract:
	@python3 -m src.public_performance_gate --contract

public-performance-gate:
	@python3 -m src.public_performance_gate --browser --warm-runs $(or $(WARM_RUNS),5) --cold-runs $(or $(COLD_RUNS),1) --timeout-seconds $(or $(TIMEOUT_SECONDS),30) $(if $(BASE_URL),--base-url "$(BASE_URL)",) $(if $(CHROME),--chrome "$(CHROME)",)

commercial-beta-performance-contract:
	@python3 -m src.public_performance_gate --workflow research --contract --root .

commercial-beta-performance-gate:
	@python3 -m src.public_performance_gate --workflow research --browser --root . --warm-runs $(or $(WARM_RUNS),5) --cold-runs $(or $(COLD_RUNS),1) --timeout-seconds $(or $(TIMEOUT_SECONDS),30) --output "$(or $(OUTPUT),/tmp/stock-command-center-commercial-beta-performance.json)" $(if $(BASE_URL),--base-url "$(BASE_URL)",) $(if $(CHROME),--chrome "$(CHROME)",)

research-accessibility-browser-check:
	@python3 -m src.research_accessibility_browser_gate --root . --timeout-seconds $(or $(TIMEOUT_SECONDS),45) \
		--allow-dirty-path src/browser_qa_evidence.py \
		--allow-dirty-path src/dashboard.py \
		--allow-dirty-path src/dashboard_navigation.py \
		--allow-dirty-path src/dashboard_render_smoke.py \
		--allow-dirty-path src/dashboard_visual_system.py \
		--allow-dirty-path src/project_status.py \
		--allow-dirty-path src/public_performance_gate.py \
		--allow-dirty-path src/readiness_ops.py \
		--allow-dirty-path src/research_accessibility_browser_gate.py \
		--allow-dirty-path src/research_loop.py \
		--allow-dirty-path src/research_workspace.py \
		--allow-dirty-path src/workspace_visual_browser_gate.py \
		--allow-dirty-path tests/test_browser_qa_evidence.py \
		--allow-dirty-path tests/test_dashboard_helpers.py \
		--allow-dirty-path tests/test_dashboard_navigation.py \
		--allow-dirty-path tests/test_dashboard_render_smoke.py \
		--allow-dirty-path tests/test_dashboard_visual_system.py \
		--allow-dirty-path tests/test_project_status.py \
		--allow-dirty-path tests/test_public_performance_gate.py \
		--allow-dirty-path tests/test_public_v1_release_docs.py \
		--allow-dirty-path tests/test_readiness_ops.py \
		--allow-dirty-path tests/test_research_accessibility_browser_gate.py \
		--allow-dirty-path tests/test_research_loop.py \
		--allow-dirty-path tests/test_research_mode_dashboard_contract.py \
		--allow-dirty-path tests/test_research_workspace.py \
		--allow-dirty-path tests/test_workspace_visual_browser_gate.py \
		--allow-dirty-path tests/test_launchers.py \
		--allow-dirty-path README.md \
		--allow-dirty-path ROADMAP.md \
		--allow-dirty-path docs/DASHBOARD_QA.md \
		--allow-dirty-path docs/PERSONAL_RESEARCH_MODE.md \
		--allow-dirty-path docs/PUBLIC_RELEASE_CHECKLIST.md \
		--allow-dirty-path docs/superpowers/specs/2026-08-12-hypothetical-paper-position-laboratory-design.md \
		--allow-dirty-path docs/internal/COMMERCIAL_RESEARCH_BETA_CONTINUATION_GOAL_PROMPT.md \
		--allow-dirty-path Makefile \
		$(if $(BASE_URL),--base-url "$(BASE_URL)",) $(if $(CHROME),--chrome "$(CHROME)",)

workspace-visual-browser-check:
ifndef ROUTES
	$(error ROUTES is required)
endif
ifndef VIEWPORTS
	$(error VIEWPORTS is required)
endif
ifndef ZOOMS
	$(error ZOOMS is required)
endif
ifndef OUTPUT_DIR
	$(error OUTPUT_DIR is required)
endif
	@python3 -m src.workspace_visual_browser_gate \
		--routes "$(ROUTES)" \
		--viewports "$(VIEWPORTS)" \
		--zooms "$(ZOOMS)" \
		--output-dir "$(OUTPUT_DIR)"

company-workbench-html-browser-check:
	@packet_dir="$$(mktemp -d /tmp/stock-company-workbench-html-browser.XXXXXX)" && \
		HTML_BRIEF_BROWSER_OUTPUT_DIR="$$packet_dir" PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests/test_company_workbench_html_browser_gate.py && \
		test -s "$$packet_dir/results.json" && \
		test -s "$$packet_dir/source-hashes.json" && \
		for packet in "$$packet_dir/results.json" "$$packet_dir/source-hashes.json"; do \
			packet_hash="$$(shasum -a 256 "$$packet" | awk '{print $$1}')"; \
			printf '%s %s\n' "$$packet" "$$packet_hash"; \
		done

public-ux-review-checklist:
	@python3 -m src.public_ux_review_checklist

public-ux-review-checklist-json:
	@python3 -m src.public_ux_review_checklist --json

public-ux-review-notes:
	@python3 -m src.public_ux_review_checklist --notes

public-ux-review-notes-check:
	@python3 -m src.public_ux_review_checklist --notes-status

public-ux-review-note:
	@python3 -m src.public_ux_review_checklist --record-note --page "$(PAGE)" --viewport "$(VIEWPORT)" --first-answer-visible "$(FIRST_ANSWER)" --primary-next-action-visible "$(NEXT_ACTION)" --advanced-details-collapsed "$(ADVANCED_COLLAPSED)" --classification "$(OUTCOME)" --note-text "$(NOTES)"

pilot-review-feedback:
	@echo "Controlled Pilot Review Feedback"
	@echo "Read-only: this target prints the 10-20 external reviewers feedback capture guide; all counted sessions must be independent target-persona reviews."
	@echo "It does not refresh data, import rows, stage files, commit, push, or deploy."
	@echo "Research-only: pilot feedback is product clarity evidence, not data proof, source proof, data freshness proof, investment advice, broker integration, or a trade instruction."
	@echo ""
	@echo "Use: docs/PILOT_REVIEW_FEEDBACK_TEMPLATE.md"
	@echo "Structured log template: docs/PILOT_REVIEW_FEEDBACK_LOG_TEMPLATE.csv"
	@echo "Local-only working copy: cp docs/PILOT_REVIEW_FEEDBACK_LOG_TEMPLATE.csv /tmp/stock-command-center-pilot-feedback.csv"
	@echo ""
	@echo "Reviewer path:"
	@echo "   Research Desk -> Discover -> Company Workbench -> Monitor"
	@echo ""
	@echo "Ask the complete task questions:"
	@echo "   1. Where did you start?"
	@echo "   2. What could you use now?"
	@echo "   3. What was blocked or excluded?"
	@echo "   4. What evidence supports one conclusion?"
	@echo "   5. What was difficult to author or update?"
	@echo "   6. What would you do next?"
	@echo "   7. Would you use this workflow again?"
	@echo "   8. What is the most important missing workflow?"
	@echo ""
	@echo "Scorecard: Task success; Time to first useful answer; Readiness comprehension; Evidence trace; Authoring friction; Misuse risk; Trust; Perceived performance; Repeat-use case; Repeat-use intent; Most important missing workflow."
	@echo "Before starting, confirm voluntary participation, withdrawal rights, minimal anonymous capture, and the working-note deletion date."
	@echo "Closeout outcomes: clear, reproducible_ui_issue, documentation_gap, environment_limited, intentionally_deferred."
	@echo "Do not capture names, account details, investment opinions, price targets, trade decisions, or portfolio information."
	@echo "Commit a feedback log only after removing personal information and only when it is intentionally reviewed pilot evidence."
	@echo ""
	@echo "After a reproducible UI issue is fixed:"
	@echo "   make public-ux-review-notes-check"
	@echo "   make dashboard-smoke"
	@echo "   make browser-qa-evidence"
	@echo "   make public-check"

pilot-feedback-closeout:
	@echo "Pilot Feedback Closeout"
	@echo "Read-only: this target prints the reviewer feedback closeout checklist."
	@echo "It does not refresh data, import rows, stage files, commit, push, deploy, or publish feedback."
	@echo "Research-only: pilot feedback is product workflow evidence, not data proof, source proof, data freshness proof, investment advice, broker integration, or a trade instruction."
	@echo ""
	@echo "Use: docs/PILOT_FEEDBACK_CLOSEOUT_CHECKLIST.md"
	@echo "Working log stays outside Git: /tmp/stock-command-center-pilot-feedback.csv"
	@echo ""
	@echo "Classify every row as one of:"
	@echo "   clear"
	@echo "   reproducible_ui_issue"
	@echo "   documentation_gap"
	@echo "   environment_limited"
	@echo "   intentionally_deferred"
	@echo ""
	@echo "Fix only reproducible product issues; do not expand coverage, add providers, or apply imports from feedback alone."
	@echo "After fixes or classifications:"
	@echo "   make public-ux-review-notes-check"
	@echo "   make dashboard-smoke"
	@echo "   make browser-qa-evidence"
	@echo "   make public-wording-check"
	@echo "   make public-check"
	@echo "   make diff-hygiene-summary"
	@echo "   git diff --check"

.PHONY: pilot-feedback-summary
ifneq ($(filter pilot-feedback-summary,$(MAKECMDGOALS)),)
# Preserve command-line values as literal environment data, including dollar
# signs and quotes; do not expand them into shell source or Make functions.
unexport INPUT AS_OF JSON
export STOCK_PILOT_FEEDBACK_INPUT := $(value INPUT)
export STOCK_PILOT_FEEDBACK_CUTOFF := $(value AS_OF)
export STOCK_PILOT_FEEDBACK_JSON := $(value JSON)
endif
pilot-feedback-summary:
ifndef INPUT
	$(error INPUT is required: an anonymous pilot feedback CSV outside Git)
endif
ifndef AS_OF
	$(error AS_OF is required: an explicit YYYY-MM-DD cutoff)
endif
	@set -- --input "$$STOCK_PILOT_FEEDBACK_INPUT" --as-of "$$STOCK_PILOT_FEEDBACK_CUTOFF"; \
	case "$$STOCK_PILOT_FEEDBACK_JSON" in 1|true|TRUE) set -- "$$@" --json ;; esac; \
	exec python3 -B -m src.pilot_feedback "$$@"

linkedin-share-check:
	@echo "LinkedIn Share Check"
	@echo "Read-only: this target prints the final LinkedIn visual checklist only. It does not open LinkedIn, upload files, edit your profile, refresh data, stage files, commit, or push."
	@echo "Research-only: this is portfolio/demo packaging, not investment advice, data freshness proof, broker integration, or trade instruction."
	@echo ""
	@echo "1. Open your LinkedIn profile and confirm the Featured card title matches:"
	@echo "   Stock Research Command Center | Evidence-First Equity Research"
	@echo "2. Link to https://yuzej21.github.io/Stock-Analysis/amd.html as the primary dated SEC filing example. It is read-only; public peer valuation remains withheld pending approved same-day prices."
	@echo "3. Use docs/assets/amd-sec-filing-case.jpg as the Featured image for the linked filing case. The image at docs/assets/linkedin-public-dashboard.png illustrates the local Workbench."
	@echo "4. For the full interactive workflow, open the separately labelled synthetic demo at https://yuzej21.github.io/Stock-Analysis/. In Monitor, use Review saved evidence and record Reviewed or Still open. The choice resets on reload. Use a screenshot of the linked English demo."
	@echo "5. Keep the GitHub repository as a reference for the code and roadmap. The full local app follows Research Desk -> Discover -> Company Workbench -> Monitor."
	@echo "6. Open the Featured URL and confirm it matches the card. Use docs/LINKEDIN_PROJECT_BRIEF.md for the current copy."
	@echo "7. Stop before claiming screenshots prove current data freshness, readiness counts, coverage completion, provider-key activation, hosting, market validation, or investment advice."
	@echo ""
	@echo "Next safe repo checks:"
	@echo "   make public-check"
	@echo "   make browser-qa-evidence"
	@echo "   make diff-hygiene-summary"

pilot-readiness-check:
	@python3 -m src.pilot_readiness --profile "$(or $(PROFILE),default)" --top-n $(or $(TOP_N),10)

pilot-readiness-packet:
	@python3 -m src.pilot_readiness --profile "$(or $(PROFILE),default)" --packet --top-n $(or $(TOP_N),10) $(if $(OUTPUT),--output "$(OUTPUT)",)

pilot-share-brief:
	@python3 -m src.pilot_readiness --profile "$(or $(PROFILE),default)" --share-brief --top-n $(or $(TOP_N),10) $(if $(OUTPUT),--output "$(OUTPUT)",)

trusted-data-pilot:
	@case "$(PROFILE)" in default|demo|local) ;; *) echo "PROFILE must be exactly one of: default, demo, local" >&2; exit 2;; esac
	@echo "Trusted Data Pilot"
	@echo "Read-only guide: this target prints commands only. It does not refresh prices, import rows, edit CSVs, or change readiness outputs."
	@echo ""
	@echo "Goal: improve 5-10 reviewed companies first, then prove readiness changed."
	@echo "Scope: $(if $(TICKERS),$(TICKERS),choose 5-10 tickers from the active research list or visitor workflow examples)"
	@echo "Suggested company pilot: $(if $(TICKERS),$(TICKERS),NVDA,AVGO,AMD,MU,CRDO,COHR,LITE,HOOD,TSLA,META)"
	@echo "ETF/index examples such as QQQ and SMH are monitor-context demos, not operating-company DCF targets."
	@echo "Ticker-scoped example: make trusted-data-pilot TICKERS=NVDA,AVGO,AMD,MU,CRDO TOP_N=10"
	@echo "Status gate: make project-status-check before choosing candidate tickers"
	@echo "Candidate list: make trusted-data-pilot-candidates TOP_N=10 only when project-status-check shows executable company candidates"
	@echo "Company-by-company loop: open one report, choose the matching lane, then validate trusted rows before reading any new valuation."
	@echo "Starter loop example: make stock-report-md TICKER=CRDO -> make trusted-data-pilot-packet TICKER=CRDO -> run the packet's lane-specific review command"
	@echo "Pilot proof target: each company should end with a regenerated report showing ready, locked, or excluded sections from current local evidence."
	@echo "Evidence bundle: keep the before/after readiness count, one regenerated Markdown report, the exact review, validate/preview gate, apply boundary, rejected-row report, and proof commands that changed the state."
	@if [ -n "$$SEC_USER_AGENT" ]; then echo "SEC credential state: SEC_USER_AGENT is configured for local staging checks."; else echo "SEC credential state: SEC_USER_AGENT is not configured; use manual trusted fundamentals or stop at diagnostics."; fi
	@echo "Evidence table columns to record: ticker | before_mode | after_mode | outcome_state | changed_inputs | validation_commands | report_path | still_blocked_reason."
	@echo "Stop condition: if trusted source rows are unavailable, do not fill placeholders; leave the ticker visibly blocked by missing data and record the missing input."
	@echo "Pilot evidence packet: baseline readiness, before report, focused blocker check, lane review path, validate/preview gate, apply boundary, rejected-row check, rebuild proof, and still-blocked evidence row."
	@echo "One-company packet example:"
	@echo "   make readiness-snapshot PROFILE=$(PROFILE)"
	@echo "   make project-status-check"
	@echo "   make trusted-data-pilot-candidates TOP_N=10  # only when project-status-check shows executable company candidates"
	@echo "   make trusted-data-pilot-packet TICKER=<ticker>"
	@echo "   make stock-report-md TICKER=<ticker>"
	@echo "   Run the lane-specific review command printed by the packet:"
	@echo "      fundamentals lane: make focus-fundamentals TICKER=<ticker>"
	@echo "      peer lane: make focus-peers TICKER=<ticker>"
	@echo "   make imports-validate IMPORT_TICKERS=<ticker> && make imports-preview IMPORT_TICKERS=<ticker>"
	@echo "   make imports-apply IMPORT_TICKERS=<ticker> only after validation passes, preview scope is intended, rejected rows are zero, and source provenance is present."
	@echo "   Use the broad imports-apply sequence only after every staged row is source-reviewed and intended."
	@echo "   Check the rejected-row report printed by the packet before treating the lane as available."
	@echo "   Run the matching in-memory comparison proof:"
	@echo "      fundamentals lane: make dcf-readiness && make reviewed-batch-compare PROFILE=$(PROFILE) LANE=fundamentals BATCH_ID=<reviewed_batch_id> REVIEW_DATE=<yyyy-mm-dd>"
	@echo "      peer lane: make reviewed-batch-compare PROFILE=$(PROFILE) LANE=peers BATCH_ID=<reviewed_batch_id> REVIEW_DATE=<yyyy-mm-dd> && make peer-mapping-queue TOP_N=25"
	@echo "   make stock-report-md TICKER=<ticker>"
	@echo ""
	@echo "1. Save the current baseline:"
	@echo "   make readiness-snapshot PROFILE=$(PROFILE)"
	@echo ""
	@echo "2. Check current selected-profile readiness and lane truth:"
	@echo "   make readiness-ops-center"
	@echo "   Saved generated-snapshot context; this can be stale:"
	@echo "   make status-check $(if $(TICKERS),TICKERS=$(TICKERS) )TOP_N=$(or $(TOP_N),10)"
	@echo ""
	@echo "3. Check whether price coverage can be improved safely:"
	@echo "   make price-worklist $(if $(TICKERS),TICKERS=$(TICKERS) )TOP_N=$(or $(TOP_N),10)"
	@echo "   make price-refresh-loop DRY_RUN=1 MAX_CANDIDATES=$(or $(TOP_N),10) TOP_N=$(or $(TOP_N),10) PROVIDER=auto"
	@echo "   Use a real capped price loop only after reviewing the dry run and saving a readiness snapshot."
	@echo ""
	@echo "4. Review fundamentals / DCF blockers:"
	@echo "   make sec-stage-queue $(if $(TICKERS),TICKERS=$(TICKERS) )TOP_N=25"
	@echo "   make focus-fundamentals TICKER=<ticker>"
	@echo "   If SEC staging is not configured or source rows are not ready, stop at diagnostics and keep the ticker visibly blocked by missing data."
	@echo ""
	@echo "5. Review source-backed peer blockers:"
	@echo "   make peer-mapping-queue $(if $(TICKERS),TICKERS=$(TICKERS) )TOP_N=25"
	@echo "   make focus-peers TICKER=<ticker>"
	@echo "   Add peers only when you have source-backed relationships; sector/industry fallback is context, not trusted peer valuation."
	@echo ""
	@echo "6. Use trusted fundamentals, peer, earnings, or estimate rows only, then validate before apply:"
	@echo "   make templates"
	@echo "   make imports-validate IMPORT_TICKERS=<ticker>"
	@echo "   make imports-preview IMPORT_TICKERS=<ticker>"
	@echo "   make imports-apply IMPORT_TICKERS=<ticker>"
	@echo ""
	@echo "7. Prove the lane is available before reading valuation with the same profile used for the baseline:"
	@echo "   make reviewed-batch-compare PROFILE=$(PROFILE) LANE=prices BATCH_ID=<reviewed_batch_id> REVIEW_DATE=<yyyy-mm-dd>"
	@echo "   make dcf-readiness && make reviewed-batch-compare PROFILE=$(PROFILE) LANE=fundamentals BATCH_ID=<reviewed_batch_id> REVIEW_DATE=<yyyy-mm-dd>"
	@echo "   make reviewed-batch-compare PROFILE=$(PROFILE) LANE=peers BATCH_ID=<reviewed_batch_id> REVIEW_DATE=<yyyy-mm-dd> && make peer-mapping-queue $(if $(TICKERS),TICKERS=$(TICKERS) )TOP_N=25"
	@echo "   make stock-report-md TICKER=<ticker>"
	@echo ""
	@echo "8. Keep the public branch clean:"
	@echo "   make diff-hygiene"
	@echo "   Stage only intentional docs/code/tests or reviewed sample Markdown reports; keep broad CSV/JSON refresh churn local unless it is the reviewed artifact."
	@echo ""
	@echo "Guardrail: do not fabricate fundamentals, peers, earnings, estimates, valuation inputs, or recommendations."

trusted-data-pilot-candidates:
	@python3 -m src.trusted_data_pilot --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(filter 1 true TRUE yes YES,$(VERBOSE)),--verbose,)

trusted-data-pilot-packet:
ifndef TICKER
	$(error TICKER is required, for example: make trusted-data-pilot-packet TICKER=CRDO)
endif
	@python3 -m src.trusted_data_pilot --packet $(TICKER)

trusted-data-pilot-lane:
ifndef LANE
	$(error LANE is required, for example: make trusted-data-pilot-lane LANE=fundamentals_dcf)
endif
	@python3 -m src.trusted_data_pilot --lane $(LANE) --tickers $(if $(TICKERS),$(TICKERS),$(DEFAULT_TRUSTED_PILOT_TICKERS)) --top-n $(or $(TOP_N),10)

trusted-data-pilot-board:
	@python3 -m src.trusted_data_pilot --tickers $(if $(TICKERS),$(TICKERS),$(DEFAULT_TRUSTED_PILOT_TICKERS)) --top-n $(or $(TOP_N),10) --board

trusted-data-pilot-evidence:
	@python3 -m src.trusted_data_pilot --tickers $(if $(TICKERS),$(TICKERS),$(DEFAULT_TRUSTED_PILOT_EVIDENCE_TICKERS)) --top-n $(or $(TOP_N),10) --write-evidence $(or $(OUTPUT),outputs/trusted_data_pilot_evidence.csv)

reviewed-data-proof:
	@python3 -m src.reviewed_data_proof --ledger $(or $(LEDGER),data/reviewed_data_proofs.csv)

lane-outcome-history:
	@python3 -m src.reviewed_data_proof --ledger $(or $(LEDGER),data/reviewed_data_proofs.csv) --history

price-reviewed-run:
	@python3 -m src.reviewed_data_proof --price-reviewed-run --max-candidates $(or $(MAX_CANDIDATES),3500) --top-n $(or $(TOP_N),100) --provider $(or $(PROVIDER),auto) --sleep-seconds $(or $(SLEEP_SECONDS),30)

public-demo-readiness-pack:
	@python3 -m src.reviewed_data_proof --ledger $(or $(LEDGER),data/reviewed_data_proofs.csv) --public-demo-pack

readiness-ops-center:
	@python3 -m src.readiness_ops --root .

readiness-queue:
	@python3 -m src.readiness_ops --root . --readiness-queue --top-n $(or $(TOP_N),10)

data-coverage-proof-queues:
	@python3 -m src.readiness_ops --root . --coverage-proof-queues --top-n $(or $(TOP_N),10)

coverage-frontier:
	@python3 -m src.readiness_ops --root . --coverage-frontier --top-n $(or $(TOP_N),10)

data-coverage-planner:
	@python3 -m src.readiness_ops --root . --expansion-plan --top-n $(or $(TOP_N),10)

coverage-expansion-loop:
	@python3 -m src.coverage_expansion_loop --root . --lane $(or $(LANE),auto) --top-n $(or $(TOP_N),10) --max-candidates $(or $(MAX_CANDIDATES),3500) --provider $(or $(PROVIDER),auto)

readiness-ops-evidence:
	@python3 -m src.readiness_ops --root . --evidence --top-n $(or $(TOP_N),10)

reviewed-batch:
	@python3 -m src.reviewed_batch --root . --profile $(or $(PROFILE),default) --lane $(or $(LANE),prices) --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) --md-output $(or $(MD_OUTPUT),outputs/reviewed_batch_packet.md) --csv-output $(or $(CSV_OUTPUT),outputs/reviewed_batch_packet.csv) $(if $(DRY_RUN),--dry-run,)

fundamentals-batch-proof:
	@python3 -m src.reviewed_batch --root . --profile $(or $(PROFILE),default) --lane fundamentals --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) --md-output $(or $(MD_OUTPUT),outputs/fundamentals_batch_proof.md) --csv-output $(or $(CSV_OUTPUT),outputs/fundamentals_batch_proof.csv) $(if $(DRY_RUN),--dry-run,)

peer-batch-proof:
	@python3 -m src.reviewed_batch --root . --profile $(or $(PROFILE),default) --lane peers --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) --md-output $(or $(MD_OUTPUT),outputs/peer_batch_proof.md) --csv-output $(or $(CSV_OUTPUT),outputs/peer_batch_proof.csv) $(if $(DRY_RUN),--dry-run,)

peer-mapping-source-review:
	@python3 -m src.peer_mapping_source_review --root . --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) $(if $(MD_OUTPUT),--md-output "$(MD_OUTPUT)",) $(if $(CSV_OUTPUT),--csv-output "$(CSV_OUTPUT)",) $(if $(DRY_RUN),--dry-run,)

peer-mapping-writeback-guard:
	@python3 -m src.peer_mapping_source_review --root . --guard-writeback --ticker "$(TICKER)" --peer-ticker "$(PEER_TICKER)" --peer-group "$(PEER_GROUP)" --sector "$(SECTOR)" --industry "$(INDUSTRY)" --peer-role "$(PEER_ROLE)" --source "$(SOURCE)" --as-of-date "$(AS_OF_DATE)" --relationship-rationale "$(RELATIONSHIP_RATIONALE)" --comparability-basis "$(COMPARABILITY_BASIS)" --valuation-anchor-eligible "$(VALUATION_ANCHOR_ELIGIBLE)" --reviewer "$(REVIEWER)" --review-date "$(REVIEW_DATE)" --source-proof-status "$(SOURCE_PROOF_STATUS)" --import-row-ready "$(IMPORT_ROW_READY)" $(if $(EXISTING_PAIR_SHA256),--existing-pair-sha256 "$(EXISTING_PAIR_SHA256)",)

reviewed-batch-proof:
	@python3 -m src.reviewed_batch_proof --ledger $(or $(LEDGER),data/reviewed_batch_proofs.csv)

proof-readiness-reconciliation:
	@python3 -m src.proof_readiness_reconciliation --root . --top-n $(or $(TOP_N),20) $(if $(TICKERS),--tickers "$(TICKERS)",) $(if $(filter 1,$(JSON)),--json,)

reviewed-batch-compare:
ifndef PROFILE
	$(error PROFILE is required: default, demo, or local)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_comparison --root . --profile "$(PROFILE)" --top-n $(or $(TOP_N),25) --batch-id "$(or $(BATCH_ID),<batch_id>)" --lane "$(or $(LANE),prices)" --review-date "$(or $(REVIEW_DATE),<yyyy-mm-dd>)"

reviewed-batch-preflight:
	@python3 -m src.reviewed_batch_preflight --root . --profile $(or $(PROFILE),default) --lane $(or $(LANE),prices) --top-n $(or $(TOP_N),100) --max-candidates $(or $(MAX_CANDIDATES),3500) --provider $(or $(PROVIDER),auto) $(if $(BATCH_ID),--batch-id "$(BATCH_ID)",) $(if $(REVIEW_DATE),--review-date "$(REVIEW_DATE)",)

auto-refresh-plan:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule all

auto-refresh-daily:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule daily

auto-refresh-weekly:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule weekly

auto-refresh-optional:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule optional

auto-refresh-runbook:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule $(or $(SCHEDULE),daily) --runbook

auto-refresh-status:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule $(or $(SCHEDULE),daily) --status

refresh-operations-status:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule $(or $(SCHEDULE),daily) --status

refresh-operations-runbook:
	@python3 -m src.auto_refresh_orchestrator --root . --schedule $(or $(SCHEDULE),daily) --runbook

scheduler-activation-checklist:
	@echo "Scheduler Activation Checklist"
	@echo "Read-only: this target prints scheduling gates only; it does not refresh, import, apply, stage, commit, push, deploy, or expose secrets."
	@echo "Use: docs/SCHEDULER_ACTIVATION_CHECKLIST.md"
	@echo "Default posture: status-only monitoring until provider smoke, source proof, validation, preview, zero rejected rows, provenance, and proof recording pass."
	@echo "Safe status commands:"
	@echo "   make project-status-check"
	@echo "   make provider-setup-checklist"
	@echo "   make auto-refresh-status SCHEDULE=daily"
	@echo "   make auto-refresh-runbook SCHEDULE=daily"
	@echo "   make diff-hygiene-summary"
	@echo "Stop before scheduling mutating refresh/apply paths when provider keys, hosted URL, trusted peer rows, optional context rows, validation, preview, provenance, or proof recording are missing."
	@echo "Never schedule unattended imports-apply, commits, pushes, hosted deployment changes, broker access, or recommendation workflows."

auto-apply-gate:
	@python3 -m src.auto_refresh_orchestrator --root . --gate-lane "$(or $(LANE),fundamentals_dcf)" --changed-rows $(or $(CHANGED_ROWS),0) --max-batch-size $(or $(MAX_BATCH_SIZE),25) --validation-status "$(or $(VALIDATION_STATUS),not_run)" --preview-status "$(or $(PREVIEW_STATUS),not_run)" --rejected-rows $(or $(REJECTED_ROWS),0) --source-provenance "$(or $(SOURCE_PROVENANCE),missing)" --fabricated-values "$(or $(FABRICATED_VALUES),none)" --scope-change "$(or $(SCOPE_CHANGE),expected)" --provider-status "$(or $(PROVIDER_STATUS),available)" $(if $(ALLOW_BLOCKED_GATE),--blocked-exit-zero,)

reviewed-batch-proof-record:
ifndef BATCH_ID
	$(error BATCH_ID is required)
endif
ifndef LANE
	$(error LANE is required, for example: make reviewed-batch-proof-record BATCH_ID=RB-YYYYMMDD-001 LANE=peers REVIEW_DATE=YYYY-MM-DD FINAL_OUTCOME=skipped)
endif
ifndef REVIEW_DATE
	$(error REVIEW_DATE is required)
endif
ifndef FINAL_OUTCOME
	$(error FINAL_OUTCOME is required: supported, auto_supported, human_reviewed_supported, candidate_context_only, still_blocked, skipped, or excluded)
endif
	@python3 -m src.reviewed_batch_proof --ledger $(or $(LEDGER),data/reviewed_batch_proofs.csv) $(if $(DRY_RUN),--dry-run,--record) --batch-id "$(BATCH_ID)" --review-date "$(REVIEW_DATE)" --reviewer "$(or $(REVIEWER),local reviewer)" --lane "$(LANE)" --scope "$(or $(SCOPE),reviewed batch scope)" --tickers "$(or $(TICKERS),-)" --command-run "$(or $(COMMAND_RUN),-)" --validation-result "$(or $(VALIDATION_RESULT),not_run)" --preview-result "$(or $(PREVIEW_RESULT),not_run)" --apply-result "$(or $(APPLY_RESULT),not_run)" --pre-run-readiness-snapshot "$(or $(PRE_RUN_READINESS_SNAPSHOT),not recorded)" --post-run-readiness-snapshot "$(or $(POST_RUN_READINESS_SNAPSHOT),not recorded)" --changed-readiness-counts "$(or $(CHANGED_READINESS_COUNTS),none)" --changed-tickers "$(or $(CHANGED_TICKERS),none)" --source-files "$(or $(SOURCE_FILES),-)" --generated-artifacts-reviewed "$(or $(GENERATED_ARTIFACTS_REVIEWED),excluded unless intentionally reviewed)" --final-outcome "$(FINAL_OUTCOME)" --notes "$(or $(NOTES),-)"

reviewed-data-proof-record:
ifndef LANE
	$(error LANE is required, for example: make reviewed-data-proof-record LANE=peer_valuation_inputs PROOF_ID=RDP-YYYY-MM-DD-001 PROOF_DATE=YYYY-MM-DD FINAL_OUTCOME=still_blocked)
endif
ifndef PROOF_ID
	$(error PROOF_ID is required)
endif
ifndef PROOF_DATE
	$(error PROOF_DATE is required)
endif
ifndef FINAL_OUTCOME
	$(error FINAL_OUTCOME is required: supported, candidate_context_only, still_blocked, skipped, or excluded)
endif
	@python3 -m src.reviewed_data_proof --ledger $(or $(LEDGER),data/reviewed_data_proofs.csv) --record --proof-id "$(PROOF_ID)" --proof-date "$(PROOF_DATE)" --lane "$(LANE)" --lane-label "$(or $(LANE_LABEL),$(LANE))" --scope "$(or $(SCOPE),reviewed lane proof)" --tickers-or-dependencies "$(or $(TICKERS_OR_DEPENDENCIES),-)" --source-proof-status "$(or $(SOURCE_PROOF_STATUS),reviewed)" --reviewer-outcome "$(or $(REVIEWER_OUTCOME),reviewed)" --validate-result "$(or $(VALIDATE_RESULT),not recorded)" --preview-result "$(or $(PREVIEW_RESULT),not recorded)" --apply-result "$(or $(APPLY_RESULT),not recorded)" --rejected-row-status "$(or $(REJECTED_ROW_STATUS),not recorded)" --readiness-before "$(or $(READINESS_BEFORE),not recorded)" --readiness-after "$(or $(READINESS_AFTER),not recorded)" --final-outcome "$(FINAL_OUTCOME)" --changed-inputs "$(or $(CHANGED_INPUTS),-)" --what-changed "$(or $(WHAT_CHANGED),-)" --still-blocked "$(or $(STILL_BLOCKED),-)" --review-command "$(or $(REVIEW_COMMAND),-)" --proof-command "$(or $(PROOF_COMMAND),-)" --artifact-paths "$(or $(ARTIFACT_PATHS),-)" --generated-churn-policy "$(or $(GENERATED_CHURN_POLICY),keep broad generated CSV/JSON churn out of commits unless intentionally reviewed evidence)"

diff-hygiene:
	@python3 scripts/diff_hygiene.py

diff-hygiene-summary:
	@python3 scripts/diff_hygiene.py --summary

.PHONY: pr-range-hygiene-check
pr-range-hygiene-check:
	@python3 scripts/diff_hygiene.py --range-base "$(BASE_SHA)" --range-head "$(HEAD_SHA)"

diff-hygiene-files:
	@python3 scripts/diff_hygiene.py --write-files

data-release-decision:
	@python3 scripts/diff_hygiene.py --data-release-decision

public-release-package:
	@python3 scripts/diff_hygiene.py --public-release-package

public-release-handoff:
	@python3 scripts/diff_hygiene.py --public-release-handoff

universe-scope:
	@python3 -m src.universe_scope_workflow --root . --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) $(if $(SECTOR),--sector "$(SECTOR)",) $(if $(THEME),--theme "$(THEME)",)

staged-hygiene-check:
	@python3 scripts/diff_hygiene.py --staged-check

point-in-time-universe-status point-in-time-universe-preview: export POINT_IN_TIME_UNIVERSE_MANIFEST := $(value MANIFEST)
point-in-time-universe-status point-in-time-universe-preview: export POINT_IN_TIME_UNIVERSE_REGISTRY := $(if $(strip $(value REGISTRY)),$(value REGISTRY),config/source_rights.yml)
point-in-time-universe-status point-in-time-universe-preview: export POINT_IN_TIME_UNIVERSE_TOP_N := $(if $(strip $(value TOP_N)),$(value TOP_N),20)

point-in-time-universe-status:
	@case "$${POINT_IN_TIME_UNIVERSE_MANIFEST}" in *[![:space:]]*) ;; *) echo "MANIFEST is required" >&2; exit 2;; esac
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.point_in_time_universe status \
		--manifest "$${POINT_IN_TIME_UNIVERSE_MANIFEST}" \
		--registry "$${POINT_IN_TIME_UNIVERSE_REGISTRY}" \
		--top-n "$${POINT_IN_TIME_UNIVERSE_TOP_N}"

point-in-time-universe-preview:
	@case "$${POINT_IN_TIME_UNIVERSE_MANIFEST}" in *[![:space:]]*) ;; *) echo "MANIFEST is required" >&2; exit 2;; esac
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.point_in_time_universe preview \
		--manifest "$${POINT_IN_TIME_UNIVERSE_MANIFEST}" \
		--registry "$${POINT_IN_TIME_UNIVERSE_REGISTRY}" \
		--top-n "$${POINT_IN_TIME_UNIVERSE_TOP_N}"

release-baseline-audit:
	@test -n "$(INVENTORY)" -a -n "$(DISPOSITION)" -a -n "$(REVIEWED_HISTORY)" || (echo "INVENTORY, DISPOSITION, and REVIEWED_HISTORY=<ignored TSV paths> are required" >&2; exit 2)
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.release_baseline_audit --repo-root . --inventory "$(INVENTORY)" --disposition "$(DISPOSITION)" --reviewed-history "$(REVIEWED_HISTORY)" --base-ref "$(or $(BASE_REF),main)"

us-listing-receipt-audit:
	@test -n "$(SNAPSHOT_DIR)" || (echo "SNAPSHOT_DIR=<saved local directory> is required" >&2; exit 2)
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.us_listing_receipt_audit --snapshot-dir "$(SNAPSHOT_DIR)"

issuer-security-bridge:
	@test -n "$(DIRECTORY_SNAPSHOT)" -a -n "$(SEC_CAPTURE)" || (echo "DIRECTORY_SNAPSHOT and SEC_CAPTURE=<saved local directories> are required" >&2; exit 2)
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.issuer_security_bridge --directory-snapshot "$(DIRECTORY_SNAPSHOT)" --sec-capture "$(SEC_CAPTURE)" --top-n "$(or $(TOP_N),10)"

public-wording-check:
	@python3 scripts/public_wording_check.py

public-check:
	@echo "Public share check: GitHub sync boundary"
	@git status --short --branch --untracked-files=no | sed -n '1p'
	@echo "Public share check: diff hygiene"
	@$(MAKE) --silent diff-hygiene-summary
	@echo "Public share check: staged hygiene"
	@$(MAKE) --silent staged-hygiene-check
	@echo "Public share check: research-only wording"
	@$(MAKE) --silent public-wording-check
	@echo "Public share check: whitespace"
	@git diff --check
	@echo "Public share check: tests"
	@$(MAKE) --silent test
	@echo "Public share check: demo dashboard smoke"
	@$(MAKE) --silent demo-dashboard-smoke
	@echo "Public share check: demo dashboard render smoke"
	@$(MAKE) --silent demo-dashboard-render-smoke
	@echo "Public share check: browser QA evidence"
	@$(MAKE) --silent browser-qa-evidence
	@echo "Public share check: LinkedIn visual checklist"
	@$(MAKE) --silent linkedin-share-check
	@echo "Public share check: license boundary"
	@$(MAKE) --silent license-status
	@echo "Public share check: visitor demo"
	@$(MAKE) --silent demo

test:
	$(NO_WRITE_GUARD) python3 -m pytest tests -q

COMMERCIAL_SOURCE_RIGHTS_REPO_ROOT := $(strip $(shell dirname "$(MAKEFILE_LIST)"))

commercial-source-rights: export COMMERCIAL_SOURCE_RIGHTS_CONFIG := $(value CONFIG)
commercial-source-rights: export COMMERCIAL_SOURCE_RIGHTS_SOURCE := $(value SOURCE)
commercial-source-rights: export COMMERCIAL_SOURCE_RIGHTS_REPO_ROOT := $(COMMERCIAL_SOURCE_RIGHTS_REPO_ROOT)
commercial-source-rights:
	@set --; \
	case "$${COMMERCIAL_SOURCE_RIGHTS_CONFIG}" in \
		*[![:space:]]*) set -- "$$@" "--config=$${COMMERCIAL_SOURCE_RIGHTS_CONFIG}" ;; \
	esac; \
	case "$${COMMERCIAL_SOURCE_RIGHTS_SOURCE}" in \
		*[![:space:]]*) set -- "$$@" "--source=$${COMMERCIAL_SOURCE_RIGHTS_SOURCE}" ;; \
	esac; \
	PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$${COMMERCIAL_SOURCE_RIGHTS_REPO_ROOT}$${PYTHONPATH:+:$${PYTHONPATH}}" \
	python3 -m src.commercial_source_rights "$$@"

status:
	$(NO_WRITE_GUARD) python3 -m src.project_status --check --top-n $(or $(TOP_N),5)

status-check:
	python3 -m src.project_status --check --top-n $(or $(TOP_N),5) $(if $(TICKERS),--tickers $(TICKERS),)

pipeline:
	$(NO_WRITE_GUARD) python3 -m src.report_generator

stock-report:
ifndef TICKER
	$(error TICKER is required, for example: make stock-report TICKER=NVDA)
endif
	python3 -m src.stock_report --ticker $(TICKER) --provider $(if $(PROVIDER),$(PROVIDER),local) $(if $(OUTPUT),--output $(OUTPUT),) $(if $(MD_OUTPUT),--markdown-output $(MD_OUTPUT),)

stock-report-md:
ifndef TICKER
	$(error TICKER is required, for example: make stock-report-md TICKER=NVDA)
endif
	@python3 -m src.stock_report --ticker $(TICKER) --provider $(if $(PROVIDER),$(PROVIDER),local) --quiet $(if $(MD_OUTPUT),--markdown-output $(MD_OUTPUT),)

benchmark-risk-review:
ifndef TICKER
	$(error TICKER is required, for example: make benchmark-risk-review TICKER=NVDA BENCHMARK=SPY)
endif
	@python3 -m src.review_metrics --ticker $(TICKER) --benchmark $(or $(BENCHMARK),SPY) $(if $(RISK_FREE_RATE),--risk-free-rate $(RISK_FREE_RATE),)

metric-readiness:
	@python3 -m src.review_metrics --summary --benchmark $(or $(BENCHMARK),SPY) --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) $(if $(TICKER),--ticker $(TICKER),) $(if $(RISK_FREE_RATE),--risk-free-rate $(RISK_FREE_RATE),)

metric-readiness-board:
	@python3 -m src.review_metrics --board --benchmarks "$(if $(BENCHMARKS),$(BENCHMARKS),$(DEFAULT_METRIC_BENCHMARKS))" --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers "$(TICKERS)",) $(if $(TICKER),--ticker $(TICKER),) $(if $(RISK_FREE_RATE),--risk-free-rate $(RISK_FREE_RATE),) $(if $(OUTPUT),--output "$(OUTPUT)",)

local-tickers:
	python3 -m src.stock_report --list-local-tickers

monthly:
	python3 -m src.monthly_picks --generate --top-n 5

track-record:
	python3 -m src.track_record --monthly-picks

validate-data:
	python3 -m src.stock_report --validate-local-data

data-sources-check:
	python3 -m src.data_sources --check --top-n $(or $(TOP_N),20) $(if $(TICKERS),--tickers $(TICKERS),)

data-sources:
	python3 -m src.data_sources --write-output

research-health:
	python3 -m src.research_health --write-output

research-health-check:
	python3 -m src.research_health --check --top-n $(or $(TOP_N),20) $(if $(TICKERS),--tickers $(TICKERS),)

risk-context:
	@python3 -m src.risk_context_workflow --root .

action-queue:
	python3 -m src.action_queue --write-output

action-queue-check:
	python3 -m src.action_queue --check --top-n $(or $(TOP_N),20) $(if $(TICKERS),--tickers $(TICKERS),)

project-status:
	python3 -m src.project_status --write-output

project-status-check:
	python3 -m src.project_status --check --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers $(TICKERS),)

license-status:
	@python3 -m src.license_status --root .

verify:
	$(NO_WRITE_GUARD) $(MAKE) test pipeline validate-data onboarding

validate-all:
	$(NO_WRITE_GUARD) scripts/validate_all.sh

coverage:
	python3 -m src.data_onboarding --coverage $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

data-wizard:
	python3 -m src.data_onboarding --wizard $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

unlock-ladder:
	python3 -m src.data_onboarding --unlock-ladder $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

unlock-summary:
	python3 -m src.data_onboarding --unlock-summary $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

command-bundles:
	python3 -m src.data_onboarding --command-bundles $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

command-bundle-details:
	python3 -m src.data_onboarding --command-bundle-details $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

command-bundle-runbook:
	python3 -m src.data_onboarding --command-bundle-runbook $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

bundle-prices:
	python3 -m src.data_onboarding --command-bundles --lane prices --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

bundle-fundamentals:
	python3 -m src.data_onboarding --command-bundles --lane fundamentals --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

bundle-peers:
	python3 -m src.data_onboarding --command-bundles --lane peers --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

bundle-prices-broader:
	python3 -m src.data_onboarding --command-bundles --lane prices --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

bundle-fundamentals-broader:
	python3 -m src.data_onboarding --command-bundles --lane fundamentals --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

bundle-peers-broader:
	python3 -m src.data_onboarding --command-bundles --lane peers --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

detail-prices:
	python3 -m src.data_onboarding --command-bundle-details --lane prices --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

detail-fundamentals:
	python3 -m src.data_onboarding --command-bundle-details --lane fundamentals --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

detail-peers:
	python3 -m src.data_onboarding --command-bundle-details --lane peers --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

detail-prices-broader:
	python3 -m src.data_onboarding --command-bundle-details --lane prices --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

detail-fundamentals-broader:
	python3 -m src.data_onboarding --command-bundle-details --lane fundamentals --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

detail-peers-broader:
	python3 -m src.data_onboarding --command-bundle-details --lane peers --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

runbook-prices:
	python3 -m src.data_onboarding --command-bundle-runbook --lane prices --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

runbook-fundamentals:
	python3 -m src.data_onboarding --command-bundle-runbook --lane fundamentals --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

runbook-peers:
	python3 -m src.data_onboarding --command-bundle-runbook --lane peers --holdings-only $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

runbook-prices-broader:
	python3 -m src.data_onboarding --command-bundle-runbook --lane prices --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

runbook-fundamentals-broader:
	python3 -m src.data_onboarding --command-bundle-runbook --lane fundamentals --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

runbook-peers-broader:
	python3 -m src.data_onboarding --command-bundle-runbook --lane peers --scope broader_queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

focus-price:
ifndef TICKER
	$(error TICKER is required, for example: make focus-price TICKER=AMD)
endif
	python3 -m src.price_history_proof_queue --top-n 1 --tickers $(TICKER)

focus-fundamentals:
ifndef TICKER
	$(error TICKER is required, for example: make focus-fundamentals TICKER=NVDA)
endif
	python3 -m src.dcf_input_proof_queue --top-n 1 --tickers $(TICKER)

focus-peers:
ifndef TICKER
	$(error TICKER is required, for example: make focus-peers TICKER=NVDA)
endif
	python3 -m src.data_onboarding --peer-mapping-queue --top-n 1 --tickers $(TICKER)

onboarding:
	$(NO_WRITE_GUARD) python3 -m src.manual_price_import --coverage-only --read-only --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.dcf_readiness --read-only --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.optional_context_readiness --read-only --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.readiness_preview --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.data_sources --check --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.data_onboarding --coverage --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.research_health --check --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.action_queue --check --top-n $(or $(TOP_N),20)
	$(NO_WRITE_GUARD) python3 -m src.project_status --check --top-n $(or $(TOP_N),20)

templates:
	python3 -m src.data_onboarding --write-templates

import-staging:
	python3 -m src.stock_report --write-import-staging

price-status:
	python3 -m src.data_update --price-status $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

import-prices:
	python3 -m src.manual_price_import

price-coverage:
	python3 -m src.manual_price_import --coverage-only --top-n $(or $(TOP_N),25)

price-worklist:
	python3 -m src.data_onboarding --price-worklist $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

fundamentals-peer-worklist:
	python3 -m src.data_onboarding --fundamentals-peer-worklist $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

optional-context-worklist:
	python3 -m src.data_onboarding --optional-context-worklist $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

sec-stage-queue:
	python3 -m src.data_onboarding --sec-stage-queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

dcf-input-proof-queue:
	python3 -m src.dcf_input_proof_queue --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(OUTPUT),--output "$(OUTPUT)",)

dcf-input-proof-handoff:
	python3 -m src.dcf_input_proof_queue --handoff --top-n $(or $(TOP_N),10) $(if $(FAMILY),--family "$(FAMILY)",) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(OUTPUT),--output "$(OUTPUT)",)

dcf-input-source-review:
	python3 -m src.dcf_input_proof_queue --source-intake --top-n $(or $(TOP_N),10) $(if $(FAMILY),--family "$(FAMILY)",) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(OUTPUT),--output "$(OUTPUT)",)

dcf-input-source-command-plan:
	python3 -m src.dcf_input_proof_queue --source-command-plan --top-n $(or $(TOP_N),10) $(if $(FAMILY),--family "$(FAMILY)",) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(OUTPUT),--output "$(OUTPUT)",)

dcf-input-source-guard:
	python3 -m src.dcf_input_proof_queue --source-guard $(if $(TICKER),--ticker "$(TICKER)",) $(if $(FAMILY),--family "$(FAMILY)",) $(if $(MISSING_DCF_FIELDS),--missing-dcf-fields "$(MISSING_DCF_FIELDS)",) $(if $(PERIOD),--period "$(PERIOD)",) $(if $(REVENUE),--revenue "$(REVENUE)",) $(if $(FREE_CASH_FLOW),--free-cash-flow "$(FREE_CASH_FLOW)",) $(if $(FCF_MARGIN),--fcf-margin "$(FCF_MARGIN)",) $(if $(SHARES_OUTSTANDING),--shares-outstanding "$(SHARES_OUTSTANDING)",) $(if $(SOURCE_TYPE),--source-type "$(SOURCE_TYPE)",) $(if $(SOURCE_FILE_OR_URL),--source-file-or-url "$(SOURCE_FILE_OR_URL)",) $(if $(SOURCE_AS_OF_DATE),--source-as-of-date "$(SOURCE_AS_OF_DATE)",) $(if $(REVIEWER),--reviewer "$(REVIEWER)",) $(if $(REVIEW_DATE),--review-date "$(REVIEW_DATE)",) $(if $(SOURCE_PROOF_STATUS),--source-proof-status "$(SOURCE_PROOF_STATUS)",) $(if $(VALIDATION_RESULT),--validation-result "$(VALIDATION_RESULT)",) $(if $(PREVIEW_RESULT),--preview-result "$(PREVIEW_RESULT)",) $(if $(APPLY_DECISION),--apply-decision "$(APPLY_DECISION)",) $(if $(OUTPUT),--output "$(OUTPUT)",)

share-count-proof-queue:
	python3 -m src.share_count_proof_queue --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(OUTPUT),--output "$(OUTPUT)",)

price-history-proof-queue:
	python3 -m src.price_history_proof_queue --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers $(TICKERS),) $(if $(filter 1,$(INCLUDE_REVIEWED)),--include-reviewed,)

price-history-batch-closeout:
	python3 -m src.price_history_batch_closeout --top-n $(or $(TOP_N),10) $(if $(TICKERS),--tickers $(TICKERS),)

peer-mapping-queue:
	python3 -m src.data_onboarding --peer-mapping-queue $(if $(TOP_N),--top-n $(TOP_N),) $(if $(TICKERS),--tickers $(TICKERS),)

# The same ticker selection must reach staging, preview and apply.
PRICE_SELECTION = $(or $(call import_selection,TICKERS),$(call import_selection,TICKER))
ifeq ($(filter undefined,$(origin TICKER) $(origin TICKERS)),)
ifneq ($(strip $(TICKERS)),$(strip $(TICKER)))
PRICE_SELECTION = $(error TICKER and TICKERS must agree)
endif
endif
PRICE_IMPORT_SCOPE = $(if $(PRICE_SELECTION),--tickers "$(PRICE_SELECTION)")

price-validate:
	STOCK_RESEARCH_DATA_PROFILE=local python3 -m src.data_update --validate-price-imports $(PRICE_IMPORT_SCOPE) $(if $(AS_OF),--review-cutoff "$(AS_OF)",)

price-preview:
	STOCK_RESEARCH_DATA_PROFILE=local python3 -m src.data_update --preview-price-import-merge $(PRICE_IMPORT_SCOPE) $(if $(AS_OF),--review-cutoff "$(AS_OF)",)

price-apply:
	$(if $(PRICE_SELECTION),,$(error Review a ticker selection using make price-preview TICKERS=... before apply))
	$(if $(strip $(PREVIEW_SHA256)),,$(error PREVIEW_SHA256 from the matching price-preview is required))
	STOCK_RESEARCH_DATA_PROFILE=local python3 -m src.data_update --apply-price-import-merge $(PRICE_IMPORT_SCOPE) --expected-preview-sha256 "$(PREVIEW_SHA256)" $(if $(AS_OF),--review-cutoff "$(AS_OF)",)

price-refresh:
ifdef TICKERS
	STOCK_RESEARCH_DATA_PROFILE=local python3 -m src.data_update --tickers $(TICKERS) $(if $(PROVIDER),--provider $(PROVIDER),) $(if $(REFRESH),--refresh,)
else
	STOCK_RESEARCH_DATA_PROFILE=local python3 -m src.data_update --universe-file data/local/universe.csv --missing-only --max-tickers $(or $(TOP_N),25) $(if $(PROVIDER),--provider $(PROVIDER),) $(if $(REFRESH),--refresh,)
endif

price-refresh-loop:
	MAX_CANDIDATES="$(MAX_CANDIDATES)" BATCHES=$(or $(BATCHES),5) TOP_N=$(or $(TOP_N),100) PROVIDER=$(or $(PROVIDER),auto) SLEEP_SECONDS=$(or $(SLEEP_SECONDS),30) DRY_RUN=$(or $(DRY_RUN),0) CONTINUE_ON_PROVIDER_FAILURE=$(or $(CONTINUE_ON_PROVIDER_FAILURE),1) sh scripts/price_refresh_loop.sh

price-normalize:
ifndef INPUT
	$(error INPUT is required, for example: make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=yahoo_manual)
endif
ifdef RETRIEVED_AT
ifndef AS_OF
	$(error AS_OF is required when RETRIEVED_AT is supplied)
endif
endif
	STOCK_RESEARCH_DATA_PROFILE=local python3 -m src.price_import_normalizer --input "$(INPUT)" $(if $(PRICE_SELECTION),--ticker "$(PRICE_SELECTION)",) --source "$(or $(SOURCE),generic_manual)" $(if $(SOURCE_REF),--source-ref "$(SOURCE_REF)",) $(if $(RETRIEVED_AT),--retrieved-at "$(RETRIEVED_AT)",) $(if $(AS_OF),--review-cutoff "$(AS_OF)",)

daily:
	$(NO_WRITE_GUARD) $(MAKE) pipeline validate-data onboarding status-check TOP_N=$(or $(TOP_N),5)

dashboard:
	PYTHONPATH="$(CURDIR):$${PYTHONPATH:-}" streamlit run src/dashboard.py --client.toolbarMode viewer --server.headless true

demo-dashboard:
	STOCK_RESEARCH_DATA_PROFILE=demo PYTHONPATH="$(CURDIR):$${PYTHONPATH:-}" streamlit run src/dashboard.py --client.toolbarMode viewer --server.headless true

dashboard-smoke:
	$(NO_WRITE_GUARD) scripts/smoke_dashboard.sh

demo-dashboard-smoke:
	STOCK_RESEARCH_DATA_PROFILE=demo scripts/smoke_dashboard.sh

dashboard-render-smoke:
	@python3 -m src.dashboard_render_smoke

research-dashboard-render-smoke:
	@python3 -m src.dashboard_render_smoke --routes research

.PHONY: sec-quarterly-cash-preview
sec-quarterly-cash-preview:
ifndef AS_OF
	$(error AS_OF is required, for example: make sec-quarterly-cash-preview AS_OF=2026-07-20T23:59:59-04:00)
endif
	@python3 -m src.sec_quarterly_cash_generation_preview \
		--ticker "$(or $(TICKER),NVDA)" \
		--cik "$(or $(CIK),0001045810)" \
		--fiscal-period "$(or $(FISCAL_PERIOD),2027-Q1)" \
		--period-start "$(or $(PERIOD_START),2026-01-26)" \
		--period-end "$(or $(PERIOD_END),2026-04-26)" \
		--accession "$(or $(ACCESSION),0001045810-26-000052)" \
		--primary-document "$(or $(PRIMARY_DOCUMENT),nvda-20260426.htm)" \
		--as-of "$(AS_OF)"

.PHONY: sec-cash-evidence-packet
sec-cash-evidence-packet:
ifndef AS_OF
	$(error AS_OF is required, for example: make sec-cash-evidence-packet AS_OF=2026-10-28T00:00:00Z)
endif
	@python3 -m src.sec_cash_generation_evidence_packet \
		--as-of "$(AS_OF)" \
		--saved-cohort "$(or $(SAVED_COHORT),outputs/local/cohort_field_evidence_2026-10-27.json)" \
		$(if $(SOURCE_DIR),--source-dir "$(SOURCE_DIR)",) $(if $(CAPTURE_DIR),--capture-dir "$(CAPTURE_DIR)",)

.PHONY: sec-fundamentals-preview
sec-fundamentals-preview:
ifndef TICKERS
	$(error TICKERS is required, for example: make sec-fundamentals-preview TICKERS=AAPL,NVDA,AMD)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.sec_fundamentals_preview --tickers "$(TICKERS)"

.PHONY: sec-fundamentals-patch-preview
sec-fundamentals-patch-preview:
ifndef SEC_PREVIEW
	$(error SEC_PREVIEW is required, for example: make sec-fundamentals-patch-preview SEC_PREVIEW=/tmp/reviewed-sec-preview.json)
endif
ifndef EXPECTED_SEC_PREVIEW_SHA256
	$(error EXPECTED_SEC_PREVIEW_SHA256 is required)
endif
ifndef EXPECTED_CANONICAL_SHA256
	$(error EXPECTED_CANONICAL_SHA256 is required)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.sec_fundamentals_patch_preview --sec-preview-path "$(SEC_PREVIEW)" --canonical-path "$(or $(CANONICAL_PATH),data/fundamentals.csv)" --expected-sec-preview-sha256 "$(EXPECTED_SEC_PREVIEW_SHA256)" --expected-canonical-sha256 "$(EXPECTED_CANONICAL_SHA256)" --repository-head "$(shell git rev-parse HEAD)"

.PHONY: sec-fundamentals-patch-apply
sec-fundamentals-patch-apply:
ifndef PATCH_PREVIEW
	$(error PATCH_PREVIEW is required, for example: make sec-fundamentals-patch-apply PATCH_PREVIEW=/tmp/reviewed-patch.json)
endif
ifndef EXPECTED_PATCH_PREVIEW_SHA256
	$(error EXPECTED_PATCH_PREVIEW_SHA256 is required)
endif
ifndef EXPECTED_CANONICAL_SHA256
	$(error EXPECTED_CANONICAL_SHA256 is required)
endif
ifneq ($(CONFIRM_EXACT_FOUR_CELL_APPLY),1)
	$(error CONFIRM_EXACT_FOUR_CELL_APPLY=1 is required)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.sec_fundamentals_patch_apply --patch-preview-path "$(PATCH_PREVIEW)" --canonical-path "$(or $(CANONICAL_PATH),data/fundamentals.csv)" --expected-patch-preview-sha256 "$(EXPECTED_PATCH_PREVIEW_SHA256)" --expected-canonical-sha256 "$(EXPECTED_CANONICAL_SHA256)" --repository-head "$(shell git rev-parse HEAD)" --authorize-exact-four-cell-apply

demo-dashboard-render-smoke:
	@STOCK_RESEARCH_DATA_PROFILE=demo python3 -m src.dashboard_render_smoke

session-source-preflight:
	@python3 -m src.session_source_preflight --root . --write-output $(if $(SEC_USER_AGENT),--sec-user-agent "$(SEC_USER_AGENT)",)

source-activation-guide:
	@python3 -m src.source_activation_guide

provider-setup-checklist:
	@python3 -m src.source_activation_guide --checklist

hosted-demo-readiness:
	@python3 -m src.hosted_demo_readiness --root .

private-beta-readiness:
	@python3 -m src.private_beta_readiness

.PHONY: research-journey-check
research-journey-check:
	$(NO_WRITE_GUARD) python3 -B -m src.research_journey_gate

.PHONY: private-pilot-rehearsal
private-pilot-rehearsal:
	$(NO_WRITE_GUARD) python3 -m pytest -q -p no:cacheprovider tests/test_private_pilot_rehearsal.py tests/test_private_pilot_rehearsal_browser.py tests/test_private_pilot_recovery_browser.py tests/test_online_research_context_store.py tests/test_company_research_notes.py tests/test_hosted_access_control.py tests/test_private_beta_readiness.py tests/test_online_peer_sources.py

.PHONY: workspace-authorization-check
workspace-authorization-check:
	$(NO_WRITE_GUARD) python3 -m pytest -q -p no:cacheprovider \
		tests/test_workspace_authorization.py tests/test_workspace_authorized_storage.py \
		tests/test_sec_workspace_authorized_storage.py tests/test_workspace_record_ledger_guards.py \
		tests/test_workspace_authorization_browser.py tests/test_hosted_access_control.py \
		tests/test_workspace_audit.py tests/test_workspace_audit_browser.py \
		tests/test_sec_research_review.py tests/test_sec_research_review_ui.py tests/test_sec_review_disposition.py \
		tests/test_online_research_context_store.py tests/test_company_research_notes.py \
		tests/test_research_record_authoring.py tests/test_research_thesis_journal.py \
		tests/test_catalyst_evidence_timeline.py tests/test_research_outcome_review.py \
		tests/test_research_workspace.py tests/test_dashboard_navigation.py \
		tests/test_self_service_workbench_ui.py tests/test_private_beta_readiness.py

commercial-beta-check:
	@echo "Commercial Research Beta Check"
	@echo "Read-only: checks source rights, refresh-operation safety, and private-beta readiness without fetching or applying data."
	@$(MAKE) --silent commercial-source-rights
	@$(MAKE) --silent refresh-operations-status
	@$(MAKE) --silent private-beta-readiness

commercial-beta-release-check:
	@echo "Commercial Research Beta Release Check"
	@echo "Read-only: verifies the local release candidate without fetching, importing, applying, staging, committing, pushing, or changing external services."
	@$(MAKE) --silent commercial-beta-check
	@python3 -m pytest tests/test_dashboard_render_smoke.py tests/test_public_performance_gate.py tests/test_launchers.py -q
	@$(MAKE) --silent research-dashboard-render-smoke
	@$(MAKE) --silent commercial-beta-performance-contract
	@$(MAKE) --silent browser-qa-evidence
	@$(MAKE) --silent public-check
	@$(MAKE) --silent pilot-readiness-check TOP_N=10
	@$(MAKE) --silent diff-hygiene-summary
	@git diff --check
	@echo "Safe claims: reproducible local research workflow; readiness-first analysis; source-rights gates; research-only controlled beta candidate."
	@echo "Unsafe claims: hosted or authenticated availability; complete coverage; calibrated predictive accuracy; investment recommendations; licensed operation without verified rights."

provider-smoke:
ifndef TICKER
	$(error TICKER is required, for example: make provider-smoke PROVIDER=fmp TICKER=NVDA)
endif
	@case "$(or $(PROVIDER),fmp)" in \
		fmp) $(MAKE) fmp-stage TICKERS=$(TICKER) ;; \
		alpha_vantage|alpha-vantage) $(MAKE) alpha-vantage-stage TICKERS=$(TICKER) ;; \
		finnhub) $(MAKE) finnhub-stage TICKERS=$(TICKER) ;; \
		*) echo "Unsupported PROVIDER=$(or $(PROVIDER),fmp). Use fmp, alpha_vantage, or finnhub."; exit 2 ;; \
	esac
	$(MAKE) imports-validate IMPORT_TICKERS=$(TICKER)
	$(MAKE) imports-preview IMPORT_TICKERS=$(TICKER)

fmp-smoke:
	$(MAKE) provider-smoke PROVIDER=fmp TICKER=$(TICKER)

alpha-vantage-smoke:
	$(MAKE) provider-smoke PROVIDER=alpha_vantage TICKER=$(TICKER)

finnhub-smoke:
	$(MAKE) provider-smoke PROVIDER=finnhub TICKER=$(TICKER)

fundamentals-source-ladder:
ifndef TICKERS
	$(error TICKERS is required, for example: make fundamentals-source-ladder TICKERS=NVDA)
endif
	python3 -m src.stock_report --fundamentals-source-ladder --tickers $(TICKERS) $(if $(SEC_USER_AGENT),--sec-user-agent "$(SEC_USER_AGENT)",)

fundamentals-source-ladder-queue:
	python3 -m src.stock_report --fundamentals-source-ladder --from-dcf-input-queue --top-n $(or $(TOP_N),10) $(if $(SEC_USER_AGENT),--sec-user-agent "$(SEC_USER_AGENT)",)

optional-context-source-ladder:
ifndef TICKERS
	$(error TICKERS is required, for example: make optional-context-source-ladder TICKERS=NVDA)
endif
	python3 -m src.stock_report --optional-context-source-ladder --tickers $(TICKERS)

optional-context-source-ladder-queue:
	python3 -m src.stock_report --optional-context-source-ladder --optional-context-dry-run --from-optional-context-queue --top-n $(or $(TOP_N),10)

fmp-stage:
ifndef TICKERS
	$(error TICKERS is required, for example: make fmp-stage TICKERS=NVDA)
endif
	python3 -m src.stock_report --alternative-fundamentals-stage --alt-provider fmp --tickers $(TICKERS)

alpha-vantage-stage:
ifndef TICKERS
	$(error TICKERS is required, for example: make alpha-vantage-stage TICKERS=NVDA)
endif
	python3 -m src.stock_report --alternative-fundamentals-stage --alt-provider alpha_vantage --tickers $(TICKERS)

finnhub-stage:
ifndef TICKERS
	$(error TICKERS is required, for example: make finnhub-stage TICKERS=NVDA)
endif
	python3 -m src.stock_report --alternative-fundamentals-stage --alt-provider finnhub --tickers $(TICKERS)

yfinance-stage:
ifndef TICKERS
	$(error TICKERS is required, for example: make yfinance-stage TICKERS=NVDA)
endif
	python3 -m src.stock_report --yfinance-stage-fundamentals --tickers $(TICKERS)

sec-filing-share-stage:
ifndef TICKERS
	$(error TICKERS is required, for example: make sec-filing-share-stage TICKERS=HOOD)
endif
	python3 -m src.stock_report --sec-filing-share-stage --tickers $(TICKERS) $(if $(SEC_USER_AGENT),--sec-user-agent "$(SEC_USER_AGENT)",) $(if $(REFRESH),--sec-refresh,) $(if $(JSON),--json,)

sec-stage:
ifdef TICKERS
	python3 -m src.stock_report --sec-stage-fundamentals --tickers $(TICKERS)
else
	python3 -m src.stock_report --sec-stage-fundamentals --from-local-tickers
endif

# SEC staging accepts TICKERS. Carry that selection into the import aliases.
import_selection = $(if $(filter-out undefined,$(origin $(1))),$(or $(strip $($(1))),$(error $(1) cannot be empty when explicitly supplied)))
SEC_SELECTED_TICKERS = $(or $(call import_selection,IMPORT_TICKERS),$(call import_selection,TICKERS))
sec-validate: SEC_IMPORT_ACTION = --validate-imports
sec-preview: SEC_IMPORT_ACTION = --preview-import-merge
sec-apply: SEC_IMPORT_ACTION = --apply-import-merge
sec-validate sec-preview sec-apply:
ifneq ($(origin IMPORT_FILES),undefined)
ifneq ($(strip $(IMPORT_FILES)),fundamentals.csv)
	$(error SEC imports only accept IMPORT_FILES=fundamentals.csv)
endif
endif
ifeq ($(filter undefined,$(origin IMPORT_TICKERS) $(origin TICKERS)),)
ifneq ($(strip $(IMPORT_TICKERS)),$(strip $(TICKERS)))
	$(error TICKERS and IMPORT_TICKERS must agree for SEC imports)
endif
endif
ifneq ($(ALLOW_BROAD_IMPORT_APPLY),1)
	$(if $(filter sec-apply,$@),$(if $(SEC_SELECTED_TICKERS),,$(error Specify IMPORT_TICKERS or review all fundamentals and set ALLOW_BROAD_IMPORT_APPLY=1)))
endif
	python3 -m src.stock_report $(SEC_IMPORT_ACTION) --import-files "fundamentals.csv" $(if $(SEC_SELECTED_TICKERS),--import-tickers "$(SEC_SELECTED_TICKERS)")

# Validation, preview and apply must see the same explicit selection.
IMPORT_SCOPE = $(if $(call import_selection,IMPORT_TICKERS),--import-tickers "$(strip $(IMPORT_TICKERS))") \
	$(if $(call import_selection,IMPORT_FILES),--import-files "$(strip $(IMPORT_FILES))")

imports-validate:
	python3 -m src.stock_report --validate-imports $(IMPORT_SCOPE)

imports-preview:
	python3 -m src.stock_report --preview-import-merge $(IMPORT_SCOPE)

imports-apply:
ifndef IMPORT_TICKERS
ifneq ($(ALLOW_BROAD_IMPORT_APPLY),1)
	$(error IMPORT_TICKERS is required for imports-apply; use ALLOW_BROAD_IMPORT_APPLY=1 only after full staged-scope review)
endif
endif
	python3 -m src.stock_report --apply-import-merge $(IMPORT_SCOPE)

dcf-readiness:
	python3 -m src.dcf_readiness

import-fundamentals:
	python3 -m src.manual_fundamentals_import

optional-context-readiness:
	python3 -m src.optional_context_readiness

optional-context-summary:
	python3 -m src.optional_context_readiness --read-only $(if $(TOP_N),--top-n $(TOP_N),)

import-earnings:
	python3 -m src.manual_optional_context_import earnings

import-analyst-estimates:
	python3 -m src.manual_optional_context_import analyst_estimates

readiness:
	@echo "Deprecated no-write guard: use make readiness-preview TOP_N=20 for inspection." >&2
	@echo "For an intentional ignored snapshot: CONFIRM_MATERIALIZE=1 make readiness-materialize PROFILE=<default|demo|local>" >&2
	@exit 2

readiness-preview:
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_preview --top-n $(or $(TOP_N),20)

readiness-evidence-remediation:
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_evidence_remediation --top-n $(or $(TOP_N),20) $(if $(JSON),--json,)

golden-evidence-cohort:
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.golden_evidence_cohort --top-n $(or $(TOP_N),5) $(if $(JSON),--json,)

golden-price-lineage-proof:
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.golden_price_lineage_proof $(if $(filter 1 true yes,$(LIVE)),--live,) $(if $(REVIEW_CUTOFF),--review-cutoff "$(REVIEW_CUTOFF)",) $(if $(JSON),--json,)

readiness-release-review:
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_release_review review --project-root . --top-n $(or $(TOP_N),20) $(if $(JSON),--json,)

readiness-release-record:
ifndef PREVIEW_RECEIPT
	$(error PREVIEW_RECEIPT is required)
endif
ifndef REVIEWER
	$(error REVIEWER is required)
endif
ifndef REVIEW_DATE
	$(error REVIEW_DATE is required)
endif
ifndef TECHNICAL_DECISION
	$(error TECHNICAL_DECISION is required: approved or rejected)
endif
ifndef DISTRIBUTION_DECISION
	$(error DISTRIBUTION_DECISION is required: approved, rejected, or external_review_required)
endif
ifneq ($(CONFIRM_REVIEWED),1)
	$(error CONFIRM_REVIEWED=1 is required after reviewing the exact preview receipt)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_release_review record --project-root . --preview-receipt "$(PREVIEW_RECEIPT)" --reviewer "$(REVIEWER)" --review-date "$(REVIEW_DATE)" --technical-decision "$(TECHNICAL_DECISION)" --distribution-decision "$(DISTRIBUTION_DECISION)" --confirm-reviewed

readiness-release-guard:
ifndef RECORD_ID
	$(error RECORD_ID is required)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_release_review guard --project-root . --record-id "$(RECORD_ID)"

readiness-materialize:
ifndef PROFILE
	$(error PROFILE is required: default, demo, or local)
endif
ifneq ($(CONFIRM_MATERIALIZE),1)
	$(error CONFIRM_MATERIALIZE=1 is required)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_materializer --project-root . --profile "$(PROFILE)" --confirm-materialize

readiness-snapshot:
ifndef PROFILE
	$(error PROFILE is required: default, demo, or local)
endif
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.readiness_engine --project-root . --profile "$(PROFILE)" --snapshot-only

research-decisions:
	python3 -m src.research_decisions

decision-proof-queue:
	python3 -m src.decision_proof_queue --top-n $(or $(TOP_N),12) $(if $(OUTPUT),--output $(OUTPUT),) $(if $(MD_OUTPUT),--md-output $(MD_OUTPUT),) $(if $(DRY_RUN),--dry-run,)

universe-preview:
	python3 -m src.universe_builder --preview --preset sp500_smh --max-tickers 50

universe-preview-summary:
	@python3 -m src.universe_builder --preview --preset sp500_smh --max-tickers 50

universe-stage:
	python3 -m src.universe_builder --write-import --preset sp500_smh --max-tickers 50 $(if $(OVERWRITE),--overwrite,)

universe-apply:
	python3 -m src.universe_builder --apply-import

universe-refresh:
	python3 -m src.universe_model

universe-report:
	python3 -m src.universe_model --report-only

universe-active:
	python3 -m src.universe_model --ensure-only

earnings-nowcast-pilot:
	@python3 -m src.earnings_nowcast_report --root . --ticker $(or $(TICKER),SYN1) --as-of $(or $(AS_OF),2026-01-31T23:59:59Z) $(if $(FIXTURE),--fixture,)

earnings-nowcast-walkthrough:
	@python3 -m src.earnings_nowcast_report --root . --as-of $(or $(AS_OF),2026-01-31T23:59:59Z) --fixture --walkthrough

earnings-nowcast-templates:
	@python3 -m src.earnings_nowcast_onboarding templates --output-dir $(or $(OUTPUT_DIR),data/imports/earnings_nowcast)

earnings-nowcast-validate:
	@python3 -m src.earnings_nowcast_onboarding validate --input-dir $(or $(INPUT_DIR),data/imports/earnings_nowcast) $(if $(AS_OF),--cutoff $(AS_OF),)

earnings-nowcast-preview:
	@python3 -m src.earnings_nowcast_onboarding preview --input-dir $(or $(INPUT_DIR),data/imports/earnings_nowcast) $(if $(EXISTING_DIR),--existing-dir $(EXISTING_DIR),) $(if $(AS_OF),--cutoff $(AS_OF),)

earnings-nowcast-readiness:
	@python3 -m src.earnings_nowcast_onboarding readiness --input-dir $(if $(FIXTURE),tests/fixtures/earnings_nowcast_onboarding,$(or $(INPUT_DIR),data/imports/earnings_nowcast)) --ticker $(or $(TICKER),SYN1) $(if $(AS_OF),--cutoff $(AS_OF),)

earnings-nowcast-cohort-readiness:
	@python3 -m src.earnings_nowcast_cohort --input-dir $(if $(FIXTURE),tests/fixtures/earnings_nowcast_onboarding,$(or $(INPUT_DIR),data/imports/earnings_nowcast)) --tickers "$(or $(TICKERS),$(EARNINGS_NOWCAST_COHORT))" --as-of "$(or $(AS_OF),2026-01-31T23:59:59Z)" $(if $(JSON),--json,)

calibration-evidence-bundle-preview: export CALIBRATION_EVIDENCE_BUNDLE := $(value BUNDLE)
calibration-evidence-bundle-preview:
	@case "$${CALIBRATION_EVIDENCE_BUNDLE}" in *[![:space:]]*) ;; *) echo "BUNDLE is required" >&2; exit 2;; esac
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.calibration_evidence_bundle preview \
		--bundle "$${CALIBRATION_EVIDENCE_BUNDLE}"

earnings-consensus-source-status:
	@python3 -m src.earnings_consensus_sources $(if $(REVIEWED_CSV),--reviewed-csv "$(REVIEWED_CSV)",) $(if $(JSON),--json,)

earnings-consensus-source-review:
	@PYTHONDONTWRITEBYTECODE=1 python3 -m src.earnings_consensus_sources --review-csv "$(INPUT)" --provider "$(PROVIDER)" --as-of "$(AS_OF)" $(if $(JSON),--json,)

earnings-consensus-collection-plan:
	@python3 -m src.earnings_consensus_collector plan --tickers "$(or $(TICKERS),$(EARNINGS_NOWCAST_COHORT))" --as-of "$(or $(AS_OF),2026-01-31T23:59:59Z)" --cadence "$(or $(CADENCE),weekly)"

earnings-consensus-collection-status:
	@python3 -m src.earnings_consensus_collector status --ledger "$(or $(LEDGER),data/imports/earnings_nowcast/prospective_consensus.csv)"

earnings-consensus-collection-preview:
	@python3 -m src.earnings_consensus_collector preview --input "$(INPUT)" --ledger "$(or $(LEDGER),data/imports/earnings_nowcast/prospective_consensus.csv)" --as-of "$(AS_OF)"

earnings-consensus-collection-record:
	@test -n "$(AS_OF)" || (echo "AS_OF is required and must match the reviewed preview cutoff" >&2; exit 2)
	@test -n "$(PREVIEW_RECEIPT)" || (echo "PREVIEW_RECEIPT is required from the exact reviewed preview" >&2; exit 2)
	@test "$(CONFIRM_REVIEWED)" = "1" || (echo "CONFIRM_REVIEWED=1 is required after reviewing the exact preview" >&2; exit 2)
	@python3 -m src.earnings_consensus_collector record --input "$(INPUT)" --ledger "$(or $(LEDGER),data/imports/earnings_nowcast/prospective_consensus.csv)" --as-of "$(AS_OF)" --preview-receipt "$(PREVIEW_RECEIPT)" --confirm-reviewed

prospective-field-proof-status: export FIELD_PROOF_LEDGER := $(if $(strip $(value LEDGER)),$(value LEDGER),data/prospective_field_proofs.csv)
prospective-field-proof-status: export FIELD_PROOF_JSON := $(value JSON)
prospective-field-proof-status:
	@if [ "$${FIELD_PROOF_JSON}" = "1" ]; then \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof status --ledger "$${FIELD_PROOF_LEDGER}" --json; \
	else \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof status --ledger "$${FIELD_PROOF_LEDGER}"; \
	fi

prospective-field-proof-audit: export FIELD_PROOF_LEDGER := $(if $(strip $(value LEDGER)),$(value LEDGER),data/prospective_field_proofs.csv)
prospective-field-proof-audit: export FIELD_PROOF_JSON := $(value JSON)
prospective-field-proof-audit:
	@if [ "$${FIELD_PROOF_JSON}" = "1" ]; then \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof audit --ledger "$${FIELD_PROOF_LEDGER}" --json; \
	else \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof audit --ledger "$${FIELD_PROOF_LEDGER}"; \
	fi

prospective-field-proof-preview: export FIELD_PROOF_INPUT := $(value INPUT)
prospective-field-proof-preview: export FIELD_PROOF_LEDGER := $(if $(strip $(value LEDGER)),$(value LEDGER),data/prospective_field_proofs.csv)
prospective-field-proof-preview: export FIELD_PROOF_AS_OF := $(value AS_OF)
prospective-field-proof-preview: export FIELD_PROOF_JSON := $(value JSON)
prospective-field-proof-preview:
	@if [ "$${FIELD_PROOF_JSON}" = "1" ]; then \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof preview --input "$${FIELD_PROOF_INPUT}" --ledger "$${FIELD_PROOF_LEDGER}" --as-of "$${FIELD_PROOF_AS_OF}" --json; \
	else \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof preview --input "$${FIELD_PROOF_INPUT}" --ledger "$${FIELD_PROOF_LEDGER}" --as-of "$${FIELD_PROOF_AS_OF}"; \
	fi

prospective-field-proof-record: export FIELD_PROOF_INPUT := $(value INPUT)
prospective-field-proof-record: export FIELD_PROOF_LEDGER := $(if $(strip $(value LEDGER)),$(value LEDGER),data/prospective_field_proofs.csv)
prospective-field-proof-record: export FIELD_PROOF_AS_OF := $(value AS_OF)
prospective-field-proof-record: export FIELD_PROOF_PREVIEW_RECEIPT := $(value PREVIEW_RECEIPT)
prospective-field-proof-record: export FIELD_PROOF_CONFIRM_REVIEWED := $(value CONFIRM_REVIEWED)
prospective-field-proof-record: export FIELD_PROOF_JSON := $(value JSON)
prospective-field-proof-record:
	@case "$${FIELD_PROOF_INPUT}" in *[![:space:]]*) ;; *) echo "INPUT is required for the exact reviewed field proof batch" >&2; exit 2;; esac
	@case "$${FIELD_PROOF_AS_OF}" in *[![:space:]]*) ;; *) echo "AS_OF is required and must match the reviewed preview cutoff" >&2; exit 2;; esac
	@case "$${FIELD_PROOF_PREVIEW_RECEIPT}" in *[![:space:]]*) ;; *) echo "PREVIEW_RECEIPT is required from the exact reviewed preview" >&2; exit 2;; esac
	@test "$${FIELD_PROOF_CONFIRM_REVIEWED}" = "1" || (echo "CONFIRM_REVIEWED=1 is required after reviewing the exact preview" >&2; exit 2)
	@if [ "$${FIELD_PROOF_JSON}" = "1" ]; then \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof record --input "$${FIELD_PROOF_INPUT}" --ledger "$${FIELD_PROOF_LEDGER}" --as-of "$${FIELD_PROOF_AS_OF}" --preview-receipt "$${FIELD_PROOF_PREVIEW_RECEIPT}" --confirm-reviewed --json; \
	else \
		PYTHONDONTWRITEBYTECODE=1 python3 -m src.prospective_field_proof record --input "$${FIELD_PROOF_INPUT}" --ledger "$${FIELD_PROOF_LEDGER}" --as-of "$${FIELD_PROOF_AS_OF}" --preview-receipt "$${FIELD_PROOF_PREVIEW_RECEIPT}" --confirm-reviewed; \
	fi

research-outcome-review:
	@python3 -m src.research_outcome_review --ledger "$(or $(LEDGER),data/research_outcome_reviews.csv)" --profile-key "$(or $(PROFILE_KEY),default)" --ticker "$(or $(TICKER),NVDA)"

research-outcome-review-preview:
	@python3 -m src.research_outcome_review --ledger "$(or $(LEDGER),data/research_outcome_reviews.csv)" --preview-input "$(INPUT)"

research-outcome-review-record:
	@python3 -m src.research_outcome_review --ledger "$(or $(LEDGER),data/research_outcome_reviews.csv)" --record-input "$(INPUT)" $(if $(CONFIRM_REVIEWED),--confirm-reviewed,)

catalyst-evidence-timeline:
	@python3 -m src.catalyst_evidence_timeline --ledger "$(or $(LEDGER),data/catalyst_evidence.csv)" --profile-key "$(or $(PROFILE_KEY),default)" --ticker "$(or $(TICKER),NVDA)" --as-of "$(or $(AS_OF),2026-01-31T23:59:59Z)"

catalyst-evidence-preview:
	@python3 -m src.catalyst_evidence_timeline --ledger "$(or $(LEDGER),data/catalyst_evidence.csv)" --preview-input "$(INPUT)"

catalyst-evidence-record:
	@python3 -m src.catalyst_evidence_timeline --ledger "$(or $(LEDGER),data/catalyst_evidence.csv)" --record-input "$(INPUT)" $(if $(CONFIRM_REVIEWED),--confirm-reviewed,)

earnings-nowcast-prospective-plan:
	@python3 -m src.earnings_nowcast_onboarding prospective-plan --output-dir $(or $(OUTPUT_DIR),data/imports/earnings_nowcast)

earnings-nowcast-sec-actuals-stage:
ifndef TICKERS
	$(error TICKERS is required, for example: make earnings-nowcast-sec-actuals-stage TICKERS=NVDA OUTPUT_DIR=/tmp/sec-actuals AS_OF=2026-07-16T03:59:59Z)
endif
ifndef OUTPUT_DIR
	$(error OUTPUT_DIR is required; use a generated temporary/review directory)
endif
ifndef AS_OF
	$(error AS_OF is required for cutoff-safe evidence staging)
endif
	@python3 -m src.earnings_nowcast_sec_actuals --tickers "$(TICKERS)" --output-dir "$(OUTPUT_DIR)" --cutoff "$(AS_OF)" --max-runtime-seconds "$(or $(SEC_STAGE_MAX_RUNTIME_SECONDS),300)"
