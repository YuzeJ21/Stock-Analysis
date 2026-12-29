"""Compare one watchlist business with an incumbent and revisit the owner's reasoning."""
from decimal import Decimal

from src import holdings_candidate_challenge as challenge
from src import holdings_research_priority as memory
from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_analytics import checked_session_prices
from src.holdings_business_history import _scope
from src.holdings_earnings_hurdle import hurdle_inputs, required_earnings
from src.holdings_events import _market_day
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_portfolio_valuation import _eligible, _multiple
from src.holdings_scenarios import scenario_dollars, scenario_rate


def checked_valuation(company, record, check, now, *, held_since=None):
    _, issue = checked_session_prices(company, check, held_since or check.get("close_date"), now)
    if issue:
        return None, issue
    return _eligible(company, record.saves, check, record.inventory, now.date(), False)


def _price(st, pair, watchlist, records, checks, profile, now, prefix):
    if not st.checkbox("Compare required earnings on the same assumptions", key=prefix+"-price"):
        return
    subjects = []
    for i, key in enumerate(pair):
        company = watchlist[key][0]
        check = checks.get(key, {})
        record = records[i]
        subject, issue = checked_valuation(company, record, check, now, held_since=profile.as_of if i else None)
        if not subject:
            st.caption(f"{key[0]} · {issue}")
            return
        subjects.append(subject)
    if len({(s["price_date"], s["period_end"]) for s in subjects}) != 1:
        st.caption("Check both companies on the same closing date and annual EPS period end.")
        return
    base, close = (_iso_date(subjects[0][k]) for k in ("period_end", "price_date"))
    token = _scope(prefix, subjects)
    st.caption(f"Both use the {close} close and annual diluted EPS for {base}. These valuation assumptions "
               "stay in this session. The filing condition remains independent of price.")
    inputs = hurdle_inputs(st, token)
    if None in inputs:
        return
    rows = []
    for key, subject in zip(pair, subjects, strict=True):
        try:
            end, _, cases = required_earnings(subject["price"], subject["eps"], base, close, *inputs, as_of=now.date())
        except ValueError as exc:
            st.caption(str(exc))
            return
        for multiple, target, growth in cases:
            rows.append((key[0], scenario_dollars(subject["price"]), scenario_dollars(subject["eps"]),
                         end, _multiple(multiple), scenario_dollars(target), scenario_rate(growth)))
    fields = ("Company", "Close", "Filed EPS", "Exit", "Exit P/E", "EPS needed", "Annual EPS growth")
    st.html(view._wrap(view._table("Research alternatives at a common exit", fields, rows)))
    for key, subject in zip(pair, subjects, strict=True):
        st.link_button(f"{key[0]} · Annual EPS filing", subject["filing_ref"], key=token+"-"+key[1])


def _table(st, snapshots, prefix, *, title="Research priority comparison"):
    rows = []
    for name, pair in snapshots:
        for i, metric in enumerate(memory.METRICS):
            unit = " pp" if i in (1, 2) else "%"
            values = [view.pct(Decimal(p.values[i]), unit=unit) if p.values[i] is not None else "—" for p in pair]
            rows.append((name, pair[0].end, metric, *values, view.pct(memory.gap(pair, metric), unit=" pp")))
    fields = ("Review", "Period end", "Measure", *(b.ticker for b in snapshots[0][1]), "Candidate minus holding")
    st.html(view._wrap(view._table(title, fields, rows)))
    st.caption("Changes are year over year. Cash margin is operating cash flow less PP&E spending divided by revenue. "
               "Differences use the displayed values. A tie meets neither directional test.")
    with st.expander("Check the evidence for this comparison"):
        for name, pair in snapshots:
            for p in pair:
                st.caption(f"{name} · {p.ticker} · {p.form} · {p.definition} · Accepted {p.accepted} UTC")
                with st.container(horizontal=True):
                    for start, end, url in ((p.prior_start, p.prior_end, p.prior_source), (p.start, p.end, p.source)):
                        st.link_button(f"{p.ticker} · {start} to {end}", url, key=_scope(prefix, name, p.key, end))


