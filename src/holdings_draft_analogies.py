"""Find earlier reasoning at other held companies before committing a new quarterly forecast."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_explanation_search import _rank, _terms
from src.holdings_fundamentals import quarter_sources
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_measure_guidance import similar_quarter_length
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision


@dataclass(frozen=True)
class Match:
    side: str
    earlier_side: str
    earlier: forecasts.Expectation
    words: tuple

    @property
    def identity(self):
        return self.earlier.ticker, self.earlier.sec_cik


def _distinct(entry):
    original = _terms(entry.reason)
    other = _terms(entry.alternative)
    return {"Original": original-other, "Alternative": other-original}


def retrieve(entries, draft, held):
    """Rank before looking at outcomes. Keep at most one lock per other issuer per draft explanation."""
    start, end = _iso_date(draft.start), _iso_date(draft.end)
    stamp = _utc_timestamp(draft.saved_at)
    docs = {}
    for row in entries:
        if ((row.ticker, row.sec_cik) not in held or row.sec_cik == draft.sec_cik or row.basis != draft.basis
                or _iso_date(row.end) >= min(start, stamp.date())
                or not similar_quarter_length(row, start, end)
                or (_utc_timestamp(row.saved_at).date() < _iso_date(row.start)) != (stamp.date() < start)):
            continue
        for side, words in _distinct(row).items():
            if len(words) >= 2:
                docs[(_iso_date(row.end), " ".join(sorted(words)), row.sec_cik, side)] = row
    for side, words in _distinct(draft).items():
        if len(words) < 2:
            continue
        seen = set()
        for note, overlap in _rank(" ".join(sorted(words)), docs):
            row = docs[note]
            if row.sec_cik in seen or len(overlap) < 2:
                continue
            seen.add(row.sec_cik)
            yield Match(side, note[-1], row, tuple(overlap))


def _verify(matches, context, now):
    results, quarters = [], {}
    for match in matches:
        key, row = match.identity, match.earlier
        inventory = None if key in context["incomplete"] else forecasts._current_inventory(
            key, context["inventories"].get(key), now, checks=context["checks"], coverage=context["coverage"])
        q = None
        if inventory:
            _, gap = forecasts._assessment(row, context["issuers"][key], context["snapshots"].get(key),
                                           inventory, now, quarters=quarters)
            if gap is not None:
                q = quarters[(*key, row.end)][0]
        results.append((match, q))
    return tuple(results)


def _receipt(profile, monitor, draft, results):
    return profile.revision, monitor, draft.reason, draft.alternative, results


def still_matches(root, fd, profile, entries, draft, context, now, receipt):
    """Recheck all displayed matches under the lock, including newly disputed earlier filings."""
    if (not context or not profile.confirmed or profile.revision != receipt[0]
            or monitor_cache_revision(fd, "local") != receipt[1]):
        return False
    matches = tuple(retrieve(entries, draft, context["issuers"]))
    snapshots = {}
    for key in dict.fromkeys(match.identity for match in matches):
        saved = list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1], project_root=root,
                                       limit=MAX_SNAPSHOTS_PER_SCOPE)
        if saved:
            snapshots.update(quarter_sources({key: saved[0]}, {key: saved}))
    results = _verify(matches, dict(context, snapshots=snapshots), now)
    return _receipt(profile, receipt[1], draft, results) == receipt


def render(st, profile, entries, draft, context):
    matches = tuple(retrieve(entries, draft, context["issuers"]))
    results = _verify(matches, context, context["now"])
    receipt = _receipt(profile, _monitor_revision(st), draft, results)
    if not results:
        st.caption("No comparable earlier forecast at another holding matched two distinctive words on one side.")
        return receipt
    rows = []
    for match, quarter in results:
        entry = match.earlier
        outcome, warning = "Unverified", "—"
        if quarter:
            actual = quarter.figures[entry.basis]
            gap = actual - Decimal(entry.usd)
            outcome = "Estimate high" if gap < 0 else "Estimate low" if gap > 0 else "Exact"
            warning = {True: "Triggered", False: "Quiet", None: "No rule"}[entry.test_result(actual)]
        rows.append((match.side, ", ".join(match.words), entry.ticker, entry.end,
                     match.earlier_side, outcome, warning))
    fields = ("Draft", "Shared words", "Holding", "Earlier end", "Earlier use", "Result", "Review rule")
    st.html(view._wrap(view._table("Where I used similar reasoning at other holdings", fields, rows)))
    st.caption("Only earlier quarters with the same accounting definition, similar duration and lock timing "
               "qualify. Each side uses its closest wording per other company, selected before checking results. "
               "Words shared by both explanations are excluded. Similar terms can describe opposite assumptions.")
    with st.expander("Inspect earlier estimates and the original filings"):
        shown = set()
        for match, quarter in results:
            e = match.earlier
            if e in shown:
                continue
            shown.add(e)
            st.text(f"{e.ticker} · {e.start} to {e.end} · Locked {e.saved_at} · {view.exact_usd(Decimal(e.usd))}\n"
                    f"Original · {e.reason or '—'}\nAlternative · {e.alternative or '—'}", width="stretch")
            if quarter:
                actual = quarter.figures[e.basis]
                st.text(f"Filed {view.exact_usd(actual)} · {e.test_label(actual) or 'No rule'}", width="stretch")
                if e.low_usd:
                    st.caption(f"{e.range_label} · {e.range_result(actual)}")
                st.link_button(f"{e.ticker} · 10-Q ended {e.end}", quarter.period.source_url,
                               key=_scope("draft-comparison", e, quarter.period.accession))
    st.text("Which business difference would prevent that earlier outcome from repeating here?")
    return receipt
