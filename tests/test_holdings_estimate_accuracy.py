"""Synthetic personal estimates, with signed and absolute differences from direct 10-Q amounts."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
import re

import pytest

from src import holdings_expectations as review
from src.online_research_context_store import _snapshot
from test_holdings_expectations import ENTRY, _held, _open, _path, _record, _text
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context
from test_online_filing_context import _filing


FIRST = replace(ENTRY, start="2025-01-01", end="2025-03-31", saved_at="2024-12-01T12:00:00Z", usd="-6")
SECOND = replace(ENTRY, start="2025-04-01", end="2025-06-30", saved_at="2025-03-12T12:00:00Z", usd="0")
FUTURE = replace(ENTRY, start="2027-01-01", end="2027-03-31", usd="2")


def _seed(tmp_path, monkeypatch, entries):
    _held(tmp_path)
    for row in entries:
        monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(row.saved_at))
        _record(tmp_path, review.expectations(tmp_path)[1], row)
    monkeypatch.setattr(review, "_now", lambda: NOW)


def _summary(app, title="Historical estimate accuracy"):
    panel = next((n.proto.body for n in app.get("html") if title in n.proto.body), "")
    return [re.findall(r"<t[dh][^>]*>([^<]*)</t[dh]>", row)
            for row in re.findall("<tr>(.*?)</tr>", panel)][1:]


def test_preview_shows_a_range_miss_inside_guidance_at_a_strict_threshold(tmp_path, monkeypatch):
    from src import holdings_guidance
    from test_holdings_guidance import _guide

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    guide = replace(_guide(), start=FUTURE.start, end=FUTURE.end, low="143", high="152",
                    published="2026-10-20", saved_at="2026-10-21T12:00:00Z")
    records = [guide]
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(records), None))
    app = _open(tmp_path, NOW.date())
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    app.text_input[0].set_value("148")
    app.text_input[-2].set_value("145")
    app.text_input[-1].set_value("164")

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and not _path(tmp_path).exists()
        return _summary(app, "Draft review condition at key amounts")

    assert not preview()
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Below")
    next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value("144")
    rows = preview()
    assert rows[:3] == [["Guidance low", "$143.00", "Inside", "$2.00 below", "Met"],
                        ["Review threshold", "$144.00", "Inside", "$1.00 below", "Not met"],
                        ["My low", "$145.00", "Inside", "Inside", "Not met"]]
    assert any("inside guidance" in w.value and "$144.00" in w.value for w in app.text)
    next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value("152")
    rows = preview()
    assert [row for row in rows if row[1] == "$152.00"] == [
        ["Review threshold · Guidance high", "$152.00", "Inside", "Inside", "Not met"]]
    assert any("inside your range" in w.value and "$145.00" in w.value for w in app.text)
    records[:] = [replace(guide, withdrawn=True, low="", high="")]
    assert not any("Guidance" in row[0] for row in preview())
    assert not any("inside guidance" in w.value for w in app.text)


def test_new_estimate_checks_losses_without_a_history_and_rechecks_edited_threshold(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date())
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    app.text_input[0].set_value("-5")
    app.text_input[-2].set_value("-10")
    app.text_input[-1].set_value("0")
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Above")
    next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value("0.01")
    next(b for b in app.button if b.label == "Preview before locking").click().run()
    assert not app.exception
    assert _summary(app, "Draft review condition at key amounts")[-1] == [
        "Review threshold", "$0.01", "$0.01 above", "Not met"]
    next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value("0")
    next(b for b in app.button if b.label == "Save my expectation").click().run()
    assert not app.exception and "Preview before locking" in _text(app) and not _path(tmp_path).exists()
    next(b for b in app.button if b.label == "Preview before locking").click().run()
    assert _summary(app, "Draft review condition at key amounts")[-1] == [
        "Review threshold · My high", "$0.00", "Inside", "Not met"]
    next(b for b in app.button if b.label == "Save my expectation").click().run()
    assert not app.exception and app.success and review.expectations(tmp_path)[0][0].review_usd == "0"


def test_draft_outside_guidance_revisits_only_previous_estimates_on_the_same_side(tmp_path, monkeypatch):
    from src import holdings_guidance as guidance
    from src.holdings_profile import load_position_profile
    from test_holdings_guidance import _guide

    tracked = _held(tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    clock = [NOW]
    for module in (review, guidance):
        monkeypatch.setattr(module, "_now", lambda: clock[0])

    def guide(period, day, low, high):
        clock[0] = datetime.fromisoformat(day + "T11:00:00+00:00")
        row = replace(_guide(), start=period.start, end=period.end, published=day, low=low, high=high,
                      wording=f"Range from {low} to {high}.", source=f"https://example.org/{day}",
                      saved_at=clock[0].isoformat())
        guidance._save(tmp_path, profile.revision, guidance.saved_guidance(tmp_path)[1], row)

    def lock(period, amount):
        clock[0] = datetime.fromisoformat(period.saved_at)
        review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, period.start, period.end,
                     "Revenues", amount, reason=f"Original <assumption> for {period.end}.")

    guide(SECOND, "2025-03-10", "118", "121")
    lock(SECOND, "114")
    guide(ENTRY, "2025-06-05", "110", "125")
    lock(ENTRY, "128")
    guide(ENTRY, "2025-07-10", "110", "132")
    guide(FUTURE, "2026-10-29", "130", "140")
    clock[0] = NOW
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    inventory = ctx["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    check = dict(filing_status="checked", filing_success_at=inventory["observed_at"])
    app.session_state["checks"] = {KEY: check}
    app.session_state["inventories"] = {KEY: inventory}
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()

    def preview(amount):
        app.text_input[0].set_value(amount)
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Similar estimates outside guidance")

    rows = preview("150")
    assert rows == [[ENTRY.end, "$128.00", "$125.00", "$130.00", "Same side · Gap underestimated by $2.00",
                     "Closer by $3.00"]]
    assert any("Original <assumption> for 2025-09-30." in t.value for t in app.text)
    assert any(b.proto.url == "https://example.org/2025-06-05" for b in app.get("link_button"))
    assert preview("120")[0][:5] == [SECOND.end, "$114.00", "$118.00", "$120.00", "Inside guidance"]
    assert not preview("140")
    app.session_state["checks"] = {KEY: dict(check, filing_success_at="2026-10-01T08:00:00Z")}
    assert not preview("150")
    assert any("Guidance at preview" in w.value for w in app.text)
    app.session_state["checks"] = {KEY: check}
    assert preview("150")
    app.session_state["incomplete"] = {KEY}
    app.button[0].click().run()
    assert not app.exception and "Recent estimate results changed" in _text(app)
    assert _path(tmp_path).read_bytes() == original and app.text_input[0].value == "150"
    app.session_state["incomplete"] = set()
    assert preview("150")
    # A later backfill removes a quarter from the prospective comparison.
    record = replace(_guide(), published="2025-09-09", saved_at=NOW.isoformat())
    guidance._save(tmp_path, profile.revision, guidance.saved_guidance(tmp_path)[1], record)
    app.button[0].click().run()
    assert not app.exception and "Guidance changed" in _text(app) and _path(tmp_path).read_bytes() == original
    assert not preview("150")
    app.button[0].click().run()
    assert not app.exception and app.success and review.expectations(tmp_path)[0][-1].usd == "150"


def test_in_range_draft_recalls_only_the_same_side_of_the_original_midpoint(tmp_path, monkeypatch):
    from src import holdings_guidance as guidance
    from test_holdings_guidance import _guide

    _seed(tmp_path, monkeypatch, [replace(SECOND, basis="Revenues", usd="119"),
                                 replace(ENTRY, basis="Revenues", usd="130")])
    original = _path(tmp_path).read_bytes()
    old = replace(_guide(), start=SECOND.start, end=SECOND.end, low="118", high="122",
                  published="2025-03-09", saved_at="2025-03-10T12:00:00Z")
    guide = replace(_guide(), low="126", high="130", published="2025-06-10", saved_at="2025-06-11T12:00:00Z")
    revision = replace(guide, low="130", high="141", published="2025-07-20", saved_at="2025-07-21T12:00:00Z")
    future = replace(_guide(), start=FUTURE.start, end=FUTURE.end, low="130", high="140",
                     published="2026-10-29", saved_at="2026-10-29T12:00:00Z")
    records = [old, guide, revision, future]
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (tuple(records), None))
    ctx = _context()
    inv = ctx["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=inv["observed_at"])}
    app.session_state["inventories"] = {KEY: inv}
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()

    def preview(amount):
        app.text_input[0].set_value(amount)
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Similar estimates inside guidance")

    assert preview("140") == [[ENTRY.end, "Before", "Above", "$130.00", "$128.00", "$130.00", "Closer by $2.00"]]
    assert any("above $137.50" in t.value for t in app.text)
    assert preview("134") == [[SECOND.end, "Before", "Below", "$119.00", "$120.00", "$120.00", "Farther by $1.00"]]
    assert not preview("135") and not preview("141")
    records[0] = replace(old, saved_at=SECOND.saved_at)
    assert not preview("134")
    records.append(replace(future, published="2026-10-30", saved_at="2026-10-30T12:00:00Z",
                           withdrawn=True, low="", high=""))
    assert not preview("140")


def test_draft_range_recalls_original_widths_and_rechecks_coverage_without_current_guidance(tmp_path, monkeypatch):
    from src import holdings_guidance as guidance
    from test_holdings_guidance import _guide

    previous = replace(SECOND, basis="Revenues", usd="119", low_usd="116", high_usd="121")
    latest = replace(ENTRY, basis="Revenues", usd="128", low_usd="127", high_usd="129")
    _seed(tmp_path, monkeypatch, [previous, latest])
    original = _path(tmp_path).read_bytes()
    prior = replace(_guide(), start=SECOND.start, end=SECOND.end, low="116", high="118",
                    published="2025-03-09", saved_at="2025-03-10T12:00:00Z")
    guide = replace(_guide(), low="126", high="130", published="2025-06-10", saved_at="2025-06-11T12:00:00Z")
    revision = replace(guide, low="110", high="120", published="2025-07-20", saved_at="2025-07-21T12:00:00Z")
    records = [prior, guide, revision]
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (tuple(records), None))
    ctx = _context()
    inv = ctx["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=inv["observed_at"])}
    app.session_state["inventories"] = {KEY: inv}
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()

    def preview(low="126", high="146"):
        app.text_input[0].set_value("145")
        app.text_input[-2].set_value(low)
        app.text_input[-1].set_value(high)
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Earlier revenue ranges at lock")

    assert not preview("", "")
    rows = preview()
    assert rows == [[ENTRY.end, "$2.00", "$4.00", "$130.00", "Only guidance", "Wider", "My width alone"],
                    [SECOND.end, "$5.00", "$2.00", "$120.00", "Only my range", "Wider", "Both needed"]]
    assert not _summary(app, "Similar estimates outside guidance")
    current = replace(guide, start=FUTURE.start, end=FUTURE.end, low="130", high="140",
                      published="2026-10-20", saved_at="2026-10-29T12:00:00Z")
    records.append(current)
    assert preview() == rows
    assert any("Draft width $20.00 · Guidance width $10.00" in w.value for w in app.text)
    records[2] = replace(revision, withdrawn=True, low="", high="")
    assert preview() == [rows[1]]
    records[0] = replace(prior, saved_at=previous.saved_at)
    assert not preview()


def test_draft_recalls_late_guidance_even_without_a_current_range_and_rechecks_before_save(tmp_path, monkeypatch):
    from src import holdings_guidance as guidance
    from src.holdings_profile import load_position_profile
    from test_holdings_guidance import _guide

    tracked = _held(tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(ENTRY.saved_at))
    review._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, "Revenues", "125")
    monkeypatch.setattr(review, "_now", lambda: NOW)
    clock = [datetime.fromisoformat("2025-07-01T14:00:00+00:00")]
    monkeypatch.setattr(guidance, "_now", lambda: clock[0])

    def transcribe(day):
        row = replace(_guide(), published=day, source=f"https://example.org/{day}", saved_at=clock[0].isoformat())
        guidance._save(tmp_path, profile.revision, guidance.saved_guidance(tmp_path)[1], row)

    transcribe("2025-06-25")
    clock[0] = NOW
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    packet = ctx["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: packet}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=packet["observed_at"])}
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    app.text_input[0].set_value("146")

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Guidance missing from the record at lock")

    assert preview() == [["FICT", ENTRY.end, "2025-06-25", "2025-06-30", "2025-07-01",
                          "Published earlier", "$110.00 to $125.00"]]
    assert "Check for a newer release" in _text(app) and "Guidance at preview" not in _text(app)
    assert any(b.proto.url == "https://example.org/2025-06-25" for b in app.get("link_button"))
    transcribe("2025-06-30")
    next(b for b in app.button if b.label == "Save my expectation").click().run()
    assert "Guidance changed" in _text(app) and app.text_input[0].value == "146"
    assert len(preview()) == 2 and not _summary(app, "Similar estimates outside guidance")
    app.session_state["incomplete"] = {KEY}
    assert not preview() and "Check for a newer release" not in _text(app)


def test_repeat_context_separates_filing_timing_and_requires_mutually_comparable_quarters():
    from datetime import timedelta

    locked = datetime.fromisoformat(ENTRY.saved_at)
    second = replace(SECOND, end="2025-06-16")
    # Both periods can be within fourteen days of a new draft, but fifteen days apart themselves.
    assert all(review.similar_quarter_length(e, date(2027, 1, 1), date(2027, 3, 31)) for e in (ENTRY, second))
    assert not review._comparable_sequence(second, ENTRY)
    assert review._comparable_sequence(replace(second, end="2025-06-17"), ENTRY)
    assert not review._comparable_sequence(replace(SECOND, end=ENTRY.start), ENTRY)
    assert not review._comparable_sequence(ENTRY, SECOND)
    earlier = replace(SECOND, start="2025-03-01", end="2025-05-31")
    assert "before the later lock" in review._repeat_context(earlier, ENTRY, locked - timedelta(seconds=1))
    assert "same time as the later lock" in review._repeat_context(earlier, ENTRY, locked)
    assert "after the later lock" in review._repeat_context(earlier, ENTRY, locked + timedelta(seconds=1))
    figure = review.MatchedEstimate(earlier, Decimal("0"))
    linked = replace(ENTRY, lesson_ref="a" * 64, lesson_change="Revisited pricing")
    note, reason = review._repeat_lesson(figure, linked, locked, (figure, ""))
    assert "could not be verified" in note and not reason
    assert review._repeat_lesson(figure, ENTRY, locked, None) == ("", "")


def test_next_draft_rechecks_recent_errors_even_when_history_is_filtered(tmp_path, monkeypatch):
    from test_holdings_earnings_review import _retained

    _seed(tmp_path, monkeypatch, [replace(FIRST, usd="-9"), replace(SECOND, usd="2")])
    monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(ENTRY.saved_at))
    reason = "Orders may recover <after> supply improves."
    review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, ENTRY.start, ENTRY.end,
                 ENTRY.basis, "15", reason=reason)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    saved = _snapshot(ctx)
    app = _open(tmp_path, NOW.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · " + FIRST.end)
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()

    def labels():
        assert not app.exception
        return [x.label for x in app.expander if x.label.startswith("Recent estimates")]

    assert labels() == ["Recent estimates · FICT · Net income · 3 of 3 verified"]
    assert "last two comparable estimates were too high" in _text(app)
    timing = next(c.value for c in app.caption if "after the later lock" in c.value)
    assert SECOND.end in timing and ENTRY.end in timing and "2025-06-30 16:00:00 UTC" in timing
    assert "earlier release" in timing
    assert all(v in _text(app) for v in ("Difference -2", "Absolute error · USD 2", "000000123425000003/report.htm"))
    assert any(reason in item.value for item in app.text) and not app.text_input[0].value
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    assert not labels() and "last two comparable" not in _text(app)
    next(w for w in app.selectbox if w.label == "US GAAP figure").select(ENTRY.basis).run()
    assert labels()
    app.session_state["incomplete"] = {KEY}
    app.run()
    assert not labels() and "last two comparable" not in _text(app)
    app.session_state["incomplete"] = set()

    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    app.run()
    assert "2 of 3 verified" in labels()[0] and "amendment" in _text(app)
    assert "last two comparable" not in _text(app)
    assert "after the later lock" not in _text(app)
    earlier = _context()
    earlier["business_trend"]["reported_earnings"]["quarterly:" + ENTRY.end]["fields"]["net_income"]["value"] = 20
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["snapshots"] = {KEY: _retained(saved, earlier)}
    app.run()
    assert "2 of 3 verified" in labels()[0] and "conflicting net income" in _text(app)
    assert "last two comparable" not in _text(app)
    app.date_input[0].set_value(date(2026, 10, 1))
    app.date_input[1].set_value(date(2026, 12, 31)).run()
    assert not labels() and _path(tmp_path).read_bytes() == original


def test_repeat_revenue_misses_can_grow_in_dollars_but_shrink_relative_to_each_lock(tmp_path, monkeypatch):
    rows = [replace(SECOND, basis="Revenues", usd="100"), replace(ENTRY, basis="Revenues", usd="109")]
    _seed(tmp_path, monkeypatch, rows)
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()

    def comparisons():
        assert not app.exception
        return [w.value for w in app.caption if "of each estimate" in w.value]

    history, = comparisons()
    assert all(s in history for s in ("FICT", "Revenue", "USD 20.00 → USD 21.00", "20.00% → 19.27%",
                                      "larger in dollars", "smaller as a percentage"))
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · " + SECOND.end)
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    draft, = comparisons()
    assert "20.00% → 19.27%" in draft and "too low" in _text(app)
    app.session_state["checks"][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not comparisons() and _path(tmp_path).read_bytes() == original


def test_repeated_range_hit_can_come_from_moving_the_bounds_without_reducing_error(tmp_path, monkeypatch):
    rows = [replace(FIRST, usd="95", basis="Revenues", low_usd="93", high_usd="99",
                    saved_at="2025-03-01T12:00:00Z"),
            replace(SECOND, usd="115", basis="Revenues", low_usd="114", high_usd="120",
                    saved_at="2025-04-01T12:00:00Z")]
    _held(tmp_path)
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(rows), None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}

    def comparisons():
        app.run()
        assert not app.exception
        return [w.value for w in app.caption if "Earlier range offsets" in w.value]

    assert not comparisons()  # No opportunity to see the earlier 10-Q.
    rows[1] = replace(rows[1], saved_at="2025-06-29T12:00:00Z")
    detail, = comparisons()
    assert all(s in detail for s in ("$113.00 to $119.00", "$1.00 above", "inside the locked range",
                                      "Upper allowance $4.00 → $5.00", "absolute error stayed at $5.00"))
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · " + FIRST.end)
    app.date_input[0].set_value(date(2026, 10, 1))
    app.date_input[1].set_value(date(2026, 12, 31)).run()
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues")
    draft, = comparisons()
    assert "$113.00 to $119.00" in draft and "absolute error stayed at $5.00" in draft
    rows[1] = replace(rows[1], high_usd="119")
    assert not comparisons()
    rows[1] = replace(rows[1], high_usd="120")
    app.session_state["checks"][KEY]["filing_comparison_incomplete"] = True
    assert not comparisons() and not _path(tmp_path).exists()


def test_repeated_range_replay_preserves_signed_asymmetric_offsets_and_strict_filing_order():
    from datetime import timedelta

    older = replace(FIRST, usd="-10", low_usd="-13", high_usd="-8")
    newer = replace(SECOND, usd="1", low_usd="-1.99", high_usd="4")
    locked = datetime.fromisoformat(newer.saved_at)

    def replay(earlier, latest, gap, accepted=locked - timedelta(seconds=1)):
        return review._range_replay(earlier, Decimal(-2), latest, Decimal(gap), accepted)

    detail = replay(older, newer, "-3")
    assert all(s in detail for s in ("−$2.00 to $3.00", "inside the replay", "$0.01 below the locked range",
                                      "Lower allowance $3.00 → $2.99", "absolute error rose by $1.00"))
    assert not replay(older, newer, "-3", locked)
    assert not replay(older, newer, "-2.99")
    assert not replay(older, newer, "-3.01")
    assert not replay(replace(older, low_usd="", high_usd=""), newer, "-3")
    assert not replay(older, replace(newer, low_usd="", high_usd=""), "-3")


def test_repeated_miss_scale_uses_unrounded_ratios_and_excludes_nonpositive_bases_and_losses():
    first = replace(SECOND, basis="Revenues", usd="1000000")
    last = replace(ENTRY, basis="Revenues", usd="2000000")
    scale = review._miss_scale
    assert "smaller as a percentage" in scale(first, Decimal(10), last, Decimal(11))
    assert "same percentage" in scale(first, Decimal(-10), last, Decimal(-20))
    assert "larger as a percentage" in scale(first, Decimal(-10), last, Decimal(-21))
    assert not scale(replace(first, usd="0"), Decimal(100), last, Decimal(100))
    assert not scale(first, Decimal("-1000001"), last, Decimal(-1))
    assert not scale(replace(SECOND, usd="5"), Decimal(2), ENTRY, Decimal(2))


def test_revenue_preview_scales_misses_to_the_draft_and_keeps_zero_estimates_out_of_ratios(tmp_path, monkeypatch):
    from test_holdings_earnings_review import _retained

    rows = [replace(SECOND, basis="Revenues", usd="0"), replace(ENTRY, basis="Revenues", usd="100")]
    _seed(tmp_path, monkeypatch, rows)
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    saved = _snapshot(ctx)
    app = _open(tmp_path, NOW.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()

    def preview(limit):
        for label, amount in (("My expectation in full USD", "200"), ("Lowest expected USD", "180"),
                              ("Highest expected USD", limit), ("Review threshold in full USD", limit)):
            next(w for w in app.text_input if w.label == label).set_value(amount)
        next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Above")
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception
        return _summary(app, "Draft revenue at earlier percentage errors")

    assert preview("240") == [[ENTRY.end, "$100.00", "$130.00", "+30.00%", "$260.00", "$20.00 above", "Met"]]
    fixed = _summary(app, "Draft tested against earlier errors")
    assert len(fixed) == 2 and fixed[0][-3:] == ["$230.00", "Inside", "Not met"]
    assert "1 of 2" in _text(app) and "positive" in _text(app)
    assert f"Scaling changes the range or review result · {ENTRY.end}" in _text(app)
    assert "without meeting your review condition" not in _text(app)
    assert preview("260")[0][-3:] == ["$260.00", "Inside", "Not met"]
    assert "Scaling changes" not in _text(app)
    other = _context()
    period = next(p for p in other["business_trend"]["periods"] if p["period_end"] == ENTRY.end)
    period["fields"]["revenue"]["value"] += 1
    app.session_state["snapshots"] = {KEY: _retained(saved, other)}
    next(b for b in app.button if b.label == "Save my expectation").click().run()
    assert not app.exception and _path(tmp_path).read_bytes() == original
    assert not preview("260") and len(_summary(app, "Draft tested against earlier errors")) == 1


def test_revenue_ratio_uses_the_unrounded_rate_and_tests_the_displayed_cent_value():
    from src.holdings_forecast_revision import _scaled_revenue_row, scaled_revenue_amount

    draft = replace(FUTURE, basis="Revenues", usd="1000", review_when="Above", review_usd="1333.33")
    cells, missed, hit = _scaled_revenue_row(draft, ENTRY.end, Decimal("3"), Decimal("1"))
    assert cells[-3:] == ["+33.33%", "$1,333.33", "Not met"]
    assert not missed and not hit
    assert _scaled_revenue_row(draft, ENTRY.end, Decimal("1"), Decimal("-2")) is None
    assert _scaled_revenue_row(replace(draft, usd="0"), ENTRY.end, Decimal("10"), Decimal("5")) is None
    large = replace(draft, usd="1000000000000000", low_usd="100", high_usd="2000000000000000")
    cells, missed, hit = _scaled_revenue_row(large, ENTRY.end, Decimal("0.01"), Decimal("999999999999.99"))
    assert missed and hit
    assert cells[-3] == "$100,000,000,000,000,000,000,000,000,000.00" and cells[-1] == "Met"
    replay = scaled_revenue_amount(Decimal(large.usd), Decimal("0.01"), Decimal("1e12"))
    assert review._condition_reading(large, replay) == f"{cells[-3]} · Above · Met"


def test_preview_replays_signed_errors_against_the_draft_bounds_and_strict_trigger(tmp_path, monkeypatch):
    from test_holdings_earnings_review import _retained

    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY])
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    saved = _snapshot(ctx)
    app = _open(tmp_path, NOW.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · " + SECOND.end)
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()

    def field(label, amount):
        next(w for w in app.text_input if w.label == label).set_value(amount)

    def submit(button="Preview before locking"):
        next(b for b in app.button if b.label == button).click().run()
        assert not app.exception
        return _summary(app, "Draft tested against earlier errors")

    field("My expectation in full USD", "1.25")
    assert not submit()
    field("Lowest expected USD", "-4.75")
    field("Highest expected USD", "4")
    field("Review threshold in full USD", "1.25")
    direction = next(w for w in app.selectbox if w.label == "Revisit if reported amount is")
    direction.select("Below")
    # Prior signed errors were +3, 0 and -6. A hit inside the range can still cross the threshold.
    assert submit() == [
        [ENTRY.end, "+$3.00", "$4.25", "$0.25 above", "Not met"],
        [SECOND.end, "$0.00", "$1.25", "Inside", "Not met"],
        [FIRST.end, "−$6.00", "−$4.75", "Inside", "Met"],
    ]
    assert "1 outside" in _text(app) and "1 met" in _text(app)
    outside = f"Outside your range without meeting your review condition · {ENTRY.end}"
    inside = f"Inside your range and meeting your review condition · {FIRST.end}"
    assert outside in _text(app) and inside in _text(app)
    assert not _summary(app, "Draft revenue at earlier percentage errors")
    assert _path(tmp_path).read_bytes() == original
    other = _context()
    other["business_trend"]["reported_earnings"]["quarterly:" + ENTRY.end]["fields"]["net_income"]["value"] = 20
    app.session_state["snapshots"] = {KEY: _retained(saved, other)}
    app.run()  # A rerun between preview and submission must not approve changed evidence.
    submit("Save my expectation")
    assert "Preview before locking" in _text(app) and _path(tmp_path).read_bytes() == original
    rows = submit()
    assert len(rows) == 2 and rows[0][0] == SECOND.end and "2 of 3" in _text(app)
    assert outside not in _text(app) and inside in _text(app)
    submit("Save my expectation")
    assert app.success
    final = review.expectations(tmp_path)[0][-1]
    assert (final.usd, final.low_usd, final.high_usd, final.review_usd) == ("1.25", "-4.75", "4", "1.25")


def test_expired_filing_keeps_history_but_cannot_confirm_a_preview_or_supply_new_errors(tmp_path, monkeypatch):
    from datetime import timedelta
    import json
    from test_online_research_tools import reseal_inventory

    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY])
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    packet = ctx["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end))

    def use(data, status="Checked", stamp=None):
        app.session_state["inventories"] = {KEY: data}
        app.session_state["coverage"] = {KEY: status}
        app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=stamp or data["observed_at"])}
        app.run()
        assert not app.exception

    def submit(label="Preview before locking"):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Draft tested against earlier errors")

    use(packet)
    history = _summary(app)
    assert history
    for label, value in (("My expectation in full USD", "12"), ("Lowest expected USD", "10"),
                         ("Highest expected USD", "14")):
        next(w for w in app.text_input if w.label == label).set_value(value)
    assert len(submit()) == 3
    use(packet, "Over 24h old")
    assert _summary(app) == history and not any(w.label.startswith("Recent estimates") for w in app.expander)
    submit("Save my expectation")
    assert "Preview before locking" in _text(app) and app.text_input[0].value == "12"
    assert not submit() and "Refresh filings" in _text(app)
    use(packet, stamp=(NOW - timedelta(hours=1)).isoformat())
    assert not submit()
    expired = (NOW - timedelta(hours=24, seconds=1)).isoformat()
    use(reseal_inventory(json.loads(json.dumps(packet).replace(packet["observed_at"], expired))))
    assert not submit() and _summary(app) == history
    use(packet)
    assert len(submit()) == 3


def test_short_draft_keeps_the_latest_slot_but_excludes_incomparable_drivers_and_misses(tmp_path, monkeypatch):
    estimates = [FIRST, replace(SECOND, usd="2"), replace(ENTRY, usd="16")]
    rows = [r for e in estimates for r in (e, replace(e, basis="Revenues", usd="115"))]
    _held(tmp_path)
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end))
    app.date_input[0].set_value(date(2027, 1, 14)).run()
    title = "Revenue and margin effects on past income estimates"
    # The latest interval differs by 15 days. The next two differ by 14 and 13.
    assert not app.exception and any("2 of 3 verified" in w.label for w in app.expander)
    assert "last two comparable estimates" not in _text(app) and "more than 14 days" in _text(app)
    assert _summary(app, title)[0][:2] == [ENTRY.end, "No verified pair"]
    assert _summary(app, title)[1][1] == "Revenue"
    app.date_input[0].set_value(date(2027, 1, 20)).run()
    assert not app.exception and not _summary(app, title)
    assert any("0 of 3 verified" in w.label for w in app.expander)
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start)).run()
    assert "last two comparable estimates were too high" in _text(app)
    assert _summary(app, title)[0][1] == "Revenue" and not _path(tmp_path).exists()


def test_draft_separates_unflagged_past_misses_from_dollar_and_scaled_replays(tmp_path, monkeypatch):
    _held(tmp_path)
    for entry, amount, low, high, side, threshold in (
        (FIRST, "110", "105", "115", "", ""),
        (SECOND, "110", "105", "115", "Above", "119"),
        (ENTRY, "100", "90", "105", "Above", "130"),
    ):
        monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(entry.saved_at))
        review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, entry.start, entry.end,
                     "Revenues", amount, low_usd=low, high_usd=high, review_when=side, review_usd=threshold)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    app.text_input[0].set_value("200")
    app.text_input[-2].set_value("180")
    app.text_input[-1].set_value("225")
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Above")

    def preview(threshold):
        next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value(threshold)
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Earlier range misses and draft review conditions")

    assert preview("230") == [
        [ENTRY.end, "$130.00", "$25.00 above", "Above $130.00", "Not met", "Outside · Not met", "Outside · Met"],
        [SECOND.end, "$120.00", "$5.00 above", "Above $119.00", "Met", "Inside · Not met", "Inside · Not met"]]
    assert "Still outside without review at the same dollar error" in _text(app)
    assert preview("225")[0][-2:] == ["Outside · Met", "Outside · Met"]
    assert "Still outside without review" not in _text(app)
    app.session_state["incomplete"] = {KEY}
    assert not preview("230")


def test_review_date_compares_original_acceptance_lags_and_skips_incomplete_filings(tmp_path, monkeypatch):
    _held(tmp_path)
    for entry, due in ((FIRST, "2025-05-02"), (SECOND, "2025-08-01"), (ENTRY, "2025-10-31")):
        monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(entry.saved_at))
        review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, entry.start, entry.end,
                     entry.basis, entry.usd, review_when="Below", review_usd="5", review_by=due)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["checks"] = {KEY: dict(filing_status="checked",
                                             filing_success_at=ctx["filing_inventory"]["observed_at"])}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert "10-Q accepted 2025-11-01 UTC · After review date" in _text(app)
    assert "10-Q accepted 2025-08-01 UTC · On review date" in _text(app)
    assert "10-Q accepted 2025-05-01 UTC · Before review date" in _text(app)
    app.text_input[0].set_value("5")
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Below")
    next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value("4")

    def timing(due):
        next(w for w in app.date_input if w.label == "Review by (optional)").set_value(due)
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, "Review date compared with earlier 10-Q timing")

    assert timing(None) == []
    assert timing(date(2027, 5, 1)) == [
        [ENTRY.end, "2025-11-01", "32", "Longer"],
        [SECOND.end, "2025-08-01", "32", "Longer"],
        [FIRST.end, "2025-05-01", "31", "Same"]]
    assert "2 of 3" in _text(app) and "31 calendar days" in _text(app)
    assert [r[-1] for r in timing(date(2027, 5, 2))] == ["Same", "Same", "Shorter"]
    app.session_state["incomplete"] = {KEY}
    assert not timing(date(2027, 5, 2))
    assert "After review date" not in _text(app) and "result currently unverified" in _text(app)


def test_replay_excludes_different_issuers_timing_concepts_and_quarter_lengths():
    draft = replace(FUTURE, saved_at=NOW.isoformat(), review_when="Above", review_usd="3")
    ctx = _context()
    snapshot = _snapshot(ctx)
    entries = [FIRST, SECOND, ENTRY, replace(ENTRY, saved_at="2025-07-01T12:00:00Z"),
               replace(ENTRY, sec_cik=OTHER.sec_cik), replace(ENTRY, basis="ProfitLoss")]

    def replay(row):
        return review._error_replay(FICT, entries, row, snapshot, ctx["filing_inventory"], NOW)

    receipt = replay(draft)
    assert receipt[1] == 3 and [case[1] for case in receipt[2]] == [3, 0, -6]
    assert replay(replace(draft, sec_cik=OTHER.sec_cik)) == ()
    assert replay(replace(draft, start="2027-01-20")) == ()
    assert replay(replace(draft, review_usd="3.00")) == receipt
    assert replay(replace(draft, review_usd="3.01")) != receipt


def test_submit_rechecks_recent_estimates_and_keeps_the_draft_on_a_new_conflict(tmp_path, monkeypatch):
    from test_holdings_earnings_review import _retained

    _seed(tmp_path, monkeypatch, [replace(SECOND, usd="2"), replace(ENTRY, usd="16")])
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    saved = _snapshot(ctx)
    app = _open(tmp_path, NOW.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert "last two comparable estimates were too high" in _text(app)
    app.text_input[0].set_value("19")
    app.text_input[1].set_value("Order mix changed.")
    other = _context()
    other["business_trend"]["reported_earnings"]["quarterly:" + ENTRY.end]["fields"]["net_income"]["value"] = 20
    app.session_state["snapshots"] = {KEY: _retained(saved, other)}
    app.button[0].click().run()
    assert not app.exception and _path(tmp_path).read_bytes() == original
    assert "Recent estimate results changed" in _text(app) and "last two comparable" not in _text(app)
    assert [w.value for w in app.text_input[:2]] == ["19", "Order mix changed."]
    app.button[0].click().run()
    assert not app.exception and app.success
    rows, _ = review.expectations(tmp_path)
    assert len(rows) == 3 and rows[-1].usd == "19" and rows[-1].reason == "Order mix changed."


@pytest.mark.parametrize("second,latest,direction", [("-4", "10", "low"), ("0", "10", ""), ("3", "10", "")])
def test_draft_direction_needs_both_recent_misses_and_identical_scope(tmp_path, monkeypatch, second, latest, direction):
    rows = [replace(SECOND, usd=second), replace(ENTRY, usd=latest)]
    other = [replace(ENTRY, sec_cik=OTHER.sec_cik), replace(ENTRY, basis="ProfitLoss"),
             replace(ENTRY, saved_at="2025-07-01T10:00:00Z"), FUTURE]
    assert review._comparable_estimates(rows + other, KEY, date(2027, 1, 1), ENTRY.basis, NOW) == rows[::-1]
    _seed(tmp_path, monkeypatch, rows)
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert not app.exception and any("2 of 2 verified" in x.label for x in app.expander)
    assert ("last two comparable estimates" in _text(app)) == bool(direction)
    if direction:
        assert "too " + direction in _text(app)


def test_repeat_miss_rechecks_the_exact_lesson_even_without_an_amount_change(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    ctx = _context()
    lesson = _outcome(ticker="FICT", profile_key="local")
    ref = lessons.lesson_reference(lesson)
    rows = [FIRST, replace(ENTRY, usd="15", lesson_ref=ref, lesson_change="Rechecked <pricing>")]
    matched = review.MatchedEstimate(FIRST, Decimal("-12"))
    source = matched

    def resolve(*args, **kwargs):
        if kwargs.get("reference") == ref and source:
            assert kwargs["locked_at"] == datetime.fromisoformat(ENTRY.saved_at)
            return source, lesson, ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]

    monkeypatch.setattr(lessons, "_previous_lesson", resolve)
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(rows), None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    linked = f"You linked the {FIRST.end} lesson"
    assert linked in _text(app) and "No earlier amount recorded" in _text(app)
    source = replace(matched, reported=Decimal("-11"))
    app.run()
    assert linked not in _text(app) and "could not be verified" in _text(app)
    source = replace(matched, entry=replace(FIRST, end="2024-03-31", start="2024-01-01",
                                            saved_at="2023-12-25T12:00:00Z"))
    app.run()
    assert linked not in _text(app) and "a different quarter" in _text(app)

    source = matched
    rows[1] = replace(rows[1], before_lesson_usd="15.00")
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · " + FIRST.end)
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert linked in _text(app) and "You kept the same amount" in _text(app)
    assert not _summary(app, "Recent revisions by direction")
    assert any("Rechecked <pricing>" in t.value for t in app.text)
    assert "<pricing>" not in _text(app)
    rows[1] = replace(rows[1], before_lesson_usd="")
    app.run()
    assert linked in _text(app) and "No earlier amount recorded" in _text(app)
    source = None
    app.text_input[0].set_value("20")
    next(w for w in app.button if w.label == "Save my expectation").click().run()
    assert not app.exception and not _path(tmp_path).exists()
    assert linked not in _text(app) and "Recent estimate results changed" in _text(app)
    assert app.text_input[0].value == "20"


def test_repeat_misses_follow_fiscal_order_and_open_the_exact_held_quarter(tmp_path, monkeypatch):
    from test_verified_workbench_evidence import _other_issuer

    _held(tmp_path)
    second = OTHER.ticker, OTHER.sec_cik
    ctx = _context()
    other = _other_issuer(ctx)
    rows = [FIRST, replace(SECOND, usd="2", low_usd="0", high_usd="4"),
            replace(ENTRY, usd="15", low_usd="14", high_usd="16"),
            replace(FIRST, ticker=second[0], sec_cik=second[1], usd="-15"),
            replace(SECOND, ticker=second[0], sec_cik=second[1], usd="-1", saved_at="2025-05-30T12:00:00Z"),
            replace(FIRST, ticker=second[0], sec_cik=second[1], usd="95", basis="Revenues"),
            replace(SECOND, ticker=second[0], sec_cik=second[1], usd="115", basis="Revenues",
                    saved_at="2025-03-14T12:00:00Z")]
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(rows), None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx), second: _snapshot(other)}, (FICT, OTHER))
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"], second: other["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked", second: "Checked"}
    app.session_state["checks"] = {k: dict(filing_success_at=v["observed_at"], filing_status="checked")
                                   for k, v in app.session_state["inventories"].items()}
    app.run()
    title = "Repeated forecast misses"
    assert not app.exception
    assert _summary(app, title) == [
        ["FICT", "Net income", "Before", "Too high", SECOND.end, "−$2.00", "Inside", ENTRY.end, "−$2.00", "Below",
         "No"],
        ["MOCK", "Revenue", "Before", "Too low", FIRST.end, "+$5.00", "No range", SECOND.end, "+$5.00",
         "No range", "No"]]
    rows[5] = replace(rows[5], saved_at="2025-03-01T12:00:00Z")
    rows[6] = replace(rows[6], saved_at="2025-06-29T12:00:00Z")
    app.run()
    assert _summary(app, title)[1][-1] == "Yes"
    app.session_state["checks"][second]["filing_success_at"] = "2025-01-01T12:00:00Z"
    app.run()
    assert len(_summary(app, title)) == 1
    app.session_state["checks"][second]["filing_success_at"] = other["filing_inventory"]["observed_at"]
    app.session_state["incomplete"] = {second}
    app.run()
    assert len(_summary(app, title)) == 1
    # An unresolved latest forecast must block the pattern, even when both preceding forecasts missed.
    rows.append(replace(ENTRY, start="2025-10-01", end="2025-12-31", saved_at="2025-09-15T12:00:00Z"))
    app.run()
    assert not _summary(app, title)
    rows.pop()
    rows[2] = replace(rows[2], usd="14", low_usd="13")
    app.run()
    assert _summary(app, title)[0][-2] == "Inside"
    picker = next(w for w in app.selectbox if w.label == "Inspect a repeated miss")
    picker.select("FICT · " + SECOND.end).run()
    assert not app.exception and not _summary(app, title)
    assert next(w for w in app.selectbox if w.label == "Saved expectations").value == "FICT · " + SECOND.end
    assert not _path(tmp_path).exists()


def test_signed_and_absolute_errors_include_losses_zeroes_and_offsetting_misses(tmp_path, monkeypatch):
    # Reported -12, 0 and 13 against -6, 0 and 10. A positive-only ratio would miss two quarters.
    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY, FUTURE])
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert _summary(app) == [["FICT", "Net income", "Before", "3 of 3", ENTRY.end, "-1.00", "3.00", "1 / 1 / 1"]]
    assert "2025-03-31" in _text(app) and "2025-09-30" in _text(app)
    assert "Reported USD -12" in _text(app) and "Reported USD 0" in _text(app)
    assert "000000123425000003/report.htm" in _text(app)
    picker = next(item for item in app.selectbox if item.label == "Saved expectations")
    picker.select("FICT · 2025-09-30").run()
    assert not app.exception and not _summary(app)
    assert "Difference +3" in _text(app) and "Reported USD -12" not in _text(app)
    assert _path(tmp_path).read_bytes() == original


def test_definition_and_timing_stay_separate_and_unmatched_periods_stay_in_coverage(tmp_path, monkeypatch):
    rows = [FIRST, replace(FIRST, basis="Revenues", usd="90"), SECOND,
            replace(SECOND, basis="SalesRevenueNet", usd="100"), replace(ENTRY, basis="Revenues", usd="134"),
            replace(ENTRY, saved_at="2025-07-09T09:00:00Z"), replace(FUTURE, start="2025-10-01",
                end="2025-12-31", saved_at="2025-09-30T12:00:00Z")]
    _seed(tmp_path, monkeypatch, rows)
    snapshots = {KEY: _snapshot(_context())}
    app = _open(tmp_path, NOW.date(), snapshots)
    table = _summary(app)
    assert len(table) == 4
    assert ["FICT", "Net income", "Before", "2 of 3", SECOND.end, "-3.00", "3.00", "1 / 1 / 0"] in table
    assert ["FICT", "Net income", "During", "1 of 1", ENTRY.end, "+3.00", "3.00", "0 / 0 / 1"] in table
    assert ["FICT", "Revenue", "Before", "2 of 2", ENTRY.end, "+3.00", "7.00", "1 / 0 / 1"] in table
    assert ["FICT", "Revenue · net sales", "Before", "0 of 1", "—", "—", "—", "—"] in table
    assert "No matching dates and US GAAP figure" in _text(app) and "No matching direct 10-Q" in _text(app)
    for other in (OTHER, replace(FICT, sec_cik=OTHER.sec_cik)):
        assert not _summary(_open(tmp_path, NOW.date(), snapshots, (other,)))


def test_direction_review_excludes_ties_opposite_moves_and_flat_results_even_with_losses():
    from src.holdings_forecast_revision import _overshoot

    def row(prior, estimate, actual):
        figure = review.MatchedEstimate(replace(ENTRY, usd=estimate), Decimal(actual))
        return _overshoot(figure, Decimal(prior))

    assert row("-10", "-1.99", "-6")[3:7] == ("+$8.01", "+$4.00", "−$5.995", "$0.01")
    assert row("0", "-9", "-4")[3:7] == ("−$9.00", "−$4.00", "−$4.50", "$1.00")
    for estimated, actual in (("-2", "-6"), ("-5", "-6"), ("-12", "-6"), ("-10", "0"), ("0", "-10")):
        assert row("-10", estimated, actual) is None


def test_forecast_comparison_uses_only_paired_errors_and_a_public_prior_at_lock(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from test_holdings_earnings_review import _prior_year

    def view():
        from pathlib import Path
        import streamlit as st
        from src.holdings_expectations import render_expectations
        state = st.session_state
        state["hp-expectations"] = True
        render_expectations(st, (state.issuer,), state.snapshots, today=state.today, profile_key="local",
                            inventories=state.checks, incomplete=state.incomplete, project_root=Path(state.root))

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2024-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    sale = replace(ENTRY, basis="Revenues", usd="164", saved_at="2025-08-02T16:00:00Z")
    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY, FUTURE, sale])
    original = _path(tmp_path).read_bytes()
    context = _context(_prior_year)
    app = AppTest.from_function(view, default_timeout=15)
    for k, v in dict(root=str(tmp_path), today=NOW.date(), issuer=FICT, snapshots={KEY: _snapshot(context)},
                     checks={KEY: context["filing_inventory"]}, incomplete=set()).items():
        app.session_state[k] = v
    app.run()
    assert not app.exception
    title = "My estimates versus last year"
    assert not _summary(app, title)
    app.checkbox(key="hp-estimate-baseline").check().run()
    assert not app.exception
    rows = _summary(app, title)
    assert ["FICT", "Net income", "Before", "1 of 3", "$3.00", "$4.00", "+$1.00", "1 / 0 / 0"] in rows
    assert ["FICT", "Revenue", "During", "1 of 1", "$34.00", "$30.00", "−$4.00", "0 / 0 / 1"] in rows
    direction = "Right direction, larger error than a flat year"
    assert _summary(app, direction) == [["FICT", "Revenue", ENTRY.end, "+$64.00", "+$30.00", "$132.00",
                                         "$4.00", "—", "—"]]
    assert any("000000123424000003/report.htm" in b.proto.url for b in app.get("link_button"))
    assert any("000000123425000003/report.htm" in b.proto.url for b in app.get("link_button"))
    app.session_state["checks"] = {KEY: _context(amend)["filing_inventory"]}
    app.run()
    assert not app.exception and all(r[3].startswith("0 of ") and r[4:] == ["—"] * 4 for r in _summary(app, title))
    assert not _summary(app, direction)
    assert len(_summary(app)) == 2
    app.session_state["incomplete"] = {KEY}
    app.session_state["checks"] = {KEY: context["filing_inventory"]}
    app.run()
    assert not app.exception and all(r[3].startswith("0 of ") for r in _summary(app, title))
    assert _path(tmp_path).read_bytes() == original


def test_revision_test_uses_exact_midpoints_and_treats_range_endpoints_as_possible_ties():
    from src.holdings_forecast_revision import ForecastRevision

    raise_forecast = ForecastRevision(Decimal("-2.01"), Decimal("-2"))
    assert "above −$2.005" in raise_forecast.test("-2.01", "-1")
    assert "either estimate" in raise_forecast.test("-2.01", "-1")
    assert "every result" in raise_forecast.test("-2", "0")
    lower = ForecastRevision(Decimal("1.01"), Decimal("-1.01"))
    assert "below $0.00" in lower.test("-1.01", "0")
    assert "tie at the upper bound" in lower.test("-1.01", "0")
    assert "either estimate" in lower.test("-1.01", "0.01")
    assert "tie at the lower bound" in ForecastRevision(Decimal("0"), Decimal("2")).test("1", "2")
    assert "unchanged" in ForecastRevision(Decimal("0"), Decimal("-0.00")).test("-1", "0")
    assert "matched" in lower.path(Decimal("-1.01"))
    assert "moved toward" in lower.path(Decimal("-2"))
    assert "moved away" in lower.path(Decimal("1.01"))
    assert "crossed" in lower.path(Decimal("0"))


def test_repeated_lesson_error_compares_two_amounts_on_the_same_reported_result():
    from src.holdings_forecast_revision import ForecastRevision

    prior = Decimal("-2")
    # The lesson came from a forecast that was too high. A smaller miss is still a miss.
    assert ForecastRevision(Decimal("8"), Decimal("6")).repeat(prior, Decimal("5")) == (True, True)
    assert ForecastRevision(Decimal("8"), Decimal("5")).repeat(prior, Decimal("5")) == (True, False)
    assert ForecastRevision(Decimal("2"), Decimal("8")).repeat(prior, Decimal("5")) == (False, True)
    assert ForecastRevision(Decimal("-5"), Decimal("-4")).repeat(-prior, Decimal("-3")) == (True, True)
    assert ForecastRevision(Decimal("-5"), Decimal("0")).repeat(-prior, Decimal("0")) == (True, False)
    assert ForecastRevision(Decimal("0"), Decimal("-1")).repeat(prior, Decimal("0")) == (False, False)
    assert ForecastRevision(Decimal("1"), Decimal("1")).repeat(Decimal("0"), Decimal("2")) is None


def test_revision_history_pairs_each_change_with_one_result_and_counts_unscored_links(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    lesson = _outcome(ticker="FICT", profile_key="local")
    linked = dict(lesson_ref=lessons.lesson_reference(lesson), lesson_change="Recheck retention.")
    old = replace(FIRST, start="2024-01-01", end="2024-03-31", saved_at="2023-12-20T10:00:00Z")
    ctx = _context()
    source = ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
    prior = review.MatchedEstimate(old, Decimal("-9")), lesson, source
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *args, **kwargs: prior)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    # Earlier errors of 9, 0 and 0 versus locked errors of 6, 0 and 3.
    rows = [replace(FIRST, **linked, before_lesson_usd="-3"), replace(SECOND, **linked, before_lesson_usd="0"),
            replace(ENTRY, **linked, before_lesson_usd="13"), replace(FUTURE, **linked, before_lesson_usd="8"),
            replace(ENTRY, **linked, basis="Revenues", usd="115"),
            replace(SECOND, **linked, basis="Revenues", usd="110", before_lesson_usd="130",
                    saved_at="2025-04-10T12:00:00Z"), old]
    rows[-2] = replace(rows[-2], lesson_ref="f" * 64)
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    title = "Forecast revisions after lessons"
    assert not _summary(app, title)
    app.checkbox(key="hp-estimate-revisions").check().run()
    assert not app.exception
    table = _summary(app, title)
    assert len(table) == 3
    assert ["FICT", "Net income", "Before", "3 of 3", "0", "0", "$3.00", "$3.00", "$0.00", "1 / 1 / 1"] in table
    assert ["FICT", "Revenue", "Before", "0 of 1", "1", "0", *(["—"] * 4)] in table
    assert ["FICT", "Revenue", "During", "0 of 1", "0", "1", *(["—"] * 4)] in table
    details = _summary(app, "Individual forecast revisions")
    assert len(details) == 3 and all(r[4] == old.end for r in details)
    assert details[0][-4:] == ["$13.00", "$10.00", "$13.00", "−$3.00"]
    assert [r[5] for r in details] == ["Lowered · moved away", "Unchanged", "Lowered · moved toward"]
    reuse = "Results by original lesson"
    assert _summary(app, reuse) == [
        ["FICT", "Net income", "Before", old.end, "3 of 3", "1", "2", "1 / 0 / 1", "$0.00"]]
    assert any(lesson.learning in w.value for w in app.text)
    repeats = "Did the earlier forecast miss repeat?"
    assert _summary(app, repeats) == [["FICT", "Net income", "Before", "Too high", "3", "1", "1", "1"]]
    assert [r[6:8] for r in details] == [["Too high", "Neither"], ["Too high", "Neither"],
                                        ["Too high", "Both"]]
    prior = review.MatchedEstimate(old, Decimal("-6")), lesson, source
    app.run()
    assert not _summary(app, repeats)
    assert all(r[6:8] == ["Matched", "—"] for r in _summary(app, "Individual forecast revisions"))
    prior = review.MatchedEstimate(old, Decimal("-4")), lesson, source
    app.run()
    assert _summary(app, repeats) == [["FICT", "Net income", "Before", "Too low", "3", "0", "1", "0"]]
    app.session_state["incomplete"] = {KEY}
    app.run()
    assert not app.exception and all(row[3].startswith("0 of ") for row in _summary(app, title))
    assert not _summary(app, "Individual forecast revisions")
    assert not _summary(app, reuse) and not any(lesson.learning in w.value for w in app.text)
    assert not _summary(app, repeats)
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · 2025-09-30").run()
    assert not app.exception and not _summary(app, title)
    assert not _path(tmp_path).exists()


def test_rule_change_uses_the_signed_threshold_not_the_format_or_estimated_amount():
    old = replace(FIRST, review_when="Below", review_usd="-9")
    assert review._rule_change(old, replace(ENTRY, review_when="Below", review_usd="-9.00")) == "Unchanged"
    assert review._rule_change(old, replace(ENTRY, review_when="Below", review_usd="-10")) == "Lowered"
    assert review._rule_change(old, replace(ENTRY, review_when="Below", review_usd="0")) == "Raised"
    assert review._rule_change(old, replace(ENTRY, review_when="Above", review_usd="-9")) == "Switched side"


def test_lesson_review_pairs_verified_rules_without_requiring_a_recalled_amount(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    ctx = _context()
    earlier = replace(FIRST, low_usd="-10", high_usd="-3", review_when="Below", review_usd="-12")
    lesson = _outcome(ticker="FICT", profile_key="local", learning="Check <demand> before locking",
                      reviewed_at="2025-06-08T10:00:00Z", observation_start=earlier.saved_at,
                      observation_end="2025-05-01T12:00:00Z", source_published_at="2025-05-01T12:00:00Z")
    ref = lessons.lesson_reference(lesson)
    later = replace(ENTRY, lesson_ref=ref, lesson_change="Watch upside <surprises>", low_usd="8", high_usd="12",
                    review_when="Above", review_usd="12")
    rows = [earlier, later]
    source = (review.MatchedEstimate(earlier, Decimal("-12")), lesson, "https://example.org/first")
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *a, **kw: source if kw.get("reference") == ref else None)
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(rows), None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    title = "Review conditions after verified lessons"
    assert not _summary(app, title)
    app.checkbox(key="hp-estimate-revisions").check().run()
    assert not app.exception
    assert _summary(app, title) == [
        ["FICT", "Net income", FIRST.end, "Below −$12.00", "−$12.00 · Below · Not met",
         ENTRY.end, "Above $12.00", "Switched side · Not met → Met", "$13.00 · Above · Met"]]
    assert not _summary(app, "Individual forecast revisions")
    picker = next(w for w in app.selectbox if w.label == "Inspect a lesson and its review conditions")
    picker.select_index(0).run()
    assert any(lesson.learning in t.value and later.lesson_change in t.value for t in app.text)
    assert not any("<demand>" in m.value for m in app.markdown)
    assert any(w.proto.url == source[2] for w in app.get("link_button"))
    rows[1] = replace(later, review_when="", review_usd="")
    app.run()
    assert _summary(app, title)[0][-3:] == ["No rule", "Removed · Not met → No rule", "$13.00 · Above · No rule"]
    assert not any(lesson.learning in t.value for t in app.text)
    rows[1] = later
    app.session_state["checks"][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not _summary(app, title)
    app.session_state["checks"][KEY].pop("filing_comparison_incomplete")
    source = None
    app.run()
    assert not app.exception and not _summary(app, title) and not _path(tmp_path).exists()


def test_lesson_rule_replay_holds_the_later_result_fixed_even_at_a_strict_boundary():
    prior = replace(FIRST, review_when="Below", review_usd="-5")
    later = replace(ENTRY, review_when="Below", review_usd="-6")
    assert review._rule_replay(prior, later, Decimal("-6")) == "Lowered · Met → Not met"
    assert review._rule_replay(prior, later, Decimal("-6.01")) == "Lowered · Met → Met"
    assert review._rule_replay(prior, later, Decimal("-5")) == "Lowered · Not met → Not met"
    assert review._rule_replay(prior, ENTRY, Decimal("-6")) == "Removed · Met → No rule"
    assert review._rule_replay(FIRST, ENTRY, Decimal("0")) == "No rule"


def test_lesson_history_separates_sources_and_counts_only_changes_with_paired_evidence(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    ctx = _context()
    url = ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
    sources = {}
    for period in (FIRST, SECOND):
        original = replace(period, start=period.start.replace("2025", "2024"), end=period.end.replace("2025", "2024"),
                           saved_at="2023-12-20T10:00:00Z")
        lesson = _outcome(ticker="FICT", profile_key="local", learning=f"Check <demand> after {original.end}")
        sources[lessons.lesson_reference(lesson)] = review.MatchedEstimate(original, Decimal("-9")), lesson, url
    first, second = sources
    rows = [replace(FIRST, lesson_ref=first, lesson_change="A", before_lesson_usd="6"),
            replace(SECOND, lesson_ref=first, lesson_change="B"),
            replace(ENTRY, lesson_ref=second, lesson_change="C", before_lesson_usd="16")]
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *args, **kw: sources.get(kw["reference"]))
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.checkbox(key="hp-estimate-revisions").check().run()
    title = "Results by original lesson"
    assert not app.exception
    assert sorted(_summary(app, title)) == [
        ["FICT", "Net income", "Before", "2024-03-31", "1 of 2", "0", "1", "1 / 0 / 0", "+$12.00"],
        ["FICT", "Net income", "Before", "2024-06-30", "1 of 1", "0", "1", "0 / 1 / 0", "$0.00"]]
    assert not any("<demand>" in w.proto.body for w in app.get("html"))
    del sources[first]
    rows[-1] = replace(rows[-1], before_lesson_usd="10.00")
    app.run()
    assert not app.exception
    assert _summary(app, title) == [
        ["FICT", "Net income", "Before", "2024-06-30", "1 of 1", "1", "0", "—", "—"]]
    assert [w.value for w in app.text if "<demand>" in w.value] == [
        "FICT · Net income · 2024-06-30 · Check <demand> after 2024-06-30"]
    assert not _path(tmp_path).exists()


def test_changed_forecasts_compare_both_references_on_one_result_and_drop_a_disputed_base(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_holdings_earnings_review import _prior_year
    from test_research_outcome_review import _outcome

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2024-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _held(tmp_path)
    ctx = _context(_prior_year)
    old = replace(FIRST, start="2024-01-01", end="2024-03-31", saved_at="2023-12-20T10:00:00Z")
    lesson = _outcome(ticker="FICT", profile_key="local")
    prior = review.MatchedEstimate(old, Decimal("-9")), lesson, ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
    linked = dict(lesson_ref=lessons.lesson_reference(lesson), lesson_change="Allow for churn.")
    rows = [old, replace(FIRST, **linked, before_lesson_usd="-3"), replace(SECOND, **linked, before_lesson_usd="0"),
            replace(ENTRY, **linked, before_lesson_usd="20")]
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *args, **kwargs: prior)
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    title = "Changed forecasts against both references"
    app.checkbox(key="hp-estimate-revisions").check().run()
    assert not _summary(app, title)
    app.checkbox(key="hp-estimate-baseline").check().run()

    def comparison():
        assert not app.exception
        return _summary(app, title)

    assert comparison() == [["FICT", "Net income", "Before", ENTRY.end, "$7.00", "$4.00", "$3.00", "Both"]]
    assert "1 of 2 changed forecasts" in _text(app)
    for locked, outcome in (("8", "Earlier only"), ("17", "Earlier only"), ("6", "Neither")):
        rows[-1] = replace(rows[-1], usd=locked)
        app.run()
        assert comparison()[0][-1] == outcome
    rows[-1] = replace(rows[-1], before_lesson_usd="13", usd="10")
    app.run()
    assert comparison()[0][-1] == "Last year only"
    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    app.run()
    assert not comparison() and "0 of 2 changed forecasts" in _text(app)
    assert _summary(app, "Individual forecast revisions") and not _path(tmp_path).exists()


def test_draft_separates_raising_from_lowering_and_rechecks_the_original_lessons(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    lesson = _outcome(ticker="FICT", profile_key="local")
    old = replace(FIRST, start="2024-01-01", end="2024-03-31", saved_at="2023-12-20T10:00:00Z")
    ctx = _context()
    filing = ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
    prior = review.MatchedEstimate(old, Decimal("-9")), lesson, filing
    changed = set()

    def resolve(*args, **kwargs):
        if kwargs.get("locked_at") in changed:
            return None
        return prior if kwargs.get("locked_at") else None

    monkeypatch.setattr(lessons, "_previous_lesson", resolve)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    linked = dict(lesson_ref=lessons.lesson_reference(lesson), lesson_change="Check retention <aside>.")
    rows = [old, replace(FIRST, **linked, before_lesson_usd="-3"),
            replace(SECOND, **linked, before_lesson_usd="1", usd="-2"),
            replace(ENTRY, **linked, before_lesson_usd="9", usd="14"),
            replace(FIRST, **linked, basis="Revenues", before_lesson_usd="80", usd="100")]
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · " + FIRST.end)
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    title = "Recent revisions by direction"
    assert not app.exception
    assert _summary(app, title) == [
        ["Raised", "1 of 1", "1 / 0 / 0", "1", "+$3.00"],
        ["Lowered", "2 of 2", "1 / 0 / 1", "1", "+$1.00"],
    ]
    assert any("What I changed" in t.value and "<aside>" in t.value for t in app.text)
    assert "Too high again after a lesson · Earlier amounts 2 of 3 · Locked estimates 2 of 3" in _text(app)
    assert "Closer but still too high · 2" in _text(app)
    assert not any("<aside>" in t.value for t in app.markdown)
    app.text_input[0].set_value("20")
    changed.add(datetime.fromisoformat(SECOND.saved_at))
    app.button[0].click().run()
    assert not app.exception and not _path(tmp_path).exists()
    assert "Recent estimate results changed" in _text(app)
    assert app.text_input[0].value == "20"
    assert _summary(app, title)[1] == ["Lowered", "1 of 2", "1 / 0 / 0", "0", "+$3.00"]
    assert "Earlier amounts 1 of 2 · Locked estimates 2 of 2" in _text(app)
    app.session_state["incomplete"] = {KEY}
    app.run()
    assert not app.exception and not _summary(app, title)
    assert "again after a lesson" not in _text(app)


def test_next_draft_recalls_an_in_range_result_that_contradicted_the_written_assumption(tmp_path, monkeypatch):
    from test_holdings_earnings_review import _prior_year

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2024-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(ENTRY.saved_at))
    review._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "18",
                 low_usd="13", high_usd="21", review_when="Below", review_usd="13",
                 reason="Net income will grow YoY.", alternative="Net income will decline YoY.")
    original = _path(tmp_path).read_bytes()
    monkeypatch.setattr(review, "_now", lambda: NOW)
    ctx = _context(_prior_year)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert not app.exception
    assert any("Filed Down" in t.value and "only the alternative" in t.value for t in app.text)
    assert any("Filed inside" in t.value and "$13.00 up to but excluding $17.00" in t.value for t in app.text)
    assert "Inside the range" in _text(app) and "did not trigger" in _text(app)
    assert any("Original alternative" in t.value and "Net income will decline YoY." in t.value for t in app.text)
    assert any(b.label == "Direction check · 10-Q ended 2024-09-30" and "000000123424000003" in b.proto.url
               for b in app.get("link_button"))
    assert not any(w.value for w in app.text_input)
    app.text_input[0].set_value("21")
    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    app.button[0].click().run()
    assert not app.exception and "Recent estimate results changed" in _text(app)
    assert app.text_input[0].value == "21" and _path(tmp_path).read_bytes() == original
    assert "Absolute error · USD 5" in _text(app) and "Inside the range" not in _text(app)
    assert not any("Filed Down" in t.value for t in app.text)
    assert not any(b.label.startswith("Direction check") for b in app.get("link_button"))


def test_next_draft_distinguishes_an_unflagged_sequential_miss_from_the_yearly_alternative(tmp_path, monkeypatch):
    from test_holdings_earnings_review import _prior_year

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2025-06-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat("2025-08-04T16:00:00Z"))
    review._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "-2",
                 low_usd="-4", high_usd="14", review_when="Below", review_usd="-4",
                 reason="Net income will decline QoQ.", alternative="Net income will decline YoY.")
    original = _path(tmp_path).read_bytes()
    monkeypatch.setattr(review, "_now", lambda: NOW)
    ctx = _context(_prior_year)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date(2026, 10, 1))
    app.date_input[1].set_value(date(2026, 12, 31)).run()
    assert not app.exception
    assert any("QoQ from $0.00" in t.value and "Assumption Down" in t.value and "Filed Up" in t.value
               and "Alternative" not in t.value for t in app.text)
    assert any("YoY from" in t.value and "Alternative Down" in t.value and "Filed Down" in t.value
               and "Assumption" not in t.value for t in app.text)
    assert sum(t.value.startswith("Original alternative") for t in app.text) == 1
    assert "Inside the range" in _text(app) and "did not trigger" in _text(app)
    assert any("2025-06-30" in b.label and "000000123425000002" in b.proto.url for b in app.get("link_button"))
    app.text_input[0].set_value("11")
    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    next(w for w in app.button if w.label == "Save my expectation").click().run()
    assert not app.exception and "Recent estimate results changed" in _text(app)
    assert "Inside the range" not in _text(app) and not any("QoQ from" in t.value for t in app.text)
    assert any("YoY from" in t.value and "Alternative Down" in t.value for t in app.text)
    assert app.text_input[0].value == "11" and _path(tmp_path).read_bytes() == original


def test_draft_reuses_only_the_displayed_lesson_and_rechecks_its_year_ago_comparison(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_holdings_earnings_review import _prior_year
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    ctx = _context(_prior_year)
    original = replace(FIRST, start="2024-01-01", end="2024-03-31", saved_at="2023-12-20T10:00:00Z")
    lesson = _outcome(ticker="FICT", profile_key="local", learning="Check repeat demand.")
    other = replace(lesson, learning="Check expenses.")
    displayed = [lesson]
    ref = lessons.lesson_reference

    def resolve(*args, **kwargs):
        chosen = {ref(lesson): lesson, ref(other): other}.get(kwargs.get("reference"), displayed[0])
        url = ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
        return review.MatchedEstimate(original, Decimal("-9")), chosen, url

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2024-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    rows = [original, replace(FIRST, lesson_ref=ref(other), lesson_change="A", before_lesson_usd="-3"),
            replace(SECOND, lesson_ref=ref(lesson), lesson_change="B", before_lesson_usd="0.00"),
            replace(ENTRY, lesson_ref=ref(lesson), lesson_change="C", before_lesson_usd="20", usd="8")]
    monkeypatch.setattr(lessons, "_previous_lesson", resolve)
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert not app.exception
    assert "This lesson · Verified revisions 1 of 1 · 1 closer than the earlier amount" in _text(app)
    assert "0 of 1 closer than both" in _text(app)
    assert any(b.label == "Earlier comparison · 10-Q ended 2024-09-30" for b in app.get("link_button"))
    app.text_input[0].set_value("8")
    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    app.button[0].click().run()
    assert not app.exception and "Recent estimate results changed" in _text(app)
    assert "closer than both" not in _text(app) and "1 closer than the earlier amount" in _text(app)
    assert app.text_input[0].value == "8" and not _path(tmp_path).exists()
    displayed[0] = replace(lesson, learning="New assessment.")
    app.run()
    assert not app.exception and "This lesson ·" not in _text(app)


def test_draft_rechecks_lesson_uses_even_when_only_reasoning_or_rules_changed(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    ctx = _context()
    original = replace(FIRST, start="2024-01-01", end="2024-03-31", saved_at="2023-12-20T10:00:00Z",
                       review_when="Below", review_usd="-9")
    lesson = _outcome(ticker="FICT", profile_key="local", learning="Test repeat demand.")
    ref = lessons.lesson_reference(lesson)
    other = lessons.lesson_reference(replace(lesson, learning="Review costs."))
    rows = [original, replace(FIRST, lesson_ref=ref, lesson_change="Recheck <volume>.", low_usd="-10", high_usd="-2",
                              review_when="Below", review_usd="-11"),
            replace(SECOND, lesson_ref=ref, lesson_change="Kept break-even.", before_lesson_usd="0.00"),
            replace(ENTRY, lesson_ref=other, lesson_change="Other lesson.")]
    held = set()

    def resolve(*args, **kwargs):
        if kwargs.get("reference", ref) == ref and kwargs.get("locked_at") not in held:
            url = ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
            return review.MatchedEstimate(original, Decimal("-9")), lesson, url

    monkeypatch.setattr(lessons, "_previous_lesson", resolve)
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    title = "How I used this lesson"
    assert not app.exception
    assert _summary(app, title) == [
        [SECOND.end, "Unchanged", "Matched", "No rule", "Removed · Not met → No rule", "$0.00 · No range · No rule"],
        [FIRST.end, "No earlier amount", "Too high", "Below −$11.00", "Lowered · Met → Met", "−$12.00 · Below · Met"],
    ]
    assert "Too high again in 1 of 2" in _text(app) and "Below −$9.00" in _text(app)
    assert "Verified revisions" not in _text(app) and not _summary(app, "Recent revisions by direction")
    assert [t.value for t in app.text if t.value.startswith("What I changed ·")] == [
        "What I changed · Kept break-even.", "What I changed · Recheck <volume>."]

    held.add(datetime.fromisoformat(FIRST.saved_at))
    app.text_input[0].set_value("8")
    next(w for w in app.button if w.label == "Save my expectation").click().run()
    assert not app.exception and "Recent estimate results changed" in _text(app)
    assert app.text_input[0].value == "8" and not _path(tmp_path).exists()
    assert len(_summary(app, title)) == 1 and "Too high again in 0 of 1" in _text(app)
    assert not any("What I changed · Recheck <volume>." in t.value for t in app.text)
    held.add(datetime.fromisoformat(SECOND.saved_at))
    app.run()
    assert not app.exception and not _summary(app, title)
    assert "0 of 2 linked forecasts verified and comparable" in _text(app)
    assert not any(t.value.startswith("What I changed ·") for t in app.text)


def test_prior_year_baseline_needs_a_filing_before_the_lock_even_for_a_tie_or_loss():
    from decimal import Decimal
    from test_holdings_earnings_review import _prior_year

    context = _context(_prior_year)
    packet = context["filing_inventory"]
    def reference(entry):
        return review.prior_year_estimate_basis(FICT, [entry], _snapshot(context), packet, NOW)

    source = reference(ENTRY)
    assert source and source.figures[ENTRY.basis] == 17
    assert reference(replace(ENTRY, saved_at=source.accepted_at.isoformat())) is None
    assert reference(replace(ENTRY, basis="ProfitLoss")) is None
    assert review.MatchedEstimate(FIRST, Decimal("-10")).error_saved(Decimal("-14")) == 0
    assert review.MatchedEstimate(FIRST, Decimal("-10")).error_saved(Decimal("0")) == 6


def test_next_rule_replays_a_known_unflagged_miss_separately_from_the_later_filing(tmp_path, monkeypatch):
    _held(tmp_path)
    # Reported -12 exactly meets the threshold amount, so the strict condition stayed unmet.
    rows = [replace(FIRST, low_usd="-10", high_usd="-3", review_when="Below", review_usd="-12"),
            replace(ENTRY, low_usd="8", high_usd="12", review_when="Below", review_usd="5")]
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(rows), None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}

    def follow_up():
        app.run()
        assert not app.exception
        return _summary(app, "Next forecast after an unflagged range miss")

    pair = ["FICT", "Net income", "Before", FIRST.end, "−$6.00", ENTRY.end]
    assert follow_up() == [[*pair, "Below $5.00", "$4.00 · Below · Met", "$13.00 · Above · Not met"]]
    rows[1] = replace(rows[1], review_usd="4", low_usd="4")
    assert follow_up()[0][-2] == "$4.00 · Inside · Not met"
    rows[1] = replace(rows[1], review_when="", review_usd="")
    assert follow_up()[0][-3:] == ["No rule", "$4.00 · Inside · No rule", "$13.00 · Above · No rule"]
    # A point-only estimate, an unresolved quarter or a lock made before the prior filing breaks the link.
    rows.insert(1, SECOND)
    assert not follow_up()
    rows[1] = replace(SECOND, start="2025-04-02")
    assert not follow_up()
    rows.pop(1)
    later = rows[1]
    rows[1] = replace(later, saved_at="2025-03-17T12:00:00Z")
    assert not follow_up()
    rows[1] = replace(later, saved_at="2025-07-02T12:00:00Z")
    assert not follow_up()
    rows[1] = later
    rows[0] = replace(rows[0], review_usd="-11.99")
    assert not follow_up()
    rows[0] = replace(rows[0], review_usd="-12")
    app.session_state["incomplete"] = {KEY}
    assert not follow_up() and not _path(tmp_path).exists()


def test_next_rule_scales_revenue_at_lock_and_opens_the_exact_follow_up_even_without_a_range(tmp_path, monkeypatch):
    _held(tmp_path)
    rows = [replace(FIRST, basis="Revenues", usd="80", low_usd="75", high_usd="90",
                    review_when="Above", review_usd="100"),
            replace(ENTRY, basis="Revenues", usd="100", low_usd="90", high_usd="120",
                    review_when="Above", review_usd="120")]
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(reversed(rows)), None))
    monkeypatch.setattr(review, "_now", lambda: NOW)
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    title = "Next forecast after an unflagged range miss"
    app.run()
    assert _summary(app, title) == [
        ["FICT", "Revenue", "Before", FIRST.end, "+$20.00", ENTRY.end, "Above $120.00",
         "$120.00 · Inside · Not met", "$125.00 · Above · Met", "$130.00 · Above · Met"]]
    rows[1] = replace(rows[1], low_usd="", high_usd="")
    app.run()
    assert _summary(app, title)[0][-2] == "$125.00 · No range · Met"
    picker = next(w for w in app.selectbox if w.label == "Inspect a review condition")
    picker.select(next(o for o in picker.options if ENTRY.end in o)).run()
    assert not app.exception and not _summary(app, title)
    assert next(w for w in app.selectbox if w.label == "Saved expectations").value == "FICT · " + ENTRY.end
    assert not _path(tmp_path).exists()


def test_review_conditions_show_misses_inside_hits_and_unresolved_quarters_separately(tmp_path, monkeypatch):
    _held(tmp_path)
    # Actuals are -12, 0 and 13. Equality counts inside the range and never trips a strict test.
    for entry, low, high, side, limit in (
        (FIRST, "-10", "-3", "Below", "-11"),
        (SECOND, "0", "2", "Below", "1"),
        (replace(SECOND, basis="Revenues", usd="105"), "100", "110", "Below", "95"),
        (ENTRY, "8", "12", "Below", "10"),
        (replace(ENTRY, basis="Revenues", usd="130"), "120", "130", "Above", "130"),
        (FUTURE, "0", "5", "Below", "1"),
    ):
        monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(entry.saved_at))
        review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, entry.start, entry.end,
                     entry.basis, entry.usd, low_usd=low, high_usd=high, review_when=side, review_usd=limit)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    original = _path(tmp_path).read_bytes()
    ctx = _context()
    packet = ctx["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: packet}
    app.session_state["coverage"] = {KEY: "Checked"}
    check = dict(filing_success_at=packet["observed_at"], filing_status="checked")
    app.session_state["checks"] = {KEY: check}

    def table():
        app.run()
        assert not app.exception
        return _summary(app, "Review conditions against filed results")

    income = ["FICT", "Net income", "Before", "Below"]
    rows = table()
    assert len(rows) == 3 and [*income, "1 / 1", "1 / 0", "0"] in rows
    assert ["FICT", "Revenue", "Before", "Above", "0 / 0", "0 / 1", "0"] in rows
    assert ["FICT", "Revenue", "Before", "Below", "0 / 1", "0 / 0", "0"] in rows
    check["filing_success_at"] = "2025-05-01T13:00:00Z"
    assert [*income, "—", "—", "3"] in table()
    assert not any(w.label == "Inspect a review condition" for w in app.selectbox)
    check["filing_success_at"] = packet["observed_at"]

    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    assert [*income, "1 / 0", "1 / 0", "1"] in table()
    app.session_state["inventories"] = {KEY: packet}
    assert table() == rows
    picker = next(w for w in app.selectbox if w.label == "Inspect a review condition")
    picker.select(f"FICT · {ENTRY.end} · Net income · Outside · Unmet").run()
    assert not app.exception
    assert next(w for w in app.selectbox if w.label == "Saved expectations").value == "FICT · " + ENTRY.end
    assert "Review condition not met" in _text(app) and "above my range" in _text(app)
    assert _path(tmp_path).read_bytes() == original


def test_range_history_measures_misses_beyond_bounds_and_keeps_ineligible_quarters_visible(tmp_path, monkeypatch):
    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    entries = [replace(FIRST, low_usd="-9", high_usd="-4"),
               replace(FIRST, basis="Revenues", usd="90"),
               replace(SECOND, low_usd="-1", high_usd="0"),
               replace(SECOND, basis="SalesRevenueNet", usd="100", low_usd="90", high_usd="110"),
               replace(ENTRY, low_usd="8", high_usd="12"),
               replace(FUTURE, low_usd="0", high_usd="5"),
               replace(ENTRY, basis="Revenues", usd="130", low_usd="127", high_usd="131",
                       saved_at="2025-07-09T09:00:00Z")]
    _seed(tmp_path, monkeypatch, entries)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    table = _summary(app, "My forecast ranges")
    assert len(table) == 3
    assert ["FICT", "Net income", "Before", "3 of 3", "1 / 1 / 1", "3.33", "2.00"] in table
    assert ["FICT", "Revenue", "During", "1 of 1", "0 / 1 / 0", "4.00", "—"] in table
    assert ["FICT", "Revenue · net sales", "Before", "0 of 1", "—", "—", "—"] in table
    app.session_state["snapshots"] = {KEY: _snapshot(_context(amend))}
    app.run()
    assert not app.exception
    assert ["FICT", "Net income", "Before", "2 of 3", "1 / 1 / 0", "3.00", "3.00"] in _summary(app, "My forecast ranges")
    assert _path(tmp_path).read_bytes() == original


def test_amendment_withdraws_the_latest_result_without_hiding_the_closed_estimate(tmp_path, monkeypatch):
    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _seed(tmp_path, monkeypatch, [SECOND, ENTRY])
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert _summary(app)[0][3:6] == ["2 of 2", ENTRY.end, "+1.50"]
    app.session_state["snapshots"] = {KEY: _snapshot(_context(amend))}
    app.run()
    assert not app.exception and _summary(app)[0][3:6] == ["1 of 2", SECOND.end, "0.00"]
    assert "10-Q amendment requires review" in _text(app) and "Difference +3" not in _text(app)


@pytest.mark.parametrize("problem", ["amendment", "incomplete check", "broken save", "future observation",
                                     "wrong start", "issuer mismatch"])
def test_missing_and_conflicting_evidence_never_become_zero_errors(problem):
    def amend(facts, filings):
        filings.append(_filing(FIRST.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    entry, issuer, saved, inventory, when = FIRST, FICT, _snapshot(_context()), None, NOW
    if problem == "amendment":
        inventory = _context(amend)["filing_inventory"]
    elif problem == "broken save":
        saved["snapshot_sha256"] = "0" * 64
    elif problem == "future observation":
        when = NOW.replace(hour=0)
    elif problem == "wrong start":
        entry = replace(FIRST, start="2025-01-02")
    elif problem == "issuer mismatch":
        issuer = OTHER
    detail, gap = review._assessment(entry, issuer, saved, inventory, when, incomplete=problem == "incomplete check")
    assert detail and "Reported USD" not in detail and gap is None
