"""Group verified personal forecast gaps without summing company earnings across holdings."""
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_concentration import stock_exposure
from src.holdings_events import _market_day
from src.holdings_scenarios import scenario_rate, scenario_weight
from src.holdings_sessions import close_time, trading_day
from src.monitor_brief import research_values


def _gaps(figures, ranges):
    return tuple((figure, figure.entry.range_distance(figure.reported) if ranges else figure.difference)
                 for figure in figures if not ranges or figure.entry.low_usd)


def _direction(gaps, ranges):
    if not gaps:
        return "Unavailable"
    below = any(gap < 0 for _, gap in gaps)
    above = any(gap > 0 for _, gap in gaps)
    if below and above:
        return "Mixed"
    if below or above:
        return "Below" if below else "Above"
    return "Within" if ranges else "Matched"


def _distribution(st, comparisons, values, ranges):
    groups = {}
    for key, gaps in comparisons.items():
        groups.setdefault(_direction(gaps, ranges), []).append(key)
    rows = []
    for label in ("Below", "Mixed", "Matched", "Within", "Above", "Unavailable"):
        if keys := groups.get(label):
            weight = (scenario_weight(stock_exposure(values, keys)[1]),) if values else ()
            rows.append((label, ", ".join(k[0] for k in keys), *weight))
    columns = ("Result", "Holdings", *(("Stock weight",) if values else ()))
    st.html(view._wrap(view._table("Stock exposure by forecast result", columns, rows)))


def _ranges(st, comparisons, estimates, values):
    rows = []
    has_rules = any(f.entry.review_when for gaps in comparisons.values() for f, _ in gaps)
    checked = 0
    exceptions, choices = {}, {}
    for key, gaps in comparisons.items():
        for figure, gap in gaps:
            entry = figure.entry
            low, high = (view.exact_usd(Decimal(n)) for n in (entry.low_usd, entry.high_usd))
            rule = ("—", "—") if has_rules else ()
            hit = entry.test_result(figure.reported)
            if hit is not None:
                checked += 1
                rule = f"{entry.review_when} {view.exact_usd(Decimal(entry.review_usd))}", "Met" if hit else "Not met"
                if bool(gap) != hit:
                    label = "Inside range with review trigger" if hit else "Outside range without review trigger"
                    exceptions.setdefault(label, []).append(key)
                    name = f"{key[0]} · {figure.label} · {entry.end}"
                    choices[name] = figure, estimates[key].source_url, estimates[key].accepted_at
            rows.append((key[0], entry.end, figure.label, f"{low} to {high}", view.exact_usd(figure.reported),
                         view.exact_usd(gap, signed=True) if gap else "Within", *rule))
    if rows:
        columns = ("Holding", "Quarter end", "Figure", "My range", "Reported", "Outside by")
        if has_rules:
            columns += ("Locked rule", "Review condition")
        st.html(view._wrap(view._table("Reported amounts against my ranges", columns, rows)))
        st.caption("Outside by shows the difference from the nearest endpoint. Both endpoints count as within.")
    if not choices:
        return
    for label, keys in exceptions.items():
        distinct = tuple(dict.fromkeys(keys))
        weight = f" · {scenario_weight(stock_exposure(values, distinct)[1])} of all stock value" if values else ""
        st.caption(f"{label} · {len(keys)} of {checked} forecasts with rules · "
                   + ", ".join(key[0] for key in distinct) + weight)
    st.caption("Equality leaves the condition unmet. A one-sided rule can intentionally ignore some misses. "
               "Each stock counts once per group. Groups can overlap.")
    scope = sha256(repr(choices).encode()).hexdigest()[:24]
    name = st.selectbox("Revisit a range and review condition", list(choices), index=None,
                        key="hp-range-exception-" + scope)
    if name:
        figure, source, accepted = choices[name]
        entry = figure.entry
        reasons = (("Original assumption", entry.reason), ("Alternative", entry.alternative),
                   ("What I changed", entry.lesson_change))
        st.text("\n".join([entry.test_label(figure.reported, accepted_at=accepted), entry.range_result(figure.reported),
                           *(f"{title} · {text}" for title, text in reasons if text)]), width="stretch")
        st.link_button(f"Check the original 10-Q · {entry.ticker} · {entry.end}", source,
                       key="hp-range-source-" + scope)


def _guidance_at_lock(st, comparisons, root, now):
    """Keep income misses separate from revenue, and preserve the guidance known at each lock."""
    from src.holdings_guidance import _REVENUE, _at_lock, saved_guidance

    revenue = {key: (f, gap) for key, gaps in comparisons.items() for f, gap in gaps if f.basis in _REVENUE}
    if not revenue or not st.checkbox("Check revenue against guidance at forecast lock", key="hp-forecast-guidance"):
        return {}, {}
    try:
        history, _ = saved_guidance(root)
        history = tuple(row for row in history if _utc_timestamp(row.saved_at) <= now)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify guidance at lock. Check the saved history in Financials.")
        return {}, {}
    matched, versions = {}, {}
    for key, (figure, gap) in revenue.items():
        entry = figure.entry
        versions[key] = tuple(row for row in history if row.identity == key
                              and (row.start, row.end, row.basis) == (entry.start, entry.end, entry.basis))
        prior = _at_lock(versions[key], entry)
        locked = _utc_timestamp(entry.saved_at)
        later = tuple(row for row in versions[key] if _utc_timestamp(row.saved_at) >= locked)
        matched[key] = figure, gap, prior, later
    return matched, versions


