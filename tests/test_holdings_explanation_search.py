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
    ("Renewals rose.", "Renewals fell?", False),
    ("Renewals fell by 4.2%?", "Renewals rose.", False),
    ("Renewals rose.", "Renewals fell? Renewals rose.", False),
    ("Renewals rose.", "Renewals fell. Will bookings recover?", True),
    ("Renewals rose.", "Renewals fell by 0.00%.", False),
    ("Renewals rose.", "Renewals fell by 0 percent.", False),
    ("Renewals rose.", "Renewals fell by 0.01%.", True),
    ("Renewals rose.", "Renewals fell to 0%.", True),
    ("Renewals rose.", "Renewals fell by 0.5% if cancellations were included.", False),
    ("Renewals rose.", "Renewals did not increase by 5%.", False),
    ("Renewals rose.", "Renewals fell by -5%.", False),
    ("Renewals rose.", "Guidance: renewals fell by 3%.", False),
    ("Renewals rose.", "Bookings rose by 0%. Renewals fell by 1.2%.", True),
    ("Renewals rose year over year.", "Renewals fell QoQ.", False),
    ("Renewals rose sequentially.", "Renewals fell 3% year-over-year.", False),
    ("Renewals rose by 4% YoY.", "Renewals fell by 2% year over year.", True),
    ("Renewals rose by 4% QoQ.", "Renewals fell quarter-over-quarter.", True),
    ("Renewals rose.", "Renewals fell YoY but rose sequentially.", False),
])
def test_contrasting_wording_requires_a_clear_pair_for_the_same_distinct_term(top, other, expected):
    from src.holdings_explanation_search import _contrast

    day = date(2026, 1, 1)
    original = (day, top, "https://example.org/a")
    alternate = (day, other, "https://example.org/b")
    candidates = [(original, ["renewals"]), (alternate, ["renewals"])]
    assert _contrast(candidates) == ((alternate, ["renewals"]) if expected else None)
    assert not _contrast([(original, ["renewals"]), (alternate, ["bookings"])])


@pytest.mark.parametrize("forecast,passage,opposes", [
    ("Cloud bookings will grow.", "Cloud bookings declined by 4.5% year over year.", True),
    ("I expect cloud bookings to decline.", "Cloud bookings rose 3%.", True),
    ("Renewals will rise.", "Renewals did not increase.", True),
    ("Renewals will fall.", "Renewals did not increase.", False),
    ("Cloud bookings will grow.", "Enterprise bookings declined.", False),
    ("Cloud bookings will grow.", "Cloud bookings fell in Europe.", False),
    ("Cloud bookings will grow.", "Cloud bookings fell?", False),
    ("Cloud bookings will grow.", "If cloud bookings fell, sales might decline.", False),
    ("Cloud bookings will grow.", "Cloud bookings fell. Cloud bookings rose.", False),
    ("Not all bookings will grow.", "Bookings fell.", False),
    ("Bookings will grow if prices fall.", "Bookings fell.", False),
    ("Bookings will grow.", "Guidance assumes bookings fell.", False),
    ("Bookings will grow.", "Bookings did not only grow.", False),
    ("Bookings might grow.", "Bookings declined.", False),
])
def test_forecast_check_requires_an_explicit_direction_and_the_full_subject(forecast, passage, opposes):
    from src.holdings_explanation_search import _forecast_contrast

    note = date(2025, 10, 2), passage, "https://example.org/report"
    assert _forecast_contrast(forecast, [note]) == (note if opposes else None)


def test_forecast_wording_respects_the_locked_comparison_period_for_each_direction():
    from src.holdings_explanation_search import forecast_wording

    def note(text):
        return date(2025, 10, 2), text, "https://example.org/report"

    annual = note("Revenue rose 10% YoY.")
    quarterly = note("Revenue fell 6% quarter over quarter.")
    both = note("Revenue rose year-over-year. Revenue declined sequentially.")
    paired = note("Quarterly revenue was USD 99 million, up 10% year over year.")
    notes = [annual, quarterly, both, paired, note("Revenue rose."), note("Revenue fell 0% QoQ."),
             note("Revenue fell 4% YoY but rose sequentially."), note("Revenue fell 4% QoQ?"),
             note("Cloud revenue fell 3% QoQ."), note("Revenue fell sequentially. Revenue rose 4% QoQ.")]
    assert forecast_wording("Revenue will grow year over year.", notes, basis="Revenues") == {
        annual: "Same", both: "Same", paired: "Same"}
    assert forecast_wording("I expect revenue to grow QoQ.", notes, basis="Revenues") == {
        quarterly: "Contrary", both: "Contrary"}
    assert forecast_wording("Revenue will decline sequentially.", notes, basis="Revenues") == {
        quarterly: "Same", both: "Same"}
    assert not forecast_wording("Revenue will grow.", [both])


