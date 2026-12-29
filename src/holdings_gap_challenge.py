"""Separate price coincidences from the owner's actual paired business tests."""
from collections import defaultdict

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_adjusted_moves import points
from src.holdings_business_history import _scope
from src.holdings_sessions import close_time
from src.holdings_shared_theses import ask_about_results
from src.holdings_thesis_filings import filing_prediction


def phase(start, end, saved, dates):
    """Only information public strictly before the prior close belongs to the whole interval."""
    if saved >= end:
        return "Before save"
    if saved >= start:
        return "Spans save"
    if any(start <= d < end for d in dates.values() if d):
        return "Spans a filing"
    known = [name for name, d in dates.items() if d and d < start]
    if None in dates.values():
        return "Partial evidence" if known else "Incomplete history"
    return "Both available" if len(known) == 2 else f"{known[0]} only" if known else "Neither yet"


def _timing(st, row, dates, finding, window, pair):
    groups = defaultdict(list)
    saved = _utc_timestamp(row.saved_at)
    for i, day in enumerate(window.dates[64:]):
        before, after = close_time(_iso_date(window.dates[63+i])), close_time(_iso_date(day))
        groups[phase(before, after, saved, dates)].append(i)
    rows = []
    for name, indices in groups.items():
        joint = [i for i in indices if i in finding.days]
        lowest = min((pair.contributions[i] for i in joint), default=None)
        rows.append((name, len(indices), len(joint), sum(window.basket[i].gap < 0 for i in joint),
                     points(lowest), ", ".join(window.dates[64+i] for i in joint) or "—"))
    fields = ("Information available", "Sessions", "Joint gaps", "Portfolio also short", "Worst pair effect", "Dates")
    st.html(view._wrap(view._table("Which joint gaps followed the business evidence?", fields, rows)))
    st.caption("Only a test saved and filings accepted before the previous close count for a whole session. "
               "Timing uses the selected saved version and the latest eligible results. Earlier price gaps "
               "cannot be attributed to later filings. Shares are held fixed for this comparison.")


def _reading(link, row, watchlist):
    if not filing_prediction(link.test):
        return None, "No standalone quarterly direction in this test."
    if link.identity not in watchlist:
        return None, "Check current filing coverage."
    record = watchlist[link.identity][2](hypothesis=row)
    test = record.link_test
    if not test or not record.inventory:
        return None, record.issue or "No eligible later quarter with a baseline known before saving."
    end, url = test.sources[-1]
    anchor = original_period_filing(record.inventory, end)
    if (not anchor or anchor["form"] != "10-Q" or anchor["source_url"] != url
            or _utc_timestamp(anchor["accepted_at"]) <= _utc_timestamp(row.saved_at)):
        return None, "Check the original quarterly filing."
    return (test, _utc_timestamp(anchor["accepted_at"])), ""


def render(st, finding, window, pair, watchlist, token):
    if not finding.current:
        return
    labels = {f"{row.question} · {row.saved_at}": row for row in finding.current}
    chosen = st.selectbox("Check my saved disproof tests against the joint gaps", list(labels), index=None,
                          key=token+"-saved")
    if chosen not in labels:
        return
    row = labels[chosen]
    links = [link for link in row.links if link.identity in finding.keys]
    if len(links) != 2:
        return
    st.text(f"Saved assumption · {row.event}", width="stretch")
    scope = _scope(token, row)
    readings, dates, facts, names = {}, {}, {}, {}
    for code, link in zip("AB", links, strict=True):
        st.text(f"{code} · {link.ticker} · {link.role}\nDisproof test · {link.test}", width="stretch")
        reading, reason = _reading(link, row, watchlist)
        if not reading:
            st.caption(f"Unknown · {reason}")
            dates[link.ticker] = None
            continue
        test, accepted = reading
        readings[code] = test
        dates[link.ticker] = accepted
        names[code] = link.ticker
        outcome = {"Same direction": "Disproof condition occurred", "Opposite direction": "Moved the other way",
                   "No change": "Flat"}[test.direction]
        text = f"{test.intervals} · {test.result} · {outcome}"
        facts[code] = accepted.date(), text, ""
        st.text(f"{text}\nAccepted {accepted.isoformat()}", width="stretch")
        with st.container(horizontal=True):
            for end, url in test.sources:
                st.link_button(f"{link.ticker} · Source 10-Q · {end}", url, key=_scope(scope, code, end))
    _timing(st, row, dates, finding, window, pair)
    if len(readings) < 2:
        st.caption("A paired challenge requires both quarterly comparisons. Missing tests remain unresolved.")
        return
    st.caption("A matching direction challenges the saved link. The two tests may cover different measures "
               "or periods. Neither stock prices nor these results can establish why the companies moved together.")
    if not st.checkbox("Challenge this explanation using only the two reported comparisons",
                       key=_scope(scope, readings)):
        return
    st.caption("Optional on-device review. Edit the saved explanation below and add an alternative. "
               "Only those two texts and the dated A and B results are shared with this Mac's model. "
               "Prices, positions, roles and sources stay out unless you type them. No decisions are saved.")
    ask_about_results(st, _scope(scope, readings, "challenge"), facts, names, "Explanation to challenge",
                      "Ask this Mac about these disproof tests", "hp-gap-test-choice", drafts=(row.event, ""))
