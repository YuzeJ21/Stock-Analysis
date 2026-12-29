"""Check a repeated-error scenario against matched filings and the reasoning available at each save."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_annual_learning import recall
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import progress_for_year
from src.holdings_fundamentals import quarter_sources
from src.holdings_sales_pace import compare
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices, ask_about_results


@dataclass(frozen=True)
class Check:
    pairs: tuple
    actual: Decimal
    original: Decimal
    replay: Decimal
    closer: str


def check(case, pace, revised, *, new_only):
    """Scale both targets by exactly the same prior-quarter mix, never by an annualized run rate."""
    pairs = tuple((q, p) for q, p in zip(case.year.reports, pace.pairs, strict=True)
                  if not new_only or q.accepted_at > _utc_timestamp(case.saved))
    return totals(case, pairs, revised)


def totals(case, pairs, revised):
    with localcontext() as ctx:
        ctx.prec = 64
        old = sum((p.previous for _, p in pairs), Decimal(0))
        if old <= 0:
            return None
        value = sum(p.current for _, p in pairs)
        first, second = case.target * old, revised * old
        diff = abs(value * case.base - first) - abs(value * case.base - second)
        label = ("Same path" if first == second else "Repeat" if diff > 0 else "Saved" if diff < 0 else "Tied")
        return Check(pairs, value, first / case.base, second / case.base, label)


def _exposure(st, values, day, matches):
    groups = {k: [] for k in ("Repeat closer · lower sales", "Repeat closer · higher sales", "Saved closer",
                              "Tied or same", "No comparison")}
    for name in values:
        row = matches.get(name)
        if row is None:
            key = "No comparison"
        elif row.closer == "Repeat":
            key = "Repeat closer · lower sales" if row.replay < row.original else "Repeat closer · higher sales"
        elif row.closer == "Saved":
            key = "Saved closer"
        else:
            key = "Tied or same"
        groups[key].append(name)
    rows = [(k, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1]))
            for k, names in groups.items()]
    st.html(view._wrap(view._table("Stock exposure to the closer path since the save",
                                  ("New reports only", "Holdings", "Weight"), rows)))
    st.caption(f"Stock weights at the {day} close use the entire confirmed portfolio. Holdings without an eligible "
               "new report stay in the last row.")


def _challenge(st, issuer, item, case, row, root, now, revision):
    observations, labels = {}, {}
    for code, (q, pair) in zip("ABC", row.pairs):
        prior = pair.prior.period
        line = (f"Quarterly sales from {q.period.start} to {q.period.end} were {view.exact_usd(pair.current)}. "
                f"Sales from {prior.start} to {prior.end} were {view.exact_usd(pair.previous)}.")
        labels[code] = f"the quarter ended {q.period.end}"
        observations[code] = q.accepted_at.date(), line, ""
    token = _scope("repeat-challenge", issuer.ticker, issuer.sec_cik, item.saved, case.saved, row, revision)
    st.text(f"{issuer.ticker} · Compare reasoning before each model with the same new filings", width="stretch")
    for code, (q, pair) in zip(observations, row.pairs, strict=True):
        day, line, _ = observations[code]
        st.text(f"{code} · Accepted {day} UTC · {line}", width="stretch")
        with st.container(horizontal=True):
            for source in (pair.prior, q):
                st.link_button(f"{code} · 10-Q · {source.period.end}", source.period.source_url,
                               key=token+code+source.period.end)
    if not st.checkbox("Challenge my reasoning with these new filings", key=token+"-open"):
        return
    selected = st.selectbox("Read reasoning before this save", (item.saved, case.saved), key=token+"-save")
    drafts = recall(st, issuer, selected, root, now, token)
    st.caption("Only the two editable explanations and the dated sales observations above go to the on-device "
               "model when requested. It may select one observation and a question, or abstain. "
               "The calculations, filings and saved reasoning remain unchanged.")
    ask_about_results(st, _scope(token, selected, drafts), observations, labels, "Reasoning to retest",
                      "Ask this Mac about the new filings", "hp-repeat-question", drafts=drafts)


def matched_sales(context, history, interims, cases):
    """One checked set of current and year-ago receipts for the portfolio and the linked view."""
    matches = {}
    for key, year in interims.items():
        ticker = key[0]
        case = progress_for_year(cases[ticker], year)
        saves = history[key]
        source = quarter_sources({key: saves[0]}, {key: saves})[key]
        issuer = context["issuers"][key]
        if key != (issuer.ticker, issuer.sec_cik) or any(q.identity != key for q in year.reports):
            continue
        pace = compare(case, issuer, source, cases[ticker].inventory, context["now"])
        if pace:
            matches[key] = case, pace
    return matches


def render(st, profile, root, context, history, interims, cases, results, outcomes, name, *, matches=None):
    if matches is None:
        matches = matched_sales(context, history, interims, cases)
    rows, new, detail = [], {}, None
    for key, year in interims.items():
        ticker = key[0]
        if key not in matches:
            st.caption(f"{ticker} · Check prior-year quarters before comparing the two paths.")
            continue
        case, pace = matches[key]
        issuer = context["issuers"][key]
        revised = results[ticker].revised
        all_reports = check(case, pace, revised, new_only=False)
        latest = check(case, pace, revised, new_only=True)
        if latest:
            new[ticker] = latest
        rows.append((ticker, case.saved[:10], year.reports[-1].period.end, all_reports.closer,
                     len(latest.pairs) if latest else "—", view.money(latest.actual) if latest else "—",
                     view.money(latest.original) if latest else "—", view.money(latest.replay) if latest else "—",
                     latest.closer if latest else "Unknown"))
        if name == ticker and latest:
            detail = issuer, case, latest
    if not rows:
        return
    columns = ("Stock", "Model saved", "Through", "Closer YTD", "New quarters", "New sales", "Saved path",
               "Repeat path", "Closer on new sales")
    st.html(view._wrap(view._table("Sales evidence since the current model was saved", columns, rows)))
    st.caption("Year to date includes quarters already public at the save. The last five columns use only "
               "10-Qs accepted strictly afterward. Each path takes last year’s share of sales for the matched "
               "quarters. Closer means a smaller absolute gap before rounding. Timing can change, so this "
               "cannot establish a full-year outcome or explain its cause.")
    values, day = _prices(profile, context["checks"], context["now"])
    if values:
        _exposure(st, values, day, new)
    if detail:
        issuer, case, latest = detail
        _challenge(st, issuer, outcomes[name], case, latest, root, context["now"], profile.revision)
    else:
        st.caption(f"{name} · No comparable post-save sales with a positive prior base. Trace another holding above.")
