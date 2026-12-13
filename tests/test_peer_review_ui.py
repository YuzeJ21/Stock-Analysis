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