def _later_guidance(st, revenue):
    """Measure revisions against reported revenue. Never rescore a personal estimate against later guidance."""
    from src.holdings_guidance import _distance, _interruption_sources, _midpoint_error, _same_bounds, coverage_change

    rows, sources, held, wider = [], [], [], []
    changes = []
    interruptions = []
    for (ticker, _), (figure, _, prior, later) in revenue.items():
        if not later or not prior:
            continue
        latest = later[-1]
        lock_day = _utc_timestamp(figure.entry.saved_at).date()
        if interrupted := _interruption_sources((prior, *later)):
            interruptions.extend(interrupted)
            reason = ("Guidance was withdrawn at lock. A reissue cannot replace the missing range."
                      if prior.withdrawn else "A withdrawal interrupted guidance.")
            held.append(f"{ticker} · {reason}")
            continue
        if _utc_timestamp(latest.saved_at).date() >= _iso_date(latest.end):
            held.append(f"{ticker} · The latest guidance was recorded on or after quarter end.")
            continue
        if _iso_date(latest.published) <= lock_day:
            # Already shown with the timing gaps, not a demonstrable post-lock revision.
            continue
        sources.append(latest)
        if _same_bounds(prior, latest):
            held.append(f"{ticker} · Same bounds as at lock. The latest range is excluded from revisions.")
            continue
        actual = figure.reported
        change = (Decimal(latest.high) - Decimal(latest.low)) - (Decimal(prior.high) - Decimal(prior.low))
        gap, revised = _distance(prior, actual), _distance(latest, actual)
        error, final = _midpoint_error(prior, actual), _midpoint_error(latest, actual)
        if change > 0 and revised < gap and final >= error:
            wider.append(ticker)
        if explanation := coverage_change(prior, latest, actual):
            changes.append(f"{ticker} · {latest.end} · {explanation}")
        rows.append((ticker, latest.end, latest.interval, view.exact_usd(change, signed=True),
                     *(view.exact_usd(value) for value in (gap, revised, error, final))))
    if not rows and not held:
        return
    with st.expander("Did later guidance get closer to reported revenue?"):
        if rows:
            columns = ("Holding", "Quarter end", "Later guidance", "Width change", "Gap at lock",
                       "Later gap", "Midpoint error at lock", "Later midpoint error")
            st.html(view._wrap(view._table("Guidance changes after forecast lock", columns, rows)))
            st.caption("Each gap is the distance from reported revenue to the range, zero inside. "
                       "Midpoint error is the absolute difference from the calculated range midpoint. "
                       "Only the latest uninterrupted revision published after the UTC lock day and recorded "
                       "before quarter end qualifies. Your original comparison stays fixed.")
            if wider:
                st.caption(f"{', '.join(wider)} · The range widened and the gap shrank without a closer midpoint.")
            if changes:
                st.caption("To check what changed coverage, replace only the midpoint or only the width "
                           "of the range on file at lock. These are hypothetical ranges.")
                for detail in changes:
                    st.caption(detail)
        for message in held:
            st.caption(message)
        for row in interruptions:
            label = "Withdrawal" if row.withdrawn else "Reissue"
            timing = " · Retrospective" if _utc_timestamp(row.saved_at).date() >= _iso_date(row.end) else ""
            st.link_button(f"{label} · {row.ticker} · Published {row.published} · Recorded {row.saved_at}{timing}",
                           row.source, key=f"hp-forecast-interruption-{row.sec_cik}-{row.published}")
        for row in sources:
            st.link_button(f"Later guidance · {row.ticker} · Published {row.published} · Recorded {row.saved_at}",
                           row.source, key="hp-revised-guide-" + row.sec_cik)


def _outside_estimates(st, revenue, matched):
    """Use each issuer's own locked reference, without pooling dollar errors across companies."""
    from src.holdings_guidance import _boundary_test, _departure_outcome, _error_comparison, _outside_boundary

    rows, outcomes, reasons = [], {}, {}
    for key, (figure, _, guide, _) in revenue.items():
        bound = _outside_boundary(guide, figure.target)
        if bound is None:
            continue
        entry = figure.entry
        timing = "Before" if _utc_timestamp(entry.saved_at).date() < _iso_date(entry.start) else "During"
        side = "Above" if figure.target > bound else "Below"
        difference, result = _error_comparison(figure.reported, figure.target, bound)
        outcomes.setdefault((timing, side), []).append(difference)
        rows.append((key[0], entry.end, timing, side, view.exact_usd(figure.target), view.exact_usd(bound),
                     view.exact_usd(figure.reported), _departure_outcome(guide, figure.target, figure.reported), result))
        if entry.reason or entry.alternative or entry.lesson_change:
            reasons[key] = figure, guide
    if not rows:
        return
    with st.expander("Were my estimates outside guidance closer to reported revenue?"):
        st.caption(f"{len(rows)} of {matched} paired estimates were outside guidance at lock. "
                   "Compare absolute errors against the nearest boundary to your estimate. "
                   "Estimates on a boundary count as inside.")
        columns = ("Holding", "Quarter end", "Locked vs quarter", "Side", "My estimate", "Nearest bound",
                   "Reported", "Result vs range at lock", "My absolute error vs bound")
        st.html(view._wrap(view._table("Outside revenue estimates across holdings", columns, rows)))
        for (timing, side), results in outcomes.items():
            st.caption(f"{timing} the quarter · {side} guidance · {sum(d > 0 for d in results)} closer · "
                       f"{sum(d < 0 for d in results)} farther · {results.count(0)} tied")
        st.caption("Each holding counts once using its own quarter and the UTC lock date. "
                   "These results alone cannot establish forecasting skill.")
        if not reasons:
            return
        scope = sha256(repr(reasons).encode()).hexdigest()[:24]
        selected = st.selectbox("Revisit a forecast outside guidance", tuple(reasons), index=None,
                                format_func=lambda key: key[0], key="hp-outside-reason-" + scope)
        if selected:
            figure, guide = reasons[selected]
            entry = figure.entry
            st.caption(f"{entry.ticker} · Quarter ending {entry.end} · Locked {entry.saved_at}")
            details = (("Original assumption", entry.reason), ("Alternative", entry.alternative),
                       ("How I applied an earlier lesson", entry.lesson_change))
            st.text("\n".join(f"{label} · {text}" for label, text in details if text), width="stretch")
            st.text(_boundary_test(guide, figure.target, figure.reported), width="stretch")
            st.caption("Which part of the reasoning still holds after checking the filing? "
                       "A smaller error alone cannot establish why the result changed.")


