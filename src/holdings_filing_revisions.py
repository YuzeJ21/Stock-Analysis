"""Compare the immediate saved enterprise values around a verified quarterly result."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dcf_progress import VerifiedDCF, verified_dcf, year_one
from src.holdings_expectations import _direct_quarter
from src.holdings_filing_impact import Basis, sales_case
from src.holdings_forecast_offsets import _money
from src.holdings_valuation_history import _show_assumptions

TITLE = "How did my saved valuation change around the filing?"
OPEN = "Compare the last DCF before each filing with the first saved afterward"
HELD = "Saved model comparisons withheld"


class Unverified(ValueError):
    """A specific reason that can be shown safely without exposing stored inputs."""


def adjacent(saves, accepted, through, following):
    """Select first, validate second. Never skip a bad adjacent save to find a better one."""
    by_time = {}
    for save in saves:
        if save["context"].get("scenario") is None:
            continue
        stamp = _utc_timestamp(save["saved_at"])
        if not stamp or stamp == accepted:
            raise Unverified("Cannot order the saved DCFs relative to filing acceptance.")
        if stamp <= through and (following is None or stamp < following):
            by_time.setdefault(stamp, []).append(save)
    prior = max((t for t in by_time if t < accepted), default=None)
    later = min((t for t in by_time if t > accepted), default=None)
    if not prior:
        raise Unverified("No retained DCF before the filing.")
    if not later:
        raise Unverified("No subsequent DCF in the checked window before the next result.")
    if len(by_time[prior]) != 1 or len(by_time[later]) != 1:
        raise Unverified("Multiple DCFs share an adjacent save time.")
    return by_time[prior][0], by_time[later][0]


def require_receipts(issuer, first, last, inventory, now, earlier, score):
    tag = score.entry.basis
    if (not score.report.matches(score.entry) or score.report.figures[tag] != score.actual
            or not carries(issuer, last, inventory, now, score.report, tag)):
        raise Unverified("The first subsequent DCF does not verify this 10-Q and its sales.")
    if any(not carries(issuer, save, inventory, now, q, tag) for q in earlier for save in (first, last)):
        raise Unverified("The adjacent saves do not verify every quarter already reported before this filing.")


def carries(issuer, save, inventory, now, report, tag):
    receipt, _ = _direct_quarter(issuer, save, inventory, now, end=report.period.end)
    return (receipt and receipt.identity == report.identity and receipt.period.start == report.period.start
            and receipt.period.end == report.period.end and receipt.accepted_at == report.accepted_at
            and report.accepted_at <= _utc_timestamp(save["observed_at"]) <= _utc_timestamp(save["saved_at"])
            and receipt.period.accession == report.period.accession
            and receipt.period.source_url == report.period.source_url and tag not in receipt.conflicts
            and receipt.period.facts["revenue"].definition == report.period.facts["revenue"].definition
            and tag not in report.conflicts and receipt.figures.get(tag) == report.figures[tag])


@dataclass(frozen=True)
class Revision:
    locked: Basis
    prior: Basis
    before: VerifiedDCF
    after: VerifiedDCF
    snapshot: dict

    @property
    def closing(self):
        return Fraction(str(self.after.model["enterprise_value"]))

    @property
    def remaining_change(self):
        return Fraction(year_one(self.after)[1]) - self.prior.target - self.prior.surprise

    def residual(self, share):
        return self.closing - self.prior.enterprise - self.prior.change(share)


def compare(key, item, saves, context, state, revision):
    locked = item.operating
    if not locked:
        raise Unverified("Check the model saved before the lock.")
    through = min(context["now"], _utc_timestamp(context["inventories"][key]["observed_at"]))
    raw, updated = adjacent(saves, item.stamp, through, locked.next_acceptance)

    def replay(save):
        stamp = _utc_timestamp(save["saved_at"])
        case, _ = verified_dcf(key, saves, context, state, revision, saved_through=stamp)
        if (not case or _utc_timestamp(case.saved) != stamp or case.snapshot_id != save["snapshot_id"]
                or case.snapshot_sha256 != save["snapshot_sha256"] or case.filing != locked.filing
                or case.annual.start != locked.annual_start or year_one(case)[0] != locked.annual_sales
                or case.annual.facts["revenue"].definition != item.result.report.period.facts["revenue"].definition):
            raise Unverified("Cannot reproduce an adjacent save against the same annual revenue.")
        return case

    before, after = replay(raw), replay(updated)
    require_receipts(context["issuers"][key], raw, updated, after.inventory, context["now"],
                     locked.earlier_reports, item.result)
    prior = sales_case(item.result, before, locked.earlier_sales, locked.earlier_reports, locked.next_acceptance)
    if (not prior or _utc_timestamp(before.saved) < _utc_timestamp(locked.saved)
            or Fraction(year_one(after)[1]) < locked.earlier_sales + Fraction(item.result.actual)):
        raise Unverified("Check cash flows, the model at lock and already reported sales.")
    return Revision(locked, prior, before, after, updated)


def render(st, profile, root, context, filed, history, token, sets, values):
    if not st.checkbox(OPEN, key=token+"-revisions"):
        return
    verified, holds = {}, []
    for key, item in filed.items():
        try:
            verified[key] = compare(key, item, history[key], context, st.session_state, profile.revision)
        except Unverified as exc:
            holds.append((key[0], str(exc)))
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, RecursionError):
            holds.append((key[0], "Check saved inputs and the original filing."))
    if holds:
        st.html(view._wrap(view._table(HELD, ("Stock", "Reason"), holds)))
    if not verified:
        return
    st.caption("Each comparison stops at the next 10-Q or latest filing check. The first subsequent model "
               "must contain the reported sales. Timing alone cannot identify why a model changed.")
    scope = _scope(token, [(k, v.before.snapshot_sha256, v.after.snapshot_sha256) for k, v in verified.items()])
    persistence = st.radio("Sales effect to isolate in the saved revision", ("Year one only", "Lasting"),
                           key=scope+"-duration", horizontal=True)
    share = int(persistence == "Lasting")
    rows = []
    for key, case in verified.items():
        start, prior = case.locked.enterprise, case.prior.enterprise
        rows.append((key[0], _money(start), _money(prior-start, True), _money(prior),
                     _money(case.prior.change(share), True), _money(case.residual(share), True),
                     _money(case.closing), _money(case.closing-start, True), _money(case.remaining_change, True)))
    fields = ("Stock", "EV at lock", "Before filing · Δ", "Last pre-filing EV", "Sales case · Δ",
              "Beyond case · Δ", "First later EV", "Total EV change", "Remaining sales · Δ")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Start at lock and add the three EV changes before rounding. The sales case replaces one quarter "
               "in the final pre-filing model. Beyond case is the difference between that scenario and your next save. "
               "Remaining sales compares the new annual target with that sales-only update.")
    if len(verified) >= 2:
        from src.holdings_revision_exposure import render as exposure
        exposure(st, verified, filed, sets, values, scope)
    if any(case.locked.next_acceptance for case in verified.values()):
        from src.holdings_revision_evidence import render as subsequent
        subsequent(st, verified, filed, sets, values, scope)
    key = st.selectbox("Trace the model revision", tuple(verified), format_func=lambda k: k[0], key=scope+"-trace")
    case, item = verified[key], filed[key]
    prior = case.prior
    start, finish = case.before, case.after
    st.text(f"{key[0]} · DCF at lock {case.locked.saved} · Last before {start.saved}\n"
            f"10-Q accepted {item.stamp.isoformat()} · First after {finish.saved}\n"
            f"Annual target · Before {_money(prior.target)} → Sales only {_money(prior.target + prior.surprise)} "
            f"→ Saved {_money(year_one(finish)[1])}", width="stretch")
    detail = _scope(scope, key)
    if start.inputs == finish.inputs:
        st.caption("The two adjacent saves have identical model inputs.")
    else:
        st.caption("The input breakdown below explains the same change from the last pre-filing EV to the first "
                   "later EV. Keep it separate from the sales case.")
        _show_assumptions(st, case.snapshot["context"], (start.inputs, finish.inputs, start.model, finish.model), detail)
    from src.holdings_dcf_surprises import _journal
    _journal(st, root, key, start, finish, detail)
