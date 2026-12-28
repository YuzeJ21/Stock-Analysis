"""Compare verified annual P/E across distinct saved closing dates, one issuer at a time."""

from datetime import datetime, time, timezone
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_alert_rules import validate
from src.holdings_events import _MARKET
from src.holdings_sessions import close_time
from src.holdings_valuation import EPS_CONFLICT, valuation_row
from src.holdings_valuation_bridge import (
    _consistent_references, _dated, _ordinary_share, _retained, annual_pair_conflict, compare_saved_annual_pe,
    closing_price_conflict, fixed_price_eps, monitor_closes, monitor_price_conflict, monitor_split_conflict,
    same_eps_split_history, saved_before_acceptance,
)
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_filing_context import same_filing_metadata, validated_filing_inventory
from src.verified_workbench_evidence import _private_evidence_available


_NEED_PRIOR = "Need an earlier close on the same EPS"


def _point(issuer, save, today, inventory=None):
    return _point_review(issuer, save, today, inventory)[0]


def _point_review(issuer, save, today, inventory, history=()):
    row = valuation_row(issuer, save, profile_key="local", today=today, inventory=inventory, history=history)
    disputes = row.get("eps_conflicts", frozenset())
    if not row["peer"]:
        return None, disputes
    context, subject = save["context"], row["peer"]["subject"]
    filing = context["filing_inventory"]["latest"]["annual"]
    if not filing or filing["amendment"] or subject["accession"] != filing["accession"]:
        return None, disputes
    return (_iso_date(subject["price_date"]), subject, filing), disputes


def _monitor_row(issuer, saves, *, today, inventory):
    return _monitor_data(issuer, saves, today=today, inventory=inventory)[0]


def _monitor_data(issuer, saves, *, today, inventory, check=None, prices=None):
    """Verify each save once, keeping annual changes out of the price-only range."""
    result = {"Company": issuer.ticker, "Latest close": "—", "Annual P/E": "—", "Change vs prior": "—",
              "Earlier P/E": "—", "Earlier closes": "—", "Review": "Save industry comparisons"}
    if not saves:
        return result, []
    cutoff = min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
    if inventory is not None and not validated_filing_inventory(
        inventory, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=cutoff, allow_historical=True
    ):
        return dict(result, Review="Check filing evidence"), []
    latest, disputes = _point_review(issuer, saves[0], today, inventory, saves)
    if not latest:
        return dict(result, Review=EPS_CONFLICT if disputes else "Refresh filings and industry comparisons"), []
    day, subject, filing = latest
    if (today - day).days > CURRENT_MAX_AGE_DAYS:
        return dict(result, Review=f"Refresh stale close · {day}"), []
    if issue := (closing_price_conflict(subject, saves[0]["context"]) or monitor_split_conflict(subject, subject, check)
                 or monitor_price_conflict(subject, prices)):
        return dict(result, Review=issue), []
    points = [(subject, filing, saves[0])]
    multiple = subject["multiple"]
    closes = {day: multiple}
    quotes = {day: subject["price"]}
    split_gap = False
    quote_conflicts = set()
    monitor_conflicts = {}
    conflicts = set()
    for save in saves[1:10]:
        candidate, prior_disputes = _point_review(issuer, save, today, None)
        if prior_disputes & disputes or (candidate and (candidate[1]["period_end"], candidate[1]["accession"]) in disputes):
            result.update({"Latest close": str(day), "Annual P/E": f"{multiple:.2f}×"})
            return dict(result, Review=EPS_CONFLICT), []
        if not candidate:
            continue
        earlier, other, anchor = candidate
        if earlier > day:
            return dict(result, Review="Latest save has an older close"), []
        points.append((other, anchor, save))
        if (not same_filing_metadata(filing, anchor) or subject["eps"] != other["eps"]
                or subject["period_start"] != other["period_start"]):
            if filing["accession"] == anchor["accession"]:
                conflicts.add(earlier)
            continue
        if earlier in closes and (closes[earlier] != other["multiple"] or quotes[earlier] != other["price"]):
            return dict(result, Review=f"Conflicting closes · {earlier}"), []
        if closing_price_conflict(other, save["context"]):
            quote_conflicts.add(earlier)
        if issue := monitor_price_conflict(other, prices):
            monitor_conflicts[earlier] = issue
        if not same_eps_split_history(other, subject):
            split_gap = True
        closes[earlier] = other["multiple"]
        quotes[earlier] = other["price"]

    if day in conflicts:
        return dict(result, Review=f"Conflicting annual figures · {day}"), []
    if day in quote_conflicts:
        return dict(result, Review=f"Conflicting closing prices for {day}"), []
    del closes[day]
    result.update({"Latest close": str(day), "Annual P/E": f"{multiple:.2f}×"})
    # Use trading dates, since older quotes can be saved after newer ones.
    if conflicts and (not closes or max(conflicts) >= min(closes)):
        return dict(result, Review=f"Conflicting annual figures · {max(conflicts)}"), []
    if quote_conflicts:
        return dict(result, Review=f"Conflicting closing prices for {max(quote_conflicts)}"), []
    if monitor_conflicts:
        # The range includes this quote. A separately selected filing interval may not.
        return dict(result, Review=monitor_conflicts[max(monitor_conflicts)]), points
    if split_gap:
        return dict(result, Review="Check split history before comparing saved P/E"), points
    if not closes:
        return dict(result, Review=_NEED_PRIOR), points
    previous = max(closes)
    result["Change vs prior"] = f"{multiple - closes[previous]:+.2f}×"
    if len(closes) == 1:
        result.update({"Earlier P/E": f"{closes[previous]:.2f}×", "Earlier closes": str(previous)})
        return dict(result, Review="One earlier close"), points
    low, high = min(closes.values()), max(closes.values())
    result.update({"Earlier P/E": f"{low:.2f}–{high:.2f}×",
                   "Earlier closes": f"{len(closes)} · {min(closes)} to {previous}"})
    position = "Above" if multiple > high else "Below" if multiple < low else "Within"
    return dict(result, Review=f"{position} earlier range"), points


