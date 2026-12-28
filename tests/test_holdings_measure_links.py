"""Forecast links to owner-selected operating tests, with fictional targets only."""
from dataclasses import replace
from datetime import date, timedelta
import json

import pytest

from src import holdings_business_store as store, holdings_expectations as forecasts
from src import holdings_measure_guidance as guidance
from test_holdings_business_store import _outlook
from test_holdings_event_estimates import LOCKED, TARGET
from test_holdings_expectations import ENTRY, _held, _open, _path, _text
from test_holdings_fundamentals import KEY
from test_holdings_profile import _load


@pytest.fixture
def linked(tmp_path, monkeypatch):
    tracked = _held(tmp_path)
    profile = _load(tmp_path, tracked)
    clock = [LOCKED - timedelta(minutes=10)]
    for module in (forecasts, store):
        monkeypatch.setattr(module, "_now", lambda: clock[0])
    guide = replace(_outlook(), start=TARGET.start, end=TARGET.end, published="2026-06-01",
                    saved_at=clock[0].isoformat(), excerpt="Deposits of minus twenty to zero. <private>")

    def append(row):
        version = store.save_measure_guidance(tmp_path, replace(row, saved_at=clock[0].isoformat()),
                                              profile_revision=profile.revision,
                                              revision=store.load_measure_guidance(tmp_path)[1])
        clock[0] += timedelta(seconds=1)
        return version

    return clock, append(guide), append


def _draft(root):
    app = _open(root, LOCKED.date())
    app.session_state["confirmed"] = True
    next(w for w in app.selectbox if w.label == "US GAAP figure").select(TARGET.basis).run()
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end)).run()
    assert not app.exception
    app.text_input[0].set_value(TARGET.usd)
    return app


def _choices(app):
    return next((w for w in app.selectbox if w.label == "Operating test for my assumption"), None)


def _submit(app, *, preview=False):
    label = "Preview before locking" if preview else "Save my expectation"
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception


def test_optional_operating_test_requires_reason_and_preview_then_reopens_exact_source(tmp_path, linked):
    clock, first, append = linked
    append(replace(first, start="2026-07-02", metric="Other dates"))
    append(replace(first, metric="Customers", low="30", high="32", unit="Count"))
    append(replace(first, metric="Customers", low="", high="", unit="Count", withdrawn=True, published="2026-06-09"))
    clock[0] = LOCKED
    app = _draft(tmp_path)
    choice = _choices(app)
    assert choice and choice.value is None
    assert not any("Other dates" in s or "Customers" in s for s in choice.options)
    ref = guidance.measure_reference(first)
    choice.select((ref, "floor"))
    _submit(app, preview=True)
    assert "Enter the assumption" in _text(app)
    app.text_input[1].set_value("Funding remains resilient.")
    _submit(app)
    assert "Preview" in _text(app) and not _path(tmp_path).exists()
    _submit(app, preview=True)
    assert any("Net deposits" in t.value and "at least −20 million USD" in t.value for t in app.text)
    assert not _path(tmp_path).exists()
    app.text_input[1].set_value("Funding offsets churn.")
    _submit(app)
    assert not _path(tmp_path).exists() and app.text_input[1].value == "Funding offsets churn."
    _submit(app, preview=True)
    _submit(app)
    assert app.success
    row, = forecasts.expectations(tmp_path)[0]
    assert row.measure_ref == ref and row.measure_rule == "floor" and row.reason == "Funding offsets churn."
    packet = json.loads(_path(tmp_path).read_bytes())
    assert packet["schema"] == "holding-expectations-v6"
    assert first.excerpt not in str(packet) and first.source not in str(packet)
    clock[0] += timedelta(minutes=1)
    append(replace(first, published="2026-06-13", low="1", high="15", source="https://example.org/later"))
    app = _open(tmp_path, LOCKED.date())
    app.session_state["confirmed"] = True
    app.run()
    assert not app.exception and any("at least −20 million USD" in t.value for t in app.text)
    assert any(w.proto.url == first.source for w in app.get("link_button"))
    assert not any("at least 1 million USD" in t.value for t in app.text)
    assert json.loads(_path(tmp_path).read_bytes()) == packet


