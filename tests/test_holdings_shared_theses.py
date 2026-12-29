"""Independent journal conditions scoped to the current synthetic portfolio."""
from dataclasses import replace
import json

from src import holdings_passage_review as local
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_profile import load_position_profile, save_positions
from src.research_thesis_journal import append_journal_entry, load_journal_entries
from test_holdings_business_review import _table, _widget
from test_holdings_explanation_search import _filed_condition, _filed_pair
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import _open, _section
from test_holdings_watchlist_fit import _research

pytest_plugins = ("test_holdings_review_ui",)


def _shared(tmp_path, portfolio, review, wording="Revenue declines year-over-year.", change=None):
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    other = next(p.identity for p in profile.positions if p.ticker == "MOCK")
    saved, inventories = review

    def lower(facts, filings):
        facts["Revenues"]["units"]["USD"][-1].update(val=180)
        if change:
            change(facts, filings)

    snapshot, inv = _filed_pair(portfolio, review, lower)
    saved[other], inventories[other] = _research(other, snapshot["context"], inv["observed_at"])
    checks[other]["filing_success_at"] = inv["observed_at"]
    _filed_pair(portfolio, review)
    path, _ = _filed_condition(tmp_path, "Revisit if revenue falls YoY.")
    second = notes_paths(CompanyNotesScope("local", *other), project_root=tmp_path).journal
    for row in load_journal_entries(path):
        append_journal_entry(second, replace(row, ticker=other[0],
                             summary=wording if row.entry_type == "invalidation" else row.summary))
    return other, path, second


def test_shared_trigger_separates_directions_preserves_missing_and_withholds_stale_question(
        tmp_path, portfolio, review, monkeypatch):
    other, first, second = _shared(tmp_path, portfolio, review)
    prior = first.read_bytes(), second.read_bytes()
    packets = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: packets.append(json.loads(raw)) or "B mix")
    app = _open(tmp_path)
    _section(app, "Thesis")
    assert not _table(app, "Shared thesis conditions")
    _widget(app.checkbox, "Compare shared thesis conditions").check().run()
    title = "Shared thesis conditions"
    assert _table(app, title) == [
        ["Revenue falls YoY", "FICT, MOCK", "27.16%", "MOCK", "18.58%", "FICT", "—", "—"]]
    assert any("opposite ways" in row.value for row in app.text)
    assert len([b for b in app.get("link_button") if "Shared test" in b.proto.label]) == 4
    _widget(app.text_input, "Shared explanation").input("Customer budgets fell.").run()
    _widget(app.text_input, "Competing explanation").input("One issuer changed its mix.").run()
    assert not packets
    _widget(app.button, "Ask this Mac about the pair").click().run()
    assert not app.exception
    assert any("Question about MOCK" in row.value for row in app.text)
    assert len(packets) == 1 and len(packets[0]["passages"]) == 2
    assert "rose YoY" in packets[0]["passages"][0]["text"]
    assert "fell YoY" in packets[0]["passages"][1]["text"]
    assert "Check quarterly margin" not in str(packets) and "MOCK" not in str(packets)
    checks = portfolio[1]
    checks[next(key for key in checks if key[0] == "SAMP")].pop("last_split")
    app.run()
    assert _table(app, title)[0][2:6] == ["—", "MOCK", "—", "FICT"]
    checks[other]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[0][3:] == ["—", "—", "FICT", "—", "MOCK"]
    assert not any("Question about" in row.value for row in app.text)
    assert not any("about the pair" in row.label for row in app.button)
    assert len(packets) == 1 and prior == (first.read_bytes(), second.read_bytes())


def test_only_matching_active_conditions_in_confirmed_positions(tmp_path, portfolio, review):
    _, _, second = _shared(tmp_path, portfolio, review, "Revenue falls QoQ.")
    app = _open(tmp_path)
    _section(app, "Thesis")

    def visible():
        assert not app.exception
        return any(w.label == "Compare shared thesis conditions" for w in app.checkbox)

    assert not visible()
    row = load_journal_entries(second)[-1]
    for day, wording, expected in ((2, "Revenue rises YoY.", False), (3, "Revenue drops YoY.", True),
                                   (4, "Revisit if net sales fall YoY.", False),
                                   (5, "Revenue falls YoY.", True)):
        stamp = f"2025-08-0{day}T12:00:00Z"
        append_journal_entry(second, replace(row, recorded_at=stamp, effective_at=stamp, entry_id=f"cond-{day}",
                                             summary=wording))
        app.run()
        assert visible() is expected
    tracked, _ = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, tuple(p for p in profile.positions if p.identity != KEY),
                   project_root=tmp_path, as_of=profile.as_of)
    app.run()
    assert not visible()


def test_mismatched_sales_basis_preserves_each_result_but_never_compares_the_pair(tmp_path, portfolio, review):
    def change(facts, filings):
        facts["RevenueFromContractWithCustomerExcludingAssessedTax"] = facts.pop("Revenues")

    _shared(tmp_path, portfolio, review, change=change)
    app = _open(tmp_path)
    _section(app, "Thesis")
    _widget(app.checkbox, "Compare shared thesis conditions").check().run()
    assert _table(app, "Shared thesis conditions")[0][3:6] == ["MOCK", "18.58%", "FICT"]
    assert not any("opposite ways" in row.value for row in app.text)
    assert not any(w.label == "Shared explanation" for w in app.text_input)
    assert any("identical dates" in row.value for row in app.caption)


def test_daily_shared_question_returns_to_evidence_and_reopens_on_changed_facts(tmp_path, portfolio, review):
    from src import holdings_daily_session
    from test_holdings_daily_session import _button, _questions, _select
    from test_holdings_profile import _path
    from test_holdings_review_ui import _NOW
    from test_online_research_tools import reseal_inventory

    _, first, second = _shared(tmp_path, portfolio, review)
    original = first.read_bytes(), second.read_bytes()
    app = _open(tmp_path)
    assert any("moved in opposite directions" in t.value for t in app.text)
    app.button(key="hp-reading-start").click().run()
    title = "FICT, MOCK · Is the same thesis condition playing out?"
    topic = _select(app, title)
    _button(app, "Check the shared condition").click().run()
    assert _table(app, "Shared thesis conditions")[0][3] == "MOCK"
    assert any("opposite ways" in row.value for row in app.text)
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == topic
    _button(app, "Read and continue").click().run()
    progress = _path(tmp_path).with_name(holdings_daily_session._FILE).read_text()
    assert all(phrase not in progress for phrase in ("FICT", "MOCK", "Revenue", "Check quarterly"))
    # Rechecking the same filing does not invalidate a reading.
    old = review[1][KEY]
    stamp = _NOW.isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    portfolio[1][KEY]["filing_success_at"] = stamp
    app.run()
    assert "Read · " + title in _questions(app).options
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert "Changed · " + title in _questions(app).options
    _select(app, title)
    assert any("Unchecked · FICT" in t.value for t in app.text)
    assert original == (first.read_bytes(), second.read_bytes())


def test_daily_link_never_silently_substitutes_a_different_pair_or_an_unverified_result(tmp_path, portfolio, review):
    other, _, _ = _shared(tmp_path, portfolio, review)
    app = _open(tmp_path)
    button = _widget(app.button, "Compare shared thesis evidence · FICT, MOCK")
    portfolio[1][other]["filing_comparison_incomplete"] = True
    button.click().run()
    assert any("shared thesis evidence changed" in row.value for row in app.warning)
    assert not _table(app, "Shared thesis conditions")
    _section(app, "Overview")
    assert not any("Compare shared thesis evidence" in row.label for row in app.button)
