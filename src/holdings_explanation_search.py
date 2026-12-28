"""On-device retrieval from a selected release. A word match never establishes an explanation."""
from collections import Counter
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from math import fsum, log, sqrt
import re

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_release_claims import (
    QUARTER_OVER_QUARTER, RATE_SUBJECTS, YEAR_OVER_YEAR, margin_change, paired_amount_rate,
)


_IGNORE = frozenset("""
    and the for from this that these those with but because could have will would should were was after
    before above below than into more less when then not due did does are may about under over our its which
    year years quarter quarterly company growth increase increased higher decrease decreased lower change
    rise rises rose rising fall falls fell falling decline declined drop dropped grow grew growing down never cannot
    reported results estimate expect expected check guidance usd million billion yoy qoq sequentially
""".split())


def _terms(text):
    return frozenset(t for t in re.findall(r"[^\W\d_]+", text.casefold())
                     if (len(t) > 2 or t in {"ai", "ad", "ev", "fx"}) and t not in _IGNORE)


def _rank(text, notes, *, exclude=()):
    """Cosine similarity on binary word counts with inverse document frequency within this release."""
    query = _terms(text).difference(exclude)
    if not query:
        return []
    documents = {note: _terms(note[1]) for note in notes}
    frequency = Counter(token for words in documents.values() for token in words)
    squared = {t: (1 + log((1 + len(documents)) / (1 + frequency[t]))) ** 2 for t in frequency.keys() | query}
    length = sqrt(fsum(squared[t] for t in query))
    ranked = []
    for note, terms in documents.items():
        overlap = sorted(terms & query)
        if not overlap:
            continue
        score = fsum(squared[t] for t in overlap) / (length * sqrt(fsum(squared[t] for t in terms)))
        ranked.append((score, note, overlap))
    ranked.sort(key=lambda item: (-item[0], -item[1][0].toordinal(), item[1][1:]))
    return [(note, words) for _, note, words in ranked]


_MOVEMENT = re.compile(
    r"\b(?P<subject>[^\W\d_]+)\s+"
    r"(?:(?:did\s+(?P<negated>not\s+)?)(?P<base>grow|rise|increase|fall|decline|decrease|drop)"
    r"|(?P<past>grew|rose|increased|fell|declined|decreased|dropped))\b"
)
_RISING = {"grow", "rise", "increase", "grew", "rose", "increased"}
_MOVEMENT_SIZE = re.compile(r"\s+(?:by\s+)?(?P<sign>[-+−]?)\s*(?P<size>zero\b|\d+(?:\.\d+)?|\.\d+)")


_WINDOWS = (YEAR_OVER_YEAR, QUARTER_OVER_QUARTER)
_PERIOD_MARKERS = {window: re.compile(rf"\b{window}\b") for window in _WINDOWS}


def _movement(text, term, *, window=None):
    """Keep the direction and explicit comparison period together for this subject."""
    cues = set()
    # Retain question marks and decimal fractions. Keep labels such as "Guidance:"
    # attached to the clause so that qualifiers cannot become separate evidence.
    for clause in re.split(r"\.(?!\d)|[!;\n]|(?<=[?？])", text.casefold()):
        if clause.endswith(("?", "？")):
            continue
        if re.search(r"\b(if|unless|might|would|could|may|expected|expect|forecast|guidance)\b",
                     clause.removesuffix(" as expected")):
            continue
        for match in _MOVEMENT.finditer(clause):
            if match["subject"] != term or re.search(r"\b(no|not|never|without)\b", clause[:match.start()]):
                continue
            periods = [name for name, marker in _PERIOD_MARKERS.items() if marker.search(clause)]
            if len(periods) > 1:
                return None
            period = periods[0] if periods else None
            if window and period and period != window:
                continue
            if amount := _MOVEMENT_SIZE.match(clause, match.end()):
                # Denying a particular increase does not rule out a smaller one.
                if (match["negated"] or amount["sign"] in ("-", "−") or amount["size"] == "zero"
                        or not amount["size"].strip("0.")):
                    continue
            verb = match["past"] or match["base"]
            cues.add(((verb in _RISING, bool(match["negated"])), period))
    return next(iter(cues)) if len(cues) == 1 else None


