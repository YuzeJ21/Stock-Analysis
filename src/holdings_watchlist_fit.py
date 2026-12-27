"""Owner-led comparison of unheld watchlist names with existing business assumptions."""
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import pairwise

from src import holdings_review as view
from src.company_sec_online_preview import REVENUE_LABELS, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_analytics import _pairs, _window, checked_session_prices
from src.holdings_cash_quality import cash_changes, render_cash_bridge
from src.holdings_explanation_search import _terms
from src.holdings_fundamentals import _amount, reconcile_period
from src.holdings_intelligence import _recorded, render_thesis_context
from src.holdings_post_earnings import _checked_inventory, _filing, _operating_changes
from src.holdings_scenarios import scenario_rate
from src.holdings_watchlist_scenario import MixExposure, render_candidate_mix
from src.monitor_brief import note_query
from src.verified_workbench_evidence import _private_evidence_available


def latest_statement(issuer, snapshot, raw, check, status, now, *, history=()):
    """Choose by fiscal end, never substitute an older quarter for a held annual result."""
    checked = _checked_inventory(issuer, raw, check, status, now)
    if not checked or not _private_evidence_available():
        return None, "Refresh the filing check in Monitor."
    if not snapshot:
        return None, "Save statements in Workbench."
    saved = _utc_timestamp(snapshot.get("saved_at"))
    observed = _utc_timestamp(snapshot.get("observed_at"))
    if not saved or not observed or not observed <= saved <= now:
        return None, "Verify the dates of the saved statements."
    if _utc_timestamp(checked["observed_at"]) < observed:
        return None, "Refresh the filing check after the saved statements."
    ends = [r["period_end"] for rows in checked["periods"].values() for r in rows]
    ends.extend(g["period_end"] for g in checked.get("metadata_gaps", ()) if g["period_end"])
    newest = original_period_filing(checked, max(ends)) if ends else None
    if not newest:
        return None, "Check the newest filing for missing information or amendments."
    kind = "quarterly" if newest["form"] == "10-Q" else "annual"
    period, anchor, issue = _filing(issuer, snapshot, checked, kind, now)
    if not period or anchor != newest or _utc_timestamp(anchor["accepted_at"]) > observed:
        return None, issue or "Refresh the latest statements in Workbench."
    if period.revenue is None or period.revenue_label == REVENUE_LABELS["SalesRevenueGoodsNet"]:
        return None, "Comparable company revenue is unavailable."
    period, issue = reconcile_period(period, snapshot, checked, history, now)
    if not period:
        return None, issue
    return (period, _utc_timestamp(anchor["accepted_at"])), ""


@dataclass(frozen=True)
class WatchlistResearch:
    statement: tuple | None
    issue: str
    saves: tuple = ()
    inventory: dict | None = None


def _comparison_changes(period):
    cash = cash_changes(period)
    return (*_operating_changes(period), cash.remaining if cash else None)


def _business_spread(candidate, holding):
    """Subtract displayed percentage changes only across two matching fiscal intervals."""
    if not candidate.comparison_window or candidate.comparison_window != holding.comparison_window:
        return None

    def difference(left, right):
        if left is None or right is None:
            return "—"
        return view.pct(Decimal(f"{left:.2f}") - Decimal(f"{right:.2f}"), unit=" pp")

    return tuple(difference(a, b) for a, b in zip(_comparison_changes(candidate), _comparison_changes(holding),
                                                  strict=True))


