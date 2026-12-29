"""Verify offline restoration of a synthetic dated position history."""
from pathlib import Path

import pytest

from src import local_profile_recovery as recovery
from src import personal_refresh_store as monitor
from src.personal_filing_check import refresh_tracked
from src.personal_research_list import remove_research_issuer
from test_holdings_profile import _add, _load, _path, _position, _save
from test_personal_refresh_store import AGENT, OTHER, monitor_sources as monitor_sources


def _build(root):
    for name in ("outputs/local", "data/local"):
        path = root / name
        path.mkdir(parents=True)
        path.chmod(0o700)
    tracked = _add(root)
    _save(root, tracked, [_position(tracked[0], 27.25, 18.125)], as_of="2025-06-02", confirmed=False)
    _save(root, tracked, [_position(tracked[0], 30, 18.625)], as_of="2025-06-03")
    return tracked


def _args(root, digest):
    return ["--root", str(root), "--expected-sha256", digest, "--verify-restore", "--verify-positions"]


@pytest.mark.parametrize("damage", [None, "first-estimates", "candidate-criteria", "daily-reading", "portfolio-tests",
                                    "research-priorities", "portfolio-alerts", "business-test-reviews",
                                    "business-kpi-reviews", "joint-gap-reviews", "missing judgment"])
def test_research_history_restore_checks_contents_and_judgment_links_even_with_matching_bytes(tmp_path, capsys, damage):
    from src import holdings_candidate_criteria as criteria, holdings_daily_session as daily
    from src import holdings_first_estimates as initial, holdings_research_priority as priorities
    from src.holdings_private_history import publish_history
    from src.personal_research_list import _list_directory
    from test_holdings_candidate_changes import _priority

    source, restored = tmp_path / "source", tmp_path.resolve() / "copy"
    tracked = _build(source)
    profile = _load(source, tracked)
    key = profile.positions[0].identity
    initial._save(source, profile.revision, None, None, key, "2090-01-01", "2090-03-31",
                  "Revenues", "12345", "Private first estimate.")
    criteria.save(source, profile.revision, None, ("1", "", "", ""), "")
    question = daily.Question.build(("research", key), "filed", "Title", "Basis", "Check")
    daily._save(source, profile.revision, None, None, question, "Read", question.topic)
    if damage == "missing judgment":
        old = _priority(("MOCK", "0000003210"), key)
        row = priorities.LinkedPriority(**vars(old), origin="7"*64)
        with _list_directory(source) as fd:
            publish_history(fd, priorities._FILE, priorities._schema([row]), [row])
    elif damage:
        _path(source).with_name(f"local.{damage}.json").write_bytes(b"Unreadable private history")
    else:
        _save(source, tracked, profile.positions, as_of="2025-06-04", confirmed=False)
    count, digest = recovery.backup_local_profile(source, restored)
    result = recovery.main([*_args(restored, digest), "--source-root", str(source)])
    out, err = capsys.readouterr()
    assert result == int(bool(damage))
    assert ("Position recovery could not be verified" in err) == bool(damage)
    assert all(x not in out+err for x in (*key, "Private first estimate", "Unreadable private", str(tmp_path)))
    assert recovery.fingerprint_local_profile(restored) == (count, digest) == recovery.fingerprint_local_profile(source)