@pytest.mark.parametrize("previewed,inspect", [(False, False), (True, False), (False, True)])
def test_a_withdrawal_during_submit_never_silently_unlinks_the_draft(tmp_path, linked, previewed, inspect):
    clock, first, append = linked
    app = _draft(tmp_path)
    app.text_input[1].set_value("Deposits stabilize.")
    _choices(app).select((guidance.measure_reference(first), "range"))
    if previewed:
        _submit(app, preview=True)
    append(replace(first, withdrawn=True, low="", high="", published="2026-06-08"))
    clock[0] = LOCKED
    _submit(app, preview=inspect)
    assert "Guidance changed" in _text(app) and not _path(tmp_path).exists()
    assert app.text_input[0].value == TARGET.usd and app.text_input[1].value == "Deposits stabilize."
    assert not _choices(app)
    _submit(app)
    assert not _path(tmp_path).exists()
    _submit(app, preview=True)
    _submit(app)
    assert app.success and forecasts.expectations(tmp_path)[0] == (replace(TARGET, reason="Deposits stabilize."),)


def test_changing_a_bound_or_review_threshold_requires_previewing_the_linked_test_again(tmp_path, linked):
    clock, first, _ = linked
    clock[0] = LOCKED
    app = _draft(tmp_path)
    app.text_input[1].set_value("Funding remains resilient.")
    _choices(app).select((guidance.measure_reference(first), "floor"))
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Below")

    def set_input(label, value):
        next(w for w in app.text_input if w.label == label).set_value(value)

    set_input("Lowest expected USD", "145")
    set_input("Highest expected USD", "160")
    set_input("Review threshold in full USD", "144")
    _submit(app, preview=True)
    for label, value in (("Highest expected USD", "163"), ("Review threshold in full USD", "146")):
        set_input(label, value)
        _submit(app)
        assert not _path(tmp_path).exists() and "Preview" in _text(app)
        _submit(app, preview=True)
    _submit(app)
    entry, = forecasts.expectations(tmp_path)[0]
    assert entry.review_usd == "146" and entry.high_usd == "163"


def test_measure_reference_requires_an_active_version_and_preserves_unlinked_history(linked, tmp_path):
    clock, first, append = linked
    ref = guidance.measure_reference(first)
    entry = replace(TARGET, reason="Deposits stabilize.", measure_ref=ref, measure_rule="ceiling")
    legacy = replace(ENTRY, review_when="Below", review_usd="11")
    mixed = forecasts._packet((legacy, entry))
    assert mixed["entries"][0] == forecasts._packet((legacy,))["entries"][0]
    assert not any(k.startswith("measure_") for k in legacy.identity_fields())
    for fields in (dict(measure_ref="garbage"), dict(measure_rule=None), dict(measure_rule="guess"),
                   dict(measure_rule=""), dict(measure_ref=""), dict(reason="")):
        with pytest.raises(ValueError):
            replace(entry, **fields)
    assert guidance.original_target(entry, (first,)) == first
    assert not guidance.original_target(entry, (replace(first, source="https://example.org/other"),))
    assert not guidance.original_target(replace(entry, sec_cik="0000005678"), (first,))
    assert not guidance.original_target(replace(entry, start="2026-07-02"), (first,))
    assert not guidance.original_target(replace(entry, saved_at=first.saved_at), (first,))
    revised = append(replace(first, published="2026-06-11", low="-10"))
    assert not guidance.original_target(entry, (first, revised))
    clock[0] = LOCKED
    with pytest.raises(ValueError):
        forecasts._save(tmp_path, (KEY,), None, KEY, entry.start, entry.end, entry.basis, entry.usd,
                        reason=entry.reason, measure_ref=ref, measure_rule=entry.measure_rule)
    assert not _path(tmp_path).exists()


@pytest.mark.parametrize("amount,expected", [
    ("-20.000001", (False, False, True)),
    ("-20", (True, True, True)),
    ("0", (True, True, True)),
    ("0.000001", (True, False, False)),
])
def test_personal_condition_uses_exact_boundaries_and_never_substitutes_a_later_target(linked, amount, expected):
    from src.holdings_operating_test import evaluate
    from test_holdings_business_store import READING

    _, first, _ = linked
    entry = replace(TARGET, reason="Funding offsets churn.", measure_ref=guidance.measure_reference(first),
                    measure_rule="floor")
    updated = replace(first, saved_at="2026-08-15T12:00:00Z", published="2026-08-10", low="10", high="20")
    actual = replace(READING, start=first.start, end=first.end, published="2026-10-01",
                     saved_at="2026-10-01T12:00:00Z", amount=amount)
    for rule, met in zip(("floor", "range", "ceiling"), expected, strict=True):
        result = evaluate(replace(entry, measure_rule=rule), (first, updated), (actual,))
        assert result.target == first and result.met is met and result.receipt
    assert not evaluate(entry, (updated,), (actual,))
    assert not evaluate(entry, (first,), (actual,), now=LOCKED).receipt
    assert not evaluate(entry, (first,), (replace(actual, sec_cik="0000001111"),)).receipt
    for correction in (dict(timing="Quarter end"), dict(definition="New basis."), dict(start="2026-07-02"),
                       dict(unit="Percent")):
        latest = replace(actual, **correction, saved_at="2026-10-02T13:00:00Z")
        result = evaluate(entry, (first,), (actual, latest))
        assert result.met is None and not result.receipt and result.problem
    withdrawal = replace(updated, withdrawn=True, low="", high="")
    historical = evaluate(entry, (first, withdrawal), (actual,))
    assert historical.met is expected[0] and "Target later withdrawn" in historical.status
    assert "Target later revised" in evaluate(entry, (first, updated), (actual,)).status
    assert historical.receipt != evaluate(entry, (first,), (actual,)).receipt


