"""Opt-in annual valuation evidence for one unheld issuer."""
from copy import deepcopy
from datetime import timedelta

from streamlit.testing.v1 import AppTest

from src import holdings_review_ui
from src.online_research_context_store import _digest, _snapshot
from test_holdings_pe_alerts import _inputs
from test_holdings_valuation import PEER_NOW
from test_online_research_tools import reseal_inventory


pytest_plugins = ("test_holdings_valuation_bridge",)


def _save(context):
    row = _snapshot(context)
    row["saved_at"] = row["observed_at"]
    del row["snapshot_sha256"]
    row["snapshot_sha256"] = _digest(row)
    return row


def _panel():
    from types import SimpleNamespace
    import streamlit as st
    from src.holdings_review_ui import _watchlist
    from src.holdings_watchlist_fit import render_candidate
    from test_holdings_valuation import PEER_NOW

    issuer = st.session_state.issuer
    key = issuer.ticker, issuer.sec_cik
    evidence = SimpleNamespace(issuer=issuer, saved_inventory=SimpleNamespace(inventory=None))
    follow = SimpleNamespace(journal=None, note_status="missing")
    checks = {key: st.session_state.check}
    sheet = SimpleNamespace(positions=(), revision="one", confirmed=False)
    watchlist = _watchlist(st, [(issuer, evidence, follow)], {}, checks, set(), {}, {}, {}, set(), {}, PEER_NOW)
    render_candidate(st, watchlist, sheet, (), None, checks, PEER_NOW)


def _open(pair, monkeypatch):
    issuer, before, after = pair
    key = issuer.ticker, issuer.sec_cik
    check = _inputs((issuer, after))["check"]
    check["filing_success_at"] = after["filing_inventory"]["observed_at"]
    source = dict(saves=[_save(after), _save(before)], inventory=deepcopy(after["filing_inventory"]))
    loaded = []

    def research(warn, issuers, scope, *, history):
        loaded.append(issuers)
        history[key] = source["saves"]
        return {key: source["saves"][0]}, {key: source["inventory"]}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    app = AppTest.from_function(_panel, default_timeout=20)
    app.session_state.issuer = issuer
    app.session_state.check = check
    app.run()
    assert not app.exception and not loaded
    app.selectbox[0].select(key).run()
    assert not app.exception and loaded == [(issuer,)] and not _html(app)
    next(item for item in app.checkbox if item.label == "Explain annual P/E · FICT").check().run()
    assert not app.exception and loaded == [(issuer,), (issuer,)]
    return app, source


def _html(app):
    assert not app.exception
    return "".join(h.proto.body for h in app.get("html")
                   if "Watchlist annual P/E" in h.proto.body or "Annual EPS at one price" in h.proto.body)


def test_watchlist_reconciles_annual_price_and_eps_and_holds_amended_prior(pair, monkeypatch):
    original = deepcopy(pair)
    app, source = _open(pair, monkeypatch)
    html = _html(app)
    assert all(v in html for v in ("2025-10-30", "$20.00", "$0.80", "25.00×", "2026-10-30", "$30.00",
                                   "$1.00", "30.00×", "+12.50×", "−7.50×", "+5.00×", "+25.00%"))
    assert all(c["filing_inventory"]["latest"]["annual"]["source_url"] in html for c in pair[1:])
    assert "Holding" not in html and "Annual EPS at one price" not in html and pair == original
    check = app.session_state.check
    check["closes"].insert(0, ("2025-10-30", 19.))
    assert not _html(app.run())
    assert any("2025-10-30" in line.value and "disagree" in line.value for line in app.caption)
    check["closes"].pop(0)
    inventory = source["inventory"]
    old = inventory["periods"]["annual"][0]
    amended = dict(old, form="10-K/A", filed="2026-07-01", accepted_at="2026-07-01T12:00:00Z",
                   accession="0000001001-26-000077", amendment=True,
                   source_url=f"https://www.sec.gov/Archives/edgar/data/{int(pair[0].sec_cik)}/000000100126000077/annual.htm")
    inventory["periods"]["annual"].insert(1, amended)
    source["inventory"] = reseal_inventory(inventory)
    assert not _html(app.run())
    assert any("amended" in line.value for line in app.caption)


def test_one_save_is_a_fixed_price_comparison_and_needs_current_corroboration(pair, monkeypatch):
    app, source = _open(pair, monkeypatch)
    source["saves"].pop()
    html = _html(app.run())
    assert "Annual EPS at one price" in html and "37.50×" in html and "30.00×" in html
    assert "Watchlist annual P/E" not in html and "Holding" not in html
    check = app.session_state.check
    check.update(close=31., closes=[(check["close_date"], 31.)])
    assert not _html(app.run())
    assert any("same close" in line.value for line in app.caption)
    check.update(close=30., closes=[(check["close_date"], 30.)], last_split="2026-01-02")
    assert not _html(app.run())
    assert any("split" in line.value for line in app.caption)
    check.update(last_split=None)
    source["saves"][0]["saved_at"] = (PEER_NOW + timedelta(minutes=1)).isoformat()
    assert not _html(app.run())
    assert any("dates" in line.value for line in app.caption)


def test_disputed_comparative_and_expired_check_remove_prior_results(pair, monkeypatch):
    app, source = _open(pair, monkeypatch)
    assert "Watchlist annual P/E" in _html(app)
    disputed = deepcopy(pair[2])
    disputed["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    source["saves"].insert(1, _save(disputed))
    assert not _html(app.run())
    assert any("disagree" in line.value for line in app.caption)
    source["saves"].pop(1)
    app.session_state.check["filing_success_at"] = (PEER_NOW - timedelta(days=2)).isoformat()
    assert not _html(app.run())
    assert not any(c.label.startswith("Explain annual P/E") for c in app.checkbox)
    assert any("Refresh the filing check" in line.value for line in app.caption)


def test_candidate_quarter_keeps_eps_fixed_and_checks_the_prior_price_and_filing(monkeypatch):
    from test_holdings_valuation_bridge import _quarterly_monitor

    def comparison(app):
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Annual P/E around 10-Q" in h.proto.body)

    sample = _quarterly_monitor().session_state
    latest, older, prior = sample.saves
    app, source = _open((sample.issuer, prior["context"], latest["context"]), monkeypatch)
    source["saves"].insert(1, _save(older["context"]))
    check = app.session_state.check
    check["closes"] = [("2026-10-29", 25.), ("2026-10-30", 30.)]
    html = comparison(app.run())
    assert all(v in html for v in ("2026-10-29", "2026-10-30", "25.00×", "30.00×", "+5.00×", "$1.00"))
    assert "Holding" not in html and "21.00×" not in html and not _html(app)
    assert any("000000100126000042" in b.proto.url for b in app.get("link_button"))
    check["closes"][0] = ("2026-10-29", 24.)
    assert not comparison(app.run())
    assert any("2026-10-29" in c.value and "disagree" in c.value for c in app.caption)
    check["closes"][0] = ("2026-10-29", 25.)
    source["inventory"] = _quarterly_monitor(fault="amended").session_state.inventory
    assert not comparison(app.run())
    assert not any("000000100126000042" in b.proto.url for b in app.get("link_button"))
