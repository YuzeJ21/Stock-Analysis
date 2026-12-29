"""Compare the first projected sales year in a saved DCF with a subsequent original 10-K."""
from dataclasses import dataclass, replace
from math import isclose, isfinite

from src import holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_annual_cash import CashBasis, cash_basis
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_drivers import checked_annual_drivers
from src.holdings_fundamentals import conflicting_facts
from src.holdings_post_earnings import _checked_inventory
from src.holdings_sales_progress import SalesProgress, compare_sales_periods
from src.holdings_valuation import valuation_row
from src.holdings_valuation_bridge import saved_before_acceptance
from src.holdings_valuation_history import _replay
from src.valuation import discount_projected_fcfs


@dataclass(frozen=True)
class Path:
    sales: tuple[float, ...]
    value: float


@dataclass(frozen=True)
class Outcome:
    saved: str
    old: dict
    current: dict
    progress: SalesProgress
    saved_target: float | None
    requested: float
    growth: tuple[float, ...]
    margin: float
    wacc: float
    terminal: float
    original: float
    expected: tuple[float, ...]
    carry: Path
    required: float | None
    rejoin: Path | None
    cash: CashBasis | None = None
    windows: tuple = ()

    @property
    def base(self):
        return float(self.progress.prior_usd)

    @property
    def remaining(self):
        return len(self.expected) - 1

    @property
    def target(self):
        return self.expected[-1]

    @property
    def actual(self):
        return self.carry.sales[0]

    @property
    def sales_gap(self):
        return self.actual - self.expected[0]


def _sales(first, remaining):
    path = [first]
    for rate in remaining:
        path.append(path[-1] * (1 + rate))
    return tuple(path)


def _price(sales, margin, wacc, terminal):
    flows = [v * margin for v in sales]
    discounts, _, terminal_pv = discount_projected_fcfs(flows, wacc=wacc, terminal_growth=terminal)
    value = sum(discounts) + terminal_pv
    if not isfinite(value):
        raise ValueError("Invalid cash flows.")
    return Path(sales, value)


def persistence_path(item, fraction):
    """Keep the reported first year, then interpolate sales levels, never discount rates."""
    if not item.remaining or not 0 <= fraction <= 1:
        raise ValueError("Choose a share of the surprise for the remaining years.")
    later = tuple((1 - fraction) * old + fraction * new
                  for old, new in zip(item.expected[1:], item.carry.sales[1:], strict=True))
    return _price((item.actual, *later), item.margin, item.wacc, item.terminal)


def _outcome(saved, old, current, progress, replay, target):
    assumptions, model = replay
    growth = tuple(model["assumptions"]["growth_path"])
    margin, wacc, terminal = (assumptions[k] for k in ("fcf_margin", "wacc", "terminal_growth"))
    base, actual = float(progress.prior_usd), float(progress.current_usd)
    expected = _sales(base, growth)[1:]

    def price(sales):
        return _price(sales, margin, wacc, terminal)

    if not isclose(price(expected).value, model["enterprise_value"], rel_tol=1e-12):
        raise ValueError("The sales path does not reproduce the saved enterprise value.")
    carry = price(_sales(actual, growth[1:]))
    required = rejoin = None
    if len(growth) > 1:
        required = (expected[-1] / actual) ** (1 / (len(growth) - 1)) - 1
        rejoin = price((*_sales(actual, [required] * (len(growth) - 2)), expected[-1]))
    return Outcome(saved, old, current, progress, target, assumptions["revenue_growth"], growth, margin, wacc, terminal,
                   model["enterprise_value"], expected, carry, required, rejoin)


def _latest(options):
    if not options:
        return None
    stamp = max(t for t, _, _ in options)
    matches = {s["snapshot_id"]: (s, row) for t, s, row in options if t == stamp}
    return next(iter(matches.values())) if len(matches) == 1 else None


