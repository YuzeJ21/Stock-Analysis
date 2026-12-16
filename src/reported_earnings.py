"""Dated, personal SEC earnings observations, independent of valuation or consensus."""

from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape
import math

from src.company_sec_online_preview import _finite_direct_number, _iso_date, _utc_timestamp
from src.online_filing_context import RIGHTS, _FIELDS, _cik
from src.verified_workbench_evidence import _private_evidence_available, _verified_periods


_UNITS = {"diluted_eps": "USD/shares", "net_income": "USD"}
_FORMS = {"annual": ("10-K", "10-K/A"), "quarterly": ("10-Q", "10-Q/A")}
_PERIOD = ("period_start", "period_end", "accession", "form", "filed")


def _direct_field(facts, name, period, kind, observed):
    """Select one exact duration and filing. Never substitute YTD or a conflicting revision."""
    matches = set()
    for concept in _FIELDS[name]["us-gaap"]:
        units = facts.get(concept, {}).get("units", {})
        for unit, rows in units.items():
            if len(rows) > 10000:
                return None
            for row in rows:
                if row.get("end") != period["period_end"]:
                    continue
                filed = _iso_date(row.get("filed"))
                if filed and (filed > observed.date() or row["filed"] < period["filed"]):
                    continue
                start = _iso_date(row.get("start"))
                if not start or not filed:
                    return None
                days = (_iso_date(row["end"]) - start).days
                if (kind == "annual" and days < 300) or (kind == "quarterly" and days > 105):
                    continue
                if (row["start"] != period["period_start"] or row.get("accn") != period["accession"]
                        or row.get("form") != period["form"] or row["filed"] != period["filed"]
                        or unit != _UNITS[name] or not _finite_direct_number(row.get("val"))):
                    return None
                matches.add((concept, row["val"]))
    if len(matches) != 1:
        return None
    concept, value = matches.pop()
    return dict(concept=concept, value=value, unit=_UNITS[name], taxonomy="us-gaap")


def extract_reported_earnings(view, receipt):
    """Use the same validated Companyfacts response as the direct revenue histories."""
    if not _private_evidence_available() or not receipt or receipt.get("status") != "ready":
        return {}
    identity = view.get("companyfacts_identity", {})
    payload = receipt.get("payload")
    if (not isinstance(payload, Mapping) or not identity.get("sec_cik")
            or _cik(payload.get("cik")) != identity.get("sec_cik")
            or any(identity.get(k) != receipt.get(k) for k in ("source_url", "payload_sha256", "observed_at"))):
        return {}
    observed = _utc_timestamp(receipt.get("observed_at"))
    if not observed:
        return {}
    output = {}
    for kind, forms in _FORMS.items():
        for row in view.get(kind + "_history", {}).get("periods", []):
            if row["status"] != "available" or row.get("form") not in forms:
                continue
            # The history producer already checked the shape of the raw fact catalog.
            fields = {name: value for name in _UNITS
                      if (value := _direct_field(payload["facts"].get("us-gaap", {}), name, row, kind, observed))}
            if fields:
                output[kind + ":" + row["period_end"]] = dict(
                    **{key: row[key] for key in _PERIOD}, fields=fields,
                    ticker=identity["ticker"], sec_cik=identity["sec_cik"], source_ref=identity["source_url"],
                    payload_sha256=identity["payload_sha256"], observed_at=identity["observed_at"], rights_status=RIGHTS,
                )
    return output


def _qualified_fields(row, period, receipt, ticker, cik):
    if (not isinstance(row, Mapping) or row.get("rights_status") != RIGHTS
            or row.get("ticker") != ticker or row.get("sec_cik") != cik
            or any(row.get(key) != period[key] for key in _PERIOD)
            or row.get("source_ref") != receipt["source_url"]
            or row.get("payload_sha256") != receipt["payload_sha256"]
            or row.get("observed_at") != receipt["observed_at"]
            or not isinstance(row.get("fields"), Mapping)):
        return {}
    result = {}
    for name, unit in _UNITS.items():
        field = row["fields"].get(name)
        if (isinstance(field, Mapping) and set(field) == {"value", "concept", "unit", "taxonomy"}
                and field["unit"] == unit and field["taxonomy"] == "us-gaap"
                and field["concept"] in _FIELDS[name]["us-gaap"] and _finite_direct_number(field["value"])):
            result[name] = dict(field)
    return result


