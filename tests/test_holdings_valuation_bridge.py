"""Attribution requires two independently usable saves and a comparable share basis."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_valuation_history import valuation_comparison
from src.online_filing_context import build_filing_inventory
from src.online_peer_earnings import annual_eps_context
from src.online_research_context_store import _digest, _snapshot
from test_holdings_valuation import _with_references
from test_holdings_valuation_history import TODAY, _panel
from test_online_filing_context import _filing, _profile
from test_online_peer_valuation import sec_receipt


def _inventory(issuer, stamp, rows):
    profile = _profile(rows)
    profile["cik"] = int(issuer.sec_cik)
    receipt = sec_receipt(issuer.sec_cik, "profile", profile)
    receipt["observed_at"] = stamp
    return build_filing_inventory(receipt, ticker=issuer.ticker, expected_cik=issuer.sec_cik,
                                  as_of=datetime.fromisoformat(stamp))


@pytest.fixture
def pair():
    issuer, later = _with_references()
    earlier = deepcopy(later)
    original = dict(_filing("2024-12-31", "2025-02-03", "0000001001-25-000001"), primaryDocument="annual.htm")
    update = dict(_filing("2025-12-31", "2026-02-01", "0000001001-26-000001"), primaryDocument="annual.htm")
    stamp = datetime(2025, 10, 31, 1, tzinfo=timezone.utc).isoformat()
    earlier["observed_at"] = stamp
    earlier["filing_inventory"] = _inventory(issuer, stamp, [original])
    later["filing_inventory"] = _inventory(issuer, later["observed_at"], [update, original])
    old = earlier["filing_inventory"]["latest"]["annual"]
    earlier["filing_coverage"]["current"]["annual"]["anchor"] = old
    earlier["price_context"].update(last_price_date="2025-10-30", close=20., observed_at=stamp)
    peers = earlier["peer_read_through"]
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date="2025-10-30", price_history_first_date="2024-10-31",
                   price_history_last_date="2025-10-30", price_observed_at=stamp, observed_at=stamp,
                   vendor_observed_at=stamp, period_start="2024-01-01", period_end="2024-12-31", filed=old["filed"])
    vendor = dict(accession=old["accession"], filed=old["filed"],
                  source_ref=f"https://finance.yahoo.com/sec-filing/FICT/{old['accession']}_{int(issuer.sec_cik)}")
    peers["subject_source_context"].update(vendor_identity_observation=vendor, profile_observed_at=stamp)
    evidence = peers["subject_source_context"]
    evidence["annual_versions"] = [{k: old[k] for k in ("accession", "form", "period_end", "filed", "accepted_at")}
                                   | {"source_ref": old["source_url"]}]
    evidence["close_date_observation"].update(quote_day="2025-10-30", close_day="2025-10-30")
    peers["subject"].update(accession=old["accession"], filing_ref=old["source_url"], eps=.8,
                            price=20., multiple=25., earnings_context={}, vendor_filing=vendor)
    peers["premium_fraction"] = 0.
    latest = later["peer_read_through"]["subject"]
    latest["price_history_first_date"] = "2025-10-30"
    prior = dict(start="2024-01-01", end="2024-12-31", accn=latest["accession"],
                 filed=latest["filed"], form="10-K", val=.8)
    facts = {"facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [prior]}}}}}
    latest["earnings_context"] = annual_eps_context(facts, latest)
    return issuer, earlier, later


def _saved(context, when=None):
    snapshot = _snapshot(context)
    snapshot["saved_at"] = when or snapshot["observed_at"]
    del snapshot["snapshot_sha256"]
    snapshot["snapshot_sha256"] = _digest(snapshot)
    return snapshot


def _change(pair, inventory=None):
    issuer, earlier, later = pair
    report = valuation_comparison(issuer, _saved(earlier), _saved(later), today=TODAY, inventory=inventory)
    assert report["earlier"]["peer"] and report["latest"]["peer"]
    assert report["pe_change"] is None  # Reserved for price-only changes on the same filing.
    return report["annual_change"]


def _monitor_panel():
    import streamlit as st
    from src.holdings_valuation_monitor import render_valuation_monitor
    from test_holdings_valuation import PEER_NOW

    issuer = st.session_state.issuer
    key = issuer.ticker, issuer.sec_cik
    render_valuation_monitor(st, [issuer], {key: st.session_state.saves}, inventories={key: st.session_state.inventory},
                             coverage={key: st.session_state.status}, today=PEER_NOW.date(), profile_key="local",
                             bands=st.session_state.get("bands"), checks=st.session_state.get("checks"))


def _monitor(pair):
    issuer, earlier, later = pair
    app = AppTest.from_function(_monitor_panel, default_timeout=20)
    app.session_state.issuer = issuer
    app.session_state.saves = [_saved(later), _saved(earlier)]
    app.session_state.inventory = later["filing_inventory"]
    app.session_state.status = "Checked"
    return app


def _annual(app):
    app.run()
    assert not app.exception
    return "".join(n.proto.body for n in app.get("html") if "P/E changes across annual filings" in n.proto.body)


def _quarterly_monitor(*, fault=None):
    from test_holdings_pe_alerts import _save

    issuer, context = _with_references()
    previous = _save(context, 25, day="2026-10-29")
    old = _save(context, 21, day="2026-10-28")
    annual = context["filing_inventory"]["latest"]["annual"]
    year = dict(_filing(annual["period_end"], annual["filed"], annual["accession"]),
                acceptanceDateTime=annual["accepted_at"], primaryDocument=annual["primary_document"])
    q = _filing("2026-09-30", "2026-10-29", "0000001001-26-000042", "10-Q")
    q["acceptanceDateTime"] = "2026-10-29T22:10:00Z"
    if fault == "late save":
        q["acceptanceDateTime"] = "2026-10-29T21:59:00Z"
    if fault == "no later close":
        q.update(filingDate="2026-10-30", acceptanceDateTime="2026-10-30T20:00:00Z")
    stamp = context["observed_at"]
    latest = deepcopy(context)
    latest["filing_inventory"] = _inventory(issuer, stamp, [q, year])
    if fault == "split":
        latest["peer_read_through"]["subject"]["last_split"] = "2026-01-02"
    if fault == "wrong reference":
        latest["peer_read_through"]["subject_source_context"]["close_date_observation"]["quote_day"] = "2026-10-28"
    inventory = latest["filing_inventory"]
    if fault == "amended":
        amendment = _filing("2026-09-30", "2026-10-30", "0000001001-26-000043", "10-Q/A")
        inventory = _inventory(issuer, stamp, [amendment, q, year])
    if fault == "changed EPS":
        previous = _save(context, 25, eps=2, day="2026-10-29")
    app = _monitor((issuer, previous["context"], latest))
    app.session_state.saves.insert(1, _saved(old["context"]))
    app.session_state.inventory = inventory
    if fault == "stale":
        app.session_state.status = "Over 24h old"
    return app


def test_annual_effect_requires_a_timely_save_of_the_selected_close(pair):
    issuer, earlier, later = pair
    accepted = later["filing_inventory"]["latest"]["annual"]["accepted_at"]
    late, timely = _saved(earlier, accepted), _saved(earlier)
    app = _monitor(pair)
    app.session_state.saves[-1] = late
    assert not _annual(app) and app.dataframe[0].value.loc[0, "Annual P/E"] == "30.00×"
    assert any("saved before" in c.value for c in app.caption)
    app.session_state.saves.append(timely)
    assert "+5.00×" in _annual(app)
    # History compares the owner's exact two saves, even if a timely copy exists elsewhere.
    report = valuation_comparison(issuer, late, _saved(later), today=TODAY, saves=[timely])
    assert "saved before" in report["annual_change"].reason and report["annual_change"].total is None
    assert report["earlier"]["peer"] and report["latest"]["peer"]


def test_held_quarter_uses_first_timely_copy_of_nearest_close_only():
    app = _quarterly_monitor()
    prior = app.session_state.saves[-1]["context"]
    app.session_state.saves[-1] = _saved(prior, "2026-10-29T18:10:00-04:00")
    _annual(app)
    assert not any("Annual P/E around 10-Q" in h.proto.body for h in app.get("html"))
    assert app.dataframe[0].value.loc[0, "Change vs prior"] == "+5.00×"
    app.session_state.saves.append(_saved(prior, "2026-10-29T18:09:59-04:00"))
    _annual(app)
    assert any("Annual P/E around 10-Q" in h.proto.body and "+5.00×" in h.proto.body for h in app.get("html"))


def test_quarterly_pe_holds_the_annual_basis_fixed_and_uses_the_nearest_pre_acceptance_save():
    app = _quarterly_monitor()
    assert not _annual(app)
    html = next(n.proto.body for n in app.get("html") if "Annual P/E around 10-Q acceptance" in n.proto.body)
    assert all(text in html for text in ("2026-10-29", "2026-10-30", "25.00×", "30.00×", "+5.00×", "$1.00"))
    assert "21.00×" not in html
    assert any("000000100126000042" in b.proto.url for b in app.get("link_button"))
    assert any("000000100126000001" in b.proto.url for b in app.get("link_button"))
    assert app.dataframe[0].value.loc[0, "Change vs prior"] == "+5.00×"


@pytest.mark.parametrize("kind, index", [("10-Q", 0), ("10-Q", -1), ("10-K", 0), ("10-K", -1)])
def test_duplicate_quote_with_conflicting_split_history_holds_filing_effects(pair, kind, index):
    app = _quarterly_monitor() if kind == "10-Q" else _monitor(pair)
    duplicate = deepcopy(app.session_state.saves[index]["context"])
    subject = duplicate["peer_read_through"]["subject"]
    subject["last_split"] = "2025-12-01" if index == 0 else "2025-01-02"
    app.session_state.saves.append(_snapshot(duplicate))
    assert not _annual(app)
    assert app.dataframe[0].value.loc[0, "Annual P/E"] == "30.00×"
    assert not any("Annual P/E around 10-Q acceptance" in n.proto.body for n in app.get("html"))
    assert ("split" in app.dataframe[0].value.loc[0, "Review"]
            or any("split" in c.value for c in app.caption))


@pytest.mark.parametrize("fault", ["late save", "no later close", "amended", "split", "stale", "wrong reference",
                                   "changed EPS"])
def test_quarterly_pe_does_not_substitute_an_older_pair_or_hide_the_latest_annual_reading(fault):
    app = _quarterly_monitor(fault=fault)
    assert not _annual(app)
    assert app.dataframe[0].value.loc[0, "Annual P/E"] == "30.00×"
    if fault == "split":
        assert app.dataframe[0].value.loc[0, "Change vs prior"] == "—"
    assert not any("Annual P/E around 10-Q acceptance" in n.proto.body for n in app.get("html"))
    assert not app.get("link_button")


def test_first_save_compares_eps_in_one_filing_at_one_fixed_price_and_leaves_actual_change_held(pair):
    original = deepcopy(pair)
    app = _monitor(pair)
    app.session_state.saves = app.session_state.saves[:1]
    assert not _annual(app)
    html = next(n.proto.body for n in app.get("html") if "Annual EPS at one price" in n.proto.body)
    assert all(v in html for v in ("FICT", "2026-10-30", "$30.00", "2024-12-31", "$0.80", "2025-12-31",
                                   "$1.00", "+25.00%", "37.50×", "30.00×", "−7.50×"))
    assert pair[2]["filing_inventory"]["latest"]["annual"]["source_url"] in html
    assert pair[1]["filing_inventory"]["latest"]["annual"]["source_url"] not in html
    assert app.dataframe[0].value.loc[0, "Change vs prior"] == "—"
    assert any("no earlier price" in c.value for c in app.caption)
    app.session_state.status = "Over 24h old"
    assert not _annual(app)
    assert not any("Annual EPS at one price" in n.proto.body for n in app.get("html"))
    assert pair == original


@pytest.mark.parametrize("fault", ["split", "short", "wrong issuer", "period", "gap", "metadata", "growth",
                                   "zero", "prior amendment", "quote", "missing inventory"])
def test_fixed_price_eps_effect_requires_matching_current_filing_and_valid_comparative(pair, fault):
    from src.holdings_valuation_bridge import fixed_price_eps
    from test_online_research_tools import reseal_inventory

    _, _, context = pair
    inventory = deepcopy(context["filing_inventory"])
    anchor = inventory["latest"]["annual"]
    subject = context["peer_read_through"]["subject"]
    proof = subject["earnings_context"]
    points = [(subject, anchor, context)]
    assert fixed_price_eps(points, inventory) is not None
    if fault == "split":
        subject["last_split"] = "2026-01-05"
    elif fault == "short":
        subject["price_history_first_date"] = "2026-01-05"
    elif fault == "wrong issuer":
        context["peer_read_through"]["subject_source_context"]["sec_cik"] = "0000009999"
    elif fault == "period":
        proof["prior_period_start"] = "2024-10-01"
    elif fault == "gap":
        proof["prior_period_end"] = "2024-12-30"
    elif fault == "metadata":
        proof["accession"] = "0000001001-25-000001"
    elif fault == "growth":
        proof["growth_fraction"] = .5
    elif fault == "zero":
        proof["prior_eps"] = 0
    elif fault == "prior amendment":
        old = inventory["periods"]["annual"][0]
        inventory["periods"]["annual"].insert(1, dict(old, amendment=True, form="10-K/A",
                                                     accession="0000001001-26-000089"))
        inventory = reseal_inventory(inventory)
    elif fault == "quote":
        context["price_context"]["close"] += 1
    else:
        inventory = None
    assert fixed_price_eps(points, inventory) is None


def test_two_saves_disagree_on_the_comparative_in_the_same_annual_filing(pair):
    from src.holdings_valuation_bridge import fixed_price_eps

    _, _, context = pair
    inventory = context["filing_inventory"]
    anchor = inventory["latest"]["annual"]
    subject = context["peer_read_through"]["subject"]
    prior = deepcopy(context)
    other = prior["peer_read_through"]["subject"]
    points = [(subject, anchor, context), (other, anchor, prior)]
    assert fixed_price_eps(points, inventory).prior_eps == .8
    other["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    assert fixed_price_eps(points, inventory) is None


def test_annual_change_needs_consistent_comparatives_across_all_saves_of_the_later_filing(pair):
    app = _monitor(pair)
    disputed = deepcopy(pair[2])
    disputed["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    app.session_state.saves.insert(1, _snapshot(disputed))
    assert not _annual(app)
    assert app.dataframe[0].value.loc[0, "Annual P/E"] == "30.00×"
    assert any("prior-year" in c.value for c in app.caption)
    assert not app.get("link_button") and not app.checkbox


@pytest.mark.parametrize("fault", ["comparative", "split", "consistent"])
def test_selecting_a_historical_pair_does_not_bypass_another_save_of_the_same_filing(pair, fault):
    issuer, earlier, later = pair
    other = deepcopy(later)
    subject = other["peer_read_through"]["subject"]
    if fault == "comparative":
        subject["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    elif fault == "split":
        subject["last_split"] = "2025-12-01"
    else:
        subject["earnings_context"] = {}
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.issuer = issuer
    app.session_state.saved = [_saved(later), _saved(earlier), _saved(other)]
    app.run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "25.00×" in text and "30.00×" in text
    assert ("-7.50×" in text) == (fault == "consistent")
    assert any("25.00%" in c.value for c in app.caption) == (fault == "consistent")
    if fault != "consistent":
        assert any(("prior-year" if fault == "comparative" else "split") in c.value for c in app.caption)


def test_monitor_separates_new_filing_effects_from_price_only_ranges(pair):
    original = deepcopy(pair)
    app = _monitor(pair)
    html = _annual(app)
    assert not any("Annual EPS at one price" in n.proto.body for n in app.get("html"))
    assert all(v in html for v in ("2025-10-30", "25.00×", "2026-10-30", "30.00×", "+25.00%",
                                   "+12.50×", "−7.50×", "+5.00×"))
    assert app.dataframe[0].value.loc[0, "Change vs prior"] == "—"
    assert {b.proto.url for b in app.get("link_button")} == {
        context["filing_inventory"]["latest"]["annual"]["source_url"] for context in pair[1:]}
    app.session_state.status = "Over 24h old"
    assert not _annual(app) and any("Over 24h old" in c.value for c in app.caption)
    assert not app.get("link_button") and pair == original


def test_held_monitor_and_selected_saves_recheck_split_since_the_earlier_eps(pair):
    issuer, earlier, later = pair
    identity = issuer.ticker, issuer.sec_cik
    app = _monitor(pair)
    check = {"last_split": "2025-05-01"}
    app.session_state["checks"] = {identity: check}
    assert not _annual(app)
    assert any("split on 2025-05-01" in c.value for c in app.caption)
    assert app.dataframe[0].value.loc[0, "Annual P/E"] == "30.00×"
    check["last_split"] = "2026-02-10"
    assert not _annual(app) and not app.dataframe
    check["last_split"] = "2024-12-31"
    assert "+5.00×" in _annual(app)
    check["last_split"] = "2025-05-01"
    app.session_state["checks"] = {("OTHER", issuer.sec_cik): check}
    assert "+5.00×" in _annual(app)

    history = AppTest.from_function(_panel, default_timeout=15)
    history.session_state.issuer = issuer
    history.session_state.saved = [_saved(later), _saved(earlier)]
    history.session_state.checks = {identity: check}
    history.run()
    assert not history.exception and any("split on 2025-05-01" in c.value for c in history.caption)
    text = " ".join(m.value for m in history.markdown)
    assert "+12.50×" not in text and "25.00×" in text and "30.00×" in text
    # A later event cannot invalidate a historical comparison that predates it.
    check["last_split"] = "2026-11-01"
    history.run()
    assert not history.exception and any("+12.50×" in m.value for m in history.markdown)


def test_held_price_conflicts_check_exact_monitor_values_without_sourcing_a_missing_close(pair):
    from test_holdings_pe_alerts import _inputs
    from test_holdings_valuation import PEER_NOW

    issuer, earlier, latest = pair
    app = _monitor(pair)
    check = _inputs((issuer, latest))["check"]
    key = issuer.ticker, issuer.sec_cik
    app.session_state["checks"] = {key: check}
    original = _annual(app)
    assert "+5.00×" in original
    # The display rounds to 20.00, yet the retained prices disagree.
    check["closes"].insert(0, ("2025-10-30", 20.0000001))
    assert not _annual(app) and app.dataframe[0].value.loc[0, "Annual P/E"] == "30.00×"
    assert any("disagree on 2025-10-30" in c.value for c in app.caption)
    history = valuation_comparison(issuer, _saved(earlier), _saved(latest), today=PEER_NOW.date(),
                                   inventory=latest["filing_inventory"], check=check)
    assert history["annual_change"] is None and "2025-10-30" in history["pe_reason"]
    # A retained checked price can expose a historical disagreement after it expires.
    stale = dict(check, price_status="stale", original_price_status="checked")
    history = valuation_comparison(issuer, _saved(earlier), _saved(latest), today=TODAY,
                                   inventory=latest["filing_inventory"], check=stale)
    assert "2025-10-30" in history["pe_reason"]
    check["currency"] = "CAD"
    assert _annual(app) == original
    check["currency"] = "USD"
    check["closes"][0] = ("2025-10-30", 20.)
    assert _annual(app) == original
    check.update(close=31., closes=[("2026-10-30", 31.)])
    assert not _annual(app) and not app.dataframe
    assert any("disagree on 2026-10-30" in c.value for c in app.caption)


def test_monitor_range_conflicts_leave_independently_verified_quarter_dates_available():
    from test_holdings_pe_alerts import _inputs

    app = _quarterly_monitor()
    issuer = app.session_state.issuer
    check = _inputs((issuer, app.session_state.saves[0]["context"]))["check"]
    app.session_state["checks"] = {(issuer.ticker, issuer.sec_cik): check}
    check["closes"][:0] = [("2026-10-28", 22.), ("2026-10-29", 25.)]

    def has_quarter():
        _annual(app)
        return any("Annual P/E around 10-Q" in h.proto.body for h in app.get("html"))

    assert has_quarter()
    row = app.dataframe[0].value.iloc[0]
    assert row["Earlier P/E"] == row["Change vs prior"] == "—" and "2026-10-28" in row["Review"]
    check["closes"][1] = ("2026-10-29", 24.)
    assert not has_quarter()
    assert "2026-10-29" in app.dataframe[0].value.loc[0, "Review"]
    check["closes"][:2] = [("2026-10-28", 21.), ("2026-10-29", 25.)]
    assert has_quarter() and app.dataframe[0].value.loc[0, "Change vs prior"] == "+5.00×"


def test_split_reported_only_on_an_intervening_close_blocks_annual_attribution(pair):
    from test_holdings_pe_alerts import _save

    app = _monitor(pair)
    middle = deepcopy(pair[2])
    middle["peer_read_through"]["subject"]["last_split"] = "2025-12-01"
    app.session_state.saves.insert(1, _save(middle, 29, day="2026-10-29"))
    assert not _annual(app)
    row = app.dataframe[0].value.iloc[0]
    assert row["Annual P/E"] == "30.00×" and row["Change vs prior"] == "—"
    assert any("split" in c.value and "2026-10-29" in c.value for c in app.caption)


def test_price_change_per_share_uses_the_same_filings_and_disappears_when_the_check_lapses(pair):
    from test_holdings_risk_mix import _weight_rows

    original = deepcopy(pair)
    app = _monitor(pair)

    def hurdle():
        return _weight_rows("".join(n.proto.body for n in app.get("html")), "EPS at the earlier P/E")

    def prices():
        return "".join(n.proto.body for n in app.get("html") if "Price changes across annual filings" in n.proto.body)

    assert _annual(app) and not prices() and not hurdle()
    app.checkbox(key="hp-annual-price-change").check().run()
    assert not app.exception
    html = prices()
    assert all(s in html for s in ("FICT", "2025-10-30", "$20.00", "2026-10-30", "$30.00",
                                   "At prior P/E", "$25.00", "+$10.00"))
    assert html.count("+$5.00") == 2 and pair == original
    assert hurdle() == [["FICT", "+50.00%", "+25.00%", "−25.00 pp", "$1.20", "$1.00", "−$0.20", "Higher"]]
    app.session_state.status = "Over 24h old"
    assert not _annual(app) and not prices() and not hurdle() and not app.checkbox


def test_flat_multiple_eps_uses_raw_ratios_for_falling_prices_equal_multiples_and_small_shortfalls():
    from src.holdings_valuation_monitor import _flat_multiple_row

    # EPS fell less than price, so P/E compressed even with a drop in reported earnings.
    assert _flat_multiple_row("MOCK", dict(price=20, eps=2), dict(price=10, eps=1.5)) == (
        "MOCK", "−50.00%", "−25.00%", "+25.00 pp", "$1.00", "$1.50", "+$0.50", "Lower")
    # A repeating unrounded multiple must not create an apparent shortfall.
    assert _flat_multiple_row("MOCK", dict(price=10, eps=3), dict(price=20, eps=6))[3:] == (
        "0.00 pp", "$6.00", "$6.00", "$0.00", "Unchanged")
    assert _flat_multiple_row("MOCK", dict(price=10, eps=3), dict(price=20, eps=5.99999))[3:] == (
        "down <0.005 pp", "$6.00", "$6.00", "down <$0.005", "Higher")
    assert _flat_multiple_row("MOCK", dict(price=10, eps=3), dict(price=20, eps=6.005))[-2:] == (
        "+$0.005", "Lower")


def test_falling_multiple_can_fully_offset_eps_growth_without_a_price_gain():
    from src.holdings_valuation_monitor import _price_row

    left = dict(price=15, eps=.3, price_date="2025-10-30")
    right = dict(price=15, eps=.45, price_date="2026-10-30")
    row = _price_row("SAMP", left, right)
    assert row[2] == "$22.50" and row[-3:] == ("+$7.50", "−$7.50", "$0.00")
    right.update(price=15.001, eps=.29998)
    assert _price_row("SAMP", left, right)[-3:] == ("down <$0.005", "up <$0.005", "up <$0.005")
    assert _price_row("SAMP", dict(left, eps=9), dict(right, price=10, eps=6))[-2] == "$0.00"


def test_annual_eps_reprices_the_same_saved_levels_only_for_the_matched_issuer(pair):
    issuer, _, _ = pair
    key = issuer.ticker, issuer.sec_cik
    bands = {key: ("20", "32.000001"), (issuer.ticker, "0000009988"): ("17", None)}
    app = _monitor(pair)
    app.session_state.bands = deepcopy(bands)

    def levels():
        return "".join(n.proto.body for n in app.get("html") if "Price equivalents of saved P/E levels" in n.proto.body)

    assert _annual(app)
    assert all(text in levels() for text in ("Below 20×", "$16.00", "$20.00", "+$4.00", "Above 32.000001×",
                                             "$25.6000008", "$32.000001", "+$6.4000002"))
    assert "Below 17×" not in levels() and "Crossed" not in levels()
    assert app.session_state.bands == bands
    app.session_state.status = "Comparison incomplete"
    assert not _annual(app) and not levels()
    app.session_state.status = "Checked"
    app.session_state.bands = {(issuer.ticker, "0000009988"): ("17", None)}
    assert _annual(app) and not levels()


def test_invalid_band_cannot_hide_filing_change_or_supply_a_price(pair):
    issuer, _, _ = pair
    app = _monitor(pair)
    app.session_state.bands = {(issuer.ticker, issuer.sec_cik): ("25", "20")}
    assert _annual(app)
    assert not any("Price equivalents of saved P/E levels" in n.proto.body for n in app.get("html"))


def test_filing_change_uses_nearest_close_not_list_order_and_does_not_skip_failed_pair(pair):
    from src.holdings_valuation_monitor import _point
    from test_holdings_valuation import PEER_NOW

    issuer, earlier, _ = pair
    old = deepcopy(earlier)
    peers = old["peer_read_through"]
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date="2025-10-29", price_history_last_date="2025-10-29")
    old["price_context"]["last_price_date"] = "2025-10-29"
    peers["subject_source_context"]["close_date_observation"].update(quote_day="2025-10-29", close_day="2025-10-29")
    assert _point(issuer, _snapshot(old), PEER_NOW.date())
    app = _monitor(pair)
    app.session_state.saves.insert(1, _snapshot(old))
    assert "2025-10-30" in _annual(app)
    earlier["price_context"]["provider_symbol"] = "FICT-B"
    app.session_state.saves[-1] = _snapshot(earlier)
    assert not _annual(app)
    assert any("share class" in c.value for c in app.caption)


@pytest.mark.parametrize("fault", ["split", "restatement", "old quote conflict", "new quote conflict", "limit"])
def test_monitor_never_uses_an_unverified_or_conflicting_filing_pair(pair, fault):
    _, earlier, later = pair
    if fault == "split":
        later["peer_read_through"]["subject"]["last_split"] = "2025-12-01"
    elif fault == "restatement":
        later["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    app = _monitor(pair)
    if "conflict" in fault:
        context = deepcopy(earlier if fault.startswith("old") else later)
        peers = context["peer_read_through"]
        peers["subject"].update(price=24., multiple=24. / peers["subject"]["eps"])
        peers["premium_fraction"] = peers["subject"]["multiple"] / peers["peer_median"] - 1
        context["price_context"]["close"] = 24.
        app.session_state.saves.append(_snapshot(context))
    if fault == "limit":
        app.session_state.saves = [_snapshot(later)] * 10 + [_snapshot(earlier)]
    assert not _annual(app) and not app.get("link_button")
    if fault in ("split", "restatement", "old quote conflict"):
        assert any("FICT" in c.value and "unavailable" in c.value for c in app.caption)


@pytest.mark.parametrize("location", ["before", "after", "duplicate"])
def test_disagreeing_prices_on_either_date_hold_annual_effects_even_with_the_same_display_price(pair, location):
    issuer, before, after = pair
    disputed = deepcopy(before) if location == "duplicate" else (before if location == "before" else after)
    disputed["price_context"]["close"] += .0000001
    app = _monitor(pair)
    if location == "duplicate":
        app.session_state.saves.append(_snapshot(disputed))
    assert not _annual(app)
    report = valuation_comparison(issuer, _snapshot(before), _snapshot(after), today=TODAY,
                                  saves=app.session_state.saves)
    assert report["earlier"]["peer"] and report["latest"]["peer"]
    assert report["annual_change"] is None and "closing prices" in report["pe_reason"]
    assert disputed["price_context"]["last_price_date"] in report["pe_reason"]


def test_two_effects_reconcile_and_leave_the_saved_observations_untouched(pair):
    untouched = deepcopy(pair)
    change = _change(pair)
    assert change.price_effect == pytest.approx(12.5)
    assert change.earnings_effect == pytest.approx(-7.5)
    assert change.total == pytest.approx(5.)
    assert change.total == pytest.approx(change.price_effect + change.earnings_effect)
    assert change.eps_growth == pytest.approx(.25)
    assert pair == untouched


@pytest.mark.parametrize("problem", ["old save", "coverage gap", "split between closes", "split before first close",
                                     "malformed split", "class", "firm change", "comparative absent",
                                     "comparative restated", "growth changed", "different period", "quote chronology"])
def test_a_gap_never_becomes_a_price_or_earnings_effect(pair, problem):
    _, earlier, later = pair
    left, right = (c["peer_read_through"]["subject"] for c in (earlier, later))
    comparative = right["earnings_context"]
    if problem == "old save":
        del left["last_split"]
    elif problem == "coverage gap":
        right["price_history_first_date"] = "2025-11-02"
    elif problem == "split between closes":
        right["last_split"] = "2025-12-01"
    elif problem == "split before first close":
        left["last_split"] = "2025-01-03"
    elif problem == "malformed split":
        right["last_split"] = ""
    elif problem == "class":
        later["price_context"]["provider_symbol"] = "FICT-B"
    elif problem == "firm change":
        right["identity_basis"] = "unverified"
    elif problem == "comparative absent":
        right.pop("earnings_context")
    elif problem == "comparative restated":
        comparative.update(prior_eps=.5, growth_fraction=1.)
    elif problem == "growth changed":
        comparative["growth_fraction"] = .75
    elif problem == "different period":
        comparative["prior_period_start"] = "2024-01-03"
    elif problem == "quote chronology":
        right["vendor_observed_at"] = "2026-10-29T15:00:00Z"
    change = _change(pair)
    assert change.reason and change.total is change.price_effect is change.earnings_effect is None


@pytest.mark.parametrize("fault", ("SEC profile", "prior filing", "closing day", "quote", "price source", "vendor"))
def test_inconsistent_underlying_references_cannot_support_attribution(pair, fault):
    _, earlier, later = pair
    source = earlier["peer_read_through"]["subject_source_context"]
    current = later["peer_read_through"]["subject_source_context"]
    if fault == "SEC profile":
        source["sec_cik"] = "0000003221"
    elif fault == "prior filing":
        source["annual_versions"] = current["annual_versions"]
    elif fault == "closing day":
        source["close_date_observation"] = current["close_date_observation"]
    elif fault == "quote":
        current["close_date_observation"]["quote_day"] = "2026-10-29"
    elif fault == "price source":
        source["close_date_observation"]["close_source_ref"] = "https://example.org/other"
    else:
        source["vendor_identity_observation"] = current["vendor_identity_observation"]
    change = _change(pair)
    assert change.reason and change.total is None and change.earnings_effect is None


def test_prior_filing_amended_after_the_comparison_is_withheld_even_when_latest_is_unchanged(pair):
    from test_online_research_tools import reseal_inventory

    issuer, _, latest = pair
    inventory = deepcopy(latest["filing_inventory"])
    old = inventory["periods"]["annual"][0]
    amended = dict(old, form="10-K/A", filed="2026-07-01", accepted_at="2026-07-01T12:00:00Z",
                   accession="0000001001-26-000077", amendment=True,
                   source_url=f"https://www.sec.gov/Archives/edgar/data/{int(issuer.sec_cik)}/000000100126000077/annual.htm")
    inventory["periods"]["annual"].insert(1, amended)
    change = _change(pair, reseal_inventory(inventory))
    assert "filing" in change.reason and change.total is None


def test_history_shows_the_exact_inputs_and_keeps_them_when_attribution_is_unavailable(pair):
    issuer, earlier, later = pair
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = issuer
    app.session_state["saved"] = [_saved(later), _saved(earlier)]
    app.run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "+12.50×" in text and "-7.50×" in text and "+5.00×" in text
    assert [b.proto.url for b in app.get("link_button")] == [
        s["peer_read_through"]["subject"]["filing_ref"] for s in (earlier, later)]
    del later["peer_read_through"]["subject"]["last_split"]
    app.session_state["saved"] = [_saved(later), _saved(earlier)]
    app.run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "+12.50×" not in text and "25.00×" in text and "30.00×" in text
    assert "2024-12-31" in text and "2025-12-31" in text and "0.80" in text and "1.00" in text
    assert any("split" in c.value.lower() for c in app.caption)
    assert any("25.00%" in c.value for c in app.caption)


def test_legacy_saves_without_split_history_show_both_prices_but_no_change():
    issuer, later = _with_references()
    del later["peer_read_through"]["subject"]["last_split"]
    earlier = deepcopy(later)
    peers = earlier["peer_read_through"]
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date="2026-10-29", price_history_last_date="2026-10-29")
    earlier["price_context"].update(last_price_date="2026-10-29", close=25.)
    peers["subject"].update(price=25., multiple=25.)
    peers["premium_fraction"] = 0.
    result = valuation_comparison(issuer, _snapshot(earlier), _snapshot(later), today=TODAY)
    assert [result[key]["peer"]["subject"]["price"] for key in ("earlier", "latest")] == [25., 30.]
    assert result["pe_change"] is None and result["annual_change"] is None
    assert "split history" in result["pe_reason"]