def _business_changes(st, watchlist, key, candidate, links, thesis, follow, now):
    company = watchlist[key][0]
    if not candidate.statement:
        st.caption(f"{company.ticker} · {candidate.issue}")
        return
    current, accepted = candidate.statement
    rows, sources, gaps, spreads = [], [], [], []
    for identity in (key, *(link.identity for link in links)):
        ticker = identity[0]
        research = candidate if identity == key else watchlist[identity][2]()
        if not research.statement:
            rows.append((ticker, "Check needed", *("—",) * 5))
            gaps.append(f"{ticker} · {research.issue}")
            continue
        period, _ = research.statement
        growth, change, remaining = _comparison_changes(period)
        rows.append((ticker, f"{period.form} · {period.end}", _amount(period.revenue),
                     view.pct(growth), view.pct(period.operating_margin_pct, signed=False),
                     view.pct(change, unit=" pp"), view.pct(remaining, unit=" pp")))
        if identity != key:
            if spread := _business_spread(current, period):
                spreads.append((ticker, *spread))
            elif current.comparison_window and period.comparison_window:
                gaps.append(f"{ticker} · Fiscal dates or forms differ. Compare each company separately.")
        sources.append((ticker, period))
        if period.prior_issue:
            gaps.append(f"{ticker} · {period.prior_issue}")
    columns = ("Company", "Period end", "Revenue ($)", "Year over year", "Operating margin", "Margin change",
               "Cash after PP&E change")
    st.html(view._wrap(view._table("Watchlist business changes", columns, rows)))
    st.caption("Each row compares its own latest periodic filing with the same period a year earlier. "
               "Cash after PP&E is operating cash less spending on property, plant and equipment, as a share of sales. "
               "Fiscal calendars and business models can differ. A dash means no verified comparison or figure.")
    if spreads:
        columns = ("Holding", "Revenue growth gap", "Operating margin change gap", "Cash after PP&E change gap")
        st.html(view._wrap(view._table(f"{company.ticker} minus linked holdings", columns, spreads)))
        st.caption(f"{current.start} to {current.end} versus {current.prior_start} to {current.prior_end}. "
                   "Each gap subtracts the holding’s displayed change from the watchlist company’s change, "
                   "in percentage points. Only matching forms and dates qualify.")
    for gap in gaps:
        st.caption(gap)
    if thesis:
        review = follow.journal.latest_thesis_review
        baseline = _recorded(thesis)
        if review and baseline < _recorded(review) <= now:
            baseline = _recorded(review)
        timing = "after" if accepted > baseline else "on or before"
        st.caption(f"{company.ticker} · SEC accepted the {current.form} on {accepted:%Y-%m-%d %H:%M} UTC, "
                   f"{timing} your latest thesis or review. Check whether the result changes your view.")
    render_cash_bridge(st, company.ticker, current)
    with st.expander("Check the business figures"):
        for ticker, period in sources:
            with st.container(horizontal=True):
                st.link_button(f"{ticker} · {period.form} · {period.end}", period.source_url,
                               key="hp-fit-source-" + ticker)
                if period.prior_source:
                    st.link_button(f"{ticker} · Prior year · {period.prior_end}", period.prior_source,
                                   key="hp-fit-prior-" + ticker)


def _paths(candidate, linked, checks, as_of, now):
    """No simulated position. Require the full set of 21 matching daily returns."""
    paths = {}
    issuers = set()
    for company in (candidate, *linked):
        identity = company.ticker, company.sec_cik
        if company.sec_cik in issuers:
            return {}
        issuers.add(company.sec_cik)
        check = checks.get(identity)
        if not isinstance(check, Mapping):
            return {}
        # Only held names have quantities that need confirmation after a split.
        # The candidate still needs a verified, entirely post-split price path.
        basis = check.get("close_date") if company is candidate else as_of
        prices, _ = checked_session_prices(company, check, basis, now)
        window = _window(prices, 21)
        if (window is None or not as_of or as_of > window.index[-1] or company.ticker in paths
                or (paths and not window.index.equals(paths[candidate.ticker].index))):
            return {}
        paths[company.ticker] = window
    return paths


@dataclass(frozen=True)
class SharedSession:
    day: str
    candidate: Decimal
    holdings: tuple[Decimal, ...]

    @property
    def all_fell(self):
        return bool(self.holdings) and all(value < 0 for value in self.holdings)


