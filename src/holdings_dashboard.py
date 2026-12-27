"""Read-only portfolio coverage derived from the same evidence as the detail views."""
from datetime import timedelta

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_concentration import stock_weights
from src.holdings_fundamentals import financial_periods
from src.holdings_valuation import valuation_row
from src.holdings_value_change import session_value_change
from src.monitor_brief import check_predates_baseline, filing_matches, price_review
from src.verified_workbench_evidence import _private_evidence_available


FILING_MAX_AGE = timedelta(hours=24)


def _filing_status(check, issuer, evidence, now, *, incomplete, update):
    stamp = _utc_timestamp(check.get("filing_success_at"))
    if check.get("filing_status") != "checked" or not stamp or stamp > now:
        return "Check needed"
    if check_predates_baseline(issuer, evidence, stamp.isoformat()):
        return "Older than baseline"
    if now - stamp > FILING_MAX_AGE:
        return "Over 24h old"
    if incomplete or check.get("filing_comparison_incomplete") or filing_matches(update, stamp)[1]:
        return "Comparison incomplete"
    return "Checked"


def filing_coverage(positions, rows, checks, *, updates, incomplete, now):
    """Use the same exact-issuer status for the daily summary, coverage table and P/E checks."""
    evidence = {(i.ticker, i.sec_cik): (i, e) for i, e, _ in rows if i == e.issuer}
    return {
        p.identity: (_filing_status(checks.get(p.identity, {}), *evidence[p.identity], now,
                                    incomplete=p.identity in incomplete, update=updates.get(p.identity))
                     if p.identity in evidence else "Check needed")
        for p in positions
    }


def _thesis(follow, today):
    if follow.note_status == "unavailable":
        return "Check journal"
    if not follow.journal or not follow.journal.current_thesis:
        return "No thesis"
    if follow.journal_due and follow.journal_due <= today.isoformat():
        return "Review due"
    return follow.journal_due or "Unscheduled"


def _session(horizon):
    """Reuse the same aligned dates, quantities and contribution math as Performance."""
    if horizon["return_pct"] is None:
        return "", {}
    impacts = {r["ticker"]: r["pnl"] for r in horizon["contributions"]}
    change = view.money(horizon["pnl"], signed=True)
    summary = [f"Last session at displayed shares · {horizon['start']} to {horizon['end']}",
               f"{change} ({view.pct(horizon['return_pct'])})"]
    biggest = max(round(abs(v), 2) for v in impacts.values())
    leaders = [f"{ticker} {view.money(v, signed=True)}" for ticker, v in impacts.items()
               if round(abs(v), 2) == biggest]
    if biggest:
        summary.append("Largest impact · " + ", ".join(leaders))
    for name, fund in horizon["benchmarks"].items():
        if fund["gap_pct"] is not None:
            summary.append(f"vs {name} " + view.pct(fund["gap_pct"], unit=" pp"))
    return '<div class="hp-notice">' + view._e("  ·  ".join(summary)) + '</div>', impacts


def _recorded_change(st, profile, result, checks, now):
    report = session_value_change(profile, result, checks, now)
    if not report:
        st.caption("To separate price and share changes, confirm both position sheets and verify closes "
                   "and splits for both dates, including removed holdings.")
        return
    rows, totals = report
    summary = (f"Recorded stock value · {view.money(totals['earlier'])} → {view.money(totals['later'])} "
               f"({view.money(totals['difference'], signed=True)})")
    effects = (f"Prices on opening shares {view.money(totals['price_change'], signed=True)} · "
               f"Share changes at last close {view.money(totals['quantity_change'], signed=True)}")
    st.html(view._wrap(f'<div class="hp-notice"><strong>{view._e(summary)}</strong><br>{view._e(effects)}</div>'))
    horizon = result["horizons"]["1"]
    st.caption(f"{horizon['start']} to {horizon['end']} · Share changes may include corrections. "
               "These amounts do not establish trade prices, cash flows or account returns.")
    with st.expander("See price and share changes by holding"):
        detail = [(r["identity"][0], f"{r['earlier_shares']:,} → {r['later_shares']:,}",
                   view.money(r["price_change"], signed=True), view.money(r["quantity_change"], signed=True),
                   view.money(r["difference"], signed=True)) for r in rows]
        st.html(view._wrap(view._table("Stock value changes by holding",
                                      ("Holding", "Shares", "Price effect", "Share effect", "Value change"), detail)))


