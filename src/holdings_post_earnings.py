"""Read-only comparison of held issuers at their own verified periodic filing times."""
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.company_operating_metrics import _change, _metrics
from src.company_sec_online_preview import REVENUE_LABELS, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_cash_quality import render_cash_bridge
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_review import quarter_cells
from src.holdings_event_moves import event_moves, filing_window, render_contributions, render_filing_moves
from src.holdings_events_ui import _last_report
from src.holdings_expectations import _direct_quarter, expectation_review, render_estimate_context
from src.holdings_fundamentals import (
    _amount, _inventory, _review, _source_retained, latest_snapshot, quarter_sources, reconcile_period,
)
from src.monitor_brief import note_query, research_values
from src.online_filing_context import same_filing_metadata
from src.reported_earnings import _adjacent_quarters
from src.verified_workbench_evidence import _private_evidence_available


def _filing(issuer, snapshot, inventory, kind, now):
    if inventory is not None and not _inventory(issuer, inventory, now):
        return None, None, "Verify the SEC filing check before comparing results."
    periods, checked, issue = _review(issuer, snapshot, "local", now.date(), inventory)
    snapshot = latest_snapshot(snapshot)
    period = next((p for p in periods if p.kind == kind), None)
    if not period:
        return None, None, issue or "Refresh statements in Financials."
    anchor = checked["latest"][kind]
    expected = "10-Q" if kind == "quarterly" else "10-K"
    if period.form != expected or period.currency != "USD" or anchor["amendment"]:
        return None, None, f"Check the original USD {expected} and any amendments."
    accepted = _utc_timestamp(anchor["accepted_at"])
    if (not accepted or accepted > now or _utc_timestamp(snapshot["context"]["observed_at"]) > now
            or period.accession != anchor["accession"] or period.end != anchor["period_end"]
            or not _source_retained(period, snapshot["context"]["filing_inventory"], checked)):
        return None, None, "Verify filing dates and versions in Financials."
    return period, anchor, ""


def _quarterly_review(st, issuer, signal, snapshot, inventory, latest, now):
    """Compare the last direct quarter on file at review with subsequent original 10-Qs."""
    if not inventory or not inventory["latest"]["quarterly"] or not same_filing_metadata(
            inventory["latest"]["quarterly"], latest):
        return
    originals = [r for r in inventory["periods"]["quarterly"] if r["form"] == "10-Q"]
    before = {r["period_end"] for r in originals if _utc_timestamp(r["accepted_at"]) <= signal.baseline}
    after = {r["period_end"] for r in originals if _utc_timestamp(r["accepted_at"]) > signal.baseline}
    ends = sorted(before)[-1:] + sorted(after)[-4:]
    rows, sources = [], []
    previous = None
    st.markdown(f"**{issuer.ticker} · Quarterly thesis review**")
    st.text("My thesis · " + signal.thesis, width="stretch")
    if signal.condition:
        st.text("What would change my view · " + signal.condition, width="stretch")
    if len(after) > 4:
        st.caption(f"Showing the most recent 4 of {len(after)} quarterly periods accepted after review.")
    for end in dict.fromkeys(ends):
        report, problem = _direct_quarter(issuer, snapshot, inventory, now, end)
        if not report:
            st.caption(f"{end} · {problem}")
            previous = None
            continue
        quarter = report.period
        rows.append((end, "At review" if report.accepted_at <= signal.baseline else "After review",
                     *quarter_cells(report, previous)))
        if quarter.accession != latest["accession"]:
            sources.append(quarter)
        previous = quarter
    if not rows:
        return
    columns = ("Quarter end", "SEC timing", "Revenue", "QoQ", "Operating margin", "Change", "Net income")
    st.html(view._wrap(view._table(f"{issuer.ticker} · Quarterly thesis review", columns, rows)))
    st.caption("Reconstructed from saved USD statements. At review means the SEC had accepted that quarter "
               "by your last thesis or review. Changes require adjacent quarters on the same basis. "
               "Opening this comparison leaves your review date unchanged.")
    if sources:
        with st.container(horizontal=True):
            for quarter in sources:
                st.link_button(f"10-Q · {quarter.end}", quarter.source_url,
                               key=f"hp-thesis-quarter-{issuer.sec_cik}-{quarter.accession}")


