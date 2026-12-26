"""One Local Research Monitor refresh per explicit invocation. Never installs a scheduler."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import os
import sys

from src.holdings_benchmarks import BENCHMARK_TICKERS
from src.holdings_price_refresh import check_funds
from src.online_research_context_store import PROJECT_ROOT
from src.online_sec_receipt import usable_sec_identification
from src.personal_filing_check import daily_check_summary, incomplete_issuer_scope, refresh_tracked
from src.personal_refresh_store import RefreshConflict, load_refresh, save_refresh
from src.personal_research_list import load_research_list


def _today():
    return datetime.now(timezone.utc).date()


def _check_benchmarks(tickers, project_root, company_results=()):
    lines, pending, complete = check_funds(tickers, profile_key="local", project_root=project_root,
                                           today=_today(), company_results=company_results)
    for line in lines:
        print(line)
    if pending:
        selection = "both" if len(pending) > 1 else pending[0]
        print(f"Retry funds when available with --benchmarks-only {selection}")
    return complete


def _summary(results):
    """Report outcomes at check time, without disclosing issuer identities or prices to scheduler logs."""
    complete = True
    for provider, key in (("SEC filings", "filing_status"), ("Yahoo closes", "price_status")):
        counts = Counter(row["_history"][-1][key] for row in results)
        complete &= counts["checked"] == len(results)
        print(f"{provider} at last check · {counts['checked']} verified · {counts['stale']} older · "
              f"{counts['unavailable']} unavailable · {counts['not_attempted']} deferred")
    retry_count = len(incomplete_issuer_scope(results))
    if retry_count:
        print(f"Retry eligible now · {retry_count} of {len(results)} companies with incomplete checks or older closes.")
    return complete and not retry_count


def main(argv=None, *, project_root=PROJECT_ROOT):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--refresh", action="store_true", help="Check the tracked list and save private Monitor results.")
    actions.add_argument("--refresh-with-benchmarks", action="store_true",
                         help="Check the tracked list, then check SPY and QQQ as in Portfolio Overview.")
    actions.add_argument("--benchmarks-only", choices=(*BENCHMARK_TICKERS, "both"),
                         help="Check only the selected funds. Company history stays unchanged.")
    actions.add_argument("--retry-incomplete", action="store_true",
                         help="Recheck only companies with failed or deferred sources or older closes.")
    args = parser.parse_args(argv)
    try:
        tracked = load_research_list("local", project_root=project_root)
        revision, previous = load_refresh("local", tracked, project_root=project_root)
        print(f"Local Research · {len(tracked)} tracked")
        if not tracked:
            return 0
        if args.benchmarks_only:
            tickers = BENCHMARK_TICKERS if args.benchmarks_only == "both" else (args.benchmarks_only,)
            return 0 if _check_benchmarks(tickers, project_root) else 1
        if not (args.refresh or args.refresh_with_benchmarks or args.retry_incomplete):
            if previous and previous[0]["_history"]:
                _summary(previous)
                for line in daily_check_summary(previous):
                    print(line)
            else:
                print("No checks saved.")
            return 0
        attempts = previous if previous and previous[0]["_history"] else ()
        retry_scope = incomplete_issuer_scope(attempts) if args.retry_incomplete else None
        if retry_scope == set():
            print("No incomplete checks to retry.")
            return 0
        contact = os.environ.get("SEC_USER_AGENT", "")
        if not usable_sec_identification(contact):
            print("Provide SEC_USER_AGENT as a single line of printable Latin-1 text to check sources.", file=sys.stderr)
            return 2
        results = refresh_tracked(tracked, previous or (), profile_key="local", project_root=project_root,
                                  user_agent=contact, retry_scope=retry_scope)
        save_refresh("local", tracked, results, project_root=project_root, revision=revision)
        companies_ok = _summary(results)
        funds_ok = not args.refresh_with_benchmarks or _check_benchmarks(BENCHMARK_TICKERS, project_root, results)
        return 0 if companies_ok and funds_ok else 1
    except RefreshConflict:
        print("The tracked list or its checks changed. Reopen Monitor before retrying.", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("The private Monitor profile or its saved checks could not be verified or updated.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
