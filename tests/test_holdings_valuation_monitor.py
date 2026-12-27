"""Synthetic, offline checks for the private portfolio valuation monitor."""

from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock

import pytest

from src.holdings_valuation_monitor import _monitor_row, render_valuation_monitor
from src.online_filing_context import validated_filing_inventory
from src.online_research_context_store import _snapshot
from src.personal_research_list import TrackedIssuer
from test_holdings_valuation import FICT, PEER_NOW, _with_references, reseal_inventory

TODAY = PEER_NOW.date()


@pytest.fixture
def sample():
    issuer, context = _with_references()

    def save(day, price, eps=1.):
        source = deepcopy(context)
        close = f"2026-10-{day}"
        peers = source["peer_read_through"]
        for row in (peers["subject"], *peers["peers"]):
            row.update(price_date=close, price_history_last_date=close)
        source["price_context"].update(last_price_date=close, close=price)
        peers["subject"].update(price=price, multiple=price / eps, eps=eps)
        peers["premium_fraction"] = price / eps / peers["peer_median"] - 1
        return _snapshot(source)

    return issuer, save


@pytest.mark.parametrize(("price", "position"), [(18., "Below"), (25., "Within"), (30., "Above")])
def test_prior_range_counts_each_close_once_and_uses_close_order(sample, price, position):
    issuer, save = sample
    history = [save(30, price), save(28, 20.), save(29, 25.), save(29, 25.), save(27, 40., eps=2.)]
    untouched = deepcopy(history)
    row = _monitor_row(issuer, history, today=TODAY, inventory=history[0]["context"]["filing_inventory"])
    assert row["Latest close"] == "2026-10-30" and row["Annual P/E"] == f"{price:.2f}×"
    assert row["Earlier closes"] == "2 · 2026-10-28 to 2026-10-29"
    assert row["Earlier P/E"] == "20.00–25.00×"
    assert row["Change vs prior"] == f"{price - 25:+.2f}×"
    assert row["Review"] == position + " earlier range"
    assert history == untouched


def test_one_earlier_date_is_not_a_range_and_only_ten_saves_are_considered(sample):
    issuer, save = sample
    history = [save(30, 30.)] * 9 + [save(29, 25.), save(28, 20.)]
    row = _monitor_row(issuer, history, today=TODAY, inventory=None)
    assert row["Change vs prior"] == "+5.00×" and row["Review"] == "One earlier close"
    assert row["Earlier closes"] == "2026-10-29"


@pytest.mark.parametrize("conflict", [28, 29, 30])
def test_price_comparison_cannot_cross_a_conflicting_eps_for_the_same_filing(sample, conflict):
    from src.holdings_valuation_history import valuation_comparison

    issuer, save = sample
    latest, earlier = save(30, 30.), save(28, 20.)
    disputed = save(conflict, {28: 20., 29: 25., 30: 30.}[conflict], eps=2.)
    for history in ([latest, disputed, earlier], [latest, earlier, disputed]):
        row = _monitor_row(issuer, history, today=TODAY, inventory=None)
        assert row["Change vs prior"] == row["Earlier P/E"] == row["Earlier closes"] == "—"
        assert "Conflicting" in row["Review"] and f"2026-10-{conflict}" in row["Review"]
        assert row["Annual P/E"] == ("—" if conflict == 30 else "30.00×")
    pair = valuation_comparison(issuer, disputed, latest, today=TODAY)
    assert pair["pe_change"] is None and "EPS" in pair["pe_reason"]


def test_opposite_subcent_moves_in_saved_closes_cannot_supply_a_price_only_direction(sample):
    from src.holdings_valuation_history import valuation_comparison

    issuer, save = sample
    earlier = save(29, 29.9999999)["context"]
    earlier["price_context"]["close"] = 30.0000001
    before, latest = _snapshot(earlier), save(30, 30.)
    row = _monitor_row(issuer, [latest, before, save(28, 27.)], today=TODAY, inventory=None)
    assert row["Annual P/E"] == "30.00×" and "2026-10-29" in row["Review"]
    assert row["Change vs prior"] == row["Earlier P/E"] == row["Earlier closes"] == "—"
    comparison = valuation_comparison(issuer, before, latest, today=TODAY)
    assert comparison["pe_change"] is None and "closing prices" in comparison["pe_reason"]


