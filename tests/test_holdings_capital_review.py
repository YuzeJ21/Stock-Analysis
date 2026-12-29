"""Renew capital assumptions directly from Daily on a verified model change without prices."""
from datetime import datetime, timedelta

from src import holdings_capital_history as store, holdings_review_ui, monitor_brief_ui, personal_filing_check
from src.holdings_capital_review import discover
from src.holdings_equity_stress import Capital
from test_holdings_business_review import _table, _widget
from test_holdings_capital_history import _setup, _VALUES
from test_holdings_daily_session import _button, _select
from test_holdings_equity_stress import _fill
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_review_ui import _open
from test_holdings_sales_progress import _capture_dcf

_TITLE = "AAA · Recheck capital assumptions after a DCF change"


def _prepare(tmp_path, basket, monkeypatch):
    data, context, case, clock, capture = _setup(tmp_path, basket, monkeypatch)
    profile = data["profile"]
    key = profile.positions[0].identity
    earlier = store.save(tmp_path, key, Capital(*_VALUES), case, context, {}, profile.revision, None, None)
    clock[0] += timedelta(minutes=1)
    data["now"] = context["now"] = clock[0]
    records = data["history"][key]
    records.insert(0, capture(_capture_dcf(records[0]["context"], .25)["context"]))
    data["checks"][key]["price_status"] = "stale"

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return clock[0].astimezone(tz)

    monkeypatch.setattr(holdings_review_ui, "datetime", Clock)
    monkeypatch.setattr(monitor_brief_ui, "datetime", Clock)
    monkeypatch.setattr(personal_filing_check, "latest_refresh_status", lambda state, profile: data["checks"])
    return profile, data, context, earlier, clock, capture


def test_review_is_private_and_rechecks_the_exact_current_model_before_opening(tmp_path, basket, monkeypatch):
    profile, data, context, earlier, clock, capture = _prepare(tmp_path, basket, monkeypatch)
    cue, = discover(profile, tmp_path, data["history"], context, {})
    assert earlier.basis not in repr(cue.reading()) and cue.reading().holdings == ("AAA",)
    app = _open(tmp_path)
    stale = _button(app, _TITLE)
    clock[0] += timedelta(minutes=1)
    capture(_capture_dcf(data["history"][earlier.identity][0]["context"], .3)["context"])
    stale.click().run()
    assert not app.exception and any("model or evidence changed" in w.value for w in app.warning)
    assert not any(earlier.basis in t.value for t in app.text)
    assert store.history(tmp_path)[0] == (earlier,)


def test_daily_to_review_and_owner_save_dismisses_only_the_superseded_question(tmp_path, basket, monkeypatch):
    _, _, _, earlier, clock, _ = _prepare(tmp_path, basket, monkeypatch)
    app = _open(tmp_path)
    app.button(key="hp-reading-start").click().run()
    _select(app, _TITLE)
    _button(app, "Review the capital basis").click().run()
    assert _table(app, "Operating assumptions behind this review")[3] == ["FCFF margin", "20.00%", "25.00%"]
    assert any(earlier.basis in t.value for t in app.text)
    assert all(not t.value for t in app.text_input if t.label.startswith("AAA · "))
    _fill(app, "AAA", ("250", "425", "1100", "Reviewed after financing"))
    assert store.history(tmp_path)[0] == (earlier,)
    clock[0] += timedelta(minutes=1)
    _widget(app.button, "Save reviewed capital basis on this model").click().run()
    assert not app.exception and any("Capital basis saved" in w.value for w in app.success)
    first, last = store.history(tmp_path)[0]
    assert earlier == first and first.snapshot_id != last.snapshot_id and last.capital.claims == "425"
    app.button(key="hp-reading-back").click().run()
    assert not app.exception and not any(_TITLE in b.label for b in app.button)
    assert not any(_TITLE in option for sel in app.selectbox for option in sel.options)
