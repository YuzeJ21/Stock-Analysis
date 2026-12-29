"""Keep the owner's pre-result disagreement distinct from subsequent management changes."""
from dataclasses import replace

from src import holdings_guidance as guidance, holdings_expectations as forecasts
from src.holdings_guidance_disagreements import compare
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_guidance import _guide, _refresh, FICT, KEY
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import portfolio as portfolio, _NOW, _open


def _records():
    entry = forecasts.Expectation(*KEY, "2025-07-01", "2025-09-30", "Revenues", "135", "2025-08-01T00:00:00Z",
                                  low_usd="130", high_usd="140", reason="Original sales explanation.")
    guide = replace(_guide(), saved_at="2025-07-16T00:00:00Z")
    later = replace(guide, high="130", published="2025-08-05", saved_at="2025-08-06T00:00:00Z")
    return entry, guide, later


def test_ties_and_interruptions_leave_original_result_intact(portfolio, review):
    snapshots, inventories = review
    checks = portfolio[1]
    _refresh(review, checks, inventories[KEY])
    entry, guide, later = _records()

    def evaluate(versions, lock=entry, status="Checked"):
        return compare(lock, versions, FICT, snapshots[KEY], inventories[KEY], checks[KEY], status, _NOW)

    row = evaluate([guide, later])
    assert row.gap == 5 and row.outcome == "Mine only" and row.movement == "Overlap"
    assert evaluate([guide, replace(later, high="120")]).movement == "Wider gap"
    assert evaluate([guide, replace(later, published="2025-07-31")]).movement == "Timing uncertain"
    assert evaluate([guide, replace(later, saved_at="2025-09-30T00:00:00Z")]).movement == "No later range"
    assert evaluate([guide, replace(later, withdrawn=True, low="", high="")]).movement == "Interrupted"
    assert evaluate([guide], status="Stale").outcome == "Unknown"
    assert not evaluate([replace(guide, high="130")])
    assert not evaluate([replace(guide, saved_at=entry.saved_at)])
    assert not evaluate([replace(guide, start="2025-07-02")])
    assert evaluate([guide], replace(entry, low_usd="90", high_usd="100", usd="95")).outcome == "Neither"


def test_management_panel_discloses_reason_only_on_selection_and_drops_stale_score(
        tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    _refresh(review, checks, review[1][KEY])
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, sheet.positions, as_of=sheet.as_of, project_root=tmp_path)
    entry, guide, later = _records()
    monkeypatch.setattr(forecasts, "expectations", lambda root: ((entry,), None))
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: ((guide, later), None))
    app = _open(tmp_path)
    app.radio(key="hp-section").set_value("Financials")

    def show():
        app.session_state["hp-guidance"] = True
        app.run()
        assert not app.exception

    show()
    _widget(app.checkbox, "When my range disagreed with guidance, what happened next?").check()
    show()
    title = "Which original range included filed sales?"
    assert _table(app, title) == [["Above", "Yes", "1", "1", "0", "0", "0"]]
    assert not any("Original sales explanation" in t.value for t in app.text)
    _widget(app.selectbox, "Trace a disagreement").select_index(0)
    show()
    assert any("Original sales explanation" in t.value for t in app.text)
    assert any("Open original 10-Q" in b.proto.label for b in app.get("link_button"))
    checks[KEY]["filing_comparison_incomplete"] = True
    show()
    assert _table(app, title)[0][-4:] == ["0", "0", "0", "1"]
    assert not any("Original sales explanation" in t.value for t in app.text)
