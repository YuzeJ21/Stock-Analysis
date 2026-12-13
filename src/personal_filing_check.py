"""Explicit SEC filing metadata checks for issuers in the local research list."""

from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone

from src.company_sec_online_preview import _utc_timestamp
from src.online_company_identity import _mode_reason, match_current_price_listing, present_sec_company_profile
from src.online_company_prices import fetch_online_company_prices
from src.online_filing_context import _CURRENT_FORMS, build_filing_inventory, same_filing_metadata
from src.online_research_context_store import PROJECT_ROOT, list_research_contexts
from src.online_sec_receipt import fetch_sec_json_receipt
from src.personal_research_list import (
    CurrentReport, FilingSource, FilingUpdates, MAX_TRACKED_ISSUERS, SavedFilingInventory, latest_saved_filing_inventory,
    personal_research_list_enabled,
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
    "different_from_saved": "Different filing; ordering unverified",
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


def _check_listing_close(issuer, sec_receipt, *, fetcher, observed_at, paused):
    profile = present_sec_company_profile(sec_receipt, issuer.sec_cik)
    symbol = issuer.ticker.replace('.', '-')
    if (profile['status'] != 'inspection_only' or len(profile['exchanges']) != 1
            or sum(ticker.replace('.', '-') == symbol for ticker in profile['tickers']) != 1):
        return dict(message="The current SEC ticker and exchange could not be verified."), paused

    venue = profile['exchanges'][0]
    if paused:
        return dict(message="Price check deferred after a preceding Yahoo request failed.",
                    interrupted=paused in _TEMPORARY_FAILURES, venue=venue), paused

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
    bar = prices['bars'][-1]
    return dict(date=bar['date'], close=bar['close'], observed_at=prices['observed_at'],
                source_url=prices['source_url'], stale=prices['observation_state'] == 'stale_observation', venue=venue), None


def _load_saved_inventory(issuer, *, profile_key, project_root, as_of):
    try:
        snapshots = list_research_contexts(profile_key=profile_key, ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                                           project_root=project_root, limit=10)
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


def check_latest_sec_filings(tracked, *, profile_key, user_agent, project_root=None, fetcher=None,
                            observed_at=None, include_prices=False, price_fetcher=None, saved_inventories=None):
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
        result = dict(ticker=ticker, sec_cik=cik, status="unavailable", message=None,
                      observed_at=None, source_url=None, filings=[], current_reports=[], current_reports_withheld=0)
        if include_prices:
            result['price'] = dict(message="Price check deferred because the current SEC listing was unavailable.")
        results.append(result)
        if source_paused:
            result.update(status="not_attempted", message="Deferred after the preceding SEC request could not complete.",
                          filings_interrupted=source_paused in _TEMPORARY_FAILURES)
            continue

        now = observed_at or datetime.now(timezone.utc)
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        receipt = fetch_sec_json_receipt(url, user_agent=user_agent, fetcher=fetcher, observed_at=now)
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
            continue

        if include_prices:
            if symbols[ticker.replace('.', '-')] > 1:
                result['price'] = dict(message="Multiple tracked issuers share this price-provider symbol.")
            else:
                result['price'], prices_paused = _check_listing_close(
                    issuer, receipt, fetcher=price_fetcher, observed_at=observed_at, paused=prices_paused)

        inventory = build_filing_inventory(receipt, ticker=ticker, expected_cik=cik, as_of=now)
        if inventory["status"] != "inspection_only":
            result["message"] = _INVENTORY_HOLD_MESSAGES.get(
                inventory["reason"], "The response did not establish a verified filing inventory for this issuer.")
            continue

        baseline = (saved_inventories[(ticker, cik)] if saved_inventories is not None else
                    _load_saved_inventory(issuer, profile_key=profile_key, project_root=project_root, as_of=now))
        result.update(status="checked", observed_at=inventory["observed_at"], source_url=url,
                      _filing_inventory=inventory)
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
                anchors = {row['kind']: row['current'] for row in previous['filings'] if row['current']}
                if anchors:
                    prior_filings = dict(anchors=anchors, observed_at=previous['observed_at'])
            if prior_filings:
                result['previous_filings'] = prior_filings

        price = result.get('price', {})
        if price.get('interrupted'):
            prior_close = previous.get('previous_price') or previous.get('price', {})
            if 'date' in prior_close and prior_close.get('venue') == price['venue']:
                result['previous_price'] = prior_close


def _dated_close(price):
    # Sessions opened before close amounts were available still have a verified date.
    close = price.get('close')
    if close is None:
        return price['date']
    amount = f"{close:,.2f}" if close >= 1 else f"{close:.5g}"
    return f"USD {amount} · {price['date']}"


def _overview_row(result):
    price = result.get('price', {})
    prior_close = result.get('previous_price')
    if 'date' in price:
        close = _dated_close(price) + (" · Older" if price['stale'] else "")
    elif prior_close:
        close = f"{_dated_close(prior_close)} · Last verified"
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


def _render_refresh_details(st, result):
    st.markdown(f"**{result['ticker']}** · SEC CIK {result['sec_cik']}")
    price = result.get('price', {})
    prior_close = result.get('previous_price')
    if 'date' in price:
        label = "Older Yahoo close" if price['stale'] else "Yahoo completed close"
        st.markdown(f"[{label}]({price['source_url']}) dated {price['date']}")
        st.caption(f"Price observed {price['observed_at']} (UTC) · SEC ticker and exchange matched")
    elif prior_close:
        st.markdown(f"[Last verified Yahoo close]({prior_close['source_url']}) dated {prior_close['date']}")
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


def _filing_updates(result):
    """Surface verified changes without treating a current report as a financial period."""
    anchors = (row['current'] for row in result['filings']
               if row['kind'] in {'annual', 'quarterly'} and row['status'] == 'newer_than_saved')
    latest = max(anchors, key=lambda anchor: _utc_timestamp(anchor['accepted_at']), default=None)
    periodic = None
    if latest is not None:
        periodic = FilingSource(latest['accession'], latest['form'], latest['period_end'], latest['filed'],
                                result['observed_at'], latest['source_url'])
    reports = tuple(CurrentReport(row['anchor']['form'], row['anchor']['filed'], result['observed_at'],
                                  row['anchor']['source_url'], row['results_item'])
                    for row in result['current_reports'] if row['status'] == 'filed_since_saved')
    return FilingUpdates(periodic, reports)


def render_latest_sec_filing_check(st, tracked, *, profile_key, project_root, saved_inventories=None):
    """Render explicit refresh results and reconcile them with current saved evidence."""
    if not tracked or not personal_research_list_enabled(profile_key) or _mode_reason('research'):
        clear_latest_sec_filing_check(st.session_state, profile_key)
        return {}
    from src.online_research_tools_ui import sec_request_identification

    key = f"personal-sec-filings:{profile_key}"
    scope = tuple((entry.ticker, entry.sec_cik) for entry in tracked)
    stored = st.session_state.get(key)
    if stored and (stored[0] != scope or any(result['status'] == 'checked' and '_filing_inventory' not in result
                                            for result in stored[1])):
        clear_latest_sec_filing_check(st.session_state, profile_key)
        stored = None
    results = stored[1] if stored else []
    with st.expander("Latest filings and prices"):
        st.caption("Check SEC filing dates and completed Yahoo closes for your tracked companies. Open the Workbench to update reported figures.")
        user_agent = sec_request_identification(st, show_input=True)
        if st.button("Refresh tracked filings and prices", key=f"{key}:check"):
            with st.spinner("Checking SEC filings and Yahoo closes…"):
                checked = check_latest_sec_filings(tracked, profile_key=profile_key, user_agent=user_agent,
                    project_root=project_root, include_prices=True, saved_inventories=saved_inventories)
            _retain_previous_checks(checked, results)
            results = checked
            st.session_state[key] = (scope, results)
        elif saved_inventories is not None and results:
            results = [_compare_checked_inventory(result, saved_inventories[(result['ticker'], result['sec_cik'])],
                           profile_key=profile_key, project_root=project_root)
                       if result['status'] == 'checked' else result for result in results]
            st.session_state[key] = (scope, results)
        if not results:
            return {}
        st.table([_overview_row(result) for result in results], hide_index=True)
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
                _render_refresh_details(st, result)
    return {(result['ticker'], result['sec_cik']): _filing_updates(result)
            for result in results if result['status'] == 'checked'}