def attach_reported_earnings(trend, candidates, identity, annual_components):
    """Revalidate private cached observations against corroborated trend periods."""
    if not isinstance(candidates, Mapping) or not candidates or not _private_evidence_available():
        return
    output = {}
    for period in trend["periods"]:
        kind = period["kind"]
        revenue = period["fields"].get("revenue", {})
        if (period["status"] != "available" or period["filing_status"] != "corroborated"
                or period["form"] not in _FORMS.get(kind, ()) or period["currency"] != "USD"
                or revenue.get("taxonomy") != "us-gaap" or revenue.get("source_ref") != identity["source_url"]):
            continue
        key = kind + ":" + period["period_end"]
        row = candidates.get(key)
        fields = _qualified_fields(row, period, identity, identity["ticker"], identity["sec_cik"])
        if kind == "annual" and period["current"]:
            # Honor independent latest-year holds, including annual context and currency conflicts.
            verified = annual_components.get("fields", {})
            fields = {name: field for name, field in fields.items()
                      if all(verified.get(name, {}).get(k) == v for k, v in field.items())
                      and all(verified[name].get(k) == period[k] for k in _PERIOD)}
        if fields:
            output[key] = dict(**{k: row[k] for k in (*_PERIOD, "ticker", "sec_cik", "source_ref",
                                                     "payload_sha256", "observed_at", "rights_status")}, fields=fields)
    if output:
        trend["reported_earnings"] = output


def _amount(value):
    return f"{value:,}" if value is not None else "—"


def _net_margin(period, fields):
    revenue = period.facts["revenue"].value
    income = fields.get("net_income", {}).get("value")
    if income is None or revenue <= 0:
        return None
    value = income / revenue
    return value if math.isfinite(value * 100) else None


def _adjacent_quarters(earlier, later):
    # Both direct durations have already passed the filing verifier's quarter bounds.
    a, b, c, d = map(date.fromisoformat, (earlier.start, earlier.end, later.start, later.end))
    return (earlier.kind == later.kind == "quarterly" and earlier.currency == later.currency
            and (c - b).days == 1 and abs((d - c).days - (b - a).days) <= 14)


def _matching_income(period, fields, rows, interval):
    if "net_income" not in fields:
        return None
    matches = [(prior, values) for prior, values in rows if interval(prior, period)]
    if len(matches) != 1:
        return None
    prior, values = matches[0]
    if values.get("net_income", {}).get("concept") == fields["net_income"]["concept"]:
        return prior, values
    return None


def _margin_change(period, margin, year):
    if margin is None or year is None:
        return "—"
    prior, values = year
    earlier = _net_margin(prior, values)
    if earlier is None or prior.facts["revenue"].definition != period.facts["revenue"].definition:
        return "—"
    change = (margin - earlier) * 100
    return f"{change:+.2f} pp" if math.isfinite(change) else "—"


def _income_changes(income, quarter, year):
    changes = []
    for label, match in (("QoQ", quarter), ("YoY", year)):
        if match is None:
            continue
        prior, values = match
        delta = Decimal(str(income)) - Decimal(str(values["net_income"]["value"]))
        amount = f"{delta:+,f}" if delta else "0"
        changes.append(f'{label} {amount} vs <a href="{escape(prior.source_url, quote=True)}" '
                       f'target="_blank" rel="noopener noreferrer">{prior.end}</a>')
    return "<br>".join(changes) or "—"