def _shared_sessions(paths, ticker):
    """Use only the aligned closes from _paths. The candidate never enters the linked group."""
    def changes(series):
        prices = (Decimal(str(p)) for p in series)
        return tuple((b - a) * 100 / a for a, b in pairwise(prices))

    candidate = changes(paths[ticker])
    linked = [changes(path) for name, path in paths.items() if name != ticker]
    return tuple(SharedSession(day, move, tuple(others)) for day, move, *others in
                 zip(paths[ticker].index[1:], candidate, *linked, strict=True))


def _window_row(label, sessions):
    joint = [s.candidate for s in sessions if s.all_fell]
    rest = [s.candidate for s in sessions if not s.all_fell]
    fell = f"{sum(v < 0 for v in joint)} of {len(joint)}" if joint else "—"
    return (label, f"{len(joint)} of {len(sessions)}", fell,
            scenario_rate(sum(joint) / len(joint)) if joint else "—",
            scenario_rate(sum(rest) / len(rest)) if rest else "—",
            scenario_rate(min(joint)) if joint else "—")


def _co_movement(st, candidate, linked, checks, profile, now):
    paths = _paths(candidate, linked, checks, profile.as_of, now)
    if not paths:
        st.caption("Price comparison needs 22 matching closes and split checks for the watchlist company "
                   "and every linked holding. You can still compare the business assumptions.")
        return
    ticker = candidate.ticker
    rows = []
    for stock in linked:
        name = stock.ticker
        pair, = _pairs({ticker: paths[ticker], name: paths[name]})
        value = pair["correlation"]
        coefficient = "—" if value is None else f"{round(value, 2) or 0:.2f}".replace("-", "−")
        rows.append((f"{ticker} / {name}", coefficient, f"{pair['down_together']} of 21"))
    st.html(view._wrap(view._table("Watchlist co-movement", ("Pair", "Daily return correlation", "Both fell"), rows)))
    sessions = _shared_sessions(paths, ticker)
    joint = [s for s in sessions if s.all_fell]
    if joint:
        also = sum(s.candidate < 0 for s in joint)
        st.caption(f"{ticker} also fell on {also} of {len(joint)} sessions when all linked holdings fell.")
        with st.expander(f"How did {ticker} move on shared down days?"):
            rows = [_window_row("Full 21", sessions), _window_row("Earlier 10", sessions[-20:-10]),
                    _window_row("Latest 10", sessions[-10:])]
            columns = ("Sessions", "All linked holdings fell", f"{ticker} also fell", "Mean on shared down days",
                       "Mean on other days", "Lowest on shared down days")
            st.html(view._wrap(view._table("Candidate on shared down days", columns, rows)))
            st.caption(f"Each mean is the arithmetic average of {ticker}’s daily price changes. "
                       "Only the linked holdings define a shared down day. The two 10-session windows "
                       f"start on {sessions[-20].day} and {sessions[-10].day}. The oldest return is in "
                       "the full sample only. A dash means no qualifying sessions.")
            columns = ("Close date", ticker, *(p.ticker for p in linked))
            rows = [(s.day, scenario_rate(s.candidate), *map(scenario_rate, s.holdings)) for s in reversed(joint)]
            st.html(view._wrap(view._table("Shared decline sessions", columns, rows)))
            st.caption("Close-to-close price changes exclude dividends. Split checks cannot verify the "
                       "adjustment basis. Small samples can be dominated by a single move.")
            with st.container(horizontal=True):
                for company in (candidate, *linked):
                    key = company.ticker, company.sec_cik
                    st.link_button(f"{key[0]} · Price source", checks[key]["price_url"], key="hp-fit-price-" + key[1])
    else:
        st.caption("No session had declines in every linked holding. There is no joint decline to compare.")
    dates = paths[ticker].index
    st.caption(f"{dates[0]} to {dates[-1]} · Short-term co-movement cannot establish a common business cause "
               "or future diversification. A dash means daily returns lacked enough variation.")


