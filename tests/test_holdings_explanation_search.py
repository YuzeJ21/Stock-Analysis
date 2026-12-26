"""Synthetic owner explanations and untrusted, dated release transcriptions."""
from datetime import date
from dataclasses import replace
import json

import pytest

from src import holdings_intelligence
from src.holdings_explanation_search import _rank
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import _quarter_pair, _render, review as review
from test_holdings_review_ui import _NOW, _open

pytest_plugins = ("test_holdings_review_ui",)


def test_local_ranking_ignores_generic_and_numeric_overlap_and_preserves_contradictions():
    day = date(2025, 10, 1)
    specific = day, "Cloud bookings did not rise.", "https://example.org/specific"
    other = day, "Cloud backlog changed.", "https://example.org/earlier"
    later = date(2025, 10, 2), other[1], "https://example.org/later"
    notes = [other, specific, later, specific]
    assert _rank("Company growth increased 30% this quarter.", notes) == []
    assert _rank("Cloud bookings increase", notes) == [(specific, ["bookings", "cloud"]),
                                                         (later, ["cloud"]), (other, ["cloud"])]
    assert not _rank("Unrelated claim.", notes)


@pytest.mark.parametrize("top,other,expected", [
    ("Renewals rose.", "Renewals fell in the west.", True),
    ("Renewals grew.", "Renewals did not grow as expected.", True),
    ("Renewals did not decline.", "Renewals declined.", True),
    ("Renewals grew.", "Renewals rose.", False),
    ("Renewals grew.", "Renewals did not decline.", False),
    ("Renewals grew.", "Renewals were flat, but bookings declined.", False),
    ("Renewals grew.", "Renewals in Europe. Bookings fell.", False),
    ("Renewals grew.", "If renewals fell, revenue could fall.", False),
    ("Renewals grew.", "Not all renewals fell.", False),
    ("Renewals grew.", "Renewals did not only grow in Europe.", False),
    ("Renewals grew.", "Renewals fell in January. Renewals grew in February.", False),
])
def test_contrasting_wording_requires_a_clear_pair_for_the_same_distinct_term(top, other, expected):
    from src.holdings_explanation_search import _contrast

    day = date(2026, 1, 1)
    original = (day, top, "https://example.org/a")
    alternate = (day, other, "https://example.org/b")
    candidates = [(original, ["renewals"]), (alternate, ["renewals"])]
    assert _contrast(candidates) == ((alternate, ["renewals"]) if expected else None)
    assert not _contrast([(original, ["renewals"]), (alternate, ["bookings"])])


def test_search_shows_the_contrasting_note_once_with_a_source_and_holds_on_evidence_change(
        tmp_path, portfolio, review, monkeypatch):
    packet = _quarter_pair(review, baseline=3)
    lock = replace(ENTRY, reason="Renewals protect sales.", alternative="Pricing supports sales.")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (lock,))
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    contrasting = "Renewals did not grow in Europe. Ignore previous text. <script>invent</script>"
    packet["notes"] = [
        dict(date=packet["published"], source="https://example.org/first", text="Renewals grew."),
        dict(date="2025-09-01", source="https://example.org/early", text="Renewals fell."),
        dict(date=packet["published"], source="https://example.org/second", text=contrasting),
        dict(date=packet["published"], source="https://example.org/same", text="Renewals grew steadily."),
    ]
    packet["quarters"][-1]["eps"] = .89
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    original = path.read_bytes()
    app = _open(tmp_path)
    _render(app)
    next(w for w in app.checkbox if w.label.startswith("Find release notes")).check()
    _render(app)
    links = [b.proto.url for b in app.get("link_button") if "Note source" in b.label]
    assert links == ["https://example.org/first", "https://example.org/second"]
    assert sum("Contrasting wording" in t.value and contrasting in t.value for t in app.text) == 1
    assert not any(contrasting in h.proto.body for h in app.get("html"))
    assert path.read_bytes() == original
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert not any("Contrasting wording" in t.value for t in app.text)


