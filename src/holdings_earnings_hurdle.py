"""Reverse owner assumptions into required diluted earnings and revisit a confirmed scenario."""
from calendar import monthrange
from decimal import Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import checked_session_prices
from src.holdings_hurdle_store import save_hurdle, saved_hurdles
from src.holdings_portfolio_valuation import _eligible, _multiple, _numbers
from src.holdings_profile import positions_enabled
from src.holdings_scenarios import scenario_dollars, scenario_rate
from src.holdings_valuation import _annual
from src.holdings_valuation_bridge import (
    _consistent_references, _dated, _ordinary_share, _retained, annual_pair_conflict, compare_annual_pe,
    same_eps_split_history,
)
from src.holdings_valuation_monitor import _filing_change, _monitor_data, _point
from src.online_filing_context import same_filing_metadata
from src.online_research_context_store import _timestamp


def _anniversary(day, years):
    year = day.year + years
    return day.replace(year=year, day=min(day.day, monthrange(year, day.month)[1]))


def required_earnings(price, eps, base, close, years, rate, low, high):
    """Price compounds over elapsed years. EPS compounds over full fiscal periods from the filed base."""
    if type(years) is not int or not 1 <= years <= 10:
        raise ValueError("Choose 1 to 10 annual periods.")
    end = _anniversary(base, years)
    if not base <= close < end:
        raise ValueError("Choose a fiscal horizon after the saved close.")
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


def _annual_comparison(st, issuer, saves, inventory, today, status, end, years, assumptions, cases):
    if len(saves) < 2:
        return
    _, points = _monitor_data(issuer, saves, today=today, inventory=inventory)
    pair, problem = _filing_change(points, inventory, status)
    if not pair:
        if problem:
            st.caption("Earlier earnings requirements unavailable. " + problem)
        return
    old, new, _ = pair
    if any(context["price_context"]["close"] != old["price"] for row, _, context in points
           if row["price_date"] == old["price_date"]):
        st.caption("Check the earlier closing quote before comparing earnings requirements.")
        return
    rate, low, high = assumptions
    earlier, latest = _iso_date(old["price_date"]), _iso_date(new["price_date"])

    def scenario(eps, close, periods):
        return _at_horizon(old["price"], eps, close, end, periods, rate, low, high)[2]

    try:
        steps = (("Before filing", scenario(old["eps"], earlier, years + 1)),
                 ("Use new EPS and remaining periods", scenario(new["eps"], earlier, years)),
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
               "The first update keeps the old earnings requirement fixed, then the remaining price horizon "
               "and the new close change it separately.")
    columns = ("Step", f"EPS at {_multiple(low)}", f"Growth at {_multiple(low)}",
               f"EPS at {_multiple(high)}", f"Growth at {_multiple(high)}")
    rows = [(label, *(cell for _, eps, growth in pair_cases
                      for cell in (scenario_dollars(eps), scenario_rate(growth)))) for label, pair_cases in steps]
    st.html(view._wrap(view._table("Required growth across annual filings", columns, rows)))


def _operating_requirements(cases, revenue, margin, shares):
    """Revenue and the diluted share count are both in millions. EPS is USD per share."""
    revenue, margin, shares = _numbers(revenue, margin, shares)
    if revenue <= 0 or shares <= 0:
        raise ValueError("Enter positive annual revenue and a positive weighted average diluted share count.")
    with localcontext() as context:
        context.prec = 60
        earnings = revenue * margin / 100
        eps = earnings / shares
        rows = []
        for multiple, required, _ in cases:
            needed = required * shares
            at_margin = needed * 100 / margin if margin > 0 else None
            at_revenue = needed * 100 / revenue
            if any(abs(v) > Decimal("1e20") for v in (earnings, eps, needed, at_revenue, at_margin or 0)):
                raise ValueError("These assumptions put the operating comparison outside the supported range.")
            rows.append((multiple, required, eps - required, needed, at_margin, at_revenue))
        return earnings, eps, rows


def _sales_base(context):
    """Use only the corroborated full-year sales from this EPS observation's own 10-K."""
    try:
        subject = context["peer_read_through"]["subject"]
        annual = _annual(context, _utc_timestamp(context["observed_at"]))
        if (not annual or annual.currency != "USD" or annual.form != "10-K"
                or (annual.form, annual.accession, annual.filed, annual.start, annual.end, annual.source_url)
                != (subject["form"], subject["accession"], subject["filed"], subject["period_start"],
                    subject["period_end"], subject["filing_ref"])):
            return None
        amount, = _numbers(annual.facts["revenue"].value)
        return amount if amount > 0 else None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, IndexError):
        return None


