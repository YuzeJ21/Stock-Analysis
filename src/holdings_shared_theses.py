"""Find the same break condition in independent, active investment theses."""
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import combinations

from src import holdings_passage_review as local, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_analytics import analyze_holdings, checked_session_prices
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_explanation_search import _RISING, active_condition
from src.holdings_intelligence import _recorded
from src.holdings_release_claims import YEAR_OVER_YEAR
from src.holdings_scenarios import _hold, scenario_weight
from src.holdings_thesis_filings import FiledTest, filing_prediction
from src.research_thesis_journal import JournalEntry


@dataclass(frozen=True)
class Member:
    identity: tuple[str, str]
    thesis: JournalEntry
    condition: JournalEntry
    test: FiledTest | None
    accepted: datetime | None

    @property
    def ticker(self):
        return self.identity[0]

    @property
    def direction(self):
        return self.test.direction if self.test else "Unknown"


def _accepted(key, test, inventory):
    # Only the comparisons already checked by Monitor for this exact journal are eligible.
    if (not test or not inventory or (test.subject, test.expected_up, test.window) != key
            or len(test.starts) != 2 or len(test.sources) != 2):
        return None
    for end, url in test.sources:
        anchor = original_period_filing(inventory, end)
        if not anchor or anchor["form"] != "10-Q" or anchor["source_url"] != url:
            return None
    if anchor == inventory["latest"]["quarterly"]:
        return _utc_timestamp(anchor["accepted_at"])


def shared_conditions(profile, rows, comparisons, inventories, now):
    groups = {}
    held = {p.identity for p in profile.positions} if profile.confirmed else set()
    for issuer, evidence, follow in rows:
        identity = issuer.ticker, issuer.sec_cik
        if identity not in held or issuer != evidence.issuer:
            continue
        condition = active_condition(issuer, follow, now)
        prediction = condition and filing_prediction(condition.summary)
        if not prediction:
            continue
        subject, verb, window = prediction
        key = subject, verb in _RISING, window
        test = comparisons.get(identity)
        accepted = _accepted(key, test, inventories.get(identity))
        groups.setdefault(key, {})[identity] = Member(
            identity, follow.journal.current_thesis, condition, test if accepted else None, accepted)
    return {key: tuple(members[k] for k in sorted(members))
            for key, members in sorted(groups.items()) if len(members) > 1}


def _label(key):
    subject, up, window = key
    verb = "rise" if up else "fall"
    return f"{subject.capitalize()} {verb}{'' if subject == 'net sales' else 's'} " + (
        "YoY" if window == YEAR_OVER_YEAR else "QoQ")


def _aligned(a, b):
    if not a.test or not b.test:
        return False
    last = max(_recorded(m.condition) for m in (a, b))
    return (a.test.intervals == b.test.intervals and a.test.revenue_basis == b.test.revenue_basis
            and last < min(a.accepted, b.accepted) and last.date().isoformat() < a.test.sources[-1][0])


def _prices(profile, checks, now):
    for p in profile.positions:
        _, issue = checked_session_prices(p, checks.get(p.identity, {}), profile.as_of, now)
        if issue:
            return {}, None
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    return ({}, None) if _hold(result) else (stock_values(result["positions"]), result["as_of"])


def _summary(key, members, values):
    def names(direction=None):
        return [m.ticker for m in members if direction is None or m.direction == direction]

    def weight(tickers):
        return scenario_weight(stock_exposure(values, tickers)[1]) if values and tickers else "—"

    hit = names("Same direction")
    return (_label(key), ", ".join(names()), weight(names()), ", ".join(hit) or "—", weight(hit),
            *(", ".join(names(status)) or "—" for status in ("Opposite direction", "No change", "Unknown")))


def _question(st, pair, scope):
    observations = {}
    for code, m in zip("AB", pair, strict=True):
        observations[code] = m.accepted.date(), m.test.result, ""
    st.caption(f"A is {pair[0].ticker} and B is {pair[1].ticker}. On request, Apple’s on-device model sees "
               "only your two explanations and the dated result sentences, labeled A and B. It can select "
               "a question or abstain. Neither journal is updated.")
    ask_about_results(st, scope, observations, {"A": pair[0].ticker, "B": pair[1].ticker},
                      "Shared explanation", "Ask this Mac about the pair", "hp-shared-question")


def ask_about_results(st, scope, observations, labels, prompt, button, state, *, drafts=("", "")):
    """The model may only point to a visible observation and a locally authored question."""
    why = st.text_input(prompt, value=drafts[0], key=scope+"-why", max_chars=400).strip()
    other = st.text_input("Competing explanation", value=drafts[1], key=scope+"-other", max_chars=400).strip()
    if not why or not other or " ".join(why.casefold().split()) == " ".join(other.casefold().split()):
        return
    ticket = _scope(scope, observations, labels, why, other)
    if st.button(button, key=ticket+"-ask"):
        st.session_state[state] = ticket, local.select_passage(why, other, observations)
        st.rerun()
    saved, answer = st.session_state.get(state, (None, None))
    if saved != ticket:
        return
    if isinstance(answer, tuple) and answer[0] in observations and answer[1] in local._TESTS:
        question, action = local._TESTS[answer[1]]
        st.text(f"Question about {labels[answer[0]]} · {question}\n{action}", width="stretch")
    else:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