def _evidence(points):
    return [(subject, filing, save["context"]) for subject, filing, save in points]


def _nearest_close(candidates, accepted):
    # Resolve duplicate saves only within the nearest date. Keep all copies for conflict checks.
    return max(candidates, key=lambda p: (p[0]["price_date"], saved_before_acceptance(p[2], accepted)))


def _filing_change(points, inventory, status, *, check=None, prices=None):
    if not points:
        return None, ""
    right, annual, after = points[0]
    earlier = [p for p in points[1:]
               if p[0]["period_end"] < right["period_end"] and p[0]["price_date"] < right["filed"]]
    if not earlier:
        return None, ""
    if status != "Checked":
        return None, f"{status} · Refresh the SEC check in Overview."
    left, _, before = _nearest_close(earlier, _utc_timestamp(annual["accepted_at"]))
    if issue := monitor_split_conflict(left, right, check) or monitor_price_conflict(left, prices):
        return None, issue
    if conflict := annual_pair_conflict(before["context"], after["context"], _evidence(points)):
        return None, conflict
    change = compare_saved_annual_pe(before, after, inventory)
    if change.reason:
        return None, change.reason
    return (left, right, change), ""


def _quarter_change(points, inventory, status):
    """Bracket SEC acceptance with observed closes. Quarterly earnings never replace annual EPS."""
    if len(points) < 2 or status != "Checked" or not inventory:
        return None
    right, annual, after = points[0]
    after = after["context"]
    quarter = inventory["latest"]["quarterly"]
    if (not quarter or quarter["form"] != "10-Q" or quarter["amendment"]
            or quarter["period_end"] <= right["period_end"]):
        return None
    accepted = _utc_timestamp(quarter["accepted_at"])
    if close_time(_iso_date(right["price_date"])) <= accepted:
        return None
    candidates = [p for p in points[1:] if close_time(_iso_date(p[0]["price_date"])) <= accepted]
    if not candidates:
        return None
    left, prior, save = _nearest_close(candidates, accepted)
    before = save["context"]
    if (not saved_before_acceptance(save, accepted) or not same_filing_metadata(prior, annual)
            or any(not packet["latest"]["quarterly"]
                   or not same_filing_metadata(packet["latest"]["quarterly"], quarter)
                   or not _retained(packet, quarter, kind="quarterly") or not _retained(packet, annual)
                   for packet in (after["filing_inventory"], inventory))):
        return None
    for subject, filing, _ in points:
        if (subject["period_end"] == right["period_end"]
                or subject["price_date"] in (left["price_date"], right["price_date"])):
            if (not same_filing_metadata(filing, annual) or subject["eps"] != right["eps"]
                    or subject["period_start"] != right["period_start"]
                    or not same_eps_split_history(subject, right)):
                return None
    try:
        for row, context in ((left, before), (right, after)):
            if (not _retained(context["filing_inventory"], annual) or not _ordinary_share(context, row)
                    or not _consistent_references(context, row, annual) or not _dated(context, row, annual)
                    or row["price"] != context["price_context"]["close"]):
                return None
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    return left, right, quarter


