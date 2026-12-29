"""Compare current and original annual EPS requirements, keeping each owner's exit fixed."""
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import analyze_holdings
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_earnings_hurdle import (
    _annual_pace, _at_horizon, _current_subject, _filed_requirements, _intermediate_cases, _operating_requirements,
    _original, _revisit_path, operating_bound,
    _operating_eps_row, _operating_steps, _repeated_sales, _sales_pace_eps, _share_count_cases, _show_operating_eps,
    _sales_count_rows, _sales_target_turn, _show_sales_counts, _show_sales_turns, eps_gap_display, eps_path_gap,
)
from src.holdings_hurdle_store import Hurdle, OperatingHurdle, saved_hurdles
from src.holdings_portfolio_valuation import _multiple
from src.holdings_post_earnings import _checked_inventory
from src.holdings_profile import positions_enabled
from src.holdings_sales_progress import SalesProgress, sales_path
from src.holdings_scenarios import _hold, scenario_dollars, scenario_rate, scenario_weight
from src.sec_operating_drivers import Disclosure


@dataclass(frozen=True)
class GrowthChange:
    plan: Hurdle
    end: date
    remaining: int
    original: tuple
    updated: tuple
    before: dict
    current: dict
    sales: SalesProgress | None = None
    sales_sources: tuple = ()
    previous: "GrowthChange | None" = None
    share_fact: Disclosure | None = None

    @property
    def increases(self):
        return sum(new[2] > old[2] for old, new in zip(self.original, self.updated, strict=True))

    @property
    def comparison(self):
        if self.current["price_date"] == self.before["price_date"]:
            return "No newer close"
        return ("Higher at neither", "Higher at one P/E", "Higher at both P/Es")[self.increases]


def compare_growth(issuer, plan, saves, inventory, check, status, as_of, now, *, sales_review=None):
    """Never roll an expired plan forward or substitute another version on a failed check."""
    if not plan or plan.identity != (issuer.ticker, issuer.sec_cik):
        return None, "No saved assumptions for this holding."
    try:
        checked = _checked_inventory(issuer, inventory, check, status, now)
        if not checked or now - _utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE:
            return None, "Refresh the filing check in Overview."
        subject, issue = _current_subject(issuer, saves, checked, check, status, as_of, now)
        if issue:
            return None, issue
        original = _original(plan, issuer, saves, now)
        if not original:
            return None, "The latest version's original valuation could not be verified."
        _, _, before, end, cases = original
        close = _iso_date(subject["price_date"])
        if max(now.date(), close) >= end:
            return None, "The saved exit date has passed. Review the original version."
        path, issue = _revisit_path(issuer, original, saves, checked, subject, check, now)
        if issue:
            return None, issue
        remaining = plan.years - (len(path) - 1)
        if remaining < 1:
            return None, "No fiscal periods remain before the saved exit."
        _, _, updated = _at_horizon(subject["price"], subject["eps"], close, end, remaining,
                                    plan.rate, plan.low, plan.high)
        progress, sources, share_fact = None, (), None
        if (sales_review is not None and len(path) > 1
                and _utc_timestamp(plan.saved_at).date() < _iso_date(subject["period_end"])):
            from src.holdings_drivers import checked_annual_drivers, checked_diluted_shares

            state, revision = sales_review
            try:
                inspected = checked_annual_drivers(state, issuer, subject, checked, revision, now)
                if inspected and plan.operating:
                    share_fact = checked_diluted_shares(inspected, subject)
                progress = sales_path(path, checked, saves=saves, now=now, inspected=inspected)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
                # An unreadable sales check must not suppress the independent EPS comparison.
                progress = None
            if progress:
                filings = (ctx["peer_read_through"]["subject"] for ctx in path)
                sources = tuple((r["period_end"], r["filing_ref"]) for r in filings)
        return GrowthChange(plan, end, remaining, tuple(cases), tuple(updated), before, subject, progress, sources,
                            share_fact=share_fact), ""
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None, "Check the latest saved assumptions, filing history and closing prices."


def growth_effects(change):
    """Use the same substitution order as the single-company comparison for each multiple."""
    middle = _intermediate_cases(change.plan, change.before, change.end, change.original, change.current,
                                 change.remaining)
    path = (change.original, *middle, change.updated)
    return tuple(tuple(b[i][2] - a[i][2] for a, b in zip(path, path[1:])) for i in range(2))


def _saved_price_cases(change):
    plan = change.plan
    return _at_horizon(change.before["price"], change.current["eps"], _iso_date(change.current["price_date"]),
                       change.end, change.remaining, plan.rate, plan.low, plan.high)[2]


def price_test(change):
    """Compare required growth with the saved plan, changing only the price between today's two cases."""
    return price_test_cases(change.original, _saved_price_cases(change), change.updated)


def price_test_cases(original, fixed, updated):
    labels = {(True, True): "At both prices", (True, False): "Only at saved price",
              (False, True): "Only at latest price", (False, False): "At neither price"}
    results = []
    for old, held, latest in zip(original, fixed, updated, strict=True):
        flat = held[2] - old[2]
        actual = latest[2] - old[2]
        results.append((flat, actual, labels[flat > 0, actual > 0]))
    return results


def render_price_test(st, changes, values, *, key):
    eligible = [change for change in changes if change.current["price_date"] != change.before["price_date"]]
    if not eligible or not st.checkbox("Would required growth still rise at the saved price?", key=key):
        return
    rows, groups = [], {}
    for change in eligible:
        try:
            results = price_test(change)
        except ValueError:
            st.caption(f"{change.plan.ticker} · The saved-price case exceeds the supported range.")
            continue
        prices = " → ".join(scenario_dollars(s["price"]) for s in (change.before, change.current))
        for name, case, (flat, actual, label) in zip(("lower P/E", "higher P/E"), change.updated, results, strict=True):
            if flat > 0 or actual > 0:
                groups.setdefault(label, {}).setdefault(change.plan.ticker, []).append(name)
            rows.append((change.plan.ticker, _multiple(case[0]), prices, scenario_rate(flat, " pp"),
                         scenario_rate(actual, " pp"), label))
    if rows:
        for label, heading in (("Only at latest price", "Higher growth only at the latest price"),
                               ("Only at saved price", "Higher growth only at the saved price"),
                               ("At both prices", "Higher growth at both prices")):
            if label in groups:
                st.caption(f"{heading} · {_affected_cases(groups[label], values)}")
        if groups:
            st.caption("Each holding counts once per group. Different exit multiples can put the same holding "
                       "in two groups, so the weights may overlap.")
        columns = ("Holding", "Exit P/E", "Saved → latest close", "At saved price", "At latest price",
                   "Higher than original plan?")
        st.html(view._wrap(view._table("Annual growth requirements at the saved price", columns, rows)))
        st.caption("Both columns show changes in required annual EPS growth since saving, in percentage points. "
                   "Both use the latest checked close date, annual EPS and remaining fiscal periods. "
                   "Only the stock price differs. The exit date and your assumptions stay fixed.")


