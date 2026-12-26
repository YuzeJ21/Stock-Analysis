"""Owner-led comparison of unheld watchlist names with existing business assumptions."""
from hashlib import sha256

from src import holdings_review as view
from src.holdings_analytics import _pairs, _window, checked_session_prices
from src.holdings_explanation_search import _terms
from src.holdings_intelligence import render_thesis_context
from src.monitor_brief import note_query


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


def _co_movement(st, candidate, linked, checks, profile, now):
    paths = _paths(candidate, linked, checks, profile.as_of, now)
    if not paths:
        st.caption("Price comparison needs 22 matching closes and split checks for the watchlist company "
                   "and every linked holding. You can still compare the business assumptions.")
        return
    ticker = candidate.ticker
    falling = {name: prices.diff().iloc[1:] < 0 for name, prices in paths.items()}
    rows = []
    for stock in linked:
        name = stock.ticker
        pair, = _pairs({ticker: paths[ticker], name: paths[name]})
        value = pair["correlation"]
        coefficient = "—" if value is None else f"{round(value, 2) or 0:.2f}".replace("-", "−")
        rows.append((f"{ticker} / {name}", coefficient, f"{pair['down_together']} of 21"))
    st.html(view._wrap(view._table("Watchlist co-movement", ("Pair", "Daily return correlation", "Both fell"), rows)))
    together = falling[linked[0].ticker].copy()
    for company in linked[1:]:
        together &= falling[company.ticker]
    days = int(together.sum())
    if days:
        also = int((together & falling[ticker]).sum())
        st.caption(f"{ticker} also fell on {also} of {days} sessions when all linked holdings fell.")
    else:
        st.caption("No session had declines in every linked holding. There is no joint decline to compare.")
    dates = paths[ticker].index
    st.caption(f"{dates[0]} to {dates[-1]} · Short-term co-movement cannot establish a common business cause "
               "or future diversification. A dash means daily returns lacked enough variation.")


def render_candidate(st, watchlist, profile, choices, revision, checks, now):
    held = {p.identity: p for p in profile.positions}
    candidates = {(c.ticker, c.sec_cik): (c, f) for c, f in watchlist if (c.ticker, c.sec_cik) not in held}
    choices = [r for r in choices if all(link.identity in held for link in r.links)]
    if not candidates or not choices:
        return
    scope = profile.revision, revision, tuple(candidates), tuple(r.saved_at for r in choices)
    prefix = "hp-watchlist-fit-" + sha256(repr(scope).encode()).hexdigest()[:24]
    key = st.selectbox("Unheld company to compare", tuple(candidates), index=None, format_func=lambda k: k[0],
                       placeholder="Test a watchlist company against a saved assumption", key=prefix)
    if not key:
        return
    company, follow = candidates[key]
    option = st.selectbox("Saved assumption to test", range(len(choices)), key=prefix + "-" + key[1],
                          format_func=lambda i: f"#{i + 1} · {choices[i].question} · {choices[i].saved_at[:10]} · "
                                                + ", ".join(link.ticker for link in choices[i].links))
    row = choices[option]
    st.caption("Only saved links that still match the held companies and their disclosures appear here. "
               "The watchlist company stays outside your positions and exposure totals.")
    st.text(f"Portfolio assumption · {row.event}", width="stretch")
    for link in row.links:
        st.text(f"{link.ticker} · {link.role}\nWhat would disprove it · {link.test}", width="stretch")
    if thesis := render_thesis_context(st, company, follow, now):
        terms = _terms(row.event)
        for link in row.links:
            terms |= _terms(link.role) | _terms(link.test)
        shared = sorted(terms & _terms(thesis.summary))
        if shared:
            st.text("Shared wording to check · " + ", ".join(shared), width="stretch")
    st.caption(f"Would this change help or hurt {key[0]}? What evidence would separate its exposure from "
               "the linked holdings? Matching words alone cannot establish a dependency.")
    st.button(f"Open {key[0]} research notes", key=prefix + "-notes-" + key[1],
              on_click=st.query_params.from_dict, args=(note_query(company),))
    _co_movement(st, company, [held[link.identity] for link in row.links], checks, profile, now)
