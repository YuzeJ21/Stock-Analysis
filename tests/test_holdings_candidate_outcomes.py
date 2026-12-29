"""Filing-backed comparison with an unheld company that never had a saved DCF."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_hypothesis_store as store, holdings_research_priority as memory
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_candidate_outcomes import annual, compare
from src.holdings_dcf_outcomes import review
from src.holdings_drivers import _displayed_evidence, _inspection_key
from src.holdings_post_earnings import _filing as current_statement
from src.holdings_priority_interim import original
from src.holdings_profile import PositionProfile, Position
from src.holdings_watchlist_fit import WatchlistResearch
from test_holdings_annual_learning import _change
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import FICT, KEY, _NOW, _filing, _record
from test_holdings_dcf_outcomes import _case
from test_holdings_drivers import _summary
from test_holdings_fundamentals import OTHER, _context
from test_holdings_linked_shortfalls import _idea
from test_holdings_reinvestment import _inspection
from test_holdings_sales_progress import pair as pair, sales_pair as sales_pair
from test_holdings_watchlist_fit import _research


def _candidate(now, revenue=180, income=20):
    def change(facts, filings):
        for name, value in (("Revenues", revenue), ("OperatingIncomeLoss", income)):
            for item in facts[name]["units"]["USD"]:
                if item["end"] == "2025-12-31":
                    item["val"] = value

    save, inv = _research((OTHER.ticker, OTHER.sec_cik), _context(change), now.isoformat())
    return (WatchlistResearch(None, "", (save,), inv, coverage="Checked"),
            dict(filing_status="checked", filing_success_at=inv["observed_at"]))


def test_candidate_needs_no_model_and_second_copy_can_hold_margin_or_the_entire_comparison(sales_pair):
    args = _case(sales_pair)
    now = args[-1]
    record, check = _candidate(now)

    def read(r):
        return annual(OTHER, r, check, now, {}, "test")

    candidate = read(record)
    item, _ = review(*args)
    assert candidate.accepted[0] == candidate.accepted[1]
    assert compare(candidate, item).status == "Both"
    assert compare(replace(candidate, sales=replace(candidate.sales, definition=("us-gaap", "SalesRevenueNet"))),
                   item) is None
    old, new = candidate.periods
    assert compare(replace(candidate, periods=(replace(old, start="2024-01-02"), new)), item) is None
    revised = read(replace(record, saves=record.saves + _candidate(now, income=19)[0].saves))
    assert compare(revised, item).margin_gap is None and revised.sales.growth_pct == 50
    assert read(replace(record, saves=record.saves + _candidate(now, revenue=181)[0].saves)) is None
    assert annual(OTHER, record, check, now+timedelta(days=2), {}, "test") is None
    assert read(replace(record, coverage="Incomplete")) is None
    tied = replace(candidate.sales, current_usd=Decimal("130.56"))
    assert compare(replace(candidate, sales=tied), item).candidate_gap == 0


def _inspected(record, concept, current, prior, **changes):
    key, scope = _inspection_key(FICT, "annual", record.inventory["packet_digest"], "test")
    drivers = _inspection(record.inventory)
    a, b = drivers.rows[0]
    fields = dict(concept=(a.concept[0], concept), unit="USD")
    rows = ((replace(a, value=current, **fields), replace(replace(b, value=prior, **fields), **changes)),)
    return {key: (scope, replace(drivers, rows=rows))}


def test_original_prior_year_is_still_checked_against_the_later_inspected_comparative():
    def original_year(facts, filings):
        accession = "0000001234-25-000051"
        filings.append(_filing("2024-12-31", "2025-03-01", accession, "10-K"))
        for item in facts.values():
            for rows in item["units"].values():
                for row in rows:
                    if row["end"] == "2024-12-31" and row["form"] == "10-K":
                        row.update(filed="2025-03-01", accn=accession, fy=2024)

    record = replace(_record(original_year), coverage="Checked")
    check = dict(filing_status="checked", filing_success_at=record.inventory["observed_at"])

    def read(*args, **kw):
        return annual(FICT, record, check, _NOW, _inspected(record, *args, **kw), "test")

    valid = read("Revenues", 150, 120)
    assert valid.accepted[0] < valid.accepted[1] and valid.sales.growth_pct == 25
    assert read("Revenues", 150, 130) is None
    assert read("Revenues", 150, 130, unit="CAD") == valid
    assert read("Revenues", 150, 130, start="2024-01-02") == valid
    assert read("SalesRevenueNet", 150, 130) == valid
    held = read("OperatingIncomeLoss", 20, -2)
    assert held.sales.growth_pct == 25 and held.sales.current_margin_pct is None


def test_disputed_current_margin_blocks_interim_replay_even_without_prior_income():
    def partial(facts, filings):
        rows = facts["OperatingIncomeLoss"]["units"]["USD"]
        rows[:] = [r for r in rows if r["end"] != "2024-12-31"]

    record = replace(_record(partial), coverage="Checked")
    check = dict(filing_status="checked", filing_success_at=record.inventory["observed_at"])
    period, anchor, issue = current_statement(FICT, record.saves[0], record.inventory, "annual", _NOW)
    basis = memory.basis(KEY, (period, _utc_timestamp(anchor["accepted_at"])))
    assert not issue and basis.values[1] is None and basis.values[3] == "13.33"
    assert original(basis, FICT, record, check, _NOW, {}, "test")
    state = _inspected(record, "OperatingIncomeLoss", 21, -5)
    assert not original(basis, FICT, record, check, _NOW, state, "test")


def _panel():
    import streamlit as st
    from src.holdings_candidate_screen import screen

    data = st.session_state.data
    profile, companies, checks, now, summaries, records = data
    tracked = {(c.ticker, c.sec_cik): (c, None, lambda c=c: records[c.ticker]) for c in companies}
    key = companies[-1].ticker, companies[-1].sec_cik
    screen(st, st.session_state.root, profile, tracked, {key: records[key[0]]}, checks, now, "test", (), summaries)


def test_watchlist_growth_can_clear_a_missed_target_with_less_margin_improvement_and_a_linked_unknown(
        tmp_path, sales_pair, monkeypatch):
    issuer, saves, inv, check, status, now = _case(sales_pair)
    saves[1] = _change(sales_pair, .35)
    held = WatchlistResearch(None, "", tuple(saves), inv, coverage=status)
    candidate, other_check = _candidate(now)
    extra = replace(issuer, ticker="ZZZ", sec_cik="0000002222")
    stocks = tuple(Position(s.ticker, s.sec_cik, 1) for s in (issuer, extra))
    profile = PositionProfile(stocks, "2026-10-29", True, (), "test")
    summaries = {p.identity: _summary("Capital spending grew.") for p in stocks}
    evidence = _displayed_evidence("Infrastructure spending across holdings", summaries, summaries)
    group = _idea(stocks, now-timedelta(days=1), evidence)
    monkeypatch.setattr(store, "load_hypotheses", lambda _: ((group,), None))
    checks = {stocks[0].identity: check, (OTHER.ticker, OTHER.sec_cik): other_check}
    records = {issuer.ticker: held, extra.ticker: WatchlistResearch(None, ""), OTHER.ticker: candidate}
    data = profile, (issuer, extra, OTHER), checks, now, summaries, records
    original = deepcopy(data)
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = data
    app.session_state.root = tmp_path
    app.run()
    _widget(app.checkbox, "Which candidates cleared a sales target my holdings missed?").check().run()
    title = "Candidate sales against the holding’s earlier target"
    rows = _table(app, title)
    assert rows[0] == ["MOCK", "FICT", "2025-12-31", "+28.80%", "−3.80 pp", "+21.20 pp", "−2.22 pp", "Candidate only"]
    assert rows[1][-1] == "Missing evidence" and len(app.get("link_button")) == 4
    _widget(app.checkbox, "Group these annual misses by a shared business assumption").check().run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([group.saved_at]).run()
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    links = "Annual sales hurdles across selected dependencies"
    assert _table(app, links) == [["MOCK", "FICT", "FICT", "ZZZ"]] and app.session_state.data == original
    other_check["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, links) and not app.get("link_button") and _table(app, title)[0][-1] == "Missing evidence"
