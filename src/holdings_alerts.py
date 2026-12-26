"""In-app checks only. A reading is always evaluated from the current Overview evidence."""
from dataclasses import dataclass
from hashlib import sha256

from src import holdings_review as view
from src.holdings_alert_rules import RISK_LABELS, load_rules, save_rules, validate
from src.holdings_pe_alerts import pe_reading
from src.holdings_profile import positions_enabled
from src.holdings_risk_alerts import risk_readings
from src.verified_workbench_evidence import _private_evidence_available


@dataclass(frozen=True)
class Alert:
    label: str
    triggered: bool | None
    detail: str
    issuer: tuple[str, str] | None = None
    filing: str | None = None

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


def _evaluate(risk, bands, result, profile, issuers, checks, benchmarks, history, inventories, coverage, now):
    readings = risk_readings(risk, result, checks, benchmarks, now=now, confirmed=profile.confirmed,
                             history=profile.history)
    alerts = [Alert(RISK_LABELS[k], hit, text) for k, (hit, text) in readings.items()]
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
