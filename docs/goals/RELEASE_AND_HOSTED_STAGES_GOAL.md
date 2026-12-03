# Execution goals: release and hosted stages

Updated December 3, 2026. External participant feedback remains deferred.
The public static demo is available; the protected hosted workspace has no
verified deployment. These stages retain that distinction.

## Stage 1 — release preparation

> Prepare the retained-evidence follow-up as the next Stock Analysis release
> candidate targeting main. Restore the complete pinned source, reconcile the
> roadmap with merged and pending work, review the combined changes internally,
> and run the complete engineering suite, mandatory desktop/phone journeys,
> focused and release regressions, dashboard startup, six route renders,
> public wording, committed-range hygiene and whitespace on the exact candidate.
> Fix confirmed regressions within this scope. Record revision, counts, skips,
> warnings and unresolved findings. Integrate when owner-authorized; retain the
> previous verified release for rollback. Keep external feedback deferred.

Targets: `README.md`, `ROADMAP.md`, these goal documents and only source/test
files implicated by confirmed regressions. Reuse the existing workflows in
`.github/workflows/commercial-research-beta.yml` and `public-demo.yml`.

The prior release merged through [PR #129](https://github.com/YuzeJ21/Stock-Analysis/pull/129)
at `5a729ee90db1f93082194a6d5cbd4d852a87fea0`; its tree matches the fully
verified `42cbae2745d58993f743258d6e2a33925ce8ca77` release. The retained-evidence
follow-up is [draft PR #130](https://github.com/YuzeJ21/Stock-Analysis/pull/130),
targeting `main`. Corrected head `c7b685c427dafa842db1e24ea507f90fe3afc152`
passed 10,870 full-suite tests, three optional skips, four warnings, startup,
all six route renders, 109 journeys (6/6 mandatory), 396 release regressions,
672 focused checks with zero skips, wording and hygiene. [Complete release record](https://github.com/YuzeJ21/Stock-Analysis/pull/130).
These results belong to that revision. Integration is still pending: automatic
approval review rejected removing draft status without specific approval for
the resulting review-notification change. External feedback remains deferred.

The complete 1,237-file candidate was restored from existing Git objects and
hash-verified retained files. The corrected candidate tree is
`13b6b94d1784938f762eab7321a7f99b10119142`. The original local checkout and its
private outputs were preserved. Local network and loopback restrictions prevent
dashboard startup/browser verification here; the existing GitHub runners execute
those checks against the synchronized candidate.

Acceptance: every required job completes successfully on the candidate. Record
the resulting CI evidence in the PR and roadmap without attributing older
results to new code. Merge readiness and actual hosted operation are separate.

First complete attempt at `51615062`: 10,869 passed, one failed phone audit-browser
case, three skips and four warnings in 3,213 seconds. The preview rejected an
empty Reviewer after the helper filled multiple rerendering widgets without
settling each one. The helper now blurs, settles and checks every field, then
rechecks the complete draft before preview. It retains all authorization, audit,
save and isolation assertions. The corrected candidate passed all release gates above.

## Stage 2 — owner-only hosted trial

> Configure the verified integrated release for one owner-only retained-evidence
> workspace on the supplied HTTPS host. Use its approved OIDC client, verified
> owner subject, persistent research root, separate private audit path, named
> operator and permission-reviewed complete artifacts. Run sign-in and expiry,
> scope denial and revocation, exact replay after restart, Monitor return without
> refetch, audit-outage, backup/restore, retention/deletion and rollback checks.
> Record observed outcomes and fix confirmed defects. Keep external feedback
> deferred.

The [hosted trial setup](OPERATED_RESEARCH_PILOT_GOAL.md#concrete-setup) supplies
the existing topology, environment settings and operating acceptance criteria.
The [storage probe](OWNER_STORAGE_PROBE_GOAL.md) executes the storage-capability
part independently using disposable files on explicitly supplied private volumes.
No hosting service/URL, OIDC client/subject, actual private storage destinations,
artifact permission evidence or named operating owner has been supplied. These
are required deployment inputs. Empty version-two grants keep all research held.
Supply secrets through the approved host's secret store, outside Git and reports.

Acceptance: a private HTTPS URL backed by the exact verified build, with recorded
successful checks on the intended identity and storage environment. A local
fixture, registry declaration or static Pages URL cannot satisfy this gate.

## Stage 3 — permitted interactive research

> After the retained-evidence trial passes, approve one bounded provider/field/use
> scope and enforce it before hosted acquisition, editing or exports. Reuse the
> existing filing, notes and Monitor workflow. Deny unsupported operations before
> provider I/O. Verify a permitted filing-to-note-to-Monitor round trip, exact
> provenance, workspace isolation and recovery after restart. Preserve existing
> financial evidence holds and run affected tests plus release checks on the
> exact candidate.

Targets depend on the approved source scope: existing workspace authorization,
online research adapters, context/notes stores, UI and their tests. Approval
must cover display, retention and derived outputs as applicable. Field-level
redaction needs explicit implementation before partial-context permissions can
be used. Current retained-only controls do not authorize live acquisition.

Acceptance: the approved task completes in the host with auditable receipts;
unsupported requests and expired/revoked permissions fail closed. Source rights
and the actual provider remain unsupplied, so implementation selection is held.

## Stage 4 — coverage and launch operations

> Expand one declared source-compatible company cohort after hosted research is
> verified. Report usable and held coverage denominators with evidence dates,
> source freshness, observed latency/failures, access-denial rates and recovery
> outcomes. Keep issuer/security identity, accounting compatibility, price basis
> and peer sufficiency gates explicit. Establish a named incident owner, bounded
> retention/deletion procedure and rollback path. Keep external feedback deferred.

Targets: the existing coverage method, source-specific adapters and tests,
operating runbook and roadmap; avoid a new ranking or recommendation engine.
Acceptance: reproducible cohort results and measured operating limits. Broader
launch depends on these observations, permitted data and an owner decision.
Adoption and return-use evidence remain unmeasured while feedback is deferred.
