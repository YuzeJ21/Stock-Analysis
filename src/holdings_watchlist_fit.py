"""Owner-led comparison of unheld watchlist names with existing business assumptions."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from itertools import pairwise

from src import holdings_review as view
from src.company_sec_online_preview import REVENUE_LABELS, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_analytics import _pairs, _window, checked_session_prices
from src.holdings_cash_quality import render_cash_bridge
from src.holdings_explanation_search import _terms
from src.holdings_fundamentals import _amount, reconcile_period
from src.holdings_intelligence import _recorded, render_thesis_context
from src.holdings_post_earnings import _checked_inventory, _filing
from src.holdings_scenarios import scenario_rate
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


def _business_changes(st, watchlist, key, links, thesis, follow, now):
    company, _, load = watchlist[key]
    candidate, issue = load()
    if not candidate:
        st.caption(f"{company.ticker} · {issue}")
        return
    current, accepted = candidate
    rows, sources, gaps = [], [], []
    for identity in (key, *(link.identity for link in links)):
        ticker = identity[0]
        result, reason = (candidate, "") if identity == key else watchlist[identity][2]()
        if not result:
            rows.append((ticker, "Check needed", "—", "—", "—", "—"))
            gaps.append(f"{ticker} · {reason}")
            continue
        period, _ = result
        margin, prior = period.operating_margin_pct, period.prior_operating_margin_pct
        change = margin - prior if margin is not None and prior is not None else None
        rows.append((ticker, f"{period.form} · {period.end}", _amount(period.revenue),
                     view.pct(period.revenue_yoy_pct), view.pct(margin, signed=False), view.pct(change, unit=" pp")))
        sources.append((ticker, period))
        if period.prior_issue:
            gaps.append(f"{ticker} · {period.prior_issue}")
    columns = ("Company", "Period end", "Revenue ($)", "Year over year", "Operating margin", "Margin change")
    st.html(view._wrap(view._table("Watchlist business changes", columns, rows)))
    st.caption("Each row compares its own latest periodic filing with the same period a year earlier. "
               "Fiscal calendars and business models can differ. A dash means no verified comparison or figure.")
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
    for company in (candidate, *linked):
        identity = company.ticker, company.sec_cik
        prices, _ = checked_session_prices(company, checks.get(identity), as_of, now)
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


def render_candidate(st, watchlist, profile, choices, revision, checks, now):
    held = {p.identity: p for p in profile.positions}
    candidates = {k: v for k, v in watchlist.items() if k not in held}
    choices = [r for r in choices if all(link.identity in held and link.identity in watchlist for link in r.links)]
    if not candidates:
        return
    scope = profile.revision, revision, tuple(candidates), tuple(r.saved_at for r in choices)
    prefix = "hp-watchlist-fit-" + sha256(repr(scope).encode()).hexdigest()[:24]
    key = st.selectbox("Unheld company to compare", tuple(candidates), index=None, format_func=lambda k: k[0],
                       placeholder="Review a watchlist company without adding a position", key=prefix)
    if not key:
        return
    company, follow, _ = candidates[key]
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
    _business_changes(st, watchlist, key, row.links if row else (), thesis, follow, now)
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