def _history(st, previous, current):
    st.text(f"Earlier research priority · {previous.focus} · {previous.saved_at[:10]} UTC\n{previous.why}\n"
            f"Revisit if {previous.candidate.ticker} is {'above' if previous.above else 'below'} "
            f"{previous.holding.ticker} on {previous.metric.lower()} · {previous.due} ET", width="stretch")
    st.text(memory.outcome(previous, current), width="stretch")
    challenge.recall(st, previous, current)
    if previous.lesson:
        st.text(f"My last lesson · {previous.lesson}", width="stretch")


def compare_alternative(st, root, profile, judgment, observation, watchlist, checks, now):
    from src.holdings_portfolio_tests import reference

    holding = judgment.identity
    choices = tuple(k for k in watchlist if memory.eligible((k, holding), profile, watchlist))
    if not choices:
        st.caption("Track a different company in Monitor to compare it without adding a position.")
        return
    origin = reference(judgment)
    prefix = _scope("alternative", profile.revision, origin, choices)
    end = observation.test.sources[-1][0]
    st.caption(f"Your {holding[0]} judgment concerns the quarter ending {end}. Compare the latest filings with "
               "matching periods and definitions. An alternative can help set a research priority, "
               "but its results cannot establish what caused the change.")
    key = st.selectbox(f"Unheld alternative to {holding[0]}", choices, index=None,
                       key=prefix, format_func=lambda k: k[0])
    if key in choices:
        render_priority(st, root, profile, key, watchlist[key][2](), watchlist, checks, now, prefix, None,
                        incumbent=holding, origin=origin)


def _recall_origin(st, root, prior, now, prefix):
    linked = [p for p in reversed(prior) if isinstance(p, memory.LinkedPriority)]
    if not linked or not st.checkbox("Recall the judgment behind this comparison", key=prefix+"-recall"):
        return
    row = linked[0]
    if len(linked) > 1:
        stamp = st.selectbox("Linked research priority", [p.saved_at for p in linked], key=prefix+"-stamp")
        row = next(p for p in linked if p.saved_at == stamp)
    try:
        plan, review, latest = memory.earlier_judgment(root, row, now)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify the original judgment. The comparison history is still available.")
        return
    st.caption(f"Historical judgment for the priority saved {row.saved_at[:10]} UTC. "
               + ("Check the original evidence again in Business review." if latest else
                  "A later review superseded this judgment."))
    st.text(f"{review.ticker} · {review.saved_at[:10]} UTC · {review.position}\n"
            f"Original explanation · {plan.event}\nAlternative · {plan.question}\n"
            f"{review.reading}\nReason · {review.reason}\n"
            + (f"Revised explanation · {review.revised}\n" if review.revised else "")
            + f"Next check · {review.note}", width="stretch")


