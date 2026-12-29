"""Private operating measures. Keep dated excerpts separate from exact SEC fact inspection."""
from decimal import Decimal, localcontext
from functools import cache
from hashlib import sha256
from html import escape
from itertools import pairwise
import re

from src import holdings_refresh as refresh, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_earnings_review import quarter_cells
from src.holdings_expectations import _direct_quarter
from src.holdings_fundamentals import _inventory
from src.holdings_profile import load_position_profile, positions_enabled
from src.online_filing_context import same_filing_metadata, validated_filing_inventory
from src.personal_research_list import load_research_list
from src.sec_inline_filing import _taxonomy
from src.sec_operating_drivers import OperatingDrivers, eligible_documents, eligible_filings, inspect_drivers
from src.sec_operating_drivers_ui import _topics, drivers_html


# These index terms locate sentences only. They never identify a result, unit, period or sign.
_TOPICS = {
    "Deliveries": r"deliveries|vehicles delivered",
    "Automotive": r"automotive (?:gross )?(?:margin|revenue|sales)|regulatory credits",
    "Subscriptions": r"subscriptions|subscribers",
    "Energy": r"energy (?:storage|generation)|storage deployments",
    "Trading volume": r"(?:trading|notional|crypto|equity|options?) volumes?|contracts traded",
    "Customers": r"funded customers|active accounts|average revenue per user|ARPU",
    "Platform assets": r"(?:total )?platform assets|assets under custody",
    "Net deposits": r"net deposits",
    "Transactions": r"transaction(?:-based)? revenues?",
    "Net interest": r"net interest (?:revenues?|income)",
    "Search": r"search (?:revenues?|advertising)|search & other",
    "Cloud": r"cloud",
    "Advertising": r"advertising (?:sales|revenues?)|video ads|YouTube ads",
    "Data center": r"data[ -]?cent(?:er|re)s?",
    "Gaming": r"gaming revenues?",
    "Customer concentration": r"(?:direct|largest) customers?|customer concentration",
    "Inventory": r"inventor(?:y|ies)",
    "Capital spending": r"capital (?:spending|expenditures?)|capex",
    "Cash generation": r"free cash flow|operating cash flow|cash (?:flow )?from (?:operating activities|operations)",
    "Gross margin": r"gross (?:profit )?margins?",
}
_INDEX = [(name, re.compile(r"\b(?:" + pattern + r")\b", re.I)) for name, pattern in _TOPICS.items()]

_QUESTIONS = {
    "Vehicle economics": (
        "How did vehicle profitability change alongside deliveries? Check the effect of regulatory credits.",
        ("Deliveries",), ("Automotive",)),
    "Brokerage growth": (
        "Did customer funding and trading activity move together? Separate new deposits from asset appreciation.",
        ("Net deposits", "Customers", "Platform assets"), ("Trading volume", "Transactions", "Net interest")),
    "Search and cloud investment": (
        "How does growth in search and cloud compare with spending and cash generation?",
        ("Search", "Cloud", "Advertising"), ("Capital spending", "Cash generation")),
    "Data center demand": (
        "Do margins, inventory or customer concentration challenge the picture from data center sales?",
        ("Data center",), ("Gross margin", "Inventory", "Customer concentration")),
    "Infrastructure spending across holdings": (
        "Which companies discuss capital spending and which discuss data centers? Check the timing and business role.",
        ("Capital spending",), ("Data center",)),
}


def note_rows(summary, *, focus=()):
    """Preserve the original wording, including forecasts, qualifiers and comparisons."""
    rows = {}
    for day, note, url in summary["facts"]:
        # Keep qualifiers such as “U.S.” and “e.g.” attached to the disclosure.
        for sentence in re.split(r"(?<=[.!?])(?<![A-Za-z]\.[A-Za-z]\.)\s+", note.strip()):
            topics = [name for name, pattern in _INDEX if pattern.search(sentence)]
            if topics and (not focus or any(topic in focus for topic in topics)):
                rows[day, " · ".join(topics), sentence, url] = None
    return sorted(rows, key=lambda row: row[0], reverse=True)


