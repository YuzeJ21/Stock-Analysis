"""Locate the selected pair's joint gaps relative to verified SEC acceptance times."""
from bisect import bisect_right
from dataclasses import dataclass
from statistics import mean

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_adjusted_moves import points
from src.holdings_business_history import _scope
from src.holdings_post_earnings import _checked_inventory
from src.holdings_sessions import close_time

_BUCKETS = ("First close", "Following four", "Outside five closes", "Unknown")


@dataclass(frozen=True)
class Release:
    name: str
    form: str
    stamp: str
    source: str
    first: int


def calendar(window, members, inventories, checks, coverage, now):
    """The previous four sessions can overlap day one. Use the first close strictly after acceptance."""
    closes = [close_time(_iso_date(day)) for day in window.dates]
    unknown, releases, warnings = set(), [], []
    for p in members:
        key = p.identity
        inv = _checked_inventory(p, inventories.get(key), checks.get(key, {}), coverage.get(key), now)
        if not inv:
            warnings.append(f"{p.ticker} · Recheck this company's filing inventory in Monitor.")
            unknown.update(range(21))
            continue
        anchors = [*inv["periods"]["annual"], *inv["periods"]["quarterly"], *inv["earnings_reports"]]
        earliest = min((_utc_timestamp(r["accepted_at"]) for r in anchors), default=None)
        observed = _utc_timestamp(inv["observed_at"])
        for i in range(21):
            if not earliest or earliest > closes[59+i] or observed < closes[64+i]:
                unknown.add(i)
        for row in (*anchors, *inv.get("metadata_gaps", ())):
            first = bisect_right(closes, _utc_timestamp(row["accepted_at"]))-64
            if not -4 <= first < 21:
                continue
            if not row["source_url"]:
                unknown.update(range(max(0, first), min(21, first+5)))
                warnings.append(f"{p.ticker} · Missing primary document for {row['form']} at {row['accepted_at']}.")
                continue
            releases.append(Release(p.ticker, row["form"], row["accepted_at"], row["source_url"], first))
    buckets = []
    for i in range(21):
        ages = [i-r.first for r in releases if 0 <= i-r.first < 5]
        buckets.append(_BUCKETS[0] if 0 in ages else _BUCKETS[3] if i in unknown else
                       _BUCKETS[1] if ages else _BUCKETS[2])
    return tuple(buckets), sorted(releases, key=lambda r: (r.first, r.name, r.stamp)), warnings


def breakdown(window, finding, pair, buckets):
    for group in _BUCKETS:
        days = [i for i, value in enumerate(buckets) if value == group]
        hits = [i for i in days if i in finding.days]
        cross = sum(i in finding.common for i in hits) if finding.common is not None else "—"
        worst = min(hits, key=pair.contributions.__getitem__, default=None)
        yield (group, len(days), len(hits), cross, sum(window.basket[i].gap < 0 for i in hits),
               points(mean(pair.contributions[i] for i in hits)) if hits else "—",
               window.dates[64+worst] if worst is not None else "—")


def render(st, profile, window, finding, pair, inventories, checks, coverage, now, token):
    if not st.checkbox("Did the pair still fall short outside filing windows?", key=token+"-timing"):
        return
    members = [p for p in profile.positions if p.identity in finding.keys]
    buckets, releases, warnings = calendar(window, members, inventories, checks, coverage, now)
    for warning in warnings:
        st.caption(warning)
    if all(group == "Unknown" for group in buckets):
        st.caption("Filing timing is unknown. Both companies need checked histories spanning the comparison.")
        return
    rows = list(breakdown(window, finding, pair, buckets))
    fields = ("SEC filing window", "Sessions", "Joint gaps", "Both funds", "Portfolio also short",
              "Mean pair effect", "Worst joint date")
    st.html(view._wrap(view._table("Shortfalls around either company's filings", fields, rows)))
    st.caption("Each date counts once. Use the first US close strictly after either company's filing, then the "
               "following four sessions. A new filing takes precedence. Means cover joint gaps only. Unknown "
               "covers missing documents or incomplete date coverage unless a first close is already verified.")
    st.caption("These are SEC acceptance dates for periodic and current reports, including amendments. "
               "They may differ from earnings announcements. Other news, other holdings and causation are untested.")
    dates = [(window.dates[64+i], buckets[i], ", ".join(f"{r.name} {r.form}" for r in releases
              if 0 <= i-r.first < 5) or "—", points(pair.contributions[i])) for i in finding.days]
    st.html(view._wrap(view._table("Filing context for joint gaps",
                                   ("Day", "Window", "Known filings within five closes", "Pair effect"), dates)))
    with st.expander("Check the accepted filings and overlapping windows"):
        for n, r in enumerate(releases):
            st.caption(f"{r.name} · {r.form} · Accepted {r.stamp} · First close {window.dates[64+r.first]}")
            st.link_button(f"{r.name} · Inspect {r.form}", r.source, key=_scope(token, n, r))
        if not releases:
            st.caption("No matched report in the checked windows.")
