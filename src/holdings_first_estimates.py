"""Separate, prospective first estimates. Never infer a first pass from a later recollection."""
from dataclasses import dataclass
from decimal import Decimal
import fcntl

from src import holdings_expectations as final, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.personal_research_list import _list_directory, _read_list

_FILE = "local.first-estimates.json"
_SCHEMA = "first-estimates-v1"
_BAD = "First estimates could not be verified"
_ERRORS = (ValueError, OSError, RecursionError)


@dataclass(frozen=True)
class FirstEstimate:
    ticker: str
    sec_cik: str
    start: str
    end: str
    basis: str
    usd: str
    saved_at: str
    reason: str

    def __post_init__(self):
        self.as_forecast()

    def as_forecast(self):
        return final.Expectation(self.ticker, self.sec_cik, self.start, self.end, self.basis, self.usd,
                                 self.saved_at, self.reason)


def _family(row):
    return row.sec_cik, row.end, row.basis in final._INCOME


def _same(left, right):
    return (left.ticker, left.sec_cik, left.start, left.end, left.basis) == (
        right.ticker, right.sec_cik, right.start, right.end, right.basis)


def _read(fd, now):
    rows, version = read_history(fd, _FILE, _SCHEMA, FirstEstimate, now)
    final._validate(rows, now)
    dates = {}
    for row in rows:
        if dates.setdefault((row.sec_cik, row.end), row.start) != row.start:
            raise ValueError(_BAD)
    return rows, version


def first_estimates(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, final._now())


def _save(root, sheet, version, locks_version, key, start, end, basis, amount, reason):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        locks, actual = final._read(fd)
        now = final._now()
        history, prior = _read(fd, now)
        if (not profile.confirmed or profile.unmatched or sheet != profile.revision
                or key not in {p.identity for p in profile.positions}
                or actual != locks_version or version != prior
                or history and _utc_timestamp(history[-1].saved_at) >= now):
            raise ValueError(_BAD)
        row = FirstEstimate(*key, start, end, basis, amount, now.isoformat(), reason)
        if any(_family(r) == _family(row) or (r.sec_cik == row.sec_cik and r.end == end and r.start != start)
               for r in (*locks, *history)):
            raise ValueError(_BAD)
        updated = (*history, row)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd, now)[0] != updated:
            raise ValueError(_BAD)
        return row


def _capture(st, root, profile, ids, first_day, locks, version):
    scope = _scope("first", profile.revision, locks, version)
    st.caption("Feedback and saved amounts are hidden in this panel. Check fiscal dates and the US GAAP "
               "definition first. One first estimate per revenue or income figure family and quarter. "
               "Saving is permanent. You can lock a final forecast separately before the last day in UTC.")
    key = st.selectbox("First estimate for", ids, format_func=lambda k: k[0], key=scope+"-issuer")
    basis = st.selectbox("First estimate figure", list(final._BASES), format_func=final._BASES.get,
                         key=_scope(scope, key))
    left, right = st.columns(2)
    start = left.date_input("First estimate starts", value=None, key=_scope(scope, key, "start"))
    end = right.date_input("First estimate ends", value=None, min_value=first_day, key=_scope(scope, key, "end"))
    if not start or not end:
        return
    if not 70 <= (end-start).days <= 105:
        st.warning("Choose the start and end of one fiscal quarter.")
        return
    form = _scope(scope, key, basis, start, end)
    with st.form(form, enter_to_submit=False):
        amount = st.text_input("My first estimate in full USD", max_chars=20, key=form+"-usd").strip()
        reason = st.text_input("What drives my first estimate? (optional)", max_chars=320, key=form+"-why").strip()
        if not st.form_submit_button("Save first estimate privately"):
            return
        if not final._USD.fullmatch(amount):
            st.warning("Enter full USD without symbols or commas, with up to two decimal places.")
            return
        try:
            row = _save(root, profile.revision, version, locks, key, start.isoformat(), end.isoformat(),
                        basis, amount, reason)
        except _ERRORS:
            st.warning("Cannot confirm a new first estimate. Check the holding, dates and existing first or final "
                       "estimates. Reopen this panel if the records changed.")
            return
        st.session_state["hp-first-saved"] = _scope(row)
        st.rerun()