def _question(st, issuers, summaries):
    held = {(i.ticker, i.sec_cik): summaries.get((i.ticker, i.sec_cik)) for i in issuers}
    if not any(held.values()):
        return ()
    choice = st.selectbox("Compare business drivers", ["All operating notes", *_QUESTIONS], key="hp-driver-question")
    if choice not in _QUESTIONS:
        return ()
    question, left, right = _QUESTIONS[choice]
    st.markdown(f"**{question}**")
    mentioned = set()
    for group in (left, right):
        matches = [key for key, summary in held.items() if summary and note_rows(summary, focus=group)]
        mentioned.update(matches)
        names = ", ".join(key[0] for key in matches) or "No matching note"
        st.caption(" / ".join(group) + " · " + names)
    st.caption(f"{len(mentioned)} of {len(held)} holdings mention either topic group. A mention can be guidance. "
               "It cannot establish a business relationship, the direction of a change or the amount at risk.")
    return left + right


def _notes(st, issuers, summaries, project_root):
    body = []
    matches = {}
    focus = _question(st, issuers, summaries)
    for issuer in issuers:
        name = escape(issuer.ticker)
        summary = summaries.get((issuer.ticker, issuer.sec_cik))
        excerpts = note_rows(summary, focus=focus) if summary else []
        if not excerpts:
            if focus:
                continue
            topics = _topics(project_root, "local", issuer.sec_cik)
            status = "No matching operating disclosure" if summary else "No local disclosure"
            note = " · ".join(topics) or "Inspect the latest filing for company-specific measures."
            body.append(f'<tr><th scope="row">{name}</th><td>{status}</td>'
                        f'<td><small>{escape(note)}</small></td></tr>')
            continue
        if focus:
            matches[issuer.ticker, issuer.sec_cik] = issuer
        body.extend(_excerpt_rows(issuer.ticker, summary, excerpts))
    if body:
        _show_excerpts(st, body)
    return matches if focus else None


def _excerpt_rows(ticker, summary, excerpts):
    for n, (day, topic, sentence, url) in enumerate(excerpts):
        source = view._link(url, day.isoformat())
        status = escape(summary["status"]) if n == 0 else ""
        yield (f'<tr><th scope="row">{escape(ticker)}</th><td>{escape(topic)}<small>{source}</small></td>'
               f'<td style="white-space:normal;text-align:left;min-width:15rem">{escape(sentence)}'
               f'<small>{status}</small></td></tr>')


def _show_excerpts(st, body):
    st.html(view._wrap('<div class="hp-scroll" role="region" aria-label="Operating disclosure notes" tabindex="0">'
                       '<table><thead><tr><th>Holding</th><th>Topic · note date</th>'
                       '<th>Transcribed excerpt or review topic</th></tr></thead><tbody>'
                       + "".join(body) + "</tbody></table></div>"))
    st.caption("Dates open the cited source. Topic matches are text excerpts and may include guidance. "
               "The SEC status refers only to the transcribed quarter. Verify figures and definitions in the source.")


def show_linked_excerpts(st, groups, summaries):
    """Show only the excerpts covered by each selected business link. Count exact repeats once per issuer."""
    by_issuer = {}
    for group in groups:
        _, left, right = _QUESTIONS[group.question]
        for link in group.links:
            rows = note_rows(summaries[link.identity], focus=left + right)
            by_issuer.setdefault(link.identity, {}).update(dict.fromkeys(rows))
    _show_excerpts(st, [row for key, items in by_issuer.items() for row in _excerpt_rows(key[0], summaries[key], items)])


