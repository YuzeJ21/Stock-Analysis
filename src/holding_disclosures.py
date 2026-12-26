"""Optional, transcribed issuer disclosures for offline review only.

This is an independent source notebook. It cannot satisfy Workbench receipt,
listing, historical series, peer, or scenario requirements.
"""
from datetime import date
from decimal import Decimal
import re
from urllib.parse import unquote, urlsplit

from src.holdings_profile import positions_enabled
from src.private_research_preferences import read_private_preferences
from src.verified_workbench_evidence import accession_counts


def _day(raw, today):
    if not isinstance(raw, str) or len(raw) != 10:
        raise ValueError("Missing disclosure date")
    item = date.fromisoformat(raw)
    if item.isoformat() != raw or item > today:
        raise ValueError("Invalid disclosure date")
    return item


def _number(value, *, minimum=-1e12):
    if type(value) not in (float, int) or not minimum <= value <= 1e12:
        raise ValueError("Invalid disclosed amount")
    return Decimal(str(value))


def _label(value, limit=320):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError("Invalid disclosure label")
    return value


def _source(value, issuer):
    url = urlsplit(_label(value, 600))
    if (url.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", url.netloc)
            or value != value.strip() or any(p in {".", ".."} for p in unquote(url.path).split("/"))
            or "\\" in unquote(url.path)
            or "\\" in value or any(c in value for c in '<>"\' ')):
        raise ValueError("Use a public HTTPS source")
    if url.hostname in {"sec.gov", "www.sec.gov"} and not re.fullmatch(
            rf"/Archives/edgar/data/{int(issuer.sec_cik)}/[0-9]{{18}}/[a-zA-Z0-9_.-]+", url.path):
        raise ValueError("SEC link does not match this issuer")
    return value


def original_period_filing(inventory, end):
    """Return only a single unamended, uniquely identified filing for this period."""
    matches = [row for rows in inventory["periods"].values() for row in rows if row["period_end"] == end]
    if len(matches) != 1 or any(g["period_end"] == end for g in inventory.get("metadata_gaps", ())):
        return None
    row = matches[0]
    if row["form"] in ("10-Q", "10-K") and not row["amendment"] and accession_counts(inventory)[row["accession"]] == 1:
        return row
    return None


def disclosure_summary(issuer, packet, *, today, inventory=None, filing_unavailable=False):
    """Validate each issuer independently. All EPS and adjustments use diluted USD per share."""
    if (not isinstance(packet, dict) or packet.get("ticker") != issuer.ticker
            or packet.get("sec_cik") != issuer.sec_cik or packet.get("currency") != "USD"):
        raise ValueError("Different issuer or currency")
    quarters = packet["quarters"]
    if not isinstance(quarters, list) or not 1 <= len(quarters) <= 4:
        raise ValueError("Expected one to four quarterly observations")
    history = []
    for row in quarters:
        end = _day(row["end"], today)
        if history and not 77 <= (end - history[-1]["end"]).days <= 105:
            raise ValueError("Nonconsecutive quarters")
        effect = row.get("effect")
        history.append(dict(end=end, eps=_number(row["eps"]), source=_source(row["source"], issuer),
                            effect=_number(effect) if effect is not None else None,
                            reason=_label(row["reason"], 140) if effect is not None else ""))
    if len(history) == 4 and not 258 <= (history[-1]["end"] - history[0]["end"]).days <= 290:
        raise ValueError("Invalid four-quarter window")
    end = history[-1]["end"]
    prior_end = _day(packet["prior_end"], today)
    if not 350 <= (end - prior_end).days <= 380:
        raise ValueError("Invalid year-ago comparison")
    released = _day(packet["published"], today)
    if released < end:
        raise ValueError("Release predates period")
    revenue = _number(packet["revenue_m"], minimum=0)
    previous = _number(packet["prior_revenue_m"], minimum=0)
    income = packet.get("operating_income_m")
    margin = _number(income) / revenue * 100 if income is not None and revenue else None
    growth = (revenue / previous - 1) * 100 if previous else None
    basis = packet["basis"]
    if basis not in ("Revenue", "Net revenue"):
        raise ValueError("Unknown revenue basis")
    notes = packet["notes"]
    if not isinstance(notes, list) or not 1 <= len(notes) <= 8:
        raise ValueError("Invalid source notes")
    facts = []
    for item in notes:
        facts.append((_day(item["date"], today), _label(item["text"]), _source(item["source"], issuer)))
    # Never infer a zero adjustment from a missing tax effect.
    total = sum(row["eps"] for row in history) if len(history) == 4 else None
    adjusted = None
    if total is not None and all(row["effect"] is not None for row in history):
        adjusted = total - sum(row["effect"] for row in history)
    latest = history[-1]
    adjusted_q = latest["eps"] - latest["effect"] if latest["effect"] is not None else None
    quote = packet.get("quote")
    close = close_day = link = None
    if quote is not None:
        close_day = _day(quote["date"], today)
        close = _number(quote["close"], minimum=0)
        link = _source(quote["source"], issuer)
        if (link != f"https://stockanalysis.com/stocks/{issuer.ticker.lower()}/history/"
                or close_day < released or close <= 0):
            raise ValueError("Check the independent price citation")
    accession = packet.get("accession")
    if not isinstance(accession, str) or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession):
        raise ValueError("Invalid filing accession")
    status = "Independent transcription · SEC period not checked"
    if filing_unavailable:
        status = "Historical transcription · saved filing evidence could not be verified · multiples withheld"
        close = None
    elif inventory:
        if inventory.get("sec_cik") != issuer.sec_cik or inventory.get("ticker") != issuer.ticker:
            raise ValueError("Wrong filing inventory")
        latest_filings = inventory.get("latest") or {}
        current = latest_filings.get("quarterly") or {}
        # Tied filings leave latest.annual empty. Their reporting periods still limit this quarter.
        annual = latest_filings.get("annual")
        annuals = (annual,) if annual else inventory.get("periods", {}).get("annual", ())
        if (current.get("period_end") != end.isoformat() or current.get("form") != "10-Q"
                or current.get("amendment") or current.get("accession") != accession
                or ("periods" in inventory and original_period_filing(inventory, end.isoformat()) != current)
                or any(_day(row.get("period_end"), today) >= end for row in annuals)):
            status = "Historical transcription · latest SEC period or filing does not match · multiples withheld"
            close = None
        else:
            status = "Independent transcription · period and accession match the saved SEC check"
    issuer_adjusted = packet.get("issuer_adjusted")
    return dict(end=end, prior_end=prior_end, accession=accession, released=released, history=history,
                revenue=revenue, prior_revenue=previous, growth=growth,
                issuer_adjusted=_number(issuer_adjusted) if issuer_adjusted is not None else None,
                margin=margin, basis=basis, eps=latest["eps"], prior_eps=_number(packet["prior_eps"]),
                total=total, adjusted=adjusted, adjusted_q=adjusted_q, status=status, facts=facts,
                question=_label(packet["question"]), close=close, close_day=close_day, quote_source=link,
                pe=close / total if close and total and total > 0 else None,
                adjusted_pe=close / adjusted if close and adjusted and adjusted > 0 else None)


