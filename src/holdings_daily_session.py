"""A resumable reading list. Progress has no authority over the underlying research."""
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import re

from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _list_directory, _read_list

_FILE = "local.daily-reading.json"
_SCHEMA = "daily-reading-v1"
_BAD = "Cannot verify reading progress"


def _digest(*values):
    return sha256(repr(values).encode()).hexdigest()


@dataclass(frozen=True)
class Question:
    topic: str
    version: str
    title: str
    reason: str
    action: str
    route: dict
    kind: str = ""
    holdings: tuple = ()

    @classmethod
    def build(cls, identity, evidence, title, reason, action, *, holdings=(), **route):
        # Navigation handles can include whole-sheet and cache revisions. A different company's
        # refresh must not reopen this question, so only hash its own substantive evidence.
        topic = _digest(identity)
        return cls(topic, _digest(topic, evidence), title, reason, action, route, identity[0], holdings)


@dataclass(frozen=True)
class Bookmark:
    topic: str
    version: str
    action: str
    resume: str
    saved_at: str

    def __post_init__(self):
        if (self.action not in ("Read", "Later", "Open", "Pause")
                or any(not isinstance(s, str) or not re.fullmatch("[0-9a-f]{64}", s)
                       for s in (self.topic, self.version, self.resume))):
            raise ValueError(_BAD)


def _now():
    return datetime.now(timezone.utc)


def _read(fd):
    return read_history(fd, _FILE, _SCHEMA, Bookmark, _now())


