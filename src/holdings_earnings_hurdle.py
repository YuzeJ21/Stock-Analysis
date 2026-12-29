"""Reverse owner assumptions into required diluted earnings and revisit a confirmed scenario."""
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import checked_session_prices
from src.holdings_fundamentals import disputed_annual_eps
from src.holdings_hurdle_store import anniversary as _anniversary, save_hurdle, saved_hurdles
from src.holdings_portfolio_valuation import _eligible, _multiple, _numbers
from src.holdings_profile import positions_enabled
from src.holdings_sales_progress import sales_base, sales_path, sales_progress
from src.holdings_scenarios import scenario_dollars, scenario_rate
from src.holdings_valuation import EPS_CONFLICT
from src.holdings_valuation_bridge import (
    _consistent_references, _dated, _ordinary_share, _retained, annual_pair_conflict, compare_annual_pe,
    monitor_price_conflict, monitor_split_conflict, same_eps_split_history,
)
from src.holdings_valuation_monitor import _filing_change, _monitor_data, _point
from src.online_filing_context import same_filing_metadata
from src.online_research_context_store import _timestamp


def required_earnings(price, eps, base, close, years, rate, low, high, *, as_of=None):
    """Price compounds over elapsed years. EPS compounds over full fiscal periods from the filed base."""
    if type(years) is not int or not 1 <= years <= 10:
        raise ValueError("Choose 1 to 10 annual periods.")
    end = _anniversary(base, years)
    if not base <= close < end:
        raise ValueError("Choose a fiscal horizon after the saved close.")
    if as_of is not None and as_of >= end:
        raise ValueError("Choose a fiscal horizon after today (UTC).")
    return _at_horizon(price, eps, close, end, years, rate, low, high)


def _at_horizon(price, eps, close, end, years, rate, low, high):
    """Hold the exit date fixed even when the issuer's fiscal year end shifts."""
    price, eps, rate, low, high = _numbers(price, eps, rate, low, high)
    if min(price, eps) <= 0 or rate <= -100:
        raise ValueError("Use positive price and EPS and a price change above −100%.")
    if not 0 < low < high <= 1_000_000:
        raise ValueError("Enter a positive lower P/E and a larger upper P/E up to 1,000,000×.")
    with localcontext() as context:
        context.prec = 60
        # Count whole price anniversaries, then interpolate the last partial year including any leap day.
        whole = end.year - close.year
        if _anniversary(close, whole) > end:
            whole -= 1
        start, stop = _anniversary(close, whole), _anniversary(close, whole + 1)
        elapsed = whole + Decimal((end - start).days) / (stop - start).days
        future = price * (1 + rate / 100) ** elapsed
        cases = []
        for multiple in (low, high):
            required = future / multiple
            growth = 100 * ((required / eps) ** (Decimal(1) / years) - 1)
            if not 0 < required <= Decimal("1e20") or not -100 < growth <= Decimal("1e20"):
                raise ValueError("These assumptions put required earnings outside the supported range.")
            cases.append((multiple, required, growth))
        return end, elapsed, cases


def _growth_steps(st, title, steps):
    rows = []
    previous = None
    for label, pair in steps:
        row = [label]
        for i, (multiple, value, growth) in enumerate(pair):
            delta = scenario_rate(growth - previous[i][2], unit=" pp") if previous else "—"
            row.extend((_multiple(multiple), scenario_dollars(value), scenario_rate(growth), delta))
        rows.append(row)
        previous = pair
    fields = ("Step", "Low P/E", "EPS", "Growth", "Change", "High P/E", "EPS", "Growth", "Change")
    st.html(view._wrap(view._table(title, fields, rows)))


def _annual_comparison(st, issuer, saves, inventory, now, status, end, years, assumptions, cases, *,
                       operating, inspected, show_change, check):
    if len(saves) < 2:
        return
    _, points = _monitor_data(issuer, saves, today=now.date(), inventory=inventory)
    pair, problem = _filing_change(points, inventory, status)
    if not pair:
        if problem and show_change:
            st.caption("Earlier earnings requirements unavailable. " + problem)
        return
    if operating:
        progress = checked_sales_change(st, points, pair, saves, inventory, now, inspected=inspected)
        if progress:
            _show_repeated_sales(st, progress, pair[0], pair[1], end, years, cases, operating)
    if show_change:
        show_annual_change(st, pair, end, years, assumptions, cases, check)


def checked_sales_change(st, points, pair, saves, inventory, now, *, inspected=None):
    before = next(save["context"] for row, _, save in points if row is pair[0])
    progress = sales_progress(before, points[0][2]["context"], inventory, saves=saves, now=now, inspected=inspected)
    if not progress:
        st.caption("Sales comparison withheld. Check that the later 10-K repeats the prior sales figure "
                   "and that the saved revenue definitions and amounts agree.")
    return progress


def show_annual_change(st, pair, end, years, assumptions, cases, check):
    """Apply one set of assumptions to both sides of a verified annual filing change."""
    old, new, _ = pair
    if issue := monitor_split_conflict(old, new, check):
        st.caption(issue)
        return
    if issue := monitor_price_conflict(old, dict(check["closes"])):
        st.caption(issue)
        return
    rate, low, high = assumptions
    earlier, latest = _iso_date(old["price_date"]), _iso_date(new["price_date"])

    def scenario(eps, close, periods):
        return _at_horizon(old["price"], eps, close, end, periods, rate, low, high)[2]

    try:
        steps = (("Before filing", scenario(old["eps"], earlier, years + 1)),
                 ("Update reported EPS only", scenario(new["eps"], earlier, years + 1)),
                 ("One fewer fiscal period", scenario(new["eps"], earlier, years)),
                 ("Shorten the price horizon", scenario(new["eps"], latest, years)),
                 ("Use latest close", cases))
    except ValueError:
        st.caption("The earlier scenario falls outside the supported range. The current result is unchanged.")
        return
    st.markdown(f"**What changed across the new 10-K?** · Earlier close {scenario_dollars(old['price'])} on "
                f"{earlier} · Diluted EPS {scenario_dollars(old['eps'])} for "
                f"[10-K ended {old['period_end']}]({old['filing_ref']})")
    st.caption(f"Retrospective comparison using today’s assumptions through {end}. "
               "The earlier filing had one more annual period to reach that date. "
               "The first two updates keep required EPS fixed. Each change shows the difference in annual "
               "EPS growth from the previous row in percentage points.")
    _growth_steps(st, "Required growth across annual filings", steps)
    for (multiple, _, initial), held, latest_case in zip(steps[0][1], steps[-2][1], cases, strict=True):
        fixed, actual = held[2] - initial, latest_case[2] - initial
        if fixed * actual < 0 and min(abs(fixed), abs(actual)) >= Decimal(".005"):
            st.caption(f"At {_multiple(multiple)}, the new price reversed the change in required EPS growth. "
                       f"Compared with before filing, the change was {scenario_rate(fixed, ' pp')} at the old price "
                       f"and {scenario_rate(actual, ' pp')} at the latest price.")


def _sales_and_margin_targets(needed, revenue, margin):
    """Solve one input at a time for positive earnings, keeping the other input fixed."""
    sales = needed * 100 / margin if margin > 0 else None
    rate = needed * 100 / revenue if revenue > 0 else None
    # Leave guard digits from the 60-digit EPS division before rounding minimums up for display.
    # Otherwise, for example, reversing $10 / 6 at 30M shares can put an exact tie above $50M.
    with localcontext() as ctx:
        ctx.prec = 40
        return (ctx.plus(sales) if sales is not None else None,
                ctx.plus(rate) if rate is not None else None)


def operating_bound(value, prefix="", suffix="", rounding=ROUND_CEILING):
    """Show a minimum (or maximum) operating input without rounding past the requirement."""
    with localcontext() as ctx:
        ctx.prec = 60
        if value is None:
            return "—"
        if value > Decimal("1e20"):
            return "Outside range"
        step = Decimal(1).scaleb(min(-3, value.adjusted() - 2)) if value else Decimal(".001")
        shown = value.quantize(step, rounding=rounding)
        return f"{prefix}{shown:,f}{suffix}" if step >= Decimal("1e-9") else f"{prefix}{shown:E}{suffix}"


