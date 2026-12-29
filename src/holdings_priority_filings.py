"""Surface newly paired filing metadata before a private research review falls due."""
from dataclasses import dataclass

from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_daily_session import Question
from src.holdings_dashboard import _filing_status
from src.holdings_post_earnings import _checked_inventory


@dataclass(frozen=True)
class Reports:
    pair: tuple
    saved: str
    due: str
    form: str
    end: str
    sources: tuple
    interim: bool

    @property
    def title(self):
        return f"Compare new {self.form}s · {self.pair[0][0]} vs {self.pair[1][0]} · {self.end}"

    def matches(self, current):
        return bool(current and len(current) == 2 and all(
            (basis.key, basis.form, basis.end, basis.source, _utc_timestamp(basis.accepted))
            == (key, self.form, self.end, url, accepted)
            for basis, key, (url, accepted) in zip(current, self.pair, self.sources, strict=True)))

    def route(self, revision):
        return {"hp-section": "Financials", "hp-drivers": True, "hp-driver-question": "All operating notes",
                "hp-priority-focus": (revision, self.pair, self.saved, self)}

    def reading(self, revision):
        reason = (f"Both companies filed after your decision. Check the figures and definitions before the "
                  f"{self.due} ET review.")
        if self.interim:
            reason += " These are interim reports. The annual question stays open."
        return Question.build(("watchlist", self.pair), self, self.title, reason, "Check paired filings",
                              holdings=(self.pair[1][0],), **self.route(revision))


def _latest(checked, basis, saved):
    if not checked:
        return None
    old = original_period_filing(checked, basis.end)
    if (not old or old["form"] != basis.form or old["source_url"] != basis.source
            or _utc_timestamp(old["accepted_at"]) != _utc_timestamp(basis.accepted)):
        return None
    latest = max((f for f in checked["latest"].values() if f), key=lambda f: f["period_end"], default=None)
    if (not latest or latest["period_end"] <= basis.end or _utc_timestamp(latest["accepted_at"]) <= saved
            or latest != original_period_filing(checked, latest["period_end"])
            or any((g.get("period_end") or "") > basis.end for g in checked.get("metadata_gaps", ()))):
        return None
    if latest["form"] != basis.form:
        anchor = checked["latest"]["annual"]
        if basis.form != "10-K" or latest["form"] != "10-Q" or anchor != old:
            return None
    return latest


def discover(upcoming, context, monitor, rows, updates):
    """Use only Monitor receipts. The watchlist statement loader runs after an explicit selection."""
    now = context["now"]
    wanted = {key for r in upcoming for key in r.pair}
    packets = {}
    for row in monitor:
        key = row.get("ticker"), row.get("sec_cik")
        if key in wanted:
            packet = row.get("_filing_inventory") if row.get("status") == "checked" else None
            packets[key] = None if key in packets else packet
    checked = {}
    for issuer, evidence, _ in rows:
        key = issuer.ticker, issuer.sec_cik
        if key not in wanted or issuer != evidence.issuer or key in context["incomplete"]:
            continue
        check = context["checks"].get(key, {})
        status = _filing_status(check, issuer, evidence, now, incomplete=False, update=updates.get(key))
        packet = packets.get(key, context["inventories"].get(key))
        checked[key] = _checked_inventory(issuer, packet, check, status, now)
    result = []
    for prior in upcoming:
        a, b = (_latest(checked.get(basis.key), basis, _utc_timestamp(prior.saved_at))
                for basis in (prior.candidate, prior.holding))
        if a and b and (a["form"], a["period_end"]) == (b["form"], b["period_end"]):
            sources = tuple((f["source_url"], _utc_timestamp(f["accepted_at"])) for f in (a, b))
            result.append(Reports(prior.pair, prior.saved_at, prior.due, a["form"], a["period_end"], sources,
                                  a["form"] != prior.candidate.form))
    return sorted(result, key=lambda cue: (cue.due, cue.pair))
