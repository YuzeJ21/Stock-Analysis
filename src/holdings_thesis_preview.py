"""Test an owner-defined warning before locking a draft. Never edit the thesis or the review threshold."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_research_notes import CompanyNotesScope, load_company_notes
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_explanation_search import _RISING
from src.holdings_fundamentals import quarter_sources
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_intelligence import _recorded, latest_thesis_item
from src.holdings_release_claims import YEAR_OVER_YEAR
from src.holdings_staggered_results import segments
from src.holdings_thesis_filings import _SALES, filing_prediction
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision


@dataclass(frozen=True)
class WarningTest:
    thesis: str
    condition: object
    before: Decimal
    higher: bool
    start: str
    end: str
    source: str
    accepted: str

    def triggers(self, value):
        return value > self.before if self.higher else value < self.before


def _read(root, draft, context, now):
    key = draft.ticker, draft.sec_cik
    if not context or key in context["incomplete"]:
        return None
    notes = load_company_notes(CompanyNotesScope("local", *key), project_root=root)
    ref, thesis = next(reversed(forecasts._thesis_index(notes, key).items()), ("", None))
    if not thesis or _recorded(thesis) > now:
        return None
    condition = latest_thesis_item(thesis, [e for e in notes.journal if e.entry_type == "invalidation"], now)
    prediction = condition and filing_prediction(condition.summary)
    if not prediction:
        return None
    issuer = context["issuers"][key]
    source = context["snapshots"].get(key)
    inventory = forecasts._current_inventory(key, context["inventories"].get(key), now,
                                             coverage=context["coverage"], checks=context["checks"])
    prior = warning_baseline(issuer, draft, source, inventory, now, prediction)
    if not prior or prior[0].accepted_at >= _recorded(condition) or _recorded(condition).date().isoformat() >= draft.end:
        return None
    return WarningTest(ref, condition, *prior[1])


def warning_baseline(issuer, draft, source, inventory, now, prediction):
    """Verify the draft's own pre-lock comparator, independently of who wrote the condition."""
    subject, verb, window = prediction
    if not inventory or not source:
        return None
    prior = (forecasts.prior_year_estimate_basis(issuer, [draft], source, inventory, now)
             if window == YEAR_OVER_YEAR else forecasts.prior_quarter_estimate_basis(issuer, draft, source, inventory, now))
    if not prior or draft.basis in prior.conflicts or draft.basis not in prior.figures:
        return None
    if subject == "net income":
        if draft.basis != "NetIncomeLoss":
            return None
    elif (subject not in ("revenue", "net sales") or draft.basis not in _SALES
          or (subject == "net sales" and draft.basis != "SalesRevenueNet")
          or _SALES.intersection(prior.figures) != {draft.basis}):
        return None
    p = prior.period
    anchor = original_period_filing(inventory, p.end)
    if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != p.accession
            or anchor["source_url"] != p.source_url or prior.accepted_at != _utc_timestamp(anchor["accepted_at"])):
        return None
    return prior, (prior.figures[draft.basis], verb in _RISING, p.start, p.end, p.source_url, anchor["accepted_at"])


def still_matches(root, fd, sheet, draft, context, now, receipt):
    if not context or not sheet.confirmed or sheet.revision != receipt[0] or monitor_cache_revision(fd, "local") != receipt[1]:
        return False
    key = draft.ticker, draft.sec_cik
    saved = list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1], project_root=root,
                                   limit=MAX_SNAPSHOTS_PER_SCOPE)
    if not saved:
        return False
    sources = quarter_sources({key: saved[0]}, {key: saved})
    return _read(root, draft, dict(context, snapshots=sources), now) == receipt[2]


def ranges(draft, test):
    low, high = Decimal(draft.low_usd or draft.usd), Decimal(draft.high_usd or draft.usd)
    edges = {test.before, low, high}
    if draft.review_when:
        edges.add(Decimal(draft.review_usd))

    def label(number):
        if not low <= number <= high:
            return ""
        return ("Warning" if test.triggers(number) else "No warning",
                {None: "No rule", False: "Quiet", True: "Flagged"}[draft.test_result(number)])

    with localcontext() as ctx:
        ctx.prec = 64
        return tuple(piece for piece in segments(edges, False, label) if piece.fit)


def preview(st, root, profile, draft, context):
    try:
        test = _read(root, draft, context, context["now"])
    except (OSError, ValueError, RecursionError):
        test = None
    if not test:
        st.caption("No matching thesis comparison. Check the latest revenue or net income condition, the "
                   "draft definition and a matching original 10-Q accepted before the condition was written.")
        return ()
    st.text(f"My thesis condition · {test.condition.recorded_at} · {test.condition.summary}\n"
            f"Compared with {forecasts._BASES[draft.basis]} of {view.exact_usd(test.before)} · "
            f"10-Q accepted {test.accepted}", width="stretch")
    st.link_button(f"Check the baseline 10-Q · {test.start} to {test.end}", test.source,
                   key="hp-draft-condition-"+test.thesis)
    point = Decimal(draft.usd)
    segments_ = ranges(draft, test)
    rows = [(part.label(), *part.fit, "Yes" if part.touches(point, point) else "—") for part in segments_]
    st.html(view._wrap(view._table("Would my draft miss a thesis warning?",
                                  ("Reported USD", "Thesis", "Dollar rule", "My point"), rows)))
    if any(part.fit == ("Warning", "Quiet") for part in segments_):
        st.text("A result inside this draft could meet your thesis condition without triggering the dollar rule.")
    if test.triggers(point):
        st.text("The point estimate itself meets your thesis warning.")
    st.caption("Only your draft range or point is tested. Square brackets include the endpoint. Parentheses "
               "exclude it. A direction alone cannot establish a cause. The thesis and rule stay unchanged.")
    return profile.revision, _monitor_revision(st), test