_QUARTER_LABEL = re.compile(
    r"\b(?:q([1-4])|([1-4])q)(?:\s*(?:fy\s*|['’])?((?:19|20)?\d{2}))?\b"
    r"|\b(first|second|third|fourth)[ -](?:fiscal )?quarter\b")
_YEAR_LABEL = re.compile(r"\b(?:fy\s*((?:19|20)?\d{2})|((?:19|20)\d{2}))\b(?!\s*%)")


def _period_labels(text):
    """Check the entire note, including headings. Never translate a fiscal label into a calendar date."""
    text = text.casefold()
    ordinals = {"first": "1", "second": "2", "third": "3", "fourth": "4"}
    years = {short or full for short, full in _YEAR_LABEL.findall(text)}
    quarters = set()
    for after, before, year, ordinal in _QUARTER_LABEL.findall(text):
        quarters.add(after or before or ordinals[ordinal])
        if year:
            years.add(year)
    if len(quarters) > 1 or len(years) > 1:
        return None
    return next(iter(quarters), ""), next(iter(years), "")


def _contrast(ranked):
    """Seek one additional passage without pitting different named periods against each other."""
    if not ranked:
        return None
    first, terms = ranked[0]
    labels = _period_labels(first[1])
    if labels is None:
        return None
    initial = {t: _movement(first[1], t) for t in terms}
    for note, words in ranked[1:]:
        if _period_labels(note[1]) != labels:
            continue
        contrasts = []
        for term in words:
            before = initial.get(term)
            after = _movement(note[1], term) if before else None
            if not after:
                continue
            if before[1] == after[1] and _opposite(before[0], after[0]):
                contrasts.append(term)
        if contrasts:
            return note, contrasts
    return None


def _opposite(before, after):
    return ((before[0] == after[0] and before[1] != after[1])
            or (before[0] != after[0] and not before[1] and not after[1]))


_VERB = r"(grow|rise|increase|fall|decline|decrease|drop)"


def _prediction(query, *, thesis_test=False):
    """Use one grammar for the review labels and the comparison itself."""
    wording = " ".join(query.casefold().split()).removesuffix(".")
    phrase = r"([^\W\d_]+(?: [^\W\d_]+){0,4})"
    period = rf"(?: ({YEAR_OVER_YEAR}|{QUARTER_OVER_QUARTER}))?"
    if thesis_test:
        match = re.fullmatch(r"(?:revisit if )?" + phrase + " " + _VERB + "s?" + period, wording)
    else:
        match = (re.fullmatch(phrase + " will " + _VERB + period, wording)
                 or re.fullmatch("i expect " + phrase + " to " + _VERB + period, wording))
    if not match:
        return None
    subject, expected, period = match.groups()
    if not _terms(subject) or re.search(r"\b(if|unless|no|not|only|without|never|or|and|may|might|would|could|"
                                       r"guidance|forecast|expected|some|all)\b", subject):
        return None
    window = next((name for name, marker in _PERIOD_MARKERS.items() if marker.fullmatch(period or "")), None)
    return subject, expected, window


def forecast_yoy_direction(basis, query):
    """Only a forecast of the entire filed measure against the same quarter last year."""
    return forecast_direction(basis, query, window=YEAR_OVER_YEAR)


def forecast_direction(basis, query, *, window):
    prediction = _prediction(query)
    if prediction and prediction[0] == RATE_SUBJECTS.get(basis) and prediction[2] == window:
        return "Up" if prediction[1] in _RISING else "Down"
    return None


def annual_predictions(entry):
    return (forecast_yoy_direction(entry.basis, entry.reason),
            forecast_yoy_direction(entry.basis, entry.alternative))


def sequential_predictions(entry):
    return tuple(forecast_direction(entry.basis, query, window=QUARTER_OVER_QUARTER)
                 for query in (entry.reason, entry.alternative))


def dollar_direction(before, after):
    """Compare signed amounts directly, including flat years and losses."""
    return "Up" if after > before else "Down" if after < before else "Flat"


def comparison_period(query):
    prediction = _prediction(query)
    if not prediction or not prediction[2]:
        return ""
    return "YoY" if prediction[2] == YEAR_OVER_YEAR else "QoQ"


def forecast_wording(query, notes, *, measure=None, basis=None):
    """Compare explicit directions on one full subject. A negation need not assert the reverse."""
    return _directions(query, notes, measure=measure, basis=basis)


