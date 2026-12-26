"""Owner scenarios with artificial quotes and dated annual earnings."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_earnings_hurdle import required_earnings
from test_holdings_pe_alerts import _inputs
from test_holdings_valuation import _with_references
from test_holdings_valuation_bridge import pair as pair


def test_price_growth_starts_at_the_close_but_eps_growth_starts_at_the_annual_base():
    end, elapsed, cases = required_earnings(100, 4, date(2024, 12, 31), date(2025, 12, 31), 3, 10, 20, 25)
    assert end == date(2027, 12, 31) and elapsed == 2
    assert cases[0][1] == Decimal("6.05") and cases[1][1] == Decimal("4.84")
    for multiple, eps, growth in cases:
        assert multiple * eps == 121
        assert round(4 * (1 + growth / 100) ** 3, 6) == eps
    end, elapsed, cases = required_earnings(100, 4, date(2024, 2, 29), date(2024, 8, 29), 1, 0, 25, 50)
    assert end == date(2025, 2, 28) and Decimal(".49") < elapsed < Decimal(".51")
    assert cases[0][2] == 0 and cases[1][2] == -50


@pytest.mark.parametrize("years,rate,low,high,eps", [
    (1, 0, 20, 21, 2), (2, -100, 20, 21, 2), (3, 5, 0, 30, 2), (3, 10, 30, 20, 2),
    (2, 0, 20, 20, 2), (2, 0, 10, 20, -2), (2, float("nan"), 10, 20, 1), (3, 5, 20, 30, 0),
])
def test_no_result_for_elapsed_horizon_losses_or_invalid_assumptions(years, rate, low, high, eps):
    with pytest.raises(ValueError):
        required_earnings(100, eps, date(2024, 12, 31), date(2025, 12, 31), years, rate, low, high)


def _app():
    from functools import partial

    import streamlit as st

    from src.holdings_earnings_hurdle import render_hurdle
    from src.holdings_valuation import render_holdings_valuation
    from test_holdings_valuation import PEER_NOW

    data = st.session_state.data
    issuer = data["issuer"]
    key = issuer.ticker, issuer.sec_cik
    history, inventories = {key: data["saves"]}, {key: data["inventory"]}
    st.session_state["hp-earnings-hurdle"] = True
    now = st.session_state.get("now", PEER_NOW)
    display = partial(render_hurdle, st, history=history, inventories=inventories, checks={key: data["check"]},
                      coverage={key: st.session_state.coverage}, now=now, profile=st.session_state.profile,
                      project_root=st.session_state.get("root"))
    render_holdings_valuation(st, (issuer,), {key: history[key][0]}, today=now.date(), inventories=inventories,
                              hurdle_for=display)


@pytest.fixture
def private_hurdle(tmp_path, monkeypatch, pair):
    from src import holdings_hurdle_store as store, online_research_context_store as research
    from test_holdings_profile import _add, _position, _save

    issuer, old, _ = pair
    tracked = _add(tmp_path, issuer.ticker, issuer.sec_cik)
    profile = _save(tmp_path, tracked, (_position(tracked[0]),), as_of="2025-10-28")
    now = [datetime(2025, 10, 31, 2, tzinfo=timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now[0].astimezone(tz)

    monkeypatch.setattr(research, "datetime", Clock)
    monkeypatch.setattr(store, "_now", lambda: now[0])

    def capture(context):
        return research.save_research_context(context, profile_key="local", project_root=tmp_path,
                                              ticker=issuer.ticker, sec_cik=issuer.sec_cik)

    return profile, now, capture(old), capture


def test_save_after_confirmation_replay_exact_original_and_reconcile_at_new_filing(tmp_path, pair, private_hurdle):
    from src import holdings_hurdle_store as store
    from test_holdings_profile import _path
    from test_holdings_valuation import PEER_NOW

    issuer, _, current = pair
    profile, now, old, capture = private_hurdle
    position_file = _path(tmp_path).read_bytes()
    path = _path(tmp_path).with_name(store._FILE)
    data = _inputs((issuer, current))
    initial = dict(data, inventory=old["context"]["filing_inventory"], saves=[old],
                   check=dict(data["check"], close=20., close_date="2025-10-30", closes=[("2025-10-30", 20.)],
                              price_success_at=now[0].isoformat()))

    def open_view(view):
        app = AppTest.from_function(_app, default_timeout=15)
        for key, value in dict(profile=profile, root=tmp_path, now=now[0], data=view, coverage="Checked").items():
            app.session_state[key] = value
        app.run()
        assert not app.exception
        return app

    def table(name):
        return "".join(h.proto.body for h in app.get("html") if name in h.proto.body)

    def draft(years, rate):
        fields = {i.key.rsplit("-", 1)[-1]: i for i in app.number_input if i.key and i.key.startswith("hp-hurdle-")}
        for key, value in dict(years=years, rate=rate, low=20., high=25.).items():
            fields[key].set_value(value)
        app.run()
        assert not app.exception

    def button():
        return next(b for b in app.button if b.label == "Save valuation assumptions")

    def review():
        next(c for c in app.checkbox if c.label.startswith("I reviewed the assumptions")).check().run()
        assert not app.exception and not button().disabled

    app = open_view(initial)
    draft(3, 0.)
    assert button().disabled and not path.exists()
    review()
    draft(3, 5.)
    assert button().disabled and not path.exists()
    draft(3, 0.)
    review()
    button().click().run()
    assert not app.exception and app.success and path.stat().st_mode & 0o777 == 0o600
    first, = store.saved_hurdles(tmp_path)[0]
    assert first.matches(old) and first.inputs == (3, 0, 20, 25)
    assert not any(b.label == "Save valuation assumptions" for b in app.button)
    now[0] = PEER_NOW
    data["saves"] = [capture(current), old]
    app = open_view(data)
    assert "$1.00" in table("Original earnings requirement")
    html = table("Change since saving")
    assert all(label in html for label in ("As saved", "+7.72%", "Update reported EPS only", "One fewer fiscal",
                                           "Shorten price horizon", "Update close", "$1.50", "+22.47%", "+22.47 pp"))
    assert not table("Required annual EPS")
    same_file = path.read_bytes()
    load = next(b for b in app.button if b.label.startswith("Start a draft from this version"))
    assert "2027-12-31" in load.label
    load.click().run()
    assert not app.exception and "$1.50" in table("Required annual EPS")
    copied = {w.key.rsplit("-", 1)[-1]: w.value for w in app.number_input if w.key.startswith("hp-hurdle-")}
    assert copied == dict(years=2, rate=0., low=20., high=25.)
    assert button().disabled and path.read_bytes() == same_file
    assert not any(b.label.startswith("Start a draft") for b in app.button)
    draft(2, 10.)
    assert "Use draft assumptions" in table("Change since saving") and "$1.68" in table("Change since saving")
    review()
    button().click().run()
    assert not app.exception and app.success
    prior, updated = store.saved_hurdles(tmp_path)[0]
    assert prior == first and updated.inputs == (2, 10, 20, 25)
    assert "$1.68" in table("Original earnings requirement")
    next(s for s in app.selectbox if s.label == "My saved assumptions").select(1).run()
    assert "$1.00" in table("Original earnings requirement") and "$1.50" in table("Change since saving")
    app.session_state["coverage"] = "Check needed"
    app.run()
    assert not any(b.label.startswith("Start a draft") for b in app.button)
    assert not app.exception and "$1.00" in table("Original earnings requirement") and not table("Change since saving")
    app.session_state["coverage"] = "Checked"
    app.session_state["data"] = dict(data, saves=data["saves"][:1])
    app.run()
    assert not app.exception and not table("Original earnings requirement") and not table("Change since saving")
    assert any("exact original" in c.value for c in app.caption)
    assert _path(tmp_path).read_bytes() == position_file and store.saved_hurdles(tmp_path)[0] == (first, updated)


def test_pinned_close_survives_long_history_but_amendment_and_split_hold_current_comparison(
        tmp_path, private_hurdle, pair):
    from dataclasses import replace

    from src.holdings_earnings_hurdle import _comparison_issue, _original
    from src.holdings_hurdle_store import save_hurdle
    from src.online_research_context_store import _snapshot
    from test_holdings_valuation import PEER_NOW

    issuer, _, current = pair
    profile, clock, old, capture = private_hurdle
    key = profile.positions[0].identity
    record = save_hurdle(tmp_path, profile.revision, None, None, key, old, (3, 0., 20., 25.))
    clock[0] = PEER_NOW
    latest = capture(current)
    history = [latest, *[_snapshot(dict(current, source_revision=f"intervening-{i}")) for i in range(10)], old]
    original = _original(record, issuer, history, PEER_NOW)
    assert original[2]["price"] == 20 and original[4][0][1] == 1
    assert _original(record, issuer, history[:-1], PEER_NOW) is None
    assert _original(record, issuer, [latest, _snapshot(old["context"])], PEER_NOW) is None
    inventory = deepcopy(current["filing_inventory"])
    subject = current["peer_read_through"]["subject"]
    assert not _comparison_issue(issuer, original, history, inventory, subject, PEER_NOW)
    late = replace(record, saved_at=PEER_NOW.isoformat())
    assert "after the later filing" in _comparison_issue(issuer, (late, *original[1:]), history,
                                                          inventory, subject, PEER_NOW)
    conflict = deepcopy(current)
    conflict["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    history.insert(-1, _snapshot(conflict))
    assert "prior-year" in _comparison_issue(issuer, original, history, inventory, subject, PEER_NOW)
    history.pop(-2)
    split = deepcopy(current)
    split["peer_read_through"]["subject"]["last_split"] = "2025-11-05"
    assert "split" in _comparison_issue(issuer, original, [_snapshot(split), old], inventory,
                                        split["peer_read_through"]["subject"], PEER_NOW)
    inventory["periods"]["annual"].append(dict(old["context"]["filing_inventory"]["latest"]["annual"],
                                                form="10-K/A", amendment=True))
    assert "original filing changed" in _comparison_issue(issuer, original, history, inventory, subject, PEER_NOW)


def test_no_stale_wrong_issuer_or_unreadable_overwrite(tmp_path, private_hurdle, pair):
    from src import holdings_hurdle_store as store
    from test_holdings_profile import _path

    profile, clock, old, capture = private_hurdle
    key = profile.positions[0].identity
    path = _path(tmp_path).with_name(store._FILE)

    def save(revision=None, target=key, sheet=profile.revision, rate=5.):
        return store.save_hurdle(tmp_path, sheet, None, revision, target, old, (3, rate, 20., 25.))

    for kwargs in (dict(target=(key[0], "0000009999")), dict(sheet="other"), dict(rate=-100.)):
        with pytest.raises(ValueError):
            save(**kwargs)
    assert not path.exists()
    initial = save()
    clock[0] += timedelta(seconds=1)
    (stored,), revision = store.saved_hurdles(tmp_path)
    assert stored == initial
    with pytest.raises(ValueError):
        save(rate=7.)
    with pytest.raises(ValueError):
        save(revision)
    capture(pair[2])
    with pytest.raises(ValueError):
        save(revision, rate=8.)
    assert store.saved_hurdles(tmp_path)[0] == (initial,)
    path.write_bytes(path.read_bytes().replace(b'"rate":5.0', b'"rate":8.0'))
    with pytest.raises(ValueError):
        store.saved_hurdles(tmp_path)
    with pytest.raises(ValueError):
        save()


def test_partial_year_price_growth_is_independent_of_the_number_of_fiscal_periods():
    end, elapsed, cases = required_earnings(80, 2, date(2025, 12, 31), date(2026, 7, 2), 2, -10, 15, 20)
    assert end == date(2027, 12, 31)
    assert float(elapsed) == pytest.approx(1 + 182 / 366)
    for multiple, required, growth in cases:
        assert float(required * multiple) == pytest.approx(80 * .9 ** float(elapsed))
        assert float(2 * (1 + growth / 100) ** 2) == pytest.approx(float(required))


def test_operating_requirements_reconcile_to_both_exit_cases_and_never_solve_for_negative_sales():
    from src.holdings_earnings_hurdle import _operating_requirements

    cases = required_earnings(100, 4, date(2024, 12, 31), date(2025, 12, 31), 3, 0, 20, 25)[2]
    profit, eps, rows = _operating_requirements(cases, 900, 25, 50)
    assert profit == 225 and eps == Decimal("4.5")
    for m, required, gap, needed, sales, margin in rows:
        assert required * m == 100 and required + gap == eps and needed == required * 50
        assert sales * Decimal(".25") == needed and round(900 * margin / 100, 8) == needed
    assert rows[0][2] == Decimal("-.5") and rows[1][2] == Decimal(".5")
    assert _operating_requirements(cases, 900, 25, 100)[1] == eps / 2
    for nonpositive in (0, -5):
        _, loss, rows = _operating_requirements(cases, 900, nonpositive, 50)
        assert loss <= 0 and all(row[4] is None and row[5] > 0 for row in rows)
    for inputs in [(0, 10, 5), (100, 10, 0), (1, 1, -1), (1, float("inf"), 5), (1, 1, 1e-25)]:
        with pytest.raises(ValueError):
            _operating_requirements(cases, *inputs)


@pytest.mark.parametrize("different_start", [False, True])
def test_sales_growth_uses_the_exact_fiscal_window_and_converts_millions_to_filed_dollars(different_start):
    from src.holdings_profile import Position, PositionProfile

    issuer, context = _with_references()
    if different_start:
        context["peer_read_through"]["subject"]["period_start"] = "2025-01-02"
    data = _inputs((issuer, context))
    original = deepcopy(data)
    app = AppTest.from_function(_app, default_timeout=15)
    app.session_state["profile"] = PositionProfile((Position(issuer.ticker, issuer.sec_cik, 2),),
                                                   "2026-10-29", False, (), "v1")
    app.session_state["data"] = data
    app.session_state["coverage"] = "Checked"
    app.run()

    def enter(**values):
        for field in app.number_input:
            if field.key and field.key.startswith("hp-hurdle-") and field.key.rsplit("-", 1)[-1] in values:
                field.set_value(values[field.key.rsplit("-", 1)[-1]])
        app.run()
        assert not app.exception

    enter(rate=0., years=2, low=20., high=25.)
    next(c for c in app.checkbox if c.label.startswith("Test sales")).check().run()
    enter(revenue=.000216, margin=25., shares=.00005)
    html = next(h.proto.body for h in app.get("html") if "Operating requirements at exit" in h.proto.body)
    assert "$1.50" in html and "$1.20" in html
    captions = " ".join(c.value for c in app.caption)
    if different_start:
        assert "Sales growth unavailable" in captions and "Annual sales growth" not in html
    else:
        assert all(s in html for s in ("Annual sales growth", "+41.42%", "+26.49%"))
        assert all(s in captions for s in ("$150.00", "2025-12-31", "2 fiscal periods", "+20.00%"))
        enter(margin=0., revenue=.000096)
        assert any("−20.00%" in c.value for c in app.caption)
        assert not any("+41.42%" in h.proto.body for h in app.get("html"))
    assert data == original


def test_operating_test_clears_for_changed_horizon_and_reopens_against_only_the_saved_version(
        tmp_path, pair, private_hurdle):
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from test_holdings_valuation import PEER_NOW

    profile, clock, old, capture = private_hurdle
    issuer, _, current = pair
    save_hurdle(tmp_path, profile.revision, None, None, profile.positions[0].identity, old, (3, 0., 20., 25.))
    clock[0] = PEER_NOW
    data = _inputs((issuer, current))
    data["saves"] = [capture(current), old]
    stored = saved_hurdles(tmp_path)
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[key] = value

    def result():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Operating requirements at exit" in h.proto.body)

    def fill(prefix, values):
        for field in app.number_input:
            if field.key and field.key.startswith(prefix) and field.key.rsplit("-", 1)[-1] in values:
                field.set_value(values[field.key.rsplit("-", 1)[-1]])

    assert not result()
    next(c for c in app.checkbox if c.label.startswith("Test the saved requirement")).check()
    assert not result()
    plan = dict(revenue=900., margin=25., shares=50.)
    fill("hp-original-plan-", plan)
    assert "+$3.50" in result()
    assert any("Sales growth unavailable" in c.value for c in app.caption)
    next(c for c in app.checkbox if c.label.startswith("Test the saved requirement")).uncheck()
    fill("hp-hurdle-", dict(rate=0., years=2, low=20., high=25.))
    assert not result()
    next(c for c in app.checkbox if c.label.startswith("Test sales")).check()
    assert not result()
    fill("hp-hurdle-", plan)
    html = result()
    assert all(text in html for text in ("+$3.00", "+$3.30", "$300.00", "$240.00", "8.33%", "6.67%"))
    fill("hp-hurdle-", dict(years=3))
    assert not result()
    assert saved_hurdles(tmp_path) == stored


def test_valuation_uses_only_current_exact_closes_and_resets_after_evidence_changes():
    from src.holdings_profile import Position, PositionProfile

    sample = _with_references()
    data = _inputs(sample, price=100, eps=4)
    issuer = data["issuer"]
    original = deepcopy(data)
    app = AppTest.from_function(_app, default_timeout=15)
    app.session_state["profile"] = PositionProfile((Position(issuer.ticker, issuer.sec_cik, 2),),
                                                  "2026-10-29", False, (), "v1")
    app.session_state["data"] = data
    app.session_state["coverage"] = "Checked"

    def result():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Required annual EPS" in h.proto.body)

    def inputs():
        return [i for i in app.number_input if i.key and i.key.startswith("hp-hurdle-")]

    assert not result() and len(inputs()) == 4 and all(i.value is None for i in inputs())
    for widget in inputs():
        widget.set_value(dict(years=3, rate=0., low=20., high=25.)[widget.key.rsplit("-", 1)[-1]])
    html = result()
    assert "$5.00" in html and "$4.00" in html and "+7.72%" in html
    assert original == data
    app.session_state["data"] = _inputs(sample, price=105, eps=4)
    assert not result() and all(i.value is None for i in inputs())
    app.session_state["coverage"] = "Over 24h old"
    assert not result() and not inputs()
    app.session_state["coverage"] = "Checked"
    app.session_state["data"]["check"]["last_split"] = "2026-10-01"
    assert not result() and not inputs()
    data["check"].update(close=100.000001, closes=[("2026-10-30", 100.000001)])
    app.session_state["data"] = data
    assert not result() and not inputs()


def test_reapply_owner_inputs_across_a_new_filing_without_claiming_historical_assumptions(pair):
    from src.holdings_profile import Position, PositionProfile
    from src.online_research_context_store import _snapshot

    issuer, prior, current = pair
    data = _inputs((issuer, current), price=30, eps=1)
    data["saves"] = [_snapshot(current), _snapshot(prior)]
    app = AppTest.from_function(_app, default_timeout=15)
    app.session_state["profile"] = PositionProfile((Position(issuer.ticker, issuer.sec_cik, 2),),
                                                  "2026-10-29", False, (), "v1")
    app.session_state["coverage"] = "Checked"
    app.session_state["data"] = deepcopy(data)

    def comparison():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Required growth across annual filings" in h.proto.body)

    assert not comparison()
    fields = {i.key.rsplit("-", 1)[-1]: i for i in app.number_input if i.key and i.key.startswith("hp-hurdle-")}
    for key, amount in dict(years=2, rate=0., low=20., high=25.).items():
        fields[key].set_value(amount)
    table = comparison()
    assert all(t in table for t in ("20.00×", "25.00×", "$1.00", "+7.72%", "$1.50", "+22.47%", "$1.20"))
    assert any("2027-12-31" in c.value and "today’s assumptions" in c.value for c in app.caption)
    assert any("2025-10-30" in m.value and "$0.80" in m.value for m in app.markdown)
    app.number_input(key=fields["rate"].key).set_value(10.)
    table = comparison()
    # Same 2027 year end. The old close compounds for one more price year.
    assert "$1.23" in table and "$1.12" in table and "$1.68" in table
    assert data == app.session_state["data"]
    disputed = deepcopy(current)
    disputed["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    app.session_state["data"]["saves"].insert(1, _snapshot(disputed))
    assert not comparison()
    assert any("Required annual EPS" in h.proto.body for h in app.get("html"))
    assert any("prior-year" in c.value for c in app.caption)
