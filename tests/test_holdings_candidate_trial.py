"""Research filters are frozen before either issuer reports."""
from dataclasses import replace
from datetime import datetime

from src import holdings_candidate_criteria as store
from src.holdings_candidate_history import matched, series
from src.holdings_candidate_trial import trials
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import _history, _record
from test_holdings_fundamentals import KEY, OTHER, _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _open_shortlist, _research, _shared_filing_setup


def _pairs(modifier):
    return matched(series(KEY, _record(modifier), _NOW),
                   series((OTHER.ticker, OTHER.sec_cik), _record(modifier, OTHER), _NOW))


def test_strict_release_order_keeps_ties_late_rules_and_repeated_annual_comparatives_out():
    last, mid, first = _pairs(_history)
    mid = mid[0], replace(mid[1], accepted="2025-08-05T12:00:00+00:00")
    early = store.Criteria(("0", "", "", ""), "", "2025-05-01T12:00:00Z")
    tied = replace(early, minimums=("5", "", "", ""), saved_at=mid[0].accepted)
    late = replace(tied, saved_at="2025-08-04T00:00:00Z")
    a, b = trials((last, mid, first), (early, tied, late), _NOW)
    assert a.rule == early and a.result == "Still meets"
    assert b.rule is None and "No criteria" in b.result
    overlap = mid[0], replace(mid[1], accepted=last[0].accepted)
    for rows in ((last, overlap), _pairs(None)):
        assert next(trials(rows, (early,), _NOW)).result == "No separate later release"
    assert not list(trials((mid,), (early,), _NOW))


def test_missing_evidence_is_not_a_lapse_but_a_known_miss_is_definitive():
    last, mid, _ = _pairs(_history)
    rule = store.Criteria(("0", "", "", "0"), "25", "2025-01-01T00:00:00Z")
    for gap, result in ((None, "Incomplete evidence"), ("29.99", "Fell below")):
        incomplete = (replace(last[0], values=(gap, None, None, None)), last[1])
        assert next(trials((incomplete, mid), (rule,), _NOW)).result == result


def test_shortlist_replays_the_pre_filing_filter_separately_from_current_criteria(
        tmp_path, portfolio, monkeypatch):
    all_names, _, _, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, all_names.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, holding, candidate, other = (p.identity for p in all_names.positions)

    def candidate_results(facts, filings):
        _history(facts, filings)
        rows = facts["Revenues"]["units"]["USD"]
        rows[1]["val"], rows[2]["val"] = 130, 132

    for key, change in ((holding, _history), (candidate, candidate_results), (other, None)):
        records[key] = _research(key, _context(change), stamp)
        checks[key].update(filing_success_at=stamp, last_split=None, price_status="stale")
    for stamp, minimum in (("2025-04-01", "5"), ("2025-09-01", "0")):
        now = datetime.fromisoformat(stamp+"T00:00:00+00:00")
        monkeypatch.setattr(store, "_now", lambda: now)
        store.save(tmp_path, profile.revision, store.history(tmp_path)[1], (minimum, "", "", ""), "")
    frozen = store.history(tmp_path)
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.multiselect, "Unheld companies to review together").set_value([candidate, other])
    _open_shortlist(app)
    _widget(app.checkbox, "Check my research criteria against a holding").check()
    _open_shortlist(app)
    _widget(app.selectbox, "Holding to use as the reference").select(holding)
    _open_shortlist(app)
    _widget(app.checkbox, "Did the business advantage last?").check()
    _open_shortlist(app)
    title = "Did my earlier criteria hold up at the next filing?"
    assert [r[4:] for r in _table(app, title)] == [
        ["2025-04-01", "Meets → Below", "Fell below", "Meets → Meets"],
        ["2025-04-01", "Below → Meets", "Recovered", "Meets → Meets"]]
    chooser = _widget(app.selectbox, "Review an earlier screen")
    chooser.select(chooser.options[0])
    _open_shortlist(app)
    assert _table(app, "Which business tests held up?") == [
        ["Revenue growth", "+5.00 pp", "+10.00 pp", "+2.00 pp", "Below", "0.00 pp"]]
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
    assert store.history(tmp_path) == frozen