def _plan_bound(value, prefix="", suffix="", *, rounding=ROUND_CEILING):
    """Preserve exact two-place inputs. Round fractional requirements toward feasibility."""
    if value is None:
        return "—"
    with localcontext() as ctx:
        # As in _sales_and_margin_targets, discard residual digits from reversing a repeating EPS.
        ctx.prec = 40
        value = ctx.plus(value)
        if value == value.quantize(Decimal(".01")):
            return f"{prefix}{value:,.2f}{suffix}"
        return operating_bound(value, prefix, suffix, rounding=rounding)


def _operating_requirements(cases, revenue, margin, shares):
    """Revenue and the diluted share count are both in millions. EPS is USD per share."""
    return _operating_decimals(cases, *_numbers(revenue, margin, shares))


def _operating_decimals(cases, revenue, margin, shares, *, earnings=None):
    """Keep computed scenario inputs in Decimal through the half-cent comparison."""
    if any(not v.is_finite() or abs(v) > Decimal("1e20") for v in (revenue, margin, shares)):
        raise ValueError("Use finite numbers in the supported range.")
    if revenue <= 0 or shares <= 0:
        raise ValueError("Enter positive annual revenue and a positive weighted average diluted share count.")
    with localcontext() as context:
        context.prec = 60
        # A demand shock supplies earnings directly. Reversing its repeating margin can change a half-cent tie.
        if earnings is None:
            earnings = revenue * margin / 100
        eps = earnings / shares
        rows = []
        for multiple, required, _ in cases:
            needed = required * shares
            at_margin, at_revenue = _sales_and_margin_targets(needed, revenue, margin)
            if any(abs(v) > Decimal("1e20") for v in (earnings, eps, needed, at_revenue, at_margin or 0)):
                raise ValueError("These assumptions put the operating comparison outside the supported range.")
            rows.append((multiple, required, eps - required, needed, at_margin, at_revenue))
        return earnings, eps, rows


def _share_limit(earnings, required, shares):
    """Solve at fixed positive earnings. Both share counts are company-wide averages in millions."""
    planned = Decimal(str(shares))
    if min(earnings, required, planned) <= 0:
        return None
    with localcontext() as ctx:
        # Leave guard digits in the 60-digit EPS hurdle when reversing the division.
        ctx.prec = 40
        limit = earnings / required
        change = (limit / planned - 1) * 100
        if max(limit, abs(change)) > Decimal("1e20"):
            return None
        return limit, change


def _dilution_test(st, rows, earnings, shares, saved):
    def count(value):
        return f"{value:,.2f}" if value >= Decimal(".01") else f"{value.normalize():.6g}"

    planned = count(Decimal(str(shares)))
    table = []
    for multiple, required, *_ in rows:
        terms = _share_limit(earnings, required, shares)
        limit, change = ((_plan_bound(terms[0], rounding=ROUND_FLOOR), scenario_rate(terms[1]))
                         if terms else ("Outside supported range", "—"))
        table.append((_multiple(multiple), scenario_dollars(required), planned, limit, change))
    title = "Dilution at saved earnings" if saved else "Dilution at planned earnings"
    with st.expander(title):
        fields = ("Exit P/E", "Required EPS", "Plan shares (M)", "Maximum shares (M)", "Maximum vs plan")
        st.html(view._wrap(view._table(title, fields, table)))
        st.caption("Maximum shares equals your assumed earnings divided by required EPS. "
                   "A negative difference means the EPS target requires fewer shares at that level of earnings. "
                   "Maximum weighted average diluted shares round down in millions. "
                   "The percentage uses unrounded counts.")


def _annual_pace(sales_millions, base_usd, years):
    with localcontext() as ctx:
        ctx.prec = 60
        ratio = Decimal(str(sales_millions)) * 1_000_000 / base_usd
        growth = 100 * (ratio ** (Decimal(1) / years) - 1)
        return growth if -100 < growth <= Decimal("1e20") else None


def _sales_growth(sales_millions, base_usd, years):
    if sales_millions is None:
        return "—"
    pace = _annual_pace(sales_millions, base_usd, years)
    return scenario_rate(pace) if pace is not None else "Outside supported range"


def _repeated_sales(progress, years, cases, operating):
    """Repeat the comparable annualized sales pace while holding the owner's share count fixed."""
    _, margin, shares = _numbers(*operating)
    _, _, requirements = _operating_requirements(cases, *operating)
    with localcontext() as ctx:
        ctx.prec = 60
        ratio = progress.current_usd / progress.prior_usd
        sales = progress.current_usd * ratio ** (Decimal(years) / progress.periods) / 1_000_000
        annual_growth = progress.annual_growth_pct
        eps = sales * margin / (100 * shares)
        rows = []
        for multiple, required, _, earnings, target_sales, _ in requirements:
            rate = earnings * 100 / sales
            pace = _annual_pace(target_sales, progress.current_usd, years) if target_sales is not None else None
            extra = pace - annual_growth if pace is not None else None
            if any(abs(x) > Decimal("1e20") for x in (sales, eps, rate, rate - margin, eps - required,
                                                      annual_growth, extra or 0)):
                raise ValueError("The sales sensitivity exceeds the supported range.")
            rows.append((multiple, extra, rate, rate - margin, eps - required))
        return sales, eps, rows


def _show_repeated_sales(st, progress, old, new, end, years, cases, operating):
    try:
        sales, eps, rows = _repeated_sales(progress, years, cases, operating)
    except ValueError as exc:
        st.caption(str(exc))
        return
    with st.expander("What if last year’s sales growth repeated?"):
        st.caption(f"Filed sales · {view.exact_usd(progress.prior_usd)} for {old['period_end']} to "
                   f"{view.exact_usd(progress.current_usd)} for {new['period_end']} "
                   f"({scenario_rate(progress.growth_pct)}).")
        periods = "one fiscal period" if years == 1 else f"{years} fiscal periods"
        st.caption(f"Repeating that change for {periods} through {end} gives "
                   f"{scenario_dollars(sales)} million in sales and {scenario_dollars(eps)} in diluted EPS "
                   "at your earnings margin and share count. This sensitivity leaves your assumptions unchanged.")
        headers = ("Exit P/E", "Growth needed − last year", "Margin needed", "Needed − my margin",
                   "Scenario EPS − required")
        table = [(_multiple(m), scenario_rate(extra, " pp") if extra is not None else "—",
                  _plan_bound(rate, suffix="%"),
                  scenario_rate(gap, " pp"), scenario_dollars(difference, signed=True))
                 for m, extra, rate, gap, difference in rows]
        st.html(view._wrap(view._table("Repeating the last annual sales change", headers, table)))
        st.caption("Growth needed holds your margin fixed. The minimum margin rounds up at the repeated sales pace. "
                   "Growth and margin differences are in percentage points. The EPS difference is in USD per share.")
        st.link_button(f"Earlier 10-K · {old['period_end']}", old["filing_ref"], key="hp-repeat-sales-prior")
        st.link_button(f"Latest 10-K · {new['period_end']}", new["filing_ref"], key="hp-repeat-sales-latest")


def _operating_steps(cases, saved, draft):
    """Keep both price requirements fixed while changing one operating input at a time."""
    if saved == draft:
        return ()
    rows = []
    with localcontext() as ctx:
        ctx.prec = 60

        def add(label, values):
            _, eps, comparison = _operating_requirements(cases, *values)
            delta = eps - rows[-1][1] if rows else None
            rows.append((label, eps, delta, *(r[2] for r in comparison)))

        add("Saved plan", saved)
        for i, label in enumerate(("Sales ($M)", "Earnings margin (%)", "Diluted shares (M)")):
            if saved[i] != draft[i]:
                add(f"{label} · {saved[i]:,} → {draft[i]:,}", draft[:i + 1] + saved[i + 1:])
    return tuple(rows)


