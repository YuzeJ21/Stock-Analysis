"""Separate observed closes around a 10-Q from a change to one sales assumption in the frozen DCF."""
from dataclasses import dataclass, replace
from datetime import datetime
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import year_one
from src.holdings_dcf_rates import stress
from src.holdings_estimate_benchmark import _amount
from src.holdings_event_moves import EventMove, _acceptance_session, event_moves
from src.holdings_forecast_offsets import _money
from src.holdings_scenarios import scenario_weight

TITLE = "What changed around each 10-Q?"
EXPOSURE = "Where did prices and modeled sales effects disagree?"


@dataclass(frozen=True)
class Basis:
    saved: str
    snapshot_id: str
    snapshot_sha256: str
    filing: dict
    target: Fraction
    enterprise: Fraction
    first_cash: Fraction
    surprise: Fraction
    years: int
    annual_start: str
    annual_sales: Fraction
    earlier_sales: Fraction
    earlier_reports: tuple
    next_acceptance: datetime | None
    matched: tuple = ()

    @property
    def temporary(self):
        return self.first_cash * self.surprise / self.target

    @property
    def lasting(self):
        return self.enterprise * self.surprise / self.target

    def change(self, share):
        if not 0 <= share <= 1:
            raise ValueError("Use a persistence share between zero and one.")
        return self.temporary + share * (self.lasting - self.temporary)


def basis(score, model, year, pace):
    """Reproduce the rounded first-year target and the exact, unrounded quarterly share at lock."""
    try:
        if (model.saved != score.saved
                or score.report not in year.reports or score.report.figures[score.entry.basis] != score.actual):
            return
        index = year.reports.index(score.report)
        earlier = year.reports[:index]
        before = sum((Fraction(q.figures[score.entry.basis]) for q in earlier), Fraction())
        result = sales_case(score, model, before, tuple(earlier),
                            year.reports[index+1].accepted_at if index+1 < len(year.reports) else None)
        if result and result.surprise == Fraction(score.actual) - score.original:
            return replace(result, matched=tuple(zip(year.reports, pace.pairs, strict=True)))
    except (KeyError, ValueError, ArithmeticError, TypeError, AttributeError, IndexError):
        return


def sales_case(score, model, before, previous, following):
    """Replace one seasonal allocation while leaving earlier filed quarters intact."""
    try:
        stress(model, 0, 0)
        base, target, rates = year_one(model)
        target = Fraction(target)
        if (min(base, target, score.previous) <= 0 or model.filing != score.filing
                or score.report.period.facts["revenue"].definition != model.annual.facts["revenue"].definition):
            return
        allocation = target * Fraction(score.previous) / Fraction(base)
        surprise = Fraction(score.actual) - allocation
        if before + allocation > target or target + surprise <= 0:
            return
        ev = Fraction(str(model.model["enterprise_value"]))
        first = Fraction(str(model.model["discounted_fcfs"][0]))
        if not 0 < first < ev:
            return
        return Basis(model.saved, model.snapshot_id, model.snapshot_sha256, model.filing, target, ev, first,
                     surprise, len(rates), model.annual.start, Fraction(base), before, previous, following)
    except (KeyError, ValueError, ArithmeticError, TypeError, AttributeError, IndexError):
        return


def market(position, score, profile, context):
    if position.identity != score.report.identity:
        return EventMove("Check the issuer on the report.")
    day, session = _acceptance_session(score.report.accepted_at)
    check = context["checks"].get(position.identity)
    move, _ = event_moves(position, day, session, check, {}, positions_as_of=profile.as_of, now=context["now"])
    if not move.reason and check.get("last_split") and move.start < check["last_split"] <= move.end:
        return EventMove("A reported split falls between the two closes.")
    return move


def _percent(ratio):
    if 0 < abs(ratio) < Fraction(1, 20000):
        return ("+" if ratio > 0 else "−") + "<0.01%"
    return view.pct(_amount(100 * ratio))


def direction(item, move):
    if not item.operating or not move or move.reason:
        return "Unmeasured"
    product = item.operating.surprise * (Fraction(str(move.closing))-Fraction(str(move.opening)))
    return "Opposite" if product < 0 else "Same" if product > 0 else "Includes flat"


