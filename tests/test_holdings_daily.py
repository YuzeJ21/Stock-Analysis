"""One in-app agenda from the same private evidence as the drill-down panels."""
from dataclasses import replace
from datetime import timedelta

from src import holdings_alert_rules, holdings_events, holdings_kpi_review, holdings_review_ui
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import _snapshot
from src.research_thesis_journal import append_journal_entry
from test_holdings_events import KEY, _event
from test_holdings_fundamentals import _context
from test_holdings_intelligence import CHALLENGE, THESIS
from test_holdings_review_ui import _NOW, _html, _open


pytest_plugins = ("test_holdings_events",)


def _daily(app):
    return _html(app).split('<section aria-label="Daily research">')[-1].split("</section>")[0]


def test_quarter_priority_groups_operating_declines_and_only_names_peers_for_the_same_filing():
    from types import SimpleNamespace
    from src.company_sec_online_preview import REVENUE_LABELS
    from src.holdings_daily import _quarter_priority, _shared_trigger
    from src.holdings_expectations import ExpectationReview
    from src.holdings_post_earnings import DailyResult, _operating_changes

    review = ExpectationReview("2025-09-30", source_url="https://example.org/filing", accepted_at=_NOW)
    hit = SimpleNamespace(identity=KEY, accepted=_NOW, source=review.source_url)

    def link(peer, **changes):
        trigger = SimpleNamespace(**(vars(hit) | changes))
        return SimpleNamespace(names=(KEY[0], peer), thresholds=(trigger,))

    groups = [link("PEER"), link("PEER"), link("OTHER"), link("OLD", accepted=_NOW - timedelta(days=1)),
              link("YEAR", source="https://example.org/annual"), link("ELSE", identity=("ELSE", "0000006789"))]
    hint = _shared_trigger(KEY, review, groups)
    assert hint.split(" · ")[-1] == "2025-09-30 link with PEER, OTHER"
    assert "PEER" not in _shared_trigger(KEY, None, groups)
    period = SimpleNamespace(revenue_label="Revenue", revenue_yoy_pct=-5.0, operating_margin_pct=4.5,
                             prior_operating_margin_pct=5.0)
    target = DailyResult(review.end, "receipt", *_operating_changes(period))
    priority, details = _quarter_priority(review, target)
    assert priority == (False, 1)
    assert details == ["Quarter ended 2025-09-30", "Revenue −5.00% YoY", "Operating margin −0.50 pp YoY"]
    period.revenue_label = REVENUE_LABELS["SalesRevenueGoodsNet"]
    period.operating_margin_pct = 4.996
    assert _operating_changes(period) == (None, 0)
    assert _quarter_priority(review, replace(target, revenue_yoy=-0.004, margin_change=0)) == ((False, 0), [])


def test_daily_rules_annotate_the_matching_measure_without_turning_an_upside_miss_into_a_shortfall():
    from decimal import Decimal
    from src.holdings_daily import _quarter_priority
    from src.holdings_expectations import ExpectationReview, MatchedEstimate
    from src.holdings_post_earnings import DailyResult
    from test_holdings_expectations import ENTRY

    income = replace(ENTRY, review_when="Below", review_usd="0", low_usd="0", high_usd="12")
    sales = replace(ENTRY, basis="Revenues", review_when="Below", review_usd="8", low_usd="9", high_usd="11")
    review = ExpectationReview(ENTRY.end, figures=(MatchedEstimate(income, Decimal("-1")),
                                                  MatchedEstimate(sales, Decimal("12"))))
    target = DailyResult(ENTRY.end, "receipt", None, None)
    priority, reasons = _quarter_priority(review, target)
    assert priority == (True, 1)
    assert "Net income below threshold (below range)" in " ".join(reasons)
    assert "Revenue above range · Review condition unmet" in reasons
    assert "Checks coincide" not in reasons
    matched = replace(review, figures=(MatchedEstimate(income, Decimal(0)), MatchedEstimate(sales, Decimal(9))))
    assert _quarter_priority(matched, target) == ((False, 0), [])
    open_review = replace(target, assessments=(("Revenue", "Open"), ("Net income", "Confirmed")))
    priority, details = _quarter_priority(matched, open_review)
    assert priority == (False, 0) and details == [
        f"Quarter ended {ENTRY.end}", "Assessment open · Revenue", "Assessment confirmed · Net income"]
    assert _quarter_priority(matched, replace(target, assessments=(("Revenue", "Confirmed"),))) == ((False, 0), [])


def _calendar(root, sheet):
    rev = None
    for pos, offset in zip(sheet.positions, (0, 6, 7, 30), strict=True):
        holdings_events._save(root, sheet.revision, rev, pos.identity, _event(pos.identity, offset))
        rev = holdings_events.announcements(root)[1]


def _coverage(app):
    return next(n.proto.body for n in app.get("html") if "Portfolio research coverage" in n.proto.body)


def test_half_basis_point_rounds_to_the_same_weight_across_research_views(tmp_path, sheet, portfolio):
    from test_holdings_events import _open as open_events, _summary

    tracked, checks = portfolio
    positions = (replace(sheet.positions[0], shares=8001), *sheet.positions[1:])
    current = save_positions("local", tracked, positions, as_of="2026-12-14", project_root=tmp_path)
    for p, price in zip(positions, (100, 300000, 133300, 50000), strict=True):
        key = p.identity
        check = checks[key]
        check["close"] = price
        check["closes"] = [(d, price) for d, _ in check["closes"]]
        if key != KEY:
            check["filing_success_at"] = _NOW.isoformat()
    holdings_events._save(tmp_path, current.revision, None, KEY, _event())
    app = open_events(tmp_path)
    assert "40.00%" in _coverage(app)
    assert "1 of 4 holdings to review · 40.00% of stock value" in _daily(app)
    assert "SEC gaps · 1 of 4 · 40.00% by value" in _daily(app)
    assert "40.00%" in _summary(app) and "40.01%" not in _html(app)


