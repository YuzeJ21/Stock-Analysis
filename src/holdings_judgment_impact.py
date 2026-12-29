"""Follow a reviewed explanation through owner-selected business links and independent filing tests."""
from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_business_prices import operating_plans
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_drivers import _displayed_evidence, reviewed_business_groups
from src.holdings_event_valuation import render_linked_plans
from src.holdings_hurdle_store import saved_hurdles
from src.holdings_hypothesis_store import load_hypotheses
from src.holdings_hypothesis_ui import _current_groups
from src.holdings_scenarios import _hold, scenario_weight
from src.holdings_thesis_filings import filing_prediction


def _choose(st, root, profile, summaries, judgment, now, token):
    held = {p.identity for p in profile.positions}
    try:
        rows, revision = load_hypotheses(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify saved assumptions. The original judgment remains available.")
        return
    available = {}
    for row, _, matching in _current_groups(rows, lambda q: _displayed_evidence(q, held, summaries)):
        if (row == matching and judgment.identity in row.group[2] and held.issuperset(row.group[2])
                and _utc_timestamp(row.saved_at) <= now):
            available[journal.reference(row)] = row
    if not available:
        st.caption("No matching current links. Review this company's assumptions and disclosures in Financials "
                   "before applying the judgment to other holdings.")
        return
    st.caption("Choose the assumption affected by this judgment. Sharing a company does not establish a link.")

    def describe(ref):
        row = available[ref]
        return f"{row.event} · {', '.join(link.ticker for link in row.links)} · {row.saved_at[:10]}"

    choice = st.selectbox("Which shared assumption deserves another look?", list(available), index=None,
                          format_func=describe, key=_scope(token, revision, tuple(available)))
    return available.get(choice)


def _status(link, record):
    if not record or not record.statement:
        return "No checked filing", record.issue if record else "Refresh filing coverage."
    test = record.link_test
    if test:
        outcome = {"Same direction": "Challenge occurred", "Opposite direction": "Moved the other way",
                   "No change": "No change"}[test.direction]
        return outcome, test.result
    if not filing_prediction(link.test):
        return "Needs your review", "The saved test requires a manual reading."
    if record.statement[0].form != "10-Q":
        return "No direct quarter", "An annual filing cannot answer this quarterly test."
    return "No comparable pair", "Check the filing definitions, dates and when you saved the link."


def _results(st, group, records, judgment, observation, token):
    other, tested, challenged = set(), set(), set()
    sources, rows = {}, []
    for link in group.links:
        key = link.identity
        record = records.get(key)
        status, finding = _status(link, record)
        origin = key == judgment.identity
        if not origin:
            other.add(link.ticker)
        when, end = "Unknown", "—"
        if record and record.statement:
            period, accepted = record.statement
            end = period.end
            sources[link.ticker, end] = period.source_url
            when = "After judgment" if accepted > _utc_timestamp(judgment.saved_at) else "By judgment date"
            if origin and (end, period.source_url) == observation.test.sources[-1]:
                when = "Original filing"
            if record.link_test:
                for day, url in record.link_test.sources:
                    sources[link.ticker, day] = url
                if not origin:
                    tested.add(link.ticker)
                    if record.link_test.direction == "Same direction":
                        challenged.add(link.ticker)
        rows.append((link.ticker, "Starting company" if origin else "Linked", end, when, status, finding))
    fields = ("Company", "Role", "Latest end", "SEC acceptance", "Test", "Observation or gap")
    st.html(view._wrap(view._table("Filing evidence across the shared assumption", fields, rows)))
    st.caption(f"{len(tested)} of {len(other)} other holdings have a comparable test. "
               f"{len(challenged)} moved in the direction you named as a challenge. "
               "A missing result stays open. SEC timing alone cannot establish what you knew or why a result changed.")
    with st.expander("Check the original reports for linked companies"):
        for (name, end), url in sources.items():
            st.link_button(f"{name} · Filing for {end}", url, key=_scope(token, name, end))
    return other, tested, challenged


def _prices(st, profile, root, companies, context, history, group, records, weights, token):
    now = context["now"]
    result = analyze_holdings(profile.positions, context["checks"], today=now.date(), positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(f"Weights and valuation unavailable. {reason}")
        return
    if {(p["ticker"], p["sec_cik"]) for p in result["positions"]} != set(companies):
        st.caption("Refresh the position sheet before comparing weights.")
        return
    values = stock_values(result["positions"])
    other, tested, challenged = weights
    cells = [(label, ", ".join(sorted(names)) or "—", scenario_weight(stock_exposure(values, names)[1]))
             for label, names in (("Challenge occurred", challenged), ("Other checked results", tested-challenged),
                                  ("Unresolved", other-tested))]
    st.html(view._wrap(view._table("Exposure outside the reviewed company",
                                  ("Test outcome", "Other holdings", "Share of all stock value"), cells)))
    st.caption(f"At the {result['as_of']} close. Each linked company appears once. The starting company is "
               "excluded from these rows and included in total stock value.")
    if not st.checkbox("Stress the linked operating plans", key=token+"-stress"):
        return
    try:
        saved = saved_hurdles(root)[0]
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify valuation history. The filing evidence is still available.")
        return
    issuers = [context["issuers"][link.identity] for link in group.links]
    available, issues = operating_plans(result, companies, issuers, profile, now, saved, checks=context["checks"],
                                       inventories=context["inventories"], history=history, coverage=context["coverage"])
    for key in tuple(available):
        record = records.get(key)
        report = companies[key].latest
        if (not record or not record.statement or record.statement[0].form != "10-Q"
                or record.statement[0].accession != report.period.accession or record.statement[1] != report.accepted_at):
            del available[key]
            issues[key] = "Latest evidence does not match the quarter used for valuation."
    st.caption("The scenario includes the starting company. It uses plans saved before each latest checked 10-Q. "
               "A scenario can be tested even if the business link requires manual review.")
    render_linked_plans(st, profile, result, companies, available, issues, group.links, token)


def render_impact(st, judgment, observation, profile, root, companies, context, history, summaries, research):
    if (not profile.confirmed or profile.unmatched or judgment.evidence != observation.evidence
            or judgment.identity not in companies):
        return
    key = _scope("impact", profile.revision, judgment)
    now = context["now"]
    group = _choose(st, root, profile, summaries, judgment, now, key)
    if not group:
        return
    records = {link.identity: research[link.identity][2](hypothesis=group)
               for link in group.links if link.identity in research}
    signature = tuple((identity, record.statement, record.link_test) for identity, record in records.items())
    token = _scope(key, group, signature)
    reviewed = reviewed_business_groups(st, root, profile, summaries, tuple(companies), now, prefix=token,
                                        inputs=(judgment, signature), exact=group,
                                        explanation="Check the roles and the counterevidence you specified. "
                                        "Your judgment about one holding does not update the others.")
    if reviewed != (group,):
        return
    if _utc_timestamp(group.saved_at) > _utc_timestamp(judgment.saved_at):
        st.caption("This assumption was saved after the judgment. Treat it as a later interpretation.")
    weights = _results(st, group, records, judgment, observation, token)
    if st.checkbox("Show linked exposure at checked prices", key=token+"-weights"):
        _prices(st, profile, root, companies, context, history, group, records, weights, token)
    if st.button("Plan a new test for these companies", key=token+"-plan"):
        st.session_state["hp-new-linked-test"] = profile.revision, journal.reference(group)
        st.rerun()