def _range_coverage(st, revenue, values):
    from src.holdings_guidance import range_coverage

    rows, groups = [], {}
    for key, (figure, _, guide, _) in revenue.items():
        coverage = range_coverage(figure.entry, guide, figure.reported)
        if coverage is None:
            continue
        mine, guidance, label, width, change = coverage
        rows.append((key[0], figure.entry.end, view.exact_usd(mine), view.exact_usd(guidance), label, width, change))
        if width != "—":
            groups.setdefault((label, width), []).append(key)
    if not rows:
        return
    with st.expander("When only one range covered revenue, was it wider?"):
        columns = ("Holding", "Quarter end", "My width", "Guidance width", "Covered revenue", "Covering range",
                   "What flips coverage?")
        st.html(view._wrap(view._table("Revenue range coverage at forecast lock", columns, rows)))
        st.caption("When only one range covered the result, the last column shows what would change coverage "
                   "starting from guidance. It tests your range midpoint and width separately. "
                   "Both endpoints count. Your point estimate can differ from your midpoint.")
        for (label, width), keys in groups.items():
            weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
            st.caption(f"{label} · {width} · " + ", ".join(k[0] for k in keys) + weight)


def _guidance(st, revenue, estimates, values, ranges):
    from src.holdings_guidance import _result, render_recording_gaps

    if not revenue:
        return
    rows, sources, groups = [], [], {}
    basis = "range" if ranges else "estimate"
    matched = 0
    for key, (figure, gap, guide, _) in revenue.items():
        entry = figure.entry
        mine = view.exact_usd(figure.target)
        if ranges:
            mine = " to ".join(view.exact_usd(Decimal(n)) for n in (entry.low_usd, entry.high_usd))
        distance = "Within range" if ranges else "Matched"
        if gap:
            distance = view.exact_usd(abs(gap)) + (" below" if gap < 0 else " above")
        actual = figure.reported
        versus = "—"
        if guide:
            sources.append((key, guide, entry, estimates[key]))
        if guide and not guide.withdrawn:
            matched += 1
            versus = _result(guide, actual)
            if gap < 0:
                if actual < Decimal(guide.low):
                    label = "Below both"
                elif actual > Decimal(guide.high):
                    label = f"Below my {basis} but above guidance"
                else:
                    label = f"Below my {basis} but within guidance"
                groups.setdefault(label, []).append(key)
        rows.append((key[0], entry.end, mine, guide.interval if guide else "None on file",
                     view.exact_usd(actual), distance, versus))
    columns = ("Holding", "Quarter end", "My " + basis, "Guidance at lock", "Reported", "vs mine", "vs guidance")
    st.html(view._wrap(view._table("Revenue vs guidance on file at forecast lock", columns, rows)))
    st.caption(f"Active guidance for {matched} of {len(revenue)} checked revenue forecasts. "
               "Uses your last transcription saved strictly before each lock for the same fiscal dates and "
               "revenue definition. A withdrawal leaves no active range. Later revisions are shown separately.")
    for label, keys in groups.items():
        weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
        st.caption(f"{label} · " + ", ".join(k[0] for k in keys) + weight)
    if ranges:
        _range_coverage(st, revenue, values)
    else:
        _outside_estimates(st, revenue, matched)
    render_recording_gaps(st, ((figure.entry, later) for figure, _, _, later in revenue.values()))
    _later_guidance(st, revenue)
    if sources:
        with st.expander("Check guidance timing and revenue filings"):
            for key, guide, entry, review in sources:
                st.caption(f"{key[0]} · {entry.basis} · Recorded {guide.saved_at} · Locked {entry.saved_at}")
                with st.container(horizontal=True):
                    st.link_button(f"At lock · {key[0]} · Published {guide.published}", guide.source,
                                   key="hp-forecast-guide-" + key[1])
                    st.link_button(f"10-Q · {key[0]} · {review.end}", review.source_url,
                                   key="hp-forecast-guide-filing-" + key[1])


def _release_dates(summaries, anchors, estimates):
    """Use owner-recorded release days only for the exact checked original quarterly filing."""
    dates = {}
    for key, anchor in (anchors or {}).items():
        item = (summaries or {}).get(key)
        review = estimates.get(key)
        if (item and review and anchor["form"] == "10-Q" and not anchor.get("amendment")
                and item["accession"] == anchor["accession"] and str(item["end"]) == review.end == anchor["period_end"]
                and item["history"][-1]["end"] == item["end"]
                and review.accepted_at == _utc_timestamp(anchor["accepted_at"])
                and item["end"] <= item["released"] <= _market_day(review.accepted_at)):
            dates[key] = item["released"], item["history"][-1]["source"]
    return dates


def _release_timing(saved, release):
    if not release:
        return "Unknown"
    day = _market_day(saved)
    when = "Before" if day < release[0] else "After" if day > release[0] else "Same day"
    return f"{when} · {release[0]}"


def _timing(st, groups, comparisons, estimates, releases, unforecasted):
    rows = []
    for group in groups:
        saved = _utc_timestamp(group.saved_at)
        for link in group.links:
            key = link.identity
            count = timing = end = "—"
            gaps = comparisons[key]
            if gaps or key in unforecasted:
                review = unforecasted.get(key) or estimates[key]
                end = review.end
                if gaps:
                    later = sum(saved < _utc_timestamp(f.entry.saved_at) for f, _ in gaps)
                    count = f"{later} of {len(gaps)}"
                else:
                    count = "No forecast"
                timing = "Before" if saved < review.accepted_at else "At or after"
            release = _release_timing(saved, releases.get(key)) if gaps or key in unforecasted else "—"
            rows.append((link.ticker, group.event, saved.strftime("%Y-%m-%d %H:%M:%S"), end,
                         *((release,) if releases else ()), count, timing))
    columns = ("Holding", "Assumption", "Link saved · UTC", "Quarter end",
               *(("Link vs release · ET",) if releases else ()), "Estimates locked later", "Link vs SEC acceptance")
    st.html(view._wrap(view._table("Shared assumptions and forecast timing", columns, rows)))
    st.caption("Timing uses each saved link and the checked 10-Q. The company may have announced results earlier. "
               "An earlier link alone cannot show that it informed the forecast.")


