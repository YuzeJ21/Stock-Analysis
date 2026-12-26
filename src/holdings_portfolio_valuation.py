"""Session-only, stock-by-stock sensitivity to annual diluted EPS and changes in P/E."""

from decimal import Decimal, localcontext
from math import isclose, isfinite

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_analytics import analyze_holdings
from src.holdings_concentration import stock_exposure, stock_values, stock_weights
from src.holdings_profile import positions_enabled
from src.holdings_scenarios import (
    _hold, _scenario_key, scenario_concentration, scenario_dollars, scenario_rate, scenario_weight,
)
from src.holdings_valuation_bridge import (
    _consistent_references, _dated, _ordinary_share, _retained, same_eps_split_history,
)
from src.holdings_valuation_monitor import _point
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_filing_context import same_filing_metadata


def _eligible(issuer, saves, check, inventory, today, incomplete):
    """The Monitor close can corroborate a saved annual P/E, never establish one."""
    if (incomplete or not inventory or check.get("filing_status") != "checked"
            or check.get("filing_comparison_incomplete")):
        return None, "Refresh the filing check in Overview."
    if not saves or not (latest := _point(issuer, saves[0], today, inventory)):
        return None, "Refresh financials with industry comparisons."
    day, subject, anchor = latest
    context = saves[0]["context"]
    try:
        if (not 0 <= (today - day).days <= CURRENT_MAX_AGE_DAYS or subject["price_date"] != check["close_date"]
                or not isclose(subject["price"], check["close"], rel_tol=1e-7)):
            return None, "Refresh the valuation and Monitor on the same close."
        if (not _retained(context["filing_inventory"], anchor) or not _retained(inventory, anchor)
                or not _ordinary_share(context, subject) or not _consistent_references(context, subject, anchor)
                or not _dated(context, subject, anchor)):
            return None, "Check the annual filing, share class and closing quote."
        start, end = _iso_date(subject["price_history_first_date"]), _iso_date(subject["period_end"])
        split = subject["last_split"]
        known = check["last_split"]
        if (start > end or (split is not None and not start <= _iso_date(split) <= end)
                or (known is not None and _iso_date(known) > end)
                or (known != split and known is not None and known >= str(start))
                or (known != split and split is not None and split >= check["closes"][0][0])):
            return None, "Check the split history back to the annual period end."
        for old in saves[1:10]:
            earlier = _point(issuer, old, today)
            if not earlier:
                continue
            prior_day, prior, filing = earlier
            same_basis = (same_filing_metadata(filing, anchor) and prior["eps"] == subject["eps"]
                          and prior["period_start"] == subject["period_start"])
            if (prior_day > day or (prior_day == day and (not same_basis or prior["price"] != subject["price"]))
                    or (filing["accession"] == anchor["accession"] and not same_basis)):
                return None, "Resolve inconsistent saved closes or annual earnings."
            # A legacy close may lack coverage. A documented split after this EPS
            # period contradicts the current share basis even on a different day.
            if ((prior_day == day and not same_eps_split_history(prior, subject))
                    or (same_basis and prior.get("last_split") is not None
                        and _iso_date(prior["last_split"]) > end)):
                return None, f"Check split history across saves for {prior_day}."
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None, "Refresh the filing, industry comparison and split history."
    return subject, ""


def _numbers(*values):
    if any(type(v) not in (int, float) or abs(v) > 1e20 or not isfinite(v) for v in values):
        raise ValueError("Use finite numbers in the supported range.")
    return tuple(Decimal(str(v)) for v in values)


def _new_multiple(price, eps, turns):
    if min(price, eps) <= 0:
        raise ValueError("The starting price and annual EPS must be positive.")
    multiple = price / eps + turns
    if not 0 < multiple <= 1e6:
        raise ValueError("Use a positive P/E up to 1,000,000×.")
    return multiple


def _multiple(value):
    if 0 < value <= Decimal("0.005"):
        return f"{Decimal(str(value)).normalize():.4g}×"
    return f"{value:,.2f}×"


def _flat_price(price, eps, turns):
    """Solve for EPS at the unchanged close, independently of any growth assumption."""
    with localcontext() as ctx:
        ctx.prec = 128
        price, eps, turns = _numbers(price, eps, turns)
        multiple = _new_multiple(price, eps, turns)
        required = price / multiple
        change = -100 * turns / multiple if turns else Decimal(0)
        if required > 1e20 or abs(change) > 1e20:
            return "Flat price calculation outside the supported range."
        amount = f"${required:,.4f}" if required >= Decimal(".0001") else f"${required:.4g}"
        return f"Flat price at {_multiple(multiple)} · annual EPS {amount} ({scenario_rate(change)})."