def bookmarks(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def _save(root, sheet, revision, cache, question, action, resume):
    """Persist opaque references only, guarded by the same owner lock as the position sheet."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        history, current = _read(fd)
        if (not profile.confirmed or profile.unmatched or sheet != profile.revision
                or revision != current or monitor_cache_revision(fd, "local") != cache):
            raise ValueError(_BAD)
        event = Bookmark(question.topic, question.version, action, resume, _now().isoformat())
        if history and event.saved_at <= history[-1].saved_at:
            raise ValueError(_BAD)
        updated = (*history, event)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)


def progress(questions, history):
    latest = {r.topic: r for r in history if r.action != "Pause"}
    states = {}
    for q in questions:
        previous = latest.get(q.topic)
        states[q.topic] = ("Open" if not previous else previous.action if previous.version == q.version
                           else "Changed")
    return states


def _next(order, states, active=None):
    if active in order:
        i = order.index(active)
        order = order[i+1:] + order[:i+1]
    for wanted in (("Open", "Changed"), ("Later",)):
        if choice := next((k for k in order if states[k] in wanted), None):
            return choice
    return order[0]


def _visit(state, sheet, question):
    state["hp-reading-return"] = (sheet, question.topic)
    state.update(question.route)


def questions_for(profile, today, flagged, targets, forecasts, rising, reports, inbox, calendar, dates, theses,
                  searches, comparisons, assumptions, alerts, tasks, portfolio_due, details, priorities_due,
                  context, coverage, monitor, *, splits=(), guidance_changes=(), partial=(), conflicts=(), shared=(),
                  followed=(), signals=(), sales_conflicts=()):
    """Group cues for the same decision. Keep different evidence and owner actions independent."""
    from src.holdings_business_history import _scope
    from src.holdings_daily import _quarter_priority
    from src.holdings_estimate_exposure import filing_key
    from src.holdings_events_ui import _window
    from src.holdings_filing_followups import follow_up_key

    sheet = profile.revision
    questions = []

    held = tuple(p.identity for p in profile.positions)

    def add(identity, *args, members=None, tickers=(), **route):
        if members is None:
            members = (identity[1],) if identity[0] in {
                "quarter", "growth", "thesis", "valuation", "earnings", "research", "inbox", "coverage"
            } else ()
        names = tuple(k[0] for k in held if k in members or k[0] in tickers)
        questions.append(Question.build(identity, *args, holdings=names, **route))

    def changed_business(cue):
        add(("followed", cue.original.question), cue.evidence,
            f"Business changes · {cue.original.question}", cue.reason,
            "Compare with my saved answers", members={row[0] for row in cue.rows}, **cue.route(sheet))

    for cue in followed:
        if cue.kept:
            changed_business(cue)
    for key in flagged:
        if target := targets.get(key):
            forecast = forecasts.get(key)
            close = rising.get(filing_key(key, forecast or target))
            _, cues = _quarter_priority(forecast, target)
            reason = " · ".join(cues) or "Compare the filed figures with the estimates you locked."
            add(("quarter", key, target.end), target.reading_version or target.receipt,
                f"{key[0]} · What did the {target.end} quarter change?", reason, "Inspect the quarter",
                **{"hp-result-focus": (key, target)})
            if close:
                add(("growth", key, target.end), (filing_key(key, target), close, context["checks"][key].get("close")),
                    f"{key[0]} · Do results support the price?",
                    f"Both exit multiples require higher annual EPS growth at the {close} close. "
                    "Revisit the case saved before the filing.", "Check the price requirements",
                    **{"hp-section": "Business review", _scope("business-review", sheet): key, _scope("prices", sheet): True})
    for cue in sales_conflicts:
        add(("sales-gap", cue.key, cue.through), cue.evidence, f"{cue.key[0]} · Can my forecasts cover the DCF?",
            cue.reason, cue.label, members=(cue.key,), **cue.route(sheet))
    for cue in signals:
        add(("linked-results", cue.ref), cue.evidence, f"{cue.label} · Which linked results need review?",
            f"{cue.end} · {cue.reason}. Check the original tests before inferring a common cause.",
            "Inspect linked results", members=cue.members, **cue.route(sheet))
    for cue in partial:
        add(("first-paired-filing", cue.ref), cue.evidence, *cue.question,
            tickers=(cue.filed, cue.pending), **cue.route(sheet))
    for cue in conflicts:
        add(("prediction-conflict", cue.ref), cue.evidence,
            f"{cue.names} · Which assumptions conflict for {cue.end}?", cue.reason,
            "Inspect conflicting assumptions", members=cue.identities, **cue.route(sheet))
    for cue in guidance_changes:
        add(("guidance-overlap", cue.ref, cue.identity), cue.evidence,
            f"{cue.identity[0]} · Does guidance still fit the {cue.end} predictions? · {cue.saved_at[:19]} UTC",
            f"{cue.status}. Compare the transcribed guidance with the ranges saved for each explanation. "
            "The quarter is still open.", "Inspect guidance and predictions", members=(cue.identity,), **cue.route(sheet))
    for split in splits:
        add(("mixed", split.ref), split.pairs, f"{split.names} · Why did the challenge results differ?",
            f"Due {split.due} ET. The same periods and measure gave mixed results against your original tests. "
            "Check whether the businesses moved differently or the tests were opposite.",
            "Compare mixed evidence", members={k for pair in split.pairs for k, _ in pair}, **split.route(sheet))
    for day, ref, key in portfolio_due:
        end, version = details[ref, key]
        reason = ("Compare the result with the challenge you set before the quarter closed." if version
                  else "Check the missing evidence. The result remains unscored.")
        add(("portfolio", ref, key), version, f"{key[0]} · Does the {end} result challenge my explanation?",
            f"Review due {day} ET. {reason}", "Open portfolio test", members=(key,),
            **{"hp-section": "Business review", "hp-portfolio-focus": (sheet, ref, key)})
    for task in tasks:
        if task.ready(today):
            add(("follow-up", task.reference), task.history,
                f"{task.review.ticker} · What did the follow-up establish?",
                f"Revisit your interpretation and the next test from the filing review. Due {task.due} ET.",
                "Open filing follow-up", members=((task.review.ticker, task.review.sec_cik),),
                **{"hp-due-test-"+follow_up_key(profile, task): True})
    filings = {(r["ticker"], r["sec_cik"]): r["_filing_inventory"]["latest"] for r in monitor
               if r.get("status") == "checked" and r.get("_filing_inventory")}
    for day, pair, stamp in priorities_due:
        # Unheld statements remain private until the owner selects the comparison.
        versions = tuple((filings.get(k), context["checks"].get(k, {}).get("filing_comparison_incomplete")) for k in pair)
        add(("watchlist", pair), (stamp, day, versions), f"{pair[0][0]} or {pair[1][0]} · Where should research go next?",
            f"Due {day} ET. Compare the latest matched filings with the condition behind your earlier priority.",
            "Reopen research decision", members=(pair[1],), **{"hp-section": "Financials", "hp-drivers": True,
                "hp-driver-question": "All operating notes", "hp-priority-focus": (sheet, pair, stamp)})
    for cue in followed:
        if not cue.kept:
            changed_business(cue)
    for cue in shared:
        add(("shared-thesis", cue.identities), cue.evidence,
            f"{cue.names} · Is the same thesis condition playing out?", cue.reason,
            "Check the shared condition", members=cue.identities, **cue.route())
    for key, target in theses.items():
        search, comparison = searches.get(key), comparisons.get(key)
        note = (search.cutoff, search.condition, search.ranked) if search and target.note else None
        filing = (comparison.sources, comparison.starts, comparison.result, comparison.prior_accepted_at,
                  comparison.before, comparison.after) if comparison else None
        add(("thesis", key), (note, filing), f"{key[0]} · Does the thesis still hold?", target.label,
            "Check thesis evidence", **{"hp-section": "Thesis", "hp-thesis-focus": (key, target)})
    for item in assumptions or ():
        cues = [label for group, label in ((item.missing, "Missing disclosure"), (item.changed, "Changed disclosure"),
                (item.thresholds, "Operating threshold met"), (item.wording, "Later wording matches a test"),
                (item.filings, "A 10-Q moved in the direction of a challenge")) if group]
        add(("hypothesis", item.saved_at), item.reading_version or item.receipt,
            f"{', '.join(item.names)} · What changed across this group?",
            " · ".join(cues) + f" · Assumption saved {item.saved_at[:19]} UTC", "Inspect linked evidence",
            tickers=item.names, **{"hp-section": "Financials", "hp-hypothesis-focus": item})
    for alert in alerts or ():
        if not alert.triggered:
            continue
        if alert.issuer:
            add(("valuation", alert.issuer), (alert.filing, alert.detail),
                f"{alert.issuer[0]} · Why is valuation outside my limits?", alert.detail, "Inspect valuation",
                **{"hp-valuation-focus": alert.issuer})
        elif alert.risk_target:
            add(("risk", alert.risk_target[0]), alert.detail, f"Portfolio · {alert.label}", alert.detail,
                "Trace portfolio risk", **{"hp-section": "Stress test", "hp-risk-focus": ((alert.risk_target,), True)})
    if calendar:
        _, states, active = calendar
        soon = _window(active, today, 7)
        for key, event in dates.items():
            status = states[key]
            if key in soon or status in ("Check filings", "Check filing versions", "Review amendment",
                                         "Review saved release", "Check release date", "Later period on file", "Past date"):
                add(("earnings", key, event.period), (event, status), f"{key[0]} · Earnings for {event.period}",
                    f"{status} · {event.report} · {event.session}. Check timing and expectations for this period.",
                    "Open earnings evidence", **{"hp-events": True, "hp-event-company-"+sheet: key})
    for issuer, item, _ in reports or ():
        key = issuer.ticker, issuer.sec_cik
        prompts = [r for r in item.reasons if r != "Results vs my estimates" or key not in forecasts]
        if prompts:
            evidence = (item.baseline, item.condition_at, item.condition, item.observed, item.challenge,
                        item.documents, item.prior_kpi, prompts, item.threshold.detail if item.threshold else "",
                        item.estimates if key not in forecasts else None)
            add(("research", key), evidence, f"{key[0]} · What changed since my review?",
                " · ".join(prompts), "Inspect research evidence", **{"hp-intelligence": True, "hp-first-signal": key})
    for key, pending in (inbox or {}).items():
        if pending.open_ids:
            add(("inbox", key), tuple(sorted(pending.open_ids)), f"{key[0]} · What arrived since my last review?",
                f"Open filings · {pending.filings} · Position edits · {pending.edits}. Inspect the original entries.",
                "Open the review inbox", **{"hp-review-inbox": True, "hp-inbox-issuer": key, "hp-inbox-state": "Open"})
    for key, status in coverage.items():
        if status != "Checked":
            add(("coverage", key), status, f"{key[0]} · What evidence is missing?", f"SEC filings · {status}. "
                "Check the financial history before interpreting a missing comparison.", "Inspect filing coverage",
                **{"hp-section": "Financials", "hp-research-focus": (sheet, key)})
    return questions


def _return(state, sheet, topic):
    state.pop("hp-reading-return", None)
    state.update({"hp-section": "Overview", "hp-reading-session": sheet, "hp-reading-choice": topic})


def return_to_session(st, profile, verified):
    focus = st.session_state.get("hp-reading-return")
    if not focus:
        return
    if not verified or focus[0] != profile.revision or not profile.confirmed:
        st.session_state.pop("hp-reading-return", None)
        st.session_state.pop("hp-reading-session", None)
        return
    st.button("Back to my research session", key="hp-reading-back", on_click=_return,
              args=(st.session_state, *focus))


def render_session(st, root, profile, questions, *, values=None, as_of=None, reports=None, comparisons=None, context=None):
    """Offer the guided session alongside the existing direct shortcuts."""
    if not questions:
        return
    state = st.session_state
    sheet = profile.revision
    if state.get("hp-reading-return"):
        return
    if state.get("hp-reading-session") != sheet:
        st.button("Start or resume Daily research", key="hp-reading-start", on_click=state.__setitem__,
                  args=("hp-reading-session", sheet))
        return
    try:
        history, revision = bookmarks(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Reading progress unavailable. Use the original research links below.")
        return
    index = {q.topic: q for q in questions}
    states = progress(questions, history)
    resume = history[-1].resume if history else None
    chosen = state.pop("hp-reading-choice", None)
    from src.holdings_reading_plan import reading_order
    if context and not state.get("hp-active-reading-plan"):
        from src.holdings_thesis_forecast import render
        render(st, profile, index, states, values, as_of, reports, comparisons or {}, context)
    order = reading_order(st, profile, index, states, values, as_of)
    index = {k: index[k] for k in order}
    states = {k: states[k] for k in order}
    if chosen and chosen not in index:
        st.caption("That question is no longer active. The remaining questions are up to date.")
    initial = next((k for k in (chosen, resume) if k in index), _next(order, states))
    count = sum(v == "Read" for v in states.values())
    later = sum(v == "Later" for v in states.values())
    with st.container(border=True):
        st.markdown(f"**Daily research · {len(index)-count-later} open · {later} for later · {count} read**")
        st.caption("Reading progress is private. It leaves filing reviews, estimates and decisions unchanged.")
        if count == len(index) and state.get("hp-active-reading-plan"):
            st.success("You’ve read this plan. Return to all questions to check what remains.")
        elif count == len(index):
            st.success("You’ve read all current questions. A change in the evidence can bring a question back.")
        picker = "hp-reading-list-" + _digest(sheet, revision, order)[:24]
        if chosen in index:
            state[picker] = chosen
        selected = st.selectbox("Research question", order, index=order.index(initial), key=picker,
                                format_func=lambda k: f"{states[k]} · {index[k].title}")
        q = index[selected]
        st.text(q.reason, width="stretch")
        if states[selected] == "Changed":
            st.caption("Evidence changed since your last reading. Check this question again.")
        from src.holdings_hypothesis_ui import _monitor_revision
        cache = _monitor_revision(st)
        token = _digest(sheet, q.version, revision, cache)[:24]
        action = None
        with st.container(horizontal=True):
            st.button(q.action, key="hp-reading-visit-"+token, type="primary", on_click=_visit,
                      args=(state, sheet, q))
            if states[selected] == "Read":
                if st.button("Reopen question", key="hp-reading-open-"+token):
                    action = "Open"
            else:
                if st.button("Read and continue", key="hp-reading-read-"+token):
                    action = "Read"
                if st.button("Keep for later", key="hp-reading-later-"+token):
                    action = "Later"
            if st.button("Save place and pause", key="hp-reading-pause-"+token):
                action = "Pause"
        if action:
            states[selected] = action
            resume = selected if action in ("Open", "Pause") else _next(order, states, selected)
            try:
                _save(root, sheet, revision, cache, q, action, resume)
            except (ValueError, OSError, RecursionError):
                st.warning("Progress changed or could not be saved. Reopen Daily research before continuing.")
                return
            if action == "Pause":
                state.pop("hp-reading-session", None)
                state.pop("hp-active-reading-plan", None)
            else:
                state["hp-reading-choice"] = resume
            st.rerun()
    return True
