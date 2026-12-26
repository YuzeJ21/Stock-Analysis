"""Bounded annual history from one live Companyfacts response, entirely in memory."""

from __future__ import annotations

from collections import defaultdict
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from src.company_sec_online_preview import ANNUAL_FORMS, REVENUE_CONCEPTS, present_company_sec_annual_preview
from src.online_company_analysis import _date, _observed, build_online_company_analysis
from src.sec_fundamentals_preview import _valid_companyfacts_payload
from src.online_history_contract import compare_annual_periods


def build_sec_annual_history(
    view: Mapping[str, Any], payload: Mapping[str, Any], *, max_periods: int = 6,
) -> dict[str, Any]:
    """Use one concept, latest publication per period; this is not PIT history."""
    from src.sec_fundamentals_preview import build_sec_fundamentals_preview

    held = {"status": "withheld", "periods": [], "comparisons": []}
    if type(max_periods) is not int or max_periods < 1:
        return held
    if build_online_company_analysis(view)["status"] != "inspection_only" or not _valid_companyfacts_payload(payload):
        return held
    cik = str(payload.get("cik", ""))
    if not cik.isdigit() or str(int(cik)).zfill(10) != view["sec_cik"]:
        return held
    revenue = next(x for x in view["approved_direct_fields"] if x["field"] == "revenue")
    taxonomy, concept = revenue["taxonomy"], revenue["concept"]
    observed = _observed(view["retrieved_at_utc"])
    records = payload["facts"].get(taxonomy, {}).get(concept, {}).get("units", {}).get("USD", [])
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for raw in records:
        start, end, filed = _date(raw.get("start")), _date(raw.get("end")), _date(raw.get("filed"))
        if (
            start is not None and end is not None and filed is not None
            and 300 <= (end - start).days <= 430 and end <= filed <= observed.date()
            and end <= _date(view["period_end"])
            and isinstance(raw.get("form"), str) and raw["form"] in ANNUAL_FORMS
            and isinstance(raw.get("accn"), str)
        ):
            groups[raw["end"]].append(raw)
    periods = []
    for end, candidates in sorted(groups.items())[-min(max_periods, 6):]:
        starts = {r["start"] for r in candidates}
        start = next(iter(starts)) if len(starts) == 1 else None
        latest_date = max(raw["filed"] for raw in candidates)
        contexts = {(r["accn"], r["form"]) for r in candidates if r["filed"] == latest_date}
        row = {"period_start": start, "period_end": end, "filed": latest_date,
               "status": "withheld", "revenue": None, "fields": [], "reason": "annual_evidence_unavailable"}
        if len(contexts) != 1 or len(starts) != 1:
            row["reason"] = "ambiguous_filing_context"
            periods.append(row)
            continue
        accession, form = next(iter(contexts))
        filtered: dict[str, Any] = {"cik": payload["cik"], "entityName": payload.get("entityName"), "facts": {}}
        for tax, concepts in payload["facts"].items():
            selected = {}
            for name, fact in concepts.items():
                # A trend never silently stitches alternative revenue definitions.
                if tax == taxonomy and name != concept and (tax, name) in REVENUE_CONCEPTS:
                    continue
                units = {}
                for unit, items in fact["units"].items():
                    matching = [r for r in items if r.get("accn") == accession and r.get("form") == form
                                and r.get("filed") == latest_date and r.get("end") == end
                                and r.get("start") in (None, start)]
                    if matching:
                        units[unit] = matching
                if units:
                    selected[name] = {"units": units}
            if selected:
                filtered["facts"][tax] = selected
        preview = build_sec_fundamentals_preview(
            view["ticker"], canonical_path=None, staged_path=None,
            retrieval_timestamp=view["retrieved_at_utc"], user_agent="in-memory-replay",
            ticker_map_fetcher=lambda *_: {"0": {"ticker": view["ticker"], "cik_str": int(cik)}},
            companyfacts_fetcher=lambda *_: filtered,
        )
        period_view = present_company_sec_annual_preview(view["ticker"], preview)
        direct = [r for r in period_view.get("approved_direct_fields", []) if r["field"] in {
            "revenue", "operating_income", "cash_from_operations", "capital_expenditures"
        }]
        anchor = next((r for r in direct if r["field"] == "revenue" and r["concept"] == concept and r["taxonomy"] == taxonomy), None)
        if anchor is not None:
            row.update({"status": "available", "revenue": anchor["value"], "fields": direct,
                        "accession": accession, "form": form, "reason": None})
        periods.append(row)
    comparisons = compare_annual_periods(periods)
    return {
        "status": "inspection_only" if periods else "withheld", "ticker": view["ticker"],
        "sec_cik": view["sec_cik"], "source_url": view["source_url"],
        "observed_at": view["retrieved_at_utc"], "taxonomy": taxonomy, "concept": concept, "unit": "USD",
        "history_basis": "latest_reported_as_observed_not_point_in_time",
        "periods": periods, "comparisons": comparisons,
    }