def _exposure(keys, held, result, confirmed):
    values = research_values(result)
    if values.keys() != held or None in values.values():
        return ""
    _, weight = stock_exposure(values, keys)
    return f" · {view.pct(weight, signed=False)} of stock value" + ("" if confirmed else " (estimate)")


def _checked_inventory(issuer, raw, check, status, now):
    if status != "Checked" or check.get("filing_status") != "checked" or check.get("filing_comparison_incomplete"):
        return None
    inventory = _inventory(issuer, raw, now)
    if not inventory or _utc_timestamp(inventory["observed_at"]) != _utc_timestamp(check.get("filing_success_at")):
        return None
    return inventory


def _confirmed_comparison(issuer, review, period, anchor, inventory, check, status, now):
    checked = _checked_inventory(issuer, inventory, check, status, now)
    return (checked is not None and bool(review.figures) and review.end == period.end
            and review.accepted_at == _utc_timestamp(anchor["accepted_at"])
            and review.source_url == period.source_url and original_period_filing(checked, period.end) == anchor)


def daily_result_targets(reports, profile, snapshots, inventories, checks, coverage, incomplete, now):
    """Only offer a shortcut when the prompted quarter is the one the results panel can display."""
    targets = {}
    held = {p.identity for p in profile.positions}
    for issuer, item, _ in reports or ():
        key = issuer.ticker, issuer.sec_cik
        review = item.estimates
        if key not in held or key in incomplete or not review or not review.figures:
            continue
        inventory = inventories.get(key)
        period, anchor, _ = _filing(issuer, snapshots.get(key), inventory, "quarterly", now)
        if period and _confirmed_comparison(issuer, review, period, anchor, inventory, checks.get(key, {}),
                                            coverage[key], now):
            # Recheck the exact locked conditions and results without copying owner text into the shortcut.
            receipt = sha256(repr(review.figures).encode()).hexdigest()
            targets[key] = period.end, profile.revision, snapshots[key]["snapshot_id"], inventory["packet_digest"], receipt
    return targets


def _estimate_comparisons(companies, available, entries, snapshots, inventories, checks, coverage, now):
    """Compare the displayed direct quarters only. A later estimate belongs to a separate review."""
    by_period = {}
    for entry in entries:
        by_period.setdefault((entry.ticker, entry.sec_cik, entry.end), []).append(entry)
    reviews = {}
    matched = set()
    for key, (period, anchor, _) in available.items():
        selected = by_period.get((*key, period.end))
        if not selected:
            continue
        issuer = companies[key]
        inventory = inventories.get(key)
        review = expectation_review(issuer, selected, snapshots[key], inventory, now=now,
                                    baseline=None, incomplete=False)
        if not review:
            continue
        reviews[key] = review
        if not _confirmed_comparison(issuer, review, period, anchor, inventory, checks.get(key, {}), coverage[key], now):
            continue
        matched.add(key)
    return reviews, matched


