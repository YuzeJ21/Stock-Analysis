"""Presentation for a read-only, dated review of locally entered holdings."""
from html import escape

from src.holdings_concentration import stock_values, stock_weights


def exact_usd(value, *, signed=False):
    """Display Decimal price thresholds without rounding past a sub-cent limit."""
    prefix = "−" if value < 0 else "+" if signed and value > 0 else ""
    value = abs(value)
    amount = f"{value:,.2f}" if value == round(value, 2) else f"{value.normalize():,f}"
    return f"{prefix}${amount}"


def money(v, *, signed=False):
    if v is None:
        return "—"
    prefix = "−" if v < 0 else "+" if signed and v > 0 else ""
    return f"{prefix}${abs(v):,.2f}"


def pct(v, *, signed=True, unit="%"):
    if v is None:
        return "—"
    return ("+" if signed and v > 0 else "") + f"{v:,.2f}{unit}".replace("-", "−")


def _multiple(v):
    return "—" if v is None else f"{v:.1f}×"


_STYLE = """
<style>
.hp-review{color:var(--terminal-text,#17342c);font:inherit;font-variant-numeric:tabular-nums;
--hp-line:var(--terminal-line,#d5ded9);--hp-soft:var(--terminal-raised,#eef5f1);
--hp-muted:var(--terminal-muted,#4a6059);overflow-wrap:anywhere;max-width:100%}
.hp-review .hp-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,175px),1fr));
border:1px solid var(--hp-line);border-radius:12px;overflow:hidden;margin:.3rem 0 .9rem}
.hp-review .hp-card{padding:.8rem 1rem;min-width:0;background:var(--hp-soft)}
.hp-review .hp-card strong{display:block;font-size:1.32rem;letter-spacing:-.035em;line-height:1.4}
.hp-review small{display:block;color:var(--hp-muted);line-height:1.45;font-size:.82rem}
.hp-review h4{font-size:1rem;margin:.8rem 0 .25rem;padding:0}
.hp-review .hp-scroll{width:100%;overflow:auto;border:1px solid var(--hp-line);border-radius:10px;margin:.5rem 0}
.hp-review .hp-scroll:focus-visible{outline:3px solid #25836b;outline-offset:2px}
.hp-review .hp-scroll table{width:100%;margin:0;border:none;border-spacing:0;border-collapse:separate;
font-size:.89rem;line-height:1.4;white-space:nowrap;background:var(--terminal-panel,#fff);color:inherit}
.hp-review .hp-scroll :is(td,th){padding:.61rem .7rem;text-align:right;border:none;
border-bottom:1px solid var(--hp-line);color:inherit;white-space:nowrap}
.hp-review .hp-scroll th:first-child{text-align:left;position:sticky;left:0;
background:var(--terminal-panel,#fff);box-shadow:1px 0 var(--hp-line)}
.hp-review .hp-scroll thead th,.hp-review .hp-scroll thead th:first-child{background:var(--hp-soft)}
.hp-review .hp-scroll tbody tr:last-child>*{border-bottom:0}
.hp-review .hp-alerts td:last-child{
white-space:normal;text-align:left;min-width:16rem}
.hp-review .hp-scroll td.hp-loss{color:#a43d27}
.hp-review .hp-scroll td.hp-gain{color:#106246}
.hp-review .hp-notice{border-left:3px solid #327e66;padding:.45rem .8rem;margin:.6rem 0;line-height:1.5}
.hp-review .hp-name{font-weight:650}
.hp-review a{color:var(--terminal-accent,#165e49);text-decoration:underline;text-underline-offset:.16em}
.hp-review .hp-source{margin:.7rem 0 1rem;break-inside:avoid}
.hp-review .hp-source p{font-size:.93rem;margin:.3rem 0;line-height:1.48}
@media(max-width:500px){.hp-review .hp-cards{grid-template-columns:1fr 1fr}
.hp-review .hp-card{padding:.55rem}.hp-review .hp-card strong{font-size:1.06rem}}
@media print{.hp-review .hp-scroll{overflow:visible;border:0}.hp-review .hp-scroll table{font-size:9pt}
.hp-review .hp-scroll :is(td,th){padding:5pt 3pt}.hp-review .hp-scroll th:first-child{position:static}}
</style>
"""


def _e(value):
    return escape(str(value))


def _wrap(contents):
    return _STYLE + '<div class="hp-review">' + contents + '</div>'