def test_history_checks_intervening_split_evidence_before_showing_a_price_only_change(sample):
    from src.holdings_valuation_history import valuation_comparison

    issuer, save = sample
    latest, earlier = save(30, 30.), save(28, 20.)
    middle = save(29, 25.)["context"]
    middle["peer_read_through"]["subject"]["last_split"] = "2026-01-02"
    history = [latest, _snapshot(middle), earlier]
    pair = valuation_comparison(issuer, earlier, latest, today=TODAY, saves=history)
    assert pair["pe_change"] is None and "split" in pair["pe_reason"]


@pytest.mark.parametrize("fault", ["post-period split", "missing", "short", "conflicting"])
def test_same_eps_comparisons_recheck_split_evidence_without_falling_back_to_older_prices(sample, fault):
    from src.holdings_valuation_history import valuation_comparison

    issuer, save = sample
    latest, previous, older = save(30, 30.), save(29, 25.), save(28, 20.)
    source = deepcopy(previous["context"])
    subject = source["peer_read_through"]["subject"]
    if fault == "missing":
        del subject["last_split"]
    elif fault == "short":
        subject["price_history_first_date"] = "2026-01-02"
    else:
        subject["last_split"] = "2026-01-02" if fault == "post-period split" else "2025-12-12"
    previous = _snapshot(source)
    row = _monitor_row(issuer, [latest, previous, older], today=TODAY, inventory=None)
    assert row["Annual P/E"] == "30.00×" and "split" in row["Review"]
    assert row["Change vs prior"] == row["Earlier P/E"] == row["Earlier closes"] == "—"
    pair = valuation_comparison(issuer, previous, latest, today=TODAY)
    assert pair["earlier"]["peer"] and pair["latest"]["peer"]
    assert pair["pe_change"] is None and "split" in pair["pe_reason"]


@pytest.mark.parametrize("issue", ["stale", "future", "missing peers", "different CIK", "conflict",
                                   "reversed", "unverified inventory", "amendment"])
def test_never_substitute_an_older_version_for_an_unusable_latest_save(sample, issue):
    issuer, save = sample
    history = [save(30, 30.), save(29, 25.), save(28, 20.)]
    today, inventory = TODAY, None
    if issue == "stale":
        today += timedelta(days=6)
    elif issue == "future":
        today -= timedelta(days=1)
    elif issue == "missing peers":
        history[0] = _snapshot(dict(history[0]["context"], peer_read_through={"status": "not_requested"}))
    elif issue == "different CIK":
        issuer = FICT
    elif issue == "conflict":
        history.append(save(29, 23.))
    elif issue == "reversed":
        history.reverse()
    elif issue == "unverified inventory":
        inventory = {}
    elif issue == "amendment":
        packet = deepcopy(history[0]["context"]["filing_inventory"])
        amendment = dict(packet["latest"]["annual"], form="10-K/A", amendment=True,
                         filed="2026-03-02", accepted_at="2026-03-02T12:00:00Z",
                         accession="0000001001-26-000012",
                         source_url="https://www.sec.gov/Archives/edgar/data/1001/000000100126000012/annual.htm")
        packet["periods"]["annual"].append(amendment)
        packet["latest"]["annual"] = amendment
        inventory = reseal_inventory(packet)
        assert validated_filing_inventory(inventory, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=PEER_NOW)
    row = _monitor_row(issuer, history, today=today, inventory=inventory)
    assert row["Annual P/E"] == row["Change vs prior"] == row["Earlier P/E"] == "—"


def test_render_keeps_uncovered_issuers_visible_and_private(sample):
    issuer, save = sample
    missing = TrackedIssuer("MOCK", "0000000020", "Fictional company", "sec_directory")
    history = {(issuer.ticker, issuer.sec_cik): [save(30, 30.), save(29, 25.)]}
    st = Mock()
    for profile in ("default", "local"):
        render_valuation_monitor(st, (issuer, missing), history, inventories={}, today=TODAY, profile_key=profile)
    st.dataframe.assert_called_once()
    first, second = st.dataframe.call_args.args[0]
    assert first["Annual P/E"] == "30.00×" and second["Annual P/E"] == "—"
    assert second["Company"] == "MOCK" and "Include industry comparisons" in st.caption.call_args.args[0]
