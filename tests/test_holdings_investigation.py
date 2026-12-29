"""From a fictional margin gap to an owner-approved test and a later Daily review."""
from dataclasses import replace
from datetime import date, timedelta

from src import holdings_portfolio_tests as journal
from src.holdings_business_review import _company
from src.holdings_investigation import _direction, matched
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def _stronger(facts, filings):
    _linked_quarters(facts, filings)
    for row, value in zip(facts["OperatingIncomeLoss"]["units"]["USD"][:3], (8, 12, 15.6), strict=True):
        row["val"] = value


def test_investigate_comparator_improvement_recheck_and_reopen_original_explanation(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    second = profile.positions[1].identity
    records[second] = _research(second, _context(_stronger), stamp)
    retained = {k: [v[0]] for k, v in records.items()}
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: retained[kw["ticker"], kw["sec_cik"]])
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    sheet = _path(tmp_path).read_bytes()
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Investigate a change in performance").check().run()
    title = "Operating performance investigation"
    assert [row[2] for row in _table(app, title)] == ["10.00%"] * 3
    _widget(app.selectbox, "Compare performance with").set_value(second).run()
    assert [row[-1] for row in _table(app, title)] == ["+2.00 pp", "0.00 pp", "−2.00 pp"]
    assert any("fell twice" in x.value and "MOCK improved faster" in x.value for x in app.text)
    _widget(app.checkbox, "Set a test for a future quarter").check().run()
    _widget(app.text_input, "My explanation for the change").input("MOCK gained scale.")
    _widget(app.text_input, "Another possible explanation").input("A one-time contract lifted margins.")
    _widget(app.date_input, "Test quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Test quarter ends").set_value(date(2027, 3, 31)).run()
    for name, direction in (("FICT", "rises"), ("MOCK", "falls")):
        _widget(app.selectbox, f"What would challenge my explanation for {name}?").select(
            f"Operating margin {direction} YoY.")
    app.run()
    _widget(app.date_input, "Revisit this explanation on (ET)").set_value(date(2027, 5, 6)).run()
    assert _widget(app.button, "Save investigation").disabled
    _widget(app.checkbox, "I reviewed these filings, explanations and tests").check().run()
    retained[second] = [_research(second, _context(_linked_quarters), stamp)[0]]
    _widget(app.button, "Save investigation").click().run()
    assert not app.exception and not journal.load_tests(tmp_path, profile, _NOW)[0]
    retained[second] = [records[second][0]]
    _widget(app.button, "Save investigation").click().run()
    assert not app.exception and len(_table(app, "Portfolio thesis tests")) == 2
    plans, lessons, _ = journal.load_tests(tmp_path, profile, _NOW)
    ref, plan = next(iter(plans.items()))
    assert not lessons and len(plan.opening) == 6 and "12.00%" in plan.opening[-1]
    assert plan.identities == (first, second) and _path(tmp_path).read_bytes() == sheet
    assert not journal.due_tests(tmp_path, profile, dict(now=_NOW))
    later = _NOW + timedelta(days=160)
    assert len(journal.due_tests(tmp_path, profile, dict(now=later))) == 2
    records[second] = _research(second, _context(_linked_quarters), stamp)
    reopened = _open(tmp_path)
    reopened.session_state["hp-portfolio-focus"] = profile.revision, ref, second
    reopened.button(key="hp-daily-business").click().run()
    assert any("12.00%" in w.value and "MOCK" in w.value for w in reopened.text)
    assert any("one-time contract" in w.value for w in reopened.text)
    assert all(row[-2] == "No comparison" for row in _table(reopened, "Portfolio thesis tests"))
    assert not any(w.label == "Model this event across the portfolio" for w in reopened.checkbox)


def test_quarter_gap_dispute_or_incompatible_revenue_never_implies_deterioration():
    def business(edit):
        source, inventory = _research(KEY, _context(edit), _NOW.isoformat())
        check = dict(filing_success_at=_NOW.isoformat(), filing_status="checked")
        return _company(FICT, source, inventory, check, "Checked", (), (), _NOW)

    company = business(_stronger)
    first, middle, latest = company.reports[-3:]
    gap = replace(company, reports=(first, latest))
    assert len(matched([gap])) == 1
    assert not matched([replace(company, reports=(first, middle, (latest[0], None, "Held")))])
    assert "second consecutive" in _direction(matched([company, gap]))

    def other_definition(facts, filings):
        _linked_quarters(facts, filings)
        facts["SalesRevenueNet"] = facts.pop("Revenues")

    assert not matched([company, business(other_definition)])
