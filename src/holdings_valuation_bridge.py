"""Attribute a change in annual P/E only when both saved share bases can be reconciled."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from math import isclose

from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_fundamentals import filing_versions_retained
from src.online_company_prices import price_source_url
from src.online_filing_context import same_filing_metadata
from src.online_peer_valuation import _positive
from src.online_research_context_store import _timestamp
from src.verified_workbench_evidence import accession_counts


@dataclass(frozen=True)
class AnnualChange:
    reason: str = ""
    eps_growth: float | None = None
    price_effect: float | None = None
    earnings_effect: float | None = None
    total: float | None = None


def _retained(inventory, anchor, *, kind="annual"):
    rows = [r for r in inventory["periods"][kind] if r["period_end"] == anchor["period_end"]]
    return (len(rows) == 1 and same_filing_metadata(rows[0], anchor)
            and accession_counts(inventory)[anchor["accession"]] == 1
            and not any(g["period_end"] == anchor["period_end"] for g in inventory.get("metadata_gaps", ())))


def _ordinary_share(context, subject):
    source = context["peer_read_through"]["subject_source_context"]
    symbol = context["ticker"].replace(".", "-")
    return (subject["identity_basis"] == "vendor_filing_matched_to_independent_sec_metadata"
            and source["sec_cik"] == context["sec_cik"]
            and source["vendor_identity_observation"] == subject["vendor_filing"]
            and context["price_context"]["provider_symbol"] == symbol
            and subject["price_source_ref"] == price_source_url(symbol, subject["price_history_range"])
            and "selected_security_scope" not in subject and "selected_security_scope" not in source)


def _consistent_references(context, subject, anchor):
    source = context["peer_read_through"]["subject_source_context"]
    versions = source["annual_versions"]
    quote = source["close_date_observation"]
    symbol = context["ticker"].replace(".", "-")
    return (source["profile_source_ref"] == f"https://data.sec.gov/submissions/CIK{context['sec_cik']}.json"
            and isinstance(versions, list) and len(versions) == 1
            and all(versions[0][k] == anchor[k] for k in ("accession", "form", "period_end", "filed"))
            and versions[0]["source_ref"] == anchor["source_url"]
            and _utc_timestamp(versions[0]["accepted_at"]) == _utc_timestamp(anchor["accepted_at"])
            and quote["quote_day"] == quote["close_day"] == subject["price_date"]
            and quote["close_source_ref"] == subject["price_source_ref"]
            and quote["quote_source_ref"] == f"https://finance.yahoo.com/quote/{symbol}/")


def _dated(context, subject, anchor):
    accepted = _utc_timestamp(anchor["accepted_at"])
    observed = _utc_timestamp(context["observed_at"])
    close = _iso_date(subject["price_date"])
    captures = [_utc_timestamp(subject[key]) for key in ("price_observed_at", "vendor_observed_at")]
    # The saved rows retain a day, not a reliable intraday order for filing and close.
    return (accepted.date() < close and accepted <= _utc_timestamp(subject["observed_at"]) <= observed
            and accepted <= _utc_timestamp(context["peer_read_through"]["subject_source_context"]["profile_observed_at"]) <= observed
            and all(close <= captured.date() and captured <= observed for captured in captures))


def _comparative_conflict(subject, other):
    first, second = (s.get("earnings_context") for s in (subject, other))
    return (all(isinstance(proof, dict) and proof.get("status") == "supported" for proof in (first, second))
            and any(first.get(k) != second.get(k) for k in ("prior_period_start", "prior_period_end", "prior_eps")))


def monitor_closes(issuer, check, today):
    """Use the original prices only to challenge saves, never to supply an observation."""
    from src.holdings_analytics import checked_session_prices

    if not check:
        return {}
    now = min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
    day = check.get("close_date")
    historical = _iso_date(day) if check.get("price_status") == "stale" else None
    _, issue = checked_session_prices(issuer, check, day, now, historical_day=historical)
    # The analytics series can round near-cent noise. The saved valuation uses the original quote.
    return {} if issue else dict(check["closes"])


def monitor_price_conflict(subject, prices):
    date = subject["price_date"]
    if prices and date in prices and prices[date] != subject["price"]:
        return f"Monitor and the saved close disagree on {date}. Verify both prices."
    return ""


def monitor_split_conflict(left, right, check):
    """A split can predate the newer quote window. Ignore events after both historical closes."""
    split = _iso_date((check or {}).get("last_split"))
    if split and _iso_date(left["period_end"]) < split <= _iso_date(right["price_date"]):
        return f"Monitor records a split on {split} after the earlier EPS. Check the per-share basis."
    return ""


def closing_price_conflict(subject, context):
    """A rounded quote can be adequate for inspection yet reverse the sign of a comparison."""
    if context["price_context"]["close"] != subject["price"]:
        return f"Conflicting closing prices for {subject['price_date']}. Check the saved versions."
    return ""


def annual_pair_conflict(before, after, points):
    """Check both selected observations against the other verified saves for this issuer."""
    left, right = (c["peer_read_through"]["subject"] for c in (before, after))
    prior, current = (c["filing_inventory"]["latest"]["annual"] for c in (before, after))
    if issue := closing_price_conflict(left, before) or closing_price_conflict(right, after):
        return issue
    same_year = left["period_end"] == right["period_end"]
    for subject, anchor, context in points:
        if context is before or context is after:
            continue
        if same_year and not left["price_date"] <= subject["price_date"] <= right["price_date"]:
            continue
        for selected, filing in ((left, prior), (right, current)):
            same_day = subject["price_date"] == selected["price_date"]
            if not same_day and subject["period_end"] != selected["period_end"]:
                continue
            if same_day and (issue := closing_price_conflict(subject, context)):
                return issue
            if (not same_filing_metadata(anchor, filing) or subject["eps"] != selected["eps"]
                    or subject["period_start"] != selected["period_start"]
                    or (same_day and subject["price"] != selected["price"])):
                return "Conflicting annual figures or closing prices. Check the saved versions."
            if not same_eps_split_history(subject, selected):
                return f"Check split history across saves for {subject['price_date']}."
            if selected is right and not same_year and _comparative_conflict(right, subject):
                return "Saves of the later 10-K disagree on prior-year diluted EPS or fiscal dates."
    return ""


def _same_filing_growth(left, right):
    proof = right.get("earnings_context") or {}
    if (proof.get("status") != "supported" or proof.get("reason") != "same_filing_reported_eps_change"
            or proof.get("basis") != "same_annual_filing_reported_comparative_eps"
            or any(proof.get(k) != right[k] for k in ("accession", "form", "filed"))):
        return None
    for prefix, row in (("current_", right), ("prior_", left)):
        if not _positive(proof.get(prefix + "eps")) or any(
                proof.get(prefix + key) != row[key] for key in ("period_start", "period_end", "eps")):
            return None
    growth = right["eps"] / left["eps"] - 1
    if (abs(growth) <= 1e6 and type(proof.get("growth_fraction")) in (int, float)
            and isclose(growth, proof["growth_fraction"], abs_tol=1e-12)):
        return growth


def _covered(left, right):
    # Both checks must actually cover their own EPS date, with no day between the two windows.
    for row in (left, right):
        first = _iso_date(row["price_history_first_date"])
        if "last_split" not in row or first > _iso_date(row["period_end"]):
            return False
        if row["last_split"] is not None:
            split = _iso_date(row["last_split"])
            if not split or not first <= split <= _iso_date(left["period_end"]):
                return False
    return right["price_history_first_date"] <= left["price_date"]


def same_eps_split_history(left, right):
    """Two prices on one EPS basis require matching split evidence spanning the fiscal end."""
    try:
        return _covered(left, right) and left["last_split"] == right["last_split"]
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False


@dataclass(frozen=True)
class FixedPriceEPS:
    prior_end: str
    prior_eps: float
    growth: float
    prior_pe: float
    current_pe: float


def fixed_price_eps(points, inventory):
    """Use only the latest original 10-K's two EPS figures, never infer a prior quote."""
    if not points or not inventory:
        return None
    try:
        subject, annual, context = points[0]
        saved = context["filing_inventory"]
        if (annual["form"] != "10-K" or annual["amendment"]
                or not same_filing_metadata(inventory["latest"]["annual"], annual)
                or not _retained(saved, annual) or not _retained(inventory, annual)
                or not _ordinary_share(context, subject) or not _consistent_references(context, subject, annual)
                or not _dated(context, subject, annual) or not _covered(subject, subject)
                or subject["price"] != context["price_context"]["close"]):
            return None
        # A conflicting save or an earlier annual filing belongs in the two-save review.
        if any(not same_filing_metadata(anchor, annual) or other["eps"] != subject["eps"]
               or other["period_start"] != subject["period_start"]
               or not same_eps_split_history(other, subject) for other, anchor, _ in points[1:]):
            return None
        proof = subject["earnings_context"]
        if any(_comparative_conflict(subject, other) for other, _, _ in points[1:]):
            return None
        prior = {k: proof["prior_" + k] for k in ("eps", "period_start", "period_end")}
        end = _iso_date(prior["period_end"])
        if (not 350 <= (end - _iso_date(prior["period_start"])).days <= 380
                or end + timedelta(days=1) != _iso_date(subject["period_start"])
                or not filing_versions_retained(saved, inventory, "annual", prior["period_end"], annual["accession"])):
            return None
        growth = _same_filing_growth(prior, subject)
        if growth is None:
            return None
        prior_pe, current_pe = (subject["price"] / row["eps"] for row in (prior, subject))
        if not all(_positive(n) and n <= 1e6 for n in (prior_pe, current_pe)):
            return None
        return FixedPriceEPS(prior["period_end"], prior["eps"], growth, prior_pe, current_pe)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None


