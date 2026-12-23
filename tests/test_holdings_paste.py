"""Synthetic, manual position edits stay private and require a current preview."""

from datetime import date

import pytest

from src.holdings_profile import Position
from src.holdings_profile_ui import _HEADER, _paste_rows
from src.personal_research_list import remove_research_issuer
from test_holdings_profile import _add, _load, _path, _position, _save, _start


@pytest.fixture
def portfolio(tmp_path):
    _add(tmp_path)
    _add(tmp_path, "MOCK", "0000001235")
    tracked = _add(tmp_path, "SAMP", "0000001236")
    rows = (Position("FICT", "0000001234", 2, 1.25), Position("MOCK", "0000001235", 1, None))
    return tracked, _save(tmp_path, tracked, rows, as_of="2025-01-01", confirmed=False)


@pytest.mark.parametrize("bad", [
    "", _HEADER, "FICT,2,7", "symbol,shares,price\nFICT,1,2", "ticker,shares,cost_per_share_usd,account\nFICT,2,5,123",
    _HEADER + "\nFICT,9,8\n" + _HEADER, _HEADER + "\nFICT,9,8\nFICT,1,1",
    _HEADER + "\nNOPE,1,1", _HEADER + "\nFICT,1,000,12", _HEADER + '\nFICT,"1,000",12',
    _HEADER + "\nFICT,3,", _HEADER + "\nFICT,2,", _HEADER + "\nFICT,0,9", _HEADER + "\nFICT,1,-2",
    _HEADER + "\nFICT,2,=1+3", _HEADER + "\nFICT,+1,3", _HEADER + "\n@FICT,1,2", _HEADER + "\nFICT,1e2,0",
    _HEADER + "\nFICT,1,NaN", _HEADER + "\nFICT,∞,0", _HEADER + "\nFICT,9007199254740993,5",
    _HEADER + "\nFICT,1,3\n\nMOCK,3,1", _HEADER + "\nFICT,1,3\nUSD cash,3,1", " " * 2049,
])
def test_only_exact_manual_rows_are_accepted(portfolio, bad):
    with pytest.raises(ValueError):
        _paste_rows(bad, *portfolio)


def test_tab_preview_distinguishes_known_zero_unknown_and_omitted(portfolio):
    raw = _HEADER.replace(",", "\t") + "\r\nFICT\t3\tunknown\r\nSAMP\t0.25\t0\r\n"
    positions, preview = _paste_rows(raw, *portfolio)
    by_ticker = {row["Ticker"]: row for row in preview}
    assert positions[1] == portfolio[1].positions[1]
    assert positions[0].cost_basis is None and positions[2].cost_basis == 0
    assert by_ticker["FICT"]["Change"] == "Shares updated, cost cleared"
    assert by_ticker["FICT"]["CIK"] == "0000001234"
    assert by_ticker["MOCK"]["Change"] == "Retained" and by_ticker["SAMP"]["Change"] == "Added"
    assert by_ticker["MOCK"]["New cost/share ($)"] == "Unknown"
    _, preview = _paste_rows(_HEADER + "\nFICT,2,1.25", *portfolio)
    assert {row["Change"] for row in preview} == {"Unchanged", "Watchlist only", "Retained"}


def _button(app, label):
    return next(b for b in app.button if b.label == label)


def _open_paste(tmp_path):
    app = _start(tmp_path)
    assert app.text_input and not app.text_area
    app.toggle[0].set_value(True).run()
    assert not app.exception and not app.text_input and app.text_area
    assert not app.get("file_uploader")
    return app


def test_preview_is_bound_to_text_date_and_revision_and_requires_separate_confirmation(tmp_path, portfolio):
    tracked, previous = portfolio
    app = _open_paste(tmp_path)
    app.text_area[0].set_value(_HEADER + "\nFICT,3,")
    _button(app, "Preview positions").click().run()
    assert app.error and not app.dataframe and _load(tmp_path, tracked) == previous
    app.text_area[0].set_value(_HEADER + "\nFICT,3,2")
    _button(app, "Preview positions").click().run()
    assert not app.exception and any("Provisional" in v.value for v in app.caption)
    assert set(app.dataframe[0].value["CIK"]) == {x.sec_cik for x in tracked}
    assert _load(tmp_path, tracked) == previous
    app.text_area[0].set_value(_HEADER + "\nFICT,4,5")
    _button(app, "Confirm all holdings and save").click().run()
    assert not app.exception and not app.dataframe and _load(tmp_path, tracked) == previous
    _button(app, "Preview positions").click().run()
    app.date_input[0].set_value(date(2025, 1, 3))
    _button(app, "Confirm all holdings and save").click().run()
    assert not app.dataframe and _load(tmp_path, tracked) == previous
    _button(app, "Preview positions").click().run()
    _button(app, "Confirm all holdings and save").click().run()
    latest = _load(tmp_path, tracked)
    assert not app.exception and latest.confirmed and latest.as_of == "2025-01-03"
    assert latest.positions == (Position("FICT", "0000001234", 4, 5), previous.positions[1])
    assert len(latest.history) == 2 and latest.history[0] == previous.history[0]
    assert not app.text_area