def _effects_table(st, changes):
    rows = []
    for change in changes.values():
        try:
            effects = growth_effects(change)
        except ValueError:
            st.caption(f"{change.plan.ticker} · An intermediate calculation is outside the supported range.")
            continue
        for values, saved, latest in zip(effects, change.original, change.updated, strict=True):
            rates = [scenario_rate(v, unit=" pp") for v in (*values, latest[2] - saved[2])]
            rows.append((change.plan.ticker, _multiple(latest[0]), *rates))
    if rows:
        columns = ("Holding", "Exit P/E", "Filed EPS", "Fewer fiscal periods", "Shorter price horizon",
                   "Closing price", "Total")
        st.html(view._wrap(view._table("Changes in required annual EPS growth", columns, rows)))
        st.caption("Read left to right. Each column changes one input and keeps the preceding updates. "
                   "The first time effect counts fiscal periods from the new EPS base. The second changes "
                   "how long the assumed price change compounds. Effects add to the total before rounding.")


def _exit_terms(cases, eps):
    """Both exit multiples refer to the same compounded price. Use unrounded scenario inputs."""
    multiple, target, _ = cases[0]
    with localcontext() as ctx:
        # The hurdle calculation carries 60 digits, including division by the assumed P/E.
        ctx.prec = 40
        price = multiple * target
        if eps <= 0:
            return scenario_dollars(price), "No positive EPS"
        required = price / eps
        return scenario_dollars(price), _multiple(required) if required <= 1_000_000 else "Above 1,000,000×"


def _portfolio_share_counts(st, changes, values, widget_key):
    rows, sources, shortfalls, cleared, requirements = [], [], [], [], []
    for key, change in changes.items():
        fact = change.share_fact
        if not fact:
            continue
        result = _share_count_cases(change.plan, change.updated, fact)
        if not result:
            st.caption(f"{key[0]} · The diluted share count sensitivity exceeds the supported EPS range.")
            continue
        prefix = (key[0], fact.end, change.end)
        rows.extend((*prefix, *case) for case in result.rows)
        requirements.extend((*prefix, *case) for case in result.requirements)
        if result.short:
            shortfalls.append(key)
        if result.clear:
            cleared.append(key)
        sources.append((key, change.current["filing_ref"], fact, result.planned, result.filed))
    if not rows:
        return
    with st.expander("Which EPS targets depend on my diluted share assumptions?"):
        st.caption(f"{len(sources)} of {len(changes)} comparable plans have a usable inspected count. "
                   "Keep planned earnings fixed and hold the latest annual weighted average diluted shares "
                   "flat through exit. Both gaps use the updated target. The annual count may postdate a "
                   "quarter under review. The saved plan stays unchanged.")
        fields = ("Holding", "10-K end", "Exit", "Exit P/E", "Target", "Plan EPS", "Plan gap", "EPS at filed count", "Gap")
        st.html(view._wrap(view._table("Operating plans at inspected diluted share counts", fields, rows)
                           + _filed_requirements(requirements, portfolio=True)))
        for label, keys in (("New shortfall", shortfalls), ("Shortfall cleared", cleared)):
            if keys:
                weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
                st.caption(f"{label} at the filed share count · {', '.join(k[0] for k in keys)}{weight}")
        st.caption("Each holding counts once if it crosses either target. Gaps under half a cent are unclassified.")
        for (ticker, cik), url, fact, planned, filed in sources:
            st.caption(f"{ticker} · Planned shares {planned.normalize():,f} · Filed {filed:,f}")
            st.link_button(f"{ticker} · Diluted shares · 10-K ended {fact.end}", f"{url}#{fact.fact_id}",
                           key=f"{widget_key}-diluted-{cik}")


def render_operating_plan_review(st, changes, selected, values, *, widget_key, pre_filing=False):
    """Keep exit sales, margin and diluted shares fixed as the EPS hurdle changes."""
    eligible = {key: c for key, c in changes.items() if isinstance(c.plan, OperatingHurdle)}
    if not eligible or not st.checkbox("Compare my operating plans with both EPS targets", key=widget_key):
        return {}
    rows, assumptions, terms, shortfalls = [], [], [], {}
    for key, change in eligible.items():
        inputs = change.plan.operating
        try:
            _, _, saved = _operating_requirements(change.original, *inputs)
            _, eps, current = _operating_requirements(change.updated, *inputs)
        except ValueError:
            st.caption(f"{key[0]} · The operating comparison exceeds the supported range.")
            continue
        shortfalls[key] = 0
        assumptions.append((key[0], change.plan.saved_at[:10], change.end, scenario_dollars(inputs[0]),
                            scenario_rate(inputs[1]), f"{inputs[2]:,}", scenario_dollars(eps)))
        old_price, old_pe = _exit_terms(change.original, eps)
        new_price, new_pe = _exit_terms(change.updated, eps)
        terms.append((key[0], change.end, scenario_dollars(eps), old_price, new_price, old_pe, new_pe,
                      f"{_multiple(change.plan.low)} to {_multiple(change.plan.high)}"))
        for prior, updated in zip(saved, current, strict=True):
            multiple, target, gap, _, _, needed = updated
            start, initial = eps_gap_display(prior[2], path=False)
            end, latest = eps_gap_display(gap, path=False)
            shortfalls[key] += end == "Below"
            margin = "<0.005%" if needed < Decimal(".005") else view.pct(needed, signed=False)
            rows.append((key[0], change.end, _multiple(multiple), scenario_dollars(eps), scenario_dollars(target),
                         initial, latest, f"{start} → {end}",
                         margin, scenario_rate(needed - Decimal(str(inputs[1])), " pp")))
    scope = ("Using the last plan saved before SEC acceptance." if pre_filing
             else "Only the latest saved version of each plan qualifies.")
    st.caption(f"Comparable operating plans for {len(shortfalls)} of {len(selected)} selected holdings. {scope}")
    if not rows:
        return {}
    for count, label in ((2, "Below both EPS targets"), (1, "Below one EPS target")):
        keys = [key for key, number in shortfalls.items() if number == count]
        if keys:
            weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
            st.caption(f"{label} · {', '.join(k[0] for k in keys)}{weight}")
    columns = ("Holding", "Exit", "Exit P/E", "Plan EPS", "Required now", "Saved gap", "Current gap",
               "Plan vs target", "Margin needed", "Needed − planned")
    st.html(view._wrap(view._table("Operating plans against saved and current EPS targets", columns, rows)))
    st.caption("Plan EPS uses your saved exit sales, earnings margin and diluted shares. Each gap is plan EPS "
               "minus required EPS. Near means less than half a cent apart. The last two columns show the "
               "margin needed at your sales and share count and its difference from your plan in percentage points. "
               "These are assumptions, separate from filed results.")
    with st.expander("What exit P/E would my operating plan require?"):
        fields = ("Holding", "Exit", "Plan EPS", "Original exit price", "Updated exit price",
                  "P/E needed then", "P/E needed now", "My exit P/Es")
        st.html(view._wrap(view._table("Exit P/E required by my operating plans", fields, terms)))
        st.caption("Both exit prices use your assumed annual price change and the same end date. "
                   "The updated case compounds from the latest checked close to that date. "
                   "Each required P/E divides the projected exit price by your unrounded plan EPS. "
                   "A multiple above both assumptions means neither reaches that price at your planned earnings. "
                   "These scenario prices are separate from market quotes.")
    with st.expander("Check the saved operating assumptions"):
        fields = ("Holding", "Saved UTC", "Exit", "Sales ($M)", "Earnings margin", "Diluted shares (M)", "Plan EPS")
        st.html(view._wrap(view._table("Saved sales, margins and share counts", fields, assumptions)))
    from src.holdings_operating_sensitivity import render_operating_sensitivity
    comparable = {k: eligible[k] for k in shortfalls}
    _portfolio_share_counts(st, comparable, values, widget_key)
    render_operating_sensitivity(st, comparable, values, widget_key)
    return shortfalls


