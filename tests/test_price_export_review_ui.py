import io
from datetime import datetime, timedelta, timezone

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest


HEADER = b"Date,Ticker,Open,High,Low,Close,Volume\n"
SYMBOL_FREE = b"Date,Open,High,Low,Close,Volume\n2026-01-02,8,10,7,9,100\n"


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_CONFIG", raising=False)
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_ID", raising=False)
    data = tmp_path / "data/local"
    (data / "reports").mkdir(parents=True)
    (data / "reports/ticker_readiness_report.csv").write_text("ticker,price_ready\nAAA,true\nBBB,false\n")
    (data / "prices.csv").write_text(
        "date,ticker,open,high,low,close,adj_close,volume\n"
        "2026-01-02,AAA,8,10,7,8,8,100\n2026-01-05,AAA,8,10,7,9,9,150\n"
    )
    return tmp_path


def _app(root, *, mode="research", focus=""):
    app = AppTest.from_string(f"""
from pathlib import Path
import streamlit as st
from src.price_export_review_ui import render_price_export_review
render_price_export_review(st, Path({str(root)!r}), workspace_mode={mode!r}, focus={focus!r}, expanded=True)
""").run(timeout=20)
    assert not app.exception
    return app


def _files(root):
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("mode,profile,access,workspace", [
    ("public", "local", "local", False),
    ("operator", "local", "local", False),
    ("research", "demo", "local", False),
    ("research", "default", "local", False),
    ("research", "local", "workspace", False),
    ("research", "local", "local", True),
    ("research", "local", "", False),
])
def test_export_chooser_is_exclusive_to_the_local_research_workspace(
    checkout, monkeypatch, mode, profile, access, workspace,
):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", access)
    if workspace:
        monkeypatch.setenv("STOCK_RESEARCH_WORKSPACE_ID", "private")
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: pytest.fail("unexpected upload"))
    app = _app(checkout, mode=mode, focus="AAA")
    assert not app.expander and not app.selectbox and not app.button


def test_price_preview_is_scoped_to_one_saved_company_and_never_applies(checkout, monkeypatch):
    from src import price_export_review_ui as ui

    before = _files(checkout)
    today = datetime.now(timezone.utc).date()
    recent = (today - timedelta(days=1)).isoformat()
    raw = HEADER + (
        "2026-01-02,AAA,8,10,7,9,100\n2026-01-05,AAA,8,10,7,9,150\n"
        f"{recent},AAA,8,10,7,9,200\n"
    ).encode()
    calls = []
    compare = ui.review_price_export

    def capture(data, **kwargs):
        calls.append(kwargs)
        return compare(data, **kwargs)

    def upload(*args, **kwargs):
        assert kwargs["type"] == ["csv"] and kwargs["max_upload_size"] == 1
        return io.BytesIO(raw)

    monkeypatch.setattr(ui, "review_price_export", capture)
    monkeypatch.setattr(st, "file_uploader", upload)
    app = _app(checkout, focus="UNKNOWN")
    assert app.selectbox[0].options == ["AAA", "BBB"] and app.selectbox[0].value is None
    assert [button.label for button in app.button] == ["Check saved prices"]
    app.selectbox[0].select("AAA").run()
    assert not calls and not app.table and not app.exception
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert len(calls) == 1 and calls[0]["as_of"] == today
    assert calls[0]["data_dir"] == checkout / "data/local" and calls[0]["ticker"] == "AAA"
    text = " ".join(x.value for x in [*app.caption, *app.markdown])
    for label in ("1 new", "1 changed", "1 unchanged", "2026-01-05", recent, "would", "retrieval time"):
        assert label in text
    assert set(app.table[0].value.Date) == {"2026-01-02", recent}
    assert not app.code and not app.get("download_button")
    assert _files(checkout) == before


def test_switching_exports_or_companies_requires_a_new_confirmation(checkout, monkeypatch):
    before = _files(checkout)
    uploads = [SYMBOL_FREE]
    keys = []

    def upload(*args, **kwargs):
        keys.append(kwargs["key"])
        return io.BytesIO(uploads[0])

    monkeypatch.setattr(st, "file_uploader", upload)
    app = _app(checkout, focus="AAA")
    assert app.selectbox[0].value == "AAA"
    app.button[0].click().run()
    assert app.error and not app.table
    app.checkbox[0].check()
    app.button[0].click().run()
    assert not app.error and not app.exception and app.table
    uploads[0] = SYMBOL_FREE.replace(b"100", b"111")
    app.run()
    assert not app.checkbox[0].value and not app.table
    app.checkbox[0].check()
    app.button[0].click().run()
    assert app.table
    app.selectbox[0].select("BBB").run()
    assert keys[0] != keys[-1] and not app.checkbox[0].value and not app.table
    uploads[0] = HEADER + b"2026-01-05,AAA,8,10,7,9,100\n"
    app.run()
    app.button[0].click().run()
    assert not app.exception and app.error and not app.table
    assert _files(checkout) == before


