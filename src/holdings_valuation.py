"""Local portfolio research. Replay a dated comparison or test explicit owner assumptions."""

from datetime import date, datetime, time, timezone
from math import isclose
from statistics import median

from src.company_sec_online_preview import _utc_timestamp
from src.online_filing_context import same_filing_metadata, validated_filing_inventory
from src.online_peer_valuation import FISCAL_WINDOW_DAYS, MIN_PEERS, RIGHTS, _positive
from src.online_peer_valuation_ui import _reason
from src.online_research_context_store import _scope, _validate_snapshot
from src.online_research_tools import (
    _amendment_eps_anchor, _matches_annual_basis, run_online_scenario, saved_scenario_inputs,
)
from src.online_scenario_ui import _amount, _rate, _table
from src.personal_research_list import _workbench_query
from src.verified_workbench_evidence import _private_evidence_available, _verified_periods


_CASES = ("Bear", "Base", "Bull")
_INVALID = (KeyError, AttributeError, TypeError, ValueError, IndexError, OverflowError)


def _annual(context, observed):
    """Recheck the exact direct amount and latest corroborated filing at capture time."""
    base = context.get("scenario_base") or {}
    if base.get("status") != "available" or not _matches_annual_basis(context, base):
        return None
    for row in _verified_periods(context, as_of=observed, current_only=True):
        fact = row.facts.get("revenue")
        if (row.kind == "annual" and fact and fact.definition[1] != "SalesRevenueGoodsNet"
                and row.start == base["period_start"] and row.end == base["period_end"]
                and row.currency == base["currency"] and fact.value == base["revenue"]
                and row.accession == base["source_refs"][0]["accession"]):
            return row
    return None


def _peer(context, inventory):
    """Only summarize accepted annual diluted P/E from the original source revision."""
    view = context["peer_read_through"]
    if (view.get("status") != "research_comparison" or view["ticker"] != context["ticker"]
            or view["metric"] != "reported_annual_diluted_pe" or view["rights_status"] != RIGHTS
            or view["commercial_eligible"] is not False or view["saved_readiness_promoted"] is not False):
        return None
    subject, peers = view["subject"], view["peers"]
    if not isinstance(peers, list) or len(peers) < MIN_PEERS or len(peers) != view["peer_count"]:
        return None
    coverage = context["filing_coverage"]
    state = coverage.get("structured_annual", coverage["current"]["annual"])
    anchor = (state["anchor"] if state["status"] == "corroborated" and state["anchor"] == inventory["latest"]["annual"]
              else _amendment_eps_anchor(subject, state, inventory))
    price = context["price_context"]
    if (not anchor or any(subject[k] != anchor[k] for k in ("accession", "form", "filed", "period_end"))
            or any(subject[k] != context[k] for k in ("ticker", "sec_cik"))
            or price["status"] != "inspection_only" or price["ticker"] != subject["ticker"]
            or price["currency"] != "USD" or price["last_price_date"] != subject["price_date"]
            or price["source_url"] != subject["price_source_ref"] or not _positive(price["close"])
            or not isclose(price["close"], subject["price"], rel_tol=1e-7, abs_tol=1e-6)):
        return None
    seen, symbols = set(), set()
    for row in (subject, *peers):
        symbol = row["ticker"].replace(".", "-")
        if (not row["sec_cik"] or row["sec_cik"] in seen or symbol in symbols
                or any(row[k] != subject[k] for k in ("sic", "price_date", "industry_key"))
                or row["currency"] != "USD" or row["basis"] != "reported_annual_diluted_GAAP_EPS"
                or row["rights_status"] != RIGHTS or row["filed"] > row["price_date"]
                or any(not _positive(row[k]) for k in ("price", "eps", "multiple"))
                or not isclose(row["price"] / row["eps"], row["multiple"])
                or any(abs((date.fromisoformat(row[k]) - date.fromisoformat(subject[k])).days) > FISCAL_WINDOW_DAYS
                       for k in ("period_start", "period_end"))):
            return None
        seen.add(row["sec_cik"])
        symbols.add(symbol)
    middle = median(row["multiple"] for row in peers)
    if isclose(middle, view["peer_median"]) and isclose(subject["multiple"] / middle - 1, view["premium_fraction"]):
        return view
    return None


