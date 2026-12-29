"""Compare locked estimates to the sales mix implied by the annual model known at each decision."""
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal, localcontext
from fractions import Fraction

from src import holdings_expectations as forecasts, holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dcf_progress import verified_dcf, year_one
from src.holdings_post_earnings import _checked_inventory
from src.holdings_repeat_evidence import matched_sales
from src.holdings_repeat_scenario import _interim

TITLE = "My estimates against the model available at lock"


def _amount(value):
    with localcontext() as ctx:
        ctx.prec = 64
        return Decimal(value.numerator) / value.denominator


@dataclass(frozen=True)
class ClosedYear:
    filing: dict
    target: Decimal
    actual: Decimal
    reports: tuple[forecasts.ReportedQuarter, ...]


@dataclass(frozen=True)
class Score:
    entry: forecasts.Expectation
    saved: str
    filing: dict
    prior: forecasts.ReportedQuarter
    report: forecasts.ReportedQuarter
    previous: Decimal
    actual: Decimal
    original: Fraction
    revised: Fraction | None
    revised_at: str
    closing: ClosedYear | None = None
    following: tuple[tuple[forecasts.ReportedQuarter, forecasts.ReportedQuarter], ...] = ()
    preceding: tuple[tuple[forecasts.ReportedQuarter, forecasts.ReportedQuarter], ...] = ()

    def gain(self, reference):
        return abs(reference - Fraction(self.actual)) - abs(Fraction(self.entry.usd) - Fraction(self.actual))

    def winner(self, reference):
        if reference is None:
            return "—"
        saved = self.gain(reference)
        return "My estimate" if saved > 0 else "Model mix" if saved < 0 else "Tied"

    @property
    def advantage(self):
        return 100 * self.gain(self.original) / Fraction(self.previous)


def sales_mix(entry, saved, filing, prior, q, base, target, *, revision=None, closing=None):
    previous = prior.figures[entry.basis]
    share = Fraction(previous) / Fraction(base)
    revised, stamp = None, ""
    if revision and revision[0] > 0 and _utc_timestamp(entry.saved_at) < _utc_timestamp(revision[1]):
        revised, stamp = share * Fraction(revision[0]), revision[1]
    return Score(entry, saved, filing, prior, q, previous, q.figures[entry.basis],
                 share * Fraction(target), revised, stamp, closing)


def score(entry, model, q, pair, current, now):
    lock = _utc_timestamp(entry.saved_at)
    key = entry.ticker, entry.sec_cik
    tag = model.annual.facts["revenue"].definition
    base, target, _ = year_one(model)
    if (not q.matches(entry) or pair.prior.identity != key or pair.previous <= 0 or Decimal(entry.usd) < 0
            or min(base, target) <= 0 or q.period.facts["revenue"].definition != tag or entry.basis != tag[1]
            or pair.prior.period.facts["revenue"].definition != tag or entry.basis in q.conflicts
            or entry.basis in pair.prior.conflicts or q.figures[entry.basis] != pair.current
            or pair.prior.figures.get(entry.basis) != pair.previous
            or not pair.prior.accepted_at < _utc_timestamp(model.saved) < lock < q.accepted_at <= now):
        return
    revision = None
    if (current and current.filing == model.filing and current.annual.facts["revenue"] == model.annual.facts["revenue"]
            and lock < _utc_timestamp(current.saved) <= now):
        _, changed, _ = year_one(current)
        revision = changed, current.saved
    return sales_mix(entry, model.saved, model.filing, pair.prior, q, base, target, revision=revision)