def _show_operating_changes(st, cases, saved, draft, historical):
    try:
        steps = _operating_steps(cases, saved, draft)
    except ValueError:
        st.caption("An intermediate operating comparison exceeds the supported range.")
        return
    if not steps:
        return
    source = "saved" if historical else "draft"
    headers = ("Change", "My EPS", "Step effect", *(f"Gap at {_multiple(c[0])}" for c in cases))
    rows = [(label, scenario_dollars(eps), "—" if delta is None else scenario_dollars(delta, signed=True),
             *(scenario_dollars(gap, signed=True) for gap in gaps)) for label, eps, delta, *gaps in steps]
    change = steps[-1][1] - steps[0][1]
    st.text(f"My EPS change {scenario_dollars(change, signed=True)} · Each row updates one assumption in order.",
            width="stretch")
    st.html(view._wrap(view._table(f"Operating changes at {source} requirements", headers, rows)))
    st.caption(f"Both gaps use the {source} price assumptions throughout. Each gap is your modeled EPS minus "
               "the required EPS. The order of the changes affects the individual contributions.")


def _operating_test(st, cases, end, key, *, context, years, historical=False, saved=None,
                    saves=(), inventory=None, now=None, inspected=None):
    label = "Test the saved requirement against new business assumptions" if historical else "Test sales, margin and dilution"
    if not st.checkbox(label, key=key + "-business"):
        return
    st.caption(f"Your assumptions for the year ending {end}. Use earnings attributable to the diluted shares "
               "divided by revenue for the margin. Use the company’s weighted average diluted shares on the "
               "same split basis as the EPS requirement.")
    a, b, c = st.columns(3)
    revenue = a.number_input("Annual revenue (USD millions)", value=None, key=key + "-revenue")
    margin = b.number_input("Earnings margin (%)", value=None, key=key + "-margin")
    shares = c.number_input("Diluted shares (millions)", value=None, key=key + "-shares")
    if None in (revenue, margin, shares):
        return
    base = sales_base(context, saves=saves, inventory=inventory, now=now, inspected=inspected)
    draft = _operating_output(st, cases, (revenue, margin, shares), context, years, base=base)
    if draft and saved:
        _show_operating_changes(st, cases, saved, draft, historical)
    return draft


def _operating_output(st, cases, operating, context, years, *, base, saved=False):
    revenue, margin, shares = operating
    try:
        earnings, eps, rows = _operating_requirements(cases, revenue, margin, shares)
    except ValueError as exc:
        st.warning(str(exc))
        return
    source = "Saved" if saved else "My"
    st.text(f"{source} operating assumptions imply {scenario_dollars(earnings)} million in earnings "
            f"and {scenario_dollars(eps)} per diluted share.", width="stretch")
    if base is not None:
        start = context["peer_read_through"]["subject"]["period_end"]
        periods = "1 fiscal period" if years == 1 else f"{years} fiscal periods"
        st.caption(f"Filed annual revenue · {view.exact_usd(base)} USD for the 10-K ended {start}. "
                   f"Your sales assumption implies {_sales_growth(revenue, base, years)} per year "
                   f"over {periods}. The table uses the same base for sales required at your margin.")
    else:
        st.caption("Sales growth unavailable. Check that saved USD revenue figures agree, are positive "
                   "and match the EPS filing and fiscal dates.")
    table = []
    for multiple, required, gap, needed, sales, rate in rows:
        table.append((_multiple(multiple), scenario_dollars(required), scenario_dollars(gap, signed=True),
                      _plan_bound(needed, "$"), _plan_bound(sales, "$"), _plan_bound(rate, suffix="%")))
        if base is not None:
            table[-1] += (_sales_growth(sales, base, years),)
    columns = ("Exit P/E", "Required EPS", "My EPS − required", "Earnings needed ($M)",
               "Sales at my margin ($M)", "Margin at my sales")
    if base is not None:
        columns += ("Annual sales growth at my margin",)
    title = "Saved operating assumptions" if saved else "Operating requirements at exit"
    st.html(view._wrap(view._table(title, columns, table)))
    st.caption("Each row holds the diluted share count fixed. Required sales and required margin are separate ways to "
               "reach the required EPS. Earnings, sales and margin minimums round up. "
               "A positive gap means your assumed EPS exceeds the unrounded requirement.")
    if margin <= 0:
        st.caption("No positive sales amount can deliver positive earnings at a zero or negative margin. "
                   "Changing the share count alone cannot deliver positive EPS.")
    else:
        _dilution_test(st, rows, earnings, shares, saved)
    return operating


def _original(record, issuer, saves, now):
    """Replay only the exact capture the owner saw, even outside the Monitor's ten-save window."""
    locked = _utc_timestamp(record.saved_at)
    matches = [s for s in saves if s["snapshot_id"] == record.snapshot_id]
    if locked > now or len(matches) != 1 or not record.matches(matches[0]):
        return None
    snapshot = matches[0]
    found = _point(issuer, snapshot, locked.date())
    if not found:
        return None
    close, old, filing = found
    before = snapshot["context"]
    if (old["price"] != before["price_context"]["close"] or not _dated(before, old, filing)
            or not _ordinary_share(before, old) or not _consistent_references(before, old, filing)
            or not _retained(before["filing_inventory"], filing) or not same_eps_split_history(old, old)):
        return None
    end, _, cases = required_earnings(old["price"], old["eps"], _iso_date(old["period_end"]), close, *record.inputs)
    return record, before, old, end, cases


