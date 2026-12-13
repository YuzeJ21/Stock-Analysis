import csv
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.profile_context import build_profile_context, profile_context_payload, render_profile_context_text


READINESS_FIELDS = (
    "ticker",
    "price_ready",
    "fundamentals_ready",
    "dcf_ready",
    "peer_ready",
    "updated_at",
)


def _write_csv(path: Path, fieldnames: tuple[str, ...], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_readiness(
    path: Path,
    *,
    ticker: str,
    price: bool = False,
    fundamentals: bool = False,
    dcf: bool = False,
    peer: bool = False,
    updated_at: str = "2026-07-15T19:30:00Z",
) -> None:
    _write_csv(
        path,
        READINESS_FIELDS,
        [
            {
                "ticker": ticker,
                "price_ready": price,
                "fundamentals_ready": fundamentals,
                "dcf_ready": dcf,
                "peer_ready": peer,
                "updated_at": updated_at,
            }
        ],
    )


def _write_feature_summary(path: Path, *, updated_at: str = "2026-07-15T19:30:00Z") -> None:
    _write_csv(path, ("feature", "ready", "updated_at"), [{"feature": "price", "ready": 1, "updated_at": updated_at}])


def _write_minimum_profile(root: Path, *, ticker: str = "NVDA") -> None:
    _write_readiness(
        root / "reports/ticker_readiness_report.csv",
        ticker=ticker,
        price=True,
        fundamentals=True,
        dcf=True,
        peer=False,
    )
    _write_feature_summary(root / "reports/feature_readiness_summary.csv")
    _write_csv(
        root / "prices.csv",
        ("ticker", "date", "close"),
        [{"ticker": ticker, "date": "2026-07-14", "close": 180.0}],
    )
    _write_csv(
        root / "fundamentals.csv",
        ("ticker", "as_of_date", "revenue"),
        [{"ticker": ticker, "as_of_date": "2026-06-30", "revenue": 1}],
    )


def _set_mtime(path: Path, timestamp: str) -> None:
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    seconds = parsed.timestamp()
    os.utime(path, (seconds, seconds))


def test_profile_context_uses_only_selected_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    _write_minimum_profile(tmp_path / "data/local", ticker="LOCAL")
    _write_minimum_profile(tmp_path / "data", ticker="DEFAULT")

    context = build_profile_context(project_root=tmp_path)

    assert context.profile_key == "local"
    assert context.profile_label == "Local Research"
    assert context.data_dir == (tmp_path / "data/local").resolve()
    assert context.outputs_dir == (tmp_path / "outputs/local").resolve()
    assert context.coverage.total == 1
    assert context.coverage.price_ready == 1
    assert all("data/local" in item or item.startswith("missing:") for item in context.snapshot_inputs)


def test_explicit_profile_controls_paths_even_when_environment_selects_default(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")
    _write_minimum_profile(tmp_path / "data/local", ticker="LOCAL")
    _write_minimum_profile(tmp_path / "data", ticker="DEFAULT")

    context = build_profile_context(project_root=tmp_path, profile="local")

    assert context.profile_key == "local"
    assert context.data_dir == (tmp_path / "data/local").resolve()
    assert context.outputs_dir == (tmp_path / "outputs/local").resolve()
    assert all("data/local" in item or item.startswith("missing:") for item in context.snapshot_inputs)


def test_explicit_profile_rejects_mismatched_override_paths(tmp_path):
    with pytest.raises(ValueError, match="selected profile paths"):
        build_profile_context(
            project_root=tmp_path,
            profile="local",
            data_dir=tmp_path / "data",
            output_dir=tmp_path / "outputs",
        )


@pytest.mark.parametrize("profile", ["local", "demo"])
@pytest.mark.parametrize("price_csv", [b"ticker,date\nNVDA,2026-07-14\n,2026-07-16T00:00:00Z\n", b"\xff", None])
def test_monitor_price_date_preserves_profile_context(tmp_path, monkeypatch, profile, price_csv):
    from src import profile_context
    from src.observation_recency import load_monitor_price_evidence, load_observation_recency

    data_dir = tmp_path / "data" / profile
    _write_minimum_profile(data_dir)
    prices_path = data_dir / "prices.csv"
    if price_csv is None:
        prices_path.unlink()
    else:
        prices_path.write_bytes(price_csv)
    if profile == "demo":
        (data_dir / "manifest.json").write_text(json.dumps({
            "snapshot_date": "2026-07-15", "files": {"prices.csv": {"sha256": "a" * 64}},
        }), encoding="utf-8")

    now = datetime(2026, 7, 16, 10, tzinfo=timezone.utc)
    expected_context = build_profile_context(tmp_path, profile=profile, now=now)
    source_date, recency = load_monitor_price_evidence(prices_path, as_of=now.date())
    assert recency == load_observation_recency(prices_path, selected_ticker="", as_of=now.date())

    scan_source_date = profile_context._latest_source_date

    def check_non_price_lane(lines, columns, *, today):
        assert Path(lines.name) != prices_path
        return scan_source_date(lines, columns, today=today)

    monkeypatch.setattr(profile_context, "_latest_source_date", check_non_price_lane)
    assert build_profile_context(
        tmp_path, profile=profile, now=now, price_source_date=source_date,
    ) == expected_context


def test_missing_local_profile_does_not_fall_back_to_default(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    _write_minimum_profile(tmp_path / "data", ticker="DEFAULT")

    context = build_profile_context(project_root=tmp_path)

    assert context.freshness_state == "missing"
    assert context.coverage.total == 0
    assert context.source_as_of == ""
    assert context.readiness_built_at == ""


def test_context_separates_source_date_from_readiness_build_time(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    profile = tmp_path / "data/local"
    _write_minimum_profile(profile)
    _write_csv(
        profile / "peers.csv",
        ("ticker", "peer_ticker", "as_of_date"),
        [{"ticker": "NVDA", "peer_ticker": "AMD", "as_of_date": "2026-07-12"}],
    )

    context = build_profile_context(project_root=tmp_path)

    assert context.source_as_of == "2026-07-14"
    assert context.readiness_built_at == "2026-07-15T19:30:00+00:00"
    assert dict(context.lane_source_dates) == {
        "fundamentals": "2026-06-30",
        "peers": "2026-07-12",
        "prices": "2026-07-14",
    }


def test_source_dates_respect_csv_headers_future_bounds_and_decode_failures(tmp_path):
    profile = tmp_path / "data/local"
    _write_minimum_profile(profile)
    (profile / "prices.csv").write_text(
        "ticker,date,date\n"
        "A,2026-07-14,2026-07-10\n"
        "B,2026-07-15\n"
        "C,2026-07-14,2026-07-17\n"
        "\n"
        "D,2026-07-14,2026-07-12,unused\n",
        encoding="utf-8",
    )
    (profile / "fundamentals.csv").write_text(
        'ticker,as_of_date,updated_at\nA,2026-06-30," 2026-07-13T12:00:00Z "\n',
        encoding="utf-8",
    )
    (profile / "peers.csv").write_bytes(b"ticker,review_date\n" + b"A,2026-07-15\n" * 1000 + b"B,\xff\n")

    context = build_profile_context(tmp_path, profile="local", now=datetime(2026, 7, 15, tzinfo=timezone.utc))

    assert dict(context.lane_source_dates) == {"fundamentals": "2026-07-13", "prices": "2026-07-12"}
    assert context.source_as_of == "2026-07-13"


def test_local_snapshot_identity_is_stable_and_changes_with_selected_input(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    profile = tmp_path / "data/local"
    _write_minimum_profile(profile)

    first = build_profile_context(project_root=tmp_path).snapshot_identity
    second = build_profile_context(project_root=tmp_path).snapshot_identity
    with (profile / "prices.csv").open("a", encoding="utf-8") as handle:
        handle.write("NVDA,2026-07-15,181.0\n")
    third = build_profile_context(project_root=tmp_path).snapshot_identity

    assert first == second
    assert third != first
    assert len(first) == 64


def test_demo_snapshot_identity_uses_tracked_manifest_hashes(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "demo")
    profile = tmp_path / "data/demo"
    _write_minimum_profile(profile)
    hashes = ["a" * 64, "b" * 64]
    manifest = {
        "profile": "demo",
        "snapshot_date": "2026-06-30",
        "files": {
            "prices.csv": {"path": "data/demo/prices.csv", "sha256": hashes[0]},
            "reports/ticker_readiness_report.csv": {
                "path": "data/demo/reports/ticker_readiness_report.csv",
                "sha256": hashes[1],
            },
        },
    }
    (profile / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    expected = hashlib.sha256(json.dumps(sorted(hashes), separators=(",", ":")).encode("utf-8")).hexdigest()

    context = build_profile_context(project_root=tmp_path)

    assert context.snapshot_identity == expected
    assert context.source_as_of == "2026-06-30"


@pytest.mark.parametrize(
    ("arrange", "expected"),
    [
        ("current", "current"),
        ("stale", "stale"),
        ("missing", "missing"),
        ("mixed", "mixed"),
    ],
)
def test_profile_freshness_states(tmp_path, monkeypatch, arrange, expected):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    profile = tmp_path / "data/local"
    if arrange != "missing":
        _write_minimum_profile(profile)
        report = profile / "reports/ticker_readiness_report.csv"
        feature = profile / "reports/feature_readiness_summary.csv"
        price = profile / "prices.csv"
        fundamentals = profile / "fundamentals.csv"
        if arrange == "current":
            _set_mtime(price, "2026-07-15T18:00:00Z")
            _set_mtime(fundamentals, "2026-07-15T18:00:00Z")
            _set_mtime(report, "2026-07-15T19:30:00Z")
            _set_mtime(feature, "2026-07-15T19:30:00Z")
        elif arrange == "stale":
            _write_readiness(report, ticker="NVDA", updated_at="2026-07-13T18:00:00Z")
            _write_feature_summary(feature, updated_at="2026-07-13T18:00:00Z")
        elif arrange == "mixed":
            feature.unlink()

    context = build_profile_context(project_root=tmp_path)

    assert context.freshness_state == expected


def test_rendered_profile_context_is_compact_and_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    _write_minimum_profile(tmp_path / "data/local")

    rendered = render_profile_context_text(build_profile_context(project_root=tmp_path))

    assert "Profile: Local Research" in rendered
    assert "Sources through: 2026-07-14" in rendered
    assert "Readiness built: 2026-07-15T19:30:00+00:00" in rendered
    assert "Snapshot:" in rendered
    assert "Freshness:" in rendered
    assert "Readiness evidence:" in rendered
    assert "Saved readiness coverage: price=1/1; fundamentals=1/1; DCF=1/1; peers=0/1" in rendered


def test_rendered_profile_context_withholds_truncated_readiness_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    _write_minimum_profile(tmp_path / "data/local")
    report = tmp_path / "data/local/reports/ticker_readiness_report.csv"
    report.write_text(
        "ticker,price_ready,fundamentals_ready,dcf_ready,peer_ready\nNVDA\n",
        encoding="utf-8",
    )

    context = build_profile_context(project_root=tmp_path)
    rendered = render_profile_context_text(context)
    payload = profile_context_payload(context)

    assert "Saved readiness coverage: price=unavailable; fundamentals=unavailable; DCF=unavailable; peers=unavailable" in rendered
    assert "price=0/1" not in rendered
    assert payload["verified_coverage"]["price_ready"] is None
    assert payload["coverage_count_authority"] == "verified_coverage"


def test_source_date_after_readiness_build_date_is_stale_even_when_file_mtimes_are_current(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    profile = tmp_path / "data/local"
    _write_minimum_profile(profile)
    report = profile / "reports/ticker_readiness_report.csv"
    feature = profile / "reports/feature_readiness_summary.csv"
    _set_mtime(profile / "prices.csv", "2026-07-15T18:00:00Z")
    _set_mtime(profile / "fundamentals.csv", "2026-07-15T18:00:00Z")
    _set_mtime(report, "2026-07-15T19:30:00Z")
    _set_mtime(feature, "2026-07-15T19:30:00Z")
    _write_csv(
        profile / "fundamentals.csv",
        ("ticker", "as_of_date", "revenue"),
        [{"ticker": "NVDA", "as_of_date": "2026-07-16", "revenue": 1}],
    )
    _set_mtime(profile / "fundamentals.csv", "2026-07-15T18:00:00Z")

    context = build_profile_context(
        project_root=tmp_path,
        now=datetime(2026, 7, 16, 20, 0, tzinfo=timezone.utc),
    )

    assert context.source_as_of == "2026-07-16"
    assert context.freshness_state == "stale"
    assert "source dates are newer" in context.freshness_message.lower()


def test_default_profile_separates_current_dates_from_uncommitted_readiness_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")
    profile = tmp_path / "data"
    _write_minimum_profile(profile)
    for path in (
        profile / "prices.csv",
        profile / "fundamentals.csv",
        profile / "reports/ticker_readiness_report.csv",
        profile / "reports/feature_readiness_summary.csv",
    ):
        _set_mtime(path, "2026-07-15T19:30:00Z")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "data"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Codex Test",
            "-c",
            "user.email=codex@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    with (profile / "reports/ticker_readiness_report.csv").open("a", encoding="utf-8") as handle:
        handle.write("AMD,true,true,true,false,2026-07-15T19:30:00Z\n")

    context = build_profile_context(project_root=tmp_path)

    assert context.freshness_state == "current"
    assert context.readiness_evidence_state == "working_artifact_uncommitted"
    assert "not tracked release evidence" in context.readiness_evidence_message.lower()


def test_default_profile_marks_git_comparison_failure_unverified(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")
    _write_minimum_profile(tmp_path / "data")

    def _raise_git_unavailable(*args, **kwargs):
        raise OSError("git unavailable")

    monkeypatch.setattr(subprocess, "run", _raise_git_unavailable)

    context = build_profile_context(project_root=tmp_path)

    assert context.readiness_evidence_state == "unverified"
    assert "could not be compared" in context.readiness_evidence_message.lower()


def test_default_profile_distinguishes_non_repository_from_broken_git_probe(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")
    _write_minimum_profile(tmp_path / "data")

    outside_git = build_profile_context(project_root=tmp_path)

    assert outside_git.readiness_evidence_state == "not_applicable"

    def _raise_broken_worktree(*args, **kwargs):
        raise subprocess.CalledProcessError(
            128,
            args[0],
            stderr="fatal: detected dubious ownership in repository",
        )

    monkeypatch.setattr(subprocess, "run", _raise_broken_worktree)

    broken_git = build_profile_context(project_root=tmp_path)

    assert broken_git.readiness_evidence_state == "unverified"
    assert "could not be compared" in broken_git.readiness_evidence_message.lower()