def _estimate_table(st, companies, available, estimates, matched, entries, root, now):
    from src.holdings_estimate_outcomes import assessment_state

    rows, bridges, cache = [], [], {}
    show_tests = any(f.entry.review_when for key in matched for f in estimates[key].figures)
    for key, review in estimates.items():
        if key not in matched:
            continue
        issuer = companies[key]
        period, anchor, _ = available[key]
        for figure in review.figures:
            test = "—"
            entry = figure.entry
            if entry.review_when:
                state = "Met" if entry.test_result(figure.reported) else "Not met"
                test = f"{entry.review_when} {view.exact_usd(Decimal(entry.review_usd))} · {state}"
            rows.append((issuer.ticker, period.end, figure.label, figure.locked, view.exact_usd(figure.target),
                         view.exact_usd(figure.reported), view.exact_usd(figure.difference, signed=True),
                         *((test,) if show_tests else ()),
                         assessment_state(figure, anchor, root, now, cache)))
        if bridge := review.income_bridge():
            bridges.append((issuer.ticker, period.end, bridge))
    if rows:
        title = "Results vs my estimates"
        st.markdown(f"**{title}**")
        columns = ("Holding", "Quarter end", "Figure", "Locked UTC", "My estimate", "Reported", "Difference",
                   *(("Locked test",) if show_tests else ()), "My assessment")
        st.html(view._wrap(view._table(title, columns, rows)))
        if show_tests:
            st.caption("Met means the reported amount crossed your review threshold. Your thesis and assessment "
                       "stay unchanged until you review them.")
        st.caption(f"{len(matched)} of {len(companies)} holdings with matching locked estimates. "
                   "Difference is reported USD minus your estimate. Each row requires a current SEC check "
                   "and matching 10-Q dates and US GAAP figure. Select a holding below to inspect its filing.")
        states = [r[-1] for r in rows]
        done, pending = states.count("Confirmed"), states.count("Open")
        periods = {(*key, period.end) for key, (period, _, _) in available.items()}
        total = sum((e.ticker, e.sec_cik, e.end) in periods and _utc_timestamp(e.saved_at) <= now for e in entries)
        progress = (f"{done} of {done + pending} eligible assessments confirmed · {pending} open"
                    if done + pending else "No eligible assessments")
        st.caption(f"{progress} · "
                   f"{states.count('Check Notes')} to verify in Notes · {states.count('No thesis link')} without a "
                   f"thesis link · {total - len(rows)} unmatched or held. Counts cover estimates for the displayed "
                   "quarters. Confirmation records your review, regardless of whether the assumption held.")
    if bridges:
        st.markdown("**How revenue and margin affected the income gap**")
        for ticker, end, bridge in bridges:
            income = bridge.income
            detail = (f"{ticker} · {end} · {income.label} gap {view.exact_usd(income.difference, signed=True)}\n"
                      f"Revenue effect {view.exact_usd(bridge.revenue_effect, signed=True)} · "
                      f"Margin effect {view.exact_usd(bridge.margin_effect, signed=True)} · "
                      f"Implied margin {view.pct(bridge.estimated_margin, signed=False)} → "
                      f"reported {view.pct(bridge.reported_margin, signed=False)}")
            if bridge.revenue_difference > 0 > income.difference:
                detail += "\nRevenue exceeded your estimate. Which costs or other items explain the income shortfall?"
            elif bridge.revenue_difference < 0 < income.difference:
                detail += "\nRevenue fell short of your estimate. What helped income exceed it?"
            st.text(detail, width="stretch")
        st.caption("Margin is the listed income figure divided by revenue. The revenue effect holds the margin "
                   "implied by your two estimates fixed. The margin effect includes rounding. "
                   "Check the filing for the underlying causes.")


def _newer_results(issuer, raw, check, status, now):
    """Compare SEC acceptance times across both statement kinds, independent of the selected view."""
    inventory = _checked_inventory(issuer, raw, check, status, now)
    if not inventory:
        return None
    _, report = _last_report(inventory)
    if not report or report["form"] != "8-K":
        return None
    accepted = _utc_timestamp(report["accepted_at"])
    periodic = [r for rows in inventory["periods"].values() for r in rows]
    if not any(r["form"] in ("10-K", "10-Q") for r in periodic):
        return None
    if any(_utc_timestamp(r["accepted_at"]) >= accepted for r in periodic + inventory.get("metadata_gaps", [])):
        return None
    if any(r["form"] == "8-K/A" and _utc_timestamp(r["accepted_at"]) >= accepted
           for r in inventory["earnings_reports"]):
        return None
    return report