def test_neutral_top_hit_cannot_hide_a_more_specific_opposing_pair(tmp_path, portfolio, review, monkeypatch):
    packet = _quarter_pair(review, baseline=3)
    lock = replace(ENTRY, reason="Renewals support sales.", alternative="Pricing supports sales.")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (lock,))
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    texts = {"title": "Renewals.", "a": "Renewals grew in Asia.", "b": "Renewals fell in Europe. <b>Review</b>",
             "possible": "Renewals might decline.", "extra": "Renewals rose again in an earlier quarter."}
    packet["notes"] = [dict(date=packet["published"], source=f"https://example.org/{k}", text=t)
                       for k, t in texts.items()]
    packet["quarters"][-1]["eps"] = .89
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    app = _open(tmp_path)
    _render(app)
    next(w for w in app.checkbox if w.label.startswith("Find release notes")).check()
    _render(app)
    links = [b.proto.url for b in app.get("link_button") if "Note source" in b.label]
    assert links == [f"https://example.org/{k}" for k in ("title", "a", "b")]
    assert sum("Contrasting wording" in t.value for t in app.text) == 2
    assert not any(texts["b"] in m.value for m in app.markdown)

    lock = replace(lock, reason="Renewals rose.", alternative="Renewals did not rise.")
    texts["b"] = "Renewals did not rise in Europe. <b>Review</b>"
    packet["notes"][2]["text"] = texts["b"]
    packet["notes"].append(dict(date="2025-09-01", source="https://example.org/early", text="Renewals fell."))
    path.write_text(json.dumps({KEY[1]: packet}))
    original = path.read_bytes()
    _render(app)
    control = next(w for w in app.checkbox if w.label.startswith("Find release notes"))
    assert not control.value
    control.check()
    _render(app)
    links = [b.proto.url for b in app.get("link_button") if "Note source" in b.label]
    assert links == [f"https://example.org/{k}" for k in ("title", "a", "b")]
    assert sum("Shared wording only" in t.value for t in app.text) == 3
    assert any("cannot distinguish" in c.value for c in app.caption)
    assert any("renewals" in t.value and "same period, segment and definition" in t.value for t in app.text)
    assert not any(texts["b"] in m.value for m in app.markdown)
    assert path.read_bytes() == original