def _history(st, issuer, saves, root, now, *, selection=None):
    key = issuer.ticker, issuer.sec_cik
    try:
        rows, revision = saved_hurdles(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify saved valuation assumptions. New calculations remain available without saving.")
        return None, None
    choices = [r for r in reversed(rows) if r.identity == key and _utc_timestamp(r.saved_at) <= now]
    if selection and (not choices or choices[0] != selection[0]):
        st.warning("The selected valuation changed. Reopen the challenge from the portfolio.")
        return None, None
    if not choices:
        return None, (choices, revision)
    selector = f"hp-saved-hurdle-{key[0]}-{key[1]}-{choices[0].snapshot_id}-{len(choices)}"
    if selection:
        st.session_state[selector] = 0
    option = st.selectbox("My saved assumptions", range(len(choices)),
                          format_func=lambda i: f"Version {len(choices) - i} · {choices[i].saved_at[:19]} UTC",
                          key=selector)
    record = choices[option]
    st.text(f"{record.years} annual periods · Price change {record.rate:+}% per year · "
            f"Exit P/E {record.low}× and {record.high}×")
    if record.operating:
        revenue, margin, shares = record.operating
        st.text(f"Saved assumptions · USD {revenue:,} million revenue · {margin}% earnings margin · "
                f"{shares:,} million diluted shares", width="stretch")
    try:
        original = _original(record, issuer, saves, now)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        original = None
    if original:
        _, before, old, end, cases = original
        st.markdown(f"**Historical calculation through {end}** · {scenario_dollars(old['price'])} close on "
                    f"{old['price_date']} · Diluted EPS {scenario_dollars(old['eps'])} for "
                    f"[{old['form']} ended {old['period_end']}]({old['filing_ref']})")
        st.caption("As saved. Later filings and corrections are excluded from this historical calculation.")
        st.html(view._wrap(view._table("Original earnings requirement", ("Saved exit P/E", "Required EPS", "Growth"),
                                       [(_multiple(m), scenario_dollars(v), scenario_rate(g)) for m, v, g in cases])))
        if record.operating:
            _operating_output(st, cases, record.operating, before, record.years, base=sales_base(before), saved=True)
        _operating_test(st, cases, end, f"hp-original-plan-{record.snapshot_id}-{record.saved_at}",
                        context=before, years=record.years, historical=True, saved=record.operating)
    else:
        st.caption("The exact original research save could not be verified. The assumptions remain on file.")
    return original, (choices, revision)


def _comparison_path(issuer, original, saves, inventory, subject, now):
    """One retained annual observation per distinct fiscal end, anchored to the owner's exact save."""
    record, before, old, end, _ = original
    after = saves[0]["context"]
    prior = before["filing_inventory"]["latest"]["annual"]
    latest = after["filing_inventory"]["latest"]["annual"]
    locked = _utc_timestamp(record.saved_at)
    if (not _timestamp(after["observed_at"]) <= _timestamp(saves[0]["saved_at"]) <= now
            or subject["price_date"] < old["price_date"] or subject["period_end"] < old["period_end"]):
        return (), "Check the order of the saved research and closing prices."
    reached_exit = max(now.date(), _iso_date(subject["price_date"])) >= end
    if reached_exit:
        if _iso_date(subject["period_end"]) != end:
            return (), "The original exit date has passed. A completed comparison needs the exact fiscal year."
        if locked.date() >= end:
            return (), "The scenario must have been saved before the fiscal year ended."
    if not _retained(inventory, prior):
        return (), "The original filing changed or is missing from the latest check."
    same_year = old["period_end"] == subject["period_end"]
    if same_year and (not same_filing_metadata(prior, latest) or old["period_start"] != subject["period_start"]
                      or old["eps"] != subject["eps"] or not same_eps_split_history(old, subject)
                      or (old["price_date"] == subject["price_date"] and old["price"] != subject["price"])):
        return (), "Check closing prices, annual earnings and split history on the original basis."

    points, middle = [], {}
    for save in saves[1:]:
        if save["snapshot_id"] == record.snapshot_id:
            continue
        if point := _point(issuer, save, now.date()):
            _, other, anchor = point
            context = save["context"]
            intermediate = old["period_end"] < other["period_end"] < subject["period_end"]
            if ((intermediate or other["price_date"] in {old["price_date"], subject["price_date"]})
                    and context["price_context"]["close"] != other["price"]):
                return (), "Check the original and current closing quotes."
            if intermediate:
                if not _timestamp(context["observed_at"]) <= _timestamp(save["saved_at"]) <= now:
                    return (), "Check when the intervening annual reports were observed and saved."
                middle.setdefault(other["period_end"], []).append(context)
            points.append((other, anchor, context))
    if same_year:
        return (before,), annual_pair_conflict(before, after, points)

    # Keep one verified route to each candidate close. A newer quote window may have
    # dropped the prior close. All copies still participate in the conflict checks.
    paths = [(before,)]
    for candidates in [*(middle[year] for year in sorted(middle)), [after]]:
        extended, conflict = [], ""
        for right in candidates:
            row = right["peer_read_through"]["subject"]
            anchor = right["filing_inventory"]["latest"]["annual"]
            if locked >= _utc_timestamp(anchor["accepted_at"]):
                return (), "The assumptions were recorded after the later filing became available."
            split = _iso_date(row.get("last_split"))
            if row.get("last_split") is not None and (not split or split > _iso_date(old["period_end"])):
                return (), "Check for a split since the saved earnings period."
            if not _retained(inventory, anchor):
                return (), "An annual filing changed or is missing from the latest check."
            for path in paths:
                left = path[-1]
                if problem := compare_annual_pe(left, right, inventory).reason:
                    continue
                if dispute := annual_pair_conflict(left, right, points):
                    conflict = dispute
                    continue
                extended.append((*path, right))
                break
        if not extended:
            return (), conflict or problem
        paths = extended
    path = paths[0]
    if reached_exit and len(path) - 1 != record.years:
        return (), "The fiscal periods do not match the saved exit date."
    return path, ""


def eps_path_gap(base_eps, filed_eps, growth, elapsed):
    """Keep the original growth path independent of changes to the close and exit target."""
    base, actual = _numbers(base_eps, filed_eps)
    with localcontext() as precision:
        precision.prec = 60
        reference = base * (1 + growth / 100) ** elapsed
        return reference, actual, actual - reference


def eps_gap_display(gap, *, path=True):
    """Do not turn fractional-power rounding into a directional earnings signal."""
    suffix = " path" if path else ""
    if gap.copy_abs() < Decimal("0.005"):
        return "Near" + suffix, "Within $0.005" if gap else "$0.00"
    return ("Above" if gap > 0 else "Below") + suffix, scenario_dollars(gap, signed=True)


def _earnings_progress(st, original, subject, fixed, updated, elapsed):
    """Compare filed earnings with the saved path before repricing the exit target."""
    record, _, old, end, cases = original
    rows, higher = [], []
    for (multiple, target, growth), (_, _, remaining), (_, current, pace) in zip(
            cases, fixed, updated, strict=True):
        reference, actual, gap = eps_path_gap(old["eps"], subject["eps"], growth, elapsed)
        position, difference = eps_gap_display(gap)
        if (position == "Above path" and pace > growth
                and scenario_dollars(actual) != scenario_dollars(reference)
                and scenario_rate(pace) != scenario_rate(growth)):
            higher.append(_multiple(multiple))
        rows.append((_multiple(multiple), scenario_dollars(reference), scenario_dollars(actual),
                     difference, scenario_dollars(target),
                     scenario_rate(remaining), scenario_dollars(current), scenario_rate(pace)))
    st.markdown(f"**EPS progress against the saved path · {subject['period_end']}**")
    st.caption(f"The reference assumes constant annual growth from the original diluted EPS to the "
               f"saved target for {end}. It is a calculated comparison, separate from your forecasts. "
               f"The gap is filed EPS minus the reference. Both growth rates start from filed EPS and "
               f"cover {record.years - elapsed} remaining fiscal period{'s' if record.years - elapsed > 1 else ''}.")
    columns = ("Exit P/E", "Reference EPS", "Filed EPS", "Gap", "Saved exit EPS", "Still needed / year",
               "Updated exit EPS", "Now needed / year")
    st.html(view._wrap(view._table("EPS progress against the saved path", columns, rows)))
    st.caption(f"The updated target uses the {subject['price_date']} close and time left with the saved "
               "price change and exit multiples. Draft edits are excluded.")
    if higher:
        st.caption(f"At {' and '.join(higher)}, filed EPS was above the reference. The updated target still "
                   "requires faster growth than the original pace. What change in sales, margins or diluted "
                   "shares could support it?")


def _sales_pace_eps(progress, base_eps, filed_eps, remaining):
    """Scale EPS with sales, once from the old filing and independently from the latest one."""
    base, actual = _numbers(base_eps, filed_eps)
    if min(base, actual, progress.prior_usd, progress.current_usd, progress.periods, remaining) <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        ratio = progress.current_usd / progress.prior_usd
        matched = base * ratio
        projected = actual * ratio ** (Decimal(remaining) / progress.periods)
        if max(matched, projected, progress.annual_growth_pct) > Decimal("1e20"):
            return None
        return matched, actual - matched, projected


def _operating_eps_row(ticker, progress, at_sales_pace, filed_eps):
    """Scale the sales comparison by the change in verified operating margin."""
    def display(value):
        return "<0.005%" if value < Decimal("0.005") else view.pct(value, signed=False)

    prior, latest = progress.prior_margin_pct, progress.current_margin_pct
    if prior is None or latest is None or min(prior, latest) <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        at_income_pace = at_sales_pace * latest / prior
        if at_income_pace > Decimal("1e20"):
            return None
        margin = at_income_pace - at_sales_pace
        residual = Decimal(str(filed_eps)) - at_income_pace
        return (ticker, display(prior), display(latest),
                scenario_dollars(at_sales_pace), scenario_dollars(at_income_pace),
                eps_gap_display(margin, path=False)[1], scenario_dollars(filed_eps),
                eps_gap_display(residual, path=False)[1])


def _show_operating_eps(st, rows, *, company_label="Holding"):
    if not rows:
        return
    columns = (company_label, "Earlier margin", "Latest margin", "EPS at sales pace", "EPS at operating income pace",
               "Margin step", "Filed EPS", "Remaining gap")
    st.markdown("**How did operating margins affect the EPS comparison?**")
    st.html(view._wrap(view._table("Filed EPS versus sales and operating income", columns, rows)))
    st.caption("Starting with EPS at the sales pace, multiply by the latest operating margin divided by "
               "the earlier margin. This models EPS moving in proportion to operating income. Both margins "
               "must be positive. The remaining gap to filed diluted EPS can reflect taxes, interest, "
               "share count or other factors. This comparison cannot separate them.")


def show_sales_pace_basis(st, ticker, old, subject, progress, matched, difference, end, *, company_label="Holding"):
    st.caption(f"Filed sales · {view.exact_usd(progress.prior_usd)} for {old['period_end']} to "
               f"{view.exact_usd(progress.current_usd)} for {subject['period_end']}. "
               f"Compound annual growth · {scenario_rate(progress.annual_growth_pct)}.")
    st.caption(f"If diluted EPS had moved in proportion to sales, it would have gone from "
               f"{scenario_dollars(old['eps'])} to {scenario_dollars(matched)}. "
               f"Filed EPS was {scenario_dollars(subject['eps'])}. "
               f"Difference · {eps_gap_display(difference, path=False)[1]}. "
               "Margins, taxes and share count can all affect this difference.")
    if row := _operating_eps_row(ticker, progress, matched, subject["eps"]):
        _show_operating_eps(st, [row], company_label=company_label)
    st.caption(f"Starting again from the latest filed EPS, repeat the annual sales pace through {end} "
               "and keep EPS per dollar of sales constant. Each gap subtracts the target from this scenario.")


def _sales_target_turn(ticker, multiple, projected, saved, timed, updated):
    """Keep scenario EPS fixed while shortening the price horizon, then changing the close."""
    with localcontext() as ctx:
        ctx.prec = 60
        gaps = [eps_gap_display(projected - target, path=False) for target in (saved, timed, updated)]
    first, middle, last = (side for side, _ in gaps)
    if "Near" in (first, last) or first == middle == last:
        return None
    if middle == "Near":
        if first == last:
            return None
        label = "Near after time change · Step uncertain"
    elif first == last:
        label = ("Time cleared, price restored the shortfall" if last == "Below"
                 else "Time created, price cleared the shortfall")
    else:
        step = "Time" if first != middle else "Price"
        label = step + (" created a shortfall" if last == "Below" else " cleared the shortfall")
    return ticker, _multiple(multiple), scenario_dollars(projected), *(text for _, text in gaps), label


def _show_sales_turns(st, rows):
    if not rows:
        return
    columns = ("Holding", "Exit P/E", "Scenario EPS", "Saved gap", "After time", "After price", "What changed")
    st.html(view._wrap(view._table("Time and price changes to the sales scenario gap", columns, rows)))
    st.caption("Keep scenario EPS and the exit date fixed. First shorten the price growth period at the "
               "saved close, then use the latest close. A negative gap means the target exceeds scenario EPS. "
               "Gaps under half a cent cannot identify which step crossed a target.")


def _sales_count_rows(plan, fact, sales, projected, planned_eps, cases):
    """Keep projected sales fixed and insert the saved margin at the inspected diluted count."""
    if not fact or not plan.operating:
        return []
    rows = []
    with localcontext() as ctx:
        ctx.prec = 60
        at_count = sales * 1_000_000 * Decimal(str(plan.margin_pct)) / (100 * Decimal(str(fact.value)))
        if abs(at_count) > Decimal("1e20"):
            return []
        for multiple, target, _ in cases:
            gaps = [eps_gap_display(eps - target, path=False) for eps in (projected, at_count, planned_eps)]
            first, middle, last = (side for side, _ in gaps)
            if "Near" in (first, middle, last):
                step = "Near target"
            elif first == middle == last:
                step = "No crossing"
            elif first == last:
                step = ("Margin creates a shortfall · Count clears it" if first == "Above"
                        else "Margin clears a shortfall · Count restores it")
            else:
                step = "Margin" if first != middle else "Count"
                step += " clears a shortfall" if last == "Above" else " creates a shortfall"
            rows.append((plan.ticker, _multiple(multiple), scenario_dollars(sales), scenario_dollars(target),
                         *(text for _, text in gaps), step))
    return rows


def _show_sales_counts(st, rows, sources, *, scope):
    if not rows:
        return
    title = "EPS gaps at the same sales and different share counts"
    fields = ("Holding", "Exit P/E", "Exit sales ($M)", "Target EPS", "Recent ratio gap",
              "My margin · filed count", "My margin · my count", "What changes the result")
    st.html(view._wrap(view._table(title, fields, rows)))
    st.caption("Each gap is scenario EPS minus the updated target at the same projected sales. Start with the "
               "latest EPS per dollar of sales. Apply your saved earnings margin at the filed diluted count, then "
               "use your saved count. These are scenario changes. A gap under half a cent leaves crossings open.")
    for plan, fact, url in sources:
        st.caption(f"{plan.ticker} · Saved margin {scenario_rate(plan.margin_pct)} · Weighted average diluted "
                   f"shares in millions · Filed {Decimal(str(fact.value)) / 1_000_000:,f} · Saved {plan.shares_m:,}")
        st.link_button(f"{plan.ticker} · Sales scenario share count · 10-K ended {fact.end}", f"{url}#{fact.fact_id}",
                       key=f"hp-sales-count-{scope}-{plan.sec_cik}")


def _show_sales_pace_eps(st, original, subject, progress, timed_cases, latest_cases, *, share_fact=None):
    record, _, old, end, saved_cases = original
    remaining = record.years - progress.periods
    result = _sales_pace_eps(progress, old["eps"], subject["eps"], remaining)
    if not result:
        return
    matched, difference, projected = result
    growth = progress.annual_growth_pct
    rows, crossed, turns = [], [], []
    for (multiple, saved, _), (_, timed, _), (_, updated, required) in zip(
            saved_cases, timed_cases, latest_cases, strict=True):
        if turn := _sales_target_turn(record.ticker, multiple, projected, saved, timed, updated):
            turns.append(turn)
        prior_gap, new_gap = projected - saved, projected - updated
        if prior_gap >= Decimal(".005") and new_gap <= Decimal("-.005"):
            crossed.append(_multiple(multiple))
        rows.append((_multiple(multiple), scenario_dollars(projected), scenario_dollars(saved),
                     eps_gap_display(prior_gap, path=False)[1], scenario_dollars(updated),
                     eps_gap_display(new_gap, path=False)[1], scenario_rate(required - growth, " pp")))
    with st.expander("Would the recent sales pace support my EPS targets?"):
        show_sales_pace_basis(st, record.ticker, old, subject, progress, matched, difference, end)
        columns = ("Exit P/E", "Scenario EPS", "Saved target", "Gap vs saved", "Updated target", "Gap vs updated",
                   "Required EPS growth now − sales pace")
        st.html(view._wrap(view._table("EPS at the recent sales pace", columns, rows)))
        _show_sales_turns(st, turns)
        if share_fact and record.operating:
            try:
                sales, eps, _ = _repeated_sales(progress, remaining, latest_cases, record.operating)
            except ValueError as exc:
                st.caption(str(exc))
            else:
                counts = _sales_count_rows(record, share_fact, sales, projected, eps, latest_cases)
                _show_sales_counts(st, counts, [(record, share_fact, subject["filing_ref"])], scope="company")
        if crossed:
            st.caption(f"At {' and '.join(crossed)}, the scenario exceeded the saved target and falls short "
                       "of the updated target. What would need to change in sales, earnings margin or share count?")


def _sales_revisit(st, original, progress, latest_cases, progress_end):
    """Hold the original operating plan fixed while updating annual sales and then the price path."""
    record, _, old, end, original_cases = original
    if progress is None:
        st.caption("Sales progress unavailable. Each new 10-K must repeat the prior year’s revenue on "
                   "the same basis and other saved figures must agree.")
        return
    revenue, margin, shares = record.operating
    remaining = record.years - progress.periods
    annual = progress.annual_growth_pct
    rows = []

    def add(label, goal, updated=None):
        pace = _annual_pace(goal, progress.prior_usd, record.years)
        rows.append((label, scenario_dollars(goal), scenario_rate(pace) if pace is not None else "—",
                     scenario_rate(annual - pace, " pp") if pace is not None else "—",
                     _sales_growth(goal, progress.current_usd, remaining),
                     scenario_dollars(updated) if updated is not None else "—",
                     _sales_growth(updated, progress.current_usd, remaining)))

    add("My sales assumption", Decimal(str(revenue)))
    if margin > 0:
        try:
            saved, latest = (_operating_requirements(cases, revenue, margin, shares)[2]
                             for cases in (original_cases, latest_cases))
            for prior, current in zip(saved, latest, strict=True):
                add(_multiple(prior[0]), prior[4], current[4])
        except ValueError:
            st.caption("Sales needed at the exit multiples exceed the supported range.")
    change = scenario_rate(progress.growth_pct)
    if progress.periods > 1:
        change += f" total · {scenario_rate(annual)} per year over {progress.periods} fiscal periods"
    st.markdown(f"**Annual sales since saving · Exit {end}**")
    st.caption(f"Reported annual revenue · {view.exact_usd(progress.prior_usd)} for {old['period_end']} "
               f"to {view.exact_usd(progress.current_usd)} for {progress_end} ({change}).")
    if progress.prior_margin_pct is None or progress.current_margin_pct is None:
        st.caption("Operating margin withheld. Check each year’s operating income and the following 10-K’s comparative.")
    else:
        prior, current = progress.prior_margin_pct, progress.current_margin_pct
        st.caption(f"Operating margin · {view.pct(prior, signed=False)} to {view.pct(current, signed=False)} "
                   f"({scenario_rate(current - prior, ' pp')}). This uses reported operating income divided by "
                   "sales. The exit model uses your earnings margin attributable to diluted shares.")
    headers = ("Goal", "Saved exit sales ($M)", "Original pace", "Actual minus pace",
               "Still needed / year", "Updated exit sales ($M)", "Updated pace / year")
    st.html(view._wrap(view._table("Annual sales since saving", headers, rows)))
    st.caption("Pace assumes constant annual growth. The first comparison keeps each exit sales goal fixed. "
               "The last two columns use the latest close and time left with your saved price change, "
               "exit multiples, margin and share count. Your own sales assumption stays fixed.")


def _start_draft(state, fields):
    # A pending number edit can arrive in the same rerun as the click.
    if all(state.get(key) is None for key in fields):
        state.update(fields)


@dataclass(frozen=True)
class _ShareCountCases:
    planned: Decimal
    filed: Decimal
    rows: list[tuple]
    short: list[str]
    clear: list[str]
    requirements: list[tuple]


def _share_count_cases(record, cases, share_fact):
    """Hold exit earnings fixed. The inspected denominator is an alternative, not an exit forecast."""
    revenue, margin, shares = _numbers(*record.operating)
    filed = Decimal(str(share_fact.value))
    rows, short, clear, requirements = [], [], [], []
    with localcontext() as ctx:
        ctx.prec = 60
        earnings = revenue * 1_000_000 * margin / 100
        planned = shares * 1_000_000
        original, alternative = earnings / planned, earnings / filed
        if max(abs(original), abs(alternative)) > Decimal("1e20"):
            return None
        for multiple, required, _ in cases:
            first, prior_gap = eps_gap_display(original - required, path=False)
            second, new_gap = eps_gap_display(alternative - required, path=False)
            if first == "Above" and second == "Below":
                short.append(_multiple(multiple))
            elif first == "Below" and second == "Above":
                clear.append(_multiple(multiple))
            rows.append((_multiple(multiple), scenario_dollars(required), scenario_dollars(original),
                         prior_gap, scenario_dollars(alternative), new_gap))
            sales, rate = _sales_and_margin_targets(required * filed / 1_000_000, revenue, margin)
            requirements.append((_multiple(multiple), view.exact_usd(revenue),
                                 f"{margin.normalize():,f}%".replace("-", "−"),
                                 operating_bound(sales, "$"), operating_bound(rate, suffix="%")))
    return _ShareCountCases(planned, filed, rows, short, clear, requirements)


def _filed_requirements(rows, *, portfolio=False):
    title = "Exit requirements at the filed share count"
    fields = ("Exit P/E", "Plan sales ($M)", "Plan margin", "Sales needed ($M)", "Margin needed")
    if portfolio:
        fields = ("Holding", "10-K end", "Exit", *fields)
    return (f"<strong>{title}</strong>" + view._table(title, fields, rows)
            + "<small>Read the last two columns separately. Sales needed holds your planned earnings margin fixed. "
            "Margin needed holds planned sales fixed. Both minimums round up. At a zero or negative margin, "
            "sales alone cannot reach positive EPS.</small>")


def _share_count_sensitivity(st, record, end, subject, cases, share_fact):
    result = _share_count_cases(record, cases, share_fact)
    if not result:
        st.caption("The diluted share count sensitivity exceeds the supported EPS range.")
        return
    planned, filed = result.planned, result.filed
    with st.expander("Would my plan cover the EPS targets at the latest diluted share count?"):
        st.caption(f"Keep planned sales and earnings margin fixed through {end}. Compare your planned "
                   f"{planned.normalize():,f} diluted shares with the {filed:,f} weighted average reported "
                   f"for the year ended {subject['period_end']}. Holding that count flat is a scenario.")
        fields = ("Exit P/E", "Updated target", "Plan EPS", "Plan gap", "EPS at filed count", "Gap at filed count")
        st.html(view._wrap(view._table("Exit EPS at the latest diluted share count", fields, result.rows)
                           + _filed_requirements(result.requirements)))
        st.caption("Both gaps use the updated EPS requirement at the latest close. "
                   "Differences under half a cent do not count as a change of side.")
        if result.short:
            st.caption(f"At {' and '.join(result.short)}, planned EPS would fall short at the filed count "
                       "after clearing the target at your planned count.")
        if result.clear:
            st.caption(f"At {' and '.join(result.clear)}, planned EPS would clear the target at the filed count "
                       "after falling short at your planned count.")
        st.link_button(f"10-K · Diluted share count · {subject['period_end']}",
                       f"{subject['filing_ref']}#{share_fact.fact_id}")


def _completed_hurdle(st, original, subject, progress, share_fact):
    """Compare actual diluted earnings with the two original scenarios at the exact fiscal end."""
    record, _, old, end, cases = original
    reported = Decimal(str(subject["eps"]))
    with localcontext() as precision:
        precision.prec = 60
        rows = [(_multiple(multiple), scenario_dollars(required), scenario_dollars(reported),
                 scenario_dollars(reported - required, signed=True)) for multiple, required, _ in cases]
    st.markdown(f"**Filed EPS against the saved hurdle · {end}**")
    st.caption(f"Saved {record.saved_at[:10]} using the {old['price_date']} close. Each gap is filed diluted "
               "EPS minus required EPS at the original exit multiple. The new close does not change these "
               "targets. The gaps do not measure your investment return.")
    st.html(view._wrap(view._table("Filed EPS against the saved hurdle",
                                   ("Saved P/E", "Required EPS", "Filed EPS", "Gap"), rows)))
    if not record.operating:
        return
    if not progress:
        st.caption("Sales comparison unavailable. Check the original 10-Ks, their comparatives and other saved sales.")
        return
    revenue, margin, shares = _numbers(*record.operating)
    with localcontext() as precision:
        precision.prec = 60
        target = revenue * 1_000_000
        sales_gap = progress.current_usd - target
        planned = revenue * margin / 100 / shares
        revised = progress.current_usd * margin / 100 / (shares * 1_000_000)
        if abs(revised) > Decimal("1e20"):
            st.caption("The sales effect exceeds the supported range.")
            return
        steps = [("My operating plan", scenario_dollars(planned), "—"),
                 ("Use filed sales only", scenario_dollars(revised), scenario_dollars(revised - planned, signed=True))]
        if share_fact:
            with_shares = progress.current_usd * margin / 100 / Decimal(str(share_fact.value))
            if abs(with_shares) <= Decimal("1e20"):
                steps.append(("Use filed diluted shares", scenario_dollars(with_shares),
                              scenario_dollars(with_shares - revised, signed=True)))
                revised = with_shares
            else:
                share_fact = None
        steps.append(("Remaining difference to filed EPS", scenario_dollars(reported),
                      scenario_dollars(reported - revised, signed=True)))
    st.markdown("**How much of my EPS gap came from sales and share count?**" if share_fact else
                "**How much of my EPS gap came from sales?**")
    st.caption(f"Planned sales {view.exact_usd(target)} · Filed sales {view.exact_usd(progress.current_usd)} · "
               f"Gap {view.exact_usd(sales_gap, signed=True)}.")
    st.html(view._wrap(view._table("Filed EPS against my operating plan", ("Step", "EPS", "Step change"), steps)))
    if share_fact:
        st.caption(f"Weighted average diluted shares · Planned {shares * 1_000_000:,f} · Filed {share_fact.value:,}. "
                   "The share step uses filed sales and your original earnings margin. The remaining difference "
                   "can include a margin change, rounding or other effects.")
        st.link_button(f"10-K · Diluted share count · {end}", f"{subject['filing_ref']}#{share_fact.fact_id}")
    else:
        st.caption("The sales step holds your earnings margin and diluted shares fixed. The remaining difference "
                   "cannot separate a margin change from a share count change or other effects. "
                   "To check for a matching diluted share count, inspect the annual filing in Financials → "
                   "Company operating metrics.")


def _draft_steps(price, eps, close, end, years, saved, draft):
    """Isolate the price path first, then update each case's multiple at the same exit."""
    if saved == draft:
        return []
    # Validate the entire draft before producing any partial attribution.
    final = _at_horizon(price, eps, close, end, years, *draft)[2]
    if draft[0] == saved[0]:
        return [("Use draft assumptions · Draft exit P/E", final)]
    change = f"Draft annual price change · {saved[0]}% → {draft[0]}%"
    if draft[1:] == saved[1:]:
        return [("Use draft assumptions · " + change, final)]
    try:
        price_only = _at_horizon(price, eps, close, end, years, draft[0], *saved[1:])[2]
    except ValueError:
        return [("Use draft assumptions · Combined only", final)]
    return [(change, price_only), ("Draft exit P/E", final)]


def _revisit_path(issuer, original, saves, inventory, subject, check, now):
    split = _iso_date(check.get("last_split"))
    if split and split > _iso_date(original[2]["period_end"]):
        return (), f"Monitor records a split on {split} after the original EPS."
    path, issue = _comparison_path(issuer, original, saves, inventory, subject, now)
    if issue:
        return (), issue
    closes = dict(check["closes"])
    conflicts = disputed_annual_eps(saves[0], saves[1:], inventory, now)
    for context in path:
        row = context["peer_read_through"]["subject"]
        if (row["period_end"], row["accession"]) in conflicts:
            return (), EPS_CONFLICT
        if issue := monitor_price_conflict(row, closes):
            return (), issue
    return path, ""


def _intermediate_cases(record, before, end, cases, subject, remaining):
    """Change the earnings base, then fiscal periods, then time at the original price."""
    earlier = _iso_date(before["price_date"])
    close = _iso_date(subject["price_date"])

    def at(day, periods):
        return _at_horizon(before["price"], subject["eps"], day, end, periods,
                           record.rate, record.low, record.high)[2]

    updated_eps = at(earlier, record.years) if remaining != record.years else cases
    fixed = at(earlier, remaining) if remaining != record.years else updated_eps
    shortened = at(close, remaining) if earlier != close else fixed
    return updated_eps, fixed, shortened


def _revisit(st, issuer, original, saves, inventory, subject, now, inputs, prefix, inspected, check, *, challenges=()):
    record, _, old, end, cases = original
    path, issue = _revisit_path(issuer, original, saves, inventory, subject, check, now)
    if issue:
        st.caption("Saved comparison unavailable. " + issue)
        return
    elapsed = len(path) - 1
    remaining = record.years - elapsed
    progress = (sales_path(path, inventory, saves=saves, now=now, inspected=inspected)
                if elapsed and (remaining > 0 or record.operating) else None)
    shares = None
    if elapsed and record.operating and inspected:
        from src.holdings_drivers import checked_diluted_shares
        shares = checked_diluted_shares(inspected, subject)
    if elapsed > 1:
        st.caption(f"Verified {elapsed} fiscal periods since the original filing. "
                   "The intervening filings below connect the two EPS figures.")
        for context in path[1:-1]:
            row = context["peer_read_through"]["subject"]
            st.markdown(f"[10-K ended {row['period_end']}]({row['filing_ref']}) · "
                        f"Diluted EPS {scenario_dollars(row['eps'])} · Filed {row['filed']}")
    if remaining < 1:
        if remaining == 0 and _iso_date(subject["period_end"]) == end and _utc_timestamp(record.saved_at).date() < end:
            _completed_hurdle(st, original, subject, progress, shares)
        else:
            st.caption("The saved scenario has no remaining fiscal periods.")
        return
    close, earlier = _iso_date(subject["price_date"]), _iso_date(old["price_date"])
    _, rate, low, high = record.inputs
    steps = [("As saved", cases)]
    try:
        updated_eps, fixed, shortened = _intermediate_cases(record, old, end, cases, subject, remaining)
        if elapsed:
            steps.append(("Update reported EPS only", updated_eps))
            label = "One fewer fiscal period" if elapsed == 1 else f"{elapsed} fewer fiscal periods"
            steps.append((label, fixed))
        if earlier != close:
            steps.append(("Shorten price horizon", shortened))
            latest = _at_horizon(subject["price"], subject["eps"], close, end, remaining, rate, low, high)[2]
            steps.append(("Update close", latest))
    except ValueError:
        st.caption("The updated earnings requirement falls outside the supported range.")
        return
    if challenges and earlier < close:
        from src.holdings_valuation_memory import show_challenge_growth

        show_challenge_growth(st, challenges, close, end, cases, shortened, latest)
    if elapsed:
        if _utc_timestamp(record.saved_at).date() >= _iso_date(subject["period_end"]):
            st.caption("Annual progress withheld. The assumptions were saved on or after the fiscal year’s last day.")
        else:
            _earnings_progress(st, original, subject, fixed, steps[-1][1], elapsed)
            if progress:
                _show_sales_pace_eps(st, original, subject, progress, shortened, steps[-1][1], share_fact=shares)
            if record.operating:
                _sales_revisit(st, original, progress, steps[-1][1], subject["period_end"])
                if shares:
                    _share_count_sensitivity(st, record, end, subject, steps[-1][1], shares)
    same_exit = _anniversary(_iso_date(subject["period_end"]), remaining) == end
    if same_exit and all(value is None for value in inputs):
        fields = {prefix + "-years": remaining, prefix + "-rate": float(rate),
                  prefix + "-low": float(low), prefix + "-high": float(high)}
        if record.operating:
            plan = f"{prefix}-{end}"
            fields[plan + "-business"] = True
            for name, value in zip(("revenue", "margin", "shares"), record.operating, strict=True):
                fields[plan + "-" + name] = float(value)
        st.button(f"Start a draft from this version · Keep {end}", key=f"{prefix}-reuse-{record.saved_at}",
                  help="Copy the price change, both exit multiples and any saved operating inputs into the empty form. "
                       "The period count adjusts to preserve the original end date. Saving requires a new review.",
                  on_click=_start_draft, args=(st.session_state, fields))
    draft_steps = []
    if None not in inputs and inputs != (remaining, rate, low, high):
        if inputs[0] == remaining and same_exit:
            try:
                draft_steps = _draft_steps(subject["price"], subject["eps"], close, end, remaining,
                                           (rate, low, high), inputs[1:])
                steps.extend(draft_steps)
            except ValueError:
                pass  # The editable form reports the specific input problem below.
        else:
            st.caption(f"Use the same exit date ({end}) to isolate a change in assumptions.")
    comparable_plan = record.operating if same_exit and inputs[0] == remaining else None
    if len(steps) == 1:
        return comparable_plan
    st.markdown(f"**Change since saving · Exit {end}**")
    st.caption("Each row changes one input or group from the row above. Changes in required annual EPS growth "
               "are in percentage points (pp). Draft rows use the current close and filed EPS.")
    _growth_steps(st, "Change since saving", steps)
    if len(draft_steps) == 2:
        before, after = steps[-3][1], steps[-1][1]
        lower, upper = (scenario_rate(b[2] - a[2], unit=" pp") for a, b in zip(before, after, strict=True))
        st.caption(f"Combined change in required annual EPS growth from both edits · {lower} at the lower P/E "
                   f"and {upper} at the upper P/E. The first draft row keeps your saved multiples fixed.")
    elif draft_steps and inputs[1] != rate and inputs[2:] != (low, high):
        st.caption("The separate price step exceeds the supported range. Only the combined change is shown.")
    return comparable_plan


def _save_controls(st, root, profile, key, snapshot, inputs, storage, prefix, operating):
    choices, revision = storage
    if operating is not None:
        include = st.checkbox("Include sales, margin and diluted shares in this version", key=prefix + "-include",
                              help="Saving an operating plan requires version 2 support to reopen this history.")
        if not include:
            st.caption("Only the horizon, price change and exit multiples will be saved.")
            operating = None
    if any(r.snapshot_sha256 == snapshot["snapshot_sha256"] and r.inputs == inputs and r.operating == operating
           for r in choices):
        st.caption("These assumptions are already saved for this close and filing.")
        return
    stored = st.session_state.get("personal-sec-filings:local")
    monitor = stored[2][1] if stored and len(stored) == 3 and stored[2] else None
    receipt = sha256(repr((inputs, operating, snapshot["snapshot_sha256"], revision, monitor)).encode()).hexdigest()[:24]
    reviewed = st.checkbox("I reviewed the assumptions, filing and close", key=prefix + "-ok-" + receipt)
    if st.button("Save valuation assumptions", disabled=not reviewed, key=prefix + "-save-" + receipt) and reviewed:
        try:
            save_hurdle(root, profile.revision, monitor, revision, key, snapshot, inputs, operating=operating)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify this save. Check your saved assumptions, positions and latest research.")
            return
        st.session_state["hp-saved-hurdle-notice"] = key
        st.rerun()


def _current_subject(issuer, saves, inventory, check, status, as_of, now):
    if status != "Checked":
        return None, "Refresh the filing check in Overview before comparing required earnings."
    _, issue = checked_session_prices(issuer, check, as_of, now)
    if issue or not as_of or as_of > check["close_date"]:
        return None, issue or "Refresh the close to cover the saved position date."
    return _eligible(issuer, saves, check, inventory, now.date(), incomplete=False)


def hurdle_inputs(st, prefix):
    left, right = st.columns(2)
    years = left.number_input("Annual periods from the filing period end", value=None, min_value=1, max_value=10,
                              step=1, key=prefix + "-years")
    rate = right.number_input("Annual price change from the close (%)", value=None, key=prefix + "-rate")
    low = left.number_input("Lower exit P/E (×)", value=None, key=prefix + "-low")
    high = right.number_input("Upper exit P/E (×)", value=None, key=prefix + "-high")
    return years, rate, low, high


def show_required_earnings(st, subject, inputs, now, *, previous=None):
    """Only a verified annual pair or the current filing's own comparative can supply a prior EPS."""
    if None in inputs:
        return
    base, close = _iso_date(subject["period_end"]), _iso_date(subject["price_date"])
    try:
        end, elapsed, cases = required_earnings(subject["price"], subject["eps"], base, close, *inputs,
                                                as_of=now.date())
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.caption(f"Assumed fiscal end {end} · {elapsed:.3f} years from the close · {inputs[0]} annual periods "
               "from reported EPS. The horizon assumes the same fiscal month and day, adjusted for leap years.")
    fields = ("Exit P/E", "Required annual EPS", "Annualized EPS growth")
    rows = [(_multiple(m), scenario_dollars(value), scenario_rate(growth)) for m, value, growth in cases]
    if previous:
        earlier, eps = previous
        fields += ("Last annual EPS growth", "Required minus last")
        with localcontext() as ctx:
            ctx.prec = 60
            actual = 100 * (Decimal(str(subject["eps"])) / Decimal(str(eps)) - 1)
            rows = [(*row, scenario_rate(actual), scenario_rate(case[2] - actual, " pp"))
                    for row, case in zip(rows, cases, strict=True)]
    st.html(view._wrap(view._table("Required annual EPS", fields, rows)))
    st.caption("Required EPS equals the close compounded at your assumed price change, divided by the exit P/E.")
    if previous:
        st.caption(f"Compare each requirement with EPS growth between {earlier} and {base}. A positive gap "
                   "means EPS would have to grow faster or decline more slowly. One year cannot establish "
                   "a sustainable pace.")
    return end, cases


def render_hurdle(st, issuer, *, history, inventories, checks, coverage, now, profile, project_root=None, selection=None):
    key = issuer.ticker, issuer.sec_cik
    if not positions_enabled("local") or profile.unmatched or key not in {p.identity for p in profile.positions}:
        return
    with st.expander(f"What must {issuer.ticker} earn?", key="hp-earnings-hurdle", on_change="rerun") as panel:
        if not panel.open:
            return
        saves, inventory = history.get(key, ()), inventories.get(key)
        original = storage = None
        challenges = ()
        if project_root is not None:
            if st.session_state.pop("hp-saved-hurdle-notice", None) == key:
                st.success("Valuation assumptions saved privately on this Mac.")
            original, storage = _history(st, issuer, saves, project_root, now, selection=selection)
            if original and profile.confirmed:
                from src.holdings_valuation_memory import render_valuation_memory

                challenges = render_valuation_memory(st, project_root, issuer, original, now, saves=saves,
                                                     inventory=inventory, check=checks.get(key, {}),
                                                     status=coverage.get(key), selection=selection)
        check = checks.get(key, {})
        subject, issue = _current_subject(issuer, saves, inventory, check, coverage.get(key), profile.as_of, now)
        if issue:
            st.caption(issue)
            return
        price, eps = subject["price"], subject["eps"]
        base, close = _iso_date(subject["period_end"]), _iso_date(subject["price_date"])
        stamp = key, profile.revision, saves[0]["snapshot_id"], inventory["packet_digest"], price, eps, close
        prefix = "hp-hurdle-" + sha256(repr(stamp).encode()).hexdigest()[:24]
        st.markdown(f"USD close {scenario_dollars(price)} on {close} · Annual diluted EPS {scenario_dollars(eps)} "
                    f"for [{subject['form']} ended {base}]({subject['filing_ref']})")
        st.caption("Enter your assumptions for two exit multiples. The calculation uses annual earnings and "
                   "excludes dividends. Inputs stay in this view unless you confirm and save them. "
                   "These scenarios are independent of analyst estimates.")
        inputs = hurdle_inputs(st, prefix)
        from src.holdings_drivers import checked_annual_drivers
        inspected = checked_annual_drivers(st.session_state, issuer, subject, inventory, profile.revision, now)
        comparable_plan = None
        if original:
            comparable_plan = _revisit(st, issuer, original, saves, inventory, subject, now, inputs, prefix,
                                       inspected, check, challenges=challenges)
        projection = show_required_earnings(st, subject, inputs, now)
        if not projection:
            return
        end, cases = projection
        years, rate, low, high = inputs
        plan_key = f"{prefix}-{end}"
        operating = _operating_test(st, cases, end, plan_key, context=saves[0]["context"], years=years,
                                    saved=comparable_plan, saves=saves, inventory=inventory, now=now, inspected=inspected)
        if storage is not None:
            if st.session_state.get(plan_key + "-business") and operating is None:
                st.caption("Complete the operating inputs or close the test before saving.")
            else:
                _save_controls(st, project_root, profile, key, saves[0], inputs, storage, prefix, operating)
        show_change = not original or original[2]["period_end"] == subject["period_end"]
        if show_change or operating:
            _annual_comparison(st, issuer, saves, inventory, now, coverage[key], end, years, (rate, low, high),
                               cases, operating=operating, inspected=inspected, show_change=show_change, check=check)
