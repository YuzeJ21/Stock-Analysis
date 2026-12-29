"""Bring completed, time-limited comparisons back to Daily without storing any prices."""
from dataclasses import dataclass
from itertools import combinations

from src import holdings_hypothesis_store as store
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_drivers import _displayed_evidence
from src.holdings_gap_followup import review, outcome
from src.holdings_hypothesis_ui import _current_groups


@dataclass(frozen=True)
class Followup:
    keys: tuple
    saved: str
    end: str
    evidence: str
    receipt: str

    @property
    def title(self):
        return f"Five sessions after my link · {' / '.join(k[0] for k in self.keys)} · {self.saved}"

    @property
    def route(self):
        return {"hp-section": "Stress test", "hp-adjusted": True, "hp-adjusted-fund": "SPY",
                "hp-gap-links": True, "hp-paired-check": self}

    def reading(self):
        return Question.build(("paired-followup", self.keys, self.saved), self.evidence, self.title,
                              f"The first five full sessions after the save ended {self.end}. "
                              "Review the earlier recurring pair while the required closes remain available.",
                              "Review the fixed comparison", holdings=tuple(k[0] for k in self.keys), **self.route)


def completed(profile, groups, result, checks, benchmarks, now):
    """Only a pair recurring under both fits before the save can prompt a follow-up."""
    for group in groups:
        sample, _ = review(group, result, checks, benchmarks, now)
        if not sample or not {"SPY", "QQQ"} <= sample.fits.keys():
            continue
        for pair in combinations(group.group[2], 2):
            names = tuple(key[0] for key in pair)
            if outcome(sample.joint(names, sample.fits))[0] >= 2:
                evidence = _scope(group, sample, pair)
                yield Followup(pair, group.saved_at, sample.dates[-1], evidence,
                               _scope(profile.revision, evidence)), group


def resolve(request, profile, root, summaries, now, inputs):
    if not isinstance(request, Followup) or not inputs:
        return
    try:
        history, _ = store.load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        return
    keys = tuple(p.identity for p in profile.positions)
    available = _current_groups(history, lambda q: _displayed_evidence(q, keys, summaries))
    matching = (row for row, _, match in available if row == match and row.saved_at == request.saved)
    return next((row for item, row in completed(profile, matching, *inputs, now) if item == request), None)
