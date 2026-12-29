"""Turn a reviewed divergence into two owner-defined tests for the next direct quarter."""
from datetime import date, timedelta
from types import SimpleNamespace

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src import holdings_reporting_window as window, holdings_shared_profit as shared
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_review import _company
from src.holdings_explanation_ranges import enter_ranges
from src.holdings_forecast_offsets import _money
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_profit_test import measure
from src.holdings_question_retest import baseline
from src.reported_earnings import _adjacent_quarters

OPEN = "Test my explanation at the next two company filings"
TESTS = tuple(t for t in journal.CONDITIONS if t.startswith("Operating margin ") and t.endswith(" YoY."))
CONFIRM = "I checked both margin baselines, the quarter and what would challenge each link"
SAVE = "Save both margin tests privately"
HOLD = "Check the next direct quarter and both original year-ago margins. Neither company can skip a filing."


def _initial(group, scores):
    pairs = tuple(shared.aligned(*scores))
    if not pairs or any(len(s.following) != len(pairs)-1 for s in scores):
        return
    notes = [f"Shared assumption saved {group.saved_at} · {group.event}"]
    for score, first, last in zip(scores, pairs[0], pairs[-1], strict=True):
        ticker = score.entry.ticker
        notes.append(f"{ticker} · Sales locked {score.entry.saved_at} · {_money(score.entry.usd)} · "
                     f"Model allocation {_money(score.original)} from {score.saved} · {score.entry.basis}")
        evidence = []
        for item in (first,) if first is last else (first, last):
            evidence.append(f"{item.prior.period.end} to {item.current.period.end} · "
                            f"Sales {_money(item.base)} to {_money(item.sales)} · "
                            f"Operating income {_money(item.earlier)} to {_money(item.income)} · "
                            f"Original 10-Qs {item.prior.period.accession} and {item.current.period.accession}")
        notes.append(ticker+" · "+" / ".join(evidence))
    return pairs[-1], tuple(notes)


def _bases(scores, latest, links, context, history):
    bases = []
    for score, item, link in zip(scores, latest, links, strict=True):
        key = link.identity
        future = SimpleNamespace(start=link.start, end=link.end, currency="USD", kind="quarterly")
        if (link.test not in TESTS or key != item.current.identity or not history.get(key)
                or key in context["incomplete"] or not _adjacent_quarters(item.current.period, future)):
            return
        source = journal.quarter_sources({key: history[key][0]}, history)[key]
        company = _company(context["issuers"][key], source, context["inventories"][key],
                           context["checks"].get(key, {}), context["coverage"].get(key), (), (), context["now"])
        base = baseline(company, link, context["now"])
        if (company.latest != item.current or not base or base.basis != score.entry.basis
                or not _adjacent_quarters(item.prior.period, base.report.period)):
            return
        bases.append(base)
    if bases[0].report.period.duration == bases[1].report.period.duration:
        return tuple(bases)


def challenges(test, value, low, high):
    if test == "Operating margin rises YoY.":
        return "All" if low > value else "Some" if high > value else "None"
    if test == "Operating margin falls YoY.":
        return "All" if high < value else "Some" if low < value else "None"
    raise ValueError(journal._BAD)


def _save(root, profile, context, state, revision, cache, group, scores, links, bases, event, other, predictions, due):
    def build(fd, now):
        rows, _ = journal.hypotheses._read(fd)
        source = next((row for row in reversed(rows) if row.group == group.group), None)
        roles = {link.identity: link.role for link in group.links}
        if (source != group or journal.monitor_cache_revision(fd, "local") != cache
                or event.casefold() == other.casefold() or len(links) != 2
                or any(roles.get(link.identity) != link.role for link in links)):
            raise ValueError(journal._BAD)
        keys = tuple(link.identity for link in links)
        history = {}
        for key in keys:
            saves = journal.list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1],
                                                   project_root=root, limit=journal.MAX_SNAPSHOTS_PER_SCOPE)
            if not saves or _utc_timestamp(saves[0]["saved_at"]) > now:
                raise ValueError(journal._BAD)
            history[key] = saves
        checked = dict(context, now=now)
        period = scores[0].entry.start, scores[0].entry.end
        locks = window.closed_locks(profile, forecasts._read(fd)[0], now)
        filed = window.readings(profile, locks, period, checked, history, state)
        if any(k not in filed or filed[k].result != s for k, s in zip(keys, scores, strict=True)):
            raise ValueError(journal._BAD)
        cases = {k: case for k in keys if (case := measure(filed[k].result))}
        initial = _initial(group, scores)
        if (not initial or (1, *keys) not in shared.matches((group,), filed, cases)
                or not bases or _bases(scores, initial[0], links, checked, history) != bases
                or any(p.basis != b.basis for p, b in zip(predictions, bases))):
            raise ValueError(journal._BAD)
        anchors = tuple(f"{b.report.identity[0]} · {b.label}" for b in bases)
        args = (event, other, links, due.isoformat(), journal.reference(group), now.isoformat(), initial[1]+anchors)
        plan = journal.RangeInvestigation(*args, predictions) if predictions else journal.Investigation(*args)
        return plan, plan

    return journal._append(root, profile.revision, revision, build)