@dataclass(frozen=True)
class Finding:
    identities: tuple
    evidence: str
    focus: str
    pair: str
    reason: str

    @property
    def names(self):
        return ", ".join(k[0] for k in self.identities)

    def route(self):
        return {"hp-section": "Thesis", "hp-shared-focus": self.focus}


def findings(groups, revision):
    """One question per shared trigger, starting with aligned disagreement when present."""
    for key, members in groups.items():
        hits = [m.ticker for m in members if m.direction == "Same direction"]
        if not hits:
            continue
        pairs = [(a, b) for a, b in combinations(members, 2)
                 if "Same direction" in (a.direction, b.direction) and _aligned(a, b)]
        priority = {"Opposite direction": 0, "Same direction": 1, "No change": 2}
        pair = ""
        reason = f"{_label(key)} · Met by {', '.join(hits)}."
        if pairs:
            def order(ab):
                return priority[next((m.direction for m in ab if m.direction != "Same direction"), "Same direction")]

            a, b = min(pairs, key=order)
            pair = f"{a.ticker} and {b.ticker}"
            detail = ("moved in opposite directions" if "Opposite direction" in (a.direction, b.direction)
                      else "include one flat result" if "No change" in (a.direction, b.direction)
                      else "both met the condition")
            reason += f" {pair} {detail} for the quarter ended {a.test.sources[-1][0]}."
        else:
            reason += " No matching pair of filing periods and definitions for a joint assessment."
        unknown = [m.ticker for m in members if not m.test]
        if unknown:
            reason += f" Unchecked · {', '.join(unknown)}."
        # Observation timestamps can rotate the navigation receipt without changing a single fact.
        stable = tuple(replace(m, test=replace(m.test, receipt="") if m.test else None) for m in members)
        yield Finding(tuple(m.identity for m in members), _scope("shared-facts", key, stable),
                      _scope("shared-theses", revision, key, members), pair, reason)


def render_shared(st, profile, groups, checks, now, focus=None):
    if focus is not None:
        cue = next((f for f in findings(groups, profile.revision) if f.focus == focus), None)
        if cue is None:
            st.warning("The shared thesis evidence changed. Reopen Daily research for the current comparison.")
            return
        st.session_state["hp-shared-theses"] = True
        if len(groups) > 1:
            st.session_state["hp-shared-pick"] = next(
                k for k, ms in groups.items() if tuple(m.identity for m in ms) == cue.identities)
        if cue.pair:
            st.session_state[focus+"-pair"] = cue.pair
    if not groups or not st.checkbox("Compare shared thesis conditions", key="hp-shared-theses"):
        return
    values, day = _prices(profile, checks, now)
    fields = ("Revisit if", "Holdings", "Stock weight", "Met", "Met weight", "Opposite", "Flat", "Unchecked")
    st.html(view._wrap(view._table("Shared thesis conditions", fields,
                                   [_summary(k, members, values) for k, members in groups.items()])))
    st.caption("Only matching directions and time windows from your latest active conditions appear. "
               "Each result uses that company’s own quarters. A missing comparison leaves the condition open. "
               "Matching tests alone establish neither a common cause nor a loss.")
    st.caption(f"Share of all confirmed stocks at the {day} close. Cash excluded." if values else
               "Weights need checked, same-day closes and split history for every holding.")
    key = (next(iter(groups)) if len(groups) == 1 else
           st.selectbox("Condition to investigate", list(groups), format_func=_label, key="hp-shared-pick"))
    members = groups[key]
    scope = _scope("shared-theses", profile.revision, key, members)
    for m in members:
        st.text(f"{m.ticker} · Thesis saved {_recorded(m.thesis).date()} UTC · {m.thesis.summary}\n"
                f"Condition saved {_recorded(m.condition).date()} UTC · {m.condition.summary}", width="stretch")
        if not m.test:
            st.caption("No current checked pair of original 10-Qs for this condition.")
            continue
        st.text(f"{m.test.intervals} · Latest accepted {m.accepted.date()} UTC\n{m.test.result}", width="stretch")
        with st.container(horizontal=True):
            for end, url in m.test.sources:
                st.link_button(f"Shared test · {m.ticker} · {end}", url, key=f"{scope}-{m.identity[1]}-{end}")
    pairs = [(a, b) for a, b in combinations(members, 2) if _aligned(a, b)]
    if not pairs:
        st.caption("A side-by-side assessment needs two original comparisons with identical dates and reporting "
                   "basis, with both conditions saved before either result.")
        return
    labels = {f"{a.ticker} and {b.ticker}": (a, b) for a, b in pairs}
    label = (next(iter(labels)) if len(labels) == 1 else
             st.selectbox("Aligned pair", list(labels), key=scope+"-pair"))
    a, b = labels[label]
    if "No change" in (a.direction, b.direction):
        st.text(f"{label} · At least one result was flat. What magnitude of change would matter?")
    elif a.direction != b.direction:
        st.text(f"{label} moved in opposite ways. Which company-specific factor could explain the difference?")
    elif a.direction == "Same direction":
        st.text(f"{label} both met your condition. What evidence could distinguish a shared cause from coincidence?")
    else:
        st.text(f"{label} both moved against the condition. Which part of your original concern remains open?")
    _question(st, (a, b), _scope(scope, label))
