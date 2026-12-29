"""Test a filing revision on subsequently accepted sales alone, including a reversal."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from src import holdings_revision_evidence as evidence
from test_holdings_filing_impact import _open, _table, _widget
from datetime import datetime, timezone

import test_online_research_tools
import test_reported_earnings
from test_holdings_completed_forecasts import _context, _filing, _reports, _research, _capture_dcf, _stamp
from test_holdings_filing_revisions import _revised, KEY, PERIOD, revisions, window


def _follow_up(monkeypatch, values, *, now=None, peer=()):
    data, _ = _revised(monkeypatch)
    profile, context, history, entries, capture = data
    other = profile.positions[1].identity
    if peer:
        capture(other, 117)
        history[other].insert(0, _stamp(_capture_dcf(history[other][0]["context"], .18), "2026-05-04T17:40:00Z"))
    now = now or datetime(2026, 11 if len(values) == 2 else 8, 5, 18, tzinfo=timezone.utc)
    for module in (test_online_research_tools, test_reported_earnings):
        monkeypatch.setattr(module, "NOW", now)

    def facts(raw, filings, amounts=values, first="2026-05-01"):
        _reports(raw, filings)
        for i, value in enumerate((117, *amounts)):
            stamp = (first, "2026-08-03", "2026-11-03")[i]
            end = ("2026-03-31", "2026-06-30", "2026-09-30")[i]
            accession = f"0000001234-26-{19+i:06d}"
            for name, amount in (("Revenues", value), ("OperatingIncomeLoss", 8)):
                rows = raw[name]["units"]["USD"]
                rows.append(dict(rows[0], start=f"2026-0{1+3*i}-01", end=end, accn=accession, filed=stamp,
                                 fy=2026, val=amount))
            filings.append(_filing(end, stamp, accession, "10-Q"))

    latest, checked = _research(KEY, _context(facts), now.isoformat())
    context["now"] = now
    history[KEY].insert(0, latest)
    context["checks"][KEY]["filing_success_at"] = checked["observed_at"]
    context["inventories"][KEY] = checked
    if peer:
        raw = _context(lambda f, i: facts(f, i, peer, "2026-05-04"))
        later, inv = _research(other, raw, now.isoformat())
        history[other].insert(0, later)
        context["checks"][other]["filing_success_at"] = inv["observed_at"]
        context["inventories"][other] = inv
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    case = revisions.compare(KEY, item, history[KEY], context, {}, profile.revision)
    return data, case, item


def test_follow_up_excludes_the_trigger_and_any_result_known_at_the_revision(monkeypatch):
    _, case, item = _follow_up(monkeypatch, [129])
    trial = evidence.follow(case, item)
    assert trial.previous == 350 and trial.result[:2] == (Fraction(12, 35), 129)
    assert trial.result[-1] == "Depends on baseline"
    assert trial.result[3] > 0 > trial.result[4]
    late = replace(case, after=replace(case.after, saved=trial.later[0][0].accepted_at.isoformat()))
    assert not evidence.follow(late, item)
    changed = replace(item, entry=replace(item.entry, usd="9999"))
    assert not evidence.follow(case, changed)
    q, pair = trial.later[0]
    for bad in (replace(pair, previous=0), replace(pair, current=Decimal(130)),
                replace(pair, prior=replace(pair.prior, identity=("OTHER", KEY[1])))):
        locked = replace(case.locked, matched=(*case.locked.matched[:-1], (q, bad)))
        assert not evidence.follow(replace(case, locked=locked), item)


def test_disagreeing_quarters_keep_the_cumulative_score_and_unscored_holdings_visible(tmp_path, monkeypatch):
    data, case, item = _follow_up(monkeypatch, [140, 100])
    trial = evidence.follow(case, item)
    assert trial.result[1:] == (240, Fraction(1863, 7), Fraction(41, 7), Fraction(15, 7), "Improved against both")
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, revisions.OPEN).check().run()
    _widget(app.checkbox, evidence.OPEN).check().run()
    assert _table(app, evidence.TITLE) == [
        ["FICT", "2026-09-30", "+71.43%", "$240.00", "$266.14", "+$5.86", "+$2.14", "Improved against both"]]
    assert _table(app, evidence.EXPOSURE) == [["Portfolio", "FICT", "—", "—", "—", "MOCK, SAMP, TEST"]]
    assert [r[-1] for r in _table(app, evidence.DETAIL)] == ["Worse against both", "Improved against both"]
    assert any("separate quarters disagree" in c.value for c in app.caption)
    assert len([b for b in app.get("link_button") if "FICT · Original 10-Q" in b.label]) == 4
