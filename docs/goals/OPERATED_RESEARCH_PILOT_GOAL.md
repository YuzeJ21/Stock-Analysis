# Goal prompt for internal review and an owner-only hosted trial

Continue Stock Research Command Center from the consolidated release merged
through [PR #129](https://github.com/YuzeJ21/Stock-Analysis/pull/129) at
`5a729ee90db1f93082194a6d5cbd4d852a87fea0`. It includes
the previously verified beta, AMD filing access and saved-note recovery changes.
That release passed 10,832 tests with three skips, dashboard startup and all six
research-route renders at `42cbae27`; the merge preserves its exact tree.
[Retained evidence trial controls](OWNER_RETAINED_EVIDENCE_GOAL.md) are implemented
in [draft PR #130](https://github.com/YuzeJ21/Stock-Analysis/pull/130), targeting
`main`. Its `f9e18b06` head passed 672 focused checks with zero skips. Complete
main-target verification and owner-authorized integration remain separate gates.
Follow the [current release and hosted-stage goals](RELEASE_AND_HOSTED_STAGES_GOAL.md).
Verify an owner-only hosted trial when its environment and source scope are supplied. External
participant feedback is deferred by the owner as of November 29, 2026. Completion
requires observed workflow and operating checks in the intended environment.

## Stage 1 — close the release handoff

Confirm the exact PR head, base, completed CI jobs and unresolved review threads.
Review the combined source and tests internally. Require the full engineering suite,
mandatory desktop/phone journeys, focused recovery and release regressions,
dashboard startup, six research-route renders, wording, committed-range hygiene
and whitespace on the exact candidate. Record totals, skip reasons, warnings and
any confirmed regression in the PR. Historical component checks retain their
original revisions. Integrate once when owner-authorized and preserve protected
inputs. Retain the prior release and storage backup for rollback. Merge and
deployment are separate decisions.

## Stage 2 hosted workflow

First obtain the exact intended hosting environment, identity-provider setup,
private persistence and audit destinations, a named operating owner and the
approved source/field scope for display, retention and outputs. Do not create
accounts, choose providers, use credentials or deploy until explicitly approved.
The public static Pages site does not run the guarded private Streamlit app.

### Concrete setup

Use this bounded starting topology for the first trial. Capacity remains to be
measured on the chosen host.

| Setup | Required value or behavior |
| --- | --- |
| Release | The integrated candidate's exact commit and a retained prior verified build. Install the declared Python runtime and `pip install -e '.[workspace]'`. |
| Host | One Linux instance, one app process and one configured owner workspace. Provide an HTTPS URL, WebSocket-capable ingress, private secret injection and persistent local POSIX storage. Verify `flock`, same-volume hard links, atomic replacement and file/directory sync on that actual volume. Keep the existing temporary lock namespace shared by cooperating writers. |
| Identity | One approved OIDC client with the exact HTTPS `/oauth2callback` URL. Inject `[auth]` values for `redirect_uri`, `cookie_secret`, `client_id`, `client_secret` and `server_metadata_url` outside Git. Verify the real `st.user` supplies the registry-matching `iss`, `aud`, stable `sub` and numeric future `exp`. Exercise expiry and already-open sessions directly. |
| Membership | An absolute canonical server-owned registry, with group/other writes prohibited. Bind the selected workspace to one unique profile and the owner's verified subject. Replace registry changes atomically. Use owner-controlled test identities for viewer, foreign-scope and revocation checks. |
| Private research | A persistent canonical storage root outside the repository, owned by the service account. Keep saved snapshots, notes, SEC receipts and decisions under that root. Precreate private ancestors and validate save/reopen across process restart. |
| Audit | A separate canonical SQLite path outside Git and the research root. Its immediate directory must be service-owned `0700` and files `0600`. Retain the database and any sidecars together using a consistent backup procedure. Verify unavailable audit storage denies access and restoration preserves earlier events. |
| Sources | For the first trial, use the version-two retained-only workspace registry. Supply exact approved snapshot IDs, ticker/CIK scope, permission review references, UTC expiry and explicit retention/display/replay uses. Approval covers every field of the complete retained context. Live acquisition and field-level redaction require separate approved scope and implementation. |
| Operations | A named owner, retention/deletion dates, private backup destination, restore procedure, health/error alerts, access shutdown and rollback command. Test recovery against a copied store and record actual duration and outcome. |

The identity setup follows Streamlit's OIDC configuration. Its identity cookie
can outlive an ID token, and logout in one session leaves other existing
sessions active. The application's claim and membership checks therefore need
direct expiry and revocation verification in the intended host. [Streamlit authentication](https://docs.streamlit.io/develop/concepts/connections/authentication)

Inject the following non-secret environment settings with the host's service
configuration after supplying the real canonical paths and workspace ID.

```bash
STOCK_RESEARCH_ACCESS_MODE=workspace
STOCK_RESEARCH_WORKSPACE_CONFIG=/absolute/private/workspace-access.json
STOCK_RESEARCH_WORKSPACE_ID=owner-trial
STOCK_RESEARCH_WORKSPACE_AUDIT_DB=/absolute/private/audit/access.sqlite3
```

The registry supplies `storage_root`, issuer, audience, profile and membership.
Use `research-workspace-access-v2` with an explicit `evidence_policy` in every
workspace. An empty grant list holds all research. Configure grants only from
actual permission review. [Registry fields and trial behavior](../WORKSPACE_AUTHORIZATION.md#retained-evidence-trial)
Start the pinned release with the existing `make dashboard` entry point behind
the approved ingress. Configure its bind address and port for that host. Keep
source permissions and the allowlist decision explicit before starting research.

### Goal prompt to execute Stage 2

> Configure the integrated Stock Analysis release on the approved single-instance
> host for one owner-only protected workspace. Use the supplied HTTPS URL, OIDC
> client, canonical persistent research and audit paths, verified owner subject,
> operating owner and permission-reviewed retained artifacts. Configure the
> version-two registry with exact context grants and expiry. Reuse existing
> authorization, notes, snapshots and audit controls. Run sign-in/expiry,
> viewer/foreign-scope/revocation, approved replay after restart, exact Monitor
> replay without refetch, audit-outage, backup/restore and application-rollback
> checks on the actual host. Record revision, private observations, failures and
> recovery results. Fix confirmed defects within this scope. Keep external
> participant feedback deferred.

Reuse [the private-beta architecture](../PRIVATE_BETA_ARCHITECTURE.md),
[runtime authorization](../WORKSPACE_AUTHORIZATION.md) and
[pilot audit](../PILOT_READINESS_AUDIT.md). Verify with real non-production test
accounts in that exact environment:

- Sign-in, expiry, membership revocation and denial of foreign-workspace access.
- Permission-bound read/write/export behavior; unsupported source lanes held.
- Approved-context expiry and revocation, including a still-open browser session.
- Saved Workbench evidence, unchanged replay and Monitor return without refetch.
- Audit continuity and denial during audit outage; backup and observed recovery.
- Retention/deletion execution, privacy-safe monitoring and an incident owner.
- Rollback to the verified revision and recovery of the original private state.

Record actual observations, failures, tested revision and scope privately. Local
`make hosted-demo-readiness` and `make private-beta-readiness` are read-only
prerequisite checks, not proof that the host or any of these controls is live.
Do not use the personal Yahoo/peer paths for an operated pilot without the
applicable permissions. Keep unavailable lanes disabled.

## Stage 3 — external workflow evaluation deferred by owner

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

Stage 1 uses the consolidated candidate and its current checks. Integration follows internal review and the
owner decision. Stage 2 requires the actual environment, source permissions and
operating owner to be supplied and verified. Stage 3 remains deferred by the owner.
Record any missing dependency once and continue with the next internal task.

The product stays research-only. Preserve canonical data, source receipts,
financial holds and original timestamps. No trading, recommendations, fabricated
evidence, provider refresh, credentials, merge, deployment or outreach is implied
by this handoff. Execute separately approved external actions only in their
explicit scope.
