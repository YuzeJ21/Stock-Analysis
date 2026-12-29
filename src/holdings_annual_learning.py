"""Learn from a complete sequence of comparable year-one sales paths before the next fiscal close."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from itertools import pairwise

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dcf_outcomes import _outcome
from src.holdings_fundamentals import _source_retained
from src.holdings_valuation_history import _replay


@dataclass(frozen=True)
class Estimate:
    saved: str
    requested: float
    applied: float
    amount: Decimal
    margin: Decimal


def trajectory(candidates, annual, outcome, checked, *, allow_single=False):
    """Exclude a whole comparison if ordering or a retained version's applied path cannot be reproduced."""
    if not candidates or (len(candidates) < 2 and not allow_single):
        return ()
    rows = []
    try:
        seen = set()
        for when, save, row in sorted(candidates, key=lambda v: v[0]):
            period = row["annual"]
            if (when in seen or when < _utc_timestamp(outcome.old["accepted_at"])
                    or not _source_retained(period, save["context"]["filing_inventory"], checked)
                    or _utc_timestamp(save["observed_at"]) < _utc_timestamp(outcome.old["accepted_at"])
                    or (period.accession, period.source_url, period.start, period.end, period.currency)
                    != (annual.accession, annual.source_url, annual.start, annual.end, "USD")
                    or period.facts["revenue"] != annual.facts["revenue"]):
                return ()
            seen.add(when)
            replay = _replay(save, row)
            if not replay:
                return ()
            item = _outcome(save["saved_at"], outcome.old, outcome.current, outcome.progress, replay, None)
            with localcontext() as ctx:
                ctx.prec = 64
                amount = outcome.progress.prior_usd * (1+Decimal(str(item.growth[0])))
                rows.append(Estimate(item.saved, item.requested, item.growth[0],
                                     amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
                                     Decimal(str(item.margin))))
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError, RecursionError):
        return ()
    return tuple(rows) if rows[-1].saved == outcome.saved else ()


def assess(rows, progress):
    first, last = rows[0].amount, rows[-1].amount
    actual = progress.current_usd
    halfway = (first+last)/2
    choices = (("First", first), ("Half change", halfway), ("Last", last), ("Flat sales", progress.prior_usd))
    errors = {k: abs(x-actual) for k, x in choices}
    advantage = errors["First"]-errors["Last"]
    label = ("Same estimate" if first == last else "Closer" if advantage > 0 else "Farther" if advantage < 0 else "Tied")
    closest = " / ".join(k for k, v in errors.items() if v == min(errors.values()))
    return label, advantage, closest, choices


def summary(st, revisions, outcomes):
    rows, differences = [], []
    for ticker, series in revisions.items():
        if not series:
            continue
        item = outcomes[ticker]
        label, change, closest, _ = assess(series, item.progress)
        count = sum(a.amount != b.amount for a, b in pairwise(series))
        points = change*100/item.progress.prior_usd
        if series[0].amount != series[-1].amount:
            differences.append(points)
        rows.append((ticker, item.current["period_end"], count, view.money(series[0].amount),
                     view.money(series[-1].amount), label, view.pct(points, unit=" pp"), closest))
    st.caption("Earliest and last retained models use the same original 10-K and were saved before the next fiscal "
               "year’s last date. This table tests applied year-one sales. Hypothetical cases may represent different "
               "scenarios. Their order alone cannot establish that you revised your beliefs.")
    missing = sorted(name for name, series in revisions.items() if not series)
    if missing:
        st.caption("Need two or more reproducible models with distinct save times · " + ", ".join(missing))
    if not rows:
        return
    fields = ("Holding", "Fiscal end", "Changes", "First sales", "Last sales", "Last vs first", "Error saved", "Closest")
    st.html(view._wrap(view._table("Did later sales assumptions reduce the error?", fields, rows)))
    st.caption("Error saved is the reduction in absolute sales error divided by prior annual sales, in percentage "
               "points of growth. Half change uses the midpoint of the two sales amounts. Flat sales repeats "
               "the prior year. Select a holding below to check each save and the original filings.")
    if len(differences) >= 2:
        st.text(f"Distinct first and last estimates · {len(differences)} holdings · "
                f"{sum(x > 0 for x in differences)} closer · {sum(x < 0 for x in differences)} farther · "
                f"{sum(x == 0 for x in differences)} tied\n"
                f"Average error saved · {view.pct(sum(differences)/len(differences), unit=' pp')} "
                "· One result per holding, equally weighted.", width="stretch")


