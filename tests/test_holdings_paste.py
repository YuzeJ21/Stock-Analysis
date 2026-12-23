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
    app.date_input[0].set_value(date(2025, 1, 3))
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
    app.date_input[0].set_value(date(2025, 1, 2)).run()
    assert not _reviews(app) and any("remain excluded" in c.value for c in app.caption)
    _button(app, "Confirm and save positions").click().run()
    assert not app.exception and not app.error and _load(tmp_path, tracked).as_of == "2025-01-02"
    assert app.date_input[0].value == date.today() and len(_reviews(app)) == 1
    app.date_input[0].set_value(date(2025, 1, 4))
    next(c for c in app.checkbox if c.label == "Remove FICT").check().run()
    assert not _reviews(app) and app.dataframe[-1].value["Change"].tolist() == ["Removed"]
    assert _load(tmp_path, tracked).positions == previous.positions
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


@pytest.mark.parametrize("paste", [False, True])
@pytest.mark.parametrize("correction", [False, True])
def test_same_date_choice_and_performance_history_in_both_editors(tmp_path, paste, correction):
    from src.holdings_profile import position_windows

    tracked = _add(tmp_path)
    first = _save(tmp_path, tracked, [_position(tracked[0], 10, 2)], as_of="2025-01-01")
    app = _open_paste(tmp_path) if paste else _start(tmp_path)
    today = date.today()
    assert app.date_input[0].value == today
    if correction:
        app.date_input[0].set_value(date.fromisoformat(first.as_of)).run()
    if paste:
        app.text_area[0].set_value(_HEADER + "\nFICT,15,2")
        _button(app, "Preview positions").click().run()
    else:
        app.text_input[0].set_value("15").run()
    day = first.as_of if correction else today.isoformat()
    action = "Correction" if correction else "Update"
    assert any(f"{action} for {day}" in c.value for c in app.caption)
    assert not app.exception and _load(tmp_path, tracked) == first
    assert app.dataframe[0].value["Difference"].tolist() == ["+5"]
    _button(app, "Confirm all holdings and save" if paste else "Confirm and save positions").click().run()
    latest = _load(tmp_path, tracked)
    assert not app.exception and latest.as_of == day
    assert latest.history[:-1] == first.history and latest.positions[0].shares == 15
    window = position_windows(latest.history, {"test": {"start": first.as_of, "end": today.isoformat()}})["test"]
    assert window["opening"].positions[0].shares == (15 if correction else 10)
    assert window["changes"] == ([] if correction else [(day, first.positions[0].identity, "More shares")])


def test_provisional_date_and_explicit_update_survive_switching_editors(tmp_path, portfolio):
    tracked, previous = portfolio
    app = _open_paste(tmp_path)
    assert app.date_input[0].value.isoformat() == previous.as_of
    day = date(2025, 1, 5)
    app.date_input[0].set_value(day).run()
    app.toggle[0].set_value(False).run()
    assert app.date_input[0].value == day
    app.toggle[0].set_value(True).run()
    assert app.date_input[0].value == day
    assert not app.exception and _load(tmp_path, tracked) == previous


@pytest.mark.parametrize("index,value", [(0, "2.0000000000000001"), (1, "9,007,199,254,740,993")])
def test_manual_entries_reject_silent_rounding_like_paste(tmp_path, portfolio, index, value):
    tracked, previous = portfolio
    app = _start(tmp_path)
    app.text_input[index].set_value(value)
    _button(app, "Confirm and save positions").click().run()
    assert not app.exception and app.error and _load(tmp_path, tracked) == previous
    app.text_input[index].set_value("1.125e1").run()
    assert not app.error and not app.exception and _load(tmp_path, tracked) == previous
    _button(app, "Confirm and save positions").click().run()
    new = _load(tmp_path, tracked).positions[0]
    assert (new.shares, new.cost_basis)[index] == 11.25


@pytest.mark.parametrize("paste", [False, True])
def test_clearing_the_date_keeps_unsaved_values_but_invalidates_the_preview(tmp_path, portfolio, paste):
    tracked, previous = portfolio
    app = _open_paste(tmp_path) if paste else _start(tmp_path)
    if paste:
        app.text_area[0].set_value(_HEADER + "\nFICT,4,0")
        _button(app, "Preview positions").click().run()
    else:
        app.text_input[0].set_value("4").run()
    assert app.dataframe
    app.date_input[0].set_value(None).run()
    assert not app.exception and app.error and not app.dataframe
    assert not any("save" in button.label for button in app.button)
    app.date_input[0].set_value(date(2025, 1, 2)).run()
    if paste:
        assert not app.dataframe and app.text_area[0].value.endswith("FICT,4,0")
    else:
        assert app.text_input[0].value == "4" and app.dataframe
    assert not app.exception and _load(tmp_path, tracked) == previous
