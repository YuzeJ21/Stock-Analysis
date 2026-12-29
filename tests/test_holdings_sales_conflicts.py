"""A Daily question can only reopen against the same confirmed estimates and sales model."""
from dataclasses import replace
from decimal import Decimal

from src import holdings_sales_conflicts as conflicts, holdings_review_ui
from src.holdings_dcf_progress import progress
from src.holdings_expectations import Expectation
from src.holdings_profile import save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_daily import _daily
from test_holdings_daily_session import _select
from test_holdings_dcf_progress import _sample
from test_holdings_events import KEY, sheet as sheet
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_sales_progress import sales_pair as sales_pair, pair as pair


def _entry(key):
    return Expectation(*key, "2026-10-01", "2026-12-31", "Revenues", "25", "2026-10-03T00:00:00Z",
                       low_usd="23", high_usd="28", reason="Private rationale")


def test_only_complete_open_ranges_below_the_reproduced_annual_target_create_a_question(sales_pair):
    company, history, context = _sample(sales_pair)
    model, _ = progress(company, history, context, {}, "v1")
    key = company.key
    entry = _entry(key)
    cue = conflicts._conflict(key, model, [entry], _NOW)
    assert cue and "Private rationale" not in str(cue)
    assert not conflicts._conflict(key, replace(model, target=Decimal(163)), [entry], _NOW)
    assert not conflicts._conflict(key, model, [entry], _NOW.replace(day=31))
    assert not conflicts._conflict(key, model, [replace(entry, high_usd="", low_usd="")], _NOW)
    assert not conflicts._conflict(key, model, [replace(entry, basis="SalesRevenueNet")], _NOW)
    assert conflicts._conflict(key, model, [replace(entry, low_usd="22")], _NOW) != cue


def test_daily_direct_and_reading_list_recheck_a_sales_conflict_without_exposing_notes(
        tmp_path, portfolio, sheet, sales_pair, monkeypatch):
    from src import holdings_intelligence
    tracked, _ = portfolio
    save_positions("local", tracked, sheet.positions, project_root=tmp_path, as_of=sheet.as_of)
    company, history, context = _sample(sales_pair)
    model, _ = progress(company, history, context, {}, "v1")
    reports = tuple(replace(q, identity=KEY) for q in model.year.reports)
    model = replace(model, year=replace(model.year, reports=reports))
    entries = [_entry(KEY)]

    def research(*args, history=None):
        if history is not None:
            history[KEY] = [dict(context=dict(scenario={"status": "calculated"}))]
        return {}, {}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(conflicts, "progress", lambda *args: (model, ""))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: entries)
    monkeypatch.setattr(conflicts.forecasts, "expectations", lambda root: (entries, None))
    app = _open(tmp_path)
    label = "Review FICT sales gap · 2026-12-31"
    assert "Annual DCF exceeds my remaining sales ranges" in _daily(app)
    assert "Private rationale" not in _daily(app)
    _widget(app.button, label).click().run()
    title = "DCF using all remaining estimates"
    assert _table(app, title)[-1][1] == "$163.00"
    app.radio(key="hp-section").set_value("Overview").run()
    app.button(key="hp-reading-start").click().run()
    _select(app, "Can my forecasts cover the DCF?")
    entries[0] = replace(entries[0], high_usd="27")
    _widget(app.button, label).click().run()
    assert not _table(app, title) and any("forecast, model or holding changed" in w.value for w in app.warning)
    _widget(app.button, "Back to my research session").click().run()
    _widget(app.button, label).click().run()
    assert _table(app, title)[-1][1] == "$162.00"
    entries[0] = replace(entries[0], high_usd="29")
    _widget(app.button, "Back to my research session").click().run()
    assert not app.exception and "Annual DCF exceeds" not in _daily(app)