def _render_quarters(st, quarters, *, company_label="Holding"):
    title = "Annual P/E around 10-Q acceptance"
    st.markdown(f"#### {title}")
    rows = []
    for name, (left, right, quarter) in quarters.items():
        stamp = _utc_timestamp(quarter["accepted_at"]).astimezone(_MARKET)
        change = right["multiple"] - left["multiple"]
        rows.append((name, f"{stamp:%Y-%m-%d %H:%M:%S}", view.exact_usd(Decimal(str(right["eps"]))),
                     f"{left['price_date']} · {left['multiple']:.2f}×",
                     f"{right['price_date']} · {right['multiple']:.2f}×", f"{change:+.2f}×".replace("-", "−")))
    columns = (company_label, "SEC accepted · ET", "Annual EPS", "Prior close", "Latest close", "Price effect")
    st.html(view._wrap(view._table(title, columns, rows)))
    st.caption("Both closes use the same annual diluted EPS. The change reflects price alone between the nearest "
               "verified saved close before acceptance and the latest close afterward. The announcement may have "
               "come earlier, and other news may have affected the price.")
    for name, (_, right, quarter) in quarters.items():
        with st.container(horizontal=True):
            st.link_button(f"{name} · {quarter['period_end']} 10-Q", quarter["source_url"], key=f"hp-q-event-{name}")
            st.link_button(f"{name} · {right['period_end']} 10-K", right["filing_ref"], key=f"hp-q-basis-{name}")


def _render_fixed_price(st, comparisons, *, company_label="Holding"):
    def quoted(day, amount):
        return f"{day} · {view.exact_usd(Decimal(str(amount)))}"

    title = "Annual EPS at one price"
    rows, links = [], []
    for name, (subject, result) in comparisons.items():
        delta = result.current_pe - result.prior_pe
        effect = f"{delta:+.2f}×".replace("-", "−") if delta else "0.00×"
        if 0 < abs(delta) < .005:
            effect = "down <0.005×" if delta < 0 else "up <0.005×"
        rows.append((name, quoted(subject["price_date"], subject["price"]),
                     quoted(result.prior_end, result.prior_eps), quoted(subject["period_end"], subject["eps"]),
                     view.pct(result.growth * 100), f"{result.prior_pe:.2f}×", f"{result.current_pe:.2f}×", effect))
        links.append(view._link(subject["filing_ref"], f"{name} · 10-K filed {subject['filed']}"))
    columns = (company_label, "Fixed USD close", "Prior EPS", "Latest EPS", "EPS growth",
               "P/E at prior EPS", "P/E at latest EPS", "EPS effect")
    st.markdown(f"#### {title}")
    st.html(view._wrap(view._table(title, columns, rows) + "<small>" + " · ".join(links) + "</small>"))
    st.caption("Both annual diluted EPS figures come from one 10-K. Each calculation uses the displayed close. "
               "There is no earlier price in this calculation, so the EPS effect measures only the change in "
               "earnings at a fixed price.")


