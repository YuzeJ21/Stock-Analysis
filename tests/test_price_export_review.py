from datetime import date

import pytest

from src.price_export_review import MAX_EXPORT_BYTES, review_price_export


HEADER = "Date,Ticker,Open,High,Low,Close,Volume\n"
DAY = date(2026, 12, 12)


def check(path, rows, *, header=HEADER, **kwargs):
    return review_price_export((header + rows).encode(), ticker="AAA", data_dir=path, as_of=DAY, **kwargs)


def test_export_compares_prices_and_ignores_other_issuers_without_writing(tmp_path):
    saved = tmp_path / "prices.csv"
    saved.write_text(
        HEADER + "2026-07-01,AAA,30,35,28,31,10\n2026-07-02,AAA,32,36,29,32,11\n"
        "2026-07-03,AAA,32,36,29,32,10\n2026-12-11,BBB,32,36,29,35,20\n"
    )
    original = saved.read_bytes()
    result = check(tmp_path,
                   "2026-07-01,AAA,30,35,28,31.0,10\n2026-07-02,AAA,32,36,29,33,11\n"
                   "2026-07-03,AAA,32,36,29,32,15\n2026-12-10,AAA,33,36,29,35,20\n")
    assert (result.new_rows, result.changed_rows, result.unchanged_rows) == (1, 2, 1)
    assert result.row_count == 4
    assert result.saved_state == "stale_review_only" and result.projected_state == "current"
    assert result.saved_through == "2026-07-03" and result.projected_through == "2026-12-10"
    assert result.export_through == "2026-12-10"
    changes = result.changes.set_index("Date")
    assert set(changes.index) == {"2026-07-02", "2026-07-03", "2026-12-10"}
    assert changes.loc["2026-07-02", "Saved close"] == 32
    assert changes.loc["2026-07-02", "CSV close"] == 33
    assert changes.loc["2026-07-03", "Fields changed"].lower() == "volume"
    assert list(tmp_path.iterdir()) == [saved] and saved.read_bytes() == original


def test_tickerless_export_requires_confirmation_and_historical_rows_stay_historical(tmp_path):
    export = "20260102,30,35,28,31,10\n"
    header = "\ufeffDate,Open,High,Low,Close,Volume\n"
    with pytest.raises(ValueError, match="(?i)confirm"):
        check(tmp_path, export, header=header)
    result = check(tmp_path, export, header=header, confirm_tickerless=True)
    assert result.saved_state == "unavailable" and result.saved_through == ""
    assert result.export_through == "2026-01-02" and result.projected_state == "stale_review_only"
    assert not list(tmp_path.iterdir())


def test_historical_export_cannot_take_a_newer_close_out_of_the_projection(tmp_path):
    (tmp_path / "prices.csv").write_text("date,ticker,close\n2026-12-12,AAA,0\n2026-12-05,AAA,33\n")
    result = check(tmp_path, "2026-07-01,AAA,30,35,28,31,10\n")
    assert result.saved_state == result.projected_state == "current"
    assert result.saved_through == result.projected_through == "2026-12-05"


@pytest.mark.parametrize("raw", [
    b"", b"\x00", b"\xff", b"," * (MAX_EXPORT_BYTES + 1),
    b"date,ticker,close\n2026-12-11,AAA,35\n",
    b"date,ticker,open,high,low,close,Close,volume\n2026-12-11,AAA,30,35,28,31,31,10\n",
    b"date,ticker,symbol,open,high,low,close,volume\n2026-12-11,AAA,BBB,30,35,28,31,10\n",
    b"date,ticker,open,high,low,close,volume,adj close\n2026-12-11,AAA,30,35,28,31,10,bad\n",
    *[(HEADER + "2026-12-08,AAA,30,35,28,31,10\n" + tail).encode() for tail in (
        "2026-12-08,AAA,30,35,28,31,10", "2026-12-10,BBB,30,35,28,31,10",
        "2026-12-11,AAA,30,35,28,0,10", "2099-12-10,AAA,30,35,28,31,10",
        "2026-12-11,AAA,30,35,28,31,10,extra", "2026-12-11,AAA,30,35,28,31,-1",
    )]
], ids=lambda arg: f"input-{len(arg)}")
def test_reject_entire_ambiguous_export_without_disclosing_content(tmp_path, raw):
    with pytest.raises(ValueError) as exc:
        review_price_export(raw, ticker="AAA", data_dir=tmp_path, as_of=DAY, confirm_tickerless=True)
    assert str(tmp_path) not in str(exc.value) and "BBB" not in str(exc.value)
    assert not list(tmp_path.iterdir())


def test_duplicate_saved_dates_require_review_instead_of_silently_picking_one(tmp_path):
    (tmp_path / "prices.csv").write_text("date,ticker,close\n2026-12-11,AAA,11\n2026-12-11,AAA,33\n")
    with pytest.raises(ValueError, match="(?i)duplicate"):
        check(tmp_path, "2026-12-11,AAA,30,35,28,31,10\n")
