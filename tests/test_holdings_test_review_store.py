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
