"""Explore what the second quarterly filing could distinguish while a paired test is open."""
from dataclasses import dataclass
from decimal import Decimal
import re

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_expectations import expectations
from src.holdings_explanation_ranges import _label
from src.holdings_post_earnings import _checked_inventory
from src.holdings_prediction_alignment import _same


@dataclass(frozen=True)
class Awaiting:
    ref: str
    filed: str
    pending: str
    end: str
    evidence: str

    @property
    def button(self):
        return f"After {self.filed} · Test {self.pending} outcomes · {self.end}"

    @property
    def prompt(self):
        return f"First paired result ready · Check {self.pending} scenarios"

    @property
    def question(self):
        return (f"{self.filed} reported · What could {self.pending} change for {self.end}?",
                "Check the first filing and which levels from the other company would separate the explanations.",
                "Explore second filing")

    def route(self, sheet):
        return {"hp-section": "Business review", "hp-portfolio-focus": (sheet, self.ref, None, self)}


def awaiting(plan, results, context):
    if len(results) != 2 or results.count(None) != 1:
        return
    missing = results.index(None)
    first, second = plan.links[1-missing], plan.links[missing]
    known = results[1-missing]
    if plan.predictions[1-missing].assess(first, known.test)[1].startswith("Unknown"):
        return
    if waiting_inventory(second, context):
        return Awaiting(journal.reference(plan), first.ticker, second.ticker, second.end, known.evidence)


def waiting_inventory(second, context):
    """A failed observation alone cannot distinguish an unfiled period from changed evidence."""
    key, now = second.identity, context["now"]
    if key in context["incomplete"] or key not in context["issuers"]:
        return
    inventory = _checked_inventory(context["issuers"][key], context["inventories"].get(key),
                                   context["checks"].get(key, {}), context["coverage"].get(key), now)
    if not inventory or inventory.get("metadata_gaps"):
        return
    stamp = _utc_timestamp(inventory["observed_at"])
    if stamp.date().isoformat() <= second.end or now - stamp > FILING_MAX_AGE:
        return
    # A missing comparison may be a changed basis, amendment, later period or incomplete facts.
    periods = [p for group in inventory["periods"].values() for p in group]
    if not periods or any(p["period_end"] >= second.end for p in periods):
        return
    return inventory


@dataclass(frozen=True)
class Band:
    low: Decimal | None
    high: Decimal | None
    left: bool
    right: bool
    fit: str

    def touches(self, low, high):
        if self.low is not None and (high < self.low or high == self.low and not self.left):
            return False
        return self.high is None or low < self.high or low == self.high and self.right

    def label(self):
        if self.low is None:
            return f"At or below {self.high:,f}" if self.right else f"Below {self.high:,f}"
        if self.high is None:
            return f"At or above {self.low:,f}" if self.left else f"Above {self.low:,f}"
        if self.low == self.high:
            return f"Exactly {self.low:,f}"
        return f"{'[' if self.left else '('}{self.low:,f} to {self.high:,f}{']' if self.right else ')'}"


def bands(pair, *, sales):
    return segments(pair.values, sales, lambda amount: pair.fit(amount, amount))


def segments(values, sales, classify):
    """Evaluate every boundary separately, then coalesce only adjacent cells with identical fits."""
    edges = sorted(set(values) | ({Decimal(0)} if sales else set()))
    rows = []

    def add(low, high, closed, point):
        fit = classify(point)
        if rows and rows[-1].fit == fit:
            prior = rows.pop()
            rows.append(Band(prior.low, high, prior.left, closed, fit))
        else:
            rows.append(Band(low, high, closed, closed, fit))

    if not sales:
        add(None, edges[0], False, edges[0]-1)
    for index, edge in enumerate(edges):
        if index:
            previous = edges[index-1]
            add(previous, edge, False, (previous + edge)/2)
        add(edge, edge, True, edge)
    add(edges[-1], None, False, edges[-1]+1)
    return rows


def _locked(st, root, link, pair, now):
    if link.test.startswith("Operating margin "):
        st.caption("Dollar estimates are separate from this margin test.")
        return
    try:
        entries, _ = expectations(root)
    except (ValueError, OSError, RecursionError):
        st.caption("The estimate history could not be verified.")
        return
    lock = next((e for e in entries if _same(link, pair, e) and _utc_timestamp(e.saved_at) <= now), None)
    if not lock:
        st.caption("No matching locked forecast for this quarter and definition.")
        return
    point = Decimal(lock.usd)
    label = f"My lock · {lock.saved_at} · USD {point:,f}"
    if lock.low_usd:
        label += f" · Range {Decimal(lock.low_usd):,f} to {Decimal(lock.high_usd):,f}"
    st.text(label)
    return lock


def _match(band, lock):
    if not lock:
        return "—"
    point = Decimal(lock.usd)
    if band.touches(point, point):
        return "Point and range" if lock.low_usd else "Point"
    if lock.low_usd and band.touches(Decimal(lock.low_usd), Decimal(lock.high_usd)):
        return "Range only"
    return "Outside"


def render(st, root, plan, results, context, prefix, cue, *, focus):
    from src.holdings_paired_explanations import joint

    token = _scope(prefix, cue)
    if focus:
        st.session_state[token+"-map"] = True
    if not st.checkbox(f"What could the {cue.pending} filing change?", key=token+"-map"):
        return
    missing = results.index(None)
    known, link = plan.links[1-missing], plan.links[missing]
    result, pair = results[1-missing], plan.predictions[missing]
    actual, first_fit = plan.predictions[1-missing].assess(known, result.test)
    anchor = original_period_filing(context["inventories"][known.identity], known.end)
    stamp = context["inventories"][link.identity]["observed_at"]
    st.text(f"{known.ticker} · {known.end} · {actual} · {first_fit} · Accepted {anchor['accepted_at']}")
    st.link_button(f"Inspect {known.ticker} 10-Q for {known.end}", anchor["source_url"], key=token+"-source")
    st.caption(f"No {link.end} filing in the checked {link.ticker} inventory as of {stamp}. "
               "The table asks what would fit if the second 10-Q used the saved definition. "
               "Only verified results can close this comparison.")
    if first_fit == "Neither":
        st.caption("The first result is already outside both predictions. No second value can make either fit both.")
    st.text(f"{link.ticker} · {link.start} to {link.end} · {_label(link, pair.basis)}")
    lock = _locked(st, root, link, pair, context["now"])
    sales = link.test.startswith("Revenue ")
    rows = [(band.label(), band.fit, joint((first_fit, band.fit)), _match(band, lock))
            for band in bands(pair, sales=sales)]
    st.html(view._wrap(view._table("Possible paired outcomes",
                                  (link.ticker + " level", "Range fit", "If reported", "My forecast"), rows)))
    st.caption("Square brackets include the boundary. Parentheses exclude it. Different parts of one forecast "
               "range can reach different outcomes. None of these scenarios records a judgment.")
    raw = st.text_input(f"Try a hypothetical {link.ticker} result", max_chars=24, key=token+"-value",
                        help="Use the level shown above, in full USD or percentage points for a margin.").strip()
    if not raw:
        return
    if not re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,6})?", raw) or sales and Decimal(raw) < 0:
        st.caption("Enter a plain amount with up to six decimal places. Revenue must be nonnegative.")
        return
    fit = pair.fit(Decimal(raw), Decimal(raw))
    st.text(f"Hypothetical only · {link.ticker} · {fit} · {joint((first_fit, fit))}", width="stretch")