def valuation_row(issuer, snapshot, *, profile_key, today, inventory=None):
    """Fail independently for a missing annual basis, peer set or saved calculation."""
    result = dict(annual=None, peer=None, inputs=None, observed=None, annual_reason="Refresh financials.",
                  peer_reason="Capture industry references in Workbench.")
    if snapshot is None or profile_key != "local" or not _private_evidence_available():
        return result
    try:
        scope = _scope(profile_key, issuer.ticker, issuer.sec_cik)
        context = _validate_snapshot(snapshot, scope=scope)["context"]
        observed = _utc_timestamp(context["observed_at"])
        cutoff = min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
        if not observed or observed > cutoff or context["status"] != "inspection_only":
            return result
        identity = dict(ticker=issuer.ticker, expected_cik=issuer.sec_cik)
        saved = validated_filing_inventory(context["filing_inventory"], as_of=observed, **identity)
        if not saved:
            return result
        checked = validated_filing_inventory(inventory, as_of=cutoff, allow_historical=True, **identity)
        if checked and _utc_timestamp(checked["observed_at"]) >= _utc_timestamp(saved["observed_at"]):
            before, after = saved["latest"]["annual"], checked["latest"]["annual"]
            if before and (not after or not same_filing_metadata(before, after)):
                reason = "Annual filing changed. Refresh statements and industry references."
                return dict(result, annual_reason=reason, peer_reason=reason)
    except _INVALID:
        return result
    result.update(observed=observed.date(), annual_reason="Verify annual revenue and any amendment.")
    try:
        if (context.get("scenario_base") or {}).get("status") == "excluded":
            result["annual_reason"] = "Financial issuers require a separate model."
        elif annual := _annual(context, observed):
            result.update(annual=annual, inputs=saved_scenario_inputs(context), annual_reason="")
    except _INVALID:
        pass
    try:
        peer = context.get("peer_read_through") or {}
        if peer.get("status") == "research_comparison":
            comparison = _peer(context, saved)
            result.update(peer=comparison, peer_reason="" if comparison else "Recheck the filing, close and reference set.")
        elif peer.get("status") == "withheld":
            result.update(peer_reason=_reason(peer.get("reason")))
    except _INVALID:
        pass
    return result


def _cases(st, key, context):
    """Every field starts empty. A changed issuer or snapshot gets a fresh set of controls."""
    dcf = context is not None and st.radio(
        "Scenario method", ("Annual revenue DCF", "Assumed EPS × P/E"), horizontal=True, key=key + ":method"
    ) == "Annual revenue DCF"
    if dcf:
        st.caption("Only annual revenue comes from the saved filing. Enter your own growth and free cash flow "
                   "to the firm (FCFF) margins. The discount rate and horizon apply to all cases.")
        a, b, c = st.columns(3)
        discount = a.number_input("Discount rate / WACC (%)", 5., 20., value=None, key=key + ":discount")
        terminal = b.number_input("Terminal growth (%)", -2., 5., value=None, key=key + ":terminal")
        years = c.number_input("Forecast years", 1, 10, value=None, key=key + ":years")
        if None not in (discount, terminal) and terminal >= discount:
            st.warning("Terminal growth must be below the discount rate.")
            return
    else:
        st.caption("Owner assumptions only. Use one annual period and the same share class for all cases. "
                   "Positive diluted EPS in USD × assumed P/E gives a hypothetical amount per share.")
    results = []
    for name, column in zip(_CASES, st.columns(3)):
        prefix = key + ":" + name
        if dcf:
            growth = column.number_input(name + " growth (%)", -50., 40., value=None, key=prefix + ":growth")
            margin = column.number_input(name + " FCFF margin (%)", -50., 45., value=None, key=prefix + ":margin")
            if None in (growth, margin, discount, terminal, years):
                continue
            params = dict(revenue_growth=growth/100, fcf_margin=margin/100, wacc=discount/100,
                          terminal_growth=terminal/100, forecast_years=years)
            calc = run_online_scenario(context, params)
            if calc["status"] != "calculated":
                st.warning(f"{name} case withheld. Review the annual filing and assumptions.")
                continue
            path = " → ".join(_rate(v) for v in calc["assumptions"]["growth_path"])
            results.append((name, [_amount(calc["enterprise_value"]), path]))
        else:
            eps = column.number_input(name + " EPS (USD)", min_value=0., value=None, key=prefix + ":eps")
            pe = column.number_input(name + " P/E (×)", min_value=0., value=None, key=prefix + ":pe")
            if eps is None or pe is None:
                continue
            if not all(_positive(v) for v in (eps, pe, eps * pe)):
                st.warning(f"{name} case requires positive EPS and a positive multiple in the supported range.")
                continue
            results.append((name, [f"{eps * pe:,.2f}"]))
    if results:
        labels = (["Enterprise value · " + context["scenario_base"]["currency"], "Applied annual growth"]
                  if dcf else ["USD per assumed share"])
        st.markdown(_table("Your hypothetical cases", "Case", labels, results), unsafe_allow_html=True)
        if dcf:
            st.caption("Growth can taper under the model. K, M, B and T denote thousands, millions, billions and trillions.")
    st.caption("Complete each case to compare it here. These inputs stay in the active view and do not set price targets.")


