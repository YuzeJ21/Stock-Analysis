"""Compare actual event windows on temporary fictional positions only."""
from dataclasses import replace

from streamlit.testing.v1 import AppTest

from src import holdings_linked_moves as moves, holdings_portfolio_tests as journal
from src.holdings_profile import PositionSnapshot
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import _context
from test_holdings_portfolio_tests import _draft
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def _case(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, checks = portfolio
    second = profile.positions[1].identity
    links = tuple(journal.Link(*k, "Supplier", "Revenue rises YoY.", ENTRY.start, ENTRY.end) for k in (first, second))
    monkeypatch.setattr(journal, "_now", lambda: BEFORE)
    event = journal.save_plan(tmp_path, profile.revision, None, "Suppliers accelerate.", "Did activity increase?",
                              links, "2025-11-15")
    days = [f"2025-11-{n:02}" for n in (3, 4, 5, 6, 7, 10, 11, 12)]
    for pos, delta in zip(profile.positions, (10, -5, 1, 0), strict=True):
        checks[pos.identity]["closes"][:0] = [(d, 100+i*delta) for i, d in enumerate(days)]
        checks[pos.identity]["last_split"] = None
    opening = PositionSnapshot(profile.positions, days[0], True)
    profile = replace(profile, history=(opening,))
    monkeypatch.setattr(moves, "benchmark_review", lambda **kw: ({"SPY": [(d, 100+i) for i,d in enumerate(days)]}, ()))
    data = dict(root=tmp_path, profile=profile, now=_NOW, checks=checks,
                issuers={(i.ticker, i.sec_cik): i for i in tracked},
                snapshots={k: r[0] for k,r in records.items()}, inventories={k: r[1] for k,r in records.items()},
                coverage={k: "Checked" for k in records}, incomplete=set())
    return data, event, second, stamp


def _open(data, event):
    app = AppTest.from_function(_draft, default_timeout=15)
    app.session_state.data = data
    app.run().checkbox[0].check().run()
    _widget(app.selectbox, "Portfolio test").select(journal.reference(event)).run()
    _widget(app.checkbox, "How did linked holdings move around each 10-Q?").check().run()
    assert not app.exception
    return app


def test_two_filings_sharing_a_session_group_their_contribution_once(tmp_path, portfolio, monkeypatch):
    data, event, second, _ = _case(tmp_path, portfolio, monkeypatch)
    app = _open(data, event)
    assert _widget(app.selectbox, "First close after filing").options == ["2025-11-04 · FICT, MOCK"]
    rows = _table(app, "Filing window contributions")
    assert rows[0][3:] == ["0.00 pp", "—", "+0.30 pp", "+0.30%"]
    assert rows[-1][3:] == ["0.00 pp", "—", "+1.50 pp", "+1.50%"]
    assert len(rows) == 3 and any("grouped together" in c.value for c in app.caption)
    assert not journal.load_tests(tmp_path, data["profile"], _NOW)[1]


def test_overlapping_windows_hold_changed_shares_and_leave_independent_stock_moves_visible(
        tmp_path, portfolio, monkeypatch):
    data, event, second, stamp = _case(tmp_path, portfolio, monkeypatch)

    def later(facts, filings):
        _linked_quarters(facts, filings)
        for field in facts.values():
            for rows in field.get("units", {}).values():
                for row in rows:
                    if row["accn"] == "0000001234-25-000003":
                        row["filed"] = "2025-11-05"
        for row in filings:
            if row["reportDate"] == ENTRY.end:
                row.update(filingDate="2025-11-05", acceptanceDateTime="2025-11-05T22:10:00Z")

    data["snapshots"][second], data["inventories"][second] = _research(second, _context(later), stamp)
    app = _open(data, event)
    assert any("Overlapping five-session windows · MOCK" in c.value for c in app.caption)
    prices = "Linked stock moves around the same filing"
    assert _table(app, prices)[0][-3:] == ["+10.00%", "+9.00 pp", "—"]
    title = "Filing window contributions"
    assert _table(app, title)[0][3:] == ["+1.00 pp", "−1.00 pp", "+0.30 pp", "+0.30%"]
    profile = data["profile"]
    updated = replace(profile.positions[-1], shares=5)
    change = PositionSnapshot((*profile.positions[:-1], updated), "2025-11-05", True)
    app.session_state.data = dict(data, profile=replace(profile, history=(*profile.history, change)))
    app.run()
    assert [r[0] for r in _table(app, title)] == ["First session"]
    assert len(_table(app, prices)) == 4
    assert any("Recorded shares changed" in c.value for c in app.caption)
    _widget(app.selectbox, "First close after filing").select("2025-11-06").run()
    assert _table(app, title)[0][2] == "2025-11-05"
    assert _table(app, prices)[0][1] == "Other linked"