def _release_pair(issuer, summary, raw, check, status, now):
    """Use the release's original quarterly filing as the baseline, never its transcribed values."""
    inventory = _checked_inventory(issuer, raw, check, status, now)
    if not inventory:
        return ("Refresh SEC check" if status == "Checked" else status), None, None
    end = str(summary["end"])
    base = original_period_filing(inventory, end)
    if not base or base["form"] != "10-Q" or base["accession"] != summary["accession"]:
        return "Check original 10-Q", None, None
    newest = max(row["period_end"] for rows in inventory["periods"].values() for row in rows)
    if newest == end:
        return "Same quarter", base, None
    later = original_period_filing(inventory, newest)
    if not later or _utc_timestamp(later["accepted_at"]) <= _utc_timestamp(base["accepted_at"]):
        return "Check filing versions", base, None
    return f"{later['form']} · {newest}", base, later


def _filed_changes(issuer, base, later, snapshot, inventory, now):
    first, _ = _direct_quarter(issuer, snapshot, inventory, now, base["period_end"])
    last, _ = _direct_quarter(issuer, snapshot, inventory, now)
    if (not first or not last or first.period.accession != base["accession"]
            or last.period.accession != later["accession"]):
        return None, "Refresh statements to check both quarterly filings."
    if not _adjacent_quarters(first.period, last.period):
        return None, "The two filings cover nonadjacent quarters."
    earlier, latest = _metrics((first.period,)), _metrics((last.period,))
    revenue, margin = latest.get("revenue"), latest.get("operating_income_ratio")
    if revenue and revenue.definitions[0][1] == "SalesRevenueGoodsNet":
        revenue = None
    income = "—"
    if "NetIncomeLoss" in first.figures and "NetIncomeLoss" in last.figures:
        income = view.exact_usd(last.figures["NetIncomeLoss"] - first.figures["NetIncomeLoss"], signed=True)
    changes = (_change(revenue, earlier.get("revenue")) if revenue else "—",
               _change(margin, earlier.get("operating_income_ratio")) if margin else "—", income)
    if all(value == "—" for value in changes):
        return None, "No comparable figures in the two 10-Qs."
    return (issuer.ticker, first.period.end, last.period.end, *changes), ""


def _release_detail(ticker, item):
    """Keep the release's own year-ago figures and source notes separate from filing evidence."""
    def row(label, prior, latest):
        return label, view.exact_usd(prior), view.exact_usd(latest), view.exact_usd(latest - prior, signed=True)

    published = item["released"]
    source = view._link(item["history"][-1]["source"], f"{ticker} release · {published}")
    columns = ("Transcribed · USD", item["prior_end"], item["end"], "YoY change")
    rows = [row(f"{item['basis']} · millions", item["prior_revenue"], item["revenue"]),
            row("Diluted EPS", item["prior_eps"], item["eps"])]
    html = f"<strong>{source}</strong>" + view._table("Year-ago release comparison", columns, rows)
    html += "<small>Both periods use the saved release figures. Check for share splits before interpreting EPS.</small>"
    for day, note, url in sorted(item["facts"], key=lambda fact: fact[0]):
        timing = ("Before publication" if day < published else
                  "After publication" if day > published else "Publication date")
        html += f"<p><small>{view._link(url, day)} · {timing}</small>{view._e(note)}</p>"
    return view._wrap(html)


def _release_check(status, match, check, now):
    stamp = _utc_timestamp(check.get("filing_success_at"))
    last = f" · Last success {stamp:%Y-%m-%d %H:%M} UTC" if stamp and stamp <= now else ""
    if status in ("Over 24h old", "Check needed"):
        help_text = "Use Retry holdings in Overview if listed, or Refresh my portfolio."
    elif status != "Checked" or match == "Refresh SEC check":
        help_text = "Check Latest filings and prices for missing or newer evidence."
    elif match in ("Check filing versions", "Check original 10-Q"):
        help_text = "Compare the original 10-Q and any amendments in Latest filings and prices."
    else:
        help_text = "A matching filing identifier does not verify the transcribed amounts."
    return f"SEC check · {status}{last}. {help_text}"