@dataclass(frozen=True)
class PortfolioDecline:
    day: str
    change: Decimal
    candidate: Decimal
    drivers: tuple[str, ...]
    contribution: Decimal
    opening: Decimal
    changes: tuple[tuple[tuple[str, str], Decimal], ...]


@dataclass(frozen=True)
class CandidateDrawdown:
    peak: str
    trough: str
    candidate: Decimal
    opening: Decimal
    changes: tuple[tuple[tuple[str, str], Decimal], ...]
    latest_changes: tuple[tuple[tuple[str, str], Decimal], ...]
    candidate_latest: Decimal


@dataclass(frozen=True)
class WatchlistComparison:
    ticker: str
    dates: tuple[str, ...]
    declines: tuple[PortfolioDecline, ...]
    drawdown: CandidateDrawdown | None
    candidate_drawdown: CandidateDrawdown | None
    mix: MixExposure | None = None


def _portfolio_paths(paths, ticker, positions):
    """Keep the unheld price series separate from the fixed-quantity portfolio."""
    with localcontext() as context:
        context.prec = 128
        prices = [Decimal(str(p)) for p in paths[ticker]]
        values = [{p.identity: Decimal(str(p.shares)) * Decimal(str(paths[p.ticker].iloc[i])) for p in positions}
                  for i in range(len(prices))]
    return prices, values


def _portfolio_declines(dates, prices, values):
    """Include offsets before selecting days, even when large quantities offset tiny positions."""
    declines = []
    with localcontext() as context:
        context.prec = 128
        for i, day in enumerate(dates[1:], 1):
            moves = {key: amount - values[i - 1][key] for key, amount in values[i].items()}
            delta = sum(moves.values())
            if delta >= 0:
                continue
            opening = sum(values[i - 1].values())
            lowest = min(moves.values())
            drivers = tuple(key[0] for key, change in moves.items() if change == lowest)
            candidate = (prices[i] - prices[i - 1]) * 100 / prices[i - 1]
            declines.append(PortfolioDecline(day, delta * 100 / opening, candidate, drivers, lowest * 100 / opening,
                                             opening, tuple(moves.items())))
    return sorted(declines, key=lambda d: d.change)


def _watchlist_drawdowns(dates, prices, values, ticker, *, candidate_led):
    """Choose dates on one series, then measure both over exactly that interval."""
    from src.holdings_risk import _worst_losses

    rows, full = [], None
    with localcontext() as context:
        context.prec = 128
        anchor = [{ticker: p} for p in prices] if candidate_led else values
        other = [sum(row.values()) for row in values] if candidate_led else prices
        windows = (("Full 21", slice(None)), ("Earlier 10", slice(-21, -10)), ("Latest 10", slice(-11, None)))
        for label, window in windows:
            _, loss = _worst_losses(dates[window], anchor[window])
            if not loss:
                rows.append((label, "No decline", "—", "—", "—", "—", "—", "—"))
                continue
            peak, trough = loss["dates"]
            left, right = dates.index(peak), dates.index(trough)
            low = min(range(left, right + 1), key=other.__getitem__)
            candidate = (prices[right] - prices[left]) * 100 / prices[left]
            dip = (other[low] - other[left]) * 100 / other[left]
            opening = sum(values[left].values())
            moves = tuple((key, value - values[left][key]) for key, value in values[right].items())
            portfolio = sum(delta for _, delta in moves) * 100 / opening
            rows.append((label, peak, trough, scenario_rate(portfolio), scenario_rate(candidate),
                         scenario_rate(candidate - portfolio, " pp"), dates[low], scenario_rate(dip)))
            if label == "Full 21":
                latest = tuple((key, value - values[left][key]) for key, value in values[-1].items())
                current = (prices[-1] - prices[left]) * 100 / prices[left]
                full = CandidateDrawdown(peak, trough, candidate, opening, moves, latest, current)
    return rows, full


