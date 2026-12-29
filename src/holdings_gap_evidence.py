"""Revisit the operating tests on either side of an owner's dated joint-gap note."""
from datetime import timedelta

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_business_question import compare_reports
from src.holdings_expectations import _direct_quarter, comparable_year_ago
from src.holdings_explanation_search import _RISING
from src.holdings_fundamentals import quarter_sources
from src.holdings_release_claims import YEAR_OVER_YEAR
from src.holdings_shared_theses import ask_about_results
from src.holdings_thesis_filings import filing_prediction

_PHASES = ("Last 10-Q public before note", "First 10-Q public after note")


def _nearest(inv, stamp, later):
    rows = [*inv["periods"]["quarterly"], *(g for g in inv.get("metadata_gaps", ())
                                           if g["form"] in ("10-Q", "10-Q/A"))]
    dated = ((_utc_timestamp(r["accepted_at"]), r) for r in rows)
    eligible = [(t, r) for t, r in dated if (t >= stamp if later else t <= stamp)]
    if not eligible:
        return None, "No retained 10-Q on this side of the note."
    boundary = (min if later else max)(d for d, _ in eligible)
    nearest = [r for d, r in eligible if d == boundary]
    if boundary == stamp or len(nearest) != 1:
        return None, "Tied acceptance time. Ordering is uncertain."
    row = nearest[0]
    if row["form"] != "10-Q" or original_period_filing(inv, row["period_end"]) != row:
        return None, "Nearest quarterly filing is amended or incomplete."
    return row, ""


def evaluate(link, saved_at, watchlist, now, later):
    prediction = filing_prediction(link.test)
    if not prediction:
        return None, "Test has no standalone quarterly direction."
    if link.identity not in watchlist:
        return None, "Verify this holding and its filings."
    issuer, _, load = watchlist[link.identity]
    record = load()
    stamp = _utc_timestamp(saved_at)
    if (not record.statement or record.coverage != "Checked" or not record.saves or not record.inventory
            or stamp > now):
        return None, record.issue or "Check current filing coverage and statements."
    inv = record.inventory
    anchor, issue = _nearest(inv, stamp, later)
    if not anchor:
        return None, issue
    source = quarter_sources({link.identity: record.saves[0]}, {link.identity: record.saves})[link.identity]
    current, issue = _direct_quarter(issuer, source, inv, now, anchor["period_end"])
    if not current or current.accepted_at != _utc_timestamp(anchor["accepted_at"]):
        return None, issue or "Verify the nearest quarter."
    subject, verb, period = prediction
    if period == YEAR_OVER_YEAR:
        prior = comparable_year_ago(issuer, current.period, source, inv, now)
    else:
        end = _iso_date(current.period.start) - timedelta(days=1)
        prior, _ = _direct_quarter(issuer, source, inv, now, str(end))
    parsed = (((subject, verb in _RISING),), period)
    answer = compare_reports(link.identity, parsed, inv, prior, current, require_latest=False)
    return (None, answer.issue) if answer.issue else (answer, "")


def readings(link, note, watchlist, now):
    before = evaluate(link, note.saved_at, watchlist, now, False)
    after = evaluate(link, note.saved_at, watchlist, now, True)
    start, end = before[0], after[0]
    if start and end and (start.facts[0].basis != end.facts[0].basis
                          or start.reports[-1].period.end >= end.reports[-1].period.start):
        after = None, "Definition changed or periods overlap."
    return before, after


def render(st, group, notes, watchlist, now, token, *, focused=False, root=None):
    options = {f"{r.left} / {r.right} · {r.saved_at}": r for r in reversed(notes)}
    selected = next(iter(options)) if focused else st.selectbox(
        "Revisit a note against quarterly results", list(options), index=None, key=_scope(token, group, tuple(options)))
    if selected not in options:
        return
    note = options[selected]
    scope = _scope(token, note)
    rows, answers = [], {}
    for link in group.links:
        if link.ticker not in (note.left, note.right):
            continue
        for phase, (value, issue) in zip(_PHASES, readings(link, note, watchlist, now), strict=True):
            if not value:
                rows.append((link.ticker, phase, "—", "—", "Unknown", issue))
                continue
            fact = value.facts[0]
            report = value.reports[-1]
            verdict = "Condition met" if fact.matches else "Flat" if fact.before == fact.after else "Other direction"
            rows.append((link.ticker, phase, report.period.end, report.accepted_at.isoformat(), verdict, fact.statement))
            answers.setdefault(phase, {})[link.ticker] = value
    fields = ("Company", "Evidence", "Quarter end", "Accepted UTC", "Disproof test", "Reported change")
    st.html(view._wrap(view._table("Operating evidence around the saved interpretation", fields, rows)))
    st.caption("Dates refer to SEC acceptance. A later publication may describe a period that had already ended. "
               "Only the saved link's explicit direction is compared. Your interpretation is never scored. "
               "A missing or amended quarter cannot be replaced with a more convenient one.")
    if not answers:
        return
    if root and _PHASES[1] in answers:
        from src.holdings_pair_forecasts import history
        history(st, root, group, note, watchlist, now, scope)
    choices = list(answers)
    selected = st.selectbox("Inspect evidence from one side of the note", choices, index=len(choices)-1 if focused else 0,
                            key=scope+"-side")
    if selected not in answers:
        return
    observations, labels = {}, {}
    for code, (name, row) in zip("AB", answers[selected].items()):
        observations[code] = row.reports[-1].accepted_at.date(), row.text, ""
        labels[code] = name
        st.text(f"{code} · {name}\n{row.text}", width="stretch")
        with st.container(horizontal=True):
            for r in row.reports:
                st.link_button(f"{name} · Inspect {r.period.end}", r.period.source_url,
                               key=_scope(scope, selected, name, r.period.end))
    if not st.checkbox("Ask a question about these reported changes", key=_scope(scope, selected, observations)):
        return
    st.caption("Only the selected side's dated observations and the two explanations below go to the on-device "
               "model on request. Edit the original note first to omit any personal details. No prices, counts "
               "or roles are added automatically.")
    ask_about_results(st, _scope(scope, selected, observations), observations, labels, "Interpretation to question",
                      "Ask this Mac about this evidence", "hp-gap-evidence", drafts=(note.interpretation, ""))