def _effects(price, shares, eps, growth, turns):
    """Apply EPS first at constant P/E. Apply the multiple change to that new EPS."""
    with localcontext() as ctx:
        ctx.prec = 128
        price, shares, eps, growth, turns = _numbers(price, shares, eps, growth, turns)
        if shares <= 0 or growth <= -100:
            raise ValueError("Shares and EPS must remain positive.")
        multiple = _new_multiple(price, eps, turns)
        adjusted = eps * (1 + growth / 100)
        if not 0 < adjusted <= 1e20:
            raise ValueError("Use positive EPS within the supported range.")
        before = price * shares
        earnings = before * growth / 100
        multiple_effect = adjusted * turns * shares
        change = earnings + multiple_effect
        value = before + change
        if not 0 < value / shares <= 1e20:
            raise ValueError("The implied price is outside the supported range.")
        return dict(eps=adjusted, multiple=multiple, before=before, earnings=earnings, pe=multiple_effect,
                    change=change, value=value, price=value / shares)


def _break_even(cases, confirmed):
    """At fixed shares and new multiples, uniform EPS growth scales the entire basket."""
    with localcontext() as ctx:
        ctx.prec = 128
        before = sum(row["before"] for row in cases)
        after = sum(row["value"] for row in cases)
        delta = after - before
        required = -100 * delta / after
        if (abs(required) > 1e20 or any(max(r["eps"], r["price"]) * before / after > 1e20 for r in cases)):
            return view._wrap("<small>Portfolio break-even is outside the supported range.</small>")
        title = "Portfolio break-even" if confirmed else "Provisional estimates · Portfolio break-even"
        cards = (view._card("Value after P/E changes", scenario_dollars(after), "From " + scenario_dollars(before)),
                 view._card("P/E effect", scenario_dollars(delta, signed=True), scenario_rate(100 * delta / before)),
                 view._card("EPS change to break even", scenario_rate(required), "Same rate for every stock"))
        note = ("This calculation applies only your P/E changes at fixed shares. The break-even rate is the "
                "common change in annual diluted EPS that restores the starting stock value. "
                "Your individual EPS assumptions apply separately to the combined scenario.")
        return view._wrap(f'<h4>{title}</h4><div class="hp-cards">' + "".join(cards) + f"</div><small>{note}</small>")


def _output(cases, complete, confirmed, limits):
    with localcontext() as ctx:
        ctx.prec = 128
        totals = {key: sum(row[key] for row in cases.values())
                  for key in ("before", "earnings", "pe", "change", "value")}
        scope = "Portfolio scenario" if complete else "Covered stocks only"
        label = scope if confirmed else f"Provisional estimates · {scope}"
        cards = [view._card("Hypothetical value", scenario_dollars(totals["value"]),
                            "From " + scenario_dollars(totals["before"])),
                 view._card("Combined change", scenario_dollars(totals["change"], signed=True), "USD · fixed shares")]
        if complete:
            cards.append(view._card("Price return", scenario_rate(100 * totals["change"] / totals["before"]), "Stocks only"))
        columns = ("Holding", "New EPS", "New P/E", "New price", "EPS effect", "P/E effect", "Change", "New value")
        rows = [(ticker, scenario_dollars(row["eps"]), _multiple(row["multiple"]), scenario_dollars(row["price"]),
                 scenario_dollars(row["earnings"], signed=True), scenario_dollars(row["pe"], signed=True),
                 scenario_dollars(row["change"], signed=True), scenario_dollars(row["value"])) for ticker, row in cases.items()]
        if len(rows) > 1:
            rows.append(("Combined", "—", "—", "—", scenario_dollars(totals["earnings"], signed=True),
                         scenario_dollars(totals["pe"], signed=True), scenario_dollars(totals["change"], signed=True),
                         scenario_dollars(totals["value"])))
        note = ""
        if complete:
            columns += ("Impact",)
            changes = [row["change"] for row in cases.values()]
            if len(cases) > 1:
                changes.append(totals["change"])
            rows = [r + (scenario_rate(100 * delta / totals["before"], unit=" pp"),)
                    for r, delta in zip(rows, changes, strict=True)]
            note = ("<small>Impact is the holding's change divided by the starting value of all stocks. "
                    "Contributions add to the price return before rounding.</small>")
            note += scenario_concentration({k: row["before"] for k, row in cases.items()},
                                           {k: row["value"] for k, row in cases.items()}, confirmed, limits)
        return view._wrap(f'<h4>{label}</h4><div class="hp-cards">' + "".join(cards) + "</div>"
                          + view._table("Hypothetical annual EPS and P/E", columns, rows) + note)


