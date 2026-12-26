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
    reported results estimate expect expected check guidance usd million billion
""".split())


def _terms(text):
    return frozenset(t for t in re.findall(r"[^\W\d_]+", text.casefold())
                     if (len(t) > 2 or t in {"ai", "ad", "ev", "fx"}) and t not in _IGNORE)


def _rank(text, notes):
    """Cosine similarity on binary word counts with inverse document frequency within this release."""
    query = _terms(text)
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
               "Ranks transcribed notes dated on or after publication by shared words, favoring rarer terms. "
               "These notes can include guidance. A match can also contradict your explanation.")
    results = {}
    for label, query in (("Original assumption", entry.reason), ("Alternative", entry.alternative)):
        ranked = _rank(query, notes)
        if not ranked:
            st.caption(f"{label} · No matching terms in the dated notes.")
            continue
        note, words = ranked[0]
        results.setdefault(note, []).append(f"{label} · Matched words · {', '.join(words)}")
    for index, ((day, text, url), labels) in enumerate(results.items()):
        st.text("\n".join(labels + [text]), width="stretch")
        st.link_button(f"{entry.ticker} · Note source · {day}", url, key=f"{key}-{index}")
        if len(labels) > 1:
            st.caption("Both explanations point to the same note. Count it only once.")
    if results:
        st.caption("What observation would distinguish these explanations? Check the cited wording "
                   "and period before recording a judgment.")
