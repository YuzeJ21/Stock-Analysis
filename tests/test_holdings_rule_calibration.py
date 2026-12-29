"""Calibrate a draft threshold against prospective judgments and newly checked fictional filings."""
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_rule_calibration import replay
from src.holdings_thesis_filings import FiledTest
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import KEY, OTHER, _context
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_prevented_and_new_misses_stay_separate_from_added_reviews_and_unverified_questions(monkeypatch):
    plans, reviewed, observations, estimates = {}, {}, {}, []
    for i, (before, after, old) in enumerate(((10, -4, "-5"), (-9, -4, "-5"), (1, -3, "0"), (1, -4, ""))):
        year = 2022 + i
        start, end = f"{year}-07-01", f"{year}-09-30"
        prior = f"{year}-05-01T12:00:00Z"
        stamp = f"{year}-06-30T12:00:00Z"
        links = tuple(journal.Link(*key, "Buyer", "Net income falls YoY.", start, end)
                      for key in (KEY, (OTHER.ticker, OTHER.sec_cik)))
        plan = journal.Plan("Demand", "What changed?", links, f"{year}-11-20", "", stamp)
        ref = journal.reference(plan)
        plans[ref] = plan
        test = FiledTest("net income", False, Decimal(before), Decimal(after), (), "", prior_accepted_at=prior)
        observations[end] = journal.Observation(test, "a"*64, "Checked")
        reviewed[ref, KEY] = journal.Lesson(ref, *KEY, "a"*64, "Checked", "Inspect cash.",
                                            f"{year}-11-10T12:00:00Z")
        estimates.append(replace(ENTRY, start=start, end=end, usd="2", saved_at=stamp,
                                 review_when="Below" if old else "", review_usd=old))
    duplicate = replace(plan, event="Second hypothesis")
    alt = journal.reference(duplicate)
    plans[alt] = duplicate
    reviewed[alt, KEY] = replace(reviewed[ref, KEY], plan=alt, saved_at="2025-11-11T12:00:00Z")
    monkeypatch.setattr(journal, "observe", lambda plan, link, **kw: observations[link.end])
    draft = replace(ENTRY, start="2027-01-01", end="2027-03-31", saved_at=_NOW.isoformat(), usd="12",
                    review_when="Below", review_usd="7")
    cases = plans, reviewed, estimates, draft, dict(now=_NOW)
    rows, held = replay(*cases)
    assert not held and [r.effect for r in rows] == ["Miss prevented", "Extra review", "New miss", "Caught from no rule"]
    assert rows[2].threshold == -3 and not rows[2].triggered
    assert rows[-1].plan == duplicate
    reviewed[alt, KEY] = replace(reviewed[alt, KEY], evidence="b"*64)
    rows, held = replay(*cases)
    assert len(rows) == 3 and held == (("Net income falls YoY.", end, "Recheck the reviewed filings"),)


def test_owner_previews_rule_from_a_saved_event_then_a_correction_blocks_lock(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    ids = tuple(p.identity for p in profile.positions)
    clock = datetime(2025, 6, 29, tzinfo=timezone.utc)
    monkeypatch.setattr(journal, "_now", lambda: clock)
    monkeypatch.setattr(forecasts, "_now", lambda: clock)
    period = "2025-07-01", "2025-09-30"
    links = tuple(journal.Link(*key, "Buyer", "Revenue rises YoY.", *period) for key in ids[:2])
    plan = journal.save_plan(tmp_path, profile.revision, None, "Demand", "Did orders catch up?", links, "2025-11-06")
    forecasts._save(tmp_path, ids, None, first, *period, "Revenues", "105", review_when="Above", review_usd="130")
    clock = _NOW
    context = dict(issuers={first: portfolio[0][0]}, snapshots={first: records[first][0]},
                   inventories={first: records[first][1]}, checks=portfolio[1], coverage={first: "Checked"},
                   incomplete=set(), now=clock)
    saves = [records[first][0]]
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: saves)
    current = journal.observe(plan, links[0], **context)
    journal.save_lesson(tmp_path, profile.revision, journal.load_tests(tmp_path, profile, clock)[2],
                        plan, links[0], current, "Watch for equality.", context, None)
    original = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(action=None):
        if action:
            _widget(app.button, action).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("175")
    _widget(app.selectbox, "Revisit if reported amount is").select("Above")
    _widget(app.text_input, "Review threshold in full USD").input("195")
    _widget(app.checkbox, "Replay this rule against my reviewed business challenges").check()
    run("Preview before locking")
    assert _table(app, "Proposed review rule by challenge")[0][1:] == ["1", "1", "0", "0", "0", "0"]
    assert _table(app, "Review rule replay by filing")[0][-2:] == ["Above $125.00", "Miss prevented"]
    assert any("Watch for equality." in w.value for w in app.text)
    assert forecasts.expectations(tmp_path) == original

    def revised(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 120

    saves.append(_research(first, _context(revised), stamp)[0])
    run("Save my expectation")
    assert forecasts.expectations(tmp_path) == original and any("Preview" in w.value for w in app.warning)
    saves.pop()
    run("Preview before locking")
    run("Save my expectation")
    assert forecasts.expectations(tmp_path)[0][-1].review_usd == "195"
