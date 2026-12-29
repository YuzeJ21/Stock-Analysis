"""A fixed owner capital basis connects a 10-Q sales scenario to a per-share change."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_capital_history as capital, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_estimate_benchmark import _amount
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money

TITLE = "How much of the sales change would have to last?"
REVIEW = "I checked the capital assumptions and the common-share basis against these closes"


@dataclass(frozen=True)
class Equity:
    record: capital.Entry
    opening: Fraction
    temporary: Fraction
    lasting: Fraction
    price_change: Fraction

    def change(self, persistence):
        if not 0 <= persistence <= 1:
            raise ValueError("Choose a persistence share from zero to one.")
        return self.temporary + (self.lasting-self.temporary) * persistence

    @property
    def crossing(self):
        low, high = sorted((self.temporary, self.lasting))
        if self.price_change < low:
            return "Below both"
        if self.price_change > high:
            return "Above both"
        if low == high:
            return "Any share"
        fraction = Fraction(self.price_change-self.temporary, self.lasting-self.temporary)
        if fraction == 0:
            return "0%"
        if fraction == 1:
            return "100%"
        if fraction < Fraction(1, 10000):
            return "<0.01%"
        if fraction > 1-Fraction(1, 10000):
            return ">99.99%"
        return view.pct(_amount(100*fraction), signed=False)


def resolve(key, item, move, records, check):
    model = item.operating
    if not model:
        return None, "Check modeled cash flows and annual sales."
    stamp = _utc_timestamp(item.entry.saved_at)
    versions = [r for r in records if r.matches(key, model) and _utc_timestamp(r.saved_at) < stamp]
    if not versions:
        return None, "No capital assumptions saved on this exact DCF before forecast lock."
    latest = max(_utc_timestamp(r.saved_at) for r in versions)
    selected = [r for r in versions if _utc_timestamp(r.saved_at) == latest]
    if len(selected) != 1:
        return None, "Ambiguous capital history before lock."
    record = selected[0]
    if move.reason:
        return None, move.reason
    if "last_split" not in check:
        return None, "Check the share basis before comparing prices."
    split = _iso_date(check["last_split"]) if check["last_split"] is not None else None
    if check["last_split"] is not None and (not split or split >= latest.date()):
        return None, "A comparable share basis since the capital save could not be confirmed."
    assumptions = record.capital
    opening = model.enterprise - Fraction(assumptions.net)
    if min(opening, opening+model.temporary, opening+model.lasting) <= 0:
        return None, "A scenario leaves no positive common equity."
    shares = int(assumptions.shares)
    move_usd = Fraction(str(move.closing)) - Fraction(str(move.opening))
    return Equity(record, opening/shares, model.temporary/shares, model.lasting/shares, move_usd), ""


def render(st, root, context, filed, moves, token):
    if not st.checkbox("Compare modeled value per share with the price move", key=token+"-equity"):
        return
    try:
        records, _ = capital.history(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Check the private common-equity history. Enterprise value comparisons remain available.")
        return
    eligible, holds = {}, []
    for key, item in filed.items():
        row, issue = resolve(key, item, moves[key], records, context["checks"].get(key) or {})
        if issue:
            holds.append((key[0], issue))
        else:
            eligible[key] = row
    if holds:
        st.html(view._wrap(view._table("Per-share comparisons withheld", ("Holding", "Reason"), holds)))
    if not eligible:
        return
    st.caption("These are the latest owner assumptions saved before each lock on its exact model. Check the cash, "
               "claims and company share count. Your position quantity is never used as the company share count.")
    for key, row in eligible.items():
        r, move = row.record, moves[key]
        st.text(f"{key[0]} · Capital saved {r.saved_at} · {r.basis}\n"
                f"Extra assets {_money(r.assets)} · Claims {_money(r.claims)} · Common shares {int(r.shares):,}\n"
                f"Closes · {move.start} {_money(str(move.opening))} → {move.end} {_money(str(move.closing))}",
                width="stretch")
    scope = _scope(token, eligible, tuple((moves[k], context["checks"][k]["last_split"],
                                         filed[k].entry.saved_at) for k in eligible))
    if not st.checkbox(REVIEW, key=scope+"-ok"):
        return
    held = st.slider("Share of the sales difference carried beyond year one (%)", 0, 100, 50, key=scope+"-share")
    rows = []
    for key, row in eligible.items():
        change = row.change(Fraction(held, 100))
        rows.append((key[0], _money(row.opening), _money(row.temporary, True), _money(row.lasting, True),
                     _money(row.price_change, True), row.crossing, _money(change, True),
                     _money(change-row.price_change, True), _percent(change/row.opening)))
    fields = ("Stock", "Model at lock", "Year one only", "Lasting", "Price change", "Matching persistence",
              f"Change at {held}%", "Change in model minus price gap", "Model change")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Dollar amounts are per common share. Matching persistence solves for the portion carried forward "
               "that would equal the observed price change. Above or below both means neither endpoint brackets "
               "that move. A positive gap change means model value rose more or fell less than price. "
               "The calculation holds capital and all other model inputs fixed and cannot identify market expectations.")
