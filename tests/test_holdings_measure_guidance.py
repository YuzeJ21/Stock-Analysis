"""Fictional management guidance and private quarterly transcriptions. No provider data."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from src import holdings_business_store as store
from test_holdings_business_history import _control, _open
from test_holdings_business_store import READING, _outlook, owner as owner
from test_holdings_profile import _load


def _table(app, name="Operating guidance and readings"):
    assert not app.exception
    return "".join(h.proto.body for h in app.get("html") if f'aria-label="{name}"' in h.proto.body)


def test_guidance_first_revise_then_record_without_creating_an_estimate(tmp_path, owner):
    tracked, profile, clock, path = owner
    app = _open(tmp_path, tracked, profile, clock[0])
    forecast = _outlook()

    def mode():
        _control(app.checkbox, "Record management guidance for this measure").check().run()
        assert not app.exception

    def period():
        _control(app.date_input, "Period starts").set_value(date.fromisoformat(forecast.start))
        _control(app.date_input, "Period ends").set_value(date.fromisoformat(forecast.end)).run()

    def source(day, text):
        _control(app.date_input, "Source publication date").set_value(day)
        _control(app.text_input, "Exact source wording").set_value(text)
        _control(app.text_input, "Issuer document URL").set_value(READING.source).run()

    def confirm():
        _control(app.checkbox, "I checked the guidance, dates, definition and source").check().run()
        _control(app.button, "Save measure guidance").click().run()
        assert not app.exception and app.success and not path.exists()

    _control(app.text_input, "Measure name").set_value(READING.metric).run()
    mode()
    _control(app.text_input, "Definition and business scope").set_value(READING.definition)
    _control(app.selectbox, "Unit").select(READING.unit)
    period()
    _control(app.text_input, "Lower bound").set_value("-21")
    _control(app.text_input, "Upper bound").set_value("0")
    source(date(2026, 4, 12), "Guidance <script>inert</script>.")
    assert _control(app.button, "Save measure guidance").disabled
    _control(app.checkbox, "I checked the guidance, dates, definition and source").check().run()
    _control(app.text_input, "Lower bound").set_value("-20").run()
    assert _control(app.button, "Save measure guidance").disabled
    confirm()
    assert "Awaiting reading" in _table(app) and not store.load_readings(tmp_path)[0]
    assert not any("<script>inert" in m.value for m in app.markdown)
    clock[0] += timedelta(seconds=1)
    app.session_state["now"] = clock[0]
    mode()
    _control(app.selectbox, "Guidance to revise").select(forecast.end).run()
    assert not any(w.label == "Definition and business scope" for w in app.text_input)
    _control(app.text_input, "Lower bound").set_value("-12")
    _control(app.text_input, "Upper bound").set_value("-5")
    source(date(2026, 5, 13), "New outlook.")
    confirm()
    original = store.load_measure_guidance(tmp_path)
    assert len(original[0]) == 2 and "-20 to 0" in _table(app) and "-12 to -5" in _table(app)
    clock[0] = datetime(2026, 7, 17, 12, tzinfo=timezone.utc)
    app = _open(tmp_path, tracked, profile, clock[0])
    assert _control(app.text_input, "Definition and business scope").value == READING.definition
    assert _control(app.selectbox, "Unit").value == READING.unit
    period()
    _control(app.text_input, "Value in selected unit").set_value("-13.5")
    source(date(2026, 7, 16), READING.excerpt)
    _control(app.checkbox, "I checked the period, definition, value and source").check().run()
    _control(app.button, "Save operating measure").click().run()
    table = _table(app)
    assert "Within range" in table and "1.5 below" in table
    assert any("New outlook." in t.value for t in app.text)
    assert any(READING.excerpt in t.value for t in app.text)
    assert store.load_measure_guidance(tmp_path) == original and len(store.load_readings(tmp_path)[0]) == 1
    assert not path.with_name("local.holding-expectations.json").exists()
    _control(app.selectbox, "Company for operating measures").select(("OTHER", "0000002222")).run()
    assert not _table(app) and _load(tmp_path, tracked) == profile


def test_reuse_only_unfilled_closed_guidance_periods_and_clear_value_source_and_review_when_switching(tmp_path, owner):
    tracked, profile, clock, path = owner
    guide = _outlook()
    first = replace(guide, start="2025-07-01", end="2025-09-30", unit="USD", published="2025-07-10",
                    definition="Quarterly deposits in dollars.")
    second = replace(guide, start="2025-10-01", end="2025-12-31", published="2025-10-12")
    third = replace(guide, start="2026-01-01", end="2026-03-31", published="2026-01-10")
    withdrawn = replace(third, published="2026-02-15", withdrawn=True, low="", high="")
    for version in (first, second, third, withdrawn, guide):
        clock[0] += timedelta(seconds=1)
        store.save_measure_guidance(tmp_path, version, profile_revision=profile.revision,
                                    revision=store.load_measure_guidance(tmp_path)[1])
    saved = store.load_measure_guidance(tmp_path)
    app = _open(tmp_path, tracked, profile, clock[0])

    def menu():
        return _control(app.selectbox, "Use a period from guidance")

    def source(amount):
        _control(app.date_input, "Source publication date").set_value(date(2026, 1, 30))
        _control(app.text_input, "Value in selected unit").set_value(amount)
        _control(app.text_input, "Exact source wording").set_value("Quarterly result.")
        _control(app.text_input, "Issuer document URL").set_value(READING.source).run()

    assert menu().value is None and len(menu().options) == 3
    menu().select(second.end).run()
    assert _control(app.selectbox, "Unit").value == second.unit
    source("-5")
    _control(app.checkbox, "I checked the period, definition, value and source").check().run()
    menu().select(first.end).run()
    assert _control(app.selectbox, "Unit").value == first.unit
    assert _control(app.text_input, "Definition and business scope").value == first.definition
    assert not _control(app.date_input, "Source publication date").value
    for label in ("Value in selected unit", "Exact source wording", "Issuer document URL"):
        assert not _control(app.text_input, label).value
    assert not any(w.label == "Save operating measure" for w in app.button) and not path.exists()
    source("0")
    assert _control(app.button, "Save operating measure").disabled
    _control(app.checkbox, "I checked the period, definition, value and source").check().run()
    _control(app.button, "Save operating measure").click().run()
    assert not app.exception and app.success
    row, = store.load_readings(tmp_path)[0]
    assert row.series == first.series and (row.start, row.end, row.amount) == (first.start, first.end, "0")
    assert len(menu().options) == 2 and second.end in menu().options[1]
    assert store.load_measure_guidance(tmp_path) == saved


def test_withdrawal_preserves_original_range_and_clears_unrelated_inputs(tmp_path, owner):
    tracked, profile, clock, _ = owner
    first = _outlook()
    store.save_measure_guidance(tmp_path, first, profile_revision=profile.revision, revision=None)
    clock[0] += timedelta(seconds=1)
    app = _open(tmp_path, tracked, profile, clock[0])
    _control(app.checkbox, "Record management guidance for this measure").check().run()
    _control(app.selectbox, "Guidance to revise").select(first.end).run()
    _control(app.text_input, "Lower bound").set_value("0")
    _control(app.text_input, "Upper bound").set_value("100")
    _control(app.text_input, "Exact source wording").set_value("Draft revision.")
    _control(app.checkbox, "Management withdrew this guidance").check().run()
    assert not any(w.label == "Lower bound" for w in app.text_input)
    assert not _control(app.text_input, "Exact source wording").value
    _control(app.date_input, "Source publication date").set_value(date(2026, 4, 12))
    _control(app.text_input, "Exact source wording").set_value("Withdrawn pending review.")
    _control(app.text_input, "Issuer document URL").set_value(READING.source).run()
    assert app.warning and not any(w.label == "Save measure guidance" for w in app.button)
    _control(app.date_input, "Source publication date").set_value(date(2026, 5, 1)).run()
    _control(app.checkbox, "I checked the guidance, dates, definition and source").check().run()
    _control(app.button, "Save measure guidance").click().run()
    assert "Withdrawn" in _table(app) and "-20 to 0" in _table(app)
    initial, final = store.load_measure_guidance(tmp_path)[0]
    assert initial.interval == "-20 to 0" and final.withdrawn and final.high == final.low == ""
    assert not store.load_readings(tmp_path)[0]


def test_track_record_separates_wider_ranges_from_better_midpoints_and_counts_missing_periods(
        tmp_path, owner, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as module

    tracked, profile, clock, path = owner
    versions, readings = [], []
    periods = [("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"),
               ("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31")]
    for n, (start, end) in enumerate(periods):
        first = replace(_outlook(), start=start, end=end, metric="Cloud margin", definition="All cloud contracts.",
                        low="10", high="12", unit="Percent", published=start, saved_at=start + "T14:00:00Z")
        revised = replace(first, low="6" if n == 4 else "14", high="16", published=start[:8] + "20",
                          saved_at=start[:8] + "20T14:00:00Z")
        if n == 2:
            revised = replace(revised, saved_at=end + "T01:00:00Z")
        if n == 1:
            revised = replace(revised, low="", high="", withdrawn=True)
        versions.extend((first, revised))
        readings.append(replace(READING, start=start, end=end, published=end, saved_at=end + "T23:00:00Z",
                                metric=first.metric, unit=first.unit, definition=first.definition, amount="15.5"))
    # A future reporting period must not take a closed period's place.
    versions.append(replace(versions[-2], start="2026-04-01", end="2026-06-30", published="2026-04-02",
                            saved_at="2026-04-03T00:00:00Z"))
    monkeypatch.setattr(module, "load_measure_guidance", lambda root: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(readings), None))
    app = _open(tmp_path, tracked, profile, clock[0])

    def record():
        return _table(app, "Operating guidance across quarters")

    table = record()
    assert "2025-03-31" not in table and "2026-06-30" not in table and table.count("<tr>") == 5
    assert all(s in table for s in ("Withdrawn", "Retrospective", "+8 pp", "4.5 pp", "0.5 pp",
                                    "Wider without a closer midpoint", "Closer midpoint"))
    assert any("2 of 4 comparable" in w.value and "0 in the first range" in w.value and
               "2 in the latest" in w.value for w in app.caption)
    assert any("1 of 2 revised" in w.value for w in app.caption)
    assert any("Both ranges 0 · First only 0 · Latest only 2 · Neither 0" in w.value for w in app.caption)
    assert sum("Above the original ceiling" in w.value for w in app.caption) == 2
    assert any("2026-03-31" in w.value and "The new width alone" in w.value for w in app.caption)
    assert any("2025-12-31" in w.value and "The new midpoint alone" in w.value for w in app.caption)
    # Each range includes one reading at its exact boundary, but in different quarters.
    readings[-1] = replace(readings[-1], amount="6")
    readings[-2] = replace(readings[-2], amount="12")
    app.run()
    assert not app.exception
    assert any("1 in the first range · 1 in the latest range" in w.value for w in app.caption)
    assert any("Both ranges 0 · First only 1 · Latest only 1 · Neither 0" in w.value for w in app.caption)
    assert any("2026-03-31 · Below the original floor" in w.value for w in app.caption)
    assert any("2025-12-31 · Below the revised floor" in w.value for w in app.caption)
    readings.pop(-2)
    app.run()
    assert "Awaiting reading" in record() and "2025-03-31" not in record()
    assert any("1 of 4 comparable" in w.value for w in app.caption)
    readings.append(replace(readings[-1], definition="Retail contracts only.", saved_at="2026-04-16T00:00:00Z"))
    app.run()
    assert "Basis changed" in record() and "Wider without" not in record()
    assert any("0 of 4 comparable" in w.value for w in app.caption)
    assert not any("in the first range" in w.value for w in app.caption)
    assert not any("First only" in w.value for w in app.caption)
    assert not path.exists() and _load(tmp_path, tracked) == profile


def test_corrected_reading_explains_reversed_guidance_results_without_rescoring_history(tmp_path, owner, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as module

    tracked, profile, clock, path = owner
    first = replace(_outlook(), start=READING.start, end=READING.end, low="100", high="110",
                    published="2026-01-15", saved_at="2026-01-15T12:00:00Z")
    revised = replace(first, low="80", high="90", published="2026-02-15", saved_at="2026-02-15T12:00:00Z")
    old = replace(first, start="2025-10-01", end="2025-12-31", published="2025-11-01",
                  saved_at="2025-11-01T12:00:00Z")
    versions = [old, first, revised]
    original = replace(READING, amount="105", saved_at="2026-05-02T10:00:00Z",
                       source="https://example.org/original", excerpt="Initial reading")
    correction = replace(READING, amount="85", source="https://example.org/correction",
                         excerpt="Corrected reading")
    readings = [replace(READING, start=old.start, end=old.end, amount="110", published="2026-01-10",
                        saved_at="2026-01-11T00:00:00Z"), original, correction,
                replace(original, saved_at="2026-06-01T00:00:00Z", excerpt="Future reading")]
    monkeypatch.setattr(module, "load_measure_guidance", lambda root: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(readings), None))
    app = _open(tmp_path, tracked, profile, clock[0])

    def changes():
        return _table(app, "Guidance outcomes after reading corrections")

    assert all(s in changes() for s in ("Previous", "Latest", "105", "85", "15 above", "15 below",
                                         "Farther", "Closer"))
    assert any("2 of 2 comparable" in w.value and "1 in the first range · 2 in the latest range" in w.value
               for w in app.caption)
    assert any("1 of 1 revised quarters" in w.value for w in app.caption)
    assert not any("Future reading" in t.value for t in app.text)
    assert {original.source, correction.source} <= {b.proto.url for b in app.get("link_button")}
    readings.insert(2, replace(original, definition="New basis", saved_at="2026-05-05T12:00:00Z"))
    app.run()
    assert not changes()  # Never skip the immediate predecessor to recover a comparable figure.
    readings.pop(2)
    versions[2] = replace(revised, withdrawn=True, low="", high="")
    app.run()
    assert not changes()
    versions[2] = replace(revised, saved_at="2026-04-01T00:00:00Z")
    app.run()
    assert not changes()
    versions[:] = [first, revised]
    app.run()
    assert changes() and not _table(app, "Operating guidance across quarters")
    readings[2] = replace(correction, amount="105.00")
    app.run()
    assert not changes()
    assert not path.exists() and _load(tmp_path, tracked) == profile


def test_guidance_correction_context_does_not_change_the_saved_forecast_receipt():
    from dataclasses import asdict
    from hashlib import sha256
    from src.holdings_measure_guidance import comparison_history
    from src.holdings_operating_test import OperatingTest
    from src.personal_research_list import _json

    target = replace(_outlook(), start=READING.start, end=READING.end, published="2026-01-15",
                     saved_at="2026-01-16T12:00:00Z")
    prior = replace(READING, saved_at="2026-05-02T00:00:00Z", amount="0")
    review, earlier = next(comparison_history([target], [prior, READING], READING.identity, None))
    evidence = {"rule": "range", "comparison": {"versions": [asdict(target)], "reading": asdict(READING)}}
    assert earlier == (prior,) and OperatingTest("range", review).receipt == sha256(_json(evidence)).hexdigest()


def test_unchanged_bounds_never_count_as_a_revision_and_overlaps_hold_both_quarters(
        tmp_path, owner, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as module

    tracked, profile, clock, _ = owner
    q1 = replace(_outlook(), start="2025-10-01", end="2025-12-31", low="-10", high="-10",
                 published="2025-10-02", saved_at="2025-10-03T12:00:00Z")
    q2 = replace(q1, start=READING.start, end=READING.end, published="2026-01-01", saved_at="2026-01-02T12:00:00Z")
    versions = [q1, q2, replace(q2, low="-10.00", published="2026-01-11", saved_at="2026-01-11T10:00:00Z")]
    results = [replace(READING, start=q1.start, end=q1.end, amount="-10"), READING]
    monkeypatch.setattr(module, "load_measure_guidance", lambda root: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(results), None))
    app = _open(tmp_path, tracked, profile, clock[0])
    title = "Operating guidance across quarters"
    assert "Same bounds" in _table(app, title) and "Single target" in _table(app, title)
    assert any("2 of 2 comparable" in w.value for w in app.caption)
    assert not any("revised quarters" in w.value for w in app.caption)
    middle = replace(q2, low="-13.5", high="-9", published="2026-01-04", saved_at="2026-01-05T12:00:00Z")
    versions.insert(2, middle)
    versions.insert(3, replace(middle, low="-13.500", published="2026-01-07", saved_at="2026-01-07T10:00:00Z"))
    app.run()
    path = "Returned to original range · Below → Inside → Below"
    assert path in _table(app, title) and path in _table(app)
    assert not any("revised quarters" in w.value for w in app.caption)
    results[-1] = replace(READING, amount="-9")
    app.run()
    assert "Above → Inside → Above" in _table(app, title) and path not in _table(app)
    versions[2] = replace(middle, withdrawn=True, low="", high="")
    app.run()
    assert "Returned to original range" not in _table(app, title) + _table(app)
    versions[2] = middle
    versions[0] = replace(q1, end="2026-01-01")
    results[0] = replace(results[0], end="2026-01-01")
    app.run()
    assert _table(app, title).count("Overlapping dates") == 2
    assert "Returned to original range" not in _table(app, title) + _table(app)
    assert any("0 of 2 comparable" in w.value for w in app.caption)


def test_execution_keeps_short_quarters_visible_without_counting_them(tmp_path, owner, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as module

    tracked, profile, clock, _ = owner
    prior = replace(_outlook(), start="2025-10-18", end="2025-12-31", low="-10", high="-10",
                    published="2025-10-01", saved_at="2025-10-03T12:00:00Z")
    current = replace(prior, start=READING.start, end=READING.end, published="2026-01-01",
                      saved_at="2026-01-02T12:00:00Z")
    versions = [prior, current]
    readings = [replace(READING, start=prior.start, end=prior.end, amount="-10"), READING]
    monkeypatch.setattr(module, "load_measure_guidance", lambda root: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(readings), None))
    app = _open(tmp_path, tracked, profile, clock[0])
    title = "Operating guidance across quarters"
    # 75 vs 90 days. Still show the original period and the independent valid result.
    assert prior.end in _table(app, title) and "Length differs" in _table(app, title)
    assert any("1 of 2 comparable" in c.value and "0 in the first range" in c.value for c in app.caption)
    versions[0] = replace(prior, start="2025-10-17")
    readings[0] = replace(readings[0], start=versions[0].start)
    app.run()
    assert "Length differs" not in _table(app, title)
    assert any("2 of 2 comparable" in c.value and "1 in the first range" in c.value for c in app.caption)


def test_repeat_miss_compares_first_and_latest_targets_without_skipping_an_ineligible_period(
        tmp_path, owner, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as module

    tracked, profile, clock, _ = owner
    prior = replace(_outlook(), start="2025-10-01", end="2025-12-31", low="-10",
                    published="2025-10-01", saved_at="2025-10-02T12:00:00Z")
    current = replace(prior, start=READING.start, end=READING.end, published="2026-01-01",
                      saved_at="2026-01-03T12:00:00Z")
    versions = [prior, current]
    readings = [replace(READING, start=prior.start, end=prior.end, amount="-11"), READING]
    monkeypatch.setattr(module, "load_measure_guidance", lambda root: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(readings), None))
    app = _open(tmp_path, tracked, profile, clock[0])

    def pattern():
        assert not app.exception
        return "".join(t.value for t in app.text if "both quarters" in t.value)

    assert "Below the first and latest targets in both quarters" in pattern()
    revised = replace(current, low=READING.amount, published="2026-02-01", saved_at="2026-02-02T00:00:00Z")
    versions.append(revised)
    app.run()
    assert "Below the first targets in both quarters" in pattern() and "1 of 2" in pattern()
    versions[2] = replace(revised, withdrawn=True, low="", high="")
    versions.append(replace(revised, published="2026-02-11", saved_at="2026-02-12T00:00:00Z"))
    app.run()
    assert not pattern()
    versions[:] = [replace(prior, end="2025-12-30"), current]
    readings[0] = replace(readings[0], end=versions[0].end)
    app.run()
    assert not pattern()
    versions[:] = [prior, current]
    readings[0] = replace(readings[0], end=prior.end, amount=prior.low)
    app.run()
    assert not pattern()
    versions.insert(1, replace(prior, low="-8", published="2025-11-01", saved_at="2025-11-02T00:00:00Z"))
    app.run()
    assert "Below the latest targets in both quarters" in pattern() and "1 of 2" in pattern()


def test_repeated_miss_only_changes_when_both_quarters_were_known_before_the_correction(
        tmp_path, owner, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as module

    tracked, profile, clock, path = owner
    first = replace(_outlook(), start="2025-10-01", end="2025-12-31", low="-10",
                    published="2025-10-01", saved_at="2025-10-02T12:00:00Z")
    second = replace(first, start=READING.start, end=READING.end, published="2026-01-01",
                     saved_at="2026-01-02T00:00:00Z")
    revised = replace(second, low="-14", published="2026-02-01", saved_at="2026-02-02T00:00:00Z")
    versions = [first, second, revised]
    prior = replace(READING, start=first.start, end=first.end, amount="-11", published="2026-01-10",
                    saved_at="2026-01-11T00:00:00Z")
    new = replace(READING, saved_at="2026-05-05T12:00:00Z")
    correction = replace(prior, amount="-10", saved_at=READING.saved_at)
    readings = [prior, new, correction]
    monkeypatch.setattr(module, "load_measure_guidance", lambda root: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(readings), None))
    app = _open(tmp_path, tracked, profile, clock[0])

    def change():
        assert not app.exception
        return "".join(t.value for t in app.text if "Two-quarter comparison changed" in t.value)

    assert "2025-12-31" in change() and "First targets · Both below → No repeated miss" in change()
    assert "Latest targets" not in change()
    assert not any("Below the first targets in both quarters" in t.value for t in app.text)
    readings[:] = [prior, replace(correction, saved_at="2026-04-03T12:00:00Z"), new]
    app.run()
    assert not change()
    readings.append(replace(prior, saved_at=READING.saved_at))
    app.run()
    assert "First targets · No repeated miss → Both below" in change()
    assert any("Below the first targets in both quarters" in t.value for t in app.text)
    readings[-2] = replace(new, saved_at=READING.saved_at)
    app.run()
    assert not change()
    readings[-2] = new
    readings[1] = replace(readings[1], definition="Different")
    app.run()
    assert not change()
    assert not path.exists()


def test_latest_guidance_prefills_the_basis_and_explains_any_difference_before_saving(tmp_path, owner):
    tracked, profile, clock, path = owner
    original = replace(READING, unit="USD")
    store.save_reading(tmp_path, original, profile_revision=profile.revision, revision=None)
    guide = _outlook()
    store.save_measure_guidance(tmp_path, guide, profile_revision=profile.revision, revision=None)
    original_bytes = path.read_bytes()
    clock[0] = datetime(2026, 7, 17, 12, tzinfo=timezone.utc)
    future = replace(guide, metric="Later outlook", published="2026-06-15", saved_at=clock[0].isoformat())
    store.save_measure_guidance(tmp_path, future, profile_revision=profile.revision,
                                revision=store.load_measure_guidance(tmp_path)[1])
    app = _open(tmp_path, tracked, profile, clock[0] - timedelta(minutes=1))
    assert not any("Later outlook" in label for label in _control(app.selectbox, "Operating measure").options)
    assert _control(app.selectbox, "Unit").value == guide.unit
    _control(app.date_input, "Period starts").set_value(date.fromisoformat(guide.start))
    _control(app.date_input, "Period ends").set_value(date.fromisoformat(guide.end)).run()
    assert not any("differs from guidance" in w.value for w in app.warning)
    _control(app.selectbox, "Unit").select("USD").run()
    assert any("differs from guidance" in w.value and "USD millions" in w.value for w in app.warning)
    assert path.read_bytes() == original_bytes


def test_exact_period_metric_and_as_of_revision_required_to_compare():
    from src.holdings_measure_guidance import comparisons

    first = replace(_outlook(), low="20", high="25", unit="Percent")
    revision = replace(first, published="2026-05-15", saved_at="2026-05-20T10:00:00Z", low="18", high="21")
    actual = replace(READING, start=first.start, end=first.end, unit="Percent", amount="20",
                     published="2026-07-11", saved_at="2026-07-11T20:00:00Z")
    corrected = replace(actual, amount="19.5", saved_at="2026-07-12T20:00:00Z")
    now = datetime(2026, 7, 13, tzinfo=timezone.utc)

    def result(rows, versions=(first, revision)):
        return comparisons(versions, rows, READING.identity, now)[0]

    assert result([actual]).results == ("Within range", "Within range")
    assert result([actual, corrected]).results == ("0.5 pp below", "Within range")
    assert result([replace(actual, amount="25.05")]).results == ("0.05 pp above", "4.05 pp above")
    assert result([replace(actual, amount="21")], [replace(first, low="21", high="21")]).results == ("Matched",)
    for change in (dict(unit="USD"), dict(timing="Quarter end"), dict(definition="Retail only.")):
        review = result([actual, replace(corrected, **change)])
        assert review.problem == "Basis changed" and not review.results
    assert result([replace(actual, start="2026-04-02")]).problem == "Dates differ"
    assert result([replace(actual, sec_cik="0000099999")]).problem == "Awaiting reading"
    assert result([replace(actual, metric="Other")]).problem == "Awaiting reading"
    assert result([actual, replace(corrected, saved_at="2026-07-15T00:00:00Z")]).reading == actual
    assert result([actual], [first, replace(revision, saved_at="2026-07-15T00:00:00Z")]).versions == (first,)
    assert result([actual], [first, replace(revision, saved_at="2026-07-01T00:00:00Z")]).status == "Retrospective"
    withdrawn = replace(revision, withdrawn=True, low="", high="")
    stopped = result([actual], (first, withdrawn))
    assert stopped.status == "Withdrawn" and not stopped.results
    restarted = result([actual], (first, withdrawn, replace(revision, published="2026-05-23",
                                                           saved_at="2026-05-24T10:00:00Z")))
    assert restarted.status == "Reissued" and restarted.results[-1] == "Within range"
    delayed = replace(restarted.versions[-1], saved_at="2026-06-30T00:00:00Z")
    assert result([actual], (first, withdrawn, delayed)).status == "Reissued · Retrospective"