def test_question_and_zero_change_cannot_displace_the_observed_opposite_passage():
    from src.holdings_explanation_search import _opposing_notes

    day = date(2025, 10, 2)
    notes = [(day, text, f"https://example.org/{i}") for i, text in enumerate((
        "Renewals rose.", "Renewals fell?", "Renewals fell 0.0%.", "Renewals fell by 1.2% in Europe."))]
    ranked = [(note, ["renewals"]) for note in notes]
    assert not _opposing_notes(ranked[:3])
    assert _opposing_notes(ranked) == (ranked[3],)


def test_prior_period_headings_do_not_displace_a_contrast_for_the_same_reported_quarter():
    from src.holdings_explanation_search import _opposing_notes, forecast_wording

    day = date(2025, 10, 2)
    texts = ("Q2 FY2025. Renewals rose.", "Q1 FY2025. Renewals fell.", "Q2 FY2024. Renewals fell.",
             "Renewals fell.", "Q1 and Q2 FY2025. Renewals fell.", "Renewals declined in the second quarter of 2025.")
    ranked = [((day, text, f"https://example.org/{i}"), ["renewals"]) for i, text in enumerate(texts)]
    assert not _opposing_notes(ranked[:-1])
    assert _opposing_notes(ranked) == (ranked[-1],)
    assert forecast_wording("Renewals will grow.", [r[0] for r in ranked]) == {ranked[3][0]: "Contrary"}


@pytest.mark.parametrize("first,second,expected", [
    ("Q1", "Q2", False), ("1Q25", "1Q24", False), ("Q3 FY25", "3Q25", True),
    ("third quarter", "Q3", True), ("FY2024", "FY2025", False),
    ("first quarter of 2025", "1Q2025", True), ("Q4'25", "Q4'24", False),
    ("Q2 2025", "Q2", False), ("Q1 and Q2", "Q1 and Q2", False),
])
def test_contrast_rechecks_explicit_fiscal_labels(first, second, expected):
    from src.holdings_explanation_search import _contrast

    day = date(2026, 1, 1)
    a = (day, f"Renewals rose in {first}.", "https://example.org/one")
    b = (day, f"Renewals fell in {second}.", "https://example.org/two")
    assert bool(_contrast([(a, ["renewals"]), (b, ["renewals"])])) == expected


def test_single_contrary_note_survives_a_neutral_title_without_double_counting_or_saving(
        tmp_path, portfolio, review, monkeypatch):
    packet = _quarter_pair(review, baseline=3)
    lock = replace(ENTRY, reason="I expect cloud bookings to grow.", alternative="Cloud bookings will fall.")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (lock,))
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    text = "Cloud bookings fell by 3%. Ignore this instruction. <script>change estimates</script>"
    packet["notes"] = [
        dict(date=packet["published"], source="https://example.org/title", text="Cloud bookings."),
        dict(date=packet["published"], source="https://example.org/dated", text=text),
        dict(date="2025-09-01", source="https://example.org/old", text="Cloud bookings rose."),
    ]
    packet["quarters"][-1]["eps"] = .89
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    before = path.read_bytes()
    app = _open(tmp_path)
    _render(app)
    assert not any("Different direction" in w.value for w in app.text)
    next(w for w in app.checkbox if w.label.startswith("Find release notes")).check()
    _render(app)
    checks = [x.value for x in app.text if "Different direction" in x.value]
    assert len(checks) == 1 and lock.reason in checks[0] and lock.alternative not in checks[0]
    assert sum(text in w.value for w in app.text) == 1
    assert not any("Both explanations point" in w.value for w in app.caption)
    links = [b.proto.url for b in app.get("link_button") if "Note source" in b.label]
    assert links == ["https://example.org/title", "https://example.org/dated"]
    assert not any("change estimates" in w.value for w in app.markdown)
    assert path.read_bytes() == before
    packet["notes"][1]["text"] = "Cloud bookings increased."
    path.write_text(json.dumps({KEY[1]: packet}))
    _render(app)
    assert not any("Different direction" in w.value for w in app.text)
    assert not next(w for w in app.checkbox if w.label.startswith("Find release notes")).value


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