def fetch_sec_online_research_view(
    ticker: str, *, user_agent: str, ticker_map_receipt=None, source_fetcher=None, observed_at=None,
    exact_quarter_requested: bool = False, expected_cik: str | None = None, submissions_receipt=None,
) -> dict[str, Any]:
    """Fetch Companyfacts once for independent annual and direct quarterly views."""
    from src.sec_fundamentals_preview import build_sec_fundamentals_preview
    from src.online_sec_receipt import fetch_sec_json_receipt
    from src.sec_quarterly_history import build_sec_quarterly_history

    captured = {}
    def fetch(url, agent, sleep):
        receipt=fetch_sec_json_receipt(url,user_agent=agent,fetcher=source_fetcher,observed_at=observed_at)
        if receipt['status']!='ready':
            captured['failed_receipt'] = receipt
            raise RuntimeError('SEC facts receipt unavailable')
        captured['receipt']=receipt
        return receipt['payload']
    def fetch_map(url,agent,sleep):
        receipt=ticker_map_receipt if ticker_map_receipt is not None else fetch_sec_json_receipt(url,user_agent=agent,fetcher=source_fetcher,observed_at=observed_at)
        if not isinstance(receipt,Mapping) or receipt.get('status')!='ready' or receipt.get('source_url')!=url:
            captured['failed_receipt'] = (
                receipt if isinstance(receipt, Mapping) and receipt.get('status')!='ready'
                else {'reason':'unverified_sec_response'}
            )
            raise RuntimeError('SEC ticker map receipt unavailable')
        payload=receipt.get('payload')
        if not isinstance(payload,Mapping) or not 1<=len(payload)<=100000: raise ValueError('Invalid SEC ticker map')
        aliases={ticker,ticker.replace('.','-'),ticker.replace('-','.')}
        ciks=set()
        for row in payload.values():
            if not isinstance(row,Mapping) or row.get('ticker') not in aliases: continue
            raw=row.get('cik_str')
            if type(raw) not in {int,str} or not re.fullmatch(r'\d{1,10}',str(raw)) or int(raw)==0:
                raise ValueError('Invalid mapped CIK')
            ciks.add(str(int(raw)).zfill(10))
        if len(ciks)>1: raise ValueError('Ambiguous SEC ticker association')
        captured['expected_cik']=next(iter(ciks)) if ciks else None
        captured['map_receipt']=receipt
        return payload
    options={}
    if observed_at is not None:
        if not isinstance(observed_at,datetime) or observed_at.utcoffset() is None: raise ValueError('Invalid SEC observation')
        options['retrieval_timestamp']=observed_at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        preview = build_sec_fundamentals_preview(
            ticker, canonical_path=None, staged_path=None, user_agent=user_agent,
            companyfacts_fetcher=fetch, ticker_map_fetcher=fetch_map, **options,
        )
    except RuntimeError:
        if 'failed_receipt' not in captured:
            raise
        preview = {}
    view = present_company_sec_annual_preview(ticker, preview)
    if failed_receipt := captured.get('failed_receipt'):
        reason = failed_receipt.get('reason')
        view['reason'] = 'sec_fetch_unavailable' if reason == 'sec_receipt_unavailable' else reason or 'unverified_sec_response'
        if transport := failed_receipt.get('transport_status'):
            view['transport_status'] = transport
    receipt=captured.get('receipt'); cik=captured.get('expected_cik')
    if receipt and cik:
        payload=receipt['payload']; raw_cik=payload.get('cik')
        if type(raw_cik) not in {int,str} or not re.fullmatch(r'\d{1,10}',str(raw_cik)) or str(int(raw_cik)).zfill(10)!=cik:
            return {**view,'companyfacts_identity':{'status':'withheld','reason':'companyfacts_identity_mismatch'}}
    profile_receipt = None
    if cik:
        from src.online_company_identity import _mode_reason, present_sec_company_profile
        mode_reason = _mode_reason('research')
        from src.sec_exact_filing import MAX_BANK_SCOPE_RAW_BYTES
        url = f'https://data.sec.gov/submissions/CIK{cik}.json'
        if mode_reason:
            profile_receipt = {'status': 'unavailable', 'reason': mode_reason}
        elif submissions_receipt is not None:
            if (not isinstance(submissions_receipt, Mapping) or submissions_receipt.get("source_url") != url
                    or submissions_receipt.get("status") != "ready" or expected_cik != cik):
                raise ValueError("The supplied SEC submissions receipt does not match the selected issuer.")
            profile_receipt = submissions_receipt
        else:
            profile_receipt = fetch_sec_json_receipt(
                url, user_agent=user_agent, fetcher=source_fetcher, observed_at=observed_at, retain_raw=True,
                max_retained_raw_bytes=MAX_BANK_SCOPE_RAW_BYTES,
            )
        view['sec_listing_profile'] = present_sec_company_profile(profile_receipt, cik)
    if receipt and cik:
        identity={k:receipt[k] for k in ('source_url','observed_at','source_last_modified','payload_sha256')}
        mapping=captured['map_receipt']
        identity.update(status='source_matched',ticker=ticker,sec_cik=cik,
                        association_source_url=mapping['source_url'],association_payload_sha256=mapping['payload_sha256'],
                        association_observed_at=mapping['observed_at'])
        # Issuer identity belongs to the matched source observation, independent
        # of whether the narrower USD annual preview has a supported field set.
        view.update(ticker=ticker, sec_cik=cik, companyfacts_identity=identity)
        if ticker == 'MRVL' and cik == '0001835632':
            from src.mrvl_earnings_sources import fetch_mrvl_earnings_review
            try:
                view['mrvl_earnings_review'] = fetch_mrvl_earnings_review(
                    receipt, ticker=ticker, expected_cik=cik, user_agent=user_agent,
                    source_fetcher=source_fetcher, observed_at=observed_at,
                    profile_receipt=profile_receipt,
                )
            except (OSError, RuntimeError, ValueError, TypeError, TimeoutError, AttributeError, RecursionError):
                view['mrvl_earnings_review'] = {'status': 'unavailable', 'reason': 'mrvl_review_unavailable'}
        if view['status']=='inspection_only':
            view['annual_history']=build_sec_annual_history(view,payload)
        anchor=next(((f['taxonomy'],f['concept']) for f in view.get('approved_direct_fields',[]) if f['field']=='revenue'),None)
        view['quarterly_history']=build_sec_quarterly_history(ticker,payload,expected_cik=cik,
            observed_at=receipt['observed_at'],source_url=receipt['source_url'],payload_sha256=receipt['payload_sha256'],anchor_concept=anchor)
        view['reported_period_anchors']=view['quarterly_history'].get('reported_period_anchors',{})
        from src.sec_foreign_financials import build_sec_foreign_financials
        view['foreign_financials']=build_sec_foreign_financials(ticker,payload,expected_cik=cik,
            observed_at=receipt['observed_at'],source_url=receipt['source_url'],payload_sha256=receipt['payload_sha256'])
        foreign_anchors=view['foreign_financials'].get('reported_period_anchors',{})
        for kind, marker in foreign_anchors.items():
            previous=view['reported_period_anchors'].get(kind)
            if marker and (not previous or marker['period_end']>previous['period_end']):
                view['reported_period_anchors'][kind]=marker
    if cik:
        from src.online_filing_context import (
            build_filing_inventory, corroborate_online_financials, build_online_earnings_components,
        )
        view['filing_inventory'] = build_filing_inventory(
            profile_receipt, ticker=ticker, expected_cik=cik, as_of=observed_at,
        )
        from src.sec_online_ibn_evidence import CIK as IBN_CIK, TICKER as IBN_TICKER, fetch_ibn_archive_annual
        if (ticker, cik) == (IBN_TICKER, IBN_CIK):
            view.update(ticker=ticker, sec_cik=cik)
            view['ibn_archive_annual'] = fetch_ibn_archive_annual(
                view, user_agent=user_agent, ticker_map_receipt=captured.get('map_receipt'),
                submissions_receipt=profile_receipt, source_fetcher=source_fetcher, observed_at=observed_at,
            )
            from src.sec_online_ibn_interim_evidence import fetch_ibn_archive_interim, fetch_ibn_interim_comparison
            view['ibn_archive_interim'] = fetch_ibn_archive_interim(
                view, user_agent=user_agent, ticker_map_receipt=captured.get('map_receipt'),
                submissions_receipt=profile_receipt, source_fetcher=source_fetcher, observed_at=observed_at,
            )
            view['ibn_interim_comparison'] = fetch_ibn_interim_comparison(
                view, user_agent=user_agent, ticker_map_receipt=captured.get('map_receipt'),
                submissions_receipt=profile_receipt, source_fetcher=source_fetcher, observed_at=observed_at,
            )
        view['filing_coverage'] = corroborate_online_financials(view, view['filing_inventory'], as_of=observed_at)
        from src.sec_online_quarter_evidence import fetch_archive_quarter
        view['archive_quarterly'] = fetch_archive_quarter(
            view, user_agent=user_agent, ticker_map_receipt=captured.get('map_receipt'),
            submissions_receipt=profile_receipt, source_fetcher=source_fetcher, observed_at=observed_at,
            exact_quarter_requested=exact_quarter_requested, expected_cik=expected_cik,
        )
        if exact_quarter_requested:
            view['exact_quarter_requested'] = True
        from src.sec_online_annual_evidence import fetch_archive_annual
        view['archive_annual'] = fetch_archive_annual(
            view, user_agent=user_agent, ticker_map_receipt=captured.get('map_receipt'),
            submissions_receipt=profile_receipt, source_fetcher=source_fetcher, observed_at=observed_at,
        )
        from src.sec_online_native_quarter_evidence import fetch_native_quarter
        view['native_archive_quarter'] = fetch_native_quarter(
            view, user_agent=user_agent, ticker_map_receipt=captured.get('map_receipt'),
            submissions_receipt=profile_receipt, source_fetcher=source_fetcher, observed_at=observed_at,
        )
        view['filing_coverage'] = corroborate_online_financials(view, view['filing_inventory'], as_of=observed_at)
        from src.reported_earnings import extract_reported_earnings
        if reported := extract_reported_earnings(view, receipt):
            view['reported_earnings'] = reported
        view['earnings_components'] = build_online_earnings_components(
            receipt or {}, view['filing_inventory'], ticker=ticker, expected_cik=cik, as_of=observed_at,
        )
    return view