def render_priority(st, root, profile, key, candidate, watchlist, checks, now, prefix, focus, *,
                    incumbent=None, origin=None):
    scope = _scope("research-priority", prefix, key)
    incumbents = tuple(p.identity for p in profile.positions if p.identity in watchlist)
    if not incumbents:
        return
    try:
        history, revision = memory.load_priorities(root, now)
    except (ValueError, OSError, RecursionError):
        st.warning("Private research decisions unavailable. The candidate review is still available.")
        return
    if focus:
        _, pair, stamp = focus[:3]
        latest = next((r for r in reversed(history) if r.pair == pair), None)
        if not latest or latest.saved_at != stamp or pair[0] != key or pair[1] not in incumbents:
            st.warning("This comparison changed. Reopen Daily research.")
            return
        st.session_state[scope] = pair[1]
    holding = incumbent or st.selectbox("Compare research priority against a holding", incumbents, index=None,
                                        format_func=lambda k: k[0], key=scope)
    if not holding:
        return
    pair = key, holding
    if not memory.eligible(pair, profile, watchlist):
        return
    records = candidate, watchlist[holding][2]()
    available, issue = memory.comparable(*records)
    try:
        current = tuple(memory.basis(k, r.statement) for k, r in zip(pair, records, strict=True)) if available else None
    except (ValueError, TypeError, AttributeError):
        current, issue = None, "Check the source links and values for both companies."
    prior = [r for r in history if r.pair == pair]
    reports = focus[3] if focus and len(focus) > 3 else None
    if reports and not reports.matches(current):
        st.warning("The expected filing pair is unavailable or changed. Verify the latest statements in Financials.")
        return
    prefix = _scope(scope, holding, revision)
    snapshots = []
    if prior:
        from src.holdings_priority_history import render as render_history
        _history(st, prior[-1], current)
        if reports and reports.interim:
            st.session_state[prefix+"-interim"] = True
        if (prior[-1].candidate.form == "10-K" and current and current[0].form == "10-Q"
                and st.checkbox("Check interim evidence for this annual priority", key=prefix+"-interim")):
            from src.holdings_priority_interim import render as interim
            interim(st, prior[-1], records, tuple(watchlist[k][0] for k in pair), checks, profile, now, prefix)
        render_history(st, prior, current, records, tuple(watchlist[k][0] for k in pair),
                       checks, profile, now, prefix)
        _recall_origin(st, root, prior, now, prefix)
        snapshots.append(("Saved", (prior[-1].candidate, prior[-1].holding)))
    if current:
        snapshots.append(("Now", current))
    if snapshots:
        _table(st, snapshots, prefix)
    if not current:
        st.caption(f"Keep the comparison open. {issue}")
        return
    _price(st, pair, watchlist, records, checks, profile, now, prefix)
    other = next((r for r in reversed(history) if r.lesson and r.pair != pair and r.holding.key == holding
                  and memory.eligible(r.pair, profile, watchlist)), None)
    if other and st.checkbox(f"Recall another comparison with {holding[0]}", key=prefix+"-other"):
        st.text(f"Earlier judgment · {other.candidate.ticker} vs {holding[0]} · {other.saved_at[:10]} UTC\n"
                f"{other.lesson}", width="stretch")
    metrics = [m for m in memory.METRICS if memory.gap(current, m) is not None]
    if not metrics or (prior and current[0].end < prior[-1].candidate.end):
        st.caption("Check the latest common measures before recording a research priority.")
        return
    if not st.checkbox("Record where to spend research time", key=prefix+"-record"):
        return
    token = _scope(prefix, current, _monitor_revision(st),
                   tuple(tuple(s["snapshot_sha256"] for s in r.saves) for r in records))
    st.caption("This private decision concerns research time only. The watchlist company stays outside positions.")
    if origin:
        st.caption("Saving links this comparison to the exact version of the judgment above.")
    focus_name = st.selectbox("Research first", [key[0], holding[0], "Undecided"], index=None, key=token+"-first")
    why = st.text_input("Why this priority?", max_chars=240, key=token+"-why").strip()
    metric = st.selectbox("Measure to revisit", metrics, index=None, key=token+"-metric")
    side = st.selectbox(f"Revisit if {key[0]} is", [f"Above {holding[0]}", f"Below {holding[0]}"],
                        index=None, key=token+"-sign")
    if side and metric:
        gap = memory.gap(current, metric)
        if gap and (gap > 0) == side.startswith("Above"):
            st.caption("Already true today. The next comparison checks whether this remains true.")
    recalled = None
    if focus_name and metric and side:
        from src.holdings_priority_analogies import render as recall_similar
        recalled = recall_similar(st, history, current, metric, side.startswith("Above"), focus_name,
                                  profile, watchlist, now, token)
    extra = challenge.prepare(st, token, current, focus_name, why, metric)
    due = st.date_input("Revisit research priority on (ET)", value=None, min_value=_market_day(now), key=token+"-date")
    lesson = st.text_input("What changed your thinking?", max_chars=240, key=token+"-lesson").strip() if prior else ""
    if extra is None or not all((focus_name, why, metric, side, due)) or (prior and not lesson):
        return
    answers = dict(focus=focus_name, why=why, metric=metric, above=side.startswith("Above"), due=due.isoformat(),
                   lesson=lesson, **extra)
    receipt = _scope(token, answers, recalled)
    checked = st.checkbox("I checked the pair, evidence and revisit condition", key=receipt+"-confirm")
    if st.button("Save research priority", disabled=not checked, key=receipt+"-save") and checked:
        try:
            memory.save_priority(root, profile.revision, revision, records, checks, _monitor_revision(st), current,
                                 origin=origin, **answers)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify the comparison. Check both filing histories and the latest position sheet.")
            return
        st.success("Research priority saved. The review date appears only inside Daily research.")
