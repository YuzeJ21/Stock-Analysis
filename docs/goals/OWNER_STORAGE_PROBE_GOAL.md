# Goal prompt: verify intended owner-trial storage

> Add an operator-run command for the owner-only Stock Analysis trial that
> inspects explicitly supplied private research and audit directories without
> writing by default. With an explicit probe flag, use disposable private
> subdirectories on those volumes to verify cross-process lock exclusion and
> release, immutable hard-link publication, synced replacement, directory sync,
> and the existing audit adapter's committed record reopened in another process.
> Hold on unsafe, overlapping, missing, symlinked or repository destinations,
> unsupported primitives, subprocess failures or failed cleanup. Preserve all
> existing files, suppress private paths in results and test failure paths.
> Keep external feedback deferred. Record actual hosting inputs still needed.

Targets: `src/workspace_storage_probe.py`, its tests, the existing focused
workflow, a Make target, roadmap and release goals. This follow-up is based on
the fully verified `c7b685c4` release and stays separate from its frozen record.

## Run on the intended host

Run as the actual application service account. Supply existing canonical paths
outside every Git checkout; both directories must be service-owned `0700`,
separate and non-overlapping. The audit argument is its directory, not the
real database filename. The command never opens existing research or audit files.

```bash
# Inspect only; exit 2 means the write probe is still required.
python3 -B -m src.workspace_storage_probe \
  --research-root /absolute/private/research \
  --audit-directory /absolute/private/audit

# Explicitly create and clean disposable files on both intended volumes.
python3 -B -m src.workspace_storage_probe \
  --research-root /absolute/private/research \
  --audit-directory /absolute/private/audit --run-probe
```

Equivalent: `make workspace-storage-check RESEARCH_ROOT=... AUDIT_DIRECTORY=...`
with `RUN_PROBE=1` to authorize disposable writes. No path or account is chosen,
and no directory is created, by the default inspection. Only a complete probe
returns exit 0. Results use bounded check names and exclude paths, provider
payloads, identity claims and secrets.

Probe directories use `.workspace-storage-probe-` names and are cleaned after
normal completion and handled failures. An interrupted or killed process can
leave a probe directory; inspect that specific disposable directory before
operator cleanup. Existing stores are never deleted or replaced. A filesystem
call succeeding does not establish crash recovery, remote tamper resistance or
capacity. This supports one host; it does not qualify a distributed store.

## Acceptance and verification

- Both real filesystem primitives and audit cross-process reopen pass on
  disposable local fixtures; original research and audit bytes are preserved.
- The research volume must support cross-process directory locks and links
  relative to an open destination directory, as used for snapshot publication.
- Missing/unsafe paths, overlap, repository destinations, absent lock exclusion,
  unavailable sync/publication/replacement and child timeouts return a hold.
- Read-only inspection performs no probe writes and cannot return a passed
  storage status. Output never claims hosted readiness or source permission.
- The affected tests and existing audit regressions pass under the no-write
  artifact guard. CI includes this matrix in the focused workflow.

Local affected verification passed 146 cases, including storage failure paths,
existing audit behavior, documentation and workflow contracts. A regression test
first showed that optimized Python could skip an assertion-based child check;
the child now rejects a different audit record using an explicit exit condition.
The test passes with optimization enabled. [Focused CI on the original probe
revision](https://github.com/YuzeJ21/Stock-Analysis/actions/runs/47005100702)
passed 702 tests and the public wording check. Follow-up tests reproduced two
false passes when storage supported regular-file locks and path-based links but
rejected the directory operations used for snapshot publication. The probe now
checks those operations directly. The follow-up passed 148 local tests, and the
Make target passed 12 checks with preserved fixtures and no disposable files left.
Inspection also passed with paths containing spaces, quotes and dollar signs.
These results cover fixture volumes.

Local fixture results establish local capability only. The actual host/HTTPS
URL, OIDC client and verified subject, approved artifact permissions, private
volume destinations and named operating owner are still unsupplied. The
[hosted operating trial](OPERATED_RESEARCH_PILOT_GOAL.md#stage-2-hosted-workflow)
must verify identity, replay, expiry/revocation, audit outage, backup/restore,
retention/deletion and rollback in that environment before calling it live.