def test_incomplete_and_expired_sec_checks_share_one_dated_exposure_across_overview(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    for check in checks.values():
        check["filing_success_at"] = (_NOW - timedelta(hours=24)).isoformat()
    checks[KEY]["filing_comparison_incomplete"] = True
    other = sheet.positions[1].identity
    checks[other]["filing_success_at"] = (_NOW - timedelta(hours=24, seconds=1)).isoformat()
    app = _open(tmp_path)
    assert "SEC checks</small><strong>2/4" in _coverage(app)
    assert "Comparison incomplete" in _coverage(app) and "Over 24h old" in _coverage(app)
    body = _daily(app)
    assert "SEC gaps · 2 of 4 · 27.16% by value (estimate)" in body
    assert "Comparison incomplete · FICT" in body and "Over 24h old · MOCK" in body
    assert "0 of 4 holdings to review" in body
    checks[other]["price_status"] = "stale"
    app.run()
    assert "SEC gaps · 2 of 4" in _daily(app) and "by value" not in _daily(app)
    checks[other].update(price_status="checked", filing_success_at=_NOW.isoformat())
    checks[KEY]["filing_comparison_incomplete"] = False
    app.run()
    assert "SEC gaps" not in _daily(app) and "SEC checks</small><strong>4/4" in _coverage(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def test_research_coverage_excludes_retained_checks_and_unheld_or_reassigned_names(tmp_path, sheet, portfolio,
                                                                                  monkeypatch):
    tracked, checks = portfolio
    for row in checks.values():
        row["filing_success_at"] = _NOW.isoformat()
    checks["MOCK", "0000009999"] = dict(filing_status="unavailable")
    second = sheet.positions[1].identity
    checks[second]["filing_success_at"] = (_NOW + timedelta(seconds=1)).isoformat()
    current = save_positions("local", tracked, sheet.positions[:-1], project_root=tmp_path, as_of="2026-12-14")
    snapshot = _snapshot(_context())
    monkeypatch.setattr(holdings_review_ui, "_apply_prior_filing_checks",
                        lambda *a, **k: ({KEY: snapshot["context"]["filing_inventory"]}, {KEY}))
    app = _open(tmp_path)
    assert "SEC checks</small><strong>1/3" in _coverage(app)
    assert "SEC gaps · 2 of 3 · 47.52% by value" in _daily(app)
    assert "(estimate)" not in _daily(app) and "TEST" not in _daily(app)
    assert "Comparison incomplete · FICT" in _daily(app) and "Check needed · MOCK" in _daily(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_same_holding_counts_once_across_signals_and_opens_detail_without_writes(tmp_path, sheet, portfolio,
                                                                                monkeypatch):
    _calendar(tmp_path, sheet)
    tracked, checks = portfolio
    keys = tuple(p.identity for p in sheet.positions)
    holdings_kpi_review._save(tmp_path, keys, {KEY: "revenue"}, None, rules={KEY: ("Quarter above", "120")})
    saved = {KEY: _snapshot(_context())}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: (saved, {}, set()))
    journal = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    append_journal_entry(journal, THESIS)
    append_journal_entry(journal, replace(CHALLENGE, source="Issuer", source_ref="Annual report",
                                           source_published_at=THESIS.recorded_at))
    original = journal.read_bytes()
    app = _open(tmp_path)
    body = _daily(app)
    assert "Daily research · 2026-12-15 ET" in body and "2 of 4 holdings" in body
    assert "27.16% of stock value (estimate)" in body
    assert body.count("<strong>FICT</strong>") == 1 and "New conflicting evidence" in body
    assert "KPI threshold met" in body and "Earnings today" in body and "2026-12-21" in body
    assert "2026-12-22" not in body and CHALLENGE.summary not in body
    app.button(key="hp-daily-intelligence").click().run()
    assert not app.exception and any(CHALLENGE.summary in t.value for t in app.text)
    assert _daily(app) == body
    app.button(key="hp-daily-events").click().run()
    assert not app.exception and "7 days · through" in _html(app)
    checks[KEY]["price_status"] = "stale"
    app.run()
    assert not app.exception and "27.16%" not in _daily(app) and "Earnings today" in _daily(app)
    assert "FICT" in _daily(app) and "Price checks" in _daily(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet
    assert journal.read_bytes() == original


def _shared_kpi(tmp_path, sheet, portfolio, monkeypatch):
    from datetime import datetime
    from src import holdings_hypothesis_store as store, online_research_context_store as research_store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _Clock
    from test_holdings_watchlist_fit import _research

    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    ids = tuple(p.identity for p in profile.positions)
    first, second, third, _ = ids
    snapshot, inventory = _research(first, _context(), _NOW.isoformat())
    monkeypatch.setattr(research_store, "datetime", _Clock)
    snapshot = research_store.save_research_context(snapshot["context"], profile_key="local", ticker=first[0],
                                                    sec_cik=first[1], project_root=tmp_path)
    checks[first]["filing_success_at"] = _NOW.isoformat()
    retained = []

    def research(warn, issuers, scope, *, history=None):
        if history is not None:
            history[first] = [snapshot, *retained]
        return {first: snapshot}, {first: inventory}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    notes = {first: _summary("Capital spending declined."), second: _summary("Data center sales increased."),
             third: _summary("Data center orders were flat.")}
    day = datetime.fromisoformat(THESIS.recorded_at).date()
    for note in notes.values():
        note["released"] = day
        note["facts"] = [(day, text, url) for _, text, url in note["facts"]]
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **k: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, ids, notes)
    journal = notes_paths(CompanyNotesScope("local", *first), project_root=tmp_path).journal
    append_journal_entry(journal, THESIS)
    accepted = datetime.fromisoformat(inventory["latest"]["annual"]["accepted_at"])
    for peer, event, when in ((second, "Earlier capacity assumption", accepted - timedelta(days=1)),
                              (third, "Later spending assumption", accepted)):
        monkeypatch.setattr(store, "_now", lambda when=when: when)
        links = tuple(store.HypothesisLink(*k, "Capacity constraint", "Backlog contracts", evidence[k])
                      for k in (first, peer))
        store.save_hypothesis(tmp_path, question, event, links, profile_revision=profile.revision,
                              revision=store.load_hypotheses(tmp_path)[1])
    monkeypatch.setattr(store, "_now", lambda: _NOW)

    def rule(amount):
        holdings_kpi_review._save(tmp_path, ids, {first: "operating_income_ratio"},
                                  holdings_kpi_review.preferences(tmp_path)[2], rules={first: ("Year below", amount)})

    rule("14")
    return profile, inventory, retained, rule, journal


def test_later_checked_kpi_opens_the_original_link_and_rechecks_the_rule_before_showing_it(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_hypothesis_store as store
    from test_holdings_review_ui import _section
    from test_holdings_watchlist_fit import _research

    profile, inventory, retained, rule, journal = _shared_kpi(tmp_path, sheet, portfolio, monkeypatch)
    first, second = (p.identity for p in profile.positions[:2])
    _, checks = portfolio
    records = store.load_hypotheses(tmp_path), journal.read_bytes()
    app = _open(tmp_path)
    assert "Shared assumption · Later filing met my KPI threshold" in _daily(app)
    assert "KPI threshold met" not in _daily(app) and "1 of 4 holdings" in _daily(app)
    assert "Review shared assumption · FICT, MOCK" == app.button(key="hp-daily-hypothesis").label
    assert not any(s.label == "Assumptions to revisit" for s in app.selectbox)
    app.button(key="hp-daily-intelligence").click().run()
    assert any("after your thesis or review" in c.value and "2026-03-01" in c.value for c in app.caption)
    rule("15")  # Still a hit, but no longer the rule that prompted the click.
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("Shared assumptions changed" in w.value for w in app.warning)
    assert not any(t.value == "Earlier capacity assumption" for t in app.text)
    _section(app, "Overview")
    checks[second]["price_status"] = "stale"
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any(t.value == "Earlier capacity assumption" for t in app.text)
    assert not any(t.value == "Later spending assumption" for t in app.text)
    assert any("FICT" in t.value and "year below 15" in t.value and "13.333333" in t.value for t in app.text)
    assert any("KPI source" in b.label and b.proto.url == inventory["latest"]["annual"]["source_url"]
               for b in app.get("link_button"))
    assert not any(b.label.startswith("I reviewed the links and KPI") for b in app.checkbox)
    checks[second]["price_status"] = "checked"
    app.session_state["hp-drivers"] = True
    app.run()
    consent = next(b for b in app.checkbox if b.label.startswith("I reviewed the links and KPI"))
    assert "Stock weights linked to KPI prompts" not in _html(app)
    consent.check()
    app.session_state["hp-drivers"] = True
    app.run()
    assert not app.exception and "Stock weights linked to KPI prompts" in _html(app)
    refreshed = checks[second]
    refreshed["close"] += 1
    refreshed["closes"][-1] = (refreshed["close_date"], refreshed["close"])
    app.session_state["hp-drivers"] = True
    app.run()
    assert not app.exception and "Stock weights linked to KPI prompts" not in _html(app)
    assert any(t.value == "Earlier capacity assumption" for t in app.text)
    next(b for b in app.checkbox if b.label.startswith("I reviewed the links and KPI")).check()
    app.session_state["hp-drivers"] = True
    app.run()
    assert "Stock weights linked to KPI prompts" in _html(app)
    rule("16")
    app.session_state["hp-drivers"] = True
    app.run()
    assert not app.exception and "Stock weights linked to KPI prompts" not in _html(app)
    assert any("year below 16" in t.value for t in app.text)
    _section(app, "Overview")
    for stamp in ((_NOW - timedelta(minutes=1)).isoformat(), (_NOW - timedelta(days=2)).isoformat()):
        checks[first]["filing_success_at"] = stamp
        app.run()
        assert not app.exception and not any(b.key == "hp-daily-hypothesis" for b in app.button)
    checks[first]["filing_success_at"] = _NOW.isoformat()
    other = _context()
    current = next(p for p in other["business_trend"]["periods"] if p["period_end"] == "2025-12-31")
    current["fields"]["operating_income"]["value"] = 50
    retained.append(_research(first, other, _NOW.isoformat())[0])
    app.run()
    assert not app.exception and "FICT KPI unavailable" in _daily(app)
    assert not any(b.key == "hp-daily-hypothesis" for b in app.button)
    retained.clear()
    rule("13")
    app.run()
    assert not app.exception and not any(b.key == "hp-daily-hypothesis" for b in app.button)
    assert records == (store.load_hypotheses(tmp_path), journal.read_bytes())


def test_record_a_kpi_interpretation_for_one_link_with_a_fresh_click_and_reopen_it_on_change(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_hypothesis_store as store, holdings_test_review_store as memory
    from test_holdings_review_ui import _capture_reports, _section
    from test_holdings_profile import _path

    tracked, checks = portfolio
    profile, _, _, rule, journal = _shared_kpi(tmp_path, sheet, portfolio, monkeypatch)
    original = store.load_hypotheses(tmp_path), journal.read_bytes()
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    checks[profile.positions[1].identity]["price_status"] = "stale"
    reports = _capture_reports(monkeypatch)
    app = _open(tmp_path)
    app.button(key="hp-daily-hypothesis").click().run()
    note = "Lower margin may reflect different segments. <script>private</script>"

    def run():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception

    def prepare():
        next(t for t in app.text_input if t.label == "What does the FICT KPI mean for this assumption?").input(note)
        run()
        assert next(b for b in app.button if b.label == "Record FICT KPI review").disabled
        next(c for c in app.checkbox if c.label == "I checked the FICT KPI against the filing and my test").check()
        run()
        button = next(b for b in app.button if b.label == "Record FICT KPI review")
        assert not button.disabled
        return button

    button = prepare()
    rule("15")
    button.click()
    run()
    assert memory.load_test_reviews(tmp_path, kpi=True) == ((), None)
    prepare().click()
    run()
    reviews, _ = memory.load_test_reviews(tmp_path, kpi=True)
    assert len(reviews) == 1 and reviews[0].interpretation == note and "year below 15" in reviews[0].reading
    assert memory.load_test_reviews(tmp_path) == ((), None)
    run()
    assert any(note in t.value and "KPI reviewed" in t.value for t in app.text)
    assert not any(b.label == "Record FICT KPI review" for b in app.button)
    _section(app, "Overview")
    assert "Shared assumption" not in _daily(app) and "KPI threshold met" in _daily(app)
    assert reports and all("Lower margin may" not in data for data in [*reports, _html(app)])
    rule("16")
    app.run()
    assert "Shared assumption · Later filing met my KPI threshold" in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert any("Previous KPI review" in t.value and "year below 15" in t.value and note in t.value for t in app.text)
    assert any("year below 16" in t.value for t in app.text) and note not in _html(app)
    assert next(b for b in app.button if b.label == "Record FICT KPI review").disabled
    _section(app, "Overview")
    rule("15")
    path = _path(tmp_path).with_name(memory._KPI_FILE)
    path.write_bytes(b"broken")
    app.run()
    assert "Shared assumption · Later filing met my KPI threshold" in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert any("Cannot verify earlier KPI reviews" in item.value for item in app.warning)
    assert path.read_bytes() == b"broken" and not any(b.label == "Record FICT KPI review" for b in app.button)
    assert original == (store.load_hypotheses(tmp_path), journal.read_bytes())
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_estimate_draft_compares_one_company_kpi_with_its_thesis_and_rechecks_at_save(
        tmp_path, sheet, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_expectations as forecasts
    from test_holdings_review_ui import _section

    profile, inventory, _, rule, journal = _shared_kpi(tmp_path, sheet, portfolio, monkeypatch)
    original = journal.read_bytes()
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    app = _open(tmp_path)
    _section(app, "Financials")

    def run():
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    def control(group, label):
        return next(w for w in group if w.label == label)

    run()
    control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    label = "Compare the latest FICT KPI with my thesis"
    assert not control(app.checkbox, label).value
    control(app.checkbox, label).check()
    run()
    assert any("Threshold met" in w.value and "Gap narrowed" in w.value and "Operating margin" in w.value
               for w in app.text)
    assert any(b.proto.url == inventory["latest"]["annual"]["source_url"] and "KPI filing" in b.label
               for b in app.get("link_button"))
    assert any("same filing reports both periods" in c.value for c in app.caption)
    assert not control(app.text_input, "What has to be true for this estimate? (optional)").value

    def save():
        control(app.button, "Save my expectation").click()
        run()
        return forecasts.expectations(tmp_path)[0]

    control(app.text_input, "My expectation in full USD").set_value("22")
    rule("13")
    assert not save() and any("KPI review changed" in w.value for w in app.warning)
    assert not control(app.checkbox, label).value
    assert control(app.text_input, "My expectation in full USD").value == "22"
    control(app.checkbox, label).check()
    run()
    assert any("Threshold not met" in w.value and "Operating margin" in w.value for w in app.text)
    # A second tab changes the rule between rendering and acquiring the write lock.
    write = forecasts._save

    def change_before_write(*args, **kwargs):
        rule("12")
        return write(*args, **kwargs)

    with monkeypatch.context() as racing:
        racing.setattr(forecasts, "_save", change_before_write)
        assert not save() and any("KPI review changed" in w.value for w in app.warning)
    run()
    control(app.checkbox, label).check()
    run()
    locked, = save()
    assert locked.usd == "22" and not locked.reason and not locked.thesis_ref and not locked.measure_ref
    assert journal.read_bytes() == original and load_position_profile(
        "local", portfolio[0], project_root=tmp_path) == profile


def test_estimate_draft_rechecks_the_shared_kpi_review_and_never_copies_the_interpretation(
        tmp_path, sheet, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_expectations as forecasts, holdings_test_review_store as memory
    from src.holdings_hypothesis_store import load_hypotheses
    from test_holdings_review_ui import _section

    tracked, checks = portfolio
    profile, inventory, _, rule, _ = _shared_kpi(tmp_path, sheet, portfolio, monkeypatch)
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    first = profile.positions[0].identity
    snapshot = memory.list_research_contexts(profile_key="local", ticker=first[0], sec_cik=first[1],
                                             project_root=tmp_path)[0]
    hit = holdings_kpi_review.recheck_thresholds(tmp_path, tracked[:1], {first: snapshot}, {first: inventory},
                                                checks, {first: "Checked"}, _NOW)[first]
    rows, revision = load_hypotheses(tmp_path)
    note = "Look for a change in utilization before assuming margin recovery."
    memory.save_kpi_review(tmp_path, rows[0], hit, note, evidence_sha256=memory.kpi_digest(rows[0], hit),
                           profile_revision=profile.revision, history_revision=revision,
                           monitor_revision=None, revision=None)
    records = memory.load_test_reviews(tmp_path, kpi=True)
    app = _open(tmp_path)
    _section(app, "Financials")

    def run():
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    def control(group, label):
        return next(w for w in group if w.label == label)

    run()
    control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    label = "Revisit my FICT KPI review before forecasting"
    assert not any("Compare the latest FICT KPI" in w.label for w in app.checkbox)
    assert not any(note in w.value for w in app.text)
    control(app.checkbox, label).check()
    run()
    assert any(note in w.value and "Backlog contracts" in w.value and "Earlier capacity assumption" in w.value
               for w in app.text)
    assert any(b.proto.url == hit.source and "KPI review" in b.label for b in app.get("link_button"))
    assert not control(app.text_input, "What has to be true for this estimate? (optional)").value
    control(app.text_input, "My expectation in full USD").set_value("22")
    rule("16")
    control(app.button, "Save my expectation").click()
    run()
    assert forecasts.expectations(tmp_path)[0] == () and any("KPI review changed" in w.value for w in app.warning)
    assert not any(note in w.value for w in app.text)
    assert control(app.text_input, "My expectation in full USD").value == "22"
    rule("14")
    run()
    assert not control(app.checkbox, label).value
    app.selectbox(key="hp-expectation-issuer").select(profile.positions[1].identity)
    run()
    control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    assert not any(c.label == label for c in app.checkbox)
    app.selectbox(key="hp-expectation-issuer").select(first)
    run()
    control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    control(app.checkbox, label).check()
    run()
    control(app.text_input, "My expectation in full USD").set_value("25")
    control(app.button, "Save my expectation").click()
    run()
    locked, = forecasts.expectations(tmp_path)[0]
    assert locked.usd == "25" and not locked.reason and not locked.lesson_ref and not locked.alternative
    assert note not in repr(locked)
    assert memory.load_test_reviews(tmp_path, kpi=True) == records


def test_overlap_counts_each_trigger_once_and_excludes_hypotheses_without_a_later_hit(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_hypothesis_store as store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _section

    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second, third, fourth = [p.identity for p in profile.positions]
    notes = {k: _summary("Data center sales increased.") for k in checks}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes.keys(), notes)
    for n, names in enumerate(((first, second), (first, third), (third, fourth))):
        when = _NOW - timedelta(days=5 - n)
        monkeypatch.setattr(store, "_now", lambda when=when: when)
        links = tuple(store.HypothesisLink(*k, "Sales", "Fewer orders", evidence[k]) for k in names)
        store.save_hypothesis(tmp_path, question, f"Demand case {n}", links, profile_revision=profile.revision,
                              revision=store.load_hypotheses(tmp_path)[1])
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    rows = store.load_hypotheses(tmp_path)
    hit = holdings_kpi_review.CheckedThreshold(first, _NOW - timedelta(days=2), "Sales above 100",
                                               "https://example.org/filing", None, "a", "b", "c" * 64, _NOW, (1,))
    hits = {first: hit}
    monkeypatch.setattr(holdings_kpi_review, "recheck_thresholds", lambda *args: hits)
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Stock weights linked to KPI prompts" in h.proto.body)

    def approve():
        next(w for w in app.checkbox if w.label == "I reviewed the selected links and current disclosures").check()
        return render()

    render()
    app.checkbox(key="hp-business-overlap").check()
    render()
    next(w for w in app.multiselect if w.label == "Assumptions to compare").set_value([0, 1, 2])
    assert not render() and sum("KPI source" in w.label for w in app.get("link_button")) == 1
    table = approve()
    assert all(v in table for v in ("FICT", "$121.00", "8.58%", "MOCK, SAMP", "$685.00", "48.58%"))
    assert "TEST" not in table
    hits[second] = replace(hit, identity=second)
    assert not render()
    table = approve()
    assert all(v in table for v in ("FICT, MOCK", "$383.00", "27.16%", "SAMP", "$423.00"))
    checks[fourth]["price_status"] = "stale"
    assert not render()
    assert store.load_hypotheses(tmp_path) == rows


def test_changed_shared_assumption_opens_exact_saved_reasoning_with_fresh_review(tmp_path, sheet, portfolio,
                                                                              monkeypatch):
    from src.holdings_hypothesis_store import HypothesisLink, load_hypotheses, save_hypothesis
    from src.holdings_hypothesis_ui import disclosure_digest
    from src.holdings_drivers import note_rows
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _capture_reports, _section

    tracked, checks = portfolio
    current = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second, third, _ = [p.identity for p in current.positions]
    notes = {first: _summary("Capital spending may fall."), second: _summary("Data center revenue grew."),
             third: _summary("Data center deliveries held steady.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **k: (notes, []))
    downloads = _capture_reports(monkeypatch)
    question = "Infrastructure spending across holdings"

    def link(key):
        evidence = disclosure_digest(notes[key]["status"],
                                     note_rows(notes[key], focus=("Capital spending", "Data center")))
        return HypothesisLink(*key, "Private role", "Private disproof", evidence)

    def save(event, key):
        revision = load_hypotheses(tmp_path)[1]
        save_hypothesis(tmp_path, question, event, (link(first), link(key)),
                        profile_revision=current.revision, revision=revision)

    save("Original idea", second)
    save("Different idea", third)
    records = load_hypotheses(tmp_path)
    app = _open(tmp_path)
    assert "Shared assumption" not in _daily(app)
    notes[second] = _summary("Data center revenue fell.")
    app.run()
    assert "1 of 4 holdings to review" in _daily(app)
    assert "MOCK</strong> · Shared assumption" in _daily(app)
    assert not any(w.key == "hp-daily-events" for w in app.button)
    assert not any("Private disproof" in d or "Original idea" in d for d in downloads)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"
    assert app.selectbox(key="hp-driver-question").value == question
    assert any(t.value == "Original idea" for t in app.text)
    assert any("Changed disclosures · MOCK" in w.value for w in app.warning)
    assert not any(w.value for w in app.checkbox if "Include " in w.label)
    assert not any(w.value == "Different idea" for w in app.text)
    _section(app, "Overview")
    checks[second]["price_status"] = "stale"
    app.run()
    assert "Shared assumption" in _daily(app) and "of stock value" not in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any(t.value == "Original idea" for t in app.text)
    assert not any(b.label == "Start from saved hypothesis" for b in app.button)
    _section(app, "Overview")
    notes[second] = _summary("Data center revenue unchanged.")
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("Shared assumptions changed" in w.value for w in app.warning)
    assert not any(w.value == "Original idea" for w in app.text)
    assert load_hypotheses(tmp_path) == records
    save("Original idea", second)
    _section(app, "Overview")
    assert "Shared assumption" not in _daily(app)
    notes[second] = _summary("Data center revenue grew.")
    app.run()
    assert "Shared assumption" not in _daily(app)

    def reopen():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception

    _section(app, "Financials")
    reopen()
    app.selectbox(key="hp-driver-question").select(question)
    reopen()
    app.checkbox(key="hp-driver-shared").check()
    reopen()
    assert any("reasoning match version #1" in c.value for c in app.caption)
    assert any("Changed disclosures · MOCK" in w.value for w in app.warning)
    next(w for w in app.checkbox if w.label == "Compare saved reasoning").check()
    reopen()
    assert any("Comparing #1" in c.value and "with #3" in c.value for c in app.caption)
    assert not any("Different idea" in t.value for t in app.text)
    _section(app, "Overview")
    # Only the first issuer differs from the most recent version of both ideas.
    notes[second] = _summary("Data center revenue unchanged.")
    notes[first] = _summary("Capital spending may rise.")
    app.run()
    assert "1 of 4 holdings to review" in _daily(app) and _daily(app).count("Shared assumption") == 1
    assert len(app.selectbox(key="hp-daily-assumptions").options) == 2
    app.selectbox(key="hp-daily-assumptions").select_index(1).run()
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any(w.value == "Different idea" for w in app.text)


def test_same_day_prompt_stays_with_one_assumption_as_other_leads_clear(tmp_path, sheet, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_hypothesis_store as store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _capture_reports

    tracked, _ = portfolio
    sheet = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second = [p.identity for p in sheet.positions[:2]]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center orders grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    downloads = _capture_reports(monkeypatch)
    question = "Infrastructure spending across holdings"
    digests = _displayed_evidence(question, notes, notes)
    tests = ("Bookings recover.", "Shipments decline.", "Discounts widen.")
    saves = []
    for index, test in enumerate(tests):
        stamp = _NOW.replace(month=5, day=1, hour=12, minute=1, second=2, microsecond=index)
        monkeypatch.setattr(store, "_now", lambda stamp=stamp: stamp)
        links = (store.HypothesisLink(*first, "Private role", f"Personal check. {test}", digests[first]),
                 store.HypothesisLink(*second, "Private role", "New customers.", digests[second]))
        saves.append(store.save_hypothesis(tmp_path, question, f"Private event {index}", links,
                                           profile_revision=sheet.revision, revision=store.load_hypotheses(tmp_path)[1]))
        notes[first]["facts"].append((date(2026, 6, 1), test, f"https://example.org/later-{index}"))
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    app = _open(tmp_path)
    key = "hp-daily-assumptions"
    menu = app.selectbox(key=key)
    assert len(set(menu.options)) == 3
    menu.select_index(1).run()
    chosen = app.selectbox(key=key).options[1]
    notes[first]["facts"].pop()
    app.run()
    assert not app.exception and app.selectbox(key=key).index == 0
    assert app.selectbox(key=key).value == saves[1].saved_at
    assert "12:01:02.000001 UTC" in chosen and "FICT wording match" in chosen
    assert downloads and all(test not in chosen and test not in _daily(app) for test in tests)
    for surface in [chosen, _daily(app), *downloads]:
        for private in ("Private event", "Private role", "Personal check."):
            assert private not in surface
    notes[first]["facts"].pop()
    app.run()
    assert not app.exception and app.selectbox(key=key).value is None
    assert not any(b.key == "hp-daily-hypothesis" for b in app.button)
    app.selectbox(key=key).select_index(0).run()
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any(t.value == "Private event 0" for t in app.text)
    assert tuple(saves) == store.load_hypotheses(tmp_path)[0]


def test_missing_topic_or_disclosure_keeps_the_original_test_visible_only_while_held(tmp_path, sheet, portfolio,
                                                                                   monkeypatch):
    from src.holdings_hypothesis_store import HypothesisLink, load_hypotheses, save_hypothesis
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _section

    tracked, _ = portfolio
    current = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second, third, _ = [p.identity for p in current.positions]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center orders grew."),
             third: _summary("Data center revenue fell.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **k: (notes, []))
    question = "Infrastructure spending across holdings"
    digests = _displayed_evidence(question, notes, notes)
    links = tuple(HypothesisLink(*key, "Original role.", "Check new orders.", digests[key]) for key in (first, second))
    save_hypothesis(tmp_path, question, "Lower spending.", links, profile_revision=current.revision, revision=None)
    untouched = load_hypotheses(tmp_path)
    notes[second] = _summary("Gross margin doubled.")
    app = _open(tmp_path)
    assert "MOCK</strong> · Shared assumption · Missing disclosure match" in _daily(app)
    assert "Check new orders." not in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("MOCK · No matching topic" in w.value for w in app.caption)
    assert any("Check new orders." in w.value for w in app.text)
    assert not any(b.label == "Start from saved hypothesis" for b in app.button)
    assert not any(w.value for w in app.checkbox if w.key == "hp-driver-shared")
    notes.clear()
    _section(app, "Overview")
    assert "2 of 4 holdings to review" in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("MOCK · No local disclosure" in w.value for w in app.caption)
    assert any("Check new orders." in w.value for w in app.text)
    save_positions("local", tracked, sheet.positions[1:], as_of="2026-12-14", project_root=tmp_path)
    _section(app, "Overview")
    assert "Shared assumption" not in _daily(app)
    assert not any(b.key == "hp-daily-hypothesis" for b in app.button)
    assert load_hypotheses(tmp_path) == untouched


def test_later_disproof_wording_outside_the_topic_is_a_separate_dated_lead(tmp_path, sheet, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_hypothesis_store as store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _section

    tracked, _ = portfolio
    current = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second = [p.identity for p in current.positions[:2]]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center orders grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **k: (notes, []))
    question = "Infrastructure spending across holdings"
    digests = _displayed_evidence(question, notes, notes)
    links = (store.HypothesisLink(*first, "Construction slows.", "Bookings recover.", digests[first]),
             store.HypothesisLink(*second, "Orders decline.", "Orders rise.", digests[second]))
    with monkeypatch.context() as clock:
        clock.setattr(store, "_now", lambda: _NOW.replace(month=5, day=1))
        store.save_hypothesis(tmp_path, question, "Spending slows.", links,
                              profile_revision=current.revision, revision=None)
    saved = store.load_hypotheses(tmp_path)
    notes[first]["facts"].append((date(2026, 5, 1), "Bookings recover.", "https://example.org/same"))
    notes[second]["facts"].append((date(2026, 5, 5), "Bookings recover. Orders rise.", "https://example.org/other"))
    app = _open(tmp_path)
    assert "Shared assumption" not in _daily(app)
    note = "Bookings did not recover."
    notes[first]["facts"].append((date(2026, 6, 1), note, "https://example.org/later"))
    assert _displayed_evidence(question, notes, notes) == digests
    app.run()
    assert "FICT</strong> · Shared assumption · Later note matches test wording" in _daily(app)
    assert "Disclosure text or status changed" not in _daily(app) and note not in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("Bookings recover." in t.value for t in app.text)
    assert not next(c for c in app.checkbox if "later notes" in c.label).value
    assert not any("Changed disclosures" in w.value for w in app.warning)
    _section(app, "Overview")
    notes[first]["facts"][-1] = (date(2026, 6, 1), "Bookings recover.", "https://example.org/later")
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("Shared assumptions changed" in w.value for w in app.warning)
    notes[first]["eps_conflict"] = True
    _section(app, "Overview")
    assert "Shared assumption" not in _daily(app)
    assert store.load_hypotheses(tmp_path) == saved


def test_daily_wording_review_is_private_per_issuer_and_reopens_on_changed_passages(
        tmp_path, sheet, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_hypothesis_store as store, holdings_test_review_store as memory
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_review_ui import _section

    tracked, checks = portfolio
    current = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second = [p.identity for p in current.positions[:2]]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center orders grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **k: (notes, []))
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    question = "Infrastructure spending across holdings"
    digests = _displayed_evidence(question, notes, notes)
    links = (store.HypothesisLink(*first, "Expansion slows.", "Bookings grew.", digests[first]),
             store.HypothesisLink(*second, "Orders rise.", "Renewals rose.", digests[second]))
    monkeypatch.setattr(store, "_now", lambda: _NOW.replace(month=5, day=1))
    store.save_hypothesis(tmp_path, question, "Spending falls.", links,
                          profile_revision=current.revision, revision=None)
    original = store.load_hypotheses(tmp_path)
    today = date(2026, 6, 1)
    notes[first]["facts"].extend([(today, "Bookings grew.", "https://example.org/a"),
                                  (today, "Bookings fell.", "https://example.org/b"),
                                  (today, "Bookings were previously flat.", "https://example.org/c")])
    notes[second]["facts"].append((today, "Renewals rose.", "https://example.org/d"))
    checks[first]["price_status"] = "stale"
    owner_note = "Scope differs. <script>keep this private</script>"
    cue = "Shared assumption · Later note matches test wording"
    app = _open(tmp_path)

    def run():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception

    def inspect():
        app.button(key="hp-daily-hypothesis").click().run()
        assert not app.exception
        prompt = next(c for c in app.checkbox if "later notes" in c.label)
        prompt.check()
        run()

    def control(group, label):
        return next(w for w in group if w.label == label)

    def enter():
        control(app.text_input, "My interpretation of the FICT passages").set_value(owner_note)
        run()
        assert control(app.button, "Record FICT review").disabled
        control(app.checkbox, "I checked all 3 FICT passages against their sources").check()
        run()
        assert not control(app.button, "Record FICT review").disabled

    assert _daily(app).count(cue) == 2
    inspect()
    assert all(any(passage in w.value for w in app.text) for _, passage, _ in notes[first]["facts"][1:])
    assert not any(b.label == "Start from saved hypothesis" for b in app.button)
    enter()
    notes[first]["facts"][-1] = (today, "Bookings were flat in May.", "https://example.org/c")
    control(app.button, "Record FICT review").click()
    run()
    assert memory.load_test_reviews(tmp_path) == ((), None)
    next(c for c in app.checkbox if "later notes" in c.label).check()
    run()
    other = "Renewals are still unclear."
    control(app.text_input, "My interpretation of the MOCK passages").set_value(other)
    enter()
    control(app.checkbox, "I checked the MOCK passage against its source").check()
    run()
    control(app.button, "Record FICT review").click()
    run()
    saved = memory.load_test_reviews(tmp_path)
    assert len(saved[0]) == 1 and saved[0][0].identity == first
    run()
    assert control(app.text_input, "My interpretation of the MOCK passages").value == other
    assert control(app.button, "Record MOCK review").disabled
    app = _open(tmp_path)
    assert _daily(app).count(cue) == 1 and "MOCK</strong> · " + cue in _daily(app) and owner_note not in _daily(app)
    inspect()
    assert any(owner_note in t.value for t in app.text) and not any(owner_note in w.value for w in app.markdown)
    assert not any(b.label == "Record FICT review" for b in app.button)
    notes[first]["facts"][0] = (today, "Capital spending fell.", "https://example.org/revised")
    _section(app, "Overview")
    assert _daily(app).count(cue) == 1 and "Disclosure text or status changed" in _daily(app)
    notes[first]["facts"][-1] = (today, "Bookings were flat in May.", "https://example.org/new-source")
    app.run()
    assert _daily(app).count(cue) == 2
    inspect()
    assert any("Previous interpretation" in t.value and owner_note in t.value for t in app.text)
    assert not control(app.text_input, "My interpretation of the FICT passages").value
    assert memory.load_test_reviews(tmp_path) == saved and store.load_hypotheses(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_portfolio_limits_stay_separate_and_failed_checks_do_not_look_clear(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, profile.revision, None, {"largest": "30", "top_two": "90"},
                                    {KEY: (None, "25")})
    app = _open(tmp_path)
    body = _daily(app)
    assert "Largest weight" in body and "42.84%" in body and "Top two weights" not in body
    assert "0 of 4 holdings" in body and "FICT P/E" in body and "Unavailable" in body
    assert "0.00% of stock value" not in body
    assert "No entered earnings dates" in body
    app.button(key="hp-daily-alerts").click().run()
    assert not app.exception and "Portfolio alert readings" in _html(app) and _daily(app) == body
    checks[KEY]["last_split"] = str(_NOW.date())
    app.run()
    assert not app.exception and "42.84%" not in _daily(app)
    assert "Unavailable" in _daily(app) and "Top two weights" in _daily(app)
    assert not any(b.key == "hp-daily-risk" for b in app.button)


def _risk_review(app):
    assert not app.exception
    return next((node.proto.body for node in app.get("html")
                 if 'aria-label="Limits opened from Daily research"' in node.proto.body), "")


def test_daily_risk_rechecks_the_actual_limit_across_stress_changes_and_navigation(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, profile.revision, None, {"largest": "40", "top_two": "90"},
                                    {KEY: (None, "25")})
    saved = holdings_alert_rules.load_rules(tmp_path)
    app = _open(tmp_path)
    app.button(key="hp-daily-risk").click().run()
    table = _risk_review(app)
    assert app.radio(key="hp-section").value == "Stress test"
    assert "Still above" in table and "TEST" in table and "42.84%" in table
    assert "Top two" not in table and "P/E" not in table
    app.slider(key="hp-shock").set_value(-80).run()
    assert _risk_review(app) == table
    # A lower verified close for the leading holding puts the same limit back in range.
    last = checks[sheet.positions[-1].identity]
    last["close"] = last["closes"][-1][1] * 0.75
    last["closes"][-1] = (last["close_date"], last["close"])
    app.run()
    assert "Now within limit" in _risk_review(app) and "42.84%" not in _risk_review(app)
    app.radio(key="hp-section").set_value("Overview").run()
    assert not any(b.key == "hp-daily-risk" for b in app.button)
    app.radio(key="hp-section").set_value("Stress test").run()
    assert not _risk_review(app)
    assert holdings_alert_rules.load_rules(tmp_path) == saved
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_daily_concentration_reranks_prices_alone_before_using_recorded_shares(tmp_path, sheet, portfolio):
    from test_holdings_risk_mix import _weight_rows

    tracked, checks = portfolio
    old = sheet.positions
    for p in old:
        price = 200 if p == old[2] else 100
        checks[p.identity].update(closes=[("2026-12-14", 100), ("2026-12-15", price)], close=price)
    save_positions("local", tracked, old, as_of="2026-12-14", project_root=tmp_path)
    latest = save_positions("local", tracked, (*old[:-1], replace(old[-1], shares=8)), as_of="2026-12-15",
                            project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, latest.revision, None, {"largest": "46.15", "top_two": "75"}, {})
    app = _open(tmp_path)
    app.button(key="hp-daily-risk").click().run()
    assert "Still above" in _risk_review(app)
    label = "Concentration at the last two closes"
    rows = _weight_rows(_html(app), label)
    assert rows == [
        ["Largest · 46.15%", "TEST · 40.00% · Within", "SAMP · 46.15% · Within", "TEST · 47.06% · Above"],
        ["Top two · 75%", "TEST + SAMP · 70.00% · Within", "SAMP + TEST · 76.92% · Above",
         "TEST + SAMP · 82.35% · Above"]]
    moves = _weight_rows(_html(app), "Stock weight changes since the prior close")
    assert len(moves) == 4
    assert ["TEST", "More", "40.00%", "−9.23 pp", "+16.29 pp", "47.06%", "+7.06 pp"] in moves
    assert ["SAMP", "Unchanged", "30.00%", "+16.15 pp", "−10.86 pp", "35.29%", "+5.29 pp"] in moves
    checks[old[0].identity]["closes"].pop(0)
    app.run()
    assert "Still above" in _risk_review(app) and not _weight_rows(_html(app), label)
    assert not _weight_rows(_html(app), "Stock weight changes since the prior close")
    assert any("prior close" in c.value and "unavailable" in c.value for c in app.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == latest


def test_risk_review_applies_only_rechecked_business_links_and_counts_shared_names_once(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_hypothesis_store as store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_risk_mix import _weight_rows

    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    first, second, third, fourth = [p.identity for p in profile.positions]
    for key, check in checks.items():
        price = 200 if key == third else 100
        check.update(closes=[("2026-12-14", 100), ("2026-12-15", price)], close=price)
    holdings_alert_rules.save_rules(tmp_path, profile.revision, None, {"largest": "45"}, {})
    notes = {k: _summary("Data center demand grew.") for k in checks}
    reads = []

    def disclosures(*args, **kwargs):
        reads.append(1)
        return notes, []

    monkeypatch.setattr(holdings_review_ui, "load_disclosures", disclosures)
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes.keys(), notes)
    for n, keys in enumerate(((first, third), (second, third))):
        stamp = _NOW - timedelta(days=3 - n)
        monkeypatch.setattr(store, "_now", lambda stamp=stamp: stamp)
        links = tuple(store.HypothesisLink(*k, "Private role", "Sales fall.", evidence[k]) for k in keys)
        store.save_hypothesis(tmp_path, question, f"Demand case {n}", links, profile_revision=profile.revision,
                              revision=store.load_hypotheses(tmp_path)[1])
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    saved = store.load_hypotheses(tmp_path)
    app = _open(tmp_path)
    reads.clear()
    app.button(key="hp-daily-risk").click().run()
    assert _risk_review(app) and not reads
    next(c for c in app.checkbox if c.label == "Check shared assumptions behind these weights").check().run()
    assert not app.exception and reads and not any("Private role" in t.value for t in app.text)
    chooser = next(m for m in app.multiselect if m.label == "Focus on a shared business assumption")
    chooser.set_value([r.saved_at for r in saved[0]]).run()

    def rows():
        assert not app.exception
        return _weight_rows(_html(app), "Weight of reviewed business links")

    assert not rows() and any("Private role" in t.value for t in app.text)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    assert len(rows()) == 4
    assert rows()[-2] == ["All selected", "FICT, MOCK, SAMP", "60.00%", "+9.23 pp", "0.00 pp", "69.23%"]
    assert rows()[-1] == ["Other stocks", "TEST", "40.00%", "−9.23 pp", "0.00 pp", "30.77%"]
    checks[fourth]["closes"][0] = ("2026-12-14", 105)
    app.run()
    assert not rows() and "Still above" in _risk_review(app)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    assert rows()[-2][2] == "58.82%"
    checks[third]["filing_comparison_incomplete"] = True
    app.run()
    assert not rows() and "Still above" in _risk_review(app)
    assert not any("Private role" in t.value for t in app.text)
    checks[third]["filing_comparison_incomplete"] = False
    app.run()
    assert not rows()
    next(m for m in app.multiselect if m.label == "Focus on a shared business assumption").set_value(
        [r.saved_at for r in saved[0]]).run()
    assert not rows()
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    assert rows()[-2][2] == "58.82%"
    notes[third] = _summary("Data center demand fell.")
    app.run()
    assert not rows() and not any("Private role" in t.value for t in app.text)
    assert store.load_hypotheses(tmp_path) == saved


def test_risk_handoff_rejects_changed_rules_positions_and_unavailable_closes(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, profile.revision, None, {"largest": "30"}, {})
    app = _open(tmp_path)
    checks[KEY]["last_split"] = str(_NOW.date())
    app.button(key="hp-daily-risk").click().run()
    assert "Unavailable" in _risk_review(app) and "42.84%" not in _risk_review(app)
    checks[KEY]["last_split"] = None
    app.radio(key="hp-section").set_value("Overview").run()
    revision = holdings_alert_rules.load_rules(tmp_path)[2]
    holdings_alert_rules.save_rules(tmp_path, profile.revision, revision, {"largest": "35"}, {})
    app.button(key="hp-daily-risk").click().run()
    assert not _risk_review(app) and any("limit changed" in w.value for w in app.warning)
    app.radio(key="hp-section").set_value("Overview").run()
    save_positions("local", tracked, sheet.positions[1:], as_of="2026-12-14", project_root=tmp_path)
    app.button(key="hp-daily-risk").click().run()
    assert not _risk_review(app) and any("limit changed" in w.value for w in app.warning)
    app.run()
    assert not _risk_review(app) and not any("limit changed" in w.value for w in app.warning)


def test_risk_handoff_opens_only_current_beta_and_respects_manual_collapse(tmp_path, sheet, portfolio, monkeypatch):
    from test_holdings_beta import HISTORY

    tracked, checks = portfolio
    funds = {"SPY": [(d, 100 + i % 5) for i, d in enumerate(HISTORY)]}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    for p in sheet.positions:
        checks[p.identity].update(closes=funds["SPY"].copy(), close=funds["SPY"][-1][1])
    profile = save_positions("local", tracked, sheet.positions, as_of=HISTORY[-1], project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, profile.revision, None, {"spy_beta": "0.75", "qqq_beta": "1"}, {})
    app = _open(tmp_path)
    app.button(key="hp-daily-risk").click().run()
    assert "beta vs SPY" in _risk_review(app) and "QQQ" not in _risk_review(app)
    assert app.checkbox(key="hp-beta").value
    app.checkbox(key="hp-beta").uncheck().run()
    assert _risk_review(app) and not app.checkbox(key="hp-beta").value
    app.radio(key="hp-section").set_value("Overview").run()
    funds.clear()
    app.button(key="hp-daily-risk").click().run()
    assert "Unavailable" in _risk_review(app) and not app.checkbox(key="hp-beta").value


def test_rollover_and_missing_calendar_do_not_turn_old_events_into_new_ones(tmp_path, sheet, portfolio, monkeypatch):
    _calendar(tmp_path, sheet)
    monkeypatch.setattr(holdings_events, "_now", lambda: _NOW + timedelta(hours=4))
    app = _open(tmp_path)
    assert "Daily research · 2026-12-15 ET" in _daily(app) and "Earnings today" in _daily(app)
    monkeypatch.setattr(holdings_events, "_now", lambda: _NOW + timedelta(hours=8))
    app.run()
    assert "Daily research · 2026-12-16 ET" in _daily(app) and "Earnings today" not in _daily(app)
    assert "2026-12-22" in _daily(app)
    monkeypatch.setattr(holdings_events, "announcements", lambda _: (_ for _ in ()).throw(ValueError("private")))
    app.run()
    assert not app.exception and "Earnings calendar unavailable" in _daily(app)
    assert "No entered earnings dates" not in _daily(app) and "2026-12-22" not in _daily(app)


def test_a_removed_issuer_leaves_the_agenda_but_its_private_evidence_survives(tmp_path, sheet, portfolio):
    _calendar(tmp_path, sheet)
    holdings_alert_rules.save_rules(tmp_path, sheet.revision, None, {}, {KEY: ("10", None)})
    calendar = holdings_events.announcements(tmp_path)
    settings = holdings_alert_rules.load_rules(tmp_path)
    before = _daily(_open(tmp_path))
    assert "FICT P/E" in before and "Earnings today" in before
    save_positions("local", portfolio[0], sheet.positions[1:], project_root=tmp_path, as_of="2026-12-14")
    after = _daily(_open(tmp_path))
    assert "1 of 3 holdings" in after and "FICT" not in after and "Earnings today" not in after
    assert holdings_events.announcements(tmp_path) == calendar
    assert holdings_alert_rules.load_rules(tmp_path) == settings


def test_daily_groups_open_filings_and_sheet_changes_per_issuer_and_keeps_deferrals_separate(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_review_inbox
    from test_holdings_profile import _path
    from test_online_filing_context import _inventory

    stocks = sheet.positions
    tracked = portfolio[0]
    second = stocks[1].identity
    holdings_events._save(tmp_path, sheet.revision, None, KEY, _event())
    after = (replace(stocks[0], cost_basis=90), replace(stocks[1], cost_basis=95), *stocks[2:])
    current = save_positions("local", tracked, after, project_root=tmp_path, as_of="2026-12-14")
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {KEY: _inventory()}, set()))
    progress = _path(tmp_path).with_name(holdings_review_inbox._FILE)
    app = _open(tmp_path)
    body = _daily(app)
    assert "2 of 4 holdings to review · 27.16% of stock value" in body
    assert body.count("<strong>FICT</strong>") == 1 and "Earnings 2026-12-18" in body
    assert "1 open filing" in body and body.count("1 position edit") == 2
    assert "Cost basis" not in body and not progress.exists()
    app.button(key="hp-daily-review-inbox").click().run()
    assert not app.exception and not progress.exists()
    app.session_state["hp-review-inbox"] = True
    app.selectbox(key="hp-inbox-issuer").select(second).run()
    assert not app.exception and any("MOCK · Cost basis" in item.value for item in app.text)
    assert not any("FICT · Cost basis" in item.value for item in app.text)
    assert not any("10-K filed" in b.proto.label for b in app.get("link_button"))
    app.session_state["hp-review-inbox"] = True
    next(b for b in app.button if b.label == "Defer").click().run()
    assert not app.exception and "1 of 4 holdings to review · 8.58%" in _daily(app)
    assert "Deferred · MOCK (1)" in _daily(app)
    assert "1 open filing" in _daily(app) and "1 position edit" in _daily(app)
    saved = progress.read_bytes()
    reopened = _open(tmp_path)
    assert _daily(reopened) == _daily(app) and progress.read_bytes() == saved
    reopened.button(key="hp-daily-review-inbox").click().run()
    assert any("FICT · Cost basis" in item.value for item in reopened.text)
    assert reopened.selectbox(key="hp-inbox-issuer").value == ()
    reopened.session_state["hp-review-inbox"] = True
    reopened.radio(key="hp-inbox-state").set_value("Deferred").run()
    reopened.session_state["hp-review-inbox"] = True
    next(b for b in reopened.button if b.label == "Reopen").click().run()
    assert not reopened.exception and "Deferred ·" not in _daily(reopened)
    assert "2 of 4 holdings to review" in _daily(reopened)
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_corrupt_inbox_progress_reports_a_gap_without_exposing_or_overwriting_it(tmp_path, sheet):
    from src import holdings_review_inbox
    from test_holdings_profile import _path

    progress = _path(tmp_path).with_name(holdings_review_inbox._FILE)
    progress.write_bytes(b"untrusted private value")
    progress.chmod(0o600)
    _calendar(tmp_path, sheet)
    app = _open(tmp_path)
    assert "Review inbox unavailable" in _daily(app) and "Earnings today" in _daily(app)
    assert not any(b.key == "hp-daily-review-inbox" for b in app.button)
    assert "untrusted private" not in _html(app) and progress.read_bytes() == b"untrusted private value"


def test_common_price_gap_keeps_current_values_and_hides_a_false_last_session(tmp_path, sheet, portfolio):
    for row in portfolio[1].values():
        row["closes"].pop(-2)
    app = _open(tmp_path)
    html = _html(app)
    assert "$1,410.00" in html and "Last session at displayed shares" not in html
    assert "Largest impact" not in html and "consecutive" in _daily(app)


def test_unverified_history_withholds_the_daily_panel_and_all_its_controls(tmp_path, sheet):
    cache = tmp_path / "outputs/local/personal-research-lists/local.monitor.json.gz"
    cache.write_bytes(b"bad")
    cache.chmod(0o600)
    app = _open(tmp_path)
    assert "Daily research" not in _html(app)
    assert not any((b.key or "").startswith("hp-daily-") for b in app.button)
    assert cache.read_bytes() == b"bad"
