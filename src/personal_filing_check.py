"""Explicit SEC filing metadata checks for issuers in the local research list."""

from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_company_identity import _mode_reason, match_current_price_listing, present_sec_company_profile
from src.online_company_prices import fetch_online_company_prices
from src.online_filing_context import _CURRENT_FORMS, build_filing_inventory, same_filing_metadata
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, PROJECT_ROOT, list_research_contexts
from src.online_sec_receipt import fetch_sec_json_receipt
from src.personal_research_list import (
    CurrentReport, FilingSource, FilingUpdates, MAX_TRACKED_ISSUERS, SavedFilingInventory, latest_saved_filing_inventory,
    personal_research_list_enabled,
)
from src.personal_refresh_store import (
    HISTORY_LIMIT, RefreshConflict, dated_price, load_refresh, quote_evidence, record_attempt, save_refresh, split_boundary,
)
from src.sec_research_review import compare_reviews, list_reviews
from src.source_request_status import source_request_message


_CURRENT_REPORTS_LIMIT = 5
_TEMPORARY_FAILURES = {"rate_limited", "timed_out", "service_unavailable", "connection_interrupted"}
_FILING_STATES = {
    "same_as_saved": "Matches saved filing",
    "same_as_annual_review": "Matches the filing in a saved annual review",
    "metadata_changed": "Same accession with different filing metadata",
    "newer_than_saved": "Newer filing than saved",
    "different_from_saved": "Filing differs and its order could not be verified",
    "baseline_missing": "No saved SEC submissions filing to compare",
    "baseline_held": "Saved SEC submissions contain conflicting latest filing records",
    "not_found": "No filing of this type in the SEC response",
    "ambiguous": "The SEC response contains conflicting records for the latest filing",
}
_REPORT_STATES = {
    "previously_saved": "Previously saved",
    "metadata_changed": "Metadata differs from saved filing",
    "filed_since_saved": "Accepted after saved observation",
    "absent_from_saved": "Absent from saved observation",
    "baseline_missing": "No saved SEC submissions observation",
}
_INVENTORY_HOLD_MESSAGES = {
    "submissions_identity_mismatch": "SEC submissions did not match this issuer’s CIK.",
    "submissions_ticker_mismatch": "SEC submissions did not match this issuer’s tracked ticker.",
    "latest_filing_document_metadata_unavailable": (
        "The SEC response lacks a verifiable primary document for the latest annual or quarterly filing."
    ),
    "filing_metadata_schema_invalid": "The SEC filing metadata could not be read in the expected format.",
    "filing_metadata_invalid": "The SEC filing metadata did not pass verification.",
}


def _compare_filing(kind, current, saved, *, observed_filings, saved_filings):
    if current is None:
        status = "ambiguous" if observed_filings else "not_found"
    elif saved is None:
        status = "baseline_held" if saved_filings else "baseline_missing"
    elif same_filing_metadata(current, saved):
        status = "same_as_saved"
    elif current["accession"] == saved["accession"]:
        status = "metadata_changed"
    elif (current["period_end"] >= saved["period_end"]
          and _utc_timestamp(current["accepted_at"]) > _utc_timestamp(saved["accepted_at"])):
        status = "newer_than_saved"
    else:
        status = "different_from_saved"
    return dict(kind=kind, status=status, current=current, saved=saved)


def _matches_saved_annual_review(root, profile_key, ticker, cik, anchor):
    """Match a filing identity without using review metadata as a submissions cutoff."""
    expected = (cik, anchor["accession"], anchor["form"], anchor["period_end"], anchor["filed"])
    for review in reversed(list_reviews(root, profile_key, ticker)):
        identity = tuple(review[key] for key in ("sec_cik", "accession", "form", "period_end", "filing_date"))
        if identity == expected and compare_reviews(None, review)["status"] != "withheld":
            return True
    return False


