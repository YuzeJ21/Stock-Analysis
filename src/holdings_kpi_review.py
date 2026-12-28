"""One saved measure per held issuer. Rebuild every value from verified statements."""

from dataclasses import dataclass
from datetime import datetime
import fcntl
from decimal import Decimal
from hashlib import sha256
from html import escape
import os
import re

from src.company_operating_metrics import _change, _metrics, _same_year_interval
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_fundamentals import (
    _STYLE, _amount, _link, _review, _source_retained, checked_history, latest_snapshot,
)
from src.holdings_profile import _profile, positions_enabled
from src.personal_refresh_store import _file_revision
from src.personal_research_list import MAX_TRACKED_ISSUERS, _json, _list_directory, _publish_private_file, _read_list
from src.reported_earnings import _adjacent_quarters
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker


_FILE = "local.holding-kpis.json"
_LIMIT = 4096
_SCHEMA = "holding-kpis-v1"
_WITH_RULES = "holding-kpis-v2"
_CONDITIONS = ("Quarter below", "Quarter above", "Year below", "Year above")
_MEASURES = {
    "revenue": "Revenue",
    "operating_income": "Operating income",
    "operating_income_ratio": "Operating margin",
    "net_income": "Net income",
    "diluted_eps": "Diluted EPS",
    "cash_from_operations": "Operating cash flow",
    "capital_expenditures": "PP&E spending",
    "cash_generation": "Cash after PP&E",
    "capital_expenditures_ratio": "PP&E spending / revenue",
    "cash_generation_ratio": "Cash after PP&E / revenue",
}
_BAD = "Cannot verify private KPI choices"


def _valid_rule(rule):
    return (isinstance(rule, tuple) and len(rule) == 2 and rule[0] in _CONDITIONS
            and isinstance(rule[1], str) and bool(re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,6})?", rule[1])))


