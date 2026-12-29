"""Read-only filing comparison for the owner's exact tracked holdings."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, time, timezone
from functools import cached_property
from html import escape
from math import isfinite
from urllib.parse import urlencode

from src.company_operating_metrics import _metrics, _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_cash_quality import CashBridge, EarlierCash, cash_bridge
from src.online_filing_context import same_filing_metadata, validated_filing_inventory
from src.online_research_context_store import _timestamp, _validate_snapshot
from src.personal_research_list import _workbench_query
from src.reported_earnings import _qualified_fields, attach_reported_earnings
from src.sec_operating_drivers_ui import _topics
from src.verified_workbench_evidence import _private_evidence_available, _verified_periods, accession_counts


@dataclass(frozen=True)
class PriorOperations:
    accession: str
    revenue: float
    operating_income: float


@dataclass(frozen=True)
class HoldingPeriod:
    kind: str
    start: str
    end: str
    currency: str
    form: str
    accession: str
    source_url: str
    filed: str
    observed_at: str
    revenue: float | None
    revenue_label: str
    revenue_yoy_pct: float | None
    prior_end: str | None
    prior_source: str | None
    operating_income: float | None
    operating_margin_pct: float | None
    cash_from_operations: float | None
    capital_expenditures: float | None
    cash_after_ppe: float | None
    net_income: float | None
    diluted_eps: float | None
    prior_issue: str = ""
    prior_operating_margin_pct: float | None = None
    cash_bridge: CashBridge | None = None
    prior_start: str | None = None
    prior_operations: PriorOperations | None = None

    @property
    def comparison_window(self):
        """Match both fiscal intervals before comparing changes across companies."""
        if self.prior_source and self.prior_start and self.prior_end:
            return self.form, self.start, self.end, self.prior_start, self.prior_end
        return None


def _earnings(context, period):
    receipts = [r for r in context["source_receipts"]
                if isinstance(r, Mapping) and r.get("source") == "companyfacts_identity"]
    observations = context["business_trend"].get("reported_earnings")
    if len(receipts) != 1 or not observations or "revenue" not in period.facts:
        return {}
    # Reuse the Workbench verifier, including the independent annual earnings holds.
    # Work on a separate list so replay never modifies a retained observation.
    identity = dict(receipts[0], ticker=context["ticker"], sec_cik=context["sec_cik"])
    trend = dict(periods=[p for p in context["business_trend"]["periods"]
                          if p.get("kind") == period.kind and p.get("period_start") == period.start
                          and p.get("period_end") == period.end and p.get("accession") == period.accession
                          and p.get("current") is True])
    if len(trend["periods"]) != 1:
        return {}
    attach_reported_earnings(trend, observations, identity, context.get("earnings_components") or {})
    key = period.kind + ":" + period.end
    return trend.get("reported_earnings", {}).get(key, {}).get("fields", {})


def _source_retained(period, saved, checked):
    """Recheck the filing that supplied a figure and the original period it describes."""
    return filing_versions_retained(saved, checked, period.kind, period.end, period.accession)


def _eps_sources(saves):
    """Skip expensive snapshot replay unless both kinds of evidence exist."""
    candidates = {}
    for save in saves:
        context = save.get("context") if isinstance(save, Mapping) else None
        if not isinstance(context, Mapping):
            continue
        trend = context.get("business_trend")
        peer = context.get("peer_read_through")
        amounts = isinstance(trend, Mapping) and bool(trend.get("reported_earnings"))
        comparison = isinstance(peer, Mapping) and peer.get("status") == "research_comparison"
        if amounts or comparison:
            candidates[id(save)] = save, amounts, comparison
    rows = candidates.values()
    return rows if any(a for _, a, _ in rows) and any(p for _, _, p in rows) else ()


def disputed_annual_eps(latest, retained, checked, cutoff):
    """Cross-check two independently qualified EPS sources without filling gaps from another save."""
    from src.holdings_valuation import _peer

    scope = {k: latest[k] for k in ("ticker", "sec_cik", "profile_key")}
    statements, multiples = {}, {}
    invalid = (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, RecursionError)
    for save, amounts, comparison in _eps_sources((latest, *retained)):
        try:
            context = save["context"]
            observed = _timestamp(context["observed_at"])
            if save is not latest:
                if not observed <= _timestamp(save["saved_at"]) <= cutoff:
                    continue
                _validate_snapshot(save, scope=scope)
            inventory = validated_filing_inventory(context["filing_inventory"], ticker=scope["ticker"],
                                                   expected_cik=scope["sec_cik"], as_of=observed)
            anchor = inventory["latest"]["annual"] if inventory else None
            if (not anchor or anchor["form"] != "10-K" or anchor["amendment"]
                    or not filing_versions_retained(inventory, checked, "annual", anchor["period_end"],
                                                    anchor["accession"])):
                continue
            key = anchor["period_end"], anchor["accession"]
        except invalid:
            continue
        if amounts:
            try:
                history = _verified_periods(context, as_of=observed, current_only=False)
                for period in _verified_periods(context, as_of=observed, current_only=True):
                    if (period.kind != "annual" or period.currency != "USD" or period.form != "10-K"
                            or (period.end, period.accession) != key or period.filed != anchor["filed"]
                            or period not in history):
                        continue
                    eps = _earnings(context, period).get("diluted_eps")
                    if eps and eps["concept"] == "EarningsPerShareDiluted":
                        statements.setdefault((*key, period.start), set()).add(eps["value"])
            except invalid:
                pass
        if comparison:
            try:
                if view := _peer(context, inventory):
                    subject = view["subject"]
                    multiples.setdefault((*key, subject["period_start"]), set()).add(subject["eps"])
            except invalid:
                pass
    return frozenset(k[:2] for k in statements.keys() & multiples.keys()
                     if len(statements[k] | multiples[k]) > 1)


def filing_versions_retained(saved, checked, kind, end, accession):
    """Keep a filing basis only when both verified inventories agree on the relevant versions."""
    if any(accession_counts(packet)[accession] != 1 for packet in (saved, checked)):
        return False
    if any(gap["period_end"] == end for packet in (saved, checked)
           for gap in packet.get("metadata_gaps", ())):
        return False

    def relevant(packet):
        return [r for r in packet["periods"][kind]
                if r["period_end"] == end or r["accession"] == accession]

    before, after = relevant(saved), relevant(checked)
    if any(r["amendment"] and r["accession"] != accession for r in after):
        return False
    return bool(before and len(before) == len(after)
                and all(same_filing_metadata(a, b) for a, b in zip(before, after, strict=True)))


def _quarter_fields(context, quarter):
    receipts = [item for item in context["source_receipts"] if isinstance(item, Mapping)
                and item.get("source") == "companyfacts_identity"]
    if len(receipts) != 1:
        return {}
    source = dict(period_start=quarter.start, period_end=quarter.end, filed=quarter.filed,
                  accession=quarter.accession, form=quarter.form)
    observations = context["business_trend"].get("reported_earnings") or {}
    return _qualified_fields(observations.get("quarterly:" + quarter.end), source, receipts[0],
                             context["ticker"], context["sec_cik"])


def _operating_disputes(period, other):
    """A different original 10-K may repeat a prior year. Compare only equivalent facts."""
    repeated = other.accession != period.accession
    changed = period.duration != other.duration or period.currency != other.currency
    if repeated and (changed or period.form != "10-K" or other.form != "10-K"):
        return set()
    conflicts = set()
    for name in period.facts.keys() & other.facts.keys():
        a, b = period.facts[name], other.facts[name]
        if repeated and a.definition != b.definition:
            continue
        if changed or a != b:
            conflicts.add(name)
    return conflicts


@dataclass(frozen=True)
class QuarterSources:
    """One render only. Older saves can invalidate the latest figures but never supply missing ones."""
    latest: dict
    retained: tuple

    @cached_property
    def observations(self):
        scope = {k: self.latest[k] for k in ("ticker", "sec_cik", "profile_key")}
        result = {}
        for save in self.retained:
            try:
                context = _validate_snapshot(save, scope=scope)["context"]
                observed, saved = _utc_timestamp(context["observed_at"]), _utc_timestamp(save["saved_at"])
                if not observed or not saved or observed > saved:
                    continue
                for period in _verified_periods(context, as_of=observed, current_only=False):
                    if period.form in ("10-Q", "10-Q/A", "10-K", "10-K/A"):
                        reader = _quarter_fields if period.kind == "quarterly" else _earnings
                        result.setdefault((period.kind, period.end), []).append(
                            (saved, period, context["filing_inventory"], reader(context, period)))
            except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
                continue
        return result

    def disputed(self, period, context, checked, cutoff):
        conflicts = set()
        reader = _quarter_fields if period.kind == "quarterly" else _earnings
        current = reader(context, period)
        for saved, other, inventory, earnings in self.observations.get((period.kind, period.end), ()):
            if saved > cutoff:
                continue
            # An independently verified copy can contradict the same quarterly accession
            # even if the current filing inventory points at a different document.
            same_quarter = (period.kind == "quarterly" and period.accession == other.accession
                            and period.form == other.form)
            if not _source_retained(other, inventory, checked) and not (
                    same_quarter and _source_retained(other, inventory, inventory)):
                continue
            conflicts.update(_operating_disputes(period, other))
            if other.accession != period.accession:
                continue
            for field in current.keys() & earnings.keys():
                if (other.start != period.start or other.currency != period.currency
                        or earnings[field] != current[field]):
                    conflicts.add(field)
        return frozenset(conflicts)


def quarter_sources(snapshots, versions):
    result = dict(snapshots)
    for key, latest in snapshots.items():
        retained = tuple(s for s in (versions or {}).get(key, ()) if s is not latest)
        if latest and retained:
            result[key] = QuarterSources(latest, retained)
    return result


def latest_snapshot(source):
    return source.latest if isinstance(source, QuarterSources) else source


def _without_disputes(period, conflicts):
    if not conflicts:
        return period
    return replace(period, facts={k: v for k, v in period.facts.items() if k not in conflicts})


def checked_history(source, checked, today, *, cutoff=None):
    """Use after the latest snapshot and current inventory have passed issuer validation."""
    context = latest_snapshot(source)["context"]
    history = _verified_periods(context, as_of=_utc_timestamp(context["observed_at"]), current_only=False)
    disputes = {}
    cutoff = cutoff or min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
    if isinstance(source, QuarterSources):
        for period in history:
            if held := source.disputed(period, context, checked, cutoff):
                # A single filing can also supply the comparative period a year earlier.
                disputes[period.end, period.accession] = held
        history = [_without_disputes(p, disputes.get((p.end, p.accession))) for p in history]
    if isinstance(context.get("business_trend"), Mapping) and context["business_trend"].get("reported_earnings"):
        retained = source.retained if isinstance(source, QuarterSources) else ()
        for key in disputed_annual_eps(latest_snapshot(source), retained, checked, cutoff):
            disputes[key] = disputes.get(key, frozenset()) | {"diluted_eps"}
    return history, disputes


def conflicting_facts(saves, checked, periods, cutoff, *, annual_comparatives=False, independent_copies=False):
    """Compare the same filed facts across retained observations, even those without peer prices."""
    scope = dict(profile_key="local", ticker=checked["ticker"], sec_cik=checked["sec_cik"])
    expected = {(p.kind, p.accession, p.end): p for p in periods}
    annual = {p.end: p for p in periods if annual_comparatives and p.form == "10-K"}
    conflicts = set()
    for save in saves:
        try:
            context = _validate_snapshot(save, scope=scope)["context"]
            observed = _timestamp(context["observed_at"])
            if not observed <= _timestamp(save["saved_at"]) <= cutoff:
                continue
            for other in _verified_periods(context, as_of=observed, current_only=False):
                target = expected.get((other.kind, other.accession, other.end))
                if not target and other.form == "10-K" and other.end in annual:
                    target = annual[other.end]
                if not target:
                    continue
                # Two copies of one annual filing can disagree on the primary document.
                # A separately verified copy can dispute a DCF input, never supply it.
                saved = context["filing_inventory"]
                same_filing = (independent_copies and other.kind == "annual" and other.accession == target.accession)
                if not _source_retained(other, saved, saved if same_filing else checked):
                    continue
                conflicts.update((target.end, name) for name in _operating_disputes(target, other))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, IndexError, RecursionError):
            continue
    return conflicts


def reconcile_period(period, snapshot, checked, history, now):
    """A disagreement in one component must not discard unrelated verified figures."""
    others = [s for s in history if s is not snapshot]
    if not others:
        return period, ""
    observed = _utc_timestamp(snapshot["observed_at"])
    ends = {period.end, period.prior_end}
    earlier = period.cash_bridge and period.cash_bridge.earlier
    if earlier:
        ends.add(earlier.end)
    matches = [p for p in _verified_periods(snapshot["context"], as_of=observed, current_only=False)
               if p.kind == period.kind and p.end in ends]
    conflicts = conflicting_facts(others, checked, matches, now)
    if (period.end, "revenue") in conflicts:
        return None, "Saved copies of the same filing contain conflicting revenue."
    if (period.prior_end, "revenue") in conflicts:
        period = replace(period, revenue_yoy_pct=None, prior_operating_margin_pct=None, prior_source=None,
                         prior_issue="Saved copies disagree about prior revenue.")
    if (period.end, "operating_income") in conflicts:
        period = replace(period, operating_income=None, operating_margin_pct=None, prior_operating_margin_pct=None,
                         prior_issue="Saved copies disagree about operating income.")
    elif (period.prior_end, "operating_income") in conflicts:
        period = replace(period, prior_operating_margin_pct=None,
                         prior_issue="Saved copies disagree about prior operating income.")
    if period.prior_operating_margin_pct is None:
        period = replace(period, prior_operations=None)
    if any(end in (period.end, period.prior_end) and field in ("revenue", "cash_from_operations", "capital_expenditures")
           for end, field in conflicts):
        period = replace(period, cash_bridge=None)
    elif earlier and (period.prior_operating_margin_pct is None or any(end == earlier.end for end, _ in conflicts)):
        period = replace(period, cash_bridge=replace(period.cash_bridge, earlier=None))
    return period, ""


def _earlier_cash(prior, previous, history, saved, checked):
    matches = [p for p in history if _same_year_interval(p, prior)]
    if len(matches) != 1 or not _source_retained(matches[0], saved, checked):
        return None
    older = matches[0]
    metrics = _metrics((older,))
    margin = metrics.get("operating_income_ratio")
    if not margin or margin.definitions != previous["operating_income_ratio"].definitions:
        return None
    bridge = cash_bridge(metrics, previous)
    if bridge:
        return EarlierCash(older.end, older.source_url, bridge.prior, margin.value)


def _period_row(context, period, history, checked, conflicts=()):
    earnings = {k: v for k, v in _earnings(context, period).items() if k not in conflicts}
    period = _without_disputes(period, conflicts)
    metrics = _metrics((period,))

    def value(key):
        return metrics[key].value if key in metrics else None

    matches = [p for p in history if _same_year_interval(p, period)]
    growth = prior_start = prior_end = prior_url = prior_margin = cash = operations = None
    prior_issue = ""
    if len(matches) == 1:
        prior = matches[0]
        old = prior.facts.get("revenue")
        current = period.facts.get("revenue")
        if not _source_retained(prior, context["filing_inventory"], checked):
            changes = (*checked["periods"][period.kind], *checked.get("metadata_gaps", ()))
            amended = any(r["period_end"] == prior.end and r["amendment"] for r in changes)
            prior_issue = "Prior filing amended." if amended else "Prior filing changed or incomplete."
        elif "revenue" in metrics and old and current and old.definition == current.definition and old.value > 0:
            change = 100 * (current.value / old.value - 1)
            if isfinite(change):
                growth, prior_start, prior_end, prior_url = change, prior.start, prior.end, prior.source_url
                margin = metrics.get("operating_income_ratio")
                previous = _metrics((prior,))
                cash = cash_bridge(previous, metrics)
                earlier = previous.get("operating_income_ratio")
                if (margin and earlier and earlier.definitions == margin.definitions
                        and isfinite(margin.value - earlier.value)):
                    prior_margin = earlier.value
                    operations = PriorOperations(prior.accession, old.value, previous["operating_income"].value)
                    if cash:
                        first = _earlier_cash(prior, previous, history, context["filing_inventory"], checked)
                        cash = replace(cash, earlier=first)
    return HoldingPeriod(
        period.kind, period.start, period.end, period.currency, period.form, period.accession,
        period.source_url, period.filed, period.observed_at, value("revenue"),
        metrics["revenue"].label if "revenue" in metrics else "Revenue", growth, prior_end, prior_url,
        value("operating_income"), value("operating_income_ratio"), value("cash_from_operations"),
        value("capital_expenditures"), value("cash_generation"), earnings.get("net_income", {}).get("value"),
        earnings.get("diluted_eps", {}).get("value"), prior_issue, prior_margin, cash, prior_start, operations,
    )


def _inventory(issuer, raw, cutoff):
    return validated_filing_inventory(raw, ticker=issuer.ticker, expected_cik=issuer.sec_cik,
                                      as_of=cutoff, allow_historical=True)


def _review(issuer, snapshot, profile_key, today, inventory):
    """Latest corroborated filing per kind at capture, never a fallback to an older period."""
    cutoff = min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
    checked = _inventory(issuer, inventory, cutoff)
    if inventory is not None and not checked:
        return (), None, "The supplied SEC filing check could not be verified. Refresh this company in Overview."
    if snapshot is None:
        return (), checked, "No saved Workbench statements."
    try:
        scope = dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, profile_key=profile_key)
        context = _validate_snapshot(latest_snapshot(snapshot), scope=scope)["context"]
        observed = _utc_timestamp(context["observed_at"])
        if observed is None or observed > cutoff:
            raise ValueError("Invalid observation")
        saved = _inventory(issuer, context.get("filing_inventory"), observed)
        if not saved:
            raise ValueError("Invalid filing evidence")
        if not checked or _utc_timestamp(checked["observed_at"]) < _utc_timestamp(saved["observed_at"]):
            checked = saved

        # Current-only here means latest at the time of capture, not current today.
        latest = _verified_periods(context, as_of=observed, current_only=True)
        history, disputes = checked_history(snapshot, checked, today, cutoff=cutoff)
        saved_counts = accession_counts(saved)
        checked_counts = accession_counts(checked)
        rows, holds = [], []
        for kind, label in (("quarterly", "Quarter"), ("annual", "Year")):
            anchor = checked["latest"][kind]
            original = saved["latest"][kind]
            candidates = [p for p in latest if p.kind == kind
                          and _without_disputes(p, disputes.get((p.end, p.accession))) in history]
            if ((anchor and checked_counts[anchor["accession"]] != 1)
                    or (original and saved_counts[original["accession"]] != 1)):
                holds.append(f"{label} has an ambiguous filing identifier. Check the filing history.")
            elif (len(candidates) == 1 and anchor and original and same_filing_metadata(anchor, original)):
                if _source_retained(candidates[0], saved, checked):
                    conflicts = disputes.get((candidates[0].end, candidates[0].accession), ())
                    if conflicts:
                        fields = ", ".join(sorted("diluted EPS" if f == "diluted_eps" else f.replace("_", " ")
                                                  for f in conflicts))
                        holds.append(f"{label} · Saved sources disagree about {fields}.")
                    rows.append(_period_row(context, candidates[0], history, checked, conflicts))
                else:
                    holds.append(f"{label} filing versions changed or are incomplete. Refresh statements.")
            elif anchor and anchor["amendment"]:
                holds.append(f"{label} held for amendment review ({anchor['form']}).")
            elif anchor and (not original or not same_filing_metadata(anchor, original)):
                holds.append(f"{label} filing changed. Refresh statements.")
            else:
                holds.append(f"{label} lacks a single verified set of direct figures.")
        return tuple(rows), checked, " ".join(holds)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return (), checked, "Saved issuer or filing evidence could not be verified."


def financial_periods(issuer, snapshot, *, today, profile_key="local", inventory=None):
    if profile_key != "local" or not _private_evidence_available():
        return ()
    return _review(issuer, snapshot, profile_key, today, inventory)[0]


def _amount(number):
    if number is None:
        return "—"
    for scale, suffix in ((10**12, "T"), (10**9, "B"), (10**6, "M")):
        if abs(number) >= scale:
            return f"{number / scale:,.2f}{suffix}"
    if 0 < abs(number) < .01:
        return f"{number:.3g}"
    return f"{number:,.2f}"


def _link(url, label):
    return (f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">'
            f'{escape(label)}</a>')


def _cells(row):
    growth = escape(row.prior_issue) or "—"
    if row.revenue_yoy_pct is not None:
        growth = f"{row.revenue_yoy_pct:+.2f}% vs " + _link(row.prior_source, row.prior_end)
    margin = f"{row.operating_margin_pct:.2f}%" if row.operating_margin_pct is not None else "—"
    filing = _link(row.source_url, f"{row.form} filed {row.filed}")
    basis = escape(row.revenue_label.removeprefix("Revenue · ")) if row.revenue_label != "Revenue" else ""
    if basis:
        basis = f"<small>{basis}</small>"
    return (f'<td>{row.start} to {row.end}<small>{filing} · {row.currency}</small></td>'
            f'<td>{_amount(row.revenue)}{basis}<small>{growth}</small></td>'
            f'<td>{_amount(row.operating_income)}<small>{margin}</small></td>'
            f'<td>{_amount(row.net_income)}<small>EPS {_amount(row.diluted_eps)}</small></td>'
            f'<td>{_amount(row.cash_after_ppe)}<small>{_amount(row.cash_from_operations)}'
            f' − {_amount(row.capital_expenditures)}</small></td>')


def _sources(inventory):
    if not inventory:
        return ""
    latest = inventory["latest"]
    reports = [item["anchor"] for item in inventory["review_triggers"]
               if item["trigger_type"] == "reported_earnings_filing"]
    release = max(reports, key=lambda row: _utc_timestamp(row["accepted_at"]), default=None)
    links = [_link(row["source_url"], f"{row['form']} filed {row['filed']}")
             for row in (latest["quarterly"], latest["annual"], release) if row]
    return " · ".join(links)


_STYLE = """
<style>
.sr-holdings-facts {font-variant-numeric:tabular-nums;overflow-x:auto;line-height:1.45}
.sr-holdings-facts table {width:100%;font-size:.9rem}
.sr-holdings-facts th,.sr-holdings-facts td {text-align:left;vertical-align:top;padding:.6rem;
 border:0;border-bottom:1px solid var(--terminal-line,#d3e0d7);overflow-wrap:anywhere}
.sr-holdings-facts small {display:block;color:var(--terminal-muted,#496056);font-size:.82rem}
.sr-holdings-facts a {text-decoration:underline;text-underline-offset:3px}
.sr-holdings-facts .sr-numbers {min-width:48rem}
</style>"""


def render_holdings_fundamentals(st, issuers, snapshots, *, today, project_root=None,
                                 profile_key="local", inventories=None, prior_checks=()):
    """Historical comparisons and driver prompts. No market requests or manual overrides."""
    if profile_key != "local" or not _private_evidence_available() or not issuers:
        return
    reviews = []
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        snapshot = snapshots.get(key)
        periods, inventory, issue = _review(issuer, snapshot, profile_key, today, (inventories or {}).get(key))
        topics = _topics(project_root, profile_key, issuer.sec_cik) if project_root is not None else ()
        reviews.append((issuer, latest_snapshot(snapshot), periods, inventory, issue, topics))

    st.markdown("**Saved Workbench financials**")
    kinds = {row.kind for _, _, periods, *_ in reviews for row in periods}
    if kinds:
        choices = [label for kind, label in (("quarterly", "Direct quarter"), ("annual", "Fiscal year"))
                   if kind in kinds]
        label = st.radio("Reporting period", choices, horizontal=True, key="holdings-financial-period:" + profile_key)
        kind = "quarterly" if label == "Direct quarter" else "annual"
        st.caption("Historical observations. Each issuer uses its own dates and currency. "
                   "Refresh statements to check for later filings. YoY requires the same revenue definition.")
        body = []
        for issuer, snapshot, periods, _, issue, _ in reviews:
            row = next((p for p in periods if p.kind == kind), None)
            name = escape(issuer.ticker)
            if row:
                href = escape(urlencode(_workbench_query(issuer, snapshot, section="financials")), quote=True)
                name = (f'<a href="?{href}" target="_self">{name}</a>'
                        f'<small>Observed {row.observed_at[:10]}</small>')
                cells = _cells(row)
            else:
                cells = f'<td colspan="5">{escape(issue)}</td>'
            body.append(f'<tr><th scope="row">{name}</th>{cells}</tr>')
        st.markdown(_STYLE + '<div class="sr-holdings-facts" role="region" aria-label="Saved financials" tabindex="0">'
                    '<table class="sr-numbers"><thead><tr><th>Company</th><th>Reporting period</th>'
                    '<th>Revenue<small>YoY</small></th><th>Operating income<small>Margin</small></th>'
                    '<th>Net income<small>Diluted EPS</small></th><th>Cash after PP&amp;E'
                    '<small>Operating cash − spending</small></th></tr></thead><tbody>'
                    + "".join(body) + "</tbody></table></div>", unsafe_allow_html=True)
        st.caption("Dashes mark unavailable or incompatible figures. Diluted EPS is USD per share. "
                   "Cash after PP&E requires direct amounts for the same period. No year-to-date substitution.")
    else:
        st.caption("Saved statements need separate Workbench verification. "
                   "Filing links and manual research alone cannot establish verified figures.")

    parts = []
    for issuer, snapshot, _, inventory, issue, topics in reviews:
        prompts = escape(" · ".join(topics))
        links = "" if (issuer.ticker, issuer.sec_cik) in prior_checks else _sources(inventory)
        detail = f"<small>{escape(issue)}</small>" if issue and (snapshot or not (prompts or links)) else ""
        if links:
            detail += f"<small>Checked {inventory['observed_at'][:10]} · {links}</small>"
        parts.append(f'<tr><th scope="row">{escape(issuer.ticker)}</th><td>{prompts}{detail}</td></tr>')
    st.markdown(_STYLE + '<div class="sr-holdings-facts"><table><thead><tr><th>Company</th>'
                '<th>Drivers to check and SEC sources</th></tr></thead><tbody>'
                + "".join(parts) + "</tbody></table></div>", unsafe_allow_html=True)
