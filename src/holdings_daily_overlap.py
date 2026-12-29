"""Surface a changed joint finding without reopening unrelated reading progress."""
from dataclasses import dataclass

from src.holdings_business_history import _scope
from src.holdings_business_question import answer, parse
from src.holdings_daily_session import Question
from src.holdings_question_monitor import snapshot
from src.holdings_question_overlap import _clauses


@dataclass(frozen=True)
class Finding:
    key: tuple
    questions: tuple
    changed: int
    end: str
    receipt: str

    @property
    def title(self):
        return f"Check overlapping results · {self.key[0]}"

    def route(self, sheet):
        return {"hp-section": "Business review", _scope("business-question", sheet): True,
                "hp-overlap-focus": self}

    def reading(self, sheet):
        detail = (f"{len(self.questions)} followed questions match without reusing a measure at {self.end}. "
                  f"Changed since your separate comparisons · {self.changed}. A match is not a risk judgment.")
        return Question.build(("followed", "overlap", self.key), self.receipt, self.title, detail,
                              "Inspect the matching questions", holdings=(self.key[0],), **self.route(sheet))


def finding(key, active, current, sheet):
    """Maximize separate matches, then changed answers. One changed baseline is required."""
    options = {}
    for name, baseline in active.items():
        row = current[name]
        old = next((r for r in baseline.results if r.identity == key), None)
        if (not old or row.identity != key or row.status != "Matches" or not row.end or old.end > row.end):
            continue
        measures = frozenset(m for m, _ in _clauses(parse(name)))
        options[name] = measures, old != row, (baseline.saved_at, old, row)
    # Only the set of already-used measures and whether anything changed constrain future additions.
    best = {(frozenset(), False): ((), 0)}
    for name in sorted(options):
        measures, changed, _ = options[name]
        for (used, pending), (selected, count) in tuple(best.items()):
            if used & measures:
                continue
            slot = used | measures, pending or changed
            previous, n = best.get(slot, ((), 0))
            if (len(selected)+1, count+changed) > (len(previous), n):
                best[slot] = (*selected, name), count+changed
    candidates = [(selection, count) for (_, changed), (selection, count) in best.items()
                  if changed and len(selection) > 1]
    if not candidates:
        return
    names, n = min(candidates, key=lambda pair: (-len(pair[0]), -pair[1], pair[0]))
    ends = {current[name].end for name in names}
    if len(ends) != 1:
        return
    evidence = tuple((name, options[name][2]) for name in names)
    return Finding(key, names, n, ends.pop(), _scope(sheet, key, evidence))


def preselect(st, item, saved, companies, context, sheet, field):
    if not isinstance(item, Finding) or not saved or item.key not in companies:
        return False
    active, revision = saved
    key = item.key
    current = {}
    for name in active:
        result = answer(companies[key], parse(name), context["inventories"].get(key), context["incomplete"])
        current[name] = snapshot({key: result})[0]
    if finding(key, active, current, sheet) != item:
        return False
    token = _scope("joint-questions", sheet, revision)
    selected = list(item.questions)
    st.session_state[_scope(field, "overlap", revision)] = True
    st.session_state[token] = selected
    st.session_state[_scope(token, selected)] = key[0]
    return True
