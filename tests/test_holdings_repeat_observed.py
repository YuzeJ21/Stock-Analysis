"""Reconstruct what a sales rule could catch without importing later guidance or hindsight."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_repeat_next as watch
from src.holdings_repeat_observed import TITLE, coverage, evaluate
from src.holdings_sales_pace import compare
from test_holdings_business_review import _table, _widget
from test_holdings_repeat_next import _panel, _records
from test_holdings_sales_pace import _example, KEY


def _inputs():
    lock, guide, cut = _records()
    entry = replace(lock, usd="135", low_usd="128", high_usd="150", review_usd="130",
                    reason="Contract volumes may recover.", alternative="Discounts are rising.")
    initial = replace(guide, low="129", high="149")
    later = replace(cut, low="131", high="146")
    late_copy = replace(cut, low="129", high="149", published="2025-09-15", saved_at="2025-10-01T12:00:00Z")
    return entry, (initial, later, late_copy)


def test_only_models_and_preceding_filings_known_strictly_before_lock_can_be_scored():
    case, *rest = _example(target="600")
    pace = compare(case, *rest)
    entry, guides = _inputs()

    def read(model=case, row=entry, versions=guides):
        return evaluate(model, pace, Decimal(480), 2, [row], versions)

    item = read()
    assert item.locked == "Inside · unflagged" and item.before_close == "Outside one or both"
    assert item.test.original == ("Can slip through", "$130.00 to $134.99")
    assert item.test.versions == guides[:2] and item.result.actual == 130
    assert not read(replace(case, saved=entry.saved_at))
    assert not read(row=replace(entry, saved_at=case.year.reports[1].accepted_at.isoformat()))
    assert not read(row=replace(entry, sec_cik="0000009876"))
    assert not read(row=replace(entry, basis="SalesRevenueNet"))
    assert read(row=replace(entry, review_usd="131")).locked == "Inside · triggered"
    assert read(row=replace(entry, review_when="", review_usd="")).locked == "Inside · no rule"
    assert read(versions=guides[1:]).locked == "Ranges missing"
    withdrawn = replace(guides[1], high="", low="", withdrawn=True)
    assert read(versions=(guides[0], withdrawn)).before_close == "Ranges missing"
    assert read(replace(case, target=Decimal(560))).locked == "Inside · tied"


def test_missing_at_lock_ranges_and_rules_do_not_dilute_the_observed_count():
    case, *rest = _example(target="600")
    pace = compare(case, *rest)
    entry, guides = _inputs()

    def read(row, versions=guides):
        return evaluate(case, pace, Decimal(480), 2, [row], versions)

    incomplete = [read(entry, guides[1:]), read(replace(entry, review_when="", review_usd="")),
                  read(replace(entry, low_usd="", high_usd=""))]
    assert coverage(incomplete) == "No result had both ranges and a rule at lock. Excluded 3."
    summary = coverage([*incomplete, read(entry), read(replace(entry, review_usd="131"))])
    assert "Of 2 results with both ranges and a rule at lock, 1" in summary and "Excluded 3" in summary


def test_closed_quarter_reopens_the_immutable_rule_and_challenges_only_the_original_reasons(tmp_path, monkeypatch):
    case, issuer, source, inventory, now = _example(target="600")
    entry, guides = _inputs()
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "B mix")
    monkeypatch.setattr(watch.forecasts, "expectations", lambda _: ((entry,), None))
    monkeypatch.setattr(watch.guidance, "saved_guidance", lambda _: (guides, None))
    matches = {KEY: (case, compare(case, issuer, source, inventory, now))}
    data = dict(root=tmp_path, profile=SimpleNamespace(revision="test"), history={KEY: (source,)},
                context=dict(issuers={KEY: issuer}, checks={}, now=now), matches=matches,
                cases={KEY[0]: SimpleNamespace(inventory=inventory)}, results={KEY[0]: SimpleNamespace(revised=Decimal(480))})
    saved = deepcopy(data)
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = data
    app.run()
    _widget(app.checkbox, "Which weaker results actually went unflagged?").check().run()
    assert _table(app, TITLE)[0][3:] == ["Repeat", "Can slip through", "Inside · unflagged",
                                       "Can slip through", "Outside one or both"]
    assert len(app.get("link_button")) == 5 and not calls
    _widget(app.checkbox, "Reconsider my two forecast explanations").check().run()
    assert _widget(app.text_input, "Reason for the locked forecast").value == entry.reason
    _widget(app.button, "Ask this Mac about the sales result").click().run()
    assert any("Question about the quarter ended 2025-09-30" in w.value for w in app.text)
    assert calls[0]["alternative"] == entry.alternative and len(calls[0]["passages"]) == 2
    assert all(word not in str(calls[0]) for word in ("FICT", "sec.gov", "149", "135.00", "120.00", "2025-10-01"))
    assert app.session_state.data == saved
    matches[KEY] = replace(case, saved=entry.saved_at), matches[KEY][1]
    app.run()
    assert not _table(app, TITLE) and len(calls) == 1 and not app.text_input