def render_revenue_review(st, change, record):
    """Pair a checked assessment with the operating scenario the owner already opened."""
    plan = change.plan
    sales, margin, shares = plan.operating
    _, _, saved = _operating_requirements(change.original, *plan.operating)
    _, _, current = _operating_requirements(change.updated, *plan.operating)
    rows = []
    for old, new in zip(saved, current, strict=True):
        prior = operating_bound(old[4], "$")
        needed, rate = operating_bound(new[4], "$"), operating_bound(new[5], suffix="%")
        status = " → ".join(eps_gap_display(case[2], path=False)[0] for case in (old, new))
        rows.append((_multiple(new[0]), prior, needed, rate, status))
    st.caption(f"{plan.ticker} · Plan saved {plan.saved_at[:10]} UTC · Close {change.current['price_date']} · "
               f"Exit {change.end} · Sales {scenario_dollars(sales)}M · Earnings margin {scenario_rate(margin)} · "
               f"Diluted shares {shares:,f}M")
    columns = ("Exit P/E", "Sales needed at save ($M)", "Sales needed now ($M)", "Margin needed now", "Plan vs EPS target")
    st.html(view._wrap(view._table("Exit assumptions behind the revenue review", columns, rows)))
    st.caption("Each sales requirement holds the planned margin fixed. The margin requirement holds sales fixed. "
               "Both use the saved share count and round requirements upward. Plan status compares EPS with the "
               "original and updated targets. The quarterly result is never annualized.")
    if margin <= 0:
        st.caption("Sales alone cannot reach a positive EPS target without a positive earnings margin.")
    question = ("Which other driver could support those sales without the assumption you marked unsupported?"
                if record.outcome_state == "not_supported" else
                "What evidence would show that the sales shortfall is temporary under your explanation?")
    st.text("Does your exit plan depend on this quarterly assumption? " + question, width="stretch")


def _growth_table(st, changes, values, *, prefix="hp-growth"):
    rows = []
    for change in changes.values():
        plan = change.plan
        for saved, latest in zip(change.original, change.updated, strict=True):
            multiple, target, growth = latest
            rows.append((plan.ticker, change.end, change.remaining, _multiple(multiple),
                         scenario_rate(saved[2]), scenario_rate(growth),
                         scenario_rate(growth - saved[2], unit=" pp"), scenario_dollars(target)))
    columns = ("Holding", "Exit", "Periods left", "Exit P/E", "Saved growth", "Now", "Change", "EPS required")
    st.html(view._wrap(view._table("Required EPS growth since saving", columns, rows)))
    st.caption("Each row keeps the saved exit date, annual price change and exit multiple. "
               "Growth runs from the filed annual diluted EPS. Changes are in percentage points (pp). "
               "The two cases are assumptions. Dividends are excluded.")
    render_price_test(st, changes.values(), values, key=prefix + "-price-test")
    if st.checkbox("Separate the earnings, time and price effects", key=prefix + "-effects"):
        _effects_table(st, changes)
    for change in changes.values():
        plan, old, current = change.plan, change.before, change.current
        st.caption(f"{plan.ticker} · Saved {plan.saved_at[:10]} UTC · Assumed annual price change {plan.rate:+}% · "
                   f"Close {scenario_dollars(old['price'])} on {old['price_date']} → "
                   f"{scenario_dollars(current['price'])} on {current['price_date']}")
        for item in (old, current) if old["filing_ref"] != current["filing_ref"] else (current,):
            st.link_button(f"{plan.ticker} · Annual EPS {scenario_dollars(item['eps'])} for {item['period_end']}",
                           item["filing_ref"], key=f"{prefix}-source-{plan.sec_cik}-{item['period_end']}")


def _linked_revisions(st, pairs, records, values, prefix):
    if not pairs or not st.checkbox("Compare plans revised after this 10-Q", key=prefix + "-revisions"):
        return
    st.caption("These consecutive plans straddle SEC acceptance. Both use the same current close and annual EPS. "
               "The filing alone cannot explain a revision. Neither version counts toward the pre-filing comparison.")
    render_revision_pairs(st, pairs, records, values)
    with st.expander("Check the evidence for the revised plans"):
        for earlier, latest in pairs:
            key = latest.plan.identity
            test = records[key].link_test
            accepted = records[key].statement[1]
            st.caption(f"{key[0]} · {test.direction} vs test · Accepted {accepted:%Y-%m-%d %H:%M:%S} UTC · "
                       f"Close {scenario_dollars(latest.current['price'])} on {latest.current['price_date']}")
            sources = {("10-Q", test.sources[-1][0]): test.sources[-1][1]}
            for item in (earlier.before, latest.before, latest.current):
                sources["10-K", item["period_end"]] = item["filing_ref"]
            for (form, end), url in sources.items():
                st.link_button(f"{key[0]} · {form} · {end}", url, key=f"{prefix}-revision-{key[1]}-{form}-{end}")


