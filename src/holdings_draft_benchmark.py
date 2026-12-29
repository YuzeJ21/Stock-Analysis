"""Recall a matched forecast before repeating a judgment against the new annual sales model."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from math import ceil, floor

from src import holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_completed_forecasts import completed_scores
from src.holdings_dcf_progress import verified_dcf, year_one
from src.holdings_estimate_benchmark import Score
from src.holdings_expectations import ReportedQuarter, comparable_year_ago
from src.holdings_forecast_offsets import _money, replay
from src.holdings_fundamentals import latest_snapshot, quarter_sources
from src.holdings_hurdle_store import anniversary
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_repeat_evidence import matched_sales
from src.holdings_repeat_scenario import _interim
from src.holdings_revision_learning import Learning
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision

TITLE = "Am I making the same call against the sales model?"


@dataclass(frozen=True)
class Comparison:
    prior: Score | None
    saved: str
    snapshot: str
    target: Decimal
    mix: Fraction
    filed: tuple
    filing: dict
    previous: ReportedQuarter
    learning: Learning | None = None
    first_share: Fraction | None = None
    annual_base: Fraction | None = None
    comparatives: tuple = ()


def _first_share(model):
    """A failed valuation sensitivity must not erase a qualified sales comparison."""
    from src.holdings_dcf_rates import stress
    try:
        stress(model, 0, 0)
        first = Fraction(str(model.model["discounted_fcfs"][0]))
        total = Fraction(str(model.model["enterprise_value"]))
        if 0 < first < total:
            return first / total
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
        return None


def closer(point, mix):
    """The strict side of the midpoint on a whole-cent grid. Keep repeating shares exact."""
    if point == mix:
        return "Always tied"
    cents = (Fraction(point) + Fraction(mix)) * 50
    if point > mix:
        return "At least " + view.exact_usd(Decimal(floor(cents) + 1) / 100)
    return "At most " + view.exact_usd(Decimal(ceil(cents) - 1) / 100)


def _prior_quarter(model, draft, key, year, saves, context):
    """Do not require a previous personal forecast to establish the DCF benchmark."""
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    prior = comparable_year_ago(context["issuers"][key], draft, source, model.inventory, context["now"])
    if not prior:
        return
    q = prior.period
    anchor = original_period_filing(model.inventory, q.end)
    fact = q.facts.get("revenue")
    if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != q.accession
            or anchor["source_url"] != q.source_url or _utc_timestamp(anchor["accepted_at"]) != prior.accepted_at
            or prior.identity != key or prior.accepted_at >= _utc_timestamp(model.filing["accepted_at"])
            or not fact or fact.definition != model.annual.facts["revenue"].definition
            or fact.definition[1] != draft.basis or prior.figures.get(draft.basis) != Decimal(str(fact.value))):
        return
    start, used = _iso_date(model.annual.start), Decimal(0)
    comparatives = ()
    if year:
        match = matched_sales(context, {key: saves}, {key: year}, {key[0]: model}).get(key)
        if not match:
            return
        last = match[1].pairs[-1].prior
        comparatives = tuple(pair.prior for pair in match[1].pairs)
        if prior.accepted_at <= last.accepted_at:
            return
        start, used = _iso_date(last.period.end) + timedelta(days=1), match[1].previous
    if start == _iso_date(q.start) and Fraction(used) + Fraction(prior.figures[draft.basis]) <= year_one(model)[0]:
        return prior, comparatives


def compare(profile, rows, draft, context, state, saves, *, at_lock=False, allow_first=False):
    key = draft.ticker, draft.sec_cik
    earlier = [e for e in rows if (e.ticker, e.sec_cik) == key and e.basis == draft.basis
               and _same_year_interval(e, draft)]
    if ((len(earlier) != 1 and not (at_lock or allow_first)) or key in context["incomplete"] or Decimal(draft.usd) < 0
            or not saves or key not in context["issuers"]):
        return
    through = _utc_timestamp(draft.saved_at) - timedelta(microseconds=1) if at_lock else None
    model, _ = verified_dcf(key, saves, context, state, profile.revision, saved_through=through)
    if not model or _utc_timestamp(model.saved) >= _utc_timestamp(draft.saved_at):
        return
    base, target, _ = year_one(model)
    if min(base, target) <= 0:
        return
    try:
        year = _interim(model, key, saves, context)
    except ValueError:
        return
    reports = year.reports if year else ()
    anchor = reports[-1].period.end if reports else model.annual.end
    index = len(reports)
    days = (anniversary(_iso_date(model.annual.end), 1) - _iso_date(draft.end)).days
    if (index >= 3
            or _iso_date(anchor) + timedelta(days=1) != _iso_date(draft.start)
            or not 71 * (3-index) <= days <= 106 * (3-index)
            or any(q.accepted_at >= _utc_timestamp(draft.saved_at) for q in reports)):
        return
    matched = _prior_quarter(model, draft, key, year, saves, context)
    if not matched:
        return
    previous, comparatives = matched
    if previous.figures[draft.basis] <= 0:
        return
    mix = Fraction(target) * Fraction(previous.figures[draft.basis]) / Fraction(base)
    if year and Fraction(year.filed) + mix > target:
        return
    prior, learning = None, None
    if len(earlier) == 1:
        paths = {}
        scores, _ = completed_scores(key, earlier, saves, context, state, profile.revision, paths=paths)
        if (len(scores) == 1 and scores[0].closing.filing == model.filing and scores[0].closing.actual == base
                and scores[0].closing.reports[index] == scores[0].report == previous):
            prior = scores[0]
            from src.holdings_revision_learning import assess
            try:
                learning = assess(prior, paths[key], saves, context)
            except (ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError, RecursionError):
                # A valid quarter comparison does not require adjacent DCF revisions.
                pass
    if prior or at_lock or allow_first:
        return Comparison(prior, model.saved, model.snapshot_sha256, target, mix, tuple(reports),
                          model.filing, previous, learning, _first_share(model), Fraction(base), comparatives)


def preview(st, profile, rows, draft, context, guidance=None):
    source = context["snapshots"].get((draft.ticker, draft.sec_cik))
    if not source:
        return ()
    saves = (latest_snapshot(source), *getattr(source, "retained", ()))
    result = compare(profile, rows, draft, context, st.session_state, saves, allow_first=True)
    if not result:
        return ()
    prior = result.prior
    token = _scope(result)
    from src.holdings_draft_sales_plan import render as sales_plan
    sales_plan(st, draft, result, guidance, token)
    from src.holdings_profit_hurdle import preview as profit_hurdle
    profit_hurdle(st, draft, result, token)
    if not prior:
        return profile.revision, _monitor_revision(st), token
    point = Fraction(draft.usd)
    old = Fraction(prior.entry.usd)
    lines = [(prior.entry.end, _money(old), _money(prior.original), _money(old-prior.original, True),
              "Filed " + _money(prior.actual)),
             (draft.end, _money(point), _money(result.mix), _money(point-result.mix, True),
              closer(point, result.mix))]
    fields = ("Quarter end", "My estimate", "Model mix", "My difference", "Prior result or sales to beat model")
    st.html(view._wrap(view._table(TITLE, fields, lines)))
    repeated = (point-result.mix) * (old-prior.original) > 0
    direction = "Both estimates are above the model. " if point > result.mix else "Both estimates are below the model. "
    saved = prior.gain(prior.original)
    st.caption((direction if repeated else "") + "Last year’s quarterly error saved against the model was "
               + _money(saved, True) + ". The new threshold excludes ties and uses whole cents. "
               "Each model uses its own preceding year’s quarterly sales share.")
    try:
        model, mine, *_ = replay((prior,))
    except ValueError:
        st.caption("The earlier model cannot support a full-year replay.")
    else:
        if saved <= 0 and mine.annual < model.annual:
            st.caption("Last year the annual replay looked better only because errors cancelled. "
                       "What evidence supports the difference in this draft?")
    if result.learning:
        from src.holdings_revision_rehearsal import render as rehearsal
        rehearsal(st, draft, result, token)
    with st.expander("Check the two models and original reports"):
        st.text(f"Earlier model · {prior.saved} · Annual target {_money(prior.closing.target)}\n"
                f"Current model · {result.saved} · Annual target {_money(result.target)}", width="stretch")
        for filing in (prior.filing, prior.closing.filing):
            st.link_button("Model base 10-K · "+filing["period_end"], filing["source_url"], key=token+filing["period_end"])
        for q in (prior.prior, prior.report, *result.filed):
            st.link_button("Original 10-Q · "+q.period.end, q.period.source_url, key=token+q.period.end)
    return profile.revision, _monitor_revision(st), token


def still_matches(root, fd, profile, rows, draft, context, now, state, receipt):
    version, monitor, token = receipt
    if (not context or state is None or profile.revision != version or monitor_cache_revision(fd, "local") != monitor):
        return False
    saves = list_research_contexts(profile_key="local", ticker=draft.ticker, sec_cik=draft.sec_cik,
                                   project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    result = compare(profile, rows, draft, dict(context, now=now), state, saves, allow_first=True)
    return bool(result and _scope(result) == token)
