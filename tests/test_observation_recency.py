import csv
import io
from datetime import date
from pathlib import Path

import pytest

import src.observation_recency as observation_recency
from src.observation_recency import evaluate_observation_rows, load_monitor_price_evidence, load_observation_recency


def test_observation_recency_keeps_scopes_independent_and_excludes_bad_dates():
    result = evaluate_observation_rows(
        [
            {"ticker": "AVGO", "date": "2026-07-20"},
            {"ticker": "AVGO", "date": "2026-08-01"},
            {"ticker": "SPY", "date": "2026-07-19"},
            {"ticker": "QQQ", "date": "not-a-date"},
        ],
        selected_ticker="AVGO",
        as_of=date(2026, 7, 27),
    )

    assert (result.selected_ticker.state, result.selected_ticker.age_days) == ("current", 7)
    assert result.selected_ticker.excluded_date_count == 1
    assert result.benchmarks[0].state == "stale_review_only"
    assert result.benchmarks[1].state == "unavailable"
    assert result.profile_price_lane.through_date == "2026-07-20"


def test_observation_recency_uses_the_seven_day_policy_boundary():
    result = evaluate_observation_rows(
        [
            {"ticker": "AVGO", "date": "2026-07-20"},
            {"ticker": "SPY", "date": "2026-07-19"},
        ],
        selected_ticker="avgo",
        benchmark_tickers=("spy",),
        as_of=date(2026, 7, 27),
    )

    assert (result.selected_ticker.state, result.selected_ticker.age_days) == ("current", 7)
    assert (result.benchmarks[0].state, result.benchmarks[0].age_days) == ("stale_review_only", 8)


@pytest.mark.parametrize(
    "close",
    [None, "", "N/A", "NaN", "inf", "-Infinity", "1e9999", "1_2", 0, -1, True, float("nan"), float("inf")],
)
def test_invalid_close_cannot_promote_a_stale_or_unavailable_observation(close):
    result = evaluate_observation_rows(
        [
            {"ticker": "SPY", "date": "2026-07-06", "close": 120.5},
            {"ticker": "SPY", "date": "2026-12-11", "close": close},
            {"ticker": "QQQ", "date": "2026-12-11", "close": close},
        ],
        selected_ticker="spy",
        as_of=date(2026, 12, 12),
    )

    assert result.selected_ticker == result.benchmarks[0]
    assert result.selected_ticker.through_date == "2026-07-06"
    assert result.selected_ticker.state == result.profile_price_lane.state == "stale_review_only"
    assert result.benchmarks[1].state == "unavailable"
    assert [row.excluded_date_count for row in result.benchmarks] == [1, 1]
    assert result.profile_price_lane.excluded_date_count == 2


def test_monitor_keeps_raw_source_date_separate_from_usable_closes(tmp_path):
    prices = tmp_path / "prices.csv"
    content = (
        "date,ticker,adj_close,close\n"
        "2026-07-06,SPY,119,120.50\n"
        "2026-12-07,SPY,125,0\n"
        "2026-12-08,SPY,126,\n"
        "2026-12-09,SPY,127\n"
        "2026-12-10,QQQ,511,NaN\n"
        "2026-12-11,QQQ,512,inf\n"
        "2026-12-13,SPY,128,-1\n"
    )
    prices.write_text(content, encoding="utf-8")
    options = dict(selected_ticker="", as_of=date(2026, 12, 12))
    expected = evaluate_observation_rows(csv.DictReader(io.StringIO(content)), source_path=str(prices), **options)
    source_date, monitor = load_monitor_price_evidence(prices, as_of=options["as_of"])

    assert source_date == "2026-12-11"
    assert monitor == expected == load_observation_recency(prices, **options)
    assert monitor.profile_price_lane.through_date == "2026-07-06"
    assert monitor.profile_price_lane.excluded_date_count == 6
    assert [row.excluded_date_count for row in monitor.benchmarks] == [4, 2]
    assert monitor.benchmarks[1].state == "unavailable"


def test_missing_file_returns_unavailable_results_without_fallback(tmp_path: Path):
    prices_path = tmp_path / "missing-prices.csv"

    result = load_observation_recency(
        prices_path,
        selected_ticker="AVGO",
        as_of=date(2026, 7, 27),
    )

    assert result.source_path == str(prices_path)
    assert result.as_of == "2026-07-27"
    assert result.selected_ticker.state == "unavailable"
    assert result.profile_price_lane.state == "unavailable"
    assert [row.state for row in result.benchmarks] == ["unavailable", "unavailable"]


