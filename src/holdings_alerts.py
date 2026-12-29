"""In-app checks only. A reading is always evaluated from the current Overview evidence."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.holdings_alert_rules import RISK_LABELS, load_rules, save_rules, validate
from src.holdings_pe_alerts import pe_reading
from src.holdings_profile import positions_enabled
from src.holdings_risk_alerts import risk_readings, risk_review
from src.verified_workbench_evidence import _private_evidence_available


@dataclass(frozen=True)
class Alert:
    label: str
    triggered: bool | None
    detail: str
    issuer: tuple[str, str] | None = None
    filing: str | None = None
    risk_target: tuple[str, str] | None = None

    @property
    def status(self):
        return {True: "Review", None: "Unavailable", False: "Within limits"}[self.triggered]


def valuation_alert(issuer, bands, profile, checks, history, inventories, coverage, now):
    """Evaluate the selected issuer on this render. Never carry a reading across navigation."""
    key = issuer.ticker, issuer.sec_cik
    if key not in bands or key not in {p.identity for p in profile.positions}:
        return None
    check = checks.get(key, {})
    if coverage[key] != "Checked":
        hit, detail, url = None, f"{coverage[key]} · Refresh the SEC check for the saved filing.", None
    elif check.get("close_date") and profile.as_of > check["close_date"]:
        hit, detail, url = None, "Refresh prices to cover the position date.", None
    else:
        lower, upper = bands[key]
        hit, detail, url = pe_reading(issuer, history.get(key, ()), check, inventories.get(key), now.date(),
                                      incomplete=False, lower=lower, upper=upper)
    return Alert(f"{key[0]} P/E", hit, detail, key, url)


def _risk_target(profile, key, limit):
    """Pass the rule identity across navigation without copying any price or reading."""
    return key, sha256(repr((profile.revision, key, limit)).encode()).hexdigest()


def _concentration_review(st, result, limits, readings, prior):
    from src.holdings_concentration import leading_weight, stock_values
    from src.holdings_risk import _values_at, _weight_changes

    measures = [(k, n, label) for k, n, label in (("largest", 1, "Largest"), ("top_two", 2, "Top two"))
                if k in readings and readings[k][0] is not None]
    if not measures:
        return
    if not prior:
        st.caption("Weight changes since the prior close are unavailable. Check both position dates and prices.")
        return
    day, paths = prior
    baskets = _values_at(paths, 0), _values_at(paths, 1), stock_values(result["positions"])

    def ranked(values, count, limit):
        if len(values) < count:
            return "Need two holdings"
        names, weight = leading_weight(values, count)
        state = "Above" if weight > Decimal(limit) else "Within"
        return f"{names} · {weight:.2f}% · {state}"

    rows = [(f"{label} · {limits[k]}%", *(ranked(values, n, limits[k]) for values in baskets))
            for k, n, label in measures]
    fields = ("Limit", f"Prior · {day}", "New prices, prior shares", f"Actual · {result['as_of']}")
    st.markdown("**Would prices alone put me over the limit?**")
    table = view._table("Concentration at the last two closes", fields, rows)
    latest = {r["ticker"]: r for r in result["positions"]}
    changes = _weight_changes(paths, latest, *baskets[1:], window="since the prior close")
    st.html(view._wrap(table + changes))
    st.caption("Each column ranks the full stock basket against today’s limit. The middle column holds earlier "
               "shares fixed at the latest prices. Recorded changes may include corrections.")
    return baskets


def render_limit_links(st, profile, root, summaries, now, result, baskets):
    """Apply today's reviewed membership to both closes. Never imply historical knowledge of a link."""
    from src.holdings_drivers import reviewed_business_groups
    from src.holdings_risk import _weight_steps

    keys = tuple(p.identity for p in profile.positions)
    day = result["horizons"]["1"]["dates"][0]
    groups = reviewed_business_groups(
        st, root, profile, summaries, keys, now, prefix="hp-risk-links",
        inputs=(day, result["as_of"], baskets),
        explanation="Apply today’s links to both closes. A link can have opposite effects on different companies. "
                    "Its weight cannot establish a cause or estimate a loss.")
    if groups is None:
        return
    if not groups:
        st.caption("This comparison needs a selected assumption with matching disclosures. "
                   "Review saved links in Financials if none are available.")
        return
    selected = [(g.event, {link.ticker for link in g.links}) for g in groups]
    linked = set().union(*(names for _, names in selected))
    rest = (baskets[0].keys() | baskets[-1].keys()) - linked
    if len(selected) > 1:
        selected.append(("All selected", linked))
    if rest:
        selected.append(("Other stocks", rest))
    rows = [(label, ", ".join(sorted(names)), *_weight_steps(baskets, names)[:4]) for label, names in selected]
    fields = ("Assumption", "Holdings", day, "Price effect", "Share effect", result["as_of"])
    st.html(view._wrap(view._table("Weight of reviewed business links", fields, rows)))
    st.caption("Each row uses all stocks as the denominator. Overlapping links count once in the combined weight. "
               "Other stocks may share risks that you have not linked.")