def _exposure(st, sets, results, moves, values):
    def describe(names):
        if not names:
            return "—"
        return ", ".join(sorted(names)) + (" · " + scenario_weight(stock_exposure(values, names)[1]) if values else "")

    labels = ("Opposite", "Same", "Includes flat", "Unmeasured")
    rows = []
    for name, members in sets.items():
        groups = {label: [] for label in labels}
        for key, stamp in members.items():
            item = results.get(key)
            eligible = item and item.result and (not stamp or stamp < _utc_timestamp(item.entry.saved_at))
            label = direction(item, moves.get(key)) if eligible else "Unmeasured"
            groups[label].append(key[0])
        rows.append((name, *(describe(groups[label]) for label in labels)))
    st.html(view._wrap(view._table(EXPOSURE, ("Scope", *labels), rows)))
    st.caption("Directions compare the stock move with the modeled enterprise value change. Weights, when available, "
               "use all current stocks. Each company has its own dates. These moves cannot be added into a "
               "portfolio return. Pending reports, ineligible links and missing evidence stay unmeasured.")


def render(st, profile, root, context, results, sets, values, token, history, *, focus=None, groups=()):
    positions = {p.identity: p for p in profile.positions}
    filed = {k: item for k, item in results.items() if item.result and k in positions}
    if not filed:
        return
    moves = {key: market(positions[key], item.result, profile, context) for key, item in filed.items()}
    rows = []
    for key, item in filed.items():
        score, model, move = item.result, item.operating, moves[key]
        sales = Fraction(score.actual) - score.original
        rows.append((key[0], _money(Fraction(score.actual)-Fraction(score.entry.usd), True),
                     _money(sales, True), _percent(model.temporary / model.enterprise) if model else "—",
                     _percent(model.lasting / model.enterprise) if model else "—",
                     _percent(Fraction(str(move.closing))/Fraction(str(move.opening))-1) if not move.reason else "—",
                     direction(item, move)))
    headers = ("Stock", "Filed minus my estimate", "Filed minus DCF mix", "Year one only · EV",
               "Lasting · EV", "Stock move", "Directions")
    st.html(view._wrap(view._table(TITLE, headers, rows)))
    st.caption("The DCF assigns last year’s quarterly sales share to its annual target. Replace just that amount "
               "with reported sales. The temporary case changes only year-one cash flow. The lasting case carries "
               "the same proportional change through all later cash flows and terminal value. Margins, later growth "
               "rates and discount rates stay fixed. These are scenarios. The filing does not establish what moved the stock.")
    _exposure(st, sets, results, moves, values)
    from src import holdings_profit_test as profit
    cases = profit.overview(st, filed, sets, values)
    if groups:
        from src.holdings_shared_profit import render as shared_profit
        paired = shared_profit(st, groups, filed, cases, token)
        if paired:
            from src.holdings_margin_investigation import render as investigate
            investigate(st, profile, root, context, history, *paired)
    from src.holdings_filing_equity import render as equity
    equity(st, root, context, filed, moves, token)
    from src.holdings_filing_revisions import render as revisions
    revisions(st, profile, root, context, filed, history, token, sets, values)
    start = next((i for i, k in enumerate(filed) if k[0] == focus), 0)
    key = st.selectbox("Inspect a filing and its model", tuple(filed), index=start, format_func=lambda k: k[0],
                       key=token+"-trace")
    item, move = filed[key], moves[key]
    from src.holdings_filing_decision import render as decision
    token = token+"-"+key[0]
    decision(st, root, item, token)
    profit.detail(st, item.result, cases.get(key), token)
    from src.holdings_profit_hurdle import reported
    reported(st, item.result, token)
    from src.holdings_profit_followup import render as follow_profit
    follow_profit(st, item.result, token)
    row, model = item.result, item.operating
    day, session = _acceptance_session(row.report.accepted_at)
    st.text(f"{key[0]} · Estimate locked {row.entry.saved_at} · DCF saved {row.saved}\n"
            f"SEC accepted {row.report.accepted_at.isoformat()} · {day} ET · {session}", width="stretch")
    with st.container(horizontal=True):
        st.link_button("Model base · "+row.filing["period_end"], row.filing["source_url"], key=token+"-base")
        for q in (row.prior, row.report):
            st.link_button("10-Q · "+q.period.end, q.period.source_url, key=token+q.period.end)
    if move.reason:
        st.caption("Price comparison unavailable. " + move.reason)
    else:
        st.text(f"Regular closes around acceptance · {move.start} {_money(str(move.opening))} → "
                f"{move.end} {_money(str(move.closing))}", width="stretch")
    if not model:
        st.caption("Check positive modeled cash flows and sales remaining in the annual target.")
        return
    st.text(f"Year-one sales {_money(model.target)} → {_money(model.target + model.surprise)}\n"
            f"Model enterprise value {_money(model.enterprise)} · First discounted cash flow {_money(model.first_cash)}\n"
            f"Change in enterprise value · Year one only {_money(model.temporary, True)} · "
            f"Lasting {_money(model.lasting, True)}", width="stretch")
    from src.holdings_revision_preview import render as preview
    preview(st, profile, context, key, item, history, token)
