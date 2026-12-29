"""Earlier and later evidence stay separate when a recurring pair has a saved test."""
from dataclasses import replace
from datetime import timedelta
import json

from src import holdings_hypothesis_store as store, holdings_passage_review as local, holdings_review_ui
from src.holdings_gap_challenge import phase
from test_holdings_adjusted_moves import _sample
from test_holdings_beta import A, B, FUNDS
from test_holdings_business_review import _table, _widget
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_full_interval_must_start_after_the_save_and_each_filing():
    start, end = _NOW-timedelta(days=1), _NOW
    old = start-timedelta(days=1)
    def when(a, b, saved=old):
        return phase(start, end, saved, {"AAA": a, "BBB": b})
    assert when(start, end) == "Spans a filing"
    assert when(old, end) == "AAA only"
    assert when(old, old) == "Both available"
    assert when(end, end) == "Neither yet"
    assert when(old, None) == "Partial evidence"
    assert when(old, old, start) == "Spans save"
    assert when(old, old, end) == "Before save"


def _case(tmp_path, portfolio, monkeypatch, *, both):
    profile, original, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    row = original[0][0]
    if both:
        row = replace(row, links=(row.links[0], replace(row.links[1], test="Revenue falls YoY.")))
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((row,), (1,)))
    _, checks = portfolio
    _, bars, funds = _sample()
    paths = (bars[A.identity]["closes"], bars[B.identity]["closes"], FUNDS["SPY"], FUNDS["SPY"])
    for p, prices in zip(profile.positions, paths, strict=True):
        checks[p.identity].update(last_split=None, closes=prices.copy(), close=prices[-1][1])
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    packets = []
    monkeypatch.setattr(local, "_run_swift", lambda payload: packets.append(json.loads(payload)) or "B timing")
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-adjusted").check().run()
    app.checkbox(key="hp-gap-discover").check().run()
    label, status, *_ = _table(app, "Recurring shortfalls and research gaps")[0]
    assert status == "Current"
    _widget(app.selectbox, "Investigate a recurring pair").select(label).run()
    choice = _widget(app.selectbox, "Check my saved disproof tests against the joint gaps")
    choice.select(choice.options[0]).run()
    assert not app.exception and not packets
    return app, packets, row, records


def test_operating_challenge_excludes_prices_roles_and_sources_and_expires_on_evidence_change(
        tmp_path, portfolio, monkeypatch):
    app, packets, row, records = _case(tmp_path, portfolio, monkeypatch, both=True)
    title = "Which joint gaps followed the business evidence?"
    assert _table(app, title)[0][:4] == ["Both available", "21", "2", "2"]
    assert any("Disproof condition occurred" in t.value for t in app.text)
    assert any("Moved the other way" in t.value for t in app.text)
    assert all(any(w.proto.url == r[1]["latest"]["quarterly"]["source_url"] for w in app.get("link_button"))
               for r in records.values())
    _widget(app.checkbox, "Challenge this explanation using only the two reported comparisons").check().run()
    assert _widget(app.text_input, "Explanation to challenge").value == row.event
    _widget(app.text_input, "Competing explanation").input("The changes could be temporary.").run()
    assert not packets
    _widget(app.button, "Ask this Mac about these disproof tests").click().run()
    packet, = packets
    assert set(packet) == {"assumption", "alternative", "passages"}
    assert [p["id"] for p in packet["passages"]] == ["A", "B"]
    assert all("Revenue rose YoY" in p["text"] for p in packet["passages"])
    assert all(s not in str(packet) for s in ("FICT", "MOCK", "Private role", "Supplier", "http", "SPY", "QQQ"))
    assert any("Question about MOCK" in t.value for t in app.text)
    records.pop(row.links[0].identity)
    app.run()
    assert not app.exception and not any("Question about MOCK" in t.value for t in app.text)
    assert len(packets) == 1


def test_unmatched_free_text_stays_unknown_and_never_reaches_model(tmp_path, portfolio, monkeypatch):
    app, packets, _, _ = _case(tmp_path, portfolio, monkeypatch, both=False)
    assert any("No standalone quarterly direction" in c.value for c in app.caption)
    assert _table(app, "Which joint gaps followed the business evidence?")[0][:3] == ["Partial evidence", "21", "2"]
    assert not packets and not any("Challenge this explanation" in w.label for w in app.checkbox)