def saved_before_acceptance(snapshot, accepted):
    """A later save of an earlier observation cannot establish pre-filing research."""
    try:
        return _timestamp(snapshot["context"]["observed_at"]) <= _timestamp(snapshot["saved_at"]) < accepted
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def compare_saved_annual_pe(before, after, inventory):
    change = compare_annual_pe(before["context"], after["context"], inventory)
    if change.reason:
        return change
    annual = after["context"]["filing_inventory"]["latest"]["annual"]
    if not saved_before_acceptance(before, _utc_timestamp(annual["accepted_at"])):
        return AnnualChange("The earlier research must be saved before SEC acceptance of the new 10-K.")
    return change


def compare_annual_pe(before, after, inventory):
    """Called after valuation_row has verified each individual multiple in the same issuer scope."""
    try:
        left, right = (c["peer_read_through"]["subject"] for c in (before, after))
        earlier, later = (c["filing_inventory"] for c in (before, after))
        old, new = (i["latest"]["annual"] for i in (earlier, later))
        if (_iso_date(left["period_end"]) + timedelta(days=1) != _iso_date(right["period_start"])
                or old["form"] != "10-K" or new["form"] != "10-K"):
            return AnnualChange("Use adjacent fiscal years with two original 10-K filings.")
        checks = [later]
        if inventory and _utc_timestamp(inventory["observed_at"]) >= _utc_timestamp(later["observed_at"]):
            checks.append(inventory)
        if (not _retained(earlier, old)
                or not all(_retained(packet, anchor) for packet in checks for anchor in (old, new))):
            return AnnualChange("An annual filing changed, was amended or could not be verified in the later check.")
        if (not left["price_date"] < right["filed"] < right["price_date"]
                or _utc_timestamp(before["observed_at"]) >= _utc_timestamp(new["accepted_at"])
                or not _dated(before, left, old) or not _dated(after, right, new)):
            return AnnualChange("The two closes and observations must fall on opposite sides of the new filing.")
        if not _ordinary_share(before, left) or not _ordinary_share(after, right):
            return AnnualChange("The same ordinary share class could not be verified for both closes.")
        if not _consistent_references(before, left, old) or not _consistent_references(after, right, new):
            return AnnualChange("Check the annual filing and closing quote references in both saves.")
        growth = _same_filing_growth(left, right)
        if growth is None:
            return AnnualChange("The later 10-K must repeat the earlier fiscal dates and diluted EPS exactly.")
        if not _covered(left, right):
            return AnnualChange("Check for a split or missing split coverage between the two saves.", growth)
        # Hold the earlier denominator constant for the first step, then use the later denominator.
        middle = right["price"] / left["eps"]
        if not _positive(middle) or middle > 1e6:
            return AnnualChange("The intermediate P/E exceeds the supported range.", growth)
        return AnnualChange(eps_growth=growth, price_effect=middle - left["multiple"],
                            earnings_effect=right["multiple"] - middle, total=right["multiple"] - left["multiple"])
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return AnnualChange("The saved price and filing evidence could not be reconciled.")