def _recent_current_reports(inventory, saved):
    by_accession = {}
    periodic = {anchor["accession"] for source in (inventory, saved) if source
                for anchors in source["periods"].values() for anchor in anchors}
    periodic.update(gap["accession"] for source in (inventory, saved) if source
                    for gap in source.get("metadata_gaps", ()) if gap["form"] not in _CURRENT_FORMS)
    withheld = {gap["accession"] for gap in inventory.get("metadata_gaps", ()) if gap["form"] in _CURRENT_FORMS}
    for anchor in inventory["earnings_reports"]:
        accession = anchor["accession"]
        if accession in periodic or (accession in by_accession
                                     and not same_filing_metadata(by_accession[accession], anchor)):
            withheld.add(accession)
        by_accession[accession] = anchor

    saved_reports = {}
    if saved is not None:
        for anchor in saved["earnings_reports"]:
            saved_reports.setdefault(anchor["accession"], []).append(anchor)
        for gap in saved.get("metadata_gaps", ()):
            if gap["form"] in _CURRENT_FORMS:
                saved_reports.setdefault(gap["accession"], []).append(gap)
    saved_at = _utc_timestamp(saved["observed_at"]) if saved else None
    results_filings = {
        trigger["anchor"]["accession"] for trigger in inventory["review_triggers"]
        if trigger["trigger_type"] == "reported_earnings_filing" and trigger["anchor"]["form"] in {"8-K", "8-K/A"}
    }
    anchors = (anchor for accession, anchor in by_accession.items() if accession not in withheld)
    ordered = sorted(anchors, key=lambda anchor: (_utc_timestamp(anchor["accepted_at"]), anchor["accession"]),
                     reverse=True)
    reports = []
    for anchor in ordered[:_CURRENT_REPORTS_LIMIT]:
        accession = anchor["accession"]
        earlier = saved_reports.get(accession, ())
        if saved_at is None:
            status = "baseline_missing"
        elif earlier:
            status = ("previously_saved" if all(same_filing_metadata(previous, anchor) for previous in earlier)
                      else "metadata_changed")
        elif _utc_timestamp(anchor["accepted_at"]) > saved_at:
            status = "filed_since_saved"
        else:
            status = "absent_from_saved"
        reports.append(dict(anchor=anchor, status=status, results_item=accession in results_filings))
    return reports, len(withheld)


def _check_listing_close(issuer, sec_receipt, *, fetcher, observed_at, paused, result, research=None):
    profile = present_sec_company_profile(sec_receipt, issuer.sec_cik)
    symbol = issuer.ticker.replace('.', '-')
    if (profile['status'] != 'inspection_only' or len(profile['exchanges']) != 1
            or sum(ticker.replace('.', '-') == symbol for ticker in profile['tickers']) != 1):
        return dict(message="The current SEC ticker and exchange could not be verified."), paused

    venue = profile['exchanges'][0]
    result["_current_listing"] = profile
    if paused:
        return dict(message="Price check deferred after a preceding Yahoo request failed.",
                    interrupted=paused in _TEMPORARY_FAILURES, venue=venue), paused

    result['price_attempted_at'] = _attempt_time(observed_at)
    prices = fetch_online_company_prices(issuer.ticker, fetcher=fetcher, observed_at=observed_at,
                                         include_verified_session_close=True)
    if prices['status'] != 'inspection_only':
        transport = prices.get('transport_status')
        message = source_request_message('Yahoo daily prices', transport) or {
            'price_symbol_or_security_type_mismatch': "Yahoo returned a different symbol or security type.",
            'unsupported_price_currency': "Yahoo did not return a USD price.",
            'no_completed_daily_prices': "Yahoo returned no completed daily close.",
        }.get(prices.get('reason'), "The Yahoo daily close could not be verified.")
        pause_provider = prices.get('reason') == 'price_source_unavailable' and transport != 'resource_not_found'
        return (dict(message=message, interrupted=transport in _TEMPORARY_FAILURES, venue=venue),
                (transport or 'unavailable') if pause_provider else None)

    match = match_current_price_listing(issuer.ticker, issuer.sec_cik, prices, profile)
    if match['status'] != 'matched_current_listing':
        return dict(message="Yahoo’s symbol and exchange could not be matched to the current SEC listing."), None
    quote, pending = quote_evidence(profile, prices)
    if quote is None:
        if pending:
            result["_pending_split"] = pending
        return dict(message="No completed close could be verified on the latest split basis. "
                            "Retry after the next market close."), None
    result['_quote'] = quote
    if research is not None:
        research["prices"] = prices
    return dated_price(quote, _utc_timestamp(prices["observed_at"])), None