def _joint_declines(st, profile, checks, now, names, as_of):
    """Compare two ten-session windows on the same confirmed shares as the price scenario."""
    from src.holdings_risk import _signed_change, aligned_stock_history
    from src.holdings_scenarios import scenario_dollars

    dates, values = aligned_stock_history(profile, checks, now, as_of)
    if not dates:
        st.caption("Joint declines need 21 consecutive matching closes for every holding.")
        return
    rows, sessions = [], []
    with localcontext() as precision:
        precision.prec = 128
        for label, start in (("Earlier", 0), ("Latest", 10)):
            count = 0
            linked = others = Decimal(0)
            for i, (before, after) in enumerate(pairwise(values[start:start + 11]), start):
                if not all(after[name] < before[name] for name in names):
                    continue
                count += 1
                opening = sum(before.values())
                change = sum(after[name] - before[name] for name in names)
                total = sum(after.values()) - opening
                selected = 100 * change / opening
                rest = 100 * (total - change) / opening
                linked += selected
                others += rest
                sessions.append((f"{label} · {dates[i]} to {dates[i + 1]}", scenario_dollars(opening),
                                 _signed_change(selected, " pp"), _signed_change(rest, " pp"),
                                 scenario_dollars(total, signed=True), _signed_change(100 * total / opening, "%")))
            averages = (_signed_change(linked / count, " pp"), _signed_change(others / count, " pp"),
                        _signed_change((linked + others) / count, "%")) if count else ("—", "—", "—")
            rows.append((f"{label} · {dates[start]} to {dates[start + 10]}", f"{count} of 10", *averages))
    st.markdown("**When the selected stocks fell together**")
    columns = ("Period", "All fell", "Selected stocks", "Other stocks", "Portfolio return")
    st.html(view._wrap(view._table("Joint declines", columns, rows)))
    st.caption("Averages use only sessions when every selected stock fell, with current shares held fixed. "
               "Contributions are percentage points (pp) of the previous close’s total stock value. "
               "These moves do not establish a common cause.")
    if sessions:
        with st.expander("Inspect the sessions behind these averages"):
            headers = ("Closes", "Opening stock value", "Selected stocks", "Other stocks", "Change in USD",
                       "Portfolio return")
            st.html(view._wrap(view._table("Sessions behind the averages", headers, sessions)))


def reviewed_business_groups(st, root, profile, summaries, keys, now, *, prefix, inputs, explanation, exact=None):
    """Return selected versions, an empty tuple for all holdings or None while awaiting review."""
    from src.holdings_hypothesis_store import load_hypotheses
    from src.holdings_hypothesis_ui import _current_groups, _show_links

    if not summaries or not profile.confirmed or profile.unmatched:
        return ()
    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        if exact is None:
            st.caption("Shared assumptions unavailable. Showing all holdings.")
        return ()
    groups = _current_groups(rows, lambda q: _displayed_evidence(q, keys, summaries))
    available = {row.saved_at: row for row, _, matching in groups
                 if row == matching and _utc_timestamp(row.saved_at) <= now and (exact is None or row == exact)}
    if not available:
        return ()

    def describe(stamp):
        row = available[stamp]
        names = ", ".join(link.ticker for link in row.links)
        when = _utc_timestamp(stamp).replace(tzinfo=None).isoformat(sep=" ")
        return f"{names} · {row.question} · {when} UTC"

    scope = sha256(repr((revision, profile.revision, tuple(available))).encode()).hexdigest()[:24]
    selected = tuple(available) if exact else st.multiselect(
        "Focus on a shared business assumption", tuple(available), format_func=describe,
        placeholder="All holdings", key=prefix + "-groups-" + scope)
    if not selected:
        return ()
    chosen = [available[stamp] for stamp in selected]
    for group in chosen:
        _show_links(st, group)
    with st.expander("Check the disclosures behind these links"):
        show_linked_excerpts(st, chosen, summaries)
    st.caption(explanation)
    receipt = sha256(repr((scope, chosen, inputs)).encode()).hexdigest()[:24]
    if not st.checkbox("I reviewed the business links and current disclosures", key=prefix + "-ok-" + receipt):
        return None
    return tuple(chosen)


def _displayed_evidence(question, keys, summaries):
    from src.holdings_hypothesis_ui import disclosure_digest

    if question not in _QUESTIONS:
        return {}
    _, left, right = _QUESTIONS[question]
    result = {}
    for key in keys:
        if (summary := summaries.get(key)) and (rows := note_rows(summary, focus=left + right)):
            result[key] = disclosure_digest(summary["status"], rows)
    return result