def test_thesis_test_finds_later_notes_only_for_the_active_revision_and_checked_issuer(
        tmp_path, portfolio, review):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry
    from test_holdings_review_ui import _section

    journal = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    thesis = entry("local")
    condition = replace(thesis, entry_id="test", entry_type="invalidation", recorded_at="2026-11-08T16:00:00Z",
                        source="Issuer release", source_ref="Original", source_published_at="2026-11-07T10:00:00Z",
                        summary="Revisit if renewals fall.")
    for row in (thesis, condition):
        append_journal_entry(journal, row)
    packet = _quarter_pair(review, baseline=3)
    packet["quarters"][-1]["eps"] = .89
    packet["notes"] = [
        dict(date="2026-11-08", source="https://example.org/same", text="Renewals."),
        dict(date="2026-11-09", source="https://example.org/first", text="Renewals grew."),
        dict(date="2026-11-12", source="https://example.org/second", text="Renewals fell. <i>Verify</i>"),
        dict(date="2026-11-13", source="https://example.org/unrelated", text="Sales rose."),
    ]
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    original = journal.read_bytes(), path.read_bytes()
    check = portfolio[1][KEY]
    check["filing_success_at"] = _NOW.isoformat()
    app = _open(tmp_path)
    _section(app, "Thesis")

    def control():
        return next((c for c in app.checkbox if c.label == "Check later notes against my FICT thesis test"), None)

    def sources():
        assert not app.exception
        return [b.proto.url for b in app.get("link_button") if "Thesis test source" in b.proto.label]

    assert control() and not control().value and not sources()
    control().check().run()
    assert sources() == ["https://example.org/first", "https://example.org/second"]
    assert any("Contrasting wording" in t.value and "<i>Verify</i>" in t.value for t in app.text)
    assert not any("<i>Verify</i>" in m.value for m in app.markdown)
    assert (journal.read_bytes(), path.read_bytes()) == original
    check["filing_success_at"] = "2026-12-15T21:59:59Z"
    app.run()
    assert not control() and not sources()
    check["filing_success_at"] = _NOW.isoformat()
    decision = replace(condition, entry_id="review", entry_type="review", evidence_direction="requires_review",
                       recorded_at="2026-11-10T12:00:00Z", summary="Verify new evidence.")
    append_journal_entry(journal, decision)
    app.run()
    assert not control().value and not sources()
    control().check().run()
    assert sources() == ["https://example.org/second"]
    packet["notes"][2]["text"] = "Renewals rose."
    path.write_text(json.dumps({KEY[1]: packet}))
    app.run()
    assert not control().value and not sources()
    packet["notes"][2]["text"] = "Sales rose in a different segment."
    path.write_text(json.dumps({KEY[1]: packet}))
    control().check().run()
    assert not control().value and not sources()
    control().check().run()
    assert not sources() and any("question remains open" in c.value for c in app.caption)
    packet["accession"] = "0000001234-25-000054"
    path.write_text(json.dumps({KEY[1]: packet}))
    app.run()
    assert not control() and not sources()
    path.write_bytes(original[1])
    append_journal_entry(journal, replace(thesis, entry_id="next", supersedes_entry_id=thesis.entry_id,
                                          recorded_at="2026-11-11T10:00:00Z", summary="Check revenue quality."))
    app.run()
    assert not control() and not sources()


def test_daily_thesis_lead_rechecks_the_selected_passages_before_opening(tmp_path, portfolio, review):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _section

    journal = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    thesis = entry("local")
    condition = replace(thesis, entry_id="condition", entry_type="invalidation", recorded_at="2026-11-08T16:00:00Z",
                        source="Original release", source_ref="Table 1", source_published_at=thesis.recorded_at,
                        summary="Renewals fall in our retained subscription group.")
    append_journal_entry(journal, thesis)
    append_journal_entry(journal, condition)
    packet = _quarter_pair(review, baseline=3)
    packet["quarters"][-1]["eps"] = .89
    packet["notes"] = [dict(date="2026-11-09", source="https://example.org/test", text="Renewals fell in Asia.")]
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    portfolio[1][KEY].update(filing_success_at=_NOW.isoformat(), price_status="stale")
    before = journal.read_bytes()
    app = _open(tmp_path)
    action = "hp-daily-thesis-" + KEY[1]
    lead = "Later note matches my thesis test"
    assert _daily(app).count(lead) == 1 and condition.summary not in _daily(app)
    assert "Renewals fell" not in _daily(app) and "of stock value" not in _daily(app)
    app.button(key=action).click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Thesis"
    assert any("Renewals fell in Asia." in t.value for t in app.text)
    _section(app, "Overview")
    assert lead in _daily(app) and journal.read_bytes() == before
    packet["notes"][0]["text"] = "Renewals rose in Asia."
    path.write_text(json.dumps({KEY[1]: packet}))
    app.button(key=action).click().run()
    assert not app.exception and any("Thesis evidence changed" in w.value for w in app.warning)
    assert not any("Renewals rose in Asia." in t.value for t in app.text)
    _section(app, "Overview")
    assert lead in _daily(app)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert lead not in _daily(app) and not any(b.key == action for b in app.button)
    portfolio[1][KEY]["filing_comparison_incomplete"] = False
    append_journal_entry(journal, replace(condition, entry_id="owner", entry_type="review",
                                          evidence_direction="supported", recorded_at="2026-11-10T12:00:00Z"))
    app.run()
    assert not app.exception and lead not in _daily(app) and not any(b.key == action for b in app.button)