def render_risk_focus(st, focus, profile, result, limits, checks, benchmarks, now):
    """Recheck the actual portfolio independently of every hypothetical shock."""
    targets, opening = focus
    if not profile.confirmed or limits is None or result["historical"] or result.get("history_unverified"):
        st.warning("Current risk checks unavailable. Reopen Daily research after verifying the portfolio and limits.")
        return
    current = {key: limits[key] for key, token in targets
               if key in limits and _risk_target(profile, key, limits[key]) == (key, token)}
    if len(current) != len(targets):
        st.warning("The position sheet or a selected limit changed. Reopen Daily research to check the new settings.")
    if not current:
        return
    readings, prior = risk_review(current, result, checks, benchmarks, now=now, confirmed=profile.confirmed,
                                  history=profile.history)
    states = {True: "Still above", False: "Now within limit", None: "Unavailable"}
    rows = [(states[hit], detail) for hit, detail in readings.values()]
    table = view._table("Limits opened from Daily research", ("Current status", "Actual portfolio"), rows)
    st.html(view._wrap(table))
    st.caption("These checks use the latest verified closes. Changes in the hypothetical scenario do not affect them.")
    baskets = _concentration_review(st, result, current, readings, prior)
    if opening and any(k.endswith("_beta") and hit is True for k, (hit, _) in readings.items()):
        st.session_state["hp-beta"] = True
    st.session_state["hp-risk-focus"] = tuple(t for t in targets if t[0] in current), False
    if baskets is not None:
        receipt = sha256(repr((profile.revision, current)).encode()).hexdigest()[:24]
        if st.checkbox("Check shared assumptions behind these weights", key="hp-risk-business-" + receipt):
            return st.container(), baskets


def _evaluate(risk, bands, result, profile, issuers, checks, benchmarks, history, inventories, coverage, now):
    readings = risk_readings(risk, result, checks, benchmarks, now=now, confirmed=profile.confirmed,
                             history=profile.history)
    alerts = [Alert(RISK_LABELS[k], hit, text, risk_target=_risk_target(profile, k, risk[k]) if hit else None)
              for k, (hit, text) in readings.items()]
    for issuer in issuers:
        if alert := valuation_alert(issuer, bands, profile, checks, history, inventories, coverage, now):
            alerts.append(alert)
    return alerts