def _drawdown_comparison(st, dates, prices, values, ticker):
    rows, full = _watchlist_drawdowns(dates, prices, values, ticker, candidate_led=False)
    columns = ("Sessions", "Portfolio peak", "Trough", "Portfolio", ticker, "Difference",
               f"{ticker} low", "Low vs start")
    st.html(view._wrap(view._table("Watchlist during portfolio drawdowns", columns, rows)))
    st.caption(f"Each window uses the portfolio’s largest peak-to-trough decline. Difference is {ticker} minus "
               f"the portfolio over those dates. The low is {ticker}’s lowest close in that interval relative "
               "to its starting price. Only the full window includes the oldest return.")
    return full


def _candidate_decline(st, dates, prices, values, ticker):
    rows, full = _watchlist_drawdowns(dates, prices, values, ticker, candidate_led=True)
    if not full:
        st.caption(f"{ticker} had no drawdown during these 21 sessions.")
        return
    with st.expander(f"How did my stocks move during {ticker}’s largest decline?"):
        fields = ("Sessions", f"{ticker} peak", "Trough", "Portfolio", ticker, "Difference",
                  "Portfolio low", "Low vs start")
        st.html(view._wrap(view._table("Portfolio during watchlist drawdowns", fields, rows)))
        st.caption(f"{ticker} sets the peak and trough in each window. Difference is {ticker} minus your "
                   "stock portfolio. Low vs start shows the lowest portfolio value during that interval "
                   "relative to its opening value. The two shorter windows exclude the oldest return.")
    return full


def _recovery_rows(dates, prices, values, ticker, drawdown, candidate_drawdown):
    """Follow both series from the same dates, each against its own starting close."""
    intervals, rows = {}, []
    for name, event in (("Portfolio", drawdown), (ticker, candidate_drawdown)):
        if event:
            key = event.peak, event.trough
            intervals[key] = "Both" if key in intervals else name
    with localcontext() as context:
        context.prec = 128
        totals = [sum(row.values()) for row in values]
        for (peak, trough), anchor in intervals.items():
            start, low = dates.index(peak), dates.index(trough)
            for name, levels in (("Portfolio", totals), (ticker, prices)):
                base, at_low, latest = levels[start], levels[low], levels[-1]
                since = "—"
                if low == len(dates) - 1:
                    status = "No later close"
                else:
                    since = scenario_rate(100 * (latest - at_low) / at_low)
                    if at_low >= base:
                        status = "At or above at trough" + (" · Now below" if latest < base else "")
                    else:
                        regained = next((dates[i] for i in range(low + 1, len(dates)) if levels[i] >= base), None)
                        status = regained or "Not regained"
                        if regained and latest < base:
                            status += " · Below again"
                rows.append((anchor, peak, trough, name, scenario_rate(100 * (at_low - base) / base), since,
                             scenario_rate(100 * (latest - base) / base), status))
    return rows


