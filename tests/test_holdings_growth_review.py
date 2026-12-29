"""Revisit confirmed personal EPS requirements on fictional companies only."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_growth_review as growth
from src.holdings_hurdle_store import Hurdle, saved_hurdles
from src.online_research_context_store import _digest, _snapshot
from test_holdings_earnings_hurdle import multi_year as multi_year
from test_holdings_pe_alerts import _save
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_valuation import PEER_NOW
from test_holdings_valuation_bridge import pair as pair


def _dated(snapshot):
    snapshot["saved_at"] = snapshot["observed_at"]
    snapshot.pop("snapshot_sha256")
    snapshot["snapshot_sha256"] = _digest(snapshot)
    return snapshot


@pytest.fixture
def plans(basket, monkeypatch):
    data = deepcopy(basket)
    data.pop("today")
    data["now"] = PEER_NOW
    data["profile"] = replace(data["profile"], confirmed=True)
    records = []
    for n, (key, saves) in enumerate(data["history"].items()):
        _dated(saves[0])
        context = saves[0]["context"]
        check = data["checks"][key]
        check["filing_success_at"] = data["inventories"][key]["observed_at"]
        if n == 3:
            continue
        prior = (25, 22, 10)[n]
        old = _dated(_save(context, prior, context["peer_read_through"]["subject"]["eps"], day="2026-10-29"))
        saves.append(old)
        check["closes"].insert(0, ("2026-10-29", prior))
        records.append(Hurdle(*key, old["snapshot_id"], old["snapshot_sha256"], 3, 0., 15., 30.,
                              (PEER_NOW - timedelta(days=1, minutes=3-n)).isoformat()))
    monkeypatch.setattr(growth, "saved_hurdles", lambda root: (tuple(records), (1,)))
    return data, records


def _panel():
    import streamlit as st
    from src.holdings_growth_review import render_growth_review

    st.session_state["hp-growth-review"] = True
    render_growth_review(st, **st.session_state.data)


def _open(tmp_path, data):
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["data"] = dict(data, project_root=tmp_path)
    app.run()
    assert not app.exception
    return app


def _table(app, name):
    return "".join(w.proto.body for w in app.get("html") if name in w.proto.body)


def _post_panel():
    from functools import partial
    import streamlit as st
    from src.holdings_analytics import analyze_holdings
    from src.holdings_growth_review import compare_saved_growth
    from src.holdings_estimate_exposure import render_estimate_exposure

    params = st.session_state.data
    profile = params["profile"]
    companies = {(i.ticker, i.sec_cik): i for i in params["issuers"]}
    result = analyze_holdings(profile.positions, params["checks"], today=params["now"].date(),
                              positions_as_of=profile.as_of)
    st.session_state.rising = render_estimate_exposure(
        st, companies, st.session_state.estimates, set(st.session_state.estimates),
        profile, result, business_first=st.session_state.hidden, root=params["project_root"],
        summaries=st.session_state.get("summaries"), now=params["now"],
        assessments=st.session_state.get("assessments"),
        anchors=st.session_state.get("anchors"), valuation=partial(compare_saved_growth, state=st.session_state, **params))


@pytest.fixture
def post_valuation(plans, tmp_path):
    from datetime import datetime
    from src.holdings_expectations import ExpectationReview, MatchedEstimate
    from test_holdings_expectations import ENTRY

    data, records = plans
    locked = "2026-10-29T23:00:00+00:00"
    filing = datetime.fromisoformat("2026-10-30T14:00:00+00:00")
    records[:] = [replace(record, saved_at=locked) for record in records]
    first = records[0].identity
    data = dict(data, project_root=tmp_path)
    data.pop("profile_key")
    reviews = {}
    for p in data["profile"].positions:
        entry = replace(ENTRY, ticker=p.ticker, sec_cik=p.sec_cik, start="2026-07-01", end="2026-09-30",
                        saved_at="2026-06-01T02:00:00+00:00", low_usd="8", high_usd="12")
        figures = (MatchedEstimate(entry, Decimal(8)),)
        if p.identity == first:
            figures += (MatchedEstimate(replace(entry, basis="Revenues"), Decimal(13)),)
        reviews[p.identity] = ExpectationReview(entry.end, accepted_at=filing, figures=figures,
                                                source_url=f"https://example.org/{p.ticker}/quarter")
    app = AppTest.from_function(_post_panel, default_timeout=15)
    for name, value in dict(data=data, estimates=reviews, hidden=False).items():
        app.session_state[name] = value
    app.run()
    assert not app.exception
    app.checkbox(key="hp-forecast-exposure").check().run()
    title = "Quarterly results and annual growth requirements"
    assert not _table(app, title)
    app.checkbox(key="hp-forecast-growth").check().run()

    def table():
        assert not app.exception
        return _table(app, title)

    return app, table, records


def test_guidance_follows_the_visible_valuation_and_exact_recording_times(post_valuation, monkeypatch):
    from src import holdings_guidance
    from test_holdings_guidance import _guide
    from test_holdings_risk_mix import _weight_rows

    app, table, plans = post_valuation
    plan = plans[0]
    review = app.session_state.estimates[plan.identity]
    entry = review.figures[1].entry
    first = replace(_guide(), ticker=entry.ticker, sec_cik=entry.sec_cik, start=entry.start, end=entry.end,
                    low="12", high="14", published="2026-05-28", saved_at="2026-05-29T14:00:00Z",
                    source="https://example.org/original")
    change = replace(first, low="15", high="17", published="2026-08-01", saved_at="2026-08-02T00:00:00Z",
                     source="https://example.org/revision")
    withdrawal = replace(first, withdrawn=True, low="", high="", published="2026-09-01",
                         saved_at=plan.saved_at, source="https://example.org/withdrawal")
    reissue = replace(first, low="11", high="15", published="2026-09-22",
                      saved_at=review.accepted_at.isoformat(), source="https://example.org/reissue")
    history = [first, change, withdrawal, reissue]
    reads = []
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: reads.append(True) or (tuple(history), (1,)))
    title = "Revenue guidance when I saved my valuation"

    def rows():
        holdings_guidance._validate(history)
        reads.clear()
        app.run()
        assert not app.exception
        assert len(reads) <= 1
        return _weight_rows(_table(app, title), title)

    def sources():
        return [w.proto.url for w in app.get("link_button") if w.label.startswith("Plan evidence ·")]

    assert not rows() and not reads
    app.checkbox(key="hp-forecast-guidance").check()
    assert rows() == [["AAA", entry.end, "$12.00 to $14.00", "$15.00 to $17.00",
                       "Withdrawn · Retrospective", "$2.00 below", "Higher at both P/Es", "Retrospective"]]
    assert sources() == [first.source, change.source, withdrawal.source]
    original = _table(app, "Revenue vs guidance on file at forecast lock")
    assert "Within range" in original and "15.00" not in original
    assert any("2026-10-29" in c.value and "2026-10-30" in c.value and "AAA" in c.value for c in app.caption)
    history[2] = replace(withdrawal, saved_at="2026-10-29T22:59:59.999999Z")
    assert rows()[0][3:6] == ["Withdrawn · Retrospective", "Withdrawn · Retrospective", "—"]
    history[1:] = [replace(change, saved_at="2026-09-30T00:00:00Z")]
    assert rows()[0][3:6] == ["$15.00 to $17.00 · Retrospective"] * 2 + ["—"]
    assert _table(app, "Revenue vs guidance on file at forecast lock") == original
    history[:] = [replace(change, start="2026-07-02")]
    assert not rows() and not sources()
    history[:] = [first, change]
    assert rows()[0][5] == "$2.00 below"
    app.session_state.hidden = True
    assert not rows() and not sources() and not table()
    app.session_state.hidden = False
    app.run()
    app.checkbox(key="hp-forecast-growth").check()
    assert rows()
    plans.append(replace(plan, saved_at=review.accepted_at.isoformat()))
    assert not rows() and not sources() and "AAA" not in table()


def test_guidance_direction_needs_two_moving_bounds_and_uninterrupted_prospective_records():
    from src.holdings_plan_guidance import range_change
    from src.company_sec_online_preview import _utc_timestamp
    from test_holdings_guidance import _guide

    saved = _utc_timestamp("2025-07-20T12:00:00Z")
    first = replace(_guide(), saved_at="2025-07-16T11:00:00Z", low="100", high="115")
    lower = replace(first, low="99.99", high="114.99", published="2025-09-04", saved_at="2025-09-05T09:00:00Z")
    withdrawn = replace(first, low="", high="", withdrawn=True, published="2025-08-12", saved_at="2025-08-13T09:00:00Z")
    assert range_change(first, [lower], saved) == "Both lower"
    assert range_change(first, [replace(lower, high="115.00")], saved) == "Lower floor"
    assert range_change(first, [replace(lower, low="101")], saved) == "Narrower"
    assert range_change(first, [replace(lower, published="2025-07-20")], saved) == "Timing uncertain"
    assert range_change(first, [replace(lower, saved_at="2025-09-30T00:00:00Z")], saved) == "Retrospective"
    assert range_change(first, [withdrawn, lower], saved) == "Reissued"
    assert range_change(first, [withdrawn], saved) == "Withdrawn"
    again = replace(withdrawn, published="2025-09-07", saved_at="2025-09-08T10:00:00Z")
    assert range_change(withdrawn, [lower, again], _utc_timestamp("2025-08-14T00:00:00Z")) == "Withdrawn again"
    assert range_change(first, [replace(lower, low="100.00", high="115.00")], saved) == "Same bounds"
    assert range_change(first, [replace(lower, low="101", high="116")], saved) == "Both higher"
    assert range_change(first, [replace(lower, low="100")], saved) == "Lower ceiling"
    assert range_change(None, [lower], saved) == "No prior range"
    assert range_change(first, [], saved) == "No later record"


def test_plan_guidance_can_precede_the_lock_and_never_imports_a_later_range():
    from src.holdings_plan_guidance import plan_record
    from src.company_sec_online_preview import _utc_timestamp
    from test_holdings_guidance import _guide

    first = replace(_guide(), saved_at="2025-07-15T08:00:00Z")
    last = replace(first, low="116", published="2025-08-01", saved_at="2025-08-01T02:00:00Z")
    accepted = _utc_timestamp("2025-10-21T10:00:00Z")
    versions = (first, last)
    assert plan_record(versions, _utc_timestamp(last.saved_at), accepted) == (first, last)
    assert plan_record(versions, _utc_timestamp(first.saved_at), accepted) == (None, last)
    assert plan_record(versions, accepted, accepted) is None
    assert plan_record((), _utc_timestamp(first.saved_at), accepted) is None


def test_a_forecast_miss_and_a_higher_annual_requirement_need_a_plan_before_the_filing(post_valuation):
    app, table, records = post_valuation
    first = records[0].identity
    reviews = app.session_state.estimates
    filing = reviews[first].accepted_at
    assert all(v in table() for v in ("AAA", "Mixed", "2026-09-30", "2026-10-29", "2026-10-30", "2028-12-31",
                                     "15.00×", "+7.43 pp", "30.00×", "Higher at both"))
    assert "DDD" not in table() and any("DDD" in w.value and "No saved" in w.value for w in app.caption)
    assert "2026-10-30 14:00:00" in table()
    links = [w.proto.url for w in app.get("link_button")]
    assert "https://example.org/AAA/quarter" in links
    assert links.count(app.session_state.data["inventories"][first]["latest"]["annual"]["source_url"]) == 1
    assert any("AAA" in c.value and "15.00%" in c.value and "below" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-ranges").check().run()
    assert "Within" in table() and "Mixed" not in table()
    assert not any("15.00%" in c.value and "below" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-ranges").uncheck().run()
    # The latest version was saved at acceptance. An earlier valid plan cannot replace it.
    records.append(replace(records[0], saved_at=filing.isoformat()))
    app.run()
    assert "AAA" not in table() and any("AAA" in c.value and "before" in c.value for c in app.caption)
    assert not any("AAA" in w.proto.url for w in app.get("link_button"))
    records.pop()
    reviews[first] = replace(reviews[first], accepted_at=filing.replace(hour=20))
    app.run()
    assert "AAA" not in table() and any("AAA" in c.value and "close" in c.value for c in app.caption)
    reviews[first] = replace(reviews[first], accepted_at=filing)
    app.session_state.data["checks"][records[1].identity]["close"] = 50
    app.run()
    assert "AAA" in table() and "BBB" not in table()
    assert not any("15.00%" in c.value for c in app.caption)
    app.session_state.hidden = True
    app.run()
    assert not table() and not any(w.key == "hp-forecast-growth" for w in app.checkbox)


def _shared_plans_panel():
    import streamlit as st
    from src.holdings_analytics import analyze_holdings
    from src.holdings_growth_review import compare_saved_growth, render_link_valuations

    data = st.session_state.data
    owner = data["profile"]
    result = analyze_holdings(owner.positions, data["checks"], today=data["now"].date(), positions_as_of=owner.as_of)

    def lookup(records):
        return compare_saved_growth(**data, acceptances={k: r.statement[1] for k, r in records.items()})

    render_link_valuations(st, st.session_state.records, result, data["now"], "synthetic", lookup)


def test_shared_test_explains_revised_multiples_without_backdating_them(tmp_path, plans):
    from datetime import datetime
    from src.holdings_thesis_filings import FiledTest
    from src.holdings_watchlist_fit import WatchlistResearch

    data, saved = plans
    data.pop("profile_key")
    before = "2026-10-29T23:00:00+00:00"
    accepted = datetime.fromisoformat("2026-10-30T14:00:00+00:00")
    saved[:] = [replace(p, saved_at=before) for p in saved]
    sources = (("2025-09-30", "https://example.org/previous"), ("2026-09-30", "https://example.org/latest"))
    test = FiledTest("revenue", True, Decimal(10), Decimal(11), sources, "a"*64)
    records = {p.identity: WatchlistResearch((None, accepted), "", link_test=replace(test, expected_up=i == 0))
               for i, p in enumerate(saved[:2])}
    app = AppTest.from_function(_shared_plans_panel, default_timeout=15)
    app.session_state.data = dict(data, project_root=tmp_path)
    app.session_state.records = records
    app.run()
    app.checkbox[0].check().run()
    original = "Required EPS growth since saving"
    revised = "Required growth under consecutive valuation plans"
    assert not app.exception and all(t in _table(app, original) for t in ("AAA", "BBB"))
    assert any("AAA · 15.00% of all stock value" in c.value for c in app.caption)
    saved.append(replace(saved[0], low=20., high=40., saved_at="2026-10-31T01:30:00+00:00"))
    app.run()
    assert "AAA" not in _table(app, original) and "BBB" in _table(app, original)
    assert not _table(app, revised)
    assert not any("rose at both exit multiples" in w.value for w in app.caption)
    next(w for w in app.checkbox if w.label == "Compare plans revised after this 10-Q").check().run()
    assert not app.exception and _table(app, revised).count("Rise became a fall") == 2
    assert any("AAA (both cases)" in c.value and "15.00%" in c.value for c in app.caption)
    assert any("AAA" in b.label and "10-K" in b.label for b in app.get("link_button"))
    # A second revision after acceptance disqualifies the pair. Never skip back over it.
    saved.append(replace(saved[-1], low=21., saved_at="2026-10-31T01:35:00+00:00"))
    app.run()
    assert not app.exception and "AAA" not in _table(app, original) and not _table(app, revised)
    assert not any("AAA" in b.label for b in app.get("link_button"))


def test_review_replays_a_revision_across_filing_without_substituting_it_for_a_pre_filing_plan(post_valuation):
    app, table, records = post_valuation
    old = records[0]
    new = replace(old, low=20., high=40., saved_at="2026-10-31T01:30:00+00:00")
    records.append(new)
    key = old.identity
    review = app.session_state.estimates[key]
    title = "Required growth under consecutive valuation plans"
    timing = "Valuation revisions around a checked 10-Q"
    option = "hp-forecast-revisions"
    app.run()
    assert "AAA" not in table() and not _table(app, timing)
    assert not any("AAA" in w.proto.url for w in app.get("link_button"))
    app.checkbox(key=option).check().run()
    assert not app.exception and any("AAA (both cases)" in c.value and "15.00%" in c.value for c in app.caption)
    assert all(v in _table(app, timing) for v in ("AAA", "Mixed", "2026-09-30", "2026-10-29 23:00:00",
                                                  "2026-10-30 14:00:00", "2026-10-31 01:30:00"))
    assert _table(app, title).count("Rise became a fall") == 2
    assert all(v in _table(app, title) for v in ("15.00× → 20.00×", "+18.56%", "+25.99%", "+14.47%"))
    assert any(w.proto.url == review.source_url for w in app.get("link_button"))
    assert "AAA" not in table() and all(k[0] != key for k in app.session_state.rising or ())
    app.checkbox(key="hp-forecast-ranges").check().run()
    assert "Above" in _table(app, timing) and "Mixed" not in _table(app, timing)

    def held():
        app.run()
        assert not app.exception and not _table(app, timing) and not _table(app, title)
        assert not any(w.key == option for w in app.checkbox)
        assert "AAA" not in table() and not any("AAA" in w.proto.url for w in app.get("link_button"))

    for changed in (replace(new, saved_at=review.accepted_at.isoformat()), replace(new, years=4),
                    replace(new, snapshot_sha256="f" * 64)):
        records[-1] = changed
        held()
    records[-1] = new
    records.insert(-1, replace(old, saved_at="2026-10-30T01:00:00+00:00", snapshot_sha256="b" * 64))
    held()
    records[-2] = replace(old, rate=5., saved_at="2026-10-30T15:00:00+00:00")
    held()
    records.pop(-2)
    app.session_state.estimates[key] = replace(review, accepted_at=review.accepted_at.replace(hour=20))
    held()
    app.session_state.estimates[key] = review
    app.session_state.hidden = True
    held()


def test_revenue_miss_reopens_only_the_earlier_plan_range_when_the_revision_removes_a_rise(
        post_valuation, monkeypatch):
    from src import holdings_guidance
    from test_holdings_guidance import _guide
    from test_holdings_risk_mix import _weight_rows

    app, table, records = post_valuation
    old = records[0]
    review = app.session_state.estimates[old.identity]
    entry = review.figures[1].entry
    locked = replace(_guide(), ticker=entry.ticker, sec_cik=entry.sec_cik, start=entry.start, end=entry.end,
                     low="12", high="14", published="2026-05-25", saved_at="2026-05-26T11:00:00Z")
    guide = replace(locked, low="15", high="17", published="2026-08-13", saved_at="2026-08-14T11:00:00Z",
                    source="https://example.org/before-plan")
    backfill = replace(guide, low="8", high="10", published="2026-09-01",
                       saved_at=review.accepted_at.isoformat(), source="https://example.org/after-plan")
    history = [locked, guide, backfill]
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(history), (1,)))
    records.append(replace(old, low=20., high=40., saved_at="2026-10-31T01:30:00+00:00"))
    title = "Revised valuations after a revenue shortfall against earlier guidance"

    def rows():
        holdings_guidance._validate(history)
        app.run()
        assert not app.exception and "AAA" not in table()
        assert not any(k[0] == old.identity for k in app.session_state.rising or ())
        return _weight_rows(_table(app, title), title)

    assert not rows()
    app.checkbox(key="hp-forecast-revisions").check()
    assert not rows()
    app.checkbox(key="hp-forecast-guidance").check()
    assert rows() == [["AAA", entry.end, "$13.00", "Within range", "$15.00 to $17.00", "$2.00 below", "Both P/Es"]]
    assert [b.proto.url for b in app.get("link_button") if b.label.startswith("Before revision ·")] == [guide.source]
    records[-1] = replace(records[-1], high=30.)
    assert rows()[0][-1] == "lower P/E"
    records[-1] = replace(records[-1], low=15.01)
    assert not rows()
    records[-1] = replace(records[-1], low=20.)
    for held in (replace(guide, low="13"), replace(guide, low="", high="", withdrawn=True),
                 replace(guide, saved_at=old.saved_at), replace(guide, saved_at="2026-09-30T00:00:00Z")):
        history[1] = held
        assert not rows()
        assert not any(b.label.startswith("Before revision ·") for b in app.get("link_button"))
    history[1] = guide
    assert rows()
    app.checkbox(key="hp-forecast-revisions").uncheck()
    assert not rows()
    app.checkbox(key="hp-forecast-revisions").check()
    app.session_state.hidden = True
    assert not rows()


def test_post_filing_operating_revisions_respect_release_filter_and_stand_alone(post_valuation):
    from test_holdings_drivers import _summary

    app, table, records = post_valuation
    first = _business_plan(records[0], 10.)
    second = records[1]
    key = first.identity
    records[:] = [first, replace(first, margin_pct=20., saved_at="2026-10-31T01:00:00+00:00")]
    item = _summary("Orders increased.")
    item.update(end=date(2026, 9, 30), released=date(2026, 10, 30))
    item["history"] = [dict(item["history"][-1], end=item["end"])]
    app.session_state.summaries = {key: item}
    review = app.session_state.estimates[key]
    app.session_state.anchors = {key: dict(period_end=review.end, accession=item["accession"], form="10-Q",
                                          accepted_at=review.accepted_at.isoformat())}
    app.run()
    assert not table() and not app.session_state.rising
    app.checkbox(key="hp-forecast-revisions").check().run()
    timing = "Valuation revisions around a checked 10-Q"
    assert "Before · 2026-10-30" in _table(app, timing)
    assert not _table(app, "Required growth under consecutive valuation plans")
    operating = "EPS gaps under consecutive operating plans"
    assert "$1.00 → $2.00" in _table(app, operating)
    assert any("Comparable revisions for 1 of 4" in c.value for c in app.caption)
    assert any(w.proto.url == item["history"][-1]["source"] for w in app.get("link_button"))
    records.insert(1, replace(second, saved_at="2026-10-29T23:01:00+00:00"))
    records.append(replace(second, rate=6., saved_at="2026-10-31T01:30:00+00:00"))
    app.run()
    assert not table() and any("Comparable revisions for 2 of 4" in c.value for c in app.caption)
    assert _table(app, timing).count("AAA") == _table(app, timing).count("BBB") == 1
    assert "BBB" not in _table(app, operating)
    assert "BBB" in _table(app, "Required growth under consecutive valuation plans")
    app.checkbox(key="hp-forecast-before-release").check().run()
    assert not table() and not _table(app, timing) and not _table(app, operating)
    assert not any(w.key == "hp-forecast-revisions" for w in app.checkbox)
    assert not app.session_state.rising


def test_contrasting_reviews_compare_timing_only_with_visible_higher_growth_requirements(post_valuation):
    from types import SimpleNamespace

    app, table, records = post_valuation
    first = records[0].identity
    quarter = app.session_state.estimates[first]
    income, sales = (f.entry for f in quarter.figures)
    app.session_state.assessments = {
        income: SimpleNamespace(outcome_state="supported", reviewed_at="2026-10-30T19:59:59Z"),
        sales: SimpleNamespace(outcome_state="not_supported", reviewed_at="2026-10-30T20:00:00Z"),
    }

    def contrasts():
        app.run()
        assert not app.exception
        return _table(app, "Forecast results and contrasting assessments")

    cue = "Higher required growth with an unsupported assumption"
    body = contrasts()
    assert "Higher at both" in table() and all(v in body for v in (
        "Net income", "Reviewed before close", "Revenue", "Reviewed at or after close", "2026-10-30"))
    assert any(cue in c.value and "AAA" in c.value and "15.00%" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-ranges").check()
    body = contrasts()
    # Income landed at the lower bound. Revenue still exceeded its high estimate.
    assert "Net income" not in body and "Revenue" in body and "Above range" in body
    assert "Reviewed before close" not in body and "Reviewed at or after close" in body
    app.checkbox(key="hp-forecast-ranges").uncheck()
    records[0] = replace(records[0], saved_at=quarter.accepted_at.isoformat())
    body = contrasts()
    assert "AAA" in body and "Reviewed before close" not in body and "at or after close" not in body
    assert not any(cue in c.value for c in app.caption)
    records[0] = replace(records[0], saved_at="2026-10-29T23:00:00+00:00")
    app.session_state.hidden = True
    assert "Revenue" in contrasts() and not table()
    assert not any(cue in c.value or "15.00%" in c.value for c in app.caption)


def test_reopen_revenue_assessment_only_against_the_visible_pre_filing_plan(post_valuation):
    from types import SimpleNamespace
    from test_holdings_risk_mix import _weight_rows

    app, _, records = post_valuation
    first = records[0].identity
    records[0] = _business_plan(records[0], 18.)
    quarter = app.session_state.estimates[first]
    _, revenue = quarter.figures
    note = SimpleNamespace(outcome_state="not_supported", reviewed_at="2026-10-30T20:00:00Z",
                           summary="Discounts drove sales.", learning="Check repeat orders.")
    app.session_state.assessments = {revenue.entry: note}
    title = "Exit assumptions behind the revenue review"

    def read():
        assert not app.exception
        return next(w for w in app.selectbox if w.label == "Read the assumption and next test")

    def rows():
        assert not app.exception
        return _weight_rows(_table(app, title), title)

    app.run()
    read().select_index(0).run()
    assert not rows() and any(note.learning in t.value for t in app.text)
    app.checkbox(key="hp-forecast-operating").check().run()
    assert read().value is None and not rows()
    read().select_index(0).run()
    assert rows() == [
        ["15.00×", "$92.593", "$111.112", "20.000%", "Above → Below"],
        ["30.00×", "$46.297", "$55.556", "10.000%", "Above → Above"]]
    assert any("2028-12-31" in c.value and "2026-10-30" in c.value and "AAA" in c.value for c in app.caption)
    assert any("Which other driver" in t.value for t in app.text)
    # A different margin changes the question, even if both P/E growth changes stayed the same.
    records[0] = replace(records[0], margin_pct=21.)
    app.run()
    assert not rows() and read().value is None
    read().select_index(0).run()
    assert rows()[0][-1] == "Above → Above"
    records[0] = replace(records[0], margin_pct=0.)
    app.run()
    read().select_index(0).run()
    assert rows()[0][1:4] == ["—", "—", "20.000%"]
    assert any("positive earnings margin" in w.value for w in app.caption)
    records[0] = replace(records[0], saved_at=quarter.accepted_at.isoformat())
    app.run()
    assert not rows() and read().value is None
    read().select_index(0).run()
    assert not rows()
    records[0] = replace(records[0], saved_at="2026-10-29T23:00:00+00:00")
    app.run()
    if not app.checkbox(key="hp-forecast-operating").value:
        app.checkbox(key="hp-forecast-operating").check().run()
    read().select_index(0).run()
    assert rows()
    app.session_state.hidden = True
    app.run()
    assert not rows() and read().value is None
    read().select_index(0).run()
    assert not rows() and any(note.learning in t.value for t in app.text)


def test_supported_revenue_shortfall_does_not_generalize_the_plan_to_another_measure(post_valuation):
    from types import SimpleNamespace

    app, _, records = post_valuation
    key = records[0].identity
    records[0] = _business_plan(records[0], 18.)
    quarter = app.session_state.estimates[key]
    note = SimpleNamespace(outcome_state="supported", reviewed_at="2026-10-30T20:00:00Z",
                           summary="Orders shifted.", learning="Check timing.")

    def select(basis):
        figure = quarter.figures[1]
        entry = replace(figure.entry, basis=basis)
        app.session_state.estimates[key] = replace(quarter, figures=(replace(figure, entry=entry, reported=Decimal(7)),))
        app.session_state.assessments = {entry: note}
        app.run()
        if not app.checkbox(key="hp-forecast-operating").value:
            app.checkbox(key="hp-forecast-operating").check().run()
        next(w for w in app.selectbox if w.label == "Read the assumption and next test").select_index(0).run()
        assert not app.exception and any(note.learning in t.value for t in app.text)
        return _table(app, "Exit assumptions behind the revenue review")

    assert select("Revenues") and any("shortfall is temporary" in t.value for t in app.text)
    assert not select("SalesRevenueNet") and not select("NetIncomeLoss")


def test_post_results_can_hold_prices_fixed_only_for_current_comparisons(post_valuation):
    app, table, records = post_valuation
    title = "Annual growth requirements at the saved price"
    assert table() and not _table(app, title)
    app.checkbox(key="hp-forecast-price-test").check().run()
    detail = _table(app, title)
    assert not app.exception and detail.count("AAA") == 2 and "DDD" not in detail
    assert detail.count("Only at latest price") == 2 and "0.00 pp" in detail and "+7.43 pp" in detail
    assert "15.00×" in detail and "30.00×" in detail
    cue = "Higher growth only at the latest price"
    assert any(cue in c.value and "AAA (both cases) · 15.00%" in c.value for c in app.caption)
    first = records[0].identity
    records[0] = replace(records[0], saved_at=app.session_state.estimates[first].accepted_at.isoformat())
    app.run()
    assert "AAA" not in _table(app, title) and "BBB" in _table(app, title)
    assert not any(cue in c.value for c in app.caption)
    app.session_state.hidden = True
    app.run()
    assert not table() and not _table(app, title)
    assert not any(c.key == "hp-forecast-price-test" for c in app.checkbox)


def test_post_earnings_keeps_operating_scenarios_with_the_visible_filings_and_ranges(post_valuation):
    app, table, records = post_valuation
    first = records[0].identity
    records[0] = _business_plan(records[0], 18.)
    records[1] = _business_plan(records[1], -5.)
    title = "Operating plans against saved and current EPS targets"
    prompt = "All compared results were within your ranges"
    app.run()
    assert table() and not _table(app, title)
    app.checkbox(key="hp-forecast-operating").check().run()
    assert "Above → Below" in _table(app, title) and "BBB" in _table(app, title)
    multiples = "Exit P/E required by my operating plans"
    assert "AAA" in _table(app, multiples) and "16.67×" in _table(app, multiples)
    assert not any(prompt in w.value for w in app.caption)
    app.checkbox(key="hp-forecast-ranges").check().run()
    # AAA's income is inside its range, but revenue is above the upper bound.
    assert any(prompt in w.value and "BBB" in w.value and "AAA" not in w.value for w in app.caption)
    review = app.session_state.estimates[first]
    income, revenue = review.figures
    revenue = replace(revenue, entry=replace(revenue.entry, high_usd="13"))
    app.session_state.estimates[first] = replace(review, figures=(income, revenue))
    app.run()
    assert any(prompt in w.value and "AAA, BBB" in w.value for w in app.caption)
    assert any("Below one EPS target · AAA · 15.00%" in w.value for w in app.caption)
    sensitivity = "Operating changes against current EPS targets"
    next(c for c in app.checkbox if c.label.startswith("Test the same operating")).check().run()
    next(w for w in app.number_input if w.label == "Exit sales change (%)").set_value(-50.).run()
    assert "AAA" in _table(app, sensitivity) and "BBB" in _table(app, sensitivity)
    assert any("New EPS shortfall" in w.value and "AAA · 15.00%" in w.value for w in app.caption)
    filing = app.session_state.estimates[first].accepted_at
    records[0] = replace(records[0], saved_at=filing.isoformat())
    app.run()
    assert "AAA" not in table() and "AAA" not in _table(app, title)
    assert "AAA" not in _table(app, multiples) and "BBB" in _table(app, multiples)
    assert "AAA" not in _table(app, "Saved sales, margins and share counts")
    assert not _table(app, sensitivity)
    assert not next(c for c in app.checkbox if c.label.startswith("Test the same operating")).value
    assert any(prompt in w.value and "BBB" in w.value and "AAA" not in w.value for w in app.caption)
    app.session_state.hidden = True
    app.run()
    assert not table() and not _table(app, title) and not _table(app, "Saved sales, margins and share counts")
    assert not _table(app, multiples)
    assert not any(c.label.startswith("Test the same operating") for c in app.checkbox)
    assert not any(prompt in w.value for w in app.caption)


def test_before_release_filter_rechecks_eastern_day_and_never_falls_back_to_acceptance(post_valuation, monkeypatch):
    from test_holdings_drivers import _summary

    app, table, records = post_valuation
    first = records[0].identity
    filing = app.session_state.estimates[first].accepted_at
    records[0] = _business_plan(records[0], 18.)
    records[1] = _business_plan(records[1], -5.)
    title = "Operating plans against saved and current EPS targets"
    item = _summary("Bookings rose.")
    item.update(end=date(2026, 9, 30), released=date(2026, 10, 28))
    item["history"] = [dict(item["history"][-1], end=item["end"])]
    app.session_state["summaries"] = {first: item}
    anchor = dict(period_end="2026-09-30", accession=item["accession"], form="10-Q",
                  accepted_at=filing.isoformat())
    app.session_state["anchors"] = {first: anchor}
    app.run()
    assert "After · 2026-10-28" in table()
    app.checkbox(key="hp-forecast-operating").check().run()
    assert "AAA" in _table(app, title) and "BBB" in _table(app, title)
    identity = first, "2026-09-30", filing, app.session_state.estimates[first].source_url
    assert identity in app.session_state.rising
    app.checkbox(key="hp-forecast-before-release").check().run()
    assert not table() and any("AAA" in c.value and "After" in c.value for c in app.caption)
    assert not _table(app, title)
    assert not app.session_state.rising
    # A transient read failure must not broaden the active comparison on recovery.
    with monkeypatch.context() as failed:
        def unavailable(root):
            raise ValueError("History unavailable")

        failed.setattr(growth, "saved_hurdles", unavailable)
        app.run()
        assert not table() and any("Cannot verify" in c.value for c in app.caption)
        assert not app.session_state.rising
    app.run()
    assert not table() and app.checkbox(key="hp-forecast-before-release").value
    # 02:00 UTC on the 30th still falls on the 29th in New York. No intraday inference.
    records[0] = replace(records[0], saved_at="2026-10-30T02:00:00+00:00")
    item["released"] = date(2026, 10, 29)
    app.run()
    assert not table() and any("AAA" in c.value and "Same day" in c.value for c in app.caption)
    item["released"] = date(2026, 10, 30)
    app.run()
    assert "Before · 2026-10-30" in table() and "BBB" not in table()
    app.checkbox(key="hp-forecast-operating").check().run()
    assert "AAA" in _table(app, title) and "BBB" not in _table(app, title)
    assert set(app.session_state.rising) == {identity}
    assert any(w.proto.url == item["history"][-1]["source"] for w in app.get("link_button"))
    anchor["accession"] = "0000001001-26-999999"
    app.run()
    assert not _table(app, title)
    assert not table() and app.checkbox(key="hp-forecast-before-release").value
    assert not app.session_state.rising
    app.checkbox(key="hp-forecast-before-release").uncheck().run()
    assert "AAA" in table() and "BBB" in table() and "Before · 2026-10-30" not in table()


def test_fridays_close_cannot_keep_a_weekend_exit_open(plans, monkeypatch):
    from src.holdings_earnings_hurdle import _comparison_path, required_earnings

    data, records = plans
    plan = records[0]
    key = plan.identity
    issuer, saves = data["issuers"][0], data["history"][key]
    inventory = data["inventories"][key]
    before = growth._original(plan, issuer, saves, PEER_NOW)
    # Friday quote, Saturday horizon, Sunday review. The original calculation is still replayable.
    end = date(2026, 10, 31)
    args = 30, 1, date(2025, 10, 31), date(2026, 10, 30), 1, 0, 15, 30
    assert required_earnings(*args)[0] == end
    original = (*before[:3], end, before[4])
    monkeypatch.setattr(growth, "_original", lambda *a: original)
    change, reason = growth.compare_growth(issuer, plan, saves, inventory, data["checks"][key],
                                           "Checked", data["profile"].as_of, PEER_NOW)
    assert change is None and "exit date" in reason
    subject = saves[0]["context"]["peer_read_through"]["subject"]
    assert "exact fiscal year" in _comparison_path(issuer, original, saves, inventory, subject, PEER_NOW)[1]
    with pytest.raises(ValueError, match="after today"):
        required_earnings(*args, as_of=end)


def test_reprices_each_saved_exit_and_keeps_missing_weight_in_the_denominator(tmp_path, plans):
    data, records = plans
    original = deepcopy(plans)
    app = _open(tmp_path, data)
    table = _table(app, "Required EPS growth since saving")
    assert all(text in table for text in ("AAA", "BBB", "CCC", "2028-12-31", "15.00×", "30.00×",
                                          "+18.56%", "+25.99%", "+7.43 pp", "−5.90%"))
    weights = _table(app, "Stock weight by change in required EPS growth")
    assert "Higher at both" in weights and "AAA" in weights and "15.00%" in weights
    assert "BBB, CCC" in weights and "35.00%" in weights
    assert "Unavailable" in weights and "DDD" in weights and "50.00%" in weights
    assert any("DDD" in c.value and "No saved" in c.value for c in app.caption)
    assert any(b.proto.url == data["inventories"][records[0].identity]["latest"]["annual"]["source_url"]
               for b in app.get("link_button"))
    assert plans == original


def test_revised_multiples_can_reverse_the_rise_under_the_immediately_previous_plan(tmp_path, plans):
    data, records = plans
    title = "Required growth under consecutive valuation plans"
    first = records[0]
    revised = replace(first, low=20., high=40., saved_at=(PEER_NOW - timedelta(hours=2)).isoformat())
    records.append(revised)
    original = deepcopy(plans)
    app = _open(tmp_path, data)
    assert not _table(app, title)
    app.checkbox(key="hp-growth-revisions").check().run()
    assert not app.exception
    table = _table(app, title)
    assert table.count("Rise became a fall") == 2 and "BBB" not in table
    assert all(s in table for s in ("15.00× → 20.00×", "+18.56%", "+25.99%", "+14.47%", "−4.09 pp",
                                    "30.00× → 40.00×", "−5.90%", "−9.14%", "−3.25 pp"))
    assert "2028-12-31" in " ".join(c.value for c in app.caption if "Earlier plan" in c.value)
    assert plans == original
    # Neither an incompatible horizon nor an unverified intermediate plan can be skipped.
    earlier = replace(first, saved_at=(PEER_NOW - timedelta(hours=3)).isoformat())
    records.insert(-1, replace(earlier, years=4))
    app.run()
    assert not app.exception and not _table(app, title)
    assert any("AAA" in c.value and "different exits" in c.value for c in app.caption)
    records[-2] = replace(earlier, snapshot_sha256="f" * 64)
    app.run()
    assert not app.exception and not _table(app, title)
    assert any("AAA" in c.value and "previous plan" in c.value for c in app.caption)
    assert "AAA" in _table(app, "Required EPS growth since saving")


def test_revisions_removing_growth_increases_count_each_holding_once_against_all_stocks(tmp_path, linked):
    data, records, groups = linked
    # Less time for an assumed price decline raises the earlier requirement even with the same close.
    records[2] = replace(records[2], rate=-5.)
    records.append(replace(records[0], low=20., high=40., saved_at=(PEER_NOW - timedelta(hours=3)).isoformat()))
    records.append(replace(records[2], high=40., saved_at=(PEER_NOW - timedelta(hours=2)).isoformat()))
    app = _open(tmp_path, data)
    app.checkbox(key="hp-growth-revisions").check().run()

    def exposure():
        assert not app.exception
        return next(w.value for w in app.caption if "Rise removed by revised assumptions" in w.value)

    assert "AAA (both cases), CCC (higher P/E)" in exposure() and "30.00% of all stock value" in exposure()
    assert any("Comparable revisions for 2 of 4" in c.value for c in app.caption)
    check = app.session_state.data["checks"][data["profile"].positions[-1].identity]
    check["price_status"] = "stale"
    app.run()
    assert "AAA (both cases)" in exposure() and "stock value" not in exposure()
    check["price_status"] = "checked"
    app.multiselect[0].set_value([groups[1].saved_at]).run()
    assert not any("Rise removed by revised assumptions" in c.value for c in app.caption)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    app.checkbox(key="hp-growth-revisions").check().run()
    assert "15.00% of all stock value" in exposure() and "CCC" not in exposure()
    assert any("Comparable revisions for 1 of 2" in c.value for c in app.caption)


def test_growth_revision_separates_an_offsetting_multiple_from_a_reinforcing_one(tmp_path, plans, monkeypatch):
    data, records = plans
    first = records[0]
    revised = replace(first, rate=7., low=20., high=25., saved_at=(PEER_NOW - timedelta(hours=2)).isoformat())
    records.append(revised)
    app = _open(tmp_path, data)
    app.checkbox(key="hp-growth-revisions").check().run()
    title = "Effects of revising the annual price change and exit multiple"
    table = _table(app, title)
    assert not app.exception and table.count("AAA") == 2
    assert table.count("Offset") == table.count("Reinforce") == 1 and "BBB" not in table
    key = first.identity

    def reprice(record):
        change, issue = growth.compare_growth(data["issuers"][0], record, data["history"][key],
                                              data["inventories"][key], data["checks"][key], "Checked",
                                              data["profile"].as_of, PEER_NOW)
        assert not issue
        return change.updated

    baseline, price_only, both = reprice(first), reprice(replace(first, rate=7.)), reprice(revised)
    for old, step, new in zip(baseline, price_only, both, strict=True):
        for amount in (step[2] - old[2], new[2] - step[2], new[2] - old[2]):
            assert growth.scenario_rate(amount, " pp") in table
    # An unsupported intermediate case must not suppress the verified combined result.
    calculate = growth._at_horizon

    def limit(*args):
        if args[-3:] == (7., 15., 30.):
            raise ValueError
        return calculate(*args)

    monkeypatch.setattr(growth, "_at_horizon", limit)
    app.run()
    assert not app.exception and not _table(app, title)
    assert "AAA" in _table(app, "Required growth under consecutive valuation plans")
    assert any("AAA" in c.value and "combined revision" in c.value for c in app.caption)


def test_assumption_replay_respects_reviewed_links_and_rechecks_the_previous_version(tmp_path, linked):
    data, records, groups = linked
    title = "Required growth under consecutive valuation plans"
    for n in (0, 2):
        records.append(replace(records[n], rate=7., saved_at=(PEER_NOW - timedelta(hours=4-n)).isoformat()))
    app = _open(tmp_path, data)
    app.multiselect[0].set_value([groups[1].saved_at]).run()
    assert not app.exception and not any(c.key == "hp-growth-revisions" for c in app.checkbox)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    app.checkbox(key="hp-growth-revisions").check().run()
    assert not app.exception and "AAA" in _table(app, title) and "CCC" not in _table(app, title)
    assert any("0.00% → +7.00%" in c.value for c in app.caption)
    records[0] = replace(records[0], rate=2.)
    app.run()
    assert not app.exception and not _table(app, title)
    assert not next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).value


def _business_plan(record, margin):
    from src.holdings_hurdle_store import OperatingHurdle

    return OperatingHurdle(**vars(record), revenue_m=100., margin_pct=margin, shares_m=10.)


def _business_prices_panel():
    from datetime import datetime
    from types import SimpleNamespace
    import streamlit as st
    from src.holdings_business_prices import render_business_prices

    data = st.session_state.data
    companies = {}
    for p in data["profile"].positions:
        report = SimpleNamespace(identity=p.identity, period=SimpleNamespace(end="2026-09-30", accession="direct"),
                                 accepted_at=datetime.fromisoformat("2026-10-30T14:00:00+00:00"))
        companies[p.identity] = SimpleNamespace(latest=report, trends=lambda: ("+8.00%", "-1.50 pp", "—"))
    render_business_prices(st, companies, next(iter(companies)), **data)


def test_business_review_reprices_the_original_operating_case_and_keeps_hypotheticals_separate(tmp_path, plans):
    data, records = plans
    data.pop("profile_key")
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    records[:] = [_business_plan(a, 18.), _business_plan(b, 5.), c,
                  replace(a, low=20., high=40., saved_at="2026-10-31T01:30:00Z")]
    original = tuple(records)
    app = AppTest.from_function(_business_prices_panel, default_timeout=15)
    app.session_state.data = dict(data, root=tmp_path)
    app.run()
    assert not app.exception
    title = "Business results and price requirements"
    board = _table(app, title)
    assert all(s in board for s in ("-1.50 pp", "Higher at both P/Es", "0 → 1 of 2", "2 → 2 of 2",
                                    "No operating plan", "No plan saved before SEC acceptance"))
    assert any("50.00% of all stock value" in x.value for x in app.caption)
    assert any("BBB · 20.00% of all stock value" in x.value for x in app.text)
    cases = "Business assumptions against current price"
    current = _table(app, cases)
    assert all(s in current for s in ("15.00×", "$1.80", "20.00%", "10.00%", "Above", "Below"))
    assert "20.00×" not in current and "20.00×" in _table(app, "Required growth under the pre-filing")
    next(w for w in app.number_input if w.label.startswith("Exit diluted")).set_value(20.).run()
    assert not app.exception and _table(app, cases).count("Below") == 2
    assert "$0.90" in _table(app, cases) and "Diluted shares" in _table(app, "Operating changes at saved requirements")
    assert tuple(records) == original and _table(app, title) == board
    records.insert(1, replace(a, saved_at="2026-10-30T12:00:00Z", snapshot_sha256="e"*64))
    app.run()
    assert not app.exception and not _table(app, cases) and "BBB" in _table(app, title)
    assert "original valuation could not be verified" in _table(app, title)


def _shared_event_app(tmp_path, data, monkeypatch):
    from src import holdings_portfolio_tests as journal
    from test_holdings_business_review import _widget

    data.pop("profile_key")
    links = tuple(journal.Link(*p.identity, "Supplier", "Revenue falls YoY.", "2026-07-01", "2026-09-30")
                  for p in data["profile"].positions)
    event = journal.Plan("Supply disruption", "Which margins change?", links,
                         "2026-11-10", "", "2026-08-01T12:00:00Z")
    monkeypatch.setattr(journal, "load_tests", lambda *a: ({journal.reference(event): event}, {}, None))
    app = AppTest.from_function(_business_prices_panel, default_timeout=15)
    app.session_state.data = dict(data, root=tmp_path)
    app.run()
    _widget(app.checkbox, "Stress operating plans with one shared event").check().run()
    return app


def test_same_event_separates_changed_operations_from_relaxed_requirements(tmp_path, plans, monkeypatch):
    from test_holdings_business_review import _widget, _table as rows

    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    first, second = _business_plan(a, 18.), _business_plan(b, 8.)
    records[:] = [first, second, _business_plan(c, 15.),
                  replace(first, margin_pct=26., saved_at="2026-10-31T01:30:00Z"),
                  replace(second, high=40., saved_at="2026-10-31T01:31:00Z"),
                  replace(c, saved_at="2026-10-31T01:32:00Z")]
    original = tuple(records)
    app = _shared_event_app(tmp_path, data, monkeypatch)
    for name, rate in (("AAA", -50.), ("BBB", -25.), ("CCC", 0.)):
        _widget(app.number_input, name+" sales change (%)").set_value(rate)
        _widget(app.number_input, name+" margin change (pp)").set_value(0.)
    app.run()
    title = "Stock value below both EPS requirements"
    option = "Replay the event with my latest post-filing plans"
    assert not rows(app, title)
    _widget(app.checkbox, option).check().run()
    assert rows(app, title) == [["No event", "0.00%", "0.00%", "0.00%", "0.00%"],
                                ["Full event", "35.00%", "20.00%", "15.00%", "0.00%"]]
    assert any("Paired plans · 35.00%" in c.value and "65.00% (CCC, DDD)" in c.value for c in app.caption)
    assert rows(app, "What changed the shortfall?")[-2:] == [
        ["Full event", "AAA", "15.00%", "Left · business inputs alone"],
        ["Full event", "BBB", "20.00%", "Left · requirements alone"]]
    assert len(rows(app, "Full event EPS gaps under both plans")) == 4
    assert tuple(records) == original
    # A newer, incompatible exit must invalidate the comparison rather than selecting a better match.
    records.append(replace(records[3], years=4, saved_at="2026-10-31T01:33:00Z"))
    app.run()
    assert not _widget(app.checkbox, option).value and not rows(app, title)
    _widget(app.checkbox, option).check().run()
    assert any("AAA · Exit dates" in c.value for c in app.caption)
    assert rows(app, title)[1][1:] == ["20.00%", "20.00%", "0.00%", "0.00%"]
    assert rows(app, "Shared event exposure by scenario")[-1][1] == "35.00%"


def test_shared_event_maps_business_assumptions_to_two_earnings_requirements(tmp_path, plans, monkeypatch):
    from test_holdings_business_review import _widget, _table as rows

    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    records[:] = [_business_plan(a, 18.), _business_plan(b, 5.), c]
    app = _shared_event_app(tmp_path, data, monkeypatch)
    exposure = "Shared event exposure by scenario"
    cases = "Exit earnings under the full event"
    assert not rows(app, exposure)
    assert any("No operating inputs" in x.value for x in app.caption)
    _widget(app.number_input, "AAA sales change (%)").set_value(-50.)
    _widget(app.number_input, "AAA margin change (pp)").set_value(0.)
    _widget(app.number_input, "BBB sales change (%)").set_value(0.)
    _widget(app.number_input, "BBB margin change (pp)").set_value(5.).run()
    table = rows(app, exposure)
    assert table[0] == ["0%", "20.00%", "0.00%", "—", "—"]
    assert table[-1] == ["100%", "15.00%", "15.00%", "AAA", "BBB"]
    assert any("Modeled · 35.00%" in x.value and "unmodeled · 65.00%" in x.value for x in app.caption)
    assert len(rows(app, cases)) == 4 and all(row[5] == "$0.90" for row in rows(app, cases) if row[0] == "AAA")
    assert "$1.80" in _table(app, "Business assumptions against current price")
    _widget(app.number_input, "AAA sales change (%)").set_value(-100.).run()
    assert any("positive sales" in w.value for w in app.warning)
    assert rows(app, exposure)[-1][1:3] == ["0.00%", "0.00%"]
    records[1] = replace(records[1], margin_pct=8.)
    app.run()
    assert _widget(app.number_input, "BBB margin change (pp)").value is None and not rows(app, exposure)
    assert records[0].operating == (100., 18., 10.)


def _due_valuation_panel():
    import streamlit as st
    from src.holdings_analytics import analyze_holdings
    from src.holdings_filing_valuation import render_filing_valuation

    data = st.session_state.data
    issuer = data["issuers"][0]
    key = issuer.ticker, issuer.sec_cik
    owner = data["profile"]
    result = analyze_holdings(owner.positions, data["checks"], today=data["now"].date(), positions_as_of=owner.as_of)
    st.session_state.receipt = render_filing_valuation(
        st, issuer, st.session_state.accepted, "synthetic", profile=owner, result=result, history=data["history"],
        now=data["now"], project_root=data["project_root"], inventory=data["inventories"][key],
        check=data["checks"][key], status=data["coverage"][key])


def _due_valuation(tmp_path, data):
    from datetime import datetime

    app = AppTest.from_function(_due_valuation_panel, default_timeout=15)
    app.session_state.data = dict(data, project_root=tmp_path)
    app.session_state.accepted = datetime.fromisoformat("2026-10-30T14:00:00+00:00")
    app.run()
    assert not app.exception and not app.session_state.receipt and not app.get("html")
    app.checkbox[0].check().run()
    assert not app.exception
    return app


def test_filing_valuation_preserves_pre_acceptance_plan_across_multiple_revisions(tmp_path, plans):
    data, records = plans
    original = _business_plan(replace(records[0], saved_at="2026-10-29T23:00:00Z"), 18.)
    middle = replace(original, low=18., margin_pct=21., saved_at="2026-10-30T18:00:00Z")
    latest = replace(original, rate=2., low=20., high=40., margin_pct=23., saved_at="2026-10-31T01:30:00Z")
    records[:] = [original, replace(original, low=16., saved_at="2026-10-30T14:00:00Z"), middle,
                  replace(latest, sec_cik="0000005678"), latest]
    app = _due_valuation(tmp_path, data)
    title = "Required EPS growth since saving"
    revised = "Required growth under the pre-filing and selected later plans"
    initial = _table(app, title)
    assert "15.00×" in initial and "20.00×" not in initial
    assert "15.00× → 20.00×" in _table(app, revised)
    assert "$1.80 → $2.30" in _table(app, "EPS gaps under the pre-filing and selected later plans")
    assert _table(app, "Effects of revising the annual price change and exit multiple")
    assert len(app.selectbox[0].options) == 2
    receipt = app.session_state.receipt
    app.selectbox[0].select_index(0).run()
    assert not app.exception and _table(app, title) == initial and app.session_state.receipt != receipt
    assert "15.00× → 18.00×" in _table(app, revised)
    next(c for c in app.checkbox if c.label.startswith("Separate the earnings")).check().run()
    next(c for c in app.checkbox if c.label.startswith("Compare my operating")).check().run()
    assert not app.exception and _table(app, "Changes in required annual EPS growth")
    assert _table(app, "Operating plans against saved and current EPS targets")
    assert not any("Only the latest saved version" in c.value for c in app.caption)
    records[2] = replace(middle, years=4)
    app.run()
    app.selectbox[0].select_index(0).run()
    assert not app.exception and _table(app, title) == initial and not _table(app, revised)
    assert any("different exits" in c.value for c in app.caption)


def test_filing_valuation_withholds_unverified_or_backdated_plans_and_prices(tmp_path, plans):
    data, records = plans
    prior = replace(records[0], saved_at="2026-10-29T23:00:00Z")
    later = replace(prior, low=20., high=40., saved_at="2026-10-31T01:30:00Z")
    records[:] = [replace(prior, saved_at="2026-10-30T14:00:00Z"), later]
    app = _due_valuation(tmp_path, data)
    assert not app.get("html") and any("before SEC acceptance" in c.value for c in app.caption)
    records.insert(0, prior)
    records.insert(1, replace(prior, saved_at="2026-10-30T12:00:00Z", snapshot_sha256="d"*64))
    app.run()
    assert not app.exception and not app.get("html")
    records.pop(1)
    records[-1] = replace(later, snapshot_sha256="c"*64)
    app.run()
    assert not app.exception and _table(app, "Required EPS growth since saving")
    assert not _table(app, "Required growth under the pre-filing")
    data["checks"][prior.identity]["price_status"] = "stale"
    app.run()
    assert not app.exception and not app.checkbox and not app.get("html") and not app.session_state.receipt
    data["checks"][prior.identity]["price_status"] = "checked"
    app.session_state.accepted = app.session_state.accepted.replace(hour=20)
    app.run()
    assert not app.exception and not app.checkbox and not app.get("html")


def test_operating_only_revisions_replay_both_targets_and_never_skip_an_intervening_plan(tmp_path, plans):
    data, records = plans
    records[0] = _business_plan(records[0], 18.)
    first = records[0]
    revised = replace(first, margin_pct=22., saved_at=(PEER_NOW - timedelta(hours=2)).isoformat())
    records.append(revised)
    original = deepcopy(plans)
    app = _open(tmp_path, data)
    title = "EPS gaps under consecutive operating plans"
    assert not _table(app, title)
    app.checkbox(key="hp-growth-revisions").check().run()
    assert not app.exception
    table = _table(app, title)
    assert all(s in table for s in ("AAA", "$1.80 → $2.20", "$2.00 → $2.00", "−$0.20", "+$0.20",
                                    "Below → Above → Above", "Above → Above → Above"))
    assert any("Moved above target · AAA" in c.value and "15.00%" in c.value for c in app.caption)
    assert not _table(app, "Required growth under consecutive valuation plans")
    assert not any("Rise removed by" in c.value for c in app.caption)
    assert plans == original
    intervening = replace(first, margin_pct=8., saved_at=(PEER_NOW - timedelta(hours=3)).isoformat())
    records.insert(-1, replace(intervening, snapshot_sha256="f" * 64))
    app.run()
    assert not app.exception and not _table(app, title)
    assert any("previous plan" in c.value for c in app.caption)
    records[-2] = intervening
    app.run()
    assert _table(app, title).count("Below → Above → Above") == 2
    assert any("Moved above target · AAA (both cases) · 15.00%" in c.value for c in app.caption)
    records[-1] = replace(revised, margin_pct=19.96)
    app.run()
    assert "Below → Near → Near" in _table(app, title)
    assert not any("AAA (both cases)" in c.value for c in app.caption)
    records[-2] = replace(intervening, margin_pct=22.)
    records[-1] = replace(revised, margin_pct=19.95)
    app.run()
    assert "Above → Below → Below" in _table(app, title) and "−$0.005" in _table(app, title)
    assert any("Moved below target · AAA (lower P/E)" in c.value for c in app.caption)


def test_operating_revisions_show_when_only_changing_the_target_closes_a_gap(tmp_path, plans):
    data, records = plans
    records[0] = _business_plan(records[0], 18.)
    revised = replace(records[0], low=20., saved_at=(PEER_NOW - timedelta(hours=2)).isoformat())
    records.append(revised)
    app = _open(tmp_path, data)
    app.checkbox(key="hp-growth-revisions").check().run()
    title = "EPS gaps under consecutive operating plans"
    assert not app.exception
    assert all(t in _table(app, title) for t in ("$1.80 → $1.80", "$2.00 → $1.50", "Below → Below → Above"))
    assert _table(app, "Required growth under consecutive valuation plans")
    assert any("Only after changing the target · AAA (lower P/E)" in c.value for c in app.caption)
    records[-1] = replace(revised, margin_pct=22., low=12.)
    app.run()
    assert "Below → Above → Below" in _table(app, title)
    assert not any("Moved above target" in c.value or "Only after changing" in c.value for c in app.caption)
    records[-1] = replace(revised, years=4)
    app.run()
    assert not _table(app, title) and any("different exits" in c.value for c in app.caption)


def test_operating_revision_explains_unchanged_eps_and_holds_only_an_invalid_intermediate(tmp_path, plans):
    data, records = plans
    records[0] = _business_plan(records[0], 20.)
    earlier = records[0]
    revised = replace(earlier, revenue_m=120., margin_pct=25., shares_m=15., low=20.,
                      saved_at=(PEER_NOW - timedelta(hours=2)).isoformat())
    records.append(revised)
    app = _open(tmp_path, data)
    app.checkbox(key="hp-growth-revisions").check().run()
    title = "Operating inputs behind the EPS revision"
    assert not app.exception
    steps = _table(app, title)
    assert all(v in steps for v in ("Sales ($M)", "Earnings margin (%)", "Diluted shares (M)",
                                    "+$0.40", "+$0.60", "−$1.00", "$2.40", "$3.00", "$2.00"))
    assert any("AAA" in c.value and "offset exactly" in c.value for c in app.caption)
    records[-1] = replace(revised, shares_m=10.)
    app.run()
    assert "Diluted shares (M)" not in _table(app, title) and "Sales ($M)" in _table(app, title)
    assert not any("offset exactly" in c.value for c in app.caption)
    records[0] = replace(earlier, margin_pct=150.)
    records[-1] = replace(revised, revenue_m=1e20, margin_pct=1., shares_m=1e3)
    app.run()
    assert not app.exception and not _table(app, title)
    assert any("AAA" in c.value and "intermediate" in c.value for c in app.caption)
    assert _table(app, "EPS gaps under consecutive operating plans")
    assert _table(app, "Required growth under consecutive valuation plans")


def test_required_multiple_uses_the_projected_exit_price_and_unrounded_plan_eps():
    from src.holdings_earnings_hurdle import _at_horizon

    _, _, cases = _at_horizon(100, 5, date(2025, 1, 1), date(2027, 1, 1), 2, 10, 17, 32)
    # The $100 close grows to $121. Rounding the modeled EPS to cents first would give a different P/E.
    assert growth._exit_terms(cases, Decimal("6.046")) == ("$121.00", "20.01×")
    assert growth._exit_terms(cases, Decimal("0")) == ("$121.00", "No positive EPS")
    assert growth._exit_terms(cases, Decimal("-3")) == ("$121.00", "No positive EPS")
    assert growth._exit_terms(cases, Decimal(".000001")) == ("$121.00", "Above 1,000,000×")


def test_operating_sensitivity_uses_percentage_points_and_unrounded_diluted_earnings():
    from src.holdings_operating_sensitivity import operating_cases

    changed, (base, sales, margin, shares, together) = operating_cases((100., 22., 10.), (-5., -1., 5.))
    assert changed == (95, 21, Decimal("10.5"))
    assert (base, sales, margin, together) == tuple(map(Decimal, ("2.20", "2.09", "2.10", "1.90")))
    assert round(shares, 8) == Decimal("2.09523810")
    assert operating_cases((100., -5., 10.), (0., 10., -50.))[1][-1] == 1
    assert operating_cases((100., 22., 10.), (-100., -30., 0.))[1][-1] == 0
    for inputs in ((-101., 0., 1.), (1., 2., -100.), (0., float("nan"), 1.), (False, 0., 0.)):
        with pytest.raises(ValueError):
            operating_cases((100., 22., 10.), inputs)


def test_eps_recovery_holds_the_other_two_changed_inputs_fixed_and_rounds_toward_the_target():
    from src.holdings_operating_sensitivity import _recovery_cells

    def solve(sales, margin, shares, required="2"):
        return _recovery_cells(*map(Decimal, (sales, margin, shares, required)))

    assert solve(95, 21, "10.5") == ("$100.000", "22.106%", "+1.106 pp", "9.975")
    assert solve(0, 21, "10.5") == ("$100.000", "—", "—", "—")
    assert solve(100, -3, 10) == ("—", "20.000%", "+23.000 pp", "—")
    assert solve(0, 0, 10) == ("—",) * 4
    assert solve(100, 10, 10, "3")[-1] == "3.333"
    assert solve(1, 1, 1, "500")[-1] == "0.0000200"
    assert solve(100, "1e-20", 10)[:2] == ("Outside range", "20.000%")


def test_combined_changes_expose_a_new_shortfall_and_never_edit_my_operating_plans(tmp_path, plans):
    data, records = plans
    records[0] = _business_plan(records[0], 22.)
    records[1] = _business_plan(records[1], -5.)
    original = deepcopy(records)
    app = _open(tmp_path, data)
    app.checkbox(key="hp-growth-operating").check().run()
    title = "Operating changes against current EPS targets"
    toggle = "Test the same operating changes across holdings"

    def control(group, label):
        return next(w for w in group if w.label == label)

    def table():
        assert not app.exception
        return _table(app, title)

    def crossings():
        return [c.value for c in app.caption if "New EPS shortfall" in c.value]

    assert not table()
    control(app.checkbox, toggle).check().run()
    assert not table()
    revenue, margin, shares = "Exit sales change (%)", "Earnings margin change (pp)", "Diluted shares change (%)"
    for field, amount in ((revenue, -5.), (margin, -1.), (shares, 5.)):
        control(app.number_input, field).set_value(amount)
    app.run()
    body = table()
    assert body.count("AAA") == body.count("BBB") == 2 and "CCC" not in body
    assert any(all(v in r for v in ("AAA", "15.00×", "$2.00", "+$0.20", "+$0.09", "+$0.10", "−$0.10",
                                     "Above → Below", "Only together")) for r in body.split("</tr>"))
    assert any("BBB" in r and "Below → Below" in r for r in body.split("</tr>"))
    recovery = "One change to reach each missed EPS target"
    solutions = _table(app, recovery)
    assert solutions.count("AAA") == 1 and solutions.count("BBB") == 2
    assert any(all(v in r for v in ("AAA", "15.00×", "$100.000", "22.106%", "+1.106 pp", "9.975"))
               for r in solutions.split("</tr>"))
    assert all(r.count("—") == 2 for r in solutions.split("</tr>") if "BBB" in r)
    assert len(crossings()) == 1 and "AAA · 15.00%" in crossings()[0] and "BBB" not in crossings()[0]
    control(app.number_input, margin).set_value(-2.).run()
    assert "Near alone" in table() and "Only together" not in table()
    control(app.number_input, margin).set_value(-1.)
    control(app.number_input, revenue).set_value(-70.).run()
    assert table().count("Above → Below") == 2 and "Only together" not in table()
    assert len(crossings()) == 1 and "AAA · 15.00%" in crossings()[0]
    control(app.number_input, shares).set_value(-100.).run()
    assert not table() and not crossings() and _table(app, "Operating plans against saved and current EPS targets")
    assert not _table(app, recovery)
    control(app.number_input, shares).set_value(0.).run()
    control(app.multiselect, "Operating plans to test").set_value(["AAA"]).run()
    assert not table() and control(app.number_input, revenue).value == 0.
    control(app.number_input, revenue).set_value(-9.1).run()
    assert "Above → Near" in table() and not _table(app, recovery)
    control(app.number_input, revenue).set_value(-70.).run()
    assert "AAA" in table() and "BBB" not in table() and "15.00%" in crossings()[0]
    assert _table(app, recovery).count("AAA") == 2 and "BBB" not in _table(app, recovery)
    app.session_state.data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert "AAA" in table() and "15.00%" not in crossings()[0] and records == original
    records[0] = replace(records[0], margin_pct=20.)
    app.run()
    assert not table() and not crossings() and not control(app.checkbox, toggle).value
    assert not _table(app, recovery)


def test_operating_plans_explain_which_exit_targets_moved_out_of_reach(tmp_path, plans):
    data, records = plans
    original = records[0]
    # AAA's $1.80 plan goes from above $1.67 to below $2 at 15x. BBB's loss misses both.
    records[0] = _business_plan(original, 18.)
    records[1] = _business_plan(records[1], -5.)
    app = _open(tmp_path, data)
    title = "Operating plans against saved and current EPS targets"
    assert not _table(app, title)
    app.checkbox(key="hp-growth-operating").check().run()
    body = _table(app, title)
    assert not app.exception and body.count("AAA") == body.count("BBB") == 2 and "CCC" not in body
    assert any(all(value in row for value in ("AAA", "15.00×", "$1.80", "+$0.13", "−$0.20",
                                               "20.00%", "+2.00 pp", "Above → Below")) for row in body.split("</tr>"))
    assert any(all(value in row for value in ("AAA", "30.00×", "+$0.80", "Above → Above"))
               for row in body.split("</tr>"))
    assert any("Below both EPS targets · BBB · 20.00%" in c.value for c in app.caption)
    assert any("Below one EPS target · AAA · 15.00%" in c.value for c in app.caption)
    assert any("2 of 4" in c.value and "operating plans" in c.value for c in app.caption)
    inputs = _table(app, "Saved sales, margins and share counts")
    assert inputs.count("AAA") == inputs.count("BBB") == 1 and "$100.00" in inputs and "−5.00%" in inputs
    terms = _table(app, "Exit P/E required by my operating plans")
    assert terms.count("AAA") == terms.count("BBB") == 1 and "CCC" not in terms
    assert any(all(x in row for x in ("AAA", "$1.80", "$25.00", "$30.00", "13.89×", "16.67×", "15.00×", "30.00×"))
               for row in terms.split("</tr>"))
    assert any("BBB" in row and "No positive EPS" in row and "16.67×" not in row for row in terms.split("</tr>"))
    app.session_state.data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert _table(app, title) == body
    assert not any("Below both EPS targets · BBB · 20.00%" in c.value for c in app.caption)
    records.append(replace(original, saved_at=(PEER_NOW - timedelta(hours=1)).isoformat()))
    app.run()
    assert "AAA" not in _table(app, title) and "BBB" in _table(app, title)


def test_operating_plan_comparison_honors_linked_scope_and_near_target_boundary(tmp_path, linked):
    data, records, groups = linked
    records[0] = _business_plan(records[0], 19.96)
    records[2] = _business_plan(records[2], 1.)
    app = _open(tmp_path, data)
    title = "Operating plans against saved and current EPS targets"
    app.checkbox(key="hp-growth-operating").check().run()
    assert "Above → Near" in _table(app, title) and "CCC" in _table(app, title)
    terms = "Exit P/E required by my operating plans"
    assert "CCC" in _table(app, terms)
    assert not any("Below one EPS target · AAA" in c.value for c in app.caption)
    app.multiselect[0].set_value([groups[1].saved_at, groups[2].saved_at]).run()
    assert not _table(app, title)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    app.checkbox(key="hp-growth-operating").check().run()
    assert not app.exception and "AAA" in _table(app, title) and "CCC" not in _table(app, title)
    assert "AAA" in _table(app, terms) and "CCC" not in _table(app, terms)
    assert any("1 of 3" in c.value and "operating plans" in c.value for c in app.caption)
    next(c for c in app.checkbox if c.label.startswith("Test the same operating")).check().run()
    plans = next(m for m in app.multiselect if m.label == "Operating plans to test")
    assert plans.options == ["AAA"]
    next(w for w in app.number_input if w.label == "Earnings margin change (pp)").set_value(-1.).run()
    assert "Near → Below" in _table(app, "Operating changes against current EPS targets")
    assert not any("New EPS shortfall" in c.value for c in app.caption)
    assert any("Near to below" in c.value and "AAA · 15.00%" in c.value for c in app.caption)
    records[0] = replace(records[0], margin_pct=19.95)
    app.run()
    assert not _table(app, title)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
    app.checkbox(key="hp-growth-operating").check().run()
    assert "Above → Below" in _table(app, title)
    assert any("Below one EPS target · AAA · 15.00%" in c.value for c in app.caption)


def test_growth_challenges_use_one_weight_per_holding_and_exclude_late_notes(tmp_path, plans, monkeypatch):
    from src import holdings_valuation_memory as memory
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_holdings_valuation_memory import _note, _thesis
    from test_holdings_risk_mix import _weight_rows

    data, records = plans
    journals, loaded = {}, []
    read = memory.load_company_notes

    def load(scope, **kwargs):
        loaded.append((scope.ticker, scope.sec_cik))
        return read(scope, **kwargs)

    monkeypatch.setattr(memory, "load_company_notes", load)
    for i, record in enumerate(records):
        records[i] = replace(record, saved_at=f"2026-10-30T00:0{i}:00Z", rate=-3. if i == 2 else 0.)
        path = notes_paths(CompanyNotesScope("local", *record.identity), project_root=tmp_path).journal
        thesis = _thesis(record.ticker)
        append_journal_entry(path, thesis)
        for n in (1, 2):
            stamp = f"2026-10-30T{'20' if i == 1 else '14'}:0{n}:00Z"
            append_journal_entry(path, _note(thesis, f"note-{n}", stamp, "Private evidence text"))
        journals[record.ticker] = path, thesis, path.read_bytes()
    app = _open(tmp_path, data)

    def rows():
        assert not app.exception
        title = "Open thesis challenges and valuation changes"
        return _weight_rows(_table(app, title), title)

    def summaries():
        return [w.value for w in app.caption if w.value.startswith(("Open challenge and", "Still higher"))]

    assert not loaded and not rows()
    next(w for w in app.checkbox if w.label == "Compare open thesis challenges").check().run()
    assert loaded == [r.identity for r in records]
    assert [r[0] for r in rows()] == ["AAA", "BBB", "CCC"]
    assert "At or after close" in rows()[1] and "2026-10-30 14:02" in " ".join(rows()[2])
    assert "AAA, CCC · 30.00% of all stock value" in summaries()[0]
    assert "CCC · 15.00% of all stock value" in summaries()[1]
    assert not any("Private evidence text" in t.value for t in app.text)
    assert all(path.read_bytes() == raw for path, _, raw in journals.values())
    # Unpriced holdings never shrink the denominator.
    data = app.session_state.data
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert rows() and "AAA, CCC" in summaries()[0] and "%" not in summaries()[0]
    path, thesis, _ = journals["AAA"]
    append_journal_entry(path, replace(thesis, entry_id="new", supersedes_entry_id=thesis.entry_id,
                                       recorded_at="2026-10-30T15:00:00Z"))
    journals["CCC"][0].write_text("unverified journal")
    app.run()
    assert "Thesis revised" in rows()[0] and "Check journal" in rows()[2]
    assert not summaries()


def _valuation_panel():
    from functools import partial
    import streamlit as st
    from src.holdings_earnings_hurdle import render_hurdle
    from src.holdings_growth_review import render_growth_review
    from src.holdings_valuation import render_holdings_valuation

    data = st.session_state.data
    st.session_state["hp-growth-review"] = True
    selection = render_growth_review(st, **data)
    snapshots = {key: items[0] for key, items in data["history"].items()}
    options = {k: data[k] for k in ("history", "inventories", "checks", "coverage", "now", "profile", "project_root")}
    hurdle = partial(render_hurdle, st, **options, selection=selection)
    render_holdings_valuation(st, data["issuers"], snapshots, today=data["now"].date(),
                              inventories=data["inventories"], hurdle_for=hurdle)


def test_open_challenge_rechecks_the_journal_and_selects_the_exact_latest_version(tmp_path, plans, monkeypatch):
    from src import holdings_earnings_hurdle
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_holdings_valuation_memory import _note, _thesis

    data, records = plans
    plan = replace(records[-1], saved_at="2026-10-30T00:03:00Z", rate=-3.)
    records[-1:] = [replace(plan, saved_at="2026-10-30T00:02:00Z", rate=4.), plan]
    monkeypatch.setattr(holdings_earnings_hurdle, "saved_hurdles", growth.saved_hurdles)
    path = notes_paths(CompanyNotesScope("local", *plan.identity), project_root=tmp_path).journal
    thesis = _thesis(plan.ticker)
    append_journal_entry(path, thesis)
    append_journal_entry(path, _note(thesis, "late", "2026-10-30T14:00:00Z", "Order delays."))
    app = AppTest.from_function(_valuation_panel, default_timeout=15)
    app.session_state.data = dict(data, project_root=tmp_path)
    app.run()
    assert not app.exception
    next(w for w in app.checkbox if w.label == "Compare open thesis challenges").check().run()

    def company():
        assert not app.exception
        return app.selectbox(key="holdings-valuation:local:company")

    def open_challenge():
        next(b for b in app.button if b.label == "Inspect CCC challenge").click().run()

    assert company().value == "AAA"
    append_journal_entry(path, _note(thesis, "new", "2026-10-30T14:30:00Z", "Different terms."))
    original = path.read_bytes()
    open_challenge()
    assert company().value == "AAA" and not any("Different terms." in t.value for t in app.text)
    open_challenge()
    assert company().value == "CCC"
    assert next(w for w in app.selectbox if w.label == "My saved assumptions").value == 0
    assert any("Different terms." in t.value for t in app.text)
    assert "Only at latest price" not in _table(app, "Thesis challenges and required growth")
    assert "At both prices" in _table(app, "Thesis challenges and required growth")
    app.session_state["hp-earnings-hurdle"] = True
    next(w for w in app.selectbox if w.label == "My saved assumptions").select(1).run()
    assert not any("Different terms." in t.value for t in app.text)
    open_challenge()
    assert next(w for w in app.selectbox if w.label == "My saved assumptions").value == 0
    assert any("Different terms." in t.value for t in app.text)
    assert path.read_bytes() == original


def test_price_test_recomputes_at_latest_time_and_eps_with_fixed_exit_and_separates_scenarios(tmp_path, plans):
    data, records = plans
    # A negative assumed price change means less time for the decline. The lower observed close can offset it.
    records[1] = replace(records[1], rate=-3.)
    records[2] = replace(records[2], rate=3.)
    app = _open(tmp_path, data)
    app.checkbox(key="hp-growth-price-test").check().run()
    detail = _table(app, "Annual growth requirements at the saved price")
    assert not app.exception and detail.count("Only at saved price") == 2
    assert "up &lt;0.005 pp" in detail and "down &lt;0.005 pp" in detail
    assert "At neither price" in detail and "DDD" not in detail
    latest = "Higher growth only at the latest price · AAA (both cases)"
    saved = "Higher growth only at the saved price · BBB (both cases)"
    assert any(latest + " · 15.00% of all stock value" in c.value for c in app.caption)
    assert any(saved + " · 20.00% of all stock value" in c.value for c in app.caption)
    app.session_state.data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not app.exception and any(c.value == latest for c in app.caption)
    assert any(c.value == saved for c in app.caption)
    key = records[0].identity
    change, issue = growth.compare_growth(data["issuers"][0], records[0], data["history"][key],
                                          data["inventories"][key], data["checks"][key], "Checked",
                                          data["profile"].as_of, PEER_NOW)
    assert not issue
    # The same saved price, EPS and one fewer period can raise growth for one exit and lower it for the other.
    subject = dict(change.current, eps=change.before["eps"], price=change.before["price"])
    _, _, updated = growth._at_horizon(subject["price"], subject["eps"], date.fromisoformat(subject["price_date"]),
                                       change.end, 2, change.plan.rate, change.plan.low, change.plan.high)
    shorter = replace(change, current=subject, remaining=2, updated=updated)
    pairs = growth.price_test(shorter)
    assert [r[-1] for r in pairs] == ["At both prices", "At neither price"]
    assert all(held == latest for held, latest, _ in pairs)


def test_time_and_price_effects_stay_separate_and_a_flat_quote_can_still_change_the_requirement(tmp_path, plans):
    data, records = plans
    records[2] = replace(records[2], rate=3.)
    key = records[2].identity
    current, reason = growth.compare_growth(data["issuers"][2], records[2], data["history"][key],
                                           data["inventories"][key], data["checks"][key], "Checked",
                                           data["profile"].as_of, PEER_NOW)
    assert not reason
    for i, (earnings, periods, time, price) in enumerate(growth.growth_effects(current)):
        assert earnings == periods == price == 0
        assert Decimal("-0.005") < time < 0 and time == current.updated[i][2] - current.original[i][2]
    app = _open(tmp_path, data)
    assert not _table(app, "Changes in required annual EPS growth")
    app.checkbox(key="hp-growth-effects").check().run()
    table = _table(app, "Changes in required annual EPS growth")
    assert not app.exception and "Shorter price horizon" in table and "Filed EPS" in table
    assert table.count("AAA") == 2 and "CCC" in table and "DDD" not in table
    assert "+7.43 pp" in table and "down &lt;0.005 pp" in table


@pytest.mark.parametrize("issue", ["superseded", "old quote", "filing date", "unverified", "other CIK"])
def test_held_company_never_uses_a_different_save_or_a_wrong_issuer(tmp_path, plans, issue):
    data, records = plans
    row = records[0]
    key = row.identity
    if issue == "superseded":
        records.append(replace(row, saved_at=(PEER_NOW - timedelta(hours=2)).isoformat(), snapshot_id="c" * 64))
    elif issue == "old quote":
        data["checks"][key]["closes"][0] = ("2026-10-29", 25.000001)
    elif issue == "filing date":
        data["checks"][key]["filing_success_at"] = (PEER_NOW - timedelta(minutes=1)).isoformat()
    elif issue == "unverified":
        data["coverage"][key] = "Comparison incomplete"
    elif issue == "other CIK":
        records[0] = replace(row, sec_cik="0000007777")
    app = _open(tmp_path, data)
    table = _table(app, "Required EPS growth since saving")
    assert "AAA" not in table and "BBB" in table
    assert "AAA, DDD" in _table(app, "Stock weight by change in required EPS growth")


def test_price_gap_removes_weights_without_losing_independently_checked_companies(tmp_path, plans):
    data, _ = plans
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app = _open(tmp_path, data)
    assert "AAA" in _table(app, "Required EPS growth since saving")
    assert not _table(app, "Stock weight by change in required EPS growth")


def test_valuation_in_monitor_uses_full_history_and_distinguishes_no_new_close(tmp_path, plans, monkeypatch):
    from datetime import datetime
    from src import holdings_review_ui, personal_filing_check
    from src.holdings_profile import save_positions
    from test_holdings_profile import _add
    from test_holdings_review_ui import _open as open_monitor, _section

    data, records = plans

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return PEER_NOW.astimezone(tz)

    for pos in data["profile"].positions:
        tracked = _add(tmp_path, *pos.identity)
        data["checks"][pos.identity]["price_success_at"] = PEER_NOW.isoformat()
    save_positions("local", tracked, data["profile"].positions, as_of=data["profile"].as_of, project_root=tmp_path)
    saves = data["history"][records[0].identity]
    saves[1:1] = [_dated(_snapshot(dict(saves[0]["context"], source_revision=f"revision-{n}"))) for n in range(10)]
    key = records[2].identity
    latest = data["history"][key][0]
    records[2] = replace(records[2], snapshot_id=latest["snapshot_id"], snapshot_sha256=latest["snapshot_sha256"],
                         saved_at=PEER_NOW.isoformat())
    monkeypatch.setattr(holdings_review_ui, "datetime", Clock)
    monkeypatch.setattr(personal_filing_check, "latest_refresh_status", lambda *args: data["checks"])
    monkeypatch.setattr(holdings_review_ui, "list_research_contexts",
                        lambda **kw: data["history"][kw["ticker"], kw["sec_cik"]])
    app = open_monitor(tmp_path)
    _section(app, "Valuation")
    assert not _table(app, "Required EPS growth since saving")
    app.session_state["hp-growth-review"] = True
    app.run()
    assert not app.exception and "AAA" in _table(app, "Required EPS growth since saving")
    weights = _table(app, "Stock weight by change in required EPS growth")
    assert "No newer close" in weights and "CCC" in weights and "15.00%" in weights


@pytest.fixture
def linked(plans, monkeypatch):
    from src import holdings_hypothesis_store as store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary

    data, records = plans
    keys = tuple(p.identity for p in data["profile"].positions)
    data["summaries"] = {key: _summary("Data center orders rose.") for key in keys}
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, keys, data["summaries"])
    groups = []
    for i, (case, members) in enumerate((("Demand", (0, 1)), ("Demand", (0, 1)), ("Costs", (1, 3)))):
        stamp = (PEER_NOW - timedelta(days=10-i)).isoformat()
        links = tuple(store.HypothesisLink(*keys[j], f"Private role {i}", "Check contracts.", evidence[keys[j]])
                      for j in members)
        groups.append(store.Hypothesis(question, case, links, stamp))
    monkeypatch.setattr(store, "load_hypotheses", lambda root: (tuple(groups), (1,)))
    return data, records, groups


def test_shared_view_counts_overlap_once_and_rechecks_prices_versions_and_disclosures(tmp_path, linked):
    from test_holdings_drivers import _summary

    data, records, groups = linked
    app = _open(tmp_path, data)
    label = "Stock weight by change in required EPS growth"
    assert "CCC" in _table(app, label)
    assert len(app.multiselect[0].options) == 2
    app.multiselect[0].set_value([groups[1].saved_at, groups[2].saved_at]).run()
    assert not app.exception and any("Private role 1" in t.value for t in app.text)
    assert not any("Private role 0" in t.value for t in app.text)
    assert not _table(app, label)
    excerpts = _table(app, "Operating disclosure notes")
    assert excerpts.count("Data center orders rose.") == 3 and "CCC" not in excerpts and "href=" in excerpts

    def confirm():
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check().run()
        assert not app.exception
        return _table(app, label)

    table = confirm()
    assert all(v in table for v in ("AAA", "15.00%", "BBB", "20.00%", "DDD", "50.00%"))
    assert "CCC" not in table and table.count("BBB") == 1
    assert "Private role" not in table and "Check contracts" not in table
    assert any("85.00%" in c.value and "3 linked" in c.value for c in app.caption)
    assert "CCC" not in _table(app, "Required EPS growth since saving")
    app.checkbox(key="hp-growth-price-test").check().run()
    cue = "Higher growth only at the latest price"
    assert [c.value for c in app.caption if cue in c.value] == [
        cue + " · AAA (both cases) · 15.00% of all stock value"]
    # A change outside the selection moves the all-stock denominator.
    check = app.session_state.data["checks"][records[2].identity]
    check["close"] = 20
    check["closes"][-1] = (check["close_date"], 20)
    app.run()
    assert not any(cue in c.value for c in app.caption)
    assert not _table(app, label) and "BBB" in confirm()
    records[0] = replace(records[0], rate=4)
    app.run()
    assert not _table(app, label) and "BBB" in confirm()
    app.session_state.data["summaries"][records[0].identity] = _summary("Data center contracts fell.")
    app.run()
    assert not app.exception and len(app.multiselect[0].options) == 1 and not app.multiselect[0].value
    assert not any("Private role" in t.value for t in app.text)
    assert any("Showing all 4 holdings" in c.value for c in app.caption)


def test_reverting_a_disclosure_cannot_restore_a_superseded_hypothesis(tmp_path, linked):
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary

    data, _, groups = linked
    key = groups[1].links[0].identity
    later = {key: _summary("Data center orders fell.")}
    digest = _displayed_evidence(groups[1].question, (key,), later)[key]
    revised = replace(groups[1].links[0], evidence_sha256=digest)
    groups[1] = replace(groups[1], links=(revised, groups[1].links[1]))
    app = _open(tmp_path, data)
    assert len(app.multiselect[0].options) == 1 and "DDD" in app.multiselect[0].options[0]


def _refresh_series(data):
    from test_holdings_valuation_bridge import _inventory
    from test_online_filing_context import _filing

    filings = [_filing(f"{year}-08-31", f"{year}-10-10", f"0000001001-{year % 100}-000001")
               for year in (2026, 2025, 2024)]
    data["inventory"] = _inventory(data["issuer"], PEER_NOW.isoformat(), filings)
    data["check"]["filing_success_at"] = PEER_NOW.isoformat()


def _portfolio_series(tmp_path, multi_year, plans):
    data, records = plans
    state = multi_year.session_state
    series = state.data
    _refresh_series(series)
    original = saved_hurdles(tmp_path)
    records[0] = original[0][-1]
    key = records[0].identity
    data["issuers"] = (series["issuer"], *data["issuers"][1:])
    first = replace(state.profile.positions[0], shares=1)
    data["profile"] = replace(data["profile"], positions=(first, *data["profile"].positions[1:]))
    data["checks"][key] = series["check"]
    data["inventories"][key] = series["inventory"]
    data["history"][key] = series["saves"]
    data["coverage"][key] = "Checked"
    return data, series, original, key


@pytest.mark.parametrize("multi_year", [(172.8, 10., 8.)], indirect=True)
def test_portfolio_share_count_sensitivity_counts_two_crossings_once_and_preserves_plan_gaps(
        tmp_path, multi_year, plans):
    from src.holdings_drivers import _inspection_key
    from test_holdings_earnings_hurdle import _annual_share_inspection
    from test_holdings_risk_mix import _weight_rows

    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    issuer = data["issuers"][0]
    subject = series["saves"][0]["context"]["peer_read_through"]["subject"]
    name, scope = _inspection_key(issuer, "annual", data["inventories"][key]["packet_digest"],
                                  data["profile"].revision)
    _, inspect = _annual_share_inspection(issuer, subject)
    drivers = inspect(shares="18000")
    app = _open(tmp_path, data)
    title = "Operating plans at inspected diluted share counts"
    requirements = "Exit requirements at the filed share count"
    app.session_state[name] = (scope, drivers)
    app.run()
    assert not _table(app, title) and not _table(app, requirements)
    app.checkbox(key="hp-growth-operating").check().run()
    assert not app.exception
    original_comparison = _table(app, "Operating plans against saved and current EPS targets")
    table = _table(app, title)
    assert all(v in table for v in ("FICT", "15.00×", "30.00×", "$2.16", "$0.96", "−$1.04", "−$0.04"))
    assert "BBB" not in table
    thresholds = _weight_rows(_table(app, requirements), requirements)
    assert len(thresholds) == 2 and all(r[0] == "FICT" for r in thresholds)
    assert [row[-2:] for row in thresholds] == [["$360.000", "20.834%"], ["$180.000", "10.417%"]]

    def crossings():
        return [c.value for c in app.caption if "New shortfall at the filed share count" in c.value]

    assert len(crossings()) == 1 and "15.00%" in crossings()[0] and crossings()[0].count("FICT") == 1
    assert any(w.proto.url == subject["filing_ref"] + "#diluted" for w in app.get("link_button"))
    app.session_state[name] = ("stale", drivers)
    app.run()
    assert not _table(app, title) and not _table(app, requirements) and not crossings()
    assert _table(app, "Operating plans against saved and current EPS targets") == original_comparison
    app.session_state[name] = (scope, drivers)
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert _table(app, title) and crossings() and "15.00%" not in crossings()[0]
    series["saves"].pop(1)
    app.run()
    assert not app.exception and not _table(app, title) and saved_hurdles(tmp_path) == original


@pytest.mark.parametrize("multi_year", [(190., 10., 8.)], indirect=True)
def test_same_sales_growth_can_hide_a_count_assumption_that_reverses_a_margin_shortfall(
        tmp_path, multi_year, plans):
    from src.holdings_drivers import _inspection_key
    from test_holdings_earnings_hurdle import _annual_share_inspection
    from test_holdings_risk_mix import _weight_rows

    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    issuer = data["issuers"][0]
    subject = series["saves"][0]["context"]["peer_read_through"]["subject"]
    name, scope = _inspection_key(issuer, "annual", data["inventories"][key]["packet_digest"], data["profile"].revision)
    _, inspect = _annual_share_inspection(issuer, subject)
    drivers = inspect(shares="18000")
    app = _open(tmp_path, data)
    title = "EPS gaps at the same sales and different share counts"

    def compare(side):
        app.radio(key="hp-growth-path").set_value(side + " exit P/E").run()
        assert not app.exception
        return _weight_rows(_table(app, title), title)

    assert not compare("Higher")
    app.session_state[name] = (scope, drivers)
    # Repeated growth yields 172.8 million in sales, independent of the 190 million plan.
    assert compare("Higher") == [["FICT", "30.00×", "$172.80", "$1.00", "+$0.20", "−$0.04", "+$1.16",
                                  "Margin creates a shortfall · Count clears it"]]
    assert any(w.proto.url == subject["filing_ref"] + "#diluted" for w in app.get("link_button"))
    assert compare("Lower")[0][3:] == ["$2.00", "−$0.80", "−$1.04", "+$0.16", "Count clears a shortfall"]
    app.session_state[name] = (scope, inspect(shares="17280"))
    assert compare("Higher")[0][-1] == "Near target"
    app.session_state[name] = ("stale", drivers)
    assert not compare("Higher") and _table(app, "Two EPS scenarios at the same sales pace")
    app.session_state[name] = (scope, drivers)
    series["saves"].pop(1)
    assert not compare("Higher") and saved_hurdles(tmp_path) == original


@pytest.mark.parametrize("multi_year", [(172.8, 10., 18.)], indirect=True)
def test_portfolio_replays_sales_growth_from_each_eps_base_without_requiring_an_operating_plan(
        tmp_path, multi_year, plans):
    from dataclasses import fields

    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    simple = Hurdle(**{f.name: getattr(plans[1][0], f.name) for f in fields(Hurdle)})
    plans[1][0] = simple
    app = _open(tmp_path, data)
    title = "EPS if sales growth repeats"

    def rows(choice="Lower exit P/E"):
        app.radio(key="hp-growth-path").set_value(choice).run()
        assert not app.exception
        return _table(app, title)

    def crossings():
        return [c.value for c in app.caption if "cleared the saved target" in c.value]

    assert not _table(app, title)
    # Sales rose 44% in two years. Start from $0.50 historically, then restart from $1.00 for one year.
    low = rows()
    assert all(v in low for v in ("FICT", "15.00×", "+20.00%", "$0.72", "+$0.28", "$1.20", "+$0.20", "−$0.80"))
    assert "BBB" not in low and not _table(app, "Sales growth behind the EPS targets")
    bridge = "Filed EPS versus sales and operating income"
    assert all(v in _table(app, bridge) for v in ("FICT", "$0.72", "$1.44", "+$0.72", "−$0.44"))
    assert "BBB" not in _table(app, bridge)
    assert not _table(app, "Two EPS scenarios at the same sales pace")
    assert any("FICT" in c and "15.00%" in c for c in crossings())
    middle = series["saves"][1]["context"]["peer_read_through"]["subject"]
    assert any(b.proto.url == middle["filing_ref"] for b in app.get("link_button"))
    assert "+$0.70" in rows("Higher exit P/E") and not crossings()
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    assert rows() == low and crossings() and "15.00%" not in crossings()[0]
    plans[1][0] = replace(simple, saved_at="2026-08-31T01:00:00Z")
    assert not rows() and not crossings()
    plans[1][0] = original[0][-1]
    app.run()
    assert rows() == low and _table(app, "Sales growth behind the EPS targets")
    series["saves"].pop(1)
    assert not rows() and not crossings() and saved_hurdles(tmp_path) == original
    assert not _table(app, bridge)


@pytest.mark.parametrize("multi_year", [(172.8, 10., 18.)], indirect=True)
def test_sales_scenario_separates_a_shorter_horizon_from_repricing_in_both_directions(
        tmp_path, multi_year, plans):
    data, series, original, _ = _portfolio_series(tmp_path, multi_year, plans)
    app = _open(tmp_path, data)
    title = "Time and price changes to the sales scenario gap"

    def moves(choice):
        app.radio(key="hp-growth-path").set_value(choice).run()
        assert not app.exception
        return _table(app, title)

    assert "Price created a shortfall" in moves("Lower exit P/E")
    assert not moves("Higher exit P/E")
    # The old and new closes are $15 and $30. A shorter price horizon lowers both targets.
    # At 20x the price move reverses that crossing. At 40x the lower hurdle survives.
    plans[1][0] = replace(plans[1][0], rate=60., low=20., high=40.)
    low = moves("Lower exit P/E")
    assert "Time cleared, price restored the shortfall" in low and "20.00×" in low
    high = moves("Higher exit P/E")
    assert "Time cleared the shortfall" in high and "40.00×" in high
    assert any("FICT" in c.value and "15.00%" in c.value and "now clears" in c.value for c in app.caption)
    series["saves"].pop(1)
    assert not moves("Higher exit P/E") and saved_hurdles(tmp_path) == original


@pytest.mark.parametrize("multi_year", [(172.8, 10., 18.)], indirect=True)
def test_same_sales_pace_can_put_eps_on_opposite_sides_of_the_updated_target(tmp_path, multi_year, plans):
    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    plan = plans[1][0]
    app = _open(tmp_path, data)
    title = "Two EPS scenarios at the same sales pace"

    def cases(choice="Higher exit P/E"):
        app.radio(key="hp-growth-path").set_value(choice).run()
        assert not app.exception
        return _table(app, title)

    def differences():
        return [c.value for c in app.caption if "opposite sides of the updated target" in c.value]

    assert not _table(app, title)
    # Two years from 100 to 144 imply 20% annually. The next year's sales are 172.8, not 207.36.
    high = cases()
    assert all(v in high for v in ("FICT", "30.00×", "$172.80", "$1.00", "$1.20", "+$0.20",
                                   "$0.96", "−$0.04", "10.42%", "+0.42 pp"))
    assert "BBB" not in high and "$207.36" not in high
    assert any("FICT" in c and "15.00%" in c for c in differences())
    low = cases("Lower exit P/E")
    assert "−$0.80" in low and "−$1.04" in low and not differences()
    plans[1][0] = replace(plan, shares_m=17.30)
    assert "Within $0.005" in cases() and not differences()
    plans[1][0] = replace(plan, shares_m=8.)
    assert "+$0.16" in cases("Lower exit P/E") and differences()
    plans[1][0] = plan
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    assert cases() == high and differences() and "15.00%" not in differences()[0]
    series["saves"].pop(1)
    assert not cases() and not differences() and saved_hurdles(tmp_path) == original


@pytest.mark.parametrize("multi_year", [(172.8, 10., 18.)], indirect=True)
def test_sales_behind_the_earnings_path_needs_a_verified_chain_and_the_selected_multiple(
        tmp_path, multi_year, plans, monkeypatch):
    from types import SimpleNamespace
    from src import holdings_drivers

    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    title = "Sales growth behind the EPS targets"
    app = _open(tmp_path, data)
    assert not _table(app, title)

    def sales(choice="Lower exit P/E"):
        app.radio(key="hp-growth-path").set_value(choice).run()
        assert not app.exception
        return _table(app, title)

    def divergence():
        return [c.value for c in app.caption if "EPS above path with sales growth below" in c.value]

    table = sales()
    assert all(v in table for v in ("FICT", "15.00×", "+$0.21", "+20.00%", "+21.64%", "−1.64 pp", "+150.00%"))
    assert "BBB" not in table and "+44.00%" not in table
    assert any("FICT" in text and "15.00%" in text for text in divergence())
    middle = series["saves"][1]["context"]["peer_read_through"]["subject"]
    assert any(b.proto.url == middle["filing_ref"] for b in app.get("link_button"))
    other = sales("Higher exit P/E")
    assert all(v in other for v in ("30.00×", "+$0.50", "−3.45%", "+25.00%")) and not divergence()
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    assert sales() == table and divergence() and "15.00%" not in divergence()[0]
    latest = series["saves"][0]["context"]
    extra = deepcopy(latest)
    extra.update(source_revision="additional", peer_read_through={"status": "not_requested"})
    fields = extra["business_trend"]["periods"][0]["fields"]
    fields["operating_income"]["value"] += 1
    data["history"][key].insert(1, _snapshot(deepcopy(extra)))
    assert sales() == table
    fields["revenue"]["value"] += 1
    data["history"][key][1] = _snapshot(extra)
    assert not sales() and not divergence() and "FICT" in _table(app, "Filed EPS against saved growth paths")
    assert not _table(app, "EPS if sales growth repeats")
    assert any("FICT" in c.value and "sales" in c.value and "10-K" in c.value for c in app.caption)
    data["history"][key].pop(1)
    inspected = SimpleNamespace(source=latest["peer_read_through"]["subject"]["filing_ref"], rows=(),
                                conflicted_totals={"Revenues"}, conflicted_prior_totals=set())
    monkeypatch.setattr(holdings_drivers, "checked_annual_drivers", lambda *args: inspected)
    assert not sales() and not divergence()

    def unreadable(*args):
        raise ValueError("Invalid inspection")

    monkeypatch.setattr(holdings_drivers, "checked_annual_drivers", unreadable)
    assert not sales() and "FICT" in _table(app, "Filed EPS against saved growth paths")
    monkeypatch.setattr(holdings_drivers, "checked_annual_drivers", lambda *args: None)
    records = plans[1]
    records[0] = replace(original[0][-1], margin_pct=100., low=3.)
    assert "−3.45%" in sales() and not divergence()
    assert any("EPS below path with sales growth above" in c.value for c in app.caption)
    records[0] = replace(original[0][-1], margin_pct=0.)
    assert not sales() and "FICT" in _table(app, "Filed EPS against saved growth paths")
    records[0] = replace(original[0][-1], saved_at="2026-08-31T01:00:00Z")
    assert not sales() and not divergence() and saved_hurdles(tmp_path) == original


@pytest.mark.parametrize("multi_year", [(172.8, 10., 18.)], indirect=True)
def test_quarterly_revenue_can_beat_while_both_annual_sales_hurdles_require_a_faster_pace(
        tmp_path, multi_year, plans):
    from datetime import datetime
    from src.holdings_drivers import _inspection_key
    from src.holdings_expectations import ExpectationReview, MatchedEstimate
    from test_holdings_earnings_hurdle import _annual_share_inspection
    from test_holdings_expectations import ENTRY

    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    data.pop("profile_key")
    data["project_root"] = tmp_path
    quarter = replace(ENTRY, ticker=key[0], sec_cik=key[1], start="2026-03-01", end="2026-05-31",
                      saved_at="2026-02-10T14:00:00Z", usd="10", low_usd="9", high_usd="11")
    income = MatchedEstimate(quarter, Decimal("7"))
    sales = MatchedEstimate(replace(quarter, basis="Revenues"), Decimal("11"))
    review = ExpectationReview(quarter.end, accepted_at=datetime.fromisoformat("2026-07-10T15:00:00+00:00"),
                               figures=(income, sales), source_url="https://example.org/quarter")
    app = AppTest.from_function(_post_panel, default_timeout=20)
    for name, value in dict(data=data, estimates={key: review}, hidden=False).items():
        app.session_state[name] = value
    app.run()
    app.checkbox(key="hp-forecast-exposure").check().run()
    app.checkbox(key="hp-forecast-growth").check().run()
    title = "Quarterly revenue and annual sales requirements"

    def table():
        assert not app.exception
        return _table(app, title)

    def flags():
        return [c.value for c in app.caption if "faster annual sales growth at both" in c.value]

    assert not table()
    issuer = data["issuers"][0]
    subject = series["saves"][0]["context"]["peer_read_through"]["subject"]
    name, scope = _inspection_key(issuer, "annual", data["inventories"][key]["packet_digest"],
                                  data["profile"].revision)
    _, inspect = _annual_share_inspection(issuer, subject)
    app.session_state[name] = (scope, inspect(shares="8000"))
    app.checkbox(key="hp-forecast-operating").check().run()
    sensitivity = _table(app, "Operating plans at inspected diluted share counts")
    assert all(s in sensitivity for s in ("2026-08-31", "$0.96", "$2.16", "+$0.16", "+$1.16"))
    assert any("Shortfall cleared at the filed share count · FICT · 15.00%" in c.value for c in app.caption)
    app.session_state[name] = ("stale", inspect(shares="8000"))
    app.run()
    assert not _table(app, "Operating plans at inspected diluted share counts")
    assert "Mixed" in _table(app, "Quarterly results and annual growth requirements")
    assert all(s in table() for s in ("FICT", quarter.end, "+$1.00", "2026-08-31", "+20.00%", "15.00×",
                                      "+150.00%", "30.00×", "+25.00%"))
    assert any("FICT" in text and "15.00%" in text for text in flags())
    assert any("includes the quarter" in c.value for c in app.caption)
    assert any(w.proto.url == series["saves"][1]["context"]["peer_read_through"]["subject"]["filing_ref"]
               for w in app.get("link_button"))
    app.checkbox(key="hp-forecast-ranges").check().run()
    assert "Within" in table() and flags()
    for changed in (replace(sales.entry, low_usd="", high_usd=""), replace(sales.entry, basis="SalesRevenueNet")):
        app.session_state.estimates[key] = replace(review, figures=(income, replace(sales, entry=changed)))
        app.run()
        assert not table() and not flags()
    app.session_state.estimates[key] = replace(review, figures=(income, replace(sales, reported=Decimal(8))))
    app.run()
    assert "−$1.00" in table() and not flags()
    app.session_state.estimates[key] = review
    plans[1][0] = replace(original[0][-1], high=40.)
    app.run()
    assert "40.00×" in table() and not flags()
    plans[1][0] = original[0][-1]
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert table() and flags() and "15.00%" not in flags()[0]
    app.session_state.estimates[key] = replace(review, accepted_at=review.accepted_at.replace(month=10, day=30, hour=21))
    app.run()
    assert not table() and not flags() and saved_hurdles(tmp_path) == original


def test_filed_eps_ahead_of_the_saved_path_can_still_require_more_growth(tmp_path, multi_year, plans):
    data, series, original, key = _portfolio_series(tmp_path, multi_year, plans)
    app = _open(tmp_path, data)
    label = "Filed EPS against saved growth paths"
    bridge = "Exit EPS gap at the original growth rate"
    weight = "Stock weight by EPS path and growth requirement"
    assert not _table(app, label) and not _table(app, bridge)
    assert key[0] in _table(app, "Required EPS growth since saving")
    app.radio(key="hp-growth-path").set_value("Lower exit P/E").run()
    assert not app.exception
    detail = _table(app, label)
    assert all(v in detail for v in ("FICT", "2026-08-31", "15.00×", "$0.79", "$1.00", "+$0.21", "+74.01 pp"))
    assert not _table(app, "EPS if sales growth repeats")
    assert any("FICT" in c.value and "comparable 10-K sales" in c.value for c in app.caption)
    assert "30.00×" not in detail and "BBB" not in detail
    from test_holdings_risk_mix import _weight_rows
    assert _weight_rows(_table(app, bridge), bridge) == [
        ["FICT", "2027-08-31", "15.00×", "$1.26", "$2.00", "+$0.26", "$0.00", "−$1.00", "−$0.74"]]
    assert any("FICT" in c.value and "price move turned a surplus into a shortfall" in c.value for c in app.caption)
    table = _table(app, weight)
    assert all(v in table for v in ("Above path", "Faster", "15.00%", "BBB, CCC", "No later fiscal year",
                                    "35.00%", "Unavailable", "DDD", "50.00%"))
    app.checkbox(key="hp-growth-price-test").check().run()
    assert any("Higher growth only at the latest price" in c.value and "FICT (lower P/E)" in c.value
               for c in app.caption)
    assert not any("FICT (both cases)" in c.value for c in app.caption)
    app.radio(key="hp-growth-path").set_value("Higher exit P/E").run()
    assert "30.00×" in _table(app, label) and "+$0.50" in _table(app, label)
    assert _weight_rows(_table(app, bridge), bridge) == [
        ["FICT", "2027-08-31", "30.00×", "$1.00", "$1.00", "+$0.50", "$0.00", "−$0.50", "$0.00"]]
    assert not any("price move turned" in c.value for c in app.caption)
    assert "No increase" in _table(app, weight) and "Faster" not in _table(app, weight)
    app.session_state.data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, weight) and "FICT" in _table(app, label)
    assert "FICT" in _table(app, bridge)
    series["saves"].pop(1)
    app.run()
    assert not app.exception and not _table(app, label) and not _table(app, weight)
    assert not _table(app, bridge)
    assert saved_hurdles(tmp_path) == original


def test_exit_eps_effects_reconcile_with_negative_growth_and_a_shorter_price_horizon(plans):
    plan = replace(plans[1][0], rate=10., years=3, low=10., high=20.)
    end = date(2029, 5, 1)
    _, _, saved = growth._at_horizon(80., 12., date(2026, 5, 1), end, 3, 10., 10., 20.)
    _, _, updated = growth._at_horizon(60., 9., date(2027, 5, 1), end, 2, 10., 10., 20.)
    change = growth.GrowthChange(plan, end, 2, saved, updated, {"price": 80., "eps": 12.},
                                 {"price_date": "2027-05-01", "price": 60., "eps": 9.})
    projected, required, earnings, time, price, gap = growth.exit_eps_effects(change, 0)
    assert saved[0][2] < 0 and abs(projected - 9 * (1 + saved[0][2] / 100) ** 2) < Decimal("1e-24")
    assert required == Decimal("7.26") and time == Decimal("0.968") and price == Decimal("2.42")
    assert earnings < 0 and earnings + time < 0 < gap
    assert abs(earnings + time + price - gap) < Decimal("1e-24")
    assert abs(projected - required - gap) < Decimal("1e-24")
    # Keep extreme extrapolations out of the display while leaving the rest of the path intact.
    extreme = replace(change, current=dict(change.current, eps=1e20),
                      original=((Decimal(10), Decimal(11), Decimal(100)),))
    with pytest.raises(ValueError):
        growth.exit_eps_effects(extreme, 0)


@pytest.mark.parametrize("actual, category, gap", [
    (.995, "Below path", "−$0.005"),
    (.9951, "Near path", "Within $0.005"),
    (1., "Near path", "$0.00"),
    (1.0049, "Near path", "Within $0.005"),
    (1.005, "Above path", "+$0.005"),
])
def test_eps_path_groups_respect_the_display_boundary(plans, actual, category, gap):
    _, records = plans
    plan = replace(records[0], saved_at="2025-10-31T01:00:00+00:00")
    case = (Decimal(15), Decimal(1), Decimal(0))
    change = growth.GrowthChange(plan, date(2027, 12, 31), 2, (case,), (case,), {"eps": 1.},
                                 {"eps": actual, "period_end": "2025-12-31"})
    label, row = growth.path_comparison(change, 0)
    assert label == category + " · No increase" and row[-2] == gap


def test_two_filings_keep_the_exit_fixed_and_expired_version_never_rolls_forward(multi_year, tmp_path):
    state = multi_year.session_state
    data = state.data
    data["check"]["filing_success_at"] = data["inventory"]["observed_at"]
    records, _ = saved_hurdles(tmp_path)

    def compare(record):
        return growth.compare_growth(data["issuer"], record, data["saves"], data["inventory"], data["check"],
                                     "Checked", state.profile.as_of, PEER_NOW)

    assert compare(records[-1])[0] is None  # The last filing check is more than a day old.
    _refresh_series(data)
    current, reason = compare(records[-1])
    assert not reason and current.remaining == 1 and current.end.isoformat() == "2027-08-31"
    assert [float(c[2]) for c in current.updated] == [100., 0.] and current.increases == 1
    fixed = growth.price_test(current)
    assert [row[-1] for row in fixed] == ["Only at latest price", "At neither price"]
    for i, effects in enumerate(growth.growth_effects(current)):
        earnings, periods, time, price = effects
        assert earnings < 0 and not time and price > 0
        assert (periods == 0 if i == 0 else periods < 0)
        change = current.updated[i][2] - current.original[i][2]
        assert abs(sum(effects) - change) < Decimal("1e-24")
        assert fixed[i][1] == change
        assert abs(fixed[i][0] - (earnings + periods + time)) < Decimal("1e-24")
    # Higher EPS and price offset at the upper exit multiple.
    assert current.updated[1][2] == current.original[1][2] == 0
    late = replace(current.plan, saved_at="2026-08-31T01:00:00+00:00")
    assert growth.path_comparison(replace(current, plan=late), 0) == ("Saved too late", None)
    demanding, reason = compare(replace(records[-1], low=3))
    assert not reason and growth.path_comparison(demanding, 0)[0] == "Below path · Faster"
    assert compare(records[0])[0] is None
    data["check"]["closes"].insert(0, ("2025-10-30", 20.000001))
    assert "disagree on 2025-10-30" in compare(records[-1])[1]
    data["check"]["closes"].pop(0)
    data["saves"].pop(1)
    assert compare(records[-1])[0] is None
