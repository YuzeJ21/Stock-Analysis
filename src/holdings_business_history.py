"""Review private quarter readings separately from SEC-tagged operating facts."""
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_store import BusinessReading, TIMINGS, UNITS, _validate, load_readings, save_reading
from src.holdings_scenarios import scenario_rate


def _scope(*items):
    return "hp-business-" + sha256(repr(items).encode()).hexdigest()[:24]


def _matches_period(earlier, later, annual):
    a, b, c, d = map(date.fromisoformat, (earlier.start, earlier.end, later.start, later.end))
    if abs((d - c).days - (b - a).days) > 14:
        return False
    if annual:
        return 350 <= (d - b).days <= 380 and 350 <= (c - a).days <= 380
    return (c - b).days == 1


def _baseline(current, candidates, annual):
    matches = [r for r in candidates if r.identity == current.identity and r.metric == current.metric
               and _matches_period(r, current, annual)]
    if not matches:
        return None, "Missing baseline"
    if len(matches) > 1:
        return None, "Ambiguous dates"
    previous, = matches
    return previous, "Basis changed" if previous.series != current.series else ""


def _change(current, candidates, *, annual):
    previous, issue = _baseline(current, candidates, annual)
    if issue:
        return "—" if issue == "Missing baseline" else issue
    return _difference(current, previous)


def _difference(current, previous):
    base = Decimal(previous.amount)
    delta = Decimal(current.amount) - base
    difference = format(delta.normalize(), "+f").replace("-", "−") if delta else "0"
    if current.unit == "Percent":
        return difference + " pp"
    if base <= 0 or not delta:
        return difference
    return f"{difference} ({scenario_rate(delta * 100 / base)})"


def _paired_changes(rows, identity, first, second, *, annual):
    """Align both windows before interpreting direction. Preserve gaps in either measure."""
    series = {first: {}, second: {}}
    for row in rows:
        if row.identity == identity and row.metric in series:
            series[row.metric][row.end] = row
    pairs = []
    for end in sorted(series[first].keys() | series[second].keys(), reverse=True)[:4]:
        current = [series[name].get(end) for name in (first, second)]
        available = [r for r in current if r]
        values = [f"{r.amount} {r.unit}" if r else "—" for r in current]
        previous, directions, changes = [], [], []
        issue = ""
        if len(available) < 2:
            issue = "Missing measure"
        elif current[0].start != current[1].start:
            issue = "Different periods"
        else:
            for row in current:
                prior, hold = _baseline(row, series[row.metric].values(), annual)
                if prior:
                    previous.append(prior)
                if hold:
                    issue = issue or hold
                    continue
                delta = Decimal(row.amount) - Decimal(prior.amount)
                directions.append("up" if delta > 0 else "down" if delta < 0 else "flat")
                changes.append(_difference(row, prior))
            if not issue and (previous[0].start, previous[0].end) != (previous[1].start, previous[1].end):
                issue = "Different baselines"
        direction = issue or " / ".join(directions).capitalize()
        left, right = ("—", "—") if issue else changes
        pairs.append(((end, values[0], left, values[1], right, direction), (*available, *previous)))
    return pairs


def _compare(st, company, key, metric, names, scope):
    if len(names) < 2:
        return
    second = st.selectbox("Compare with another measure", [m for m in names if m != metric], index=None,
                          placeholder="Choose a second measure", key=scope + "-compare")
    if not second:
        return
    scale = st.radio("Compare changes against", ("Prior quarter", "Same quarter last year"),
                     key=scope + "-interval", horizontal=True)
    pairs = _paired_changes(company, key, metric, second, annual=scale == "Same quarter last year")
    columns = ("Quarter end", metric, "Change", second, "Change", "Direction in column order")
    st.html(view._wrap(view._table("Paired operating changes", columns, [fields for fields, _ in pairs])))
    st.caption("Up to four recent quarter ends. Each measure uses its own unit. Both comparisons need the "
               "same fiscal windows. Check whether changes in volume, pricing or mix could explain a divergence.")
    with st.expander("Check the sources behind both changes"):
        index = st.selectbox("Inspect pair ending", range(len(pairs)), format_func=lambda n: pairs[n][0][0],
                             key=_scope(scope, second, scale))
        for n, row in enumerate(pairs[index][1], 1):
            st.text(f"{row.metric} · {row.start} to {row.end}")
            _show_source(st, row, f"Comparison source {n}")