def render(st, profile, root, context, history, group, scores, scope):
    if not st.checkbox(OPEN, key=scope+"-investigate"):
        return
    now = context["now"]
    try:
        plans, _, revision = journal.load_tests(root, profile, now)
    except (OSError, ValueError, RecursionError):
        st.caption("Check the private portfolio journal before saving a test.")
        return
    keys = tuple(s.report.identity for s in scores)
    for ref, plan in plans.items():
        if (isinstance(plan, journal.Investigation) and plan.source == journal.reference(group)
                and plan.identities == keys):
            route = {"hp-section": "Business review", "hp-portfolio-focus": (profile.revision, ref, None)}
            st.button(f"Open saved margin tests · {plan.links[0].end} · Saved {plan.saved_at[:19]} UTC",
                      key=_scope(scope, ref), on_click=st.session_state.update, args=(route,))
    initial = _initial(group, scores)
    if not initial:
        st.caption(HOLD)
        return
    latest, notes = initial
    start = date.fromisoformat(latest[0].current.period.end)+timedelta(days=1)
    minimum = max(start+timedelta(days=70), now.date()+timedelta(days=1))
    maximum = start+timedelta(days=105)
    if minimum > maximum:
        st.caption(HOLD)
        return
    cache = _monitor_revision(st)
    scope = _scope(scope, scores, cache, start)
    st.caption(f"The next shared quarter starts {start}. Confirm its end for both businesses. "
               "Each test compares the reported margin with the same quarter last year. "
               "Only direct 10-Qs can answer these tests.")
    end = st.date_input("Both companies’ next quarter ends", value=None, min_value=minimum,
                        max_value=maximum, key=scope+"-end")
    if not end:
        return
    draft = tuple(journal.Link(*row.identity, row.role, TESTS[0], start.isoformat(), end.isoformat())
                  for row in group.links if row.identity in keys)
    bases = _bases(scores, latest, draft, context, history)
    if not bases:
        st.caption(HOLD)
        return
    scope = _scope(scope, end, bases)
    event = st.text_input("My explanation for the margin difference", value=group.event,
                          max_chars=240, key=scope+"-event").strip()
    other = st.text_input("Another explanation for the margin difference", max_chars=240, key=scope+"-other").strip()
    links = []
    for link, base in zip(draft, bases, strict=True):
        st.text(f"{link.ticker} · {link.role}\n{base.label}", width="stretch")
        st.link_button(link.ticker+" · Check margin baseline", base.report.period.source_url,
                       key=scope+"-baseline-"+link.ticker)
        test = st.selectbox(f"What would challenge the margin explanation for {link.ticker}?", TESTS,
                            index=None, key=scope+"-test-"+link.ticker)
        if test:
            links.append(journal.Link(*link.identity, link.role, test, link.start, link.end))
    if len(links) != 2 or not event or not other or event.casefold() == other.casefold():
        st.caption("Enter two different explanations and choose a challenge for each company.")
        return
    links = tuple(links)
    predictions = ()
    if st.checkbox("Predict a margin range for each explanation and company", key=scope+"-ranges"):
        predictions = enter_ranges(st, [b.basis for b in bases], links, scope)
        if not predictions:
            return
        for link, base, prediction in zip(links, bases, predictions, strict=True):
            a, b, c, d = prediction.values
            original = challenges(link.test, base.value, a, b)
            alternate = challenges(link.test, base.value, c, d)
            st.text(f"{link.ticker} · How much of each range would trigger the challenge? "
                    f"Original · {original} · Alternative · {alternate}", width="stretch")
            if original == "All":
                st.warning(f"{link.ticker} · Every result in your original range would challenge your explanation. "
                           "Recheck the direction or range before saving.")
            elif original == alternate == "None":
                st.caption(f"{link.ticker} · This challenge would miss every result predicted by either explanation.")
    due = st.date_input("Review both margin tests on (ET)", value=None, min_value=end+timedelta(days=1),
                        key=scope+"-due")
    if not due:
        return
    with st.expander("Original evidence to keep with the two tests"):
        for note in notes:
            st.text(note, width="stretch")
    token = _scope(scope, revision, links, event, other, predictions, due)
    confirmed = st.checkbox(CONFIRM, key=token+"-confirm")
    st.caption("The review date appears in Daily research. Each result needs your judgment. No notifications.")
    if st.button(SAVE, disabled=not confirmed, key=token+"-save") and confirmed:
        try:
            _save(root, profile, context, st.session_state, revision, cache, group, scores, links,
                  bases, event, other, predictions, due)
        except (ValueError, OSError, RecursionError, KeyError):
            st.warning("Could not save. Check the business link, forecasts, filings or an existing test.")
            return
        st.rerun()