def prepare(st, root, ids, profile, locks, revision, first_day, cutoff):
    try:
        history, version = first_estimates(root)
    except _ERRORS:
        st.warning("First estimates unavailable. Final forecasts remain independent.")
        return False, (), None
    rows = tuple(r for r in history if (r.ticker, r.sec_cik) in ids and _utc_timestamp(r.saved_at) <= cutoff)
    if st.checkbox("Record a first estimate before reviewing feedback",
                   key=_scope("first-mode", profile.revision, version, revision)):
        _capture(st, root, profile, ids, first_day, revision, version)
        return True, (), None
    taken = {_family(r) for r in locks}
    open_rows = {_scope(r): r for r in reversed(rows) if _iso_date(r.end) >= first_day and _family(r) not in taken}
    chosen = None
    saved = st.session_state.pop("hp-first-saved", None)
    if open_rows:
        label = _scope("resume-first", profile.revision, tuple(open_rows), revision)
        if saved in open_rows:
            st.success("First estimate saved privately. Review feedback and enter your final amount separately.")
            st.session_state[label] = saved

        def describe(code):
            if not code:
                return "Choose a holding and period below"
            row = open_rows[code]
            return f"{row.ticker} · {final._BASES[row.basis]} · {row.start} to {row.end}"

        code = st.selectbox("Prepare a final forecast", ["", *open_rows], key=label, format_func=describe)
        chosen = open_rows.get(code)
        if chosen:
            st.text(f"First estimate · {chosen.saved_at} · USD {Decimal(chosen.usd):,f}"
                    + (f"\n{chosen.reason}" if chosen.reason else ""), width="stretch")
            st.caption("Only the company, dates and figure carry over. The final forecast is yours to enter.")
    return False, rows, chosen


def _comparison(first, lock, report, issuer, snapshot, inventory, cutoff):
    if lock is None:
        return ("First only" if _iso_date(first.end) > cutoff.date() else "No final before close"), None, None
    if not _same(first, lock):
        return "Different dates or definition", None, None
    if not _utc_timestamp(first.saved_at) < _utc_timestamp(lock.saved_at) <= cutoff:
        return "No earlier timestamp", None, None
    if _iso_date(lock.end) >= cutoff.date():
        return "Awaiting close", None, None
    if (not report or not inventory or report.conflict_message([lock]) or not report.matches(lock)
            or not _utc_timestamp(lock.saved_at) < report.accepted_at <= cutoff):
        return "Needs a current matching 10-Q", None, None
    match = final.MatchedEstimate(lock, report.figures[lock.basis])
    delta = match.error_saved(Decimal(first.usd))
    outcome = ("Closer" if delta > 0 else "Farther" if delta < 0 else "Same error")
    prior = final.prior_year_estimate_basis(issuer, [first.as_forecast()], snapshot, inventory, cutoff)
    if prior and (prior.conflict_message([lock]) or lock.basis not in prior.figures):
        prior = None
    return outcome, match, prior


@dataclass(frozen=True)
class LessonUse:
    first: FirstEstimate
    match: final.MatchedEstimate
    lesson_end: str
    reviewed: str
    learning: str
    source: str
    result_source: str

    @property
    def timing(self):
        return "Between saves" if _utc_timestamp(self.first.saved_at) < _utc_timestamp(self.reviewed) else "By first save"

    @property
    def from_first(self):
        return self.match.error_saved(Decimal(self.first.usd))

    @property
    def from_memory(self):
        earlier = self.match.entry.before_lesson_usd
        return self.match.error_saved(Decimal(earlier)) if earlier else None

    @property
    def finding(self):
        if self.from_memory is None:
            return "No recalled amount"
        if self.from_first < 0 < self.from_memory:
            return "Closer only vs recall"
        if self.from_memory < 0 < self.from_first:
            return "Closer only vs first"
        if not self.from_first or not self.from_memory:
            return "At least one tie"
        return "Closer vs both" if self.from_first > 0 else "Farther vs both"


def _use(first, match, report, prior):
    if not prior or not match or not _same(first, match.entry):
        return
    previous, lesson, source = prior
    entry, original = match.entry, previous.entry
    review = _utc_timestamp(lesson.reviewed_at)
    if (not review or review >= _utc_timestamp(entry.saved_at)
            or (original.ticker, original.sec_cik, original.basis) != (first.ticker, first.sec_cik, first.basis)
            or original.end >= first.start
            or not final.similar_quarter_length(original, _iso_date(first.start), _iso_date(first.end))):
        return
    return LessonUse(first, match, original.end, lesson.reviewed_at, lesson.learning, source, report.period.source_url)


@dataclass(frozen=True)
class RevisionReplay:
    """Replay a fixed fraction of a separately recorded change against one filing."""
    first: Decimal
    final: Decimal
    reported: Decimal

    @property
    def half(self):
        return (self.first + self.final) / 2

    @property
    def errors(self):
        return tuple(abs(self.reported - amount) for amount in (self.first, self.half, self.final))

    @property
    def closest(self):
        errors = self.errors
        best = min(errors)
        return "Tie" if errors.count(best) > 1 else ("First", "Half", "Final")[errors.index(best)]

    @property
    def direction(self):
        if self.first == self.final:
            return "Unchanged"
        if self.first == self.reported:
            return "First exact"
        if self.final == self.reported:
            return "Final exact"
        if (self.final > self.first) != (self.reported > self.first):
            return "Moved away"
        return "Overshot" if (self.final > self.reported) == (self.final > self.first) else "Stopped short"