def test_guidance_replay_changes_only_the_bound_used_by_the_owner_and_never_bridges_missing_evidence(linked):
    from src.holdings_operating_test import _revision_comparison, evaluate
    from test_holdings_business_store import READING

    _, first, _ = linked
    entry = replace(TARGET, reason="Funding offsets churn.", measure_ref=guidance.measure_reference(first),
                    measure_rule="ceiling")
    revision = replace(first, published="2026-08-10", saved_at="2026-08-15T12:00:00Z", high="0.000001")
    latest = replace(READING, start=first.start, end=first.end, published="2026-10-01",
                     saved_at="2026-10-02T12:00:00Z", amount="0.000001")
    prior = replace(latest, saved_at="2026-10-01T12:00:00Z", amount="-21")

    def replay(*updates, readings=(prior, latest), rule="ceiling"):
        locked = replace(entry, measure_rule=rule)
        result = evaluate(locked, (first, *updates), readings)
        before = result.receipt, result.met
        rows, _ = _revision_comparison(locked, result)
        assert (result.receipt, result.met) == before
        return rows

    changed = ("Latest", "0.000001 million USD", "Missed", "Met")
    assert replay(revision) == [("Previous", "−21 million USD", "Met", "Met"), changed]
    assert replay(revision, rule="range") == [("Previous", "−21 million USD", "Missed", "Missed"), changed]
    assert replay(replace(revision, high="-1"), readings=(replace(latest, amount="0"),)) == [
        ("Latest", "0 million USD", "Met", "Missed")]
    assert not replay(revision, rule="floor")
    assert not replay()
    assert not replay(revision, readings=())
    assert not replay(revision, readings=(prior, replace(latest, definition="New basis.")))
    changed_basis = replace(prior, unit="Percent", saved_at="2026-10-01T13:00:00Z")
    assert replay(revision, readings=(prior, changed_basis, latest)) == [changed]
    assert not replay(replace(revision, definition="Different measure."))
    assert not replay(replace(revision, saved_at="2026-09-30T00:00:00Z"))
    for published in ("2026-06-14", "2026-06-15"):
        assert not replay(replace(revision, published=published))
    withdrawn = replace(first, published="2026-07-01", saved_at="2026-07-02T12:00:00Z",
                        low="", high="", withdrawn=True)
    assert not replay(withdrawn)
    assert not replay(withdrawn, revision)


def test_correction_history_respects_issuer_period_and_cutoff_without_changing_current_receipt(linked):
    from datetime import datetime

    from src.holdings_operating_test import evaluate
    from test_holdings_business_store import READING

    _, first, _ = linked
    entry = replace(TARGET, reason="Funding offsets churn.", measure_ref=guidance.measure_reference(first),
                    measure_rule="range")
    actual = replace(READING, start=first.start, end=first.end, published="2026-10-01",
                     saved_at="2026-10-01T12:00:00Z", amount="0")
    revised = replace(actual, amount="0.000001", saved_at="2026-10-02T13:00:00Z")
    cutoff = datetime.fromisoformat(revised.saved_at)
    rows = (READING, replace(actual, sec_cik="0000001111"), replace(actual, metric="Other"), actual, revised,
            replace(actual, amount="-1", saved_at="2026-10-02T13:00:01Z"))
    result = evaluate(entry, (first,), rows, now=cutoff)
    assert result.superseded == (actual,) and result.met is False
    assert result.receipt == evaluate(entry, (first,), (revised,), now=cutoff).receipt
    assert not evaluate(entry, (first,), rows, now=cutoff - timedelta(seconds=1)).superseded


