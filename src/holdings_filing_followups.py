"""Resurface the owner's original question without depending on a fresh price or filing check."""
from dataclasses import dataclass
from datetime import timedelta
import fcntl
from hashlib import sha256

from src import holdings_test_review_store as memory
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_events import _market_day
from src.holdings_hypothesis_store import Hypothesis, _text
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.personal_research_list import _list_directory, _read_list


_FILE = "local.business-filing-followups.json"
_SCHEMA = "business-filing-followups-v1"
_BAD = "Cannot verify private filing follow-ups"


@dataclass(frozen=True)
class FollowUp:
    reference: str
    saved_at: str
    note: str
    review_by: str

    def __post_init__(self):
        saved = _utc_timestamp(self.saved_at)
        if (not saved or not isinstance(self.reference, str) or not _text(self.note)
                or (self.review_by != "" and (not _iso_date(self.review_by)
                                              or _iso_date(self.review_by) <= _market_day(saved)))):
            raise ValueError(_BAD)


@dataclass(frozen=True)
class FilingTask:
    reference: str
    review: memory.ScheduledFilingReview
    hypothesis: Hypothesis
    history: tuple[FollowUp, ...]
    revision: tuple | None

    @property
    def due(self):
        return self.history[-1].review_by if self.history else self.review.review_by

    def ready(self, today):
        return bool(self.due and self.due <= today.isoformat())


def _read(fd):
    index = memory._filing_index(fd)
    rows, revision = read_history(fd, _FILE, _SCHEMA, FollowUp, memory._now())
    by_parent = {}
    for row in rows:
        parent = index.get(row.reference)
        if not parent or not isinstance(parent[0], memory.ScheduledFilingReview):
            raise ValueError(_BAD)
        history = by_parent.setdefault(row.reference, [])
        previous = history[-1] if history else parent[0]
        saved = _utc_timestamp(row.saved_at)
        if (not previous.review_by or _market_day(saved).isoformat() < previous.review_by
                or saved <= _utc_timestamp(previous.saved_at)):
            raise ValueError(_BAD)
        history.append(row)
    return index, rows, by_parent, revision


