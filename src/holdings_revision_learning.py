"""Test immediate sales revisions after removing the quarter that became known."""
from dataclasses import dataclass
from datetime import datetime, time, timezone
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_filing_revisions import Unverified, adjacent, carries
from src.holdings_forecast_offsets import _money

OPEN = "Did my first revision improve the rest of the year?"
TITLE = "Error saved after allowing for the reported quarter"
DETAIL = "Sales still to come after the 10-Q"
HELD = "Revisions without a comparable outcome"
ASK = "Challenge my explanation for this revision"


@dataclass(frozen=True)
class Learning:
    before: str
    after: str
    prior_target: Fraction
    new_target: Fraction
    known: Fraction
    quarter: Fraction
    mix: Fraction
    lock: Fraction
    annual: Fraction

    @property
    def actual(self):
        return self.annual - self.known - self.quarter

    @property
    def updated(self):
        return self.new_target - self.known - self.quarter

    @property
    def annual_gain(self):
        return abs(self.prior_target-self.annual) - abs(self.new_target-self.annual)

    def unchanged(self, estimate):
        return self.prior_target - self.known - estimate

    def gain(self, estimate):
        return abs(self.unchanged(estimate)-self.actual) - abs(self.updated-self.actual)

    @property
    def verdict(self):
        gains = self.gain(self.mix), self.gain(self.lock)
        if min(gains) > 0:
            return "Improved against both"
        if max(gains) < 0:
            return "Worse against both"
        if not any(gains):
            return "Tied against both"
        return "Depends on baseline"


def assess(score, path, saves, context):
    series, prior_sales = path
    year, report, tag = score.closing, score.report, score.entry.basis
    key = report.identity
    if (not report.matches(score.entry) or score.actual != report.figures[tag]
            or not _utc_timestamp(score.saved) < _utc_timestamp(score.entry.saved_at) < report.accepted_at
            or score.original != Fraction(year.target) * Fraction(score.previous) / Fraction(prior_sales)):
        raise Unverified("Check the lock and its original seasonal allocation.")
    index = year.reports.index(report)
    stop = datetime.combine(_iso_date(year.filing["period_end"]), time.min, tzinfo=timezone.utc)
    if index + 1 < len(year.reports):
        stop = min(stop, year.reports[index+1].accepted_at)
    first, last = adjacent(saves, report.accepted_at, context["now"], stop)
    targets = {v.saved: Fraction(v.amount) for v in series}
    a, b = first["saved_at"], last["saved_at"]
    if a not in targets or b not in targets or min(targets[a], targets[b]) <= 0:
        raise Unverified("An adjacent save is outside the verified annual model history.")
    earlier = year.reports[:index]
    issuer, inventory = context["issuers"][key], context["inventories"][key]
    for save, required in ((first, earlier), (last, year.reports[:index+1])):
        if any(not carries(issuer, save, inventory, context["now"], q, tag) for q in required):
            raise Unverified("The adjacent saves do not verify every quarter already reported at each save.")
    known = sum((Fraction(q.figures[tag]) for q in earlier), Fraction())
    mix = targets[a] * Fraction(score.previous) / Fraction(prior_sales)
    result = Learning(a, b, targets[a], targets[b], known, Fraction(score.actual), mix,
                      Fraction(score.entry.usd), Fraction(year.actual))
    if min(result.unchanged(mix), result.unchanged(result.lock), result.updated, result.actual) < 0:
        raise Unverified("A target cannot cover the earlier sales and the selected quarter.")
    return result