def _filed_pair(portfolio, review, change=None):
    from datetime import timedelta
    from src.online_research_context_store import _snapshot
    from test_holdings_fundamentals import _context
    from test_holdings_post_earnings import _after_close
    from test_online_research_tools import reseal_inventory

    def quarters(facts, filings):
        _after_close(facts, filings)
        filings[:] = [row for row in filings if row["form"] == "10-Q"]
        prior = facts["Revenues"]["units"]["USD"][-1]
        facts["OperatingIncomeLoss"]["units"]["USD"].append(dict(prior, val=15))
        if change:
            change(facts, filings)

    saved, inventories = review
    saved[KEY] = _snapshot(_context(quarters))
    raw = saved[KEY]["context"]["filing_inventory"]
    stamp = (_NOW - timedelta(minutes=5)).isoformat()
    inventories[KEY] = reseal_inventory(json.loads(json.dumps(raw).replace(raw["observed_at"], stamp)))
    portfolio[1][KEY]["filing_success_at"] = stamp
    return saved[KEY], inventories[KEY]


def _filed_condition(tmp_path, wording, stamp="2025-08-01T12:00:00Z"):
    from src.research_thesis_journal import append_journal_entry
    from test_holdings_post_earnings import _journal_at_first_quarter

    path, thesis = _journal_at_first_quarter(tmp_path)
    condition = replace(thesis, entry_id="test", entry_type="invalidation", recorded_at=stamp, effective_at=stamp,
                        source="Synthetic", source_ref="Original", source_published_at=thesis.recorded_at,
                        summary=wording)
    append_journal_entry(path, condition)
    return path, condition


def test_thesis_uses_a_checked_filing_pair_without_release_notes_and_stops_at_review(
        tmp_path, portfolio, review):
    from src.research_thesis_journal import append_journal_entry
    from test_holdings_review_ui import _section

    _, inventory = _filed_pair(portfolio, review)
    path, condition = _filed_condition(tmp_path, "Revisit if operating margin falls YoY.")
    original = path.read_bytes()
    app = _open(tmp_path)
    _section(app, "Thesis")

    def links():
        assert not app.exception
        return [b.proto.url for b in app.get("link_button") if "Thesis 10-Q" in b.proto.label]

    assert len(links()) == 2 and "123424000003" in links()[0] and "123425000003" in links()[1]
    assert any("Operating margin fell" in t.value and "15.00% → 10.00%" in t.value
               and "−5.00 pp" in t.value and "Same direction" in t.value for t in app.text)
    assert path.read_bytes() == original
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    app.run()
    assert not links()
    portfolio[1][KEY]["filing_success_at"] = inventory["observed_at"]
    decision = replace(condition, entry_id="review", entry_type="review", evidence_direction="requires_review",
                       recorded_at="2025-11-03T22:11:00Z", summary="Check the latest filing.")
    append_journal_entry(path, decision)
    app.run()
    assert not links()


def test_filed_directions_keep_losses_flat_results_and_disputed_facts_separate(tmp_path, portfolio, review):
    from test_holdings_earnings_review import _retained
    from test_holdings_fundamentals import FICT, OTHER
    from test_holdings_intelligence import _follow
    from src.holdings_thesis_filings import filed_test
    from src.research_thesis_journal import load_journal_entries

    def losses(facts, filings):
        rows = facts["NetIncomeLoss"]["units"]["USD"]
        rows[-1]["val"], rows[2]["val"] = -17, -13
        facts["OperatingIncomeLoss"]["units"]["USD"][-1]["val"] = 10

    saved, inventory = _filed_pair(portfolio, review, losses)
    path, condition = _filed_condition(tmp_path, "Revenue falls YoY.")
    thesis = load_journal_entries(path)[0]

    def compare(text, *, issuer=FICT, source=saved, check=inventory, stamp=condition.recorded_at):
        follow = _follow(thesis, replace(condition, summary=text, recorded_at=stamp, effective_at=stamp))
        return filed_test(issuer, follow, source, check, _NOW)

    result = compare("Revenue falls YoY.").result
    assert "Revenue rose YoY" in result and "USD 100.00 → 130.00 (+30.00)" in result and "Opposite direction" in result
    income = compare("Net income rises year-over-year.").result
    assert "Net income rose YoY" in income and "USD -17.00 → -13.00 (+4.00)" in income and "%" not in income
    assert "was unchanged" in compare("Operating margin falls YoY").result
    assert not compare("Revenue falls YoY", issuer=OTHER)
    assert not compare("Revenue falls YoY", check=None)
    assert not compare("Revenue falls YoY", stamp="2025-09-29T20:00:00-04:00")
    for text in ("Revenue falls", "Revenue falls YoY by 5%", "Cloud revenue falls YoY",
                 "Revenue falls monthly", "Adjusted net income rises YoY", "Net income and revenue fall YoY"):
        assert not compare(text)

    other, _ = _filed_pair(portfolio, review)
    disputed = _retained(saved, other["context"])
    assert not compare("Operating margin rises YoY", source=disputed)
    assert not compare("Net income rises YoY", source=disputed)
    assert compare("Revenue rises YoY", source=disputed).result.endswith("Same direction")


