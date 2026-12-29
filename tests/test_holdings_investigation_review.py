"""Synthetic test of one filing decision, its historical inputs and a second dated challenge."""
from dataclasses import replace
from datetime import date, timedelta

from src import holdings_expectations as estimates, holdings_first_estimates as first
from src import holdings_hurdle_store as valuations, holdings_portfolio_tests as journal
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_review_joins_exact_forecast_and_prior_plan_then_preserves_the_next_test(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    link = journal.Link(*key, "Company under review", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
    plan = journal.Investigation("Volume improved.", "Discounts pulled orders ahead.", (link,),
                                 "2025-11-05", "a"*64, BEFORE.isoformat(), ("Original report.",))
    monkeypatch.setattr(journal, "_now", lambda: BEFORE)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(estimates, "_now", lambda: BEFORE)
    first._save(tmp_path, profile.revision, None, None, key, ENTRY.start, ENTRY.end, "Revenues", "90", "")
    monkeypatch.setattr(estimates, "_now", lambda: BEFORE+timedelta(hours=1))
    ids = tuple(p.identity for p in profile.positions)
    estimates._save(tmp_path, ids, None, key, ENTRY.start, ENTRY.end, "Revenues", "125",
                    reason="Renewals improved.", alternative="Fewer cancellations.", low_usd="122", high_usd="128")
    original = estimates.expectations(tmp_path)
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kwargs: [records[key][0]])
    earlier = valuations.Hurdle(*key, "e"*64, "d"*64, 3, 5., 15., 30., "2025-09-05T12:00:00Z")
    later = replace(earlier, low=22., saved_at="2025-11-04T12:00:00Z")
    reads = []
    plans = [earlier, later]
    monkeypatch.setattr(valuations, "_read", lambda fd: (reads.append(1) or tuple(plans), None))
    app = _open(tmp_path)
    label = "Review FICT portfolio test · 2025-11-05 ET"
    _widget(app.button, label).click().run()

    def text():
        assert not app.exception
        return "\n".join(row.value for row in app.text)

    assert "USD 2 above my range" in text() and "absolute error at final lock USD +35" in text()
    assert not reads and "Renewals improved." in text()
    _widget(app.checkbox, "Include my valuation case before this filing").check().run()
    assert "15.00×" in text() and "22.00×" not in text() and "withheld" in text()
    _widget(app.radio, "My judgment").set_value("Revise my explanation").run()
    _widget(app.text_input, "My revised explanation").input("Contract terms changed.").run()
    _widget(app.text_input, "Which evidence changed or preserved my view?").input("Revenue exceeded my range.")
    _widget(app.text_input, "What should I check in the next estimate?").input("Look for renewal timing.")
    _widget(app.checkbox, "Test this explanation again in a future 10-Q").check().run()
    _widget(app.date_input, "FICT quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "FICT quarter ends").set_value(date(2027, 3, 31)).run()
    _widget(app.selectbox, "What would challenge my view next time?").select("Revenue falls YoY.").run()
    _widget(app.date_input, "Review my next test on (ET)").set_value(date(2027, 5, 1)).run()
    assert _widget(app.button, "Save my judgment").disabled
    _widget(app.checkbox, "I reviewed the filing and this judgment").check().run()
    plans[0] = replace(earlier, low=17.)
    _widget(app.button, "Save my judgment").click().run()
    assert not journal.load_tests(tmp_path, profile, _NOW)[1] and "17.00×" in text()
    _widget(app.checkbox, "I reviewed the filing and this judgment").check().run()
    _widget(app.button, "Save my judgment").click().run()
    assert _table(app, "Portfolio thesis tests")[0][-1] == "Reviewed"
    assert "Contract terms changed." in text() and "Next test" in text() and "17.00×" not in text()
    stored, judgments, _ = journal.load_tests(tmp_path, profile, _NOW)
    old, new = stored.values()
    assert old == plan and len(judgments) == 1 and new.event == "Contract terms changed."
    assert new.links[0].start == "2027-01-01" and new.question == plan.question
    assert estimates.expectations(tmp_path) == original
    _section(app, "Overview")
    assert not any(w.label == label for w in app.button)