def filing_key(key, review):
    return key, review.end, review.accepted_at, review.source_url


def _opposing_results(groups, quarters, filings, displayed):
    """Compare one saved assumption and the same operating measure on identical fiscal intervals."""
    from src.holdings_post_earnings import _operating_changes

    for group in groups:
        saved = _utc_timestamp(group.saved_at)
        windows = {}
        for link in group.links:
            key = link.identity
            quarter, filing = quarters.get(key), filings.get(key)
            if (not quarter or not quarter.comparison_window or not filing or saved >= filing.accepted_at
                    or (quarter.end, quarter.source_url) != (filing.end, filing.source_url)):
                continue
            window = quarter.comparison_window, quarter.revenue_label, quarter.currency
            windows.setdefault(window, {})[key] = _operating_changes(quarter)
        for (dates, _, _), results in windows.items():
            for index, (metric, unit) in enumerate((("Revenue YoY", "%"), ("Margin YoY", " pp"))):
                weaker, stronger = [], []
                for key, changes in results.items():
                    value = changes[index]
                    if value is None or not round(value, 2):
                        continue
                    label = f"{key[0]} {view.pct(value, unit=unit)}"
                    if value > 0:
                        stronger.append(label)
                    elif key in displayed and displayed[key].increases == 2:
                        weaker.append(label)
                if weaker and stronger:
                    yield group.event, dates[2], metric, ", ".join(weaker), ", ".join(stronger)


def _linked_results(st, groups, comparisons, quarters, ranges, values, displayed, unforecasted, estimates):
    """One row per holding even if several current assumptions name it."""
    from src.holdings_post_earnings import _operating_changes

    rows, lower, combined, sources = [], [], [], []
    for key, gaps in comparisons.items():
        events = ", ".join(group.event for group in groups if any(link.identity == key for link in group.links))
        quarter = quarters.get(key) if gaps or key in unforecasted else None
        change = displayed.get(key) if displayed else None
        start = end = "—"
        growth = margin = None
        if quarter:
            start, end = quarter.start, quarter.end
            growth, margin = _operating_changes(quarter)
            sources.append((key, quarter))
            if any(n is not None and round(n, 2) < 0 for n in (growth, margin)):
                lower.append(key)
                if change and change.increases == 2:
                    combined.append(key)
        result = "No forecast" if key in unforecasted else _direction(gaps, ranges)
        row = (key[0], events, start, end, view.pct(growth), view.pct(margin, unit=" pp"), result)
        if displayed is not None:
            row += (change.comparison, change.current["price_date"]) if change else ("Unavailable", "—")
        rows.append(row)
    columns = ("Holding", "Linked events", "Start", "Quarter end", "Revenue YoY", "Margin YoY",
               "vs my range" if ranges else "vs my estimate")
    if displayed is not None:
        columns += ("EPS growth required", "Close")
    st.html(view._wrap(view._table("Operating changes across linked holdings", columns, rows)))
    for label, keys in (("Lower revenue or operating margin YoY", lower),
                        ("Lower revenue or margin and higher required growth at both exit P/Es", combined)):
        if keys:
            weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
            st.caption(f"{label} · {', '.join(k[0] for k in keys)}{weight}")
    st.caption("Each issuer uses its own fiscal dates and checked year-ago comparison. A dash means missing evidence. "
               "A link can postdate the quarter. These overlaps cannot establish a common cause.")
    if combined:
        contrasts = list(_opposing_results(groups, dict(sources), estimates | unforecasted, displayed))
        if contrasts:
            title = "Opposite operating changes when required EPS growth rose"
            columns = ("Assumption", "Quarter end", "Measure", "Down · Higher growth at both P/Es", "Up · Linked peers")
            st.html(view._wrap(view._table(title, columns, contrasts)))
            st.caption("The link predates SEC acceptance for both sides. Current and year-ago dates match. "
                       "Only the declining side needs a valuation. Did the roles you saved predict opposite effects? "
                       "Check each company’s test before revising the assumption.")
    if sources:
        with st.expander("Check the linked quarters and prior-year filings"):
            for key, quarter in sources:
                st.link_button(f"{key[0]} · 10-Q · {quarter.end}", quarter.source_url, key="hp-linked-q-" + key[1])
                if quarter.prior_source and any(n is not None for n in _operating_changes(quarter)):
                    st.link_button(f"{key[0]} · Year ago · {quarter.prior_end}", quarter.prior_source,
                                   key="hp-linked-prior-" + key[1])