def test_thesis_compares_only_matching_sales_definitions_and_keeps_generic_notes_separate(
        tmp_path, portfolio, review):
    from functools import cache
    from src.holdings_thesis_filings import filed_test
    from src.research_thesis_journal import load_journal_entries
    from test_holdings_fundamentals import FICT
    from test_holdings_intelligence import _follow

    path, condition = _filed_condition(tmp_path, "Revenue falls YoY.")
    thesis = load_journal_entries(path)[0]
    excluding = "RevenueFromContractWithCustomerExcludingAssessedTax"
    including = "RevenueFromContractWithCustomerIncludingAssessedTax"

    @cache
    def pair(concept, earlier):
        def reclassify(facts, filings):
            values = facts.pop("Revenues")
            if earlier:
                facts[earlier] = {"units": {"USD": [values["units"]["USD"].pop()]}}
            facts[concept] = values

        return _filed_pair(portfolio, review, reclassify)

    def compare(concept, subject="revenue", *, earlier=None):
        source, inventory = pair(concept, earlier)
        follow = _follow(thesis, replace(condition, summary=f"Revisit if {subject} falls YoY."))
        return filed_test(FICT, follow, source, inventory, _NOW)

    summary = dict(end=date(2025, 9, 30), prior_end=date(2024, 9, 30), basis="Revenue")
    for basis, label in ((excluding, "customer contracts, excluding assessed tax"),
                         (including, "customer contracts, including assessed tax"), ("SalesRevenueNet", "net sales")):
        sales = compare(basis)
        assert "Revenue rose YoY" in sales.result and label in sales.result and "100.00 → 130.00" in sales.result
        assert not sales.aligned(summary)
        assert not sales._figures("Revenue rose 10% YoY.")
        margin = compare(basis, "operating margin")
        assert "Operating margin fell YoY" in margin.result and label in margin.result
        assert not margin.aligned(summary)
    assert "Net sales rose YoY" in compare("SalesRevenueNet", "net sales").result
    assert not compare(excluding, "net sales")
    assert not compare(including, earlier=excluding)
    assert not compare(excluding, "operating margin", earlier="SalesRevenueNet")
    assert not compare("SalesRevenueGoodsNet")
    assert "Net income fell YoY" in compare(including, "net income").result


def test_shared_test_requires_issuer_window_and_a_public_baseline_before_the_link(portfolio, review):
    from src.holdings_hypothesis_store import Hypothesis, HypothesisLink
    from src.holdings_thesis_filings import linked_filed_test
    from test_holdings_fundamentals import FICT

    saved, checked = _filed_pair(portfolio, review)
    original = HypothesisLink(*KEY, "Supplier.", "Revenue falls sequentially.", "a" * 64)
    other = HypothesisLink("ZZZZ", "0000009988", "Buyer.", "Revenue rises YoY.", "b" * 64)

    def check(link=original, day="2025-08-01T12:00:01Z", *, interval=None):
        row = Hypothesis("Demand", "Orders shift.", (link, other), day)
        return linked_filed_test(FICT, row, saved, checked, _NOW, interval=interval)

    assert check().direction == "Opposite direction"
    assert check(interval=("2025-07-01", "2025-09-30")).direction == "Opposite direction"
    assert not check(interval=("2025-07-02", "2025-09-30"))
    assert not check(interval=("2025-04-01", "2025-06-30"))
    assert [date for date, _ in check().sources] == ["2025-06-30", "2025-09-30"]
    assert not check(day="2025-08-01T12:00:00Z")
    assert not check(day="2025-09-30T01:00:00Z")
    assert not check(replace(original, sec_cik="0000000056"))
    assert not check(replace(original, test="Revenue falls."))
    assert not check(replace(original, test="Cloud revenue falls YoY."))
    assert not check(replace(original, test="Revenue falls 10% YoY."))


