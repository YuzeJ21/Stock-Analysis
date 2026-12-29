"""Trace the same reported pattern through adjacent quarters and an alternative comparison window."""
from dataclasses import dataclass

from src import holdings_review as view
from src.holdings_business_question import Answer, answer, compare_reports
from src.holdings_concentration import stock_exposure
from src.holdings_expectations import comparable_year_ago
from src.holdings_release_claims import QUARTER_OVER_QUARTER, YEAR_OVER_YEAR
from src.holdings_scenarios import scenario_weight
from src.reported_earnings import _adjacent_quarters


def _basis(row):
    return tuple((f.subject, f.basis) for f in row.facts)


def _changed(left, right):
    return ", ".join(f"{a.subject.capitalize()} · {a.direction} → {b.direction}"
                     for a, b in zip(left.facts, right.facts, strict=True)
                     if a.direction != b.direction) or "No direction changed"


@dataclass(frozen=True)
class Trend:
    sequence: tuple[Answer, ...]
    alternate: Answer
    stop: str

    @property
    def state(self):
        if not self.sequence:
            return "Unknown"
        if len(self.sequence) < 2:
            return "Only one comparison"
        last, previous = self.sequence[:2]
        if last.status == "Matches":
            return "Repeated" if previous.status == last.status else "New match"
        return "Match ended" if previous.status == "Matches" else "Neither matched"

    @property
    def run(self):
        n = 0
        for result in self.sequence:
            if result.status != "Matches":
                break
            n += 1
        return n if self.sequence else None

    @property
    def alternative(self):
        if self.alternate.issue:
            return "Unknown"
        if self.sequence and _basis(self.alternate) != _basis(self.sequence[0]):
            return "Different basis"
        return self.alternate.status


def trace(company, current, parsed, context):
    key = company.key
    parts, window = parsed
    other = QUARTER_OVER_QUARTER if window == YEAR_OVER_YEAR else YEAR_OVER_YEAR
    inv = context["inventories"].get(key)
    alternative = answer(company, (parts, other), inv, context["incomplete"])
    if current.issue:
        return Trend((), alternative, current.issue)
    history = [current]
    stop = "Reached the end of the available direct quarters."
    for i in range(len(company.reports)-2, -1, -1):
        end, report, issue = company.reports[i]
        following = history[-1].reports[-1]
        if not report or issue:
            stop = f"{end} · Check the missing or disputed 10-Q."
            break
        if not _adjacent_quarters(report.period, following.period) or report.accepted_at >= following.accepted_at:
            stop = f"{end} · No adjacent, earlier accepted direct quarter. No missing quarter inferred."
            break
        if window == YEAR_OVER_YEAR:
            prior = comparable_year_ago(context["issuers"][key], report.period, context["snapshots"].get(key),
                                        inv, context["now"])
        else:
            prior = company.reports[i-1][1] if i else None
        previous = compare_reports(key, parsed, inv, prior, report, require_latest=False)
        if previous.issue:
            stop = f"{end} · {previous.issue}"
            break
        a, b = previous.reports[0], history[-1].reports[0]
        if _basis(previous) != _basis(current):
            stop = f"{end} · The reporting definition changed."
            break
        if not _adjacent_quarters(a.period, b.period) or a.accepted_at >= b.accepted_at:
            stop = f"{end} · The comparison quarters do not form a consecutive series."
            break
        history.append(previous)
    return Trend(tuple(history), alternative, stop)


def _weight(st, trends, values):
    if not values:
        return
    rows = []
    for group in ("Repeated", "New match", "Match ended", "Neither matched", "Only one comparison", "Unknown"):
        names = [k[0] for k, t in trends.items() if t.state == group]
        if names:
            rows.append((group, ", ".join(names), scenario_weight(stock_exposure(values, names)[1])))
    st.html(view._wrap(view._table("Stock weight by pattern history", ("Latest two tests", "Holdings", "Weight"), rows)))
    st.caption("Every stock enters once at its current verified weight. These are today’s holdings, "
               "without reconstructing past quantities.")


def render_trends(st, parsed, companies, results, context, values, token, root, profile, review_sources):
    trends = {k: trace(companies[k], row, parsed, context) for k, row in results.items()}
    window, other = ("YoY", "QoQ") if parsed[1] == YEAR_OVER_YEAR else ("QoQ", "YoY")
    fields = ("Holding", f"Latest {window}", "Consecutive matches", "Last two tests", "What changed",
              f"Latest {other}")
    rows = []
    for key, trend in trends.items():
        series = trend.sequence
        changes = _changed(series[1], series[0]) if len(series) >= 2 else "—"
        rows.append((key[0], results[key].status, trend.run if series else "—", trend.state, changes, trend.alternative))
    st.html(view._wrap(view._table("Business pattern history", fields, rows)))
    st.caption(f"Test the same directions on consecutive {window} comparisons ending at the latest 10-Q. "
               f"The final column changes only the comparison period to {other}. Seasonality and a different "
               "starting point can change the answer. A run stops at a gap, conflict or change in definition.")
    _weight(st, trends, values)
    if (review_sources and len(trends) > 1
            and st.checkbox("Did linked businesses show the same pattern when one filed first?", key=token+"-order")):
        from src.holdings_filing_sequence import render_sequence
        summaries, _ = review_sources()
        render_sequence(st, root, profile, summaries, trends, context["now"], token)
    by_name = {k[0]: t for k, t in trends.items()}
    name = st.selectbox("Trace a business pattern", list(by_name), key=token+"-trace")
    if name not in by_name:
        return
    item = by_name[name]
    st.caption(f"{name} · {item.stop}")
    lines, links = [], {}
    for label, result in ([(window, r) for r in item.sequence] + [(other, item.alternate)]):
        if result.issue:
            st.caption(f"{label} · {result.issue}")
            continue
        a, b = result.reports
        lines.append((label, a.period.end, b.period.end, *(f.statement for f in result.facts), result.status))
        for q in (a, b):
            links[q.period.end] = q.period.source_url
    if lines:
        fields = ("Window", "Prior end", "Current end", *(s.capitalize() for s, _ in parsed[0]), "Answer")
        st.html(view._wrap(view._table(f"Filed comparisons for {name}", fields, lines)))
        with st.container(horizontal=True):
            for end, url in sorted(links.items()):
                st.link_button(f"{name} · Trend 10-Q · {end}", url, key=f"{token}-trend-{name}-{end}")
