"""Future operating changes against a locked forecast, entirely in a fictional local profile."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from src import holdings_business_store as store, holdings_expectations as forecasts
from src.holdings_business_history import _unit_bridge
from src.holdings_unit_targets import _interval, _requirements, _targets
from test_holdings_business_history import _control, _flows, _open
from test_holdings_business_store import NOW, _outlook, owner as owner


def _guide(row, low, high):
    return replace(_outlook(), metric=row.metric, definition=row.definition, unit=row.unit,
                   low=low, high=high, excerpt=f"Expected {low} to {high} on this basis.")


def test_unit_requirements_keep_other_sales_separate_and_do_not_round_a_guidance_crossing():
    sales, jobs, *_ = _flows()
    base = _unit_bridge(_flows(), annual=False).periods[-1]
    band = _interval(_guide(jobs, "1200000", "1500000"), jobs)
    assert _interval(_guide(sales, "98", "120"), sales) == (98000000, 120000000)
    assert _requirements(base, 130000000, 22000000, 25, 0, band) == (27000000, 1200000, 72, "All")
    assert _requirements(base, 157000000, 22000000, 25, 0, band) == (0, 1500000, 90, "Part")
    assert _requirements(base, Decimal("157000000.01"), 22000000, 25, 0, band)[-1] == "None"
    assert _requirements(base, 22000000, 22000000, 0, -50, None)[1:] == (0, 0, "Other sales cover target")
    tiny = base._replace(dollars=Decimal(1), quantity=Decimal(3))
    assert _requirements(tiny, 1, 0, 0, 0, (3, 3))[-1] == "All"


def test_adjacent_quarter_uses_latest_guidance_exact_definition_and_open_sales_only():
    sales, jobs, *_ = _flows()
    guide = _guide(jobs, "1000", "2000")
    withdrawn = replace(guide, low="", high="", withdrawn=True, published="2026-05-14")
    lock = forecasts.Expectation(*jobs.identity, guide.start, guide.end, "Revenues", "100", NOW.isoformat())
    entries = [lock, replace(lock, start="2026-04-02"), replace(lock, ticker="OTHER"),
               replace(lock, basis="NetIncomeLoss"), replace(lock, saved_at=(NOW + timedelta(days=1)).isoformat())]
    eligible, current = _targets(sales, entries, (guide, withdrawn), NOW)
    assert eligible == [lock] and _interval(current[(jobs.metric, guide.end)], jobs) is None
    assert _targets(sales, entries, (guide,), NOW + timedelta(days=46)) == ([], {})
    assert _interval(guide, replace(jobs, definition="A different activity.")) is None
    assert _interval(replace(guide, low="0"), jobs) is None


def test_owner_can_stress_one_segment_against_a_locked_range_and_compare_operating_guidance(
        tmp_path, owner, monkeypatch):
    tracked, profile, clock, _ = owner
    sales, jobs, prior, old = _flows()
    for row in (old, jobs, prior, sales):
        clock[0] += timedelta(seconds=1)
        store.save_reading(tmp_path, row, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])
    for guide in (_guide(jobs, "1200000", "1500000"), _guide(sales, "108", "135")):
        clock[0] += timedelta(seconds=1)
        store.save_measure_guidance(tmp_path, guide, profile_revision=profile.revision,
                                    revision=store.load_measure_guidance(tmp_path)[1])
    monkeypatch.setattr(forecasts, "_now", lambda: clock[0])
    forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), None, jobs.identity,
                    guide.start, guide.end, "Revenues", "157000000", low_usd="130000000", high_usd="160000000")

    def original():
        return forecasts.expectations(tmp_path), store.load_measure_guidance(tmp_path), store.load_readings(tmp_path)

    saved = original()
    app = _open(tmp_path, tracked, profile, clock[0])
    _control(app.selectbox, "Compare with another measure").select("Jobs").run()
    _control(app.checkbox, "Compare these measures as dollars per unit").check().run()
    _control(app.checkbox, "Test a future sales target with this activity").check().run()

    def table():
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Sales requirements at my assumptions" in h.proto.body)

    assert not table()
    next(w for w in app.checkbox if "can separate" in w.label).check().run()
    assert not table()
    _control(app.number_input, "All other sales this quarter · USD millions").set_value(22.0).run()
    _control(app.number_input, "Activity change (%)").set_value(25.0).run()
    assert all(s in table() for s in ("$157,000,000.00", "1,500,000.00", "$90.00", "All", "Part", "None",
                                      "−$3,000,000.00"))
    _control(app.number_input, "Average dollars per unit change (%)").set_value(-10.0).run()
    assert "−$13,500,000.00" in table()
    _control(app.selectbox, "Sales target to test").select("Service revenue guidance · 2026-06-30").run()
    assert "$135,000,000.00" in table() and "$157,000,000.00" not in table()
    assert _control(app.number_input, "Activity change (%)").value == 0
    _control(app.selectbox, "Sales target to test").select("My own sales target").run()
    assert not table()
    _control(app.number_input, "Sales for this activity · USD millions").set_value(108.0).run()
    assert "Unknown" in table() and "$108,000,000.00" in table()
    assert original() == saved