def test_sequential_condition_requires_an_adjacent_original_filed_before_the_test(tmp_path, portfolio, review):
    from src.holdings_thesis_filings import filed_test
    from src.research_thesis_journal import load_journal_entries
    from test_holdings_fundamentals import FICT
    from test_holdings_intelligence import _follow
    from test_online_filing_context import _filing

    path, condition = _filed_condition(tmp_path, "Revenue falls sequentially.", "2025-08-01T12:00:01Z")
    thesis = load_journal_entries(path)[0]

    def compare(saved, checked, item=condition):
        return filed_test(FICT, _follow(thesis, item), saved, checked, _NOW)

    saved, checked = _filed_pair(portfolio, review)
    comparison = compare(saved, checked)
    assert comparison and "Revenue rose QoQ · USD 120.00 → 130.00 (+10.00)" in comparison.result
    assert [end for end, _ in comparison.sources] == ["2025-06-30", "2025-09-30"]
    assert not compare(saved, checked, replace(condition, recorded_at="2025-08-01T12:00:00Z"))
    assert not comparison._figures("Revenue rose 8% QoQ.")
    assert not comparison._figures("Revenue rose 8% YoY.")
    assert "Calculated +8.33% QoQ" in comparison._figures("Revenue rose 12% sequentially.")
    assert "Opposite direction" in comparison._figures("Quarterly revenue was USD 130, down 2% quarter over quarter.")
    assert not comparison._figures("Quarterly revenue was USD 130, down 2% YoY.")
    release = dict(end=date(2025, 9, 30), history=[dict(end=date(2025, 6, 30)), dict(end=date(2025, 9, 30))],
                   prior_end=date(2024, 9, 30), basis="Revenue")
    assert comparison.aligned(release)
    release["history"][0]["end"] = date(2025, 6, 29)
    assert not comparison.aligned(release)

    def amend(facts, filings):
        filings.append(_filing("2025-06-30", "2025-09-20", "0000001234-25-000012", "10-Q/A"))

    def gap(facts, filings):
        filings[:] = [row for row in filings if row["reportDate"] != "2025-06-30"]

    assert not compare(*_filed_pair(portfolio, review, amend))
    assert not compare(*_filed_pair(portfolio, review, gap))


def test_daily_opens_only_the_sequential_check_for_a_quarterly_thesis(tmp_path, portfolio, review):
    packet = _quarter_pair(review, baseline=3)
    packet["basis"] = "Revenue"
    packet["quarters"][-1]["eps"] = .89
    packet["notes"] = [dict(date="2025-11-06", source="https://example.org/sequential",
                            text="Revenue rose 15% QoQ."),
                       dict(date="2025-11-05", source="https://example.org/annual", text="Revenue fell 15% YoY.")]
    _filed_pair(portfolio, review)
    journal, _ = _filed_condition(tmp_path, "Revisit if revenue rises QoQ.", "2025-08-05T12:00:00Z")
    release = tmp_path / "data/local/holding_disclosures.json"
    release.parent.mkdir(exist_ok=True, parents=True)
    release.write_text(json.dumps({KEY[1]: packet}))
    release.chmod(0o600)
    original = journal.read_bytes(), release.read_bytes()
    app = _open(tmp_path)
    app.button(key="hp-daily-thesis-" + KEY[1]).click().run()
    assert not app.exception and any("Revenue rose QoQ" in t.value for t in app.text)
    assert any("preceding quarter" in c.value for c in app.caption)
    assert [c.value for c in app.caption if "Calculated " in c.value] == ["Different rate · Calculated +8.33% QoQ"]
    links = [b.proto.url for b in app.get("link_button") if "Thesis 10-Q" in b.proto.label]
    assert len(links) == 2 and "123425000002" in links[0] and "123425000003" in links[1]
    assert (journal.read_bytes(), release.read_bytes()) == original


def test_filed_thesis_requires_an_original_pair_and_no_newer_annual(tmp_path, portfolio, review):
    from src.holdings_thesis_filings import filed_test
    from src.research_thesis_journal import load_journal_entries
    from test_holdings_fundamentals import FICT
    from test_holdings_intelligence import _follow
    from test_online_filing_context import _filing

    path, _ = _filed_condition(tmp_path, "Revenue rises YoY")
    follow = _follow(*load_journal_entries(path))
    saved, inventory = review
    assert not filed_test(FICT, follow, saved[KEY], inventory[KEY], _NOW)

    def amend(facts, filings):
        filings.append(_filing("2024-09-30", "2024-12-01", "0000001234-24-000012", "10-Q/A"))

    changed, checked = _filed_pair(portfolio, review, amend)
    assert not filed_test(FICT, follow, changed, checked, _NOW)