def _table(title, columns, rows):
    head = ''.join(f'<th scope="col">{_e(c)}</th>' for c in columns)
    body = []
    for name, *fields in rows:
        cells = []
        for field in fields:
            color = "hp-gain" if str(field).startswith("+") else "hp-loss" if str(field).startswith("−") else ""
            cells.append(f'<td class="{color}">{_e(field)}</td>')
        body.append(f'<tr><th scope="row">{_e(name)}</th>{"".join(cells)}</tr>')
    return (f'<div class="hp-scroll" role="region" tabindex="0" aria-label="{_e(title)}">'
            f'<table aria-label="{_e(title)}"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def _card(label, number, context):
    return (f'<div class="hp-card"><small>{_e(label)}</small><strong>{_e(number)}</strong>'
            f'<small>{_e(context)}</small></div>')


def overview(result):
    totals, rows = result["totals"], result["positions"]
    h = result["horizons"]["21"]
    # A price hold suppresses all basket totals, even when every cost is known.
    if result.get("history_unverified"):
        pnl_context = "Verify Monitor history"
    elif any(row["cost_basis"] is None for row in rows):
        pnl_context = "Incomplete cost basis"
    elif rows and totals["value"] is None:
        pnl_context = "Check USD closing prices"
    elif totals["cost"] == 0:
        pnl_context = "Zero cost basis"
    else:
        pnl_context = pct(totals["pnl_pct"])
    cards = [
        _card("Stock value", money(totals["value"]),
              "Verify Monitor history" if result.get("history_unverified") else result["as_of"] or "Check price dates"),
        _card("Unrealized change", money(totals["pnl"], signed=True), pnl_context),
        _card("21-session price return", pct(h["return_pct"]), money(h["pnl"], signed=True)),
        _card("21-session volatility", pct(totals["volatility_pct"], signed=False),
              "Annualized estimate · Split checks missing" if result["unknown_splits"] else "Annualized · historical"),
    ]
    html = '<div class="hp-cards">' + "".join(cards) + "</div>"
    weights = stock_weights(result)
    if not result["reason"]:
        values = stock_values(rows)
        biggest = max(values.values())
        names = [ticker for ticker, value in values.items() if value == biggest]
        leader = _e(", ".join(names)) + (" accounts for" if len(names) == 1 else " are tied at")
        each = " each" if len(names) > 1 else ""
        holding = "that holding" if len(names) == 1 else "any one of them"
        html += (f'<div class="hp-notice">{leader} '
                 f'<strong>{pct(weights[names[0]], signed=False)}</strong>{each} of the stocks shown. '
                 f'A 10% move in {holding} changes the combined stock value by '
                 f'{money(biggest / 10)} if all other prices stay flat.</div>')
    html += _table("Position values and cost basis", ("Holding", "Shares", "Cost / share", "Price date", "Close", "Value",
                   "Weight", "Unrealized", "Return on cost"), [
        (r["ticker"], f'{r["shares"]:,}', money(r["cost_basis"]), r["date"] or "—", money(r["close"]), money(r["value"]),
         pct(weights.get(r["ticker"]), signed=False), money(r["pnl"], signed=True), pct(r["pnl_pct"])) for r in rows])
    # The whole history was withheld, so no individual missing-price diagnosis is supported.
    if result.get("history_unverified"):
        return _wrap(html)
    for row in rows:
        if row["reason"]:
            html += f'<small>{_e(row["ticker"])} · {_e(row["reason"])}</small>'
    if result["reason"]:
        html += f'<small>{_e(result["reason"])} Refresh tracked filings and prices in Monitor.</small>'
    return _wrap(html)


def follow_up_table(summary):
    rows = [(name, ", ".join(tickers), pct(weight, signed=False))
            for name, (tickers, weight) in summary["categories"].items()]
    return _wrap(_table("Research follow-ups by holding", ("Reason", "Holdings", "Stock weight"), rows))


def _share_history(result, windows):
    if not windows:
        return ""
    rows, holds = [], []
    compare = any("comparison" in window for window in windows.values())
    for period, window in windows.items():
        horizon = result["horizons"][period]
        sheet = window["opening"]
        opening = "No opening sheet"
        if sheet:
            opening = sheet.as_of + ("" if sheet.confirmed else " · Provisional")
        count = len(window["changes"])
        label = f"{count} recorded" if count else "None recorded" if sheet else "Unknown"
        name = period + (" session" if period == "1" else " sessions")
        row = [name, horizon["start"], horizon["end"], opening, label]
        if compare:
            latest = horizon["return_pct"]
            earlier, reason = window.get("comparison", (None, None))
            if reason:
                holds.append(f"{name} · {reason}")
            gap = latest - earlier if earlier is not None else None
            row.extend((pct(earlier), pct(latest), pct(gap, unit=" pp")))
        rows.append(row)
    columns = ["Window", "First close", "Last close", "Sheet at or before start", "Share changes"]
    if compare:
        columns.extend(("Opening mix return", "Latest mix return", "Difference"))
    explanation = ("Each column holds its own quantities fixed over the same closes. Difference is latest minus "
                   "opening price return in percentage points. These scenarios exclude trades and cash flows."
                   if compare else "Returns use the displayed shares throughout.")
    return ('<h4>Saved quantities behind the comparison</h4>'
            + _table("Saved positions by return window", columns, rows)
            + "".join(f"<small>{_e(line)}</small>" for line in holds)
            + f'<small>{explanation} Each addition, removal or quantity change counts once per holding per date. '
              'Only the last correction each day counts. A missing opening sheet leaves earlier quantities unknown.</small>')


def performance(result, windows=None):
    rows = [(r["ticker"], *(pct(r["returns_pct"][i]) for i in ("1", "5", "21")),
             pct(r["volatility_pct"], signed=False), pct(r["drawdown_pct"])) for r in result["positions"]]
    horizons = [result["horizons"][i] for i in ("1", "5", "21")]
    rows.append(("Holdings", *(pct(h["return_pct"]) for h in horizons),
                 pct(result["totals"]["volatility_pct"], signed=False), pct(result["totals"]["drawdown_pct"])))
    for fund in ("QQQ", "SPY"):
        risk = horizons[-1]["benchmarks"][fund]
        rows.append((fund, *(pct(h["benchmarks"][fund]["return_pct"]) for h in horizons),
                     pct(risk["volatility_pct"], signed=False), pct(risk["drawdown_pct"])))
    return _wrap(_table("Closing price performance", ("Series", "1 session", "5 sessions", "21 sessions",
                        "Volatility", "Max drawdown"), rows) + "<small>USD closes. Risk measures use 21 sessions. "
                        "Volatility is annualized over 252 sessions. Drawdown is the largest decline from a prior "
                        "closing high within this window. A dash means no supported measurement.</small>"
                        + _share_history(result, windows))


def attribution(horizon, benchmark):
    if horizon["reason"]:
        return _wrap(f'<small>{_e(horizon["reason"])}</small>')
    ref = horizon["benchmarks"][benchmark]
    changes = horizon["contributions"]
    gap = {r["ticker"]: r for r in ref["contributions"]}
    html = (f'<h4>{_e(horizon["start"])} to {_e(horizon["end"])}</h4>'
            f'<div class="hp-cards">{_card("Holdings", pct(horizon["return_pct"]), money(horizon["pnl"], signed=True))}'
            f'{_card(benchmark, pct(ref["return_pct"]), "Price return")}'
            f'{_card("Relative return", pct(ref["gap_pct"], unit=" pp"), money(ref["gap_usd"], signed=True))}</div>')
    if ref["reason"]:
        html += f'<small>{_e(benchmark)} · {_e(ref["reason"])} Check benchmark prices in Setup.</small>'
    rows = [(r["ticker"], money(r["pnl"], signed=True), pct(r["contribution_pct"], unit=" pp"),
             money(gap.get(r["ticker"], {}).get("gap_usd"), signed=True),
             pct(gap.get(r["ticker"], {}).get("gap_pct"), unit=" pp")) for r in changes]
    html += _table("Contribution to change", ("Holding", "Price change · USD", "Contribution",
                   f"Gap vs {benchmark}", "Gap contribution"), rows)
    for values, key, total, label in ((changes, "pnl", horizon["pnl"], "net decline"),
                                      (ref["contributions"], "gap_usd", ref["gap_usd"], f"net shortfall vs {benchmark}")):
        detractors = sorted((row for row in values if row[key] < 0), key=lambda row: row[key])[:2]
        if total is None or total >= -0.005 or not detractors or len(values) <= len(detractors):
            continue
        names = " and ".join(_e(row["ticker"]) for row in detractors)
        amount = -sum(row[key] for row in detractors)
        portion = (f'{amount / -total:.1%} of the {label}' if amount <= -total
                   else f'more than the {label} because other positions offset part of it')
        html += f'<div class="hp-notice"><strong>{names}</strong> accounted for {money(amount)}, {portion}.</div>'
    return _wrap(html + "<small>Each gap compares the holding with the same starting dollars in the selected fund. "
                 "Contributions are percentage points of starting stock value. Small differences reflect rounding.</small>")


def stress(result, selected=()):
    totals = result["totals"]
    weights = stock_weights(result)
    rows = [(r["ticker"], pct(weights.get(r["ticker"]), signed=False), money(r["shock_pnl"], signed=True),
             pct(r["impact_pct"]), "—" if r["concentrated"] is None else "Above" if r["concentrated"] else "Within")
            for r in result["positions"]]
    group = [r for r in result["positions"] if r["ticker"] in selected]
    if totals["value"] and 1 < len(group) < len(rows):
        rows.append((" + ".join(r["ticker"] for r in group),
                     pct(sum(weights[r["ticker"]] for r in group), signed=False),
                     money(sum(r["shock_pnl"] for r in group), signed=True),
                     pct(sum(r["impact_pct"] for r in group)), "—"))
    rows.append(("All together", "100%" if totals["value"] is not None else "—",
                 money(totals["shock_pnl"], signed=True), pct(totals["shock_pct"]) if totals["value"] else "—", "—"))
    html = _table("Price shock", ("Move applied to", "Weight", "Change in value", "Portfolio impact", "Size limit"), rows)
    html += (f'<small>The configured size threshold is {result["concentration_pct"]:g}% of stock value. '
             'This flag measures concentration only. Each individual case holds other positions flat.</small>')
    if result["unknown_splits"]:
        html = ("<small>Split checks missing · Verify shares and cost per share. "
                "Price shocks and any correlations are estimates.</small>" + html)
    if result["correlations"]:
        html += '<h4>Co-movement over 21 sessions</h4>' + _table(
            "Daily return correlations", ("Pair", "Correlation", "Both down"),
            [(f'{p["left"]} / {p["right"]}', "—" if p["correlation"] is None else f'{p["correlation"]:.2f}',
              f'{p["down_together"]} of 21') for p in result["correlations"]])
        html += "<small>A few unusually large moves can dominate short-window correlations.</small>"
    return _wrap(html)


def _link(url, label):
    return f'<a href="{_e(url)}" target="_blank" rel="noopener noreferrer">{_e(label)}</a>'


def disclosures(summaries, *, details=True):
    """Render dated independent inputs without substituting them into any verified calculation."""
    if not summaries:
        return ""
    html = ("<h4>Company disclosures · dated reference</h4><small>Transcribed from linked public reports. "
            "Separate from verified Workbench snapshots. Different fiscal calendars and revenue definitions apply. "
            "USD millions except per-share figures.</small>")
    rows = []
    for (ticker, _), s in summaries.items():
        rows.append((ticker, s["end"], s["basis"], f'{s["revenue"]:,.0f}', pct(s["growth"]),
                     pct(s["margin"], signed=False), money(s["eps"]), money(s["prior_eps"])))
    html += _table("Quarterly line items", ("Company", "Quarter end", "Basis", "Revenue", "YoY", "Operating margin",
                   "Diluted EPS", "Year-ago EPS"), rows)
    html += "<h4>Reported earnings and adjustments</h4>"
    html += _table("Earnings bridge", ("Company", "Issuer adj. EPS", "Qtr ex item", "4Q EPS", "4Q ex items",
                   "Price date", "Close", "P/E", "P/E ex items"), [
        (ticker, money(s["issuer_adjusted"]), money(s["adjusted_q"]), money(s["total"]), money(s["adjusted"]),
         s["close_day"] or "—", money(s["close"]), _multiple(s["pe"]), _multiple(s["adjusted_pe"]))
        for (ticker, _), s in summaries.items()])
    html += ("<small>4Q sums four reported quarterly diluted EPS figures, which can differ from annual EPS. "
             "Ex items subtracts only the listed after-tax per-share effects. Four-quarter normalization requires "
             "all four effects. Issuer adjustments follow each company’s own definition. "
             "Multiples use the separately cited historical close. A dash means unavailable.</small>")
    for (ticker, _), s in summaries.items():
        html += f'<div class="hp-source"><strong>{_e(ticker)}</strong> · {_e(s["status"])} · Published {s["released"]}'
        if s["close"]:
            html += ' · ' + _link(s["quote_source"], "Price history")
        if details:
            for day, note, url in s["facts"]:
                html += f'<p>{_link(url, day)} · {_e(note)}</p>'
            html += f'<p><strong>Review question</strong> · {_e(s["question"])}</p>'
        for entry in s["history"]:
            detail = ""
            if entry["effect"] is not None:
                detail = (f' less {money(entry["effect"], signed=True)} = {money(entry["eps"] - entry["effect"])}'
                          f' · {_e(entry["reason"])}')
            html += f'<small>{_link(entry["source"], entry["end"])} · EPS {money(entry["eps"])}{detail}</small>'
        html += '</div>'
    return _wrap(html)