def hypothesis_targets(root, profile, summaries, now, *, thresholds=None, watchlist=()):
    from src.holdings_hypothesis_ui import changed_hypotheses

    held = tuple(p.identity for p in profile.positions)
    return changed_hypotheses(root, profile, lambda question: _displayed_evidence(question, held, summaries),
                              summaries, now, thresholds=thresholds, watchlist=watchlist)


def _shared_change(st, issuers, matches, summaries, profile, checks, now, root, focus, limits, thresholds, watchlist,
                   linked_valuations):
    """Excerpts suggest names only. The owner supplies each link and its direction."""
    if (not profile or profile.unmatched or len(matches) < 2 or checks is None
            or tuple((i.ticker, i.sec_cik) for i in issuers) != tuple(p.identity for p in profile.positions)):
        return
    if not st.checkbox("Test a shared business change", key="hp-driver-shared"):
        return
    if not profile.confirmed:
        st.caption("Confirm the position sheet in Setup before comparing the weight of related holdings.")
        return
    from src.holdings_analytics import analyze_holdings
    from src.holdings_concentration import stock_exposure, stock_values
    from src.holdings_hypothesis_ui import hypothesis_history, offer_save
    from src.holdings_scenarios import (
        _hold, _scenario_key, render_linked_scenario, scenario_dollars, scenario_weight,
    )

    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    question = st.session_state["hp-driver-question"]
    evidence = _displayed_evidence(question, matches, summaries)
    reason = _hold(result)
    scope = profile.revision, question, tuple(evidence.items())

    def draft_key(inputs):
        if reason:
            return "note-" + sha256(repr(inputs).encode()).hexdigest()[:24]
        return _scenario_key(result, True, inputs)

    prefix = "hp-business-" + draft_key(scope)
    if reason:
        st.caption(reason)
    storage = hypothesis_history(st, root, question, evidence, prefix, summaries, now, profile=profile, focus=focus,
                                 result=None if reason else result, thresholds=thresholds, watchlist=watchlist,
                                 linked_valuations=linked_valuations)
    if reason and (storage is None or result.get("history_unverified") or result["historical"]):
        return
    st.caption("Use the dated excerpts to form a hypothesis. Historical notes may be out of date. "
               "Choose at least two holdings and explain each link.")
    if reason:
        st.caption("You can save a new private note without prices. Reopening it as a scenario and calculating "
                   "weights require verified closes.")
    else:
        st.caption("You can save the reasoning privately. Price moves stay in this session.")
    event = st.text_input("What business change are you testing?", key=prefix + "-event", max_chars=240).strip()
    links = {}
    for key in matches:
        name, cik = key
        if st.checkbox(f"Include {name} in this hypothesis", key=prefix + "-" + cik):
            left, right = st.columns(2)
            role = left.text_input(f"How could this affect {name}?", key=prefix + "-role-" + cik, max_chars=240)
            test = right.text_input(f"What would disprove the link for {name}?", key=prefix + "-test-" + cik,
                                    max_chars=240)
            links[key] = (role.strip(), test.strip())
    if not event or len(links) < 2 or not all(role and test for role, test in links.values()):
        return
    generation = st.session_state.get("hp-business-generation", 0)
    version = "hp-links-" + draft_key((scope, event, tuple(links.items()), generation))
    consent = ("I reviewed the business links and tests for this private note" if reason
               else "I reviewed these links as assumptions for this scenario")
    if not st.checkbox(consent, key=version):
        return
    offer_save(st, root, profile, storage, question, event, links, evidence, version)
    if reason:
        return
    names = [name for name, _ in links]
    amount, weight = stock_exposure(stock_values(result["positions"]), names)
    st.text(f"{', '.join(names)} · {scenario_weight(weight)} of stock value · {scenario_dollars(amount)} "
            f"at {result['as_of']} closes", width="stretch")
    st.caption("This weight counts each selected holding once. It cannot measure loss or revenue exposure.")
    _joint_declines(st, profile, checks, now, names, result["as_of"])
    from src.holdings_risk import scenario_baskets
    baskets, _ = scenario_baskets(profile.history, checks, now.date(), result)
    render_linked_scenario(st, result, links, version, limits, baskets=baskets)


