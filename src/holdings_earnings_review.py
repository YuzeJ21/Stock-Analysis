"""Quarterly changes across held companies, reconstructed from private Workbench evidence."""

from collections.abc import Mapping
from decimal import Decimal
from html import escape

from src import holdings_review as view
from src.company_operating_metrics import _change, _metrics, _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_fundamentals import _STYLE, _amount, _earnings, _link, _review, _source_retained
from src.holdings_profile import positions_enabled
from src.reported_earnings import _adjacent_quarters, _margin_change, _net_margin, _qualified_fields
from src.verified_workbench_evidence import _verified_periods


def _source(period):
    url = _link(period.source_url, f"{period.form} filed {period.filed}")
    return f"<small>{period.start} to {period.end} · {url}</small>"


def quarter_cells(report, previous, *, include_cash=False):
    """Use identical quarterly definitions in the thesis timeline and company operating questions."""
    quarter = report.period
    metrics = _metrics((quarter,))
    revenue = metrics.get("revenue")
    if revenue and revenue.definitions[0][1] == "SalesRevenueGoodsNet":
        revenue = None
    margin = metrics.get("operating_income_ratio")
    prior = _metrics((previous,)) if previous and _adjacent_quarters(previous, quarter) else {}
    cells = (_amount(revenue.value) if revenue else "—",
             _change(revenue, prior.get("revenue")) if revenue else "—",
             view.pct(margin.value, signed=False) if margin else "—",
             _change(margin, prior.get("operating_income_ratio")) if margin else "—",
             _amount(report.figures.get("NetIncomeLoss")))
    if include_cash:
        cells += tuple(_amount(metrics[name].value) if name in metrics else "—"
                       for name in ("capital_expenditures", "cash_generation"))
    return cells


def _income_change(latest, previous):
    left, right = latest.get("net_income"), previous.get("net_income")
    if not left or not right or left["concept"] != right["concept"]:
        return "—"
    delta = Decimal(str(left["value"])) - Decimal(str(right["value"]))
    return ("+" if delta > 0 else "") + _amount(float(delta))


def _comparison(current, fields, margin, history, context, checked, interval):
    matches = [period for period in history if interval(period, current)]
    if len(matches) != 1:
        return "No comparable quarter"
    prior = matches[0]
    if not _source_retained(prior, context["filing_inventory"], checked):
        return "Earlier filing changed or amended. Refresh statements."
    receipts = [r for r in context["source_receipts"] if isinstance(r, Mapping)
                and r.get("source") == "companyfacts_identity"]
    previous = {}
    if len(receipts) == 1 and "revenue" in prior.facts and prior.facts["revenue"].definition[0] == "us-gaap":
        source = dict(period_start=prior.start, period_end=prior.end, filed=prior.filed,
                      accession=prior.accession, form=prior.form)
        observations = context["business_trend"].get("reported_earnings") or {}
        previous = _qualified_fields(observations.get("quarterly:" + prior.end), source, receipts[0],
                                     context["ticker"], context["sec_cik"])
    now, earlier = _metrics((current,)), _metrics((prior,))
    operating = now.get("operating_income_ratio")
    operating_change = _change(operating, earlier.get("operating_income_ratio")) if operating else "—"
    growth = ("—" if current.facts["revenue"].definition[1] == "SalesRevenueGoodsNet"
              else _change(now["revenue"], earlier.get("revenue")))
    income = _income_change(fields, previous)
    difference = _margin_change(current, margin, (prior, previous)) if income != "—" else "—"
    return (f"Revenue {growth}<br>Operating margin {operating_change}<br>Net income {income}<br>Net margin {difference}"
            + _source(prior))


def _cells(issuer, snapshot, inventory, today):
    periods, checked, issue = _review(issuer, snapshot, "local", today, inventory)
    quarter = next((row for row in periods if row.kind == "quarterly"), None)
    if quarter is None:
        return f'<td colspan="3">{escape(issue)}</td>'
    context = snapshot["context"]
    history = _verified_periods(context, as_of=_utc_timestamp(context["observed_at"]), current_only=False)
    current = next(p for p in history if p.kind == quarter.kind and p.start == quarter.start
                   and p.end == quarter.end and p.accession == quarter.accession)
    revenue = current.facts.get("revenue")
    if (not revenue or revenue.definition[0] != "us-gaap" or current.currency != "USD"
            or current.form not in ("10-Q", "10-Q/A")):
        return '<td colspan="3">No verified direct-quarter US GAAP revenue in USD for this filing.</td>'
    if not _source_retained(current, context["filing_inventory"], checked):
        return '<td colspan="3">Quarterly filing changed or incomplete. Refresh statements.</td>'
    fields = _earnings(context, current)
    # A goods-only subtotal cannot establish a company-wide margin.
    margin = None if current.facts["revenue"].definition[1] == "SalesRevenueGoodsNet" else _net_margin(current, fields)
    label = "—" if margin is None else f"{margin:.2%}"
    operating = "—" if quarter.operating_margin_pct is None else f"{quarter.operating_margin_pct:.2f}%"
    latest = (f"{escape(quarter.revenue_label)} {_amount(quarter.revenue)}<br>Operating margin {operating}"
              f"<br>Net income {_amount(quarter.net_income)}<br>Net margin {label}"
              f"<br>Diluted EPS {_amount(quarter.diluted_eps)}" + _source(current)
              + f"<small>Observed {quarter.observed_at[:10]}</small>")
    if quarter.net_income is None:
        latest += "<small>No verified direct-quarter net income for this filing.</small>"
    comparisons = [_comparison(current, fields, margin, history, context, checked, interval)
                   for interval in (_adjacent_quarters, _same_year_interval)]
    return "".join(f"<td>{cell}</td>" for cell in (latest, *comparisons))


def render_earnings_review(st, issuers, snapshots, *, today, inventories, profile_key):
    if not issuers or not positions_enabled(profile_key):
        return
    with st.expander("Quarterly earnings changes", key="hp-earnings-review", on_change="rerun") as panel:
        if not panel.open:
            return
        rows = []
        for issuer in issuers:
            key = issuer.ticker, issuer.sec_cik
            cells = _cells(issuer, snapshots.get(key), inventories.get(key), today)
            rows.append(f'<tr><th scope="row">{escape(issuer.ticker)}</th>{cells}</tr>')
        st.caption("Saved US GAAP figures in USD. Each comparison shows the change from the linked period. "
                   "Revenue changes are percentages, net income changes are dollars and both margin changes are "
                   "percentage points. A dash means the comparison or figure is unavailable.")
        st.markdown(_STYLE + '<div class="sr-holdings-facts" role="region" aria-label="Quarterly earnings" tabindex="0">'
                    '<table><thead><tr><th>Company</th><th>Latest direct quarter</th><th>vs previous quarter</th>'
                    '<th>vs same quarter last year</th></tr></thead><tbody>' + "".join(rows)
                    + "</tbody></table></div>", unsafe_allow_html=True)
        st.caption("Operating and net margins divide the corresponding income by positive revenue. "
                   "Goods-only sales cannot establish either margin. Diluted EPS is shown as filed in USD "
                   "per share. Split comparability is unverified. Earnings surprises are unavailable because "
                   "these saved statements contain no verified pre-release consensus.")
