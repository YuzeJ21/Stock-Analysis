"""On-device retrieval from a selected release. A word match never establishes an explanation."""
from collections import Counter
from hashlib import sha256
from math import fsum, log, sqrt
import re

from src.company_sec_online_preview import _utc_timestamp


_IGNORE = frozenset("""
    and the for from this that these those with but because could have will would should were was after
    before above below than into more less when then not due did does are may about under over our its which
    year years quarter quarterly company growth increase increased higher decrease decreased lower change
    rise rises rose rising fall falls fell falling decline declined grow grew growing down never cannot
    reported results estimate expect expected check guidance usd million billion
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


def _movement(text, term):
    """Find an unambiguous wording cue directly attached to this term, without inferring any amounts."""
    cues = set()
    for clause in re.split(r"[.!?;:\n]", text.casefold()):
        if re.search(r"\b(if|unless|might|would|could|may|expected|expect|forecast|guidance)\b",
                     clause.removesuffix(" as expected")):
            continue
        for match in _MOVEMENT.finditer(clause):
            if match["subject"] != term or re.search(r"\b(no|not|never|without)\b", clause[:match.start()]):
                continue
            verb = match["past"] or match["base"]
            cues.add((verb in _RISING, bool(match["negated"])))
    return next(iter(cues)) if len(cues) == 1 else None


def _contrast(ranked):
    """Seek one additional passage. Opposite wording can refer to different periods or segments."""
    if not ranked:
        return None
    first, terms = ranked[0]
    initial = {t: _movement(first[1], t) for t in terms}
    for note, words in ranked[1:]:
        contrasts = []
        for term in words:
            before = initial.get(term)
            after = _movement(note[1], term) if before else None
            if not after:
                continue
            if ((before[0] == after[0] and before[1] != after[1])
                    or (before[0] != after[0] and not before[1] and not after[1])):
                contrasts.append(term)
        if contrasts:
            return note, contrasts
    return None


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


def render_hypothesis_search(st, row, summaries, now):
    """Find possible tests in local notes without classifying the direction of evidence."""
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
            (day, text, url), words = ranked[0]
            st.text(f"{name} · {label} · {', '.join(words)}\n{link.test}\n{day} · {text}", width="stretch")
            st.caption(f"{name} · {summary['status']}")
            st.link_button(f"{name} · Test source · {day}", url, key=key + "-" + link.sec_cik)
            if label != "Test wording":
                continue
            displayed[link.identity] = ranked
            other = _contrast(ranked)
            if other:
                (date, excerpt, source), overlap = other
                st.text(f"{name} · Contrasting wording to check · {', '.join(overlap)}\n{date} · {excerpt}",
                        width="stretch")
                st.link_button(f"{name} · Test source · {date}", source, key=key + "-contrast-" + link.sec_cik)
            for n, (note, _) in enumerate(ranked[1:], 2):
                if other and note == other[0]:
                    continue
                date, excerpt, source = note
                st.text(f"{name} · Additional match · {date}\n{excerpt}", width="stretch")
                st.link_button(f"{name} · Test source · {date}", source, key=f"{key}-{link.sec_cik}-{n}")
    return displayed


def render_explanation_search(st, figure, summary, anchor, now, evidence):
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
    results = {}
    for label, query in (("Original assumption", entry.reason), ("Alternative", entry.alternative)):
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
            if other := _contrast(ranked):
                counter, terms = other
                results.setdefault(counter, []).append(f"{label} · Contrasting wording to check · {', '.join(terms)}")
    if not results:
        st.caption("These word matches cannot distinguish the explanations. "
                   "Check negation, direction and figures in the original wording.")
        if ranked := _rank(" ".join(sorted(shared)), notes):
            note, words = ranked[0]
            results[note] = [f"Shared wording only · {', '.join(words)}"]
    for index, ((day, text, url), labels) in enumerate(results.items()):
        st.text("\n".join(labels + [text]), width="stretch")
        st.link_button(f"{entry.ticker} · Note source · {day}", url, key=f"{key}-{index}")
        if len(labels) > 1:
            st.caption("Both explanations point to the same note. Count it only once.")
    if results:
        st.caption("Which observation would distinguish these explanations? A missing word is not evidence "
                   "against a claim. Contrasting wording can refer to different segments or periods. "
                   "Check the source before recording a judgment.")
