"""Read the journal around one verified valuation save without inferring who used which note."""
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise

from src.company_research_notes import CompanyNotesScope, load_company_notes
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_sessions import close_time
from src.holdings_intelligence import _recorded
from src.research_thesis_journal import JournalEntry, THESIS_DISPOSITIONS, _parse_timestamp


@dataclass(frozen=True)
class ThesisWindow:
    thesis: JournalEntry
    before: tuple[JournalEntry, ...]
    after: tuple[JournalEntry, ...]
    replacement: JournalEntry | None


def thesis_window(entries, saved, now):
    """Bound the revision by journal order and timestamps, never by the date on the source."""
    revisions = [(i, row) for i, row in enumerate(entries) if row.entry_type == "thesis"]
    if (any(_recorded(row) == saved for _, row in revisions)
            or any(_recorded(old) >= _recorded(new) for (_, old), (_, new) in pairwise(revisions))):
        raise ValueError("Check thesis revision dates.")
    prior = [(i, row) for i, row in revisions if _recorded(row) < saved]
    if not prior:
        return None
    start, thesis = prior[-1]
    end, replacement = next(((i, r) for i, r in revisions if i > start), (len(entries), None))
    rows = []
    for row in entries[start + 1:end]:
        if row.thesis_id != thesis.thesis_id:
            continue
        when = _recorded(row)
        if when > now or when == saved:
            continue
        if when <= _recorded(thesis) or (replacement and when >= _recorded(replacement)):
            raise ValueError("Check note dates against the thesis revisions.")
        rows.append(row)
    rows.sort(key=_recorded)
    return ThesisWindow(thesis, tuple(r for r in rows if _recorded(r) < saved),
                        tuple(r for r in rows if _recorded(r) > saved),
                        replacement if replacement and _recorded(replacement) <= now else None)


def _label(row):
    if row.entry_type == "evidence" and row.evidence_direction == "conflicting":
        return "Conflicting evidence"
    if row.entry_type == "review" and row.evidence_direction in THESIS_DISPOSITIONS:
        return "My review"
    return {"assumption": "Assumption", "invalidation": "Revisit condition",
            "counter_thesis": "Counterargument"}.get(row.entry_type)


def _show_notes(st, entries, *, saved=None):
    latest = {label: row for row in entries if (label := _label(row))}
    for label, row in sorted(latest.items(), key=lambda item: _recorded(item[1])):
        title = f"{label} · {row.recorded_at}"
        if row.entry_type == "review":
            title += " · " + THESIS_DISPOSITIONS[row.evidence_direction]
        st.text(f"{title}\n{row.summary}", width="stretch")
        if row.source:
            source = f"{row.source} · {row.source_ref}"
            if row.source_published_at:
                source += f" · Published {row.source_published_at}"
            st.text(source, width="stretch")
        if saved and row.source_published_at and _parse_timestamp("source_published_at", row.source_published_at) < saved:
            st.caption("This source was published earlier but entered in the journal after the valuation.")
    return bool(latest)


def _later_filing(issuer, entries, window, record, base, end, now, saves, inventory, check, status):
    from src.holdings_explanation_search import active_condition
    from src.holdings_fundamentals import quarter_sources
    from src.holdings_post_earnings import _checked_inventory
    from src.holdings_thesis_filings import filed_test
    from src.personal_research_list import FilingFollowUps
    from src.research_thesis_journal import derive_journal_state

    condition = next((r for r in reversed(window.before) if r.entry_type == "invalidation"), None)
    if not condition or window.replacement:
        return None, ""
    journal = derive_journal_state((r for r in entries if _recorded(r) <= now), profile_key="local",
                                   ticker=issuer.ticker, as_of=now.isoformat())
    follow = FilingFollowUps(note_status="available", journal=journal)
    if journal.current_thesis != window.thesis or active_condition(issuer, follow, now) != condition:
        return None, "The revisit condition changed. Review the current test in Thesis."
    checked = _checked_inventory(issuer, inventory, check, status, now)
    latest = checked["latest"]["quarterly"] if checked else None
    if not latest:
        return None, ""
    accepted = _utc_timestamp(latest["accepted_at"])
    if (not accepted or accepted <= _utc_timestamp(record.saved_at)
            or not base["period_end"] < latest["period_end"] <= end.isoformat()):
        return None, ""
    key = record.identity
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    comparison = filed_test(issuer, follow, source, checked, now)
    return ((comparison, accepted) if comparison else None), ""