def detail(st, issuer, item, series, root, now, revision, saves, inventory):
    actual = item.progress.current_usd
    history = []
    previous = None
    for row in series:
        error = row.amount-actual
        saved = "—" if previous is None else view.money(previous-abs(error), signed=True)
        history.append((row.saved, view.pct(100*row.requested), view.pct(100*row.applied), view.money(row.amount),
                        view.money(error, signed=True), saved))
        previous = abs(error)
    fields = ("Saved UTC", "Entered growth", "Applied growth", "Projected sales", "Estimate minus filed", "Error saved")
    st.html(view._wrap(view._table(f"Sales estimate history for {issuer.ticker}", fields, history)))
    st.caption("Here, error saved compares consecutive models in USD. A positive estimate minus filed means the "
               "projection was too high. A new save with unchanged sales adds no independent observation.")
    _, _, _, choices = assess(series, item.progress)
    values = [(k, view.exact_usd(v), view.exact_usd(abs(v-actual))) for k, v in choices]
    st.html(view._wrap(view._table("Alternatives on the same reported year",
                                  ("Method", "Projected sales", "Absolute error"), values)))
    token = _scope(issuer.ticker, issuer.sec_cik, series, item, revision)
    if st.checkbox("Did the sales revision also improve my cash forecast?", key=token+"-cash"):
        from src.holdings_annual_cash import render
        render(st, issuer.ticker, item, series, token)
    if root and st.checkbox("Did the revision beat updating just the filed quarters?", key=token+"-updates"):
        from src.holdings_annual_updates import render
        render(st, issuer, item, series, root, now, saves, inventory, token)
    if st.checkbox("Challenge the reasoning behind these sales estimates", key=token+"-challenge"):
        _challenge(st, issuer, item, series, root, now, token)


def recall(st, issuer, selected, root, now, token):
    drafts = "", ""
    if root and st.checkbox("Recall the thesis available at that save", key=_scope(token, selected, "recall")):
        from src.company_research_notes import CompanyNotesScope, load_company_notes
        from src.holdings_valuation_memory import thesis_window
        try:
            notes = load_company_notes(CompanyNotesScope("local", issuer.ticker, issuer.sec_cik), project_root=root)
            window = thesis_window(notes.journal, _utc_timestamp(selected), now)
        except (OSError, ValueError, RecursionError, OverflowError):
            window = None
        if window:
            assumption = next((r for r in reversed(window.before) if r.entry_type == "assumption"), window.thesis)
            counter = next((r for r in reversed(window.before) if r.entry_type == "counter_thesis"), None)
            st.text(f"Recorded before the model · {assumption.recorded_at}\n{assumption.summary}", width="stretch")
            if counter:
                st.text(f"Counterargument · {counter.recorded_at}\n{counter.summary}", width="stretch")
            source = assumption.summary, counter.summary if counter else ""
            if any(len(t) > 400 for t in source):
                st.caption("Long entries stay above in full. Summarize them in the empty box before asking.")
            drafts = tuple(t if len(t) <= 400 else "" for t in source)
        else:
            st.caption("No verified thesis available before this save. Supply two explanations to compare.")
    return drafts


def _challenge(st, issuer, item, series, root, now, token):
    from src.holdings_dcf_challenge import _observations
    from src.holdings_shared_theses import ask_about_results

    selected = st.selectbox("Use reasoning from before this model", [r.saved for r in series], key=token+"-model")
    drafts = recall(st, issuer, selected, root, now, token)
    observations = _observations(item)
    for code, (day, line, _) in observations.items():
        st.text(f"{code} · Filed evidence · {day} · {line}", width="stretch")
    st.caption("Edit both explanations before asking. Only those two boxes and the dated annual observations shown "
               "above go to this Mac’s on-device model on request. The model can choose a question or abstain. "
               "It does not choose a forecast or change the error calculation.")
    ask_about_results(st, _scope(token, selected, drafts), observations, {"A": "annual sales", "B": "operating margin"},
                      "Reasoning to challenge", "Ask this Mac about the annual result", "hp-annual-revision-challenge",
                      drafts=drafts)
