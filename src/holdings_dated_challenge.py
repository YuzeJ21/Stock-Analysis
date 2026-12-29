"""Review an earlier owner belief without assigning later notes to the wrong thesis."""
from zoneinfo import ZoneInfo

from src import holdings_passage_review as local
from src.holdings_business_history import _scope
from src.holdings_explanation_search import _rank
from src.holdings_fundamentals import quarter_sources
from src.holdings_intelligence import _recorded
from src.holdings_thesis_filings import _dated_test, filing_prediction
from src.research_thesis_journal import _parse_timestamp

_ET = ZoneInfo("America/New_York")


def _published(entry):
    return _parse_timestamp("source_published_at", entry.source_published_at)


def _window(before, after, notes):
    original = before.notes[0]
    rows = sorted((r for r in notes if r.profile_key == "local" and r.ticker == before.key[0]
                   and r.thesis_id == original.thesis_id and _recorded(original) < _recorded(r) <= after.at),
                  key=_recorded)
    revision = next((r for r in rows if r.entry_type == "thesis"), None)
    # No attribution at an ambiguous revision timestamp.
    return tuple(r for r in rows if r.entry_type == "evidence" and r.source and r.source_ref
                 and r.source_published_at and _published(r) <= _recorded(r)
                 and (not revision or _recorded(r) < _recorded(revision))), revision


def _matches(belief, rows, side):
    eligible = {r.entry_id: r for r in rows if r.evidence_direction == side}
    ranked = _rank(belief.summary, [(_published(r).date(), r.summary, r.entry_id) for r in eligible.values()])
    matches = [(eligible.pop(note[2]), words) for note, words in ranked]
    return matches + [(r, []) for r in reversed(eligible.values())]


def _source(st, row, earlier):
    status = ("Already saved" if _recorded(row) <= earlier else
              "Older source saved later" if _published(row) <= earlier else "Newly published")
    st.text(row.summary, width="stretch")
    st.text(f"{status} · {row.source} · {row.source_ref}\nPublished {row.source_published_at}"
            f" · Recorded {row.recorded_at}", width="stretch")


def _side(st, title, matches, earlier):
    st.markdown(f"**{title}**")
    if not matches:
        st.caption("Unknown. No dated note on this side of that thesis.")
        return
    if matches[0][1]:
        row, words = matches[0]
        st.text("Closest wording · " + ", ".join(words), width="stretch")
        _source(st, row, earlier)
        matches = matches[1:]
    else:
        st.caption("No wording match. Check for a paraphrase before drawing a conclusion.")
    if matches:
        with st.expander(f"Inspect {len(matches)} more · {title}"):
            for row, words in matches:
                st.text(", ".join(words) if words else "No wording match")
                _source(st, row, earlier)


def _filing(st, issuer, before, after, test, scope):
    if not filing_prediction(test.summary):
        st.caption("This wording needs your judgment. No automatic filing comparison.")
        return
    comparison = None
    if (after.quarter and after.inventory and after.snapshots and after.quarter.accepted_at > before.at
            and after.quarter.period.end > before.at.astimezone(_ET).date().isoformat()):
        source = quarter_sources({after.key: after.snapshots[0]}, {after.key: after.snapshots})[after.key]
        comparison = _dated_test(issuer, test.summary, _recorded(test), source, after.inventory,
                                 after.at, (test.entry_id, scope))
    if not comparison:
        st.caption("Unknown. No comparable original 10-Q pair with a new quarter ending after the earlier review.")
        return
    st.markdown("**Filed observation against the earlier wording**")
    st.text(f"Tested wording · {test.summary}\n{comparison.intervals}\n{comparison.result}", width="stretch")
    st.caption("Latest comparable quarter in the later review. Direction alone cannot establish the cause "
               "or settle the thesis. The baseline comes from the later archive.")
    for (end, url), accepted in zip(comparison.sources, (comparison.prior_accepted_at,
                                                        after.quarter.accepted_at.isoformat()), strict=True):
        st.link_button(f"10-Q · {end} · Accepted {accepted}", url, key=_scope(scope, end))


