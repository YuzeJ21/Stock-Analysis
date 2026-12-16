import pytest
from streamlit.testing.v1 import AppTest

from src import fundamentals_review_ui as review


HEADER = "ticker,revenue,fcf,fcf_margin,shares_outstanding,source,as_of_date,sec_filed_date\n"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_CONFIG", raising=False)
    data = tmp_path / "data/local"
    (data / "reports").mkdir(parents=True)
    (data / "imports").mkdir()
    (data / "reports/ticker_readiness_report.csv").write_text(
        "ticker,fundamentals_ready\nAAA,true\nBBB,false\nCCC,false\nDDD,false\nEEE,true\nFFF,false\nNA,false\n"
    )
    (data / "fundamentals.csv").write_text(
        HEADER + "".join(f"{s},10,1,0.1,50,filing,2026-01-05,2026-01-12\n" for s in ["AAA", "BBB", "CCC", "DDD", "EEE"])
        + "FFF,10,1,,50,filing,2026-01-05,2026-01-12\n"
    )
    (data / "imports/fundamentals.csv").write_text(
        HEADER + "".join(f"{s},11,1,,,filing,2025-01-05,2025-01-12\n" for s in ["AAA", "BBB", "CCC", "DDD"])
        + "EEE,10,1,0.1,50,filing,2026-01-05,2026-01-12\n"
        + "FFF,11,1,,50,filing,2026-01-05,2026-01-12\n"
        + "NA,11,1,,50,manual,2026-01-05,\n"
        + "ZZZ,11,,,50,manual,2026-01-05,\n"
    )
    # Other staged files must not change this review.
    (data / "imports/peers.csv").write_text("unknown\nprivate_note\n")
    return data


def _files(data):
    return {path: path.read_bytes() for path in data.rglob("*") if path.is_file()}


def _app(data, mode="research"):
    app = AppTest.from_string(f"""
from pathlib import Path
import streamlit as st
from src.fundamentals_review_ui import render_fundamentals_review
render_fundamentals_review(st, Path({str(data.parents[1])!r}), workspace_mode={mode!r}, focus="DDD")
""").run(timeout=20)
    assert not app.exception
    return app


def test_review_distinguishes_all_holds_from_saved_readiness_and_candidate_gaps(local):
    before = _files(local)
    result = review.review_staged_fundamentals(local, focus="DDD")
    assert (result.tracked, result.reported_ready) == (7, 2)
    assert (result.held, result.new, result.updates, result.unchanged) == (4, 2, 1, 1)
    table = result.details.set_index("Ticker")
    assert len(table) == 7 and "EEE" not in table.index
    assert table.index[0] == "DDD"
    assert table.loc["AAA", "Saved report"] == "Ready"
    assert table.loc["DDD", "Saved report"] == "Incomplete"
    assert table.loc["DDD", "Review"] == "Held"
    assert "older filing date" in table.loc["DDD", "Reason"]
    assert "mixed evidence" in table.loc["DDD", "Reason"]
    assert "shares outstanding" in table.loc["DDD", "Retained fields"]
    assert table.loc["DDD", "Saved as of"] == "2026-01-05"
    assert table.loc["DDD", "Staged as of"] == "2025-01-05"
    assert table.loc["ZZZ", "Saved report"] == "Untracked"
    assert table.loc["NA", "Missing in staging"] == "FCF margin"
    assert table.loc["FFF", "Review"] == "Update"
    assert table.loc["FFF", "Saved as of"] == "2026-01-05"
    assert table.loc["FFF", "Missing in staging"] == "FCF margin"
    assert _files(local) == before


@pytest.mark.parametrize(("mode", "access", "profile", "protected"), [
    ("public", "local", "local", False),
    ("operator", "local", "local", False),
    ("research", "", "local", False),
    ("research", "workspace", "local", False),
    ("research", "local", "demo", False),
    ("research", "local", "local", True),
])
def test_review_is_only_for_private_local_research(local, monkeypatch, mode, access, profile, protected):
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", access)
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
    if protected:
        monkeypatch.setenv("STOCK_RESEARCH_WORKSPACE_ID", "protected")
    app = _app(local, mode)
    assert not app.expander and not app.button and not app.dataframe


def test_click_is_read_only_and_does_not_cache_previous_results(local, monkeypatch):
    before = _files(local)
    calls = []
    check = review.preview_import_merge

    def preview(**kwargs):
        calls.append(kwargs)
        return check(**kwargs)

    monkeypatch.setattr(review, "preview_import_merge", preview)
    app = _app(local)
    assert not calls and not app.dataframe
    assert [x.label for x in app.button] == ["Check staged fundamentals"]
    app.button[0].click().run()
    assert not app.exception and not app.error and len(calls) == 1
    assert calls[0]["files"] == ["fundamentals.csv"] and calls[0]["data_dir"] == local
    assert app.dataframe[0].value["Ticker"].iloc[0] == "DDD"
    assert "4 held" in " ".join(x.value for x in app.caption)
    assert "blocked" in app.warning[0].value
    app.run()
    assert not app.dataframe and len(calls) == 1
    assert _files(local) == before