def _sales_growth(sales_millions, base_usd, years):
    if sales_millions is None:
        return "—"
    with localcontext() as ctx:
        ctx.prec = 60
        ratio = Decimal(str(sales_millions)) * 1_000_000 / base_usd
        growth = 100 * (ratio ** (Decimal(1) / years) - 1)
        return scenario_rate(growth) if -100 < growth <= Decimal("1e20") else "Outside supported range"


def _operating_test(st, cases, end, key, *, context, years, historical=False):
    label = "Test the saved requirement against new business assumptions" if historical else "Test sales, margin and dilution"
    if not st.checkbox(label, key=key + "-business"):
        return
    st.caption(f"Your assumptions for the year ending {end}. Use earnings attributable to the diluted shares "
               "divided by revenue for the margin. Use the company’s weighted average diluted shares on the "
               "same split basis as the EPS requirement. This test stays in the session.")
    a, b, c = st.columns(3)
    revenue = a.number_input("Annual revenue (USD millions)", value=None, key=key + "-revenue")
    margin = b.number_input("Earnings margin (%)", value=None, key=key + "-margin")
    shares = c.number_input("Diluted shares (millions)", value=None, key=key + "-shares")
    if None in (revenue, margin, shares):
        return
    try:
        earnings, eps, rows = _operating_requirements(cases, revenue, margin, shares)
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.text(f"My operating assumptions imply {scenario_dollars(earnings)} million in earnings "
            f"and {scenario_dollars(eps)} per diluted share.", width="stretch")
    base = _sales_base(context)
    if base is not None:
        start = context["peer_read_through"]["subject"]["period_end"]
        periods = "1 fiscal period" if years == 1 else f"{years} fiscal periods"
        st.caption(f"Filed annual revenue · {view.exact_usd(base)} USD for the 10-K ended {start}. "
                   f"Your sales assumption implies {_sales_growth(revenue, base, years)} per year "
                   f"over {periods}. The table uses the same base for sales required at your margin.")
    else:
        st.caption("Sales growth unavailable. A positive USD revenue figure must match the EPS filing and fiscal dates.")
    table = []
    for multiple, required, gap, needed, sales, rate in rows:
        table.append((_multiple(multiple), scenario_dollars(required), scenario_dollars(gap, signed=True),
                      scenario_dollars(needed), scenario_dollars(sales) if sales is not None else "—",
                      "<0.005%" if rate < Decimal(".005") else view.pct(rate, signed=False)))
        if base is not None:
            table[-1] += (_sales_growth(sales, base, years),)
    columns = ("Exit P/E", "Required EPS", "My EPS − required", "Earnings needed ($M)",
               "Sales at my margin ($M)", "Margin at my sales")
    if base is not None:
        columns += ("Annual sales growth at my margin",)
    st.html(view._wrap(view._table("Operating requirements at exit", columns, table)))
    st.caption("Each row holds the diluted share count fixed. Required sales and required margin are separate ways to "
               "reach the required EPS. A positive gap means your assumed EPS exceeds that requirement.")
    if margin <= 0:
        st.caption("No positive sales amount can deliver positive earnings at a zero or negative margin.")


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