def _unreviewed_conflicts(window):
    review = next((_recorded(row) for row in reversed(window.after) if row.entry_type == "review"), None)
    return tuple((_recorded(row), "Conflicting evidence recorded") for row in window.after
                 if row.entry_type == "evidence" and row.evidence_direction == "conflicting"
                 and (not review or _recorded(row) > review))


def _challenges(window, filing):
    events = _unreviewed_conflicts(window)
    if filing and filing[0].direction == "Same direction":
        comparison, accepted = filing
        events += ((accepted, f"{comparison.subject.capitalize()} {comparison.period} matched the revisit direction"),)
    return events


def show_challenge_growth(st, challenges, close, end, original, fixed, updated):
    """Keep draft edits and notes recorded at or after the close out of this comparison."""
    from src import holdings_review as view
    from src.holdings_growth_review import price_test_cases
    from src.holdings_portfolio_valuation import _multiple
    from src.holdings_scenarios import scenario_rate

    cutoff = close_time(close)
    eligible = {label: stamp for stamp, label in challenges if stamp < cutoff}
    if any(stamp >= cutoff for stamp, _ in challenges):
        st.caption("Only evidence available strictly before the close enters the growth comparison.")
    if not eligible:
        return
    rows = [(_multiple(case[0]), scenario_rate(held, " pp"), scenario_rate(latest, " pp"), result)
            for case, (held, latest, result) in zip(original, price_test_cases(original, fixed, updated), strict=True)]
    st.markdown("**Did the valuation require faster EPS growth while a challenge was open?**")
    st.caption(f"Close on {close} · " + " · ".join(
        f"{label} · {stamp:%Y-%m-%d %H:%M} UTC" for label, stamp in eligible.items()))
    columns = ("Exit P/E", "At saved price", "At latest price", "Growth requirement higher")
    st.html(view._wrap(view._table("Thesis challenges and required growth", columns, rows)))
    st.caption(f"Each change compares annualized EPS growth through {end} with your saved requirement. "
               "Both use the latest verified annual EPS and time remaining. Only the share price differs. "
               "Draft changes are excluded. The evidence cannot explain why the price moved.")


def _journal_signature(entries):
    return sha256(repr(entries).encode()).hexdigest()


def render_valuation_memory(st, root, issuer, original, now, *, saves, inventory, check, status, selection=None):
    from src.verified_workbench_evidence import _private_evidence_available

    record = original[0]
    if record.identity != (issuer.ticker, issuer.sec_cik) or not _private_evidence_available():
        return
    receipt = sha256(repr(record).encode()).hexdigest()[:24]
    key = "hp-valuation-memory-" + receipt
    if not selection and not st.checkbox("Compare with my thesis history", key=key):
        return
    saved = _utc_timestamp(record.saved_at)
    try:
        notes = load_company_notes(CompanyNotesScope("local", *record.identity), project_root=root)
        if selection and (record != selection[0] or _journal_signature(notes.journal) != selection[1]):
            st.warning("The journal changed. Reopen the challenge from the portfolio.")
            return
        window = thesis_window(notes.journal, saved, now)
    except (ValueError, OSError, OverflowError, RecursionError):
        st.caption("Check the journal and revision dates before comparing this valuation.")
        return
    if not window:
        st.caption("No thesis was recorded before this valuation.")
        return
    if selection:
        st.session_state[key] = True
        st.checkbox("Compare with my thesis history", key=key)
    st.caption(f"Valuation saved {record.saved_at}. This timeline shows what you recorded. It cannot establish "
               "which notes informed the valuation. Only the latest note of each type on each side is shown.")
    st.markdown("**Before the valuation**")
    st.text(f"Thesis · {window.thesis.recorded_at}\n{window.thesis.summary}", width="stretch")
    _show_notes(st, window.before)
    st.markdown("**After the valuation, on the same thesis**")
    if not _show_notes(st, window.after, saved=saved):
        st.caption("No later assumption, counterargument, condition, conflict or review on this revision.")
    if window.replacement:
        row = window.replacement
        st.text(f"Next thesis revision · {row.recorded_at}\n{row.summary}", width="stretch")
        st.caption("This comparison stops at the next revision. The valuation keeps its original assumptions.")
        return
    filing, issue = _later_filing(issuer, notes.journal, window, record, original[2], original[3], now,
                                  saves, inventory, check, status)
    if issue:
        st.caption(issue)
    if filing:
        from src.holdings_thesis_filings import render_filed_test

        comparison, accepted = filing
        st.markdown("**What happened to the earlier revisit condition?**")
        st.caption(f"The SEC accepted this 10-Q on {accepted:%Y-%m-%d %H:%M} UTC, after the valuation. "
                   "The quarterly comparison leaves the annual EPS assumptions unchanged.")
        render_filed_test(st, issuer, comparison)
    return _challenges(window, filing)


