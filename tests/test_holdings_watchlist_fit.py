"""Compare an unheld research candidate without adding hypothetical positions."""
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
import json
from copy import deepcopy

from src import holdings_hypothesis_store as store, holdings_review_ui
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_drivers import _displayed_evidence
from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import _snapshot
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_holdings_analytics import A, B, DAYS, TODAY, _check
from test_holdings_drivers import _summary
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section
from test_holdings_risk import C
from test_online_research_tools import reseal_inventory
from test_verified_workbench_evidence import _other_issuer

pytest_plugins = ("test_holdings_review_ui",)


def _research(issuer, context, stamp):
    from src.online_research_context_store import _digest

    context = _other_issuer(context, *issuer)
    snapshot = _snapshot(context)
    snapshot["saved_at"] = context["observed_at"]
    del snapshot["snapshot_sha256"]
    snapshot["snapshot_sha256"] = _digest(snapshot)
    inv = context["filing_inventory"]
    checked = reseal_inventory(json.loads(json.dumps(inv).replace(inv["observed_at"], stamp)))
    return snapshot, checked


def _net_sales(facts, filings):
    facts["SalesRevenueNet"] = facts.pop("Revenues")


def test_shared_assumption_compares_checked_business_results_without_prices_or_forecasts(
        tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, profile.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    first, second, third = [p.identity for p in profile.positions]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center demand grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, (first, second, third), notes)
    links = tuple(store.HypothesisLink(*k, "Business investment.", "Volumes fall.", evidence[k])
                  for k in (first, second))
    stamp = (_NOW - timedelta(minutes=30)).isoformat()
    lower = _context()
    prior = next(row for row in lower["business_trend"]["periods"] if row["period_end"] == "2024-12-31")
    prior["fields"]["revenue"]["value"] = 300
    heavier = _context()
    periods = {p["period_end"]: p["fields"] for p in heavier["business_trend"]["periods"]}
    periods["2025-12-31"]["capital_expenditures"]["value"] = 36
    periods["2023-12-31"]["operating_income"]["value"] = -10
    records = {first: _research(first, heavier, stamp), second: _research(second, lower, stamp)}
    observed = records[first][1]["latest"]["annual"]["accepted_at"]
    accepted = datetime.fromisoformat(observed.replace("Z", "+00:00"))
    clock = [accepted - timedelta(days=60)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    store.save_hypothesis(tmp_path, question, "Orders change.", links, profile_revision=profile.revision, revision=None)
    original = store.load_hypotheses(tmp_path)

    def research(warn, issuers, scope, *, history=None):
        assert all((issuer.ticker, issuer.sec_cik) in {first, second, third} for issuer in issuers)
        return ({k: s for k, (s, _) in records.items()}, {k: i for k, (_, i) in records.items()}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    for key in (first, second, third):
        checks[key].update(filing_success_at=stamp, price_status="stale")
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Results for the saved business links" in h.proto.body)

    def prompt():
        return next((c for c in app.checkbox if c.label == "Compare the latest filings for these links"), None)

    def cash():
        return "".join(h.proto.body for h in app.get("html") if "Cash changes after the saved assumption" in h.proto.body)

    assert not render()
    app.selectbox(key="hp-driver-question").select(question)
    assert not render()
    app.checkbox(key="hp-driver-shared").check()
    assert not render() and not prompt().value
    prompt().check()
    table = render()
    assert all(v in table for v in (first[0], second[0], "+25.00%", "−50.00%", "2025-12-31", "10-K"))
    assert third[0] not in table and table.count("After link") == 2
    assert any("Revenue moved in opposite directions" in c.value for c in app.caption)
    assert all(v in cash() for v in (first[0], second[0], "+11.67 pp", "+19.00 pp", "−7.33 pp"))
    assert any(first[0] in c.value and "margin rose" in c.value and "both" in c.value for c in app.caption)
    assert any(first[0] in b.label and "2023-12-31" in b.label for b in app.get("link_button"))
    assert all(any(w.proto.url == records[k][1]["latest"]["annual"]["source_url"] for w in app.get("link_button"))
               for k in records)
    del periods["2024-12-31"]["capital_expenditures"]
    records[first] = _research(first, heavier, stamp)
    assert "+25.00%" in render() and first[0] not in cash() and second[0] in cash()
    assert not any(first[0] in c.value and "margin rose" in c.value for c in app.caption)
    checks[second]["filing_comparison_incomplete"] = True
    table = render()
    assert "+25.00%" in table and "Check needed" in table and "−50.00%" not in table
    assert not cash()
    assert not any("Revenue moved in opposite directions" in c.value for c in app.caption)
    checks[second]["filing_comparison_incomplete"] = False
    notes[second] = _summary("Data center demand fell.")
    assert not render() and not prompt()
    assert store.load_hypotheses(tmp_path) == original
    notes[second] = _summary("Data center demand grew.")
    clock[0] = accepted
    revised = (replace(links[0], role="Cost pressure <img>."), links[1])
    store.save_hypothesis(tmp_path, question, "Orders change.", revised, profile_revision=profile.revision,
                          revision=original[1])
    assert not render() and not prompt().value
    prompt().check()
    assert render().count("At or before link") == 2
    assert not cash()
    assert not any("Revenue moved in opposite directions" in c.value for c in app.caption)
    next(w for w in app.checkbox if w.label == "Compare saved reasoning").check()
    assert render()
    changes, = [h.proto.body for h in app.get("html") if "Changes to saved reasoning" in h.proto.body]
    assert "Cost pressure &lt;img&gt;." in changes and "<img>" not in changes
    assert "Business investment." in changes and second[0] not in changes
    next(s for s in app.selectbox if s.label == "Saved version").select(1)
    assert not render() and not prompt()


def _linked_quarters(facts, filings):
    from test_holdings_post_earnings import _after_close

    _after_close(facts, filings)
    filings[:] = [row for row in filings if row["form"] == "10-Q"]


def _shared_filing_setup(tmp_path, portfolio, monkeypatch, *, prices):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions, project_root=tmp_path, as_of=_DAYS[0])
    first, second = [p.identity for p in profile.positions[:2]]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center demand grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes, notes)
    clock = [datetime(2025, 6, 15, tzinfo=timezone.utc)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    for event, verb in (("Check equipment demand.", "rises"), ("Check another event.", "falls")):
        links = (store.HypothesisLink(*first, "Private role.", f"Revenue {verb} YoY.", evidence[first]),
                 store.HypothesisLink(*second, "Supplier.", "Check customer count.", evidence[second]))
        store.save_hypothesis(tmp_path, question, event, links, profile_revision=profile.revision,
                              revision=store.load_hypotheses(tmp_path)[1])
        clock[0] += timedelta(minutes=1)
    original = store.load_hypotheses(tmp_path)
    stamp = _NOW.isoformat()
    records = {k: _research(k, _context(_linked_quarters), stamp) for k in notes}
    for k in records:
        checks[k].update(last_split=None, filing_success_at=stamp, price_status=prices)

    def research(warn, issuers, scope, *, history=None):
        if history is not None:
            history.update({k: [s] for k, (s, _) in records.items()})
        return ({k: s for k, (s, _) in records.items()}, {k: i for k, (_, i) in records.items()}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    return profile, original, first, records, stamp


def test_daily_opens_the_exact_shared_filing_test_and_rechecks_the_receipt(tmp_path, portfolio, monkeypatch):
    from test_holdings_daily import _daily

    tracked, checks = portfolio
    profile, original, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    app = _open(tmp_path)
    cue = "Shared assumption · 10-Q moved in the direction of my test"
    assert _daily(app).count(cue) == 1
    assert all(text not in _daily(app) for text in ("Private role.", "Revenue rises YoY.", "Check equipment demand."))
    assert not any(w.label == "Assumptions to revisit" for w in app.selectbox)
    # A changed baseline can preserve the same direction. The old click is still stale.
    def revised(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][-1]["val"] = 110

    records[first] = _research(first, _context(revised), stamp)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("Shared assumptions changed" in w.value for w in app.warning)
    assert not any("Filed comparison" in t.value for t in app.text)
    _section(app, "Overview")
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and any("Check equipment demand." in t.value for t in app.text)
    assert not any("Check another event." in t.value for t in app.text)
    assert any("Filed comparison" in t.value and "110.00 → 130.00" in t.value for t in app.text)
    assert any("Matches disproof test · FICT" in c.value and "No comparison · MOCK" in c.value for c in app.caption)
    assert not any(w.label.startswith("I reviewed") and w.value for w in app.checkbox)
    assert not any("Compare these tests with my saved valuations" == w.label for w in app.checkbox)
    checks[first]["filing_comparison_incomplete"] = True
    _section(app, "Overview")
    assert cue not in _daily(app) and not any(b.key == "hp-daily-hypothesis" for b in app.button)
    assert store.load_hypotheses(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_private_filing_review_clears_only_current_evidence_and_reopens_on_correction(
        tmp_path, portfolio, monkeypatch):
    from src import holdings_test_review_store as memory
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _capture_reports

    tracked, _ = portfolio
    profile, original, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    retained = [records[first][0]]
    monkeypatch.setattr(memory, "list_research_contexts", lambda **kw: retained)
    reports = _capture_reports(monkeypatch)
    app = _open(tmp_path)
    app.button(key="hp-daily-hypothesis").click().run()
    note = "Mix could explain this. <script>private</script>"
    follow = "Compare quarterly orders with sales next quarter."

    def prepare():
        next(t for t in app.text_input if t.label == "What does the FICT filing change?").input(note)
        next(t for t in app.text_input if t.label == "Next FICT test (optional)").input(follow)
        _open_shortlist(app)
        assert next(b for b in app.button if b.label == "Record FICT filing review").disabled
        next(c for c in app.checkbox if c.label == "I checked both FICT filings against my test").check()
        _open_shortlist(app)
        button = next(b for b in app.button if b.label == "Record FICT filing review")
        assert not button.disabled
        return button

    def revised(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][-1]["val"] = 110

    baseline = records[first]
    stale = prepare()
    records[first] = _research(first, _context(revised), stamp)
    retained[:] = [records[first][0]]
    stale.click()
    _open_shortlist(app)
    assert memory.load_filing_reviews(tmp_path) == ((), None)
    # A newly retained contradictory observation arriving between display and publication blocks the save.
    prepared = prepare()
    retained.append(baseline[0])
    prepared.click()
    _open_shortlist(app)
    assert memory.load_filing_reviews(tmp_path) == ((), None)
    retained.pop()
    prepare().click()
    _open_shortlist(app)
    reviews, _ = memory.load_filing_reviews(tmp_path)
    assert len(reviews) == 1 and reviews[0].interpretation == note and reviews[0].next_test == follow
    assert "110.00 → 130.00" in reviews[0].reading and "2024-09-30" in reviews[0].reading
    assert "2024-07-01 to 2024-09-30 → 2025-07-01 to 2025-09-30" in reviews[0].reading
    assert "2024-11-01T12:00:00" in reviews[0].reading and "2025-11-03T22:11:00" in reviews[0].reading
    assert memory.load_test_reviews(tmp_path) == memory.load_test_reviews(tmp_path, kpi=True) == ((), None)
    _open_shortlist(app)
    assert any("Filing reviewed" in t.value and note in t.value and follow in t.value for t in app.text)
    assert not any(b.label == "Record FICT filing review" for b in app.button)
    _section(app, "Overview")
    assert "Shared assumption" not in _daily(app)
    assert reports and all("Mix could explain" not in data and follow not in data for data in reports)
    # A fresh check with identical facts stays reviewed. A same-direction correction reopens it.
    later = (_NOW - timedelta(minutes=1)).isoformat()
    portfolio[1][first]["filing_success_at"] = later
    records[first] = _research(first, _context(revised), later)
    app.run()
    assert "Shared assumption" not in _daily(app)
    # Even with unchanged amounts, an earlier 10-Q with a different interval or acceptance needs review.
    def shorter(facts, filings):
        revised(facts, filings)
        for concept in ("Revenues", "NetIncomeLoss"):
            facts[concept]["units"]["USD"][-1]["start"] = "2024-07-02"

    def delayed(facts, filings):
        revised(facts, filings)
        prior = next(f for f in filings if f["reportDate"] == "2024-09-30")
        prior["acceptanceDateTime"] = "2024-11-01T16:30:00Z"

    for changed in (shorter, delayed):
        records[first] = _research(first, _context(changed), later)
        app.run()
        assert "Shared assumption · 10-Q" in _daily(app)
        assert memory.load_filing_reviews(tmp_path)[0] == reviews
    records[first] = _research(first, _context(revised), later)
    app.run()
    assert "Shared assumption" not in _daily(app)
    portfolio[1][first]["filing_success_at"] = stamp
    records[first] = baseline
    app.run()
    assert "Shared assumption · 10-Q" in _daily(app)
    app.button(key="hp-daily-hypothesis").click().run()
    assert any("Previous filing review" in t.value and note in t.value for t in app.text)
    assert next(b for b in app.button if b.label == "Record FICT filing review").disabled
    assert not any(note in w.proto.body or follow in w.proto.body for w in app.get("html"))
    assert store.load_hypotheses(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def _filing_with_due_date(tmp_path, portfolio, monkeypatch):
    import test_holdings_review_ui as clock
    from src import holdings_events, holdings_test_review_store as memory
    from test_holdings_review_ui import _capture_reports

    profile, _, first, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(holdings_events, "_now", lambda: clock._NOW)
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    monkeypatch.setattr(memory, "list_research_contexts", lambda **kw: [records[first][0]])
    reports = _capture_reports(monkeypatch)
    app = _open(tmp_path)
    app.button(key="hp-daily-hypothesis").click().run()
    note, test = "Mix could explain it.", "Compare units with revenue growth."
    next(t for t in app.text_input if t.label == "What does the FICT filing change?").input(note)
    next(t for t in app.text_input if t.label == "Next FICT test (optional)").input(test)
    _open_shortlist(app)

    def confirm():
        next(c for c in app.checkbox if c.label == "I checked both FICT filings against my test").check()
        _open_shortlist(app)
        return next(b for b in app.button if b.label == "Record FICT filing review")

    assert not confirm().disabled
    next(w for w in app.date_input if w.label == "Revisit FICT test on (ET)").set_value(
        _NOW.date() + timedelta(days=1))
    _open_shortlist(app)
    assert next(b for b in app.button if b.label == "Record FICT filing review").disabled
    confirm().click()
    _open_shortlist(app)
    reviews, _ = memory.load_filing_reviews(tmp_path)
    assert len(reviews) == 1 and reviews[0].review_by == "2026-12-16"
    assert reviews[0].interpretation == note and reviews[0].next_test == test
    _section(app, "Overview")
    return app, profile, first, reviews[0], reports


def test_dated_filing_test_resurfaces_at_midnight_et_without_live_evidence_or_a_price(tmp_path, portfolio, monkeypatch):
    import test_holdings_review_ui as clock
    from src import holdings_test_review_store as memory
    from test_holdings_daily import _daily

    app, profile, first, review, reports = _filing_with_due_date(tmp_path, portfolio, monkeypatch)
    portfolio[1][first]["filing_status"] = "unavailable"
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    monkeypatch.setattr(clock, "_NOW", _NOW + timedelta(hours=6, minutes=59))
    app.run()
    assert not app.exception and "Filing follow-up due" not in _daily(app)
    monkeypatch.setattr(clock, "_NOW", _NOW + timedelta(hours=7))
    app.run()
    assert not app.exception and "Filing follow-up due · 2026-12-16" in _daily(app)
    assert review.next_test not in _daily(app) and not any(review.interpretation in t.value for t in app.text)
    next(c for c in app.checkbox if c.label.startswith("Review FICT filing follow-up")).check().run()
    assert not app.exception
    assert any(review.interpretation in t.value and review.next_test in t.value and review.reading in t.value
               and "Check equipment demand." in t.value for t in app.text)
    assert "Filing follow-up due" in _daily(app)
    assert reports and all(review.next_test not in data and review.interpretation not in data for data in reports)
    assert memory.load_filing_reviews(tmp_path)[0] == (review,)
    save_positions("local", portfolio[0], profile.positions[1:], project_root=tmp_path, as_of="2026-12-15")
    app.run()
    assert not app.exception and "Filing follow-up due" not in _daily(app)
    assert not any(review.next_test in t.value for t in app.text)


def test_owner_can_revisit_then_finish_a_filing_question_only_by_explicit_judgment(tmp_path, portfolio, monkeypatch):
    import test_holdings_review_ui as clock
    from src.holdings_filing_followups import filing_tasks
    from src import holdings_test_review_store as memory
    from test_holdings_daily import _daily

    app, profile, _, review, reports = _filing_with_due_date(tmp_path, portfolio, monkeypatch)
    first = "Need the next reported volume."
    last = "Units and the sales figure use different scopes."
    original = memory.load_filing_reviews(tmp_path)
    monkeypatch.setattr(memory, "_now", lambda: clock._NOW)
    monkeypatch.setattr(clock, "_NOW", _NOW + timedelta(days=1))
    app.run()

    def control(group, label):
        assert not app.exception
        return next(w for w in group if w.label.startswith(label))

    control(app.checkbox, "Review FICT filing follow-up").check().run()
    control(app.text_input, "What did you learn about FICT?").input(first).run()
    control(app.selectbox, "Next step for FICT").select("Revisit later").run()
    assert control(app.button, "Save FICT follow-up").disabled
    control(app.date_input, "Revisit FICT again on").set_value(_NOW.date() + timedelta(days=4)).run()
    control(app.checkbox, "I reviewed this FICT follow-up").check().run()
    assert not control(app.button, "Save FICT follow-up").disabled
    control(app.date_input, "Revisit FICT again on").set_value(_NOW.date() + timedelta(days=5)).run()
    assert control(app.button, "Save FICT follow-up").disabled
    control(app.checkbox, "I reviewed this FICT follow-up").check().run()
    assert not control(app.button, "Save FICT follow-up").disabled
    control(app.button, "Save FICT follow-up").click().run()
    assert filing_tasks(tmp_path, profile, clock._NOW)[0].due == "2026-12-20"
    assert not app.exception and "Filing follow-up due" not in _daily(app)
    assert not any(first in t.value for t in app.text)
    monkeypatch.setattr(clock, "_NOW", _NOW + timedelta(days=5))
    app.run()
    assert "Filing follow-up due · 2026-12-20" in _daily(app)
    control(app.checkbox, "Review FICT filing follow-up").check().run()
    assert any(first in t.value for t in app.text)
    control(app.selectbox, "Next step for FICT").select("Finish follow-up").run()
    assert control(app.button, "Save FICT follow-up").disabled
    control(app.text_input, "What did you learn about FICT?").input(last).run()
    control(app.checkbox, "I reviewed this FICT follow-up").check().run()
    control(app.button, "Save FICT follow-up").click().run()
    app = _open(tmp_path)
    assert "Filing follow-up due" not in _daily(app)
    assert not any(last in t.value for t in app.text)
    control(app.checkbox, "Review past filing follow-ups").check().run()
    assert not app.exception and all(any(s in t.value for t in app.text) for s in
                                     (first, last, review.next_test, review.interpretation))
    assert not any(b.label == "Save FICT follow-up" for b in app.button)
    assert memory.load_filing_reviews(tmp_path) == original
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == profile
    assert reports and all(last not in data and first not in data for data in reports)


def test_next_draft_recalls_only_my_latest_dated_judgment_and_rechecks_it_before_saving(
        tmp_path, portfolio, monkeypatch):
    from datetime import date
    import test_holdings_review_ui as clock
    from src import holdings_expectations as forecasts, holdings_test_review_store as memory
    from src import holdings_filing_followups as tasks

    app, profile, key, review, reports = _filing_with_due_date(tmp_path, portfolio, monkeypatch)
    monkeypatch.setattr(memory, "_now", lambda: clock._NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: clock._NOW)
    monkeypatch.setattr(clock, "_NOW", _NOW + timedelta(days=1))

    def note(text, revisit=""):
        item, = tasks.filing_tasks(tmp_path, profile, clock._NOW)
        tasks.save_follow_up(tmp_path, item, profile.revision, text, revisit)

    first = "Watch how much volume came from discounts."
    last = "The delivery mix obscured the volume trend."
    note(first, "2026-12-17")
    # The personal judgment is historical. Incomplete filings cannot turn it into current evidence.
    portfolio[1][key]["filing_comparison_incomplete"] = True
    _section(app, "Financials")

    def draft():
        app.session_state["hp-drivers"] = False
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    def control(group, label):
        return next(w for w in group if w.label == label)

    draft()
    control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    draft()
    label = "Recall my last FICT filing follow-up"
    assert not any(first in t.value for t in app.text)
    control(app.checkbox, label).check()
    draft()
    assert any(first in t.value and review.next_test in t.value for t in app.text)
    assert not any(c.label == "Link this filing review to my forecast" for c in app.checkbox)
    amount = "My expectation in full USD"
    assert not control(app.text_input, amount).value
    assert not control(app.text_input, "What has to be true for this estimate? (optional)").value
    control(app.text_input, amount).set_value("45")
    original_save = forecasts._save

    def concurrent_save(*args, **kwargs):
        monkeypatch.setattr(clock, "_NOW", _NOW + timedelta(days=2))
        note(last)
        original_save(*args, **kwargs)

    monkeypatch.setattr(forecasts, "_save", concurrent_save)
    control(app.button, "Save my expectation").click()
    draft()
    assert not forecasts.expectations(tmp_path)[0] and any("Nothing was saved" in w.value for w in app.warning)
    monkeypatch.setattr(forecasts, "_save", original_save)
    draft()
    assert not control(app.checkbox, label).value and control(app.text_input, amount).value == "45"
    control(app.checkbox, label).check()
    draft()
    assert any(last in t.value for t in app.text) and not any(first in t.value for t in app.text)
    control(app.button, "Save my expectation").click()
    draft()
    locked, = forecasts.expectations(tmp_path)[0]
    assert locked.usd == "45" and not locked.filing_review_ref and not locked.reason
    assert last not in repr(locked) and all(last not in report for report in reports)
    assert tasks.filing_tasks(tmp_path, profile, clock._NOW)[0].history[-1].note == last


def _draft_with_review(tmp_path, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_expectations as forecasts, holdings_test_review_store as memory

    _, _, first, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    snapshots = [records[first][0]]
    monkeypatch.setattr(memory, "list_research_contexts", lambda **kw: snapshots)
    app = _open(tmp_path)
    app.button(key="hp-daily-hypothesis").click().run()
    note, follow = "Private interpretation.", "Separate units from price changes."

    def control(group, label):
        return next(w for w in group if w.label == label)

    control(app.text_input, "What does the FICT filing change?").input(note)
    control(app.text_input, "Next FICT test (optional)").input(follow)
    _open_shortlist(app)
    control(app.checkbox, "I checked both FICT filings against my test").check()
    _open_shortlist(app)
    control(app.button, "Record FICT filing review").click()
    _open_shortlist(app)
    original = memory.load_filing_reviews(tmp_path)
    assert len(original[0]) == 1

    def draft():
        app.session_state["hp-drivers"] = False
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    draft()
    control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    draft()
    label = "Revisit my FICT filing review before forecasting"
    assert not any(note in t.value or follow in t.value for t in app.text)
    control(app.checkbox, label).check()
    draft()
    assert any(note in t.value and follow in t.value and "Check equipment demand." in t.value for t in app.text)
    assert len([w for w in app.get("link_button") if "FICT · Reviewed 10-Q" in w.label]) == 2
    assert not control(app.text_input, "What has to be true for this estimate? (optional)").value
    return app, draft, control, first, snapshots, records, note, follow, original, label


def test_checked_filing_lesson_can_inform_a_draft_but_never_populates_it(tmp_path, portfolio, monkeypatch):
    from src import holdings_expectations as forecasts, holdings_test_review_store as memory

    app, draft, control, first, snapshots, records, note, follow, original, label = _draft_with_review(
        tmp_path, portfolio, monkeypatch)
    amount = "My expectation in full USD"
    control(app.text_input, amount).set_value("45")
    snapshots.clear()
    control(app.button, "Save my expectation").click()
    draft()
    assert not forecasts.expectations(tmp_path)[0] and any("filing review changed" in w.value for w in app.warning)
    assert control(app.text_input, amount).value == "45"
    snapshots.append(records[first][0])
    portfolio[1][first]["filing_comparison_incomplete"] = True
    control(app.button, "Save my expectation").click()
    draft()
    assert not forecasts.expectations(tmp_path)[0] and not any(note in t.value for t in app.text)
    portfolio[1][first].pop("filing_comparison_incomplete")
    draft()
    assert not control(app.checkbox, label).value
    control(app.checkbox, label).check()
    draft()
    control(app.button, "Save my expectation").click()
    draft()
    locked, = forecasts.expectations(tmp_path)[0]
    assert locked.usd == "45" and not locked.reason and not locked.lesson_ref
    assert forecasts._packet((locked,))["schema"] == "holding-expectations-v1"
    assert note not in repr(locked) and follow not in repr(locked)
    assert memory.load_filing_reviews(tmp_path) == original


def test_explicit_filing_link_locks_the_owners_revision_and_preserves_the_original_review(
        tmp_path, portfolio, monkeypatch):
    import pytest
    from src import holdings_expectations as forecasts, holdings_test_review_store as memory
    from src.local_profile_recovery import _verify_positions
    from test_holdings_expectations import _path

    app, draft, control, _, _, _, note, follow, original, _ = _draft_with_review(tmp_path, portfolio, monkeypatch)
    link = "Link this filing review to my forecast"
    assert not control(app.checkbox, link).value
    control(app.text_input, "My expectation in full USD").input("45")
    control(app.text_input, "My estimate before the filing review in full USD (optional)").input("40")
    control(app.button, "Save my expectation").click()
    draft()
    assert not forecasts.expectations(tmp_path)[0] and any("Link this filing review" in w.value for w in app.warning)
    control(app.checkbox, link).check()
    control(app.button, "Save my expectation").click()
    draft()
    assert not forecasts.expectations(tmp_path)[0] and any("Describe how the filing" in w.value for w in app.warning)
    decision = "Higher orders justify a smaller decline."
    control(app.text_input, "How did the filing review affect this forecast?").input(decision)
    control(app.button, "Preview before locking").click()
    draft()
    assert any("above $42.50" in c.value for c in app.caption)
    assert not forecasts.expectations(tmp_path)[0]
    control(app.button, "Save my expectation").click()
    draft()
    locked, = forecasts.expectations(tmp_path)[0]
    assert locked.filing_change == decision and locked.before_review_usd == "40"
    assert locked.usd == "45" and not locked.lesson_ref and not locked.reason
    assert memory.original_filing_review(locked, memory.filing_review_index(tmp_path))[0] == original[0][0]
    assert any(decision in t.value for t in app.text)
    raw = _path(tmp_path).read_text()
    assert note not in raw and follow not in raw and json.loads(raw)["schema"] == "holding-expectations-v7"
    assert memory.load_filing_reviews(tmp_path) == original
    _verify_positions(tmp_path)
    _path(tmp_path).with_name(memory._FILINGS[0]).unlink()
    with pytest.raises(ValueError, match="Missing original filing review"):
        _verify_positions(tmp_path)
    assert forecasts.expectations(tmp_path)[0] == (locked,)


def test_shared_test_revision_replays_only_the_selected_pair_of_original_quarters(tmp_path, portfolio, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    profile, (history, _), _, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    original = history[0]
    first, second = original.links

    def revise(month, test):
        monkeypatch.setattr(store, "_now", lambda: datetime(2025, month, 7, tzinfo=timezone.utc))
        store.save_hypothesis(tmp_path, original.question, original.event,
                              (replace(first, test=test), second), profile_revision=profile.revision,
                              revision=store.load_hypotheses(tmp_path)[1])

    revise(7, "Revenue falls YoY.")
    revise(8, "Revisit if revenue rises YoY.")
    versions = store.load_hypotheses(tmp_path)
    app = _open(tmp_path)
    app.button(key="hp-daily-hypothesis").click().run()
    title = "Did changing my test change the result?"

    def rows():
        return _weight_rows("".join(h.proto.body for h in app.get("html")), title)

    assert not rows()
    next(w for w in app.checkbox if w.label == "Compare saved reasoning").check()
    _open_shortlist(app)
    assert rows() == [["FICT", "2024-09-30", "2025-09-30", "Opposite direction", "Same direction"]]
    assert any("same two filings" in w.value for w in app.caption)
    next(w for w in app.radio if w.label == "Compare with").set_value("Original version")
    _open_shortlist(app)
    assert rows() == [["FICT", "2024-09-30", "2025-09-30", "Same direction", "Same direction"]]
    next(w for w in app.checkbox if w.label == "Compare the latest filings for these links").uncheck()
    _open_shortlist(app)
    assert not rows() and store.load_hypotheses(tmp_path) == versions
    # Saving after quarter end must not make an older, eligible lock count for the new version.
    revise(10, "Revenue falls YoY.")
    _open_shortlist(app)
    next(w for w in app.checkbox if w.label == "Compare saved reasoning").check()
    next(w for w in app.checkbox if w.label == "Compare the latest filings for these links").check()
    _open_shortlist(app)
    assert not rows() and not any("Filed comparison" in t.value for t in app.text)


def test_daily_shared_filing_compares_only_matching_pre_filing_plans_after_review(tmp_path, portfolio, monkeypatch):
    from datetime import date
    from src import holdings_growth_review as growth
    from src.holdings_hurdle_store import OperatingHurdle
    from test_holdings_risk_mix import _weight_rows

    _, checks = portfolio
    profile, original, first, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in checks.values():
        check["last_split"] = None
    plan = OperatingHurdle(*first, "a"*64, "b"*64, 4, 0., 15., 30., "2025-10-01T00:00:00Z",
                           revenue_m=100., margin_pct=9., shares_m=10.)
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual", eps=1)
    end = date(2028, 12, 31)
    before = dict(annual, price_date="2025-09-30", price=90)
    current = dict(annual, price_date=_DAYS[-1], price=checks[first]["close"])

    def cases(subject):
        return growth._at_horizon(subject["price"], 1, date.fromisoformat(subject["price_date"]), end, *plan.inputs)[2]

    change = growth.GrowthChange(plan, end, 4, cases(before), cases(current), before, current)
    calls = []

    def valuation(issuers, owner, prices, history, **kwargs):
        calls.append(tuple((i.ticker, i.sec_cik) for i in issuers))
        assert owner == profile and history == {first: (records[first][0],)}
        assert kwargs["acceptances"] == {first: datetime(2025, 11, 3, 22, 11, tzinfo=timezone.utc)}
        return {first: change.plan}, {first: change}, {}

    monkeypatch.setattr(growth, "compare_saved_growth", valuation)
    app = _open(tmp_path)
    app.button(key="hp-daily-hypothesis").click().run()
    assert not app.exception and not calls

    def option():
        return next(w for w in app.checkbox if w.label == "Compare these tests with my saved valuations")

    def table(title="Required EPS growth since saving"):
        return _weight_rows("".join(h.proto.body for h in app.get("html")), title)

    assert not option().value and not table()
    option().check()
    _open_shortlist(app)
    assert calls == [(first,)]
    assert [r[0] for r in table()] == ["FICT", "FICT"]
    assert any("FICT" in c.value and "8.58% of all stock value" in c.value for c in app.caption)
    next(w for w in app.checkbox if w.label == "Separate the earnings, time and price effects").check()
    next(w for w in app.checkbox if w.label == "Compare my operating plans with both EPS targets").check()
    _open_shortlist(app)
    assert len(table("Changes in required annual EPS growth")) == 2
    operating = "Operating plans against saved and current EPS targets"
    assert [row[0] for row in table(operating)] == ["FICT", "FICT"]
    assert any("Below both EPS targets · FICT · 8.58%" in c.value for c in app.caption)
    change = replace(change, plan=replace(plan, saved_at="2025-11-03T22:11:00Z"))
    _open_shortlist(app)
    assert not table() and not table(operating)
    assert any("not saved before SEC acceptance" in c.value for c in app.caption)
    change = replace(change, plan=plan, current=dict(current, price_date=_DAYS[-2]))
    _open_shortlist(app)
    assert not table() and any("Filed comparison" in t.value for t in app.text)
    change = replace(change, current=current)
    checks[first]["close"] += 1
    checks[first]["closes"][-1] = (_DAYS[-1], checks[first]["close"])
    count = len(calls)
    _open_shortlist(app)
    assert not option().value and not table() and len(calls) == count
    assert store.load_hypotheses(tmp_path) == original


def test_linked_holdings_check_their_own_saved_tests_on_original_quarters_only(tmp_path, portfolio, monkeypatch):
    from datetime import date

    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    first, second = [p.identity for p in profile.positions]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center demand grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, (first, second), notes)
    links = tuple(store.HypothesisLink(*k, "Equipment demand.", f"Revisit if revenue {verb} YoY.", evidence[k])
                  for k, verb in ((first, "rises"), (second, "falls")))
    monkeypatch.setattr(store, "_now", lambda: datetime(2025, 6, 15, tzinfo=timezone.utc))
    store.save_hypothesis(tmp_path, question, "Orders change.", links, profile_revision=profile.revision,
                          revision=None)
    original = store.load_hypotheses(tmp_path)
    stamp = _NOW.isoformat()
    records = {k: _research(k, _context(_linked_quarters), stamp) for k in notes}
    for k in records:
        checks[k].update(last_split=None, filing_success_at=stamp, price_status="stale")
        notes[k].update(end=date(2025, 9, 30), prior_end=date(2024, 9, 30), basis="Revenue",
                        released=date(2025, 11, 3), accession=records[k][1]["latest"]["quarterly"]["accession"])
        notes[k]["facts"].append((date(2025, 11, 4), "Revenue fell YoY.", f"https://example.org/{k[0]}"))
    notes[first]["facts"].append((date(2025, 11, 4), "Revenue rose 12% YoY.", "https://example.org/revenue"))

    def research(warn, issuers, scope, *, history=None):
        return ({k: s for k, (s, _) in records.items()}, {k: i for k, (_, i) in records.items()}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    app = _open(tmp_path)
    _section(app, "Financials")

    def results():
        _open_shortlist(app)
        return [t.value for t in app.text if "Filed comparison" in t.value]

    assert not results()
    app.selectbox(key="hp-driver-question").select(question)
    assert not results()
    app.checkbox(key="hp-driver-shared").check()
    assert not results()
    next(c for c in app.checkbox if c.label == "Check later notes against these tests").check()
    assert not results() and any("Same direction as test" in t.value for t in app.text)
    assert not any("Direction differs from the 10-Q comparison" in t.value for t in app.text)
    draft = "Check whether this is a segment figure."
    label = f"My interpretation of the {second[0]} passages"
    next(w for w in app.text_input if w.label == label).set_value(draft)
    results()
    approval = f"I checked the {second[0]} passage against its source"
    next(c for c in app.checkbox if c.label == approval).check()
    results()
    assert not next(b for b in app.button if b.label == f"Record {second[0]} review").disabled
    next(c for c in app.checkbox if c.label == "Compare the latest filings for these links").check()
    rows = results()
    assert next(w for w in app.text_input if w.label == label).value == draft
    assert not next(c for c in app.checkbox if c.label == approval).value
    assert next(b for b in app.button if b.label == f"Record {second[0]} review").disabled
    assert len(rows) == 2 and all("Revenue rose YoY" in row for row in rows)
    assert any(first[0] in row and "Same direction" in row and "rises YoY" in row for row in rows)
    assert any(second[0] in row and "Opposite direction" in row and "falls YoY" in row for row in rows)

    def conflicts():
        return [t.value for t in app.text if "Direction differs from the 10-Q comparison" in t.value]

    assert len(conflicts()) == 2 and any(second[0] in row and "Same direction as test" in row for row in conflicts())
    assert any(first[0] in t.value and "Calculated +30.00% YoY" in t.value for t in app.text)
    for key in records:
        assert any(f"/data/{int(key[1])}/" in b.proto.url and "2024-09-30" in b.label
                   for b in app.get("link_button"))
    checks[first]["filing_comparison_incomplete"] = True
    remaining = results()
    assert len(remaining) == 1 and second[0] in remaining[0]
    assert len(conflicts()) == 1 and second[0] in conflicts()[0]
    notes[second]["prior_end"] = date(2024, 9, 29)
    assert results() == remaining and not conflicts()
    notes[second]["prior_end"] = date(2024, 9, 30)
    notes[second]["basis"] = "Net revenue"
    assert results() == remaining and not conflicts()
    notes[second]["basis"] = "Revenue"
    notes[second]["accession"] = notes[first]["accession"]
    results()
    next(c for c in app.checkbox if c.label == "Check later notes against these tests").check()
    assert results() == remaining and not conflicts()
    checks[first]["filing_comparison_incomplete"] = False
    records[first] = _research(first, _context(), stamp)
    assert results() == remaining  # A newer annual blocks the 10-Q.
    notes[second] = _summary("Data center demand fell.")
    assert not results() and store.load_hypotheses(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_disproof_exposure_counts_shared_companies_once_and_keeps_all_stocks_in_the_denominator(
        tmp_path, portfolio, monkeypatch):
    from src import holdings_watchlist_fit
    from src.holdings_sessions import close_time
    from test_holdings_risk_mix import _weight_rows

    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions, project_root=tmp_path, as_of=_DAYS[0])
    first, second, third, fourth = [p.identity for p in profile.positions]
    notes = {k: _summary("Capital spending grew.") for k in (first, second, third)}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes, notes)
    clock = [datetime(2025, 6, 15, tzinfo=timezone.utc)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    for key, verb in ((second, "rises"), (third, "falls")):
        links = (store.HypothesisLink(*first, "Customer.", "Revenue rises YoY.", evidence[first]),
                 store.HypothesisLink(*key, "Supplier.", f"Revenue {verb} YoY.", evidence[key]))
        store.save_hypothesis(tmp_path, question, f"Orders shift at {key[0]}.", links,
                              profile_revision=profile.revision, revision=store.load_hypotheses(tmp_path)[1])
        clock[0] += timedelta(minutes=1)
    stamp = _NOW.isoformat()
    records = {k: _research(k, _context(_linked_quarters), stamp) for k in notes}
    for check in checks.values():
        check.update(last_split=None, filing_success_at=stamp)

    def research(warn, issuers, scope, *, history=None):
        return ({k: s for k, (s, _) in records.items()}, {k: i for k, (_, i) in records.items()}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    app = _open(tmp_path)
    _section(app, "Financials")

    def results():
        _open_shortlist(app)
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Exposure to filed disproof directions")

    def coverage():
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Evidence by shared assumption")

    assert not results()
    app.checkbox(key="hp-business-overlap").check()
    assert not results()
    next(w for w in app.multiselect if w.label == "Assumptions to compare").set_value([0, 1])
    assert not results()
    next(w for w in app.checkbox if w.label == "Compare the linked tests without prices").check()
    assert not results() and coverage()[0] == ["#1", "FICT", "SAMP", "—", "—"]
    next(w for w in app.checkbox if w.label == "I reviewed the selected links and current disclosures").check()
    assert not results()
    next(w for w in app.checkbox if w.label == "Check the selected tests against original 10-Qs").check()
    assert results() == [["At least one assumption", "FICT, MOCK", "$383.00", "27.16%"],
                         ["Two or more assumptions", "FICT", "$121.00", "8.58%"]]
    assert coverage() == [["#1", "FICT · 8.58%", "SAMP · 30.00%", "—", "—"],
                          ["#2", "FICT, MOCK · 27.16%", "—", "—", "—"]]
    assert any("4 of 4" in w.value and "before close" in w.value for w in app.caption)
    assert any("FICT · #1, #2" in w.value and "same revenue change" in w.value for w in app.caption)
    latest = holdings_watchlist_fit.latest_statement

    def at_close(*args, **kwargs):
        (period, _), issue = latest(*args, **kwargs)
        return (period, close_time(_NOW.date())), issue

    with monkeypatch.context() as mod:
        mod.setattr(holdings_watchlist_fit, "latest_statement", at_close)
        assert not results()
        assert coverage()[0] == ["#1", "—", "—", "—", "FICT, SAMP · 38.58%"]
        assert any("0 of 4" in w.value and "before close" in w.value for w in app.caption)
    checks[first]["filing_comparison_incomplete"] = True
    assert results() == [["At least one assumption", "MOCK", "$262.00", "18.58%"],
                         ["Two or more assumptions", "None", "$0.00", "0.00%"]]
    assert coverage() == [["#1", "—", "SAMP · 30.00%", "—", "FICT · 8.58%"],
                          ["#2", "MOCK · 18.58%", "—", "—", "FICT · 8.58%"]]
    assert any("2 of 4" in w.value and "before close" in w.value for w in app.caption)
    assert not any("same revenue change" in w.value for w in app.caption)
    checks[fourth]["price_status"] = "stale"
    assert not results() and not coverage()
    next(w for w in app.checkbox if w.label == "Compare the linked tests without prices").check()
    assert not results()
    assert coverage() == [["#1", "—", "SAMP", "—", "FICT"], ["#2", "MOCK", "—", "—", "FICT"]]
    checks[fourth]["price_status"] = "checked"
    assert not results() and not coverage()
    assert not next(w for w in app.checkbox if w.label == "I reviewed the selected links and current disclosures").value


def test_compare_unheld_company_with_current_saved_links_then_change_sheet(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    sheet = save_positions("local", tracked, start.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    held = [p.identity for p in sheet.positions]
    candidate = start.positions[-1]
    key = candidate.identity
    summary = "Capacity limits could reduce bookings. <b>Owner assumption</b>"
    journal = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
    thesis = replace(entry("local", key[0]), summary=summary, recorded_at="2026-11-01T12:00:00Z",
                     effective_at="2026-11-01T12:00:00Z")
    append_journal_entry(journal, thesis)
    challenge = replace(thesis, entry_id="watch-conflict", entry_type="evidence", evidence_direction="conflicting",
                        summary="Bookings fell despite higher capacity.", source="Issuer release",
                        source_ref="Table 2", source_published_at="2026-11-09T12:00:00Z",
                        recorded_at="2026-11-10T12:00:00Z")
    append_journal_entry(journal, challenge)
    notes = {held[0]: _summary("Capital spending grew."), held[1]: _summary("Data center demand grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, held, notes)
    links = tuple(store.HypothesisLink(*k, "Capacity is constrained.", "Bookings recover.", evidence[k])
                  for k in held[:2])
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    store.save_hypothesis(tmp_path, question, "Supply eases.", links, profile_revision=sheet.revision, revision=None)
    original = journal.read_bytes(), store.load_hypotheses(tmp_path)
    stamp = (_NOW - timedelta(minutes=30)).isoformat()
    loaded = []
    records = {k: _research(k, _context(), stamp) for k in (key, held[0])}
    retained = {}

    def research(warn, issuers, scope, *, history=None):
        wanted = {(c.ticker, c.sec_cik) for c in issuers}
        loaded.extend(wanted)
        if history is not None:
            history.update({k: [records[k][0], retained[k]] for k in wanted if k in retained})
        return ({k: s for k, (s, _) in records.items() if k in wanted},
                {k: i for k, (_, i) in records.items() if k in wanted}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    for check in checks.values():
        check["filing_success_at"] = stamp
        bars = [(d, 100 + 5 * (n % 2)) for n, d in enumerate(_DAYS)]
        check.update(last_split=None, closes=bars, close=bars[-1][1])
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Watchlist co-movement" in h.proto.body)

    def prompt():
        return next((s for s in app.selectbox if s.label == "Unheld company to compare"), None)

    assert not render() and not any(summary in w.value for w in app.text)
    assert key not in loaded
    assert prompt().options == ["TEST"]
    prompt().select(key)
    table = render()
    assert all(t in table for t in ("FICT", "MOCK", "1.00", "10 of 21"))
    assert "SAMP" not in table and "TEST / TEST" not in table
    assert any(summary in t.value for t in app.text) and not any(summary in t.value for t in app.markdown)
    assert any("bookings" in t.value and "capacity" in t.value for t in app.text)
    assert any("Supply eases." in t.value for t in app.text)
    assert any(challenge.summary in t.value and "Issuer release" in t.value and "Table 2" in t.value
               and "2026-11-09" in t.value for t in app.text)
    assert any("10 of 10" in t.value for t in app.caption)

    def stress():
        return "".join(h.proto.body for h in app.get("html") if "Candidate on shared down days" in h.proto.body)

    assert all(s in stress() for s in ("All linked holdings fell", "10 of 21", "10 of 10", "−4.76%", "+5.00%",
                                       "Earlier 10", "Latest 10"))
    assert {b.proto.url for b in app.get("link_button") if b.label.endswith("· Price source")} == {
        checks[k]["price_url"] for k in (key, *held[:2])}
    details, = [h.proto.body for h in app.get("html") if "Shared decline sessions" in h.proto.body]
    assert all(t in details for t in ("TEST", "FICT", "MOCK")) and "SAMP" not in details
    assert details.count("<tr>") == 11

    def fundamentals():
        return "".join(h.proto.body for h in app.get("html") if "Watchlist business changes" in h.proto.body)

    def spreads():
        return "".join(h.proto.body for h in app.get("html") if "TEST minus linked holdings" in h.proto.body)

    assert key in loaded
    assert all(t in fundamentals() for t in ("TEST", "FICT", "MOCK", "2025-12-31", "+25.00%", "+17.50 pp"))
    assert "SAMP" not in fundamentals() and fundamentals().count("+25.00%") == 2
    assert spreads().count("0.00 pp") == 3 and "FICT" in spreads() and "MOCK" not in spreads()
    assert "Cash after PP&amp;E" in spreads() and fundamentals().count("+12.00 pp") == 2
    records[held[0]] = _research(held[0], _context(_net_sales), stamp)
    assert render() and not spreads()
    assert fundamentals().count("+25.00%") == 2 and "Revenue · net sales" in fundamentals()
    assert any("FICT" in c.value and "Revenue definitions differ" in c.value for c in app.caption)
    flat = _context()
    for p in flat["business_trend"]["periods"]:
        if p["period_end"] in ("2025-12-31", "2024-12-31"):
            p["fields"]["revenue"]["value"] = 150
            p["fields"]["operating_income"]["value"] = 15
    records[held[0]] = _research(held[0], flat, stamp)
    assert render() and "+25.00 pp" in spreads() and "+17.50 pp" in spreads()
    assert "+12.67 pp" in fundamentals() and "−0.67 pp" in spreads()
    records[held[0]] = _research(held[0], _context(), stamp)
    assert any("before your latest thesis or review" in w.value for w in app.caption)
    assert any(w.proto.url.endswith("/report.htm") and "TEST" in w.proto.label for w in app.get("link_button"))
    next(s for s in app.selectbox if s.label == "Saved assumption to test").select(1)
    assert not render() and "FICT" not in fundamentals() and "TEST" in fundamentals()
    assert not spreads()
    assert not stress()
    assert not any("Supply eases." in t.value for t in app.text)
    next(s for s in app.selectbox if s.label == "Saved assumption to test").select(0)
    assert render() and "FICT" in fundamentals()
    checks[key]["price_status"] = "stale"
    assert not render() and any(summary in t.value for t in app.text)
    assert not stress()
    assert not any(b.label.endswith("· Price source") for b in app.get("link_button"))
    assert any("matching closes" in t.value for t in app.caption)
    assert "+25.00%" in fundamentals()
    conflicting = _context()
    latest = next(p for p in conflicting["business_trend"]["periods"] if p["period_end"] == "2025-12-31")
    latest["fields"]["revenue"]["value"] += 1
    retained[held[0]] = _research(held[0], conflicting, stamp)[0]
    assert not render() and fundamentals().count("+25.00%") == 1
    assert not spreads()
    retained[key] = _research(key, conflicting, stamp)[0]
    assert not render() and not fundamentals()
    assert any("conflicting revenue" in c.value for c in app.caption)
    retained.clear()
    checks[key]["filing_success_at"] = _NOW.isoformat()
    assert not render() and not fundamentals()
    assert any("TEST" in w.value and "filing check" in w.value for w in app.caption)
    checks[key]["filing_success_at"] = stamp
    records[key] = records[held[0]]
    assert not render() and not fundamentals()
    assert any(summary in t.value for t in app.text)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet
    notes[held[0]] = _summary("Capital spending fell.")
    assert not render() and prompt().value is None and not any(summary in w.value for w in app.text)
    assert not any("Supply eases." in t.value for t in app.text)
    notes[held[0]] = _summary("Capital spending grew.")
    save_positions("local", tracked, start.positions, project_root=tmp_path, as_of=_DAYS[0])
    assert not render() and not prompt()
    assert original == (journal.read_bytes(), store.load_hypotheses(tmp_path))


def test_review_candidate_without_saved_dependencies_or_operating_notes(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    key, other = (p.identity for p in start.positions[2:])
    stamp = _NOW.isoformat()
    snapshot, inventory = _research(key, _context(), stamp)
    checks[key]["filing_success_at"] = stamp

    def research(warn, issuers, scope, *, history=None):
        if [(i.ticker, i.sec_cik) for i in issuers] == [key]:
            return {key: snapshot}, {key: inventory}, set()
        return {}, {}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception and not any(s.label == "Saved assumption to test" for s in app.selectbox)
        return next(s for s in app.selectbox if s.label == "Unheld company to compare")

    render().select(key)
    prompt = render()
    assert prompt.options == [key[0], other[0]]
    assert any("Watchlist business changes" in h.proto.body and "+25.00%" in h.proto.body for h in app.get("html"))
    assert any("Cash after investment" in h.proto.body and "+12.00 pp" in h.proto.body for h in app.get("html"))
    assert any(b.label == f"Open {key[0]} research notes" for b in app.button)
    assert not any("Watchlist co-movement" in h.proto.body for h in app.get("html"))
    prompt.select(other)
    render()
    assert not any("Watchlist business changes" in h.proto.body for h in app.get("html"))
    assert not any("Cash after investment" in h.proto.body for h in app.get("html"))
    assert any(other[0] in c.value and "filing check" in c.value for c in app.caption)
    assert store.load_hypotheses(tmp_path) == ((), None)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_watchlist_shortlist_only_loads_opted_in_names_and_rechecks_filings_and_positions(
        tmp_path, portfolio, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    sheet = save_positions("local", tracked, start.positions[:1], project_root=tmp_path, as_of=_DAYS[0])
    first, second, other = [p.identity for p in start.positions[1:]]
    stamp = _NOW.isoformat()
    weaker_cash = _context()
    periods = {p["period_end"]: p["fields"] for p in weaker_cash["business_trend"]["periods"]}
    periods["2025-12-31"]["capital_expenditures"]["value"] = 36
    records = {first: _research(first, weaker_cash, stamp), second: _research(second, _context(_net_sales), stamp)}
    accepted = datetime.fromisoformat(records[first][1]["latest"]["annual"]["accepted_at"].replace("Z", "+00:00"))
    journal = notes_paths(CompanyNotesScope("local", *first), project_root=tmp_path).journal
    date = (accepted - timedelta(days=2)).isoformat()
    thesis = replace(entry("local", first[0]), recorded_at=date, effective_at=date)
    append_journal_entry(journal, thesis)
    contrary = replace(thesis, entry_id="shortlist-challenge", entry_type="evidence",
                       recorded_at=(accepted + timedelta(days=1)).isoformat(),
                       evidence_direction="conflicting", source="Release", source_ref="Table 4",
                       source_published_at=accepted.isoformat(), summary="Collection delays lengthened.")
    append_journal_entry(journal, contrary)
    original = journal.read_bytes()
    loaded = []

    def research(warn, issuers, scope, *, history=None):
        wanted = {(i.ticker, i.sec_cik) for i in issuers}
        loaded.extend(k for k in wanted if k in (first, second, other))
        return ({k: s for k, (s, _) in records.items() if k in wanted},
                {k: p for k, (_, p) in records.items() if k in wanted}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    for check in checks.values():
        check["filing_success_at"] = stamp
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        loaded.clear()
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Watchlist review shortlist")

    def choices():
        return next(w for w in app.multiselect if w.label == "Unheld companies to review together")

    assert not render() and not loaded
    assert choices().options == [k[0] for k in (first, second, other)]
    choices().set_value([first])
    assert not render() and not loaded
    choices().set_value([second, first])
    rows = render()
    assert [row[0] for row in rows] == [second[0], first[0]] and loaded == [second, first]
    assert "Revenue · net sales" in rows[0] and "Revenue" in rows[1]
    assert "No thesis" in rows[0]
    assert all(v in " ".join(rows[1]) for v in ("After review", "+25.00%", "−7.33 pp", "Margin up, cash share down"))
    assert "New conflicting evidence" in rows[1][-1]
    assert not any(thesis.summary in w.value or contrary.summary in w.value for w in app.text)
    next(b for b in app.button if b.label == f"Inspect {first[0]}").click()
    assert render() == rows and loaded == [second, first]
    assert next(w for w in app.selectbox if w.label == "Unheld company to compare").value == first
    assert any(thesis.summary in w.value for w in app.text)
    checks[second]["filing_comparison_incomplete"] = True
    revised = render()
    assert revised[1] == rows[1] and "filing check" in " ".join(revised[0])
    assert "+25.00%" not in revised[0] and loaded == [first]
    assert journal.read_bytes() == original and load_position_profile("local", tracked, project_root=tmp_path) == sheet
    decision = replace(thesis, entry_id="shortlist-decision", entry_type="review", evidence_direction="requires_review",
                       recorded_at=(accepted + timedelta(days=2)).isoformat(), summary="Check collections again.")
    append_journal_entry(journal, decision)
    refreshed = render()
    assert "On or before review" in refreshed[1] and "New conflicting evidence" not in refreshed[1][-1]
    save_positions("local", tracked, start.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    assert not render() and not choices().value and first[0] not in choices().options


def test_unheld_review_tests_only_compare_the_selected_assumption_and_aligned_quarters(tmp_path, portfolio, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    tracked, checks = portfolio
    start, original, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    sheet = save_positions("local", tracked, start.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    candidate = start.positions[-1].identity
    records[candidate] = _research(candidate, _context(_linked_quarters), stamp)
    checks[candidate].update(price_status="stale", filing_success_at=stamp)
    path = notes_paths(CompanyNotesScope("local", *candidate), project_root=tmp_path).journal
    date = "2025-06-14T12:00:00Z"
    thesis = replace(entry("local", candidate[0]), recorded_at=date, effective_at=date)
    append_journal_entry(path, thesis)
    lock = "2025-06-15T12:00:00Z"
    append_journal_entry(path, replace(thesis, entry_id="test", entry_type="invalidation", recorded_at=lock,
                                       effective_at=lock, source="Synthetic", source_ref="Original",
                                       source_published_at=date, summary="Revisit if revenue rises YoY."))
    journal = path.read_bytes()
    app = _open(tmp_path)
    _section(app, "Financials")

    def rows():
        _open_shortlist(app)
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Watchlist and holding review tests")

    assert not rows()
    next(w for w in app.selectbox if w.label == "Unheld company to compare").select(candidate)
    assert rows() == [["FICT", "Revenue YoY", "Up", "Up", "Candidate only"],
                      ["MOCK", "—", "—", "—", "No comparable test"]]
    next(w for w in app.selectbox if w.label == "Saved assumption to test").select(1)
    assert rows()[0][-1] == "Both tests matched"
    assert len([b for b in app.get("link_button") if "FICT · Link test 10-Q" in b.label]) == 2
    checks[first]["filing_comparison_incomplete"] = True
    assert rows()[0][-1] == "No comparable test"
    assert not any("FICT · Link test 10-Q" in b.label for b in app.get("link_button"))
    checks[first]["filing_comparison_incomplete"] = False
    next(w for w in app.selectbox if w.label == "Saved assumption to test").select(2)
    assert not rows()
    assert path.read_bytes() == journal and store.load_hypotheses(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def test_watchlist_does_not_conflate_condition_matches_with_comparable_business_changes():
    from decimal import Decimal
    from src.holdings_thesis_filings import FiledTest
    from src.holdings_watchlist_fit import _paired_conditions

    sources = (("2024-09-30", "https://example.org/a"), ("2025-09-30", "https://example.org/b"))
    test = FiledTest("revenue", True, Decimal(1), Decimal(2), sources, "x", starts=("2024-07-01", "2025-07-01"))
    assert _paired_conditions(test, replace(test, expected_up=False, after=Decimal(0))) == (
        "Revenue YoY", "Up", "Down", "Both tests matched")
    assert _paired_conditions(test, replace(test, starts=("2024-07-02", "2025-07-01")))[-1] == "Different periods"
    assert _paired_conditions(test, replace(test, starts=()))[-1] == "Different periods"
    assert _paired_conditions(test, replace(test, revenue_basis="SalesRevenueNet"))[-1] == "Different measure"
    assert _paired_conditions(test, replace(test, subject="net income"))[-1] == "Different measure"
    assert _paired_conditions(test, replace(test, after=Decimal(1)))[2:] == ("Flat", "Candidate only")


def test_watchlist_checks_each_revisit_condition_against_its_own_original_quarters(
        tmp_path, portfolio, monkeypatch):
    from test_holdings_post_earnings import _after_close
    from test_holdings_risk_mix import _weight_rows

    def quarters(facts, filings):
        _after_close(facts, filings)
        filings[:] = [row for row in filings if row["form"] == "10-Q"]

    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    sheet = save_positions("local", tracked, start.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    first, second = [p.identity for p in start.positions[2:]]
    stamp = _NOW.isoformat()
    records, journals = {}, {}
    for key, verb in ((first, "rises"), (second, "falls")):
        records[key] = _research(key, _context(quarters), stamp)
        checks[key].update(last_split=None, filing_success_at=stamp)
        path = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
        date = "2025-06-14T12:00:00Z"
        thesis = replace(entry("local", key[0]), recorded_at=date, effective_at=date)
        append_journal_entry(path, thesis)
        lock = "2025-06-15T12:00:00Z"
        condition = replace(thesis, entry_id="test", entry_type="invalidation", recorded_at=lock, effective_at=lock,
                            source="Synthetic", source_ref="Original", source_published_at=date,
                            summary=f"Revisit if revenue {verb} YoY.")
        append_journal_entry(path, condition)
        journals[key] = path, thesis, path.read_bytes()

    def research(warn, issuers, scope, *, history=None):
        wanted = {(i.ticker, i.sec_cik) for i in issuers}
        return ({k: s for k, (s, _) in records.items() if k in wanted},
                {k: p for k, (_, p) in records.items() if k in wanted}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)

    def render():
        _open_shortlist(app)
        rows = _weight_rows("".join(h.proto.body for h in app.get("html")), "Watchlist review shortlist")
        return [row[-1] for row in rows]

    def links():
        return [w.proto.url for w in app.get("link_button") if "Thesis 10-Q" in w.proto.label]

    next(w for w in app.multiselect if w.label == "Unheld companies to review together").set_value([first, second])
    leads = render()
    assert "Revenue YoY · Same direction as revisit condition" in leads[0]
    assert "Revenue YoY · Opposite direction to revisit condition" in leads[1]
    assert not links() and not any("Revisit if revenue" in t.value for t in app.text)
    next(b for b in app.button if b.label == f"Inspect {first[0]}").click()
    assert render() == leads
    assert len(links()) == 2 and all(f"/data/{int(first[1])}/" in url for url in links())
    assert any("Revenue rose YoY" in t.value and "Same direction" in t.value for t in app.text)
    assert all(path.read_bytes() == original for path, _, original in journals.values())
    checks[first]["filing_comparison_incomplete"] = True
    assert render()[1] == leads[1] and not links()
    checks[first]["filing_comparison_incomplete"] = False
    path, thesis, _ = journals[first]
    append_journal_entry(path, replace(thesis, entry_id="decision", entry_type="review",
                                       evidence_direction="requires_review", recorded_at="2025-11-05T12:00:00Z"))
    records[second] = _research(second, _context(), stamp)
    assert not any("revisit condition" in lead for lead in render()) and not links()
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def _open_shortlist(app):
    # AppTest does not retain a rerun-aware expander's open state.
    app.session_state["hp-drivers"] = True
    app.run()
    assert not app.exception


def _shortlist_app(tmp_path, portfolio, monkeypatch, *, confirmed=True):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    held, offset, first, second = start.positions
    profile = save_positions("local", tracked, (held, offset), project_root=tmp_path,
                             as_of=_DAYS[0], confirmed=confirmed)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {}, set()))

    def prices(position, values):
        series = values + [values[-1]] * (22 - len(values))
        checks[position.identity].update(last_split=None, close=series[-1],
                                         closes=list(zip(_DAYS, series, strict=True)))

    # One share plus two shares. The portfolio totals 300, 300, 270, 240, then 300.
    prices(held, [100, 120, 110, 80, 100])
    prices(offset, [100, 90, 80, 80, 100])
    prices(first, [100, 100, 80, 110, 110])
    prices(second, [100, 100, 100, 100, 50])
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    if confirmed:
        selector = next(w for w in app.multiselect if w.label == "Unheld companies to review together")
        selector.set_value([first.identity, second.identity])
        _open_shortlist(app)
    return app, profile, prices, first, second


def test_shortlist_declines_use_one_confirmed_basket_and_preserve_independent_evidence(tmp_path, portfolio, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    app, profile, prices, first, second = _shortlist_app(tmp_path, portfolio, monkeypatch)
    tracked, checks = portfolio

    def rows():
        assert not app.exception
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Watchlist on the same portfolio declines")

    assert not rows()
    next(w for w in app.checkbox if w.label == "Compare shortlist on portfolio down days").check()
    _open_shortlist(app)
    original = rows()
    assert original == [
        [first.ticker, "1 of 2", "1 of 2", "+8.75%", "+10.00%", "−20.00%", "−20.00%", "−10.00%"],
        [second.ticker, "0 of 2", "0 of 2", "0.00%", "0.00%", "0.00%", "−50.00%", "+25.00%"]]
    assert any(_DAYS[1] in w.value and _DAYS[3] in w.value and "−20.00%" in w.value for w in app.caption)
    # An incomplete filing cannot substitute for the price evidence or prevent its independent review.
    assert any("Watchlist review shortlist" in h.proto.body and "Check needed" in h.proto.body for h in app.get("html"))
    checks[first.identity]["last_split"] = _DAYS[6]
    _open_shortlist(app)
    assert rows() == original[1:] and any(first.ticker in w.value and "22 matching" in w.value for w in app.caption)
    checks[first.identity]["last_split"] = None
    prices(first, [100])
    _open_shortlist(app)
    assert rows()[0][-2:] == ["No decline", "—"]
    for p in profile.positions:
        prices(p, [100])
    _open_shortlist(app)
    assert rows()[1][1:] == ["—", "—", "—", "—", "—", "−50.00%", "0.00%"]
    del checks[profile.positions[1].identity]["closes"][7]
    _open_shortlist(app)
    assert not rows() and any("22 matching" in w.value for w in app.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_shortlist_replays_each_candidate_alone_and_clears_weight_on_new_evidence(tmp_path, portfolio, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    app, profile, prices, first, second = _shortlist_app(tmp_path, portfolio, monkeypatch)
    tracked, checks = portfolio

    def weight():
        return next(w for w in app.number_input if w.label == "Opening weight for each separate test (%)")

    def rows():
        _open_shortlist(app)
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "One watchlist company at a time")

    next(w for w in app.checkbox if w.label == "Compare shortlist on portfolio down days").check()
    assert not rows() and weight().value is None
    weight().set_value(100.)
    assert not rows() and any("less than 100%" in w.value for w in app.caption)
    weight().set_value(50.)
    original = rows()
    assert original == [
        ["Stocks alone", "—", "—", "0.00%", "−20.00%", _DAYS[1], _DAYS[3], "2", "0"],
        [first.ticker, "57.89%", "52.38%", "+5.00%", "−15.00%", _DAYS[1], _DAYS[2], "2", "0"],
        [second.ticker, "55.56%", "33.33%", "−25.00%", "−25.00%", _DAYS[1], _DAYS[4], "20", "20"]]
    # A new intermediate close can move the peak without changing either endpoint.
    prices(second, [100, 100, 110, 100, 50])
    assert not rows() and weight().value is None
    prices(second, [100, 100, 100, 100, 90])
    assert not rows()
    weight().set_value(50.)
    revised = rows()
    assert revised[:2] == original[:2] and revised[2][4:] == ["−10.00%", _DAYS[1], _DAYS[3], "20", "20"]
    assert any(second.ticker in w.value and "longer" in w.value for w in app.caption)
    checks[first.identity]["last_split"] = _DAYS[12]
    assert not rows() and weight().value is None
    weight().set_value(50.)
    assert rows() == [revised[0], revised[2]]
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_shortlist_compares_all_mixes_from_the_same_high_even_when_loss_dates_shift(
        tmp_path, portfolio, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    app, profile, prices, first, second = _shortlist_app(tmp_path, portfolio, monkeypatch)
    next(w for w in app.checkbox if w.label == "Compare shortlist on portfolio down days").check()
    _open_shortlist(app)

    def weight():
        return next(w for w in app.number_input if w.label == "Opening weight for each separate test (%)")

    def dates():
        return next((w for w in app.selectbox if w.label == "Compare mixes over the same decline"), None)

    def rows():
        _open_shortlist(app)
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Mix returns on the same dates")

    weight().set_value(50.)
    assert not rows() and len(dates().options) == 3
    assert _DAYS[1] in dates().options[0] and _DAYS[3] in dates().options[0]
    dates().select_index(0)
    assert rows() == [
        ["Stocks alone", "—", "−20.00 pp", "—", "−20.00%", "—"],
        [first.ticker, "50.00%", "−10.00 pp", "+5.00 pp", "−5.00%", "+15.00 pp"],
        [second.ticker, "50.00%", "−10.00 pp", "0.00 pp", "−10.00%", "+10.00 pp"]]
    assert second.ticker in dates().options[2] and _DAYS[4] in dates().options[2]
    dates().select_index(2)
    assert rows() == [
        ["Stocks alone", "—", "0.00 pp", "—", "0.00%", "—"],
        [first.ticker, "50.00%", "0.00 pp", "+5.00 pp", "+5.00%", "+5.00 pp"],
        [second.ticker, "50.00%", "0.00 pp", "−25.00 pp", "−25.00%", "−25.00 pp"]]
    weight().set_value(20.)
    assert not rows() and dates().value is None
    # Both mixes share a peak after their weights have drifted. Stocks never decline.
    for p in profile.positions:
        prices(p, [100])
    prices(first, [100, 200, 150])
    prices(second, [100, 150, 140])
    assert not rows() and dates() is None and weight().value is None
    weight().set_value(20.)
    assert not rows() and len(dates().options) == 1
    assert all(t in dates().options[0] for t in (first.ticker, second.ticker, _DAYS[1], _DAYS[2]))
    dates().select_index(0)
    assert rows()[1:] == [
        [first.ticker, "33.33%", "0.00 pp", "−8.33 pp", "−8.33%", "−8.33 pp"],
        [second.ticker, "27.27%", "0.00 pp", "−1.82 pp", "−1.82%", "−1.82 pp"]]
    prices(first, [100])
    prices(second, [100])
    assert not rows()
    weight().set_value(20.)
    assert not rows() and dates() is None
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == profile


def test_shortlist_stays_flat_when_candidate_offsets_each_portfolio_move():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _shortlist_mixes

    values = [{A.identity: Decimal(p)} for p in [100, 80] + [100] * 20]
    series = {"NEW": list(map(Decimal, [100, 120] + [100] * 20)),
              "OTHER": list(map(Decimal, [100] + [80, "80.001"] * 10 + [80]))}
    replay = _shortlist_mixes(_DAYS, values, series, 50)
    rows = replay.rows
    assert rows[1] == ("NEW", "60.00%", "50.00%", "0.00%", "No decline", "—", "—", 0, 0)
    assert rows[0][4] == rows[2][4] == "−20.00%" and rows[2][-1] == 21
    assert not replay.longer


def test_one_reviewed_assumption_can_show_higher_exposure_in_each_separate_candidate_mix(
        tmp_path, portfolio, monkeypatch):
    from src.online_company_prices import price_source_url
    from src.personal_research_list import add_research_issuer
    from test_holdings_risk_mix import _weight_rows
    from test_personal_research_list import search_session

    _, checks = portfolio
    new = "ZERO", "0000009001"
    tracked = add_research_issuer("local", *new, search_session((*new, False)), project_root=tmp_path)
    original = load_position_profile("local", tracked, project_root=tmp_path)
    one, two, three, candidate = original.positions
    sheet = save_positions("local", tracked, original.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    notes = {p.identity: _summary("Data center spending rose.") for p in (one, two)}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {}, set()))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes, notes)
    links = tuple(store.HypothesisLink(*p.identity, "Receives orders.", "Cancellations rise.", evidence[p.identity])
                  for p in (one, two))
    monkeypatch.setattr(store, "_now", lambda: _NOW - timedelta(minutes=1))
    store.save_hypothesis(tmp_path, question, "Orders slow", links, profile_revision=sheet.revision, revision=None)
    saved = store.load_hypotheses(tmp_path)
    checks[new] = dict(checks[candidate.identity], price_url=price_source_url(new[0]))
    for pos, price in zip((one, two, three, candidate), (180, 30, 20, 100), strict=True):
        checks[pos.identity].update(last_split=None, closes=[(d, price) for d in _DAYS], close=price)
    checks[new].update(last_split=None, close=200, closes=list(zip(_DAYS, [100] + [200] * 21, strict=True)))
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    next(w for w in app.multiselect if w.label == "Unheld companies to review together").set_value(
        [candidate.identity, new])
    _open_shortlist(app)
    next(w for w in app.checkbox if w.label == "Compare shortlist on portfolio down days").check()
    _open_shortlist(app)

    def rows(title="Watchlist exposure to one assumption"):
        _open_shortlist(app)
        return _weight_rows("".join(h.proto.body for h in app.get("html")), title)

    def review():
        return next(w for w in app.checkbox if w.label.startswith("I reviewed these links and excerpts"))

    def weight():
        return next(w for w in app.number_input if w.label == "Opening weight for each separate test (%)")

    weight().set_value(20.)
    assert not rows()
    next(w for w in app.selectbox if w.label == "Shared assumption for the shortlist").select_index(0)
    assert not rows() and not review().value
    assert any("Cancellations rise." in t.value for t in app.text)
    assert any("Operating disclosure notes" in h.proto.body and "Data center spending rose." in h.proto.body
               for h in app.get("html"))
    review().check()
    assert rows() == [
        [candidate.ticker, "80.00%", "64.00%", "84.00%", "+4.00 pp", "60.00% → 48.00%", "22 of 22"],
        [new[0], "80.00%", "53.33%", "86.67%", "+6.67 pp", "60.00% → 40.00%", "22 of 22"]]
    weight().set_value(50.)
    assert not rows() and not review().value
    review().check()
    assert rows()[1][-1] == "1 of 22"
    # Use the individual company comparison without a second assumption or a second candidate.
    next(w for w in app.multiselect if w.label == "Unheld companies to review together").set_value([])
    next(w for w in app.selectbox if w.label == "Unheld company to compare").select(candidate.identity)
    assert not rows()
    next(w for w in app.checkbox if w.label.startswith("Compare on portfolio down days")).check()
    _open_shortlist(app)
    next(w for w in app.number_input if w.label.startswith("Hypothetical opening weight")).set_value(20.)
    assert not rows() and not review().value
    review().check()
    assert rows()[0][1:4] == ["80.00%", "64.00%", "84.00%"]
    notes[one.identity] = _summary("Data center spending fell.")
    assert not rows() and not any(w.label.startswith("I reviewed these links and excerpts") for w in app.checkbox)
    assert store.load_hypotheses(tmp_path) == saved
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def test_shortlist_requires_confirmation_for_portfolio_comparisons(tmp_path, portfolio, monkeypatch):
    app, *_ = _shortlist_app(tmp_path, portfolio, monkeypatch, confirmed=False)
    assert not any(w.label == "Unheld companies to review together" for w in app.multiselect)
    assert not any(w.label == "Compare shortlist on portfolio down days" for w in app.checkbox)


def test_candidate_drawdown_uses_its_own_tied_high_and_includes_interim_portfolio_losses():
    from decimal import Decimal
    from src.holdings_watchlist_fit import _watchlist_drawdowns

    # The last $120 high starts the candidate decline. Portfolio value dips to $80 and recovers to $105.
    prices = list(map(Decimal, [100, 120, 120, 105, 90, 120, 90] + [100] * 15))
    values = [{A.identity: Decimal(v)} for v in [120, 110, 100, 80, 105] + [105] * 17]
    rows, full = _watchlist_drawdowns(DAYS, prices, values, "NEW", candidate_led=True)
    assert (full.peak, full.trough) == (DAYS[2], DAYS[4])
    assert full.opening == 100 and full.candidate == -25 and full.changes == ((A.identity, 5),)
    assert rows[0][1:] == (DAYS[2], DAYS[4], "+5.00%", "−25.00%", "−30.00 pp", DAYS[3], "−20.00%")
    assert rows[1][1:] == rows[0][1:]
    assert rows[2][1] == "No decline" and "0.00%" not in rows[2]
    prices[11:] = list(map(Decimal, [150, 75] + [100] * 9))
    rows, full = _watchlist_drawdowns(DAYS, prices, values, "NEW", candidate_led=True)
    assert full.peak == DAYS[11] and full.trough == DAYS[12]
    assert "−50.00%" in rows[2] and "−25.00%" in rows[1]


def test_same_decline_dates_count_once_and_a_recovery_can_reverse_or_have_no_later_close():
    from decimal import Decimal
    from src.holdings_watchlist_fit import _recovery_rows, _watchlist_drawdowns

    prices = list(map(Decimal, [200, 150, 175, 200, 180] + [180] * 17))
    values = [{A.identity: Decimal(v)} for v in [100, 80, 100, 110, 100] + [100] * 17]

    def recoveries():
        events = [_watchlist_drawdowns(DAYS, prices, values, "NEW", candidate_led=flag)[1]
                  for flag in (False, True)]
        return _recovery_rows(DAYS, prices, values, "NEW", *events)

    assert recoveries() == [
        ("Both", DAYS[0], DAYS[1], "Portfolio", "−20.00%", "+25.00%", "0.00%", DAYS[2]),
        ("Both", DAYS[0], DAYS[1], "NEW", "−25.00%", "+20.00%", "−10.00%", DAYS[3] + " · Below again"),
    ]
    prices[-2:] = [Decimal("200"), Decimal("90")]
    values[-1] = {A.identity: Decimal("50")}
    rows = recoveries()
    assert len(rows) == 4 and all(r[2] == DAYS[-1] and r[5] == "—" and r[-1] == "No later close" for r in rows)
    assert rows[0][:2] == ("Portfolio", DAYS[3]) and rows[2][:2] == ("NEW", DAYS[-2])


def test_candidate_mix_uses_one_opening_weight_without_rebalancing_or_assuming_a_decline():
    from decimal import Decimal

    import pytest
    from src.holdings_watchlist_scenario import _mix_windows

    def mix(weight, candidate, held):
        prices = list(map(Decimal, candidate))
        values = [{A.identity: Decimal(v)} for v in held]
        return _mix_windows(tuple(_DAYS), prices, values, weight, ticker="NEW")

    # The first session doubles the candidate's price. A subsequent 50% drop loses a third
    # of the mix, even though the candidate started at half of the initial value.
    flat = [100] * 22
    candidate = [100] + [200] * 11 + [100] * 10
    replay = mix(50., candidate, flat)
    rows, events, closing, concentration = replay.windows, replay.events, replay.closing_weight, replay.concentration
    assert [row[:4] for row in concentration] == [
        ("Opening", _DAYS[0], "50.00%", "Tied for 1"),
        ("Peak weight", _DAYS[1], "66.67%", "1"),
        ("Latest", _DAYS[-1], "50.00%", "Tied for 1")]
    assert "AAA, NEW (tied)" in concentration[0][5]
    assert concentration[1][6] == "—" and concentration[1][7] == "NEW + AAA · 100.00%"
    assert closing == 50
    assert rows[0] == ("Full 21", "50.00%", "50.00%", "0.00%", "0.00%", "No decline", "−33.33%")
    assert rows[1][1:3] == ("66.67%", "66.67%")
    assert rows[2][1:3] == ("66.67%", "50.00%")
    assert events == [("Mix", _DAYS[11], _DAYS[12], "0.00%", "−33.33%", "0.00 pp", "−33.33 pp")]
    assert replay.recoveries == {"Mix": [
        (_DAYS[12], "Stocks at or above at trough", "0.00%", "−33.33%", "0.00 pp", "−33.33 pp"),
        (_DAYS[-1], "Mix still below", "0.00%", "−33.33%", "0.00 pp", "−33.33 pp")]}
    replay = mix(50, flat, candidate)
    rows, events, concentration = replay.windows, replay.events, replay.concentration
    assert len(concentration) == 2 and concentration[0][0] == "Opening · peak weight"
    assert events[0][0] == "Both" and len(events) == 1
    assert list(replay.recoveries) == ["Both"]
    assert rows[0][-2:] == ("−50.00%", "−33.33%")
    replay = mix(50, [100, 120] + [120] * 20, [100, 80] + [80] * 20)
    rows, events, closing = replay.windows, replay.events, replay.closing_weight
    assert closing == 60
    assert rows[0][-2:] == ("−20.00%", "No decline")
    assert events[0][0] == "Stocks" and events[0][-2:] == ("−10.00 pp", "+10.00 pp")
    assert [row[:2] for row in replay.recoveries["Stocks"]] == [
        (_DAYS[1], "Mix at or above at trough"), (_DAYS[-1], "Stocks still below")]
    falling = mix(50, [100, 120] + [110] * 20, [100] + [80] * 21)
    assert falling.recoveries["Stocks"][0][1] == "Mix at or above at trough · Now below"
    assert not mix(50, flat, [100] * 21 + [90]).recoveries
    for weight in (0, 100, True, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            mix(weight, flat, flat)

    # The unchanged candidate price can gain weight when other holdings fall.
    held = [{A.identity: Decimal(60), B.identity: Decimal(40)} for _ in flat]
    held[-1] = {A.identity: Decimal(10), B.identity: Decimal(15)}
    replay = _mix_windows(tuple(_DAYS), list(map(Decimal, flat)), held, 20, ticker="NEW")
    closing, concentration = replay.closing_weight, replay.concentration
    assert closing == 50 and len(concentration) == 2
    assert concentration[0][-2:] == ("AAA + BBB · 100.00%", "AAA + BBB · 80.00%")
    assert concentration[-1] == ("Latest · peak weight", _DAYS[-1], "50.00%", "1", "BBB · 60.00%",
                                 "NEW · 50.00%", "BBB + AAA · 100.00%", "NEW + BBB · 80.00%")


def test_shallower_candidate_drawdown_can_last_longer_and_equal_highs_end_the_streak():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _mix_windows
    from test_holdings_risk_mix import _weight_rows

    title = "Closes below each basket’s running high"
    # A new high on the same day as a recovery ends one stretch. A later tie ends the next.
    stocks = [100, 80, 110, 109, 110] + [110] * 17
    prices = [100, 100, 86, 87, 90] + [89] * 17
    values = [{A.identity: Decimal(n)} for n in stocks]
    replay = _mix_windows(tuple(_DAYS), list(map(Decimal, prices)), values, 50, ticker="NEW")
    assert _weight_rows(replay.duration, title) == [
        ["Stocks", "−20.00%", "2", "1", _DAYS[0], _DAYS[2], "0"],
        ["Mix", "−10.00%", "20", "17", _DAYS[4], "Still below", "17"]]
    assert "Mix had a smaller maximum decline" in replay.duration
    assert replay.recoveries["Both"] == [
        (_DAYS[2], "Stocks regained", "+10.00%", "−2.00%", "+5.00 pp", "−7.00 pp"),
        (_DAYS[4], "Mix regained · Below again", "+10.00%", "0.00%", "+5.00 pp", "−5.00 pp")]
    prices = [100, 100, 90, 91, 90] + [90] * 17
    replay = _mix_windows(tuple(_DAYS), list(map(Decimal, prices)), values, 50, ticker="NEW")
    assert _weight_rows(replay.duration, title)[1][2:] == ["1", "1", _DAYS[0], _DAYS[2], "0"]
    assert "smaller maximum decline" not in replay.duration
    assert replay.recoveries["Both"] == [
        (_DAYS[2], "Stocks regained / Mix regained", "+10.00%", "0.00%", "+5.00 pp", "−5.00 pp")]
    # Same hypothetical opening weight, but the candidate has doubled before the stock decline.
    prices = [100, 200, 200, 205, 190] + [190] * 17
    stocks = [100, 100, 80, 95, 100] + [100] * 17
    replay = _mix_windows(tuple(_DAYS), list(map(Decimal, prices)), [{A.identity: Decimal(n)} for n in stocks],
                          50, ticker="NEW")
    assert replay.recoveries["Both"] == [
        (_DAYS[3], "Mix regained · Below again", "−5.00%", "0.00%", "−1.67 pp", "+1.67 pp"),
        (_DAYS[4], "Stocks regained", "0.00%", "−3.33%", "0.00 pp", "−3.33 pp")]


def test_candidate_first_decline_above_limit_uses_each_high_and_two_decimal_precision():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _mix_windows
    from test_holdings_risk_mix import _weight_rows

    values = [{A.identity: Decimal(100)}] * 22
    prices = list(map(Decimal, ["100", "200", "169.99", "169.98", "205"] + ["125"] * 17))
    replay = _mix_windows(DAYS, prices, values, 50, ticker="NEW", limits={"drawdown": "10"})
    assert "First decline above 10.00%" in replay.duration and not replay.limits
    rows = _weight_rows(replay.duration, "Closes below each basket’s running high")
    # Mix drops from 150 to 134.995, still 10.00% at display precision, then to 134.99.
    assert [row[-1] for row in rows] == ["Never", DAYS[3]]
    assert replay.intervals == {(4, 5): "Worst · Mix", (1, 3): "First crossing · Mix"}
    no_rule = _mix_windows(DAYS, prices, values, 50, ticker="NEW")
    assert "First decline above" not in no_rule.duration
    assert no_rule.intervals == {(4, 5): "Worst · Mix"}
    assert no_rule.events == replay.events and no_rule.path == replay.path


def test_candidate_limits_compare_all_closes_at_display_precision_and_preserve_missing_baselines():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _mix_windows

    flat = [Decimal(100)] * 22
    held = [{A.identity: Decimal(60), B.identity: Decimal(40)} for _ in flat]
    # At 20%, AAA starts at 48% in the mix. A candidate jump then puts NEW above 55%.
    candidate = flat.copy()
    candidate[4] = Decimal(600)
    limits = {"largest": "55", "top_two": "80", "drawdown": "10"}
    def readings(values, rules):
        return _mix_windows(DAYS, candidate, values, 20., ticker="NEW", limits=rules).limits

    assert not readings(held, {}) and not readings(held, {"drawdown": "10"})
    assert readings(held, limits) == [
        ("Largest · 55.00%", "22", "1", "0", f"21 · {DAYS[0]}"),
        ("Top two · 80.00%", "22", "1", "0", f"21 · {DAYS[0]}")]
    # With unchanged dollars per name, the candidate can be the only cause of exceeding today's rule.
    even = [{A.identity: Decimal(50), B.identity: Decimal(50)} for _ in flat]
    assert readings(even, {"largest": "50"}) == [("Largest · 50.00%", "0", "1", f"1 · {DAYS[4]}", "0")]
    candidate[4] = Decimal("400.001")
    assert readings(even, {"largest": "50"})[0][1:] == ("0", "0", "0", "0")
    assert readings([{A.identity: Decimal(100)} for _ in flat], {"top_two": "95"}) == [
        ("Top two · 95.00%", "—", "22", "—", "—")]


def test_watchlist_on_whole_portfolio_down_days_uses_all_confirmed_shares_and_keeps_the_candidate_out(
        tmp_path, portfolio, monkeypatch):
    from src.holdings_alert_rules import load_rules, save_rules

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    one, two, candidate, other = profile.positions
    current = save_positions("local", tracked, (one, two), project_root=tmp_path, as_of=_DAYS[0])
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))

    def prices(position, values):
        bars = list(zip(_DAYS, values + [values[-1]] * (22 - len(values)), strict=True))
        checks[position.identity].update(last_split=None, closes=bars, close=bars[-1][1])

    # One share gained 10 while two shares each lost 6. Then both stocks contributed equally.
    prices(one, [100, 110, 108, 110])
    prices(two, [100, 94, 93, 92])
    prices(candidate, [100, 105, 94.5, 80])
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Watchlist on portfolio declines" in h.proto.body)

    def choose():
        return next(s for s in app.selectbox if s.label == "Unheld company to compare")

    def toggle():
        return next(c for c in app.checkbox if c.label.startswith("Compare on portfolio down days"))

    def drawdowns():
        return "".join(h.proto.body for h in app.get("html") if "Watchlist during portfolio drawdowns" in h.proto.body)

    def reverse():
        return "".join(h.proto.body for h in app.get("html") if "Portfolio during watchlist drawdowns" in h.proto.body)

    def recovery():
        return "".join(h.proto.body for h in app.get("html") if "After the drawdown trough" in h.proto.body)

    assert not render()
    choose().select(candidate.identity)
    assert not render() and not toggle().value
    toggle().check()
    table = render()
    assert all(s in table for s in ("−0.67%", "+5.00%", "−4.00 pp", "−1.34%", "−10.00%", "−0.67 pp",
                                    one.ticker + ", " + two.ticker, candidate.ticker))
    assert other.ticker not in table and _DAYS[3] not in table and table.index(_DAYS[2]) < table.index(_DAYS[1])
    assert any("fell on 1 of 2" in w.value and "21 sessions" in w.value for w in app.caption)
    full, earlier, latest = (next(row for row in drawdowns().split("</tr>") if label in row)
                             for label in ("Full 21", "Earlier 10", "Latest 10"))
    assert all(v in full for v in (_DAYS[0], _DAYS[2], "−2.00%", "−5.50%", "−3.50 pp"))
    assert any(all(v in row for v in ("Full 21", _DAYS[1], _DAYS[3], "−23.81%", "−1.34%"))
               for row in reverse().split("</tr>"))
    assert all(v in earlier for v in (_DAYS[1], _DAYS[2], "−1.34%", "−10.00%"))
    assert "No decline" in latest and "0.00%" not in latest

    def weight():
        return next(w for w in app.number_input if w.label == f"Hypothetical opening weight for {candidate.ticker} (%)")

    def replay(title="Fixed opening mix versus current stocks"):
        return "".join(h.proto.body for h in app.get("html") if title in h.proto.body)

    assert not replay() and weight().value is None
    weight().set_value(20.)
    assert render() == table
    full = next(row for row in replay().split("</tr>") if "Full 21" in row)
    assert all(v in full for v in ("20.00%", "16.95%", "−2.00%", "−5.60%", "−6.04%"))
    duration = "Closes below each basket’s running high"
    assert all(v in replay(duration) for v in ("Stocks", "Mix", "Still below", _DAYS[0], _DAYS[1]))
    concentration = "Watchlist weight and concentration"
    assert all(v in replay(concentration) for v in ("Peak weight", _DAYS[1], "16.95%", "83.05%"))
    assert other.ticker not in replay(concentration)
    rules = "Concentration above saved limits"
    assert not replay(rules)
    save_rules(tmp_path, current.revision, None, {"largest": "60", "top_two": "85", "drawdown": "2"}, {})
    saved_limits = load_rules(tmp_path)
    assert render() == table and weight().value == 20.
    assert "First decline above 2.00%" in replay(duration)
    assert "Never" in replay(duration) and _DAYS[2] in replay(duration)
    assert all(v in replay(rules) for v in ("Largest · 60.00%", "Top two · 85.00%", f"22 · {_DAYS[0]}"))
    assert load_rules(tmp_path) == saved_limits
    events = replay("Compare drawdowns on the same dates")
    assert any(all(v in row for v in ("Mix", _DAYS[1], _DAYS[3], "−1.34%", "−6.04%", "−1.06 pp", "−4.98 pp"))
               for row in events.split("</tr>"))
    assert any(all(v in row for v in ("Stocks", _DAYS[0], _DAYS[2], "−2.00%", "−2.70%"))
               for row in events.split("</tr>"))
    label = "Recovery from the stock portfolio’s largest decline"
    assert all(text in replay(label) for text in (_DAYS[-1], "Stocks still below / Mix still below",
                                                  "−2.00%", "−5.60%", "−1.60 pp", "−4.00 pp"))
    mix_label = "Recovery from the mix’s largest decline"
    assert all(text in replay(mix_label) for text in (_DAYS[1], _DAYS[3], _DAYS[-1],
                                                      "Stocks still below / Mix still below", "−6.04%", "−4.98 pp"))
    assert load_position_profile("local", tracked, project_root=tmp_path) == current
    # Ignore the candidate's own low outside the portfolio window. Include an interim dip before recovery.
    prices(candidate, [100, 80, 105, 40])
    assert render()
    assert not replay() and not replay(concentration) and not replay(rules) and weight().value is None
    assert not replay(duration) and not replay(label) and not replay(mix_label)
    full = next(row for row in drawdowns().split("</tr>") if "Full 21" in row)
    assert all(v in full for v in ("−2.00%", "+5.00%", "+7.00 pp", "−20.00%", _DAYS[1]))
    assert "−60.00%" not in full
    assert any(all(v in row for v in ("Portfolio", _DAYS[0], _DAYS[2], candidate.ticker,
                                      "+5.00%", "−61.90%", "−60.00%", "At or above at trough · Now below"))
               for row in recovery().split("</tr>"))
    assert "Not regained" in recovery() and other.ticker not in recovery()
    prices(candidate, [100, 105, 94.5, 80])
    assert {w.proto.url for w in app.get("link_button") if w.label.endswith("· Comparison prices")} == {
        checks[p.identity]["price_url"] for p in (one, two, candidate)}
    checks[two.identity]["last_split"] = _DAYS[7]
    assert not render() and any("every current holding" in w.value for w in app.caption)
    assert not replay() and not replay(concentration)
    assert not any(w.label.startswith("Hypothetical opening weight") for w in app.number_input)
    assert not drawdowns() and not reverse() and not recovery()
    prices(two, [100, 105, 106, 107])
    assert not render() and any("no declines" in w.value for w in app.caption)
    assert not drawdowns()
    assert "+1.25%" in reverse() and "−23.81%" in reverse()
    prices(candidate, [100, 100, 101])
    assert not render() and not reverse() and not recovery()
    assert any(candidate.ticker in w.value and "no drawdown" in w.value for w in app.caption)
    prices(candidate, [100, 105, 94.5, 80])
    choose().select(other.identity)
    assert not render() and not toggle().value and not reverse() and not recovery()
    assert load_position_profile("local", tracked, project_root=tmp_path) == current
    assert store.load_hypotheses(tmp_path) == ((), None)
    save_positions("local", tracked, (one,), project_root=tmp_path, as_of=_DAYS[0], confirmed=False)
    assert not render()
    assert not any(s.label == "Unheld company to compare" for s in app.selectbox)
    assert not any(c.label.startswith("Compare on portfolio down days") for c in app.checkbox)
    save_positions("local", tracked, (one,), project_root=tmp_path, as_of=_DAYS[0])
    assert not render()
    choose().select(candidate.identity)
    assert not render() and not toggle().value
    toggle().check()
    refreshed = render()
    assert one.ticker in refreshed and two.ticker not in refreshed and _DAYS[1] not in refreshed
    assert any("fell on 1 of 1" in w.value for w in app.caption)


def test_candidate_can_create_the_first_overlap_when_reviewed_assumptions_are_disjoint():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _link_weights, _mix_windows

    values = {("AAA", "1"): Decimal(60), ("BBB", "2"): Decimal(30), ("CCC", "3"): Decimal(10)}
    memberships = {("AAA", "1"): {1}, ("BBB", "2"): {2}}
    prices = [Decimal(100)] * 22
    prices[4] = prices[6] = Decimal(300)
    path = _mix_windows(DAYS, prices, [values] * 22, 25, ticker="NEW").path
    rows = _link_weights(path, memberships, {1, 2})
    assert [row[:5] for row in rows] == [("#1", "60.00%", "45.00%", "70.00%", "+10.00 pp"),
                    ("#2", "30.00%", "22.50%", "47.50%", "+17.50 pp"),
                    ("Any selected", "90.00%", "67.50%", "92.50%", "+2.50 pp"),
                    ("Two or more", "0.00%", "0.00%", "25.00%", "+25.00 pp")]
    assert rows[-1][5:] == ("50.00%", DAYS[4], "50.00 pp")
    assert rows[0][5:] == ("80.00%", DAYS[4], "50.00 pp")
    assert _link_weights(path, memberships, {1})[-1][3:] == ("0.00%", "0.00 pp", "—", "—", "—")
    assert not _link_weights(path, memberships, {1, 3})
    assert not _link_weights(path, {("AAA", "4"): {1, 2}}, {1, 2})


def test_lower_name_concentration_can_hide_more_shared_exposure_on_the_same_close():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _mix_windows, _shared_tradeoffs

    held = {("AAA", "1"): Decimal(60), ("BBB", "2"): Decimal(30), ("CCC", "3"): Decimal(10)}
    links = {("AAA", "1"): {1}, ("BBB", "2"): {2}}
    prices = [Decimal(100)] * 22
    prices[3] = prices[4] = Decimal(300)  # A 50% candidate leaves the top two at 80%.
    prices[6] = Decimal(600)  # Now the largest holding exceeds 60%, while the top two are below 90%.
    path = _mix_windows(DAYS, prices, [held] * 22, 25, ticker="NEW").path
    rows = _shared_tradeoffs(path, links, {1, 2}, "NEW")
    assert ("Two or more", "Largest", "21 of 22", DAYS[3], "60.00% → 50.00%", "0.00% → 50.00%",
            "+50.00 pp") in rows
    assert ("Two or more", "Top two", "22 of 22", DAYS[6], "90.00% → 86.67%", "0.00% → 66.67%",
            "+66.67 pp") in rows
    assert ("#1", "Largest", "21 of 22", DAYS[3], "60.00% → 50.00%", "60.00% → 80.00%", "+20.00 pp") in rows
    assert {row[0] for row in _shared_tradeoffs(path, links, {1}, "NEW")} == {"#1", "Any selected"}
    assert not _shared_tradeoffs(path, links, {3}, "NEW")
    assert not _shared_tradeoffs(path, links, {1, 2}, "AAA")
    assert not _shared_tradeoffs(path, {k: {1, 2} for k in held}, {1, 2}, "NEW")


def test_mix_alone_can_fall_and_recover_with_no_saved_limit_or_stock_decline():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _decline_rows, _mix_windows

    held = {A.identity: Decimal(60), B.identity: Decimal(40)}
    prices = list(map(Decimal, [100, 200, 110, 180, 200] + [170] * 17))
    replay = _mix_windows(DAYS, prices, [held] * 22, 50, ticker="NEW")
    assert replay.intervals == {(1, 2): "Worst · Mix"}
    rows = _decline_rows(replay.path, replay.intervals, {A.identity: {1, 2}}, {1}, "NEW")
    assert rows[-2:] == [
        ("Worst · Mix", DAYS[1], DAYS[2], "#1 · NEW (hypothetical)", "—", "−30.00 pp"),
        ("Worst · Mix", DAYS[1], DAYS[2], "Basket return", "0.00%", "−30.00%")]
    assert replay.recoveries["Mix"][-1] == (
        DAYS[4], "Mix regained · Below again", "0.00%", "0.00%", "0.00 pp", "0.00 pp")


def test_limit_crossings_share_tied_peak_and_keep_offsets_unlinked_and_candidate_separate():
    from decimal import Decimal
    from src.holdings_watchlist_scenario import _decline_rows, _mix_windows

    a, b, c = A.identity, B.identity, C.identity
    opening = {a: Decimal(60), b: Decimal(30), c: Decimal(10)}
    tied = {a: Decimal(50), b: Decimal(35), c: Decimal(15)}
    lost = {a: Decimal(30), b: Decimal(40), c: Decimal(15)}
    replay = _mix_windows(DAYS, [Decimal(100)] * 2 + [Decimal(90)] * 20,
                          [opening, tied] + [lost] * 20, 20, ticker="NEW", limits={"drawdown": "10"})
    reason = "Worst · Both / First crossing · Both"
    assert replay.intervals == {(1, 2): reason}
    links = {a: {1, 2}, b: {2}}
    rows = _decline_rows(replay.path, replay.intervals, links, {1, 2}, "NEW")
    assert rows == [
        (reason, DAYS[1], DAYS[2], "#1 + #2 · AAA", "−20.00 pp", "−16.00 pp"),
        (reason, DAYS[1], DAYS[2], "#2 · BBB", "+5.00 pp", "+4.00 pp"),
        (reason, DAYS[1], DAYS[2], "Unlinked · CCC", "0.00 pp", "0.00 pp"),
        (reason, DAYS[1], DAYS[2], "#1 + #2 · NEW (hypothetical)", "—", "−2.00 pp"),
        (reason, DAYS[1], DAYS[2], "Basket return", "−15.00%", "−14.00%")]
    assert not _decline_rows(replay.path, replay.intervals, links, {3}, "NEW")
    assert not _decline_rows(replay.path, replay.intervals, {("AAA", "4"): {1}}, {1}, "NEW")


def test_watchlist_overlap_uses_distinct_holdings_and_calendar_windows_after_review(tmp_path, portfolio, monkeypatch):
    from src.holdings_alert_rules import save_rules

    tracked, checks = portfolio
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    one, shared, third, candidate = sheet.positions
    current = save_positions("local", tracked, sheet.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    save_rules(tmp_path, current.revision, None, {"drawdown": "3"}, {})
    notes = {p.identity: _summary("Capital spending grew.") for p in current.positions}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes, notes)
    clock = [_NOW - timedelta(minutes=1)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    for index, group in enumerate(((one, shared), (shared, third))):
        links = tuple(store.HypothesisLink(*p.identity, "Volume increases.", "Orders fall.", evidence[p.identity])
                      for p in group)
        store.save_hypothesis(tmp_path, question, f"Event {index}", links, profile_revision=current.revision,
                              revision=store.load_hypotheses(tmp_path)[1])
        clock[0] += timedelta(seconds=1)
    original = store.load_hypotheses(tmp_path)
    # One of the three portfolio losses is on the oldest return. Only the first two
    # include a net loss in the overlapping group. The worst session is day two.
    def prices(p, changes):
        bars = [(day, changes.get(i, 100)) for i, day in enumerate(_DAYS)]
        checks[p.identity].update(last_split=None, closes=bars, close=bars[-1][1])

    prices(one, {12: 88})
    prices(shared, {1: 97, 2: 85, 12: 103})
    prices(third, {})
    prices(candidate, {1: 110, 2: 99, 12: 75})
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Watchlist and overlapping losses"'
                       in h.proto.body)

    def toggle(label):
        return next(c for c in app.checkbox if label in c.label)

    def attribution():
        return "".join(h.proto.body for h in app.get("html")
                       if 'aria-label="Linked holdings during the two drawdowns"' in h.proto.body)

    def weight():
        return next(w for w in app.number_input if w.label.startswith("Hypothetical opening weight"))

    def links():
        return next((w for w in app.multiselect if w.label.startswith("Possible links for")), None)

    def exposure():
        return "".join(h.proto.body for h in app.get("html") if "Candidate and shared exposure" in h.proto.body)

    def tradeoffs():
        return "".join(h.proto.body for h in app.get("html") if "Lower concentration with more shared exposure"
                       in h.proto.body)

    def crossings():
        return "".join(h.proto.body for h in app.get("html") if "Business links during stock and mix declines"
                       in h.proto.body)

    assert not render()
    next(w for w in app.selectbox if w.label == "Unheld company to compare").select(candidate.identity)
    assert not render()
    toggle("Compare on portfolio down days").check()
    toggle("Compare overlap across").check()
    assert not render()
    next(w for w in app.multiselect if w.label == "Assumptions to compare").set_value([0, 1])
    assert not render() and not attribution()
    weight().set_value(25.)
    assert not render() and not links() and not exposure() and not crossings()
    toggle("I reviewed the selected links").check()
    table = render()
    assert links().value == [] and not exposure() and not crossings()
    links().set_value([1])
    assert render() == table and "Two or more" in exposure()
    assert tradeoffs() and "Two or more" not in tradeoffs()
    # Two shares of the overlapping holding contribute 206 of 744 at its peak without the candidate link.
    assert any(all(v in row for v in ("Two or more", "33.33%", "25.00%", "−8.33 pp", "27.69%", _DAYS[12]))
               for row in exposure().split("</tr>"))
    links().set_value([1, 2])
    assert render() == table
    assert "Two or more" in tradeoffs() and "Any selected" not in tradeoffs()
    attribution_rows = crossings().split("</tr>")
    assert crossings().count("Basket return") == 3
    assert "Worst · Stocks / First crossing · Stocks" in crossings()
    assert "First crossing · Mix" in crossings()
    assert any(all(v in row for v in ("Worst · Mix", _DAYS[1], _DAYS[12],
                                      f"#1 + #2 · {candidate.ticker} (hypothetical)", "−8.60 pp"))
               for row in attribution_rows)
    assert any(all(v in row for v in ("Stocks", _DAYS[0], _DAYS[2], f"#1 + #2 · {shared.ticker}", "−5.00 pp",
                                      "−3.75 pp")) for row in attribution_rows)
    assert any(all(v in row for v in ("Mix", _DAYS[1], _DAYS[2], f"#1 + #2 · {candidate.ticker} (hypothetical)",
                                      "−2.70 pp")) for row in attribution_rows)
    assert any(all(v in row for v in ("Two or more", "33.33%", "25.00%", "50.00%", "+16.67 pp",
                                      "50.86%", _DAYS[1], "27.03 pp"))
               for row in exposure().split("</tr>"))
    assert any("Any selected" in row and _DAYS[0] in row and "100.00%" in row
               for row in exposure().split("</tr>"))
    weight().set_value(10.)
    assert render() == table and links().value == [] and not exposure()
    assert not tradeoffs() and not crossings()
    both = attribution()
    assert all(x in both for x in (_DAYS[0], _DAYS[2], _DAYS[1], _DAYS[12], "−31.82%", "−1.00%"))
    assert both.count(shared.ticker) == 1
    assert any(f"#1 + #2 · {shared.ticker}" in row and "−5.00 pp" in row and "+2.02 pp" in row
               for row in both.split("</tr>"))
    assert any(one.ticker in row and "−2.02 pp" in row for row in both.split("</tr>"))
    assert any("Stock portfolio" in row and "−5.00%" in row and "0.00%" in row for row in both.split("</tr>"))
    assert all(v in both for v in ("Portfolio · latest", f"{candidate.ticker} · latest", _DAYS[-1], "−9.09%"))
    assert any(f"#1 + #2 · {shared.ticker}" in row and "+1.01 pp" in row for row in both.split("</tr>"))
    full, earlier, latest = (next(s for s in table.split("</tr>") if label in s)
                             for label in ("Full 21", "Earlier 10", "Latest 10"))
    assert all(s in full for s in ("2 of 3", "1 of 2", "0.00%", "−2.52 pp", "−25.00%"))
    assert all(s in earlier for s in ("1 of 1", "−10.00%", "−4.04 pp"))
    assert "0 of 1" in latest and "−25.00%" in latest and latest.count(">—</td>") >= 3
    def drawdown_caption():
        return next((c.value for c in app.caption if "Largest portfolio drawdown" in c.value), "")

    assert all(t in drawdown_caption() for t in (_DAYS[0], _DAYS[2], shared.ticker, "−5.00 pp", candidate.ticker,
                                                 "−1.00%"))
    assert any(shared.ticker in c.value and "multiple assumptions" in c.value for c in app.caption)
    details = next(h.proto.body for h in app.get("html") if "Overlapping losses by session" in h.proto.body)
    assert all(s in details for s in (_DAYS[1], _DAYS[2], _DAYS[12], "−1.00 pp", "+1.00 pp", "+10.00%"))
    assert _DAYS[13] not in details
    # A gain of ten elsewhere restores the portfolio, while the shared position remains down ten.
    prices(one, {12: 88, 21: 110})
    prices(shared, {1: 97, 2: 85, 12: 103, 21: 95})
    assert not render() and not attribution()  # latest values changed, so review must be renewed
    toggle("I reviewed the selected links").check()
    assert render()
    assert any(f"#1 + #2 · {shared.ticker}" in row and "−1.67 pp" in row and "−0.67 pp" in row
               for row in attribution().split("</tr>"))
    assert any("Portfolio regained" in c.value and shared.ticker in c.value and "−1.67 pp" in c.value
               for c in app.caption)
    prices(candidate, {})
    assert render() and "No decline" in attribution() and "−1.67 pp" in attribution()
    prices(candidate, {1: 99, 2: 90})
    assert render() and "Both · latest" in attribution() and "Portfolio · latest" not in attribution()
    prices(candidate, {21: 75})
    assert render() and f"{candidate.ticker} · trough" in attribution()
    assert f"{candidate.ticker} · latest" not in attribution() and "Portfolio · latest" in attribution()
    prices(candidate, {1: 110, 2: 99, 12: 75})
    prices(one, {12: 88})
    prices(shared, {1: 97, 2: 85, 12: 103})
    render()
    toggle("I reviewed the selected links").check()
    assert render() == table and not any("Portfolio regained" in c.value for c in app.caption)
    checks[candidate.identity]["last_split"] = _DAYS[4]
    assert not render() and any("Overlap across assumptions" in h.proto.body for h in app.get("html"))
    assert not drawdown_caption() and not attribution()
    checks[candidate.identity]["last_split"] = None
    assert render() == table
    del checks[third.identity]["closes"][6]
    assert not render() and not attribution()
    prices(third, {})
    assert render() == table
    prices(one, {})
    prices(shared, {})
    assert not render() and "−31.82%" in attribution() and "No decline" in attribution()
    prices(candidate, {21: 200})
    assert not render() and not links() and not exposure()
    weight().set_value(25.)
    assert not render()
    links().set_value([1, 2])
    assert not render() and any(all(v in row for v in ("Two or more", "20.00%", "60.00%", "+26.67 pp"))
                                for row in exposure().split("</tr>"))
    prices(candidate, {1: 110, 2: 99, 12: 75})
    assert not render() and not links() and not exposure()
    assert any(f"#1 + #2 · {shared.ticker}" in row and "0.00 pp" in row and "—" in row
               for row in attribution().split("</tr>"))
    weight().set_value(25.)
    assert not render()
    links().set_value([1, 2])
    assert not render() and exposure()
    notes[one.identity] = _summary("Capital spending fell.")
    assert not render() and not any("Overlapping losses by session" in h.proto.body for h in app.get("html"))
    assert not links() and not exposure()
    assert not drawdown_caption() and not attribution()
    assert load_position_profile("local", tracked, project_root=tmp_path) == current
    assert store.load_hypotheses(tmp_path) == original


def test_disputed_prior_sales_and_current_margins_are_withheld_independently():
    from src.holdings_watchlist_fit import _business_spread, latest_statement
    from test_holdings_fundamentals import FICT, KEY

    stamp = _NOW.isoformat()
    context = _context()
    saved, checked = _research(KEY, context, stamp)
    check = dict(filing_status="checked", filing_success_at=stamp)
    current = latest_statement(FICT, saved, checked, check, "Checked", _NOW)[0][0]
    assert current.prior_start == "2024-01-01"
    for mismatch in (dict(start="2025-01-02"), dict(prior_start="2024-01-02"), dict(prior_end="2024-12-30"),
                     dict(form="10-Q"), dict(prior_source=None), dict(currency="CAD"),
                     dict(revenue_label="Revenue · net of interest expense"), dict(revenue_label="")):
        assert _business_spread(current, replace(current, **mismatch)) is None
    net = replace(current, revenue_label="Revenue · net sales")
    assert _business_spread(net, net) == ("0.00 pp", "0.00 pp", "0.00 pp")
    unknown = replace(current, revenue_label="")
    assert _business_spread(unknown, unknown) is None
    faster = replace(current, revenue_yoy_pct=26.006)
    assert _business_spread(current, faster) == ("−1.01 pp", "0.00 pp", "0.00 pp")

    def compare(end, field):
        changed = deepcopy(context)
        period = next(p for p in changed["business_trend"]["periods"] if p["period_end"] == end)
        period["fields"][field]["value"] += 1
        other, _ = _research(KEY, changed, stamp)
        result, _ = latest_statement(FICT, saved, checked, check, "Checked", _NOW, history=[saved, other])
        return result[0]

    period = compare("2024-12-31", "revenue")
    assert period.revenue == 150 and period.revenue_yoy_pct is None and period.prior_source is None
    assert _business_spread(current, period) is None
    assert period.operating_margin_pct and period.prior_operating_margin_pct is None
    period = compare("2025-12-31", "operating_income")
    assert period.revenue_yoy_pct == 25 and period.operating_margin_pct is None
    assert _business_spread(current, period) == ("0.00 pp", "—", "0.00 pp")
    assert period.prior_operating_margin_pct is None
    period = compare("2024-12-31", "operating_income")
    assert period.revenue_yoy_pct == 25 and period.operating_margin_pct and period.prior_operating_margin_pct is None
    assert period.cash_bridge is not None
    for field in ("cash_from_operations", "capital_expenditures"):
        for end in ("2024-12-31", "2025-12-31"):
            period = compare(end, field)
            assert period.cash_bridge is None and period.revenue_yoy_pct == 25
            assert _business_spread(current, period) == ("0.00 pp", "0.00 pp", "—")
            assert _business_spread(period, current) == ("0.00 pp", "0.00 pp", "—")
    for field in ("revenue", "cash_from_operations", "capital_expenditures", "operating_income"):
        period = compare("2023-12-31", field)
        assert period.cash_bridge and not period.cash_bridge.earlier
        assert period.prior_operating_margin_pct and period.revenue_yoy_pct == 25


def test_sales_scenario_checks_a_newer_quarter_without_annualizing_or_using_later_evidence():
    from decimal import Decimal
    from types import SimpleNamespace
    from src.holdings_sales_progress import SalesProgress
    from src.holdings_watchlist_fit import latest_statement
    from src.holdings_watchlist_valuation import _quarter_sales_check
    from test_holdings_fundamentals import FICT, KEY
    from test_holdings_post_earnings import _after_close

    def quarters(facts, filings):
        _after_close(facts, filings)
        filings[:] = [row for row in filings if row["form"] == "10-Q"]

    stamp = _NOW.isoformat()
    saved, packet = _research(KEY, _context(quarters), stamp)
    check = dict(filing_status="checked", filing_success_at=stamp)
    statement, _ = latest_statement(FICT, saved, packet, check, "Checked", _NOW)
    current, accepted = statement
    annual = dict(period_start="2024-01-01", period_end="2024-12-31", price_date="2025-11-04")
    progress = SalesProgress(Decimal(100), Decimal(140), Decimal(40), definition=("us-gaap", "Revenues"))
    tables, notes = [], []
    st = SimpleNamespace(html=tables.append, caption=notes.append)

    def render(period=current, when=accepted, base=annual, change=progress):
        tables.clear()
        notes.clear()
        _quarter_sales_check(st, (period, when), base, change)
        return "".join(tables)

    html = render()
    assert all(v in html for v in ("2024-09-30", "2025-09-30", "+30.00%", "+40.00%", "−10.00 pp",
                                  current.prior_source, current.source_url))
    assert any("not annualized" in c for c in notes)
    assert not render(base=dict(annual, price_date="2025-11-03"))
    assert any("close" in c for c in notes)
    assert not render(when=datetime(2025, 11, 4, 21, tzinfo=timezone.utc))
    assert not render(change=replace(progress, definition=("us-gaap", "SalesRevenueNet")))
    assert not render(replace(current, prior_source=None, revenue_yoy_pct=None))
    assert not render(base=dict(annual, period_end="2025-12-31"))
    assert not render(base=dict(annual, period_start="2024-08-01"))
    assert not render(change=replace(progress, growth_pct=Decimal("1e40")))
    assert "0.00 pp" in render(replace(current, revenue_yoy_pct=40.000001))


def test_watchlist_preserves_independent_figures_but_never_falls_back_to_a_stale_quarter():
    from src.holdings_watchlist_fit import latest_statement
    from test_holdings_fundamentals import FICT, KEY, _amended
    from test_online_filing_context import _filing

    def prior_change(facts, filings):
        filings.append(_filing("2024-12-31", "2026-05-01", "0000001234-26-000038", "10-K/A"))

    def newer(facts, filings):
        filings.append(_filing("2026-03-31", "2026-05-01", "0000001234-26-000038", "10-Q"))

    stamp = _NOW.isoformat()
    saved, checked = _research(KEY, _context(), stamp)
    check = dict(filing_status="checked", filing_success_at=stamp)

    def result(packet, status="Checked"):
        return latest_statement(FICT, saved, packet, check, status, _NOW)[0]

    assert result(checked)[0].form == "10-K"
    assert not result(checked, "Over 24h old")
    assert not result(_research(KEY, _context(_amended), stamp)[1])
    assert not result(_research(KEY, _context(newer), stamp)[1])
    period, _ = result(_research(KEY, _context(prior_change), stamp)[1])
    assert period.revenue == 150 and period.revenue_yoy_pct is None
    assert period.prior_operating_margin_pct is None and not period.prior_source
    assert period.cash_bridge is None
    check["filing_comparison_incomplete"] = True
    assert not result(checked)


def test_held_thesis_uses_only_current_revision_and_dates_conflicting_evidence(tmp_path, portfolio):
    issuer = portfolio[0][0]
    path = notes_paths(CompanyNotesScope("local", issuer.ticker, issuer.sec_cik), project_root=tmp_path).journal
    thesis = entry("local", issuer.ticker)
    old = replace(thesis, entry_id="old", entry_type="evidence", evidence_direction="supporting",
                  summary="Old product claim.", source="Release", source_ref="Prior", recorded_at="2026-11-09T12:00:00Z",
                  source_published_at="2026-11-09T10:00:00Z")
    revised = replace(thesis, entry_id="next", summary="Watch cash collection.", supersedes_entry_id=thesis.entry_id,
                      recorded_at="2026-11-10T12:00:00Z")
    condition = replace(old, entry_id="condition", entry_type="invalidation", evidence_direction="",
                        recorded_at="2026-11-11T12:00:00Z", summary="Collection days rise.")
    decision = replace(thesis, entry_id="decision", entry_type="review", evidence_direction="requires_review",
                       recorded_at="2026-11-12T12:00:00Z", summary="Waiting for the next filing.")
    new = replace(old, entry_id="new", recorded_at="2026-11-14T12:00:00Z", evidence_direction="conflicting",
                  source_ref="Cash flows", summary="Receivables grew faster than sales.")
    future = replace(old, entry_id="future", recorded_at="2027-01-05T12:00:00Z", summary="Future evidence.")
    other = replace(old, entry_id="unrelated", thesis_id="unrelated", recorded_at="2026-11-17T12:00:00Z",
                    summary="Unrelated test.")
    for item in (thesis, old, revised, condition, decision, new, other, future):
        append_journal_entry(path, item)
    original = path.read_bytes()
    app = _open(tmp_path)
    _section(app, "Thesis")
    texts = "\n".join(t.value for t in app.text)
    assert all(t in texts for t in (revised.summary, new.summary, condition.summary, decision.summary,
                                     "Recorded after review", "Cash flows"))
    assert not any(row.summary in texts for row in (old, other, future))
    assert original == path.read_bytes()


def test_watchlist_down_days_separate_the_two_windows_and_never_count_flat_closes_as_falls():
    from src.holdings_watchlist_fit import _paths, _shared_sessions, _window_row

    now = datetime.combine(TODAY, time(22), timezone.utc)
    names = (A, B, C)
    # The first close-to-close move and just two of the last ten are shared declines.
    candidate = [100, 110] + [110] * 10 + [99, 99, 99, 99, 99, 99, 99, 99, 99, 99]
    one = list(range(200, 178, -1))
    two = [80, 79] + [79] * 10 + [78, 77] + [77] * 8

    def sessions(prices):
        checks = {p.identity: dict(_check(p, list(zip(DAYS, path, strict=True))), last_split=None)
                  for p, path in zip(names, prices, strict=True)}
        paths = _paths(A, (B, C), checks, DAYS[0], now)
        return _shared_sessions(paths, A.ticker)

    days = sessions((candidate, one, two))
    assert len(days) == 21
    assert _window_row("Full", days)[1:4] == ("3 of 21", "1 of 3", "0.00%")
    assert _window_row("Earlier", days[-20:-10])[1:] == ("0 of 10", "—", "—", "0.00%", "—")
    assert _window_row("Latest", days[-10:])[1:] == ("2 of 10", "1 of 2", "−5.00%", "0.00%", "−10.00%")
    assert _window_row("Full", sessions((candidate, one, one)))[4] == "—"
    assert _window_row("Full", sessions((candidate, one, [100] * 22)))[1:3] == ("0 of 21", "—")


def test_watchlist_never_offers_a_held_issuer_under_a_second_symbol_or_reused_ticker():
    from types import SimpleNamespace
    from src.holdings_watchlist_fit import render_candidate

    sheet = SimpleNamespace(positions=(A, B), revision="confirmed")
    alias = replace(A, ticker="ZZZ")
    reused = replace(B, sec_cik=C.sec_cik)
    watchlist = {p.identity: (p, None, None) for p in (A, B, alias, reused)}
    assert render_candidate(None, watchlist, sheet, (), None, {}, None) is None


def test_unheld_split_can_precede_the_whole_price_window_without_redating_the_holdings_sheet():
    from src.holdings_watchlist_fit import _paths

    now = datetime.combine(TODAY, time(22), timezone.utc)
    bars = list(zip(DAYS, [100, 110] * 11, strict=True))
    checks = {p.identity: dict(_check(p, bars), last_split=None) for p in (A, B, C)}
    sheet_date = (datetime.fromisoformat(DAYS[0]) - timedelta(days=7)).date().isoformat()
    before = deepcopy(checks)
    checks[A.identity]["last_split"] = DAYS[0]
    assert _paths(A, (B, C), checks, sheet_date, now)
    assert not _paths(B, (A, C), checks, sheet_date, now)
    assert not _paths(A, (B, C), checks, None, now)
    checks[A.identity]["split_review_date"] = DAYS[0]
    assert not _paths(A, (B, C), checks, sheet_date, now)
    del checks[A.identity]["split_review_date"]
    checks[A.identity]["last_split"] = DAYS[1]
    assert not _paths(A, (B, C), checks, sheet_date, now)
    checks[A.identity]["last_split"] = None
    assert checks == before
    del checks[A.identity]["last_split"]
    assert not _paths(A, (B, C), checks, sheet_date, now)
    del checks[A.identity]
    assert not _paths(A, (B, C), checks, sheet_date, now)


def test_candidate_price_comparison_withholds_gaps_splits_and_different_dates():
    from src.holdings_watchlist_fit import _paths

    now = datetime.combine(TODAY, time(22), timezone.utc)
    bars = list(zip(DAYS, [100, 110] * 11))
    checks = {p.identity: dict(_check(p, bars), last_split=None) for p in (A, B, C)}
    assert _paths(A, (B, C), checks, DAYS[0], now)
    alias = replace(A, sec_cik=B.sec_cik)
    assert not _paths(alias, (B, C), {**checks, alias.identity: checks[A.identity]}, DAYS[0], now)
    for change in (dict(closes=bars[:5] + bars[6:]), dict(last_split=DAYS[4]), dict(price_status="stale"),
                   dict(close_date=DAYS[-2], closes=bars[:-1], close=100), dict(price_url=checks[B.identity]["price_url"])):
        bad = dict(checks)
        bad[A.identity] = dict(checks[A.identity], **change)
        assert not _paths(A, (B, C), bad, DAYS[0], now)
    del checks[C.identity]
    assert not _paths(A, (B, C), checks, DAYS[0], now)