def _history(st, issuer, saves, root, now):
    key = issuer.ticker, issuer.sec_cik
    try:
        rows, revision = saved_hurdles(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify saved valuation assumptions. New calculations remain available without saving.")
        return None, None
    choices = [r for r in reversed(rows) if r.identity == key and _utc_timestamp(r.saved_at) <= now]
    if not choices:
        return None, (choices, revision)
    option = st.selectbox("My saved assumptions", range(len(choices)),
                          format_func=lambda i: f"Version {len(choices) - i} · {choices[i].saved_at[:19]} UTC",
                          key=f"hp-saved-hurdle-{key[0]}-{key[1]}-{choices[0].snapshot_id}-{len(choices)}")
    record = choices[option]
    st.text(f"{record.years} annual periods · Price change {record.rate:+}% per year · "
            f"Exit P/E {record.low}× and {record.high}×")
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
        _operating_test(st, cases, end, f"hp-original-plan-{record.snapshot_id}-{record.saved_at}",
                        context=before, years=record.years, historical=True)
    else:
        st.caption("The exact original research save could not be verified. The assumptions remain on file.")
    return original, (choices, revision)


def _comparison_issue(issuer, original, saves, inventory, subject, now):
    record, before, old, end, _ = original
    after = saves[0]["context"]
    prior = before["filing_inventory"]["latest"]["annual"]
    latest = after["filing_inventory"]["latest"]["annual"]
    if (not _timestamp(after["observed_at"]) <= _timestamp(saves[0]["saved_at"]) <= now
            or subject["price_date"] < old["price_date"]):
        return "Check the order of the saved research and closing prices."
    if _iso_date(subject["price_date"]) >= end:
        return "The original exit date has passed."
    if not _retained(inventory, prior):
        return "The original filing changed or is missing from the latest check."
    if old["period_end"] == subject["period_end"]:
        if (not same_filing_metadata(prior, latest) or old["period_start"] != subject["period_start"]
                or old["eps"] != subject["eps"] or not same_eps_split_history(old, subject)
                or (old["price_date"] == subject["price_date"] and old["price"] != subject["price"])):
            return "Check closing prices, annual earnings and split history on the original basis."
    else:
        if _utc_timestamp(record.saved_at) >= _utc_timestamp(latest["accepted_at"]):
            return "The assumptions were recorded after the later filing became available."
        if problem := compare_annual_pe(before, after, inventory).reason:
            return problem
    points = []
    for save in saves[1:]:
        if save["snapshot_id"] == record.snapshot_id:
            continue
        if point := _point(issuer, save, now.date()):
            _, other, anchor = point
            if (other["price_date"] in {old["price_date"], subject["price_date"]}
                    and save["context"]["price_context"]["close"] != other["price"]):
                return "Check the original and current closing quotes."
            points.append((other, anchor, save["context"]))
    return annual_pair_conflict(before, after, points)


def _start_draft(state, fields):
    # A pending number edit can arrive in the same rerun as the click.
    if all(state.get(key) is None for key in fields):
        state.update(fields)


def _revisit(st, issuer, original, saves, inventory, subject, now, inputs, prefix):
    record, _, old, end, cases = original
    same_year = old["period_end"] == subject["period_end"]
    remaining = record.years if same_year else record.years - 1
    if issue := _comparison_issue(issuer, original, saves, inventory, subject, now):
        st.caption("Saved comparison unavailable. " + issue)
        return
    if remaining < 1:
        st.caption("The saved scenario has no remaining fiscal periods.")
        return
    close, earlier = _iso_date(subject["price_date"]), _iso_date(old["price_date"])
    years, rate, low, high = record.inputs
    steps = [("As saved", cases)]

    def add(label, price, eps, day, periods, assumptions=(rate, low, high)):
        steps.append((label, _at_horizon(price, eps, day, end, periods, *assumptions)[2]))

    try:
        if not same_year:
            add("Update reported EPS only", old["price"], subject["eps"], earlier, years)
            add("One fewer fiscal period", old["price"], subject["eps"], earlier, remaining)
        if earlier != close:
            add("Shorten price horizon", old["price"], subject["eps"], close, remaining)
            add("Update close", subject["price"], subject["eps"], close, remaining)
    except ValueError:
        st.caption("The updated earnings requirement falls outside the supported range.")
        return
    same_exit = _anniversary(_iso_date(subject["period_end"]), remaining) == end
    if same_exit and all(value is None for value in inputs):
        fields = {prefix + "-years": remaining, prefix + "-rate": float(rate),
                  prefix + "-low": float(low), prefix + "-high": float(high)}
        st.button(f"Start a draft from this version · Keep {end}", key=f"{prefix}-reuse-{record.saved_at}",
                  help="Copy the price change and both exit multiples into the empty form for this close. "
                       "The period count adjusts to preserve the original end date. Saving requires a new review.",
                  on_click=_start_draft, args=(st.session_state, fields))
    if None not in inputs and inputs != (remaining, rate, low, high):
        if inputs[0] == remaining and same_exit:
            try:
                add("Use draft assumptions", subject["price"], subject["eps"], close, remaining, inputs[1:])
            except ValueError:
                pass  # The editable form reports the specific input problem below.
        else:
            st.caption(f"Use the same exit date ({end}) to isolate a change in assumptions.")
    if len(steps) == 1:
        return
    st.markdown(f"**Change since saving · Exit {end}**")
    st.caption("Each row changes one input or group from the row above. Changes in required annual EPS growth "
               "are in percentage points (pp). Only the final draft row, when present, uses new assumptions.")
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
    st.html(view._wrap(view._table("Change since saving", fields, rows)))


def _save_controls(st, root, profile, key, snapshot, inputs, storage, prefix):
    choices, revision = storage
    if any(r.snapshot_sha256 == snapshot["snapshot_sha256"] and r.inputs == inputs for r in choices):
        st.caption("These assumptions are already saved for this close and filing.")
        return
    stored = st.session_state.get("personal-sec-filings:local")
    monitor = stored[2][1] if stored and len(stored) == 3 and stored[2] else None
    receipt = sha256(repr((inputs, snapshot["snapshot_sha256"], revision, monitor)).encode()).hexdigest()[:24]
    reviewed = st.checkbox("I reviewed the assumptions, filing and close", key=prefix + "-ok-" + receipt)
    if st.button("Save valuation assumptions", disabled=not reviewed, key=prefix + "-save-" + receipt) and reviewed:
        try:
            save_hurdle(root, profile.revision, monitor, revision, key, snapshot, inputs)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify this save. Check your saved assumptions, positions and latest research.")
            return
        st.session_state["hp-saved-hurdle-notice"] = key
        st.rerun()


def render_hurdle(st, issuer, *, history, inventories, checks, coverage, now, profile, project_root=None):
    key = issuer.ticker, issuer.sec_cik
    if not positions_enabled("local") or profile.unmatched or key not in {p.identity for p in profile.positions}:
        return
    with st.expander(f"What must {issuer.ticker} earn?", key="hp-earnings-hurdle", on_change="rerun") as panel:
        if not panel.open:
            return
        saves, inventory = history.get(key, ()), inventories.get(key)
        original = storage = None
        if project_root is not None:
            if st.session_state.pop("hp-saved-hurdle-notice", None) == key:
                st.success("Valuation assumptions saved privately on this Mac.")
            original, storage = _history(st, issuer, saves, project_root, now)
        if coverage.get(key) != "Checked":
            st.caption("Refresh the filing check in Overview before comparing required earnings.")
            return
        check = checks.get(key, {})
        _, issue = checked_session_prices(issuer, check, profile.as_of, now)
        if issue or not profile.as_of or profile.as_of > check["close_date"]:
            st.caption(issue or "Refresh the close to cover the saved position date.")
            return
        subject, issue = _eligible(issuer, saves, check, inventory, now.date(), incomplete=False)
        if issue:
            st.caption(issue)
            return
        price, eps = subject["price"], subject["eps"]
        if price != check["close"] or price != saves[0]["context"]["price_context"]["close"]:
            st.caption("Refresh the valuation and Monitor to resolve different closing prices.")
            return
        base, close = _iso_date(subject["period_end"]), _iso_date(subject["price_date"])
        stamp = key, profile.revision, saves[0]["snapshot_id"], inventory["packet_digest"], price, eps, close
        prefix = "hp-hurdle-" + sha256(repr(stamp).encode()).hexdigest()[:24]
        st.markdown(f"USD close {scenario_dollars(price)} on {close} · Annual diluted EPS {scenario_dollars(eps)} "
                    f"for [{subject['form']} ended {base}]({subject['filing_ref']})")
        st.caption("Enter your assumptions for two exit multiples. The calculation uses annual earnings and "
                   "excludes dividends. Inputs stay in this view unless you confirm and save them. "
                   "These scenarios are independent of analyst estimates.")
        left, right = st.columns(2)
        years = left.number_input("Annual periods from the filing period end", value=None, min_value=1, max_value=10,
                                  step=1, key=prefix + "-years")
        rate = right.number_input("Annual price change from the close (%)", value=None, key=prefix + "-rate")
        low = left.number_input("Lower exit P/E (×)", value=None, key=prefix + "-low")
        high = right.number_input("Upper exit P/E (×)", value=None, key=prefix + "-high")
        inputs = years, rate, low, high
        if original:
            _revisit(st, issuer, original, saves, inventory, subject, now, inputs, prefix)
        if None in (years, rate, low, high):
            return
        try:
            end, elapsed, cases = required_earnings(price, eps, base, close, years, rate, low, high)
        except ValueError as exc:
            st.warning(str(exc))
            return
        st.caption(f"Assumed fiscal end {end} · {elapsed:.3f} years from the close · {years} annual periods "
                   "from reported EPS. The horizon assumes the same fiscal month and day, adjusted for leap years.")
        rows = [(_multiple(m), scenario_dollars(value), scenario_rate(growth)) for m, value, growth in cases]
        st.html(view._wrap(view._table("Required annual EPS",
                                       ("Exit P/E", "Required annual EPS", "Annualized EPS growth"), rows)))
        st.caption("Required EPS equals the close compounded at your assumed price change, divided by the exit P/E.")
        _operating_test(st, cases, end, f"{prefix}-{end}", context=saves[0]["context"], years=years)
        if storage is not None:
            _save_controls(st, project_root, profile, key, saves[0], inputs, storage, prefix)
        if not original or original[2]["period_end"] == subject["period_end"]:
            _annual_comparison(st, issuer, saves, inventory, now.date(), coverage[key], end, years, (rate, low, high), cases)