def _ask(st, belief, alternative, conflicts, scope):
    choices = [row for row, _ in conflicts if _published(row) > _recorded(belief)]
    if not alternative or not choices:
        st.caption("On-device review needs an earlier counterargument and at least one opposing note "
                   "from a source published after the belief.")
        return
    with st.expander("Ask this Mac to pick a challenge"):
        st.caption("Only the belief, counterargument and up to four selected opposing summaries with publication "
                   "dates go to Apple’s on-device model when requested. These are your notes. The model can "
                   "select a note and a question or abstain. No cloud fallback or automatic save.")
        picked = st.multiselect("Opposing notes to consider", list(range(len(choices))),
                                format_func=lambda i: f"{i+1} · {_published(choices[i]).date()} · {choices[i].summary}",
                                max_selections=4, key=scope+"-picks")
        if not picked or any(i not in range(len(choices)) for i in picked):
            return
        selected = dict(zip("ABCD", [choices[i] for i in picked]))
        ticket = _scope(scope, picked)
        state = "hp-dated-challenge-choice"
        if st.button("Choose a note on this Mac", key=ticket+"-ask"):
            excerpts = {k: (_published(row).date(), row.summary, "") for k, row in selected.items()}
            result = local.select_passage(belief.summary, alternative.summary, excerpts)
            st.session_state[state] = (ticket, result)
            # Rebuild the two dated views and bind the choice to their exact journal rows.
            st.rerun()
        last, result = st.session_state.get(state, (None, None))
        if last != ticket:
            return
        if not isinstance(result, tuple):
            st.caption(local._HOLDS.get(result, local._HOLDS["unavailable"]))
            return
        code, question = result
        if code in selected and question in local._TESTS:
            row = selected[code]
            st.text(f"Suggested note to inspect · {row.source} · {row.source_ref} · {row.source_published_at}"
                    f"\n{row.summary}", width="stretch")
            st.text("\n".join(local._TESTS[question]), width="stretch")


def render_challenge(st, issuer, archive, before, after, scope):
    if not before.notes or not after.notes or before.key != after.key:
        return
    if not st.checkbox("Challenge an earlier belief", key=scope+"-challenge"):
        return
    thesis = before.notes[0]
    earlier = [r for r in before.notes[1:] if _recorded(r) > _recorded(thesis)]
    beliefs = [thesis] + [r for r in earlier if r.entry_type == "assumption"]
    alternative = next((r for r in reversed(earlier) if r.entry_type == "counter_thesis"), None)
    condition = next((r for r in reversed(earlier) if r.entry_type == "invalidation"), None)
    rows, revision = _window(before, after, archive.notes)
    key = _scope(scope, before.at, after.at.astimezone(_ET).date(), before.notes, rows, revision)
    index = st.selectbox("Which prior belief?", list(range(len(beliefs))),
                         format_func=lambda i: f"{i+1} · {beliefs[i].entry_type.title()} · {beliefs[i].recorded_at}",
                         key=key+"-belief")
    belief = beliefs[index]
    st.text(f"My original belief · {belief.recorded_at}\n{belief.summary}", width="stretch")
    if alternative:
        st.text(f"My counterargument · {alternative.recorded_at}\n{alternative.summary}", width="stretch")
    if revision:
        st.text(f"Thesis revised {revision.recorded_at}. Notes at or after that revision are excluded.")
    st.caption("Your labels apply to the original thesis. Overlapping words rank notes for inspection. "
               "They cannot verify a source or establish that it supports this specific belief.")
    conflicts = _matches(belief, rows, "conflicting")
    left, right = st.columns(2)
    _side(left, "Evidence I marked supporting", _matches(belief, rows, "supporting"), before.at)
    _side(right, "Evidence I marked conflicting", conflicts, before.at)
    st.markdown("**What would change my mind?**")
    if condition:
        st.caption("Last revisit condition saved for this thesis by the earlier date")
        _source(st, condition, before.at)
    else:
        st.caption("No earlier revisit condition. Identify an observable result that would change your view.")
    test = belief if filing_prediction(belief.summary) else (condition or belief)
    _filing(st, issuer, before, after, test, _scope(key, index))
    angle = st.selectbox("Choose a question to investigate", list(local._TESTS),
                         format_func=lambda k: local._TESTS[k][0], key=key+"-angle")
    st.text(local._TESTS[angle][1], width="stretch")
    _ask(st, belief, alternative, conflicts, _scope(key, index))