def _challenge(st, issuer, root, now, token, score, case):
    from src.holdings_annual_learning import recall
    from src.holdings_shared_theses import ask_about_results

    if not st.checkbox(ASK, key=token+"-ask"):
        return
    drafts = recall(st, issuer, case.before, root, now, token)
    end = score.closing.filing["period_end"]
    evidence = {
        "A": (score.report.accepted_at.date(),
              f"Sales for the quarter ended {score.entry.end} were {_money(case.quarter)}, "
              f"versus {_money(score.previous)} a year earlier.", ""),
        "B": (_utc_timestamp(score.closing.filing["accepted_at"]).date(),
              f"Full-year sales for {end} were {_money(case.annual)}. Sales after the quarter ended "
              f"{score.entry.end} totaled {_money(case.actual)} by subtraction.", ""),
    }
    for code, (day, line, _) in evidence.items():
        st.text(f"{code} · {day} · {line}", width="stretch")
    st.caption("Only these two observations and the two explanations below go to the on-device model when you ask. "
               "It can select a question or abstain. All error comparisons stay fixed.")
    ask_about_results(st, _scope(token, drafts), evidence, {"A": "the quarter", "B": "remaining sales"},
                      "My explanation for changing the forecast", "Ask this Mac about the revision",
                      "hp-revision-learning-challenge", drafts=drafts)


def render(st, root, context, scores, paths, history, token):
    if not st.checkbox(OPEN, key=token+"-learn"):
        return
    results, holds = {}, []
    for name, score in scores.items():
        key = score.report.identity
        try:
            results[name] = assess(score, paths[key], history[key], context)
        except Unverified as exc:
            holds.append((name, str(exc)))
        except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError, IndexError):
            holds.append((name, "Check the annual models and quarterly receipts."))
    if holds:
        st.html(view._wrap(view._table(HELD, ("Holding and end", "Reason"), holds)))
    if not results:
        return
    rows = [(name, _money(c.annual_gain, True), _money(c.gain(c.mix), True), _money(c.gain(c.lock), True), c.verdict)
            for name, c in results.items()]
    fields = ("Holding and end", "Full-year gain", "Beyond DCF mix", "Beyond my lock", "Remaining forecast")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Compare the last DCF before acceptance with the first after it, before the next 10-Q or year-end. "
               "Full-year gain includes learning the quarter. The other columns test whether changing the rest "
               "reduced absolute error. Positive dollars mean closer. Overlapping quarters are separate comparisons.")
    scope = _scope(token, results)
    name = st.selectbox("Inspect a remaining-sales forecast", tuple(results), key=scope+"-choose")
    case, score = results[name], scores[name]
    st.text(f"Pre-filing DCF {case.before} · Annual target {_money(case.prior_target)}\n"
            f"10-Q accepted {score.report.accepted_at.isoformat()} · Prior quarters {_money(case.known)} · "
            f"New quarter {_money(case.quarter)}\nFirst later DCF {case.after} · Annual target {_money(case.new_target)}\n"
            f"Closing 10-K {_money(case.annual)} · Actual remaining sales {_money(case.actual)}", width="stretch")
    rows = []
    for label, value, rest in (("Hold DCF mix", case.mix, case.unchanged(case.mix)),
                               ("Hold my lock", case.lock, case.unchanged(case.lock)),
                               ("First later DCF", case.quarter, case.updated)):
        rows.append((label, _money(value), _money(rest), _money(rest-case.actual, True), _money(abs(rest-case.actual))))
    st.html(view._wrap(view._table(DETAIL, ("Case", "Quarter removed", "Remaining", "Estimate minus actual",
                                           "Absolute error"), rows)))
    st.caption("The first two rows subtract earlier reported sales and either the seasonal allocation or your "
               "locked estimate from the pre-filing target. Both are assumptions about what was included. "
               "The later save subtracts reported sales through this quarter. This comparison cannot establish skill.")
    focus = _scope(scope, name)
    with st.container(horizontal=True):
        st.link_button("Prior 10-K · "+score.filing["period_end"], score.filing["source_url"], key=focus+"-base")
        st.link_button("Prior 10-Q · "+score.prior.period.end, score.prior.period.source_url, key=focus+"-prior")
        for q in score.closing.reports:
            if q.accepted_at <= score.report.accepted_at:
                st.link_button("Reported · "+q.period.end, q.period.source_url, key=focus+q.period.end)
        st.link_button("Year end · "+score.closing.filing["period_end"], score.closing.filing["source_url"],
                       key=focus+"-close")
    _challenge(st, context["issuers"][score.report.identity], root, context["now"], focus, score, case)
