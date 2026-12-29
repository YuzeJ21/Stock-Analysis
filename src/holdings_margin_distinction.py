"""Find profit ranges that cannot distinguish the owner's two margin cases before a sales lock."""
from fractions import Fraction

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_estimate_benchmark import _amount
from src.holdings_margin_outcomes import limits, matching
from src.holdings_prediction_alignment import _stamp

TITLE = "Could the same operating profit fit both explanations?"
NONE = "Separate"


def cases(plans, locks, cutoff, draft=None):
    for ref, plan in plans.items():
        if not isinstance(plan, journal.RangeInvestigation) or _utc_timestamp(plan.saved_at) > cutoff:
            continue
        rows = []
        includes = False
        for link, pair in zip(plan.links, plan.predictions, strict=True):
            if not link.test.startswith("Operating margin "):
                continue
            entry = None
            if draft:
                entry = matching(link, pair, (draft,), cutoff)
                if entry:
                    includes = True
            rows.append((link, pair, entry or matching(link, pair, locks, cutoff)))
        if rows and (draft is None or includes):
            yield ref, plan, rows


def receipt(groups, draft):
    return tuple((ref, tuple(journal.reference(row) for _, _, row in rows if row and row is not draft))
                 for ref, _, rows in groups)


def ranges(entry, pair, *, quiet=False):
    low, high = Fraction(entry.low_usd or entry.usd), Fraction(entry.high_usd or entry.usd)
    if quiet and entry.review_when:
        threshold = Fraction(entry.review_usd)
        if entry.review_when == "Above":
            high = min(high, threshold)
        else:
            low = max(low, threshold)
    if low > high:
        return
    a, b, c, d = pair.values
    left = limits((low, high), (a, b))
    right = limits((low, high), (c, d))
    return left, right, (max(left[0], right[0]), min(left[1], right[1]))


def _label(interval):
    low, high = interval
    if low > high:
        return NONE
    a, b = (view.exact_usd(_amount(v)) for v in interval)
    return a if low == high else f"{a} to {b}"


def render(st, groups, draft=None):
    for _, plan, items in groups:
        if not any(entry and entry.low_usd for _, _, entry in items) and draft is None:
            continue
        outputs, hidden, cases_apart = [], [], []
        st.text(f"Original · {plan.event}\nAlternative · {plan.question}\nMargin ranges saved {plan.saved_at}",
                width="stretch")
        for link, pair, entry in items:
            ticker = link.ticker
            if not entry or Fraction(entry.low_usd or entry.usd) <= 0:
                outputs.append((ticker, "Need positive sales", "—", "—", "—", "—"))
                continue
            label = "My draft" if entry is draft else "Locked "+_stamp(entry, plan)
            st.text(f"{ticker} · {link.start} to {link.end} · {entry.basis} · {label} · "
                    f"{entry.test_label() or 'No sales rule'}", width="stretch")
            sales = Fraction(entry.low_usd or entry.usd), Fraction(entry.high_usd or entry.usd)
            left, right, shared = ranges(entry, pair)
            quiet = ranges(entry, pair, quiet=True)
            a, b, c, d = pair.values
            if shared[0] > shared[1]:
                cases_apart.append(ticker)
            elif max(a, c) > min(b, d):
                hidden.append(ticker)
            outputs.append((ticker, _label(sales), _label(left), _label(right), _label(shared),
                            _label(quiet[-1]) if quiet else "All sales flagged"))
        fields = ("Company", "Sales", "Original profit", "Alternative profit", "Overlap", "Overlap without review")
        st.html(view._wrap(view._table(TITLE, fields, outputs)))
        if hidden:
            st.text(", ".join(hidden)+" · The margin ranges are separate. Different sales amounts could still "
                    "produce the same profit. Check sales and operating margin together.", width="stretch")
        if cases_apart:
            st.text(", ".join(cases_apart)+" · These profit ranges stay separate across the sales inputs shown.")
        st.caption("Only the operating margin cases appear. These are continuous scenarios within each sales range "
                   "or at the point estimate alone. Overlap without review keeps sales at or inside the unflagged "
                   "side of the rule, including equality. With no rule all sales stay unflagged. "
                   "Retrospective means the margin assumptions were saved at or after the sales estimate.")
