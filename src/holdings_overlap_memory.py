"""Replay today's questions at a saved judgment with separately scoped earlier and later evidence."""
from dataclasses import dataclass
from datetime import timedelta

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_question import compare_reports
from src.holdings_expectations import _direct_quarter, comparable_year_ago
from src.holdings_judgment_history import _matches
from src.holdings_question_overlap import collect_facts
from src.holdings_question_trends import _basis, _changed
from src.holdings_release_claims import YEAR_OVER_YEAR
from src.holdings_shared_theses import ask_about_results


@dataclass(frozen=True)
class Decision:
    plan: journal.Investigation
    link: journal.Link
    judgment: journal.Judgment


def choices(key, plans, latest, now):
    items = []
    for (ref, identity), row in latest.items():
        plan = plans.get(ref)
        if (identity != key or not isinstance(plan, journal.Investigation)
                or not isinstance(row, journal.Judgment) or row.identity != key
                or row.plan != ref or journal.reference(plan) != ref or key not in plan.identities
                or _utc_timestamp(row.saved_at) > now):
            continue
        items.append(Decision(plan, plan.links[plan.identities.index(key)], row))
    return sorted(items, key=lambda item: item.judgment.saved_at, reverse=True)


def at_decision(item, tests, context):
    """Rebuild earlier comparisons independently of what later results are available."""
    key = item.link.identity
    original = journal.observe(item.plan, item.link, **context)
    if not _matches(original, item.judgment, item.link, context):
        return
    args = context["issuers"][key], context["snapshots"][key], context["inventories"][key], context["now"]
    current, _ = _direct_quarter(*args, item.link.end)
    if (not current or current.period.start != item.link.start
            or current.accepted_at >= _utc_timestamp(item.judgment.saved_at)):
        return
    baselines, rows = {}, []
    for test in tests:
        window = test[1]
        if window not in baselines:
            if window == YEAR_OVER_YEAR:
                prior = comparable_year_ago(args[0], current.period, *args[1:])
            else:
                end = (_iso_date(item.link.start)-timedelta(days=1)).isoformat()
                prior, _ = _direct_quarter(*args, end)
            baselines[window] = prior
        rows.append(compare_reports(key, test, args[2], baselines[window], current, require_latest=False))
    return original, rows


def compare(item, old, new):
    if old.issue:
        return "Earlier evidence incomplete"
    if new.issue:
        return "Current evidence incomplete"
    current = new.reports[-1]
    if current.accepted_at <= _utc_timestamp(item.judgment.saved_at) or current.period.start <= item.link.end:
        return "No later separate filing"
    if _basis(old) != _basis(new):
        return "Definition changed"
    return _changed(old, new)


def _packet(st, item, results, token, later):
    observations, links = {}, {}
    for code, row in zip("ABCD", results):
        if row.issue:
            st.caption(f"{code} · {row.issue}")
            continue
        report = row.reports[-1]
        if later and (report.accepted_at <= _utc_timestamp(item.judgment.saved_at)
                      or report.period.start <= item.link.end):
            continue
        collect_facts(row, code, observations, links)
    if not observations:
        st.caption("No complete comparisons in this window.")
        return
    with st.container(horizontal=True):
        for end, url in sorted(links.items()):
            st.link_button(f"Decision evidence · {end}", url, key=_scope(token, end))
    passages, labels = {}, {}
    for code, (uses, day, text) in zip("ABCDEFGH", observations.values()):
        labels[code] = f"fact {code} · questions {', '.join(uses)}"
        passages[code] = day, text, ""
        st.text(f"Fact {code} · Questions {', '.join(uses)} · SEC accepted {day} UTC\n{text}", width="stretch")
    picked = st.multiselect("Facts to use from this window", list(passages), format_func=labels.get,
                            max_selections=4, key=token+"-pick")
    if not picked:
        return
    selected = {code: passages[code] for code in picked}
    st.caption("Only the checked facts you select from this window, their dates and the two explanations below "
               "go to Apple’s on-device model on request. Edit any private details first. It may abstain. "
               "Your judgment, lesson, forecasts and valuation notes stay outside this request.")
    ask_about_results(st, _scope(token, selected), selected, labels, "My original explanation to question",
                      "Ask this Mac using just this window", "hp-overlap-memory",
                      drafts=(item.plan.event, item.plan.question))


def render_memory(st, root, profile, key, tests, results, context, scope):
    try:
        plans, latest, revision = journal.load_tests(root, profile, context["now"])
    except (ValueError, OSError, RecursionError):
        st.warning("Could not verify your judgment history.")
        return
    items = choices(key, plans, latest, context["now"])
    if not items:
        st.caption("No earlier investigation judgment for this holding.")
        return
    index = st.selectbox("Revisit a decision about this holding", range(len(items)), index=None,
                         format_func=lambda i: f"{i+1} · {items[i].link.end} · {items[i].judgment.saved_at[:10]}",
                         key=_scope(scope, revision))
    if index is None:
        return
    item = items[index]
    checked = at_decision(item, tests, context)
    if not checked:
        st.warning("Check the original judgment and filing evidence before replaying it.")
        return
    original, old = checked
    decision = item.judgment
    st.text(f"Decision · {decision.saved_at} · {decision.position}\nOriginal test · {item.link.test}\n"
            f"{original.test.result}\nWhy · {decision.reason}\nLesson · {decision.note}", width="stretch")
    if decision.revised:
        st.text(f"Revised explanation · {decision.revised}", width="stretch")
    rows = [(code, earlier.status, current.status, compare(item, earlier, current))
            for code, earlier, current in zip("ABCD", old, results)]
    cols = ("Question", "At decision quarter", "Latest", "Change since decision")
    st.html(view._wrap(view._table("Revisiting my original decision", cols, rows)))
    st.caption("These are today’s questions applied retrospectively to the quarter you reviewed. The original "
               "test remains separate. SEC acceptance dates establish public availability, not what you read. "
               "The latest filing can include activity from before your decision.")
    token = _scope(scope, revision, item, old)
    later = st.radio("Evidence window for the challenge", ("Public before my decision", "Filed afterward"),
                     key=token+"-window") == "Filed afterward"
    _packet(st, item, results if later else old, _scope(token, later), later)
