"""Read-only test of a dated thesis direction against two original quarterly statements."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256

from src.company_sec_online_preview import REVENUE_LABELS, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_expectations import _direct_quarter, comparable_year_ago
from src.holdings_explanation_search import _prediction, _RISING, active_condition
from src.holdings_fundamentals import _amount, latest_snapshot
from src.holdings_intelligence import _recorded
from src.holdings_release_claims import (
    QUARTER_OVER_QUARTER, YEAR_OVER_YEAR, _reported_amount, _reported_rate, amount_check, margin_change,
    paired_amount_rate, rate_check,
)
from src.holdings_review import exact_usd
from src.reported_earnings import _adjacent_quarters

_SALES = frozenset({"Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerExcludingAssessedTax",
                    "RevenueFromContractWithCustomerIncludingAssessedTax"})


@dataclass(frozen=True)
class FiledTest:
    subject: str
    expected_up: bool
    before: Decimal
    after: Decimal
    sources: tuple
    receipt: str
    window: str = YEAR_OVER_YEAR
    revenue_basis: str = "Revenues"
    starts: tuple[str, ...] = ()
    prior_accepted_at: str = ""

    @property
    def intervals(self):
        return " → ".join(f"{start} to {end}" for start, (end, _) in zip(self.starts, self.sources, strict=True))

    @property
    def period(self):
        return "YoY" if self.window == YEAR_OVER_YEAR else "QoQ"

    @property
    def direction(self):
        if self.before == self.after:
            return "No change"
        return "Same direction" if (self.after > self.before) == self.expected_up else "Opposite direction"

    @property
    def result(self):
        movement = _movement(self.subject, self.direction, self.before, self.after, self.period)
        if self.subject != "net income" and self.revenue_basis in REVENUE_LABELS:
            return f"{movement} · {REVENUE_LABELS[self.revenue_basis]}"
        return movement

    def aligned(self, summary):
        if self.subject != "net income" and (self.revenue_basis != "Revenues" or summary["basis"] != "Revenue"):
            return False
        if str(summary["end"]) != self.sources[1][0]:
            return False
        if self.window == YEAR_OVER_YEAR:
            return str(summary["prior_end"]) == self.sources[0][0]
        history = summary["history"]
        return len(history) == 1 or (len(history) > 1 and str(history[-2]["end"]) == self.sources[0][0])

    def passage_checks(self, summary, ranked, directions):
        """Compare only direct, unqualified statements. A denial need not imply the reverse."""
        if not self.aligned(summary):
            return {}
        checks = {}
        for note, _ in ranked:
            if issue := self._figures(note[1]):
                checks[note] = issue
                continue
            wording = " ".join(note[1].casefold().split())
            if note not in directions or " did not " in wording or "%" in wording:
                continue
            rises = (directions[note] == "Same") == self.expected_up
            if self.before == self.after or rises != (self.after > self.before):
                checks[note] = "Direction differs from the 10-Q comparison"
        return checks

    def _figures(self, text):
        if self.subject != "net income" and self.revenue_basis != "Revenues":
            return ""
        if self.subject == "operating margin":
            points = margin_change(text, self.window)
            if points is None:
                return ""
            with localcontext() as ctx:
                ctx.prec = 40
                actual = self.after - self.before
                check = rate_check(actual, points)
                if check == "Matches rounding":
                    return ""
                label = "Different change" if check == "Different rate" else check
                digits = max(2, 1 - points.as_tuple().exponent)
                shown = f"{actual:+,.{digits}f}".replace("-", "−")
                return f"{label} · Calculated {shown} pp {self.period}"
        basis = {"revenue": "Revenues", "net income": "NetIncomeLoss"}.get(self.subject)
        if not basis:
            return ""
        amount, rate = paired_amount_rate(basis, text, window=self.window) or (
            _reported_amount(basis, text), _reported_rate(basis, text, window=self.window))
        issues = []
        with localcontext() as ctx:
            ctx.prec = 60
            if amount:
                check = amount_check(self.after, *amount)
                if check not in ("Exact", "Matches rounding"):
                    issues.append(f"{check} · Filed USD {exact_usd(self.after).replace('$', '')}")
            if rate and self.before > 0 and self.after >= 0:
                actual = 100 * (self.after - self.before) / self.before
                check = rate_check(actual, rate)
                if check != "Matches rounding":
                    digits = max(2, 1 - rate.as_tuple().exponent)
                    issues.append(f"{check} · Calculated {actual:+,.{digits}f}% {self.period}")
        return " · ".join(issues)


@dataclass(frozen=True)
class ThesisTarget:
    """One Daily action per held issuer. Keep private wording and amounts out of navigation state."""
    revision: str
    note: str
    filing: str

    @property
    def label(self):
        if self.note and self.filing:
            return "10-Q and later note for my thesis test"
        if self.filing:
            return "10-Q comparison for my thesis test"
        return "Later note matches my thesis test"


def _value(report, subject, basis):
    if subject == "net income":
        return report.figures.get("NetIncomeLoss")
    revenue = report.figures.get(basis)
    if subject in ("revenue", "net sales"):
        return revenue
    income = report.period.facts.get("operating_income")
    if revenue and revenue > 0 and income and income.definition == ("us-gaap", "OperatingIncomeLoss"):
        return Decimal(str(income.value)) * 100 / revenue
    return None


def _movement(subject, direction, before, after, period):
    with localcontext() as ctx:
        ctx.prec = 60
        delta = after - before
        sign = "−" if delta < 0 else "+" if delta > 0 else ""
        if subject == "operating margin":
            amounts = f"{before:.2f}% → {after:.2f}% ({sign}{_amount(abs(delta))} pp)"
        else:
            amounts = f"USD {_amount(before)} → {_amount(after)} ({sign}{_amount(abs(delta))})"
        verb_past = "rose" if delta > 0 else "fell" if delta < 0 else "was unchanged"
        return f"{subject.capitalize()} {verb_past} {period} · {amounts} · {direction}"


def filed_test(issuer, follow, snapshot, checked, now):
    """Use only a current Monitor check. Never substitute a later review for the original test date."""
    if not checked or not snapshot:
        return None
    condition = active_condition(issuer, follow, now)
    if not condition:
        return None
    review = follow.journal.latest_thesis_review
    scope = follow.journal.current_thesis, condition, review
    return _dated_test(issuer, condition.summary, _recorded(condition), snapshot, checked, now, scope, review)


def linked_filed_test(issuer, hypothesis, snapshot, checked, now, *, interval=None):
    """Use the test from this exact saved business link, independently of the single-company journal."""
    link = next((item for item in hypothesis.links if item.identity == (issuer.ticker, issuer.sec_cik)), None)
    if not link or not checked or not snapshot:
        return None
    recorded = _utc_timestamp(hypothesis.saved_at)
    return _dated_test(issuer, link.test, recorded, snapshot, checked, now, (hypothesis, link), interval=interval)


def filing_prediction(wording):
    """Only standalone directions supported by the original quarterly statements."""
    prediction = _prediction(wording, thesis_test=True)
    if (not prediction or prediction[2] not in (YEAR_OVER_YEAR, QUARTER_OVER_QUARTER)
            or prediction[0] not in ("revenue", "net sales", "operating margin", "net income")):
        return None
    return prediction


def _dated_test(issuer, wording, recorded, snapshot, checked, now, scope, review=None, *, interval=None):
    prediction = filing_prediction(wording)
    if not prediction:
        return None
    current, _ = _direct_quarter(issuer, snapshot, checked, now, interval[1] if interval else None)
    if not current:
        return None
    end = current.period.end
    if (recorded.date().isoformat() >= end or recorded >= current.accepted_at
            or (review and _recorded(review) >= current.accepted_at)):
        return None
    anchor = original_period_filing(checked, end)
    if interval:
        if (interval != (current.period.start, end) or not anchor or anchor["form"] != "10-Q"
                or anchor["accession"] != current.period.accession
                or _utc_timestamp(anchor["accepted_at"]) != current.accepted_at):
            return None
        scope = (*scope, interval)
    elif (anchor != checked["latest"]["quarterly"]
          or any(r["period_end"] >= end for r in checked["periods"]["annual"] + checked.get("metadata_gaps", []))):
        return None
    subject, verb, window = prediction
    if window == YEAR_OVER_YEAR:
        prior = comparable_year_ago(issuer, current.period, snapshot, checked, now)
    else:
        prior_end = date.fromisoformat(current.period.start) - timedelta(days=1)
        prior, _ = _direct_quarter(issuer, snapshot, checked, now, prior_end.isoformat())
        if not prior or not _adjacent_quarters(prior.period, current.period):
            return None
    if not prior or prior.accepted_at >= recorded:
        return None
    original = original_period_filing(checked, prior.period.end)
    if not original or original["accession"] != prior.period.accession:
        return None
    measured = measure_pair(subject, prior, current)
    if not measured:
        return None
    basis, before, after = measured
    scope = (issuer.ticker, issuer.sec_cik, *scope,
             checked["packet_digest"], latest_snapshot(snapshot)["snapshot_sha256"])
    receipt = sha256(repr(scope).encode()).hexdigest()
    sources = tuple((r.period.end, r.period.source_url) for r in (prior, current))
    return FiledTest(subject, verb in _RISING, before, after, sources, receipt, window, basis,
                     (prior.period.start, current.period.start), prior.accepted_at.isoformat())


def measure_pair(subject, prior, current):
    """The journal and retrospective questions must use the same reported definition."""
    basis = ""
    if subject != "net income":
        concepts = _SALES.intersection(current.figures, prior.figures)
        if len(concepts) != 1 or (subject == "net sales" and "SalesRevenueNet" not in concepts):
            return None
        basis = next(iter(concepts))
    with localcontext() as ctx:
        ctx.prec = 60
        before, after = (_value(report, subject, basis) for report in (prior, current))
    if before is None or after is None:
        return None
    return basis, before, after


def render_filed_test(st, issuer, comparison):
    st.text(comparison.result, width="stretch")
    period = "the same quarter a year earlier" if comparison.window == YEAR_OVER_YEAR else "the preceding quarter"
    st.caption(f"Compared with your test using {period}. Check the scope and decide "
               "whether to revisit your thesis. No review is recorded.")
    with st.container(horizontal=True):
        for end, url in comparison.sources:
            st.link_button(f"Thesis 10-Q · {end}", url, key=f"hp-test-filing-{issuer.sec_cik}-{end}")