def render_link_valuations(st, records, result, now, scope, lookup):
    """Keep a filed direction distinct from an annual earnings requirement at the portfolio close."""
    from src.holdings_scenarios import _scenario_key
    from src.holdings_sessions import close_time, trading_day
    from src.monitor_brief import research_values

    if not any(r.link_test.direction == "Same direction" for r in records.values()):
        return
    tests = tuple((k, r.link_test, r.statement[1]) for k, r in records.items())
    prefix = "hp-linked-growth-" + _scenario_key(result, True, (scope, tests))
    if not st.checkbox("Compare these tests with my saved valuations", key=prefix):
        return
    try:
        plans, changes, missing = lookup(records)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify saved valuation assumptions. Check the private history.")
        return
    day = _iso_date(result["as_of"])
    closes = {(p["ticker"], p["sec_cik"]): p["close"] for p in result["positions"]}
    displayed, higher, revisions = {}, [], []
    for key, test, accepted in tests:
        ticker = key[0]
        plan, change = plans.get(key), changes.get(key)
        if not plan or not change or change.plan != plan or plan.identity != key:
            st.caption(f"{ticker} · {missing.get(key, 'Check the original valuation save.')}")
        elif (not trading_day(day) or not accepted < close_time(day) <= now
              or change.current["price_date"] != result["as_of"]
              or change.current["price"] != closes.get(key)):
            st.caption(f"{ticker} · A matching portfolio close after SEC acceptance is needed.")
        elif _utc_timestamp(plan.saved_at) >= accepted:
            st.caption(f"{ticker} · The latest valuation was not saved before SEC acceptance of this 10-Q.")
            # compare_saved_growth verifies adjacent saves, strict timing and identical current inputs.
            if change.previous:
                revisions.append((change.previous, change))
        else:
            displayed[key] = change
            st.caption(f"{ticker} · {test.direction} vs test · Required EPS growth · {change.comparison}")
            if test.direction == "Same direction" and change.increases == 2:
                higher.append(ticker)
    values = stock_values(result["positions"])
    _linked_revisions(st, revisions, records, values, prefix)
    if not displayed:
        return
    if higher:
        weight = scenario_weight(stock_exposure(values, higher)[1])
        st.caption(f"The filing matches the direction of your test and required EPS growth rose at both exit multiples · "
                   f"{', '.join(higher)} · {weight} of all stock value")
    st.caption("Your latest plan must predate SEC acceptance. Results may have been public earlier. "
               "The quarterly test alone cannot explain why annual EPS requirements changed.")
    _growth_table(st, displayed, values, prefix=prefix)
    render_operating_plan_review(st, displayed, records, research_values(result), widget_key=prefix + "-operating")


def path_comparison(change, index):
    """Compare only a fiscal year that ended after the owner saved the scenario."""
    elapsed = change.plan.years - change.remaining
    if elapsed <= 0:
        return "No later fiscal year", None
    period = change.current["period_end"]
    if _utc_timestamp(change.plan.saved_at).date() >= _iso_date(period):
        return "Saved too late", None
    multiple, _, growth = change.original[index]
    reference, actual, gap = eps_path_gap(change.before["eps"], change.current["eps"], growth, elapsed)
    delta = change.updated[index][2] - growth
    position, difference = eps_gap_display(gap)
    label = position + (" · Faster" if delta > 0 else " · No increase")
    row = (change.plan.ticker, period, _multiple(multiple), scenario_dollars(reference), scenario_dollars(actual),
           difference, scenario_rate(delta, " pp"))
    return label, row


def exit_eps_effects(change, index):
    """Reconcile the modeled exit EPS gap in dollars per share at the original implied growth rate."""
    _, original, pace = change.original[index]
    fixed = _saved_price_cases(change)[index][1]
    required = change.updated[index][1]
    with localcontext() as ctx:
        ctx.prec = 60
        projected = Decimal(str(change.current["eps"])) * (1 + pace / 100) ** change.remaining
        if not 0 < projected <= Decimal("1e20"):
            raise ValueError("Exit EPS outside supported range.")
        return projected, required, projected - original, original - fixed, fixed - required, projected - required


def _exit_eps_table(st, changes, comparisons, index):
    rows, turns = [], {}
    for key, (_, path) in comparisons.items():
        if not path:
            continue
        change = changes[key]
        try:
            projected, required, earnings, time, price, gap = exit_eps_effects(change, index)
        except ValueError:
            st.caption(f"{key[0]} · An exit EPS comparison exceeds the supported range.")
            continue
        multiple = _multiple(change.original[index][0])
        effects = [eps_gap_display(v, path=False)[1] for v in (earnings, time, price, gap)]
        rows.append((key[0], change.end, multiple, scenario_dollars(projected), scenario_dollars(required), *effects))
        before = earnings + time
        if min(abs(before), abs(gap)) >= Decimal("0.005") and (before > 0) != (gap > 0):
            label = "a surplus into a shortfall" if before > 0 else "a shortfall into a surplus"
            turns.setdefault(label, []).append(key[0])
    if not rows:
        return
    with st.expander("Would the original growth rate still reach the updated exit EPS?"):
        columns = ("Holding", "Exit", "Exit P/E", "At saved pace", "Required now", "Earnings effect",
                   "Time effect", "Price effect", "Net gap")
        st.html(view._wrap(view._table("Exit EPS gap at the original growth rate", columns, rows)))
        st.caption("Extend the original implied growth rate from the latest annual diluted EPS to the fixed exit. "
                   "Compare that result with the original target, then update the time left at the saved price, "
                   "then the price. Positive amounts add to the surplus or reduce a shortfall. The three effects "
                   "sum to the net gap in USD per share before rounding. This is a scenario.")
        for label, names in turns.items():
            st.caption(f"{', '.join(names)} · The price move turned {label} at the selected exit multiple.")


def _sales_paces(change, index):
    """Solve for sales at the owner's margin and share count at the chosen exit multiple."""
    progress, plan = change.sales, change.plan
    if (not progress or progress.periods != plan.years - change.remaining
            or not plan.operating or plan.margin_pct <= 0):
        return None

    def required_sales(cases):
        _, _, (row,) = _operating_requirements((cases[index],), *plan.operating)
        return row[4]

    try:
        original = _annual_pace(required_sales(change.original), progress.prior_usd, plan.years)
        updated = _annual_pace(required_sales(change.updated), progress.current_usd, change.remaining)
    except ValueError:
        return None
    actual = progress.annual_growth_pct
    if original is None or updated is None or not -100 < actual <= Decimal("1e20"):
        return None
    return actual, original, updated