def _replay(st, uses, *, drafting):
    cases = [(use, RevisionReplay(Decimal(use.first.usd), use.match.target, use.match.reported))
             for use in uses if Decimal(use.first.usd) != use.match.target]
    st.caption(f"{len(cases)} changed amounts · {len(uses) - len(cases)} unchanged. Replay half of each change "
               "from the separately saved first estimate to the final lock. The recalled amount is excluded.")
    if not cases:
        return
    for timing in ("By first save", "Between saves"):
        group = [case for use, case in cases if use.timing == timing]
        if group:
            st.caption(f"{timing} · {len(group)} changed · {sum(c.direction == 'Overshot' for c in group)} overshot · "
                       f"{sum(c.closest == 'Half' for c in group)} closer at half than either saved amount.")
    rows = [(use.first.ticker, use.match.label, use.first.end, use.timing, case.direction,
             view.exact_usd(case.half), *(view.exact_usd(v) for v in case.errors), case.closest)
            for use, case in cases]
    fields = ("Holding", "Figure", "End", "Lesson recorded", "Revision", "Halfway estimate",
              "First error", "Half error", "Final error", "Closest")
    name = "Half revisions using this lesson" if drafting else "Half revisions across holdings"
    st.html(view._wrap(view._table(name, fields, rows)))
    st.caption("Overshot means the revision crossed the filed amount. Errors are absolute USD for that figure. "
               "The halfway estimate is hypothetical. Ties receive no credit.")
    if drafting:
        if any(c.direction in ("Moved away", "First exact") for _, c in cases):
            st.text("An earlier change left the first estimate closest. What supports the direction of this revision "
                    "before you decide how far to move?")
        if any(c.closest == "Half" for _, c in cases):
            st.text("A halfway change was closer on a previous use. What supports the full size of this revision "
                    "and what evidence would support a smaller one?")
        elif any(c.direction == "Overshot" for _, c in cases):
            st.text("An earlier revision crossed the filed result. Which assumption puts a limit on the size "
                    "of the change this time?")
        if any(c.direction == "Stopped short" for _, c in cases):
            st.text("An earlier change stopped short. Which operating measure could reveal a larger shift this time?")
        if all(c.direction == "Final exact" for _, c in cases):
            st.text("Earlier revisions reached the filed amount. Which supporting evidence still holds this time?")


def _show_uses(st, uses, total, *, drafting):
    if not total:
        return

    def change(delta):
        return "—" if delta is None else f"{delta:+,f}"

    title = "Before using this lesson again" if drafting else "Did the lesson look different against my saved first estimate?"
    with st.expander(title):
        st.caption(f"{len(uses)} of {total} lesson-linked first estimates verified. Compare the final forecast "
                   "with the separately saved first estimate and the amount recalled at lock. They may refer "
                   "to different stages of your research. Neither comparison establishes cause.")
        if not uses:
            return
        rows = []
        for use in uses:
            item = use.match.entry
            rows.append((item.ticker, use.match.label, item.end, use.lesson_end, use.timing,
                         change(use.from_first), change(use.from_memory), use.finding))
        fields = ("Holding", "Figure", "End", "Lesson quarter", "Lesson recorded",
                  "vs first", "vs recall", "Comparison")
        name = "Earlier forecasts using this lesson" if drafting else "Forecast changes by lesson and starting point"
        st.html(view._wrap(view._table(name, fields, rows)))
        st.caption("Absolute error reduction in USD. Positive means closer. A dash leaves that comparison open.")
        if any(u.from_first < 0 and u.from_memory is not None and u.from_memory > 0 for u in uses):
            st.text("A revision looked helpful against the recalled amount but moved farther from the filing "
                    "than the first estimate. What new evidence would justify a similar change?")
        _replay(st, uses, drafting=drafting)
        token = _scope("lesson-start", name, uses)
        if len(uses) > 1:
            index = st.selectbox("Inspect a previous use" if drafting else "Inspect one lesson and forecast",
                                 range(len(uses)), key=token, format_func=lambda n: " · ".join(rows[n][:3]))
        else:
            index = 0
        use = uses[index]
        lock = use.match.entry
        recalled = f"USD {Decimal(lock.before_lesson_usd):,f}" if lock.before_lesson_usd else "Unknown"
        st.text(f"Lesson · {use.reviewed} · {use.learning}\n"
                f"First · {use.first.saved_at} · USD {Decimal(use.first.usd):,f} · {use.first.reason}\n"
                f"Recalled at lock · {recalled}\nFinal · {lock.saved_at} · USD {Decimal(lock.usd):,f}\n"
                f"What I changed · {lock.lesson_change}\nFiled · USD {use.match.reported:,f}", width="stretch")
        st.link_button(f"Lesson filing · {use.lesson_end}", use.source, key=token+"-source")
        st.link_button(f"Outcome filing · {lock.end}", use.result_source, key=token+"-outcome")


