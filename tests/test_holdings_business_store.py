"""Synthetic operating measures in a temporary private profile."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from src import holdings_business_store as store
from src.personal_research_list import _json, remove_research_issuer
from test_holdings_profile import _add, _load, _path, _position, _save


NOW = datetime(2026, 5, 15, 12, tzinfo=timezone.utc)
READING = store.BusinessReading(
    "FICT", "0000001234", "Net deposits", "Cash received less withdrawals.", "USD millions", "During quarter",
    "2026-01-01", "2026-03-31", "-13.5", "2026-05-01", "Net deposits were negative $13.5 million.",
    "https://example.org/investors/results", NOW.isoformat(),
)


@pytest.fixture
def owner(tmp_path, monkeypatch):
    _add(tmp_path, *READING.identity)
    tracked = _add(tmp_path, "OTHER", "0000002222")
    profile = _save(tmp_path, tracked, tuple(_position(i) for i in tracked))
    clock = [NOW + timedelta(seconds=1)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    return tracked, profile, clock, _path(tmp_path).with_name(store._FILE)


def _append(root, profile, draft=READING, revision=None):
    return store.save_reading(root, draft, profile_revision=profile.revision, revision=revision)


def _outlook():
    return store.MeasureGuidance(*READING.identity, READING.metric, READING.definition, READING.unit, READING.timing,
                                 "2026-04-01", "2026-06-30", "-20", "0", False, "2026-04-12",
                                 "Deposits expected between minus twenty and zero.", READING.source, NOW.isoformat())


def test_measure_guidance_uses_exact_units_public_dates_and_ordered_revisions():
    first = _outlook()
    assert first.series == READING.series and first.identity == READING.identity
    point = replace(first, published="2026-04-13", low="0")
    withdrawn = replace(point, low="", high="", withdrawn=True, published="2026-04-14")
    other = replace(first, metric="Customers", unit="Count", low="10", high="20")
    store._validate_guidance([first, other, point, withdrawn, replace(point, published="2026-05-01")])
    for fields in (dict(high="-21"), dict(high="1e7"), dict(unit="Count"), dict(unit="Count", low="0.25"),
                   dict(published=first.end, saved_at="2026-07-01T00:00:00Z"), dict(published="2026-05-16"),
                   dict(withdrawn=True), dict(withdrawn=1), dict(source="https://example.org/x?q=private"),
                   dict(start="2026-01-01"), dict(unit="Shares"), dict(low=""), dict(excerpt="")):
        with pytest.raises(ValueError):
            replace(first, **fields)
    for rows in ([withdrawn], [first, withdrawn, replace(withdrawn, published="2026-05-01")], [point, first],
                 [first, replace(point, published=first.published)], [first, replace(point, start="2026-04-02")],
                 [first, replace(point, unit="USD")], [first, replace(point, timing="Quarter end")],
                 [first, replace(point, definition="After refunds.")]):
        with pytest.raises(ValueError):
            store._validate_guidance(rows)


def test_guidance_is_private_append_only_and_separate_from_readings(tmp_path, owner, monkeypatch):
    tracked, profile, clock, path = owner
    first = _outlook()
    _append(tmp_path, profile)
    original = path.read_bytes()
    guidance = path.with_name(store._GUIDANCE_FILE)

    def load():
        return store.load_measure_guidance(tmp_path)

    def save(row, revision=None, sheet=profile):
        return store.save_measure_guidance(tmp_path, row, profile_revision=sheet.revision, revision=revision)

    assert load() == ((), None)
    with pytest.raises(ValueError):
        save(READING)
    with pytest.raises(ValueError):
        _append(tmp_path, profile, first, store.load_readings(tmp_path)[1])
    with pytest.raises(ValueError):
        save(replace(first, sec_cik="0000002222"))
    saved = save(first)
    assert saved.saved_at == clock[0].isoformat() and guidance.stat().st_mode & 0o777 == 0o600
    clock[0] += timedelta(seconds=1)
    revised = replace(first, published="2026-05-01", high="10")
    with pytest.raises(ValueError):
        save(revised)
    updated = save(revised, load()[1])
    assert load()[0] == (saved, updated) and path.read_bytes() == original
    clock[0] += timedelta(seconds=1)
    sheet = _save(tmp_path, tracked, profile.positions, confirmed=False)
    with pytest.raises(ValueError):
        save(replace(first, published="2026-05-02"), load()[1], sheet)
    intact = guidance.read_bytes()
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    with pytest.raises(ValueError):
        load()
    with pytest.raises(ValueError):
        save(first)
    assert guidance.read_bytes() == intact and path.read_bytes() == original


def test_new_reading_rechecks_the_guidance_used_for_dates_under_the_same_lock(tmp_path, owner):
    _, profile, clock, path = owner
    first = replace(_outlook(), start=READING.start, end=READING.end, published="2026-01-15")
    saved = store.save_measure_guidance(tmp_path, first, profile_revision=profile.revision, revision=None)
    clock[0] += timedelta(seconds=1)
    revised = store.save_measure_guidance(tmp_path, replace(first, high="5", published="2026-03-14"),
                                          profile_revision=profile.revision,
                                          revision=store.load_measure_guidance(tmp_path)[1])
    with pytest.raises(ValueError):
        store.save_reading(tmp_path, READING, profile_revision=profile.revision, revision=None, guide=saved)
    assert not path.exists()
    record = store.save_reading(tmp_path, READING, profile_revision=profile.revision, revision=None, guide=revised)
    assert store.load_readings(tmp_path)[0] == (record,)


def test_validate_reported_units_quarter_dates_and_public_source():
    assert READING.series == ("Net deposits", "Cash received less withdrawals.", "USD millions", "During quarter")
    assert replace(READING, unit="Count", timing="Quarter end", amount="0", published=READING.end).amount == "0"
    assert replace(READING, amount="+1234567890123456.123456").amount.startswith("+")
    for fields in (dict(ticker="bad"), dict(sec_cik="0"), dict(metric=""), dict(metric="m" * 81),
                   dict(definition=" leading"), dict(definition="d" * 241), dict(excerpt="two\nlines"),
                   dict(excerpt="e" * 361), dict(unit="Shares"), dict(timing="Annual"),
                   dict(start="2025-10-01"), dict(end="2026-02-01"), dict(published="2026-03-30"),
                   dict(published="2026-05-16"), dict(saved_at="2026-05-15T12:00:00"), dict(amount=1),
                   dict(unit="Count", amount="-1"), dict(unit="Count", amount="1.5"),
                   dict(amount="12345678901234567"), dict(amount="1.0000001"), dict(amount="1e6"),
                   dict(amount="NaN"), dict(amount="1,000"), dict(source="http://example.org/q"),
                   dict(source="https://example.org/"), dict(source="https://example.internal/q"),
                   dict(source="https://example.org/report?private=1"), dict(source="https://example.org/r#q"),
                   dict(source="https://www.sec.gov/Archives/edgar/data/2222/000000222226000001/q.htm")):
        with pytest.raises(ValueError):
            replace(READING, **fields)


def test_restore_earlier_transcription_as_a_new_version_without_accepting_duplicates(tmp_path, owner):
    _, profile, clock, _ = owner
    first = _append(tmp_path, profile)

    def append(**fields):
        clock[0] += timedelta(seconds=1)
        return _append(tmp_path, profile, replace(READING, **fields), store.load_readings(tmp_path)[1])

    error = append(amount="-1.35")
    restored = append(amount="-13.50")
    other = append(metric="Another series")
    with pytest.raises(ValueError):
        append(amount="-13.5")
    assert store.load_readings(tmp_path)[0] == (first, error, restored, other)


def test_preserve_same_day_corrections_and_revised_basis_without_rewriting_positions(tmp_path, owner):
    tracked, profile, clock, path = owner
    assert store.load_readings(tmp_path) == ((), None)
    first = _append(tmp_path, profile)
    assert first == replace(READING, saved_at=clock[0].isoformat())
    assert path.stat().st_mode & 0o777 == 0o600

    def revise(**fields):
        clock[0] += timedelta(seconds=1)
        return _append(tmp_path, profile, replace(READING, **fields), store.load_readings(tmp_path)[1])

    corrected = revise(amount="-13.45")
    case = revise(metric="NET DEPOSITS", published="2026-04-20")
    other = revise(ticker="OTHER", sec_cik="0000002222", published="2026-04-01")
    latest = revise(definition="Net deposits excluding transfers.", unit="USD", amount="-12000000",
                    published="2026-05-10", excerpt="Excluding transfers, net deposits were negative $12 million.")
    assert latest.series != first.series
    assert store.load_readings(tmp_path)[0] == (first, corrected, case, other, latest)
    before = path.read_bytes()
    for change in (dict(amount="-13.55"), dict(start="2026-01-02", published="2026-05-11"),
                   dict(definition=latest.definition, unit=latest.unit, amount="-12000000.000",
                        published=latest.published, excerpt=latest.excerpt)):
        with pytest.raises(ValueError):
            revise(**change)
    assert path.read_bytes() == before and _load(tmp_path, tracked) == profile


def test_one_concurrent_save_wins_and_stale_edits_leave_history_intact(tmp_path, owner):
    _, profile, clock, path = owner

    def save(value):
        try:
            return _append(tmp_path, profile, replace(READING, amount=value))
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = tuple(row for row in pool.map(save, ("21", "23")) if row)
    assert len(saved) == 1 and store.load_readings(tmp_path)[0] == saved
    before = path.read_bytes()
    clock[0] += timedelta(seconds=1)
    with pytest.raises(ValueError):
        _append(tmp_path, profile, replace(READING, amount="25"))
    assert path.read_bytes() == before


def test_confirmed_exact_issuer_current_revision_and_private_mode_required(tmp_path, owner, monkeypatch):
    tracked, profile, clock, path = owner
    provisional = _save(tmp_path, tracked, profile.positions, confirmed=False)
    with pytest.raises(ValueError):
        _append(tmp_path, provisional)
    current = _save(tmp_path, tracked, profile.positions)
    with pytest.raises(ValueError):
        _append(tmp_path, profile)
    with pytest.raises(ValueError):
        _append(tmp_path, current, replace(READING, sec_cik="0000002222"))
    with pytest.raises(ValueError):
        _append(tmp_path, current, replace(READING, saved_at=(clock[0] - timedelta(days=1)).isoformat()))
    remaining = remove_research_issuer("local", "0000002222", project_root=tmp_path)
    with pytest.raises(ValueError):
        _append(tmp_path, _load(tmp_path, remaining))
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    with pytest.raises(ValueError):
        store.load_readings(tmp_path)
    with pytest.raises(ValueError):
        _append(tmp_path, current)
    assert not path.exists()


def test_unsafe_or_reordered_history_is_never_replaced(tmp_path, owner):
    _, profile, clock, path = owner
    _append(tmp_path, profile)
    clock[0] += timedelta(seconds=1)
    _append(tmp_path, profile, replace(READING, published="2026-05-10"), store.load_readings(tmp_path)[1])
    path.chmod(0o644)
    with pytest.raises(ValueError):
        store.load_readings(tmp_path)
    path.chmod(0o600)
    original = path.read_bytes()
    packet = json.loads(original)
    del packet["sha256"]
    packet["entries"][1]["published"] = "2026-04-29"
    reordered = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest()))
    for bad in (reordered, original.replace(b"FICT", b"FAKE")):
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            store.load_readings(tmp_path)
        with pytest.raises(ValueError):
            _append(tmp_path, profile)
        assert path.read_bytes() == bad