def _sales_scenario(st, sources, index, values):
    """Project from the latest EPS, then isolate the effect of using the owner's operating assumptions."""
    rows, crossed, cleared, turns = [], [], [], []
    paired, opposite, operating = [], [], []
    counts, references = [], []
    for change in sources:
        progress = change.sales
        result = _sales_pace_eps(progress, change.before["eps"], change.current["eps"], change.remaining)
        if not result:
            st.caption(f"{change.plan.ticker} · EPS at the reported sales pace is outside the supported range.")
            continue
        matched, difference, projected = result
        multiple, saved, _ = change.original[index]
        prior, old_gap = eps_gap_display(projected - saved, path=False)
        current, new_gap = eps_gap_display(projected - change.updated[index][1], path=False)
        ticker = change.plan.ticker
        if movement := _operating_eps_row(ticker, progress, matched, change.current["eps"]):
            operating.append(movement)
        if prior == "Above" and current == "Below":
            crossed.append(ticker)
        elif prior == "Below" and current == "Above":
            cleared.append(ticker)
        try:
            timed = _saved_price_cases(change)[index][1]
        except ValueError:
            st.caption(f"{ticker} · The intermediate target at the saved price exceeds the supported range.")
        else:
            if turn := _sales_target_turn(ticker, multiple, projected, saved, timed, change.updated[index][1]):
                turns.append(turn)
        rows.append((ticker, _multiple(multiple), scenario_rate(progress.annual_growth_pct),
                     scenario_dollars(matched), eps_gap_display(difference, path=False)[1], change.end,
                     scenario_dollars(projected), old_gap, new_gap))
        if not change.plan.operating:
            continue
        target = change.updated[index]
        try:
            sales, eps, (comparison,) = _repeated_sales(progress, change.remaining, (target,), change.plan.operating)
        except ValueError:
            st.caption(f"{ticker} · The margin and share count scenario exceeds the supported range.")
            continue
        _, _, margin, change_pp, gap = comparison
        if steps := _sales_count_rows(change.plan, change.share_fact, sales, projected, eps, (target,)):
            counts.extend(steps)
            references.append((change.plan, change.share_fact, change.current["filing_ref"]))
        position, plan_gap = eps_gap_display(gap, path=False)
        if {current, position} == {"Above", "Below"}:
            opposite.append(ticker)
        paired.append((ticker, _multiple(multiple), scenario_dollars(sales), scenario_dollars(target[1]),
                       scenario_dollars(projected), new_gap, scenario_dollars(eps), plan_gap,
                       "<0.005%" if margin < Decimal(".005") else view.pct(margin, signed=False),
                       scenario_rate(change_pp, " pp")))
    if not rows:
        return
    with st.expander("Would recent sales growth support the EPS targets?"):
        columns = ("Holding", "Exit P/E", "Sales growth", "EPS at sales pace", "Filed EPS gap",
                   "Exit", "Scenario EPS", "Gap vs saved", "Gap vs updated")
        st.html(view._wrap(view._table("EPS if sales growth repeats", columns, rows)))
        st.caption("First, grow the original diluted EPS in proportion to filed sales. The filed EPS gap is "
                   "actual EPS minus that comparison. Margins, taxes and dilution can all affect it. "
                   "Then start from the latest filed EPS and repeat the compound annual sales growth through exit. "
                   "Each gap subtracts the target from this scenario. No change in EPS per dollar of sales is assumed.")
        _show_operating_eps(st, operating)
        _show_sales_turns(st, turns)
        if crossed:
            weight = f" · {scenario_weight(stock_exposure(values, crossed)[1])} of all stock value" if values else ""
            st.caption(f"{', '.join(crossed)}{weight} · At this pace, scenario EPS cleared the saved target "
                       "but falls short of the updated target. What could support faster EPS growth?")
        if cleared:
            weight = f" · {scenario_weight(stock_exposure(values, cleared)[1])} of all stock value" if values else ""
            st.caption(f"{', '.join(cleared)}{weight} · The same scenario EPS fell short of the saved target "
                       "and now clears the updated target. The requirement fell while the scenario stayed fixed.")
        if paired:
            columns = ("Holding", "Exit P/E", "Exit sales ($M)", "Updated target", "Recent ratio EPS", "Ratio gap",
                       "My inputs EPS", "My inputs gap", "Margin needed", "Needed − mine")
            st.html(view._wrap(view._table("Two EPS scenarios at the same sales pace", columns, paired)))
            st.caption("Both cases use the same exit sales. The first keeps the latest diluted EPS per dollar of "
                       "sales. The second applies your saved earnings margin and diluted share count. Each gap "
                       "subtracts the updated EPS target. Margin needed keeps your share count fixed.")
            _show_sales_counts(st, counts, references, scope="portfolio")
            if opposite:
                weight = f" · {scenario_weight(stock_exposure(values, opposite)[1])} of all stock value" if values else ""
                st.caption(f"{', '.join(opposite)}{weight} · The cases fall on opposite sides of the updated target. "
                           "What would change the earnings margin or diluted share count by exit?")


def _sales_review(st, changes, comparisons, index, values):
    sources = []
    for key, (_, row) in comparisons.items():
        change = changes[key]
        if not row:
            continue
        if change.sales and change.sales.periods == change.plan.years - change.remaining:
            sources.append(change)
        else:
            st.caption(f"{key[0]} · Check comparable 10-K sales and each intervening filing before comparing growth.")
    _sales_scenario(st, sources, index, values)
    _operating_sales(st, changes, comparisons, index, values)
    if not sources:
        return
    with st.expander("Check the sales figures and assumptions"):
        for change in sources:
            sales, plan = change.sales, change.plan
            detail = (f"{plan.ticker} · {view.exact_usd(sales.prior_usd)} to {view.exact_usd(sales.current_usd)} "
                      f"over {sales.periods} fiscal period{'s' if sales.periods != 1 else ''}.")
            if plan.operating:
                detail += f" Saved earnings margin {scenario_rate(plan.margin_pct)} · Diluted shares {plan.shares_m:,}M."
            st.caption(detail)
            for end, url in change.sales_sources:
                st.link_button(f"{plan.ticker} · Sales · 10-K ended {end}", url,
                               key=f"hp-growth-sales-{plan.sec_cik}-{end}")


