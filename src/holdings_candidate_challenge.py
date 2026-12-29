"""Keep the strongest competing interpretation alongside an owner's research priority."""
from src import holdings_passage_review as local
from src import holdings_research_priority as memory
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope


def _observations(current, focus, measures):
    first, other = current if focus == current[0].ticker else current[::-1]
    known = max(_utc_timestamp(p.accepted) for p in current).date()
    choices = {}
    for code, metric in zip("ABCD", measures):
        i = memory.METRICS.index(metric)
        unit = " pp" if i in (1, 2) else "%"
        label = metric if i == 3 else "Year-over-year " + metric.lower()
        observation = (f"{first.form} · {first.start} to {first.end} · {label} was higher for the other company "
                       f"({other.values[i]}{unit}) than for the research priority ({first.values[i]}{unit}).")
        choices[code] = (known, observation, "")
    return choices


def _question(st, token, why, alternative, choices):
    st.caption("Optional Mac review uses only your two explanations and the dated comparisons shown here. "
               "It can select a question or abstain. You choose the measure.")
    ticket = _scope(token, why, alternative, choices)
    result_key = token+"-question"
    if st.button("Ask this Mac what to question", key=ticket+"-ask"):
        st.session_state[result_key] = ticket, local.select_passage(why, alternative, choices)
    saved, answer = st.session_state.get(result_key, (None, None))
    if saved != ticket:
        return
    if isinstance(answer, tuple) and answer[0] in choices and answer[1] in local._TESTS:
        question, check = local._TESTS[answer[1]]
        st.text(f"Question for {answer[0]} · {question}\n{check}", width="stretch")
    else:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


def prepare(st, token, current, focus, why, metric):
    """Empty dict skips the optional check. None means an incomplete owner-selected check."""
    if not why or not metric or focus not in (current[0].ticker, current[1].ticker):
        return {}
    other = next(p.ticker for p in current if p.ticker != focus)
    scope = _scope(token, focus, metric)
    if not st.checkbox(f"What could favor researching {other} first?", key=scope+"-challenge"):
        return {}
    measures = memory.opposing_measures(current, focus, metric)
    if not measures:
        st.caption(f"No other matched measure shows a higher reading for {other}. "
                   "Ties and missing data provide no direction. Only your first test will be saved.")
        return {}
    choices = _observations(current, focus, measures)
    st.caption(f"Research priority · {focus}    Other company · {other}. Higher values alone cannot settle "
               "which business deserves more attention. See both filing links in the evidence above.")
    for code, (date, text, _) in choices.items():
        st.text(f"{code} · Both available by {date} UTC\n{text}", width="stretch")
    alternative = st.text_input(f"Why might {other} deserve more research?", max_chars=240, key=scope+"-why").strip()
    if not memory._text(alternative) or alternative.casefold() == why.casefold():
        st.caption("Write a distinct interpretation for this second check or uncheck it to save only your first test.")
        return None
    _question(st, scope, why, alternative, choices)
    check = st.selectbox(f"Check whether {other} stays higher on", measures, index=None, key=scope+"-test")
    if not check:
        return None
    st.caption(f"Save both tests for the next comparable filings. You decide what the results mean. "
               f"Only your own explanation and choice of {check.lower()} are added to the decision.")
    return dict(alternative=alternative, counter_metric=check)


def recall(st, previous, current=None):
    if not hasattr(previous, "counter_metric"):
        return
    pair = previous.candidate, previous.holding
    other = next(p.ticker for p in pair if p.ticker != previous.focus)
    delta = abs(memory.gap(pair, previous.counter_metric))
    st.text(f"Other case · {previous.alternative}\n{previous.counter_metric} · {other} was higher "
            f"by {delta:.2f} pp for the period ending {pair[0].end}.", width="stretch")
    if current and not memory.comparison_issue(previous, current):
        st.text(memory.counter_outcome(previous, current), width="stretch")
        st.caption("These are two observations. Neither verifies the explanation behind it.")
