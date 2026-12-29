"""Resume the exact owner question after interruption, without accepting the underlying evidence."""
from dataclasses import replace
import json

from src import holdings_daily_session as session, holdings_events, holdings_intelligence
from src import holdings_review_inbox
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_events import KEY, _event, sheet as sheet
from test_holdings_expectations import ENTRY
from test_holdings_post_earnings import review as review
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_online_research_tools import reseal_inventory


def _button(app, label):
    assert not app.exception
    return next(b for b in app.button if b.label == label)


def _questions(app):
    assert not app.exception
    return next(s for s in app.selectbox if s.label == "Research question")


def _select(app, phrase):
    picker = _questions(app)
    assert any(phrase in title for title in picker.options), picker.options
    picker.select_index(next(i for i, title in enumerate(picker.options) if phrase in title)).run()
    assert not app.exception
    return _questions(app).value


def test_pause_resume_and_reopen_only_the_changed_question(tmp_path, portfolio, sheet, review, monkeypatch):
    tracked, checks = portfolio
    _, inventories = review
    original = save_positions("local", tracked, sheet.positions, project_root=tmp_path, as_of=sheet.as_of)
    old = inventories[KEY]
    inventories[KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], _NOW.isoformat())))
    checks[KEY]["filing_success_at"] = _NOW.isoformat()
    entries = [replace(ENTRY, reason="Private synthetic hypothesis")]
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: tuple(entries))
    second = original.positions[1].identity
    holdings_events._save(tmp_path, original.revision, None, second, _event(second))
    events = holdings_events.announcements(tmp_path)
    inbox_path = _path(tmp_path).with_name(holdings_review_inbox._FILE)
    file = _path(tmp_path).with_name(session._FILE)
    app = _open(tmp_path)
    app.button(key="hp-reading-start").click().run()
    quarter = _select(app, "What did the 2025-09-30 quarter change")
    _button(app, "Inspect the quarter").click().run()
    assert app.selectbox(key="hp-post-issuer").value == KEY and app.checkbox(key="hp-post-business-first").value
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == quarter and not file.exists()
    _button(app, "Read and continue").click().run()
    assert _questions(app).value != quarter
    event = _select(app, "MOCK · Earnings")
    _button(app, "Open earnings evidence").click().run()
    assert app.selectbox(key="hp-event-company-"+original.revision).value == second
    app.button(key="hp-reading-back").click().run()
    _button(app, "Save place and pause").click().run()
    assert not app.exception and file.stat().st_mode & 0o777 == 0o600
    assert all(v not in file.read_text() for v in (KEY[0], second[0], entries[0].reason, _event(second).source))
    fresh = _open(tmp_path)
    fresh.button(key="hp-reading-start").click().run()
    assert _questions(fresh).value == event and any("Read · FICT" in s for s in _questions(fresh).options)
    _button(fresh, "Read and continue").click().run()
    _select(fresh, "What arrived since my last review")
    _button(fresh, "Open the review inbox").click().run()
    assert not fresh.exception and any("10-Q filed" in b.proto.label for b in fresh.get("link_button"))
    fresh.button(key="hp-reading-back").click().run()
    entries[0] = replace(ENTRY, usd="150")
    fresh.run()
    options = _questions(fresh).options
    assert any("Changed · FICT · What did" in s for s in options)
    assert any("Read · MOCK · Earnings" in s for s in options)
    assert holdings_events.announcements(tmp_path) == events and not inbox_path.exists()
    assert load_position_profile("local", tracked, project_root=tmp_path) == original


def test_equal_filing_counts_and_navigation_refresh_have_different_effects():
    from src.holdings_review_inbox import _Item, _pending

    def question(identity, receipt):
        row = _Item(identity, KEY, "2026-01-01", "Fictional filing", "https://example.org/filing")
        pending = _pending([row], {})[KEY]
        return session.Question.build(("inbox", KEY), pending.open_ids, "Check", "Filing", "Inspect", token=receipt)

    original = question("first", "initial")
    history = (session.Bookmark(original.topic, original.version, "Read", original.topic, _NOW.isoformat()),)
    assert session.progress([question("first", "refreshed")], history)[original.topic] == "Read"
    assert session.progress([question("replacement", "initial")], history)[original.topic] == "Changed"