def test_preview_compares_the_operating_threshold_to_a_private_reading_even_without_past_forecasts(
        tmp_path, linked):
    from src.personal_research_list import load_research_list
    from test_holdings_business_store import READING
    from test_holdings_estimate_accuracy import _summary

    clock, target, _ = linked
    profile = _load(tmp_path, load_research_list("local", project_root=tmp_path))

    def save(**changes):
        row = replace(READING, start="2025-07-01", end="2025-09-30", published="2025-11-01",
                      amount="-24", excerpt="Deposits of minus twenty-four.", saved_at=clock[0].isoformat())
        store.save_reading(tmp_path, replace(row, **changes), profile_revision=profile.revision,
                           revision=store.load_readings(tmp_path)[1])
        clock[0] += timedelta(seconds=1)

    save()
    app = _draft(tmp_path)
    app.text_input[1].set_value("Deposits stabilize.")
    _choices(app).select((guidance.measure_reference(target), "floor"))

    def preview():
        _submit(app, preview=True)
        return _summary(app, "Operating change implied by my test")

    rows = preview()
    assert len(rows) == 2 and "Missing baseline" in rows[0]
    assert rows[1] == ["Year ago", "2025-09-30", "−24 million USD", "+4 million USD", "Must rise"]
    assert any("Deposits of minus twenty-four." in t.value for t in app.text)
    save(excerpt="Correction to the wording only.")
    _submit(app)
    assert "Guidance changed" in _text(app) and not _path(tmp_path).exists()
    assert preview() == rows and any("Correction to the wording only." in t.value for t in app.text)
    save(unit="USD")
    _submit(app)
    assert not _path(tmp_path).exists()
    assert "Basis changed" in preview()[1] and "Must rise" not in _text(app)
    save(amount="-18", excerpt="Deposits of minus eighteen.")
    assert preview()[1][-2:] == ["−2 million USD", "Unchanged would pass"]
    save(metric="Separate metric")
    _submit(app)
    assert app.success and forecasts.expectations(tmp_path)[0][0].measure_rule == "floor"
    assert "minus eighteen" not in _path(tmp_path).read_text()


def test_preview_repeats_prior_changes_from_the_current_baseline_and_rechecks_older_sources(tmp_path, linked):
    from src.personal_research_list import load_research_list
    from test_holdings_business_store import READING
    from test_holdings_estimate_accuracy import _summary

    clock, target, _ = linked
    profile = _load(tmp_path, load_research_list("local", project_root=tmp_path))

    def save(year, amount, **updates):
        row = replace(READING, start=f"{year}-07-01", end=f"{year}-09-30", published=f"{year}-11-01",
                      amount=amount, source=f"https://example.org/year-{year}", saved_at=clock[0].isoformat(),
                      excerpt=f"Net deposits of {amount} million.")
        store.save_reading(tmp_path, replace(row, **updates), profile_revision=profile.revision,
                           revision=store.load_readings(tmp_path)[1])
        clock[0] += timedelta(seconds=1)

    save(2023, "-32")
    save(2024, "-30")
    save(2025, "-24")
    app = _draft(tmp_path)
    app.text_input[1].set_value("Deposits stabilize.")
    _choices(app).select((guidance.measure_reference(target), "floor"))

    def preview():
        _submit(app, preview=True)
        return _summary(app, "Past operating changes against my draft")

    rows = preview()
    assert rows == [
        ["Year ago", "2024-09-30", "2025-09-30", "+6 million USD", "−24 million USD", "−18 million USD", "Met"],
        ["Year ago", "2023-09-30", "2024-09-30", "+2 million USD", "−24 million USD", "−22 million USD", "Missed"]]
    assert any(b.proto.url == "https://example.org/year-2023" for b in app.get("link_button"))
    save(2023, "-32", source="https://example.org/rechecked")
    _submit(app)
    assert "Guidance changed" in _text(app) and not _path(tmp_path).exists()
    assert preview() == rows and any(b.proto.url == "https://example.org/rechecked" for b in app.get("link_button"))
    save(2024, "-30", definition="Includes transfers between accounts.")
    _submit(app)
    assert not _path(tmp_path).exists() and not preview()
    assert _summary(app, "Operating change implied by my test")[1][-1] == "Must rise"
    _submit(app)
    assert app.success and forecasts.expectations(tmp_path)[0][0].usd == TARGET.usd
    assert "example.org" not in _path(tmp_path).read_text()