@pytest.mark.parametrize("cache", ["absent", "full", "restrictions"])
def test_private_backup_reopens_both_versions_without_printing_holdings(tmp_path, capsys, sources, cache):
    source = tmp_path / "original"
    copy = Path(tmp_path).resolve() / "restored"
    tracked = _build(source)
    if cache != "absent":
        sources["split_day"] = 9
        scope = dict(profile_key="local", project_root=source)
        revision, previous = monitor.load_refresh(tracked=tracked, **scope)
        results = refresh_tracked(tracked, previous, user_agent=AGENT, **scope)
        monitor.save_refresh(tracked=tracked, results=results, revision=revision, **scope)
        if cache == "restrictions":
            tracked = _add(source, OTHER.ticker, OTHER.sec_cik)
        sources["calls"].clear()
    count, checksum = recovery.backup_local_profile(source, copy)
    assert recovery.main([*_args(copy, checksum), "--source-root", str(source)]) == 0
    out, err = capsys.readouterr()
    assert not err and "2 saved versions" in out
    assert all(value not in out for value in ("FICT", "0000001234", "27.25", "18.625", "2025-06-03",
                                               "2026-11-09", "2026-03-01", OTHER.ticker, AGENT))
    _, rows = monitor.load_refresh("local", tracked, project_root=copy)
    if cache == "absent":
        assert not rows
    else:
        assert monitor.split_boundary(rows[0]) == "2026-11-09" and rows[0]["_last_inventory"]
        assert bool(rows[0]["_history"]) == (cache == "full")
    assert not sources["calls"]
    assert _load(source, tracked).history == _load(copy, tracked).history
    assert not _load(copy, tracked).history[0].confirmed
    assert (count, checksum) == recovery.fingerprint_local_profile(copy)


@pytest.mark.parametrize("guidance", [False, True])
def test_recovery_reopens_private_operating_measures_before_accepting_a_copy(tmp_path, monkeypatch, capsys, guidance):
    from src import holdings_business_store as store
    from test_holdings_business_store import NOW, READING, _outlook

    tracked = _build(tmp_path)
    monkeypatch.setattr(store, "_now", lambda: NOW)
    save = store.save_measure_guidance if guidance else store.save_reading
    record = _outlook() if guidance else READING
    save(tmp_path, record, profile_revision=_load(tmp_path, tracked).revision, revision=None)
    path = _path(tmp_path).with_name(store._GUIDANCE_FILE if guidance else store._FILE)
    assert recovery.main(_args(tmp_path, recovery.fingerprint_local_profile(tmp_path)[1])) == 0
    capsys.readouterr()
    path.write_bytes(path.read_bytes().replace(record.excerpt.encode(), b"changed wording"))
    # The copy itself has a fresh fingerprint, but the optional history is internally inconsistent.
    fingerprint = recovery.fingerprint_local_profile(tmp_path)
    assert recovery.main(_args(tmp_path, fingerprint[1])) == 1
    out, err = capsys.readouterr()
    assert not out and "operating measures" in err
    assert all(value not in err for value in (str(tmp_path), record.ticker, record.metric, record.excerpt))
    assert recovery.fingerprint_local_profile(tmp_path) == fingerprint


def test_recovery_cannot_drop_the_operating_target_of_a_locked_assumption(tmp_path, monkeypatch, capsys):
    from dataclasses import replace
    from datetime import timedelta
    from src import holdings_business_store as store, holdings_expectations as forecasts
    from src.holdings_measure_guidance import measure_reference
    from test_holdings_business_store import _outlook
    from test_holdings_event_estimates import LOCKED, TARGET
    from test_holdings_measure_links import _choices, _draft, _submit

    tracked = _build(tmp_path)
    saved = LOCKED - timedelta(minutes=5)
    monkeypatch.setattr(store, "_now", lambda: saved)
    monkeypatch.setattr(forecasts, "_now", lambda: LOCKED)
    guide = replace(_outlook(), start=TARGET.start, end=TARGET.end, saved_at=saved.isoformat())
    store.save_measure_guidance(tmp_path, guide, profile_revision=_load(tmp_path, tracked).revision, revision=None)
    app = _draft(tmp_path)
    app.text_input[1].set_value("Funding offsets churn.")
    _choices(app).select((measure_reference(guide), "range"))
    _submit(app, preview=True)
    _submit(app)
    assert app.success and recovery.main(_args(tmp_path, recovery.fingerprint_local_profile(tmp_path)[1])) == 0
    capsys.readouterr()
    _path(tmp_path).with_name(store._GUIDANCE_FILE).unlink()
    assert recovery.main(_args(tmp_path, recovery.fingerprint_local_profile(tmp_path)[1])) == 1
    out, err = capsys.readouterr()
    assert not out and "Position recovery could not be verified" in err
    assert all(s not in err for s in (guide.ticker, guide.metric, guide.source, str(tmp_path)))


