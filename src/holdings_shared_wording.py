"""Discover pairs of open forecasts with shared wording, without inferring a common business cause."""
from dataclasses import dataclass
from itertools import combinations

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_draft_analogies import _distinct
from src.holdings_scenarios import scenario_weight
from src.holdings_thesis_filings import _SALES


def _metric(entry):
    return "Revenue " if entry.basis in _SALES else "Net income "


def _active(entry, now):
    return (entry.basis in _SALES | {"NetIncomeLoss"} and _utc_timestamp(entry.saved_at) <= now
            and entry.end > now.date().isoformat())


@dataclass(frozen=True)
class Pair:
    entries: tuple
    overlaps: tuple

    def covered(self, links, *, plan=None):
        index = {link.identity: link for link in links}
        for e in self.entries:
            link = index.get((e.ticker, e.sec_cik))
            if not link or (link.start, link.end) != (e.start, e.end) or not link.test.startswith(_metric(e)):
                return False
            if plan and not journal.matches_prediction(plan, link.identity, e.basis):
                return False
        return True

    def verify(self, fd, now, links):
        rows, _ = forecasts._read(fd)
        if (len(links) != 2 or not self.covered(links)
                or not all(e in rows and _active(e, now) for e in self.entries)):
            raise ValueError("The open forecasts changed.")


def pairs(locks):
    fields = {row: _distinct(row) for row in locks}
    for left, right in combinations(fields, 2):
        if (left.sec_cik == right.sec_cik or left.end < right.start or right.end < left.start):
            continue
        overlaps = tuple((a, b, tuple(sorted(x & y))) for a, x in fields[left].items()
                         for b, y in fields[right].items() if len(x & y) >= 2)
        if overlaps:
            yield Pair((left, right), overlaps)


def _label(pair):
    first, second = pair.entries
    return " · ".join(f"{e.ticker} {forecasts._BASES[e.basis]} {e.end}" for e in (first, second))


def render(st, root, profile, entries, now, values):
    held = {p.identity for p in profile.positions}
    locks = [row for row in entries if (row.ticker, row.sec_cik) in held and _active(row, now)
             and (row.reason or row.alternative)]
    if len({r.sec_cik for r in locks}) < 2:
        return
    key = _scope("shared-language", profile.revision, locks)
    if not st.checkbox("Do my open forecasts rely on the same assumption?", key=key):
        return
    found = sorted(pairs(locks), key=lambda p: (-max(len(x[2]) for x in p.overlaps), _label(p)))
    st.caption("Compare overlapping open quarters at different companies. Two or more distinctive words on "
               "one side must match. Words used on both sides of a forecast are excluded. Wording can have "
               "opposite meanings. Only you can decide whether to link these businesses.")
    if not found:
        st.caption("No matching pairs in the open revenue or net income forecasts.")
        return
    names = {entry.ticker for pair in found for entry in pair.entries}
    weight = f" · {scenario_weight(stock_exposure(values, names)[1])} of stocks" if values else ""
    st.text(f"{len(found)} pairs · {len(names)} holdings counted once{weight}")
    index = st.selectbox("Forecast pair to inspect", range(len(found)),
                         format_func=lambda i: _label(found[i]), key=key+"-pair")
    pair = found[index]
    first, second = pair.entries
    for a, b, words in pair.overlaps:
        st.text(f"{first.ticker} {a.lower()} · {second.ticker} {b.lower()} · {', '.join(words)}", width="stretch")
    for e in pair.entries:
        st.text(f"{e.ticker} · {forecasts._BASES[e.basis]} · {e.start} to {e.end} · Locked {e.saved_at}\n"
                f"Original · {e.reason or '—'}\nAlternative · {e.alternative or '—'}\n"
                f"{e.test_label() or 'No review rule'}", width="stretch")
    try:
        plans, _, revision = journal.load_tests(root, profile, now)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify existing portfolio tests. The forecasts remain unchanged.")
        return
    token = _scope(key, pair)
    existing = [(ref, p) for ref, p in plans.items() if pair.covered(p.links, plan=p)]
    for ref, plan in existing:
        st.text(f"Already tested together · {plan.event} · Review {plan.review_by} ET", width="stretch")
        route = {"hp-section": "Business review", "hp-portfolio-focus": (profile.revision, ref, None)}
        st.button(f"Open shared test · {plan.saved_at}", key=token+"-open-"+ref,
                  on_click=st.session_state.update, args=(route,))
    if existing:
        return
    if st.checkbox("Plan a shared test for these forecasts", key=token+"-plan"):
        from src.holdings_portfolio_test_ui import _draft
        st.caption("Use the locked companies, figures and fiscal dates. Write your own event, roles and tests. "
                   "Saving adds a portfolio question only. Both forecasts stay unchanged.")
        _draft(st, root, profile, revision, now, token, pair=pair)
