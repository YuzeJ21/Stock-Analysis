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
                        earlier.start, earlier.end, earlier.basis, "127")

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
    assert "$2.00 above" in html and "$5.00 above" in html and "$1.00 above" in html
    assert html.count("Within range") == 1
    assert any("Lower bound +$18.00" in t.value and "Upper bound +$4.00" in t.value for t in app.text)
    assert {b.proto.url for b in app.get("link_button") if b.label.startswith("Guidance ")} == {
        earlier.source, later.source}
    assert guidance.saved_guidance(tmp_path) == records and expectations(tmp_path) == estimates
    add(replace(earlier, saved_at=(_NOW - timedelta(days=1)).isoformat(), published="2025-09-10",
                withdrawn=True, low="", high="", wording="We withdraw previous guidance."))
    html = table()
    assert "Retrospective" in html and "Withdrawn" in html and "$2.00 above" in html
    assert not any("Latest range vs" in t.value for t in app.text)
    checks[KEY]["filing_success_at"] = _NOW.isoformat()
    assert not table()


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
    add("2025-07-01", "2025-09-30", "2025-09-15", "110", "131")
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
        "Withdrawal recorded", "Retrospective entry", "+$6.00", "$5.00 above", "Closer", "$3.00 above", "Farther"))
    assert any("1 of 2 comparable quarters" in c.value and "1 of 2 revised quarters" in c.value for c in app.caption)
    checks[KEY]["filing_comparison_incomplete"] = True
    held = table()
    assert "Closer" not in held and "Farther" not in held and held.count("Check 10-Q") == 2
    assert not any("comparable quarters" in c.value for c in app.caption)
    assert guidance.saved_guidance(tmp_path) == saved