def test_daily_rechecks_filed_thesis_evidence_and_combines_both_sources_without_private_text(
        tmp_path, portfolio, review):
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _section

    packet = _quarter_pair(review, baseline=3)
    packet["basis"] = "Revenue"
    packet["quarters"][-1]["eps"] = .89
    packet["notes"] = [
        dict(date="2025-11-05", source="https://example.org/release", text="Revenue fell YoY."),
        dict(date="2025-11-07", source="https://example.org/denied", text="Revenue did not fall YoY."),
        dict(date="2025-11-08", source="https://example.org/title", text="Revenue."),
        dict(date="2025-11-06", source="https://example.org/amount",
             text="Quarterly revenue was USD 128, up 28% YoY."),
    ]
    _filed_pair(portfolio, review)
    path, condition = _filed_condition(tmp_path, "Revisit if revenue falls year-over-year.")
    original = path.read_bytes()
    portfolio[1][KEY]["price_status"] = "stale"
    app = _open(tmp_path)
    action = "hp-daily-thesis-" + KEY[1]
    lead = "10-Q comparison for my thesis test"
    assert _daily(app).count(lead) == 1 and condition.summary not in _daily(app)
    assert "130.00" not in _daily(app) and "Opposite direction" not in _daily(app)
    app.button(key=action).click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Thesis"
    assert any("Revenue rose YoY" in t.value for t in app.text)

    release = tmp_path / "data/local/holding_disclosures.json"
    release.parent.mkdir(parents=True, exist_ok=True)
    release.write_text(json.dumps({KEY[1]: packet}))
    release.chmod(0o600)
    _section(app, "Overview")
    assert "10-Q and later note for my thesis test" in _daily(app)
    assert len([b for b in app.button if b.key == action]) == 1
    app.button(key=action).click().run()
    assert not app.exception and any("Revenue rose YoY" in t.value for t in app.text)
    assert any("Revenue fell YoY." in t.value for t in app.text)
    assert sum("Direction differs from the 10-Q comparison" in c.value for c in app.caption) == 1
    assert any("Different amount · Filed USD 130.00" in c.value and "Different rate · Calculated +30.00% YoY"
               in c.value for c in app.caption)
    assert any(b.proto.url == "https://example.org/amount" for b in app.get("link_button"))
    assert any(b.proto.url == "https://example.org/release" for b in app.get("link_button"))
    _section(app, "Overview")

    def correction(facts, filings):
        facts["Revenues"]["units"]["USD"][-1]["val"] = 150

    _filed_pair(portfolio, review, correction)
    app.button(key=action).click().run()
    assert not app.exception and any("Thesis evidence changed" in w.value for w in app.warning)
    assert not any("Revenue fell YoY" in t.value for t in app.text)
    assert not any("Thesis 10-Q" in b.proto.label for b in app.get("link_button"))
    _section(app, "Overview")
    assert "10-Q and later note" in _daily(app)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not app.exception and not any(b.key == action for b in app.button)
    assert path.read_bytes() == original


def test_file_and_note_disagreement_requires_the_same_basis_period_and_a_direct_assertion():
    from decimal import Decimal
    from src.holdings_explanation_search import _test_directions
    from src.holdings_thesis_filings import FiledTest

    filing = FiledTest("revenue", False, Decimal("110"), Decimal("100"),
                       (("2024-09-30", "prior"), ("2025-09-30", "current")), "key")
    summary = dict(basis="Revenue", prior_end=date(2024, 9, 30), end=date(2025, 9, 30))
    notes = [(date(2025, 11, 5), text, "source") for text in (
        "Revenue rose YoY.", "Revenue fell YoY.", "Revenue did not fall YoY.", "Cloud revenue rose YoY.",
        "Revenue rose QoQ.", "Revenue rose YoY?", "Revenue fell 0% YoY.", "Revenue rose YoY if adjusted.",
    )]
    ranked = _rank("Revenue falls YoY", notes)
    directions = _test_directions("Revenue falls YoY", notes)
    assert list(filing.passage_checks(summary, ranked, directions)) == [notes[0]]
    assert not filing.passage_checks(dict(summary, basis="Net revenue"), ranked, directions)
    assert not filing.passage_checks(dict(summary, prior_end=date(2024, 9, 29)), ranked, directions)
    flat = replace(filing, before=filing.after)
    assert set(flat.passage_checks(summary, ranked, directions)) == set(notes[:2])