def _operating_sales(st, changes, comparisons, index, values):
    rows, leads, lags = [], [], []
    for key, (position, eps_row) in comparisons.items():
        change = changes[key]
        if not eps_row or not change.plan.operating:
            continue
        ticker = key[0]
        if change.plan.margin_pct <= 0:
            st.caption(f"{ticker} · Positive earnings require a positive margin to solve for sales.")
            continue
        if not change.sales or change.sales.periods != change.plan.years - change.remaining:
            continue
        paces = _sales_paces(change, index)
        if paces is None:
            st.caption(f"{ticker} · The sales comparison exceeds the supported range.")
            continue
        actual, original, updated = paces
        gap = actual - original
        _, _, multiple, _, _, eps_gap, _ = eps_row
        rows.append((ticker, change.end, multiple, eps_gap, scenario_rate(actual), scenario_rate(original),
                     scenario_rate(gap, " pp"), scenario_rate(updated)))
        if position.startswith("Above path") and gap <= Decimal("-.005"):
            leads.append(ticker)
        if position.startswith("Below path") and gap >= Decimal(".005"):
            lags.append(ticker)
    if not rows:
        return
    columns = ("Holding", "Exit", "Exit P/E", "EPS gap", "Filed sales growth", "Originally needed",
               "Filed − original", "Needed now")
    st.html(view._wrap(view._table("Sales growth behind the EPS targets", columns, rows)))
    st.caption("Sales growth is compounded annually. The original pace starts at the saved filing. "
               "The updated pace starts at the latest filing and uses the remaining years. "
               "Both solve for the sales needed at your saved earnings margin and diluted share count.")
    for names, label in ((leads, "EPS above path with sales growth below the original pace"),
                         (lags, "EPS below path with sales growth above the original pace")):
        if names:
            weight = f" · {scenario_weight(stock_exposure(values, names)[1])} of all stock value" if values else ""
            st.caption(f"{label} · {', '.join(names)}{weight}. Check whether margins, share count or other factors "
                       "could explain the difference.")


def _path_review(st, changes, values):
    if not any(c.remaining < c.plan.years for c in changes.values()):
        return None
    options = ("Off", "Lower exit P/E", "Higher exit P/E")
    choice = st.radio("Compare filed EPS with the saved growth path", options, horizontal=True, key="hp-growth-path")
    if choice == "Off":
        return None
    index = options.index(choice) - 1
    comparisons = {key: path_comparison(c, index) for key, c in changes.items()}
    rows = [row for _, row in comparisons.values() if row]
    if rows:
        columns = ("Holding", "Fiscal end", "Exit P/E", "Path EPS", "Filed EPS", "Gap", "Growth change")
        st.html(view._wrap(view._table("Filed EPS against saved growth paths", columns, rows)))
        st.caption("Path EPS assumes steady growth to each original target. Gap is filed diluted EPS minus path EPS. "
                   "Near path means less than half a cent apart. Faster means the updated target requires higher "
                   "annual growth than the original pace, even if earnings are already above the path.")
        _exit_eps_table(st, changes, comparisons, index)
        _sales_review(st, changes, comparisons, index, values)
    for key, (label, _) in comparisons.items():
        if label == "Saved too late":
            st.caption(f"{key[0]} · The plan was saved on or after the fiscal year’s last day.")
    return {key: label for key, (label, _) in comparisons.items()}


def _weights(st, result, keys, changes, paths):
    values = stock_values(result["positions"])
    rows = []
    if paths is None:
        title, heading = "Stock weight by change in required EPS growth", "Growth required"
        groups = {key: c.comparison for key, c in changes.items()}
        labels = ("Higher at both P/Es", "Higher at one P/E", "Higher at neither", "No newer close")
    else:
        title, heading = "Stock weight by EPS path and growth requirement", "Filed EPS · Growth required"
        groups = paths
        labels = tuple(dict.fromkeys(paths.values()))
    for label in (*labels, "Unavailable"):
        names = [k[0] for k in keys if groups.get(k, "Unavailable") == label]
        if names:
            value, weight = stock_exposure(values, names)
            rows.append((label, ", ".join(names), scenario_dollars(value), scenario_weight(weight)))
    columns = (heading, "Holdings", "Stock value", "Portfolio weight")
    st.html(view._wrap(view._table(title, columns, rows)))
    st.caption(f"Each stock counts once at {result['as_of']} closes. Weights use the full stock portfolio. "
               "Higher required growth does not establish a decline in business performance.")


def _linked_holdings(st, root, profile, summaries, keys, result, changes, plans, now):
    from src.holdings_drivers import reviewed_business_groups

    inputs = (plans, changes, result["as_of"], result["unknown_splits"],
              [(r["date"], r["shares"], r["close"]) for r in result["positions"]])
    explanation = ("These are the latest valuations for companies in your selection. The valuations were saved "
                   "separately. The grouping cannot establish what caused a change in required growth.")
    groups = reviewed_business_groups(st, root, profile, summaries, keys, now, prefix="hp-growth",
                                      inputs=inputs, explanation=explanation)
    if groups is None:
        return ()
    if not groups:
        return keys
    linked = {link.identity for group in groups for link in group.links}
    subset = tuple(key for key in keys if key in linked)
    if not _hold(result):
        _, weight = stock_exposure(stock_values(result["positions"]), (k[0] for k in subset))
        st.caption(f"{len(subset)} linked holdings · {scenario_weight(weight)} of all stock value. "
                   "Overlapping holdings count once, including those without a usable valuation.")
    return subset


def _revision_direction(before, after):
    if before > 0 and after < 0:
        return "Rise became a fall"
    if before < 0 and after > 0:
        return "Fall became a rise"
    if before and not after:
        return "Rise removed" if before > 0 else "Fall removed"
    if not before and after:
        return "New rise" if after > 0 else "New fall"
    return "Still higher" if after > 0 else "Still lower" if after < 0 else "Unchanged"


def _revision_effects(earlier, latest):
    """Use the single-company substitution order, with the current evidence fixed throughout."""
    first, last = earlier.plan, latest.plan
    if first.rate == last.rate or (first.low, first.high) == (last.low, last.high):
        return []
    subject = latest.current
    _, _, middle = _at_horizon(subject["price"], subject["eps"], _iso_date(subject["price_date"]),
                               latest.end, latest.remaining, last.rate, first.low, first.high)
    rows = []
    for old, step, new in zip(earlier.updated, middle, latest.updated, strict=True):
        price, multiple = step[2] - old[2], new[2] - step[2]
        if not price or not multiple:
            label = "Price assumption only" if price else "Multiple only" if multiple else "No change"
        else:
            label = "Offset" if (price > 0) != (multiple > 0) else "Reinforce"
        rows.append((first.ticker, f"{_multiple(old[0])} → {_multiple(new[0])}", scenario_rate(price, " pp"),
                     scenario_rate(multiple, " pp"), scenario_rate(new[2] - old[2], " pp"), label))
    return rows


def _affected_cases(affected, values):
    names = ", ".join(f"{ticker} ({'both cases' if len(cases) == 2 else cases[0]})"
                      for ticker, cases in affected.items())
    weight = f" · {scenario_weight(stock_exposure(values, affected)[1])} of all stock value" if values else ""
    return names + weight


