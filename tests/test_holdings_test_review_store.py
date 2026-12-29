"""Synthetic, private reviews of all the dated wording for one hypothesis link."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from src import holdings_hypothesis_store as hypotheses, holdings_test_review_store as store
from src.personal_research_list import _json
from test_holdings_hypothesis_store import A, B, _append
from test_holdings_profile import _add, _load, _path, _position, _save


NOW = datetime(2026, 6, 4, 12, tzinfo=timezone.utc)
FIRST = (date(2026, 5, 2), "Bookings grew.", "https://example.org/first")
SECOND = (date(2026, 5, 3), "Bookings declined.", "https://example.org/second")
NOTE = "The two segments may have different renewal periods."


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setattr(hypotheses, "_now", lambda: NOW.replace(month=5, day=1))
    monkeypatch.setattr(store, "_now", lambda: NOW)
    _add(tmp_path, *A.identity)
    tracked = _add(tmp_path, *B.identity)
    profile = _save(tmp_path, tracked, tuple(_position(i, 13, 99) for i in tracked))
    row = _append(tmp_path, profile, links=(replace(A, test="Bookings grow."), B))
    summary = dict(end=date(2026, 3, 31), released=date(2026, 5, 1), status="Transcription",
                   accession="0000000001-26-000001", facts=[FIRST, SECOND])
    summaries = {A.identity: summary, B.identity: dict(summary)}
    options = dict(summaries=summaries, today=NOW.date(), profile_revision=profile.revision,
                   evidence_sha256=store.review_digest(row, A.identity, summaries, NOW.date()),
                   history_revision=hypotheses.load_hypotheses(tmp_path)[1], revision=None)
    return tracked, profile, row, options, _path(tmp_path).with_name(store._FILE)


def test_dated_filing_reviews_preserve_prior_forecast_links_and_validate_the_eastern_day(tmp_path, owner):
    from dataclasses import asdict

    _, _, row, _, path = owner
    args = (row.saved_at, *A.identity, "a"*64, NOTE, "2026-06-03T01:00:00Z", "2026-05-14T12:00:00Z",
            "First pair.", "Check bookings.")
    original = store.FilingReview(*args)
    reference = sha256(_json((asdict(original), asdict(row)))).hexdigest()
    assert "review_by" not in asdict(original)
    path = path.with_name("local.business-filing-reviews.json")

    def packet(schema, entries):
        body = dict(schema=schema, entries=entries)
        path.write_bytes(_json(dict(body, sha256=sha256(_json(body)).hexdigest())) + b"\n")
        path.chmod(0o600)

    packet("business-filing-reviews-v1", [asdict(original)])
    assert store.filing_review_index(tmp_path)[reference] == (original, row)
    dated = store.ScheduledFilingReview(*args, "2026-06-02")
    assert store.filing_reference(dated, row) != reference
    for invalid in ("2026-06-01", "2026-02-29", "20260604", "", None):
        with pytest.raises(ValueError):
            replace(dated, review_by=invalid)
    with pytest.raises(ValueError):
        replace(dated, next_test="")
    later = replace(dated, evidence_sha256="b"*64, saved_at="2026-06-03T02:00:00Z")
    entries = [asdict(original), asdict(later)]
    packet("business-filing-reviews-v2", entries)
    assert store.load_filing_reviews(tmp_path)[0] == (original, later)
    assert store.filing_review_index(tmp_path)[reference] == (original, row)
    packet("business-filing-reviews-v1", entries)
    with pytest.raises(ValueError):
        store.load_filing_reviews(tmp_path)


def test_filing_follow_up_requires_a_current_owner_and_open_due_parent_at_write_and_recovery(
        tmp_path, owner, monkeypatch):
    from dataclasses import asdict
    from src import holdings_filing_followups as tasks
    from src.local_profile_recovery import _verify_positions

    tracked, profile, row, _, path = owner
    review = store.ScheduledFilingReview(row.saved_at, *A.identity, "a"*64, NOTE, "2026-05-22T16:00:00Z",
                                         "2026-05-14T12:00:00Z", "First pair.", "Check bookings.", "2026-06-04")
    filing = path.with_name(store._FILINGS[0])
    body = dict(schema="business-filing-reviews-v2", entries=[asdict(review)])
    filing.write_bytes(_json(dict(body, sha256=sha256(_json(body)).hexdigest())) + b"\n")
    filing.chmod(0o600)
    original = filing.read_bytes()
    action = path.with_name(tasks._FILE)
    task, = tasks.filing_tasks(tmp_path, profile, NOW)
    clock = [NOW]
    monkeypatch.setattr(store, "_now", lambda: clock[0])

    def commit(item=task, note="Check again.", due="2026-06-06", revision=profile.revision):
        return tasks.save_follow_up(tmp_path, item, revision, note, due)

    clock[0] = NOW - timedelta(hours=9)
    with pytest.raises(ValueError):
        commit()
    clock[0] = NOW
    for change in (dict(due="2026-06-04"), dict(due="invalid"), dict(note=""), dict(revision=None),
                   dict(item=replace(task, reference="f"*64)),
                   dict(item=replace(task, review=replace(review, next_test="Changed.")))):
        with pytest.raises(ValueError):
            commit(**change)
    assert not action.exists()
    from src import holdings_operating_test
    from test_holdings_expectations import ENTRY
    entry = replace(ENTRY, ticker=A.ticker, sec_cik=A.sec_cik, filing_review_ref=task.reference,
                    filing_change="Check volumes.", measure_ref="e"*64, measure_rule="floor", reason="Volumes fell.")
    with monkeypatch.context() as patch:
        def corrected(entries, root, *, now, directory):
            assert tuple(entries) == (entry,) and directory is not None and now == NOW
            return {entry: object()}

        patch.setattr(holdings_operating_test, "operating_tests", corrected)
        with pytest.raises(ValueError):
            tasks.save_follow_up(tmp_path, task, profile.revision, "Needs more work.", "", operating={entry: None})
    assert not action.exists()
    commit()
    before = action.read_bytes()
    assert action.stat().st_mode & 0o777 == 0o600
    clock[0] += timedelta(days=2)
    with pytest.raises(ValueError):
        commit(due="")
    assert action.read_bytes() == before
    current, = tasks.filing_tasks(tmp_path, profile, clock[0])
    assert current.due == "2026-06-06" and current.history[0].note == "Check again."
    commit(item=current, note="No longer comparable.", due="")
    finished, = tasks.filing_tasks(tmp_path, profile, clock[0])
    assert not finished.due and len(finished.history) == 2
    clock[0] += timedelta(seconds=1)
    with pytest.raises(ValueError):
        commit(item=finished, due="")
    assert filing.read_bytes() == original and _load(tmp_path, tracked) == profile
    _verify_positions(tmp_path)
    packet = json.loads(action.read_bytes())
    del packet["sha256"]
    earlier, last = packet["entries"]
    for entries in ([earlier, dict(last, reference="b"*64)],
                    [earlier, last, dict(last, saved_at=clock[0].isoformat())],
                    [earlier, dict(last, saved_at=(NOW + timedelta(hours=1)).isoformat())]):
        packet["entries"] = entries
        action.write_bytes(_json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n")
        with pytest.raises(ValueError):
            _verify_positions(tmp_path)


def test_kpi_review_checks_the_rule_time_and_version_and_never_clears_a_wording_review(
        tmp_path, owner, monkeypatch):
    from src import holdings_kpi_review as kpis

    tracked, profile, row, options, path = owner
    ids = tuple(p.identity for p in profile.positions)
    kpis._save(tmp_path, ids, {A.identity: "revenue"}, None, rules={A.identity: ("Year above", "100")})
    rule_revision = kpis.preferences(tmp_path)[2]
    hit = kpis.CheckedThreshold(A.identity, NOW - timedelta(days=2), "Revenue above 100",
                                "https://example.org/source", None, "a" * 64, "b" * 64, "c" * 64, NOW, rule_revision)
    digest = store.kpi_digest(row, hit)
    args = dict(evidence_sha256=digest, profile_revision=profile.revision, monitor_revision=None,
                history_revision=options["history_revision"], revision=None)
    snapshots = [{"snapshot_sha256": hit.snapshot_digest}]
    monkeypatch.setattr(store, "list_research_contexts", lambda **kw: snapshots)
    kpi_path = path.with_name(store._KPI_FILE)
    for changed in (replace(hit, checked_at=NOW - timedelta(days=1, seconds=1)),
                    replace(hit, checked_at=NOW + timedelta(seconds=1)),
                    replace(hit, accepted=NOW.replace(month=5, day=1)),
                    replace(hit, basis_digest="d" * 64), replace(hit, identity=B.identity)):
        with pytest.raises(ValueError):
            store.save_kpi_review(tmp_path, row, changed, NOTE, **args)
    assert not kpi_path.exists()
    with pytest.raises(ValueError):
        store.save_kpi_review(tmp_path, row, hit, NOTE, **dict(args, monitor_revision=(9,)))
    for stale in ([], [{"snapshot_sha256": "f" * 64}], [*snapshots, {"snapshot_sha256": "e" * 64}]):
        with monkeypatch.context() as changed:
            changed.setattr(store, "list_research_contexts", lambda **kw: stale)
            with pytest.raises(ValueError):
                store.save_kpi_review(tmp_path, row, hit, NOTE, **args)
    assert not kpi_path.exists()
    result = store.save_kpi_review(tmp_path, row, hit, NOTE, **args)
    records, revision = store.load_test_reviews(tmp_path, kpi=True)
    assert records == (result,) and result.reading == hit.detail and result.interpretation == NOTE
    assert kpi_path.stat().st_mode & 0o777 == 0o600 and not path.exists()
    assert store.load_test_reviews(tmp_path) == ((), None)
    store.save_test_review(tmp_path, row, A.identity, "Possible seasonal change.", **options)
    original = kpi_path.read_bytes()
    monkeypatch.setattr(store, "_now", lambda: NOW + timedelta(minutes=1))
    with pytest.raises(ValueError):
        store.save_kpi_review(tmp_path, row, hit, NOTE, **dict(args, revision=revision))
    corrected = replace(hit, basis_digest="f" * 64)
    args.update(evidence_sha256=store.kpi_digest(row, corrected))
    with pytest.raises(ValueError):
        store.save_kpi_review(tmp_path, row, corrected, NOTE, **args)
    kpis._save(tmp_path, ids, {A.identity: "revenue"}, rule_revision, rules={A.identity: ("Year above", "90")})
    with pytest.raises(ValueError):
        store.save_kpi_review(tmp_path, row, corrected, NOTE, **dict(args, revision=revision))
    assert kpi_path.read_bytes() == original and _load(tmp_path, tracked) == profile


def test_review_clears_only_the_matching_kpi_in_one_hypothesis_and_preserves_later_wording(
        tmp_path, owner, monkeypatch):
    from src import holdings_kpi_review as kpis
    from src.holdings_hypothesis_ui import changed_hypotheses

    _, profile, row, options, _ = owner
    ids = tuple(p.identity for p in profile.positions)
    kpis._save(tmp_path, ids, {key: "revenue" for key in ids}, None,
               rules={key: ("Year above", "100") for key in ids})
    monkeypatch.setattr(hypotheses, "_now", lambda: NOW - timedelta(days=5))
    sibling = _append(tmp_path, profile, links=row.links, revision=options["history_revision"], event="New story")
    evidence = {link.identity: link.evidence_sha256 for link in row.links}
    hit = kpis.CheckedThreshold(A.identity, NOW - timedelta(days=2), "Revenue above 100",
                                "https://example.org/source", None, "a" * 64, "b" * 64, "c" * 64, NOW,
                                kpis.preferences(tmp_path)[2])
    other = replace(hit, identity=B.identity)
    monkeypatch.setattr(store, "list_research_contexts", lambda **kw: [{"snapshot_sha256": hit.snapshot_digest}])
    store.save_kpi_review(tmp_path, row, hit, NOTE, evidence_sha256=store.kpi_digest(row, hit),
                          profile_revision=profile.revision, history_revision=hypotheses.load_hypotheses(tmp_path)[1],
                          revision=None, monitor_revision=None)

    def prompts(first):
        targets = changed_hypotheses(tmp_path, profile, lambda q: evidence, options["summaries"], NOW,
                                     thresholds={A.identity: first, B.identity: other})
        return {item.saved_at: item for item in targets}

    refreshed = replace(hit, inventory_digest="d" * 64, snapshot_digest="e" * 64)
    current = prompts(refreshed)
    assert current[sibling.saved_at].thresholds == (refreshed, other)
    assert current[row.saved_at].thresholds == (other,) and A.identity in current[row.saved_at].wording
    changed = replace(hit, basis_digest="f" * 64)
    assert prompts(changed)[row.saved_at].thresholds == (changed, other)


def test_review_scope_is_the_exact_version_and_set_of_matching_passages_for_one_issuer(owner):
    _, _, row, options, _ = owner
    summaries = options["summaries"]
    summary = summaries[A.identity]
    original = options["evidence_sha256"]
    assert original and len(original) == 64

    def digest(**changes):
        return store.review_digest(row, A.identity, {A.identity: dict(summary, **changes)}, NOW.date())

    unrelated = (FIRST[0], "Cash flow rose.", FIRST[2])
    assert digest(facts=[SECOND, FIRST, FIRST, unrelated], close=52) == original
    assert store.review_digest(row, A.identity, summaries, NOW.date() + timedelta(days=1)) == original
    assert store.review_digest(row, B.identity, summaries, NOW.date()) != original
    assert store.review_digest(replace(row, event="New wording."), A.identity, summaries, NOW.date()) != original
    assert digest(eps_conflict=True) is None
    assert digest(facts=[unrelated, (date(2026, 5, 1), *FIRST[1:]), (date(2026, 6, 5), *SECOND[1:])]) is None
    for change in (dict(end=date(2026, 3, 30)), dict(released=FIRST[0]), dict(status="Historical"),
                   dict(accession="0000000001-26-000002"), dict(facts=[FIRST]),
                   dict(facts=[FIRST, (SECOND[0], "Bookings did not decline.", SECOND[2])]),
                   dict(facts=[FIRST, (SECOND[0], SECOND[1], "https://example.org/other")]),
                   dict(facts=[FIRST, (date(2026, 5, 4), *SECOND[1:])])):
        assert digest(**change) not in (None, original)


def test_private_append_reopens_a_correction_and_reversion_without_touching_links_or_positions(
        tmp_path, owner, monkeypatch):
    tracked, profile, row, options, path = owner
    original = hypotheses.load_hypotheses(tmp_path)
    assert store.load_test_reviews(tmp_path) == ((), None)
    first = store.save_test_review(tmp_path, row, A.identity, NOTE, **options)
    reviews, revision = store.load_test_reviews(tmp_path)
    assert reviews == (first,) and revision and first.interpretation == NOTE
    assert path.stat().st_mode & 0o777 == 0o600
    assert set(json.loads(path.read_bytes())["entries"][0]) == {
        "ticker", "sec_cik", "hypothesis_at", "saved_at", "evidence_sha256", "interpretation"}
    assert all(text not in path.read_text() for text in (FIRST[1], FIRST[2], row.event, row.links[0].test))
    assert store.latest_test_review(reviews, row, B.identity) is None
    monkeypatch.setattr(store, "_now", lambda: NOW + timedelta(minutes=1))
    with pytest.raises(ValueError):
        store.save_test_review(tmp_path, row, A.identity, "Same passages.", **dict(options, revision=revision))
    summary = options["summaries"][A.identity]
    summary["facts"] = [FIRST]
    changed = store.review_digest(row, A.identity, options["summaries"], NOW.date())
    with pytest.raises(ValueError):
        store.save_test_review(tmp_path, row, A.identity, NOTE, **dict(options, evidence_sha256=changed))
    second = store.save_test_review(tmp_path, row, A.identity, "A correction.",
                                    **dict(options, evidence_sha256=changed, revision=revision))
    reviews, revision = store.load_test_reviews(tmp_path)
    summary["facts"] = [FIRST, SECOND]
    assert store.latest_test_review(reviews, row, A.identity) == second
    monkeypatch.setattr(store, "_now", lambda: NOW + timedelta(minutes=2))
    third = store.save_test_review(tmp_path, row, A.identity, "Rechecked.", **dict(options, revision=revision))
    assert store.load_test_reviews(tmp_path)[0] == (first, second, third)
    assert hypotheses.load_hypotheses(tmp_path) == original and _load(tmp_path, tracked) == profile


def test_save_rejects_stale_clicks_superseded_versions_or_unheld_links(tmp_path, owner, monkeypatch):
    tracked, profile, row, options, path = owner

    def reject(**changes):
        with pytest.raises(ValueError):
            store.save_test_review(tmp_path, row, A.identity, NOTE, **dict(options, **changes))

    reject(today=NOW.date() - timedelta(days=1))
    reject(summaries={A.identity: dict(options["summaries"][A.identity], facts=[FIRST])})
    reject(evidence_sha256=None)
    provisional = _save(tmp_path, tracked, profile.positions, confirmed=False)
    reject(profile_revision=provisional.revision)
    reduced = _save(tmp_path, tracked, profile.positions[:1])
    reject(profile_revision=reduced.revision)
    restored = _save(tmp_path, tracked, profile.positions)
    reject()
    options.update(profile_revision=restored.revision)
    monkeypatch.setattr(hypotheses, "_now", lambda: NOW - timedelta(days=2))
    _append(tmp_path, restored, links=(A, B), revision=options["history_revision"])
    reject()
    reject(history_revision=hypotheses.load_hypotheses(tmp_path)[1])
    assert not path.exists()


def test_reject_invalid_notes_unsafe_mode_and_malformed_history_without_replacing_it(tmp_path, owner, monkeypatch):
    _, _, row, options, path = owner
    for text in ("", " padded", "new\nline", "x" * 241, False):
        with pytest.raises(ValueError):
            store.save_test_review(tmp_path, row, A.identity, text, **options)
    with monkeypatch.context() as mode:
        mode.setenv("COMMERCIAL_RESEARCH_MODE", "true")
        with pytest.raises(ValueError):
            store.load_test_reviews(tmp_path)
        with pytest.raises(ValueError):
            store.save_test_review(tmp_path, row, A.identity, NOTE, **options)
    assert not path.exists()
    store.save_test_review(tmp_path, row, A.identity, NOTE, **options)
    original = path.read_bytes()
    path.chmod(0o644)
    with pytest.raises(ValueError):
        store.load_test_reviews(tmp_path)
    path.chmod(0o600)
    for change in (dict(ticker="OTHER"), dict(sec_cik="0"), dict(interpretation=" "), dict(shares=3),
                   dict(hypothesis_at=NOW.isoformat()), dict(evidence_sha256="x" * 64)):
        packet = json.loads(original)
        del packet["sha256"]
        packet["entries"][0].update(change)
        bad = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest()))
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            store.load_test_reviews(tmp_path)
        with pytest.raises(ValueError):
            store.save_test_review(tmp_path, row, A.identity, NOTE, **options)
        assert path.read_bytes() == bad
