"""A fixed five-session comparison on each side of an owner-reviewed business link."""
from bisect import bisect_right
from dataclasses import dataclass
from itertools import combinations
from math import fsum

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_adjusted_moves import _rates, fit_forward, points
from src.holdings_beta import matched_risk_paths
from src.holdings_business_history import _scope
from src.holdings_sessions import close_time, trailing_sessions
from src.personal_refresh_store import CLOSE_HISTORY_LIMIT

_BEFORE = tuple(range(5))
_AFTER = tuple(range(6, 11))


@dataclass(frozen=True)
class Review:
    dates: tuple
    fits: dict
    weights: dict

    def joint(self, names, funds):
        return tuple(i for i in (*_BEFORE, *_AFTER) if all(
            self.fits[fund][name].moves[i].gap < 0 for name in names for fund in funds))

    def contribution(self, names, fund, i):
        return fsum(self.weights[k][i]*self.fits[fund][k].moves[i].gap for k in names)


def review(group, result, checks, benchmarks, now):
    end = _iso_date(result["as_of"])
    retained = trailing_sessions(end, CLOSE_HISTORY_LIMIT)
    if not retained:
        return None, "Check the supported trading calendar."
    saved = _utc_timestamp(group.saved_at)
    cut = bisect_right([close_time(_iso_date(day)) for day in retained], saved)
    # The interval ending at cut spans the save. The next five have opening closes strictly after it.
    if cut + 5 >= len(retained):
        return None, "Waiting for five complete sessions starting after the saved version."
    if cut < 69:
        return None, "The pre-save fitting period is outside the retained price history."
    count = len(retained)-cut+69
    dates, paths, funds, issues = matched_risk_paths(result, checks, benchmarks, now=now, count=count)
    if not funds:
        return None, " ".join(issues)
    shares = {r["ticker"]: r["shares"] for r in result["positions"]}
    keys = {(r["ticker"], r["sec_cik"]) for r in result["positions"]}
    if not set(group.group[2]) <= keys:
        return None, "Recheck the companies in the saved link."
    values = {k: tuple(path.iloc[63:74]*shares[k]) for k, path in paths.items()}
    totals = tuple(map(fsum, zip(*values.values(), strict=True)))
    weights = {k: tuple(v/t for v, t in zip(row, totals, strict=True)) for k, row in values.items()}
    fits = {}
    for symbol, prices in funds.items():
        rates = _rates(prices.iloc[:75])
        stock = {link.ticker: fit_forward(paths[link.ticker].iloc[:75], rates) for link in group.links}
        if all(stock.values()):
            fits[symbol] = stock
    if not fits:
        return None, "Insufficient earlier fund variation or invalid fitted returns."
    return Review(dates[:75], fits, weights), ""


def outcome(days):
    before, after = (sum(i in days for i in period) for period in (_BEFORE, _AFTER))
    status = (("Still recurring" if after >= 2 else "No longer recurring") if before >= 2 else
              ("New recurrence" if after >= 2 else "Fewer than two in each"))
    return before, after, status


def render(st, profile, groups, fund, window, now, result, checks, benchmarks, *, root, focus=None):
    token = _scope("pair-follow", profile.revision, groups, fund, window)
    if not focus and not st.checkbox("Which pairs still fell short in the first five full sessions after saving?",
                                     key=token+"-follow"):
        return
    labels = {f"{g.question} · {g.saved_at}": g for g in groups}
    label = st.selectbox("Saved version for the five-session check", list(labels), key=token+"-group")
    group = labels[label]
    sample, issue = review(group, result, checks, benchmarks, now)
    if issue or fund not in sample.fits:
        st.caption(issue or f"Cannot reproduce the earlier fit against {fund}.")
        return
    dates = sample.dates
    st.caption(f"Fixed 63-return fit · {dates[0]} to {dates[63]}. Five sessions ending {dates[68]} vs "
               f"{dates[70]} to {dates[74]}. The interval ending {dates[69]} spans the save and is excluded. "
               "This separate comparison keeps the same fit even when new sessions arrive.")
    st.text(group.event, width="stretch")
    both = len(sample.fits) == 2
    if not both:
        st.caption("Both-fund recurrence is unknown because one fit is unavailable.")
    rows, options = [], {}
    for names in combinations(sorted(link.ticker for link in group.links), 2):
        pair = " / ".join(names)
        hits = sample.joint(names, (fund,))
        joint = outcome(sample.joint(names, sample.fits)) if both else ("—", "—", "Unknown")
        rows.append((pair, *outcome(hits), *joint))
        options[pair] = names
    fields = ("Pair", f"{fund} before", f"{fund} after", f"{fund} pattern",
              "Both funds before", "Both funds after", "Same dates vs both")
    st.html(view._wrap(view._table("Did the same pairs keep falling short?", fields, rows)))
    st.caption("Two or more joint misses in five sessions count as recurring. Both funds requires the same "
               "two stocks on the same dates. These are current link members and retrospectively checked prices. "
               "A change in recurrence cannot confirm or disprove the business explanation.")
    if focus:
        selected = " / ".join(k[0] for k in focus.keys)
        if selected not in options:
            st.warning("The selected pair changed. Reopen Daily research.")
            return
        st.caption(f"From Daily research · {selected}")
    else:
        selected = st.selectbox("Trace the ten sessions", options.keys(), key=_scope(token, label, sample))
    names = options[selected]
    cross = sample.joint(names, sample.fits) if both else ()
    rows = []
    for i in (*_BEFORE, *_AFTER):
        weight = fsum(sample.weights[k][i] for k in names)
        rows.append((dates[64+i], "Before" if i in _BEFORE else "After",
                     *(points(sample.fits[fund][k].moves[i].gap) for k in names), view.pct(weight*100, signed=False),
                     points(sample.contribution(names, fund, i)), ("Yes" if i in cross else "No") if both else "—"))
    fields = ("Date", "Timing", *(k+" gap" for k in names), "Prior weight", "Pair effect", "Both funds")
    st.html(view._wrap(view._table(f"Fixed comparison for {selected} vs {fund}", fields, rows)))
    st.caption("Pair effect includes both stocks on every date, weighted at the previous close with the latest "
               "quantities throughout. Do not add pairs that share a holding.")
    if both:
        from src.holdings_gap_memory import interpret
        interpret(st, root, profile, group, names, sample)