def test_repeated_changes_preserve_percentage_points_and_reject_impossible_counts():
    from src.holdings_operating_test import _change_rows, _preview_baselines
    from test_holdings_business_store import READING

    target = replace(_outlook(), low="9", high="10", unit="Percent")
    base = replace(READING, unit="Percent", amount="11")
    before = replace(base, start="2025-10-01", end="2025-12-31", amount="12")
    tied = replace(before, amount="13", saved_at=LOCKED.isoformat())

    def rows(rule, current=target, observations=(before, base, tied)):
        _, cases = _preview_baselines(current, observations, LOCKED)
        return _change_rows(current, rule, cases)

    assert rows("range") == [["Prior quarter", before.end, base.end, "−1 pp", "11%", "10%", "Met"]]
    assert rows("ceiling")[0][-1] == "Met"
    assert rows("ceiling", observations=(replace(before, amount="11.999999"), base))[0][-2:] == ["10.000001%", "Missed"]
    assert not rows("floor", observations=(replace(before, sec_cik="0000005678"), base))
    count = replace(target, unit="Count")
    assert rows("ceiling", count, (replace(before, unit="Count", amount="23"), replace(base, unit="Count")))[0][-2:] == [
        "Below zero", "—"]


def test_preview_stops_at_four_quarterly_changes_and_keeps_annual_changes_independent():
    from src.holdings_operating_test import _change_rows, _preview_baselines
    from test_holdings_business_store import READING

    def quarter(year, number, amount):
        start = f"{year}-{3 * number - 2:02d}-01"
        end = f"{year}-" + ("03-31", "06-30", "09-30", "12-31")[number - 1]
        return replace(READING, start=start, end=end, published=end, amount=str(amount))

    target = _outlook()
    earlier = [quarter(2024, 2, -18), quarter(2024, 4, -40), quarter(2025, 1, -39), quarter(2025, 2, -23),
               quarter(2025, 3, -21), quarter(2025, 4, -25), quarter(2026, 1, -22)]

    def replay(items):
        _, changes = _preview_baselines(target, items, LOCKED)
        return _change_rows(target, "floor", changes)

    rows = replay(earlier)
    assert [row[3] for row in rows] == ["+3 million USD", "−4 million USD", "+2 million USD",
                                        "+16 million USD", "−5 million USD"]
    assert rows[-1][4:] == ["−23 million USD", "−28 million USD", "Missed"]
    assert replay(earlier[:4] + earlier[5:]) == [rows[0], rows[-1]]


def test_operating_changes_use_exact_boundaries_and_only_readings_known_before_lock():
    from src.holdings_operating_test import _baselines, _threshold_change
    from test_holdings_business_store import READING

    target = replace(_outlook(), low="10", high="12", unit="Percent")
    actual = replace(READING, unit="Percent", amount="14.1")
    assert _threshold_change(target, "ceiling", actual) == ("−2.1 pp", "Must fall")
    assert _threshold_change(target, "range", actual) == ("−4.1 pp to −2.1 pp", "Must fall")
    assert _threshold_change(target, "range", replace(actual, amount="10")) == (
        "0 pp to +2 pp", "Unchanged would pass")
    assert _threshold_change(target, "floor", replace(actual, amount="9.999999")) == (
        "+0.000001 pp", "Must rise")
    tied = replace(actual, amount="8", saved_at=LOCKED.isoformat())
    other = replace(actual, sec_cik="0000005678", amount="9")
    rows = _baselines(target, [actual, other, tied], LOCKED)
    assert rows[0][1] == actual and rows[1][1] is None
    assert not _baselines(target, [other, tied], LOCKED)