def _test_directions(condition, notes):
    """A saved invalidation test is a condition, not a forecast. Require a complete, standalone observation."""
    return _directions(condition, notes, thesis_test=True)


def _directions(query, notes, *, measure=None, basis=None, thesis_test=False):
    prediction = _prediction(query, thesis_test=thesis_test)
    if not prediction:
        return {}
    subject, expected, window = prediction
    if measure is not None and subject != " ".join(measure.casefold().split()):
        return {}
    term = subject.split()[-1]
    suffix = rf" {window}" if window else ("" if thesis_test else rf"(?: {YEAR_OVER_YEAR})?")
    statement = re.compile(re.escape(subject) + r" (?:grew|rose|increased|fell|declined|decreased|dropped|"
                           r"(?P<denial>did not) " + _VERB + r")(?: (?:by )?(?P<amount>\d+(?:\.\d+)?)%)?"
                           + suffix + r"\.?")
    directions = {}
    predicted = expected in _RISING, False
    for note, _ in _rank(subject, notes):
        if thesis_test and subject == "operating margin" and (points := margin_change(note[1], window)):
            directions[note] = "Same" if (points > 0) == predicted[0] else "Contrary"
            continue
        if (subject == RATE_SUBJECTS.get(basis)
                and (claim := paired_amount_rate(basis, note[1], window=window or YEAR_OVER_YEAR))):
            directions[note] = "Same" if (claim[1] > 0) == predicted[0] else "Contrary"
            continue
        text = " ".join(note[1].casefold().split())
        # The release date alone cannot verify which fiscal quarter a passage heading names.
        if _period_labels(text) != ("", ""):
            continue
        # Keep the full subject and reject questions, qualifiers and conflicting directions.
        sentences = (text,) if thesis_test else re.split(r"(?<=\.) ", text)
        matches = [m for s in sentences if (m := statement.fullmatch(s))]
        # Missing a specific growth rate leaves the direction open.
        if not matches or any(m["amount"] and (m["denial"] or not m["amount"].strip("0.")) for m in matches):
            continue
        cue = _movement(text, term, window=window)
        if not cue:
            continue
        actual = cue[0]
        if actual == predicted:
            directions[note] = "Same"
        elif actual and _opposite(predicted, actual):
            directions[note] = "Contrary"
    return directions


def _forecast_contrast(query, notes, *, basis=None):
    """Surface the highest-ranked contrary passage even without two opposing release notes."""
    directions = forecast_wording(query, notes, basis=basis)
    return next((note for note, direction in directions.items() if direction == "Contrary"), None)


def _opposing_notes(ranked):
    """Keep the top lexical hit and the highest-ranked opposing pair, even below a neutral title."""
    for index, (note, _) in enumerate(ranked[:-1]):
        if other := _contrast(ranked[index:]):
            return ((note, other[1]), other) if index else (other,)
    return ()


def _shared_question(st, ticker, contrasts):
    if contrasts:
        topic = ", ".join(contrasts[0][1])
        st.text(f"{ticker} · Do both passages about {topic} cover the same period, segment and definition? "
                "Which dated figure could distinguish the two statements?", width="stretch")


def _later_notes(row, link, summary, today):
    if not summary or summary.get("eps_conflict"):
        return (), ()
    saved = _utc_timestamp(row.saved_at).date()
    notes = [note for note in summary["facts"] if saved < note[0] <= today and note[0] >= summary["released"]]
    shared = _terms(link.test) & (_terms(row.event) | _terms(link.role))
    return notes, shared


def later_test_matches(row, summaries, today):
    """Return only issuer-specific matches on distinctive test terms for the daily cue."""
    matches = {}
    for link in row.links:
        notes, shared = _later_notes(row, link, summaries.get(link.identity), today)
        if notes and (ranked := _rank(link.test, notes, exclude=shared)):
            matches[link.identity] = ranked
    return matches


