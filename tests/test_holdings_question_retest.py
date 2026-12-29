"""An owner can start a new investigation without treating hindsight as an earlier forecast."""
from dataclasses import replace
from datetime import date

from src import holdings_portfolio_tests as journal
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_holdings_watchlist_fit import _research, _shared_filing_setup
from test_online_filing_context import _filing


def _current(facts, filings, *, amount=130):
    filings.clear()
    for field in facts.values():
        for rows in field.get("units", {}).values():
            for row in rows:
                if row.get("form") == "10-Q":
                    for name in ("start", "end", "filed"):
                        row[name] = row[name].replace("2025-", "2026-").replace("11-01", "10-27")
                    row.update(fy=2026, accn=row["accn"].replace("-25-", "-26-"))
    revenue = facts["Revenues"]["units"]["USD"]
    revenue[2]["val"] = amount
    for row in revenue[:3]:
        filings.append(_filing(row["end"], row["filed"], row["accn"], "10-Q"))


def test_retest_checks_the_original_decision_and_freshest_filing_before_saving_a_separate_range_test(
        tmp_path, portfolio, monkeypatch):
    profile, _, _, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    saved, inventory = records[KEY] = _research(KEY, _context(_current), stamp)
    retained = [saved]
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: retained)
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    sheet = _path(tmp_path).read_bytes()
    link = journal.Link(*KEY, "Company under review", "Revenue rises QoQ.", "2026-04-01", "2026-06-30")
    plan = journal.Investigation("Order growth is slowing.", "Demand recovered.", (link,), "2026-08-31",
                                 "a"*64, "2026-06-01T12:00:00Z", ("Original research.",))
    observed = journal.observe(plan, link, issuers={KEY: FICT}, snapshots={KEY: saved}, inventories={KEY: inventory},
                               checks=portfolio[1], coverage={KEY: "Checked"}, now=_NOW, incomplete=set())
    assert observed
    kept = journal.Judgment(journal.reference(plan), *KEY, observed.evidence, observed.reading,
                             "Recheck backlog.", "2026-08-18T13:00:00Z", journal.JUDGMENTS[0],
                             "Only one quarter.", "", (), (), ())
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (plan, kept))
    original = journal.load_tests(tmp_path, profile, _NOW)
    app = _ask(tmp_path, "Did revenue rise QoQ?")
    _widget(app.checkbox, "Do these filings challenge explanations I kept?").check().run()
    _widget(app.selectbox, "Inspect an earlier judgment").select_index(0).run()
    _widget(app.checkbox, "Set a new test from this judgment").check().run()
    _widget(app.text_input, "Explanation to test now").input("More orders are recurring.")
    _widget(app.date_input, "New test quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "New test quarter ends").set_value(date(2027, 3, 31))
    prompt = "Which result would challenge the new explanation?"
    _widget(app.selectbox, prompt).select("Revenue falls QoQ.").run()
    assert not app.exception and any("already filed" in c.value for c in app.caption)
    _widget(app.selectbox, prompt).select("Revenue falls YoY.").run()
    _widget(app.checkbox, "Record competing ranges for the new test").check().run()
    for name, value in zip(("Original low", "Original high", "Alternative low", "Alternative high"),
                           ("150", "170", "120", "155"), strict=True):
        _widget(app.text_input, "FICT · " + name).input(value)
    app.run()
    _widget(app.date_input, "Review the new evidence on (ET)").set_value(date(2027, 5, 7)).run()
    action = "Save as a new investigation"
    assert _widget(app.button, action).disabled
    _widget(app.checkbox, "I reviewed the new explanations, filings and test").check().run()
    retained[:] = [_research(KEY, _context(lambda f, r: _current(f, r, amount=128)), stamp)[0]]
    _widget(app.button, action).click().run()
    assert any("Cannot verify this new test" in w.value for w in app.warning)
    assert journal.load_tests(tmp_path, profile, _NOW) == original
    retained[:] = [saved]
    _widget(app.button, action).click().run()
    assert not app.exception and _table(app, "Portfolio thesis tests")
    plans, history, _ = journal.load_tests(tmp_path, profile, _NOW)
    assert history == original[1] and len(plans) == 2 and plans[kept.plan] == plan
    new = next(p for p in plans.values() if p != plan)
    assert isinstance(new, journal.RangeInvestigation) and new.predictions[0].high == "170"
    assert new.source == journal.reference(kept) and new.event == "More orders are recurring."
    assert new.links[0] == replace(link, test="Revenue falls YoY.", start="2027-01-01", end="2027-03-31")
    assert new.saved_at == _NOW.isoformat() and "2026-03-31" in new.opening[-1]
    assert _path(tmp_path).read_bytes() == sheet
