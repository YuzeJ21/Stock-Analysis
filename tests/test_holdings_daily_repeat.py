"""Open the precise pre-lock model and reported quarter from Daily, with stale quotes."""
from dataclasses import replace
from datetime import timedelta

from src import holdings_daily_repeat as daily, holdings_intelligence, holdings_review_ui
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_candidate_outcomes import annual
from src.holdings_expectations import Expectation
from src.holdings_guidance import Guidance
from test_holdings_business_review import _widget
from test_holdings_candidate_followthrough import _reported
from test_holdings_candidate_history import _record, FICT, KEY
from test_holdings_daily import _daily
from test_holdings_daily_session import _select
from test_holdings_repeat_scenario import _case_and_outcome, pair as pair, sales_pair as sales_pair
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _setup(tmp_path, portfolio, monkeypatch, sales_pair):
    profile, _, _, _, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    checks = portfolio[1]
    record = replace(_record(lambda f, r: _reported(f, r, (33, 31))), coverage="Checked")
    checks[KEY].update(filing_success_at=stamp, last_split=None, price_status="stale")
    business = annual(FICT, record, checks[KEY], _NOW, {}, profile.revision)
    current = record.inventory["latest"]["annual"]
    base, outcome, *_ = _case_and_outcome(sales_pair)
    model = replace(base, saved="2026-03-25T00:00:00Z", filing=current, inventory=record.inventory,
                    annual=business.periods[-1])
    item = replace(outcome, current=current, growth=(.288,), progress=business.sales)
    tags = (*KEY, "2026-04-01", "2026-06-30", "Revenues")
    lock = Expectation(*tags, "34", "2026-05-08T13:00:00Z", low_usd="30", high_usd="36", review_when="Below",
                       review_usd="31", reason="Private rationale.", alternative="Potential seasonality.")
    guide = Guidance(*tags, "2026-05-03", "30", "35", False, "Fictional disclosure.",
                     "https://example.org/outlook", "2026-05-04T12:00:00Z")
    versions = {KEY: record.saves * 2}
    entries = [lock]
    cutoffs = []

    def saved(key, saves, context, state, revision, *, saved_through):
        cutoffs.append(saved_through)
        return model, ""

    def research(warn, issuers, scope, *, history=None):
        if history is not None:
            history.update(versions)
        return {KEY: record.saves[0]}, {KEY: record.inventory}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    monkeypatch.setattr(daily.forecasts, "expectations", lambda root: (entries, None))
    monkeypatch.setattr(daily.guidance, "saved_guidance", lambda root: ((guide,), None))
    monkeypatch.setattr(daily, "verified_dcf", saved)
    monkeypatch.setattr(daily, "review", lambda *a, **kw: (item, ""))
    context = dict(issuers={KEY: FICT}, inventories={KEY: record.inventory}, checks=checks, coverage={KEY: "Checked"},
                   incomplete=set(), now=_NOW)
    return profile, versions, context, entries, cutoffs


def test_private_cue_is_bound_to_exact_sheet_and_prelock_model_and_disappears_with_a_hold(
        tmp_path, portfolio, monkeypatch, sales_pair):
    profile, versions, context, entries, cutoffs = _setup(tmp_path, portfolio, monkeypatch, sales_pair)

    def cues():
        return daily.discover(profile, tmp_path, versions, context, {}, entries)

    cue, = cues()
    assert cutoffs == [_utc_timestamp(entries[0].saved_at)-timedelta(microseconds=1)]
    assert cue.reading().holdings == ("FICT",)
    assert all(text not in repr(cue.reading()) for text in ("Private rationale", "seasonality", "example.org", "35.00"))
    assert daily.discover(replace(profile, revision="changed"), tmp_path, versions, context, {}, entries)[0] != cue
    entries[0] = replace(entries[0], review_usd="32")
    assert not cues()
    entries[0] = replace(entries[0], review_usd="31")
    context["checks"][KEY]["filing_comparison_incomplete"] = True
    assert not cues() and len(cutoffs) == 3


def test_daily_and_session_recheck_rule_and_expose_the_filings_only_after_opening(
        tmp_path, portfolio, monkeypatch, sales_pair):
    _, _, _, entries, _ = _setup(tmp_path, portfolio, monkeypatch, sales_pair)
    app = _open(tmp_path)
    assert "Nearer a repeat sales shortfall" in _daily(app) and "Private rationale" not in _daily(app)
    label = "FICT · Review unflagged sales for 2026-06-30"
    _widget(app.button, label).click().run()
    assert not app.exception and any("Inside · unflagged" in t.value for t in app.text)
    assert any("Lower path $31.50" in t.value for t in app.text)
    assert len(app.get("link_button")) >= 6
    app.radio(key="hp-section").set_value("Overview").run()
    app.button(key="hp-reading-start").click().run()
    _select(app, label)
    entries[0] = replace(entries[0], review_usd="32")
    _widget(app.button, "Review the sales rule").click().run()
    assert not app.exception and any("rule or filing evidence changed" in w.value for w in app.warning)
    assert all("Lower path" not in t.value for t in app.text)
    app.button(key="hp-reading-back").click().run()
    assert not app.exception and "Nearer a repeat sales shortfall" not in _daily(app)