def _portfolio_comparison(st, company, profile, checks, now, prefix, limits):
    positions = profile.positions
    if (not profile.confirmed or profile.unmatched or not positions
            or any(p.sec_cik == company.sec_cik for p in positions)):
        return
    ticker = company.ticker
    if not st.checkbox(f"Compare on portfolio down days · {ticker}", key=prefix + "-down-" + company.sec_cik):
        return
    paths = _paths(company, positions, checks, profile.as_of, now)
    if not paths:
        st.caption("This comparison needs 22 matching closes and split checks for the candidate and every "
                   "current holding. Check the prices in Monitor.")
        return
    dates = tuple(paths[ticker].index)
    prices, values = _portfolio_paths(paths, ticker, positions)
    declines = _portfolio_declines(dates, prices, values)
    drawdown = None
    st.caption(f"{dates[0]} to {dates[-1]} · Stocks included · {len(positions)}. Share quantities confirmed "
               f"for {profile.as_of}, held constant. Excludes {ticker}, cash, trades and dividends. "
               "Actual account returns can differ.")
    if declines:
        drawdown = _drawdown_comparison(st, dates, prices, values, ticker)
        also = sum(d.candidate < 0 for d in declines)
        st.caption(f"{ticker} fell on {also} of {len(declines)} portfolio down days in 21 sessions. "
                   "A holding can rise while the portfolio falls.")
        rows = [(d.day, scenario_rate(d.change), scenario_rate(d.candidate), ", ".join(d.drivers),
                 scenario_rate(d.contribution, unit=" pp")) for d in declines]
        columns = ("Close date", "Stock portfolio", ticker, "Largest negative contributor", "Contribution each")
        st.html(view._wrap(view._table("Watchlist on portfolio declines", columns, rows)))
        st.caption("Worst portfolio day first. Contribution is each named holding’s change in value divided by "
                   "the prior close value of all held stocks, in percentage points. Ties show every name. "
                   "These observations cannot establish a shared business cause or predict diversification.")
    else:
        st.caption("The stock portfolio had no declines in these 21 sessions. There are no down days to compare.")
    candidate_drawdown = _candidate_decline(st, dates, prices, values, ticker)
    if drawdown or candidate_drawdown:
        with st.expander("What happened after the trough?"):
            rows = _recovery_rows(dates, prices, values, ticker, drawdown, candidate_drawdown)
            columns = ("Dates set by", "Peak", "Trough", "Series", "To trough", "Since trough",
                       "Latest vs start", "Starting level regained")
            st.html(view._wrap(view._table("After the drawdown trough", columns, rows)))
            st.caption(f"Each pair uses the largest decline across 21 sessions for the series that sets the dates. "
                       f"Compare both with their own close on the peak date. A date marks the first close back "
                       f"at or above that level after the trough. Latest close · {dates[-1]}.")
    mix = render_candidate_mix(st, ticker, dates, prices, values, prefix + "-" + company.sec_cik, limits=limits)
    with st.expander("Inspect portfolio comparison prices"):
        for position in (company, *positions):
            identity = position.ticker, position.sec_cik
            st.link_button(f"{position.ticker} · Comparison prices", checks[identity]["price_url"],
                           key=prefix + "-prices-" + position.sec_cik)
    return WatchlistComparison(ticker, dates[1:], tuple(declines), drawdown, candidate_drawdown, mix)


def _overlap_window(label, dates, sessions):
    # The source table is sorted by severity. Keep the time windows anchored to all trading sessions.
    days = [(day, impact) for day, impact in sessions if day.day in dates]
    losses = [(day, impact) for day, impact in days if impact < 0]
    other = [day.candidate for day, impact in days if impact >= 0]
    also = sum(day.candidate < 0 for day, _ in losses)
    return (label, f"{len(losses)} of {len(days)}" if days else "—",
            f"{also} of {len(losses)}" if losses else "—",
            scenario_rate(sum(d.candidate for d, _ in losses) / len(losses)) if losses else "—",
            scenario_rate(sum(v for _, v in losses) / len(losses), " pp") if losses else "—",
            scenario_rate(sum(other) / len(other)) if other else "—")