def _revision_summary(st, removed, values):
    affected = {name: cases for name, cases in removed.items() if cases}
    if not affected:
        return
    st.caption(f"Rise removed by revised assumptions · {_affected_cases(affected, values)}. Each holding counts once. "
               "Growth required under the earlier plan rose above its original level. Under the revised plan "
               "it returned to or below that level in the indicated cases.")


def _operating_drivers(st, pairs):
    if not pairs:
        return
    with st.expander("How did sales, margin and share count change my EPS forecast?"):
        rows = []
        for earlier, latest in pairs:
            ticker = latest.plan.ticker
            try:
                steps = _operating_steps(earlier.updated, earlier.plan.operating, latest.plan.operating)
            except ValueError:
                st.caption(f"{ticker} · An intermediate step exceeds the supported range. "
                           "The comparison of both saved plans remains available.")
                continue
            for label, eps, effect, *_ in steps:
                rows.append((ticker, "Earlier plan" if effect is None else label, scenario_dollars(eps),
                             "—" if effect is None else scenario_dollars(effect, signed=True)))
            if steps[0][1] == steps[-1][1] and any(step[2] for step in steps[1:]):
                st.caption(f"{ticker} · The effects offset exactly. Which assumption needs the strongest evidence?")
        if rows:
            columns = ("Holding", "Assumption changed", "Modeled EPS", "Step effect")
            st.html(view._wrap(view._table("Operating inputs behind the EPS revision", columns, rows)))
            st.caption("Each step replaces one earlier input with its revised value. Sales come first, "
                       "then earnings margin, then diluted shares. The order affects the size of each step. "
                       "Effects add to the change in modeled EPS before rounding.")


def _operating_revisions(st, pairs, values, *, pre_filing=False):
    """For two verified plans, change the business first and the EPS requirement second."""
    rows, above, below, target_only = [], {}, {}, {}
    changed = []
    for earlier, latest in pairs:
        ticker = latest.plan.ticker
        try:
            _, first, old = _operating_requirements(earlier.updated, *earlier.plan.operating)
            _, _, middle = _operating_requirements(earlier.updated, *latest.plan.operating)
            _, last, new = _operating_requirements(latest.updated, *latest.plan.operating)
        except ValueError:
            st.caption(f"{ticker} · The change in operating plans exceeds the supported range.")
            continue
        if earlier.plan.operating != latest.plan.operating:
            changed.append((earlier, latest))
        for case, start, step, end in zip(("lower P/E", "higher P/E"), old, middle, new, strict=True):
            states, gaps = zip(*(eps_gap_display(row[2], path=False) for row in (start, step, end)), strict=True)
            rows.append((ticker, f"{_multiple(start[0])} → {_multiple(end[0])}",
                         f"{scenario_dollars(first)} → {scenario_dollars(last)}",
                         f"{scenario_dollars(start[1])} → {scenario_dollars(end[1])}", *gaps, " → ".join(states)))
            if states[0] == "Below" and states[2] == "Above":
                above.setdefault(ticker, []).append(case)
                if states[1] == "Below":
                    target_only.setdefault(ticker, []).append(case)
            elif states[0] == "Above" and states[2] == "Below":
                below.setdefault(ticker, []).append(case)
    if not rows:
        return
    columns = ("Holding", "Exit P/E", "Plan EPS", "Required EPS", "Earlier gap", "New business inputs only",
               "Revised gap", "Plan vs target")
    title = ("EPS gaps under the pre-filing and selected later plans" if pre_filing
             else "EPS gaps under consecutive operating plans")
    st.html(view._wrap(view._table(title, columns, rows)))
    st.caption("Both plans use the same checked close and exit date. Gap is modeled EPS minus required EPS. "
               "First change sales, margin and diluted shares at the earlier target. Then apply the revised target. "
               "Gaps under half a cent in magnitude are Near. These are changes to your assumptions.")
    for label, affected in (("Moved above target", above), ("Only after changing the target", target_only),
                            ("Moved below target", below)):
        if affected:
            st.caption(f"{label} · {_affected_cases(affected, values)}")
    if target_only:
        st.caption("The second group is part of the first. The revised business assumptions still fell short "
                   "at the earlier target. What supports the lower earnings requirement?")
    _operating_drivers(st, changed)


def _revised(plan, previous):
    if previous is None:
        return False
    return plan.inputs != previous.inputs or (plan.operating is not None and previous.operating is not None
                                               and plan.operating != previous.operating)


def _previous_growth(key, latest, plan, companies, history, inventories, checks, coverage, as_of, now):
    earlier, _ = compare_growth(companies[key], plan, history.get(key, ()), inventories.get(key),
                                checks.get(key, {}), coverage.get(key), as_of, now)
    if not earlier or _utc_timestamp(plan.saved_at) >= _utc_timestamp(latest.plan.saved_at):
        return None, "Could not verify the immediately previous plan. Check the original save."
    if earlier.end != latest.end or earlier.remaining != latest.remaining:
        return None, "Plans have different exits or remaining periods. Review each separately."
    if earlier.current != latest.current:
        return None, "The two plans need the same close and annual earnings evidence."
    return earlier, ""


def _revision_review(st, displayed, previous, issuers, history, inventories, checks, coverage, as_of, now,
                     *, selected, values):
    pairs = {key: change for key, change in displayed.items() if _revised(change.plan, previous.get(key))}
    if not pairs or not st.checkbox("What changed between my last two valuation plans?", key="hp-growth-revisions"):
        return
    companies = {(i.ticker, i.sec_cik): i for i in issuers}
    verified = []
    for key, latest in pairs.items():
        earlier, issue = _previous_growth(key, latest, previous[key], companies, history, inventories, checks,
                                          coverage, as_of, now)
        if issue:
            st.caption(f"{key[0]} · {issue}")
        else:
            verified.append((earlier, latest))
    render_revision_pairs(st, verified, selected, values)