def _company(key, entries, saves, context, state, revision, *, operating=None):
    checked = _checked_inventory(context["issuers"][key], context["inventories"].get(key),
                                 context["checks"].get(key, {}), context["coverage"].get(key), context["now"])
    anchor = checked and checked["latest"].get("annual")
    if not anchor:
        return
    ends = {p["period_end"] for p in checked["periods"]["quarterly"] if p["period_end"] > anchor["period_end"]}
    entries = [e for e in entries if e.end in ends and e.start > anchor["period_end"]]
    if not entries:
        return
    current, _ = verified_dcf(key, saves, context, state, revision)
    matches = {}
    for entry in entries:
        # Bound model choice, but reconcile all retained filings including later corrections.
        through = _utc_timestamp(entry.saved_at) - timedelta(microseconds=1)
        model, _ = verified_dcf(key, saves, context, state, revision, saved_through=through)
        if not model:
            continue
        if model.snapshot_sha256 not in matches:
            try:
                year = _interim(model, key, saves, context)
            except ValueError:
                continue
            if not year:
                continue
            matches[model.snapshot_sha256] = matched_sales(context, {key: saves}, {key: year}, {key[0]: model}).get(key)
        checked = matches[model.snapshot_sha256]
        if not checked:
            continue
        case, pace = checked
        for i, (q, pair) in enumerate(zip(case.year.reports, pace.pairs, strict=True)):
            if q.period.end == entry.end:
                row = score(entry, model, q, pair, current, context["now"])
                if row:
                    if operating is not None:
                        from src.holdings_filing_impact import basis
                        operating[entry.end] = basis(row, model, case.year, pace)
                    later = zip(case.year.reports[i+1:], pace.pairs[i+1:], strict=True)
                    earlier = zip(case.year.reports[:i], pace.pairs[:i], strict=True)
                    yield replace(row, following=tuple((p.prior, report) for report, p in later),
                                  preceding=tuple((p.prior, report) for report, p in earlier))


def _pp(value):
    if 0 < abs(value) < Fraction(1, 200):
        return ("+" if value > 0 else "−") + "<0.01 pp"
    return view.pct(_amount(value), unit=" pp")


def _detail(st, row, token):
    st.text(f"Model saved {row.saved} · Estimate locked {row.entry.saved_at}\n"
            f"Prior-year sales {view.exact_usd(row.previous)} · Report accepted {row.report.accepted_at.isoformat()}",
            width="stretch")
    with st.container(horizontal=True):
        st.link_button("Annual sales base · "+row.filing["period_end"], row.filing["source_url"], key=token+"-year")
        if row.closing:
            filing = row.closing.filing
            st.link_button("Closing 10-K · "+filing["period_end"], filing["source_url"], key=token+"-closing")
        for report in (row.prior, row.report):
            st.link_button("10-Q · "+report.period.end, report.period.source_url, key=token+report.period.end)
    if row.revised is not None:
        timing = ("at or after the filing" if _utc_timestamp(row.revised_at) >= row.report.accepted_at else
                  "after lock and before the filing")
        note = ("Using it changes which estimate appears closer." if row.winner(row.revised) != row.winner(row.original)
                else "It leaves the comparison unchanged.")
        st.caption(f"Later model saved {row.revised_at}, {timing}. Its implied amount is "
                   f"{view.money(_amount(row.revised))}. {note} The score above stays tied to the earlier model.")
    for label, amount in (("Before the lesson", row.entry.before_lesson_usd),
                          ("Before filing review", row.entry.before_review_usd)):
        if amount:
            earlier = Fraction(amount)
            st.text(f"{label} · {view.exact_usd(Decimal(amount))} · Error saved by locking the final estimate "
                    f"{view.money(_amount(row.gain(earlier)), signed=True)}", width="stretch")
            st.caption("This starting amount was recalled by the owner. The difference cannot establish why "
                       "the forecast changed.")


