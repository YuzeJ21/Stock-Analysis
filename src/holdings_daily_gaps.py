"""A Daily reading for a new repeated pair on both benchmarks with a question to investigate."""
from dataclasses import dataclass

from src import holdings_hypothesis_store as store
from src.holdings_adjusted_moves import adjusted_windows
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_drivers import _displayed_evidence
from src.holdings_gap_questions import find_pairs


@dataclass(frozen=True)
class Cue:
    label: str
    keys: tuple
    earlier: tuple
    recent: tuple
    status: str
    topics: tuple
    evidence: str
    receipt: str

    @property
    def title(self):
        return f"Investigate a new recurring pair · {self.label}"

    @property
    def route(self):
        return {"hp-section": "Stress test", "hp-adjusted": True, "hp-adjusted-fund": "SPY",
                "hp-gap-discover": True, "hp-gap-focus": self}

    def reading(self):
        detail = (f"Both stocks trailed both fund fits on {len(self.recent)} of the latest ten sessions "
                  f"and {len(self.earlier)} of the previous ten. {self.status}. "
                  "Review the shared topic before drawing conclusions about a cause.")
        return Question.build(("recurring-pair", self.keys), self.evidence, self.title, detail,
                              "Inspect both funds and the business question", holdings=tuple(k[0] for k in self.keys),
                              **self.route)


def cue(profile, windows, summaries, label, finding):
    if finding.current or not finding.questions or not finding.common or not {"SPY", "QQQ"} <= windows.keys():
        return
    dates = windows["SPY"].dates
    earlier = tuple(dates[64+i] for i in finding.common if 1 <= i <= 10)
    recent = tuple(dates[64+i] for i in finding.common if 11 <= i <= 20)
    if len(earlier) >= 2 or len(recent) < 2:
        return
    topics = tuple((q, _displayed_evidence(q, finding.keys, summaries)) for q in finding.questions)
    # Unrelated price updates may invalidate navigation but do not reopen an unchanged reading.
    evidence = _scope(earlier, recent, finding.status, topics)
    receipt = _scope(profile.revision, windows, finding, evidence)
    return Cue(label, finding.keys, earlier, recent, finding.status, finding.questions, evidence, receipt)


def discover(profile, root, result, checks, benchmarks, summaries, now, *, followups=None):
    if (not profile.confirmed or profile.unmatched or len(summaries) < 2 or not result["as_of"]
            or not {"SPY", "QQQ"} <= benchmarks.keys()):
        return ()
    windows, _ = adjusted_windows(result, checks, benchmarks, now=now)
    if not {"SPY", "QQQ"} <= windows.keys():
        return ()
    try:
        history, _ = store.load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        return ()
    if followups is not None:
        from src.holdings_daily_followup import completed
        from src.holdings_hypothesis_ui import _current_groups
        keys = tuple(p.identity for p in profile.positions)
        groups = _current_groups(history, lambda q: _displayed_evidence(q, keys, summaries))
        current = (row for row, _, match in groups if row == match)
        followups.extend(item for item, _ in completed(profile, current, result, checks, benchmarks, now))
    pairs = find_pairs(profile, windows, "SPY", summaries, history, now)
    return tuple(item for label, row in pairs.items() if (item := cue(profile, windows, summaries, label, row)))


def select(st, focus, profile, windows, summaries, found, token, fund):
    if (not isinstance(focus, Cue) or fund != "SPY" or focus.label not in found
            or focus != cue(profile, windows, summaries, focus.label, found[focus.label])):
        st.warning("The pair, prices or available questions changed. Reopen Daily research.")
        return
    st.session_state[token+"-pair"] = focus.label
    if len(focus.topics) == 1:
        st.session_state[_scope(token, focus.label)] = focus.topics[0]
    st.caption(f"{focus.label} · Both below both fits on {', '.join(focus.recent)}. "
               f"Previous ten sessions · {', '.join(focus.earlier) or 'None'}. Check the source excerpts below.")
