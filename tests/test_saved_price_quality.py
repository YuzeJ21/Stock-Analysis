import pytest

from src.saved_price_quality import check_saved_price_bars


HEADER = "date,ticker,open,high,low,close,adj_close,volume\n"


def test_saved_daily_bars_group_issues_across_chunks_without_mutating_prices(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text(
        HEADER
        + "2026-01-04,AAA,9,11,8,9,9,0\n"
        + "2026-01-05,AAA,9,11,8,9,0,100\n"
        + "2026-01-06,BBB,,,,12,12,100\n"
        + "2026-01-07,AAA,9,11,8,14,14,100\n"
        + "2026-01-08,NA,9,11,8,10,,100\n"
        + "2026-01-09,NA,9,11,8,10,bad,-1\n"
        + "2026-01-10,BBB,10,12,10,12,12,100\n"
    )
    original = prices.read_bytes()
    review = check_saved_price_bars(prices, chunk_size=2)
    assert prices.read_bytes() == original
    assert (review.rows, review.flagged, review.tickers) == (7, 4, 3)
    assert review.summary["Ticker"].tolist() == ["NA", "AAA", "BBB"]
    table = review.summary.set_index("Ticker")
    assert table.loc["AAA", "Rows to check"] == 2
    assert table.loc["AAA", "Latest passing date"] == "2026-01-04"
    assert table.loc["AAA", "Latest flagged date"] == "2026-01-07"
    assert table.loc["AAA", "Check"] == "Adjusted close, Price range"
    assert table.loc["BBB", "Check"] == "Open, high, low or close"
    assert table.loc["NA", "Check"] == "Adjusted close, Volume"
    assert table.loc["NA", "Latest passing date"] == "2026-01-08"
    assert review.latest_flagged == 2


def test_saved_daily_bars_without_adjusted_prices_are_supported(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text("date,ticker,open,high,low,close,volume\n2026-01-02,AAA,8,11,8,9,0\n")
    result = check_saved_price_bars(prices)
    assert result.rows == 1 and result.flagged == result.latest_flagged == 0 and result.summary.empty


@pytest.mark.parametrize("payload", [
    "", "date,ticker,close\n2026-01-02,AAA,10\n", HEADER,
    HEADER + "2026-01-02,,8,11,8,9,9,10\n",
    HEADER + "2026-02-30,AAA,8,11,8,9,9,10\n",
    HEADER + "2026-01-02,AAA,8,11,8,9,9,10,unexpected\n",
    HEADER + "2026-01-02,AAA,8,11,8,9,9,10\n2026-01-03,AAA,8,11,8,9,9,10,oops\n",
    HEADER.replace("volume","volume,volume") + "2026-01-02,AAA,8,11,8,9,9,10,12\n",
])
def test_saved_daily_bar_check_never_gives_a_clean_result_for_unreadable_input(tmp_path, payload):
    prices = tmp_path / "prices.csv"
    prices.write_text(payload)
    with pytest.raises(ValueError, match="saved price"):
        check_saved_price_bars(prices)


def test_saved_daily_bar_check_discards_results_if_the_file_changes(tmp_path, monkeypatch):
    from src import saved_price_quality as quality

    prices = tmp_path / "prices.csv"
    prices.write_text(HEADER + "2026-01-02,AAA,8,11,8,9,9,10\n")
    check = quality.daily_bar_issues

    def update(*args, **kwargs):
        prices.write_text(HEADER + "2026-01-02,AAA,8,11,8,9,0,10\n")
        return check(*args, **kwargs)

    monkeypatch.setattr(quality, "daily_bar_issues", update)
    with pytest.raises(ValueError, match="changed"):
        check_saved_price_bars(prices)