def _quarterly_sales(st, comparisons, displayed, operating, values, ranges, sources):
    """Keep a quarter's revenue result separate from the full-year pace needed at each P/E."""
    from src.holdings_growth_review import _sales_paces
    from src.holdings_guidance import _REVENUE
    from src.holdings_portfolio_valuation import _multiple

    rows, faster, included = [], [], []
    for key in operating:
        change = displayed[key]
        revenue = [(f, gap) for f, gap in comparisons[key] if f.basis in _REVENUE]
        if len(revenue) != 1 or not change.sales:
            continue
        (figure, gap), = revenue
        if change.sales.definition != ("us-gaap", figure.basis):
            st.caption(f"{key[0]} · Quarterly and annual revenue definitions differ. Check both filings.")
            continue
        lower, higher = (_sales_paces(change, index) for index in (0, 1))
        if not lower or not higher:
            continue
        pace = lower[0]
        result = "Within" if ranges and not gap else view.exact_usd(gap, signed=True)
        entry = figure.entry
        rows.append((key[0], entry.end, result, change.current["period_end"], scenario_rate(pace), change.end,
                     f"{_multiple(change.plan.low)} · {scenario_rate(lower[2])}",
                     f"{_multiple(change.plan.high)} · {scenario_rate(higher[2])}"))
        if gap >= 0 and min(lower[2], higher[2]) - pace >= Decimal(".005"):
            faster.append(key)
        if change.current["period_start"] <= entry.start and entry.end <= change.current["period_end"]:
            included.append(key[0])
        for end, url in change.sales_sources[1:-1]:
            sources.append((key[0], "10-K", end, url))
    if not rows:
        return
    columns = ("Holding", "Quarter end", "Outside range" if ranges else "vs estimate", "Latest 10-K end",
               "Filed sales growth", "Exit", "Lower P/E · Needed", "Higher P/E · Needed")
    st.html(view._wrap(view._table("Quarterly revenue and annual sales requirements", columns, rows)))
    st.caption("Filed sales growth is the compound annual pace since the plan’s base 10-K. "
               "Each required pace runs from the latest 10-K through exit at the saved margin and diluted shares. "
               "The quarterly gap uses only your revenue forecast.")
    if faster:
        weight = f" · {scenario_weight(stock_exposure(values, faster)[1])} of all stock value" if values else ""
        level = "within or above your range" if ranges else "at or above your estimate"
        st.caption(f"{', '.join(k[0] for k in faster)}{weight} · Quarterly revenue was {level}. "
                   "The current valuation still requires faster annual sales growth at both exit multiples.")
    if included:
        st.caption(f"{', '.join(included)} · The latest fiscal year includes the quarter shown. "
                   "The two results share evidence.")


def _filing_revisions(st, revisions, comparisons, values, ranges, releases, *, guidance, versions):
    """A later plan may explain changed assumptions. It must never rescore a quarter."""
    from src.holdings_growth_review import render_revision_pairs

    if not revisions or not st.checkbox("Compare plans revised after this 10-Q", key="hp-forecast-revisions"):
        return
    rows, pairs, sources = [], [], {}
    for key, (review, latest) in revisions.items():
        earlier = latest.previous
        pairs.append((earlier, latest))
        saved = _utc_timestamp(earlier.plan.saved_at)
        updated = _utc_timestamp(latest.plan.saved_at)
        result = _direction(comparisons[key], ranges) if comparisons[key] else "No forecast"
        rows.append((key[0], review.end, result, saved.strftime("%Y-%m-%d %H:%M:%S"),
                     _release_timing(saved, releases.get(key)), review.accepted_at.strftime("%Y-%m-%d %H:%M:%S"),
                     updated.strftime("%Y-%m-%d %H:%M:%S"), latest.current["price_date"]))
        sources[key, "10-Q", review.end] = review.source_url
        if key in releases:
            day, url = releases[key]
            sources[key, "Release", day] = url
        for annual in (earlier.before, latest.before, latest.current):
            sources[key, "10-K", annual["period_end"]] = annual["filing_ref"]
    columns = ("Holding", "Quarter end", "Quarter result", "Earlier plan · UTC", "Earlier vs release · ET",
               "SEC acceptance · UTC", "Revised plan · UTC", "Close")
    st.html(view._wrap(view._table("Valuation revisions around a checked 10-Q", columns, rows)))
    st.caption("The latest two plans were saved on opposite sides of SEC acceptance. The release may have come "
               "earlier. Check what changed in the business before attributing a revision to this filing. "
               "These revisions stay outside Daily research checks.")
    removed = render_revision_pairs(st, pairs, comparisons, values)
    if removed and guidance:
        from src.holdings_plan_guidance import render_revision_guidance
        render_revision_guidance(st, revisions, removed, guidance, versions)
    with st.expander("Check the filings for these revisions"):
        for ((ticker, cik), form, day), url in sources.items():
            st.link_button(f"{ticker} · {form} · {day}", url, key=f"hp-revision-{cik}-{form}-{day}")