def render(st, profile, root, history, context, *, summaries=None):
    try:
        entries, _ = forecasts.expectations(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Check the private forecast record before comparing locked estimates.")
        return
    scores, summary, paths = {}, [], {}
    selection = st.radio("Sales forecast comparison", ("Current", "Latest completed 10-K", "Open forecasts",
                                                      "Reporting window"),
                         horizontal=True, key="hp-benchmark-year")
    if selection == "Reporting window":
        from src.holdings_reporting_window import render as review_window
        review_window(st, profile, root, context, history, entries, summaries)
        return
    if selection == "Open forecasts":
        from src.holdings_open_benchmark import render as open_forecasts
        open_forecasts(st, profile, root, context, history, entries, summaries)
        return
    completed = selection == "Latest completed 10-K"
    if completed:
        st.caption("Recheck the last completed fiscal year against its preceding 10-K and the sales repeated in "
                   "the closing 10-K. Later models stop before fiscal year end. Both years need all three original "
                   "10-Qs. A later comparative cannot stand in for an original report. No fourth quarter is "
                   "inferred. Older saves can dispute a figure but cannot fill a gap.")
    for position in profile.positions:
        key = position.identity
        candidates = [e for e in entries if (e.ticker, e.sec_cik) == key and e.basis in guidance._REVENUE
                      and _utc_timestamp(e.saved_at) <= context["now"]]
        rows = ()
        if candidates and key in context["issuers"] and key not in context["incomplete"] and history.get(key):
            if completed:
                from src.holdings_completed_forecasts import completed_scores
                rows, issue = completed_scores(key, candidates, history[key], context, st.session_state,
                                               profile.revision, paths=paths)
                if issue:
                    st.caption(f"{key[0]} · {issue}")
            else:
                rows = tuple(_company(key, candidates, history[key], context, st.session_state, profile.revision))
        scores.update({f"{key[0]} · {r.entry.end}": r for r in rows})
        names = [r.winner(r.original) for r in rows]
        changed = sum(r.revised is not None and r.winner(r.original) != r.winner(r.revised) for r in rows)
        summary.append((key[0], len(rows), names.count("My estimate"), names.count("Model mix"), names.count("Tied"),
                        changed, len(candidates)-len(rows)))
    fields = ("Holding", "Scored", "My estimate closer", "Model closer", "Tied", "Changed with later model", "Unscored")
    st.html(view._wrap(view._table("Sales forecast comparison by holding", fields, summary)))
    st.caption("Only comparable direct quarters in the selected model year count. Unscored includes open and other "
               "sales estimates, missing statements and quarters without a verified model saved before lock. "
               "No market price is needed.")
    if not scores:
        return
    rows = [(label, view.exact_usd(r.actual), view.exact_usd(Decimal(r.entry.usd)), view.money(_amount(r.original)),
             r.winner(r.original), _pp(r.advantage), r.winner(r.revised)) for label, r in scores.items()]
    columns = ("Holding and end", "Actual", "My estimate", "DCF mix", "Closer at lock", "Error saved",
               "Later model · unscored")
    st.html(view._wrap(view._table(TITLE, columns, rows)))
    st.caption("The baseline applies last year’s share for this quarter to the annual target saved before lock. "
               "Positive error saved means your estimate reduced absolute error, in percentage points of year-over-year "
               "sales growth. Comparisons use unrounded amounts. The last column changes only the model.")
    token = _scope("model-benchmark", profile.revision, scores)
    from src.holdings_guidance_learning import render as guidance_history
    guidance_history(st, root, scores, token)
    if completed:
        from src.holdings_revision_learning import render as learn
        learn(st, root, context, scores, paths, history, token)
    if summaries and len(scores) > 1 and st.checkbox(
            "Do I repeat the same forecast error across linked businesses?", key=token+"-links"):
        from src.holdings_linked_forecast_errors import render as linked
        linked(st, profile, root, context, summaries, tuple(scores.values()), token)
    label = st.selectbox("Trace a quarterly forecast comparison", tuple(scores), key=token+"-trace")
    _detail(st, scores[label], _scope(token, label))
    from src.holdings_profit_hurdle import reported
    reported(st, scores[label], _scope(token, label, "profit-hurdle"))
    from src.holdings_profit_followup import render as follow_profit
    follow_profit(st, scores[label], _scope(token, label, "profit"))
    if scores[label].closing:
        from src.holdings_forecast_offsets import render as offsets
        offsets(st, scores[label], tuple(scores.values()), _scope(token, label, "offsets"))
