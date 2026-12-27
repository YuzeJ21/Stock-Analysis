"""Annual valuation sensitivity on a synthetic, local four-stock basket."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import socket

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_portfolio_valuation import _eligible, _effects
from src.holdings_profile import Position, PositionProfile
from src.online_company_prices import price_source_url
from src.online_research_context_store import _snapshot
from test_holdings_valuation import PEER_NOW, _with_references, reseal_inventory


TODAY = PEER_NOW.date()
CLOSE = "2026-10-30"
MOVES = ((10., -3.), (-20., 1.), (0., 0.), (5., 1.))


@pytest.fixture(scope="module")
def basket():
    issuer, original = _with_references()
    issuers, positions, checks, history, inventories = [], [], {}, {}, {}
    for n, (name, price, eps) in enumerate((("AAA", 30, 1), ("BBB", 20, 2), ("CCC", 10, 1), ("DDD", 25, 1)), 1):
        cik = f"{7000 + n:010d}"
        key = (name, cik)
        issuers.append(replace(issuer, ticker=name, sec_cik=cik))
        positions.append(Position(*key, n))
        checks[key] = dict(price_status="checked", currency="USD", filing_status="checked",
                           price_url=price_source_url(name), closes=[(CLOSE, price)], close_date=CLOSE,
                           close=price, last_split=None)
        raw = json.dumps(original).replace("FICT", name).replace("0000001001", cik).replace("1001/", str(int(cik)) + "/")
        data = json.loads(raw)
        data["filing_inventory"] = reseal_inventory(data["filing_inventory"])
        peers = data["peer_read_through"]
        peers["subject"].update(price=price, eps=eps, multiple=price / eps)
        peers["premium_fraction"] = price / eps / peers["peer_median"] - 1
        data["price_context"]["close"] = price
        history[key] = [_snapshot(data)]
        inventories[key] = deepcopy(data["filing_inventory"])
    return dict(issuers=tuple(issuers), profile=PositionProfile(tuple(positions), "2026-10-29", False, (), "v1"),
                checks=checks, history=history, inventories=inventories, today=TODAY, profile_key="local",
                coverage={p.identity: "Checked" for p in positions})


def _panel():
    import streamlit as st
    from src.holdings_portfolio_valuation import render_portfolio_valuation

    st.session_state["hp-portfolio-valuation"] = True
    render_portfolio_valuation(st, **st.session_state.data)


def _open(data):
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["data"] = deepcopy(data)
    app.run()
    assert not app.exception
    return app


def _fill(app, moves=MOVES):
    for widget, amount in zip(app.number_input, (v for pair in moves for v in pair), strict=True):
        widget.set_value(amount)
    app.run()
    assert not app.exception


def _html(app):
    return "".join(block.proto.body for block in app.get("html"))


def test_four_holding_sensitivity_requires_explicit_inputs_and_reconciles_dollar_effects(basket, monkeypatch):
    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("Unexpected request"))
    original = deepcopy(basket)
    app = _open(basket)
    assert len(app.number_input) == 8 and not any(n.value is not None for n in app.number_input)
    assert "4 of 4" in " ".join(c.value for c in app.caption)
    app.number_input[0].set_value(10.).run()
    assert "Portfolio scenario" not in _html(app)
    _fill(app)
    html = _html(app)
    assert "Portfolio scenario" in html and "$204.10" in html and "+$4.10" in html and "+2.05%" in html
    assert "Provisional" in html and "−$3.30" in html and "+$3.20" in html and "$29.70" in html
    assert "27.00×" in html and "11.00×" in html and "1.60" in html
    app.button[0].click().run()
    assert not app.exception and "Portfolio scenario" not in _html(app)
    assert all(n.value is None for n in app.number_input)
    assert app.session_state.data == original


def test_valuation_coverage_uses_the_same_decimal_weight_as_the_concentration_limit(basket):
    data = deepcopy(basket)
    # At prices 30, 20, 10 and 25 the first stock accounts for exactly 40.005%.
    positions = tuple(replace(p, shares=n) for p, n in
                      zip(data["profile"].positions, (2667, 3000, 4002, 798.8), strict=True))
    data["profile"] = replace(data["profile"], positions=positions)
    data["history"] = {positions[0].identity: data["history"][positions[0].identity]}
    app = _open(data)
    assert any("1 of 4 stocks covered · 40.00%" in c.value for c in app.caption)
    assert any("**AAA**" in m.value and "40.00%" in m.value for m in app.markdown)


@pytest.mark.parametrize("exclude_last, label", [(True, "3 of 4 stocks covered · >99.99%"),
                                                (False, "1 of 4 stocks covered · <0.005%")])
def test_coverage_preserves_tiny_included_and_excluded_positions(basket, exclude_last, label):
    data = deepcopy(basket)
    *others, last = data["profile"].positions
    data["profile"] = replace(data["profile"], positions=(*others, replace(last, shares=.00001)))
    for stock in ([last] if exclude_last else others):
        del data["history"][stock.identity]
    app = _open(data)
    assert any(label in c.value for c in app.caption)
    assert not any("100.00% of all stock value" in c.value for c in app.caption)


def test_uncovered_stock_is_neither_extrapolated_nor_treated_as_flat(basket):
    partial = deepcopy(basket)
    key = partial["profile"].positions[-1].identity
    del partial["history"][key]
    app = _open(partial)
    caption = " ".join(c.value for c in app.caption)
    assert "3 of 4" in caption and "50.00%" in caption and "DDD" in caption
    _fill(app, MOVES[:3])
    html = _html(app)
    assert "Covered stocks only" in html and "$94.90" in html and "−$5.10" in html
    assert "Portfolio scenario" not in html and "$194.90" not in html and "−2.55%" not in html
    assert "Impact" not in html and " pp" not in html
    assert "Scenario concentration" not in html
    assert "Portfolio break-even" not in html


@pytest.mark.parametrize("source", ["monitor", "workbench", "retained"])
def test_mismatched_subcent_close_cannot_support_growth_or_portfolio_break_even(basket, source):
    data = deepcopy(basket)
    key = data["profile"].positions[-1].identity
    if source == "monitor":
        data["checks"][key].update(close=25.000001, closes=[(CLOSE, 25.000001)])
    else:
        saves = data["history"][key]
        context = deepcopy(saves[0]["context"])
        context["price_context"]["close"] = 25.000001
        if source == "workbench":
            saves[0] = _snapshot(context)
        else:
            saves.append(_snapshot(context))
    app = _open(data)
    assert len(app.number_input) == 6 and any("DDD" in c.value and "close" in c.value for c in app.caption)
    _fill(app, MOVES[:3])
    assert "Covered stocks only" in _html(app) and "Portfolio break-even" not in _html(app)


def test_a_premature_monitor_quote_withdraws_the_entire_scenario_until_the_close(basket):
    data = deepcopy(basket)
    key = data["profile"].positions[0].identity
    data["checks"][key]["price_success_at"] = CLOSE + "T19:59:59Z"
    app = _open(data)
    assert not app.number_input
    assert any("close" in c.value for c in app.caption)
    app.session_state.data["checks"][key]["price_success_at"] = CLOSE + "T20:00:00Z"
    app.run()
    assert not app.exception and len(app.number_input) == 8
    _fill(app)
    assert "Portfolio scenario" in _html(app)
    app.session_state.data["checks"][key]["price_success_at"] = CLOSE + "T19:00:00Z"
    app.run()
    assert not app.exception and not app.number_input and "Portfolio scenario" not in _html(app)


def test_premature_reference_withholds_only_the_affected_stocks_multiple(basket):
    data = deepcopy(basket)
    key = data["profile"].positions[0].identity
    context = data["history"][key][0]["context"]
    context["peer_read_through"]["peers"][0]["price_observed_at"] = CLOSE + "T19:59:59Z"
    data["history"][key] = [_snapshot(context)]
    app = _open(data)
    assert len(app.number_input) == 6 and all("AAA" not in field.label for field in app.number_input)
    assert any("3 of 4 stocks covered · 85.00%" in c.value for c in app.caption)
    _fill(app, MOVES[1:])
    assert "Covered stocks only" in _html(app) and "Portfolio scenario" not in _html(app)


def test_flat_price_growth_uses_only_the_changed_multiple_without_filling_assumptions(basket):
    app = _open(basket)
    app.number_input[1].set_value(-3.).run()
    caption = " ".join(c.value for c in app.caption)
    assert "27.00×" in caption and "+11.11%" in caption and "$1.1111" in caption
    assert app.number_input[0].value is None and "Portfolio scenario" not in _html(app)
    app.number_input[1].set_value(-30.).run()
    assert not app.exception and app.warning and "+11.11%" not in " ".join(c.value for c in app.caption)
    app.number_input[1].set_value(10.).run()
    assert any("40.00×" in c.value and "−25.00%" in c.value for c in app.caption)
    app.button[0].click().run()
    assert not app.exception and not any("flat price" in c.value.lower() for c in app.caption)


def _break_even_html(app):
    return next((block.proto.body for block in app.get("html") if "Portfolio break-even" in block.proto.body), "")


def test_uniform_growth_restores_the_original_value_after_multiple_compression(basket):
    app = _open(basket)
    for widget in list(app.number_input)[1:7:2]:
        widget.set_value(-1.)
    app.run()
    assert not app.exception and not _break_even_html(app)
    app.number_input[7].set_value(-1.).run()
    html = _break_even_html(app)
    assert all(v in html for v in ("Provisional", "$200.00", "$188.00", "−$12.00", "−6.00%", "+6.38%"))
    assert all(field.value is None for field in list(app.number_input)[::2])
    assert "Portfolio scenario" not in _html(app)
    app.number_input[1].set_value(-30.).run()
    assert not app.exception and app.warning and not _break_even_html(app)


def test_concentration_separates_earnings_from_multiple_changes_and_reranks_each_case(basket):
    from test_holdings_risk_mix import _weight_rows

    data = deepcopy(basket)
    data["profile"] = replace(data["profile"], confirmed=True)
    data["limits"] = {"largest": "53", "top_two": "71"}
    title = "Concentration under separate valuation assumptions"
    app = _open(data)
    _fill(app)
    assert _weight_rows(_html(app), title) == [
        ["Largest · 53.00%", "DDD · 50.00%", "DDD · 52.50%", "DDD · 50.73%", "DDD · 53.50%", "Combined only"],
        ["Top two · 71.00%", "DDD + BBB · 70.00%", "DDD + AAA · 69.00%", "DDD + BBB · 72.20%",
         "DDD + BBB · 70.75%", "P/E only"]]
    # Reversing the EPS assumption alone clears a starting breach, even with the same P/E changes.
    app.session_state.data["limits"] = {"largest": "49.99"}
    app.number_input[6].set_value(-30.).run()
    assert not app.exception
    assert _weight_rows(_html(app), title)[0][-1] == "Start, P/E only"
    app.button[0].click().run()
    assert title not in _html(app)
    partial = deepcopy(data)
    partial["coverage"][partial["profile"].positions[-1].identity] = "Check needed"
    app = _open(partial)
    _fill(app, MOVES[:-1])
    assert "Covered stocks only" in _html(app) and title not in _html(app)
    data["profile"] = replace(data["profile"], confirmed=False)
    app = _open(data)
    _fill(app)
    assert "Provisional" in _html(app) and title not in _html(app)


def test_one_assumption_can_flip_another_holdings_limit_with_a_tied_second_place(basket):
    from test_holdings_risk_mix import _weight_rows

    data = deepcopy(basket)
    data["profile"] = replace(data["profile"], confirmed=True)
    data["limits"] = {"largest": "53", "top_two": "72"}
    app = _open(data)
    title = "Limit changes with one valuation input held fixed"
    # Only BBB changes. Its value falls from 40 to 22. DDD stays at 100 throughout.
    _fill(app, ((0., 0.), (-50., 1.), (0., 0.), (0., 0.)))
    tied = "DDD + 1 of AAA, CCC (tied)"
    assert _weight_rows(_html(app), title) == [
        ["BBB · EPS", "Largest · 53.00%", "DDD · 54.95%", "DDD · 49.02%", "Above → within", "+2.00%"],
        ["BBB · P/E", "Top two · 72.00%", f"{tied} · 71.43%", f"{tied} · 72.22%", "Within → above", "−10.00%"]]
    assert app.session_state.data == data
    app.number_input[2].set_value(0.).run()
    assert not app.exception and title not in _html(app)
    assert app.number_input[3].value == 1.


def test_break_even_uses_only_the_pe_changes_and_never_overwrites_eps_or_positions(basket):
    data = deepcopy(basket)
    data["profile"] = replace(data["profile"], confirmed=True)
    app = _open(data)
    _fill(app)
    html = _break_even_html(app)
    assert all(v in html for v in ("$205.00", "+$5.00", "+2.50%", "−2.44%"))
    assert "Provisional" not in html and "$204.10" in _html(app)
    app.number_input[0].set_value(-20.).run()
    assert not app.exception and _break_even_html(app) == html and "$204.10" not in _html(app)
    assert app.number_input[0].value == -20. and app.session_state.data == data
    _fill(app, moves=((0., 0.),) * 4)
    flat = _break_even_html(app)
    assert "0.00%" in flat and "−0.00%" not in flat
    app.button[0].click().run()
    assert not _break_even_html(app) and all(w.value is None for w in app.number_input)


def test_break_even_never_rounds_a_small_positive_value_into_a_total_loss():
    from src.holdings_portfolio_valuation import _break_even

    compressed = _effects(10., 1., 1., 0., -9.99999)
    html = _break_even([compressed], True)
    assert "$0.00001" in html and "−100.00%" not in html
    assert "between −100% and −99.99%" in html
    small = _effects(10., 1., 1., 0., .0001)
    html = _break_even([small], True)
    assert "up &lt;0.005%" in html and "down &lt;0.005%" in html


def test_residual_scenario_value_and_positive_multiple_never_display_as_a_wipeout():
    from src.holdings_portfolio_valuation import _flat_price, _output

    compressed = _effects(10., 1., 1., 0., -9.99999)
    for complete in (False, True):
        html = _output({"AAA": compressed, "BBB": compressed}, complete, True, {})
        assert "$0.00001" in html and "$0.00002" in html and "0.00001×" in html
        assert "−100.00%" not in html and "−100.00 pp" not in html
        assert ("between −100% and −99.99%" in html) == complete
    assert "Flat price at 0.00001×" in _flat_price(10., 1., -9.99999)
    micro = _output({"AAA": _effects(1000, 1, 1, 0, .005)}, True, True, {})
    assert "+$0.005" in micro and "up &lt;0.005 pp" in micro


def test_contributions_use_starting_total_and_reconcile_with_the_price_return(basket):
    app = _open(basket)
    _fill(app)
    html = _html(app)
    # Starting total 200. Changes of -0.30, -4.80, 0 and 9.20 sum to +4.10.
    assert "Impact" in html
    assert "−0.15 pp" in html and "−2.40 pp" in html and "+4.60 pp" in html and "+2.05 pp" in html
    _fill(app, moves=((-25., 10.), (0., 0.), (0., 0.), (0., 0.)))
    assert "0.00%" in _html(app) and "+2.05 pp" not in _html(app)
    assert "−$7.50" in _html(app) and "+$7.50" in _html(app)


@pytest.mark.parametrize("damage", ("issuer", "stale", "split unknown", "split pending", "newer positions",
                                    "different dates", "price source", "missing currency", "protected"))
def test_unsupported_stock_evidence_blocks_every_input(basket, damage):
    data = deepcopy(basket)
    p = data["profile"].positions[0]
    check = data["checks"][p.identity]
    if damage == "issuer":
        data["issuers"] = (replace(data["issuers"][0], sec_cik="0000004567"), *data["issuers"][1:])
    elif damage == "stale":
        data["today"] += timedelta(days=9)
    elif damage == "split unknown":
        del check["last_split"]
    elif damage == "split pending":
        check["split_review_date"] = CLOSE
    elif damage == "newer positions":
        data["profile"] = replace(data["profile"], as_of="2026-10-31")
    elif damage == "different dates":
        check.update(close_date="2026-10-29", closes=[("2026-10-29", 30)])
    elif damage == "price source":
        check["price_url"] = price_source_url("BBB")
    elif damage == "missing currency":
        del check["currency"]
    else:
        data["profile_key"] = "default"
    app = _open(data)
    assert not app.number_input and "Portfolio scenario" not in _html(app)


@pytest.mark.parametrize("damage", ("no latest", "changed issuer", "conflict", "amended", "missing filing",
                                    "failed check", "wrong close", "wrong source", "legacy split", "split",
                                    "period gap", "quote day", "incomplete"))
def test_no_older_or_unrelated_evidence_can_supply_a_multiple(basket, damage):
    data = deepcopy(basket)
    issuer = data["issuers"][0]
    key = (issuer.ticker, issuer.sec_cik)
    check, saves = data["checks"][key], data["history"][key]
    inventory = data["inventories"][key]
    context = deepcopy(saves[0]["context"])
    peers = context["peer_read_through"]
    subject = peers["subject"]
    if damage == "no latest":
        peers["status"] = "not_requested"
    elif damage == "changed issuer":
        context["sec_cik"] = "0000003333"
    elif damage == "conflict":
        subject.update(price=31., multiple=31.)
        peers["premium_fraction"] = 31. / peers["peer_median"] - 1
        context["price_context"]["close"] = 31.
        saves.append(_snapshot(context))
        context = saves[0]["context"]
    elif damage == "amended":
        old = inventory["latest"]["annual"]
        amended = dict(old, form="10-K/A", filed="2026-04-01", accession="0000007001-26-000081",
                       accepted_at="2026-04-01T12:00:00Z", amendment=True,
                       source_url="https://www.sec.gov/Archives/edgar/data/7001/000000700126000081/annual.htm")
        inventory["periods"]["annual"].append(amended)
        inventory["latest"]["annual"] = amended
        inventory = reseal_inventory(inventory)
    elif damage == "missing filing":
        inventory = None
    elif damage == "failed check":
        check["filing_status"] = "unavailable"
    elif damage == "wrong close":
        check.update(close=31, closes=[(CLOSE, 31)])
    elif damage == "wrong source":
        peers["subject_source_context"]["annual_versions"][0]["source_ref"] = "https://example.org/other"
    elif damage == "legacy split":
        del subject["last_split"]
    elif damage == "split":
        subject["last_split"] = "2026-02-02"
    elif damage == "period gap":
        subject["price_history_first_date"] = "2026-01-02"
    elif damage == "quote day":
        peers["subject_source_context"]["close_date_observation"]["quote_day"] = "2026-10-29"
    saves.insert(0, _snapshot(context))
    subject, reason = _eligible(issuer, saves, check, inventory, TODAY, damage == "incomplete")
    assert reason and subject is None


@pytest.mark.parametrize("eps,pe", [(-100., 1.), (0., -30.), (0., -31.), (float("nan"), 1.), (0., 1e30)])
def test_invalid_inputs_never_supply_a_scenario(eps, pe):
    with pytest.raises(ValueError):
        _effects(30., 1., 1., eps, pe)


def test_disclosed_split_inside_both_price_histories_must_agree(basket):
    data = deepcopy(basket)
    p = data["profile"].positions[0]
    check = data["checks"][p.identity]
    context = data["history"][p.identity][0]["context"]
    context["peer_read_through"]["subject"]["last_split"] = "2025-11-28"
    data["history"][p.identity] = [_snapshot(context)]
    check["closes"].insert(0, ("2025-11-03", 29))
    app = _open(data)
    assert len(app.number_input) == 6
    assert any("AAA" in c.value and "split" in c.value for c in app.caption)
    check["closes"].pop(0)
    assert len(_open(data).number_input) == 8


def test_duplicate_split_conflict_holds_only_one_issuer_in_sensitivity(basket):
    data = deepcopy(basket)
    key = data["profile"].positions[0].identity
    saves = data["history"][key]
    duplicate = deepcopy(saves[0]["context"])
    duplicate["peer_read_through"]["subject"]["last_split"] = "2026-01-02"
    saves.append(_snapshot(duplicate))
    app = _open(data)
    assert len(app.number_input) == 6
    assert any("AAA" in c.value and "split" in c.value for c in app.caption)


def test_same_annual_filing_with_inconsistent_eps_is_held_even_across_different_closes(basket):
    data = deepcopy(basket)
    issuer, position = data["issuers"][0], data["profile"].positions[0]
    key = position.identity
    saves = data["history"][key]
    context = deepcopy(saves[0]["context"])
    peers = context["peer_read_through"]
    day = "2026-10-29"
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date=day, price_history_last_date=day)
    context["price_context"].update(last_price_date=day, close=25.)
    peers["subject_source_context"]["close_date_observation"].update(quote_day=day, close_day=day)
    for eps in (1., 2.):
        peers["subject"].update(price=25., eps=eps, multiple=25. / eps)
        peers["premium_fraction"] = 25. / eps / peers["peer_median"] - 1
        subject, reason = _eligible(issuer, [*saves, _snapshot(context)], data["checks"][key],
                                    data["inventories"][key], TODAY, False)
        if eps == 1:
            assert subject and not reason
        else:
            assert not subject and "annual earnings" in reason


def test_changed_snapshot_or_sheet_resets_every_assumption(basket):
    app = _open(basket)
    for field in ("history", "profile", "coverage"):
        _fill(app)
        data = deepcopy(app.session_state.data)
        key = data["profile"].positions[0].identity
        if field == "history":
            context = data["history"][key][0]["context"]
            data["history"][key] = [_snapshot(dict(context, source_revision="new-verified-source"))]
        elif field == "profile":
            data["profile"] = replace(data["profile"], confirmed=True)
        else:
            data["coverage"][key] = "Comparison incomplete"
        app.session_state["data"] = data
        app.run()
        assert not app.exception and not any(n.value is not None for n in app.number_input)
        assert "Portfolio scenario" not in _html(app)
        assert not _break_even_html(app)


def _monitor_valuation():
    import streamlit as st
    from test_holdings_review_ui import _monitor

    st.session_state["test_open"] = True
    st.session_state["hp-portfolio-valuation"] = True
    _monitor()


def test_monitor_reopens_partial_saved_coverage_and_withdraws_total_on_a_failed_filing_check(
        basket, tmp_path, monkeypatch):
    from datetime import datetime
    from src import holdings_review_ui, personal_filing_check
    from src.holdings_profile import load_position_profile, save_positions
    from src.online_research_context_store import save_research_context
    from src.personal_research_list import add_research_issuer
    from test_personal_research_list import search_session

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return PEER_NOW.astimezone(tz)

    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("Unexpected network access"))
    monkeypatch.setattr(holdings_review_ui, "datetime", Clock)
    checks = deepcopy(basket["checks"])
    for row in checks.values():
        row["filing_success_at"] = PEER_NOW.isoformat()
    monkeypatch.setattr(personal_filing_check, "latest_refresh_status", lambda state, profile: checks)
    holdings = basket["profile"].positions
    for item in holdings:
        tracked = add_research_issuer("local", *item.identity, search_session((*item.identity, False)),
                                      project_root=tmp_path)
    original = save_positions("local", tracked, holdings, project_root=tmp_path, as_of=basket["profile"].as_of)
    from src import holdings_alert_rules
    holdings_alert_rules.save_rules(tmp_path, original.revision, None, {"largest": "50"}, {})

    def save(item):
        save_research_context(basket["history"][item.identity][0]["context"], profile_key="local",
                              ticker=item.ticker, sec_cik=item.sec_cik, project_root=tmp_path)

    for item in holdings[:-1]:
        save(item)
    app = AppTest.from_function(_monitor_valuation, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception
    app.radio(key="hp-section").set_value("Valuation").run()
    assert not app.exception and any("3 of 4 stocks covered · 50.00%" in c.value for c in app.caption)
    save(holdings[-1])
    app.run()
    assert not app.exception and any("4 of 4 stocks covered" in c.value for c in app.caption)
    for item, (growth, turns) in zip(holdings, MOVES, strict=True):
        next(n for n in app.number_input if n.label == f"{item.ticker} EPS change (%)").set_value(growth)
        next(n for n in app.number_input if n.label == f"{item.ticker} P/E change (×)").set_value(turns)
    app.run()
    assert not app.exception and "$204.10" in _html(app)
    assert "DDD · 53.50%" in _html(app) and "Newly above 50.00%" in _html(app)
    assert "Scenario limit crossings" in _html(app) and "Within → above" in _html(app)
    last = checks[holdings[-1].identity]
    last["filing_success_at"] = (PEER_NOW - timedelta(hours=25)).isoformat()
    app.run()
    assert not app.exception and "$204.10" not in _html(app)
    assert "Scenario limit crossings" not in _html(app)
    assert "Scenario concentration" not in _html(app)
    assert any("3 of 4 stocks covered · 50.00%" in c.value for c in app.caption)
    assert any("DDD · " in c.value and "SEC check" in c.value for c in app.caption)
    last["filing_success_at"] = (PEER_NOW + timedelta(seconds=1)).isoformat()
    app.run()
    assert not app.exception and not any(n.label == "DDD EPS change (%)" for n in app.number_input)
    last["filing_success_at"] = PEER_NOW.isoformat()
    app.run()
    assert not app.exception and any("4 of 4 stocks covered" in c.value for c in app.caption)
    assert all(n.value is None for n in app.number_input if n.label.endswith("EPS change (%)"))
    last["filing_status"] = "unavailable"
    app.run()
    assert not app.exception and any("3 of 4 stocks covered · 50.00%" in c.value for c in app.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == original
