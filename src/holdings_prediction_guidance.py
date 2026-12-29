"""Reconstruct which owner predictions overlapped the guidance actually on file."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import _BASES


def _fit(pair, guide):
    if not guide:
        return "No record"
    if guide.withdrawn:
        return "Withdrawn"
    return pair.fit(Decimal(guide.low), Decimal(guide.high))


def _shift(pair, earlier, later):
    """Change only the center or width. Inclusive comparisons preserve half-cent boundaries."""
    if later.withdrawn:
        return "Withdrawn"
    if not earlier:
        return "First range"
    if earlier.withdrawn:
        return "Reissued"
    old, new = _fit(pair, earlier), _fit(pair, later)
    if old == new:
        return "Same overlap"
    a, b, c, d = map(Decimal, (earlier.low, earlier.high, later.low, later.high))
    move = (c+d-a-b)/2
    if a + move < 0 or c - move < 0:
        return "Isolated change implies negative revenue"
    center = pair.fit(a+move, b+move) == new
    width = pair.fit(c-move, d-move) == new
    if center and width:
        return "Either change alone"
    if center or width:
        return "Midpoint alone" if center else "Width alone"
    return "Both changes needed"


def timeline(link, pair, versions, saved, now):
    matched = [r for r in versions if r.identity == link.identity
               and (r.start, r.end, r.basis) == (link.start, link.end, pair.basis)
               and _utc_timestamp(r.saved_at) <= now]
    baseline = next((r for r in reversed(matched) if _utc_timestamp(r.saved_at) < saved), None)
    previous, rows = baseline, []
    for r in matched:
        recorded = _utc_timestamp(r.saved_at)
        if r == baseline:
            timing, effect = "On file at test", "Starting point"
        elif recorded < saved:
            continue
        elif recorded.date() >= _iso_date(link.end):
            rows.append((r, "Retrospective", "Excluded", "—"))
            continue
        else:
            gap = guidance.recording_gap(r, saved)
            timing = "Recorded since test" if recorded > saved else "Recorded at same time"
            if gap:
                timing += " · " + gap
            effect = _shift(pair, previous, r)
            previous = r
        rows.append((r, timing, _fit(pair, r), effect))
    return _fit(pair, baseline), _fit(pair, previous), rows


@dataclass(frozen=True)
class Change:
    ref: str
    identity: tuple
    end: str
    saved_at: str
    before: str
    current: str
    evidence: tuple

    def route(self, sheet):
        return {"hp-section": "Business review", "hp-portfolio-focus": (sheet, self.ref, self.identity, self)}

    @property
    def status(self):
        if self.before == self.current:
            return f"Returned to {self.current.lower()}"
        return f"{self.before} → {self.current}"


def changes(plans, versions, now):
    """One cue per investigation and company. Only a change in overlap or withdrawal opens a question."""
    from src.holdings_portfolio_tests import reference

    result = []
    for ref, plan in plans.items():
        for link, pair in zip(plan.links, plan.predictions, strict=True):
            if not link.test.startswith("Revenue ") or link.end <= now.date().isoformat():
                continue
            before, current, rows = timeline(link, pair, versions, _utc_timestamp(plan.saved_at), now)
            if not any(fit != before for _, _, fit, _ in rows):
                continue
            result.append(Change(ref, link.identity, link.end, plan.saved_at, before, current,
                                 tuple(reference(row) for row, *_ in rows)))
    return result


def render_guidance(st, root, plan, readings, context, prefix, *, focus=None):
    revenue = [(link, pair) for link, pair in zip(plan.links, plan.predictions, strict=True)
               if link.test.startswith("Revenue ")]
    if focus:
        st.session_state[prefix+"-guidance"] = True
    if not revenue or not st.checkbox("Did guidance change which predictions overlapped?", key=prefix+"-guidance"):
        return
    try:
        versions, _ = guidance.saved_guidance(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify the private guidance history. The filing comparison remains independent.")
        return
    if focus:
        from src.holdings_portfolio_tests import reference
        if focus not in changes({reference(plan): plan}, versions, context["now"]):
            st.warning("This guidance comparison changed. Reopen Daily research for the current question.")
            return
        st.text(f"{focus.identity[0]} · Quarter ending {focus.end} · {focus.status}")
    st.caption("Check the owner's transcriptions against their sources. Only guidance recorded strictly before "
               "the investigation counts at the start. Entries on or after the quarter’s last UTC date stay "
               "out of the comparison. Overlap at one endpoint counts. It cannot establish a cause.")
    summary, detail, sources = [], [], []
    for link, pair in revenue:
        first, latest, rows = timeline(link, pair, versions, _utc_timestamp(plan.saved_at), context["now"])
        observation, _ = readings[link.ticker]
        actual, verdict = pair.assess(link, observation.test if observation else None)
        amount = observation.test.after if not verdict.startswith("Unknown") else None
        summary.append((link.ticker, _BASES[pair.basis], first, latest, actual, verdict))
        if amount is not None:
            end, url = observation.test.sources[-1]
            st.link_button(f"{link.ticker} · 10-Q for {end}", url, key=_scope(prefix, "guidance", link))
        for guide, timing, fit, effect in rows:
            vs = guidance._result(guide, amount) if fit != "Excluded" and not guide.withdrawn else "—"
            detail.append((link.ticker, guide.published, guide.saved_at[:10], timing, guide.interval, fit, effect, vs))
            sources.append(guide)
    fields = ("Company", "Definition", "At test", "Last on file before quarter end", "Filed", "Filed fit")
    st.html(view._wrap(view._table("Guidance overlap and the filed result", fields, summary)))
    if not detail:
        st.caption("No guidance recorded on the same issuer, dates and revenue definition.")
        return
    fields = ("Company", "Published", "Recorded UTC", "Timing", "Management range", "Overlaps",
              "What changed overlap?", "Filed vs guidance")
    st.html(view._wrap(view._table("Guidance changes against precommitted ranges", fields, detail)))
    st.caption("Both means the guidance touched each prediction, possibly at different amounts. "
               "Compare successive versions by changing only the midpoint or only the width. A withdrawal "
               "ends the comparison until a new range is recorded. Earlier publication cannot show when you saw it.")
    with st.expander("Inspect the guidance behind these comparisons"):
        for row in sources:
            st.text(f"{row.ticker} · {row.start} to {row.end} · Recorded {row.saved_at}\n{row.wording}",
                    width="stretch")
            st.link_button(f"{row.ticker} · Published {row.published}", row.source, key=_scope(prefix, row))
