"""Decide whether a prior business explanation survived its filing test, on the owner's terms."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
import fcntl

from src import holdings_expectations as estimates, holdings_first_estimates as initial
from src import holdings_hurdle_store as valuation, holdings_portfolio_tests as journal
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dated_review import _valuation
from src.holdings_filing_valuation import _plans
from src.holdings_fundamentals import latest_snapshot
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_portfolio_test_ui import _interval
from src.personal_research_list import _list_directory


@dataclass(frozen=True)
class Packet:
    forecasts: tuple
    valuation: tuple
    references: tuple


@dataclass(frozen=True)
class Review:
    packet: Packet
    include_prices: bool
    position: str
    reason: str
    revised: str
    follow_up: tuple
    comparison: tuple = ()


def _estimates(link, report, forecasts, firsts):
    lines, references = [], []
    for row in forecasts:
        if ((row.ticker, row.sec_cik, row.start, row.end) != (*link.identity, link.start, link.end)
                or _utc_timestamp(row.saved_at) >= report.accepted_at):
            continue
        references.append(journal.reference(row))
        lines.append(f"{estimates._BASES[row.basis]} · Locked USD {Decimal(row.usd):,f} · {row.saved_at}")
        lines.extend(filter(None, (row.range_label, row.reason and "Assumption · " + row.reason,
                                    row.alternative and "Alternative · " + row.alternative)))
        if not report.matches(row) or report.conflict_message([row]):
            lines.append("Result unavailable or disputed for this definition.")
            continue
        actual = report.figures[row.basis]
        lines.append(" · ".join(filter(None, (report.difference(row), row.range_result(actual)))))
        first = next((r for r in firsts if initial._same(r, row)
                      and _utc_timestamp(r.saved_at) < _utc_timestamp(row.saved_at)), None)
        if first:
            references.append(journal.reference(first))
            saved = estimates.MatchedEstimate(row, actual).error_saved(Decimal(first.usd))
            lines.append(f"First USD {Decimal(first.usd):,f} · {first.saved_at} · "
                         f"Reduction in absolute error at final lock USD {saved:+,f}")
    return lines, references


def packet(link, context, include_prices, *, fd):
    """Read all relevant owner entries under the same lock, including on final confirmation."""
    key, now = link.identity, context["now"]
    issuer, source = context["issuers"][key], context["snapshots"][key]
    report, _ = estimates._direct_quarter(issuer, source, context["inventories"][key], now, link.end)
    if not report or report.period.start != link.start or report.identity != key:
        raise ValueError("Quarter changed")
    lines, references = _estimates(link, report, estimates._read(fd)[0], initial._read(fd, now)[0])
    if not lines:
        lines.append("No estimate locked for this issuer and exact fiscal period before SEC acceptance.")
    terms = []
    if include_prices:
        plan, _ = _plans(valuation._read(fd)[0], key, report.accepted_at, now)
        if not plan:
            terms.append("No valuation plan saved before SEC acceptance.")
        else:
            references.append(journal.reference(plan))
            items, gaps = {}, []
            saves = (latest_snapshot(source), *getattr(source, "retained", ()))
            _valuation(items, issuer, plan, saves, report.accepted_at, gaps)
            terms.append(f"Plan saved {plan.saved_at} · Before SEC acceptance. Results may have been public earlier.")
            terms.extend(f"{item.label} · {item.value}" for item in items.values())
            terms.extend(gaps)
    return Packet(tuple(lines), tuple(terms), tuple(references))


def _show(st, lines):
    for line in lines:
        st.text(line, width="stretch")


def show_judgment(st, previous, plan, prefix):
    st.text(f"{previous.position} · {previous.reason}", width="stretch")
    if previous.revised:
        st.text(f"Revised explanation · {previous.revised}", width="stretch")
    token = _scope(prefix, previous)
    with st.expander("What I reviewed at that time"):
        _show(st, previous.forecasts)
        if previous.valuation and st.checkbox("Show the historical valuation review", key=token+"-prices"):
            _show(st, previous.valuation)
    if next_plan := previous.next_plan(plan):
        item = next_plan.links[0]
        st.text(f"Next test · {item.start} to {item.end} · {item.test} · Review {next_plan.review_by} ET")


def render_judgment(st, root, profile, revision, plan, link, current, context, prefix):
    scope = _scope(prefix, link, current.evidence)
    st.markdown(f"**{link.ticker} · Does my explanation still hold?**")
    include = st.checkbox("Include my valuation case before this filing", key=scope+"-price")
    try:
        with _list_directory(root) as fd:
            if fd is None:
                raise ValueError("Missing history")
            fcntl.flock(fd, fcntl.LOCK_SH)
            material = packet(link, context, include, fd=fd)
    except (ValueError, TypeError, OSError, RecursionError, KeyError, OverflowError):
        st.warning("The saved review inputs could not be verified. Reopen the evidence before recording a judgment.")
        return
    _show(st, material.forecasts)
    if include:
        _show(st, material.valuation)
    st.caption("A positive error reduction means the final estimate was closer. This comparison cannot tell "
               "you why. Review the original explanation and alternative above before deciding.")
    position = st.radio("My judgment", journal.JUDGMENTS, index=None, key=scope+"-choice")
    if not position:
        return
    revised = ""
    if position == journal.JUDGMENTS[1]:
        revised = st.text_input("My revised explanation", max_chars=240, key=scope+"-revision").strip()
        if not revised or revised.casefold() == plan.event.casefold():
            st.caption("State what changed or keep the original explanation.")
            return
    reason = st.text_input("Which evidence changed or preserved my view?", max_chars=240, key=scope+"-why").strip()
    note = st.text_input("What should I check in the next estimate?", max_chars=240, key=scope+"-lesson").strip()
    follow_up = ()
    comparison = ()
    if st.checkbox("Test this explanation again in a future 10-Q", key=scope+"-repeat"):
        start, end = _interval(st, link.ticker, context["now"], scope)
        test = st.selectbox("What would challenge my view next time?", journal.CONDITIONS, index=None,
                            key=_scope(scope, start, end, position, revised))
        if not start or not end or not test:
            return
        if test != link.test:
            from src.holdings_challenge_switch import from_context, render
            proposed = journal.Link(*link.identity, "Company under review", test, start.isoformat(), end.isoformat())
            comparison = from_context(context, link, proposed.start, proposed.end, test)
            render(st, link, proposed, comparison, scope)
        due = st.date_input("Review my next test on (ET)", value=None, min_value=end+timedelta(days=1),
                            key=_scope(scope, end, "due"))
        if not due:
            return
        follow_up = (start.isoformat(), end.isoformat(), test, due.isoformat())
        st.caption("Daily research will show this test on the chosen date. The earlier alternative stays with it.")
    cache = _monitor_revision(st)
    review = Review(material, include, position, reason, revised, follow_up, comparison)
    token = _scope(scope, review, note, revision, cache)
    confirmed = st.checkbox("I reviewed the filing and this judgment", key=token+"-ok",
                            disabled=not (reason and note))
    st.caption("This saves a private research judgment. Your original thesis, estimates and valuation stay unchanged.")
    if st.button("Save my judgment", key=token+"-save", disabled=not confirmed) and confirmed and note and reason:
        try:
            journal.save_lesson(root, profile.revision, revision, plan, link, current, note, context, cache,
                                review=review)
        except (ValueError, OSError, RecursionError, KeyError, TypeError, OverflowError):
            st.warning("Could not confirm the judgment. Reopen the filing and check for changes to your records.")
            return
        st.rerun()
