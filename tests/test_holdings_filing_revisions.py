"""Keep at-lock, pre-filing and post-filing saves distinct, with no fallback across a missing receipt."""
from dataclasses import replace
from fractions import Fraction

import pytest

from src import holdings_filing_revisions as revisions
from src.company_sec_online_preview import _utc_timestamp
from test_holdings_completed_forecasts import _capture_dcf, _stamp
from test_holdings_filing_impact import KEY, PERIOD, _open, _ready, _table, _widget, window


def _revised(monkeypatch):
    data = _ready(monkeypatch)
    profile, context, history, entries, _ = data
    saves = history[KEY]
    pre = _stamp(_capture_dcf(saves[1]["context"], .25), "2026-04-25T12:00:00Z")
    post = _stamp(_capture_dcf(saves[0]["context"], .22), "2026-05-04T17:30:00Z")
    later = _stamp(_capture_dcf(saves[0]["context"], .26), "2026-05-04T17:45:00Z")
    history[KEY] = [later, post, saves[0], pre, *saves[1:]]
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    return data, item


def test_adjacent_saves_reconcile_before_filing_sales_and_other_changes(monkeypatch):
    (profile, context, history, _, _), item = _revised(monkeypatch)
    saves = history[KEY]
    case = revisions.compare(KEY, item, saves[::-1], context, {}, profile.revision)
    assert case.before.saved == saves[3]["saved_at"] and case.after.saved == saves[1]["saved_at"]
    assert case.before.inputs["fcf_margin"] == .25 and case.after.inputs["fcf_margin"] == .22
    assert case.remaining_change == -Fraction("8.20") and case.prior.enterprise > case.locked.enterprise
    for share in (0, 1):
        assert case.prior.enterprise + case.prior.change(share) + case.residual(share) == case.closing
        assert case.residual(share) < 0 < case.prior.change(share)
    assert case.residual(1) < case.residual(0)


def test_missing_tied_or_unverifiable_nearest_save_does_not_skip_to_a_later_one(monkeypatch):
    (profile, context, history, _, _), item = _revised(monkeypatch)
    saves = history[KEY]
    stale = _stamp(saves[3], saves[1]["saved_at"])
    for versions, reason in ((saves[2:], "No subsequent"), ([*saves, saves[1]], "Multiple"),
                             ([*saves, _stamp(saves[3], item.stamp.isoformat())], "Cannot order"),
                             ([saves[0], stale, *saves[2:]], "does not verify")):
        with pytest.raises(ValueError, match=reason):
            revisions.compare(KEY, item, versions, context, {}, profile.revision)
    boundary = _utc_timestamp(saves[1]["saved_at"])
    with pytest.raises(ValueError, match="No subsequent"):
        revisions.compare(KEY, replace(item, operating=replace(item.operating, next_acceptance=boundary)),
                          saves, context, {}, profile.revision)
    saves[1]["context"]["scenario"]["enterprise_value"] += 1
    with pytest.raises(ValueError, match="Cannot reproduce"):
        revisions.compare(KEY, item, saves, context, {}, profile.revision)


def test_trace_the_same_saved_change_under_two_sales_cases(tmp_path, monkeypatch):
    data, _ = _revised(monkeypatch)
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, revisions.OPEN).check().run()
    assert not app.exception
    row, = _table(app, revisions.TITLE)
    assert row == ["FICT", "$1,388.03", "+$347.01", "$1,735.04", "+$1.86",
                   "−$210.07", "$1,526.84", "+$138.80", "−$8.20"]
    _widget(app.radio, "Sales effect to isolate in the saved revision").set_value("Lasting").run()
    assert _table(app, revisions.TITLE)[0][4:6] == ["+$29.06", "−$237.26"]
    _widget(app.checkbox, "Explain the saved assumption change").check().run()
    assert not app.exception and any("25% → 22%" in m.value for m in app.markdown)
    del data[2][KEY][:2]
    app.run()
    assert not app.exception and not _table(app, revisions.TITLE)
    _widget(app.checkbox, "Compare reported sales with valuation and price changes").check().run()
    _widget(app.checkbox, revisions.OPEN).check().run()
    assert "No subsequent" in _table(app, revisions.HELD)[0][1]
