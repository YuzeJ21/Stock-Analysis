"""Ask why the same event challenged one link but not another. The owner writes the next test."""
from dataclasses import dataclass

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope


@dataclass(frozen=True)
class Proposal:
    parent: journal.Plan
    links: tuple
    results: tuple
    event: str
    alternative: str


def _cite(st, name, observation, prefix):
    for day, url in observation.test.sources:
        st.link_button(f"{name} · 10-Q · {day}", url, key=_scope(prefix, name, day))


def _ask(st, proposal, context, scope):
    excerpts, choices = {}, {}
    for code, link, result in zip("AB", proposal.links, proposal.results, strict=True):
        filing = original_period_filing(context["inventories"][link.identity], link.end)
        day = _utc_timestamp(filing["accepted_at"]) if filing else None
        if not day:
            return
        test = result.test
        excerpts[code] = day.date(), f"{test.intervals} · Test · {link.test} · {test.result}", ""
        choices[code] = link, result
    st.caption("Optional. This Mac can select one result and a question. Only the two explanations you entered "
               "here and the two dated tests and results go to the on-device model. Company labels, roles and "
               "earlier notes are excluded unless you type them. No cloud fallback.")
    receipt = _scope(scope, proposal, excerpts)
    state = "hp-two-company-question"
    if st.button("Ask this Mac which result challenges my explanation", key=receipt+"-ask"):
        result = local.select_passage(proposal.event, proposal.alternative, excerpts)
        st.session_state[state] = receipt, result
        st.rerun()
    earlier, answer = st.session_state.get(state, (None, None))
    if earlier != receipt:
        return
    if not isinstance(answer, tuple):
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))
        return
    code, angle = answer
    if code in choices and angle in local._TESTS:
        link, result = choices[code]
        st.text(f"Suggested question for {link.ticker} · {link.end}\n" + "\n".join(local._TESTS[angle]),
                width="stretch")
        _cite(st, link.ticker, result, receipt)


def challenge(st, plan, readings, context, prefix, *, split=None):
    if split:
        st.session_state[prefix+"-challenge"] = True
    if not st.checkbox("Challenge the shared explanation", key=prefix+"-challenge"):
        return
    pairs = journal.contrasts(plan, readings)
    checked = sum(bool(current) for current, _ in readings.values())
    st.caption(f"{checked} of {len(plan.links)} filing comparisons checked. Look for one challenge that "
               "occurred and another that moved the other way, using the same measure, definition and fiscal windows.")
    if not pairs:
        st.caption("No comparable split. Missing, flat and unmatched results cannot settle the question.")
        return
    token = _scope(prefix, pairs)
    if split:
        st.session_state[token+"-pair"] = next(i for i, p in enumerate(pairs)
                                               if journal.signature(p) == split.pairs[0])
    index = st.selectbox("Which links should we compare?", list(range(len(pairs))), key=token+"-pair",
                         format_func=lambda i: " and ".join(link.ticker for link, _ in pairs[i]))
    links, results = zip(*pairs[index], strict=True)
    scope = _scope(token, index)
    if results[0].test.expected_up == results[1].test.expected_up:
        st.text("You used the same challenge direction. The two reported measures moved in opposite directions.")
    else:
        st.text("The measures moved in the same direction. The split comes from your opposite challenge tests.")
    for code, link, result in zip("AB", links, results, strict=True):
        status = "Challenge occurred" if result.test.direction == "Same direction" else "Moved the other way"
        st.text(f"{code} · {link.ticker} · {link.role} · {status}\n{link.test}\n{result.reading}", width="stretch")
        _cite(st, link.ticker, result, scope)
    st.caption("Neither result establishes a cause. What difference between the two businesses could explain both?")
    angle = st.selectbox("Choose a question to check manually", list(local._TESTS), key=scope+"-manual",
                         format_func=lambda s: local._TESTS[s][0])
    st.text(local._TESTS[angle][1], width="stretch")
    explanation = st.text_input("My explanation for the split", max_chars=240, key=scope+"-why").strip()
    alternative = st.text_input("A competing explanation for the split", max_chars=240, key=scope+"-other").strip()
    if not explanation or not alternative or explanation.casefold() == alternative.casefold():
        return
    proposal = Proposal(plan, links, results, explanation, alternative)
    _ask(st, proposal, context, scope)
    if st.checkbox("Test these explanations in another quarter", key=_scope(scope, proposal)):
        return proposal


def revisit(st, plan, parent, context, readings, prefix):
    st.text(f"Competing explanation · {plan.alternative}", width="stretch")
    with st.expander("Why I chose these two companies"):
        if parent:
            st.text(f"Original event · {parent.saved_at[:10]} UTC\n{parent.event}\n{parent.question}", width="stretch")
        previous, current = [], []
        for link, saved, evidence in zip(plan.links, plan.readings, plan.evidence, strict=True):
            st.text(f"{link.ticker} · Earlier result at saving\n{saved}", width="stretch")
            if not parent:
                continue
            earlier = parent.links[parent.identities.index(link.identity)]
            original = journal.observe(parent, earlier, **context)
            if not original or original.evidence != evidence:
                continue
            _cite(st, link.ticker, original, prefix+"-prior")
            result = readings[link.ticker][0]
            if (result and earlier.test == link.test and original.test.revenue_basis == result.test.revenue_basis):
                previous.append(original.test.direction)
                current.append(result.test)
        if len(current) != 2 or not journal.matched_tests(*current):
            st.caption("Repeat unknown. Recheck both periods, companies, definitions and directions.")
        elif previous == [t.direction for t in current]:
            st.text("The same company’s link was challenged again. The other moved the opposite way again.")
        elif journal.mixed_results(*current):
            st.text("The split reversed. The other company’s link is now challenged.")
        else:
            st.text("The earlier directional split did not repeat. Check the separate results above.")