def _show_source(st, row, version):
    st.text(f"{version} · {row.amount} {row.unit} · {row.timing}\n{row.definition}\n{row.excerpt}",
            width="stretch")
    st.caption(f"Published {row.published} · Saved {row.saved_at}")
    st.link_button(f"Open {row.ticker} source dated {row.published} · {version}", row.source,
                   key=_scope("source", row, version))


def _history(st, active, scope):
    versions = {}
    for row in active:
        versions.setdefault(row.end, []).append(row)
    current = [versions[end][-1] for end in sorted(versions, reverse=True)]
    table = [(f"{r.start} to {r.end}", r.amount, r.unit, r.timing, _change(r, current, annual=False),
              _change(r, current, annual=True), r.published, len(versions[r.end])) for r in current]
    st.html(view._wrap(view._table("Operating measure history",
            ("Period", "Value", "Unit", "Timing", "QoQ", "YoY", "Published", "Versions"), table)))
    st.caption("Changes use the latest version of each comparable quarter. Percent measures show percentage "
               "points (pp). Growth rates require a positive baseline. A dash means no matching period.")
    selected = st.selectbox("Review quarter ending", [r.end for r in current], key=scope + "-quarter")
    records = versions[selected]
    for n, record in reversed(list(enumerate(records, 1))):
        _show_source(st, record, f"Version {n} of {len(records)}")
    return records[-1]