def _operating_history(st, issuer, snapshot, inventory, now):
    """Use note mentions for navigation only. Each financial row must come from a direct USD 10-Q."""
    checked = _inventory(issuer, inventory, now)
    if not snapshot or not checked:
        st.caption(f"{issuer.ticker} · Check saved filings and statements to see company results by quarter.")
        return
    ends = sorted({row["period_end"] for row in checked["periods"]["quarterly"]})[-4:]
    rows, sources = [], []
    previous = None
    for end in ends:
        report, problem = _direct_quarter(issuer, snapshot, checked, now, end)
        if not report:
            st.caption(f"{issuer.ticker} · {end} · {problem}")
            previous = None
            continue
        rows.append((end, *quarter_cells(report, previous, include_cash=True)))
        sources.append(report.period)
        previous = report.period
    if not rows:
        if not ends:
            st.caption(f"{issuer.ticker} · No direct quarterly filings in this check.")
        return
    st.markdown(f"**{issuer.ticker} · Company results by quarter**")
    st.caption(f"Saved USD statements · Filing check dated {checked['observed_at'][:10]}. "
               "These are company totals. The excerpts above can cover different dates, segments or guidance.")
    columns = ("Quarter end", "Revenue", "QoQ", "Operating margin", "Change", "Net income",
               "PP&E spending", "Cash after PP&E")
    st.html(view._wrap(view._table("Company results by quarter", columns, rows)))
    st.caption("Changes require consecutive quarters on the same basis. Cash after PP&E subtracts spending "
               "from operating cash flow. Cumulative amounts and missing fourth quarters stay out.")
    with st.container(horizontal=True):
        for period in sources:
            st.link_button(f"10-Q · {period.start} to {period.end}", period.source_url,
                           key=f"hp-driver-quarter-{issuer.sec_cik}-{period.accession}")


def _options(issuers, inventories, now):
    options = {}
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        checked = validated_filing_inventory(inventories.get(key), ticker=issuer.ticker,
                                             expected_cik=issuer.sec_cik, as_of=now)
        if not checked:
            continue
        for kind, anchor in eligible_documents(checked).items():
            label = f"{issuer.ticker} · {anchor['form']} · {anchor['period_end']}"
            options[label] = issuer, kind, anchor, checked["packet_digest"]
    return options


def _check(issuer, kind, anchor, revision, root, agent):
    """Revalidate holdings, issuer association and exact selected filing before primary-document I/O."""
    def still_held():
        tracked = load_research_list("local", project_root=root)
        profile = load_position_profile("local", tracked, project_root=root)
        if (profile.unmatched or not revision or profile.revision != revision or issuer not in tracked
                or not any(row.identity == (issuer.ticker, issuer.sec_cik) for row in profile.positions)):
            raise ValueError("Holdings changed")

    refresh._check_scope((issuer,), "local", root)
    still_held()
    directory = refresh.fetch_sec_json_receipt(refresh._DIRECTORY, user_agent=agent)
    if directory.get("status") != "ready" or not refresh._directory_match(issuer, directory):
        return None
    financial = refresh.fetch_sec_online_research_view(
        issuer.ticker, expected_cik=issuer.sec_cik, ticker_map_receipt=directory, user_agent=agent)
    now = refresh._now()
    identity = dict(ticker=issuer.ticker, cik=issuer.sec_cik, as_of=now)
    current = eligible_filings(financial, **identity).get(kind)
    if (not current or not same_filing_metadata(anchor, current)
            or financial["companyfacts_identity"]["association_payload_sha256"] != directory["payload_sha256"]):
        return None
    still_held()
    result = inspect_drivers(financial, kind=kind, user_agent=agent, **identity)
    still_held()
    return result


def _inspection_key(issuer, kind, digest, revision):
    return f"hp-operating-result-{issuer.sec_cik}-{kind}", f"{revision}-{issuer.sec_cik}-{kind}-{digest}"