def _drawdown_links(st, comparison, memberships):
    """Compare the trough and latest close against the same opening portfolio and link groups."""
    from src.holdings_risk import assumption_groups

    ticker = comparison.ticker
    events = (("Portfolio", comparison.drawdown), (ticker, comparison.candidate_drawdown))
    if comparison.drawdown == comparison.candidate_drawdown:
        events = (("Both", comparison.drawdown),)
    identities = dict((comparison.drawdown or comparison.candidate_drawdown).changes).keys()
    if not memberships.keys() <= identities:
        return
    groups = assumption_groups(identities, memberships)
    fields = ["Measure or links"]
    columns, offsets = [], []
    latest = comparison.dates[-1]
    for name, loss in events:
        fields.append(f"{name} · trough")
        if not loss:
            columns.append(("No decline", "—", "—", *("—" for _ in groups)))
            continue
        with localcontext() as ctx:
            ctx.prec = 128
            ends = [(loss.trough, loss.candidate, loss.changes)]
            if loss.trough != latest:
                fields.append(f"{name} · latest")
                ends.append((latest, loss.candidate_latest, loss.latest_changes))
            for end, candidate, changes in ends:
                moves = dict(changes)
                if moves.keys() != identities:
                    return
                change = sum(moves.values()) * 100 / loss.opening
                effects = {label: sum(moves[key] for key in keys) * 100 / loss.opening
                           for label, keys in groups.items()}
                columns.append((f"{loss.peak} to {end}", scenario_rate(candidate), scenario_rate(change),
                                *(scenario_rate(v, " pp") for v in effects.values())))
                if loss is comparison.drawdown and end == latest and change >= 0:
                    offsets = [f"{label} ({scenario_rate(v, ' pp')})" for label, v in effects.items() if v < 0]
    rows = zip(("Closes", ticker, "Stock portfolio", *groups), *columns, strict=True)
    with st.expander(f"How did linked holdings move during the portfolio and {ticker} declines?"):
        st.html(view._wrap(view._table("Linked holdings during the two drawdowns", fields, rows)))
        if offsets:
            st.caption(f"Portfolio regained its {comparison.drawdown.peak} level by {latest}. "
                       f"These groups were below their starting levels · {' · '.join(offsets)}")
        st.caption(f"Each trough and latest pair starts on the same peak date. Group contributions use the stock "
                   f"portfolio value on that date. Each holding counts once. {ticker} stays outside the portfolio. "
                   "Periods can overlap. Price changes cannot establish a business cause.")


def render_watchlist_overlap(st, comparison, memberships):
    """Condition on the net contribution of the reviewed, overlapping stocks on portfolio down days."""
    overlapping = {identity for identity, links in memberships.items() if len(links) > 1}
    if not overlapping:
        return
    if comparison.drawdown or comparison.candidate_drawdown:
        _drawdown_links(st, comparison, memberships)
    if not comparison.declines:
        return
    sessions = []
    with localcontext() as ctx:
        ctx.prec = 128
        for day in comparison.declines:
            moves = dict(day.changes)
            if not memberships.keys() <= moves.keys():
                return
            contribution = sum(moves[k] for k in overlapping) * 100 / day.opening
            sessions.append((day, contribution))
        dates = comparison.dates
        rows = [_overlap_window("Full 21", dates, sessions),
                _overlap_window("Earlier 10", dates[-20:-10], sessions),
                _overlap_window("Latest 10", dates[-10:], sessions)]
    ticker = comparison.ticker
    names = ", ".join(sorted(name for name, _ in overlapping))
    with st.expander(f"How did {ticker} move when overlapping holdings added to losses?"):
        st.caption(f"Holdings linked to multiple assumptions · {names}. Each counts once. "
                   f"The group adds to a portfolio loss when its net contribution is negative. {ticker} is excluded.")
        if loss := comparison.drawdown:
            with localcontext() as ctx:
                ctx.prec = 128
                impact = sum(delta for key, delta in loss.changes if key in overlapping) * 100 / loss.opening
            st.caption(f"Largest portfolio drawdown in 21 sessions · {loss.peak} to {loss.trough}. "
                       f"{names} contributed {scenario_rate(impact, ' pp')} of the portfolio move. "
                       f"{ticker} changed {scenario_rate(loss.candidate)} over the same dates.")
        headers = ("Sessions", "Overlap added to loss / down days", f"{ticker} also fell",
                   f"Mean {ticker} on those days", "Mean overlap impact", f"Mean {ticker} on other down days")
        st.html(view._wrap(view._table("Watchlist and overlapping losses", headers, rows)))
        st.caption(f"The ten-session windows start on {dates[-20]} and {dates[-10]}. "
                   "The oldest return is in the full sample only. A dash means no qualifying sessions.")
        details = [(d.day, scenario_rate(d.change), scenario_rate(impact, " pp"), scenario_rate(d.candidate))
                   for d, impact in sessions]
        st.html(view._wrap(view._table("Overlapping losses by session",
                                       ("Close date", "Stock portfolio", "Overlap impact", ticker), details)))
        st.caption("Impact divides the group's daily value change by all stocks’ previous closing value. "
                   "A positive contribution offset losses. The sample cannot explain why prices moved.")


