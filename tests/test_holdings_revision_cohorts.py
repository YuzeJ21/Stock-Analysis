"""A later third quarter must not influence an aligned comparison of second quarters."""
from dataclasses import replace
from decimal import Decimal

from src import holdings_revision_cohorts as cohorts, holdings_revision_exposure as moves
from src.company_sec_online_preview import _utc_timestamp
from test_holdings_revision_evidence import (
    KEY, PERIOD, _follow_up, _open, _table, _widget, evidence, revisions, window,
)


def test_align_common_prefix_without_future_sales_and_keep_uncovered_weight(tmp_path, monkeypatch):
    data, _, _ = _follow_up(monkeypatch, [140, 100], peer=[100])
    profile = data[0]
    values = {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(window, "_prices", lambda *a: (values, "2026-11-04"))
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, revisions.OPEN).check().run()
    _widget(app.checkbox, moves.OPEN).check().run()
    _widget(app.checkbox, evidence.OPEN).check().run()
    assert len(_table(app, evidence.TITLE)) == 2
    _widget(app.checkbox, cohorts.OPEN).check().run()
    first, second = _table(app, cohorts.TITLE)
    assert first[0] == "FICT" and first[3] == "$140.00" and first[-1] == cohorts.WORSE
    assert second[0] == "MOCK" and second[3] == "$100.00" and second[-1] == cohorts.BETTER
    assert _table(app, evidence.TITLE)[0][-1] == "Improved against both"
    assert _table(app, cohorts.EXPOSURE) == [["Cut", "MOCK · 25.00%", "FICT · 35.00%", "—"]]
    assert [r[0] for r in _table(app, cohorts.HOLDS)] == ["SAMP", "TEST"]


def test_exclude_late_links_and_models_that_may_have_seen_the_peer_filing(monkeypatch):
    (profile, context, history, entries, _), _, _ = _follow_up(monkeypatch, [100, 150], peer=[100, 140])
    items = window.readings(profile, entries, PERIOD, context, history, {})
    cases = {k: revisions.compare(k, item, history[k], context, {}, profile.revision) for k, item in items.items()}
    trials = {k: evidence.follow(case, items[k]) for k, case in cases.items()}
    members = dict.fromkeys(items)
    all_groups = cohorts.windows(trials, members, cases, items)
    assert len(all_groups) == 2
    both = next(group for w, group in all_groups.items() if len(w[1]) == 2)
    result = both[0][KEY]
    assert result.trial.result[-1] == "Improved against both" and result.status == cohorts.MIXED
    late = items[KEY].entry.saved_at
    assert not cohorts.windows(trials, members | {KEY: _utc_timestamp(late)}, cases, items)
    cutoff = both[-1]
    cases[KEY] = replace(cases[KEY], after=replace(cases[KEY].after, saved=cutoff.isoformat()))
    for measured, held, _ in cohorts.windows(trials, members, cases, items).values():
        assert KEY not in measured and "peer result" in held[KEY]
    other = next(k for k in items if k != KEY)
    changed = replace(items[other], entry=replace(items[other].entry, basis="SalesRevenueNet"))
    assert not cohorts.windows(trials, members, cases, items | {other: changed})
