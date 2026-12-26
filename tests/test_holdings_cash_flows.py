"""External flows are explicit. Changes in quantities alone cannot identify deposits."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from src.holdings_cash_flows import cash_period, estimate, sheet_choices
from src.holdings_profile import PositionSnapshot, load_position_profile, save_positions
from test_holdings_analytics import A, B, DAYS, TODAY, _prices
from test_holdings_review_ui import _DAYS, _open, _section

pytest_plugins = ("test_holdings_review_ui",)
FIRST = PositionSnapshot((A, B), DAYS[0], True)
LAST = PositionSnapshot((A, B), DAYS[-1], True)


def _prices_with_splits():
    return {k: dict(v, last_split=None) for k, v in _prices().items()}


def _period(before=FIRST, after=LAST):
    return cash_period(before, after, _prices_with_splits(), today=TODAY)


def test_cash_and_external_flows_reconcile_and_only_days_after_each_flow_are_weighted():
    day = TODAY - timedelta(days=10)
    flows = f"{day},+150.25\n{TODAY},-50.25"
    report = estimate(_period(), "50", "150", flows)
    assert (report["opening"], report["closing"]) == (550, 675)
    assert (report["deposits"], report["withdrawals"]) == (Decimal("150.25"), Decimal("50.25"))
    assert report["gain"] == 25 and report["net"] == 100
    days = (TODAY - date.fromisoformat(DAYS[0])).days
    assert float(report["return_pct"]) == pytest.approx(2500 / (550 + 150.25 * 10 / days))


def test_internal_purchase_does_not_become_a_deposit_and_zero_cash_is_valid():
    after = replace(LAST, positions=(replace(A, shares=3.5), B))
    report = estimate(_period(after=after), "120", "0", "")
    assert report["net"] == 0 and report["gain"] == 25
    assert estimate(_period(), "0", "0", "")["return_pct"] == 5
    large = estimate(_period(), "0", "0", f"{DAYS[1]},-900")
    assert large["return_pct"] is None and large["gain"] == 925


@pytest.mark.parametrize("opening,closing,rows", [
    ("", "0", ""), ("0", "", ""), ("-10", "10", ""), ("0", "NaN", ""),
    ("0", "0", f"{TODAY},1.555"), ("0", "0", f"{TODAY},0"), ("0", "0", f"{TODAY},+1,000"),
    ("0", "0", f"{DAYS[0]},+50"), ("0", "0", f"{TODAY + timedelta(days=1)},-100"),
    ("0", "0", f"{TODAY},100\n{TODAY},+100"), ("0", "0", "not-a-date,500"),
])
def test_partial_ambiguous_or_duplicate_inputs_cannot_produce_a_result(opening, closing, rows):
    with pytest.raises(ValueError):
        estimate(_period(), opening, closing, rows)


@pytest.mark.parametrize("issue", ["split", "unknown split", "stale", "missing", "provisional", "weekend", "same day"])
def test_unverified_dates_or_prices_hold_the_entire_estimate(issue):
    prices = _prices_with_splits()
    before = FIRST
    if issue == "split":
        prices[A.identity]["last_split"] = DAYS[-2]
    elif issue == "unknown split":
        del prices[B.identity]["last_split"]
    elif issue == "stale":
        prices[A.identity]["price_status"] = "stale"
    elif issue == "missing":
        prices[A.identity]["closes"].pop(0)
    elif issue == "provisional":
        before = replace(before, confirmed=False)
    elif issue == "weekend":
        before = replace(before, as_of="2026-08-16")
    else:
        before = LAST
    with pytest.raises(ValueError):
        cash_period(before, LAST, prices, today=TODAY)


def test_same_day_revision_supersedes_all_prior_versions_even_if_provisional():
    corrected = replace(FIRST, positions=(B,))
    assert sheet_choices((FIRST, corrected, LAST)) == [LAST, corrected]
    assert sheet_choices((FIRST, replace(corrected, confirmed=False), LAST)) == [LAST]
    assert not sheet_choices((FIRST, LAST, replace(LAST, confirmed=False)))


def test_session_calculation_never_persists_or_survives_an_edit(tmp_path, portfolio):
    tracked, checks = portfolio
    for status in checks.values():
        status["last_split"] = None
    current = load_position_profile("local", tracked, project_root=tmp_path)
    for stamp in (_DAYS[-5], _DAYS[-1]):
        current = save_positions("local", tracked, current.positions, project_root=tmp_path,
                                 as_of=stamp, revision=current.revision)
    app = _open(tmp_path)
    _section(app, "Performance")
    def button():
        return next(b for b in app.button if b.label == "Estimate performance")

    assert button().disabled
    next(x for x in app.text_input if x.label == "Opening USD cash").input("0")
    next(x for x in app.text_input if x.label == "Closing USD cash").input("10")
    next(x for x in app.text_area if x.label == "External cash flows").input(f"{_DAYS[-1]},10").run()
    next(x for x in app.checkbox if x.label.startswith("I included all")).check().run()
    button().click().run()
    assert not app.exception and any("Investment gain" in x.value and "+$40.00" in x.value for x in app.text)
    next(x for x in app.text_input if x.label == "Closing USD cash").input("15").run()
    assert button().disabled and not any("Investment gain" in x.value for x in app.text)
    assert load_position_profile("local", tracked, project_root=tmp_path) == current