def test_loader_evaluates_csv_rows_while_the_selected_file_is_open(monkeypatch, tmp_path: Path):
    prices_path = tmp_path / "prices.csv"
    selected_file = io.StringIO("ticker,date\nAVGO,2026-07-27\n")
    sentinel = object()

    original_open = observation_recency.Path.open

    def open_selected_file(path, *args, **kwargs):
        if path == prices_path:
            return selected_file
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(observation_recency.Path, "open", open_selected_file)

    def evaluate_while_open(rows, **kwargs):
        assert not selected_file.closed
        assert iter(rows) is rows
        assert next(rows) == ("AVGO", "2026-07-27")
        return sentinel

    monkeypatch.setattr(observation_recency, "_evaluate_observations", evaluate_while_open)

    assert load_observation_recency(
        prices_path,
        selected_ticker="AVGO",
        as_of=date(2026, 7, 27),
    ) is sentinel


def test_loader_discards_partial_rows_when_csv_iteration_fails(tmp_path: Path, monkeypatch):
    prices_path = tmp_path / "prices.csv"
    prices_path.write_text("ticker,date\nAVGO,2026-07-27\n", encoding="utf-8")

    def partially_broken_rows(_handle):
        yield ["ticker", "date"]
        yield ["AVGO", "2026-07-27"]
        raise csv.Error("malformed row after valid data")

    monkeypatch.setattr(observation_recency.csv, "reader", partially_broken_rows)

    result = load_observation_recency(
        prices_path,
        selected_ticker="AVGO",
        as_of=date(2026, 7, 27),
    )

    assert result.selected_ticker.state == "unavailable"
    assert result.profile_price_lane.state == "unavailable"
    assert [row.state for row in result.benchmarks] == ["unavailable", "unavailable"]
    assert all(
        row.message == "No current-market interpretation"
        for row in (result.selected_ticker, result.profile_price_lane, *result.benchmarks)
    )
    source_date, monitor_recency = load_monitor_price_evidence(prices_path, as_of=date(2026, 7, 27))
    assert source_date == ""
    assert monitor_recency.profile_price_lane == result.profile_price_lane
    assert monitor_recency.benchmarks == result.benchmarks


