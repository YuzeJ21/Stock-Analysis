"""Compare a locked estimate with equally near compatible amounts, without hindsight selection."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import _BASES
from src.holdings_forecast_feasibility import _text, context, intervals
from src.holdings_joint_explanations import choices
from src.holdings_prediction_alignment import _matching


@dataclass(frozen=True)
class Reconstruction:
    refs: tuple
    other_locks: tuple
    bands: tuple
    nearest: tuple


def reconstruct(plans, locks, entry):
    """The filing and all same-time or later records are absent from this calculation."""
    stamp = _utc_timestamp(entry.saved_at)
    prior = {ref: p for ref, p in plans.items() if _utc_timestamp(p.saved_at) < stamp}
    matches = tuple(_matching(prior, entry))
    if not matches:
        return
    earlier = [r for r in locks if _utc_timestamp(r.saved_at) < stamp]
    levels, target, fixed = context(prior, matches, entry, earlier, stamp)
    amounts = {k: Decimal(r.usd) for k, r in fixed.items()}
    bands = intervals(choices(levels), target, amounts)
    point = Decimal(entry.usd)
    points = [max(low, min(point, high)) for low, high in bands]
    distance = min((abs(p-point) for p in points), default=None)
    nearest = tuple(p for p in points if abs(p-point) == distance)
    return Reconstruction(tuple(levels), tuple(fixed.values()), bands, nearest)


def _score(point, nearest, actual):
    if not nearest:
        return "No compatible amount", ()
    if nearest == (point,):
        return "Already fits", ()
    if actual is None:
        return "Needs verified result", ()
    differences = tuple(abs(actual-point)-abs(actual-n) for n in nearest)
    labels = {"Closer" if d > 0 else "Farther" if d < 0 else "Same error" for d in differences}
    return labels.pop() if len(labels) == 1 else "Depends on tied choice", differences


def _show_case(st, entry, replay, plans, report, differences, profile, scope):
    st.text(f"{entry.ticker} · {_BASES[entry.basis]} · {entry.start} to {entry.end} · Locked {entry.saved_at}\n"
            f"My point · {view.exact_usd(Decimal(entry.usd))}\nCompatible USD · {_text(replay.bands)}",
            width="stretch")
    if entry.reason:
        st.text(entry.reason, width="stretch")
    for row in replay.other_locks:
        st.text(f"Held fixed · {row.ticker} · {_BASES[row.basis]} · {view.exact_usd(Decimal(row.usd))} · "
                f"Locked {row.saved_at}", width="stretch")
    if report:
        amount = report.figures[entry.basis]
        st.link_button(f"10-Q · Accepted {report.accepted_at.date()} · {view.exact_usd(amount)}",
                       report.period.source_url, key=scope+"-source")
        if differences:
            rows = [(view.exact_usd(p), view.exact_usd(abs(amount-p)), view.exact_usd(d, signed=True))
                    for p, d in zip(replay.nearest, differences, strict=True)]
            fields = ("Compatible point", "Absolute error", "Error reduction vs lock")
            st.html(view._wrap(view._table("Nearest amounts against the same filing", fields, rows)))
    ref = st.selectbox("Investigation known before this lock", list(replay.refs), key=scope+"-choice",
                       format_func=lambda k: f"{plans[k].event} · {plans[k].saved_at}")
    plan = plans[ref]
    st.text(f"Original · {plan.event}\nAlternative · {plan.question}", width="stretch")
    st.button("Reopen the investigation behind this forecast", key=scope+"-open", on_click=st.session_state.update,
              args=({"hp-section": "Business review", "hp-portfolio-focus": (profile.revision, ref, None)},))


def render(st, root, profile, active, details, cutoff, current, version):
    closed = [(r, q) for r, _, _, q in details if _iso_date(r.end) < cutoff.date() and _utc_timestamp(r.saved_at) < cutoff]
    if not closed or not st.checkbox("Would a forecast consistent with my explanations have been closer?",
                                     key=version+"-consistency"):
        return
    try:
        plans, _, _ = journal.load_tests(root, profile, cutoff)
    except (ValueError, OSError, RecursionError):
        st.caption("Portfolio investigations could not be verified.")
        return
    cases, rows, counts = {}, [], Counter()
    for entry, report in closed:
        replay = reconstruct(plans, active, entry)
        if not replay:
            continue
        key = entry.ticker, entry.sec_cik
        if (not report or not current(key) or report.identity != key or not report.matches(entry)
                or report.conflict_message([entry]) or not _utc_timestamp(entry.saved_at) < report.accepted_at <= cutoff):
            report = None
        actual = report.figures[entry.basis] if report else None
        status, changes = _score(Decimal(entry.usd), replay.nearest, actual)
        counts[status] += 1
        nearest = " or ".join(view.exact_usd(p) for p in replay.nearest) or "—"
        name = f"{entry.ticker} · {entry.end} · {_BASES[entry.basis]}"
        cases[name] = entry, replay, report, changes
        rows.append((name, len(replay.refs), view.exact_usd(Decimal(entry.usd)), nearest,
                     view.exact_usd(actual) if report else "—", status))
    if not cases:
        st.caption("No earlier matching prediction ranges for these closed quarters and current holdings.")
        return
    fields = ("Forecast", "Investigations", "Locked", "Nearest compatible", "Filed", "If I had used the nearest")
    st.html(view._wrap(view._table("Forecast consistency and subsequent results", fields, rows)))
    scored = ("Closer", "Farther", "Same error", "Depends on tied choice")
    st.text(f"{sum(counts[name] for name in scored)} of {len(rows)} linked forecasts compare a different point "
            "with a verified filing.\n" + " · ".join(f"{name} {counts[name]}" for name in scored), width="stretch")
    st.caption("Reconstructed from currently held issuers and active investigations saved strictly before each "
               "lock. Other matching points are fixed. The nearest amount minimizes the change to your estimate "
               "before seeing results. Equal distances keep both choices. Positive error reduction means closer. "
               "This comparison cannot establish which information you used or why an estimate changed.")
    token = _scope(version, tuple(cases))
    chosen = st.selectbox("Inspect a reconstructed forecast", list(cases), key=token)
    entry, replay, report, differences = cases[chosen]
    _show_case(st, entry, replay, plans, report, differences, profile, _scope(token, chosen, replay.refs))
