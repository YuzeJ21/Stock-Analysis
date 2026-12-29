"""A spending-driven lead can mask weaker operating cash on the same incremental sales."""
from dataclasses import replace
from fractions import Fraction

from src import holdings_candidate_conversion as conversion, holdings_review_ui
from src.holdings_incremental_cash import Growth
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_incremental_cash import _figures
from test_holdings_interim_growth import _complete
from test_holdings_investment_candidates import KEY, _open, _research, _shared, _table, _widget, review as review
from test_holdings_fundamentals import _context

pytest_plugins = ("test_holdings_review_ui",)


def test_signed_spending_effect_and_exact_operating_cash_parity():
    original = _figures(100, 6, 12, 5)
    held = Growth(original, _figures(150, 10, 17, 15))
    other = Growth(original, _figures(120, 11, 13, 4))
    gap = conversion.difference(other, held)
    assert gap.operations == Fraction("-0.05") and gap.spending == Fraction("0.25")
    assert gap.total == Fraction("0.2") and gap.cushion == 4 and gap.status == conversion.SPENDING
    raised = replace(other, current=replace(other.current, operations=Fraction(15)))
    assert conversion.difference(raised, held).status == conversion.OPERATIONS
    assert conversion.difference(held, held).status == conversion.OTHER
    assert not conversion.difference(replace(other, current=original), held)


def test_watchlist_conversion_rechecks_issuer_and_drops_incomplete_sales_history(tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    other, _, _ = _shared(tmp_path, portfolio, review)
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, sheet.positions[:2], project_root=tmp_path, as_of=sheet.as_of)
    candidate = sheet.positions[2].identity
    saved, inventories = review
    stamp = inventories[other]["observed_at"]

    def load(key, missing=False):
        def statements(facts, filings):
            _complete(facts, filings, missing=missing)
            filings[:] = [row for row in filings if row["form"] == "10-Q"]
            if key == candidate:
                facts["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"][2]["val"] = 72
                facts["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][2]["val"] = 9
        saved[key], inventories[key] = _research(key, _context(statements), stamp)
        checks[key].update(filing_success_at=stamp, price_status="stale")

    for key in (KEY, other, candidate):
        load(key, missing=key == other)

    def read(warn, issuers, scope, *, history=None):
        keys = [(i.ticker, i.sec_cik) for i in issuers]
        if history is not None:
            history.update({k: [saved[k]] for k in keys})
        return {k: saved[k] for k in keys}, {k: inventories[k] for k in keys}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", read)
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "How much operating cash went to investment?").check().run()
    _widget(app.checkbox, "Would a watchlist company reduce exposure in both periods?").check().run()
    _widget(app.selectbox, "Compare cumulative spending with").select("SAMP").run()
    _widget(app.checkbox, conversion.OPEN).check().run()
    assert _table(app, conversion.TITLE) == [
        ["FICT", "−10.00%", "+6.00%", "−6.00 pp", "+22.00 pp", "+16.00 pp", "+$8.00"],
        ["MOCK", "—", "—", "—", "—", "—", "Need complete windows"]]
    assert _table(app, conversion.WEIGHTS)[0] == [conversion.SPENDING, "FICT", "—"]
    assert len([b for b in app.get("link_button") if " · Sales $" in b.proto.label]) == 12
    load(candidate, missing=True)
    app.run()
    assert not _table(app, conversion.TITLE)
    assert _table(app, "Investment share across both filing periods")
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