def _table(rows, title):
    from src.company_operating_metrics import _same_year_interval

    if not rows:
        return ""
    result = [f'<div style="overflow-x:auto"><table><caption>{title} · USD</caption><thead><tr>'
              '<th scope="col">Period end</th><th scope="col">Revenue</th><th scope="col">Net income</th>'
              '<th scope="col">Net margin</th><th scope="col">Margin YoY</th>'
              '<th scope="col">Diluted EPS</th><th scope="col">Net income change</th>'
              '<th scope="col">Filed</th>'
              '</tr></thead><tbody>']
    for period, fields in rows:
        revenue = period.facts["revenue"].value
        income = fields.get("net_income", {}).get("value")
        eps = fields.get("diluted_eps", {}).get("value")
        quarter = _matching_income(period, fields, rows, _adjacent_quarters) if period.kind == "quarterly" else None
        year = _matching_income(period, fields, rows, _same_year_interval)
        margin = _net_margin(period, fields)
        margin_text = f"{margin:.2%}" if margin is not None else "—"
        result.append(f'<tr><th scope="row">{period.end}</th><td>{_amount(revenue)}</td>'
                      f'<td>{_amount(income)}</td><td>{margin_text}</td>'
                      f'<td>{_margin_change(period, margin, year)}</td><td>{_amount(eps)}</td>'
                      f'<td>{_income_changes(income, quarter, year)}</td>'
                      f'<td><a href="{escape(period.source_url, quote=True)}" target="_blank" '
                      f'rel="noopener noreferrer">{period.form} · {period.filed}</a></td></tr>')
    return "".join(result) + "</tbody></table></div>"


def reported_earnings_html(context, *, as_of=None):
    if not _private_evidence_available():
        return ""
    observations = (context.get("business_trend") or {}).get("reported_earnings")
    if not observations or not isinstance(observations, Mapping):
        return ""
    periods = _verified_periods(context, as_of=as_of or datetime.now(timezone.utc), current_only=False)
    if not periods:
        return ""
    receipts = [r for r in context["source_receipts"] if isinstance(r, Mapping)
                and r.get("source") == "companyfacts_identity"]
    if len(receipts) != 1:
        return ""
    tables = []
    for kind, label in (("quarterly", "Direct quarters"), ("annual", "Fiscal years")):
        rows = []
        for period in periods:
            if (period.kind != kind or period.currency != "USD" or period.form not in _FORMS[kind]
                    or "revenue" not in period.facts or period.facts["revenue"].definition[0] != "us-gaap"):
                continue
            ref = dict(period_start=period.start, period_end=period.end, filed=period.filed,
                       accession=period.accession, form=period.form)
            candidate = observations.get(kind + ":" + period.end)
            fields = _qualified_fields(candidate, ref, receipts[0], context["ticker"], context["sec_cik"])
            rows.append((period, fields))
        if any(fields for _, fields in rows):
            tables.append(_table(rows, label))
    if tables:
        # The period verifier above already rechecked the inventory and SEC URLs.
        reports = [event["anchor"] for event in context["filing_inventory"]["review_triggers"]
                   if event["trigger_type"] == "reported_earnings_filing"
                   and event["anchor"]["form"] in ("8-K", "8-K/A")]
        if reports:
            links = [f'<a href="{escape(report["source_url"], quote=True)}" target="_blank" '
                     f'rel="noopener noreferrer">{report["form"]} filed {report["filed"]}</a>'
                     for report in sorted(reports, key=lambda r: r["accepted_at"], reverse=True)[:4]]
            tables.append('<p>Recent results filings · ' + ' · '.join(links) + '</p>')
    return "".join(tables)


def render_reported_earnings(st, context):
    html = reported_earnings_html(context)
    if html:
        with st.expander("Reported earnings · filing history", expanded=False):
            st.caption("US GAAP results as presented in each linked filing. Later filings can revise prior periods.")
            st.markdown(html, unsafe_allow_html=True)
            st.caption("Net income changes show USD differences from the previous direct quarter (QoQ) or the same "
                       "period a year earlier (YoY). Net margin = net income ÷ positive revenue. "
                       "Margin changes use percentage points. "
                       "Dashes mark unavailable or incompatible figures. "
                       "Diluted EPS is in USD per share. Split comparability is unverified. "
                       "Surprises require estimates captured before the announcement.")
