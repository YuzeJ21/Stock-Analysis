# Internal workflow review and saved-note recovery

Reviewed November 29, 2026. The owner has deferred external user feedback and
asked for internal review followed by continued development. Internal workflow
and recovery checks govern the next engineering stages. Participant task times,
completion rates and adoption evidence remain unmeasured.

## Internal exercise result

The AMD filing action exposes the Q3 FY2026 Form 10-Q and accession
`0000002488-26-000191`. Its public annual diluted P/E hold requires approved
same-day closes for AMD and at least three eligible peers. The fictional
Monitor compares two observations of the same FY2025 filing. Revenue is
USD 120M in both, while the later observation adds USD 17M operating income.
The review disposition requires a reason and resets on reload.

Internal source review found the exercise clear. The filing panel correction
and all seven existing browser cases passed with the declared Chromium runtime.
The combined run passed 111 checks with zero skips in 12.28 seconds at revision
`a2c99e02d26e6672fa560f01b0d39d015e086f88`.
[Browser verification](https://github.com/YuzeJ21/Stock-Analysis/actions/runs/46275097767)

The previous agent walkthrough also reached the fictional comparison, recorded
a reasoned Reviewed disposition and confirmed that reload restored Pending
review. The source of truth for active priorities is [ROADMAP.md](../../ROADMAP.md).

## Executed recovery goal

> Improve saved research-note recovery. Reproduce an interrupted append through
> the existing company-note preview and confirmation workflow. Make thesis,
> catalyst and outcome appends publish a complete CSV record and durable prior
> history. Verify disk/write failures, first publication, abrupt process exit,
> retry, duplicate rejection and concurrent saves. Reopen the resulting company
> notes through the existing loader. Preserve scope, authorization and source
> checks. Continue with internal review and recorded test results.

## Reproduced defect

The active company-note workflow uses three shared CSV append engines. A
filesystem size limit imposed during a valid thesis revision caused a partial
append. The UI returned its reload state, but the company-note loader could no
longer validate the history. The saved prefix existed alongside a truncated new
record. This is an actionable reliability defect in the normal research path.

The recovery change belongs to the three append engines and a shared publication
helper. It stages the complete prior bytes and new record in the destination
directory, synchronizes the file, publishes it by atomic replacement and
synchronizes the directory. Existing cooperative locks continue to serialize
writers within their supported filesystem environment. Hosted replicas and
filesystem guarantees require verification in their actual topology.

Local integration passed 507 checks with one existing dateutil warning. The new
publication regressions cover real file-size limits, encoding and write errors,
file and directory synchronization, forced process termination and concurrent
writers. Legacy CSVs missing a final record separator also retain the exact
note-size budget. Internal code review found no remaining material issue.
Current-revision browser verification is recorded with the review branch.

## Following stages

| Priority | Outcome | Acceptance |
| --- | --- | --- |
| P0 implemented | Saved-note recovery | Prior history loads after an interrupted append. Successful saves reopen exactly, retries and duplicates remain controlled, and concurrent writers preserve both records. |
| P1 | Internal release review | Assess the final changed files and their verification, then integrate the reviewed candidate when authorized. |
| P1 | Owner-only hosted trial | Once an exact host, operator and allowed source scope are supplied, verify identity, isolation, audited replay, retention and recovery there. |
| P2 | Source-method expansion | Revisit one supported method when its missing source evidence becomes available. |
| Deferred | External participant evaluation | Resume at the owner's request. Existing protocols remain available. |