def test_monitor_combines_distinct_price_date_policies_in_one_read(tmp_path, monkeypatch):
    path = tmp_path / "prices.csv"
    path.write_text(
        "date,ticker,date,ticker\n"
        "\n"
        "2026-07-27,IGNORED,2026-07-20,AVGO\n"
        "2026-07-27,IGNORED,2026-07-19,SPY\n"
        "2026-07-27,IGNORED,2026-07-18,QQQ\n"
        "2026-07-27,IGNORED,2026-07-23T12:00:00Z,QQQ\n"
        "2026-07-27,IGNORED, 2026-07-24 ,SPY\n"
        "2026-07-27,IGNORED,2026-07-26T00:00:00Z\n"
        "2026-07-27,IGNORED,2026-07-28,QQQ\n"
    )
    review_date = date(2026, 7, 27)
    expected_recency = load_observation_recency(path, selected_ticker="", as_of=review_date)
    opened = []
    original_open = Path.open

    def count_opens(file_path, *args, **kwargs):
        if file_path == path:
            opened.append(file_path)
        return original_open(file_path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", count_opens)

    source_date, recency = load_monitor_price_evidence(path, as_of=review_date)

    assert opened == [path]
    assert source_date == "2026-07-26"
    assert recency == expected_recency
    assert recency.profile_price_lane.through_date == "2026-07-20"
    assert recency.profile_price_lane.excluded_date_count == 4
    assert [row.excluded_date_count for row in recency.benchmarks] == [1, 2]


@pytest.mark.parametrize("file_contents", [None, b"ticker,date\nSPY,2026-07-26\n\xff"])
def test_monitor_discards_unreadable_dates_and_market_evidence(tmp_path, file_contents):
    path = tmp_path / "prices.csv"
    if file_contents is not None:
        path.write_bytes(file_contents)
    review_date = date(2026, 7, 27)

    source_date, recency = load_monitor_price_evidence(path, as_of=review_date)

    assert source_date == ""
    assert recency == evaluate_observation_rows((), selected_ticker="", as_of=review_date, source_path=str(path))


@pytest.mark.parametrize(
    "csv_content",
    [
        "",
        "\nAVGO,2026-07-25\n",
        "ticker\nAVGO\nSPY\n",
        "date\n2026-07-25\n",
        (
            'ticker,date,other,date,ticker\n'
            '\n'
            'QQQ,2026-07-27,"line one\nline two",2026-07-20, avgo \n'
            'AVGO,2026-07-27,extra,2026-07-19,SPY,more\n'
            'QQQ,2026-07-27,extra,2026-07-28,QQQ\n'
            'AVGO,2026-07-27,extra,2026-07-25\n'
            'SPY,2026-07-27\n'
            ',,,,AVGO\n'
        ),
    ],
)
def test_csv_projection_matches_dictionary_rows_for_irregular_records(tmp_path, csv_content):
    prices_path = tmp_path / "prices.csv"
    prices_path.write_text(csv_content, encoding="utf-8")
    options = dict(selected_ticker="AVGO", benchmark_tickers=("SPY", "QQQ", "avgo", "spy"), as_of=date(2026, 7, 27))

    expected = evaluate_observation_rows(csv.DictReader(io.StringIO(csv_content)), source_path=str(prices_path), **options)
    assert load_observation_recency(prices_path, **options) == expected


def test_missing_benchmark_does_not_change_selected_ticker_result():
    result = evaluate_observation_rows(
        [
            {"ticker": "avgo", "date": "2026-07-25"},
            {"ticker": "SPY", "date": "2026-07-26"},
        ],
        selected_ticker="AVGO",
        benchmark_tickers=("SPY", "QQQ"),
        as_of=date(2026, 7, 27),
    )

    assert result.selected_ticker.scope == "AVGO"
    assert (result.selected_ticker.through_date, result.selected_ticker.state) == ("2026-07-25", "current")
    assert [(row.scope, row.state) for row in result.benchmarks] == [
        ("SPY", "current"),
        ("QQQ", "unavailable"),
    ]


def test_rows_without_a_usable_ticker_are_excluded_from_every_scope():
    result = evaluate_observation_rows(
        [
            {"ticker": "", "date": "2026-07-27"},
            {"date": "2026-07-27"},
        ],
        selected_ticker="",
        benchmark_tickers=("",),
        as_of=date(2026, 7, 27),
    )

    assert result.selected_ticker.state == "unavailable"
    assert result.profile_price_lane.state == "unavailable"
    assert result.profile_price_lane.excluded_date_count == 2
    assert result.benchmarks[0].state == "unavailable"


def test_existing_profile_prices_are_stale_or_unavailable_without_writes():
    project_root = Path(__file__).resolve().parents[1]

    result = load_observation_recency(
        project_root / "data" / "prices.csv",
        selected_ticker="AVGO",
        as_of=date(2026, 7, 27),
    )

    assert result.selected_ticker.state in {"stale_review_only", "unavailable"}
    assert {row.scope: row.state for row in result.benchmarks}["SPY"] == "stale_review_only"
    assert {row.scope: row.state for row in result.benchmarks}["QQQ"] == "stale_review_only"


def test_saved_price_coverage_only_counts_latest_usable_tracked_closes_in_one_read(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "ticker_readiness_report.csv").write_text(
        "ticker,price_ready\nAAA,False\nBBB,True\nCCC,True\nDDD,True\n"
    )
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "date,ticker,close\n2026-07-26,XXX,12\n2026-07-20, aaa ,1.2\n2026-01-01,AAA,2\n"
        "2026-07-19,BBB,3\n2026-07-26,BBB,0\n2026-07-27,BBB,NaN\n2026-07-28,BBB,1.2\n"
        "2026-07-25,CCC,inf\n2026-07-26,CCC,-1\n2026-07-27,CCC,\n2026-07-27T12:00:00Z,CCC,5\n"
    )
    original_open = Path.open
    reads = []

    def check_read(path, *args, **kwargs):
        if path == prices:
            reads.append(path)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", check_read)
    as_of = date(2026, 7, 27)
    source_date, coverage = observation_recency.load_price_recency_coverage(tmp_path, as_of=as_of)
    assert reads == [prices]
    assert source_date == "2026-07-27"
    assert coverage == dict(status="available", as_of="2026-07-27", policy_days=7, total=4,
                            current=1, older=1, unavailable=2, latest_usable_date="2026-07-20")
    scoped_date, scoped = observation_recency.load_price_recency_coverage(
        tmp_path, as_of=as_of, tickers=["bbb", "BBB", "XXX"]
    )
    assert scoped_date == source_date
    assert scoped == {**coverage, "total": 1, "current": 0, "unavailable": 0, "latest_usable_date": "2026-07-19"}


