"""Opt-in annual valuation evidence for one unheld issuer."""
from copy import deepcopy
from datetime import timedelta

from streamlit.testing.v1 import AppTest

from src import holdings_review_ui
from test_holdings_pe_alerts import _inputs
from test_holdings_sales_progress import sales_pair as sales_pair
from test_holdings_valuation import PEER_NOW
from test_holdings_valuation_bridge import _saved as _save
from test_online_research_tools import reseal_inventory


pytest_plugins = ("test_holdings_valuation_bridge",)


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


def test_candidate_required_earnings_use_the_checked_close_and_clear_on_evidence_changes(pair, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    app, source = _open(pair, monkeypatch)
    original = deepcopy(source)

    def results():
        assert not app.exception
        return _weight_rows("".join(n.proto.body for n in app.get("html")), "Required annual EPS")

    def open_test():
        next(w for w in app.checkbox if w.label == "What must FICT earn?").check().run()
        assert not results()
        assert all(w.value is None for w in app.number_input)
        for w in app.number_input:
            w.set_value({"Annual periods from the filing period end": 2, "Lower exit P/E (×)": 20.,
                         "Annual price change from the close (%)": 0., "Upper exit P/E (×)": 30.}[w.label])
        app.run()
        assert results() == [["20.00×", "$1.50", "+22.47%", "+25.00%", "−2.53 pp"],
                             ["30.00×", "$1.00", "0.00%", "+25.00%", "−25.00 pp"]]
        assert any("2027-12-31" in c.value and "2 annual periods" in c.value for c in app.caption)
        assert not any("save" in b.label.lower() for b in app.button)

    assert not results()
    open_test()
    next(w for w in app.number_input if "Lower" in w.label).set_value(30.).run()
    assert not results() and any("larger upper" in w.value for w in app.warning)
    assert source == original
    # One 10-K with its own prior EPS supports the same earnings check without any earlier close.
    source["saves"].pop()
    app.run()
    assert not results() and not app.number_input
    open_test()
    app.session_state.check["filing_comparison_incomplete"] = True
    app.run()
    assert not results() and not app.number_input
    assert not any(w.label.startswith("What must") for w in app.checkbox)


def test_candidate_filing_changes_and_operating_plan_keep_the_exit_date_fixed(sales_pair, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    app, source = _open(sales_pair, monkeypatch)
    original = deepcopy(source)

    def enter(**values):
        for widget in app.number_input:
            name = widget.key.rsplit("-", 1)[-1]
            if name in values:
                widget.set_value(values[name])
        app.run()
        assert not app.exception
        return "".join(n.proto.body for n in app.get("html"))

    next(w for w in app.checkbox if w.label == "What must FICT earn?").check().run()
    html = enter(years=2, rate=0., low=20., high=25.)
    steps = _weight_rows(html, "Required growth across annual filings")
    assert [r[0] for r in steps] == ["Before filing", "Update reported EPS only", "One fewer fiscal period",
                                     "Shorten the price horizon", "Use latest close"]
    assert steps[0][3] == "+7.72%" and steps[-1][3] == "+22.47%"
    assert any("today’s assumptions" in c.value and "2027-12-31" in c.value for c in app.caption)
    assert any("price reversed" in c.value and "25.00×" in c.value for c in app.caption)
    assert "Operating requirements at exit" not in html
    next(w for w in app.checkbox if w.label.startswith("Test sales")).check().run()
    html = enter(revenue=.000216, margin=25., shares=.00005)
    assert "Operating requirements at exit" in html and "Dilution at planned earnings" in html
    rows = _weight_rows(html, "Repeating the last annual sales change")
    assert rows[0][1:4] == ["+16.42 pp", "32.00%", "+7.00 pp"]
    assert rows[1][1:4] == ["+1.49 pp", "25.60%", "+0.60 pp"]
    assert source == original
    html = enter(years=3)
    assert "Required annual EPS" in html and "Operating requirements at exit" not in html
    assert not next(w for w in app.checkbox if w.label.startswith("Test sales")).value
    app.session_state.check["closes"].insert(0, ("2025-10-30", 19.))
    assert "Required growth across annual filings" not in enter()
    assert not any(w.label.startswith("What must") for w in app.checkbox)


def test_candidate_sales_pace_comparison_precedes_a_plan_and_respects_disputed_figures(sales_pair, monkeypatch):
    from src.online_research_tools import _scenario_base
    from test_holdings_risk_mix import _weight_rows

    for context in sales_pair[1:]:
        trend = context["business_trend"]
        earlier = next(p for p in trend["periods"] if p["period_end"] == "2024-12-31")
        earlier["fields"]["operating_income"]["value"] = 12.
        context["scenario_base"] = _scenario_base(trend, context["filing_coverage"], context["filing_inventory"])
    app, source = _open(sales_pair, monkeypatch)

    def compare():
        next(w for w in app.checkbox if w.label == "What must FICT earn?").check().run()
        inputs = dict(years=2, rate=0., low=15., high=20.)
        for widget in app.number_input:
            widget.set_value(inputs[widget.key.rsplit("-", 1)[-1]])
        app.run()
        assert not app.exception
        assert not any("Candidate EPS at the last sales growth rate" in n.proto.body for n in app.get("html"))
        next(w for w in app.checkbox if w.label == "Test EPS at the last sales growth rate").check().run()
        assert not app.exception
        html = "".join(n.proto.body for n in app.get("html"))
        assert "Operating requirements at exit" not in html and "Required annual EPS" in html
        return _weight_rows(html, "Candidate EPS at the last sales growth rate"), html

    rows, html = compare()
    assert rows == [["15.00×", "$1.56", "$2.00", "−$0.44", "+16.42 pp"],
                    ["20.00×", "$1.56", "$1.50", "+$0.06", "−2.53 pp"]]
    assert "Filed EPS versus sales and operating income" in html
    assert any("2024-12-31" in c.value and "2025-12-31" in c.value and "+25.00%" in c.value for c in app.caption)
    other = deepcopy(sales_pair[2])
    other.update(source_revision="other-reading", peer_read_through={"status": "not_requested"})
    prior = next(p for p in other["business_trend"]["periods"] if p["period_end"] == "2024-12-31")
    prior["fields"]["operating_income"]["value"] -= 1
    source["saves"].insert(1, _save(deepcopy(other)))
    app.run()
    sales_only, html = compare()
    assert sales_only == rows and "Filed EPS versus sales and operating income" not in html
    prior["fields"]["revenue"]["value"] += 1
    source["saves"][1] = _save(other)
    app.run()
    assert not compare()[0] and any("Sales comparison withheld" in c.value for c in app.caption)


def test_candidate_does_not_infer_eps_growth_from_a_price_change(monkeypatch):
    from test_holdings_pe_alerts import _save as price
    from test_holdings_risk_mix import _weight_rows
    from test_holdings_valuation import _with_references

    issuer, latest = _with_references()
    earlier = price(latest, 25., day="2026-10-29")["context"]
    app, _ = _open((issuer, earlier, latest), monkeypatch)
    next(w for w in app.checkbox if w.label == "What must FICT earn?").check().run()
    for w in app.number_input:
        w.set_value({"Annual periods from the filing period end": 2, "Lower exit P/E (×)": 10.,
                     "Annual price change from the close (%)": 0., "Upper exit P/E (×)": 20.}[w.label])
    app.run()
    assert not app.exception
    html = "".join(n.proto.body for n in app.get("html"))
    assert _weight_rows(html, "Required annual EPS") == [
        ["10.00×", "$3.00", "+73.21%"], ["20.00×", "$1.50", "+22.47%"]]
    assert "Last annual EPS growth" not in html and "Watchlist P/E on unchanged annual EPS" in html


def test_monitor_split_before_latest_price_window_can_invalidate_only_the_cross_filing_change(pair, monkeypatch):
    from test_holdings_risk_mix import _weight_rows

    app, source = _open(pair, monkeypatch)
    original = _html(app)
    assert "+5.00×" in original
    next(w for w in app.checkbox if "price change per share" in w.label).check().run()
    html = "".join(n.proto.body for n in app.get("html"))
    assert "Price changes across annual filings" in html
    assert _weight_rows(html, "EPS at the earlier P/E") == [
        ["FICT", "+50.00%", "+25.00%", "−25.00 pp", "$1.20", "$1.00", "−$0.20", "Higher"]]
    app.session_state.check["last_split"] = "2025-05-01"
    assert not _html(app.run())
    assert not any("EPS at the earlier P/E" in n.proto.body for n in app.get("html"))
    assert not any("price change per share" in w.label for w in app.checkbox)
    assert any("split on 2025-05-01" in c.value for c in app.caption)
    app.session_state.check["last_split"] = None
    assert _html(app.run()) == original
    # The later annual filing can independently compare its own two EPS figures at one price.
    source["saves"].pop()
    app.session_state.check["last_split"] = "2025-05-01"
    assert "Annual EPS at one price" in _html(app.run())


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


def test_watchlist_price_only_history_counts_distinct_closes_and_holds_a_disputed_day(monkeypatch):
    from test_holdings_pe_alerts import _save as price
    from test_holdings_risk_mix import _weight_rows
    from test_holdings_valuation import _with_references

    issuer, latest = _with_references()

    def older(day, close):
        return price(latest, close, day=f"2026-10-{day}")["context"]

    app, source = _open((issuer, older(29, 25.), latest), monkeypatch)

    def rows():
        assert not app.exception
        return _weight_rows("".join(n.proto.body for n in app.get("html")), "Watchlist P/E on unchanged annual EPS")

    assert rows() == [
        ["2026-10-30", "$30.00", "$1.00", "30.00×", "—", "—", "—"],
        ["2026-10-29", "$25.00", "$1.00", "25.00×", "+20.00%", "+5.00×", "$1.20"]]
    assert not any("A change needs" in c.value for c in app.caption)
    source["saves"].extend(_save(older(day, close)) for day, close in [(27, 40.), (29, 25.), (28, 30.)])
    original = deepcopy(source)
    app.run()
    assert [r[0] for r in rows()] == [f"2026-10-{d}" for d in (30, 29, 28, 27)]
    assert rows()[2][-3:] == ["0.00%", "0.00×", "$1.00"]
    assert rows()[3][-3:] == ["−25.00%", "−10.00×", "$0.75"]
    assert any("1 lower, 1 equal, 1 higher" in c.value for c in app.caption)
    history = app.session_state.check["closes"]
    history.insert(0, ("2026-10-27", 39.))
    app.run()
    assert not rows() and any("disagree on 2026-10-27" in c.value for c in app.caption)
    history[0] = ("2026-10-27", 40.)
    app.run()
    assert len(rows()) == 4 and original == source
    # Duplicate saves can agree on the stored multiple while retaining slightly different quotes.
    duplicate = older(29, 25.)
    duplicate["price_context"]["close"] = 25.00000001
    duplicate["peer_read_through"]["subject"]["price"] = 25.00000001
    source["saves"][3] = _save(duplicate)
    app.run()
    assert not rows() and any("Conflicting closes" in c.value and "2026-10-29" in c.value for c in app.caption)
    source["saves"][3] = original["saves"][3]
    invalid = older(27, 40.)
    invalid["peer_read_through"]["subject_source_context"]["close_date_observation"]["quote_day"] = "2026-10-26"
    source["saves"][2] = _save(invalid)
    app.run()
    assert not rows() and any("2026-10-27" in c.value and "reference" in c.value for c in app.caption)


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
    source["saves"][-1] = _save(prior["context"], "2026-10-29T22:10:00Z")
    assert not comparison(app.run())
    assert not any("000000100126000042" in b.proto.url for b in app.get("link_button"))
    source["saves"][-1] = _save(prior["context"], "2026-10-29T22:09:59Z")
    assert comparison(app.run()) == html
    check["closes"][0] = ("2026-10-29", 24.)
    assert not comparison(app.run())
    assert any("2026-10-29" in c.value and "disagree" in c.value for c in app.caption)
    check["closes"][0] = ("2026-10-29", 25.)
    source["inventory"] = _quarterly_monitor(fault="amended").session_state.inventory
    assert not comparison(app.run())
    assert not any("000000100126000042" in b.proto.url for b in app.get("link_button"))
