import csv
import io
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.test_peer_mapping_source_review import _held_peer_root


@pytest.fixture
def local_review(tmp_path, monkeypatch):
    root = _held_peer_root(tmp_path)
    data = root / "data"
    data.rename(root / "saved")
    data.mkdir()
    (root / "saved").rename(data / "local")
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_CONFIG", raising=False)
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_ID", raising=False)
    return root


def _render(root: Path, *, operator=False, focus="AAA"):
    app = AppTest.from_string(f"""
from pathlib import Path
import streamlit as st
import pandas as pd
from src.peer_review_ui import render_saved_peer_reviews
from src.saved_peer_readiness import guard_saved_peer_frame
root = Path({str(root)!r})
report = pd.read_csv(root / 'data/local/reports/peer_readiness_report.csv')
render_saved_peer_reviews(st, root, guard_saved_peer_frame(report, root=root),
                          focus={focus!r}, operator={operator!r})
""").run(timeout=20)
    assert not app.exception
    return app


def test_personal_peer_inspection_requires_a_selection_and_has_no_edit_controls(local_review):
    app = _render(local_review, focus="BBB")
    assert app.selectbox[0].options == ["AAA"]
    assert not app.dataframe
    app.selectbox[0].select("AAA").run()
    table = app.dataframe[0].value
    assert table["Peer"].tolist() == ["BBB", "CCC", "DDD"]
    assert table["Source"].tolist() == [f"https://example.test/{x}" for x in "bcd"]
    assert table["As of"].tolist()[-1] == "2026-05-03"
    assert not app.button and not app.text_input and not app.code


@pytest.mark.parametrize("profile, mode", [("demo", "local"), ("default", "local"), ("local", "protected")])
def test_no_private_peer_inspection_in_other_workspaces(local_review, monkeypatch, profile, mode):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", mode)
    app = _render(local_review, operator=True)
    assert not app.selectbox and not app.dataframe and not app.text_input


def test_saved_peer_preview_rechecks_evidence_without_writing_or_reusing_answers(local_review):
    original = {p: p.read_bytes() for p in local_review.rglob("*.csv")}
    app = _render(local_review, operator=True)
    app.selectbox[1].select("BBB").run()
    app.button[0].click().run()
    assert app.warning and not app.code
    by_label = {x.label: x for x in app.text_input}
    by_label["Reviewer"].input("Owner")
    by_label["Review date"].input("2026-06-01")
    app.selectbox[2].select("core_peer")
    app.selectbox[3].select("Yes")
    rationale = "Both sell cloud services.\nShared model."
    app.text_area[0].input(rationale)
    app.text_area[1].input("Similar customer base, different margins.")
    app.checkbox[0].check()
    app.button[0].click().run()
    assert not app.exception and not app.warning
    assert "AAA,BBB,software" in app.code[0].value
    header, values = list(csv.reader(io.StringIO(app.code[0].value)))
    assert dict(zip(header, values, strict=True))["relationship_rationale"] == rationale
    assert "IMPORT_TICKERS=AAA IMPORT_FILES=peers.csv" in app.code[1].value
    assert "imports-apply" not in app.code[1].value
    assert {p: p.read_bytes() for p in local_review.rglob("*.csv")} == original
    staged = local_review / "data/local/imports/peers.csv"
    staged.write_text(staged.read_text().replace("example.test/b", "example.test/other"))
    app.button[0].click().run()
    assert app.warning and not app.code
    app.selectbox[1].select("CCC").run()
    assert not app.checkbox[0].value and not app.text_area[0].value and not app.code


def _add_staged_pairs(root):
    data = root / "data/local"
    (data / "reports/ticker_readiness_report.csv").write_text("ticker\nAAA\nBBB\nCCC\nDDD\n")
    pending = data / "imports/peers.csv"
    pending.write_text(
        pending.read_text().replace("example.test/b", "example.test/revised")
        + "BBB,AAA,cloud,Tech,Services,https://example.test/staged,2026-06-01\n"
        + "BBB,DDD,cloud,Tech,Services,https://example.test/second,2026-06-01\n"
    )
    return pending


