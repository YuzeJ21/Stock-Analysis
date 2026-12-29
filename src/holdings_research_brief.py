"""Build a private Daily reading list around one holding and explicitly shared questions."""
from collections import Counter

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_scenarios import scenario_weight


_STAGES = {
    "Evidence": {"coverage", "inbox", "research"},
    "Results and estimates": {"earnings", "quarter", "first-paired-filing", "linked-results", "guidance-overlap",
                              "pair-evidence"},
    "Thesis and tests": {"thesis", "hypothesis", "mixed", "shared-thesis", "followed", "portfolio",
                         "follow-up", "prediction-conflict"},
    "Portfolio risk": {"recurring-pair", "paired-followup"},
    "Valuation": {"growth", "valuation", "capital-review", "sales-gap"},
    "Alternatives": {"watchlist"},
}


def stage(question):
    return next((name for name, kinds in _STAGES.items() if question.kind in kinds), "Other")


def related(questions, anchor):
    """A second holding must occur in a question with the anchor. Never infer a transitive relationship."""
    return {name for q in questions if anchor in q.holdings for name in q.holdings if name != anchor}


def included(questions, anchor, peers):
    selected = set(peers) & related(questions, anchor)
    return [q for q in questions if anchor in q.holdings or len(q.holdings) == 1 and q.holdings[0] in selected]


def signature(questions, anchor, peers):
    """A new relevant filing or a changed connection should invalidate even a partially read brief."""
    relevant = included(questions, anchor, peers)
    return _scope(anchor, peers, sorted((q.topic, q.version, q.holdings) for q in relevant))


def build(questions, anchor, peers, states, later):
    selected = included(questions, anchor, peers)
    statuses = ["Changed", "Open"] + (["Later"] if later else [])
    ranks = {name: i for i, name in enumerate(_STAGES)}

    def order(q):
        return anchor not in q.holdings, ranks.get(stage(q), len(ranks)), statuses.index(states[q.topic])

    return sorted((q for q in selected if states[q.topic] in statuses), key=order)


def render(st, profile, index, states, values, as_of, start):
    if not st.checkbox("Review one holding and its connections", key=_scope("brief", profile.revision)):
        return
    questions = list(index.values())
    names = [p.ticker for p in profile.positions]
    summary = []
    for name in names:
        direct = [q for q in questions if name in q.holdings]
        counts = Counter(states[q.topic] for q in direct)
        summary.append((name, counts["Changed"], counts["Open"], counts["Later"], counts["Read"],
                        ", ".join(sorted(related(direct, name))) or "—"))
    st.html(view._wrap(view._table("Research by holding", ("Holding", "Changed", "Open", "Later", "Read",
                                                           "Shares a question with"), summary)))
    st.caption("A shared question appears for each named holding. This shows which evidence to review together. "
               "A connection alone cannot establish financial dependence. Portfolio-wide questions stay separate.")
    anchor = st.selectbox("Holding to investigate", names, key=_scope(profile.revision, "company"))
    links = related(questions, anchor)
    token = _scope(profile.revision, anchor, sorted(links))
    peers = ()
    if links:
        rows = [(q.title, ", ".join(n for n in q.holdings if n != anchor), states[q.topic])
                for q in questions if anchor in q.holdings and len(q.holdings) > 1]
        st.html(view._wrap(view._table(f"Why other holdings appear with {anchor}",
                                       ("Shared question", "Also includes", "Status"), rows)))
        members = links | {anchor}
        if values and members <= values.keys():
            weight = scenario_weight(stock_exposure(values, members)[1])
            st.caption(f"{anchor} and these companies represent {weight} of all stocks at {as_of} closes, "
                       "counting each company once. This is the value covered by the questions.")
        peers = tuple(st.multiselect("Also include individual questions about", [n for n in names if n in links],
                                     key=token+"-peers"))
    relevant = included(questions, anchor, peers)
    later = any(states[q.topic] == "Later" for q in relevant) and st.checkbox(
        "Bring back questions set aside for later", key=token+"-later")
    plan = build(questions, anchor, peers, states, later)
    if not plan:
        st.caption("No matching unread questions. A quiet list cannot confirm that the investment case holds.")
        return
    rows = [(stage(q), ", ".join(q.holdings), states[q.topic], q.title, q.reason) for q in plan]
    fields = ("Review", "Holding", "Status", "Question", "Why now")
    st.html(view._wrap(view._table(f"Research brief for {anchor}", fields, rows)))
    st.caption("The review starts with evidence and results, then challenges, valuation and alternatives when "
               "available. Questions specific to linked companies follow. A change to relevant evidence "
               "requires a fresh brief. Reading leaves decisions unchanged.")
    focus = anchor, peers, signature(questions, anchor, peers)
    start(st, profile.revision, plan, states, values, as_of, f"Start the {anchor} review", brief=focus)
