"""Historical order of original 10-Qs behind an owner-reviewed business link."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_question import Answer
from src.holdings_drivers import reviewed_business_groups
from src.holdings_question_candidates import difference
from src.holdings_sales_surprises import render_replay


@dataclass(frozen=True)
class Pair:
    first: Answer
    second: Answer
    links: tuple

    @property
    def stamps(self):
        return tuple(q.reports[-1].accepted_at for q in (self.first, self.second))

    @property
    def order(self):
        return "Simultaneous" if self.stamps[0] == self.stamps[1] else (
            f"{self.first.key[0]} → {self.second.key[0]}")

    @property
    def timing(self):
        first, last = self.stamps
        known = max(_utc_timestamp(g.saved_at) for g in self.links)
        if known < first:
            return "Before both"
        if known == first or known == last:
            return "Tied with filing"
        return "Between filings" if known < last else "After both"

    @property
    def finding(self):
        if self.stamps[0] == self.stamps[1]:
            return "No order"
        if self.first.status == "Matches":
            return "Both matched" if self.second.status == "Matches" else "Only earlier matched"
        return "Only later matched" if self.second.status == "Matches" else "Neither matched"


def compare(trends, groups):
    """Count each company pair once even when several selected assumptions connect it."""
    linked = defaultdict(list)
    for group in groups:
        for pair in combinations(group.group[2], 2):
            if all(k in trends for k in pair):
                linked[pair].append(group)
    matches, gaps = [], []
    for (a, b), versions in linked.items():
        left, right = (trends[k].sequence for k in (a, b))
        names = f"{a[0]} and {b[0]}"
        if not left or not right:
            gaps.append(f"{names} · Missing latest comparison.")
            continue
        outcomes = [{r.reports[-1].period.end: r for r in rows} for rows in (left, right)]
        for end in sorted(set().union(*outcomes), reverse=True):
            one, two = (rows.get(end) for rows in outcomes)
            if not one or not two:
                gaps.append(f"{names} · {end} · No matching result in the other company’s checked history.")
                continue
            if issue := difference(one, two):
                gaps.append(f"{names} · {end} · {issue}.")
                continue
            first, second = sorted((one, two), key=lambda r: r.reports[-1].accepted_at)
            if second.reports[0].accepted_at >= first.reports[-1].accepted_at:
                gaps.append(f"{names} · {end} · The second company’s baseline was unavailable at the first filing.")
                continue
            matches.append(Pair(first, second, tuple(versions)))
    return tuple(matches), tuple(gaps)


def _counts(st, pairs):
    directions = defaultdict(list)
    for pair in pairs:
        if pair.finding != "No order":
            directions[pair.order].append(pair)
    if not directions:
        st.caption("No strictly ordered 10-Qs in the aligned comparisons.")
        return
    rows = []
    for label, group in directions.items():
        def counts(items):
            return tuple(sum(r.finding == name for r in items) for name in
                         ("Both matched", "Only earlier matched", "Only later matched", "Neither matched"))
        earlier = [r for r in group if r.timing == "Before both"]
        rows.append((label, len(group), *counts(group), len(earlier)))
    fields = ("10-Q order", "Periods", "Both matched", "Only earlier", "Only later", "Neither", "Links saved before both")
    st.html(view._wrap(view._table("What followed the first filing", fields, rows)))
    st.caption("Each row uses the same companies in the same SEC acceptance order. Only earlier and only later "
               "are exceptions to a shared pattern. The counts include historical comparisons before the links "
               "were saved. No order is assigned to tied times.")


def render_sequence(st, root, profile, summaries, trends, now, token):
    groups = reviewed_business_groups(
        st, root, profile, summaries, tuple(trends), now, prefix=token+"-sequence", inputs=trends,
        explanation="Compare only companies directly linked by a selected assumption. Check that the link still "
                    "applies before interpreting the order of their original quarterly filings.")
    if groups is None:
        return
    if not groups:
        st.caption("Choose a current shared assumption to check the order of its companies’ filings.")
        return
    pairs, gaps = compare(trends, groups)
    for reason in gaps:
        st.caption(reason)
    if not pairs:
        return
    _counts(st, pairs)
    choices = {}
    rows = []
    for pair in pairs:
        end = pair.first.reports[-1].period.end
        a, b = pair.stamps
        first, second = pair.first.key[0], pair.second.key[0]
        choices[f"{end} · {first} and {second}"] = pair
        rows.append((end, pair.order, f"{first} · {pair.first.status}", f"{second} · {pair.second.status}",
                     pair.finding, str(b-a), pair.timing))
    fields = ("End", "Accepted first → last", "Company A", "Company B", "Pattern", "Time apart", "Links saved")
    st.html(view._wrap(view._table("Linked filing order and exceptions", fields, rows)))
    st.caption("Timing uses the last save among the selected links for each pair. Periods and reported definitions "
               "must match. SEC acceptance can follow an earnings announcement. This retrospective question "
               "cannot establish a forecast, a causal relationship or what was known to the market.")
    selection = st.selectbox("Inspect a pair of filings", list(choices), key=_scope(token, groups, pairs))
    if selection not in choices:
        return
    pair = choices[selection]
    for g in pair.links:
        st.text(f"Link saved {g.saved_at} · {g.event}", width="stretch")
    for row in (pair.first, pair.second):
        st.text(f"{row.key[0]} · Accepted {row.reports[-1].accepted_at.isoformat()}\n{row.text}", width="stretch")
        with st.container(horizontal=True):
            for q in row.reports:
                st.link_button(f"{row.key[0]} · Sequence 10-Q · {q.period.end}", q.period.source_url,
                               key=_scope(token, "sequence", row.key, q.period.end))
    if pair.finding in ("Only earlier matched", "Only later matched"):
        for a, b in zip(pair.first.facts, pair.second.facts, strict=True):
            if a.matches != b.matches:
                st.text(f"{a.subject.capitalize()} · {pair.first.key[0]} {a.direction.lower()}, "
                        f"{pair.second.key[0]} {b.direction.lower()}. Which part of the shared explanation "
                        "would allow this difference?")
    render_replay(st, root, pairs, pair, now, token)