def _after_filing(st, comparisons, estimates, values, ranges, valuation, releases, before_only, declines,
                  *, guidance, versions):
    """Keep a quarterly forecast gap distinct from a change in an annual EPS requirement."""
    from src.holdings_growth_review import render_operating_plan_review, render_price_test
    from src.holdings_portfolio_valuation import _multiple

    plans, changes, missing = valuation
    if not plans:
        st.caption("Save assumptions in Valuation before a later 10-Q to compare required earnings growth here.")
        return None, {}, {}
    rows, flagged, sources, weaker = [], [], [], []
    revisions = {}
    displayed = {}
    rising = {}
    for key, gaps in comparisons.items():
        decline = declines.get(key)
        if not gaps and not decline:
            continue
        ticker = key[0]
        review = decline or estimates[key]
        plan = plans.get(key)
        if plan and _utc_timestamp(plan.saved_at) >= review.accepted_at:
            st.caption(f"{ticker} · The latest valuation was not saved before SEC acceptance of this 10-Q.")
            latest = changes.get(key)
            if not before_only and latest and latest.previous and review.source_url:
                day = _iso_date(latest.current["price_date"])
                if trading_day(day) and close_time(day) > review.accepted_at:
                    revisions[key] = review, latest
            continue
        if key in missing:
            st.caption(f"{ticker} · {missing[key]}")
            continue
        change = changes[key]
        day = _iso_date(change.current["price_date"])
        if not trading_day(day) or close_time(day) <= review.accepted_at:
            st.caption(f"{ticker} · A verified close after SEC acceptance is needed.")
            continue
        effects = [f"{_multiple(old[0])} · {scenario_rate(new[2] - old[2], ' pp')}"
                   for old, new in zip(change.original, change.updated, strict=True)]
        saved = _utc_timestamp(plan.saved_at)
        release = releases.get(key)
        timing = _release_timing(saved, release)
        if before_only and (not release or _market_day(saved) >= release[0]):
            st.caption(f"{ticker} · {timing} · Cannot establish a plan before the recorded release day.")
            continue
        displayed[key] = change
        result = _direction(gaps, ranges)
        if decline:
            labels = ["No forecast"]
            if decline.revenue_declined:
                labels.append(f"Revenue {view.pct(decline.revenue_yoy)} YoY")
            if decline.margin_declined:
                labels.append(f"Margin {view.pct(decline.margin_change, unit=' pp')} YoY")
            result = " · ".join(labels)
        rows.append((ticker, review.end, result, saved.strftime("%Y-%m-%d %H:%M:%S"),
                     *((timing,) if releases else ()), review.accepted_at.strftime("%Y-%m-%d %H:%M:%S"),
                     day, change.end, *effects, change.comparison))
        if release:
            sources.append((ticker, "Release", *release))
        if review.source_url:
            sources.append((ticker, "10-Q", review.end, review.source_url))
        for annual in (change.before, change.current):
            item = (ticker, "10-K", annual["period_end"], annual["filing_ref"])
            if item not in sources:
                sources.append(item)
        if change.increases == 2:
            rising[filing_key(key, review)] = day
            if decline:
                weaker.append(key)
            elif any(gap < 0 for _, gap in gaps):
                flagged.append(key)
    by_ticker = {ticker: amount for (ticker, _), amount in values.items()}
    if len(by_ticker) != len(values):
        by_ticker = {}
    _filing_revisions(st, revisions, comparisons, by_ticker, ranges, releases, guidance=guidance, versions=versions)
    if not rows:
        return None, {}, {}
    columns = ("Holding", "Quarter end", "Quarter result", "Plan saved · UTC",
               *(("Plan vs release · ET",) if releases else ()), "10-Q accepted · UTC", "Close", "Exit",
               "Lower P/E · Change", "Higher P/E · Change", "Growth required")
    st.html(view._wrap(view._table("Quarterly results and annual growth requirements", columns, rows)))
    if weaker:
        weight = f" · {scenario_weight(stock_exposure(values, weaker)[1])} of all stock value" if values else ""
        st.caption(f"Lower revenue or margin without a forecast · {', '.join(k[0] for k in weaker)}{weight}. "
                   "Both exit multiples require faster annual EPS growth. Which operating change would close the gap?")
    if flagged:
        weight = f" · {scenario_weight(stock_exposure(values, flagged)[1])} of all stock value" if values else ""
        basis = "range" if ranges else "estimate"
        st.caption(f"{', '.join(k[0] for k in flagged)}{weight} · At least one result below your {basis} "
                   "and higher annual EPS growth required at both exit multiples.")
    st.caption("Growth changes are percentage points since each saved plan. The plan predates SEC acceptance, "
               "but the company may have announced results earlier. The quarter is never annualized. "
               "This comparison cannot establish what caused the change. Open Valuation to separate changes "
               "in annual earnings, time and price.")
    shortfalls = render_operating_plan_review(st, displayed, comparisons, values, widget_key="hp-forecast-operating")
    if shortfalls:
        _quarterly_sales(st, comparisons, displayed, shortfalls, values, ranges, sources)
    if ranges:
        names = [k[0] for k, count in shortfalls.items() if count and _direction(comparisons[k], True) == "Within"]
        if names:
            st.caption(f"{', '.join(names)} · All compared results were within your ranges, but the saved "
                       "operating plan falls short of at least one current exit EPS target. "
                       "Which longer-term assumption needs another look?")
    render_price_test(st, displayed.values(), by_ticker, key="hp-forecast-price-test")
    with st.expander("Check the quarterly and annual filings"):
        for ticker, form, end, url in sources:
            st.link_button(f"{ticker} · {form} · {end}", url, key=f"hp-forecast-source-{ticker}-{form}-{end}")
    # A zero count is a verified plan too. Do not expose plans from a closed or held comparison.
    visible_plans = {filing_key(k, declines.get(k) or estimates[k]): displayed[k] for k in shortfalls}
    return rising, displayed, visible_plans


def _guidance_shortfalls(st, revenue, estimates, values, ranges, rising):
    """Use the same checked 10-Q and post-filing close as the visible growth comparison."""
    rows = []
    paired = 0
    mine = "My range" if ranges else "My estimate"
    for key, (figure, gap, guide, _) in revenue.items():
        review = estimates[key]
        day = rising.get(filing_key(key, review))
        if not day or not guide or guide.withdrawn or figure.entry.end != review.end:
            continue
        paired += 1
        floor = Decimal(guide.low)
        below_guide = figure.reported < floor
        if gap >= 0 and not below_guide:
            continue
        label = "Both" if below_guide and gap < 0 else "Guidance only" if below_guide else mine + " only"
        target = Decimal(figure.entry.low_usd) if ranges else figure.target
        weight = (scenario_weight(stock_exposure(values, [key])[1]),) if values else ()
        rows.append((key[0], review.end, view.exact_usd(figure.reported), view.exact_usd(target),
                     view.exact_usd(floor), label, day, *weight))
    if rows:
        columns = ("Holding", "Quarter end", "Reported", "My lower bound" if ranges else mine,
                   "Guidance floor at lock", "Below", "Close", *(("Stock weight",) if values else ()))
        title = "Revenue shortfalls where required EPS growth rose at both exit P/Es"
        st.html(view._wrap(view._table(title, columns, rows)))
        st.caption(f"Revenue fell short of at least one forecast for {len(rows)} of {paired} holdings with "
                   "higher required growth and comparable guidance. A quarterly miss cannot establish why "
                   "the annual growth requirement changed.")