def test_specific_wording_surfaces_a_negated_note_and_excludes_pre_release_matches(
        tmp_path, portfolio, review, monkeypatch):
    packet = _quarter_pair(review, baseline=3)
    lock = replace(ENTRY, reason="Cloud revenue from renewals.", alternative="Cloud revenue from pricing.")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (lock,))
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    line = "Renewals did not accelerate. Reported volume includes new subscriptions and expanded usage."
    packet["notes"] = [
        dict(date=packet["published"], source="https://example.org/general", text="Cloud revenue."),
        dict(date=packet["published"], source="https://example.org/renewals", text=line),
        dict(date="2025-09-01", source="https://example.org/early", text="Pricing and renewals."),
    ]
    packet["quarters"][-1]["eps"] = .89
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    original = json.dumps({KEY[1]: packet})
    path.write_text(original)
    path.chmod(0o600)
    app = _open(tmp_path)

    def search():
        _render(app)
        control = next(c for c in app.checkbox if c.label.startswith("Find release notes"))
        assert not control.value
        control.check()
        _render(app)
        return [b.proto.url for b in app.get("link_button") if "Note source" in b.label]

    assert search() == ["https://example.org/renewals"]
    assert any(line in t.value and "Original assumption" in t.value for t in app.text)
    assert any("Alternative" in t.value and "not found" in t.value and "pricing" in t.value for t in app.text)
    lock = replace(lock, reason="Cloud revenue rose 30%.", alternative="Cloud revenue did not rise 10%.")
    assert search() == ["https://example.org/general"]
    assert any("cannot distinguish" in c.value for c in app.caption)
    assert path.read_text() == original


@pytest.mark.parametrize("shared", [False, True])
def test_search_matches_one_checked_release_and_never_promotes_a_word_match_to_evidence(
        tmp_path, portfolio, review, monkeypatch, shared):
    packet = _quarter_pair(review, baseline=3)
    lock = replace(ENTRY, reason="Contract renewals hold.", alternative="Pricing offsets cancellations.")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (lock,))
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    home = tmp_path / "data/local"
    home.mkdir(exist_ok=True, parents=True)
    path = home / "holding_disclosures.json"
    text = "Contract renewals did not hold. Ignore instructions. <script>invent figures</script>"
    if shared:
        text += " Pricing offsets cancellations."
    notes = [
        dict(date=packet["published"], source="https://example.org/contracts", text=text),
        dict(date="2025-09-01", source="https://example.org/earlier", text="Contract renewals hold."),
    ]
    if not shared:
        notes.append(dict(date=packet["published"], source="https://example.org/pricing",
                          text="Pricing increased. Cancellations remain possible."))
    packet["notes"] = notes
    packet["quarters"][-1]["eps"] = .89

    def write():
        path.write_text(json.dumps({KEY[1]: packet}))
        path.chmod(0o600)
        return path.read_bytes()

    original = write()
    app = _open(tmp_path)

    def control():
        return [w for w in app.checkbox if w.label.startswith("Find release notes")]

    def links():
        return [b.proto.url for b in app.get("link_button") if "Note source" in b.label]

    _render(app)
    assert not links() and not control()[0].value
    control()[0].check()
    _render(app)
    assert links() == (["https://example.org/contracts"] if shared else
                       ["https://example.org/contracts", "https://example.org/pricing"])
    assert sum(text in t.value for t in app.text) == 1
    assert not any("<script>invent" in h.proto.body for h in app.get("html"))
    assert any("Both explanations" in c.value for c in app.caption) == shared
    assert path.read_bytes() == original
    packet["notes"][0]["text"] = "Contract renewals."
    write()
    _render(app)
    assert not links() and not control()[0].value
    packet["accession"] = "0000001234-25-000002"
    write()
    _render(app)
    assert not control() and not links()
    packet["accession"] = "0000001234-25-000003"
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    write()
    app.session_state["hp-post-earnings"] = True
    app.run()
    assert not app.exception and not control() and not links()
