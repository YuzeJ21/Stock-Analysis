"""Daily reading progress follows the precise connected questions and matching forecast locks."""
from dataclasses import replace
from datetime import timedelta

from src import holdings_expectations as estimates, holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_open_contradictions import conflicts
from test_holdings_business_review import _table, _widget
from test_holdings_daily import _daily
from test_holdings_daily_session import _questions, _select
from test_holdings_fundamentals import KEY
from test_holdings_prediction_alignment import _plan
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup

PERIOD = "2026-10-01", "2026-12-31"


def _plans(*rows):
    return {journal.reference(p): p for p in rows}


def test_conflicts_in_open_predictions_are_grouped_once_and_close_at_the_utc_cutoff():
    single = _plan(KEY, *PERIOD, _NOW-timedelta(days=5))
    rival = replace(single, event="New volumes", saved_at=(_NOW-timedelta(days=3)).isoformat(),
                    predictions=(Predictions("Revenues", "115", "124", "136", "145"),))
    third = replace(single, event="Another question", saved_at=(_NOW-timedelta(days=2)).isoformat())
    group, = conflicts(_plans(single, rival, third), (), _NOW)
    assert group.independent and group.identities == (KEY,)
    assert not tuple(conflicts(_plans(single, rival), (), _NOW.replace(day=31)))
    assert not tuple(conflicts(_plans(single, third), (), _NOW))
    wrong = replace(rival, links=(replace(rival.links[0], test="Operating margin rises YoY."),))
    assert not tuple(conflicts(_plans(single, wrong), (), _NOW))


def test_daily_rejects_a_stale_conflict_and_reopens_the_changed_chain_to_inspect_a_locked_amount(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    ids = tuple(p.identity for p in profile.positions)
    second = ids[1]
    a = _plan(first, *PERIOD, _NOW-timedelta(days=8))
    paired = replace(a, links=(*a.links, replace(a.links[0], ticker=second[0], sec_cik=second[1])),
                     predictions=a.predictions*2, opening=("Private", "Notes"))

    def add(plan):
        version = journal.load_tests(tmp_path, profile, _NOW)[2]
        journal._append(tmp_path, profile.revision, version, lambda fd, now: (plan, plan))

    add(paired)
    estimates._save(tmp_path, ids, None, first, *PERIOD, "Revenues", "105", low_usd="100", high_usd="110",
                    review_when="Above", review_usd="125")
    app = _open(tmp_path)
    title = "Conflicting assumptions before quarter end"
    assert title not in _daily(app)
    estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], second, *PERIOD, "Revenues", "130")
    original = estimates.expectations(tmp_path)
    app.run()
    assert title in _daily(app) and "Private" not in _daily(app)
    add(replace(a, event="Different mix", saved_at=(_NOW-timedelta(days=5)).isoformat()))
    next(b for b in app.button if b.label.startswith("Inspect forecast conflict")).click().run()
    assert not app.exception and any("conflict changed" in w.value for w in app.warning)
    assert not _table(app, "Investigations behind this conflict")
    _section(app, "Overview")
    app.button(key="hp-reading-start").click().run()
    phrase = "Which assumptions conflict"
    _select(app, phrase)
    _widget(app.button, "Read and continue").click().run()
    assert any(t.startswith("Read ·") and phrase in t for t in _questions(app).options)
    add(replace(a, event="Unrelated", saved_at=(_NOW-timedelta(days=4)).isoformat(),
                predictions=(replace(a.predictions[0], basis="SalesRevenueNet"),)))
    app.run()
    assert any(t.startswith("Read ·") and phrase in t for t in _questions(app).options)
    add(replace(a, event="Changed competitive pressure", saved_at=(_NOW-timedelta(days=1)).isoformat()))
    app.run()
    assert any(t.startswith("Changed ·") and phrase in t for t in _questions(app).options)
    _select(app, phrase)
    _widget(app.button, "Inspect conflicting assumptions").click().run()
    assert len(_table(app, "Investigations behind this conflict")) == 3
    rows = _table(app, "Can one assumption explain the conflict?")
    assert [r[-2:] for r in rows] == [["$105.00", "125 to 135"], ["$130.00", "100 to 110"]]
    assert any("Locked ·" in r[3] for r in _table(app, "Why the explanations conflict"))
    _widget(app.checkbox, "Which explanation did my forecasts fit?").check().run()
    _widget(app.checkbox, "Could a shared result escape my review rules?").check().run()
    assert [r[-1] for r in _table(app, "One possible quarter across holdings")] == ["Quiet", "Uncovered"]
    _widget(app.checkbox, "Require results inside every available forecast interval").check().run()
    assert not _table(app, "One possible quarter across holdings")
    assert any(t.value.startswith("No alternative-only outcome") for t in app.text)
    _widget(app.button, "Review locked MOCK estimates for 2026-12-31").click().run()
    assert not app.exception and _widget(app.selectbox, "Saved expectations").value == "MOCK · 2026-12-31"
    assert estimates.expectations(tmp_path) == original
    assert journal.load_tests(tmp_path, profile, _NOW)[1] == {}