def preferences(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return {}, {}, None
        fcntl.flock(fd, fcntl.LOCK_SH)
        revision = _file_revision(fd, _FILE, _LIMIT)
        if revision is None:
            return {}, {}, None
        with os.fdopen(os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
                raise ValueError(_BAD)
            raw = stream.read(_LIMIT + 1)
    packet = _json_object(raw, _BAD)
    rows = packet.get("choices")
    if (len(raw) != info.st_size or packet.pop("sha256", None) != sha256(_json(packet)).hexdigest()
            or set(packet) != {"schema", "choices"} or packet["schema"] not in (_SCHEMA, _WITH_RULES)
            or not isinstance(rows, list) or len(rows) > MAX_TRACKED_ISSUERS):
        raise ValueError(_BAD)
    choices, rules = {}, {}
    sizes = (3, 5) if packet["schema"] == _WITH_RULES else (3,)
    for row in rows:
        if not isinstance(row, list) or len(row) not in sizes:
            raise ValueError(_BAD)
        ticker, cik, metric, *rule = row
        if (not _ticker(ticker) or not valid_notes_cik(cik) or not isinstance(metric, str)
                or metric not in _MEASURES or (ticker, cik) in choices):
            raise ValueError(_BAD)
        choices[ticker, cik] = metric
        if rule:
            if not _valid_rule(tuple(rule)):
                raise ValueError(_BAD)
            rules[ticker, cik] = tuple(rule)
    return choices, rules, revision


def _load(root):
    choices, _, revision = preferences(root)
    return choices, revision


def _save(root, identities, choices, revision, *, rules=None):
    rules = rules or {}
    if (not positions_enabled("local") or not identities or choices.keys() - set(identities)
            or rules.keys() - choices.keys() or not all(_valid_rule(rule) for rule in rules.values())
            or any(metric not in _MEASURES for metric in choices.values())):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        sheet = _profile(fd, _read_list(fd, "local"))
        if (sheet.unmatched or tuple(row.identity for row in sheet.positions) != identities
                or _file_revision(fd, _FILE, _LIMIT) != revision):
            raise ValueError(_BAD)
        packet = dict(schema=_WITH_RULES if rules else _SCHEMA,
                      choices=[[t, c, metric, *rules.get((t, c), ())] for (t, c), metric in choices.items()])
        raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
        _publish_private_file(fd, _FILE, raw)


def _reading(row, measure, history):
    period = next(p for p in history if p.kind == row.kind and p.start == row.start
                  and p.end == row.end and p.accession == row.accession)
    current = _metrics((period,)).get(measure)
    amount = current.value if current else getattr(row, measure, None)
    return period, current, amount


def _inputs(measure):
    base = measure.removesuffix("_ratio")
    inputs = {"cash_from_operations", "capital_expenditures"} if base == "cash_generation" else {base}
    if measure != base:
        inputs.add("revenue")
    return inputs


def _dispute_note(row, measure, disputes):
    fields = disputes.get((row.end, row.accession))
    if not fields:
        return ""
    labels = ", ".join(sorted(_MEASURES[field] for field in fields & _inputs(measure)))
    return " · Saved copies disagree on " + labels if labels else ""


def _period_cell(row, measure, history, disputes):
    """Keep earnings on their independently verified basis. Never infer EPS growth."""
    period, current, amount = _reading(row, measure, history)
    filing = _link(row.source_url, f"{row.form} filed {row.filed}")
    source = f"<small>{row.start} to {row.end} · {filing} · Observed {row.observed_at[:10]}</small>"
    if amount is None:
        return "No verified figure" + escape(_dispute_note(row, measure, disputes)) + source
    unit = " per share" if measure == "diluted_eps" else ""
    value = f"{row.currency} {_amount(amount)}{unit}"
    if current and current.percent:
        value = f"{amount:,.2f}%"
    details = value + source
    if not current:
        return details
    if current.formula or current.label != _MEASURES[measure]:
        details += f"<small>{escape(current.formula or current.label)}</small>"
    matches = [p for p in history if _same_year_interval(p, period)]
    if len(matches) == 1:
        prior = matches[0]
        if row.prior_issue:
            return details + f"<small>{escape(row.prior_issue)} Check the comparison.</small>"
        delta = _change(current, _metrics((prior,)).get(measure))
        if delta != "—":
            details += f'<small>YoY {delta} vs {_link(prior.source_url, prior.end)}</small>'
    return details


def _cells(issuer, measure, snapshot, inventory, today):
    rows, checked, reason = _review(issuer, snapshot, "local", today, inventory)
    if not rows:
        return f'<td colspan="2">{escape(reason)}</td>'
    history, disputes = checked_history(snapshot, checked, today)
    by_kind = {row.kind: _period_cell(row, measure, history, disputes) for row in rows}
    return "".join(f'<td>{by_kind.get(kind, escape(reason))}</td>' for kind in ("quarterly", "annual"))


def _unit(measure):
    if measure.endswith("_ratio"):
        return "%"
    return "USD per share" if measure == "diluted_eps" else "USD"


def threshold_reading(issuer, measure, rule, snapshot, inventory, today):
    return threshold_evidence(issuer, measure, rule, snapshot, inventory, today)[0]


def _threshold_result(measure, rule, value):
    condition, level = rule
    # Use the same precision on both sides of the comparison, including exact equality.
    amount = Decimal(str(round(value, 6) if measure.endswith("_ratio") else value))
    hit = amount < Decimal(level) if condition.endswith("below") else amount > Decimal(level)
    return hit, amount


def _distance(measure, gap):
    unit = _unit(measure)
    if unit == "%":
        unit = "percentage point" if gap == 1 else "percentage points"
    return f"{gap.normalize():,f} {unit}"


def _previous_measure(period, current, measure, history, saved, checked):
    if not current or period.form not in ("10-K", "10-Q"):
        return None
    adjacent = _adjacent_quarters if period.kind == "quarterly" else _same_year_interval
    candidates = [p for p in history if adjacent(p, period)]
    if len(candidates) != 1:
        return None
    prior = candidates[0]
    if prior.form != period.form or not _source_retained(prior, saved, checked):
        return None
    metric = _metrics((prior,)).get(measure)
    if metric and metric.definitions == current.definitions:
        return prior, metric.value


def threshold_evidence(issuer, measure, rule, snapshot, inventory, today):
    return _evaluate(issuer, measure, rule, snapshot, inventory, today)[:2]


def _basis(context, measure, period):
    """Keep reported inputs, definitions and sources independent of when the owner refreshed."""
    if measure in ("diluted_eps", "net_income"):
        # _period_row already verified this field independently, even if revenue is disputed.
        key = period.kind + ":" + period.end
        facts = context["business_trend"]["reported_earnings"][key]["fields"][measure]
    else:
        facts = {name: (period.facts[name].definition, period.facts[name].value) for name in _inputs(measure)}
    return period.duration, period.currency, period.form, period.accession, period.filed, period.source_url, facts


def _evaluate(issuer, measure, rule, snapshot, inventory, today):
    """Only evaluate the specified period using the same verified figures as Financials."""
    condition, level = rule
    label = f"{_MEASURES[measure]} · {condition.lower()} {level} {_unit(measure)}"
    kind = "quarterly" if condition.startswith("Quarter") else "annual"
    rows, checked, reason = _review(issuer, snapshot, "local", today, inventory)
    row = next((p for p in rows if p.kind == kind), None)
    if not row:
        return (None, label + " · " + reason, None), None, None
    context = latest_snapshot(snapshot)["context"]
    history, disputes = checked_history(snapshot, checked, today)
    period, current, value = _reading(row, measure, history)
    if (value is None or row.currency != "USD" or
            (measure == "revenue" and period.facts["revenue"].definition[1] == "SalesRevenueGoodsNet")):
        note = _dispute_note(row, measure, disputes)
        return (None, label + " · No comparable figure" + note, row.source_url), None, None
    hit, amount = _threshold_result(measure, rule, value)
    detail = f"{label} · {row.end} reported period · {amount:,f} {_unit(measure)} · Observed {row.observed_at[:10]}"
    gap = abs(amount - Decimal(level))
    if gap:
        side = "below" if amount < Decimal(level) else "above"
        detail += f" · {_distance(measure, gap)} {side} threshold"
    else:
        detail += " · At threshold"
    source = None
    if earlier := _previous_measure(period, current, measure, history, context["filing_inventory"], checked):
        prior, previous = earlier
        was_met, old = _threshold_result(measure, rule, previous)
        if was_met == hit:
            comparison = "Both periods met" if hit else "Neither period met"
        else:
            comparison = "Only the latest period met" if hit else "Only the prior period met"
        detail += f" · {comparison} today's threshold · {prior.end} · {old:,f} {_unit(measure)}"
        previous_gap = abs(old - Decimal(level))
        if gap and previous_gap and hit == was_met:
            if gap != previous_gap:
                movement = "widened" if gap > previous_gap else "narrowed"
                detail += f" · Gap {movement} from {_distance(measure, previous_gap)}"
            else:
                detail += " · Gap unchanged"
        source = (prior.end, prior.source_url)
    basis = (issuer.ticker, issuer.sec_cik, measure, rule, _basis(context, measure, period),
             _basis(context, measure, earlier[0]) if earlier else None)
    digest = sha256(_json(basis)).hexdigest()
    return (hit, detail, row.source_url), source, digest


@dataclass(frozen=True)
class CheckedReading:
    identity: tuple[str, str]
    accepted: datetime
    detail: str
    source: str
    prior: tuple[str, str] | None
    snapshot_digest: str
    inventory_digest: str
    basis_digest: str
    checked_at: datetime
    preference_revision: tuple
    retained_digests: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckedThreshold(CheckedReading):
    """Only a hit can open or clear a review prompt."""


def review_threshold(issuer, measure, rule, snapshot, inventory, check, coverage, now, revision):
    reading, prior, digest = _evaluate(issuer, measure, rule, snapshot, inventory, now.date())
    trigger = None
    if reading[0] is True:
        trigger = _checked_reading(issuer, rule, reading, prior, snapshot, inventory, check, coverage, now,
                                   digest, revision)
    return reading, prior, trigger


def _checked_reading(issuer, rule, reading, prior, snapshot, inventory, check, coverage, now, digest, revision):
    """Bind a verified reading to the current original filing, independent of the rule's age."""
    from src.holding_disclosures import original_period_filing
    from src.holdings_post_earnings import _checked_inventory

    if not digest or not revision or reading[0] is None or not snapshot:
        return None
    checked = _checked_inventory(issuer, inventory, check, coverage, now)
    if not checked:
        return None
    kind = "quarterly" if rule[0].startswith("Quarter") else "annual"
    anchor = checked["latest"][kind]
    if (not anchor or anchor["source_url"] != reading[2]
            or original_period_filing(checked, anchor["period_end"]) != anchor):
        return None
    latest = latest_snapshot(snapshot)
    accepted = _utc_timestamp(anchor["accepted_at"])
    observed = _utc_timestamp(latest.get("observed_at"))
    saved = _utc_timestamp(latest.get("saved_at"))
    if (not accepted or not saved or not observed or not accepted <= observed <= saved <= now
            or observed > _utc_timestamp(checked["observed_at"])):
        return None
    record = CheckedThreshold if reading[0] is True else CheckedReading
    return record((issuer.ticker, issuer.sec_cik), accepted, reading[1], reading[2], prior,
                  latest["snapshot_sha256"], checked["packet_digest"], digest,
                  _utc_timestamp(checked["observed_at"]), revision,
                  tuple(s["snapshot_sha256"] for s in getattr(snapshot, "retained", ())))


def render_draft_kpi(st, root, profile, issuer, snapshot, inventory, check, coverage, now, start, end, figure, thesis):
    """Show the owner's watch rule independently of shared assumptions or a portfolio alert."""
    from src.holdings_dashboard import FILING_MAX_AGE
    from src.research_thesis_journal import _parse_timestamp

    key = issuer.ticker, issuer.sec_cik
    if (not thesis or not profile or not profile.confirmed or profile.unmatched or not snapshot
            or key not in {p.identity for p in profile.positions} or coverage != "Checked"):
        return
    try:
        choices, rules, revision = preferences(root)
    except (OSError, ValueError, RecursionError):
        return
    if key not in rules:
        return
    rule = rules[key]
    reading, prior, digest = _evaluate(issuer, choices[key], rule, snapshot, inventory, now.date())
    result = _checked_reading(issuer, rule, reading, prior, snapshot, inventory, check, coverage, now, digest, revision)
    kind = "quarterly" if rule[0].startswith("Quarter") else "annual"
    if (not result or now - result.checked_at > FILING_MAX_AGE
            or inventory["latest"][kind]["period_end"] >= start.isoformat()):
        return
    scope = (result, profile.revision, thesis, start, end, figure)
    receipt = sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox(f"Compare the latest {issuer.ticker} KPI with my thesis", key="hp-draft-watch-" + receipt):
        return
    state = "Threshold met" if reading[0] else "Threshold not met"
    recorded = _parse_timestamp("recorded_at", thesis.recorded_at)
    timing = "after" if result.accepted > recorded else "before" if result.accepted < recorded else "at"
    st.text(f"{state} · {result.detail}\nFiling accepted {result.accepted:%Y-%m-%d %H:%M UTC} · "
            f"{timing} the time you recorded this thesis revision.", width="stretch")
    st.link_button(f"{issuer.ticker} · KPI filing", result.source, key="hp-draft-filing-" + receipt)
    if prior and prior[1] != result.source:
        st.link_button(f"Earlier KPI period · {prior[0]}", prior[1], key="hp-draft-baseline-" + receipt)
    elif prior:
        st.caption("The same filing reports both periods.")
    st.caption(f"This uses today’s rule. What does this reading change about your {figure.lower()} assumption? "
               "The KPI may cover a different period or measure. Nothing is copied into the estimate.")
    return receipt, result


def preferences_current(fd, revision):
    return bool(revision and _file_revision(fd, _FILE, _LIMIT) == revision)


def recheck_thresholds(root, issuers, snapshots, inventories, checks, coverage, now):
    """Rebuild the Daily evidence after navigation without trusting a previous screen's readings."""
    try:
        choices, rules, revision = preferences(root)
    except (OSError, ValueError, RecursionError):
        return {}
    current = {}
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        if key not in rules or coverage.get(key) != "Checked" or key not in snapshots:
            continue
        snapshot, inventory = snapshots[key], inventories.get(key)
        _, _, trigger = review_threshold(issuer, choices[key], rules[key], snapshot, inventory,
                                         checks.get(key, {}), coverage[key], now, revision)
        if trigger:
            current[key] = trigger
    return current


def _threshold_editor(st, root, ids, version, saved, rules, revision):
    active = {key: saved[key] for key in ids if key in saved}
    if not active:
        return
    active_rules = {key: rule for key, rule in rules.items() if key in active}
    with st.expander("Set review thresholds"):
        st.caption("Optional prompts in Portfolio intelligence. Use full USD amounts or percentages such as 12.5 "
                   "for 12.5%. Equality does not trigger a prompt. Off removes a threshold.")
        if saved.keys() - active.keys():
            st.caption("Saving a change replaces the watch with your current holdings. "
                       "Choices and thresholds for former holdings will be removed.")
        with st.form("hp-thresholds-" + version):
            edited = {}
            for key, measure in active.items():
                name = key[0]
                condition, level = rules.get(key, ("Off", ""))
                options = ("Off", *_CONDITIONS)
                left, right = st.columns(2)
                operator = left.selectbox(f"{name} review when", options, index=options.index(condition))
                amount = right.text_input(f"{name} threshold · {_MEASURES[measure]} ({_unit(measure)})",
                                          value=level, max_chars=24)
                if operator != "Off":
                    edited[key] = (operator, amount.strip())
            if st.form_submit_button("Save review thresholds") and edited != active_rules:
                if not all(_valid_rule(rule) for rule in edited.values()):
                    st.warning("Use plain numbers with up to six decimal places. Leave out commas, % and $ signs.")
                    return
                try:
                    _save(root, ids, active, revision, rules=edited)
                except (OSError, ValueError):
                    st.warning("Reopen Financials to verify holdings and KPI choices before saving thresholds.")
                    return
                st.success("Review thresholds saved on this Mac.")


def render_kpi_review(st, issuers, snapshots, *, today, profile_key, project_root, inventories):
    """Only issuer identifiers and the owner's explicit selections persist between sessions."""
    if not issuers or not positions_enabled(profile_key):
        return
    ids = tuple((i.ticker, i.sec_cik) for i in issuers)
    try:
        saved, rules, revision = preferences(project_root)
    except (OSError, ValueError, RecursionError):
        st.warning("The saved KPI choices could not be verified. They have been left unchanged.")
        return
    version = sha256(_json([ids, revision])).hexdigest()[:20]
    with st.expander("Choose a KPI for each holding"):
        st.caption("Save one metric per holding on this Mac. Off removes a choice. Saving replaces the "
                   "watch with your current holdings. Changing a metric clears its threshold.")
        options = ("Off", *_MEASURES.values())
        with st.form("hp-kpis-" + version):
            choices = {}
            for ticker, cik in ids:
                label = _MEASURES.get(saved.get((ticker, cik)), "Off")
                picked = st.selectbox(f"{ticker} metric", options, index=options.index(label),
                                      key=f"hp-kpi-{version}-{ticker}-{cik}")
                if picked != "Off":
                    choices[ticker, cik] = next(k for k, v in _MEASURES.items() if v == picked)
            if st.form_submit_button("Save KPI choices") and choices != saved:
                try:
                    keep = {key: rule for key, rule in rules.items() if choices.get(key) == saved[key]}
                    _save(project_root, ids, choices, revision, rules=keep)
                    saved, rules, revision = preferences(project_root)
                    version = sha256(_json([ids, revision])).hexdigest()[:20]
                except (OSError, ValueError):
                    st.warning("Could not save the KPI choices. Reopen Financials to check holdings and saved choices.")
                    return
                st.success("KPI choices saved on this Mac.")

    _threshold_editor(st, project_root, ids, version, saved, rules, revision)
    body = []
    for issuer, identity in zip(issuers, ids, strict=True):
        if not (measure := saved.get(identity)):
            continue
        cells = _cells(issuer, measure, snapshots.get(identity), inventories.get(identity), today)
        body.append(f'<tr><th scope="row">{issuer.ticker}<small>{escape(_MEASURES[measure])}</small></th>{cells}</tr>')
    if body:
        st.markdown("**Watched KPIs**")
        st.markdown(_STYLE + '<div class="sr-holdings-facts" role="region" aria-label="Watched KPIs" tabindex="0">'
                    '<table><thead><tr><th>Holding</th><th>Direct quarter</th><th>Fiscal year</th></tr></thead>'
                    '<tbody>' + "".join(body) + "</tbody></table></div>", unsafe_allow_html=True)
        st.caption("Historical filing values. YoY requires matched periods and definitions. Ratio changes use "
                   "percentage points. Net income and diluted EPS show reported values only.")