def _editor(st, root, profile, settings):
    risk, bands, revision = settings
    version = sha256(repr((profile.revision, revision)).encode()).hexdigest()[:20]
    ids = [p.identity for p in profile.positions]
    active = {k: bands[k] for k in ids if k in bands}
    st.caption("Save only the levels you want to check. Leave a field blank to turn it off. "
               "Checks run when you open Overview. There are no background checks or messages.")
    with st.form("hp-alert-settings-" + version):
        st.markdown("**Portfolio risk**")
        st.caption("Review above these limits at the displayed precision. Use positive decline magnitudes, "
                   "such as 12.5 for a 12.5% drawdown. Risk checks require confirmed positions.")
        limits = {}
        for group in (("largest", "top_two", "drawdown"), ("spy_beta", "qqq_beta")):
            for column, metric in zip(st.columns(len(group)), group, strict=True):
                value = column.text_input(RISK_LABELS[metric], risk.get(metric, ""), max_chars=14).strip()
                if value:
                    limits[metric] = value
        st.markdown("**Annual diluted P/E**")
        st.caption("Use either or both levels in multiples. Equality does not trigger an alert. "
                   "A crossing requires a verified comparison from the preceding trading session.")
        levels = {}
        for key in ids:
            lower, upper = active.get(key, (None, None))
            left, right = st.columns(2)
            low = left.text_input(f"{key[0]} P/E below", lower or "", max_chars=14).strip()
            high = right.text_input(f"{key[0]} P/E above", upper or "", max_chars=14).strip()
            if low or high:
                levels[key] = (low or None, high or None)
        inactive = bands.keys() - active.keys()
        remove = False
        if inactive:
            names = ", ".join(sorted(k[0] for k in inactive))
            remove = st.checkbox(f"Remove inactive P/E levels for former holdings ({names})")
        if not st.form_submit_button("Save alert thresholds"):
            return
    try:
        validate(limits, levels)
    except ValueError as exc:
        st.warning(str(exc))
        return
    if (limits, levels) == (risk, active) and not remove:
        st.caption("These levels are already in effect.")
        return
    try:
        save_rules(root, profile.revision, revision, limits, levels, remove_inactive=remove)
    except (OSError, ValueError, RecursionError):
        st.warning("Reopen Overview to verify positions and alert settings before saving.")
        return
    st.session_state["hp-alert-saved"] = profile.revision
    st.rerun()


def alert_settings(st, *, profile_key, project_root):
    if not positions_enabled(profile_key) or not _private_evidence_available():
        return
    try:
        return load_rules(project_root)
    except (OSError, ValueError, RecursionError):
        st.warning("Portfolio alert settings could not be verified. The saved settings are unchanged.")


def render_alerts(st, result, profile, issuers, checks, benchmarks, history, inventories, *,
                  settings, coverage, now, project_root, profile_key):
    if (settings is None or not positions_enabled(profile_key) or profile.unmatched
            or result["historical"] or result.get("history_unverified") or history is None):
        return
    alerts = _evaluate(*settings[:2], result, profile, issuers, checks, benchmarks, history, inventories, coverage, now)
    hits = sum(a.triggered is True for a in alerts)
    gaps = sum(a.triggered is None for a in alerts)
    summary = (f"{hits} triggered · {len(alerts) - hits - gaps} within limits · {gaps} unavailable"
               if alerts else "Set thresholds")
    if st.session_state.pop("hp-alert-saved", None) == profile.revision:
        st.success("Alert thresholds saved on this Mac.")
    with st.expander(f"Portfolio alerts · {summary}", key="hp-alerts", on_change="rerun") as panel:
        if panel.open:
            if alerts:
                ordered = sorted(alerts, key=lambda a: (True, None, False).index(a.triggered))
                readings = [(a.label, a.status, a.detail) for a in ordered]
                table = view._table("Portfolio alert readings", ("Measure", "Result", "Evidence"), readings)
                st.html(view._wrap(f'<div class="hp-alerts">{table}</div>'))
                if {"largest", "top_two"} & settings[0].keys():
                    st.caption("When both closes are verified, each uses today’s limit. Prices show how the prior "
                               "holdings changed in weight "
                               "at the new close. Recorded shares explain the rest in percentage points (pp). "
                               "The largest holdings can change between closes.")
                if {"spy_beta", "qqq_beta"} & settings[0].keys():
                    st.caption("Compare beta with today’s limit at two verified closes 21 sessions apart. "
                               "The window effect holds earlier shares fixed. Changes in recorded shares explain the rest. "
                               "Only the latest reading triggers a review.")
                if any(a.filing for a in alerts):
                    st.caption("Each P/E limit shows the price at unchanged annual diluted EPS and the percentage "
                               "move from the saved close. Reaching the exact limit leaves the alert off.")
                with st.container(horizontal=True):
                    for alert in ordered:
                        if alert.issuer:
                            st.button(f"Review {alert.issuer[0]} valuation", key="hp-alert-review-" + alert.issuer[1],
                                      on_click=st.session_state.__setitem__,
                                      args=("hp-valuation-focus", alert.issuer))
                        if alert.filing:
                            st.link_button(f"{alert.issuer[0]} annual filing", alert.filing,
                                           key="hp-alert-link-" + alert.issuer[1])
            _editor(st, project_root, profile, settings)
    return alerts
