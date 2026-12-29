"""Follow disagreements between non-overlapping ranges from lock to guidance revisions to the 10-Q."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_first_estimates import _same


def _signed_gap(entry, guide):
    """Positive if my entire sales interval lies above the guidance interval. A shared endpoint overlaps."""
    above = Decimal(entry.low_usd) - Decimal(guide.high)
    below = Decimal(guide.low) - Decimal(entry.high_usd)
    return above if above > 0 else -below if below > 0 else Decimal(0)


@dataclass(frozen=True)
class Disagreement:
    entry: forecasts.Expectation
    original: guidance.Guidance
    revisions: tuple
    gap: Decimal
    report: object
    issue: str

    @property
    def side(self):
        return "Above" if self.gap > 0 else "Below"

    @property
    def outcome(self):
        if not self.report:
            return "Unknown"
        value = self.report.figures[self.entry.basis]
        if Decimal(self.entry.low_usd) <= value <= Decimal(self.entry.high_usd):
            return "Mine only"
        if Decimal(self.original.low) <= value <= Decimal(self.original.high):
            return "Guidance only"
        return "Neither"

    @property
    def movement(self):
        if any(r.withdrawn for r in self.revisions):
            return "Interrupted"
        if any(guidance.recording_gap(r, _utc_timestamp(self.entry.saved_at)) for r in self.revisions):
            return "Timing uncertain"
        if not self.revisions:
            return "No later range"
        distances = [_signed_gap(self.entry, r) for r in self.revisions]
        last = distances[-1]
        if not last:
            return "Overlap"
        if self.gap * last < 0:
            return "Opposite side"
        if 0 in distances:
            return "Overlap lost"
        if abs(last) == abs(self.gap):
            return "Same gap"
        return "Narrower gap" if abs(last) < abs(self.gap) else "Wider gap"


def compare(entry, guides, issuer, snapshot, inventory, check, status, now):
    key = entry.ticker, entry.sec_cik
    if (key != (issuer.ticker, issuer.sec_cik) or entry.basis not in guidance._REVENUE
            or not entry.low_usd or Decimal(entry.low_usd) < 0 or _iso_date(entry.end) >= now.date()):
        return
    versions = [g for g in guides if _same(g, entry) and _utc_timestamp(g.saved_at) <= now]
    prior = guidance._at_lock(versions, entry)
    if not prior or prior.withdrawn or not (gap := _signed_gap(entry, prior)):
        return
    lock = _utc_timestamp(entry.saved_at)
    changed = tuple(g for g in versions if lock <= _utc_timestamp(g.saved_at)
                    and _utc_timestamp(g.saved_at).date() < _iso_date(entry.end))
    checked = forecasts._current_inventory(key, inventory, now, coverage={key: status}, checks={key: check})
    report, issue = None, "Refresh the current filing check."
    if checked:
        report, issue = guidance._actual(issuer, prior, snapshot, checked, check, now)
        original = original_period_filing(checked, entry.end)
        if report and (not original or report.period.accession != original["accession"]
                       or report.period.source_url != original["source_url"]
                       or not lock < report.accepted_at == _utc_timestamp(original["accepted_at"]) <= now):
            report, issue = None, "Check the original filing and acceptance time."
    return Disagreement(entry, prior, changed, gap, report, issue)


def _detail(st, item, token):
    entry = item.entry
    st.text(f"My sales range · {entry.start} to {entry.end} · {entry.basis} · Locked {entry.saved_at}\n"
            f"{view.exact_usd(Decimal(entry.low_usd))} to {view.exact_usd(Decimal(entry.high_usd))} · "
            f"Point {view.exact_usd(Decimal(entry.usd))}", width="stretch")
    if entry.reason:
        st.text(f"My original reason · {entry.reason}", width="stretch")
    if entry.alternative:
        st.text(f"My alternative · {entry.alternative}", width="stretch")
    for i, guide in enumerate((item.original, *item.revisions)):
        label = "Before lock" if not i else f"Later record {i}"
        st.text(f"{label} · {guide.interval} · Published {guide.published} · Saved {guide.saved_at}\n"
                f"{guide.wording}", width="stretch")
        st.link_button(f"{label} · Check management source", guide.source, key=_scope(token, "guide", guide))
    if item.report:
        value = item.report.figures[entry.basis]
        st.text(f"Reported {view.exact_usd(value)} · Accepted {item.report.accepted_at.isoformat()}\n"
                f"Original ranges · {item.outcome}", width="stretch")
        if item.movement not in ("Interrupted", "Timing uncertain") and item.revisions:
            st.text("Last comparable pre-close guidance · " + guidance._result(item.revisions[-1], value))
        st.link_button(f"{entry.ticker} · Open original 10-Q", item.report.period.source_url, key=token+"-filing")
    else:
        st.caption(item.issue)


def render(st, root, held, snapshots, inventories, checks, coverage, incomplete, guides, now):
    try:
        entries = forecasts.expectations(root)[0]
    except (OSError, ValueError, RecursionError):
        st.caption("Personal forecasts could not be verified.")
        return
    cases = {}
    for entry in reversed(entries):
        key = entry.ticker, entry.sec_cik
        if key in held:
            status = None if key in incomplete else coverage.get(key)
            case = compare(entry, guides, held[key], snapshots.get(key), inventories.get(key),
                           checks.get(key, {}), status, now)
            if case:
                cases[f"{entry.ticker} · {entry.end} · {entry.basis}"] = case
    if not cases:
        st.caption("No completed quarter with separate, non-overlapping ranges recorded before the forecast lock.")
        return
    st.caption("Each closed quarter compares your entire sales range with management guidance recorded before "
               "your estimate. A shared endpoint counts as overlap. A later revision never changes this comparison.")
    summary = []
    labels = ("Mine only", "Guidance only", "Neither", "Unknown")
    for side in ("Above", "Below"):
        for moved in (True, False, None):
            subset = [c for c in cases.values() if c.side == side and (
                (None if c.movement in ("Interrupted", "Timing uncertain") else c.movement == "Overlap") is moved)]
            if subset:
                state = "Unclear" if moved is None else "Yes" if moved else "No"
                summary.append((side, state, len(subset), *(sum(c.outcome == s for c in subset) for s in labels)))
    fields = ("My range", "Ended overlapping?", "Quarters", *labels)
    st.html(view._wrap(view._table("Which original range included filed sales?", fields, summary)))
    rows = [(label, c.side, view.exact_usd(abs(c.gap)), c.movement, c.outcome) for label, c in cases.items()]
    fields = ("Company and period", "My range", "Original gap", "Guidance by close", "Filed vs originals")
    st.html(view._wrap(view._table("Sales disagreements by quarter", fields, rows)))
    st.caption("Ended overlapping compares your original range with the last recorded guidance before quarter end. "
               "Withdrawals and uncertain publication order interrupt the comparison. Unknown results are excluded "
               "from the three outcome counts. These counts do not measure forecasting skill or control for width.")
    label = st.selectbox("Trace a disagreement", list(cases), index=None, key=_scope("disagreements", tuple(cases.items())))
    if label in cases:
        _detail(st, cases[label], _scope("sales-disagreement", cases[label]))