def _linked_test_labels(st, link, ranked, summary, saved, comparison):
    """Compare wording only for an explicit time window and a later release."""
    prediction = _prediction(link.test, thesis_test=True)
    if not prediction or not prediction[2]:
        return {}
    directions = _test_directions(link.test, [note for note, _ in ranked])
    if not directions and not comparison:
        return {}
    if summary["released"] <= saved:
        st.caption(f"{link.ticker} · The release predates or shares the day you saved this test. "
                   "A later note date cannot establish a new result.")
        return {}
    if len(set(directions.values())) > 1:
        st.caption(f"{link.ticker} · Passages disagree on the test direction. Check the original figures and scope.")
    labels = {note: " · Same direction as test" if value == "Same" else " · Contrasts with test"
              for note, value in directions.items()}
    if comparison:
        checks = comparison.passage_checks(summary, ranked, directions)
        if checks:
            st.caption(f"{link.ticker} · Check the marked passages against both 10-Qs above. "
                       "A passage can match your test even when the filed numbers differ.")
        for note, issue in checks.items():
            labels[note] = f"{labels.get(note, '')} · {issue}"
    return labels


def render_hypothesis_search(st, row, summaries, now, *, filings=None):
    """Compare the words of each disproof test with its own company's later notes."""
    saved = _utc_timestamp(row.saved_at).date()
    today = now.date()
    if saved >= today:
        st.caption("Check again when there are notes dated after the day this hypothesis was saved.")
        return
    # Include the full notes here. A test can mention details outside the original topic filter.
    selected = [(link, summaries[link.identity]) for link in row.links]
    scope = row, today, [(s["status"], s["accession"], s["released"], s.get("eps_conflict"), s["facts"])
                         for _, s in selected]
    key = "hp-test-notes-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox("Check later notes against these tests", key=key):
        return
    st.caption(f"Searches each company's local transcriptions dated after {saved} UTC and on or after its release. "
               "The closest wording may be guidance or say the opposite. Check direction, period and figures "
               "in the source before judging the link.")
    displayed = {}
    labeled = False
    for link, summary in selected:
        name = link.ticker
        if summary.get("eps_conflict"):
            st.caption(f"{name} · Resolve the conflicting release figures before checking this test.")
            continue
        notes, shared = _later_notes(row, link, summary, today)
        if not notes:
            st.caption(f"{name} · No eligible later note for this test.")
            continue
        ranked = _rank(link.test, notes, exclude=shared)
        label = "Test wording"
        if not ranked:
            st.caption(f"{name} · No distinct test wording matched. The question remains open.")
            ranked = _rank(" ".join(sorted(shared)), notes)
            label = "Shared wording only"
        if ranked:
            shared_only = label == "Shared wording only"
            comparison = filings.get(link.identity) if filings else None
            cues = {} if shared_only else _linked_test_labels(st, link, ranked, summary, saved, comparison)
            labeled |= bool(cues)
            (day, text, url), words = ranked[0]
            st.text(f"{name} · {label}{cues.get(ranked[0][0], '')} · {', '.join(words)}\n"
                    f"{link.test}\n{day} · {text}", width="stretch")
            st.caption(f"{name} · {summary['status']}")
            st.link_button(f"{name} · Test source · {day}", url, key=key + "-" + link.sec_cik)
            contrasts = _opposing_notes(ranked)
            prefix = "Shared wording only · " if shared_only else ""
            for n, (note, overlap) in enumerate(contrasts):
                date, excerpt, source = note
                st.text(f"{name} · {prefix}Contrasting wording to check{cues.get(note, '')} · "
                        f"{', '.join(overlap)}\n{date} · {excerpt}", width="stretch")
                st.link_button(f"{name} · Test source · {date}", source, key=f"{key}-contrast-{link.sec_cik}-{n}")
            if shared_only:
                _shared_question(st, name, contrasts)
                continue
            displayed[link.identity] = ranked
            shown = {note for note, _ in contrasts}
            for n, (note, _) in enumerate(ranked[1:], 2):
                if note in shown:
                    continue
                date, excerpt, source = note
                st.text(f"{name} · Additional match{cues.get(note, '')} · {date}\n{excerpt}", width="stretch")
                st.link_button(f"{name} · Test source · {date}", source, key=f"{key}-{link.sec_cik}-{n}")
    if labeled:
        st.caption("Each direction compares a passage with that company’s test for what would disprove the link. "
                   "Check the fiscal dates and definition before deciding whether the test was met.")
    return displayed


@dataclass(frozen=True)
class ThesisSearch:
    key: str = ""
    cutoff: date | None = None
    ranked: tuple = ()
    issue: str = ""
    condition: str = ""


