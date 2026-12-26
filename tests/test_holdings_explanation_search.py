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