def render_dashboard(st, result, rows, checks, snapshots, inventories, unavailable, *, coverage, profile, window, now,
                     history=None):
    if result["historical"] or result.get("history_unverified") or not _private_evidence_available():
        return
    confirmed = profile.confirmed
    today = now.date()
    by_key = {(i.ticker, i.sec_cik): (i, f) for i, _, f in rows}
    table, detail = [], []
    prices = filings = full = theses = 0
    session, impacts = _session(result["horizons"]["1"])
    weights = stock_weights(result)
    for position in result["positions"]:
        key = position["ticker"], position["sec_cik"]
        issuer, follow = by_key[key]
        check = checks.get(key, {})
        price = position["date"]
        if price:
            prices += 1
            price = f"{view.money(position['close'])} · {price}"
        elif check.get("price_status") == "stale" and price_review(issuer, check, today).source:
            price = f"Expired · {check['close_date']}"
        else:
            price = "Check split" if "split" in (position["reason"] or "") else "Missing"
        filing = coverage[key]
        filings += filing == "Checked"
        thesis = _thesis(follow, today)
        theses += thesis not in ("Check journal", "No thesis")
        snapshot = None if key in unavailable else snapshots.get(key)
        periods = {}
        if snapshot:
            periods = {p.kind: p.end for p in financial_periods(
                issuer, snapshot, today=today, inventory=inventories.get(key))}
        if key in unavailable:
            statements = "Verify records"
        elif not snapshot:
            statements = "No snapshot"
        elif len(periods) == 2:
            statements = "Both periods"
            full += 1
        elif periods:
            statements = "Quarter only" if "quarterly" in periods else "Year only"
        else:
            statements = "Held"
        valuation = valuation_row(issuer, snapshot, today=today, profile_key="local",
                                  inventory=inventories.get(key), history=(history or {}).get(key, ()))
        peer = valuation["peer"]
        multiple = f"{peer['subject']['multiple']:.1f}× · {peer['subject']['price_date']}" if peer else "—"
        table.append((issuer.ticker, view.pct(weights.get(issuer.ticker), signed=False),
                      view.pct(position["returns_pct"]["1"]), view.money(impacts.get(issuer.ticker), signed=True), price,
                      filing, statements, multiple, thesis))
        if snapshot:
            basis = "Year " + periods.get("annual", "held") + " · Quarter " + periods.get("quarterly", "held")
            model = "DCF revenue available" if valuation["annual"] else valuation["annual_reason"]
            detail.append(f"{issuer.ticker} · {basis} · {model} " + valuation["peer_reason"])

    count = len(table)
    cards = (
        ("Usable closes", prices, "USD · individual dates"),
        ("SEC checks", filings, "Complete within 24 hours"),
        ("Saved financials", full, "Annual and quarterly"),
        ("Saved theses", theses, "Private journal"),
    )
    html = session + '<div class="hp-cards">' + "".join(
        view._card(label, f"{n}/{count}", note) for label, n, note in cards
    ) + "</div>"
    html += view._table("Portfolio research coverage",
                        ("Holding", "Weight", "1 session", "Impact · USD", "Close · date",
                         "SEC check", "Statements", "Saved P/E", "Thesis"),
                        table)
    st.markdown("#### Portfolio research")
    st.html(view._wrap(html))
    if session:
        st.caption("Impact holds displayed shares fixed at both closes. Fund gaps use the same dates "
                   "and are shown in percentage points. Cash, trades, fees and dividends are excluded.")
    else:
        st.caption("Dollar impacts need two matching closes for every holding. Individual returns can still appear.")
    if window and window["changes"]:
        _recorded_change(st, profile, result, checks, now)
    st.caption("SEC checks look for filings. Saved figures require separate verification. "
               "Annual P/E uses the closing date shown beside it. Transcriptions do not count as verified statements.")
    if not confirmed:
        st.caption("Positions are estimates. Confirm the shares and effective date in Setup.")
    if unavailable:
        st.caption("Check private records before refreshing affected companies.")
    if prices < count or filings < count or full < count:
        st.caption("Refresh my portfolio checks prices, filing dates and financials. "
                   "Inspect partial results in Financials.")
    horizon = result["horizons"]["21"]
    if horizon["return_pct"] is None:
        st.caption("The 21-session comparison needs matching closes for every holding.")
    else:
        missing = [name for name, fund in horizon["benchmarks"].items() if fund["return_pct"] is None]
        if missing:
            st.caption("Missing matching 21-session history for " + " and ".join(missing) + ". Check Setup.")
    if detail:
        with st.expander("Statement dates and valuation gaps"):
            for line in detail:
                st.caption(line)
    with st.container(horizontal=True):
        if not confirmed:
            _jump(st, "Setup", "Confirm positions")
        _jump(st, "Financials", "Review statements")
        _jump(st, "Valuation", "Check valuation")
        _jump(st, "Thesis", "Review notes")


def _jump(st, section, label):
    st.button(label, key="hp-coverage-" + section, on_click=st.session_state.__setitem__,
              args=("hp-section", section))