def test_preview_recalls_comparable_operating_assumptions_and_rechecks_sources_at_lock(tmp_path, monkeypatch):
    from datetime import datetime
    from src.online_research_context_store import _snapshot
    from test_holdings_business_store import READING
    from test_holdings_estimate_accuracy import FUTURE, _summary
    from test_holdings_expectations import BEFORE
    from test_holdings_fundamentals import NOW, _context

    profile = _load(tmp_path, _held(tmp_path))
    clock = [BEFORE - timedelta(days=2)]
    for module in (forecasts, store):
        monkeypatch.setattr(module, "_now", lambda: clock[0])

    def guide(entry, **fields):
        row = replace(_outlook(), start=entry.start, end=entry.end, published=clock[0].date().isoformat(),
                      saved_at=clock[0].isoformat(), **fields)
        return store.save_measure_guidance(tmp_path, row, profile_revision=profile.revision,
                                           revision=store.load_measure_guidance(tmp_path)[1])

    first = guide(ENTRY, source="https://example.org/deposits")
    clock[0] = BEFORE
    prior = replace(ENTRY, reason="Retained balances support earnings.", low_usd="9", high_usd="11",
                    measure_ref=guidance.measure_reference(first), measure_rule="floor")
    receipt = forecasts._GuidancePreview(None, guidance._preview(prior, (first,))[1], forecasts._test_signature(prior))
    forecasts._save(tmp_path, (KEY,), None, KEY, prior.start, prior.end, prior.basis, prior.usd, reason=prior.reason,
                    low_usd=prior.low_usd, high_usd=prior.high_usd, measure_rule=prior.measure_rule,
                    measure_ref=prior.measure_ref, guidance_receipt=receipt)
    clock[0] = datetime.fromisoformat("2025-11-04T12:00:00+00:00")
    actual = replace(READING, start=prior.start, end=prior.end, amount="4", excerpt="Four million.",
                     published="2025-11-03", saved_at=clock[0].isoformat())
    store.save_reading(tmp_path, actual, profile_revision=profile.revision, revision=None)
    clock[0] = NOW - timedelta(days=1)
    current = guide(FUTURE, low="10", high="30")
    clock[0] += timedelta(seconds=1)
    other = guide(FUTURE, metric="New accounts")
    clock[0] = NOW
    snapshot = _snapshot(_context())
    inventory = snapshot["context"]["filing_inventory"]
    app = _open(tmp_path, NOW.date(), {KEY: snapshot})
    app.session_state["confirmed"] = True
    check = dict(filing_status="checked", filing_success_at=inventory["observed_at"])
    app.session_state["checks"] = {KEY: check}
    app.session_state["inventories"] = {KEY: inventory}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    app.text_input[0].set_value("15")
    app.text_input[1].set_value("Funding supports growth.")
    original = _path(tmp_path).read_bytes()

    def preview(target=current, rule="floor"):
        _choices(app).select((guidance.measure_reference(target), rule))
        _submit(app, preview=True)
        assert _path(tmp_path).read_bytes() == original
        return _summary(app, "Earlier operating tests for this assumption")

    assert not preview(other) and not preview(rule="range")
    app.session_state["checks"] = {KEY: dict(check, filing_comparison_incomplete=True)}
    assert not preview()
    app.session_state["checks"] = {KEY: check}
    rows = preview()
    assert len(rows) == 1 and all(s in rows[0] for s in (prior.end, "at least −20 million USD", "4 million USD",
                                                       "Condition met", "$10.00", "$13.00", "USD 2 above my range"))
    assert "Would miss" in rows[0]
    assert "Draft condition · at least 10 million USD" in _text(app)
    assert "Met then, would miss now · 1" in _text(app)
    assert "operating condition held" in _text(app)
    assert any(w.proto.url == first.source and "Earlier target" in w.label for w in app.get("link_button"))
    corrected = replace(actual, source="https://example.org/corrected", saved_at=NOW.isoformat())
    store.save_reading(tmp_path, corrected, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])
    _submit(app)
    assert "Guidance changed" in _text(app) and _path(tmp_path).read_bytes() == original
    assert app.text_input[0].value == "15" and app.text_input[1].value == "Funding supports growth."
    assert preview() == rows and any(w.proto.url == corrected.source for w in app.get("link_button"))
    with monkeypatch.context() as changed:
        from src import personal_refresh_store
        changed.setattr(personal_refresh_store, "monitor_cache_revision", lambda *_: (1, 2, 3, 4))
        _submit(app)
        assert "Guidance changed" in _text(app) and _path(tmp_path).read_bytes() == original
    assert preview() == rows
    _submit(app)
    assert app.success and forecasts.expectations(tmp_path)[0][-1].measure_ref == guidance.measure_reference(current)


def test_operating_questions_need_a_conflict_with_explicit_bounds_and_a_comparable_result():
    from decimal import Decimal
    from src.holdings_operating_test import range_question

    row = replace(ENTRY, low_usd="9", high_usd="11")
    assert "operating condition held" in range_question(row, Decimal("8.99"), True)
    assert "inside your range" in range_question(row, Decimal("11"), False)
    assert not range_question(row, Decimal("11"), True)
    assert not range_question(row, Decimal("8.99"), False)
    assert not range_question(row, Decimal("10"), None)
    assert not range_question(ENTRY, Decimal("10"), False)