def _load_saved_inventory(issuer, *, profile_key, project_root, as_of):
    try:
        snapshots = list_research_contexts(profile_key=profile_key, ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                                           project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
        return SavedFilingInventory(latest_saved_filing_inventory(snapshots, issuer, as_of=as_of))
    except (OSError, ValueError):
        return SavedFilingInventory(unavailable=True)


def _compare_checked_inventory(result, baseline, *, profile_key, project_root):
    inventory = result['_filing_inventory']
    saved = baseline.inventory
    unavailable = baseline.unavailable
    if saved and (saved['ticker'], saved['sec_cik']) != (result['ticker'], result['sec_cik']):
        saved, unavailable = None, True
    baseline_state = (saved['packet_digest'] if saved else None, unavailable)
    # The submissions fingerprint excludes the separate annual review store and its use policy.
    uses_review = inventory['latest']['annual'] is not None and (not saved or not saved['periods']['annual'])
    if not uses_review and result.get('_saved_baseline') == baseline_state:
        return result

    message = 'The saved SEC submissions inventory could not be verified.' if unavailable else None
    reports, withheld = _recent_current_reports(inventory, saved)
    filings = []
    for kind, anchor in inventory['latest'].items():
        row = _compare_filing(kind, anchor, saved['latest'][kind] if saved else None,
            observed_filings=inventory['periods'][kind], saved_filings=saved['periods'][kind] if saved else ())
        if kind == 'annual' and row['status'] == 'baseline_missing':
            try:
                same_review = _matches_saved_annual_review(PROJECT_ROOT if project_root is None else project_root,
                    profile_key, result['ticker'], result['sec_cik'], anchor)
            except (OSError, ValueError):
                message = message or 'Saved annual filing reviews could not be verified.'
            else:
                if same_review:
                    row['status'] = 'same_as_annual_review'
        filings.append(row)
    return dict(result, message=message, current_reports=reports, current_reports_withheld=withheld,
                filings=filings, _saved_baseline=baseline_state)


def _attempt_time(observed_at):
    return (observed_at or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_latest_sec_filings(tracked, *, profile_key, user_agent, project_root=None, fetcher=None,
                            observed_at=None, include_prices=False, price_fetcher=None, saved_inventories=None,
                            retry_scope=None, research_sources=None):
    """Check filings and optionally match dated closes using one SEC response per issuer."""
    if not personal_research_list_enabled(profile_key) or _mode_reason("research"):
        raise ValueError("Live filing checks require the local personal research profile")
    if len(tracked) > MAX_TRACKED_ISSUERS:
        raise ValueError("The filing check exceeds the local research list limit")
    results = []
    source_paused = None
    prices_paused = None
    symbols = Counter(issuer.ticker.replace('.', '-') for issuer in tracked) if include_prices else {}
    for issuer in tracked:
        ticker, cik = issuer.ticker, issuer.sec_cik
        # Keep duplicate-price-symbol checks scoped to the whole list during a partial retry.
        if retry_scope is not None and (ticker, cik) not in retry_scope:
            continue
        now = observed_at or datetime.now(timezone.utc)
        result = dict(ticker=ticker, sec_cik=cik, status="unavailable", message=None,
                      attempted_at=_attempt_time(now),
                      observed_at=None, source_url=None, filings=[], current_reports=[], current_reports_withheld=0)
        if include_prices:
            result['price'] = dict(message="Price check deferred because the current SEC listing was unavailable.")
        results.append(result)
        if source_paused:
            result.update(status="not_attempted", message="Deferred after the preceding SEC request could not complete.",
                          filings_interrupted=source_paused in _TEMPORARY_FAILURES)
            continue

        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        # Only the combined portfolio action needs the full source for Workbench.
        # Keep it out of Monitor rows, session state and the persisted cache.
        research = research_sources.get((ticker, cik)) if research_sources is not None else None
        options = {}
        if research is not None:
            from src.sec_exact_filing import MAX_BANK_SCOPE_RAW_BYTES
            options = dict(retain_raw=True, max_retained_raw_bytes=MAX_BANK_SCOPE_RAW_BYTES)
        receipt = fetch_sec_json_receipt(url, user_agent=user_agent, fetcher=fetcher, observed_at=now, **options)
        if receipt["status"] != "ready":
            reason = receipt.get("reason")
            transport = receipt.get("transport_status")
            if reason == "sec_user_agent_required":
                result["message"] = "Enter SEC request identification and try again."
            elif transport == "resource_not_found":
                result["message"] = "The SEC submissions resource for this issuer is unavailable."
            else:
                result["message"] = (source_request_message("SEC", transport)
                                     or "The SEC submissions response could not be verified.")
            result['filings_interrupted'] = transport in _TEMPORARY_FAILURES
            if (reason == "sec_user_agent_required"
                    or (reason == "sec_receipt_unavailable" and transport != "resource_not_found")):
                source_paused = transport or reason
                if research_sources is not None:
                    research_sources.clear()  # Do not start further SEC work on this click.
            continue

        if include_prices:
            if symbols[ticker.replace('.', '-')] > 1:
                result['price'] = dict(message="Multiple tracked issuers share this price-provider symbol.")
            else:
                result['price'], prices_paused = _check_listing_close(
                    issuer, receipt, fetcher=price_fetcher, observed_at=observed_at, paused=prices_paused,
                    result=result, research=research)
                if prices_paused:
                    result["_price_provider_paused"] = True

        inventory = build_filing_inventory(receipt, ticker=ticker, expected_cik=cik, as_of=now)
        if inventory["status"] != "inspection_only":
            result["message"] = _INVENTORY_HOLD_MESSAGES.get(
                inventory["reason"], "The response did not establish a verified filing inventory for this issuer.")
            continue

        baseline = (saved_inventories[(ticker, cik)] if saved_inventories is not None else
                    _load_saved_inventory(issuer, profile_key=profile_key, project_root=project_root, as_of=now))
        result.update(status="checked", observed_at=inventory["observed_at"], source_url=url,
                      _filing_inventory=inventory)
        if research is not None:
            research["submissions"] = receipt
        results[-1] = _compare_checked_inventory(result, baseline, profile_key=profile_key, project_root=project_root)
    return results


def _retain_previous_checks(results, previous_results):
    previous_by_issuer = {(row['ticker'], row['sec_cik']): row for row in previous_results}
    for result in results:
        previous = previous_by_issuer.get((result['ticker'], result['sec_cik']))
        if previous is None:
            continue
        if result.get('filings_interrupted'):
            prior_filings = previous.get('previous_filings')
            if prior_filings is None and previous['status'] == 'checked':
                # A cold refresh loads the validated inventory before Monitor builds its comparison rows.
                inventory = previous['_filing_inventory']
                anchors = {kind: anchor for kind, anchor in inventory['latest'].items() if anchor}
                if anchors:
                    prior_filings = dict(anchors=anchors, observed_at=inventory['observed_at'])
            if prior_filings:
                result['previous_filings'] = prior_filings

        price = result.get('price', {})
        if price.get('interrupted'):
            prior_close = previous.get('previous_price') or previous.get('price', {})
            if 'date' in prior_close and prior_close.get('venue') == price['venue']:
                result['previous_price'] = prior_close


def _close_needs_refresh(price, today):
    """Reassess a cached session without changing the outcome recorded at check time."""
    day = _iso_date(price.get("date"))
    return day is None or price.get("stale", False) or not 0 <= (today - day).days <= CURRENT_MAX_AGE_DAYS


def _dated_close(price):
    # Sessions opened before close amounts were available still have a verified date.
    close = price.get('close')
    if close is None:
        return price['date']
    amount = f"{close:,.2f}" if close >= 1 else f"{close:.5g}"
    return f"USD {amount} · {price['date']}"


def _overview_row(result, today):
    price = result.get('price', {})
    prior_close = result.get('previous_price')
    if 'date' in price:
        close = _dated_close(price) + (" · Older" if _close_needs_refresh(price, today) else "")
    elif prior_close:
        label = "Older · Previous check" if _close_needs_refresh(prior_close, today) else "Last verified"
        close = f"{_dated_close(prior_close)} · {label}"
    else:
        close = 'Unavailable'
    summary = {'Company': f"{result['ticker']} · {result['sec_cik']}", 'Yahoo close': close}
    by_kind = {row['kind']: row for row in result['filings']}
    prior_filings = result.get('previous_filings', {}).get('anchors', {})
    for kind in ('annual', 'quarterly'):
        filing = by_kind.get(kind, {})
        if filing.get('current'):
            value = filing['current']['filed']
        elif kind in prior_filings:
            value = f"{prior_filings[kind]['filed']} · Last verified"
        else:
            value = {'not_found': 'None found', 'ambiguous': 'Held'}.get(filing.get('status'), 'Unavailable')
        summary[f'{kind.capitalize()} filed'] = value
    return summary


def _render_refresh_details(st, result, today):
    st.markdown(f"**{result['ticker']}** · SEC CIK {result['sec_cik']}")
    price = result.get('price', {})
    prior_close = result.get('previous_price')
    if 'date' in price:
        label = "Older Yahoo close" if _close_needs_refresh(price, today) else "Yahoo completed close"
        st.markdown(f"[{label}]({price['source_url']}) dated {price['date']}")
        st.caption(f"Price observed {price['observed_at']} (UTC) · SEC ticker and exchange matched")
    elif prior_close:
        label = "Older Yahoo close from previous check" if _close_needs_refresh(prior_close, today) else "Last verified Yahoo close"
        st.markdown(f"[{label}]({prior_close['source_url']}) dated {prior_close['date']}")
        st.caption(f"Previous price observation {prior_close['observed_at']} (UTC)")

    prior_filings = result.get('previous_filings')
    if prior_filings:
        st.caption(f"Previous SEC filing observation {prior_filings['observed_at']} (UTC)")
        for anchor in prior_filings['anchors'].values():
            st.markdown(f"Last verified [{anchor['form']} · {anchor['accession']}]({anchor['source_url']})"
                        f" · filed {anchor['filed']} · period ended {anchor['period_end']}")
    if result['status'] != 'checked':
        return
    st.caption(f"SEC filings observed {result['observed_at']} (UTC)")
    for row in result['filings']:
        st.markdown(f"**{row['kind'].capitalize()}** · {_FILING_STATES[row['status']]}")
        for label, field in (("Observed", "current"), ("Saved", "saved")):
            anchor = row[field]
            if not isinstance(anchor, Mapping) or field == 'saved' and row['status'] == 'same_as_saved':
                continue
            st.markdown(f"{label} [{anchor['form']} · {anchor['accession']}]({anchor['source_url']})"
                        f" · filed {anchor['filed']} · period ended {anchor['period_end']}")
    st.markdown("**Recent current reports**")
    if not result['current_reports']:
        st.caption("The SEC response contained no current reports with a verified document link.")
    elif len(result['current_reports']) == _CURRENT_REPORTS_LIMIT:
        st.caption(f"Showing the {_CURRENT_REPORTS_LIMIT} most recent reports with verified document links.")
    for report in result['current_reports']:
        anchor = report['anchor']
        label = " · Results of operations (Item 2.02)" if report['results_item'] else ""
        st.markdown(f"[{anchor['form']} · {anchor['accession']}]({anchor['source_url']})"
                    f" · filed {anchor['filed']}{label} · {_REPORT_STATES[report['status']]}")
        if anchor['report_date']:
            st.caption(f"Report date {anchor['report_date']}")
    withheld = result['current_reports_withheld']
    if withheld:
        st.caption(f"Current reports with missing or conflicting document metadata were withheld ({withheld}).")


def clear_latest_sec_filing_check(session_state, profile_key):
    session_state.pop(f"personal-sec-filings:{profile_key}", None)
    session_state.pop(f"personal-sec-filings:{profile_key}:request", None)
    session_state.pop(f"personal-sec-filings:{profile_key}:unverified", None)


def _filing_updates(result):
    """Surface verified changes without treating a current report as a financial period."""
    anchors = (row['current'] for row in result['filings']
               if row['kind'] in {'annual', 'quarterly'} and row['status'] == 'newer_than_saved')
    ordered = sorted(anchors, key=lambda anchor: (_utc_timestamp(anchor['accepted_at']), anchor['accession']),
                     reverse=True)
    periodic = tuple(FilingSource(anchor['accession'], anchor['form'], anchor['period_end'], anchor['filed'],
                                  result['observed_at'], anchor['source_url']) for anchor in ordered)
    reports = tuple(CurrentReport(row['anchor']['form'], row['anchor']['filed'], result['observed_at'],
                                  row['anchor']['source_url'], row['results_item'])
                    for row in result['current_reports'] if row['status'] == 'filed_since_saved')
    return FilingUpdates(periodic, reports)


def filing_comparison_gaps(row):
    """Describe unresolved comparisons without exposing raw provider messages."""
    reasons = []
    if row.get("message"):
        reasons.append("Saved filing evidence could not be verified")
    for filing in row.get("filings", ()):
        status = filing["status"]
        if (status in {"ambiguous", "baseline_held", "baseline_missing", "metadata_changed", "different_from_saved"}
                or (status == "not_found" and filing.get("saved"))):
            kind = {"annual": "Annual", "quarterly": "Quarterly"}.get(filing.get("kind"), "Periodic")
            reasons.append(f"{kind} · {_FILING_STATES[status]}")
    if row.get("current_reports_withheld"):
        reasons.append("Current reports · Missing or conflicting document details")
    for report in row.get("current_reports", ()):
        if report["status"] in {"metadata_changed", "absent_from_saved"}:
            reasons.append("Current reports · " + _REPORT_STATES[report["status"]])
    return tuple(dict.fromkeys(reasons))


def _last_verified_price(history):
    """Only a timely close counts as a success in the retained check history."""
    return next((entry["price_success_at"] for entry in reversed(history) if entry["price_status"] == "checked"), None)


def latest_refresh_status(session_state, profile_key):
    """Private dashboard summary. Only a currently eligible or explicitly retained quote can appear."""
    if not personal_research_list_enabled(profile_key) or _mode_reason("research"):
        return {}
    key = f"personal-sec-filings:{profile_key}"
    stored = session_state[key] if key in session_state else None
    if not stored:
        return {}
    statuses = {}
    today = datetime.now(timezone.utc).date()
    for row in stored[1]:
        if not row.get("_history"):
            continue
        status = dict(row["_history"][-1])
        status["price_success_at"] = _last_verified_price(row["_history"])
        status["original_price_status"] = status["price_status"]
        if status["filing_status"] == "checked":
            status["filing_comparison_incomplete"] = bool(filing_comparison_gaps(row))
        price = row.get("previous_price") or row.get("price", {})
        if status["price_status"] == "checked" and _close_needs_refresh(price, today):
            status["price_status"] = "stale"
        closes = ()
        if "date" in price:
            quote = row["_last_quote"]
            closes = tuple((item["date"], item["close"]) for item in quote["prices"]["bars"])
            if "last_split" in quote:
                status["last_split"] = quote["last_split"]
        elif boundary := split_boundary(row):
            # Setup must still flag a known split when no price can be displayed.
            status["split_review_date"] = boundary
        status.update(close=price.get("close"), close_date=price.get("date"), price_url=price.get("source_url"),
                      price_source="Yahoo", currency="USD", closes=closes, filing_message=row["message"])
        statuses[row["ticker"], row["sec_cik"]] = status
    return statuses


def _review_cached_filings(results, tracked, profile_key, project_root, saved_inventories):
    by_issuer = {(item.ticker, item.sec_cik): item for item in tracked}
    for index, row in enumerate(results):
        if row["status"] != "checked":
            continue
        scope = row["ticker"], row["sec_cik"]
        baseline = (saved_inventories[scope] if saved_inventories is not None else
                    _load_saved_inventory(by_issuer[scope], profile_key=profile_key,
                                          project_root=project_root, as_of=datetime.now(timezone.utc)))
        results[index] = _compare_checked_inventory(row, baseline, profile_key=profile_key, project_root=project_root)


def incomplete_issuer_scope(results, *, today=None):
    """Include older saves without split evidence. An explicit null means the check found no split."""
    today = today or datetime.now(timezone.utc).date()
    return {(row["ticker"], row["sec_cik"]) for row in results
            if row["status"] != "checked" or _close_needs_refresh(row.get("price", {}), today)
            or (row.get("_last_quote") is not None and "last_split" not in row["_last_quote"])}


def refresh_tracked(tracked, previous, *, profile_key, project_root, user_agent, saved_inventories=None,
                    retry_scope=None, research_sources=None):
    """Run one explicit check. Leave unselected issuers and their source timestamps alone."""
    checked = check_latest_sec_filings(tracked, profile_key=profile_key, user_agent=user_agent,
        project_root=project_root, include_prices=True, saved_inventories=saved_inventories, retry_scope=retry_scope,
        research_sources=research_sources)
    _retain_previous_checks(checked, previous)
    by_issuer = {(row["ticker"], row["sec_cik"]): row for row in previous}
    for row in checked:
        identity = row["ticker"], row["sec_cik"]
        record_attempt(row, by_issuer.get(identity, {}))
        if research_sources is not None and identity in research_sources and not row.get("_quote"):
            # A delayed or pre-split close can be rejected only after seeing history.
            research_sources[identity].pop("prices", None)
        by_issuer[identity] = row
    return [by_issuer[issuer.ticker, issuer.sec_cik] for issuer in tracked]


def _source_check_caption(label, statuses):
    """Use the provider outcome at check time, independent of today's observation age."""
    counts = Counter(statuses)
    attempted = counts["checked"] + counts["stale"] + counts["unavailable"]
    rate = f"{counts['checked'] / attempted:.2%}" if attempted else "No attempts"
    return (f"{label} · {rate} · {counts['checked']} verified of {attempted} attempted · "
            f"{counts['stale']} older · {counts['unavailable']} unavailable · "
            f"{counts['not_attempted']} deferred")


def daily_check_summary(results):
    """Return aggregate counts only for the private command."""
    return _daily_check_report(results)[0]


def _daily_check_report(results):
    """Score first checks and compare the final attempts on the same ten Eastern dates."""
    eastern = ZoneInfo("America/Toronto")
    by_company = []
    dates = set()
    for row in results:
        history = row["_history"]
        grouped = {}
        for entry in history:
            day = _utc_timestamp(entry["last_attempt_at"]).astimezone(eastern).date()
            grouped.setdefault(day, []).append(entry)
        dates.update(grouped)
        if len(history) == HISTORY_LIMIT:
            # At the retention boundary a retry may have displaced the original check.
            grouped.pop(min(grouped))
        by_company.append((row.get("ticker"), grouped))
    if not dates:
        return (), []
    days = sorted(dates)[-10:]
    period = str(days[0]) if len(days) == 1 else f"{days[0]} to {days[-1]}"
    slots = 10 * len(by_company)
    target = (95 * slots + 99) // 100
    lines = [f"Daily checks · {len(days)}/10 days · {period} ET · First check per company per day. "
             f"The 95% target requires at least {target} of {slots} verified per source."]
    sources = (("SEC filings", "filing_status"), ("Yahoo close", "price_status"))
    names = {"checked": "Verified", "unavailable": "Unavailable", "stale": "Older", "not_attempted": "Deferred"}
    checks = [(day, ticker, group.get(day, ())) for day in reversed(days) for ticker, group in by_company]
    retries = []
    for day, ticker, entries in checks:
        if len(entries) > 1:
            detail = {"Date (ET)": str(day), "Company": ticker, "Retries": len(entries) - 1}
            for label, field in sources:
                detail[label] = f"{names[entries[0][field]]} → {names[entries[-1][field]]}"
            retries.append(detail)
    for label, field in sources:
        counts = Counter(entries[0][field] if entries else "missing" for _, _, entries in checks)
        attempted = counts["checked"] + counts["stale"] + counts["unavailable"]
        verdict = "Collecting"
        if attempted == slots:
            verdict = "Target met" if counts["checked"] >= target else "Below target"
        outcomes = ""
        if retries:
            pairs = [(entries[0][field], entries[-1][field]) for _, _, entries in checks if len(entries) > 1]
            recovered = sum(first != "checked" and last == "checked" for first, last in pairs)
            incomplete = sum(last != "checked" for _, last in pairs)
            outcomes = f" · {recovered} recovered on retry · {incomplete} incomplete after retry"
        lines.append(f"{label} · {verdict} · {counts['checked']} verified of {attempted} attempted · "
                     f"{counts['stale']} older · {counts['unavailable']} unavailable · "
                     f"{counts['not_attempted']} deferred · {counts['missing']} missing{outcomes}")
    return tuple(lines), retries


def _render_history(st, results, profile_key):
    attempts = [
        {"Company": row["ticker"], "Check (UTC)": entry["last_attempt_at"],
         "SEC filings": entry["filing_status"].replace("_", " ").capitalize(),
         "Yahoo close": entry["price_status"].replace("_", " ").capitalize(),
         "Details": " · ".join(filter(None, (entry["filing_message"], entry["price_message"])))}
        for row in results for entry in row["_history"]
    ]
    if attempts:
        st.caption(f"Last check · {max(item['Check (UTC)'] for item in attempts)} (UTC). "
                   "Opening Monitor makes no new requests.")
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        older = [row["ticker"] for row in results
                 if row.get("observed_at") and _utc_timestamp(row["observed_at"]) < cutoff]
        if older:
            st.caption(f"SEC checks older than 24 hours · {', '.join(older)}. Refresh to look for newer filings.")
        with st.expander("Recent refresh attempts", key=f"monitor-history:{profile_key}", on_change="rerun") as history:
            if history.open:
                summary, retries = _daily_check_report(results)
                for line in summary:
                    st.caption(line)
                st.caption("A day counts when a company was checked. Missing means the first check is absent "
                           "or may have fallen outside history. Deferred and missing checks leave the target open.")
                if retries:
                    st.caption("Same-day retries · First → last result per company and Eastern date. "
                               "Only the first result counts toward the daily target.")
                    st.dataframe(retries, hide_index=True)
                st.caption(f"Latest {HISTORY_LIMIT} checks per company, including retries. The daily 95% target excludes retries. "
                           "Only results verified at check time count as successes. Older and unavailable results "
                           "count as attempts. Deferred checks are excluded.")
                for label, field in (("SEC filings", "filing_status"), ("Yahoo close", "price_status")):
                    statuses = (entry[field] for row in results for entry in row["_history"])
                    st.caption(_source_check_caption(label, statuses))
                st.dataframe(sorted(attempts, key=lambda row: row["Check (UTC)"], reverse=True), hide_index=True)
                for row in results:
                    source = row["_history"][-1]
                    for source_key, label in (("filing", "SEC filings"), ("price", "Yahoo close")):
                        checked = source[source_key + "_attempt_at"] or "None"
                        verified = (source["filing_success_at"] if source_key == "filing"
                                    else _last_verified_price(row["_history"]))
                        success = verified or "None in retained history"
                        st.caption(f"{row['ticker']} · {label} · Last attempted {checked} · Last verified {success}")


def render_latest_sec_filing_check(st, tracked, *, profile_key, project_root, saved_inventories=None):
    """Render explicit refresh results and reconcile them with current saved evidence."""
    if not tracked or not personal_research_list_enabled(profile_key) or _mode_reason('research'):
        clear_latest_sec_filing_check(st.session_state, profile_key)
        return {}
    from src.online_research_tools_ui import sec_request_identification

    key = f"personal-sec-filings:{profile_key}"
    scope = tuple((entry.ticker, entry.sec_cik) for entry in tracked)
    request_key = f"{key}:request"
    # Button callbacks capture what was displayed before the click-triggered rerun.
    requested = st.session_state.pop(request_key, None)
    stored = st.session_state.get(key)
    if stored and (stored[0] != scope or len(stored) != 3):
        clear_latest_sec_filing_check(st.session_state, profile_key)
        stored = None
    revision = stored[2] if stored else None
    results = stored[1] if stored else []
    try:
        revision, reopened = load_refresh(profile_key, tracked, project_root=project_root, known_revision=revision)
    except RefreshConflict:
        clear_latest_sec_filing_check(st.session_state, profile_key)
        st.warning("The tracked list changed. Reopen Monitor before checking it again.")
        return {}
    except (OSError, ValueError):
        clear_latest_sec_filing_check(st.session_state, profile_key)
        st.session_state[f"{key}:unverified"] = scope
        st.warning("Local refresh history could not be verified. Restore the private backup to recover filing "
                   "and split checks. New checks will only appear on this screen.")
        results, revision = [], None
    else:
        st.session_state.pop(f"{key}:unverified", None)
        if reopened is not None:
            results = reopened
            clear_latest_sec_filing_check(st.session_state, profile_key)
    with st.expander("Latest filings and prices"):
        st.caption("Check SEC filing dates and completed Yahoo closes for your tracked companies. Open the Workbench to update reported figures.")
        if revision:
            st.caption("Checks are saved privately on this Mac until the tracked list changes.")
        user_agent = sec_request_identification(st, show_input=True)
        batch = (str(project_root), scope, revision[0] if revision else None)
        st.caption("Companies to check · " + ", ".join(ticker for ticker, _ in scope))
        refresh = st.button("Refresh tracked filings and prices", key=f"{key}:check",
                            on_click=st.session_state.__setitem__, args=(request_key, (batch, None)))
        restrictions_only = bool(results and not results[0].get("_history"))
        retry_scope = set() if restrictions_only else incomplete_issuer_scope(results)
        # Consume the click before drawing the control so it reflects this run's outcome.
        retry = bool(st.session_state.get(f"{key}:retry", False))
        if (refresh or retry) and (requested != (batch, retry_scope if retry else None)
                                   or (retry and not retry_scope)):
            st.warning("The companies to check changed. No requests were sent. Review the list and try again.")
            refresh = retry = False
        if (refresh or retry) and (not user_agent or not user_agent.strip() or any(c in user_agent for c in "\r\n")):
            st.warning("Enter SEC request identification to refresh. Previous checks are unchanged.")
            refresh = retry = False
        if refresh or retry:
            with st.spinner("Checking SEC filings and Yahoo closes…"):
                results = refresh_tracked(tracked, results, profile_key=profile_key, user_agent=user_agent,
                    project_root=project_root, saved_inventories=saved_inventories,
                    retry_scope=retry_scope if retry else None)
            if revision:
                try:
                    revision = save_refresh(profile_key, tracked, results, project_root=project_root, revision=revision)
                except RefreshConflict:
                    clear_latest_sec_filing_check(st.session_state, profile_key)
                    st.warning("Another check or list edit finished first. Reopen Monitor for those results.")
                    return {}
                except (OSError, ValueError):
                    # Caching this result under the old revision would make an unsaved
                    # observation the baseline for a later retry and its daily score.
                    clear_latest_sec_filing_check(st.session_state, profile_key)
                    st.session_state[f"{key}:unverified"] = scope
                    st.warning("These checks could not be saved. Reopen Monitor to verify the saved history "
                               "before checking again.")
                    return {}
        if restrictions_only and not refresh and not retry:
            st.session_state[key] = (scope, results, revision)
            st.caption("The watchlist changed. Refresh to check the new list. Earlier filing and split restrictions "
                       "still apply to companies you kept.")
            return {}
        today = datetime.now(timezone.utc).date()
        expired = [row["ticker"] for row in results if "date" in row.get("price", {})
                   and _close_needs_refresh(row["price"], today)]
        if expired:
            st.caption(f"Older closes · {', '.join(expired)}. Retry incomplete checks to update prices. "
                       f"Portfolio review requires closes within {CURRENT_MAX_AGE_DAYS} calendar days (UTC).")
        if pending := incomplete_issuer_scope(results, today=today):
            st.caption("Companies to retry · " + ", ".join(pair[0] for pair in scope if pair in pending))
            st.button("Retry incomplete checks", key=f"{key}:retry",
                      on_click=st.session_state.__setitem__, args=(request_key, (batch, pending)),
                      help="Recheck failed, deferred or older prices, missing split checks and incomplete filings. "
                           "Each price needs a new SEC listing check.")
        if results and not refresh:
            _review_cached_filings(results, tracked, profile_key, project_root, saved_inventories)
        if results:
            st.session_state[key] = (scope, results, revision)
            _render_history(st, results, profile_key)
        if not results:
            return {}
        st.table([_overview_row(result, today) for result in results], hide_index=True)
        if any('date' in row.get('price', {}) or row.get('previous_price') for row in results):
            st.caption("Prices are completed closes in USD. Their adjustment basis is unverified. "
                       "This check leaves saved price history unchanged.")
        for result in results:
            messages = (result['message'], result.get('price', {}).get('message'))
            for message in messages:
                if message:
                    st.caption(f"{result['ticker']} · {message}")
        with st.expander("Filing links and source details"):
            for result in results:
                _render_refresh_details(st, result, today)
    return {(result['ticker'], result['sec_cik']): _filing_updates(result)
            for result in results if result['status'] == 'checked'}