def _operating_misses(st, comparisons, estimates, operating, values, ranges, rising):
    """Join each private miss to its own figure and, optionally, the visible valuation for that filing."""
    from src.holdings_measure_guidance import measure_amount, test_wording

    missed, rows, dates = {}, [], []
    within = False
    for key, gaps in comparisons.items():
        for figure, gap in gaps:
            entry = figure.entry
            result = operating.get(entry)
            if result is None or result.met is not False:
                continue
            missed[key] = None
            target, reading = result.target, result.comparison.reading
            financial = []
            if not ranges:
                financial.append("Below estimate" if gap < 0 else "Above estimate" if gap else "Matched estimate")
            if entry.low_usd:
                outside = entry.range_distance(figure.reported)
                financial.append("Below range" if outside < 0 else "Above range" if outside else "Within range")
                within |= not outside
            rows.append((key[0], entry.end, figure.label, " · ".join(financial),
                         f"{target.metric} · {test_wording(target, result.rule)}",
                         measure_amount(reading.amount, reading.unit), reading.published, result.status))
            day = rising.get(filing_key(key, estimates[key])) if rising else None
            timing = ""
            if day:
                timing = ("Saved before close" if _utc_timestamp(reading.saved_at) < close_time(day)
                          else "Saved at or after close")
            dates.append(f"{day} · {timing}" if day else "")
    if not rows:
        return
    weight = f" · {scenario_weight(stock_exposure(values, missed)[1])} of all stock value" if values else ""
    st.caption(f"Missed operating test · {', '.join(k[0] for k in missed)}{weight}")
    columns = ("Holding", "Quarter end", "Figure", "Financial result", "My locked condition", "My reading",
               "Published", "Test history")
    if any(dates):
        columns += ("Higher EPS growth required at both P/Es · Close",)
        rows = [(*row, timing or "—") for row, timing in zip(rows, dates, strict=True)]
    st.html(view._wrap(view._table("Missed operating tests by forecast", columns, rows)))
    if within:
        st.caption("A result landed inside your range despite a missed test. Which other factor could explain "
                   "the result? Was this condition necessary?")
    st.caption("These tests use your original conditions and latest private readings. Inspect filed results "
               "for the sources. A revised target leaves your locked condition unchanged.")
    if any(dates):
        st.caption("Timing uses when you saved this reading, including corrections. A dash means no visible "
                   "rise at both exit multiples. The comparison cannot establish what caused the change.")


def _assessment_contrasts(st, comparisons, estimates, assessments, values, ranges, rising, visible_plans):
    """The sign of a forecast error does not establish whether the owner's reasoning held."""
    rows, details, holdings = [], {}, {}
    dates, unsupported = [], {}
    for key, gaps in comparisons.items():
        for figure, gap in gaps:
            entry = figure.entry
            record = assessments.get(entry)
            if not record or record.outcome_state != ("supported" if gap < 0 else "not_supported"):
                continue
            direction = "Below" if gap < 0 else "Above" if gap > 0 else "Within" if ranges else "Matched"
            result = direction + (" range" if ranges else " estimate")
            judgment = record.outcome_state.replace("_", " ").capitalize()
            rows.append((key[0], entry.end, figure.label, result, judgment, record.reviewed_at[:10]))
            holdings[key] = None
            filing = filing_key(key, estimates[key])
            plan = visible_plans.get(filing) if entry.basis == "Revenues" else None
            details[f"{key[0]} · {entry.end} · {figure.label}"] = entry, record, estimates[key].source_url, plan
            day = rising.get(filing) if rising else None
            if day:
                before = _utc_timestamp(record.reviewed_at) < close_time(day)
                timing = "Reviewed before close" if before else "Reviewed at or after close"
                if record.outcome_state == "not_supported":
                    unsupported[key] = None
                dates.append(f"{day} · {timing}")
            else:
                dates.append(None)
    if not rows:
        return
    fields = ("Holding", "Quarter end", "Figure", "Result", "My judgment", "Reviewed")
    if any(dates):
        fields += ("Higher EPS growth required at both P/Es · Close",)
        rows = [(*row, stamp or "—") for row, stamp in zip(rows, dates, strict=True)]
    st.html(view._wrap(view._table("Forecast results and contrasting assessments", fields, rows)))
    weight = f" · {scenario_weight(stock_exposure(values, holdings)[1])} of all stock value" if values else ""
    st.caption(f"{len(rows)} figure{'s' if len(rows) > 1 else ''} across "
               f"{len(holdings)} holding{'s' if len(holdings) > 1 else ''}{weight}. "
               "You marked the assumption Supported despite a shortfall, or Not supported without a shortfall. "
               "Check what drove the result before reusing that reasoning.")
    if unsupported:
        exposure = f" · {scenario_weight(stock_exposure(values, unsupported)[1])} of all stock value" if values else ""
        st.caption("Higher required growth with an unsupported assumption · "
                   f"{', '.join(k[0] for k in unsupported)}{exposure}. "
                   "Which other driver could sustain the earnings path?")
    if any(dates):
        st.caption("The date is the checked valuation close. A dash means no visible increase at both multiples. "
                   "Assessments recorded at or after the close cannot establish your view before it.")
    scope = sha256(repr((details, rows)).encode()).hexdigest()[:24]
    selected = st.selectbox("Read the assumption and next test", list(details), index=None,
                            key="hp-assessment-contrast-" + scope)
    if selected:
        entry, record, url, plan = details[selected]
        st.text(f"Original assumption · {entry.reason or 'No reason recorded'}\n"
                f"My assessment · {record.summary}\nNext test · {record.learning}", width="stretch")
        st.link_button(f"Assessment filing · {entry.ticker} · 10-Q ended {entry.end}", url,
                       key="hp-contrast-source-" + scope)
        if plan:
            from src.holdings_growth_review import render_revenue_review
            render_revenue_review(st, plan, record)