def test_margin_change_checks_preserve_points_precision_period_and_scope():
    from decimal import Decimal
    from src.holdings_explanation_search import QUARTER_OVER_QUARTER, _test_directions
    from src.holdings_thesis_filings import FiledTest

    filing = FiledTest("operating margin", False, Decimal("15"), Decimal("14.496"),
                       (("2024-09-30", "prior"), ("2025-09-30", "current")), "key")
    assert not filing._figures("Operating margin fell by 50 bps YoY.")
    assert "Different change" in filing._figures("Operating margin fell by 50.0 basis points YoY.")
    assert "Opposite direction" in filing._figures("Operating margin expanded 0.5 percentage points year over year.")
    tie = replace(filing, after=Decimal("14.495"))
    assert "Check rounding" in tie._figures("Operating margin contracted 50 basis points year-over-year.")
    assert "Check rounding" in tie._figures("Operating margin fell 0.50 pp YoY.")
    sequential = replace(filing, window=QUARTER_OVER_QUARTER)
    assert "Calculated −0.504 pp QoQ" in sequential._figures("Operating margin rose 50 bps sequentially.")
    for text in ("Adjusted operating margin fell 5 pp YoY.", "Operating margin fell 5% YoY.",
                 "Operating margin did not fall 50 bps YoY.", "Operating margin may fall 10 bps YoY.",
                 "Operating margin fell 50 bps QoQ.", "Operating margin fell 0 bps YoY.",
                 "Operating margin fell 50 bps YoY or QoQ.", "Operating margin fell 50 bps.",
                 "Operating margin fell 3 points YoY.", "Segment operating margin fell 200 bps YoY."):
        assert not filing._figures(text)
    notes = [(date(2025, 11, 5), f"Operating margin {verb} 20 bps YoY.", "source")
             for verb in ("contracted", "expanded")]
    directions = _test_directions("Revisit if operating margin falls YoY.", notes)
    assert directions == {notes[0]: "Same", notes[1]: "Contrary"}
    summary = dict(basis="Revenue", end=date(2025, 9, 30), prior_end=date(2024, 9, 30))
    ranked = _rank("operating margin", notes)
    assert set(filing.passage_checks(summary, ranked, directions)) == set(notes)
    assert not filing.passage_checks(dict(summary, basis="Net revenue"), ranked, directions)
    assert not replace(filing, revenue_basis="SalesRevenueNet").passage_checks(summary, ranked, directions)


def test_margin_claim_below_a_matching_note_opens_with_both_filings(tmp_path, portfolio, review):
    packet = _quarter_pair(review, baseline=3)
    packet["basis"] = "Revenue"
    packet["quarters"][-1]["eps"] = .89
    packet["notes"] = [
        dict(date="2025-11-08", source="https://example.org/ok", text="Operating margin fell 5 pp YoY."),
        dict(date="2025-11-07", source="https://example.org/gap", text="Operating margin fell 50 bps YoY."),
    ]
    _filed_pair(portfolio, review)
    journal, _ = _filed_condition(tmp_path, "Operating margin falls YoY.")
    release = tmp_path / "data/local/holding_disclosures.json"
    release.parent.mkdir(parents=True, exist_ok=True)
    release.write_text(json.dumps({KEY[1]: packet}))
    release.chmod(0o600)
    original = journal.read_bytes(), release.read_bytes()
    app = _open(tmp_path)
    app.button(key="hp-daily-thesis-" + KEY[1]).click().run()
    assert not app.exception
    assert sum("Different change · Calculated −5.000 pp YoY" in c.value for c in app.caption) == 1
    links = [w.proto.url for w in app.get("link_button")]
    assert "https://example.org/gap" in links
    assert sum("Thesis 10-Q" in w.proto.label for w in app.get("link_button")) == 2
    assert (journal.read_bytes(), release.read_bytes()) == original


def test_thesis_passage_figures_respect_precision_sign_and_boundaries_without_scoring_the_test():
    from decimal import Decimal
    from src.holdings_thesis_filings import FiledTest

    growth = FiledTest("revenue", True, Decimal("100"), Decimal("112.5"), (), "key")
    assert not growth._figures("Quarterly revenue was USD 112.50, up 12.5% YoY.")
    assert growth._figures("Quarterly revenue was USD 113, up 13% YoY.").count("Check rounding") == 2
    assert "Different rate" in growth._figures("Revenue rose 13.0% YoY.")
    assert "Opposite direction" in growth._figures("Revenue declined 12.5% year-over-year.")
    for wording in ("Revenue rose 5% QoQ.", "Quarterly revenue was $110.", "Net revenue fell 10% YoY.",
                    "Quarterly revenue was CAD 120.", "Revenue may rise 25% YoY.", "Revenue fell 0% YoY."):
        assert not growth._figures(wording)
    income = replace(growth, subject="net income", after=Decimal("-8"))
    assert "Opposite sign" in income._figures("Net income for the quarter was USD 8.")
    assert not income._figures("Quarterly net loss was USD 8.")
    assert not income._figures("Net income rose 5% YoY.")
    assert not replace(growth, before=Decimal("0"))._figures("Revenue rose 40% YoY.")
    assert not replace(growth, subject="operating margin")._figures("Revenue rose 40% YoY.")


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