def checked_annual_drivers(state, issuer, subject, inventory, revision, now):
    """Reuse the inspected annual document only for the exact current holding and filing."""
    checked = validated_filing_inventory(inventory, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=now)
    anchor = eligible_documents(checked).get("annual") if checked else None
    if (not anchor or not revision or subject["filing_ref"] != anchor["source_url"]
            or any(subject[k] != anchor[k] for k in ("accession", "period_end", "form", "filed"))
            or (subject["ticker"], subject["sec_cik"]) != (issuer.ticker, issuer.sec_cik)):
        return None
    key, scope = _inspection_key(issuer, "annual", checked["packet_digest"], revision)
    saved = state.get(key)
    if not isinstance(saved, tuple) or len(saved) != 2 or saved[0] != scope:
        return None
    drivers = saved[1]
    if not isinstance(drivers, OperatingDrivers) or drivers.source != anchor["source_url"]:
        return None
    observed = _utc_timestamp(drivers.observed_at)
    if observed and _utc_timestamp(checked["observed_at"]) <= observed <= now:
        return drivers


def checked_diluted_shares(drivers, subject):
    """Read a single inspected company-wide denominator for the exact annual EPS period."""
    if not drivers or "WeightedAverageNumberOfDilutedSharesOutstanding" in drivers.conflicted_totals:
        return None
    matches = [item for item, _ in drivers.rows if not item.dimensions and _taxonomy(item.concept[0]) == "us-gaap"
               and item.concept[1] == "WeightedAverageNumberOfDilutedSharesOutstanding"]
    if len(matches) != 1:
        return None
    fact = matches[0]
    if (fact.unit == "shares" and (fact.start, fact.end) == (subject["period_start"], subject["period_end"])
            and type(fact.value) in (int, float) and 0 < fact.value <= 1e20
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}", fact.fact_id)):
        return fact


def _inspect(st, options, root, revision):
    if not options:
        st.caption("Refresh portfolio filings in Overview to inspect eligible 10-Q and 10-K documents. "
                   "A document check requires an unamended filing identified within 24 hours.")
        return
    choice = st.selectbox("Operating disclosure to inspect", list(options), key="hp-operating-document")
    issuer, kind, anchor, digest = options[choice]
    state, scope = _inspection_key(issuer, kind, digest, revision)
    topics = _topics(root, "local", issuer.sec_cik)
    if topics:
        st.text("Review topics · " + " · ".join(topics), width="stretch")
    st.link_button(f"Open {issuer.ticker} {anchor['form']} filed {anchor['filed']}", anchor["source_url"])
    st.caption("Check asks the SEC for this company's identity, facts, filings and selected document. "
               "Tagged amounts stay in this session and exclude your positions.")
    if st.button("Check operating figures", key="hp-check-operating-" + scope):
        agent = refresh.sec_request_identification(st)
        if not isinstance(agent, str) or not agent.strip() or not agent.isprintable():
            st.warning("Enter SEC request identification in Latest filings and prices.")
            return
        st.session_state.pop(state, None)
        try:
            with st.spinner("Checking the selected filing and its tagged figures…"):
                checked = _check(issuer, kind, anchor, revision, root, agent)
        except refresh._SOURCE_ERRORS:
            checked = None
        if checked is None:
            st.warning("Could not verify this filing and its figures. Refresh portfolio evidence and check the source.")
            return
        st.session_state[state] = (scope, checked)
    saved, drivers = st.session_state.get(state, (None, None))
    if saved != scope or not drivers or drivers.source != anchor["source_url"]:
        return
    st.caption(f"SEC document checked {drivers.observed_at}. Each tagged figure opens its source. "
               "A missing tag or comparison stays unavailable.")
    text = st.text_input("Filter tagged figures", key="hp-operating-filter-" + scope, max_chars=100)
    st.markdown(drivers_html(drivers, filter_text=text), unsafe_allow_html=True)


