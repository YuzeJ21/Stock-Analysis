"""Keep the annual base fixed and give no forecast credit for changes at or after quarter end."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_daily_repeat as daily, holdings_repeat_versions as versions
from src.company_sec_online_preview import _utc_timestamp
from test_holdings_business_review import _table, _widget
from test_holdings_daily_repeat import KEY, _setup, portfolio as portfolio, sales_pair as sales_pair, pair as pair


def _versions(tmp_path, portfolio, monkeypatch, sales_pair):
    profile, history, context, entries, _ = _setup(tmp_path, portfolio, monkeypatch, sales_pair)
    selected, = daily._reviews(profile, tmp_path, history, context, {}, entries)
    cue, observed, original, item, case = selected
    dates = ["2026-05-08T13:00:00Z", "2026-06-29T23:59:59Z", "2026-06-30T00:00:00Z", "2026-08-03T12:00:00Z"]
    saves = [dict(saved_at=stamp, context=dict(scenario={"status": "calculated"})) for stamp in dates]
    models = {}
    for date, growth in zip(dates, (.2, .04, .10, .03), strict=True):
        terms = dict(case.model["assumptions"], growth_path=[growth])
        models[date] = replace(case, saved=date, model=dict(case.model, assumptions=terms))

    def verified(*args, saved_through):
        stamp = max(d for d in models if _utc_timestamp(d) <= saved_through)
        return models[stamp], ""

    monkeypatch.setattr(versions, "verified_dcf", verified)
    return selected, saves, context, profile.revision, models


def test_scoring_excludes_simultaneous_saves_unverified_models_and_any_post_close_refit(
        tmp_path, portfolio, monkeypatch, sales_pair):
    selected, saves, context, revision, models = _versions(tmp_path, portfolio, monkeypatch, sales_pair)

    def compare(rows):
        return versions.compare(KEY, *selected[1:], rows, context, {}, revision)

    assert compare(saves[:1]) == ((), ())
    rows, issues = compare(saves)
    assert not issues and [r.score for r in rows] == ["Closer", "Unscored", "Unscored"]
    assert [r.nearer for r in rows] == ["Saved", "Repeat", "Saved"]
    assert rows[0].target == 156 and rows[0].quarter == Decimal("31.20")
    assert rows[0].threshold == Decimal("30.62") and rows[0].exposure == "Rule covers"
    stamp = saves[1]["saved_at"]
    models[stamp] = replace(models[stamp], filing=dict(models[stamp].filing, accession="changed"))
    rows, issues = compare(saves)
    assert issues == ("Before quarter end",) and all(r.score == "Unscored" for r in rows)
    models[stamp] = None
    assert compare(saves)[1] == issues
    report = selected[1].result.pairs[0][0]
    assert _utc_timestamp(saves[-1]["saved_at"]) == report.accepted_at
    assert _utc_timestamp(saves[1]["saved_at"]) + timedelta(seconds=1) == _utc_timestamp(saves[2]["saved_at"])


def _panel():
    import streamlit as st
    from src.holdings_repeat_versions import render
    render(st, *st.session_state.data)


def test_model_comparison_keeps_the_original_rule_visible_and_never_scores_a_later_revision(
        tmp_path, portfolio, monkeypatch, sales_pair):
    selected, saves, context, revision, _ = _versions(tmp_path, portfolio, monkeypatch, sales_pair)
    app = AppTest.from_function(_panel, default_timeout=12)
    data = (*selected, saves, context, revision)
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    _widget(app.checkbox, "Compare later models with the one I had at lock").check().run()
    rows = _table(app, versions.TITLE)
    assert rows[0][-2:] == ["Can slip through", "Baseline"]
    assert rows[1][-2:] == ["Rule covers", "Closer"]
    assert [r[-1] for r in rows[2:]] == ["Unscored", "Unscored"]
    assert app.session_state.data == original