def render_quarter_measures(st, root, key, period, accepted, now):
    """Present today's owner readings alongside the exact checked quarter, outside forecast evaluation."""
    try:
        rows, _ = load_readings(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify private operating measures. The filing comparison remains available.")
        return
    series = {}
    for row in rows:
        if row.identity == key and row.end <= period.end:
            series.setdefault(row.metric, {})[row.end] = row
    table, sources = [], []
    for name, quarters in series.items():
        row = quarters.get(period.end)
        if not row or row.start != period.start or _utc_timestamp(row.saved_at) > now:
            continue
        saved = _utc_timestamp(row.saved_at)
        timing = "Saved before filing" if saved < accepted else (
            "Saved after filing" if saved > accepted else "Saved at acceptance")
        history = [item for item in quarters.values() if _utc_timestamp(item.saved_at) <= now]
        table.append((name, row.amount, row.unit, row.timing, _change(row, history, annual=False),
                      _change(row, history, annual=True), row.published, timing))
        sources.append(row)
    if not sources:
        return
    st.markdown("**My quarterly measures**")
    st.caption("Private transcriptions for this exact period. Changes use the latest saved versions, including "
               "corrections. Timing compares when you saved this value with SEC acceptance. "
               "These figures do not verify results or settle forecasts.")
    st.html(view._wrap(view._table("My quarterly measures",
            ("Measure", "Value", "Unit", "Timing", "QoQ", "YoY", "Published", "Entry"), table)))
    with st.expander("Check measure definitions and source wording"):
        for n, row in enumerate(sources, 1):
            st.text(row.metric)
            _show_source(st, row, f"Measure {n}")


def _entry(st, key, metric, active, selected, scope, now):
    latest = max(active, key=lambda r: r.end, default=None)
    correcting = selected and st.radio("Operating entry", ("Add quarter", "Correct selected quarter"),
                                       horizontal=True, key=scope + "-action") == "Correct selected quarter"
    basis = selected if correcting else latest
    prefix = _scope(scope, metric, selected.end if correcting else None)
    definition = st.text_input("Definition and business scope", value=basis.definition if basis else "",
                               key=prefix + "-definition", max_chars=240,
                               help="Keep identical wording when the issuer uses the same definition.").strip()
    left, right = st.columns(2)
    unit = left.selectbox("Unit", UNITS, index=UNITS.index(basis.unit) if basis else 0, key=prefix + "-unit")
    timing = right.selectbox("Measurement timing", TIMINGS, index=TIMINGS.index(basis.timing) if basis else 0,
                             key=prefix + "-timing")
    if correcting:
        start, end = selected.start, selected.end
        st.caption(f"Correction for {start} to {end}. All previous versions stay available.")
    else:
        left, right = st.columns(2)
        start = left.date_input("Period starts", None, max_value=now.date(), key=prefix + "-start")
        end = right.date_input("Period ends", None, max_value=now.date(), key=prefix + "-end")
        if any(r.end == str(end) for r in active):
            st.warning("Select this quarter above and choose Correct selected quarter.")
            return
    if not all((metric, definition, start, end)):
        return
    prefix = _scope(prefix, definition, unit, timing, start, end)
    left, right = st.columns(2)
    published = left.date_input("Source publication date", None, max_value=now.date(), key=prefix + "-date")
    amount = right.text_input("Value in selected unit", key=prefix + "-amount", max_chars=24,
                              help="Use 12.5 for 12.5 percent. Omit commas and currency signs.").strip()
    excerpt = st.text_input("Exact source wording", key=prefix + "-words", max_chars=360).strip()
    source = st.text_input("Issuer document URL", key=prefix + "-url", max_chars=600).strip()
    if not all((published, amount, excerpt, source)):
        return
    try:
        draft = BusinessReading(*key, metric, definition, unit, timing, str(start), str(end), amount,
                                str(published), excerpt, source, now.isoformat())
        _validate((*active, draft))
    except (ValueError, TypeError):
        st.warning("Check the quarter, numeric value and public HTTPS document. Publication must be on or "
                   "after quarter end. Corrections need changed content and cannot predate the prior source.")
        return
    st.text(f"{key[0]} · {metric} · {start} to {end}\n{definition}\n{amount} {unit} · {timing}\n"
            f"{excerpt}\nPublished {published} · {source}", width="stretch")
    return draft


def render_business_history(st, issuers, profile, root, now):
    if not st.checkbox("Track a company measure across quarters", key="hp-business-measures"):
        return
    st.caption("Private transcriptions from issuer documents. Enter a single quarter or a quarter-end value. "
               "Exclude forecasts and year-to-date totals. These readings are separate from verified SEC figures.")
    try:
        rows, revision = load_readings(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify your operating measures. The saved history is unchanged.")
        return
    key = st.selectbox("Company for operating measures", [(i.ticker, i.sec_cik) for i in issuers],
                       format_func=lambda k: k[0], key=_scope(profile.revision, "company"))
    if st.session_state.pop("hp-business-saved", None) == key:
        st.success("Saved the operating measure with its source.")
    scope = _scope(profile.revision, key, revision)
    company = [r for r in rows if r.identity == key]
    names = list(dict.fromkeys(r.metric for r in reversed(company)))
    chosen = st.selectbox("Operating measure", [*names, None], format_func=lambda m: "New measure" if m is None
                          else "Saved · " + m, key=scope + "-metric") if names else None
    active = [r for r in company if r.metric == chosen]
    selected = None
    if chosen is None:
        metric = st.text_input("Measure name", max_chars=80, key=scope + "-name",
                               help="For example, vehicle deliveries, net deposits or cloud revenue.").strip()
        if metric.casefold() in {name.casefold() for name in names}:
            st.warning("Choose the existing measure above to add or correct a quarter.")
            return
    else:
        metric = chosen
        scope = _scope(scope, metric)
        _compare(st, company, key, metric, names, scope)
        selected = _history(st, active, scope)
    draft = _entry(st, key, metric, active, selected, scope, now)
    if not draft:
        return
    receipt = _scope(scope, dict(asdict(draft), saved_at=str(now.date())))
    reviewed = st.checkbox("I checked the period, definition, value and source", key=receipt + "-review")
    if st.button("Save operating measure", key=receipt + "-save", disabled=not reviewed) and reviewed:
        try:
            save_reading(root, draft, profile_revision=profile.revision, revision=revision)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify the save. Check your holdings and reopen the measure before retrying.")
            return
        st.session_state["hp-business-saved"] = key
        st.rerun()
