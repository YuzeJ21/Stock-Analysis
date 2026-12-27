# Local Research backup and recovery

This procedure protects the owner's Mac workspace. Use the **Local Research**
profile and keep the backup on storage the owner controls.

## Make a private backup

1. Choose an existing encrypted local volume or encrypted disk image that the
   owner can unlock and recover. Verify the destination in the Mac's storage
   controls before writing. Use separate physical storage if the backup must
   survive loss of the Mac's disk. Keep unlock credentials in the owner's
   existing security mechanism.
2. Pause refreshes, saves, and edits while taking the copy. Keep a compatible
   copy of the personal app or record how to recover that exact version. A Git
   revision alone does not include ignored data or uncommitted app changes.
3. From the personal app checkout, replace the example destination below
   with a new folder name on the encrypted volume. The parent folder must
   exist outside the checkout. The command creates the final directory and
   refuses to overwrite any existing destination.

   ```bash
   python3 -B -m src.local_profile_recovery --root . --backup-to "/path/to/new-backup"
   ```

   The command copies only the following private directories. It rejects
   linked files and special entries, sets owner-only permissions, and verifies
   the result against the source before and after copying. It does not encrypt
   files or determine whether the destination is on a separate physical disk.

   | Path | Contents |
   | --- | --- |
   | `data/local` | Local financial inputs, readiness files, and any legacy research ledgers |
   | `outputs/local` | Local outputs, tracked issuers, saved Workbench snapshots, issuer notes, SEC receipts, and exact-pair review decisions |

4. On success, keep the printed fingerprint, backup date and app version
   with the encrypted copy. After a failed or interrupted command, treat any
   remaining folder as incomplete and retry with a new destination. To check
   a completed backup later, use the fingerprint saved at backup time.

   ```bash
   python3 -B -m src.local_profile_recovery --source-root . --root "/path/to/new-backup" --expected-sha256 "<recorded fingerprint>"
   ```

   Run this check from the original checkout. With `--source-root .`, the
   check rejects a copy inside the original checkout, an alias to the original,
   or hard-linked files. A separate copy on the same disk still shares the
   risk of disk failure.

## Rehearse recovery away from the live workspace

1. Prepare a separate compatible checkout and restore the two directories
   into that checkout only. Preserve the current owner's access, with `0700`
   for private directories and `0600` for private files. From the app checkout,
   verify the restored profile against the recorded fingerprint. The command
   also checks the ownership and permissions of the restored private directories
   and files. Check the destination's encryption separately in Mac storage controls.

   ```bash
   python3 -B -m src.local_profile_recovery --source-root . --root "/path/to/restored-checkout" --expected-sha256 "<recorded fingerprint>" --verify-restore
   ```

   If the original checkout is unavailable during recovery, omit
   `--source-root .` and keep the recorded fingerprint and `--verify-restore`.
   The check can then verify the restored contents and permissions only.

   If the backup should contain a position sheet, add `--verify-positions` to
   the restore command. This opens the dated versions through Monitor's reader,
   checks that the current positions match the tracked issuers and reopens
   any saved Monitor checks for that list. This includes split dates and filing
   restrictions retained after a watchlist edit. A profile without saved checks
   can pass. An unreadable cache or one for different issuers fails the check.
   The check also opens each saved SPY and QQQ history, including external
   imports and histories with only a split restriction. Missing histories are
   optional. A damaged file or a record for the wrong fund fails verification,
   even when its bytes match the backup. Expired prices can pass the integrity
   check and still be unavailable for a current comparison.

   Saved KPI choices, operating measures, earnings dates, personal quarterly expectations, guidance,
   valuation assumptions and portfolio review progress are optional. Each existing file must open
   in the app's reader. Each linked forecast must still resolve to its exact operating target
   as recorded before the forecast was locked. Entries for previously held issuers
   can remain in the backup.

   The command verifies the fingerprint again and reports counts of position
   versions and saved benchmark histories without printing holdings or prices.
   A missing or unreadable sheet, a mismatched current position or a concurrent
   change also fails the check.
   Older saves can include removed issuers. A provisional sheet remains
   provisional. No provider request is made.

   If Monitor cannot verify an existing history, it withholds portfolio
   prices, statement comparisons and filing-based valuations. A fresh quote
   alone cannot establish which splits or amendments the history contained.
   Open **Portfolio review → Thesis** for saved research while you verify
   the recovery copy.

2. From the separate checkout, use its configured Python to run
   `python3 -B scripts/launch_personal_dashboard.py --foreground --no-open`.
   Open the reported loopback URL and confirm the profile is **Local Research**.
   Keep the original workspace untouched while testing.
3. In Discover or Monitor, open a tracked issuer with saved research. Verify
   the exact snapshot and its dates and evidence scope. Open its notes and an
   exact filing pair or review decision when present. Keep the rehearsal
   offline by using saved-evidence controls and leaving live source checks
   untouched. Record which genuine stores were empty. A disposable fixture
   can test those flows separately.
4. Record the result and the time needed to recover. Close the disposable
   instance and remove the temporary copy when finished. If an encrypted
   destination and owner recovery cannot be verified, keep any rehearsal
   copy temporary and record that a durable backup is still pending.