def review(issuer, saves, inventory, check, status, now, *, state=None, revision=None, revisions=None,
           allow_single=False):
    """Choose by save time, before looking at the sign or size of the miss."""
    try:
        checked = _checked_inventory(issuer, inventory, check, status, now)
        if not checked or now - _utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE:
            return None, "Refresh the filing check in Overview."
        current = checked["latest"]["annual"]
        if (not current or current["form"] != "10-K"
                or original_period_filing(checked, current["period_end"]) != current):
            return None, "Need a single original annual 10-K."
        accepted = _utc_timestamp(current["accepted_at"])
        end = _iso_date(current["period_end"])
        versions = []
        for save in saves:
            row = valuation_row(issuer, save, profile_key="local", today=now.date())
            period = row["annual"]
            if not period or period.form != "10-K" or period.currency != "USD":
                continue
            stamp = _utc_timestamp(save["saved_at"])
            if _utc_timestamp(save["observed_at"]) <= stamp <= now:
                versions.append((stamp, save, row))
        later = _latest([(t, s, r) for t, s, r in versions if r["annual"].accession == current["accession"]
                         and r["annual"].end == current["period_end"] and r["annual"].source_url == current["source_url"]
                         and accepted <= _utc_timestamp(s["observed_at"])])
        if not later:
            return None, "Need an unambiguous saved annual sales statement for the latest 10-K."
        after, latest = later
        candidates = [(t, s, r) for t, s, r in versions if t.date() < end and r["inputs"]
                      and saved_before_acceptance(s, accepted) and _same_year_interval(r["annual"], latest["annual"])]
        earlier = _latest(candidates)
        if not earlier:
            return None, "Need a distinct DCF on the preceding 10-K saved before fiscal year-end."
        before, first = earlier
        # Cross-check the two chosen bases once, including independently retained copies.
        conflicts = conflicting_facts(saves, checked, (first["annual"], latest["annual"]), now,
                                      independent_copies=True)
        if any(field == "revenue" for _, field in conflicts):
            return None, "Saved statements disagree about annual sales."
        original = original_period_filing(checked, first["annual"].end)
        if (not original or original["accession"] != first["annual"].accession
                or original["source_url"] != first["annual"].source_url):
            return None, "The original sales basis is missing or amended."
        replay = _replay(before, first)
        if not replay:
            return None, "The saved enterprise value could not be reproduced."
        subject = dict(current, ticker=issuer.ticker, sec_cik=issuer.sec_cik, filing_ref=current["source_url"])
        inspected = checked_annual_drivers(state if state is not None else {}, issuer, subject, checked, revision, now)
        progress = compare_sales_periods(first["annual"], latest["annual"], before["context"], after["context"],
                                         checked, saves=saves, now=now, inspected=inspected)
        if not progress or min(progress.prior_usd, progress.current_usd) <= 0:
            return None, "Check annual sales, the repeated prior figure and other retained evidence."
        target = first["inputs"].get("assumed_enterprise_value")
        outcome = _outcome(before["saved_at"], original, current, progress, replay, target)
        outcome = replace(outcome, windows=(first["annual"].duration, latest["annual"].duration))
        if revisions is not None:
            from src.holdings_annual_learning import trajectory
            revisions[issuer.ticker] = trajectory(candidates, first["annual"], outcome, checked,
                                                 allow_single=allow_single)
            if revisions[issuer.ticker] and not allow_single:
                outcome = replace(outcome, cash=cash_basis(latest["annual"], inspected, saves, checked, now))
        return outcome, ""
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError, IndexError, RecursionError):
        return None, "Could not verify the original assumptions and comparable annual sales."


def _rate(value):
    return view.pct(100 * value) if value is not None else "—"


