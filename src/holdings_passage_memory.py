"""Use earlier owner wording to recover release passages missed by the current explanation search."""
from src.holdings_business_history import _scope
from src.holdings_explanation_search import _contrast, _rank, _terms


def _queries(entry, lesson, extra):
    if lesson:
        prior, review, _ = lesson
        yield "Earlier assumption", prior.entry.reason
        yield "Earlier alternative", prior.entry.alternative
        yield "What I learned", review.learning
        yield "What I changed at lock", entry.lesson_change
    if extra:
        yield "Other wording", extra


def recover(entry, choices, lesson, extra=""):
    """Search only with genuinely new words. A passage can be retrieved for more than one reason."""
    from src.holdings_passage_review import _instructions, _outlook_only

    current = _terms(entry.reason) | _terms(entry.alternative)
    eligible = {note: code for code, note in choices.items()
                if not _instructions(note[1]) and not _outlook_only(note[1])}
    leads = {}
    for label, text in _queries(entry, lesson, extra):
        if not text or _instructions(text):
            continue
        for note, words in _rank(text, eligible, exclude=current):
            leads.setdefault(eligible[note], []).append((label, tuple(words)))
    return leads


def _opposites(choices, leads):
    grouped = {}
    for code, reasons in leads.items():
        for label, words in reasons:
            grouped.setdefault(label, []).append((code, (choices[code], words)))
    seen = set()
    for group in grouped.values():
        for i, (code, item) in enumerate(group):
            for other, peer in group[i+1:]:
                opposite = _contrast([item, peer])
                if opposite:
                    seen.add((code, other, tuple(opposite[1])))
    return sorted(seen)


def render(st, entry, choices, key, lesson_source):
    """The parent supplies a verified current release. Re-resolve the specific lesson on every open view."""
    if not st.checkbox("Find passages using earlier or different wording", key=key+"-recall"):
        return
    st.caption("Search these dated passages with words outside both locked explanations. Matches are leads. "
               "Check meaning, period and business scope in the source. No search text or lesson goes to the model.")
    lesson = None
    if entry.lesson_ref and lesson_source:
        lesson = lesson_source(entry)
        if lesson:
            prior, review, source = lesson
            st.text(f"Earlier quarter · {prior.entry.end} · Reviewed {review.reviewed_at}", width="stretch")
            st.link_button("Check the earlier 10-Q behind this lesson", source, key=key+"-recall-source")
            for label, text in _queries(entry, lesson, ""):
                if text:
                    st.text(f"{label} · {text}", width="stretch")
        else:
            st.caption("The linked lesson cannot be verified. Its wording is excluded.")
    extra = st.text_input("Other wording to look for in this release", max_chars=200, key=key+"-recall-text",
                          help="Optional. Try words management might use instead of yours. This search stays local.")
    hits = recover(entry, choices, lesson, extra)
    if not hits:
        if lesson or extra:
            st.caption("No additional wording found in eligible observations. The explanation remains open.")
        return _scope(lesson, extra)
    issued = _scope(key, lesson, extra, hits)
    picked = st.session_state.get(key+"-passages", [])
    for code, reasons in hits.items():
        day, text, url = choices[code]
        why = " · ".join(f"{label} ({', '.join(terms)})" for label, terms in reasons)
        st.text(f"{code} · {day} · {why}\n{text}", width="stretch")
        st.link_button(f"Read recovered passage {code}", url, key=issued+"-source-"+code)
        if code in picked:
            st.caption(f"{code} is already selected.")
        elif len(picked) < 4:
            st.button(f"Add {code} to my review", key=issued+"-add-"+code,
                      on_click=st.session_state.__setitem__, args=(key+"-passages", [*picked, code]))
    if len(picked) >= 4 and set(hits).difference(picked):
        st.caption("Remove a passage from your selection to make space.")
    for first, second, terms in _opposites(choices, hits):
        st.text(f"Check opposite wording in {first} and {second} · {', '.join(terms)}. "
                "Do these passages describe the same business and period?", width="stretch")
    return issued