def _portfolio_signals(root, issuer, change, now, saves, inventory, check, status):
    plan = change.plan
    try:
        notes = load_company_notes(CompanyNotesScope("local", *plan.identity), project_root=root)
        window = thesis_window(notes.journal, _utc_timestamp(plan.saved_at), now)
    except (ValueError, OSError, OverflowError, RecursionError):
        return "Check journal", None
    if not window:
        return "No earlier thesis", None
    if window.replacement:
        return "Thesis revised", None
    filing, issue = _later_filing(issuer, notes.journal, window, plan, change.before, change.end, now,
                                  saves, inventory, check, status)
    events = _challenges(window, filing)
    cutoff = close_time(_iso_date(change.current["price_date"]))
    eligible = {label: stamp for stamp, label in events if stamp < cutoff}
    if eligible:
        label = " · ".join(f"{label} {stamp:%Y-%m-%d %H:%M}" for label, stamp in eligible.items())
        return label, _journal_signature(notes.journal)
    if events:
        return "At or after close", None
    return ("Condition changed" if issue else "No verified challenge"), None


def render_portfolio_challenges(st, root, profile, issuers, displayed, amounts, now, history, inventories,
                                checks, coverage):
    from src import holdings_review as view
    from src.holdings_concentration import stock_exposure
    from src.holdings_growth_review import price_test
    from src.holdings_scenarios import scenario_weight
    from src.verified_workbench_evidence import _private_evidence_available

    companies = {(i.ticker, i.sec_cik): i for i in issuers}
    eligible = {k: c for k, c in displayed.items() if k == c.plan.identity and k in companies
                and c.before["price_date"] < c.current["price_date"]}
    if not eligible or not _private_evidence_available():
        return
    scope = profile.revision, tuple(c.plan for c in eligible.values())
    key = "hp-growth-challenges-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox("Compare open thesis challenges", key=key):
        return
    rows, higher, both, targets = [], [], [], []
    for k, change in eligible.items():
        label, journal = _portfolio_signals(root, companies[k], change, now, history[k], inventories[k],
                                            checks[k], coverage[k])
        latest = change.increases
        try:
            fixed = sum(held > 0 for held, _, _ in price_test(change))
        except ValueError:
            fixed = None
        if journal:
            evidence = (key, journal, change.plan, inventories[k]["packet_digest"],
                        tuple(s["snapshot_sha256"] for s in history[k]))
            targets.append((change.plan, journal, sha256(repr(evidence).encode()).hexdigest()[:24]))
        if journal and latest == 2:
            higher.append(k[0])
            if fixed == 2:
                both.append(k[0])
        rows.append((k[0], change.plan.saved_at[:10], change.current["price_date"], label,
                     f"{latest} of 2", "—" if fixed is None else f"{fixed} of 2"))
    fields = ("Holding", "Saved", "Close", "Thesis check · UTC", "Higher at latest price", "Higher at saved price")
    st.html(view._wrap(view._table("Open thesis challenges and valuation changes", fields, rows)))
    for title, names in (("Open challenge and higher growth at both exit multiples", higher),
                         ("Still higher at the saved price for both exit multiples", both)):
        if names:
            weight = f" · {scenario_weight(stock_exposure(amounts, names)[1])} of all stock value" if amounts else ""
            st.caption(f"{title} · {', '.join(names)}{weight}")
    st.caption("Each holding counts once. Only conflicts recorded after the save and last review or a matching "
               "10-Q revisit condition before the close qualify. Counts compare the two exit multiples using "
               "the same latest annual EPS and time remaining. Open a holding’s thesis history for the sources.")
    selected = None
    if targets:
        with st.container(horizontal=True):
            for plan, journal, token in targets:
                if st.button(f"Inspect {plan.ticker} challenge", key="hp-inspect-challenge-" + token):
                    st.session_state["holdings-valuation:local:company"] = plan.ticker
                    st.session_state["hp-earnings-hurdle"] = True
                    selected = plan, journal
    return selected
