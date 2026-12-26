"""Compare only the two fixed stock mixes supported by the same 22 closes."""

from dataclasses import replace
from statistics import pstdev
from types import SimpleNamespace

import pytest

from src.holdings_analytics import analyze_holdings
from src.holdings_profile import PositionSnapshot, load_position_profile, save_positions
from src.holdings_risk import render_holdings_risk
from test_holdings_analytics import A, B, DAYS, TODAY, _check
from test_holdings_review_ui import _DAYS, _html, _open, _section
from test_holdings_risk import C, D, _checks, _review

pytest_plugins = ("test_holdings_review_ui",)


def _mix(result, checks, earlier, *, changes=True, today=TODAY):
    output = []
    stream = SimpleNamespace(html=output.append, caption=output.append)
    window = {"opening": earlier, "changes": [("date", A.identity, "Added")] if changes else []}
    render_holdings_risk(stream, result, confirmed=True, opening_window=window, checks=checks, today=today)
    return " ".join(output).partition("Risk at opening and latest shares")[2]


def test_opening_and_latest_concentration_treat_decimal_ties_consistently():
    earlier = (replace(A, shares=3), replace(B, shares=1), C, D)
    later = (replace(A, shares=6), *earlier[1:])
    checks = {p.identity: dict(_check(p, [(day, price) for day in DAYS]), last_split=None)
              for p, price in zip(earlier, (.10, .30, .10, .20), strict=True)}
    result = analyze_holdings(later, checks, today=TODAY, positions_as_of=DAYS[-1])
    html = _mix(result, checks, PositionSnapshot(earlier, DAYS[0], True))
    assert "1 of AAA, BBB (tied)" in html and "AAA + BBB" in html
    assert all(s in html for s in ("30.00%", "46.15%", "+16.15 pp"))
    assert "Top two closing weight" in html
    assert all(s in html for s in ("60.00%", "69.23%", "+9.23 pp"))


def test_same_closing_prices_isolate_mix_effect_and_compare_two_full_return_paths():
    checks = _checks()
    early = PositionSnapshot((B,), DAYS[0], False)
    html = _mix(_review(checks), checks, early)
    sigma_before = pstdev([0., 20., 100 * .8 / 24, -100 * .8 / 24.8] + [0.] * 17)
    sigma_after = pstdev([100 / 3, -20., -5., 100 * 16 / 304] + [0.] * 17)
    assert "Opening · 1 stock" in html and "Latest · 4 stocks" in html and "Provisional" in html
    assert f"{sigma_before:.2f}%" in html and f"{sigma_after:.2f}%" in html
    assert "−3.23%" in html and "−24.00%" in html and "−20.77 pp" in html
    assert "Current drawdown" in html and "−20.00%" in html and "−16.77 pp" in html
    assert "100.00%" in html and "37.50%" in html and "−62.50 pp" in html
    assert "Top two closing weight" not in html
    assert "BBB" in html and f"{DAYS[0]} to {DAYS[-1]}" in html
    assert not _mix(_review(checks), checks, early, changes=False)


@pytest.mark.parametrize("fault", ["gap", "unverified", "issuer", "newer", "split", "missing", "changed price"])
def test_unsupported_opening_mix_is_never_reduced_to_the_current_intersection(fault):
    checks = _checks()
    result = analyze_holdings((B,), checks, today=TODAY, positions_as_of=DAYS[-1])
    early = PositionSnapshot((A, B), DAYS[0], True)
    if fault == "gap":
        checks[A.identity]["closes"].pop(7)
    elif fault == "unverified":
        del checks[A.identity]["last_split"]
    elif fault == "issuer":
        early = replace(early, positions=(replace(B, sec_cik=A.sec_cik),))
        checks[early.positions[0].identity] = checks[B.identity]
    elif fault == "newer":
        early = replace(early, as_of=DAYS[1])
    elif fault == "split":
        checks[A.identity]["last_split"] = DAYS[2]
    elif fault == "missing":
        del checks[A.identity]
    else:
        checks[B.identity]["closes"][1] = (DAYS[1], 24)
    html = _mix(result, checks, early)
    assert "Comparison unavailable" in html and "Opening ·" not in html


def test_expired_checks_retain_the_historical_label_and_require_the_removed_stock():
    from test_holdings_replay import LATER, _expire

    checks = _expire(_checks())
    early = PositionSnapshot((A, B), DAYS[0], True)
    result = analyze_holdings((B,), checks, today=LATER, historical=True, positions_as_of=DAYS[-1])
    html = _mix(result, checks, early, today=LATER)
    assert "Historical" in html and "Opening · 2 stocks" in html and "Latest · 1 stock" in html
    checks[A.identity]["original_price_status"] = "unavailable"
    assert "Comparison unavailable" in _mix(result, checks, early, today=LATER)


def test_stress_panel_compares_only_saved_quantities_and_never_applies_the_shock(tmp_path, portfolio):
    tracked, checks = portfolio
    for row in checks.values():
        row["last_split"] = None
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    first, *others = sheet.positions
    saved = save_positions("local", tracked, (replace(first, shares=4), *others), project_root=tmp_path,
                           as_of=_DAYS[-3], revision=sheet.revision)
    app = _open(tmp_path)
    _section(app, "Stress test")
    html = _html(app)
    assert "Risk at opening and latest shares" in html and "Provisional" in html
    assert "42.84%" in html and "34.07%" in html
    app.slider(key="hp-shock").set_value(-65).run()
    assert not app.exception and "42.84%" in _html(app) and "34.07%" in _html(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == saved
