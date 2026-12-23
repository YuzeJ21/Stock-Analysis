"""Position saves describe observed quantities without inventing transactions."""
from dataclasses import replace

from src.holdings_profile import Position, PositionProfile, PositionSnapshot, position_windows
from src.holdings_profile_ui import _comparison
from src.holdings_review_ui import _position_timing, printable_review
from test_holdings_analytics import A, B, DAYS, _prices, _review
from test_holdings_profile import _add, _load, _path, _position, _save, _start


def test_selecting_saved_sheets_and_corrections_is_read_only(tmp_path):
    tracked = _add(tmp_path)
    _save(tmp_path, tracked, [_position(tracked[0], 2, None)], as_of=DAYS[0], confirmed=False)
    _save(tmp_path, tracked, [_position(tracked[0], 3, 10)], as_of=DAYS[1])
    _save(tmp_path, tracked, [_position(tracked[0], 3, 12)], as_of=DAYS[1])
    raw = _path(tmp_path).read_bytes()
    app = _start(tmp_path)
    assert app.dataframe[0].value["Change"].tolist() == ["Basis"]
    assert any("same effective date" in c.value for c in app.caption)
    assert "Provisional" in app.selectbox[1].options[1]
    app.selectbox[1].select(0).run()
    assert not app.exception
    row = app.dataframe[0].value.iloc[0]
    assert row["Difference"] == "+1" and row["Earlier cost/share ($)"] == "—"
    app.selectbox[0].select(1).run()
    assert not app.exception and app.dataframe[0].value.iloc[0]["Later cost/share ($)"] == "10"
    assert _path(tmp_path).read_bytes() == raw and len(_load(tmp_path, tracked).history) == 3


def test_removed_and_added_identities_remain_distinct_even_with_reused_symbol():
    newer = Position(A.ticker, "0000000999", 4)
    a = PositionSnapshot((A,), DAYS[0], True)
    b = PositionSnapshot((newer,), DAYS[1], True)
    rows = _comparison(a, b)
    assert [(r["Change"], r["CIK"]) for r in rows] == [("Removed", A.sec_cik), ("Added", newer.sec_cik)]
    assert rows[0]["Difference"] == "-2.5" and rows[1]["Difference"] == "+4"


def test_changed_shares_flag_only_windows_spanning_effective_dates_and_print():
    result = _review(_prices())
    early = PositionSnapshot((replace(A, shares=1), B), DAYS[0], True)
    latest = PositionSnapshot((A, B), DAYS[-3], True)
    profile = PositionProfile((A, B), DAYS[-3], True, (), "hash", (early, latest))
    warning = _position_timing(profile, result)
    assert "(5 sessions, 21 sessions)" in warning and warning in printable_review(result, {}, profile).decode()
    rebased = replace(early, positions=(replace(A, cost_basis=1), B))
    assert not _position_timing(replace(profile, history=(rebased, latest)), result)
    assert not _position_timing(replace(profile, history=(early, replace(rebased, as_of=DAYS[0]), latest)), result)
    assert "newer" in _position_timing(replace(profile, as_of="2026-08-19"), result)
    assert not _position_timing(profile, _review({}))


def test_windows_show_missing_opening_and_reused_ticker_without_exporting_old_positions():
    old = Position(A.ticker, "0000009999", 987654, 123456)
    first = PositionSnapshot((old, B), DAYS[-6], False)
    incorrect = PositionSnapshot((B,), DAYS[-4], True)
    correction = PositionSnapshot((old, B), DAYS[-4], True)
    newest = PositionSnapshot((A, B), DAYS[-3], True)
    history = (first, incorrect, correction, newest)
    profile = PositionProfile((A, B), newest.as_of, True, (), "hash", history)
    result = _review(_prices())
    windows = position_windows(history, result["horizons"])
    assert windows["1"] == {"opening": newest, "changes": []}
    assert windows["5"]["opening"] == first and windows["21"]["opening"] is None
    assert windows["5"]["changes"] == windows["21"]["changes"] == [
        (newest.as_of, old.identity, "Removed"), (newest.as_of, A.identity, "Added")]
    assert "No saved quantities at the start (21 sessions)" in _position_timing(profile, result)
    html = printable_review(result, {}, profile).decode()
    assert "No opening sheet" in html and f"{first.as_of} · Provisional" in html
    assert html.count("2 recorded") == 2 and "None recorded" in html
    assert all(private not in html for private in ("987654", "123456", old.sec_cik))


def test_window_retains_round_trip_edits_and_excludes_unsupported_periods():
    extra = Position("TEMP", "0000009876", 1)
    opening = PositionSnapshot((A, B), DAYS[-7], True)
    added = PositionSnapshot((A, B, extra), DAYS[-3], True)
    final = PositionSnapshot((A, B), DAYS[-1], True)
    prices = _prices()
    prices[A.identity]["closes"] = prices[A.identity]["closes"][-6:]
    result = _review(prices)
    windows = position_windows((opening, added, final), result["horizons"])
    assert set(windows) == {"1", "5"} and windows["1"]["opening"] == added
    assert windows["5"]["changes"] == [(added.as_of, extra.identity, "Added"), (final.as_of, extra.identity, "Removed")]
    assert windows["1"]["changes"] == [(final.as_of, extra.identity, "Removed")]
    assert not position_windows((opening,), _review({})["horizons"])


def test_first_sheet_inside_window_never_implies_an_addition_or_known_return_history():
    sheet = PositionSnapshot((A, B), DAYS[-1], True)
    profile = PositionProfile((A, B), sheet.as_of, True, (), "hash", (sheet,))
    result = _review(_prices())
    assert all(not w["changes"] and not w["opening"]
               for w in position_windows(profile.history, result["horizons"]).values())
    html = printable_review(dict(result, historical=True), {}, profile).decode()
    assert "Historical prices only" in html and html.count("No opening sheet") == 3
    assert "No saved quantities at the start (1 session, 5 sessions, 21 sessions)" in html
    assert "Saved quantities changed" not in html
