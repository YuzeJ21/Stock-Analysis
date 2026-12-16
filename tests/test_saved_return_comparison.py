from datetime import date, timedelta

import pandas as pd
import pytest

from src.saved_return_comparison import compare_saved_returns


HEADER = "date,ticker,open,high,low,close,adj_close,volume\n"
START = date(2025, 1, 1)


def _row(index, ticker, value):
    # Raw closes are deliberately flat so the test detects fallback to unadjusted numbers.
    return f"{START + timedelta(days=index)},{ticker},10,11,8,10,{value},100\n"


def _series(path, count=64):
    a, b = 100., 50.
    lines = []
    for i in range(count):
        step = .02 if i % 2 else -.01
        a *= 1 + step
        b *= 1 - step
        lines.extend([_row(i, "AAA", a), _row(i, "BBB", b), _row(i, "NA", a * 2)])
    path.write_text(HEADER + "".join(lines))
    return path


def test_pairwise_direction_overlap_and_declines_are_bound_to_the_selected_window(tmp_path):
    path = _series(tmp_path / "prices.csv")
    before = path.read_bytes()
    cutoff = START + timedelta(days=61)
    result = compare_saved_returns(path, ["AAA", "BBB", "NA"], through=cutoff)
    rows = result.pairs.set_index("Pair")
    assert list(rows.index) == ["AAA / BBB", "AAA / NA", "BBB / NA"]
    assert rows.loc["AAA / BBB", "Correlation"] == pytest.approx(-1)
    assert rows.loc["AAA / NA", "Correlation"] == pytest.approx(1)
    assert rows.loc["AAA / BBB", "Both fell"] == 0
    assert rows.loc["AAA / NA", "Both fell"] == 30
    assert rows.loc["AAA / NA", "Matched"] == 60
    assert rows.loc["AAA / NA", "Last return"] == cutoff.isoformat()
    assert result.closes.index[0] == (START + timedelta(days=1)).isoformat()
    assert len(result.closes) == 61
    assert path.read_bytes() == before


def test_bad_or_missing_bars_never_supply_a_return_or_bridge_a_gap(tmp_path):
    path = _series(tmp_path / "prices.csv", count=25)
    lines = path.read_text().splitlines(True)
    del lines[1 + 3 * 2]
    lines[3 * 7] = _row(7, "AAA", "")
    lines[3 * 10] = _row(10, "AAA", "inf")
    lines[3 * 12] = _row(12, "AAA", 10).replace(",10,11,8,", ",10,9,8,")
    lines.append(_row(18, "AAA", 100))
    path.write_text("".join(lines))
    result = compare_saved_returns(path, ["AAA", "BBB", "NA", "CCC"], through=date(2025, 2, 1))
    rows = result.pairs.set_index("Pair")
    assert rows.loc["AAA / BBB", "Matched"] == 14
    assert rows.loc["BBB / NA", "Matched"] == 24
    assert rows.loc["AAA / CCC", "Matched"] == 0
    assert pd.isna(rows.loc["AAA / BBB", "Correlation"])
    assert "20" in rows.loc["AAA / BBB", "Coverage"]
    assert "missing" in rows.loc["AAA / CCC", "Coverage"].lower()
    assert result.closes["AAA"].isna().sum() == 5


def test_flat_overlapping_series_are_withheld(tmp_path):
    path = _series(tmp_path / "prices.csv", count=23)
    with path.open("a") as out:
        out.writelines(_row(i, "FLAT", 8) for i in range(23))
    pair = compare_saved_returns(path, ["AAA", "FLAT"], through=date(2025, 2, 1)).pairs.iloc[0]
    assert pair["Matched"] == 22 and pd.isna(pair["Correlation"])
    assert "variation" in pair["Coverage"]


@pytest.mark.parametrize("shape", ["missing_adjustment", "duplicate_header", "invalid_date", "symlink"])
def test_malformed_or_cross_profile_prices_do_not_produce_a_comparison(tmp_path, shape):
    path = _series(tmp_path / "prices.csv")
    if shape == "symlink":
        target = path.rename(tmp_path / "private.csv")
        path.symlink_to(target)
    else:
        header = HEADER.replace("adj_close", "price" if shape == "missing_adjustment" else "Close")
        path.write_text(path.read_text().replace("2025-01-01", "2025-02-30") if shape == "invalid_date"
                        else path.read_text().replace(HEADER, header))
    with pytest.raises(ValueError, match="saved price"):
        compare_saved_returns(path, ["AAA", "BBB"], through=date(2025, 2, 1))


@pytest.mark.parametrize("tickers", [["AAA"], ["AAA", "AAA"], ["AAA", "?"], [f"A{i}" for i in range(11)]])
def test_selection_is_bounded_and_distinct(tickers, tmp_path):
    with pytest.raises(ValueError, match="tickers"):
        compare_saved_returns(tmp_path / "missing.csv", tickers, through=date(2025, 2, 1))


def test_comparison_refuses_current_or_future_dates_and_mid_read_mutations(tmp_path, monkeypatch):
    from src import saved_return_comparison as comparison

    path = _series(tmp_path / "prices.csv")
    with pytest.raises(ValueError, match="before today"):
        compare_saved_returns(path, ["AAA", "BBB"], through=date.max)
    versions = iter([(1,), (2,)])
    monkeypatch.setattr(comparison, "_version", lambda _path: next(versions))
    with pytest.raises(ValueError, match="changed"):
        compare_saved_returns(path, ["AAA", "BBB"], through=date(2025, 2, 1))
