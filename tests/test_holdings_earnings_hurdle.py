"""Owner scenarios with artificial quotes and dated annual earnings."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_earnings_hurdle import required_earnings
from test_holdings_pe_alerts import _inputs
from test_holdings_sales_progress import sales_pair as sales_pair
from test_holdings_valuation import _with_references
from test_holdings_valuation_bridge import pair as pair


def test_opposite_price_growth_and_multiple_edits_can_cancel_with_an_unchanged_exit():
    from src.holdings_earnings_hurdle import _draft_steps

    def steps(draft):
        return _draft_steps(100, 4, date(2026, 12, 31), date(2027, 12, 31), 2, (0, 20, 25), draft)

    rate, multiples = steps((10, 22, 25))
    assert [case[1] for case in rate[1]] == [Decimal("5.5"), Decimal("4.4")]
    assert [case[1] for case in multiples[1]] == [Decimal("5"), Decimal("4.4")]
    assert steps((0, 20, 25)) == []
    assert steps((10, 20, 25))[0][1] == rate[1]
    assert len(steps((0, 22, 25))) == 1
    with pytest.raises(ValueError):
        steps((10, 26, 25))
    combined, = _draft_steps(1e19, 1e19, date(2026, 12, 31), date(2027, 12, 31), 2,
                              (0, 1, 2), (1000, 20, 30))
    assert "Combined only" in combined[0] and combined[1][0][1] == Decimal("5.5e18")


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
    issuer, old, _ = pair
    return _private_setup(tmp_path, monkeypatch, issuer, old, "2025-10-28",
                          datetime(2025, 10, 31, 2, tzinfo=timezone.utc))


def _private_setup(tmp_path, monkeypatch, issuer, old, position_day, locked):
    from src import holdings_hurdle_store as store, online_research_context_store as research
    from test_holdings_profile import _add, _position, _save

    tracked = _add(tmp_path, issuer.ticker, issuer.sec_cik)
    profile = _save(tmp_path, tracked, (_position(tracked[0]),), as_of=position_day)
    now = [locked]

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


def _annual_series(pair):
    """Three synthetic August fiscal years, each with a close before the next 10-K."""
    from src.online_peer_earnings import annual_eps_context
    from test_holdings_valuation_bridge import _inventory
    from test_online_filing_context import _filing

    issuer, _, base = pair
    filings, contexts = [], []
    observations = ((2024, "2025-01-15", "2024-01-16", .5, 15.),
                    (2025, "2025-10-30", "2025-01-15", .8, 20.),
                    (2026, "2026-10-30", "2025-10-30", 1., 30.))
    for year, close, first, eps, price in observations:
        stamp = close + "T22:00:00+00:00"
        ctx = deepcopy(base)
        filings.insert(0, _filing(f"{year}-08-31", f"{year}-10-10", f"0000001001-{year % 100}-000001"))
        ctx.update(observed_at=stamp, filing_inventory=_inventory(issuer, stamp, filings))
        anchor = ctx["filing_inventory"]["latest"]["annual"]
        ctx["filing_coverage"]["current"]["annual"]["anchor"] = anchor
        ctx["price_context"].update(last_price_date=close, close=price, observed_at=stamp)
        peers = ctx["peer_read_through"]
        for row in (peers["subject"], *peers["peers"]):
            row.update(price_date=close, price_history_first_date=first, price_history_last_date=close,
                       price_observed_at=stamp, observed_at=stamp, vendor_observed_at=stamp,
                       period_start=f"{year - 1}-09-01", period_end=anchor["period_end"], filed=anchor["filed"])
        vendor = dict(accession=anchor["accession"], filed=anchor["filed"],
                      source_ref=f"https://finance.yahoo.com/sec-filing/FICT/{anchor['accession']}_{int(issuer.sec_cik)}")
        source = peers["subject_source_context"]
        source.update(vendor_identity_observation=vendor, profile_observed_at=stamp)
        source["annual_versions"] = [{k: anchor[k] for k in ("accession", "form", "period_end", "filed", "accepted_at")}
                                     | {"source_ref": anchor["source_url"]}]
        source["close_date_observation"].update(quote_day=close, close_day=close)
        subject = peers["subject"]
        subject.update(accession=anchor["accession"], filing_ref=anchor["source_url"], eps=eps,
                       price=price, multiple=price / eps, earnings_context={}, vendor_filing=vendor)
        peers["premium_fraction"] = price / eps / peers["peer_median"] - 1
        if contexts:
            old = contexts[-1]["peer_read_through"]["subject"]
            prior = dict(start=old["period_start"], end=old["period_end"], accn=subject["accession"],
                         filed=subject["filed"], form="10-K", val=old["eps"])
            facts = {"facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [prior]}}}}}
            subject["earnings_context"] = annual_eps_context(facts, subject)
        contexts.append(ctx)
    return contexts


def _add_sales(contexts):
    from src.online_research_tools import _scenario_base

    sales = (100_000_000, 125_000_000, 144_000_000)
    for i, context in enumerate(contexts):
        anchor = context["filing_inventory"]["latest"]["annual"]
        observed = context["observed_at"]
        receipt = next(r for r in context["source_receipts"] if r["source"] == "companyfacts_identity")
        receipt["observed_at"] = observed
        coverage = context["filing_coverage"]
        periods = coverage["periods"]["annual"] = {}
        trend = context["business_trend"]
        sample = next(p for p in trend["periods"] if p["kind"] == "annual")
        trend["periods"] = []
        for j in range(i + 1):
            subject = contexts[j]["peer_read_through"]["subject"]
            dates = dict(period_start=subject["period_start"], period_end=subject["period_end"],
                         filed=anchor["filed"], accession=anchor["accession"])
            fields = {name: dict(sample["fields"][name], value=value, observed_at_utc=observed, **dates)
                      for name, value in (("revenue", sales[j]), ("operating_income", sales[j] * (10 + j * 5) // 100))}
            trend["periods"].append(dict(sample, fields=fields, current=i == j, **dates))
            periods[subject["period_end"]] = (coverage["current"]["annual"] if i == j else
                                               dict(status="corroborated", reason="comparative_fact_in_later_known_filing",
                                                    anchor=contexts[j]["filing_inventory"]["latest"]["annual"]))
        context["scenario_base"] = _scenario_base(trend, coverage, context["filing_inventory"])


@pytest.fixture
def multi_year(tmp_path, monkeypatch, pair, request):
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from test_holdings_valuation import PEER_NOW

    issuer = pair[0]
    contexts = _annual_series(pair)
    operating = getattr(request, "param", None)
    if operating:
        _add_sales(contexts)
    first, second, third = contexts
    profile, clock, old, capture = _private_setup(tmp_path, monkeypatch, issuer, first, "2025-01-14",
                                                  datetime(2025, 1, 16, tzinfo=timezone.utc))
    for years in (2, 3):
        save_hurdle(tmp_path, profile.revision, None, saved_hurdles(tmp_path)[1], profile.positions[0].identity,
                    old, (years, 0., 15., 30.), operating=operating)
        clock[0] += timedelta(minutes=1)
    clock[0] = datetime(2025, 10, 31, tzinfo=timezone.utc)
    middle = capture(second)
    clock[0] = PEER_NOW
    data = dict(_inputs((issuer, third)), saves=[capture(third), middle, old])
    app = AppTest.from_function(_app, default_timeout=20)
    for key, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[key] = value
    return app


def test_two_annual_updates_advance_the_saved_path_and_resolve_the_exact_exit(multi_year, tmp_path):
    from src.holdings_hurdle_store import saved_hurdles

    app = multi_year
    saved = saved_hurdles(tmp_path)

    def table(name):
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if name in h.proto.body)

    app.run()
    assert "2 fewer fiscal periods" in table("Change since saving")
    # Original $0.50 base growing to $1.00 over three years gives $0.7937 after two.
    progress = table("EPS progress against the saved path")
    assert all(v in progress for v in ("$0.79", "+$0.21", "$2.00", "+100.00%", "−50.00%"))
    assert any("1 remaining fiscal period." in c.value for c in app.caption)
    assert any("2025-08-31" in m.value and "000000100125000001" in m.value for m in app.markdown)
    next(b for b in app.button if b.label.startswith("Start a draft from this version")).click().run()
    assert next(w.value for w in app.number_input if w.key.endswith("-years")) == 1
    next(w for w in app.selectbox if w.label == "My saved assumptions").select(1).run()
    outcomes = table("Filed EPS against the saved hurdle")
    assert "$1.00" in outcomes and "+$0.50" in outcomes and "$2.00" not in outcomes
    assert not table("Change since saving") and saved_hurdles(tmp_path) == saved


def test_missing_or_disputed_intervening_filing_keeps_only_the_original(multi_year, tmp_path):
    from dataclasses import replace

    from src.holdings_earnings_hurdle import _comparison_path, _original
    from src.holdings_hurdle_store import saved_hurdles
    from src.online_research_context_store import _digest, _snapshot
    from test_holdings_valuation import PEER_NOW

    app = multi_year
    data = app.session_state["data"]
    latest, mid, old = data["saves"]
    record = saved_hurdles(tmp_path)[0][-1]
    issuer, inventory = data["issuer"], data["inventory"]
    pinned = _original(record, issuer, data["saves"], PEER_NOW)

    def check(*middle, first=latest, packet=inventory, version=pinned):
        return _comparison_path(issuer, version, [first, *middle, old], packet,
                                first["context"]["peer_read_through"]["subject"], PEER_NOW)

    app.session_state["data"] = dict(data, saves=[latest, old])
    app.run()
    assert not app.exception and any("adjacent fiscal years" in c.value for c in app.caption)
    tables = "".join(h.proto.body for h in app.get("html"))
    assert "Original earnings requirement" in tables and "EPS progress against the saved path" not in tables
    duplicate = deepcopy(mid["context"])
    duplicate["source_revision"] = "another capture"
    duplicate["peer_read_through"]["subject"]["price_history_first_date"] = "2025-01-16"
    assert "split coverage" in check(_snapshot(duplicate))[1]
    path, issue = check(_snapshot(duplicate), mid)
    assert len(path) == 3 and not issue
    duplicate["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.4, growth_fraction=1.)
    assert "prior-year" in check(mid, _snapshot(duplicate))[1]
    changed = deepcopy(inventory)
    changed["periods"]["annual"].append(dict(mid["context"]["filing_inventory"]["latest"]["annual"],
                                              form="10-K/A", amendment=True))
    assert "annual filing changed" in check(mid, packet=changed)[1]
    future = dict(mid, saved_at=(PEER_NOW + timedelta(seconds=1)).isoformat())
    future.pop("snapshot_sha256")
    future["snapshot_sha256"] = _digest(future)
    assert "observed and saved" in check(future)[1]
    late = replace(record, saved_at="2025-10-11T10:00:00Z")
    assert "after the later filing" in check(mid, version=(late, *pinned[1:]))[1]
    split = deepcopy(latest["context"])
    split["peer_read_through"]["subject"].update(last_split="2025-04-07", price_history_first_date="2025-03-03")
    assert "split" in check(mid, first=_snapshot(split))[1]
    broken = deepcopy(mid["context"])
    broken["peer_read_through"]["subject"]["last_split"] = 1
    assert "split" in check(_snapshot(broken))[1]
    app.session_state["data"] = dict(data, check=dict(data["check"], last_split="2024-12-10"))
    app.run()
    assert not app.exception and any("Monitor records a split" in c.value for c in app.caption)
    assert not any("EPS progress against the saved path" in h.proto.body for h in app.get("html"))
    assert any(w.label == "Annual periods from the filing period end" for w in app.number_input)


def test_sales_pace_eps_compounds_from_the_latest_filing_and_separates_prior_divergence():
    from dataclasses import replace
    from src.holdings_earnings_hurdle import _sales_pace_eps
    from src.holdings_sales_progress import SalesProgress

    progress = SalesProgress(Decimal(100), Decimal(64), Decimal(-36), periods=2)
    # Sales declined 20% per year. Filed EPS rose from 2 to 3 despite the decline.
    prior, gap, exit_eps = _sales_pace_eps(progress, 2., 3., 3)
    assert prior == Decimal("1.28") and gap == Decimal("1.72") and exit_eps == Decimal("1.536")
    assert _sales_pace_eps(progress, 2., 3., 0) is None
    assert _sales_pace_eps(progress, 2., -1., 2) is None
    assert _sales_pace_eps(replace(progress, prior_usd=Decimal("1e-9")), 2., 3., 10) is None


def test_sales_target_turn_does_not_assign_near_ties_to_time_or_repricing():
    from src.holdings_earnings_hurdle import _sales_target_turn

    def turn(first, middle, last):
        return _sales_target_turn("FICT", Decimal(20), Decimal(1), Decimal(first), Decimal(middle), Decimal(last))

    assert turn("0.998", "1.20", "0.95") is None
    assert turn("1.2", "1.1", "1.002") is None
    assert turn("1.2", "1.001", "1.1") is None
    assert "uncertain" in turn("1.2", "1", ".9")[-1]
    assert turn("1.005", "1.005", "0.995")[-1] == "Price cleared the shortfall"
    assert turn(".9", "1.1", ".99")[-1] == "Time created, price cleared the shortfall"
    assert turn(".9", "1.2", "1.5")[-1] == "Time created a shortfall"


def test_eps_operating_comparison_reconciles_a_margin_decline_and_abstains_across_losses():
    from dataclasses import replace
    from src.holdings_earnings_hurdle import _operating_eps_row
    from src.holdings_sales_progress import SalesProgress

    progress = SalesProgress(Decimal(100), Decimal(125), Decimal(25), Decimal(20), Decimal(12))
    # At the earlier $2 EPS, 25% sales growth gives $2.50. Operating income fell from $20 to $15.
    assert _operating_eps_row("FICT", progress, Decimal("2.50"), 1.8) == (
        "FICT", "20.00%", "12.00%", "$2.50", "$1.50", "−$1.00", "$1.80", "+$0.30")
    tiny = replace(progress, prior_margin_pct=Decimal(".001"), current_margin_pct=Decimal(".002"))
    assert _operating_eps_row("FICT", tiny, Decimal("2.50"), 1.8)[1:3] == ("<0.005%", "<0.005%")
    for prior, current in [(None, None), (None, 12), (20, None), (0, 12), (-2, 12), (20, -3),
                           (Decimal("1e-20"), Decimal(12))]:
        changed = replace(progress, prior_margin_pct=prior, current_margin_pct=current)
        assert _operating_eps_row("FICT", changed, Decimal("2.50"), 1.8) is None


@pytest.mark.parametrize("multi_year", [(172.8, 10., 18.)], indirect=True)
def test_multi_year_sales_pace_and_exit_require_every_comparative(multi_year, tmp_path):
    from src.holdings_hurdle_store import saved_hurdles
    from src.online_research_context_store import _snapshot

    app = multi_year
    data = app.session_state["data"]
    latest, mid, old = data["saves"]
    original = saved_hurdles(tmp_path)

    def tables():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html"))

    html = tables()
    goal = next(row for row in html.split("</tr>") if "My sales assumption" in row)
    assert goal.count("+20.00%") == 2 and "0.00 pp" in goal and "+24.00 pp" not in goal
    assert any("+44.00% total" in c.value and "+20.00% per year" in c.value for c in app.caption)
    assert any("Operating margin" in c.value and "+10.00 pp" in c.value for c in app.caption)
    assert any("$0.72" in c.value and "+$0.28" in c.value and "sales" in c.value for c in app.caption)
    sensitivity = next(h.proto.body for h in app.get("html") if "EPS at the recent sales pace" in h.proto.body)
    assert all(v in sensitivity for v in ("$1.20", "$1.00", "+$0.20", "$2.00", "−$0.80", "+80.00 pp"))
    bridge = "Filed EPS versus sales and operating income"
    comparison = next(h.proto.body for h in app.get("html") if bridge in h.proto.body)
    assert all(v in comparison for v in ("10.00%", "20.00%", "$0.72", "$1.44", "+$0.72", "$1.00", "−$0.44"))
    turns = next(h.proto.body for h in app.get("html") if "Time and price changes to the sales scenario gap" in h.proto.body)
    assert "Price created a shortfall" in turns and "15.00×" in turns and "30.00×" not in turns
    # The third 10-K also quotes the first year's figures. A conflicting copy
    # must be checked even though this is not either adjacent comparison.
    extra = deepcopy(latest["context"])
    extra.update(source_revision="other-receipt", peer_read_through={"status": "not_requested"})
    comparative = extra["business_trend"]["periods"][0]["fields"]
    assert comparative["revenue"]["period_end"] == "2024-08-31"
    comparative["operating_income"]["value"] += 1
    app.session_state["data"] = dict(data, saves=[latest, mid, _snapshot(deepcopy(extra)), old])
    html = tables()
    assert "Annual sales since saving" in html and sensitivity in html
    assert bridge not in html
    assert any("Operating margin withheld" in c.value for c in app.caption)
    comparative["revenue"]["value"] += 1
    app.session_state["data"] = dict(data, saves=[latest, mid, _snapshot(extra), old])
    html = tables()
    assert "Annual sales since saving" not in html and "EPS progress against the saved path" in html
    assert "EPS at the recent sales pace" not in html
    next(w for w in app.selectbox if w.label == "My saved assumptions").select(1)
    html = tables()
    assert "Filed EPS against my operating plan" not in html and "Filed EPS against the saved hurdle" in html
    app.session_state["data"] = data
    html = tables()
    assert all(v in html for v in ("Filed EPS against my operating plan", "$0.96", "$0.80", "−$0.16", "+$0.20"))
    assert "EPS at the recent sales pace" not in html
    assert saved_hurdles(tmp_path) == original


def test_sales_growth_sensitivity_uses_both_filings_and_preserves_the_owner_case(sales_pair, private_hurdle):
    from src.online_research_context_store import _snapshot
    from test_holdings_valuation import PEER_NOW

    profile, clock, old, capture = private_hurdle
    clock[0] = PEER_NOW
    issuer, _, current = sales_pair
    data = dict(_inputs((issuer, current)), saves=[capture(current), old])
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(profile=profile, data=data, coverage="Checked").items():
        app.session_state[key] = value

    def change(**fields):
        for widget in app.number_input:
            name = widget.key.rsplit("-", 1)[-1] if widget.key else ""
            if name in fields:
                widget.set_value(fields[name])
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Repeating the last annual sales change" in h.proto.body)

    change()
    assert not change(years=2, rate=0., low=20., high=25.)
    next(c for c in app.checkbox if c.label.startswith("Test sales")).check().run()
    original = deepcopy(data)
    table = change(revenue=.000216, margin=25., shares=.00005)
    assert all(field in table for field in ("20.00×", "25.00×", "+16.42 pp", "+1.49 pp", "32.00%",
                                           "25.60%", "+7.00 pp", "+0.60 pp"))
    assert any("2024-12-31" in c.value and "2025-12-31" in c.value and "+25.00%" in c.value for c in app.caption)
    assert any("Your sales assumption" in c.value and "+20.00%" in c.value for c in app.caption)
    assert data == original
    losses = change(margin=-2.)
    assert "+16.42 pp" not in losses and "32.00%" in losses and "+34.00 pp" in losses
    assert change(margin=25.) == table
    other = deepcopy(current)
    other.update(source_revision="comparative-correction", peer_read_through={"status": "not_requested"})
    prior = next(r for r in other["business_trend"]["periods"] if r["period_end"] == "2024-12-31")
    prior["fields"]["operating_income"]["value"] -= 1
    data["saves"].insert(1, _snapshot(deepcopy(other)))
    assert change() == table
    prior["fields"]["revenue"]["value"] += 1
    data["saves"][1] = _snapshot(other)
    assert not change()
    assert any("Operating requirements at exit" in h.proto.body for h in app.get("html"))
    assert any("Sales comparison withheld" in c.value for c in app.caption)
    data["saves"] = [data["saves"][0]]
    assert not change()


def test_repeating_a_decline_compounds_from_latest_filed_sales_and_keeps_dilution_explicit():
    from dataclasses import replace
    from src.holdings_earnings_hurdle import _repeated_sales
    from src.holdings_sales_progress import SalesProgress

    progress = SalesProgress(Decimal("200000000"), Decimal("100000000"), Decimal(-50))
    cases = [(Decimal("20"), Decimal("2"), Decimal(0)), (Decimal("25"), Decimal("1.6"), Decimal(0))]
    sales, eps, rows = _repeated_sales(progress, 2, cases, (60., 10., 5.))
    assert sales == 25 and eps == Decimal("0.5")
    assert rows[0] == (20, 50, 40, 30, Decimal("-1.5"))
    assert rows[1][2:] == (32, 22, Decimal("-1.1"))
    assert _repeated_sales(progress, 2, cases, (60., 10., 10.))[1] == Decimal("0.25")
    with pytest.raises(ValueError):
        _repeated_sales(replace(progress, prior_usd=Decimal("0.001")), 10, cases, (60., 10., 5.))


def test_draft_growth_requires_consistent_filed_sales_even_in_saves_without_peers(sales_pair, private_hurdle):
    from src.online_research_context_store import _snapshot
    from test_holdings_valuation import PEER_NOW

    profile, clock, _, capture = private_hurdle
    clock[0] = PEER_NOW
    issuer, _, current = sales_pair
    data = dict(_inputs((issuer, current)), saves=[capture(current)])
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(profile=profile, data=data, coverage="Checked").items():
        app.session_state[key] = value

    def edit(**fields):
        for w in app.number_input:
            name = w.key.rsplit("-", 1)[-1] if w.key else ""
            if name in fields:
                w.set_value(fields[name])
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Operating requirements at exit" in h.proto.body)

    edit()
    edit(years=3, rate=0., low=20., high=25.)
    next(c for c in app.checkbox if c.label.startswith("Test sales")).check().run()
    assert "Annual sales growth" in edit(revenue=.00024, margin=25., shares=.00005)
    other = deepcopy(current)
    other.update(source_revision="conflicting-annual-sales", peer_read_through={"status": "not_requested"})
    period = next(r for r in other["business_trend"]["periods"] if r["period_end"] == "2025-12-31")
    period["fields"]["revenue"]["value"] += 1
    data["saves"].append(_snapshot(other))
    table = edit()
    assert "Margin at my sales" in table and "Annual sales growth" not in table
    assert not any("Filed annual revenue" in c.value for c in app.caption)
    assert any("Sales growth unavailable" in c.value for c in app.caption)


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

    def draft(years, rate, low=20., high=25.):
        fields = {i.key.rsplit("-", 1)[-1]: i for i in app.number_input if i.key and i.key.startswith("hp-hurdle-")}
        for key, value in dict(years=years, rate=rate, low=low, high=high).items():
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
    assert not table("EPS progress against the saved path")
    assert not any(b.label == "Save valuation assumptions" for b in app.button)
    now[0] = PEER_NOW
    data["saves"] = [capture(current), old]
    app = open_view(data)
    assert "$1.00" in table("Original earnings requirement")
    html = table("Change since saving")
    assert all(label in html for label in ("As saved", "+7.72%", "Update reported EPS only", "One fewer fiscal",
                                           "Shorten price horizon", "Update close", "$1.50", "+22.47%", "+22.47 pp"))
    progress = table("EPS progress against the saved path")
    for cells in (("20.00×", "$0.86", "$1.00", "+$0.14", "0.00%", "$1.50", "+22.47%"),
                  ("25.00×", "$0.80", "$1.00", "+$0.20", "−10.56%", "$1.20", "+9.54%")):
        assert any(all(cell in row for cell in cells) for row in progress.split("</tr>"))
    assert any("constant annual growth" in c.value and "2027-12-31" in c.value for c in app.caption)
    assert any("20.00× and 25.00×" in c.value and "above the reference" in c.value
               and "faster growth" in c.value for c in app.caption)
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
    draft(2, 10., 24., 30.)
    html = table("Change since saving")
    assert html.index("Update close") < html.index("Draft annual price change") < html.index("Draft exit P/E")
    assert any("Draft annual price change" in row and "$1.68" in row and "20.00×" in row
               for row in html.split("</tr>"))
    assert any("Draft exit P/E" in row and "$1.40" in row and "24.00×" in row for row in html.split("</tr>"))
    assert any("Combined change" in c.value and "lower P/E" in c.value and "upper P/E" in c.value
               for c in app.caption)
    assert progress == table("EPS progress against the saved path") and path.read_bytes() == same_file
    draft(2, 10., 30., 24.)
    assert "Draft annual price change" not in table("Change since saving") and not table("Required annual EPS")
    assert path.read_bytes() == same_file
    draft(2, 10.)
    assert "Use draft assumptions" in table("Change since saving") and "$1.68" in table("Change since saving")
    assert progress == table("EPS progress against the saved path")
    review()
    button().click().run()
    assert not app.exception and app.success
    prior, updated = store.saved_hurdles(tmp_path)[0]
    assert prior == first and updated.inputs == (2, 10, 20, 25)
    assert "$1.68" in table("Original earnings requirement")
    assert not table("EPS progress against the saved path")
    next(s for s in app.selectbox if s.label == "My saved assumptions").select(1).run()
    assert "$1.00" in table("Original earnings requirement") and "$1.50" in table("Change since saving")
    assert progress == table("EPS progress against the saved path")
    app.session_state["coverage"] = "Check needed"
    app.run()
    assert not any(b.label.startswith("Start a draft") for b in app.button)
    assert not app.exception and "$1.00" in table("Original earnings requirement") and not table("Change since saving")
    assert not table("EPS progress against the saved path")
    app.session_state["coverage"] = "Checked"
    app.session_state["data"] = dict(data, saves=data["saves"][:1])
    app.run()
    assert not app.exception and not table("Original earnings requirement") and not table("Change since saving")
    assert any("exact original" in c.value for c in app.caption)
    assert _path(tmp_path).read_bytes() == position_file and store.saved_hurdles(tmp_path)[0] == (first, updated)


def test_first_year_pace_excludes_a_scenario_saved_after_the_period_and_disputed_eps(
        tmp_path, sales_pair, private_hurdle):
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from src.online_research_context_store import _snapshot
    from test_holdings_valuation import PEER_NOW

    issuer, _, current = sales_pair
    profile, clock, old, capture = private_hurdle
    key = profile.positions[0].identity
    save_hurdle(tmp_path, profile.revision, None, None, key, old, (2, 0., 10., 20.))
    clock[0] = datetime(2026, 1, 1, tzinfo=timezone.utc)
    save_hurdle(tmp_path, profile.revision, None, saved_hurdles(tmp_path)[1], key, old, (2, 0., 16., 25.))
    stored = saved_hurdles(tmp_path)
    clock[0] = PEER_NOW
    latest = capture(current)
    data = dict(_inputs((issuer, current)), saves=[latest, old])
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[name] = value

    def progress():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "EPS progress against the saved path" in h.proto.body)

    def sensitivity():
        return "".join(h.proto.body for h in app.get("html") if "EPS at the recent sales pace" in h.proto.body)

    assert not progress() and not sensitivity()
    assert any("saved on or after the fiscal year" in c.value for c in app.caption)
    next(s for s in app.selectbox if s.label == "My saved assumptions").select(1)
    table = progress()
    assert "−$0.26" in table and "+$0.11" in table
    assert all(value in sensitivity() for value in ("$1.25", "+$0.25", "−$0.25", "+25.00 pp"))
    assert any("20.00×" in c.value and "saved target" in c.value and "updated target" in c.value
               for c in app.caption)
    questions = [c.value for c in app.caption if "above the reference" in c.value]
    assert len(questions) == 1 and "20.00×" in questions[0] and "10.00×" not in questions[0]
    conflict = deepcopy(current)
    conflict["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    app.session_state["data"] = dict(data, saves=[latest, _snapshot(conflict), old])
    assert not progress() and not sensitivity() and saved_hurdles(tmp_path) == stored
    assert not any("above the reference" in c.value for c in app.caption)


def test_filed_eps_checks_the_original_one_year_hurdle_only_with_comparable_evidence(
        tmp_path, pair, private_hurdle):
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from src.online_research_context_store import _snapshot
    from test_holdings_valuation import PEER_NOW

    issuer, _, current = pair
    profile, clock, old, capture = private_hurdle
    key = profile.positions[0].identity
    from dataclasses import replace
    from src import holdings_hurdle_store as store

    first = save_hurdle(tmp_path, profile.revision, None, None, key, old, (1, 0., 16., 25.))
    clock[0] = datetime(2025, 12, 31, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        save_hurdle(tmp_path, profile.revision, None, saved_hurdles(tmp_path)[1], key, old, (1, 0., 20., 25.))
    assert saved_hurdles(tmp_path)[0] == (first,)
    # Reopen a legacy version that predates the 10-K but was saved after the fiscal year.
    clock[0] = datetime(2026, 1, 1, tzinfo=timezone.utc)
    late = replace(first, low=20., saved_at=clock[0].isoformat())
    with store._list_directory(tmp_path) as fd:
        store.publish_history(fd, store._FILE, store._SCHEMA, (first, late))
    stored = saved_hurdles(tmp_path)
    clock[0] = PEER_NOW
    latest = capture(current)
    data = dict(_inputs((issuer, current)), saves=[latest, old])
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[name] = value

    def outcome():
        app.run()
        assert not app.exception
        tables = [h.proto.body for h in app.get("html")]
        assert any('aria-label="Original earnings requirement"' in h for h in tables)
        assert not any(b.label.startswith("Start a draft from this version") for b in app.button)
        return "".join(h for h in tables if 'aria-label="Filed EPS against the saved hurdle"' in h)

    assert not outcome()
    next(s for s in app.selectbox if s.label == "My saved assumptions").select(1)
    table = outcome()
    # The original $20 close fixes the hurdles even though the new close is $30.
    assert "$1.00" in table and "$1.20" not in table and "$1.88" not in table
    for cells in (("16.00×", "$1.25", "−$0.25"), ("25.00×", "$0.80", "+$0.20")):
        assert any(all(cell in row for cell in cells) for row in table.split("</tr>"))
    app.session_state["coverage"] = "Check needed"
    assert not outcome()
    app.session_state["coverage"] = "Checked"
    conflict = deepcopy(current)
    conflict["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    app.session_state["data"] = dict(data, saves=[latest, _snapshot(conflict), old])
    assert not outcome()
    split = deepcopy(current)
    split["peer_read_through"]["subject"]["last_split"] = "2025-11-05"
    app.session_state["data"] = dict(data, saves=[_snapshot(split), old])
    assert not outcome()
    assert saved_hurdles(tmp_path) == stored


@pytest.mark.parametrize("margin, planned, sales_effect, residual", [
    (25., "$1.20", "−$0.45", "+$0.25"),
    (0., "$0.00", "$0.00", "+$1.00"),
    (-25., "−$1.20", "+$0.45", "+$1.75"),
])
def test_completed_operating_plan_separates_sales_effect_from_unexplained_eps(
        tmp_path, sales_pair, private_hurdle, margin, planned, sales_effect, residual):
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from src.online_research_context_store import _snapshot
    from test_holdings_valuation import PEER_NOW

    profile, clock, old, capture = private_hurdle
    issuer, _, current = sales_pair
    save_hurdle(tmp_path, profile.revision, None, None, profile.positions[0].identity, old, (1, 0., 20., 25.),
                operating=(.00024, margin, .00005))
    original = saved_hurdles(tmp_path)
    clock[0] = PEER_NOW
    data = dict(_inputs((issuer, current)), saves=[capture(current), old])
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[key] = value

    def bridge():
        app.run()
        assert not app.exception
        tables = [h.proto.body for h in app.get("html")]
        assert any("Filed EPS against the saved hurdle" in t for t in tables)
        return "".join(t for t in tables if 'aria-label="Filed EPS against my operating plan"' in t)

    comparison = bridge()
    assert all(value in comparison for value in (planned, sales_effect, residual, "$1.00"))
    assert any("$240.00" in c.value and "$150.00" in c.value and "−$90.00" in c.value for c in app.caption)
    assert any("cannot separate" in c.value and "share count" in c.value for c in app.caption)
    if margin > 0:
        other = deepcopy(current)
        other.update(source_revision="sales-conflict", peer_read_through={"status": "not_requested"})
        prior = next(r for r in other["business_trend"]["periods"] if r["period_end"] == "2024-12-31")
        prior["fields"]["revenue"]["value"] += 1
        data["saves"].insert(1, _snapshot(other))
        assert not bridge()
        assert any("Sales comparison unavailable" in c.value for c in app.caption)
    assert saved_hurdles(tmp_path) == original


def _annual_share_inspection(issuer, subject):
    from hashlib import sha256
    from src.sec_operating_drivers import _extract
    from test_holdings_valuation import PEER_NOW
    from test_sec_inline_filing import _xml
    from test_sec_operating_drivers import _fact

    tag = "g:WeightedAverageNumberOfDilutedSharesOutstanding"

    def inspect(extra="", *, shares="0.075"):
        unit = '<x:unit id="shares"><x:measure>x:shares</x:measure></x:unit>'
        fact = _fact(tag, "cur", shares, "diluted", "shares")
        xml = (_xml().replace("0000001234", issuer.sec_cik).replace("10-Q", "10-K")
               .replace("2026-04-01", subject["period_start"]).replace("2026-06-30", subject["period_end"])
               .replace("</head>", unit + "</head>").replace("</body>", fact + extra + "</body>")).encode()
        packet = dict(sec_cik=issuer.sec_cik, period_kind="annual", unit="USD", source_url=subject["filing_ref"],
                      observed_at=PEER_NOW.isoformat(), payload_sha256=sha256(xml).hexdigest(),
                      periods=[dict(kind="annual", period_start=subject["period_start"], period_end=subject["period_end"])])
        return _extract(xml, packet)

    return tag, inspect


@pytest.mark.parametrize("multi_year", [(190., 10., 8.)], indirect=True)
def test_company_sales_scenario_separates_margin_and_count_at_both_pe_targets(multi_year):
    from src.holdings_drivers import _inspection_key
    from test_holdings_growth_review import _refresh_series
    from test_holdings_risk_mix import _weight_rows
    from test_sec_operating_drivers import _fact

    app = multi_year
    data = app.session_state.data
    _refresh_series(data)
    subject = data["saves"][0]["context"]["peer_read_through"]["subject"]
    key, scope = _inspection_key(data["issuer"], "annual", data["inventory"]["packet_digest"],
                                  app.session_state.profile.revision)
    tag, inspect = _annual_share_inspection(data["issuer"], subject)

    def compare(extra=""):
        app.session_state[key] = (scope, inspect(extra, shares="18000"))
        app.run()
        assert not app.exception
        html = "".join(h.proto.body for h in app.get("html"))
        return _weight_rows(html, "EPS gaps at the same sales and different share counts")

    rows = compare()
    assert [row[1:7] for row in rows] == [
        ["15.00×", "$172.80", "$2.00", "−$0.80", "−$1.04", "+$0.16"],
        ["30.00×", "$172.80", "$1.00", "+$0.20", "−$0.04", "+$1.16"]]
    assert not compare(_fact(tag, "cur", "8000", "conflict", "shares"))
    assert any("EPS at the recent sales pace" in h.proto.body for h in app.get("html"))


def test_open_plan_rechecks_both_targets_at_the_latest_annual_diluted_share_count(
        tmp_path, sales_pair, private_hurdle):
    from src.holdings_drivers import _inspection_key
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from test_holdings_valuation import PEER_NOW
    from test_holdings_risk_mix import _weight_rows
    from test_sec_operating_drivers import _fact

    profile, clock, old, capture = private_hurdle
    issuer, _, current = sales_pair
    save_hurdle(tmp_path, profile.revision, None, None, profile.positions[0].identity, old, (3, 0., 20., 25.),
                operating=(.00032, 25., .00005))
    original = saved_hurdles(tmp_path)
    clock[0] = PEER_NOW
    data = dict(_inputs((issuer, current)), saves=[capture(current), old])
    subject = current["peer_read_through"]["subject"]
    key, scope = _inspection_key(issuer, "annual", data["inventory"]["packet_digest"], profile.revision)
    tag, inspect = _annual_share_inspection(issuer, subject)
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[name] = value

    def compare():
        app.run()
        assert not app.exception
        html = "".join(h.proto.body for h in app.get("html"))
        return _weight_rows(html, "Exit EPS at the latest diluted share count")

    def requirements():
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Exit requirements at the filed share count")

    assert not compare() and not requirements()
    app.session_state[key] = (scope, inspect())
    assert compare() == [
        ["20.00×", "$1.50", "$1.60", "+$0.10", "$1.07", "−$0.43"],
        ["25.00×", "$1.20", "$1.60", "+$0.40", "$1.07", "−$0.13"]]
    assert requirements() == [
        ["20.00×", "$0.00032", "25%", "$0.000450", "35.157%"],
        ["25.00×", "$0.00032", "25%", "$0.000360", "28.125%"]]
    assert any("20.00× and 25.00×" in c.value and "fall short" in c.value for c in app.caption)
    assert any(b.proto.url == subject["filing_ref"] + "#diluted" for b in app.get("link_button"))
    app.session_state[key] = ("stale", inspect())
    assert not compare() and not requirements()
    app.session_state[key] = (scope, inspect(_fact(tag, "cur", "0.085", "different", "shares")))
    assert not compare() and not requirements()
    assert any("EPS at the recent sales pace" in h.proto.body for h in app.get("html"))
    app.session_state[key] = (scope, inspect())
    app.session_state.coverage = "Missing"
    assert not compare() and not requirements() and saved_hurdles(tmp_path) == original


def test_share_count_requirements_hold_one_input_fixed_and_do_not_round_below_the_target():
    from types import SimpleNamespace
    from src.holdings_earnings_hurdle import _share_count_cases

    fact = SimpleNamespace(value=75_000_000)
    cases = ((20, Decimal("1.5"), 0), (25, Decimal("1.2"), 0))

    def solve(margin):
        plan = SimpleNamespace(operating=(320., margin, 50.))
        return _share_count_cases(plan, cases, fact).requirements

    assert solve(25) == [
        ("20.00×", "$320.00", "25%", "$450.000", "35.157%"),
        ("25.00×", "$320.00", "25%", "$360.000", "28.125%")]
    assert solve(17)[0][-2:] == ("$661.765", "35.157%")
    for margin in (0, -5):
        assert solve(margin)[0][-2:] == ("—", "35.157%")
    assert solve(1e-17)[1][-2:] == ("Outside range", "28.125%")


def test_reversing_a_repeating_eps_target_distinguishes_exactly_enough_from_a_real_shortfall():
    from types import SimpleNamespace
    from src.holdings_earnings_hurdle import _at_horizon, _operating_requirements, _share_count_cases
    from src.holdings_operating_sensitivity import _recovery_cells

    plan = SimpleNamespace(operating=(625, 8, 30))
    fact = SimpleNamespace(value=30_000_000)

    def cases(price):
        return _at_horizon(price, 1, date(2025, 1, 1), date(2026, 1, 1), 1, 0, 6, 12)[2]

    # At 6×, $10 / 6 repeats. The exact requirement is $50 million in earnings on 30 million shares.
    targets = cases(10)
    assert _share_count_cases(plan, targets, fact).requirements[0][-2:] == ("$625.000", "8.000%")
    assert _operating_requirements(targets, *plan.operating)[2][0][-2:] == (625, 8)
    assert _recovery_cells(Decimal(625), Decimal(8), Decimal(30), targets[0][1]) == (
        "$625.000", "8.000%", "+0.000 pp", "30.000")
    higher = cases(10.000000000001)
    assert _share_count_cases(plan, higher, fact).requirements[0][-2:] == ("$625.001", "8.001%")
    assert _recovery_cells(Decimal(625), Decimal(8), Decimal(30), higher[0][1])[:2] == ("$625.001", "8.001%")


def test_displayed_operating_minimums_and_share_limits_stay_on_the_feasible_side():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from src.holdings_earnings_hurdle import _at_horizon, _operating_output, _show_repeated_sales
    from src.holdings_sales_progress import SalesProgress
    from test_holdings_risk_mix import _weight_rows

    tables = []
    st = SimpleNamespace(expander=lambda _: nullcontext(), html=tables.append, caption=lambda _: None,
                         link_button=lambda *a, **kw: None, text=lambda *a, **kw: None)

    def render(price, plan, *, saved=False):
        tables.clear()
        cases = _at_horizon(price, 1, date(2025, 1, 1), date(2026, 1, 1), 1, 0, 6, 12)[2]
        _operating_output(st, cases, plan, {}, 1, base=None, saved=saved)
        return cases

    plan = (600, 6, 30)
    cases = render(10, plan)
    first = _weight_rows("".join(tables), "Operating requirements at exit")[0]
    assert first[3:] == ["$50.00", "$833.334", "8.334%"]
    progress = SalesProgress(Decimal("600e6"), Decimal("600e6"), Decimal(0))
    old = dict(period_end="2024-12-31", filing_ref="https://example.org/prior")
    new = dict(period_end="2025-12-31", filing_ref="https://example.org/current")
    _show_repeated_sales(st, progress, old, new, date(2026, 12, 31), 1, cases, plan)
    assert _weight_rows("".join(tables), "Repeating the last annual sales change")[0][2] == "8.334%"
    render(18, (625, 8, 30), saved=True)
    assert _weight_rows("".join(tables), "Dilution at saved earnings")[0][3] == "16.666"
    render(10, (625, 8, 30))
    assert _weight_rows("".join(tables), "Operating requirements at exit")[0][3:] == ["$50.00", "$625.00", "8.00%"]
    assert _weight_rows("".join(tables), "Dilution at planned earnings")[0][3] == "30.00"
    render(10.000000000001, (625, 8, 30))
    assert _weight_rows("".join(tables), "Operating requirements at exit")[0][3:] == ["$50.001", "$625.001", "8.001%"]
    assert _weight_rows("".join(tables), "Dilution at planned earnings")[0][3] == "29.999"


def test_smaller_filed_count_can_clear_a_target_but_a_near_tie_stays_unclassified():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from src.holdings_earnings_hurdle import _share_count_sensitivity

    captions, tables = [], []
    st = SimpleNamespace(expander=lambda _: nullcontext(), html=tables.append, caption=captions.append,
                         link_button=lambda *args: None)
    # $75 of earnings on 100 planned shares vs 50 from the filing.
    plan = SimpleNamespace(operating=(.0003, 25., .0001))
    subject = {"period_end": "2025-12-31", "filing_ref": "https://example.org/report"}
    cases = ((20, Decimal("1.499"), 0), (25, Decimal("1.1992"), 0))
    _share_count_sensitivity(st, plan, date(2027, 12, 31), subject, cases, SimpleNamespace(value=50, fact_id="shares"))
    assert len(tables) == 1 and "Within $0.005" in tables[0] and "+$0.30" in tables[0]
    assert any("25.00×" in c and "clear the target" in c for c in captions)
    assert not any("20.00×" in c for c in captions)


def test_inspected_annual_denominator_separates_share_count_from_remaining_eps_gap(
        tmp_path, sales_pair, private_hurdle):
    from dataclasses import replace

    from src.holdings_drivers import _inspection_key, checked_annual_drivers, checked_diluted_shares
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from test_holdings_valuation import PEER_NOW
    from test_sec_operating_drivers import _fact

    profile, clock, old, capture = private_hurdle
    issuer, _, current = sales_pair
    save_hurdle(tmp_path, profile.revision, None, None, profile.positions[0].identity, old, (1, 0., 20., 25.),
                operating=(.00024, 25., .00005))
    original = saved_hurdles(tmp_path)
    clock[0] = PEER_NOW
    data = dict(_inputs((issuer, current)), saves=[capture(current), old])
    subject = current["peer_read_through"]["subject"]
    inventory = data["inventory"]
    key, scope = _inspection_key(issuer, "annual", inventory["packet_digest"], profile.revision)
    tag, inspect = _annual_share_inspection(issuer, subject)
    drivers = inspect()

    def read(value, revision=profile.revision, when=PEER_NOW):
        checked = checked_annual_drivers({key: (scope, value)}, issuer, subject, inventory, revision, when)
        return checked_diluted_shares(checked, subject)

    fact = read(drivers)
    assert fact.value == 75
    assert read(inspect(_fact(tag, "cur", "0.085", "different", "shares"))) is None
    assert read(drivers, revision="changed") is None
    assert read(drivers, when=PEER_NOW + timedelta(days=2)) is None
    assert read(replace(drivers, observed_at=(PEER_NOW + timedelta(minutes=1)).isoformat())) is None
    assert read(replace(drivers, source="https://example.org/other")) is None
    for fields in (dict(value=0), dict(unit="USD"), dict(start="2025-01-02"),
                   dict(dimensions=(("ns", "axis", "ns", "product"),)),
                   dict(concept=(fact.concept[0], "CommonStockSharesOutstanding"))):
        assert read(replace(drivers, rows=((replace(fact, **fields), None),))) is None
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[name] = value

    def compare(saved_scope):
        app.session_state[key] = (saved_scope, drivers)
        app.run()
        assert not app.exception
        return next(h.proto.body for h in app.get("html") if "Filed EPS against my operating plan" in h.proto.body)

    html = compare(scope)
    row = next(s for s in html.split("</tr>") if "Use filed diluted shares" in s)
    assert "$0.50" in row and "−$0.25" in row and "+$0.50" in html
    assert any(b.proto.url == subject["filing_ref"] + "#diluted" for b in app.get("link_button"))
    fallback = compare("stale")
    assert "Use filed diluted shares" not in fallback and "+$0.25" in fallback
    drivers = inspect(_fact("g:Revenues", "cur", "0.150", "annual-sales"))
    assert "Use filed diluted shares" in compare(scope)
    drivers = inspect(_fact("g:Revenues", "cur", "0.160", "annual-sales"))
    app.session_state[key] = (scope, drivers)
    app.run()
    assert not app.exception
    tables = "".join(h.proto.body for h in app.get("html"))
    assert "Filed EPS against the saved hurdle" in tables and "Filed EPS against my operating plan" not in tables
    assert any("Sales comparison unavailable" in c.value for c in app.caption)
    drivers = inspect(_fact("g:SalesRevenueGoodsNet", "cur", "0.045", "subtotal"))
    assert "Use filed diluted shares" in compare(scope)
    assert saved_hurdles(tmp_path) == original


def test_pinned_close_survives_long_history_but_amendment_and_split_hold_current_comparison(
        tmp_path, private_hurdle, pair):
    from dataclasses import replace

    from src.holdings_earnings_hurdle import _comparison_path, _original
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
    def issue(saves, row, pinned=original):
        return _comparison_path(issuer, pinned, saves, inventory, row, PEER_NOW)[1]

    assert not issue(history, subject)
    late = replace(record, saved_at=PEER_NOW.isoformat())
    assert "after the later filing" in issue(history, subject, (late, *original[1:]))
    conflict = deepcopy(current)
    conflict["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    history.insert(-1, _snapshot(conflict))
    assert "prior-year" in issue(history, subject)
    history.pop(-2)
    split = deepcopy(current)
    split["peer_read_through"]["subject"]["last_split"] = "2025-11-05"
    assert "split" in issue([_snapshot(split), old], split["peer_read_through"]["subject"])
    inventory["periods"]["annual"].append(dict(old["context"]["filing_inventory"]["latest"]["annual"],
                                                form="10-K/A", amendment=True))
    assert "original filing changed" in issue(history, subject)


def test_operating_versions_preserve_bare_entries_and_reject_partial_or_duplicate_plans(tmp_path, private_hurdle):
    import json

    from src import holdings_hurdle_store as store
    from test_holdings_profile import _path

    profile, clock, old, _ = private_hurdle
    path = _path(tmp_path).with_name(store._FILE)

    def save(operating=None):
        clock[0] += timedelta(seconds=1)
        return store.save_hurdle(tmp_path, profile.revision, None, store.saved_hurdles(tmp_path)[1],
                                 profile.positions[0].identity, old, (3, 0., 20., 25.), operating=operating)

    bare = save()
    previous = json.loads(path.read_bytes())
    assert previous["schema"] == "earnings-hurdles-v1" and bare.operating is None
    for bad in [(1, 2), (1, 2, 3, 4), (0, 1, 1), (1, 1, -1), (1, float("nan"), 1), (1, False, 1), "123"]:
        with pytest.raises(ValueError):
            save(bad)
    assert json.loads(path.read_bytes()) == previous
    with_loss = save((800., -5., 50.))
    newer = save((900., 20., 50.))
    original = path.read_bytes()
    assert json.loads(original)["entries"][0] == previous["entries"][0]
    assert json.loads(original)["schema"] == "earnings-hurdles-v2"
    assert store.saved_hurdles(tmp_path)[0] == (bare, with_loss, newer)
    assert with_loss.operating == (800., -5., 50.) and newer.operating == (900., 20., 50.)
    for duplicate in (None, with_loss.operating, newer.operating):
        with pytest.raises(ValueError):
            save(duplicate)
    assert path.read_bytes() == original


def test_operating_plan_is_opt_in_rechecked_on_edit_and_replayed_only_with_its_original(
        tmp_path, private_hurdle, pair):
    from src import holdings_hurdle_store as store
    from test_holdings_valuation import PEER_NOW

    issuer, _, current = pair
    profile, clock, old, capture = private_hurdle
    data = _inputs((issuer, current))
    initial = dict(data, inventory=old["context"]["filing_inventory"], saves=[old],
                   check=dict(data["check"], close=20., close_date="2025-10-30", closes=[("2025-10-30", 20.)],
                              price_success_at=clock[0].isoformat()))

    def open_view(view):
        app = AppTest.from_function(_app, default_timeout=15)
        for key, value in dict(profile=profile, root=tmp_path, now=clock[0], data=view, coverage="Checked").items():
            app.session_state[key] = value
        app.run()
        assert not app.exception
        return app

    app = open_view(initial)

    def edit(**fields):
        for w in app.number_input:
            name = w.key.rsplit("-", 1)[-1] if w.key else ""
            if name in fields:
                w.set_value(fields[name])
        app.run()
        assert not app.exception

    def button():
        return next(b for b in app.button if b.label == "Save valuation assumptions")

    def approve():
        next(c for c in app.checkbox if c.label.startswith("I reviewed the assumptions")).check().run()
        assert not app.exception and not button().disabled

    edit(years=3, rate=0., low=20., high=25.)
    next(c for c in app.checkbox if c.label.startswith("Test sales")).check().run()
    edit(revenue=900., shares=50., margin=25.)
    approve()
    include = next(c for c in app.checkbox if c.label.startswith("Include sales"))
    assert not include.value
    include.check().run()
    assert button().disabled
    approve()
    edit(margin=20.)
    assert button().disabled and not store.saved_hurdles(tmp_path)[0]
    approve()
    button().click().run()
    assert not app.exception and app.success
    stored = store.saved_hurdles(tmp_path)
    record, = stored[0]
    assert record.operating == (900., 20., 50.)
    clock[0] = PEER_NOW
    data["saves"] = [capture(current), old]
    app = open_view(data)

    def replay():
        return "".join(h.proto.body for h in app.get("html") if "Saved operating assumptions" in h.proto.body)

    assert "+$2.60" in replay() and "+$2.80" in replay()
    def limits(title):
        return "".join(h.proto.body for h in app.get("html") if title in h.proto.body)

    saved_limits = limits("Dilution at saved earnings")
    assert all(x in saved_limits for x in ("180.00", "225.00", "+260.00%", "+350.00%"))
    next(b for b in app.button if b.label.startswith("Start a draft")).click().run()
    assert not app.exception and button().disabled
    assert not next(c for c in app.checkbox if c.label.startswith("Include sales")).value
    copied = {w.key.rsplit("-", 1)[-1]: w.value for w in app.number_input if w.key.startswith("hp-hurdle-")}
    assert copied == dict(years=2, rate=0., low=20., high=25., revenue=900., shares=50., margin=20.)
    def changes():
        return "".join(h.proto.body for h in app.get("html") if "Operating changes at draft requirements" in h.proto.body)

    assert not changes()
    edit(margin=10.)
    assert "+$2.60" in replay()
    assert all(v in changes() for v in ("Earnings margin", "−$1.80", "+$0.30", "+$0.60"))
    assert "Diluted shares" not in changes()
    edit(revenue=1200., shares=80., low=15.)
    assert all(v in changes() for v in ("Sales", "Diluted shares", "15.00×", "+$1.20", "−$2.40", "−$0.90",
                                         "−$0.50", "+$0.30"))
    assert any("My EPS change −$2.10" in t.value for t in app.text)
    assert limits("Dilution at saved earnings") == saved_limits
    draft_limits = limits("Dilution at planned earnings")
    assert all(x in draft_limits for x in ("60.00", "100.00", "−25.00%", "+25.00%"))
    assert button().disabled and store.saved_hurdles(tmp_path) == stored
    assert any("Sales progress unavailable" in c.value for c in app.caption)
    assert not any("Annual sales since saving" in h.proto.body for h in app.get("html"))
    edit(years=3)
    assert not limits("Dilution at planned earnings") and limits("Dilution at saved earnings") == saved_limits
    next(c for c in app.checkbox if c.label.startswith("Test sales")).check().run()
    edit(revenue=1200., margin=10., shares=80.)
    assert not changes()
    app.session_state["data"] = dict(data, saves=data["saves"][:1])
    app.run()
    assert not app.exception and not replay() and store.saved_hurdles(tmp_path) == stored


@pytest.mark.parametrize("margin", [25., 0.])
def test_new_annual_sales_revisit_preserves_the_original_sales_goal_and_isolates_the_new_close(
        tmp_path, sales_pair, private_hurdle, margin):
    from src.holdings_hurdle_store import save_hurdle, saved_hurdles
    from test_holdings_valuation import PEER_NOW

    profile, clock, old, capture = private_hurdle
    issuer, _, current = sales_pair
    save_hurdle(tmp_path, profile.revision, None, None, profile.positions[0].identity, old, (3, 0., 20., 25.),
                operating=(.00024, margin, .00005))
    original = saved_hurdles(tmp_path)
    clock[0] = PEER_NOW
    data = _inputs((issuer, current))
    data["saves"] = [capture(current), old]
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(profile=profile, root=tmp_path, data=data, coverage="Checked").items():
        app.session_state[key] = value

    def progress():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Annual sales since saving" in h.proto.body)

    table = progress()
    assert all(s in table for s in ("My sales assumption", "+25.99%", "+26.49%", "−0.99 pp"))
    assert any("$120.00" in c.value and "$150.00" in c.value and "+25.00%" in c.value for c in app.caption)
    assert any("Operating margin" in c.value and "−4.17%" in c.value and "13.33%" in c.value
               and "+17.50 pp" in c.value and "diluted" in c.value for c in app.caption)
    if margin > 0:
        assert all(s in table for s in ("20.00×", "25.00×", "+15.47%", "+41.42%", "$0.0002", "$0.0003"))
        from src.online_research_context_store import _snapshot
        other = deepcopy(current)
        other.update(source_revision="without-peers", peer_read_through={"status": "not_requested"})
        prior = next(r for r in other["business_trend"]["periods"] if r["period_end"] == "2024-12-31")
        prior["fields"]["operating_income"]["value"] -= 1
        data["saves"].insert(1, _snapshot(deepcopy(other)))
        assert progress() == table
        assert any("Operating margin withheld" in c.value for c in app.caption)
        prior["fields"]["revenue"]["value"] += 1
        data["saves"][1] = _snapshot(other)
        assert not progress()
        assert any("Sales progress unavailable" in c.value for c in app.caption)
        assert any("Saved operating assumptions" in h.proto.body for h in app.get("html"))
    else:
        assert "20.00×" not in table and "+41.42%" not in table
    app.session_state["coverage"] = "Over 24h old"
    assert not progress()
    assert any("Saved operating assumptions" in h.proto.body for h in app.get("html"))
    assert saved_hurdles(tmp_path) == original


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


def test_plan_changes_include_losses_and_separate_margin_from_dilution():
    from decimal import Decimal
    from src.holdings_earnings_hurdle import _operating_steps

    _, _, cases = required_earnings(30, 2, date(2025, 12, 31), date(2026, 7, 2), 2, 0, 15, 20)
    original = (100, -10, 10)
    draft = (200, 0, 20)
    rows = _operating_steps(cases, original, draft)
    assert [row[1] for row in rows] == [-1, -2, 0, 0]
    assert [row[2] for row in rows] == [None, -1, 2, 0]
    assert rows[-1][3:] == (-2, Decimal("-1.5"))
    assert sum(row[2] for row in rows[1:]) == rows[-1][1] - rows[0][1]
    assert _operating_steps(cases, original, original) == ()
    with pytest.raises(ValueError):
        _operating_steps(cases, (1000, 150, 1), (1e20, 1, 1e3))


def test_partial_year_price_growth_is_independent_of_the_number_of_fiscal_periods():
    end, elapsed, cases = required_earnings(80, 2, date(2025, 12, 31), date(2026, 7, 2), 2, -10, 15, 20)
    assert end == date(2027, 12, 31)
    assert float(elapsed) == pytest.approx(1 + 182 / 366)
    for multiple, required, growth in cases:
        assert float(required * multiple) == pytest.approx(80 * .9 ** float(elapsed))
        assert float(2 * (1 + growth / 100) ** 2) == pytest.approx(float(required))


def test_share_limit_holds_earnings_fixed_and_handles_a_shortfall_without_rounding_away_small_counts():
    from src.holdings_earnings_hurdle import _share_limit

    assert _share_limit(Decimal(225), Decimal(5), 50) == (45, -10)
    assert _share_limit(Decimal(225), Decimal(4), 50) == (Decimal("56.25"), Decimal("12.5"))
    assert _share_limit(Decimal(".000054"), Decimal("1.50"), .00005) == (Decimal(".000036"), -28)
    assert _share_limit(Decimal(2), Decimal("0.666666666666666666666666666666666666666666666666666666666667"),
                        3) == (3, 0)
    for earnings in (0, -1):
        assert _share_limit(Decimal(earnings), Decimal(1), 50) is None
    assert _share_limit(Decimal(10), Decimal("1e-25"), 50) is None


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
    dilution = next(h.proto.body for h in app.get("html") if "Dilution at planned earnings" in h.proto.body)
    assert all(x in dilution for x in ("0.000036", "0.000045", "−28.00%", "−10.00%"))
    captions = " ".join(c.value for c in app.caption)
    if different_start:
        assert "Sales growth unavailable" in captions and "Annual sales growth" not in html
    else:
        assert all(s in html for s in ("Annual sales growth", "+41.42%", "+26.49%"))
        assert all(s in captions for s in ("$150.00", "2025-12-31", "2 fiscal periods", "+20.00%"))
        enter(margin=0., revenue=.000096)
        assert not any("Dilution at planned earnings" in h.proto.body for h in app.get("html"))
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
    from test_holdings_valuation_bridge import _saved

    issuer, prior, current = pair
    data = _inputs((issuer, current), price=30, eps=1)
    data["saves"] = [_saved(current), _saved(prior)]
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
    assert all(t in table for t in ("Update reported EPS only", "One fewer fiscal period",
                                    "−7.72 pp", "−7.17 pp", "−3.39 pp", "+22.47 pp"))
    assert table.index("Update reported EPS only") < table.index("One fewer fiscal period") < table.index(
        "Shorten the price horizon") < table.index("Use latest close")
    assert any("25.00×" in c.value and "price reversed" in c.value for c in app.caption)
    assert any("2027-12-31" in c.value and "today’s assumptions" in c.value for c in app.caption)
    assert any("2025-10-30" in m.value and "$0.80" in m.value for m in app.markdown)
    app.number_input(key=fields["rate"].key).set_value(10.)
    table = comparison()
    # Same 2027 year end. The old close compounds for one more price year.
    assert "$1.23" in table and "$1.12" in table and "$1.68" in table
    assert data == app.session_state["data"]
    check = app.session_state["data"]["check"]
    check["closes"].insert(0, ("2025-10-30", 22))
    assert not comparison()
    assert any("saved close disagree on 2025-10-30" in c.value for c in app.caption)
    assert any("Required annual EPS" in h.proto.body for h in app.get("html"))
    check["closes"][0] = ("2025-10-30", 20)
    assert comparison() == table
    check["closes"].pop(0)
    check["last_split"] = "2025-05-01"
    assert not comparison()
    assert any("split on 2025-05-01" in c.value for c in app.caption)
    assert any("Required annual EPS" in h.proto.body for h in app.get("html"))
    check["last_split"] = None
    disputed = deepcopy(current)
    disputed["peer_read_through"]["subject"]["earnings_context"].update(prior_eps=.5, growth_fraction=1.)
    app.session_state["data"]["saves"].insert(1, _saved(disputed))
    assert not comparison()
    assert any("Required annual EPS" in h.proto.body for h in app.get("html"))
    assert any("prior-year" in c.value for c in app.caption)
