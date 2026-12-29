"""Score an annual DCF revision against updating only the newly public quarterly amounts."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_fundamentals import quarter_sources


@dataclass(frozen=True)
class Replay:
    before: Decimal
    revised: Decimal
    actual: Decimal
    already_public: Decimal
    observations: tuple

    @property
    def surprise(self):
        return sum(actual-Decimal(estimate.usd) for _, actual, estimate in self.observations)

    @property
    def updated(self):
        return self.before+self.surprise

    @property
    def adjustment(self):
        return self.revised-self.updated

    @property
    def saved(self):
        return abs(self.updated-self.actual)-abs(self.revised-self.actual)


def replay(issuer, item, first, last, saves, inventory, now, entries):
    """Require a consecutive prefix from fiscal start and exactly one prior lock per new 10-Q."""
    key = issuer.ticker, issuer.sec_cik
    early, late = _utc_timestamp(first.saved), _utc_timestamp(last.saved)
    start, end = item.old["period_end"], item.current["period_end"]
    definition = item.progress.definition
    if (not definition or definition[0] != "us-gaap" or not early < late <= now or not saves
            or late.date() >= _iso_date(end)):
        raise ValueError("Check the two DCF dates and the annual revenue definition.")
    if any(g["form"] in ("10-Q", "10-Q/A") and (not g.get("period_end") or start < g["period_end"] < end)
           for g in inventory.get("metadata_gaps", ())):
        raise ValueError("Incomplete quarterly filing history for this year.")
    basis = definition[1]
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    known, observations = Decimal(0), []
    previous = None
    expected_start = _iso_date(start) + timedelta(days=1)
    count = 0
    for day in sorted({r["period_end"] for r in inventory["periods"]["quarterly"] if start < r["period_end"] < end}):
        anchor = original_period_filing(inventory, day)
        if not anchor or anchor["form"] != "10-Q":
            raise ValueError("A quarterly filing has changed or is ambiguous.")
        accepted = _utc_timestamp(anchor["accepted_at"])
        if accepted == early or accepted == late or (previous and accepted <= previous):
            raise ValueError("Cannot establish the order of model saves and quarterly results.")
        previous = accepted
        if accepted > late:
            continue
        q, issue = forecasts._direct_quarter(issuer, source, inventory, now, day)
        fact = q and q.period.facts.get("revenue")
        if (issue or not fact or q.identity != key or q.accepted_at != accepted or q.period.end != day
                or q.period.accession != anchor["accession"] or q.period.source_url != anchor["source_url"]
                or q.period.start != str(expected_start) or not 70 <= (_iso_date(day)-expected_start).days <= 105
                or q.period.currency != "USD" or q.period.form != "10-Q" or fact.definition != definition
                or basis in q.conflicts or q.figures.get(basis) != Decimal(str(fact.value)) or q.figures[basis] < 0):
            raise ValueError("Check consecutive quarterly sales on the same basis as the two annual filings.")
        count += 1
        expected_start = _iso_date(day)+timedelta(days=1)
        amount = q.figures[basis]
        if accepted < early:
            known += amount
            continue
        locks = [r for r in entries if q.matches(r) and r.basis == basis and _utc_timestamp(r.saved_at) < early]
        if len(locks) != 1 or Decimal(locks[0].usd) < 0:
            raise ValueError(f"Need one matching nonnegative forecast for {day} locked before the first DCF.")
        observations.append((q, amount, locks[0]))
    if not observations:
        raise ValueError("No verified quarterly result became public between these models.")
    remaining = (_iso_date(end)-expected_start).days+1
    if not 1 <= count <= 3 or not 71*(4-count) <= remaining <= 106*(4-count):
        raise ValueError("The covered quarters do not fit the annual period.")
    result = Replay(first.amount, last.amount, item.progress.current_usd, known, tuple(observations))
    filed = known+sum(value for _, value, _ in observations)
    if min(result.actual, result.revised, result.updated) < filed:
        raise ValueError("At least one comparison would imply negative remaining sales. Check annual and interim bases.")
    return result


def render(st, issuer, item, series, root, now, saves, inventory, token):
    try:
        entries = forecasts.expectations(root)[0]
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify your quarterly forecasts.")
        return
    try:
        result = replay(issuer, item, series[0], series[-1], saves, inventory, now, entries)
    except ValueError as exc:
        st.caption(str(exc))
        return
    rows = []
    for q, amount, entry in result.observations:
        rows.append((entry.end, entry.saved_at, q.accepted_at.isoformat(), view.money(Decimal(entry.usd)),
                     view.money(amount), view.money(amount-Decimal(entry.usd), signed=True)))
    fields = ("Quarter", "Locked UTC", "Accepted UTC", "Forecast", "Filed", "Difference")
    st.html(view._wrap(view._table("Quarterly results between my DCF saves", fields, rows)))
    rows = []
    previous = None
    for label, estimate in (("First model", result.before), ("Update filed quarters only", result.updated),
                            ("Last model", result.revised)):
        error = abs(estimate-result.actual)
        rows.append((label, view.money(estimate), view.money(error),
                     view.money(previous-error, signed=True) if previous is not None else "—"))
        previous = error
    fields = ("Annual sales path", "Estimate", "Absolute error", "Error saved at this step")
    st.html(view._wrap(view._table("What did changing the rest of the year add?", fields, rows)))
    st.text(f"Already public before first save · {view.money(result.already_public)}\n"
            f"New quarterly surprises · {view.money(result.surprise, signed=True)}\n"
            f"Additional change to remaining sales · {view.money(result.adjustment, signed=True)}\n"
            f"Year-end error saved by that additional change · {view.money(result.saved, signed=True)}", width="stretch")
    st.caption("The middle row assumes the first model included each earlier quarterly forecast. It replaces only "
               "those forecasts with reported amounts. This benchmark cannot show which information you actually "
               "used. Negative error saved means the extra change moved farther from reported annual sales.")
    for q, _, _ in result.observations:
        st.link_button(f"Verify intervening 10-Q · {q.period.end}", q.period.source_url,
                       key=_scope(token, q.period.accession))
