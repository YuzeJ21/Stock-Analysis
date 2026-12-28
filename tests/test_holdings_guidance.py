"""Dated owner transcriptions are separate from personal estimates and verified filings."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
import json

import pytest

from src import holdings_guidance as guidance
from src.holdings_expectations import expectations
from src.holdings_profile import load_position_profile
from test_holdings_fundamentals import FICT, KEY, OTHER, _context
from test_holdings_post_earnings import _after_close, _render, review as review
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, _open
from test_online_filing_context import _filing
from test_online_research_tools import reseal_inventory

pytest_plugins = ("test_holdings_review_ui",)


def _guide():
    return guidance.Guidance(*KEY, "2025-07-01", "2025-09-30", "Revenues", "2025-07-15", "110", "125", False,
                             "We expect USD 110 to 125.", "https://example.org/outlook", _NOW.isoformat())


def _refresh(review, checks, inventory):
    stamp = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(inventory).replace(inventory["observed_at"], stamp)))
    checks[KEY]["filing_success_at"] = stamp


def test_transcribe_revise_withdraw_and_compare_only_to_verified_actuals(tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    _refresh(review, checks, review[1][KEY])
    original = load_position_profile("local", tracked, project_root=tmp_path)
    clock = [_NOW - timedelta(seconds=15)]
    monkeypatch.setattr(guidance, "_now", lambda: clock[0])
    app = _open(tmp_path)
    app.radio(key="hp-section").set_value("Financials")

    def run():
        app.session_state["hp-guidance"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Guidance revisions" in h.proto.body)

    def field(group, label):
        return next(w for w in group if w.label == label)

    def source(day, wording, bounds):
        field(app.date_input, "Management publication date").set_value(day)
        field(app.text_input, "Management wording and qualifications").set_value(wording)
        field(app.text_input, "Public issuer source URL").set_value("https://example.org/outlook")
        if bounds:
            field(app.text_input, "Lower bound in full USD").set_value(bounds[0])
            field(app.text_input, "Upper bound in full USD").set_value(bounds[1])
        run()
        assert field(app.button, "Save guidance").disabled

    def confirm():
        field(app.checkbox, "I checked this transcription against the issuer source").check()
        run()
        assert not field(app.button, "Save guidance").disabled

    def save():
        confirm()
        clock[0] += timedelta(seconds=1)
        field(app.button, "Save guidance").click()
        run()
        return run()

    assert not run()
    field(app.date_input, "Guidance quarter starts").set_value(date(2025, 7, 1))
    field(app.date_input, "Guidance quarter ends").set_value(date(2025, 9, 30))
    source(date(2025, 7, 15), _guide().wording, ("110", "125"))
    confirm()
    field(app.text_input, "Upper bound in full USD").set_value("126")
    run()
    assert field(app.button, "Save guidance").disabled
    path = _path(tmp_path).with_name(guidance._FILE)
    assert not path.exists()
    field(app.text_input, "Upper bound in full USD").set_value("125")
    run()
    html = save()
    assert "Retrospective" in html and "$5.00 above" in html and path.stat().st_mode & 0o777 == 0o600
    assert any("Reported $130.00" in b.label and "000000123425000003" in b.proto.url
               for b in app.get("link_button"))
    field(app.selectbox, "Record guidance").select("Update selected quarter")
    run()
    source(date(2025, 8, 15), "Now USD 130 through 145.", ("130", "145"))
    html = save()
    assert "$5.00 above" in html and "Within range" in html
    checks[KEY]["filing_comparison_incomplete"] = True
    assert "Within range" not in run()
    checks[KEY]["filing_comparison_incomplete"] = False
    field(app.selectbox, "Record guidance").select("Withdraw selected guidance")
    run()
    source(date(2025, 9, 1), "We withdraw the range.", None)
    assert "Withdrawn" in save() and any("history only" in c.value for c in app.caption)
    first, second, last = guidance.saved_guidance(tmp_path)[0]
    assert first == replace(_guide(), saved_at=first.saved_at)
    assert second.low == "130" and last.withdrawn and last.low == last.high == ""
    before = path.read_bytes()
    field(app.selectbox, "Guidance for").select((tracked[1].ticker, tracked[1].sec_cik))
    assert not run() and not any(first.wording in t.value for t in app.text)
    assert path.read_bytes() == before and expectations(tmp_path) == ((), None)
    assert original == load_position_profile("local", tracked, project_root=tmp_path)


def test_comparison_blocks_different_basis_issuer_quarter_and_amendment(review, portfolio):
    checks = portfolio[1]
    _refresh(review, checks, review[1][KEY])

    def read(row, issuer=FICT):
        return guidance._actual(issuer, row, review[0][KEY], review[1][KEY], checks[KEY], _NOW)[0]

    row = _guide()
    assert read(row).figures["Revenues"] == 130
    assert not read(row, OTHER)
    assert not read(replace(row, start="2025-07-02"))
    assert not read(replace(row, basis="SalesRevenueNet"))
    assert not read(replace(row, start="2025-10-01", end="2025-12-31"))
    checks[KEY]["filing_success_at"] = _NOW.isoformat()
    assert not read(row)

    def amended(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing(row.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _refresh(review, checks, _context(amended)["filing_inventory"])
    assert not read(row)


def test_post_earnings_uses_only_guidance_on_file_before_the_lock(tmp_path, portfolio, review, monkeypatch):
    from src import holdings_expectations as forecasts

    tracked, checks = portfolio
    _refresh(review, checks, review[1][KEY])
    original = load_position_profile("local", tracked, project_root=tmp_path)
    locked = _NOW.replace(year=2025, month=8, day=20)
    earlier = replace(_guide(), saved_at=(locked - timedelta(seconds=1)).isoformat())
    revision = replace(earlier, published="2025-08-01", low="126", high="134", saved_at=locked.isoformat(),
                       wording="Range of USD 126 to 134.", source="https://example.org/updated")
    later = replace(earlier, published="2025-08-05", low="128", high="129", wording="USD 128 to 129.",
                    saved_at=(locked + timedelta(seconds=1)).isoformat(), source="https://example.org/later")
    with monkeypatch.context() as clock:
        clock.setattr(forecasts, "_now", lambda: locked)
        forecasts._save(tmp_path, tuple(p.identity for p in original.positions), None, KEY,
                        earlier.start, earlier.end, earlier.basis, "127", low_usd="123", high_usd="130")

    def add(row):
        with monkeypatch.context() as clock:
            clock.setattr(guidance, "_now", lambda: guidance._utc_timestamp(row.saved_at))
            guidance._save(tmp_path, original.revision, guidance.saved_guidance(tmp_path)[1], row)

    for row in (earlier, revision, later):
        add(row)
    records = guidance.saved_guidance(tmp_path)
    estimates = expectations(tmp_path)
    app = _open(tmp_path)

    def table():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if "Revenue guidance at estimate lock" in h.proto.body)

    html = table()
    assert "On file at estimate lock" in html and "Same time as lock" in html and "Recorded after lock" in html
    assert html.count("Published earlier") == 2
    assert any("publication" in c.value and "unavailable at lock" in c.value for c in app.caption)
    assert "$2.00 above" in html and "$5.00 above" in html and "$1.00 above" in html
    assert html.count("Within range") == 1
    assert any("Lower bound +$18.00" in t.value and "Upper bound +$4.00" in t.value for t in app.text)
    assert any("Midpoint absolute error $12.50 to $1.50" in t.value for t in app.text)
    threshold = next(t.value for t in app.text if "Equal absolute error" in t.value)
    assert "$126.00" in threshold and "above" in threshold
    assert "My absolute error $3.00" in threshold and "Boundary error $5.00" in threshold
    assert "$2.00 closer" in threshold
    assert "Same side · Gap underestimated by $3.00" in threshold
    separation = next(t.value for t in app.text if "Ranges at lock" in t.value)
    assert "Overlap $123.00 to $125.00" in separation and "Only my range" in separation
    assert "My width $7.00" in separation and "Guidance width $15.00" in separation
    assert {b.proto.url for b in app.get("link_button") if b.label.startswith("Guidance ")} == {
        earlier.source, later.source}
    assert guidance.saved_guidance(tmp_path) == records and expectations(tmp_path) == estimates
    add(replace(earlier, saved_at=(_NOW - timedelta(days=1)).isoformat(), published="2025-09-10",
                withdrawn=True, low="", high="", wording="We withdraw previous guidance."))
    html = table()
    assert "Retrospective" in html and "Withdrawn" in html and "$2.00 above" in html
    assert not any("Latest range vs" in t.value for t in app.text)
    assert not any("Midpoint absolute error" in t.value for t in app.text)
    assert any(t.value == threshold for t in app.text)
    assert any(t.value == separation for t in app.text)
    checks[KEY]["filing_success_at"] = _NOW.isoformat()
    assert not table()
    assert not any("Ranges at lock" in t.value for t in app.text)
    assert not any("Equal absolute error" in t.value for t in app.text)


@pytest.mark.parametrize("amount,label", [
    ("123", "Both ranges"), ("125", "Both ranges"), ("130", "Only my range"),
    ("110", "Only guidance"), ("99", "Neither range"), ("131", "Neither range"),
])
def test_range_outcome_keeps_inclusive_endpoints_and_ignores_withdrawals(amount, label):
    from test_holdings_expectations import ENTRY

    entry = replace(ENTRY, basis="Revenues", usd="127", low_usd="123", high_usd="130")
    row = _guide()
    assert label in guidance._range_outcome(entry, row, Decimal(amount))
    assert not guidance._range_outcome(entry, replace(row, withdrawn=True, low="", high=""), Decimal(amount))
    assert not guidance._range_outcome(replace(entry, low_usd="", high_usd=""), row, Decimal(amount))


def test_personal_coverage_uses_the_range_midpoint_even_when_the_point_is_at_an_endpoint():
    from test_holdings_expectations import ENTRY

    entry = replace(ENTRY, basis="Revenues", usd="10", low_usd="10", high_usd="30")
    guide = replace(_guide(), low="10", high="20")
    for point in ("10", "19", "30"):
        item = replace(entry, usd=point)
        assert "Either alone" in guidance._range_outcome(item, guide, Decimal("25"))
        assert "Both needed" in guidance._range_outcome(item, guide, Decimal("25.01"))
        assert "change from guidance" not in guidance._range_outcome(item, guide, Decimal("20"))


def test_reversal_requires_two_distinct_bounds_and_strictly_opposite_sides():
    row = _guide()
    assert guidance.guidance_reversal(row, 109, 126)
    assert guidance.guidance_reversal(row, 126, 109)
    for start, end in ((110, 126), (126, 110), (109, 125), (125, 109), (108, 109), (130, 126)):
        assert not guidance.guidance_reversal(row, start, end)
    for invalid in (None, replace(row, high=row.low), replace(row, low="", high="", withdrawn=True)):
        assert not guidance.guidance_reversal(invalid, 109, 126)


@pytest.mark.parametrize("start,end,actual,win,detail", [
    ("120", "150", "141", False, "upper bound was closer"),
    ("120", "150", "145", False, "Tied the upper bound"),
    ("120", "150", "145.01", True, "Closer than all three"),
    ("150", "120", "125.01", False, "lower bound was closer"),
    ("150", "120", "125", False, "Tied the lower bound"),
    ("150", "120", "124.99", True, "Closer than all three"),
])
def test_reversed_forecast_scores_the_recall_and_each_bound(start, end, actual, win, detail):
    row = replace(_guide(), low="130", high="140")
    reversal = guidance.guidance_reversal(row, Decimal(start), Decimal(end))
    closer, text = reversal.result(Decimal(actual))
    assert closer is win and detail in text


def test_inside_guidance_uses_an_exact_calculated_reference_and_keeps_ties_separate():
    row = replace(_guide(), low="119.99", high="120.00")
    target = Decimal("119.99")
    assert guidance.inside_midpoint(row, target) == Decimal("119.995")
    assert "below $119.9925" in guidance._inside_test(row, target)
    assert "Tied" in guidance._inside_test(row, target, Decimal("119.9925"))
    assert "Farther by $0.005" in guidance._inside_test(row, target, Decimal("120"))
    assert "Closer by $0.005" in guidance._inside_test(row, target, Decimal("119"))
    assert "same as the calculated midpoint" in guidance._inside_test(
        replace(row, low="120"), Decimal("120"))
    assert not guidance._inside_test(row, Decimal("119.98"))
    assert not guidance._inside_test(replace(row, withdrawn=True, low="", high=""), target)
    assert not guidance._inside_test(None, target)


def test_outside_guidance_uses_nearest_boundary_and_preserves_exact_half_cents():
    row = _guide()
    test = guidance._boundary_test
    assert not test(row, Decimal(110)) and not test(row, Decimal(125)) and not test(row, Decimal(120))
    assert not test(replace(row, low="", high="", withdrawn=True), Decimal(99))
    assert "$109.995" in test(row, Decimal("109.99"))
    assert "below" in test(row, Decimal(100)) and "$105.00" in test(row, Decimal(100))
    assert "Same absolute error" in test(row, Decimal(100), Decimal(105))
    assert "$2.00 farther" in test(row, Decimal(100), Decimal(106))
    assert "$10.00 closer" in test(row, Decimal(100), Decimal(90))
    assert "$5.00 farther" in test(row, Decimal(130), Decimal(120))
    assert "above" in test(replace(row, high=row.low), Decimal(115))


@pytest.mark.parametrize("target,actual,description", [
    ("135", "128", "Same side · Gap overestimated by $7.00"),
    ("135", "130", "Same side · Gap overestimated by $5.00"),
    ("135", "141", "Same side · Gap underestimated by $6.00"),
    ("109.99", "109.995", "Same side · Gap overestimated by $0.005"),
    ("100", "101", "Same side · Gap overestimated by $1.00"),
    ("100", "90", "Same side · Gap underestimated by $10.00"),
    ("105", "105", "Exact estimate"),
    ("100", "110", "Inside guidance"),
    ("130", "110", "Inside guidance"),
    ("100", "125", "Inside guidance"),
    ("130", "109", "Opposite side"),
    ("100", "126", "Opposite side"),
])
def test_guidance_departure_distinguishes_the_side_from_the_size_and_boundary_error(target, actual, description):
    result = guidance._boundary_test(_guide(), Decimal(target), Decimal(actual))
    assert description in result
    if (target, actual) == ("135", "128"):
        assert "$4.00 farther" in result
    if (target, actual) == ("135", "130"):
        assert "Same absolute error" in result


def test_reissued_guidance_starts_a_new_comparison_only_after_it_is_on_file(tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_holdings_expectations import ENTRY

    _refresh(review, portfolio[1], review[1][KEY])
    first = replace(_guide(), saved_at="2025-07-16T00:00:00Z")
    withdrawal = replace(first, published="2025-08-01", saved_at="2025-08-01T14:00:00Z",
                         low="", high="", withdrawn=True, source="https://example.org/withdrawal")
    reissue = replace(first, published="2025-08-05", saved_at="2025-08-05T14:00:00Z",
                      low="128", high="129", source="https://example.org/reissue")
    records = [first, withdrawal, reissue]
    guidance._validate(records)
    entry = replace(ENTRY, basis=first.basis, usd="127", saved_at="2025-07-20T12:00:00Z")
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (tuple(records), (1,)))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: (entry,))
    app = _open(tmp_path)
    _render(app)
    html = next(h.proto.body for h in app.get("html") if "Revenue guidance at estimate lock" in h.proto.body)
    assert "$2.00 above" in html and "$5.00 above" in html and "$1.00 above" in html
    assert not any("Latest range vs" in t.value for t in app.text)
    assert any("withdrawal interrupted" in c.value for c in app.caption)
    assert {b.proto.url for b in app.get("link_button") if b.label.startswith("Guidance ")} == {
        first.source, withdrawal.source, reissue.source}
    records.append(replace(reissue, published="2025-08-15", saved_at="2025-08-16T14:00:00Z",
                           low="129", high="131", source="https://example.org/update"))
    entry = replace(entry, saved_at="2025-08-06T14:00:00Z")
    _render(app)
    assert any("Lower bound +$1.00" in t.value and "Upper bound +$2.00" in t.value for t in app.text)
    assert not any("withdrawal interrupted" in c.value for c in app.caption)
    records[-1] = replace(records[-1], saved_at="2025-09-30T00:00:00Z")
    _render(app)
    assert not any("Latest range vs" in t.value for t in app.text)
    assert any("recorded on or after quarter end" in c.value for c in app.caption)


@pytest.mark.parametrize("low,high,value,explanation", [
    ("0", "30", "30", "The new width alone"),
    ("20", "30", "30", "The new midpoint alone"),
    ("10", "30", "25", "Either change alone"),
    ("10", "30", "30", "Both changes were needed"),
    ("14", "16", "20", "The new width alone"),
    ("13", "15", "20", "Either change alone"),
    ("10", "10", "10", ""),
    ("10", "20.01", "20.01", "Both changes were needed"),
    ("11", "19", "15", ""),
    ("11", "20", "21", ""),
])
def test_guidance_coverage_isolates_width_and_midpoint_at_the_exact_bounds(low, high, value, explanation):
    first = replace(_guide(), low="10", high="20")
    latest = replace(first, low=low, high=high)
    result = guidance.coverage_change(first, latest, Decimal(value))
    if explanation:
        assert result.startswith(explanation)
        assert ("inside" if Decimal(value) > 20 else "outside") in result
    else:
        assert not result


def test_guidance_midpoint_does_not_confuse_range_expansion_with_precision():
    first = replace(_guide(), saved_at="2025-07-16T00:00:00Z")
    last = replace(first, published="2025-08-01", saved_at="2025-08-02T00:00:00Z", low="100", high="135")

    def detail(**updates):
        return guidance._revision_detail([first, replace(last, **updates)], Decimal("130"))

    assert "Range gap $5.00 to $0.00" in detail()
    assert "Midpoint absolute error $12.50 to $12.50" in detail()
    assert "without a closer midpoint" in detail()
    assert "The new width alone" in detail()
    assert "without a closer midpoint" in detail(low="95")
    assert "without a closer midpoint" not in detail(low="125", high="134.99")
    assert "Midpoint absolute error $12.50 to $0.005" in detail(low="125", high="134.99")
    assert "The new midpoint alone" in detail(low="125", high="134.99")
    assert "Midpoint absolute error $12.50 to $0.00" in detail(low="130", high="130")
    assert "Same bounds" in detail(low="110.00", high="125.0")
    assert "Same bounds" not in detail(low="111", high="126")
    assert not detail(saved_at="2025-09-30T00:00:00Z")
    assert not detail(low="", high="", withdrawn=True)
    assert not guidance._revision_detail([first], Decimal("130"))
    assert not guidance._revision_detail([first, last], None)


def test_guidance_integrity_and_revision_order(tmp_path, portfolio, monkeypatch):
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    row = _guide()
    for change in (dict(basis="NetIncomeLoss"), dict(start="2025-06-01"), dict(published=row.end),
                   dict(low="-10"), dict(low="130"), dict(high="140.001"), dict(withdrawn=True),
                   dict(source="https://example.org/facts?user=private"), dict(source="http://example.org/release")):
        with pytest.raises(ValueError):
            replace(row, **change)
    assert guidance._result(row, Decimal("109.99")) == "$0.01 below"
    assert guidance._result(replace(row, low="125"), Decimal(125)) == "Matched"
    withdrawn = replace(row, low="", high="", withdrawn=True)
    with pytest.raises(ValueError):
        guidance._validate((withdrawn,))
    for bad in (row, replace(row, published="2025-06-15"), replace(row, published="2025-08-01", basis="SalesRevenueNet")):
        with pytest.raises(ValueError):
            guidance._validate((row, bad))
    monkeypatch.setattr(guidance, "_now", lambda: _NOW)
    with pytest.raises(ValueError):
        guidance._save(tmp_path, "wrong", None, row)
    guidance._save(tmp_path, profile.revision, None, row)
    with pytest.raises(ValueError):
        guidance._save(tmp_path, profile.revision, None, replace(row, published="2025-08-01"))
    path = _path(tmp_path).with_name(guidance._FILE)
    path.chmod(0o644)
    with pytest.raises(ValueError):
        guidance.saved_guidance(tmp_path)
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    with pytest.raises(ValueError):
        guidance.saved_guidance(tmp_path)


def test_guidance_across_quarters_counts_a_revision_once_and_excludes_withdrawn_and_backfilled_periods(
        tmp_path, portfolio, review, monkeypatch):
    from datetime import datetime
    from src import holdings_expectations as forecasts

    tracked, checks = portfolio
    _refresh(review, checks, review[1][KEY])
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    clock = [None]
    monkeypatch.setattr(guidance, "_now", lambda: clock[0])

    def add(start, end, published, low, high, *, recorded=None, basis="Revenues"):
        clock[0] = datetime.fromisoformat((recorded or published) + "T22:00:00+00:00")
        row = replace(_guide(), start=start, end=end, published=published, low=low, high=high, basis=basis,
                      withdrawn=low == "", saved_at=clock[0].isoformat(), wording="Synthetic release.")
        guidance._save(tmp_path, profile.revision, guidance.saved_guidance(tmp_path)[1], row)

    add("2024-07-01", "2024-09-30", "2024-07-01", "80", "90")
    add("2024-07-01", "2024-09-30", "2024-08-01", "", "")
    add("2025-01-01", "2025-03-31", "2025-02-01", "90", "110", recorded="2025-04-01")
    add("2025-04-01", "2025-06-30", "2025-04-09", "118", "121")
    add("2025-04-01", "2025-06-30", "2025-05-10", "112", "117")
    add("2025-07-01", "2025-09-30", "2025-07-15", "110", "125")
    add("2025-07-01", "2025-09-30", "2025-08-15", "110", "126")
    add("2025-07-01", "2025-09-30", "2025-09-15", "100", "135")
    ids = tuple(p.identity for p in profile.positions)
    for start, end, locked, amount in [
        ("2024-07-01", "2024-09-30", "2024-07-12", "95"),
        ("2025-01-01", "2025-03-31", "2025-02-20", "108"),
        ("2025-04-01", "2025-06-30", "2025-04-20", "122"),
        ("2025-07-01", "2025-09-30", "2025-08-15", "128"),
    ]:
        with monkeypatch.context() as local:
            stamp = datetime.fromisoformat(locked + "T22:00:00+00:00")
            local.setattr(forecasts, "_now", lambda: stamp)
            forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], KEY, start, end, "Revenues", amount)
    forecasts_saved = forecasts.expectations(tmp_path)
    clock[0] = _NOW
    saved = guidance.saved_guidance(tmp_path)
    app = _open(tmp_path)
    app.radio(key="hp-section").set_value("Financials")

    def table():
        app.session_state["hp-guidance"] = True
        app.run()
        assert not app.exception
        return next(h.proto.body for h in app.get("html") if "Management guidance across quarters" in h.proto.body)

    html = table()
    assert html.count("2025-09-30") == 1 and all(s in html for s in (
        "Withdrawal recorded", "Retrospective entry", "+$20.00", "$5.00 above", "Closer", "$3.00 above", "Farther"))
    assert "Midpoint error saved" in html and "$0.00" in html and "−$5.00" in html
    assert any("without a closer midpoint" in t.value for t in app.text)
    assert any("1 of 2 comparable quarters" in c.value and "1 of 2 revised quarters" in c.value for c in app.caption)
    assert any("Both ranges 0 · First only 1 · Latest only 1 · Neither 0" in c.value for c in app.caption)
    assert any("2025-09-30 · Above the original ceiling" in c.value for c in app.caption)
    assert any("2025-06-30 · Above the revised ceiling" in c.value for c in app.caption)

    def departures():
        return "".join(h.proto.body for h in app.get("html") if "Outside guidance at lock" in h.proto.body)

    comparison = departures()
    assert all(s in comparison for s in ("2025-06-30", "2025-09-30", "$125.00", "$121.00",
                                          "Closer by $3.00", "Farther by $1.00", "Inside guidance",
                                          "Same side · Gap underestimated by $2.00"))
    assert all(s not in comparison for s in ("2024-09-30", "2025-03-31", "$126.00", "$135.00"))
    assert any("1 closer · 1 farther · 0 tied" in w.value for w in app.caption)
    assert len([w for w in app.get("link_button") if w.label.startswith("Boundary source")]) == 2
    assert any("Midpoint error fell in 0 of 2" in c.value for c in app.caption)
    with monkeypatch.context() as other:
        # A changed intermediate range was followed by a return to the original bounds.
        rows = (*saved[0][:-1], replace(saved[0][-1], low="110.00", high="125.0"))
        other.setattr(guidance, "saved_guidance", lambda root: (rows, saved[1]))
        assert "Returned to original range · Above → Above → Above" in table() and departures() == comparison
        assert any("0 of 2 comparable quarters" in c.value and "0 of 1 revised quarters" in c.value
                   for c in app.caption)
        assert any("Same bounds" in t.value for t in app.text)
        assert any("Returned to original range" in t.value for t in app.text)
    earlier, later = forecasts_saved[0][-2:]
    entries = [replace(earlier, reason="Retention rose. <script>inert</script>", alternative="Timing shifted."),
               replace(later, saved_at="2025-07-15T22:00:00+00:00")]
    monkeypatch.setattr(guidance, "expectations", lambda root: (tuple(entries), None))

    def coverage():
        table()
        return " ".join(w.value for w in app.caption if "personal estimates" in w.value or "No guidance" in w.value)

    status = coverage()
    assert "1 of 2 quarters paired" in status and "1 outside" in status and "0 inside" in status
    assert "No guidance before lock · 2025-09-30" in status
    assert "$121.00" in departures() and "$125.00" not in departures()
    assert any(entries[0].reason in t.value and entries[0].alternative in t.value for t in app.text)
    assert not any(entries[0].reason in t.value for t in app.markdown)
    entries[:] = [replace(later, usd="125"), replace(earlier, sec_cik="0000099999")]
    status = coverage()
    assert "1 of 2 quarters paired" in status and "0 outside" in status and "1 inside" in status
    assert any("No matching estimate · 2025-06-30" in w.value for w in app.caption)
    assert not departures() and not any(w.label.startswith("Boundary source") for w in app.get("link_button"))
    from test_holdings_risk_mix import _weight_rows
    label = "Inside guidance at lock"
    assert _weight_rows("".join(h.proto.body for h in app.get("html")), label) == [
        ["2025-09-30", "During", "Above", "$125.00", "$117.50", "$130.00", "Closer by $7.50"]]
    assert any(w.label.startswith("Guidance source") and "2025-07-15" in w.label for w in app.get("link_button"))
    entries.clear()
    assert "0 of 2 quarters paired" in coverage() and not departures()
    assert not _weight_rows("".join(h.proto.body for h in app.get("html")), label)
    checks[KEY]["filing_comparison_incomplete"] = True
    held = table()
    assert "Closer" not in held and "Farther" not in held and held.count("Check 10-Q") == 2
    assert not any("First only" in c.value for c in app.caption)
    assert not any("Midpoint absolute error" in t.value for t in app.text)
    assert not departures() and not any("1 closer" in w.value for w in app.caption)
    assert forecasts.expectations(tmp_path) == forecasts_saved
    assert not any("comparable quarters" in c.value for c in app.caption)
    assert guidance.saved_guidance(tmp_path) == saved
