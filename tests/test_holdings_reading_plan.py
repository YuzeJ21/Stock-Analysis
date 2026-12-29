"""Plan by exact union and navigate a synthetic Daily review without changing any underlying decision."""
from decimal import Decimal

from src import holdings_daily_session as session
from src.holdings_reading_plan import select
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _questions
from test_holdings_profile import _path
from test_holdings_review_ui import _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_optimal_plan_can_skip_the_biggest_question_and_counts_each_holding_once():
    def question(key, names):
        return session.Question.build(("mixed", key), key, key, key, key, holdings=tuple(names))

    weights = dict(A=Decimal("40.01"), B=Decimal("39.99"), C=Decimal(11), D=Decimal(9))
    a, b, c = question("a", "AAB"), question("b", "AC"), question("c", "BD")
    options = [a, b, c, question("repeat", "CA"), question("unheld", "X")]
    assert select(options, tuple(weights), weights, 1) == (a,)
    assert select(options, tuple(weights), weights, 2) == (b, c)
    assert select(options, tuple(weights), {}, 4) == (b, c)
    assert select([c, b], tuple(weights), {}, 1) == (c,)
    assert select([c, b], tuple(weights), weights, 1) == (b,)
    assert select([a, question("all", "ABCD")], tuple(weights), weights, 2)[0].title == "all"


def test_shared_plan_returns_to_same_question_then_price_gap_retires_weighted_list(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in portfolio[1].values():
        check.update(last_split=None)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path)
    app.button(key="hp-reading-start").click().run()
    count = len(_questions(app).options)
    _widget(app.checkbox, "Plan a short review across holdings").check().run()
    app.selectbox(key="hp-reading-filter").select("Shared across holdings").run()
    preview = _table(app, "Proposed reading plan")
    assert len(preview) == 1 and preview[0][-2:] == ["FICT, MOCK", "27.16%"]
    _widget(app.button, "Use this reading plan").click().run()
    assert len(_questions(app).options) == 1 < count
    _widget(app.button, "Inspect linked evidence").click().run()
    assert not app.exception and any("Check equipment demand." in t.value for t in app.text)
    app.button(key="hp-reading-back").click().run()
    assert _table(app, "Current reading plan") == preview
    assert session.bookmarks(tmp_path) == ((), None)
    portfolio[1][profile.positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, "Current reading plan") and len(_questions(app).options) == count
    assert any("Rebuild the plan" in c.value for c in app.caption)
    _widget(app.checkbox, "Plan a short review across holdings").check().run()
    app.selectbox(key="hp-reading-filter").select("Test my assumptions").run()
    assert _table(app, "Proposed reading plan")[0][-1] == "2"
    _widget(app.button, "Use this reading plan").click().run()
    _widget(app.button, "Read and continue").click().run()
    assert any("read this plan" in s.value for s in app.success)
    assert len(session.bookmarks(tmp_path)[0]) == 1
    app.button(key="hp-reading-clear").click().run()
    assert len(_questions(app).options) == count and _path(tmp_path).read_bytes() == original