def load_follow_ups(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return {}, (), {}, None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def filing_tasks(root, profile, now):
    if not profile.confirmed or profile.unmatched:
        return ()
    held = {p.identity for p in profile.positions}
    index, _, by_parent, revision = load_follow_ups(root)
    tasks = [FilingTask(ref, review, hypothesis,
                        tuple(r for r in by_parent.get(ref, ()) if _utc_timestamp(r.saved_at) <= now), revision)
             for ref, (review, hypothesis) in index.items()
             if isinstance(review, memory.ScheduledFilingReview)
             and _utc_timestamp(review.saved_at) <= now and held.issuperset(hypothesis.group[2])]
    return tuple(sorted(tasks, key=lambda item: (item.due, item.review.saved_at)))


def _last_judgment(data, profile, key, cutoff):
    """A private recollection can outlive the evidence. It never supplies a verified filing reference."""
    index, rows, _, _ = data
    if not profile.confirmed or profile.unmatched:
        return None
    held = {p.identity for p in profile.positions}
    for answer in reversed(rows):
        review, hypothesis = index[answer.reference]
        if (review.identity == key and _utc_timestamp(answer.saved_at) <= cutoff
                and held.issuperset(hypothesis.group[2])):
            receipt = sha256(repr((profile.revision, key, answer)).encode()).hexdigest()
            return receipt, review, answer
    return None


def verify_draft_judgment(fd, profile, key, now, receipt):
    """Called with the private history locked by the forecast writer."""
    latest = _last_judgment(_read(fd), profile, key, now)
    if not latest or latest[0] != receipt:
        raise ValueError(_BAD)


def render_draft_judgment(st, root, profile, key, cutoff, start, end, basis):
    if not profile.confirmed or profile.unmatched:
        return None
    try:
        latest = _last_judgment(load_follow_ups(root), profile, key, cutoff)
    except (OSError, ValueError, RecursionError):
        st.caption("Private follow-ups could not be verified. You can still draft an independent estimate.")
        return None
    if not latest:
        return None
    receipt, review, answer = latest
    token = f"hp-draft-answer-{receipt}-{start}-{end}-{basis}"
    if not st.checkbox(f"Recall my last {key[0]} filing follow-up", key=token):
        return None
    state = f"Revisit on {answer.review_by} ET" if answer.review_by else "Finished"
    st.text(f"Earlier question · {review.next_test}\nMy note · {answer.saved_at[:10]} UTC · {state}\n{answer.note}",
            width="stretch")
    st.caption("This is your historical judgment. Check the current evidence before applying it to this quarter. "
               "The note stays separate from your forecast.")
    return receipt


def save_follow_up(root, item, profile_revision, note, review_by, *, operating=None):
    """Resolve only this dated question. A correction to another filing keeps its own review."""
    if type(item) is not FilingTask or not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        index, rows, history, revision = _read(fd)
        now = memory._now()
        if (not profile.confirmed or profile.unmatched or profile.revision != profile_revision
                or index.get(item.reference) != (item.review, item.hypothesis) or revision != item.revision
                or not isinstance(item.review, memory.ScheduledFilingReview)
                or not {p.identity for p in profile.positions}.issuperset(item.hypothesis.group[2])
                or tuple(history.get(item.reference, ())) != item.history or not item.ready(_market_day(now))
                or _utc_timestamp(item.review.saved_at) >= now or (rows and _utc_timestamp(rows[-1].saved_at) >= now)):
            raise ValueError(_BAD)
        if operating:
            from src.holdings_operating_test import operating_tests

            current = operating_tests(operating, root, now=now, directory=fd)
            if any(current.get(entry) != value for entry, value in operating.items()):
                raise ValueError(_BAD)
        updated = (*rows, FollowUp(item.reference, now.isoformat(), note, review_by))
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[1] != updated:
            raise ValueError(_BAD)


def _detail(st, item):
    review, row = item.review, item.hypothesis
    link = next(link for link in row.links if link.identity == review.identity)
    st.text(f"{row.question} · {row.event}\n{link.ticker} · {link.role}\nWhat would disprove it · {link.test}\n"
            f"{review.reading}\nMy interpretation · {review.saved_at[:10]} UTC · {review.interpretation}"
            f"{review.follow_up}", width="stretch")
    st.caption("This is the original review. A later filing or a correction may change the evidence. "
               "The date alone cannot answer your question.")
    for record in item.history:
        state = f"Revisit {record.review_by} ET" if record.review_by else "Finished"
        st.text(f"{record.saved_at[:10]} UTC · {state}\n{record.note}", width="stretch")


def _decision(st, item, profile, root, today, token, evidence):
    ticker = item.review.ticker
    note = st.text_input(f"What did you learn about {ticker}?", max_chars=240, key="hp-follow-note-" + token).strip()
    step = st.selectbox(f"Next step for {ticker}", ("Revisit later", "Finish follow-up"), index=None,
                        key="hp-follow-step-" + token)
    date = None
    if step == "Revisit later":
        date = st.date_input(f"Revisit {ticker} again on (ET)", value=None, min_value=today + timedelta(days=1),
                             key="hp-follow-date-" + token)
    ready = bool(note and (date or step == "Finish follow-up"))
    scope = token, item.revision, today, step, date, note, evidence
    receipt = sha256(repr(scope).encode()).hexdigest()[:24]
    confirmed = st.checkbox(f"I reviewed this {ticker} follow-up", disabled=not ready, key="hp-follow-ok-" + receipt)
    save = st.button(f"Save {ticker} follow-up", disabled=not (ready and confirmed), key="hp-follow-save-" + receipt)
    if save and ready and confirmed:
        try:
            save_follow_up(root, item, profile.revision, note, date.isoformat() if date else "",
                           operating=evidence.operating if evidence else None)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify the follow-up. Reopen Daily research to check the latest record.")
            return
        st.session_state["hp-follow-saved"] = (profile.revision, item.reference)
        st.rerun()


def follow_up_key(profile, item):
    return sha256(repr((profile.revision, item.reference, item.history)).encode()).hexdigest()[:24]


def render_filing_tasks(st, tasks, profile, root, today, forecast):
    saved = st.session_state.pop("hp-follow-saved", None)
    past = []
    for item in tasks:
        if saved == (profile.revision, item.reference) and item.history:
            st.success(f"Follow-up saved. Revisit on {item.due} ET." if item.due else "Follow-up finished.")
        if not item.ready(today):
            if item.history:
                past.append(item)
            continue
        token = follow_up_key(profile, item)
        if st.checkbox(f"Review {item.review.ticker} filing follow-up · {item.due} ET", key="hp-due-test-" + token):
            _detail(st, item)
            evidence = forecast(item) if forecast else None
            _decision(st, item, profile, root, today, token, evidence)
    if past:
        key = sha256(repr((profile.revision, [(r.reference, r.revision) for r in past])).encode()).hexdigest()[:24]
        if st.checkbox("Review past filing follow-ups", key="hp-past-tests-" + key):
            for item in sorted(past, key=lambda q: _utc_timestamp(q.history[-1].saved_at), reverse=True):
                _detail(st, item)