def render_estimate_exposure(st, companies, estimates, matched, profile, result, *, business_first, root,
                             summaries, now, valuation=None, anchors=None, operating=None, quarters=None,
                             lesson_source=None, year_ago=None, assessments=None, declines=None, peers=None):
    declines = declines if declines and profile.confirmed and not profile.unmatched else {}
    unforecasted = declines | (peers or {}) if profile.confirmed and not profile.unmatched else {}
    if not matched and not unforecasted:
        return
    if matched and not st.checkbox("Group holdings by results versus my estimates", key="hp-forecast-exposure"):
        return
    checked = {k: estimates[k].figures if k in matched else () for k in companies}
    # A lost filing check must not silently switch a range comparison back to point estimates.
    has_ranges = any(f.entry.low_usd for figures in checked.values() for f in figures)
    ranges = (bool(matched) and (has_ranges or st.session_state.get("hp-forecast-ranges", False))
              and st.checkbox("Compare with my locked ranges", key="hp-forecast-ranges"))
    comparisons = {k: _gaps(figures, ranges) for k, figures in checked.items()}
    operating = operating if operating and profile.confirmed and not profile.unmatched else {}
    assessments = assessments if assessments and profile.confirmed and not profile.unmatched else {}
    values = {} if business_first else research_values(result)
    if values.keys() != companies.keys() or None in values.values():
        values = {}
    releases = _release_dates(summaries, anchors, estimates | unforecasted)
    guidance, versions = _guidance_at_lock(st, comparisons, root, now)
    baselines = None
    if (matched and not ranges and year_ago
            and st.checkbox("Compare forecasts with year-ago filings", key="hp-forecast-prior-year")):
        baselines = {f.entry: year_ago(f.entry) for gaps in comparisons.values() for f, _ in gaps}
    lessons = None
    if not ranges and lesson_source and profile.confirmed and not profile.unmatched:
        linked_entries = [f.entry for gaps in comparisons.values() for f, _ in gaps if f.entry.lesson_ref]
        if linked_entries and st.checkbox("Compare my revisions after earlier lessons", key="hp-forecast-lessons"):
            lessons = {e: lesson_source(e) for e in linked_entries if e.before_lesson_usd}
    growth, before_only = None, False
    if (not business_first and profile.confirmed and valuation and (any(comparisons.values()) or declines)
            and st.checkbox("Compare results with my saved valuations", key="hp-forecast-growth",
                            help="Daily research also uses the visible comparisons while this review is open.")):
        try:
            acceptances = {k: (declines.get(k) or estimates[k]).accepted_at
                           for k, gaps in comparisons.items() if gaps or k in declines}
            growth = valuation(acceptances=acceptances)
        except (OSError, ValueError, RecursionError):
            st.caption("Cannot verify saved valuation assumptions. Check the private history.")
        # Keep the active filter mounted while private plans or release matches are unavailable.
        if (growth and growth[0] and releases) or st.session_state.get("hp-forecast-before-release", False):
            before_only = st.checkbox("Only compare plans saved before the recorded release day",
                                      key="hp-forecast-before-release")
            st.caption("Release dates come from your saved disclosures for the same 10-Q. "
                       "Same-day order is unknown. The filter uses Eastern dates and excludes missing matches.")
    groups = ()
    if profile.confirmed and summaries:
        from src.holdings_drivers import reviewed_business_groups
        evidence = tuple((k, unforecasted.get(k) or estimates[k], (quarters or {}).get(k))
                         for k in companies if k in matched or k in unforecasted)
        receipts = tuple(test.receipt if (test := operating.get(f.entry)) else None
                         for gaps in comparisons.values() for f, _ in gaps if f.entry.measure_ref)
        inputs = (evidence, declines, ranges, values, result["as_of"] if values else None, growth, releases, before_only,
                  guidance, versions if growth else None, receipts, lessons, baselines, assessments)
        groups = reviewed_business_groups(
            st, root, profile, summaries, tuple(companies), now, prefix="hp-forecast", inputs=inputs,
            explanation="Review the role and test for each company. Results can differ across linked holdings. "
                        "Similar changes alone cannot establish a common cause.")
        if groups is None:
            return
        if groups:
            linked = {link.identity for group in groups for link in group.links}
            comparisons = {k: gaps for k, gaps in comparisons.items() if k in linked}
            weight = f" · {scenario_weight(stock_exposure(values, linked)[1])} of all stock value" if values else ""
            st.caption(f"{len(linked)} linked holdings{weight}. Overlapping holdings count once in the totals.")
            _timing(st, groups, comparisons, estimates, releases, unforecasted)
    if not matched and not groups and growth is None:
        return
    if matched:
        _distribution(st, comparisons, values, ranges)
        singles = [k[0] for k, gaps in comparisons.items() if len(gaps) == 1]
        basis = "locked ranges" if ranges else "point estimates"
        st.caption(f"Each holding counts once against your {basis} for its own quarter. Mixed means one figure "
                   "was above and another below. Unavailable means no verified comparison for this selection.")
        if singles:
            st.caption("Only one figure compared · " + ", ".join(singles))
    if matched and values:
        kind = "current" if profile.confirmed else "estimated"
        st.caption(f"Weights use all {kind} stock value at the {result['as_of']} closes, including holdings "
                   "without a comparison. A forecast gap alone cannot explain a price move.")
    elif not business_first and not values:
        st.caption("Weights need checked closes and split histories for all stocks on the same date.")
    if ranges:
        _ranges(st, comparisons, estimates, values)
    shown_guidance = {k: row for k, row in guidance.items() if k in comparisons}
    _guidance(st, shown_guidance, estimates, values, ranges)
    if lessons is not None:
        from src.holdings_forecast_revision import render_portfolio_revisions
        render_portfolio_revisions(st, comparisons, estimates, lessons, shown_guidance)
    if baselines is not None:
        from src.holdings_forecast_revision import render_year_ago
        render_year_ago(st, comparisons, estimates, baselines, lessons)
    rising = displayed = None
    visible_plans = {}
    if growth is not None:
        rising, displayed, visible_plans = _after_filing(
            st, comparisons, estimates, values, ranges, growth, releases, before_only, declines,
            guidance=shown_guidance, versions=versions)
        if displayed and shown_guidance:
            from src.holdings_plan_guidance import render_plan_guidance
            render_plan_guidance(st, shown_guidance, versions, estimates, displayed, values)
        if rising and shown_guidance:
            _guidance_shortfalls(st, shown_guidance, estimates, values, ranges, rising)
    if assessments:
        _assessment_contrasts(st, comparisons, estimates, assessments, values, ranges, rising, visible_plans)
    if groups and quarters:
        _linked_results(st, groups, comparisons, quarters, ranges, values, displayed, unforecasted, estimates)
    if operating:
        _operating_misses(st, comparisons, estimates, operating, values, ranges, rising)
    return rising
