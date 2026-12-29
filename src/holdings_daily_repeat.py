"""Open a fresh in-range result against the last reproducible sales model before its rule was locked."""
from dataclasses import dataclass
from datetime import timedelta

from src import holdings_expectations as forecasts, holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_dcf_outcomes import review
from src.holdings_dcf_progress import verified_dcf
from src.holdings_post_earnings import _checked_inventory
from src.holdings_repeat_evidence import matched_sales
from src.holdings_repeat_observed import detail, evaluate
from src.holdings_repeat_scenario import _interim, replay


@dataclass(frozen=True)
class Cue:
    key: tuple
    end: str
    evidence: str
    receipt: str

    @property
    def title(self):
        return f"{self.key[0]} · Review unflagged sales for {self.end}"

    @property
    def route(self):
        return {"hp-section": "Valuation", "hp-repeat-review": self}

    def reading(self):
        return Question.build(("unflagged-sales", self.key, self.end), self.evidence, self.title,
                              "The reported result was inside both ranges and nearer the lower sales path. "
                              "Check which guidance applied and why the rule stayed off.",
                              "Review the sales rule", holdings=(self.key[0],), **self.route)


def _eligible(profile, context, versions, entries):
    """Do no valuation work for a holding without a qualifying latest-quarter lock."""
    if not profile.confirmed or profile.unmatched:
        return
    for position in profile.positions:
        key = position.identity
        locks = [e for e in entries if (e.ticker, e.sec_cik) == key and e.basis in guidance._REVENUE
                 and e.low_usd and e.review_when and _utc_timestamp(e.saved_at) <= context["now"]]
        if (not locks or len(versions.get(key, ())) < 2 or key in context["incomplete"]
                or key not in context["issuers"]):
            continue
        checked = _checked_inventory(context["issuers"][key], context["inventories"].get(key),
                                     context["checks"].get(key, {}), context["coverage"].get(key), context["now"])
        latest = checked and checked["latest"].get("quarterly")
        if not latest or latest["form"] != "10-Q":
            continue
        candidates = [e for e in locks if e.end == latest["period_end"]]
        if len(candidates) == 1:
            yield key, candidates[0]


def before_lock(profile, key, lock, saves, context, state):
    """Choose the available model before considering the direction of the earlier sales error."""
    if (not profile.confirmed or profile.unmatched or key not in context["issuers"] or key in context["incomplete"]
            or len(saves) < 2 or key != (lock.ticker, lock.sec_cik)):
        return
    through = _utc_timestamp(lock.saved_at) - timedelta(microseconds=1)
    case, _ = verified_dcf(key, saves, context, state, profile.revision, saved_through=through)
    if not case:
        return
    item, _ = review(context["issuers"][key], saves, case.inventory, context["checks"][key], context["coverage"][key],
                     context["now"], state=state, revision=profile.revision)
    if not item:
        return
    try:
        year = _interim(case, key, saves, context)
        if not year:
            return
        result = replay(item, case, year)
    except ValueError:
        return
    if result.revised >= result.target:
        return
    matched = matched_sales(context, {key: saves}, {key: year}, {key[0]: case}).get(key)
    if matched:
        return case, item, result, matched


def _reviews(profile, root, versions, context, state, entries, *, only=None):
    outlooks = None
    for key, lock in _eligible(profile, context, versions, entries):
        if only and key != only:
            continue
        if outlooks is None:
            outlooks, _ = guidance.saved_guidance(root)
        if not any(g.identity == key and g.end == lock.end and g.basis == lock.basis for g in outlooks):
            continue
        prior = before_lock(profile, key, lock, versions[key], context, state)
        if not prior:
            continue
        case, item, result, matched = prior
        year = matched[0].year
        if len(year.reports) < 2 or year.reports[-1].period.end != lock.end:
            continue
        observed = evaluate(*matched, result.revised, len(year.reports)-1, entries, outlooks)
        if (not observed or observed.test.entry != lock
                or "Inside · unflagged" not in (observed.locked, observed.before_close)):
            continue
        evidence = _scope(key, item.old, item.current, item.saved, result, case.saved, case.snapshot_sha256, observed)
        yield Cue(key, lock.end, evidence, _scope(evidence, profile.revision)), observed, result, item, case


def discover(profile, root, versions, context, state, entries):
    return tuple(row[0] for row in _reviews(profile, root, versions, context, state, entries))


def render(st, target, profile, root, versions, context):
    st.button("Return to Valuation", key="hp-exit-repeat-review", on_click=st.session_state.pop,
              args=("hp-repeat-review", None))
    try:
        entries, _ = forecasts.expectations(root)
        found = next((row for row in _reviews(profile, root, versions, context, st.session_state, entries,
                                              only=target.key) if row[0] == target), None)
    except (OSError, ValueError, RecursionError):
        found = None
    if not found:
        st.warning("The holding, sales model, rule or filing evidence changed. Reopen this review from Daily.")
        return
    cue, observed, result, item, case = found
    st.subheader(cue.title)
    st.text(f"At lock · {observed.locked}\nLast guidance recorded before quarter end · {observed.before_close}",
            width="stretch")
    st.text(f"Previous annual sales error · {view.pct(result.error_pp, unit=' pp')} of growth\n"
            f"Annual sales target at lock · {view.money(result.target)} · If repeated · {view.money(result.revised)}",
            width="stretch")
    st.caption("Uses the last verified model saved strictly before the estimate. Both paths use the same prior-year "
               "quarterly sales share. The lower path repeats the preceding annual growth error. This comparison "
               "cannot establish a full-year miss or whether you reviewed the result.")
    with st.container(horizontal=True):
        for filing in (item.old, item.current):
            st.link_button(f"10-K · {filing['period_end']}", filing["source_url"], key=cue.receipt+filing["period_end"])
    detail(st, observed, cue.receipt)
    from src.holdings_repeat_versions import render as revisions
    revisions(st, cue, observed, result, item, case, versions[cue.key], context, profile.revision)