def _reviews(app):
    return [c for c in app.checkbox if c.label.startswith("I checked")]


def test_omitted_holding_needs_split_review_bound_to_each_preview(tmp_path, portfolio):
    tracked, previous = portfolio
    first, second = previous.positions
    app = _open_paste(tmp_path)
    app.session_state["test_checks"] = {first.identity: {"last_split": "2025-01-02"},
                                        second.identity: {"split_review_date": "2025-01-03"}}
    app.text_area[0].set_value(_HEADER + "\nMOCK,4,0")
    _button(app, "Preview positions").click().run()
    assert not app.exception and _button(app, "Confirm all holdings and save").disabled
    assert len(_reviews(app)) == 2 and any("FICT" in t.value and "1.25" in t.value for t in app.text)
    _reviews(app)[0].check().run()
    assert _button(app, "Confirm all holdings and save").disabled
    _reviews(app)[1].check().run()
    assert not _button(app, "Confirm all holdings and save").disabled
    app.text_area[0].set_value(_HEADER + "\nMOCK,5,0")
    _button(app, "Preview positions").click().run()
    assert not any(c.value for c in _reviews(app)) and _load(tmp_path, tracked) == previous
    for index in range(2):
        _reviews(app)[index].check().run()
    _button(app, "Confirm all holdings and save").click().run()
    updated = _load(tmp_path, tracked)
    assert not app.exception and updated.positions == (first, Position(*second.identity, 5, 0))
    assert updated.history[:-1] == previous.history


def test_individual_split_confirmation_cannot_be_reused_for_a_different_draft(tmp_path, portfolio):
    tracked, previous = portfolio
    first, second = previous.positions
    app = _start(tmp_path)
    app.session_state["test_checks"] = {first.identity: {"last_split": "2025-01-02"},
                                        (second.ticker, "0000002222"): {"last_split": "2025-01-02"}}
    app.date_input[0].set_value(date(2025, 1, 2))
    _button(app, "Confirm and save positions").click().run()
    assert app.error and not app.exception and len(_reviews(app)) == 1
    assert "FICT" in _reviews(app)[0].label and _load(tmp_path, tracked) == previous
    _reviews(app)[0].check()
    app.text_input[0].set_value("4")
    app.text_input[1].set_value("0.625")
    _button(app, "Confirm and save positions").click().run()
    assert app.error and not _reviews(app)[0].value and _load(tmp_path, tracked) == previous
    _reviews(app)[0].check()
    _button(app, "Confirm and save positions").click().run()
    updated = _load(tmp_path, tracked)
    assert not app.exception and updated.positions == (Position(*first.identity, 4, .625), second)
    assert updated.as_of == "2025-01-02" and not _reviews(app)


def test_pre_split_correction_and_explicit_removal_do_not_require_review(tmp_path, portfolio):
    tracked, previous = portfolio
    app = _start(tmp_path)
    app.session_state["test_checks"] = {previous.positions[0].identity: {"last_split": "2025-01-03"}}
    app.date_input[0].set_value(date(2025, 1, 2))
    _button(app, "Confirm and save positions").click().run()
    assert not app.exception and not _reviews(app) and _load(tmp_path, tracked).as_of == "2025-01-02"
    assert any("remain excluded" in c.value for c in app.caption)
    app.date_input[0].set_value(date(2025, 1, 4))
    next(c for c in app.checkbox if c.label == "Remove FICT").check()
    _button(app, "Confirm and save positions").click().run()
    assert not app.exception and _load(tmp_path, tracked).positions == previous.positions[1:]


def test_stale_paste_cannot_replace_concurrent_save(tmp_path, portfolio):
    tracked, previous = portfolio
    app = _open_paste(tmp_path)
    app.text_area[0].set_value(_HEADER + "\nFICT,4,0")
    _button(app, "Preview positions").click().run()
    latest = _save(tmp_path, tracked, (_position(tracked[0], 8),), revision=previous.revision)
    _button(app, "Confirm all holdings and save").click().run()
    assert not app.exception and _load(tmp_path, tracked) == latest and not app.text_area


def test_reconciliation_uses_individual_fields_only(tmp_path, portfolio):
    data = _path(tmp_path).read_bytes()
    remove_research_issuer("local", "0000001234", project_root=tmp_path)
    app = _start(tmp_path)
    assert app.warning and not app.toggle and app.text_input and not app.text_area
    assert _path(tmp_path).read_bytes() == data
