"""A reviewed holding's next step must never silently fall through to a different issuer."""
from src import holdings_passage_review as local
from test_holdings_business_review import _table, _widget
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import _open, _section
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)


def test_second_company_opens_its_own_reports_then_prices_and_stale_click_is_held(
        tmp_path, portfolio, review, monkeypatch):
    def contraction(facts, filings):
        facts["Revenues"]["units"]["USD"][-1]["val"] = 100

    other, first, second = _shared(tmp_path, portfolio, review, change=contraction)
    notes = first.read_bytes(), second.read_bytes()
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(raw) or "skip")
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Compare two research dates").check().run()
    _widget(app.button, "Next check · MOCK").click().run()
    assert _table(app, "Operating performance investigation")
    assert all("MOCK" in w.proto.label for w in app.get("link_button") if "· 10-Q ·" in w.proto.label)
    assert any("MOCK · Why did margin fall" in w.value for w in app.text)
    assert not any(c.label == "Compare two research dates" for c in app.checkbox)
    _widget(app.button, "Test MOCK against both valuations").click().run()
    assert not app.exception and any("MOCK · No plan" in c.value for c in app.caption)
    _widget(app.button, "Return to MOCK next check").click().run()
    assert _table(app, "Operating performance investigation")
    _widget(app.button, "Back to business overview").click().run()
    original = _widget(app.button, "Next check · MOCK")
    portfolio[1][other]["filing_comparison_incomplete"] = True
    original.click().run()
    assert not _table(app, "Operating performance investigation")
    assert not _table(app, "Direct quarterly business history")
    assert any("choose a fresh check" in w.value for w in app.warning)
    _widget(app.button, "Back to business overview").click().run()
    _widget(app.button, "Next check · MOCK").click().run()
    assert _widget(app.button, "Review MOCK filing coverage")
    _section(app, "Overview")
    app.button(key="hp-daily-business").click().run()
    assert _widget(app.button, "Next check · MOCK")
    assert not calls and notes == (first.read_bytes(), second.read_bytes())