@pytest.mark.parametrize("raw", [
    None, "", "ticker,date\nAAA,2026-07-27\n", "ticker,date,close\nAAA,2026-07-27\n",
    "ticker,date,close,close\nAAA,2026-07-27,,5\n",
])
def test_price_coverage_requires_actual_close_evidence(tmp_path, raw):
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports/ticker_readiness_report.csv").write_text("ticker\nAAA\n")
    if raw is not None:
        (tmp_path / "prices.csv").write_text(raw)
    source, counts = observation_recency.load_price_recency_coverage(tmp_path, as_of=date(2026, 7, 27))
    assert source == ("2026-07-27" if raw else "")
    assert counts["current"] == counts["older"] == 0
    assert counts["unavailable"] == counts["total"] == 1
    assert counts["latest_usable_date"] == ""


@pytest.mark.parametrize("saved", [None, "ticker\n", "ticker\nAAA\naaa\n", "other\nAAA\n"])
def test_price_coverage_does_not_invent_population_or_hide_source_dates(tmp_path, saved):
    if saved is not None:
        (tmp_path / "reports").mkdir()
        (tmp_path / "reports/ticker_readiness_report.csv").write_text(saved)
    (tmp_path / "prices.csv").write_text("ticker,date,close\nAAA,2026-07-27,12\n")
    source, counts = observation_recency.load_price_recency_coverage(tmp_path, as_of=date(2026, 7, 27))
    assert source == "2026-07-27"
    assert counts["status"] == "unavailable"
    assert counts["total"] is counts["current"] is counts["older"] is counts["unavailable"] is None


@pytest.mark.parametrize(("history", "state", "through", "selected"), [
    ("NVDA,2026-07-21,4\nAMD,2026-07-20,2\n", "current", "2026-07-21", "current"),
    ("NVDA,2026-07-19,4\nAMD,2026-07-26,2\nNVDA,2026-07-27,\n", "partial", "2026-07-26", "stale_review_only"),
    ("AMD,2026-07-26,2\nNVDA,2026-07-27,0\n", "partial", "2026-07-26", "unavailable"),
    ("NVDA,2026-07-19,4\nAMD,2026-07-18,3\n", "stale_review_only", "2026-07-19", "stale_review_only"),
    ("AMD,2026-07-26,NaN\n", "unavailable", "", "unavailable"),
])
def test_local_market_state_checks_each_tracked_symbol_and_preserves_benchmarks(
    tmp_path, history, state, through, selected,
):
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports/ticker_readiness_report.csv").write_text("ticker\nNVDA\nAMD\n")
    prices = tmp_path / "prices.csv"
    prices.write_text("ticker,date,close\nSPY,2026-07-27,9\n" + history)
    options = dict(as_of=date(2026, 7, 27), saved_universe=True)
    source, monitor = load_monitor_price_evidence(prices, **options)
    workbench = load_observation_recency(prices, selected_ticker="nvda", **options)
    assert source == "2026-07-27"
    assert monitor.profile_price_lane == workbench.profile_price_lane
    assert (monitor.profile_price_lane.state, monitor.profile_price_lane.through_date) == (state, through)
    assert workbench.selected_ticker.state == selected
    assert [(r.scope, r.state) for r in monitor.benchmarks] == [("SPY", "current"), ("QQQ", "unavailable")]
    if state == "partial":
        assert "1/2" in monitor.profile_price_lane.message


def test_local_market_requires_close_but_keeps_date_only_projection_support(tmp_path):
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports/ticker_readiness_report.csv").write_text("ticker\nNVDA\n")
    prices = tmp_path / "prices.csv"
    prices.write_text("ticker,date\nNVDA,2026-07-27\n")
    as_of = date(2026, 7, 27)
    source, monitor = load_monitor_price_evidence(prices, as_of=as_of, saved_universe=True)
    workbench = load_observation_recency(prices, selected_ticker="NVDA", as_of=as_of, saved_universe=True)
    assert source == "2026-07-27"
    assert monitor.profile_price_lane.state == workbench.selected_ticker.state == "unavailable"
    assert load_observation_recency(prices, selected_ticker="NVDA", as_of=as_of).selected_ticker.state == "current"
    assert load_monitor_price_evidence(prices, as_of=as_of)[1].profile_price_lane.state == "current"


def test_local_market_never_claims_full_coverage_for_an_unknown_ticker_list(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text("ticker,date,close\nNVDA,2026-07-27,12\n")
    source, monitor = load_monitor_price_evidence(prices, as_of=date(2026, 7, 27), saved_universe=True)
    assert source == "2026-07-27"
    assert monitor.profile_price_lane.state == "unavailable"
