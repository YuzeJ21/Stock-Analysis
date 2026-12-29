"""Review only chosen research alternatives, without mutating profiles or original decisions."""
from dataclasses import replace

from src import holdings_research_priority as memory
from src.holdings_priority_inbox import Comparison, _movement
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_changes import _priority
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup


def test_reversal_can_come_from_the_holding_and_an_inconclusive_second_test_stays_unknown():
    old = _priority(("SAMP", "0000009876"), ("FICT", "0000001234"))
    decision = memory.ChallengedPriority(**dict(vars(old), alternative="Margin might be durable.",
        candidate=replace(old.candidate, values=("10.00", None, None, "10.00")), counter_metric="Operating margin"))
    now = replace(decision.candidate, values=("9.00", None, None, None))
    held = replace(decision.holding, values=("8.00", None, None, "10.00"))
    comparison = Comparison(decision, (now, held), "")
    assert comparison.main == "Newly met" and comparison.other == "Missing measure"
    assert _movement(comparison, "Revenue growth")[1:] == (
        "−10.00 pp", "−1.00 pp", "−12.00 pp", "+11.00 pp", "+1.00 pp")
    assert _movement(comparison, "Operating margin")[2:] == ("—",)*4
    assert replace(comparison, current=(decision.candidate, held)).other == "Tied"
    assert replace(comparison, issue="Period changed").main == "Open"


def test_earlier_decisions_open_before_due_with_only_latest_active_pairs(tmp_path, portfolio, monkeypatch):
    whole, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, whole.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, second, candidate, other = (p.identity for p in whole.positions)

    def sales(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 135

    records[candidate] = _research(candidate, _context(sales), stamp)
    checks[candidate].update(filing_success_at=stamp, price_status="stale")
    old = _priority(candidate, first)
    decisions = (old, _priority(other, first), _priority(candidate, second),
                 replace(old, above=False, why="Review the second view.", saved_at="2025-09-05T10:00:00Z"))
    monkeypatch.setattr(memory, "load_priorities", lambda *a: (decisions, None))
    checks[second]["filing_comparison_incomplete"] = True
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate)
    _open_shortlist(app)
    title = "Earlier priorities against new filings"
    assert not _table(app, title)
    _widget(app.checkbox, "Recheck earlier research priorities for my selection").check()
    _open_shortlist(app)
    ready, held = _table(app, title)
    assert ready[:2] == ["SAMP", "FICT"] and ready[4] == "No longer met" and "Early" in ready[-1]
    assert held[0:2] == ["SAMP", "MOCK"] and held[4] == "Open"
    assert _table(app, "What moved the comparison?")[0][-2:] == ["+15.00 pp", "+5.00 pp"]
    _widget(app.button, "Revisit SAMP against FICT").click()
    _open_shortlist(app)
    assert _widget(app.selectbox, "Compare research priority against a holding").value == first
    assert any(decisions[-1].why in t.value for t in app.text)
    checks[first]["filing_comparison_incomplete"] = True
    _open_shortlist(app)
    assert not _table(app, "What moved the comparison?") and all(r[4] == "Open" for r in _table(app, title))
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