@pytest.mark.parametrize("change", ["missing", "malformed", "duplicate", "invalid report", "drift"])
def test_no_stale_or_partial_summary_when_review_is_unavailable(local, monkeypatch, change):
    stage = local / "imports/fundamentals.csv"
    if change == "missing":
        stage.unlink()
    elif change == "malformed":
        stage.write_text("wrong_header\nprivate_note\n")
    elif change == "duplicate":
        stage.write_text(stage.read_text() + "AAA,11,1,,50,manual,2026-01-05,\n")
    elif change == "invalid report":
        (local / "reports/ticker_readiness_report.csv").write_text("ticker,fundamentals_ready\nAAA,private_note\n")
    else:
        original = review.preview_import_merge

        def replace(**kwargs):
            report = original(**kwargs)
            stage.write_text(HEADER + "AAA,11,1,,50,manual,2026-01-05,\n")
            return report

        monkeypatch.setattr(review, "preview_import_merge", replace)
    app = _app(local)
    app.button[0].click().run()
    assert not app.exception and not app.dataframe
    notices = [x.value for x in (*app.info, *app.error)]
    assert notices and all("private_note" not in text and str(local) not in text for text in notices)


def test_without_changes_does_not_expose_a_review_action(local):
    (local / "imports/fundamentals.csv").write_bytes((local / "fundamentals.csv").read_bytes())
    app = _app(local)
    app.button[0].click().run()
    assert not app.exception and not app.warning and not app.dataframe
    assert "6 unchanged" in " ".join(x.value for x in app.caption)


@pytest.mark.parametrize("relative", ["imports/fundamentals.csv", "fundamentals.csv", "reports/ticker_readiness_report.csv"])
def test_linked_files_never_cross_profile_boundaries(local, monkeypatch, relative):
    source = local / relative
    other = local.parent / "another-profile.csv"
    source.rename(other)
    source.symlink_to(other)
    monkeypatch.setattr(review, "preview_import_merge", lambda **kwargs: pytest.fail("read a linked file"))
    app = _app(local)
    app.button[0].click().run()
    assert not app.exception and app.info and not app.dataframe


def test_new_rows_without_saved_fundamentals_keep_invalid_numbers_visible(local):
    (local / "fundamentals.csv").unlink()
    (local / "imports/fundamentals.csv").write_text(
        HEADER + "NA,10,1,0.1,inf,manual,2026-01-05,\nAAA,10,1,0.1,50,manual,2026-01-05,\n"
    )
    result = review.review_staged_fundamentals(local)
    table = result.details.set_index("Ticker")
    assert result.new == 2 and result.held == 0
    assert table.loc["NA", "Missing in staging"] == "Shares outstanding"
    assert table.loc["AAA", "Missing in staging"] == ""
    assert table.loc["AAA", "Saved as of"] == ""


@pytest.mark.parametrize("relative", [
    "imports/fundamentals.csv", "fundamentals.csv", "reports/ticker_readiness_report.csv"
])
@pytest.mark.parametrize("duplicate", ["ticker", " Ticker "])
def test_duplicate_headers_stop_review_before_selecting_a_conflicting_value(local, relative, duplicate):
    path = local / relative
    lines = path.read_text().splitlines()
    path.write_text(lines[0] + f',"{duplicate}"\n' + "".join(line + ",private_note\n" for line in lines[1:]))
    before = _files(local)
    app = _app(local)
    app.button[0].click().run()
    assert not app.exception and not app.dataframe
    assert "duplicate" in app.info[0].value.lower()
    assert "private_note" not in app.info[0].value and str(local) not in app.info[0].value
    assert _files(local) == before


def test_malformed_date_rows_are_held_even_for_new_and_otherwise_unchanged_symbols(local):
    (local / "imports/fundamentals.csv").write_text(
        HEADER + "AAA,10,1,0.1,50,filing,2026-01-05,2026-02-29\n"
        + "NA,10,1,0.1,50,manual,2026-01-05,private_note\n"
        + "XYZ,10,1,0.1,50,filing,02/03/2026,2026-03-04\n"
        + "GOOD,11,2,0.2,50,manual,2024-02-29 00:00:00,\n"
    )
    before = _files(local)
    app = _app(local)
    app.button[0].click().run()
    assert not app.exception and not app.error and app.warning
    table = app.dataframe[0].value.set_index("Ticker")
    assert table.loc["GOOD", "Review"] == "New"
    assert table.loc["GOOD", "Staged as of"] == "2024-02-29"
    for symbol in ("NA", "AAA"):
        assert table.loc[symbol, "Review"] == "Held"
        assert "invalid filing date" in table.loc[symbol, "Reason"]
    assert table.loc["XYZ", "Review"] == "Held"
    assert table.loc["XYZ", "Staged as of"] == ""
    assert "invalid as of date" in table.loc["XYZ", "Reason"]
    assert "private_note" not in table.to_string()
    assert _files(local) == before


def test_sparse_cash_flow_update_explains_both_conflicting_columns(local):
    (local / "imports/fundamentals.csv").write_text(
        HEADER.replace("fcf,", "free_cash_flow,") + "AAA,10,2,0.1,50,filing,2026-01-05,2026-01-12\n"
    )
    result = review.review_staged_fundamentals(local)
    assert result.held == 1 and not result.updates
    assert result.details.iloc[0]["Reason"] == "free_cash_flow and fcf would disagree"