def _render_levels(st, changes, bands):
    """Reprice today's levels on both EPS observations without inferring an alert history."""
    rows = []
    with localcontext() as ctx:
        ctx.prec = 64
        for key, (left, right, _) in changes.items():
            if key not in bands:
                continue
            try:
                validate({}, {key: bands[key]})
            except ValueError:
                st.caption(f"{key[0]} · Check the saved P/E levels in Overview.")
                continue
            for direction, limit in zip(("Below", "Above"), bands[key], strict=True):
                if limit is None:
                    continue
                before, after = (Decimal(limit) * Decimal(str(row["eps"])) for row in (left, right))
                rows.append((key[0], f"{direction} {limit}×", view.exact_usd(before), view.exact_usd(after),
                             view.exact_usd(after - before, signed=True)))
    if rows:
        title = "Price equivalents of saved P/E levels"
        st.markdown(f"**{title}**")
        columns = ("Holding", "Saved level", "Prior EPS basis", "New EPS basis", "Change per share")
        st.html(view._wrap(view._table(title, columns, rows)))
        st.caption("Each price is today’s saved P/E level multiplied by the diluted EPS in that 10-K. "
                   "The change reflects earnings alone. Check Overview for current alerts.")


def _per_share(value, signed=False):
    if 0 < abs(value) < Decimal("0.005"):
        direction = ("down " if value < 0 else "up ") if signed else ""
        return direction + "<$0.005"
    if abs(value) == Decimal("0.005"):
        return view.exact_usd(value, signed=signed)
    return view.money(value, signed=signed)


def _price_row(name, left, right):
    """Decompose the observed USD change using the unrounded P/E of the earlier close."""
    with localcontext() as ctx:
        ctx.prec = 128
        start, end = (Decimal(str(row["price"])) for row in (left, right))
        old_eps, new_eps = (Decimal(str(row["eps"])) for row in (left, right))
        # Multiply first so an unchanged multiple has exactly zero effect.
        at_prior = start * new_eps / old_eps
        return (name, f"{left['price_date']} · {_per_share(start)}", _per_share(at_prior),
                f"{right['price_date']} · {_per_share(end)}", _per_share(at_prior - start, True),
                _per_share(end - at_prior, True), _per_share(end - start, True))


def _flat_multiple_row(name, left, right):
    """Solve for the EPS at which the later price would leave the earlier P/E unchanged."""
    from src.holdings_scenarios import scenario_rate

    with localcontext() as ctx:
        ctx.prec = 128
        start, end = (Decimal(str(row["price"])) for row in (left, right))
        old, new = (Decimal(str(row["eps"])) for row in (left, right))
        # Compare products before division. Two recurring ratios can be exactly equal.
        difference = new * start - old * end
        multiple = "Higher" if difference < 0 else "Lower" if difference > 0 else "Unchanged"
        return (name, scenario_rate((end - start) * 100 / start), scenario_rate((new - old) * 100 / old),
                scenario_rate(difference * 100 / (old * start), " pp"), _per_share(old * end / start),
                _per_share(new), _per_share(difference / start, True), multiple)


def render_price_effects(st, changes, *, key, company_label="Holding"):
    if not st.checkbox("Break down the price change per share and compare EPS growth", key=key):
        return
    rows = [_price_row(name, left, right) for (name, _), (left, right, _) in changes.items()]
    columns = (company_label, "Prior close", "At prior P/E", "Latest close", "EPS effect", "P/E effect", "Change")
    st.html(view._wrap(view._table("Price changes across annual filings", columns, rows)))
    st.caption("USD per share. Apply the earlier P/E to the new annual EPS to isolate the earnings change. "
               "The difference from that calculated price to the latest close is the P/E effect. "
               "The two effects add to the price change before rounding. This does not establish causation.")
    rows = [_flat_multiple_row(name, left, right) for (name, _), (left, right, _) in changes.items()]
    columns = (company_label, "Price change", "EPS growth", "EPS growth − price change", "EPS for flat P/E",
               "Filed EPS", "Filed − flat", "P/E now")
    st.html(view._wrap(view._table("EPS at the earlier P/E", columns, rows)))
    st.caption("Divide the latest saved close by the earlier unrounded P/E. Filed EPS below that amount "
               "means P/E rose, even if price fell. Price change spans the saved closes. EPS growth spans "
               "the two fiscal years. These are historical comparisons only.")