def _release_history(st, companies, summaries, coverage, pairs, snapshots, inventories, checks, now, *,
                     expanded, timing_revision):
    """Render only exact held identities from the private disclosure reader, outside the filing comparison."""
    saved = {k: summaries[k] for k in companies if k in summaries}
    if not saved:
        return
    title = f"Saved quarterly releases · {len(saved)} of {len(companies)} holdings"
    with st.expander(title, expanded=expanded):
        changed = [key[0] for key in saved if pairs[key][2]]
        if changed:
            st.caption(f"Later reporting period · {len(changed)} of {len(companies)} holdings · " + ", ".join(changed))
        st.caption("Independent transcriptions · Diluted EPS in USD by quarter end. Each row ends at its own "
                   "latest saved release. Check the share basis before comparing periods. These figures stay "
                   "separate from verified statements, filing returns and annual P/E.")
        rows = []
        for key, summary in saved.items():
            history = summary["history"]
            values = [f"{view.exact_usd(q['eps'])} · {q['end']}" for q in history]
            rows.append((key[0], pairs[key][0], *(["—"] * (4 - len(values))), *values,
                         f"{summary['basis']} · {view.pct(summary['growth'])}",
                         view.pct(summary["margin"], signed=False), summary["released"]))
        columns = ("Holding", "SEC since quarter", "3 quarters earlier", "2 quarters earlier", "Previous quarter", "Latest saved",
                   "Latest YoY", "Operating margin", "Published")
        st.html(view._wrap(view._table("Transcribed quarterly EPS", columns, rows)))
        changes = []
        for key, (_, base, later) in pairs.items():
            if later and later["form"] == "10-Q":
                row, issue = _filed_changes(companies[key], base, later, snapshots.get(key), inventories[key], now)
                if row:
                    changes.append(row)
                else:
                    st.caption(f"{key[0]} · {issue}")
        if changes:
            title = "Filed changes since saved releases"
            st.markdown(f"**{title}**")
            columns = ("Holding", "From quarter end", "To quarter end", "Revenue", "Operating margin", "Net income")
            st.html(view._wrap(view._table(title, columns, changes)))
            st.caption("Changes use two verified, adjacent 10-Qs in USD. Margin changes are in percentage "
                       "points. A dash means the figures could not be compared.")
        key = st.selectbox("Inspect a saved release", list(saved), format_func=lambda k: k[0],
                           key="hp-saved-release-company")
        item = saved[key]
        check = _release_check(coverage[key], pairs[key][0], checks.get(key, {}), now)
        st.caption(f"{key[0]} · {item['status']} · {check}")
        st.text("Review question · " + item["question"], width="stretch")
        st.html(_release_detail(key[0], item))
        if timing_revision is not None:
            target = timing_revision, key, item["end"], item["released"]
            st.button(f"Review {key[0]} release timing", key="hp-release-timing",
                      help="Open Earnings exposure above to enter the actual date and session.",
                      on_click=st.session_state.__setitem__, args=("hp-release-focus", target))
        _, base, later = pairs[key]
        if base:
            with st.container(horizontal=True):
                for role, filing in (("Saved quarter", base), ("Later period", later)):
                    if filing:
                        st.link_button(f"{key[0]} · {role} · {filing['form']} · {filing['period_end']}",
                                       filing["source_url"], key=f"hp-release-filing-{key[1]}-{filing['accession']}")
        if later and later["form"] == "10-K":
            st.caption("The later 10-K covers a full fiscal year. No fourth-quarter figures are inferred.")
        with st.container(horizontal=True):
            for quarter in reversed(item["history"]):
                st.link_button(f"{key[0]} · {quarter['end']}", quarter["source"],
                               key=f"hp-release-source-{key[1]}-{quarter['end']}")


