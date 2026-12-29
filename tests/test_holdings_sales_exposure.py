"""A shared quarterly miss can become visible to different rules at different cuts."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_sales_exposure as exposure
from test_holdings_filing_impact import KEY, PERIOD, _open, _ready, _table, _widget, window
from test_holdings_open_benchmark import _app, _data, benchmark, open_sales


def _values(profile):
    return {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}


def test_exact_cut_bands_include_equal_declines_and_strict_rule_boundaries(monkeypatch):
    entry = replace(_data(monkeypatch)[3][1], usd="100", review_usd="80")
    path = exposure.Path(entry, Fraction(100), Fraction(400), Fraction(1, 10), "test")
    limit = Fraction(1, 40)
    assert path.uncovered(1, limit) == (1000, 2000)
    assert path.uncovered(0, limit) is None
    above = replace(path, entry=replace(entry, review_when="Above"))
    assert above.uncovered(1, limit) == (2000, 10000)
    none = replace(path, entry=replace(entry, review_when="", review_usd="", reason=""))
    assert none.uncovered(0, limit) == (10000, 10000)
    assert replace(none, entry=replace(none.entry, usd="0")).uncovered(1, limit) == (0, 10000)
    assert replace(path, actual=Fraction(90)).uncovered(1, limit) == (0, 10000)
    paths = {"First": path, "Second": above, "Third": none}
    intervals = {name: c.uncovered(1, limit) for name, c in paths.items()}
    assert list(exposure.sweep(intervals)) == [
        (0, 999, []), (1000, 1999, ["First", "Third"]), (2000, 2000, ["First", "Second", "Third"]),
        (2001, 10000, ["Second", "Third"])]
    for item in (path, above, none, replace(path, mix=Fraction("99.99123"))):
        for share in (Fraction(), Fraction(1, 3), Fraction(1)):
            band = item.uncovered(share, limit)
            for cut in {0, 10000, 999, 1000, 2000, 2001, *(n+d for n in band or () for d in (-1, 0, 1))}:
                if 0 <= cut <= 10000:
                    _, _, state, hit = item.outcome(cut, share, limit)
                    assert bool(band and band[0] <= cut <= band[1]) == (hit and state != "Triggered")


def test_open_forecasts_show_rule_gaps_without_treating_unknowns_as_zero(tmp_path, monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    entries[1] = replace(entries[1], review_usd="90")
    entries[2] = replace(entries[2], review_when="", review_usd="", reason="")
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    monkeypatch.setattr(open_sales, "_prices", lambda *a: (_values(profile), "2026-03-19"))
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, context, history, {}
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Open forecasts").run()
    _widget(app.checkbox, exposure.OPEN).check().run()
    _widget(app.slider, exposure.PERSIST).set_value(100).run()
    rows = _table(app, exposure.TITLE)
    assert rows[0] == ["FICT", "Scenario", "$108.80", "$102.60", "−1.27%", "Met", "Quiet"]
    assert rows[1][-2:] == ["Met", "No rule"]
    assert ["FICT · 35.00%", "MOCK · 25.00%", "60.00%"] in [r[1:] for r in _table(app, exposure.RANGES)]
    assert any("SAMP, TEST · 40.00%" in c.value for c in app.caption)
    _widget(app.number_input, exposure.CUT).set_value(21.06).run()
    assert _table(app, exposure.TITLE)[0][3:] == ["$89.9916", "−3.84%", "Met", "Triggered"]
    monkeypatch.setattr(open_sales, "_prices", lambda *a: ({}, None))
    app.run()
    assert all(r[-1] == "—" for r in _table(app, exposure.RANGES))


def test_filing_replaces_the_hypothetical_and_stale_pending_checks_are_dropped(tmp_path, monkeypatch):
    data = _ready(monkeypatch)
    profile, context, history, entries, capture = data
    readings = window.readings(profile, entries, PERIOD, context, history, {})
    other = profile.positions[1].identity
    members = {KEY: None, other: None}
    earlier = replace(readings[other], stamp=readings[KEY].stamp)
    assert set(exposure.paths(members, None, {**readings, other: earlier})) == {"FICT"}
    assert not exposure.paths({KEY: readings[KEY].stamp}, None, readings)
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, exposure.OPEN).check().run()
    rows = _table(app, exposure.TITLE)
    assert rows[0][1:5] == ["Filed", "$108.80", "$117.00", "+0.89%"]
    assert rows[1][1:] == ["Scenario", "$108.80", "$99.00", "−1.07%", "Met", "Triggered"]
    _widget(app.number_input, exposure.CUT).set_value(0.0).run()
    assert _table(app, exposure.TITLE)[0] == rows[0]
    capture(other, 95)
    app.run()
    _widget(app.checkbox, exposure.OPEN).check().run()
    assert _table(app, exposure.TITLE)[1][1:4] == ["Filed", "$108.80", "$95.00"]
    assert not _table(app, exposure.RANGES) and all(q.label != exposure.CUT for q in app.number_input)
