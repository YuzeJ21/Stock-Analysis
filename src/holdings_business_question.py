"""Answer a narrowly specified historical question across the current portfolio."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
import re

from src import holdings_review as view
from src.company_operating_metrics import _metrics, _same_year_interval
from src.company_sec_online_preview import REVENUE_LABELS, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_cash_quality import CashBridge, cash_bridge
from src.holdings_concentration import stock_exposure
from src.holdings_explanation_search import _RISING, active_condition
from src.holdings_intelligence import _recorded
from src.holdings_release_claims import QUARTER_OVER_QUARTER, YEAR_OVER_YEAR
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices, ask_about_results
from src.holdings_thesis_filings import filing_prediction, measure_pair
from src.reported_earnings import _adjacent_quarters

_SUBJECT = "(revenue|net sales|operating margin|net income|cash margin)"
_BASE = "(grow|rise|increase|fall|decline|decrease|drop)"
_PAST = "(grew|rose|increased|fell|declined|decreased|dropped)"
_TIME = f"({YEAR_OVER_YEAR}|{QUARTER_OVER_QUARTER})"


def parse(question):
    text = " ".join(question.casefold().split())
    for start, verb in (("(?:where did|did) ", _BASE), ("", _PAST)):
        clause = f"{_SUBJECT} {verb}"
        match = re.fullmatch(rf"{start}{clause}(?: (?:while|and|but) {clause})? {_TIME}[.?]?", text)
        if start and not match:
            match = re.fullmatch(rf"{start}{clause} while {_SUBJECT} {_PAST} {_TIME}[.?]?", text)
        if match:
            a, first, b, second, period = match.groups()
            if b and (a == b or {a, b} == {"net sales", "revenue"}):
                return None
            window = YEAR_OVER_YEAR if re.fullmatch(YEAR_OVER_YEAR, period) else QUARTER_OVER_QUARTER
            parts = tuple((s, v in _RISING) for s, v in ((a, first), (b, second)) if s)
            return parts, window


@dataclass(frozen=True)
class Fact:
    subject: str
    basis: str
    before: Decimal
    after: Decimal
    up: bool

    @property
    def direction(self):
        return "Flat" if self.before == self.after else "Rose" if self.after > self.before else "Fell"

    @property
    def matches(self):
        return self.direction == ("Rose" if self.up else "Fell")

    @property
    def statement(self):
        if self.subject == "operating margin":
            amounts = f"{self.before:.4f}% → {self.after:.4f}%"
        else:
            amounts = f"{view.exact_usd(self.before)} → {view.exact_usd(self.after)}"
        basis = " · " + REVENUE_LABELS[self.basis] if self.basis in REVENUE_LABELS else ""
        return f"{self.subject.capitalize()} · {self.direction} · {amounts}{basis}"


@dataclass(frozen=True)
class CashFact(Fact):
    bridge: CashBridge

    @property
    def statement(self):
        left, right = self.bridge.prior, self.bridge.current
        return (f"Cash margin after PP&E · {self.direction} · {self.before:.4f}% → {self.after:.4f}%\n"
                f"Operating cash / sales · {left.operations:.4f}% → {right.operations:.4f}%\n"
                f"PP&E spending / sales · {left.spending:.4f}% → {right.spending:.4f}%")


def _cash_fact(prior, current, up):
    metrics = [_metrics((q.period,)) for q in (prior, current)]
    bridge = cash_bridge(*metrics)
    if not bridge:
        return None
    definitions = metrics[0]["cash_generation_ratio"].definitions
    fields = {"revenue", "capital_expenditures", "cash_from_operations"}
    fields.update(tag for _, tag in definitions)
    amounts = []
    with localcontext() as ctx:
        ctx.prec = 60
        for q, values in zip((prior, current), metrics, strict=True):
            sales = Decimal(str(values["revenue"].value))
            namespace, tag = values["revenue"].definitions[0]
            if (namespace != "us-gaap" or q.figures.get(tag) != sales or fields & q.conflicts):
                return None
            cash = Decimal(str(values["cash_from_operations"].value))
            spending = Decimal(str(values["capital_expenditures"].value))
            # Divide once so equal cash margins stay flat even for repeating decimals.
            amounts.append((cash - spending) * 100 / sales)
    return CashFact("cash margin", repr(definitions), *amounts, up, bridge)


def _cash_changes(st, results):
    rows = []
    for (ticker, _), answer in results.items():
        for fact in answer.facts:
            if not isinstance(fact, CashFact):
                continue
            left, right = fact.bridge.prior, fact.bridge.current
            effects = right.operations - left.operations, left.spending - right.spending, fact.after - fact.before
            rows.append((ticker, answer.reports[-1].period.end, *(view.pct(x, unit=" pp") for x in effects)))
    if rows:
        columns = ("Holding", "Quarter end", "Operating cash effect", "PP&E spending effect", "Cash margin change")
        st.html(view._wrap(view._table("What changed cash margin?", columns, rows)))
        st.caption("Both effects use the same period’s sales. Higher PP&E spending per dollar of sales "
                   "reduces cash margin. Effects add before rounding. Check working capital and investment "
                   "timing in the filings before drawing conclusions.")


@dataclass(frozen=True)
class Answer:
    key: tuple
    reports: tuple
    facts: tuple
    issue: str = ""

    @property
    def status(self):
        if self.issue:
            return "Unknown"
        return "Matches" if all(f.matches for f in self.facts) else "Counterexample"

    @property
    def text(self):
        periods = " → ".join(f"{q.period.start} to {q.period.end}" for q in self.reports)
        return periods + "\n" + "\n".join(f.statement for f in self.facts if f)


def answer(company, parsed, inventory, incomplete):
    _, window = parsed
    key = company.key
    if key in incomplete or not inventory or not company.latest:
        return Answer(key, (), (), "No checked latest 10-Q.")
    current = company.latest
    if window == YEAR_OVER_YEAR:
        prior = company.prior
    else:
        prior = company.reports[-2][1] if len(company.reports) > 1 else None
    return compare_reports(key, parsed, inventory, prior, current, require_latest=True)


def compare_reports(key, parsed, inventory, prior, current, *, require_latest):
    parts, window = parsed

    def verified(report, *, latest=False):
        p = report.period
        anchor = original_period_filing(inventory, p.end)
        return (report.identity == key and anchor and anchor["form"] == p.form == "10-Q"
                and anchor["source_url"] == p.source_url and anchor["accession"] == p.accession
                and _utc_timestamp(anchor["accepted_at"]) == report.accepted_at
                and (not latest or inventory["latest"]["quarterly"] == anchor))

    if not verified(current, latest=require_latest):
        return Answer(key, (), (), "Verify the original 10-Q.")
    if window == YEAR_OVER_YEAR:
        aligned = prior and _same_year_interval(prior.period, current.period)
    else:
        aligned = prior and _adjacent_quarters(prior.period, current.period)
    if not aligned or prior.accepted_at >= current.accepted_at or not verified(prior):
        # A new checked quarter still matters to a followed question even without its comparator.
        return Answer(key, (current,), (), "No comparable original quarter.")
    facts = []
    for subject, up in parts:
        if subject == "cash margin":
            facts.append(_cash_fact(prior, current, up))
            continue
        values = measure_pair(subject, prior, current)
        facts.append(Fact(subject, *values, up) if values else None)
    missing = [s for (s, _), fact in zip(parts, facts, strict=True) if not fact]
    issue = "No comparable " + " or ".join(missing) + "." if missing else ""
    return Answer(key, (prior, current), tuple(facts), issue)


def _context(st, rows, parsed, now, results):
    parts, window = parsed
    entries = []
    for issuer, evidence, follow in rows:
        key = issuer.ticker, issuer.sec_cik
        if key not in results or issuer != evidence.issuer:
            continue
        condition = active_condition(issuer, follow, now)
        prediction = condition and filing_prediction(condition.summary)
        if not prediction or prediction[2] != window or prediction[0] not in dict(parts):
            continue
        subject, verb, _ = prediction
        direction = "Same direction" if (verb in _RISING) == dict(parts)[subject] else "Opposite direction"
        stamp = _recorded(condition).date()
        reports = results[key].reports
        timing = ("No comparable dates" if not reports else
                  "Before quarter end" if stamp.isoformat() < reports[-1].period.end else "At or after quarter end")
        entries.append((key[0], str(stamp), condition.summary, direction, timing))
    if entries:
        fields = ("Holding", "Saved UTC", "My active condition", "vs question", "Recorded")
        st.html(view._wrap(view._table("Related thesis conditions", fields, entries)))
        st.caption("This compares wording with your question. Use Thesis to check original timing and review history.")
    else:
        st.caption("No active condition matches a requested measure and period.")


def _challenge(st, answers, token):
    eligible = {a.key[0]: a for a in answers if not a.issue}
    if not eligible:
        return
    chosen = st.multiselect("Results to challenge on this Mac", list(eligible), max_selections=4, key=token+"-choose")
    if not chosen or any(name not in eligible for name in chosen):
        return
    labels = dict(zip("ABCD", chosen))
    observations = {}
    for code, name in labels.items():
        item = eligible[name]
        day = item.reports[-1].accepted_at.date()
        observations[code] = day, item.text, ""
        st.text(f"{code} · {name} · SEC acceptance {day} UTC\n{item.text}", width="stretch")
    st.caption("Only the selected sentences with dates, labeled by letter, and your two explanations go to "
               "Apple’s on-device model when requested. The question, tickers, weights and thesis notes stay "
               "outside the packet unless you type them into the explanations. The model can abstain.")
    ask_about_results(st, _scope(token, chosen), observations, labels, "My explanation for these results",
                      "Ask this Mac which result to question", "hp-business-question-answer")


def render_question(st, companies, profile, context, journal_rows, root, review_sources=None, *, history=None):
    from src.holdings_question_monitor import begin, controls

    field = _scope("filed-question", profile.revision)
    saved, focus = begin(st, root, profile, field)
    joint = st.session_state.pop("hp-overlap-focus", None)
    if joint:
        from src.holdings_daily_overlap import preselect
        if focus or not preselect(st, joint, saved, companies, context, profile.revision, field):
            st.warning("The overlapping results changed. Reopen Daily research for the current evidence.")
            return
    if (not focus and saved and len(saved[0]) > 1
            and st.checkbox("Where do my followed questions overlap?", key=_scope(field, "overlap", saved[1]))):
        from src.holdings_question_overlap import render
        render(st, companies, profile, context, *saved, history=history, root=root)
        return
    st.caption("Ask about revenue, net sales, operating margin, net income or cash margin. Use one or two "
               "directions and finish with YoY or QoQ. Try “Did operating margin rise while cash margin fell YoY?” "
               "Cash margin uses directly reported quarterly operating cash less PP&E spending, divided by sales. "
               "Year-to-date totals alone cannot answer it.")
    question = st.text_input("Question about filed quarters", placeholder="Where did revenue rise while operating margin fell YoY?",
                             max_chars=180, key=field)
    if not question.strip():
        return
    parsed = parse(question)
    if not parsed:
        st.caption("I couldn’t identify an exact test. Try “Revenue rose while operating margin fell YoY” "
                   "or “Did revenue fall QoQ?”")
        return
    parts, window = parsed
    results = {k: answer(c, parsed, context["inventories"].get(k), context["incomplete"])
               for k, c in companies.items()}
    if not controls(st, root, profile, parsed, results, saved, focus, context):
        return
    period = "YoY" if window == YEAR_OVER_YEAR else "QoQ"
    fields = ("Holding", "Quarter end", *(f"{s.capitalize()} {'up' if up else 'down'} {period}?"
              for s, up in parts), "Result")
    rows = []
    for k, a in results.items():
        day = a.reports[-1].period.end if a.reports else "—"
        moves = [f.direction if f else "—" for f in a.facts] if a.facts else ["—"] * len(parts)
        rows.append((k[0], day, *moves, a.status))
    st.html(view._wrap(view._table("Question across holdings", fields, rows)))
    values, day = _prices(profile, context["checks"], context["now"])
    groups = []
    for status in ("Matches", "Counterexample", "Unknown"):
        names = [k[0] for k, a in results.items() if a.status == status]
        weight = scenario_weight(stock_exposure(values, names)[1]) if values else "—"
        groups.append((status, ", ".join(names) or "None", weight))
    st.html(view._wrap(view._table("Question coverage", ("Result", "Holdings", "Stock weight"), groups)))
    st.caption((f"All confirmed stocks at the {day} close. " if values else "Weights need all checked closes. ")
               + "Each business uses its own latest direct quarter. A flat figure fails a strict direction. "
               "Missing evidence keeps the whole answer unknown. This is a historical comparison.")
    _cash_changes(st, results)
    token = _scope("portfolio-query", profile.revision, parsed, results)
    if st.checkbox("Did this pattern repeat or depend on the comparison period?", key=token+"-trend"):
        from src.holdings_question_trends import render_trends
        render_trends(st, parsed, companies, results, context, values, token, root, profile, review_sources)
    for k, a in results.items():
        if a.issue:
            st.caption(f"{k[0]} · {a.issue}")
        if len(a.reports) == 2:
            with st.expander(f"Check {k[0]} · {a.status}"):
                st.text(a.text, width="stretch")
                with st.container(horizontal=True):
                    for r in a.reports:
                        st.link_button(f"{k[0]} · Question 10-Q · {r.period.end}", r.period.source_url,
                                       key=_scope(token, k, r.period.end))
    supported = [s for s, _ in parts if s != "cash margin"]
    if len(supported) < len(parts):
        st.caption("Thesis and earlier judgment comparisons cover only " + supported[0] + "." if supported else
                   "Cash margin can be followed here. Matching cash margin to thesis wording is unavailable.")
    if supported and journal_rows and st.checkbox("Compare with my active thesis conditions", key=token+"-context"):
        _context(st, journal_rows, parsed, context["now"], results)
    retained = focus[2] if focus else ()
    if retained:
        st.session_state[token+"-kept"] = True
    if supported and st.checkbox("Do these filings challenge explanations I kept?", key=token+"-kept"):
        from src.holdings_question_memory import render_memory
        render_memory(st, root, profile, parsed, companies, results, context, token, focus=retained)
    _challenge(st, results.values(), token)
    if (review_sources and len(journal_rows) > len(companies)
            and st.checkbox("Ask the same question about my watchlist", key=token+"-unheld")):
        from src.holdings_question_candidates import render_candidates
        _, watchlist = review_sources(disclosures=False)
        render_candidates(st, profile, watchlist, context, parsed, results, values, day, token)