def render_revision_pairs(st, verified, selected, values, *, pre_filing=False):
    """Replay two verified plans against a single close, EPS basis and remaining horizon."""
    rows, effects, removed = [], [], {}
    operating = []
    for earlier, latest in verified:
        plan = earlier.plan
        rates = " → ".join(scenario_rate(Decimal(str(p.rate))) for p in (plan, latest.plan))
        st.caption(f"{plan.ticker} · Earlier plan {plan.saved_at[:19]} UTC → {latest.plan.saved_at[:19]} UTC · "
                   f"Exit {latest.end} · Assumed annual price change {rates}")
        if plan.operating and latest.plan.operating:
            operating.append((earlier, latest))
        if plan.inputs == latest.plan.inputs:
            continue
        removed[plan.identity] = []
        for case, saved, old, new in zip(("lower P/E", "higher P/E"), earlier.original, earlier.updated,
                                         latest.updated, strict=True):
            before, after = old[2] - saved[2], new[2] - saved[2]
            if before > 0 >= after:
                removed[plan.identity].append(case)
            rows.append((plan.ticker, f"{_multiple(old[0])} → {_multiple(new[0])}", scenario_rate(saved[2]),
                         scenario_rate(old[2]), scenario_rate(new[2]), scenario_rate(new[2] - old[2], " pp"),
                         scenario_rate(after, " pp"), _revision_direction(before, after)))
        try:
            effects.extend(_revision_effects(earlier, latest))
        except ValueError:
            st.caption(f"{plan.ticker} · Only the combined revision is shown. The first step exceeds the supported range.")
    if verified:
        st.caption(f"Comparable revisions for {len(verified)} of {len(selected)} selected holdings.")
    _operating_revisions(st, operating, values, pre_filing=pre_filing)
    if rows:
        _revision_summary(st, {key[0]: cases for key, cases in removed.items()}, values)
        columns = ("Holding", "Exit P/E", "Earlier at save", "Earlier now", "Revised now", "Revision alone",
                   "Net change", "vs earlier save")
        title = ("Required growth under the pre-filing and selected later plans" if pre_filing
                 else "Required growth under consecutive valuation plans")
        st.html(view._wrap(view._table(title, columns, rows)))
        st.caption("Both plans use the same latest close, annual EPS and time remaining. Revision alone compares "
                   "the two plans today. Net change compares the revised requirement with the earlier one at save. "
                   "Lower and higher exit multiples are paired separately. Changes are in percentage points.")
    if effects:
        fields = ("Holding", "Exit P/E", "Price assumption", "Exit multiple", "Revision alone", "Effects")
        title = "Effects of revising the annual price change and exit multiple"
        st.html(view._wrap(view._table(title, fields, effects)))
        st.caption("When both inputs changed, first apply the revised annual price change at the earlier P/E. "
                   "Then use the revised P/E. Opposing effects can hide a large change in either assumption. "
                   "The two steps add to the revision before rounding.")
    return {key: cases for key, cases in removed.items() if cases}


def _compare_saved_versions(issuers, profile, checks, history, *, inventories, coverage, now, project_root, state):
    """Load consecutive versions once. Only the latest drives the main comparison."""
    records, _ = saved_hurdles(project_root)
    keys = {p.identity for p in profile.positions}
    plans, previous = {}, {}
    for record in records:
        key = record.identity
        if key in keys:
            if key in plans:
                previous[key] = plans[key]
            plans[key] = record
    changes, missing = {}, {}
    sales_review = (state, profile.revision) if state is not None else None
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        change, reason = compare_growth(issuer, plans.get(key), history.get(key, ()), inventories.get(key),
                                        checks.get(key, {}), coverage.get(key), profile.as_of, now,
                                        sales_review=sales_review)
        if change:
            changes[key] = change
        else:
            missing[key] = reason
    return plans, changes, missing, previous


def compare_saved_growth(issuers, profile, checks, history, *, inventories, coverage, now, project_root, state=None,
                         acceptances=None):
    """Keep the latest plan primary. A verified pair around a filing can explain a later revision separately."""
    companies = {(i.ticker, i.sec_cik): i for i in issuers}
    plans, changes, missing, previous = _compare_saved_versions(
        companies.values(), profile, checks, history, inventories=inventories, coverage=coverage, now=now,
        project_root=project_root, state=state)
    for key, accepted in (acceptances or {}).items():
        latest, plan = changes.get(key), previous.get(key)
        if (not accepted or not latest or not _revised(latest.plan, plan)
                or not _utc_timestamp(plan.saved_at) < accepted < _utc_timestamp(latest.plan.saved_at)):
            continue
        earlier, _ = _previous_growth(key, latest, plan, companies, history, inventories, checks, coverage,
                                      profile.as_of, now)
        if earlier:
            changes[key] = replace(latest, previous=earlier)
    return plans, changes, missing


def render_growth_review(st, issuers, profile, checks, history, *, inventories, coverage, now, profile_key, project_root,
                         summaries=None):
    keys = tuple((i.ticker, i.sec_cik) for i in issuers)
    if (not positions_enabled(profile_key) or not profile.confirmed or profile.unmatched or not keys
            or keys != tuple(p.identity for p in profile.positions)):
        return
    with st.expander("Which holdings now require faster earnings growth?", key="hp-growth-review",
                     on_change="rerun") as panel:
        if not panel.open:
            return
        try:
            plans, changes, missing, previous = _compare_saved_versions(
                issuers, profile, checks, history, inventories=inventories, coverage=coverage, now=now,
                project_root=project_root, state=st.session_state)
        except (ValueError, OSError, RecursionError):
            st.warning("Cannot verify saved valuation assumptions. Check the private history.")
            return
        if not plans:
            st.caption("Choose a company below and save its valuation assumptions to compare them here.")
            return
        st.markdown("**Required annual EPS growth since saving**")
        st.caption("Latest saved version for each holding. Open the company's valuation to inspect the "
                   "separate effects of the close, time remaining and new earnings.")
        result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
        selected = _linked_holdings(st, project_root, profile, summaries, keys, result, changes, (plans, previous), now)
        if not selected:
            return
        if selected == keys:
            st.caption(f"Showing all {len(keys)} holdings.")
        for key in selected:
            if key in missing:
                st.caption(f"{key[0]} · {missing[key]}")
        displayed = {k: changes[k] for k in selected if k in changes}
        hold = _hold(result)
        stock_amounts = {} if hold else stock_values(result["positions"])
        paths = _path_review(st, displayed, stock_amounts)
        if hold:
            st.caption("Portfolio weights need checked prices and split histories for all holdings on one closing date.")
        else:
            _weights(st, result, selected, displayed, paths)
        if displayed:
            from src.holdings_valuation_memory import render_portfolio_challenges
            from src.monitor_brief import research_values
            selection = render_portfolio_challenges(st, project_root, profile, issuers, displayed, stock_amounts,
                                                    now, history, inventories, checks, coverage)
            values = research_values(result)
            render_operating_plan_review(st, displayed, selected, {} if None in values.values() else values,
                                         widget_key="hp-growth-operating")
            _growth_table(st, displayed, stock_amounts)
            _revision_review(st, displayed, previous, issuers, history, inventories, checks, coverage, profile.as_of,
                             now, selected=selected, values=stock_amounts)
            return selection