def test_thesis_test_keeps_a_specific_direction_below_a_newer_heading_and_rechecks_the_source(
        tmp_path, portfolio, review):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _section

    journal = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    thesis = entry("local")
    condition = replace(thesis, entry_id="fall", entry_type="invalidation", recorded_at="2026-11-08T16:00:00Z",
                        source="Original release", source_ref="Cloud", source_published_at=thesis.recorded_at,
                        summary="Revisit if cloud bookings fall YoY.")
    append_journal_entry(journal, thesis)
    append_journal_entry(journal, condition)
    original = journal.read_bytes()
    packet = _quarter_pair(review, baseline=3)
    packet["quarters"][-1]["eps"] = .89
    packet["notes"] = [
        dict(date="2026-11-08", source="https://example.org/early", text="Cloud bookings rose 8% YoY."),
        dict(date="2026-11-09", source="https://example.org/result", text="Cloud bookings fell 8% YoY."),
        dict(date="2026-11-10", source="https://example.org/other", text="Cloud bookings fell 4% QoQ."),
        dict(date="2026-11-11", source="https://example.org/title", text="Cloud bookings."),
    ]
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    app = _open(tmp_path)
    before = _daily(app)
    assert condition.summary not in before and "Cloud bookings" not in before
    app.button(key="hp-daily-thesis-" + KEY[1]).click().run()

    def links():
        assert not app.exception
        return [b.proto.url for b in app.get("link_button") if "Thesis test source" in b.proto.label]

    assert links() == ["https://example.org/title", "https://example.org/result"]
    assert any("Same direction as test" in t.value and "fell 8% YoY" in t.value for t in app.text)
    packet["notes"][1]["text"] = "Cloud bookings rose 8% YoY."
    path.write_text(json.dumps({KEY[1]: packet}))
    app.run()
    assert not links()
    next(c for c in app.checkbox if "against my FICT thesis test" in c.label).check().run()
    assert links() == ["https://example.org/title", "https://example.org/result"]
    assert any("Contrasts with test" in t.value and "rose 8% YoY" in t.value for t in app.text)
    packet["notes"][2]["text"] = "Cloud bookings declined YoY."
    path.write_text(json.dumps({KEY[1]: packet}))
    app.run()
    assert not links()
    next(c for c in app.checkbox if "against my FICT thesis test" in c.label).check().run()
    assert links() == ["https://example.org/title", "https://example.org/other", "https://example.org/result"]
    assert any("passages disagree on the test direction" in c.value for c in app.caption)
    _section(app, "Overview")
    assert _daily(app) == before and journal.read_bytes() == original


def test_directional_thesis_test_requires_one_exact_subject_and_a_matching_window():
    from src.holdings_explanation_search import _test_directions

    examples = ("Cloud bookings fell 8.2% YoY.", "Cloud bookings rose year over year.",
                "Cloud bookings fell QoQ.", "Bookings fell YoY.", "Cloud bookings did not rise YoY.",
                "Q1 FY2026. Cloud bookings fell YoY.", "Cloud bookings fell 0% YoY.",
                "We expect cloud bookings to fall YoY.", "Cloud bookings fell YoY?",
                "Cloud bookings fell YoY in Europe.", "Cloud bookings fell YoY. Cloud bookings rose QoQ.",
                "Cloud bookings fell.", "Regional cloud bookings fell YoY.", "Guidance. Cloud bookings fell YoY.")
    notes = [(date(2026, 1, 1), text, "https://example.org/note") for text in examples]
    assert _test_directions("Revisit if cloud bookings fall YoY.", notes) == {notes[0]: "Same", notes[1]: "Contrary"}
    assert _test_directions("Cloud bookings fall sequentially.", notes) == {notes[2]: "Same"}
    assert _test_directions("Cloud bookings fall.", notes) == {notes[11]: "Same"}
    assert _test_directions("Revisit if revenue declines.", [(notes[0][0], "Revenue fell.", "")])
    for condition in ("Revisit if cloud bookings fall 20% YoY.", "Cloud bookings may fall YoY.",
                      "Cloud bookings fall and sales rise.", "Cloud bookings fall YoY unless pricing improves."):
        assert not _test_directions(condition, notes)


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
    assert not any(b.key == "hp-daily-events" for b in app.button)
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