def _render_changes(st, changes, gaps, bands):
    if not changes and not gaps:
        return
    st.markdown("#### What changed after the new 10-K?")
    if changes:
        def quoted(subject):
            return f"{subject['price_date']} · {subject['multiple']:.2f}×"

        rows = []
        for (name, _), (left, right, change) in changes.items():
            effects = [f"{value:+.2f}×".replace("-", "−")
                       for value in (change.price_effect, change.earnings_effect, change.total)]
            rows.append((name, quoted(left), quoted(right), view.pct(change.eps_growth * 100), *effects))
        columns = ("Holding", "Prior close", "Latest close", "EPS growth", "Price effect", "EPS effect", "Net change")
        st.html(view._wrap(view._table("P/E changes across annual filings", columns, rows)))
        st.caption("The comparison uses the nearest verified saved close before the filing and the latest saved "
                   "close after it. First apply the later price to the earlier EPS, then update EPS. Other news "
                   "may affect the price over this interval.")
        render_price_effects(st, changes, key="hp-annual-price-change")
        for (name, _), (left, right, _) in changes.items():
            with st.container(horizontal=True):
                for subject in (left, right):
                    label = (f"{name} · {subject['period_end']} 10-K · EPS ${subject['eps']:,.4f} · "
                             f"close ${subject['price']:,.2f}")
                    st.link_button(label, subject["filing_ref"], key=f"hp-annual-{name}-{subject['accession']}")
        if bands:
            _render_levels(st, changes, bands)
    for gap in gaps:
        st.caption(gap)


def render_valuation_monitor(st, issuers, history, *, inventories, today, profile_key, coverage=None, bands=None,
                             checks=None):
    """Local-only comparison. Never substitute an older version for the latest save."""
    if history is None or not issuers or profile_key != "local" or not _private_evidence_available():
        return
    st.markdown("#### Annual P/E across saved closes")
    if not history:
        st.caption("No verified saves to compare. In Financials → Refresh company research, select "
                   "Include industry comparisons. Save two eligible closes for a change or three for a range.")
        return
    rows, changes, quarters, fixed, gaps = [], {}, {}, {}, []
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        inventory = (inventories or {}).get(key)
        check = (checks or {}).get(key)
        prices = monitor_closes(issuer, check, today)
        row, points = _monitor_data(issuer, history.get(key, ()), today=today, inventory=inventory,
                                    check=check, prices=prices)
        rows.append(row)
        status = (coverage or {}).get(key, "Check needed")
        quarter = _quarter_change(points, inventory, status)
        if quarter and not monitor_price_conflict(quarter[0], prices):
            quarters[issuer.ticker] = quarter
        pair, reason = _filing_change(points, inventory, status, check=check, prices=prices)
        if pair:
            changes[key] = pair
            if row["Review"] == _NEED_PRIOR:
                row["Review"] = "New annual filing · see effects below"
        elif reason:
            gaps.append(f"{issuer.ticker} · P/E change unavailable. {reason}")
        elif status == "Checked" and (effect := fixed_price_eps(_evidence(points), inventory)):
            fixed[issuer.ticker] = points[0][0], effect
            if row["Review"] == _NEED_PRIOR:
                row["Review"] = "One close · see EPS effect below"
    if any(row["Annual P/E"] != "—" for row in rows):
        st.dataframe(rows, hide_index=True)
        st.caption("Up to ten saves per company. Change uses the most recent earlier close on the same annual "
                   "filing and diluted EPS. Ranges cover distinct earlier closes only and imply no target.")
    else:
        st.caption(" · ".join(f"{row['Company']} — {row['Review']}" for row in rows))
    if any(row["Annual P/E"] == "—" for row in rows):
        st.caption("For missing comparisons, open Financials → Refresh company research and select "
                   f"Include industry comparisons. The latest close must be within {CURRENT_MAX_AGE_DAYS} days.")
    if quarters:
        _render_quarters(st, quarters)
    if fixed:
        _render_fixed_price(st, fixed)
    _render_changes(st, changes, gaps, bands)
