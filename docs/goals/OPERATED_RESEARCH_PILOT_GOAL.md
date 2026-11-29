# Goal prompt for internal review and an owner-only hosted trial

Continue Stock Research Command Center from the engineering-verified PR #127
revision `81b150b42cb4d424810d3e6f9f874532c9a5a5c8`. Continue internal workflow
and recovery review, then verify an owner-only
hosted trial when its environment and source scope are supplied. External
participant feedback is deferred by the owner as of November 29, 2026. Completion
requires observed workflow and operating checks in the intended environment.

## Stage 1: close the release handoff

Confirm the exact PR head, base, completed CI jobs and unresolved review threads.
Reconcile the roadmap against [the completed release evidence](../MONITOR_RELEASE_RELIABILITY.md#verified-release-revision).
Review the consolidated PR internally using source and recorded verification.
Integrate that candidate once when owner-authorized. Preserve protected inputs
and keep documentation-only follow-up separate from the verified product head.
Recheck only gates invalidated by changed bytes; do not attribute the old full
suite to a newer revision. Merge and deployment are separate decisions.

## Stage 2: demonstrate the guarded workflow on the approved host

First obtain the exact intended hosting environment, identity-provider setup,
private persistence and audit destinations, a named operating owner and the
approved source/field scope for display, retention and outputs. Do not create
accounts, choose providers, use credentials or deploy until explicitly approved.
The public static Pages site does not run the guarded private Streamlit app.

Reuse [the private-beta architecture](../PRIVATE_BETA_ARCHITECTURE.md),
[runtime authorization](../WORKSPACE_AUTHORIZATION.md) and
[pilot audit](../PILOT_READINESS_AUDIT.md). Verify with real non-production test
accounts in that exact environment:

- Sign-in, expiry, membership revocation and denial of foreign-workspace access.
- Permission-bound read/write/export behavior; unsupported source lanes held.
- Saved Workbench evidence, unchanged replay and Monitor return without refetch.
- Audit continuity and denial during audit outage; backup and observed recovery.
- Retention/deletion execution, privacy-safe monitoring and an incident owner.
- Rollback to the verified revision and recovery of the original private state.

Record actual observations, failures, tested revision and scope privately. Local
`make hosted-demo-readiness` and `make private-beta-readiness` are read-only
prerequisite checks, not proof that the host or any of these controls is live.
Do not use the personal Yahoo/peer paths for an operated pilot without the
applicable permissions. Keep unavailable lanes disabled.

## Stage 3: external workflow evaluation deferred by owner

Reuse the [current company task](../PILOT_REVIEW_FEEDBACK_TEMPLATE.md#current-company-research-task),
[runbook](../PILOT_RUNBOOK.md) and [feedback summary](../PILOT_FEEDBACK_SUMMARY.md).
This stage is retained for a future owner decision. Internal development and an
owner-only hosted trial proceed from their own workflow, recovery and source
checks. If the owner resumes external evaluation after delivery and source
scope are permitted, begin with three to five formative
sessions, fix observed material defects and retest them. Then complete the
existing target of 10–20 independent target-persona researchers. The formative
round does not itself meet that target; include a session only if its provenance,
task, revision and delivery cohort satisfy the existing rules.

Measure task completion, time to first useful answer, readiness comprehension,
source tracing, authoring friction, trust, performance and misuse concerns.
Retain failed and incomplete eligible first attempts in the denominator. Use
voluntary minimal capture, anonymous labels, withdrawal and deletion dates.
Count later completed returns separately from intent. Keep fictional-demo,
local-research and hosted-private-pilot cohorts distinct. Do not contact anyone
without explicit outreach instructions, fabricate sessions or commit raw logs.

Summarize the actual private log with the existing command, using its real cutoff:

```bash
make pilot-feedback-summary INPUT=/absolute/private/feedback.csv AS_OF=YYYY-MM-DD
```

Operator-declared provenance is not independent authentication of a human session.
Report the cohort, exclusions, material findings and return evidence without
publishing participant identities or free text. Do not claim demand, retention
or product-market fit from intent, automation or a small formative round.

## Parallel financial-method boundary

SAP's historical ordinary-share translation is a separate retained-source review.
Vendor issuer identity, continuity, price adjustment and accounting comparability
remain unverified. Re-enter that method only when relevant permitted evidence
changes; do not repeat the ECB capture or unlock ADS/ADR valuation from the FX
worksheet. Existing compatible US-GAAP/USD workflows remain independently scoped.
Point-in-time data, reviewed peers/consensus and calibration retain their own gates.

## Completion and stop rule

Stage 1 preparation can proceed now. Integration follows internal review and the
owner decision. Stage 2 requires the actual environment, source permissions and
operating owner to be supplied and verified. Stage 3 remains deferred by the owner.
Record any missing dependency once and continue with the next internal task.

The product stays research-only. Preserve canonical data, source receipts,
financial holds and original timestamps. No trading, recommendations, fabricated
evidence, provider refresh, credentials, merge, deployment or outreach is implied
by this handoff. Execute separately approved external actions only in their
explicit scope.