def _detail(st, ticker, item):
    st.caption(f"{ticker} · Saved {item.saved} · Base sales {view.money(item.base)} · "
               f"Entered growth {_rate(item.requested)} · Applied in year one {_rate(item.growth[0])}.")
    rows = []
    for i, expected in enumerate(item.expected):
        rows.append((str(i+1), _rate(item.growth[i]), view.money(expected), view.money(item.carry.sales[i]),
                     view.money(item.rejoin.sales[i]) if item.rejoin else "—"))
    columns = ("Year", "Applied growth", "Saved sales path", "Keep later rates", "Rejoin exit target")
    st.html(view._wrap(view._table("Year-by-year sales", columns, rows)))
    if item.remaining:
        prior = (item.target / item.expected[0]) ** (1 / item.remaining) - 1
        st.caption(f"To reach {view.money(item.target)} in the remaining {item.remaining} years, the annual "
                   f"compound rate changes from {_rate(prior)} to {_rate(item.required)}. "
                   "The last column applies that new rate evenly.")
    else:
        st.caption("The saved horizon ended with this filing. There is no remaining growth requirement.")
    rows = [("Saved path", view.money(item.original), "—")]
    for label, path in (("Keep later rates", item.carry), ("Rejoin exit target", item.rejoin)):
        if path:
            rows.append((label, view.money(path.value), view.money(path.value - item.original, signed=True)))
    st.html(view._wrap(view._table("Enterprise value at the original date", ("Sales path", "EV", "Change"), rows)))
    st.caption(f"Only year-one sales are replaced with a reported result. All cash flows are hypothetical at "
               f"the original FCFF margin {_rate(item.margin)}, WACC {_rate(item.wacc)} and terminal growth "
               f"{_rate(item.terminal)}. Discounting starts at the original valuation date. "
               "This isolates the sales change and excludes changes in the market price or discount rate.")
    with st.container(horizontal=True):
        for label, filing in (("Original", item.old), ("Outcome", item.current)):
            st.link_button(f"{label} 10-K · {filing['period_end']}", filing["source_url"])


def render(st, issuers, history, inventories, checks, coverage, now, revision, *, project_root=None,
           profile=None, incomplete=None, summaries=None):
    if not any(len(v) >= 2 for v in history.values()) or not st.checkbox(
            "Did reported sales meet my saved DCF assumptions?", key="hp-dcf-outcomes"):
        return
    st.caption("For each holding, compare the latest original 10-K with the last verified DCF saved before "
               "that fiscal year ended. The later statement needs no new valuation. All figures are USD.")
    outcomes, rows = {}, []
    revisions = {} if st.checkbox("Did changes to my DCF improve the sales estimate?", key="hp-dcf-revisions") else None
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        item, reason = review(issuer, history.get(key, ()), inventories.get(key), checks.get(key, {}),
                              coverage.get(key), now, state=st.session_state, revision=revision, revisions=revisions)
        if not item:
            st.caption(f"{issuer.ticker} · {reason}")
            continue
        outcomes[issuer.ticker] = item
        rows.append((issuer.ticker, item.current["period_end"], _rate(item.growth[0]), _rate(item.actual/item.base - 1),
                     view.money(item.expected[0]), view.money(item.actual), view.money(item.sales_gap, signed=True),
                     _rate(item.required)))
    if not rows:
        return
    columns = ("Holding", "Fiscal end", "Applied", "Reported growth", "Expected sales", "Reported sales",
               "Sales gap", "Remaining CAGR")
    st.html(view._wrap(view._table("Sales vs saved DCF", columns, rows)))
    if profile and profile.confirmed and not profile.unmatched and st.checkbox(
            "What if my last annual sales errors repeat across holdings?", key="hp-dcf-repeat"):
        from src.holdings_repeat_scenario import render as replay_errors
        context = dict(issuers={(i.ticker, i.sec_cik): i for i in issuers}, checks=checks, inventories=inventories,
                       coverage=coverage, incomplete=incomplete or set(), now=now)
        replay_errors(st, profile, history, outcomes, context, root=project_root, summaries=summaries)
    if revisions is not None:
        from src.holdings_annual_learning import summary
        summary(st, revisions, outcomes)
    ticker = st.selectbox("Inspect a saved sales path", list(outcomes), key="hp-dcf-path")
    if ticker in outcomes:
        item = outcomes[ticker]
        if revisions and revisions.get(ticker):
            from src.holdings_annual_learning import detail
            issuer = next(i for i in issuers if i.ticker == ticker)
            key = issuer.ticker, issuer.sec_cik
            detail(st, issuer, item, revisions[ticker], project_root, now, revision, history[key], inventories[key])
        _detail(st, ticker, item)
        if item.remaining and st.checkbox("Does my valuation depend on this surprise lasting?", key="hp-dcf-lasting"):
            from src.holdings_dcf_challenge import render_challenge
            issuer = next(i for i in issuers if i.ticker == ticker)
            render_challenge(st, issuer, item, project_root, now, revision)