def render_candidate(st, watchlist, profile, choices, revision, checks, now, *, limits=None):
    held = {p.identity: p for p in profile.positions}
    held_issuers = {p.sec_cik for p in profile.positions}
    held_symbols = {p.ticker.replace(".", "-") for p in profile.positions}
    candidates = {k: v for k, v in watchlist.items()
                  if k[1] not in held_issuers and k[0].replace(".", "-") not in held_symbols}
    choices = [r for r in choices if all(link.identity in held and link.identity in watchlist for link in r.links)]
    if not candidates:
        return
    scope = profile.revision, revision, tuple(candidates), tuple(r.saved_at for r in choices)
    prefix = "hp-watchlist-fit-" + sha256(repr(scope).encode()).hexdigest()[:24]
    key = st.selectbox("Unheld company to compare", tuple(candidates), index=None, format_func=lambda k: k[0],
                       placeholder="Review a watchlist company without adding a position", key=prefix)
    if not key:
        return
    company, follow, load = candidates[key]
    row = None
    if choices:
        def label(i):
            if i == len(choices):
                return "Company only"
            entry = choices[i]
            names = ", ".join(link.ticker for link in entry.links)
            return f"#{i + 1} · {entry.question} · {entry.saved_at[:10]} · {names}"

        option = st.selectbox("Saved assumption to test", range(len(choices) + 1), key=prefix + "-" + key[1],
                              format_func=label)
        if option < len(choices):
            row = choices[option]
    st.caption("The watchlist company stays outside your positions and exposure totals.")
    if row:
        st.text(f"Portfolio assumption · {row.event}", width="stretch")
        for link in row.links:
            st.text(f"{link.ticker} · {link.role}\nWhat would disprove it · {link.test}", width="stretch")
    thesis = render_thesis_context(st, company, follow, now)
    if thesis and row:
        terms = _terms(row.event)
        for link in row.links:
            terms |= _terms(link.role) | _terms(link.test)
        shared = sorted(terms & _terms(thesis.summary))
        if shared:
            st.text("Shared wording to check · " + ", ".join(shared), width="stretch")
    research = load()
    _business_changes(st, watchlist, key, research, row.links if row else (), thesis, follow, now)
    if research.saves and st.checkbox(f"Explain annual P/E · {company.ticker}", key=prefix + "-pe-" + key[1]):
        from src.holdings_watchlist_valuation import render_candidate_valuation
        render_candidate_valuation(st, company, research, checks.get(key, {}), now)
    if row:
        st.caption(f"Would this change help or hurt {key[0]}? What evidence would separate its exposure from "
                   "the linked holdings? Matching words alone cannot establish a dependency.")
    elif not choices:
        st.caption("To compare against a portfolio assumption, save a shared business change with "
                   "current disclosure references for at least two holdings.")
    st.button(f"Open {key[0]} research notes", key=prefix + "-notes-" + key[1],
              on_click=st.query_params.from_dict, args=(note_query(company),))
    if row:
        _co_movement(st, company, [held[link.identity] for link in row.links], checks, profile, now)
    comparison = _portfolio_comparison(st, company, profile, checks, now, prefix, limits)
    if comparison and (comparison.declines or comparison.candidate_drawdown) and len(choices) > 1:
        st.caption("To isolate overlapping holdings, compare and review two or more saved assumptions below.")
    return comparison