def render_post_earnings(st, issuers, profile, snapshots, inventories, checks, benchmarks, *,
                         coverage, incomplete, entries, reports, result, now, project_root, summaries=None,
                         timing_available=False, versions=None, sources=None):
    if not _private_evidence_available() or profile.unmatched or not issuers:
        return
    held = {p.identity for p in profile.positions}
    companies = {(i.ticker, i.sec_cik): i for i in issuers if (i.ticker, i.sec_cik) in held}
    if companies.keys() != held:
        return
    with st.expander("Post-earnings review", key="hp-post-earnings", on_change="rerun") as panel:
        if not panel.open:
            return
        mode = st.radio("Compare saved results", ("Direct quarters", "Fiscal years"),
                        horizontal=True, key="hp-post-period")
        kind = "quarterly" if mode == "Direct quarters" else "annual"
        business_first = st.checkbox("Hide price moves in this review", key="hp-post-business-first",
                                     help="Compare the business with your expectations before revealing the "
                                          "market reaction. This setting affects only Post-earnings review.")
        move_labels = () if business_first else ("1 session", "5 sessions")

        def weight(keys):
            return "" if business_first else _exposure(keys, held, result, profile.confirmed)

        # An incomplete comparison must not obscure an expired or unsuccessful SEC check.
        coverage = {k: "Comparison incomplete" if k in incomplete and status == "Checked" else status
                    for k, status in coverage.items()}
        signals = {(i.ticker, i.sec_cik): item for i, item, _ in reports or () if item.baseline}
        if sources is None:
            sources = quarter_sources(snapshots, versions)
        rows, available, gaps, newer = [], {}, {}, []
        margins, results = {}, {}
        for key, issuer in companies.items():
            status = coverage[key]
            if key in incomplete or status in ("Comparison incomplete", "Older than baseline"):
                period, anchor, issue = None, None, "Refresh the incomplete filing check in Overview."
            else:
                report = _newer_results(issuer, inventories.get(key), checks.get(key, {}), status, now)
                if report:
                    results[key] = report
                period, anchor, issue = _filing(issuer, sources.get(key), inventories.get(key), kind, now)
            if not period:
                rows.append((issuer.ticker, "Unavailable", *("—",) * (6 + len(move_labels)), status))
                gaps[key] = f"{issuer.ticker} · {issue}"
                continue
            moves = ()
            if not business_first:
                day, timing, _ = filing_window(anchor)
                moves = event_moves(issuer, day, timing, checks.get(key), benchmarks,
                                    positions_as_of=profile.as_of, now=now)
            available[key] = period, anchor, moves
            timing = "No baseline"
            if status != "Checked":
                timing = "Saved only"
            elif key in signals:
                if _utc_timestamp(anchor["accepted_at"]) > signals[key].baseline:
                    timing = "After review"
                    newer.append(key)
                else:
                    timing = "On or before"
            growth = None if period.revenue_label == REVENUE_LABELS["SalesRevenueGoodsNet"] else period.revenue_yoy_pct
            delta = None
            if period.prior_operating_margin_pct is not None:
                # Keep the portfolio count consistent with the displayed percentage points.
                delta = round(period.operating_margin_pct - period.prior_operating_margin_pct, 2) or 0
                if status == "Checked":
                    margins[key] = delta
            rows.append((issuer.ticker, period.end, view.pct(growth), view.pct(period.operating_margin_pct, signed=False),
                         view.pct(delta, unit=" pp"), _amount(period.net_income), _amount(period.diluted_eps),
                         *(view.pct(m.change) for m in moves),
                         timing, status))
        context = ("Price moves and stock weights are hidden in this panel. Other views are unchanged."
                   if business_first else "Moves start at the close preceding SEC acceptance. Release times may differ.")
        st.caption(f"{len(available)} of {len(held)} holdings with saved results · USD. Each row uses its own "
                   f"period end. {context}")
        if results:
            st.caption(f"Newer results filing · {len(results)} of {len(held)} holdings"
                       + weight(results)
                       + ". The SEC accepted these 8-Ks after the latest 10-Q or 10-K. "
                       "Check the linked filing for the period covered. Comparisons below "
                       "still use the selected periodic filings.")
            with st.container(horizontal=True):
                for (ticker, cik), report in results.items():
                    st.link_button(f"{ticker} · 8-K · Item 2.02 · {report['filed']}", report["source_url"],
                                   key=f"hp-post-results-{cik}-{report['accession']}")
        if newer:
            summary = f"Filings after review · {len(newer)} of {len(held)} holdings · " + ", ".join(k[0] for k in newer)
            st.caption(summary + weight(newer))
        if margins:
            lower = [key for key, change in margins.items() if change < 0]
            summary = f"{len(margins)} of {len(held)} holdings with checked, comparable margins"
            if lower:
                summary += " · Lower YoY · " + ", ".join(k[0] for k in lower)
                summary += weight(lower)
            else:
                summary += " · No decline among comparable holdings"
            st.caption(summary)
        labels = ("Holding", "Period end", "Revenue YoY", "Operating margin", "Margin YoY", "Net income", "Diluted EPS",
                  *move_labels, "vs thesis or review", "SEC check")
        st.html(view._wrap(view._table("Post-earnings comparison", labels, rows)))
        for gap in gaps.values():
            st.caption(gap)
        missing = [k for k in gaps if coverage[k] == "Checked" and k not in incomplete]
        if missing:
            with st.container(horizontal=True):
                for identity in missing:
                    st.button(f"Open {identity[0]} in Financials", key=f"hp-post-research-{identity[1]}",
                              help="Select this company for research. Opening Financials makes no requests.",
                              on_click=st.session_state.__setitem__,
                              args=("hp-research-focus", (profile.revision, identity)))
        if summaries and kind == "quarterly":
            pairs = {key: _release_pair(issuer, summaries[key], inventories.get(key), checks.get(key, {}),
                                        coverage[key], now)
                     for key, issuer in companies.items() if key in summaries}
            _release_history(st, companies, summaries, coverage, pairs, sources, inventories, checks, now,
                             timing_revision=profile.revision if timing_available else None,
                             expanded=not available or any(later for _, _, later in pairs.values()))
        if not available:
            return
        estimates, matched = {}, set()
        if kind == "quarterly" and entries:
            estimates, matched = _estimate_comparisons(companies, available, entries, sources, inventories,
                                                      checks, coverage, now)
            estimate_panel = st.container()
        windows = [(key, label, move) for key, (_, _, moves) in available.items()
                   for label, move in zip(move_labels, moves, strict=True) if not move.reason]
        if windows and st.checkbox("Show each reporting stock’s contribution to the portfolio move",
                                   key="hp-post-contribution"):
            render_contributions(st, windows, profile.history, checks, now, title="Portfolio moves after filings")
        key = st.selectbox("Inspect filed results", list(available), format_func=lambda k: k[0], key="hp-post-issuer")
        issuer = companies[key]
        period, anchor, moves = available[key]
        accepted = _utc_timestamp(anchor["accepted_at"])
        st.markdown(f"**{issuer.ticker} · {period.form} · {period.start} to {period.end}**")
        st.caption(f"{period.revenue_label} {_amount(period.revenue)} USD · Filed {period.filed} · "
                   f"Observed {period.observed_at[:10]}. EPS is as filed. Annual figures cover the full year.")
        if period.prior_operating_margin_pct is not None:
            st.caption(f"Operating margin · {period.prior_end} to {period.end} · "
                       f"{view.pct(period.prior_operating_margin_pct, signed=False)} → "
                       f"{view.pct(period.operating_margin_pct, signed=False)} · Same reporting definitions.")
        elif period.prior_issue:
            st.caption(period.prior_issue)
        if coverage[key] != "Checked":
            st.caption("Saved results only. Refresh the SEC check before treating this as the latest filing.")
        elif period.cash_bridge:
            checked = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage[key], now)
            if checked and original_period_filing(checked, period.end) == anchor:
                reconciled, _ = reconcile_period(period, snapshots[key], checked, (versions or {}).get(key, ()), now)
                if reconciled and reconciled.cash_bridge:
                    render_cash_bridge(st, issuer.ticker, reconciled)
                else:
                    st.caption("Cash comparison withheld. Retained copies of the filing disagree.")
            else:
                st.caption("Refresh the filing check before comparing cash generation.")
        with st.container(horizontal=True):
            st.link_button(f"Open {issuer.ticker} {period.form}", period.source_url, key="hp-post-source")
            if (period.prior_source and period.revenue_yoy_pct is not None
                    and period.revenue_label != REVENUE_LABELS["SalesRevenueGoodsNet"]):
                st.link_button(f"Prior year · {period.prior_end}", period.prior_source, key="hp-post-prior")
            st.button(f"Review {issuer.ticker} valuation", key="hp-post-valuation", on_click=st.session_state.__setitem__,
                      args=("hp-valuation-focus", key))
            st.button(f"Open {issuer.ticker} thesis", key="hp-post-thesis", on_click=st.query_params.from_dict,
                      args=(note_query(issuer),))
        if key in signals:
            baseline = signals[key].baseline
            timing = "after" if accepted > baseline else "on or before"
            st.caption(f"SEC acceptance was {timing} your last thesis or review on {baseline:%Y-%m-%d %H:%M:%S} UTC.")
            if kind == "quarterly" and key in newer:
                _quarterly_review(st, issuer, signals[key], sources[key], inventories.get(key), anchor, now)
        if coverage[key] == "Checked":
            if kind == "quarterly":
                from src.holdings_guidance import render_guidance_review
                render_guidance_review(st, issuer, period, estimates.get(key) if key in matched else None,
                                       sources[key], inventories.get(key), checks.get(key, {}), now, project_root)
                if profile.confirmed:
                    checked = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage[key], now)
                    if checked and original_period_filing(checked, period.end) == anchor:
                        from src.holdings_business_history import render_quarter_measures
                        render_quarter_measures(st, project_root, key, period, accepted, now)
            reading = next((r for i, _, r in reports or () if (i.ticker, i.sec_cik) == key), None)
            if reading and reading[0] is not None and reading[2] == period.source_url:
                status = "met" if reading[0] else "not met"
                st.text(f"Watched KPI · Threshold {status} · {reading[1]}", width="stretch")
        if comparison := estimates.get(key):
            if comparison.accepted_at == accepted:
                if key in matched:
                    from src.holdings_earnings_challenge import render_challenge
                    render_challenge(st, issuer, comparison, sources[key], inventories[key], now,
                                     entries=entries, project_root=project_root)
                else:
                    st.caption("Refresh the filing check before scoring these locked estimates.")
                cache = {}
                for line, figure in zip(comparison.lines, comparison.figures, strict=True):
                    if key not in matched:
                        line = f"{figure.label} · Expected USD {figure.target:,f}"
                    st.text("My estimate · " + line, width="stretch")
                    if figure.entry.review_when:
                        st.caption(figure.entry.test_label(figure.reported if key in matched else None,
                                                           today=now.date()))
                    if figure.entry.low_usd:
                        outcome = figure.entry.range_result(figure.reported) if key in matched else "Check filing first"
                        st.caption(f"{figure.entry.range_label} · {outcome}")
                    thesis = render_estimate_context(st, figure.entry, project_root, cache)
                    if key in matched:
                        from src.holdings_explanation_search import render_explanation_search
                        evidence = snapshots[key]["snapshot_id"], inventories[key]["packet_digest"]
                        render_explanation_search(st, figure, (summaries or {}).get(key), anchor, now, evidence)
                    if thesis and key in matched:
                        from src.holdings_estimate_outcomes import render_estimate_outcome
                        render_estimate_outcome(st, figure, thesis, anchor, profile=profile, evidence=evidence,
                                                project_root=project_root, now=now)
            if comparison.gap:
                st.caption(comparison.gap)
        # Populate the earlier comparison after any confirmed assessment has been read back.
        if matched:
            with estimate_panel:
                _estimate_table(st, companies, available, estimates, matched, entries, project_root, now)
        if not business_first:
            render_filing_moves(st, issuer, period.form, accepted, moves)
