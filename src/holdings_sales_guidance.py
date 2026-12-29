"""Can the same quarterly sales path satisfy the owner, recorded management ranges and the annual DCF?"""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_plan_guidance import _retrospective, range_change


@dataclass(frozen=True)
class Quarter:
    owner: object
    before: object
    latest: object
    later: tuple

    def band(self, source):
        if source == "Mine":
            e = self.owner
            return (Decimal(e.low_usd), Decimal(e.high_usd)) if e.low_usd else None
        g = self.before if source == "At lock" else self.latest
        if not g or g.withdrawn or _retrospective(g):
            return None
        return Decimal(g.low), Decimal(g.high)


def quarters(case, versions, now):
    for entry in case.entries:
        matched = [r for r in versions if r.identity == (entry.ticker, entry.sec_cik)
                   and (r.start, r.end, r.basis) == (entry.start, entry.end, entry.basis)
                   and _utc_timestamp(r.saved_at) <= now]
        before = guidance._at_lock(matched, entry)
        later = tuple(r for r in matched if _utc_timestamp(r.saved_at) >= _utc_timestamp(entry.saved_at))
        yield Quarter(entry, before, matched[-1] if matched else None, later)


def agreement(rows, source, *, joint=False):
    """Intersect by quarter first. Opposing errors can cancel in an aggregate comparison."""
    limits, missing, separate = [], [], []
    for q in rows:
        band = q.band(source)
        if joint and (mine := q.band("Mine")) and band:
            band = max(mine[0], band[0]), min(mine[1], band[1])
        elif joint:
            band = None
        if not band:
            missing.append(q.owner.end)
        elif band[0] > band[1]:
            separate.append(q.owner.end)
        else:
            limits.append(band)
    if separate:
        return None, "Disjoint · " + ", ".join(separate)
    if missing or not limits:
        return None, "Incomplete · " + ", ".join(missing)
    return (sum(a for a, _ in limits), sum(b for _, b in limits)), ""


def _range(q, source):
    row = q.before if source == "At lock" else q.latest
    if not row:
        return "No exact match"
    return row.interval + (" · Retrospective" if _retrospective(row) else "")


def _table(st, rows, required):
    gaps = []
    for q in rows:
        revision = range_change(q.before, q.later, _utc_timestamp(q.owner.saved_at))
        current = q.band("Latest")
        own = q.band("Mine")
        gap = guidance._overlap(q.owner, q.latest) if own and current else "Unknown"
        gaps.append((q.owner.end, _range(q, "At lock"), _range(q, "Latest"), revision, gap))
    fields = ("Quarter end", "Before my lock", "Latest on file", "Change", "My range vs latest")
    st.html(view._wrap(view._table("Management ranges for each remaining quarter", fields, gaps)))
    comparisons, totals = [], {}
    for label, source, joint in (("My ranges", "Mine", False), ("Guidance at each lock", "At lock", False),
                                 ("Both at each lock", "At lock", True), ("Latest guidance", "Latest", False),
                                 ("Both with latest", "Latest", True)):
        band, issue = agreement(rows, source, joint=joint)
        totals[label] = band
        if not band:
            comparisons.append((label, "—", "—", "—", issue))
            continue
        lo, hi = band
        status = "Below target" if hi < required else "All meet" if lo >= required else "Part meets"
        comparisons.append((label, view.exact_usd(lo), view.exact_usd(hi),
                            view.exact_usd(hi-required, signed=True), status))
    fields = ("Quarterly constraints", "Total low", "Total high", "High less needed", "Can meet?")
    st.html(view._wrap(view._table("Can one remaining sales path meet the DCF?", fields, comparisons)))
    mine, latest, both = (totals[name] for name in ("My ranges", "Latest guidance", "Both with latest"))
    if mine and latest and min(mine[1], latest[1]) >= required and (not both or both[1] < required):
        st.text("Each source can reach the annual target on its own. No single set of quarterly sales within "
                "both ranges reaches it. Check which quarter each source relies on.", width="stretch")
    if both and both[1] < required:
        rows_out = []
        for q in rows:
            personal, management = q.band("Mine")[1], q.band("Latest")[1]
            ceiling = min(personal, management)
            needed = required - (both[1] - ceiling)
            binding = "Both" if personal == management else "Mine" if personal < management else "Guidance"
            rows_out.append((q.owner.end, binding, view.exact_usd(ceiling), view.exact_usd(needed),
                             view.exact_usd(max(Decimal(0), needed-personal)),
                             view.exact_usd(max(Decimal(0), needed-management))))
        fields = ("Quarter end", "Lower ceiling", "Joint high", "Needed alone", "Above my high", "Above guidance high")
        st.html(view._wrap(view._table("Which ceilings constrain a recovery?", fields, rows_out)))
        st.caption("Needed alone puts every other quarter at its joint high. The last two columns show how far "
                   "that one quarter would have to exceed each upper bound.")


def render(st, root, case, now, token):
    if not st.checkbox("Can the same sales path fit my ranges and management guidance?", key=token+"-guidance"):
        return
    try:
        versions = guidance.saved_guidance(root)[0]
    except (OSError, ValueError, RecursionError):
        st.caption("The private guidance record cannot be verified. Your sales comparison remains available.")
        return
    rows = tuple(quarters(case, versions, now))
    if not any(q.latest for q in rows):
        st.caption("No recorded guidance matches the issuer, fiscal dates and sales definition.")
        return
    _table(st, rows, case.required)
    st.caption("These are owner-transcribed quarterly ranges. At lock uses the last record saved strictly before "
               "each personal estimate. Each row uses the same current annual target. Guidance entered on or after "
               "quarter end, withdrawals and missing periods leave a gap. No older range fills it. "
               "Both means that every quarter must satisfy both sources together. Equality meets the target.")
    with st.expander("Check the guidance wording, dates and sources"):
        for q in rows:
            st.text(f"Quarter ending {q.owner.end} · Forecast locked {q.owner.saved_at}", width="stretch")
            for row in ((q.before,) if q.before else ()) + q.later:
                stamp = _utc_timestamp(q.owner.saved_at)
                timing = "On file before lock" if row == q.before else "Recorded at or after lock"
                if note := guidance.recording_gap(row, stamp):
                    timing += " · " + note
                st.text(f"{timing} · {row.interval} · Published {row.published} · Saved {row.saved_at}\n"
                        + row.wording, width="stretch")
                st.link_button(f"Check source for {row.end} · {row.published}", row.source, key=_scope(token, row))