def test_check_saved_prices_without_a_csv_is_read_only_and_on_demand(checkout, monkeypatch):
    from src import price_export_review_ui as ui

    saved = checkout / "data/local/prices.csv"
    saved.write_text(saved.read_text() + "2026-01-06,AAA,10,12,8,10,0,100\n")
    before = _files(checkout)
    reads = []
    check = ui.check_saved_price_bars

    def track(path):
        reads.append(path)
        return check(path)

    monkeypatch.setattr(ui, "check_saved_price_bars", track)
    app = _app(checkout)
    assert not reads and not app.dataframe
    next(button for button in app.button if button.label == "Check saved prices").click().run()
    assert reads == [saved] and not app.exception and not app.error
    assert app.dataframe[0].value["Check"].tolist() == ["Adjusted close"]
    assert "1 of 3 rows" in " ".join(item.value for item in app.caption)
    app.run()
    assert reads == [saved] and not app.dataframe
    assert _files(checkout) == before


def test_unchanged_export_does_not_show_updates_or_upgrade_historical_dates(checkout, monkeypatch):
    raw = HEADER + b"2026-01-05,AAA,8,10,7,9,150\n"
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: io.BytesIO(raw))
    before = _files(checkout)
    app = _app(checkout, focus="AAA")
    app.button[0].click().run()
    assert not app.exception and not app.error and not app.table
    assert "1 unchanged" in app.markdown[0].value
    captions = " ".join(item.value for item in app.caption)
    assert captions.count("historical") == 2 and "match the saved records" in captions
    assert _files(checkout) == before


def test_large_preview_limits_visible_rows_without_hiding_the_total(checkout, monkeypatch):
    raw = HEADER + b"".join(f"2026-02-{day:02d},AAA,8,10,7,9,150\n".encode() for day in range(1, 26))
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: io.BytesIO(raw))
    app = _app(checkout, focus="AAA")
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert "25 new" in app.markdown[0].value
    assert len(app.table[0].value) == 20
    assert app.table[0].value.Date.iloc[0] == "2026-02-25"
    assert any("20 most recent" in item.value for item in app.caption)


def test_price_preview_checks_the_byte_limit_before_parsing(checkout, monkeypatch):
    from src import price_export_review_ui as ui

    class LargeUpload(io.BytesIO):
        def read(self, size=-1):
            assert size == ui.MAX_EXPORT_BYTES + 1
            return super().read(size)

    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: LargeUpload(b"x" * (ui.MAX_EXPORT_BYTES + 2)))
    monkeypatch.setattr(ui, "review_price_export", lambda *a, **k: pytest.fail("parsed oversized upload"))
    app = _app(checkout, focus="AAA")
    assert app.error and not app.table
    assert [button.label for button in app.button] == ["Check saved prices"]


def test_no_saved_list_means_no_export_controls(checkout):
    (checkout / "data/local/reports/ticker_readiness_report.csv").unlink()
    app = _app(checkout, focus="AAA")
    assert not app.selectbox and not app.get("file_uploader")
    assert [button.label for button in app.button] == ["Check saved prices"]
    app.button[0].click().run()
    assert not app.exception and any("All 2 rows passed" in item.value for item in app.caption)


def test_unreadable_saved_prices_expose_no_partial_result_or_private_contents(checkout):
    (checkout / "data/local/prices.csv").write_text("private_content\nbad\n")
    app = _app(checkout)
    app.button[0].click().run()
    assert not app.exception and app.error and not app.dataframe
    assert "private_content" not in app.error[0].value


def test_return_comparison_only_reads_after_submit_and_requires_new_selection_review(checkout, monkeypatch):
    from src import price_export_review_ui as ui

    prices = checkout / "data/local/prices.csv"
    rows = ["date,ticker,open,high,low,close,adj_close,volume\n"]
    for index in range(25):
        for ticker in ("AAA", "BBB"):
            rows.append(f"2025-04-{index + 1:02d},{ticker},10,11,8,10,{50 + index},100\n")
    prices.write_text("".join(rows))
    before = _files(checkout)
    calls = []
    compare = ui.compare_saved_returns

    def capture(*args, **kwargs):
        calls.append((args, kwargs))
        return compare(*args, **kwargs)

    monkeypatch.setattr(ui, "compare_saved_returns", capture)
    app = _app(checkout)
    assert not calls and not app.dataframe
    app.multiselect[0].set_value(["AAA", "BBB"]).run()
    assert not app.exception and not calls
    app.date_input[0].set_value(datetime(2025, 4, 24).date()).run()
    next(button for button in app.button if button.label == "Compare returns").click().run()
    assert not app.exception and len(calls) == 1
    assert app.dataframe[0].value["Matched"].tolist() == [23]
    assert app.dataframe[0].value["Last return"].tolist() == ["2025-04-24"]
    assert any("Historical" in item.value for item in app.caption)
    assert "2025-04-24" in app.dataframe[1].value.index
    app.multiselect[0].set_value(["AAA"]).run()
    assert not app.dataframe and len(calls) == 1
    assert _files(checkout) == before
