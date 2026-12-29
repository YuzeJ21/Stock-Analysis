"""Only a verified realized challenge can establish that an existing owner rule missed it."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_rule_outcomes import evaluate
from src.holdings_thesis_filings import FiledTest
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import KEY, _context
from test_holdings_portfolio_tests import _forecast
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_direction_alone_does_not_establish_a_missed_rule():
    from dataclasses import replace

    link = journal.Link(*KEY, "Dealer", "Net income falls YoY.", ENTRY.start, ENTRY.end)
    test = FiledTest("net income", False, Decimal(2), Decimal(-3), (), "",
                     prior_accepted_at="2025-01-01T01:00:00Z")
    observed = SimpleNamespace(test=test)
    assert evaluate(link, observed, [ENTRY])[0].observed == "Challenge without rule"
    row = replace(ENTRY, review_when="Below", review_usd="0")
    assert evaluate(link, observed, [row])[0].observed == "Caught"
    observed.test = replace(test, before=Decimal(-5))
    assert evaluate(link, observed, [row])[0].observed == "Review without challenge"
    observed.test = replace(test, prior_accepted_at=row.saved_at)
    assert evaluate(link, observed, [row])[0] is None
    assert evaluate(link, observed, [replace(row, basis="ProfitLoss")])[0] is None


def test_daily_review_recalls_an_untriggered_rule_only_while_the_owner_lesson_is_current(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    ids = tuple(p.identity for p in profile.positions)
    clock = datetime(2025, 6, 29, tzinfo=timezone.utc)
    monkeypatch.setattr(journal, "_now", lambda: clock)
    monkeypatch.setattr(forecasts, "_now", lambda: clock)
    period = "2025-07-01", "2025-09-30"
    links = tuple(journal.Link(*key, "Supplier", "Revenue rises YoY.", *period) for key in ids[:2])
    journal.save_plan(tmp_path, profile.revision, None, "Rising demand", "Which view needs work?", links,
                      "2025-11-06")
    for key, limit in zip(ids[:2], ("130", "110"), strict=True):
        forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], key, *period, "Revenues", "105",
                        low_usd="95", high_usd="130", review_when="Above", review_usd=limit)
    clock = _NOW
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: [records[first][0]])
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-06 ET").click().run()
    title = "Forecast review rules after the event"
    assert not _table(app, title)
    _widget(app.checkbox, "Which forecast rules caught the filed results?").check().run()
    rows = _table(app, title)
    assert rows[0][2:] == ["Rule can miss", "$130.00", "Within my range", "Missed by rule"]
    assert rows[1][-1] == "Caught"
    assert not journal.load_tests(tmp_path, profile, _NOW)[1]
    _widget(app.text_input, "What should the next FICT estimate take into account?").input("Review ties.").run()
    _widget(app.checkbox, "I reviewed the FICT comparison and my interpretation").check().run()
    _widget(app.button, "Save FICT lesson").click().run()
    assert len(journal.load_tests(tmp_path, profile, _NOW)[1]) == 1
    context = dict(issuers={first: portfolio[0][0]}, snapshots={first: records[first][0]},
                   inventories={first: records[first][1]}, checks=portfolio[1], coverage={first: "Checked"},
                   incomplete=set(), now=_NOW)
    draft = AppTest.from_function(_forecast)
    draft.session_state.data = dict(root=tmp_path, profile=profile, key=first, cutoff=_NOW + timedelta(minutes=1),
                                    forecasts=forecasts.expectations(tmp_path)[0], context=context)
    draft.run()
    draft.checkbox[0].check().run()
    assert not draft.exception and any("Earlier review rule · Missed by rule" in t.value for t in draft.text)

    def corrected(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 125

    context["snapshots"][first] = _research(first, _context(corrected), stamp)[0]
    draft.run()
    assert not draft.exception and any("rule outcome is withheld" in c.value for c in draft.caption)
    assert not any("Earlier review rule" in t.value for t in draft.text)
