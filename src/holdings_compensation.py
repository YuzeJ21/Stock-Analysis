"""Owner-defined cost sensitivity on paired annual disclosures. Never modify filed amounts or valuations."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
import re

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_analytics import analyze_holdings, checked_session_prices
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_fundamentals import latest_snapshot
from src.holdings_portfolio_valuation import _numbers
from src.holdings_scenarios import _hold, scenario_dollars, scenario_weight
from src.online_filing_context import validated_filing_inventory
from src.online_research_context_store import _validate_snapshot
from src.sec_inline_filing import _taxonomy


_TAG = "ShareBasedCompensation"
_FIELD = "stock_based_compensation"
_MISSING = "Need both annual company totals from the same inspected 10-K."
_CONFLICT = "Disputed share-based compensation. Check the source amounts."


@dataclass(frozen=True)
class Awards:
    prior: Decimal
    current: Decimal
    ids: tuple[str, str]
    filing: str


def _disputed(source, issuer, now, periods, amounts):
    """A saved component can veto a comparison but never supply either column."""
    scope = dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, profile_key="local")
    for saved in (latest_snapshot(source), *getattr(source, "retained", ())):
        try:
            context = _validate_snapshot(saved, scope=scope)["context"]
            observed = _utc_timestamp(context["observed_at"])
            if not observed <= _utc_timestamp(saved["saved_at"]) <= now:
                continue
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            continue
        components = context.get("earnings_components") or {}
        inventory = validated_filing_inventory(context.get("filing_inventory"), ticker=issuer.ticker,
                                               expected_cik=issuer.sec_cik, as_of=observed, allow_historical=True)
        anchor = inventory["latest"].get("annual") if inventory else None
        if not anchor or anchor["form"] != "10-K" or components.get("annual_anchor") != anchor:
            continue
        for year, amount in zip(periods, amounts, strict=True):
            if anchor["period_end"] != year.end:
                continue
            field = components.get("fields", {}).get(_FIELD)
            if field is None:
                reason = components.get("withheld_fields", {}).get(_FIELD)
                if reason and reason not in {"matching_current_annual_fact_unavailable", "annual_source_unavailable"}:
                    return True
                continue
            expected = dict(field=_FIELD, taxonomy="us-gaap", concept=_TAG, unit="USD", period_start=year.start,
                            period_end=year.end, form="10-K", accession=anchor["accession"], filed=anchor["filed"])
            if any(field.get(k) != v for k, v in expected.items()) or _numbers(field["value"])[0] != amount:
                return True
    return False


def checked_awards(drivers, periods, source, issuer, now):
    if not drivers:
        return None, _MISSING
    try:
        if _TAG in drivers.conflicted_totals | drivers.conflicted_prior_totals:
            return None, _CONFLICT
        matches = [(prior, current) for current, prior in drivers.rows
                   if not current.dimensions and current.concept[1] == _TAG
                   and _taxonomy(current.concept[0]) == "us-gaap"]
        if len(matches) != 1 or not matches[0][0]:
            return None, _MISSING
        a, b = matches[0]
        if (a.concept != b.concept or a.fact_id == b.fact_id or any(
                f.dimensions or f.unit != "USD" or (f.start, f.end) != (year.start, year.end)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}", f.fact_id)
                for f, year in zip((a, b), periods, strict=True))):
            return None, _MISSING
        amounts = _numbers(a.value, b.value)
        if min(amounts) < 0:
            return None, "Expense reversal requires a separate review."
        if _disputed(source, issuer, now, periods, amounts):
            return None, _CONFLICT
        return Awards(*amounts, (a.fact_id, b.fact_id), drivers.source), ""
    except (TypeError, AttributeError, IndexError, KeyError, ValueError, OverflowError, RecursionError):
        return None, _CONFLICT


@dataclass(frozen=True)
class Stress:
    before: Fraction
    after: Fraction
    earlier: Fraction
    later: Fraction
    at_par: Fraction | None

    @property
    def reversal(self):
        return self.after > self.before and self.later <= self.earlier

    @property
    def result(self):
        if self.reversal:
            return "Gain erased"
        if self.after <= self.before and self.later > self.earlier:
            return "Improves under assumption"
        return "Improves" if self.later > self.earlier else "Flat" if self.later == self.earlier else "Declines"


def sensitivity(case, percent, per_share=False):
    if not case.awards or per_share and not (case.prior.shares and case.current.shares):
        return None
    share = Fraction(percent) / 100
    if not 0 <= share <= 1:
        raise ValueError("Use a compensation cost between 0% and 100%.")
    a, b = case.prior, case.current
    x, y = (Fraction(a.shares), Fraction(b.shares)) if per_share else (1, 1)
    before, after = Fraction(a.cash) / x, Fraction(b.cash) / y
    old, new = Fraction(case.awards.prior) / x, Fraction(case.awards.current) / y
    threshold = (after-before) / (new-old) if old != new else None
    return Stress(before, after, before-old*share, after-new*share,
                  threshold if threshold is not None and 0 <= threshold <= 1 else None)


def _decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def _threshold(row):
    if row.at_par is None:
        return "All" if row.before == row.after else "None"
    return scenario_weight(_decimal(row.at_par)*100)


def _exposure(st, held, cases, outcomes, profile, checks, now):
    if not profile.confirmed or profile.unmatched:
        st.caption("Confirm holdings to see weights across stocks.")
        return
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    issue = _hold(result)
    if not issue:
        for p in profile.positions:
            _, issue = checked_session_prices(p, checks.get(p.identity), profile.as_of, now)
            if issue:
                break
    if issue:
        st.caption("Stock weights unavailable. " + issue)
        return
    values = stock_values(result["positions"])
    groups = []
    for name, keys in (
        ("Gain erased", {key for key, row in outcomes.items() if row.reversal}),
        ("Below zero only under assumption", {key for key, row in outcomes.items() if row.after >= 0 > row.later}),
        ("Missing annual cash", held - cases.keys()),
        ("Missing compensation or share data", (held & cases.keys()) - outcomes.keys()),
    ):
        stocks = {key[0] for key in keys}
        groups.append((name, ", ".join(sorted(stocks)) or "—", scenario_weight(stock_exposure(values, stocks)[1])))
    st.html(view._wrap(view._table("Exposure to the compensation assumption",
                                  ("Group", "Stocks", "Weight of all stocks"), groups)))
    st.caption(f"Closes on {result['as_of']}. Groups can overlap. Weights measure exposure only.")
    return values


def render_sensitivity(st, cases, profile, context, history):
    held = {p.identity for p in profile.positions}
    cases = {k: c for k, c in cases.items() if k in held}
    key = _scope("compensation", profile.revision, cases)
    if not st.checkbox("Does cash growth survive a cost for share-based compensation?", key=key):
        return
    st.caption("Use the same hypothetical cost in both years. Subtract your chosen fraction of each year's "
               "share-based compensation from operating cash after PP&E. This is a sensitivity only. "
               "It does not measure cash paid or change any valuation. A diluted denominator and an additional "
               "cost can count the same award twice.")
    evidence = []
    for identity in sorted(held):
        case = cases.get(identity)
        if not case or not case.awards:
            st.caption(f"{identity[0]} · {case.award_issue if case else 'Annual cash comparison unavailable.'}")
            continue
        award = case.awards
        evidence.append((identity[0], case.prior.period.end, view.exact_usd(award.prior),
                         case.current.period.end, view.exact_usd(award.current)))
    if not evidence:
        st.caption("Inspect the latest annual document in Financials → Company operating metrics.")
        return
    st.html(view._wrap(view._table("Reported share-based compensation",
                                  ("Holding", "Prior end", "Prior USD", "Latest end", "Latest USD"), evidence)))
    with st.expander("Check compensation fact IDs in the inspected 10-K"):
        for identity, case in cases.items():
            if award := case.awards:
                st.link_button(f"{identity[0]} · {_TAG} · {' → '.join(award.ids)}", award.filing,
                               key=_scope(key, identity))
    cost = st.number_input("Fraction counted as a cost (%)", min_value=0, max_value=100, value=None, key=key+"-cost")
    if cost is None:
        return
    per_share = st.checkbox("Compare per diluted share", key=key+"-per")
    rows, outcomes = [], {}
    with localcontext() as ctx:
        ctx.prec = 80
        for identity in sorted(held):
            row = sensitivity(cases[identity], cost, per_share) if identity in cases else None
            if not row:
                rows.append((identity[0], "—", "—", "—", "—", "—", "Unknown"))
                continue
            outcomes[identity] = row
            rows.append((identity[0], scenario_dollars(_decimal(row.after-row.before), signed=True),
                         scenario_dollars(_decimal(row.earlier)), scenario_dollars(_decimal(row.later)),
                         scenario_dollars(_decimal(row.later-row.earlier), signed=True), _threshold(row), row.result))
    basis = "per diluted share" if per_share else "company totals"
    st.html(view._wrap(view._table("Cash growth under the compensation assumption",
                                  ("Holding", "Original Δ", "Prior", "Latest", "Scenario Δ", "Flat at", "Result"), rows)))
    st.caption(f"USD · {basis} · {cost}% cost. Flat at shows the cost percentage where both years match, "
               "rounded for display. All means equal at every percentage. None means no match from 0% to 100%. "
               "Results use unrounded values. Missing figures stay unknown.")
    values = _exposure(st, held, cases, outcomes, profile, context["checks"], context["now"])
    if history and st.checkbox("How long would this cost have to last to change my valuation?",
                               key=_scope(key, "duration", cost)):
        from src.holdings_compensation_dcf import render
        render(st, cases, profile, context, history, cost, key, values)