@pytest.mark.parametrize("problem", ["unreadable", "wrong_issuer"])
def test_restore_rejects_invalid_monitor_evidence_even_with_matching_fingerprint(tmp_path, capsys, problem):
    tracked = _build(tmp_path)
    cache = _path(tmp_path).with_name("local.monitor.json.gz")
    record = dict(ticker=tracked[0].ticker, sec_cik=OTHER.sec_cik, inventory=None, split="2025-06-04")
    raw = b"truncated" if problem == "unreadable" else monitor._pack("local", monitor._RESTRICTIONS, [record])
    cache.write_bytes(raw)
    cache.chmod(0o600)
    _, digest = recovery.fingerprint_local_profile(tmp_path)
    assert recovery.main(_args(tmp_path, digest)) == 1
    out, err = capsys.readouterr()
    assert not out and "Position recovery could not be verified" in err
    assert all(value not in err for value in (str(tmp_path), "FICT", OTHER.sec_cik, "2025-06-04", "27.25"))


@pytest.mark.parametrize("problem", ["missing", "damaged", "unmatched", "changed"])
def test_unusable_copy_fails_even_when_initial_fingerprint_matches(tmp_path, capsys, monkeypatch, problem):
    tracked = _build(tmp_path)
    if problem == "missing":
        _path(tmp_path).unlink()
    elif problem == "damaged":
        _path(tmp_path).write_text("{}")
    elif problem == "unmatched":
        remove_research_issuer("local", tracked[0].sec_cik, project_root=tmp_path)
    else:
        original = recovery._verify_positions

        def concurrent_edit(root):
            result = original(root)
            _path(root).write_text("{}")
            return result

        monkeypatch.setattr(recovery, "_verify_positions", concurrent_edit)
    _, digest = recovery.fingerprint_local_profile(tmp_path)
    assert recovery.main(_args(tmp_path, digest)) == 1
    out, err = capsys.readouterr()
    assert not out and "Position recovery could not be verified" in err and "FICT" not in err


@pytest.mark.parametrize("damage", ["yahoo", "external", "wrong_fund", "malformed", None])
def test_recovery_reads_every_existing_benchmark_even_if_stale_or_unused(tmp_path, monkeypatch, capsys, damage):
    from datetime import timedelta

    from src import holdings_benchmarks as funds
    from test_holdings_benchmarks import CSV, NOW, SOURCE, _split_fetch

    _build(tmp_path)
    scope = dict(profile_key="local", project_root=tmp_path, today=NOW.date())
    monkeypatch.setattr(funds, "_now", lambda: NOW)
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    # A valid restriction with no post-split closes must still be restorable.
    failures = funds.refresh_benchmarks(**scope, fetcher=_split_fetch(3, before_close=True))
    assert "two post-split closes" in failures["QQQ"]
    monkeypatch.setattr(funds, "_now", lambda: NOW + timedelta(days=30))
    monkeypatch.setattr(funds, "fetch_benchmark_prices", lambda *a, **k: pytest.fail("Unexpected provider call"))
    directory = _path(tmp_path).parent
    if damage in ("yahoo", "external"):
        (directory / funds._filename("QQQ", damage)).write_bytes(b"private damaged record")
    elif damage == "wrong_fund":
        (directory / funds._filename("SPY", "yahoo")).write_bytes(
            (directory / funds._filename("QQQ", "yahoo")).read_bytes())
    elif damage == "malformed":
        (directory / funds._filename("SPY", "yahoo")).write_bytes(b'{}')
    count, digest = recovery.fingerprint_local_profile(tmp_path)
    assert recovery.main(_args(tmp_path, digest)) == int(damage is not None)
    out, err = capsys.readouterr()
    if damage:
        assert not out and "benchmark" in err.lower()
    else:
        assert "3 benchmark histories" in out and not err
    assert all(value not in err + out for value in ("QQQ", "SPY", "FICT", str(tmp_path), "private damaged record"))
    assert recovery.fingerprint_local_profile(tmp_path) == (count, digest)