def render_operating_metrics(st, issuers, summaries, inventories, *, profile_key, project_root, revision, now,
                             snapshots=None, profile=None, checks=None, focus=None, watchlist=(), limits=None,
                             coverage=None):
    if not issuers or not positions_enabled(profile_key):
        return
    # Resolve only when a saved question is opened, and only once per render.
    @cache
    def thresholds():
        from src.holdings_kpi_review import recheck_thresholds
        return recheck_thresholds(project_root, issuers, snapshots or {}, inventories, checks or {}, coverage or {}, now)

    def linked_valuations(records):
        from src.holdings_growth_review import compare_saved_growth

        selected = [i for i in issuers if (i.ticker, i.sec_cik) in records]
        return compare_saved_growth(selected, profile, checks, {k: r.saves for k, r in records.items()},
                                    inventories=inventories, coverage=coverage or {}, now=now,
                                    project_root=project_root, state=st.session_state,
                                    acceptances={k: r.statement[1] for k, r in records.items()})

    def linked_forecasts(linked):
        """Reuse the checked forecast path for the statements displayed in this render."""
        from src.holdings_intelligence import overview_expectations
        from src.holdings_post_earnings import _checked_tests, _estimate_comparisons

        companies = {(i.ticker, i.sec_cik): i for i in issuers}
        available = {}
        for key, research in linked.items():
            if (key not in companies or not research.statement or not (snapshots or {}).get(key)
                    or (coverage or {}).get(key) != "Checked" or key not in inventories):
                continue
            period, accepted = research.statement
            anchor = inventories[key]["latest"].get("quarterly")
            if (period.form == "10-Q" and anchor and period.accession == anchor["accession"]
                    and accepted == _utc_timestamp(anchor["accepted_at"])):
                available[key] = period, anchor, ()
        if not available:
            return {}, {}
        entries = overview_expectations(st, project_root) or ()
        reviews, matched = _estimate_comparisons(companies, available, entries, snapshots, inventories,
                                                 checks, coverage, now)
        checked = {key: reviews[key] for key in available if key in matched}
        return checked, _checked_tests(checked.values(), profile, project_root, now)

    if focus is not None:
        hits = thresholds()
        if (not profile or profile.revision != revision
                or focus not in (hypothesis_targets(project_root, profile, summaries, now, thresholds=hits,
                                                     watchlist=watchlist) or ())):
            st.warning("Shared assumptions changed. Reopen Daily research to check the latest disclosures.")
            st.session_state["hp-drivers"] = False
            focus = None
        else:
            selected = "All operating notes" if focus.missing else focus.question
            st.session_state.update({"hp-drivers": True, "hp-driver-question": selected,
                                     "hp-driver-shared": not focus.missing})
    with st.expander("Company operating metrics", key="hp-drivers", on_change="rerun") as panel:
        if not panel.open:
            return
        if focus is not None and focus.missing:
            from src.holdings_hypothesis_ui import show_missing_tests
            show_missing_tests(st, project_root, focus, summaries)
        confirmed = (profile and profile.confirmed and not profile.unmatched and profile.revision == revision
                     and tuple((i.ticker, i.sec_cik) for i in issuers) == tuple(p.identity for p in profile.positions))
        if confirmed:
            from src.holdings_business_history import render_business_history
            render_business_history(st, issuers, profile, project_root, now)
        matches = _notes(st, issuers, summaries, project_root)
        if matches is None and confirmed and checks is not None and (summaries or watchlist):
            from src.holdings_hypothesis_ui import render_overlap
            held = tuple(p.identity for p in profile.positions)
            render_overlap(st, project_root, profile, checks, now,
                           lambda question: _displayed_evidence(question, held, summaries),
                           watchlist=watchlist, limits=limits, thresholds=thresholds, summaries=summaries,
                           linked_forecasts=linked_forecasts)
        if matches is not None:
            if not matches:
                st.caption("Choose All operating notes to inspect filings for any current holding.")
                return
            key = next(iter(matches))
            if len(matches) > 1:
                if profile and profile.revision == revision:
                    _shared_change(st, issuers, matches, summaries, profile, checks, now, project_root, focus, limits,
                                   thresholds, watchlist, linked_valuations)
                key = st.selectbox("Compare company results for", list(matches), format_func=lambda k: k[0],
                                   key="hp-driver-trend")
            issuers = (matches[key],)
            _operating_history(st, matches[key], (snapshots or {}).get(key), inventories.get(key), now)
        _inspect(st, _options(issuers, inventories, now), project_root, revision)