def render_holdings_valuation(st, issuers, snapshots, *, today, profile_key="local", inventories=None):
    """Render the private holdings valuation panel. No live source requests or snapshot writes."""
    if not issuers or profile_key != "local" or not _private_evidence_available():
        return
    rows, table = {}, []
    for issuer in issuers:
        identity = issuer.ticker, issuer.sec_cik
        snapshot = snapshots.get(identity)
        row = valuation_row(issuer, snapshot, profile_key=profile_key, today=today,
                            inventory=(inventories or {}).get(identity))
        rows[issuer.ticker] = issuer, snapshot, row
        peer, annual = row["peer"], row["annual"]
        table.append({"Company": issuer.ticker, "Observed": str(row["observed"] or "—"),
                      "Annual P/E": f"{peer['subject']['multiple']:.1f}×" if peer else "—",
                      "Industry median": f"{peer['peer_median']:.1f}× ({peer['peer_count']})" if peer else "—",
                      "Difference": f"{peer['premium_fraction']:+.1%}" if peer else "—",
                      "DCF revenue basis": annual.end if annual else row["annual_reason"]})
    st.markdown("#### Valuation and scenarios")
    st.caption("Historical snapshots · P/E uses reported annual diluted earnings. Each company needs at least "
               "three compatible industry references with the same closing date.")
    st.dataframe(table, hide_index=True)
    key = "holdings-valuation:" + profile_key
    selected = st.selectbox("Review valuation for", list(rows), key=key + ":company")
    issuer, snapshot, row = rows[selected]
    peer, annual, inputs = row["peer"], row["annual"], row["inputs"]
    if peer:
        names = ", ".join(r["ticker"] for r in peer["peers"])
        st.caption(f"{selected} · Close {peer['subject']['price_date']} · Annual period ended "
                   f"{peer['subject']['period_end']} · Industry references {names}")
    else:
        st.caption(f"{selected} · P/E comparison held. " + row["peer_reason"])
    if row["observed"]:
        st.button(f"Open saved {selected} valuation", key=key + ":reopen:" + snapshot["snapshot_id"],
                  on_click=st.query_params.from_dict,
                  args=(_workbench_query(issuer, snapshot, section="valuation"),))
    if annual:
        st.markdown(f"Annual revenue · {annual.currency} {annual.facts['revenue'].value:,.2f} · "
                    f"[{annual.form} filed {annual.filed}]({annual.source_url})")
        if inputs:
            st.caption(f"Saved assumptions · Growth {_rate(inputs['revenue_growth'])} · FCFF margin "
                       f"{_rate(inputs['fcf_margin'])} · WACC {_rate(inputs['wacc'])} · Terminal growth "
                       f"{_rate(inputs['terminal_growth'])} · {inputs['forecast_years']} years")
    scope = snapshot["snapshot_id"] if row["observed"] else "manual"
    _cases(st, f"{key}:{selected}:{issuer.sec_cik}:{scope}", snapshot["context"] if annual else None)