def active_condition(issuer, follow, now):
    from src.holdings_intelligence import _recorded, latest_thesis_item
    from src.verified_workbench_evidence import _private_evidence_available

    journal = follow.journal
    if (not journal or not journal.current_thesis or follow.note_status == "unavailable"
            or journal.profile_key != "local" or journal.ticker != issuer.ticker or not _private_evidence_available()
            or (journal.latest_thesis_review and _recorded(journal.latest_thesis_review) > now)):
        return None
    return latest_thesis_item(journal.current_thesis, journal.invalidation_conditions, now)


def thesis_search(issuer, follow, summary, raw, check, status, now, revision, *, filing=""):
    """Find leads for one owner-defined invalidation condition. This cannot change a review."""
    from src.holding_disclosures import original_period_filing
    from src.holdings_intelligence import _recorded
    from src.holdings_post_earnings import _checked_inventory

    condition = active_condition(issuer, follow, now)
    if not condition:
        return ThesisSearch()
    if summary.get("eps_conflict"):
        return ThesisSearch(issue="Resolve the conflicting release figures before checking this thesis test.")
    checked = _checked_inventory(issuer, raw, check, status, now)
    end = str(summary["end"])
    anchor = original_period_filing(checked, end) if checked else None
    if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != summary["accession"]
            or anchor != checked["latest"]["quarterly"]
            or any(r["period_end"] >= end for r in checked["periods"]["annual"])
            or summary["released"] > _utc_timestamp(checked["observed_at"]).date()):
        return ThesisSearch(issue="Check the latest SEC filing and release period before searching this thesis test.")
    thesis, review = follow.journal.current_thesis, follow.journal.latest_thesis_review
    cutoff = max(_recorded(condition), _recorded(review) if review else _recorded(thesis)).date()
    notes = [r for r in summary["facts"] if cutoff < r[0] <= now.date() and r[0] >= summary["released"]]
    if not notes:
        return ThesisSearch(issue=f"No eligible release notes dated after your test or review on {cutoff} UTC.")
    periods = tuple(row["end"] for row in summary["history"])
    scope = (revision, issuer.ticker, issuer.sec_cik, thesis, condition, review, checked["packet_digest"],
             summary["status"], summary["released"], summary["prior_end"], summary["basis"], periods, filing, notes)
    key = "hp-thesis-test-" + sha256(repr(scope).encode()).hexdigest()[:24]
    ranked = _rank(condition.summary, notes, exclude=("revisit", "thesis", "test"))
    return ThesisSearch(key, cutoff, tuple(ranked), condition=condition.summary)


def render_thesis_search(st, issuer, search, summary, *, comparison=None):
    if search.issue:
        st.caption(search.issue)
    if not search.key:
        return
    key, cutoff, ranked = search.key, search.cutoff, search.ranked
    if not st.checkbox(f"Check later notes against my {issuer.ticker} thesis test", key=key):
        return
    if not ranked:
        st.caption("No distinctive wording matched. The question remains open.")
        return
    st.caption(f"Notes after {cutoff} UTC · Release {summary['released']} · 10-Q ended {summary['end']}. "
               "These are local transcriptions. Matching the filing does not verify each passage.")
    directions = _test_directions(search.condition, [note for note, _ in ranked])
    checks = comparison.passage_checks(summary, ranked, directions) if comparison else {}
    leads = dict((ranked[0], *_opposing_notes(ranked)))
    lexical_count = len(leads)
    for direction in ("Same", "Contrary"):
        for note, words in ranked:
            if directions.get(note) == direction:
                leads.setdefault(note, words)
                break
    if checks:
        for note, words in ranked:
            if note in checks:
                leads.setdefault(note, words)
        st.caption("Check the marked notes against both filings. Do they refer to the same business "
                   "and accounting definition? A rounding tie leaves the comparison open.")
    elif comparison and not comparison.aligned(summary):
        st.caption("Check the comparison period and revenue definition before comparing notes with the filings.")
    if directions:
        st.caption("These labels compare wording with your saved condition. They do not decide whether it was met.")
    for index, (note, words) in enumerate(leads.items()):
        day, text, url = note
        label = "Contrasting wording to check" if index else "Closest wording"
        if direction := directions.get(note):
            cue = "Same direction as test" if direction == "Same" else "Contrasts with test"
            label = f"{label} · {cue}" if index < lexical_count else cue
        elif index >= lexical_count and note in checks:
            label = "Figure to check"
        st.text(f"{label} · {', '.join(words)} · {day}\n{text}", width="stretch")
        if note in checks:
            st.caption(checks[note])
        st.link_button(f"{issuer.ticker} · Thesis test source · {day}", url, key=f"{key}-{index}")
    if len(set(directions.values())) > 1:
        st.caption("The passages disagree on the test direction. Which dated figure could resolve the difference?")
    st.caption("Check the period, segment and definitions before judging the test. "
               "Only a review you save in Notes changes your thesis history.")


