"""Signed growth errors on matched periods and linked companies with changing coverage."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from src import holdings_estimate_benchmark as benchmark, holdings_linked_forecast_errors as linked
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_drivers import _displayed_evidence
from src.holdings_expectations import Expectation
from src.holdings_profile import load_position_profile
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_estimate_benchmark import KEY, _sample, portfolio as portfolio, sales_pair as sales_pair, pair as pair
from test_holdings_linked_shortfalls import _idea
from test_holdings_review_ui import _open, _section


def _first():
    return Expectation(*KEY, "2026-01-01", "2026-03-31", "Revenues", "33.50", "2026-03-28T13:00:00Z")


def test_different_basis_ambiguous_versions_and_late_links_do_not_imply_repeated_bias(
        tmp_path, portfolio, monkeypatch, sales_pair):
    history, context, entries, *_ = _sample(tmp_path, portfolio, monkeypatch, sales_pair)
    first, second = benchmark._company(KEY, [_first(), entries[0]], history[KEY], context, {}, "test")
    stamp = _utc_timestamp(first.entry.saved_at)
    prior, latest = linked.window(first), linked.window(second)

    def scores(rows, start=stamp-timedelta(seconds=1)):
        return linked.paired(rows, {KEY: start}, prior, latest)[KEY]

    pair = scores([first, second])
    assert pair.coverage == "Both" and pair.pattern(True) == "High twice" and pair.pattern(False) == "Changed sides"
    assert pair.gain == Fraction(5, 6)
    assert scores([first, second], stamp).coverage == "Latest only"
    assert scores([first, second, second]).coverage == "Earlier only"
    incompatible = scores([first, replace(second, entry=replace(second.entry, basis="SalesRevenueNet"))])
    assert incompatible.coverage == "Incompatible" and incompatible.gain is None
    assert not linked.adjacent(prior, (*latest[:2], "2025-04-02", latest[3]))


def test_overlapping_links_count_each_holding_once_and_never_turn_lost_coverage_into_improvement(
        tmp_path, portfolio, monkeypatch, sales_pair):
    from src import holdings_hypothesis_store as store, holdings_review_ui

    _, context, entries, *_ = _sample(tmp_path, portfolio, monkeypatch, sales_pair)
    entries.insert(0, _first())
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    positions = profile.positions
    summaries = {p.identity: _summary("Capital spending increased.") for p in positions}
    evidence = _displayed_evidence("Infrastructure spending across holdings", summaries, summaries)
    stamp = _utc_timestamp(entries[0].saved_at)
    groups = (_idea(positions[:2], stamp-timedelta(days=2), evidence), _idea(positions[:3:2], stamp, evidence))
    values = {p.ticker: Decimal(v) for p, v in zip(positions, [30, 20, 10, 40], strict=True)}
    monkeypatch.setattr(linked, "_prices", lambda *args: (values, "2026-12-14"))
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *args, **kw: (summaries, []))
    monkeypatch.setattr(store, "load_hypotheses", lambda _: (groups, "test"))
    app = _open(tmp_path)
    _section(app, "Valuation")
    app.checkbox(key="hp-sales-benchmark").check().run()
    _widget(app.checkbox, "Do I repeat the same forecast error across linked businesses?").check().run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in groups]).run()
    assert not _table(app, linked.TITLE)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    rows = _table(app, linked.TITLE)
    assert rows[0][2:] == ["FICT · 30.00%", "None · 0.00%", "FICT · 30.00%", "MOCK · 20.00%"]
    assert rows[-2][-1] == "FICT, MOCK, SAMP · 60.00%"
    assert _table(app, "Which estimates helped?")[0][1] == "Latest only"
    _widget(app.selectbox, "Inspect linked forecast errors").select("#1").run()
    assert _table(app, "Which estimates helped?")[0][-3:] == ["High twice", "Changed sides", "+0.83 pp"]
    context["checks"][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, linked.TITLE) and not app.exception
