"""Keep the same companies, models and reporting windows when testing a repeated downside signal."""
from datetime import timedelta
from itertools import combinations, pairwise

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_linked_sales import _period, _quarters, signal
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import ask_about_results

TITLE = "Did the same holdings move closer to a repeat?"
_STATES = ("Repeat twice", "Toward repeat", "Toward saved", "Saved twice", "Includes tie",
           "New coverage", "Lost coverage", "Unknown", "No crossing")


def preceding(members, matches, window):
    """Require consecutive dates in both years and the same two periods for each comparison."""
    options = set()
    for key in members:
        if key not in matches:
            continue
        for earlier, later in pairwise(_quarters(matches[key])):
            old = _period(*earlier)
            if (_period(*later) == window and all(_iso_date(old[i+1]) + timedelta(days=1) == _iso_date(window[i])
                                                  for i in (0, 2))):
                options.add(old)
    return sorted(options, reverse=True)


def direction(before, current, boundary):
    if not boundary or boundary.start <= 0:
        return "Unknown"
    if not boundary.flagged:
        return "No crossing"
    if not before.check:
        return "New coverage" if current.check else "Unknown"
    if not current.check:
        return "Lost coverage"
    a, b = before.check.closer, current.check.closer
    if a not in ("Saved", "Repeat") or b not in ("Saved", "Repeat"):
        return "Includes tie"
    if a == b:
        return a + " twice"
    return "Toward repeat" if b == "Repeat" else "Toward saved"


def contrary(groups, previous, current, boundaries):
    """A combined view never invents a direct link between two unrelated members."""
    for i, group in enumerate(groups, 1):
        measured = []
        for member in group.links:
            key = member.identity
            if key not in previous or key not in current:
                continue
            change = direction(previous[key], current[key], boundaries.get(key[0]))
            if change in _STATES[:4]:
                measured.append(key)
        for a, b in combinations(measured, 2):
            if current[a].check.closer != current[b].check.closer:
                yield i, a, b


def _compare(st, groups, label, previous, current, basis, token):
    # Restrict a single-link view to that exact review including its own timestamp.
    choices = [p for p in contrary(groups, previous, current, basis)
               if label == "All selected once" or label == f"#{p[0]}"]
    if not choices:
        st.caption("No two companies in the same link cross this threshold with opposite latest readings "
                   "and two comparable, untied quarters each.")
        return
    selected = st.selectbox("Which linked companies now disagree?", choices, key=token+"-pair",
                            format_func=lambda p: f"#{p[0]} · {p[1][0]} and {p[2][0]}")
    number, a, b = selected
    group = groups[number-1]
    scope = _scope(token, selected, group)
    st.text(f"Saved assumption · {group.event}", width="stretch")
    observations, labels = {}, {}
    rows, sources = [], []
    for role, key in (("First", a), ("Second", b)):
        for reading in (previous[key], current[key]):
            row = reading.check
            q, pair = row.pairs[0]
            code = "ABCD"[len(rows)]
            day = q.accepted_at.date()
            prior = pair.prior
            rows.append((code, key[0], q.period.end, view.money(row.actual), view.money(row.original),
                         view.money(row.replay), row.closer))
            labels[code] = f"{key[0]} for the quarter ended {q.period.end}"
            line = (f"{role} company sales from {q.period.start} to {q.period.end} were {view.exact_usd(row.actual)}. "
                    f"Sales from {prior.period.start} to {prior.period.end} were {view.exact_usd(pair.previous)}.")
            observations[code] = day, line, ""
            sources.append((code, key, prior, q))
    fields = ("ID", "Company", "Quarter end", "Reported", "Saved path", "Lower path", "Nearer")
    st.html(view._wrap(view._table("Opposing evidence for the same business link", fields, rows)))
    st.caption("The path comparison is calculated separately for each model. Different readings can reflect timing "
               "or forecast errors. They cannot confirm or disprove a common cause.")
    with st.expander("Check the four comparisons"):
        for code, key, prior, q in sources:
            st.caption(f"{code} · {key[0]} · Accepted {q.accepted_at.isoformat()} · "
                       f"Year ago accepted {prior.accepted_at.isoformat()}")
            with st.container(horizontal=True):
                for report in (prior, q):
                    st.link_button(f"{code} · 10-Q · {report.period.end}", report.period.source_url,
                                   key=scope+code+report.period.end)
    if not st.checkbox("Challenge this shared explanation with the opposing results", key=scope+"-challenge"):
        return
    st.caption(f"First company · {a[0]}. Second company · {b[0]}. Only the four observations and the editable "
               "explanations go to this Mac’s on-device model on request. It may select a question or abstain.")
    for code, (day, line, _) in observations.items():
        st.text(f"{code} · {day} UTC · {line}", width="stretch")
    ask_about_results(st, scope, observations, labels, "Shared explanation to question",
                      "Ask this Mac about the opposing results", "hp-linked-sales-question", drafts=(group.event, ""))


def render(st, groups, label, members, current, window, matches, results, operating, equity, values, token):
    options = preceding(members, matches, window)
    if not options or not st.checkbox("Did this risk persist in the same holdings?", key=token+"-trend"):
        return
    old = st.selectbox("Previous matched quarter", options, key=token+"-previous",
                       format_func=lambda w: f"{w[0]} to {w[1]} · prior {w[2]} to {w[3]}")
    before = {key: signal(key, stamp, old, matches, results) for key, stamp in members.items()}
    basis = st.radio("Test persistence in", ("EV", "Common equity"), horizontal=True, key=token+"-basis")
    selected = operating if basis == "EV" else equity
    names = {state: [] for state in _STATES}
    for key in sorted(members):
        names[direction(before[key], current[key], selected.get(key[0]))].append(key[0])
    rows = [(state, ", ".join(tickers), scenario_weight(stock_exposure(values, tickers)[1]))
            for state, tickers in names.items() if tickers]
    st.html(view._wrap(view._table(TITLE, ("Change", "Holdings", "Current stock weight"), rows)))
    st.caption(f"{label} · {old[1]} to {window[1]}. Both quarters use today’s portfolio weights, the same fixed "
               "model and valuation threshold. New or lost coverage means only one report qualified. "
               "Toward repeat means a switch from nearer the saved path to nearer the lower one.")
    _compare(st, groups, label, before, current, selected, _scope(token, basis, old))