def _check_diluted_eps(issuer, summary, versions, inventory, today):
    """Only the latest save can corroborate EPS. An earlier conflict can still withhold a multiple."""
    from src.holdings_fundamentals import financial_periods
    from src.holdings_review import exact_usd

    anchor = original_period_filing(inventory, str(summary["end"]))
    if not anchor or anchor["form"] != "10-Q" or anchor["accession"] != summary["accession"]:
        return summary
    matched = False
    for index, snapshot in enumerate(versions):
        if index:
            # Skip expensive replays when an older save cannot contain a contradictory figure.
            trend = snapshot["context"].get("business_trend") or {}
            reported = (trend.get("reported_earnings") or {}).get("quarterly:" + anchor["period_end"]) or {}
            eps = (reported.get("fields") or {}).get("diluted_eps") or {}
            if reported.get("accession") != anchor["accession"] or type(eps.get("value")) not in (int, float):
                continue
            if Decimal(str(eps["value"])) == summary["eps"]:
                continue
        periods = financial_periods(issuer, snapshot, today=today, inventory=inventory)
        quarter = next((p for p in periods if p.kind == "quarterly" and p.form == "10-Q" and p.currency == "USD"
                        and p.end == anchor["period_end"] and p.accession == anchor["accession"]), None)
        if not quarter or quarter.diluted_eps is None:
            continue
        filed = Decimal(str(quarter.diluted_eps))
        if filed == summary["eps"]:
            if not index:
                matched = True
            continue
        if index:
            issue = "A verified 10-Q in an earlier save disagrees with transcribed diluted EPS · multiples withheld"
        else:
            issue = (f"Saved 10-Q diluted EPS {exact_usd(filed)} differs from transcribed {exact_usd(summary['eps'])}"
                     " · Check rounding and share basis · multiples withheld")
        return dict(summary, status=issue, pe=None, adjusted_pe=None, eps_conflict=True)
    if matched:
        return dict(summary, status=summary["status"] + " · Saved 10-Q diluted EPS matches")
    return summary


def load_disclosures(issuers, *, project_root, profile_key, today, inventories, unavailable=(), versions=None):
    if not positions_enabled(profile_key):
        return {}, ()
    try:
        packets = read_private_preferences(project_root, "holding_disclosures.json")
    except FileNotFoundError:
        return {}, ()
    except (ValueError, OSError):
        return {}, ("Private disclosures could not be read safely.",)
    summaries, warnings = {}, []
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        if issuer.sec_cik not in packets:
            continue
        try:
            inventory = inventories.get(key)
            summary = disclosure_summary(issuer, packets[issuer.sec_cik], today=today,
                                         inventory=inventory, filing_unavailable=key in unavailable)
            if key not in unavailable and inventory and versions and key in versions:
                summary = _check_diluted_eps(issuer, summary, versions[key], inventory, today)
            summaries[key] = summary
        except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError):
            warnings.append(f"{issuer.ticker} · Check the dates, amounts and identity in the private disclosures.")
    return summaries, tuple(warnings)
