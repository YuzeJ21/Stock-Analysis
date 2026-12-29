"""Measure the owner's revenue revision against keeping the first dollar gap to guidance."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_guidance as guides
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import Expectation
from src.holdings_first_estimates import FirstEstimate, _same
from src.holdings_forecast_revision import ForecastRevision
from src.holdings_review import _table, _wrap, exact_usd


def _midpoint(row):
    return (Decimal(row.low) + Decimal(row.high)) / 2


@dataclass(frozen=True)
class Comparison:
    first: FirstEstimate
    final: Expectation
    opening: guides.Guidance
    latest: guides.Guidance

    @property
    def midpoint_change(self):
        return _midpoint(self.latest) - _midpoint(self.opening)

    @property
    def carried(self):
        return Decimal(self.first.usd) + self.midpoint_change

    @property
    def extra(self):
        return Decimal(self.final.usd) - self.carried


def compare(first, final, versions):
    """The second save is the cutoff, even if an update was later backfilled with an earlier publication date."""
    if not _same(first, final) or _utc_timestamp(first.saved_at) >= _utc_timestamp(final.saved_at):
        return None, "Need two separate saves for the same quarterly figure."
    opening = guides._at_lock(versions, first)
    if opening is None:
        return None, "No matching guidance recorded before the first estimate."
    latest = guides._at_lock(versions, final)
    changes = [row for row in versions if _same(first, row)
               and _utc_timestamp(opening.saved_at) < _utc_timestamp(row.saved_at) < _utc_timestamp(final.saved_at)]
    if opening.withdrawn or any(row.withdrawn for row in changes):
        return None, "Guidance was withdrawn. A reissue cannot continue the earlier comparison."
    if any(guides.recording_gap(row, _utc_timestamp(first.saved_at)) for row in changes):
        return None, "An update published by the first save date was entered later. The order is uncertain."
    result = Comparison(first, final, opening, latest)
    if result.carried < 0:
        return None, "Keeping the original gap would imply negative revenue."
    return result, ""


def _trace(st, case, *, preview):
    name = "Draft" if preview else "Final"
    first, last = case.first, case.final
    gap = Decimal(first.usd) - _midpoint(case.opening)
    st.text(f"First · {first.saved_at} · {exact_usd(Decimal(first.usd))} · Gap to midpoint {exact_usd(gap, signed=True)}\n"
            f"Guidance midpoint · {exact_usd(_midpoint(case.opening))} → {exact_usd(_midpoint(case.latest))} · "
            f"Change {exact_usd(case.midpoint_change, signed=True)}\n"
            f"Keeping my original gap · {exact_usd(case.carried)} · Additional revision · {exact_usd(case.extra, signed=True)}\n"
            f"{name} · {last.saved_at} · {exact_usd(Decimal(last.usd))}", width="stretch")
    if preview:
        st.caption(ForecastRevision(case.carried, Decimal(last.usd)).test(last.low_usd, last.high_usd))
    else:
        st.text("\n".join(filter(None, [first.reason, last.reason, last.lesson_change, last.filing_change])),
                width="stretch")
    for label, row in [("First", case.opening), (name, case.latest)]:
        if label == name and (preview or case.opening == row):
            continue
        st.caption(f"{label} guidance · {row.interval} · Recorded {row.saved_at}")
        st.link_button(f"{label} source · {row.published}", row.source, key=_scope("gap", preview, case, label))


def render_preview(st, first, draft, versions):
    case, issue = compare(first, draft, versions)
    if not case:
        st.caption(f"Guidance change since my first estimate unavailable. {issue}")
        return
    st.markdown("**What if I changed my first estimate by just the change in guidance?**")
    st.caption("Keep the dollar gap to the guidance midpoint. Compare that amount with your own draft.")
    _trace(st, case, preview=True)


def render_history(st, root, cases):
    scored = [(first, lock, report, match) for first, lock, report, _, match, _ in cases
              if match and first.basis in guides._REVENUE]
    if not scored:
        return
    try:
        versions, _ = guides.saved_guidance(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Guidance changes could not be verified. The first and final estimates remain separate.")
        return
    if not any(_same(first, row) for first, *_ in scored for row in versions):
        return
    rows, choices, held = [], [], []
    for first, lock, report, match in scored:
        case, issue = compare(first, lock, versions)
        if not case:
            held.append(f"{first.ticker} · {first.end} · {issue}")
            continue
        delta = match.error_saved(case.carried)
        actual = match.reported
        rows.append((lock.ticker, lock.end, exact_usd(case.midpoint_change, signed=True),
                     exact_usd(case.extra, signed=True), exact_usd(abs(actual-Decimal(first.usd))),
                     exact_usd(abs(actual-case.carried)), exact_usd(abs(match.difference)),
                     exact_usd(delta, signed=True)))
        choices.append((case, actual, report.period.source_url, delta))
    with st.expander("Did my revision improve on the change in guidance?"):
        st.caption(f"{len(rows)} of {len(scored)} verified revenue pairs comparable. Move the first estimate by "
                   "the change in the guidance midpoint, keeping the original dollar gap. Compare all three "
                   "absolute errors against one filing. Positive error reduction means the final beat that "
                   "alternative. The records cannot show what you saw or why you revised.")
        for line in held:
            st.text(line)
        if not choices:
            return
        moved = [delta for case, _, _, delta in choices if case.midpoint_change]
        if moved:
            st.caption(f"Midpoint changed · {sum(d > 0 for d in moved)} closer · {sum(d < 0 for d in moved)} farther "
                       f"· {moved.count(0)} tied. Unchanged midpoints are outside these counts.")
        columns = ("Holding", "End", "Midpoint change", "Additional revision", "First error", "Original gap error",
                   "Final error", "Error reduction vs keeping gap")
        st.html(_wrap(_table("Revenue revisions and the guidance midpoint", columns, rows)))
        index = 0
        if len(choices) > 1:
            index = st.selectbox("Inspect the estimates and guidance", range(len(choices)),
                                 format_func=lambda i: " · ".join(rows[i][:2]), key=_scope("offsets", choices))
        case, actual, source, delta = choices[index]
        if delta < 0 and abs(actual-Decimal(case.first.usd)) > abs(actual-Decimal(case.final.usd)):
            st.text("The final was closer than my first estimate but farther from the filing than keeping the "
                    "original gap. What evidence supported the additional change?")
        _trace(st, case, preview=False)
        st.link_button(f"Reported {exact_usd(actual)} · {case.final.end}", source, key=_scope("gap-result", case))