def render_explanation_search(st, figure, summary, anchor, now, evidence, *, operating=None, year_ago=None,
                              guidance_review=None, previous_quarter=None, lesson_source=None):
    """Only invoked next to an estimate matched to the current holding and checked original 10-Q."""
    entry = figure.entry
    if (not summary or not entry.reason or not entry.alternative or summary.get("eps_conflict")
            or str(summary["end"]) != entry.end or summary["accession"] != anchor["accession"]
            or summary["released"] > now.date()):
        return
    notes = [note for note in summary["facts"] if summary["released"] <= note[0] <= now.date()]
    if not notes:
        return
    scope = evidence, figure, summary["released"], notes
    key = "hp-explain-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox(f"Find release notes for my {figure.label} explanations", key=key):
        return
    locked = _utc_timestamp(entry.saved_at)
    st.caption(f"{entry.ticker} · Locked {locked:%Y-%m-%d} · Release {summary['released']} · "
               "Searches notes dated from publication onward for words unique to each explanation. "
               "Rarer matches rank higher. A note can include guidance or contradict your reasoning.")
    shared = _terms(entry.reason) & _terms(entry.alternative)
    results, prompts = {}, {}
    shared_contrasts = ()
    for label, query in (("Original assumption", entry.reason), ("Alternative", entry.alternative)):
        if contrary := _forecast_contrast(query, notes, basis=entry.basis):
            prompts.setdefault(contrary, []).append(f"{label} at lock · {query}")
        ranked = _rank(query, notes, exclude=shared)
        distinct = _terms(query) - shared
        missing = distinct.difference(*(words for _, words in ranked))
        if missing:
            st.text(f"{label} · Words not found in these notes · {', '.join(sorted(missing))}", width="stretch")
        elif not distinct:
            st.caption(f"{label} · No distinct search terms.")
        if ranked:
            note, words = ranked[0]
            results.setdefault(note, []).append(f"{label} · Matched words · {', '.join(words)}")
            for counter, terms in _opposing_notes(ranked):
                results.setdefault(counter, []).append(f"{label} · Contrasting wording to check · {', '.join(terms)}")
    if not results:
        st.caption("These word matches cannot distinguish the explanations. "
                   "Check negation, direction and figures in the original wording.")
        if ranked := _rank(" ".join(sorted(shared)), notes):
            note, words = ranked[0]
            results[note] = [f"Shared wording only · {', '.join(words)}"]
            shared_contrasts = _opposing_notes(ranked)
            for counter, terms in shared_contrasts:
                results[counter] = [f"Shared wording only · Contrasting wording to check · {', '.join(terms)}"]
    for note in prompts:
        results.setdefault(note, [])
    for index, ((day, text, url), labels) in enumerate(results.items()):
        if claims := prompts.get((day, text, url)):
            st.text("\n".join([*claims, "Different direction in the release wording · Check the passage below."]),
                    width="stretch")
        st.text("\n".join(labels + [text]), width="stretch")
        st.link_button(f"{entry.ticker} · Note source · {day}", url, key=f"{key}-{index}")
        if len(labels) > 1:
            st.caption("Both explanations point to the same note. Count it only once.")
    _shared_question(st, entry.ticker, shared_contrasts)
    if prompts:
        st.caption("Does the passage cover the same period, business and measure as your forecast? "
                   "A wording difference leaves the outcome and cause open for review.")
    if results:
        st.caption("Which observation would distinguish these explanations? A missing word is not evidence "
                   "against a claim. Contrasting wording can refer to different segments or periods. "
                   "Check the source before recording a judgment.")
    from src.holdings_passage_review import render_passage_review
    render_passage_review(st, figure, notes, key, anchor, operating=operating, year_ago=year_ago,
                          prior_end=summary.get("prior_end"), release_basis=summary.get("basis"),
                          previous_quarter=previous_quarter, lesson_source=lesson_source,
                          guidance=guidance_review[1] if guidance_review and guidance_review[0] == figure else None)
