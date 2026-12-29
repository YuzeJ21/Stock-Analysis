"""Daily research can follow one company across sections without implying transitive links."""
from dataclasses import replace

from src import holdings_daily_session as session
from src.holdings_research_brief import build, related, signature
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _questions
from test_holdings_profile import _path
from test_holdings_review_ui import _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_prior_read_shared_question_can_explain_a_link_but_never_extends_through_a_second_group():
    def topic(kind, holdings):
        return session.Question.build((kind, holdings), "original", kind, kind, kind, holdings=tuple(holdings))

    first, other = topic("hypothesis", "AB"), topic("mixed", "BC")
    individual, third, price = topic("coverage", "B"), topic("thesis", "C"), topic("valuation", "A")
    change, waiting, risk = topic("quarter", "A"), topic("research", "A"), topic("risk", "")
    items = [first, other, individual, third, price, change, waiting, risk]
    states = dict.fromkeys((q.topic for q in items), "Open")
    states.update({first.topic: "Read", waiting.topic: "Later", change.topic: "Changed"})
    assert related(items, "A") == {"B"}
    assert build(items, "A", ["B", "C"], states, False) == [change, price, individual]
    assert build(items, "A", [], states, True) == [waiting, change, price]
    key = signature(items, "A", ("B",))
    assert key == signature(items[::-1]+[topic("earnings", "C")], "A", ("B",))
    assert key != signature([replace(first, version="changed"), *items[1:]], "A", ("B",))
    assert key != signature([*items, topic("earnings", "B")], "A", ("B",))


def test_brief_tracks_shared_questions_and_opens_current_items_only(tmp_path, portfolio, monkeypatch):
    _, _, first, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in portfolio[1].values():
        check.update(last_split=None)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path)
    app.button(key="hp-reading-start").click().run()
    _widget(app.checkbox, "Review one holding and its connections").check().run()
    assert _table(app, "Research by holding")[0][-1] == "MOCK"
    assert _table(app, "Why other holdings appear with FICT")[0][1] == "MOCK"
    assert any("27.16% of all stocks" in c.value for c in app.caption)
    assert all("FICT" in row[1] for row in _table(app, "Research brief for FICT"))
    _widget(app.multiselect, "Also include individual questions about").set_value(["MOCK"]).run()
    plan = _table(app, "Research brief for FICT")
    assert plan[-1][1] == "MOCK"
    _widget(app.button, "Start the FICT review").click().run()
    assert len(_questions(app).options) == len(plan)
    assert [row[1] for row in _table(app, "Current reading plan")] == [row[3] for row in plan]
    _widget(app.button, "Read and continue").click().run()
    assert _table(app, "Current reading plan")[0][2] == "Read"
    portfolio[1][first]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, "Current reading plan")
    assert any("Rebuild the plan" in c.value for c in app.caption)
    assert _path(tmp_path).read_bytes() == original and len(session.bookmarks(tmp_path)[0]) == 1