def test_staged_only_company_gets_its_own_read_only_review(local_review):
    pending = _add_staged_pairs(local_review)
    original = {p: p.read_bytes() for p in local_review.rglob("*.csv")}
    app = _render(local_review, focus="BBB")
    saved = next(item for item in app.selectbox if item.label == "Company to review")
    staged = next(item for item in app.selectbox if item.label == "Company with staged changes")
    assert saved.options == ["AAA"] and saved.value is None
    assert staged.options == ["AAA", "BBB"] and staged.value == "BBB"
    table = app.dataframe[0].value
    assert table["Peer"].tolist() == ["AAA", "DDD"]
    assert set(table["Change"]) == {"New"}
    assert set(table["Staged source"]) == {"https://example.test/staged", "https://example.test/second"}
    assert "peer role" in table["Needs review"].iloc[0] and "comparability" in table["Needs review"].iloc[0]
    assert "Saved source" not in table
    assert not app.text_input and not app.code and not app.button
    staged.select("AAA").run()
    revised = app.dataframe[0].value
    assert revised["Saved source"].tolist() == ["https://example.test/b"]
    assert revised["Staged source"].tolist() == ["https://example.test/revised"]
    assert revised["Change"].tolist() == ["Changed"]
    assert "private" not in revised.to_string()
    assert {p: p.read_bytes() for p in local_review.rglob("*.csv")} == original
    pending.unlink()
    app.run()
    assert not app.dataframe and all(x.label != "Company with staged changes" for x in app.selectbox)


def test_staged_review_remains_available_when_there_are_no_held_saved_pairs(local_review):
    _add_staged_pairs(local_review)
    report = local_review / "data/local/reports/peer_readiness_report.csv"
    report.write_text("ticker,mapping_status,peer_valuation_comparison_ready,peer_blocker_type\n"
                      "BBB,missing_mapping,False,missing_peer_mapping\n")
    app = _render(local_review, focus="BBB")
    assert [item.label for item in app.selectbox] == ["Company with staged changes"]
    assert app.dataframe[0].value["Peer"].tolist() == ["AAA", "DDD"]
    assert "valuation" in " ".join(item.value for item in app.caption).lower()


def test_changed_peer_review_shows_earlier_source_and_changed_valuation_choice(local_review):
    data = local_review / "data/local"
    header = ("ticker,peer_ticker,peer_group,source,as_of_date,peer_role,relationship_rationale,"
              "comparability_basis,valuation_anchor_eligible\n")
    saved = "AAA,BBB,cloud,annual report,2026-05-01,core_peer,Shared market,Similar margins,yes\n"
    (data / "peers.csv").write_text(header + saved)
    (data / "imports/peers.csv").write_text(header + saved.replace("2026-05-01", "2026-01-01").replace(",yes", ",no"))
    app = _render(local_review, focus="AAA")
    comparison = next(item.value for item in app.dataframe if "Needs review" in item.value)
    assert "older source date" in comparison["Needs review"].iloc[0]
    assert comparison["Change"].tolist() == ["Held"]
    assert "source date" in comparison["Changed fields"].iloc[0]
    assert "valuation use" in comparison["Changed fields"].iloc[0]
    assert "older source date" in comparison["Import hold"].iloc[0]
    assert comparison["Staged valuation use"].tolist() == ["no"]
    assert comparison["Saved valuation use"].tolist() == ["yes"]
    assert not app.button and not app.text_input


@pytest.mark.parametrize("profile,mode", [("demo", "local"), ("local", "workspace"), ("default", "local")])
def test_staged_changes_never_appear_in_other_workspaces(local_review, monkeypatch, profile, mode):
    _add_staged_pairs(local_review)
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", mode)
    app = _render(local_review, focus="BBB")
    assert not app.selectbox and not app.dataframe and not app.expander

def test_staged_peers_show_unchanged_count_and_exclusion_reasons(local_review):
    data = local_review / "data/local"
    (data / "reports/ticker_readiness_report.csv").write_text("ticker\nAAA\nBBB\nCCC\nDDD\n")
    (data / "imports/peers.csv").write_text(
        "ticker,peer_ticker,source,candidate_state\n"
        "AAA,BBB,https://example.test/b,\n"
        "AAA,AAA,test,\n"
        "AAA,CCC,test,<candidate>\n"
        "AAA,OTHER,test,\n"
    )
    app = _render(local_review)
    captions = " ".join(x.value for x in app.caption)
    assert "1 unchanged" in captions
    assert "1 self comparison" in captions
    assert "1 candidate relationship" in captions
    assert "1 unverified company" in captions
    assert all(item.label != "Company with staged changes" for item in app.selectbox)
