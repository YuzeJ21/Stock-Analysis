"""Read-only comparison of held issuers at their own verified periodic filing times."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
import functools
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
from src.holdings_expectations import (
    _BASES, _direct_quarter, _income_effects, expectation_review, prior_year_estimate_basis, render_estimate_context,
    prior_quarter_estimate_basis, render_income_cases,
)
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


def _previous_release_quarter(issuer, entry, period, snapshot, checked, summary, now):
    """Require the adjacent original 10-Q on the same basis, known before the forecast lock."""
    end = (date.fromisoformat(period.start) - timedelta(days=1)).isoformat()
    history = summary.get("history") or ()
    if (not history or str(history[-1]["end"]) != period.end
            or (len(history) > 1 and str(history[-2]["end"]) != end)):
        return None
    if (entry.start, entry.end) != (period.start, period.end):
        return None
    return prior_quarter_estimate_basis(issuer, entry, snapshot, checked, now)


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
    if signal.condition_at:
        st.text(f"Test saved {signal.condition_at:%Y-%m-%d %H:%M:%S} UTC · {signal.condition}", width="stretch")
    if len(after) > 4:
        st.caption(f"Showing the most recent 4 of {len(after)} quarterly periods accepted after review.")
    for end in dict.fromkeys(ends):
        report, problem = _direct_quarter(issuer, snapshot, inventory, now, end)
        if not report:
            st.caption(f"{end} · {problem}")
            previous = None
            continue
        quarter = report.period
        test = ()
        if signal.condition_at:
            if signal.condition_at >= report.accepted_at:
                test = ("At or after acceptance",)
            elif signal.condition_at.date().isoformat() >= end:
                test = ("Quarter end to filing",)
            else:
                test = ("Before quarter end",)
        rows.append((end, "At review" if report.accepted_at <= signal.baseline else "After review",
                     *test, *quarter_cells(report, previous)))
        if quarter.accession != latest["accession"]:
            sources.append(quarter)
        previous = quarter
    if not rows:
        return
    timing = ("Test saved",) if signal.condition_at else ()
    columns = ("Quarter end", "SEC timing", *timing, "Revenue", "QoQ", "Operating margin", "Change", "Net income")
    st.html(view._wrap(view._table(f"{issuer.ticker} · Quarterly thesis review", columns, rows)))
    if signal.condition_at:
        st.caption("Test saved compares your current condition with each quarter end date and SEC acceptance "
                   "in UTC. Results may have been announced before filing.")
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


@dataclass(frozen=True)
class DailyResult:
    end: str
    receipt: str
    revenue_yoy: float | None
    margin_change: float | None
    operating_miss: bool = False
    inside_despite_miss: tuple[str, ...] = ()
    assessments: tuple[tuple[str, str], ...] = ()
    accepted_at: datetime | None = None
    source_url: str = ""
    reading_version: str = ""

    @property
    def revenue_declined(self):
        return self.revenue_yoy is not None and round(self.revenue_yoy, 2) < 0

    @property
    def margin_declined(self):
        return self.margin_change is not None and self.margin_change < 0


def _operating_changes(period):
    growth = None if period.revenue_label == REVENUE_LABELS["SalesRevenueGoodsNet"] else period.revenue_yoy_pct
    # The queue and the detailed review must agree at the displayed precision.
    delta = None
    if period.prior_operating_margin_pct is not None and period.operating_margin_pct is not None:
        delta = round(period.operating_margin_pct - period.prior_operating_margin_pct, 2) or 0
    return growth, delta


def _profit_drivers(st, companies, available, inventories, checks, coverage, now):
    """Bridge comparable operating income without inferring profit from rounded margins."""
    from src.holdings_scenarios import scenario_rate

    if not st.checkbox("Explain year-over-year operating profit changes", key="hp-post-profit"):
        return
    rows, inputs, sources, offsets = [], [], [], []
    for key, (period, anchor, _) in available.items():
        base = period.prior_operations
        if not base or not period.comparison_window or period.prior_operating_margin_pct is None:
            continue
        checked = _checked_inventory(companies[key], inventories.get(key), checks.get(key, {}), coverage[key], now)
        if not checked or original_period_filing(checked, period.end) != anchor:
            continue
        comparative = period.form == "10-K" and period.accession == base.accession
        if comparative:
            if period.source_url != period.prior_source:
                continue
        else:
            prior = original_period_filing(checked, period.prior_end)
            if (not prior or prior["accession"] != base.accession or prior["form"] != period.form
                    or _utc_timestamp(prior["accepted_at"]) >= _utc_timestamp(anchor["accepted_at"])):
                continue
        ticker = key[0]
        with localcontext() as ctx:
            ctx.prec = 60
            amounts = base.revenue, base.operating_income, period.revenue, period.operating_income
            old_sales, old_profit, sales, profit = (Decimal(str(value)) for value in amounts)
            revenue, margin = _income_effects(old_sales, old_profit, sales, profit)
            delta = profit - old_profit
            needed, difference = 100 * old_profit / sales, -100 * delta / sales
            source = f"{period.prior_end} · 10-K comparative" if comparative else period.prior_end
            rows.append((ticker, source, period.end, view.exact_usd(old_profit), view.exact_usd(profit),
                         *(view.exact_usd(v, signed=True) for v in (revenue, margin, delta)),
                         view.pct(needed, signed=False), scenario_rate(difference, " pp")))
            inputs.append((ticker, view.exact_usd(old_sales), view.exact_usd(sales),
                           view.pct(100 * old_profit / old_sales, signed=False), view.pct(100 * profit / sales, signed=False)))
            if revenue > 0 and delta <= 0 and old_profit > 0:
                offsets.append(ticker)
        sources.append((key, period, comparative))
    st.caption(f"Comparable operating profit for {len(rows)} of {len(companies)} holdings. "
               "Each needs matching definitions and positive revenue in both periods. A 10-K comparative "
               "uses last year's amounts as presented in the latest filing.")
    if not rows:
        return
    columns = ("Holding", "Year ago", "Period end", "Prior profit", "Profit now", "Revenue effect", "Margin effect",
               "Profit change", "Margin to match prior profit", "Needed − reported")
    st.html(view._wrap(view._table("Operating profit drivers", columns, rows)))
    st.caption("The revenue effect holds last year’s operating margin fixed. The remaining change is the margin "
               "effect. The last two columns hold reported revenue fixed and ask what margin would match last "
               "year’s operating profit. A negative difference means the reported margin already exceeded it.")
    if offsets:
        st.caption(f"{', '.join(offsets)} · Lower margins absorbed all the benefit of higher sales. "
                   "What changed in costs, pricing or product mix?")
    with st.expander("Check sales, operating margins and filings"):
        fields = ("Holding", "Prior sales", "Sales now", "Prior margin", "Margin now")
        st.html(view._wrap(view._table("Operating profit inputs", fields, inputs)))
        for (ticker, cik), period, comparative in sources:
            if not comparative:
                st.link_button(f"{ticker} · {period.form} · {period.prior_end}", period.prior_source,
                               key=f"hp-profit-prior-{cik}")
            label = " · Both years" if comparative else ""
            st.link_button(f"{ticker} · {period.form} · {period.end}{label}", period.source_url, key=f"hp-profit-{cik}")


def _checked_tests(reviews, profile, root, now, prior=None):
    return checked_figure_tests((f for review in reviews for f in review.figures), profile, root, now, prior)


def checked_figure_tests(figures, profile, root, now, prior=None):
    """Reuse private evidence during one render, including unavailable tests."""
    if not profile.confirmed or profile.unmatched or not _private_evidence_available():
        return {}
    from src.holdings_operating_test import operating_tests

    tests = dict(prior or {})
    needed = [f.entry for f in figures if f.entry.measure_ref and f.entry not in tests]
    if needed:
        matched = operating_tests(needed, root, now=now)
        tests.update((entry, matched.get(entry)) for entry in needed)
    return tests


def _forecast_windows(entries):
    """An overlapping estimate with different fiscal dates is unresolved, not an absent forecast."""
    windows = {}
    for entry in entries:
        windows.setdefault((entry.ticker, entry.sec_cik), set()).add((entry.start, entry.end))
    return windows


def _overlaps_forecast(windows, key, period):
    return any(start <= period.end and end >= period.start for start, end in windows.get(key, ()))


def prepare_daily_results(reports, profile, snapshots, inventories, checks, coverage, incomplete, now, project_root,
                          entries):
    """Only offer a shortcut when the prompted quarter is the one the results panel can display."""
    eligible = {}
    held = {p.identity for p in profile.positions}
    locked = _forecast_windows(entries)
    for issuer, item, _ in reports or ():
        key = issuer.ticker, issuer.sec_cik
        review = item.estimates
        if key not in held or key in incomplete or coverage.get(key) != "Checked":
            continue
        if not review and not (item.first_review or item.baseline):
            continue
        inventory = inventories.get(key)
        period, anchor, _ = _filing(issuer, snapshots.get(key), inventory, "quarterly", now)
        if not period:
            continue
        # Leave earlier results and unresolved checks in Research. Neither scores a distinct later quarter.
        if (review and review.end < period.start
                and (review.accepted_at is None or review.accepted_at < _utc_timestamp(anchor["accepted_at"]))):
            review = None
        if review:
            if not _confirmed_comparison(issuer, review, period, anchor, inventory, checks.get(key, {}),
                                         coverage[key], now):
                continue
        else:
            checked = _checked_inventory(issuer, inventory, checks.get(key, {}), coverage[key], now)
            if (_overlaps_forecast(locked, key, period) or not checked
                    or original_period_filing(checked, period.end) != anchor
                    or (item.baseline and _utc_timestamp(anchor["accepted_at"]) <= item.baseline)):
                continue
        eligible[key] = (review, period, anchor, item.baseline)
    operating = _checked_tests((r for r, *_ in eligible.values() if r), profile, project_root, now)
    # Results without a forecast need no assessment lookup, so both views can reuse the same checked quarter.
    context = operating, profile, snapshots, inventories, project_root, now
    declines = _daily_targets({k: item for k, item in eligible.items() if not item[0]}, *context, {})
    matched = {k: item for k, item in eligible.items() if item[0]}

    def resolve(cache):
        # Read Notes after a potential confirmation, or before following a shortcut from the prior render.
        return declines | _daily_targets(matched, *context, cache)

    return resolve, operating, declines


def _daily_targets(eligible, operating, profile, snapshots, inventories, root, now, cache):
    from src.holdings_estimate_outcomes import assessment_state

    targets = {}
    show_assessments = profile.confirmed and not profile.unmatched and _private_evidence_available()
    for key, (review, period, anchor, baseline) in eligible.items():
        figures = review.figures if review else ()
        linked = [(f, operating.get(f.entry)) for f in figures if f.entry.measure_ref]
        missed = [f for f, test in linked if test and test.met is False]
        inside = tuple(f.label for f in missed if f.entry.low_usd and not f.entry.range_distance(f.reported))
        assessments = tuple(
            (f.label, assessment_state(f, anchor, root, now, cache, operating=operating.get(f.entry)))
            for f in figures if show_assessments and f.entry.thesis_ref)
        # Recheck exact sources without copying private wording into the shortcut.
        scope = (profile.revision, latest_snapshot(snapshots[key])["snapshot_id"], inventories[key]["packet_digest"],
                 figures, baseline, period.prior_end, period.prior_source,
                 tuple(test.receipt if test else None for _, test in linked))
        facts = (key, anchor["accepted_at"], period.accession, period.start, period.end, period.revenue_label,
                 period.revenue, period.operating_income, period.net_income, period.prior_end, period.prior_source,
                 _operating_changes(period), figures, scope[-1], assessments)
        target = DailyResult(period.end, sha256(repr(scope).encode()).hexdigest(), *_operating_changes(period),
                             bool(missed), inside, assessments, _utc_timestamp(anchor["accepted_at"]), period.source_url,
                             sha256(repr(facts).encode()).hexdigest())
        if figures or target.revenue_declined or target.margin_declined:
            targets[key] = target
    return targets


@dataclass(frozen=True)
class _PeerFiling:
    end: str
    accepted_at: datetime
    source_url: str


def _unforecasted_peers(companies, available, entries, declines, inventories, checks, coverage, now):
    """Select by evidence only. A positive or already reviewed quarter can challenge a linked decline."""
    locked = _forecast_windows(entries)
    peers = {}
    for key, (period, anchor, _) in available.items():
        if key in declines or _overlaps_forecast(locked, key, period):
            continue
        checked = _checked_inventory(companies[key], inventories.get(key), checks.get(key, {}), coverage[key], now)
        if checked and original_period_filing(checked, period.end) == anchor:
            peers[key] = _PeerFiling(period.end, _utc_timestamp(anchor["accepted_at"]), period.source_url)
    return peers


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


def _estimate_table(st, companies, available, estimates, matched, entries, root, now, operating, cache):
    from src.holdings_estimate_outcomes import _assessment_record

    periods = {(*key, period.end) for key, (period, _, _) in available.items()}
    eligible = [e for e in entries if (e.ticker, e.sec_cik, e.end) in periods and _utc_timestamp(e.saved_at) <= now]
    total = len(eligible)
    if not total:
        return {}
    assessments = {}
    rows, bridges = [], []
    if cache is None:
        cache = {}
    show_tests = any(f.entry.review_when for key in matched for f in estimates[key].figures)
    show_operating = any(f.entry.measure_ref for key in matched for f in estimates[key].figures)
    for key, review in estimates.items():
        if key not in matched:
            continue
        issuer = companies[key]
        period, anchor, _ = available[key]
        for figure in review.figures:
            test = "—"
            entry = figure.entry
            result = operating.get(entry)
            condition = result.status if result else ("Unavailable" if entry.measure_ref else "—")
            state, record = _assessment_record(figure, anchor, root, now, cache, operating=result)
            if record:
                assessments[entry] = record
            if entry.review_when:
                triggered = "Met" if entry.test_result(figure.reported) else "Not met"
                test = f"{entry.review_when} {view.exact_usd(Decimal(entry.review_usd))} · {triggered}"
            rows.append((issuer.ticker, period.end, figure.label, figure.locked, view.exact_usd(figure.target),
                         view.exact_usd(figure.reported), view.exact_usd(figure.difference, signed=True),
                         *((test,) if show_tests else ()),
                         *((condition,) if show_operating else ()),
                         state))
        if bridge := review.income_bridge():
            bridges.append((issuer.ticker, period.end, bridge))
    if rows:
        title = "Results vs my estimates"
        st.markdown(f"**{title}**")
        columns = ("Holding", "Quarter end", "Figure", "Locked UTC", "My estimate", "Reported", "Difference",
                   *(("Locked test",) if show_tests else ()), *(("Operating test",) if show_operating else ()),
                   "My assessment")
        st.html(view._wrap(view._table(title, columns, rows)))
        if show_tests:
            st.caption("Met means the reported amount crossed your review threshold. Your thesis and assessment "
                       "stay unchanged until you review them.")
        st.caption(f"{len(matched)} of {len(companies)} holdings with matching locked estimates. "
                   "Difference is reported USD minus your estimate. Each row requires a current SEC check "
                   "and matching 10-Q dates and US GAAP figure. Select a holding below to inspect its filing.")
        states = [r[-1] for r in rows]
        if show_operating:
            st.caption("Operating tests use your original conditions and saved readings. "
                       f"{states.count('Check test')} assessments need operating evidence first.")
        done, pending = states.count("Confirmed"), states.count("Open")
        progress = (f"{done} of {done + pending} eligible assessments confirmed · {pending} open"
                    if done + pending else "No eligible assessments")
        st.caption(f"{progress} · "
                   f"{states.count('Check Notes')} to verify in Notes · {states.count('No thesis link')} without a "
                   f"thesis link · {total - len(rows)} unmatched or held. Counts cover estimates for the displayed "
                   "quarters. Confirmation records your review, regardless of whether the assumption held.")
    else:
        st.caption(f"0 of {total} locked estimates verified · {total} unmatched or held for the displayed quarters. "
                   "Check filing status, fiscal dates and accounting definitions in Financials.")
        for ticker, cik, end in sorted(periods):
            labels = [_BASES[e.basis] for e in eligible if (e.ticker, e.sec_cik, e.end) == (ticker, cik, end)]
            if labels:
                st.caption(f"{ticker} · {end} · {', '.join(labels)}")
    if bridges:
        st.markdown("**How revenue and margin affected the income gap**")
        for ticker, end, bridge in bridges:
            income = bridge.income
            detail = (f"{ticker} · {end} · {income.label} gap {view.exact_usd(income.difference, signed=True)}\n"
                      f"Revenue effect {view.exact_usd(bridge.revenue_effect, signed=True)} · "
                      f"Margin effect {view.exact_usd(bridge.margin_effect, signed=True)} · "
                      f"Implied margin {view.pct(bridge.estimated_margin, signed=False)} → "
                      f"reported {view.pct(bridge.reported_margin, signed=False)}")
            if bridge.sales.difference > 0 > income.difference:
                detail += "\nRevenue exceeded your estimate. Which costs or other items explain the income shortfall?"
            elif bridge.sales.difference < 0 < income.difference:
                detail += "\nRevenue fell short of your estimate. What helped income exceed it?"
            st.text(detail, width="stretch")
        st.caption("Margin is the listed income figure divided by revenue. The revenue effect holds the margin "
                   "implied by your two estimates fixed. The margin effect includes rounding. "
                   "Check the filing for the underlying causes.")
        render_income_cases(st, (bridge for _, _, bridge in bridges))
    return assessments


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
                         timing_available=False, versions=None, sources=None, daily_tests=None, assessment_cache=None,
                         declines=None):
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
                                          "market reaction. This also removes valuation changes from Daily research.")
        move_labels = () if business_first else ("1 session", "5 sessions")

        def weight(keys):
            return "" if business_first else _exposure(keys, held, result, profile.confirmed)

        # An incomplete comparison must not obscure an expired or unsuccessful SEC check.
        coverage = {k: "Comparison incomplete" if k in incomplete and status == "Checked" else status
                    for k, status in coverage.items()}
        signals = {(i.ticker, i.sec_cik): item for i, item, _ in reports or () if item.baseline}
        if sources is None:
            sources = quarter_sources(snapshots, versions)

        @functools.cache
        def year_ago(entry):
            identity = entry.ticker, entry.sec_cik
            return prior_year_estimate_basis(companies[identity], [entry], sources.get(identity),
                                             inventories.get(identity), now)

        @functools.cache
        def lesson_source(entry):
            from src.holdings_expectations import _lesson_at_lock
            identity = entry.ticker, entry.sec_cik
            return _lesson_at_lock(entry, companies[identity], entries, sources.get(identity),
                                   inventories.get(identity), now, project_root)

        @functools.cache
        def previous_quarter(entry):
            identity = entry.ticker, entry.sec_cik
            return _previous_release_quarter(companies[identity], entry, available[identity][0], sources[identity],
                                             inventories[identity], summaries[identity], now)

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
            growth, delta = _operating_changes(period)
            if delta is not None and status == "Checked":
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
        if margins:
            _profit_drivers(st, companies, available, inventories, checks, coverage, now)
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
        estimates, matched, operating = {}, set(), {}
        declines = {k: d for k, d in (declines or {}).items() if k in available
                    and available[k][0].end == d.end and available[k][0].source_url == d.source_url
                    and _utc_timestamp(available[k][1]["accepted_at"]) == d.accepted_at}
        peers = {}
        if kind == "quarterly" and profile.confirmed and summaries and entries is not None:
            peers = _unforecasted_peers(companies, available, entries, declines, inventories, checks, coverage, now)
        compare_quarters = kind == "quarterly" and bool(entries or declines or peers)
        if compare_quarters:
            estimates, matched = _estimate_comparisons(companies, available, entries, sources, inventories,
                                                      checks, coverage, now)
            operating = _checked_tests((estimates[k] for k in matched), profile, project_root, now, daily_tests)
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
        guidance_review = None
        if coverage[key] == "Checked":
            if kind == "quarterly":
                from src.holdings_guidance import render_guidance_review
                verified = estimates.get(key) if key in matched else None
                guidance_review = render_guidance_review(st, issuer, period, verified, sources[key],
                                                         inventories.get(key), checks.get(key, {}), now, project_root)
                if profile.confirmed:
                    checked = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage[key], now)
                    if checked and original_period_filing(checked, period.end) == anchor:
                        from src.holdings_business_history import render_quarter_measures
                        render_quarter_measures(st, project_root, key, period, accepted, now, verified,
                                                profile_revision=profile.revision,
                                                evidence=(snapshots[key]["snapshot_id"], checked["packet_digest"]))
            reading = next((r for i, _, r in reports or () if (i.ticker, i.sec_cik) == key), None)
            if reading and reading[0] is not None and reading[2] == period.source_url:
                status = "met" if reading[0] else "not met"
                st.text(f"Watched KPI · Threshold {status} · {reading[1]}", width="stretch")
        if comparison := estimates.get(key):
            if comparison.accepted_at == accepted:
                if key in matched:
                    from src.holdings_earnings_challenge import render_challenge
                    from src.holdings_operating_test import render_operating_replay
                    render_operating_replay(st, ((f, operating.get(f.entry)) for f in comparison.figures))
                    render_challenge(st, issuer, comparison, sources[key], inventories[key], now,
                                     entries=entries, project_root=project_root)
                    if profile.confirmed and any(f.entry.filing_review_ref for f in comparison.figures):
                        from src.holdings_filing_feedback import FilingOutcome, render_filing_feedback
                        outcomes = (FilingOutcome(f.entry, f.reported, period, accepted) for f in comparison.figures)
                        render_filing_feedback(st, outcomes, project_root, now,
                                               selection=(key, period.accession, profile.revision))
                else:
                    st.caption("Refresh the filing check before scoring these locked estimates.")
                cache = {}
                for line, figure in zip(comparison.lines, comparison.figures, strict=True):
                    if key not in matched:
                        line = f"{figure.label} · Expected USD {figure.target:,f}"
                    st.text("My estimate · " + line, width="stretch")
                    if figure.entry.review_when:
                        st.caption(figure.entry.test_label(figure.reported if key in matched else None,
                                                           today=now.date(), accepted_at=comparison.accepted_at))
                    if figure.entry.low_usd:
                        outcome = figure.entry.range_result(figure.reported) if key in matched else "Check filing first"
                        st.caption(f"{figure.entry.range_label} · {outcome}")
                    thesis = render_estimate_context(st, figure.entry, project_root, cache)
                    if key in matched and figure.entry.measure_ref:
                        from src.holdings_operating_test import render_operating_test
                        render_operating_test(st, figure, operating.get(figure.entry))
                    if key in matched:
                        from src.holdings_explanation_search import render_explanation_search
                        evidence = snapshots[key]["snapshot_id"], inventories[key]["packet_digest"]
                        render_explanation_search(st, figure, (summaries or {}).get(key), anchor, now,
                                                  (*evidence, profile.revision), operating=operating.get(figure.entry),
                                                  year_ago=year_ago, guidance_review=guidance_review,
                                                  lesson_source=lesson_source if profile.confirmed else None,
                                                  previous_quarter=previous_quarter)
                    if thesis and key in matched:
                        from src.holdings_estimate_outcomes import render_estimate_outcome
                        render_estimate_outcome(st, figure, thesis, anchor, profile=profile, evidence=evidence,
                                                inventory=inventories[key], project_root=project_root, now=now,
                                                operating=operating.get(figure.entry))
            if comparison.gap:
                st.caption(comparison.gap)
        # Populate the earlier comparison after any confirmed assessment has been read back.
        rising = None
        if compare_quarters:
            with estimate_panel:
                from src.holdings_estimate_exposure import render_estimate_exposure
                from src.holdings_growth_review import compare_saved_growth
                assessments = _estimate_table(st, companies, available, estimates, matched, entries, project_root,
                                              now, operating, assessment_cache)
                valuation = functools.partial(compare_saved_growth, companies.values(), profile, checks, versions,
                                              inventories=inventories, coverage=coverage, now=now,
                                              project_root=project_root, state=st.session_state)

                eligible = matched | declines.keys() | peers.keys()
                rising = render_estimate_exposure(
                    st, companies, estimates, matched, profile, result, business_first=business_first,
                    root=project_root, summaries=summaries, now=now, anchors={k: available[k][1] for k in eligible},
                    valuation=valuation if versions else None, operating=operating, assessments=assessments,
                    quarters={k: available[k][0] for k in eligible}, lesson_source=lesson_source, year_ago=year_ago,
                    declines=declines, peers=peers)
        if not business_first:
            render_filing_moves(st, issuer, period.form, accepted, moves)
        return rising
