"""One Local Research Monitor refresh per explicit invocation. Never installs a scheduler."""

import argparse
from collections import Counter
import os
import sys

from src.online_research_context_store import PROJECT_ROOT
from src.personal_filing_check import daily_check_summary, incomplete_issuer_scope, refresh_tracked
from src.personal_refresh_store import RefreshConflict, load_refresh, save_refresh
from src.personal_research_list import load_research_list


def _summary(results):
    """Report outcomes at check time, without disclosing issuer identities or prices to scheduler logs."""
    complete = True
    for provider, key in (("SEC filings", "filing_status"), ("Yahoo closes", "price_status")):
        counts = Counter(row["_history"][-1][key] for row in results)
        complete &= counts["checked"] == len(results)
        print(f"{provider} at last check · {counts['checked']} verified · {counts['stale']} older · "
              f"{counts['unavailable']} unavailable · {counts['not_attempted']} deferred")
    return complete


def main(argv=None, *, project_root=PROJECT_ROOT):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--refresh", action="store_true", help="Check the tracked list and save private Monitor results.")
    actions.add_argument("--retry-incomplete", action="store_true",
                         help="Recheck only companies with failed or deferred sources in the last check.")
    args = parser.parse_args(argv)
    try:
        tracked = load_research_list("local", project_root=project_root)
        revision, previous = load_refresh("local", tracked, project_root=project_root)
        print(f"Local Research · {len(tracked)} tracked")
        if not tracked:
            return 0
        if not args.refresh and not args.retry_incomplete:
            if previous:
                _summary(previous)
                for line in daily_check_summary(previous):
                    print(line)
            else:
                print("No checks saved.")
            return 0
        retry_scope = incomplete_issuer_scope(previous or ()) if args.retry_incomplete else None
        if retry_scope == set():
            print("No incomplete checks to retry.")
            return 0
        contact = os.environ.get("SEC_USER_AGENT", "")
        if not contact.strip() or any(char in contact for char in "\r\n"):
            print("Provide SEC_USER_AGENT in the local environment to check sources.", file=sys.stderr)
            return 2
        results = refresh_tracked(tracked, previous or (), profile_key="local", project_root=project_root,
                                  user_agent=contact, retry_scope=retry_scope)
        save_refresh("local", tracked, results, project_root=project_root, revision=revision)
        return 0 if _summary(results) else 1
    except RefreshConflict:
        print("The tracked list or its checks changed. Reopen Monitor before retrying.", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("The private Monitor profile or its saved checks could not be verified or updated.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