def draft_lessons(st, firsts, recent, lesson, reported, quarters, resolve):
    by_entry = {_family(row): row for row in firsts}
    linked = [e for e in recent if e.lesson_ref == lesson and _family(e) in by_entry]
    seen = []
    for entry in linked:
        first = by_entry[_family(entry)]
        if (entry.end not in reported or not _same(first, entry)
                or _utc_timestamp(first.saved_at) >= _utc_timestamp(entry.saved_at)):
            continue
        report = quarters[entry.ticker, entry.sec_cik, entry.end][0]
        if not report or not report.matches(entry) or _utc_timestamp(entry.saved_at) >= report.accepted_at:
            continue
        match = final.MatchedEstimate(entry, reported[entry.end])
        if use := _use(first, match, report, resolve(entry)):
            seen.append(use)
    _show_uses(st, seen, len(linked), drafting=True)
    return tuple(seen)


def feedback(st, firsts, details, holdings, snapshots, inventories, cutoff, current, *, all_periods, resolve=None,
             project_root=None):
    by_family = {_family(row): (row, report) for row, _, _, report in details}
    cases = []
    for first in reversed(firsts):
        if not all_periods and _family(first) not in by_family:
            continue
        key = first.ticker, first.sec_cik
        lock, report = by_family.get(_family(first), (None, None))
        inventory = inventories.get(key) if report and current(key) else None
        status, match, prior = _comparison(first, lock, report, holdings[key], snapshots.get(key), inventory, cutoff)
        cases.append((first, lock, report, status, match, prior))
    if not cases:
        return
    if project_root is not None:
        from src.holdings_guidance_offsets import render_history
        render_history(st, project_root, cases)
    if all_periods and current and details:
        from src.holdings_revision_bands import history as check_ranges
        from src.holdings_revision_timing import render as timing_history
        from src.holdings_revision_trial import render as revision_trial
        timing_history(st, cases, details, current, cutoff, final._BASES)
        check_ranges(st, cases, final._BASES)
        revision_trial(st, cases, inventories, final._BASES)
    linked = [case for case in cases if case[1] and case[1].lesson_ref]
    if resolve and linked:
        uses = [use for first, lock, report, _, match, _ in linked
                if match and (use := _use(first, match, report, resolve(lock)))]
        _show_uses(st, uses, len(linked), drafting=False)
    scores = [case[3] for case in cases if case[4]]
    with st.expander("Did my revisions improve my estimates?"):
        st.caption(f"{len(scores)} of {len(cases)} first estimates scored · {scores.count('Closer')} closer · "
                   f"{scores.count('Farther')} farther · {scores.count('Same error')} tied. "
                   "Each pair uses one filed result. Separate saves do not show which information you saw "
                   "or what caused a change. Amounts recalled at final lock are excluded.")
        for first, lock, report, status, match, prior in cases:
            st.markdown(f"**{first.ticker} · {final._BASES[first.basis]} · {first.start} to {first.end} · {status}**")
            lines = [f"First · USD {Decimal(first.usd):,f} · {first.saved_at}", first.reason]
            if lock and _same(first, lock):
                lines += [f"Final · USD {Decimal(lock.usd):,f} · {lock.saved_at}", lock.reason,
                          lock.lesson_change, lock.filing_change]
            st.text("\n".join(filter(None, lines)), width="stretch")
            if not match:
                continue
            actual = match.reported
            change = match.error_saved(Decimal(first.usd))
            st.text(f"Filed USD {actual:,f} · Absolute error USD {abs(actual-Decimal(first.usd)):,f} → "
                    f"{abs(match.difference):,f} · Error reduction USD {change:+,f}", width="stretch")
            st.link_button(f"Result · {lock.end}", report.period.source_url, key=_scope(first, "result"))
            if prior:
                value = prior.figures[first.basis]
                st.text(f"Prior-year amount public before the first estimate · USD {value:,f} · "
                        f"Absolute error USD {abs(actual-value):,f} · Final error reduction vs prior year "
                        f"USD {match.error_saved(value):+,f}", width="stretch")
                st.link_button(f"Prior year · {prior.period.end}", prior.period.source_url, key=_scope(first, "prior"))
            else:
                st.caption("Prior-year comparison unavailable on this basis before the first save.")