def render_portfolio_valuation(st, issuers, profile, checks, history, *, inventories, coverage, today, profile_key,
                               limits=None):
    if (not positions_enabled(profile_key) or profile.unmatched or len(issuers) < 2 or history is None
            or [(i.ticker, i.sec_cik) for i in issuers] != [p.identity for p in profile.positions]):
        return
    with st.expander("Portfolio valuation sensitivity", key="hp-portfolio-valuation", on_change="rerun") as panel:
        if not panel.open:
            return
        result = analyze_holdings(profile.positions, checks, today=today, positions_as_of=profile.as_of)
        if reason := _hold(result):
            st.caption(reason)
            return
        eligible, missing, versions = [], [], []
        for issuer, position, row in zip(issuers, profile.positions, result["positions"], strict=True):
            key = position.identity
            status = coverage.get(key, "Check needed")
            if status != "Checked":
                missing.append(f"{issuer.ticker} · {status} · Refresh the SEC check in Overview.")
                continue
            saves = history.get(key, ())
            inventory = inventories.get(key)
            subject, reason = _eligible(issuer, saves, checks[key], inventory, today, incomplete=False)
            if subject is None:
                missing.append(f"{issuer.ticker} · {reason}")
                continue
            eligible.append((row, subject))
            versions.append((key, saves[0]["snapshot_id"], inventory["packet_digest"]))
        weights = stock_weights(result)
        _, covered_weight = stock_exposure(stock_values(result["positions"]), (row["ticker"] for row, _ in eligible))
        label = "" if profile.confirmed else "Provisional estimates · "
        st.caption(f"{label}{len(eligible)} of {len(issuers)} stocks covered · {scenario_weight(covered_weight)} of all stock value "
                   f"at {result['as_of']} USD closes. Cash is excluded.")
        for note in missing:
            st.caption(note)
        if not eligible:
            return
        if missing:
            st.caption("Only covered stocks enter the subtotal. Portfolio value and return are withheld.")
        st.caption("Enter your hypothetical changes for each covered holding, including 0 to leave a figure unchanged. "
                   "A P/E change of −3 takes 30× to 27×. The EPS effect uses the original multiple. The P/E effect "
                   "uses the changed EPS. These assumptions stay in this session only.")
        prefix = "hp-val-" + _scenario_key(result, profile.confirmed, (profile.revision, versions))
        if not missing:
            st.caption("Enter all P/E changes to see the portfolio break-even rate. You can leave EPS changes blank.")
        keys, cases, pe_only, errors = [], {}, [], []
        for row, sub in eligible:
            name = row["ticker"]
            keys.extend((f"{prefix}-{name}-eps", f"{prefix}-{name}-pe"))
            left, middle, right = st.columns([2, 1, 1])
            left.markdown(f"**{name}** · {scenario_dollars(row['close'])} · {scenario_weight(weights[name])}  \n"
                          f"Annual EPS {scenario_dollars(sub['eps'])} · {_multiple(sub['multiple'])} · "
                          f"[{sub['form']} for {sub['period_end']}]({sub['filing_ref']})")
            growth = middle.number_input(f"{name} EPS change (%)", value=None, key=keys[-2])
            turns = right.number_input(f"{name} P/E change (×)", value=None, key=keys[-1])
            if turns is None:
                continue
            try:
                left.caption(_flat_price(row["close"], sub["eps"], turns))
                if not missing:
                    pe_only.append(_effects(row["close"], row["shares"], sub["eps"], 0, turns))
                if growth is not None:
                    cases[name] = _effects(row["close"], row["shares"], sub["eps"], growth, turns)
            except ValueError as exc:
                errors.append(f"{name} · {exc}")

        st.button("Clear valuation changes", key=prefix + "-clear",
                  on_click=st.session_state.update, args=(dict.fromkeys(keys),))
        for message in errors:
            st.warning(message)
        if len(pe_only) == len(issuers):
            st.html(_break_even(pe_only, profile.confirmed))
        if len(cases) == len(eligible):
            st.html(_output(cases, not missing, profile.confirmed, limits))
