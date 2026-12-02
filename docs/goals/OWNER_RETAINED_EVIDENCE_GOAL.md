# Goal prompt for the owner-only retained evidence stage

> Add a server-controlled policy for exact saved Stock Analysis snapshots, with
> approval references, expiry and revocation checks. Enforce it before loading
> or saving evidence, and route trial users through approved replay in Workbench
> and Monitor. Verify the storage guards and desktop/phone browser journeys.
> Update the roadmap and record verification against the tested revision.
> Keep external participant feedback deferred.

## Deliverable

The version-two workspace registry selects a retained-only, read-only trial.
Each grant identifies one complete normalized context by snapshot ID, ticker
and CIK, with an operator-supplied permission review reference, UTC expiry and
explicit retention, display and replay uses. The selected workspace supplies
its profile through the existing server registry. An empty grant list holds
all snapshots. The existing version-one registry retains its local research
workflow.

The snapshot ID covers every retained context field, including source receipts,
assumptions and notes. An approval must cover that complete context. Field-level
redaction and new live-provider acquisition require their own implementation
and permission scope.

## Target files

- `src/workspace_evidence_policy.py` and `src/workspace_authorization.py` define and enforce grants.
- `src/online_research_context_store.py` guards exact loads, indexes and snapshot writes.
- `src/workspace_authorization_ui.py`, `src/company_workbench_ui.py` and `src/online_research_tools_ui.py` compose the retained Workbench and Monitor routes.
- `src/workspace_audit.py` records bounded policy-denial reasons.
- The focused workflow and `tests/test_workspace_evidence_policy*.py` verify the boundaries.

## Acceptance

1. Only exact granted contexts appear in the retained trial. Unknown and foreign
   IDs are denied before research-file reads. An unapproved damaged file cannot
   hide approved history.
2. Expired or removed grants hold access. Membership and grants are checked
   again after reading and before returning an approved context.
3. The retained trial holds new snapshots, current research collection, live
   notes, authoring, exports and new scenario calculations. Its routes use the
   saved observations and existing validated replay.
4. Desktop and phone open approved research, return through Monitor, reopen the
   same observation, and hold forged, expired and revoked access with zero
   provider requests and preserved research bytes.
5. Existing authorization, auditing, saved context, notes and personal-workflow
   regressions pass. Malformed policy and unavailable audit storage deny access.

## Next stage

The earlier release is merged at `5a729ee9`. This follow-up is implemented in
[draft PR #130](https://github.com/YuzeJ21/Stock-Analysis/pull/130), now targeting
`main`; `f9e18b06` passed 672 focused checks with zero skips. Complete its full
main-target release gates and integrate when owner-authorized. Supply
the actual HTTPS host, OIDC client, verified owner subject, canonical persistent
research/audit paths, approved retained artifacts and permission review
references. Configure the version-two registry, then execute the operating
checks in [the hosted trial goal](OPERATED_RESEARCH_PILOT_GOAL.md#stage-2-hosted-workflow).

Policy entries are operator declarations. Actual permission evidence, hosting,
identity-provider behavior, backup/restore, retention/deletion execution and
rollback need verification in that environment. Expiry blocks access and does
not delete retained files. External participant feedback remains deferred.
