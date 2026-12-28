"""Read-only point and range comparisons for a changing fictional portfolio."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import re

import pytest

from src import holdings_intelligence
from src.online_research_context_store import _snapshot
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import _render, review as review
from test_holdings_review_ui import _NOW, _open
from test_online_research_tools import reseal_inventory
from test_verified_workbench_evidence import _other_issuer, _staggered_issuer

pytest_plugins = ("test_holdings_review_ui",)


@pytest.fixture
def results(portfolio, review, monkeypatch):
    tracked, checks = portfolio
    saved, inventories = review
    first = saved[KEY]["context"]
    keys = [(i.ticker, i.sec_cik) for i in tracked]
    for n, key in enumerate(keys):
        if n:
            saved[key] = _snapshot(_staggered_issuer(first) if n == 1 else _other_issuer(first, *key))
        old = saved[key]["context"]["filing_inventory"]
        stamp = (_NOW - timedelta(hours=1)).isoformat()
        inventories[key] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
        checks[key]["filing_success_at"] = stamp
    entries = [
        replace(ENTRY, usd="10", low_usd="9", high_usd="12"),
        replace(ENTRY, basis="Revenues", usd="140", low_usd="130", high_usd="144"),
        replace(ENTRY, ticker=keys[1][0], sec_cik=keys[1][1], basis="Revenues", usd="150",
                start="2025-06-29", end="2025-09-28", low_usd="148", high_usd="151"),
        replace(ENTRY, ticker=keys[2][0], sec_cik=keys[2][1], basis="Revenues", usd="130",
                low_usd="125", high_usd="130"),
        replace(ENTRY, ticker=keys[3][0], sec_cik=keys[3][1], basis="ProfitLoss", usd="999999"),
    ]
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: tuple(entries))
    return keys, entries


def test_daily_order_uses_locked_rules_then_shortfalls_and_checked_year_over_year_changes(
        tmp_path, results, review, portfolio, monkeypatch):
    from src import holdings_review_ui
    from test_holdings_daily import _daily
    from src.online_research_context_store import _digest, _validate_snapshot

    keys, entries = results
    saved, inventories = review
    original = saved[keys[2]]
    context = deepcopy(original["context"])
    prior = next(p for p in context["business_trend"]["periods"] if p["period_end"] == "2024-09-30")
    prior["fields"]["revenue"]["value"] = 200
    saved[keys[2]] = _snapshot(context)

    def research(*args, history, **kwargs):
        history[keys[2]] = copies
        return saved, inventories, set()

    copies = [saved[keys[2]]]
    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    entries[3] = replace(entries[3], usd="131", low_usd="", high_usd="")
    app = _open(tmp_path)

    def order():
        assert not app.exception
        return [b.label.split()[1] for b in app.button if b.key and b.key.startswith("hp-daily-results-")]

    assert order() == ["SAMP", "MOCK", "FICT"]
    panel = _daily(app)
    assert panel.index("<strong>SAMP") < panel.index("<strong>MOCK") < panel.index("<strong>FICT")
    assert "Revenue −35.00% YoY" in panel and "Revenue $1.00 below estimate" in panel
    assert panel.count("below range") == 1 and "2025-09-28" in panel
    assert "Checks coincide" in panel
    entries[0] = replace(entries[0], review_when="Above", review_usd="12.99")
    entries[1] = replace(entries[1], review_when="Below", review_usd="131.27")
    entries[2] = replace(entries[2], review_when="Below", review_usd="147")
    app.run()
    assert order() == ["FICT", "SAMP", "MOCK"]
    assert _daily(app).count("Locked review condition met") == 1 and "12.99" not in _daily(app)
    assert "Net income above threshold (above range)" in _daily(app)
    assert "Revenue below threshold (within range)" in _daily(app) and "131.27" not in _daily(app)
    assert "Revenue $1.00 below range · Review condition unmet" in _daily(app)

    previous = dict(original, saved_at=original["observed_at"])
    previous.pop("snapshot_sha256")
    previous["snapshot_sha256"] = _digest(previous)
    _validate_snapshot(previous)
    copies.append(previous)
    app.run()
    assert order() == ["FICT", "MOCK", "SAMP"]
    assert "−35.00%" not in _daily(app) and "Checks coincide" not in _daily(app)
    assert "Revenue $1.00 below estimate" in _daily(app)
    portfolio[1][keys[1]]["filing_success_at"] = _NOW.isoformat()
    app.run()
    assert order() == ["FICT", "SAMP"] and "below range" not in _daily(app)
    assert "Review condition unmet" not in _daily(app)
    portfolio[1][keys[0]]["filing_comparison_incomplete"] = True
    app.run()
    assert "above threshold" not in _daily(app) and "below threshold" not in _daily(app)


def _rows(app, title="Stock exposure by forecast result"):
    assert not app.exception
    table = next((n.proto.body for n in app.get("html") if title in n.proto.body), "")
    return [re.findall(r"<t[dh][^>]*>([^<]*)</t[dh]>", line) for line in re.findall("<tr>(.*?)</tr>", table)][1:]


def _show(app):
    _render(app)
    app.checkbox(key="hp-forecast-exposure").check()
    _render(app)
    return _rows(app)


def test_partial_and_mixed_results_count_each_holding_once_and_keep_full_stock_weights(tmp_path, results, portfolio):
    keys, entries = results
    original = deepcopy(entries)
    app = _open(tmp_path)
    rows = _show(app)
    assert [r[:2] for r in rows] == [
        ["Below", "MOCK"], ["Mixed", "FICT"], ["Matched", "SAMP"], ["Unavailable", "TEST"]]
    assert rows[1][-1] == "8.58%" and abs(sum(float(r[-1].strip("%")) for r in rows) - 100) < .02
    assert any("estimated" in c.value and "stock value" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    assert [r[:2] for r in _rows(app)] == [
        ["Below", "MOCK"], ["Within", "SAMP"], ["Above", "FICT"], ["Unavailable", "TEST"]]
    detail = _rows(app, "Reported amounts against my ranges")
    assert [r[-1] for r in detail] == ["+$1.00", "Within", "−$1.00", "Within"]
    assert detail[2][1] == "2025-09-28" and detail[2][2] == "Revenue"
    portfolio[1][keys[1]]["filing_success_at"] = _NOW.isoformat()
    _render(app)
    assert _rows(app)[-1][1] == "MOCK, TEST"
    assert "MOCK" not in str(_rows(app, "Reported amounts against my ranges"))
    portfolio[1][keys[-1]].pop("last_split")
    _render(app)
    assert all(len(row) == 2 for row in _rows(app)) and _rows(app)[1] == ["Above", "FICT"]
    assert entries == original
    app.radio(key="hp-post-period").set_value("Fiscal years")
    _render(app)
    assert not _rows(app)


def test_grouped_range_exceptions_reopen_the_original_rule_and_count_each_holding_once(tmp_path, results, portfolio):
    keys, entries = results
    entries[0] = replace(entries[0], review_when="Above", review_usd="13", reason="Margin rises.")
    entries[1] = replace(entries[1], low_usd="131", review_when="Below", review_usd="130",
                         reason="Renewals hold. <b>Private</b>", alternative="Discounts grow.", review_by="2025-11-10")
    entries[3] = replace(entries[3], review_when="Above", review_usd="129")
    app = _open(tmp_path)
    _show(app)

    def picker():
        return next((w for w in app.selectbox if w.label == "Revisit a range and review condition"), None)

    def missed():
        return next((c.value for c in app.caption if c.value.startswith("Outside range without review")), "")

    assert not picker() and not missed()
    # Keep the independent single-issuer review on a different holding.
    app.selectbox(key="hp-post-issuer").select(keys[3])
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    rows = _rows(app, "Reported amounts against my ranges")
    assert [r[-2:] for r in rows] == [["Above $13.00", "Not met"], ["Below $130.00", "Not met"],
                                      ["—", "—"], ["Above $129.00", "Met"]]
    assert "2 of 3" in missed() and "8.58%" in missed() and missed().count("FICT") == 1
    assert "MOCK" not in missed() and any("Inside range with review" in c.value and "SAMP" in c.value
                                           for c in app.caption)
    assert picker().options == ["FICT · Net income · 2025-09-30", "FICT · Revenue · 2025-09-30",
                                "SAMP · Revenue · 2025-09-30"]
    assert picker().value is None
    assert not any(entries[1].reason in w.value for w in app.text)
    picker().select(picker().options[1])
    _render(app)
    assert any(entries[1].reason in w.value and "Discounts grow." in w.value and "2025-11-10" in w.value
               for w in app.text)
    assert any("10-Q accepted 2025-11-03 UTC · Before review date" in w.value for w in app.text)
    assert not any(entries[1].reason in w.value for w in app.markdown)
    assert any(b.label == "Check the original 10-Q · FICT · 2025-09-30" for b in app.get("link_button"))
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert "FICT" in missed() and "%" not in missed()
    entries[1] = replace(entries[1], review_usd="129")
    _render(app)
    assert picker().value is None and not any(entries[1].reason in w.value for w in app.text)
    portfolio[1][keys[0]]["filing_success_at"] = _NOW.isoformat()
    _render(app)
    assert not missed() and picker().options == ["SAMP · Revenue · 2025-09-30"]
    app.checkbox(key="hp-forecast-ranges").uncheck()
    _render(app)
    assert not picker()


def test_grouped_revenue_separates_my_miss_from_guidance_known_at_lock(tmp_path, results, portfolio, monkeypatch):
    from src import holdings_guidance
    from test_holdings_guidance import _guide

    keys, entries = results
    title = "Revenue vs guidance on file at forecast lock"

    def guide(entry, low, high, name, day=20, stamp=None):
        return replace(_guide(), ticker=entry.ticker, sec_cik=entry.sec_cik, start=entry.start, end=entry.end,
                       published=f"2025-06-{day}", saved_at=stamp or f"2025-06-{day}T14:00:00+00:00",
                       low=low, high=high, withdrawn=not low, source="https://example.org/" + name)

    records = [guide(entries[1], "120", "130", "before"), guide(entries[2], "148", "155", "both", 21),
               guide(entries[3], "120", "130", "earlier", 22), guide(entries[3], "", "", "withdrawn", 23),
               guide(entries[1], "150", "155", "late", 25, stamp="2025-07-01T12:00:00+00:00")]
    holdings_guidance._validate(records)
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(records), (1,)))
    entries[1] = replace(entries[1], reason="Orders accelerate. <img>", alternative="Discounts rise.")
    entries[2] = replace(entries[2], reason="Distribution expands.")
    entries[3] = replace(entries[3], reason="Withdrawn case.")
    app = _open(tmp_path)
    _show(app)
    assert not _rows(app, title)
    # Keep the separate single-company inspector off the forecast being recalled.
    app.selectbox(key="hp-post-issuer").select(keys[3])
    app.checkbox(key="hp-forecast-guidance").check()
    _render(app)
    rows = _rows(app, title)
    assert [r[0] for r in rows] == ["FICT", "MOCK", "SAMP"]
    assert rows[0][2:] == ["$140.00", "$120.00 to $130.00", "$130.00", "$10.00 below", "Within range"]
    assert rows[1][-2:] == ["$3.00 below", "$1.00 below"]
    assert rows[2][3] == "Withdrawn" and rows[2][-1] == "—"
    timeline = "Guidance missing from the record at lock"
    assert _rows(app, timeline) == [
        ["FICT", "2025-09-30", "2025-06-25", "2025-06-30", "2025-07-01", "Published earlier", "$150.00 to $155.00"]]
    assert any(b.label.startswith("Timing source · FICT") and b.proto.url == "https://example.org/late"
               for b in app.get("link_button"))
    assert any("Below my estimate but within guidance · FICT · 8.58%" in c.value for c in app.caption)
    assert any("Below both · MOCK" in c.value for c in app.caption)
    inside = "Inside revenue estimates across holdings"
    assert _rows(app, inside) == [
        ["MOCK", "2025-09-28", "During", "Below", "$150.00", "$151.50", "$147.00", "Closer by $1.50"]]
    inside_picker = next(w for w in app.selectbox if w.label == "Revisit a forecast inside guidance")
    assert inside_picker.options == ["MOCK"] and inside_picker.value is None
    assert not any(entries[2].reason in t.value for t in app.text)
    inside_picker.select(keys[1])
    _render(app)
    assert any(entries[2].reason in t.value for t in app.text)
    assert any("below $150.75" in t.value and "Closer by $1.50" in t.value for t in app.text)
    comparison = "Outside revenue estimates across holdings"
    assert _rows(app, comparison) == [
        ["FICT", "2025-09-30", "Before", "Above", "$140.00", "$130.00", "$130.00", "Inside guidance",
         "Farther by $10.00"]]
    widths = "Revenue range coverage at forecast lock"
    assert not _rows(app, widths)
    assert any("1 of 2" in c.value and "outside guidance at lock" in c.value for c in app.caption)

    def recall():
        return next((w for w in app.selectbox if w.label == "Revisit a forecast outside guidance"), None)

    assert recall().options == ["FICT"] and recall().value is None
    assert not any(entries[1].reason in w.value for w in app.text)
    recall().select(keys[0])
    _render(app)
    assert any(entries[1].reason in t.value and entries[1].alternative in t.value for t in app.text)
    assert not any(entries[1].reason in t.value for t in app.markdown)
    assert not any(entries[3].reason in t.value for t in app.text)
    links = [b.proto.url for b in app.get("link_button") if b.proto.label.startswith("At lock ·")]
    assert links == [records[i].source for i in (0, 1, 3)]
    app.checkbox(key="hp-post-business-first").check()
    records[0] = replace(records[0], low="110", high="120")
    records[1] = replace(records[1], low="155", high="160")
    _render(app)
    assert _rows(app, comparison) == [
        ["FICT", "2025-09-30", "Before", "Above", "$140.00", "$120.00", "$130.00",
         "Same side · Gap overestimated by $10.00", "Tied"],
        ["MOCK", "2025-09-28", "During", "Below", "$150.00", "$155.00", "$147.00",
         "Same side · Gap underestimated by $3.00", "Closer by $5.00"]]
    assert any("Below guidance · 1 closer" in c.value and "%" not in c.value for c in app.caption)
    assert not _rows(app, inside) and not any(entries[2].reason in t.value for t in app.text)
    assert recall().options == ["FICT", "MOCK"] and recall().value is None
    assert not any(entries[1].reason in w.value for w in app.text)
    records[0] = replace(records[0], low="120", high="130")
    records[1] = replace(records[1], low="148", high="155")
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    assert not _rows(app, comparison) and not _rows(app, inside) and not recall()
    assert _rows(app, title)[0][-2:] == ["Within range", "Within range"]
    assert any(c.value == "Below both · MOCK" for c in app.caption)
    assert not any("Below my estimate" in c.value for c in app.caption)
    assert _rows(app, widths) == [
        ["FICT", "2025-09-30", "$14.00", "$10.00", "Both ranges", "—", "—"],
        ["MOCK", "2025-09-28", "$3.00", "$7.00", "Neither range", "—", "—"]]
    # The actuals are 130 and 147. Only the personal range covers the first and only guidance covers the second.
    records[0] = replace(records[0], low="119", high="129")
    records[1] = replace(records[1], low="147", high="147")
    _render(app)
    assert [r[-3:] for r in _rows(app, widths)] == [
        ["Only my range", "Wider", "My width alone"], ["Only guidance", "Narrower", "My midpoint alone"]]
    assert any("Only my range · Wider · FICT" == c.value for c in app.caption)
    assert any("Only guidance · Narrower · MOCK" == c.value for c in app.caption)
    records[0] = replace(records[0], low="115")
    app.checkbox(key="hp-post-business-first").uncheck()
    _render(app)
    assert _rows(app, widths)[0][-2:] == ["Same width", "My midpoint alone"]
    assert any("Only my range · Same width · FICT · 8.58%" in c.value for c in app.caption)
    records[0] = replace(records[0], saved_at=entries[1].saved_at)
    records.sort(key=lambda row: row.saved_at)
    portfolio[1][keys[1]]["filing_success_at"] = _NOW.isoformat()
    _render(app)
    assert _rows(app, title)[0][3] == "None on file"
    assert not _rows(app, widths)
    assert len(_rows(app, timeline)) == 2 and all(row[0] == "FICT" for row in _rows(app, timeline))
    assert "MOCK" not in str(_rows(app, title))
    assert not any("Below both" in c.value for c in app.caption)

    def unavailable(root):
        raise ValueError("Unreadable history")

    monkeypatch.setattr(holdings_guidance, "saved_guidance", unavailable)
    _render(app)
    assert not _rows(app, title) and _rows(app)
    assert not _rows(app, timeline)
    assert any("Could not verify guidance at lock" in c.value for c in app.caption)


def test_later_guidance_separates_wider_ranges_from_better_midpoints_and_keeps_lock_fixed(
        tmp_path, results, monkeypatch):
    from src import holdings_guidance
    from test_holdings_guidance import _guide

    _, entries = results

    def record(index, low, high, day):
        entry = entries[index]
        return replace(_guide(), ticker=entry.ticker, sec_cik=entry.sec_cik, start=entry.start, end=entry.end,
                       published=day, saved_at=day + "T14:00:00+00:00", low=low, high=high, withdrawn=not low,
                       source=f"https://example.org/{entry.ticker}/{day}")

    history = [record(1, "110", "120", "2025-06-18"), record(2, "140", "146", "2025-06-19"),
               record(3, "120", "131", "2025-06-20"), record(1, "100", "130", "2025-07-08"),
               record(2, "146", "150", "2025-07-09"), record(3, "", "", "2025-07-10"),
               record(3, "125", "133", "2025-07-12")]
    holdings_guidance._validate(history)
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(history), (1,)))
    app = _open(tmp_path)
    _show(app)
    app.checkbox(key="hp-forecast-guidance").check()
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    original = "Revenue vs guidance on file at forecast lock"
    label = "Guidance changes after forecast lock"
    saved = _rows(app, original)
    assert saved[0][3] == "$110.00 to $120.00"
    timeline = "Guidance missing from the record at lock"
    assert not _rows(app, timeline)
    assert _rows(app, label) == [
        ["FICT", "2025-09-30", "$100.00 to $130.00", "+$20.00", "$10.00", "$0.00", "$15.00", "$15.00"],
        ["MOCK", "2025-09-28", "$146.00 to $150.00", "−$2.00", "$1.00", "$0.00", "$4.00", "$1.00"]]
    assert any("FICT" in c.value and "without a closer midpoint" in c.value for c in app.caption)
    assert any("FICT" in c.value and "The new width alone" in c.value for c in app.caption)
    assert any("MOCK" in c.value and "The new midpoint alone" in c.value for c in app.caption)
    assert any("SAMP" in c.value and "withdrawal" in c.value for c in app.caption)
    assert [b.proto.url for b in app.get("link_button") if b.label.startswith(
        ("Withdrawal · SAMP", "Reissue · SAMP"))] == [history[5].source, history[6].source]
    assert [b.proto.url for b in app.get("link_button") if b.label.startswith("Later guidance ·")] == [
        history[3].source, history[4].source]
    history[3:5] = [replace(history[3], low="110.00", high="120.0"),
                    replace(history[4], low="141", high="147")]
    _render(app)
    assert _rows(app, original) == saved
    assert [r[:4] for r in _rows(app, label)] == [["MOCK", "2025-09-28", "$141.00 to $147.00", "$0.00"]]
    assert any("FICT · Same bounds as at lock" in c.value for c in app.caption)
    assert any(b.proto.url == history[3].source for b in app.get("link_button"))
    middle = record(1, "125", "130", "2025-07-03")
    history.insert(3, middle)
    _render(app)
    assert any("Returned to original range · Above → Inside → Above" in c.value for c in app.caption)
    assert _rows(app, original) == saved and [r[0] for r in _rows(app, label)] == ["MOCK"]
    assert any(b.proto.url == middle.source and "Intermediate" in b.label for b in app.get("link_button"))
    history[3] = replace(middle, published="2025-06-20")
    _render(app)
    assert not any("Returned to original range" in c.value for c in app.caption)
    history.pop(3)
    history[3] = replace(history[3], low="100", high="130", published="2025-06-30")
    history[4] = replace(history[4], saved_at="2025-09-28T00:00:00+00:00")
    history.sort(key=lambda r: r.saved_at)
    holdings_guidance._validate(history)
    _render(app)
    assert not _rows(app, label) and _rows(app, original) == saved
    assert not any("The new width alone" in c.value or "The new midpoint alone" in c.value for c in app.caption)
    assert _rows(app, timeline) == [
        ["FICT", "2025-09-30", "2025-06-30", "2025-06-30", "2025-07-08", "Same day · order unknown",
         "$100.00 to $130.00"]]
    assert not any(w.label.startswith("Later guidance ·") for w in app.get("link_button"))
    history[3] = replace(history[3], saved_at=(_NOW + timedelta(days=1)).isoformat())
    history.sort(key=lambda r: r.saved_at)
    _render(app)
    assert not _rows(app, timeline) and _rows(app, original) == saved
    assert not any(w.label.startswith("Timing source ·") for w in app.get("link_button"))


def test_guidance_withdrawn_at_lock_keeps_the_first_reissue_visible_without_rescoring(tmp_path, results, monkeypatch):
    from src import holdings_guidance
    from test_holdings_guidance import _guide

    _, entries = results
    entries[3] = entry = replace(entries[3], saved_at="2025-07-11T15:00:00Z")
    first = replace(_guide(), ticker=entry.ticker, sec_cik=entry.sec_cik, start=entry.start, end=entry.end,
                    published="2025-06-20", saved_at="2025-06-20T14:00:00Z")
    withdrawn = replace(first, low="", high="", withdrawn=True, published="2025-07-10",
                        saved_at="2025-07-10T14:00:00Z", source="https://example.org/withdrawal")
    resumed = replace(first, published="2025-07-12", saved_at="2025-07-12T14:00:00Z",
                      source="https://example.org/resumption")
    later = replace(first, published="2025-07-14", saved_at="2025-07-14T14:00:00Z",
                    source="https://example.org/revision")
    history = [first, withdrawn, resumed, later]
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(history), (1,)))
    app = _open(tmp_path)
    _show(app)
    app.checkbox(key="hp-forecast-guidance").check()

    def sources():
        holdings_guidance._validate(history)
        _render(app)
        original = _rows(app, "Revenue vs guidance on file at forecast lock")
        row = next(r for r in original if r[0] == "SAMP")
        assert row[3] == "Withdrawn" and row[-1] == "—"
        assert not _rows(app, "Guidance changes after forecast lock")
        return [(b.proto.url, b.label) for b in app.get("link_button")
                if b.label.startswith(("Withdrawal · SAMP", "Reissue · SAMP"))]

    assert [url for url, _ in sources()] == [withdrawn.source, resumed.source]
    history[2:] = [replace(resumed, saved_at=entry.end + "T00:00:00Z")]
    assert "retrospective" in sources()[1][1].lower()
    history[2:] = []
    assert not sources()


def test_hidden_market_reaction_avoids_weights_and_no_range_cannot_count_as_within(tmp_path, results, monkeypatch):
    keys, entries = results
    entries[0] = replace(entries[0], low_usd="", high_usd="")
    entries[1] = replace(entries[1], low_usd="", high_usd="")
    app = _open(tmp_path)
    _show(app)
    app.checkbox(key="hp-post-business-first").check()
    app.checkbox(key="hp-forecast-ranges").check()
    from src import holdings_estimate_exposure as exposure
    monkeypatch.setattr(exposure, "research_values", lambda *a: pytest.fail("Read hidden prices"))
    _render(app)
    assert _rows(app) == [["Below", "MOCK"], ["Within", "SAMP"], ["Unavailable", "FICT, TEST"]]
    assert all(r[0] != "FICT" for r in _rows(app, "Reported amounts against my ranges"))
    entries[2:4] = [replace(e, low_usd="", high_usd="") for e in entries[2:4]]
    _render(app)
    assert _rows(app) == [["Unavailable", "FICT, MOCK, SAMP, TEST"]]
    assert not _rows(app, "Reported amounts against my ranges")


def test_valuation_comparison_is_opt_in_and_hidden_prices_skip_the_private_plans(
        tmp_path, portfolio, results, review, monkeypatch):
    from src import holdings_growth_review as growth, holdings_review_ui as ui
    from src.holdings_profile import load_position_profile, save_positions

    tracked, _ = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    saved, inventories = review
    reads = []

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    def unavailable(root):
        reads.append(root)
        raise ValueError("Unverified")

    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(growth, "saved_hurdles", unavailable)
    app = _open(tmp_path)
    original = _show(app)
    assert not reads
    app.checkbox(key="hp-forecast-growth").check()
    _render(app)
    assert reads and _rows(app) == original
    assert any("Cannot verify saved valuation assumptions" in c.value for c in app.caption)
    reads.clear()
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert not reads and not any(w.key == "hp-forecast-growth" for w in app.checkbox)
    assert _rows(app) == [r[:2] for r in original]


def test_rising_growth_separates_guidance_only_shortfalls_from_my_revenue_misses(
        tmp_path, portfolio, results, review, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from src import holdings_growth_review as growth, holdings_guidance, holdings_review_ui as ui
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_guidance import _guide

    keys, entries = results
    tracked, _ = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    saved, inventories = review

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    records = [replace(_guide(), ticker=e.ticker, sec_cik=e.sec_cik, start=e.start, end=e.end,
                       published=f"2025-06-{day}", saved_at=f"2025-06-{day}T14:00:00Z", low=low, high=high)
               for e, day, low, high in zip(entries[1:4], (20, 21, 22), ("130", "148", "131"),
                                             ("135", "155", "131"), strict=True)]
    records.append(replace(records[0], published="2025-07-03", saved_at="2025-07-04T14:00:00Z", low="134"))
    holdings_guidance._validate(records)
    plan = SimpleNamespace(saved_at="2025-10-01T00:00:00Z")
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, 1, 5), (30, 1, 3)),
                                 ((15, 1, 6), (30, 1, 4)), dict(annual, price_date="2025-09-30"),
                                 dict(annual, price_date="2025-11-04"))
    changes = dict.fromkeys(keys[:3], change)
    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(records), (1,)))
    monkeypatch.setattr(growth, "compare_saved_growth", lambda *a, **kw: (
        dict.fromkeys(changes, plan), changes, {keys[3]: "No plan"}))
    title = "Revenue shortfalls where required EPS growth rose at both exit P/Es"
    app = _open(tmp_path)
    _show(app)
    app.checkbox(key="hp-forecast-growth").check()
    _render(app)
    assert not _rows(app, title)
    app.checkbox(key="hp-forecast-guidance").check()
    _render(app)
    assert [row[:7] for row in _rows(app, title)] == [
        ["FICT", "2025-09-30", "$130.00", "$140.00", "$130.00", "My estimate only", "2025-11-04"],
        ["MOCK", "2025-09-28", "$147.00", "$150.00", "$148.00", "Both", "2025-11-04"],
        ["SAMP", "2025-09-30", "$130.00", "$130.00", "$131.00", "Guidance only", "2025-11-04"]]
    assert _rows(app, title)[0][-1] == "8.58%"
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    assert [(r[0], r[3], r[5]) for r in _rows(app, title)] == [
        ("MOCK", "$148.00", "Both"), ("SAMP", "$125.00", "Guidance only")]
    assert any("2 of 3" in c.value and "higher required growth" in c.value for c in app.caption)
    records[2] = replace(records[2], saved_at=entries[3].saved_at)
    _render(app)
    assert [r[0] for r in _rows(app, title)] == ["MOCK"]
    changes[keys[1]] = replace(change, updated=((15, 1, 6), (30, 1, 3)))
    _render(app)
    assert not _rows(app, title)
    changes[keys[1]] = change
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert not _rows(app, title) and _rows(app, "Revenue vs guidance on file at forecast lock")


def test_revised_guidance_and_growth_exposure_use_each_reviewed_holding_once(
        tmp_path, results, linked_results, review, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from src import holdings_growth_review as growth, holdings_guidance, holdings_review_ui as ui
    from test_holdings_guidance import _guide

    _, _, groups = linked_results
    keys, entries = results
    saved, inventories = review

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    first = [replace(_guide(), ticker=e.ticker, sec_cik=e.sec_cik, start=e.start, end=e.end,
                     low="150", high="166", published=f"2025-06-2{i}", saved_at=f"2025-06-2{i}T16:00:00Z")
             for i, e in enumerate(entries[1:4])]
    revisions = [replace(r, low="143", high="157", published=f"2025-08-1{i}", saved_at=f"2025-08-1{i}T15:00:00Z")
                 for i, r in enumerate(first)]
    revisions[0] = replace(revisions[0], low="", high="", withdrawn=True)
    holdings_guidance._validate([*first, *revisions])
    plan = SimpleNamespace(saved_at="2025-07-30T15:00:00Z")
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, 1, 5), (30, 1, 3)),
                                 ((15, 1, 6), (30, 1, 4)), dict(annual, price_date="2025-07-29"),
                                 dict(annual, price_date="2025-11-04"))
    changes = dict.fromkeys(keys[:3], change)
    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: ((*first, *revisions), (1,)))
    monkeypatch.setattr(growth, "compare_saved_growth", lambda *a, **kw: (
        dict.fromkeys(changes, plan), changes, {keys[3]: "No plan"}))
    app = _open(tmp_path)
    initial = _show(app)
    weight = next(row[-1] for row in initial if row[1] == "MOCK")
    title = "Revenue guidance when I saved my valuation"
    cue = "Both guidance bounds fell"
    app.checkbox(key="hp-forecast-growth").check()
    app.checkbox(key="hp-forecast-guidance").check()
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    _render(app)

    def confirm():
        assert not _rows(app, title) and not any(cue in c.value for c in app.caption)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return [(row[0], row[-1]) for row in _rows(app, title)]

    assert confirm() == [("FICT", "Withdrawn"), ("MOCK", "Both lower")]
    message, = [c.value for c in app.caption if cue in c.value]
    assert message.count("MOCK") == 1 and weight in message and "SAMP" not in message and "FICT" not in message
    assert any("Guidance withdrawn" in c.value and "FICT" in c.value and "8.58%" in c.value for c in app.caption)
    changes[keys[1]] = replace(change, updated=((15, 1, 6), (30, 1, 3)))
    _render(app)
    assert confirm()[-1] == ("MOCK", "Both lower")
    assert not any(cue in c.value for c in app.caption)
    changes[keys[1]] = change
    revisions[1] = replace(revisions[1], high="167")
    _render(app)
    assert confirm()[-1] == ("MOCK", "Wider")
    assert not any(cue in c.value for c in app.caption)
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert not confirm() and not any("Guidance withdrawn" in c.value for c in app.caption)


def _link_deposits(entries, monkeypatch):
    from src import holdings_operating_test
    from src.holdings_measure_guidance import measure_reference
    from test_holdings_business_store import READING, _outlook

    original = replace(_outlook(), start=ENTRY.start, end=ENTRY.end, published="2025-06-26",
                       saved_at="2025-06-27T00:00:00Z")
    versions = [original, replace(original, low="-22", published="2025-08-01", saved_at="2025-08-02T00:00:00Z")]
    readings = [replace(READING, start=ENTRY.start, end=ENTRY.end, published="2025-11-03", amount="-21",
                        saved_at="2025-11-03T23:00:00Z")]
    for i in (0, 1):
        entries[i] = replace(entries[i], measure_ref=measure_reference(original), measure_rule="floor",
                             reason="Deposits support growth.")
    monkeypatch.setattr(holdings_operating_test, "operating_evidence", lambda *a, **kw: (versions, readings))
    return readings


def test_operating_replay_uses_only_the_baseline_on_file_at_each_lock_and_preserves_old_receipts(
        tmp_path, portfolio, results, monkeypatch):
    from dataclasses import asdict
    from hashlib import sha256
    from src.holdings_operating_test import operating_tests
    from src.holdings_profile import load_position_profile, save_positions
    from src.personal_research_list import _json

    _, entries = results
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    readings = _link_deposits(entries, monkeypatch)
    entries[1] = replace(entries[1], saved_at="2025-07-11T12:00:00Z")
    old = replace(readings[0], start="2024-07-01", end="2024-09-30", amount="-26",
                  published="2024-11-01", saved_at="2025-06-27T13:00:00Z", excerpt="At first lock.")
    correction = replace(old, amount="-19", saved_at=entries[0].saved_at, excerpt="At second lock.")
    readings[:0] = [old, correction, replace(old, amount="180", saved_at="2025-07-12T10:00:00Z")]
    app = _open(tmp_path)

    def replay():
        _render(app)
        return _rows(app, "Operating change since forecast lock")

    rows = replay()
    assert len(rows) == 2
    assert any(all(v in row for v in ("Net income", "−26 million USD", "+6 million USD", "+5 million USD"))
               for row in rows)
    assert any(all(v in row for v in ("Revenue", "−19 million USD", "−1 million USD", "−2 million USD"))
               for row in rows)
    assert all("180" not in str(row) for row in rows)
    title = "Operating test after a baseline correction"
    assert _rows(app, title) == [
        ["Revenue", "Net deposits", "Year ago · 2024-09-30", "180 million USD",
         "−200 million USD", "−201 million USD", "Unchanged would pass"]]
    assert any("Net income" in c.value and "Lock timing unclear" in c.value for c in app.caption)
    for label in ("At first lock.", "At second lock."):
        assert any(label in w.value for w in app.text)
    result = operating_tests(entries[:2], tmp_path)[entries[0]]
    from datetime import datetime
    cutoff = datetime.fromisoformat("2025-07-12T09:59:59Z")
    before = operating_tests(entries[:2], tmp_path, now=cutoff)[entries[1]]
    assert not before.baseline_revisions
    at = operating_tests(entries[:2], tmp_path, now=cutoff + timedelta(seconds=1))[entries[1]]
    assert len(at.baseline_revisions) == 1 and at.baseline_revisions[0].current.amount == "180"
    legacy = {"rule": result.rule, "comparison": asdict(result.comparison)}
    assert result.receipt == sha256(_json(legacy)).hexdigest()
    from src import holdings_expectations
    monkeypatch.setattr(holdings_expectations, "expectations", lambda root: (tuple(entries[:2]), (1,)))
    monkeypatch.setattr(holdings_expectations, "_now", lambda: _NOW)
    history = _open(tmp_path)
    history.session_state["hp-expectations"] = True
    history.radio(key="hp-section").set_value("Financials").run()
    assert not _rows(history, "Operating change since forecast lock")
    next(w for w in history.selectbox if w.label == "Saved expectations").select("FICT · 2025-09-30").run()
    assert sorted(_rows(history, "Operating change since forecast lock")) == sorted(rows)
    assert _rows(history, title) == _rows(app, title)
    readings.append(replace(readings[-1], unit="USD", saved_at="2025-11-07T12:00:00Z"))
    assert not replay() and not _rows(app, title)
    readings.pop()
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not replay() and not _rows(app, title)


def test_failed_operating_conditions_use_the_same_forecast_and_visible_valuation_only(
        tmp_path, portfolio, results, review, monkeypatch):
    from datetime import date
    from decimal import Decimal
    from src import holdings_growth_review as growth, holdings_review_ui as ui
    from src.holdings_hurdle_store import OperatingHurdle
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_daily import _daily

    keys, entries = results
    tracked, checks = portfolio
    readings = _link_deposits(entries, monkeypatch)
    saved, inventories = review
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    plan = OperatingHurdle(*KEY, "a"*64, "b"*64, 3, 0., 15., 30., "2025-10-01T00:00:00+00:00",
                           revenue_m=100., margin_pct=9., shares_m=10.)
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, Decimal("1.6"), 5), (30, Decimal(".8"), 3)),
                                 ((15, Decimal(2), 6), (30, Decimal(1), 4)), dict(annual, price_date="2025-09-30"),
                                 dict(annual, price_date="2025-11-04"))

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(growth, "compare_saved_growth", lambda *a, **kw: (
        {KEY: plan}, {KEY: change}, {k: "No plan" for k in keys if k != KEY}))
    title = "Missed operating tests by forecast"
    app = _open(tmp_path)
    _show(app)
    assert not _rows(app, title)
    assert "Missed my operating test" not in _daily(app)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    app = _open(tmp_path)
    _show(app)
    table = _rows(app, title)
    assert len(table) == 2 and all("Target later revised" in str(r) and "−21 million USD" in str(r) for r in table)
    assert "Within range" in str(table[1]) and "Within range" not in str(table[0])
    assert _daily(app).count("Missed my operating test") == 1 and "Revenue within my range" in _daily(app)
    assert "Net income within my range" not in _daily(app) and "Checks coincide" not in _daily(app)
    assert any("Missed operating test · FICT · 8.58%" in c.value for c in app.caption)
    assert "2025-11-04" not in str(table)
    app.checkbox(key="hp-forecast-growth").check()
    _render(app)
    assert "2025-11-04" in str(_rows(app, title)) and "Saved before close" in str(_rows(app, title))
    plans = "Missed tests and plans below both EPS targets"
    assert not _rows(app, plans)
    app.checkbox(key="hp-forecast-operating").check()
    _render(app)
    overlaps = _rows(app, plans)
    assert len(overlaps) == 1 and overlaps[0].count("FICT") == 1
    assert all(s in overlaps[0] for s in ("2025-11-04", "2028-12-31", "30.00×", "Above → Below",
                                          "$111.112", "10.000%", "Saved before close"))
    assert any("Missed test and plan below both EPS targets · FICT · 8.58%" in c.value for c in app.caption)
    readings.append(replace(readings[-1], saved_at="2025-11-04T21:00:00Z"))
    _render(app)
    assert "Saved before close" not in str(_rows(app, title)) and "at or after close" in str(_rows(app, title))
    assert "Saved at or after close" in _rows(app, plans)[0]
    plan = replace(plan, margin_pct=9.96)
    change = replace(change, plan=plan)
    _render(app)
    assert not _rows(app, plans) and _rows(app, title)  # Near a target is not a shortfall.
    plan = replace(plan, margin_pct=0.)
    change = replace(change, plan=plan, updated=((15, Decimal(2), 4), (30, Decimal(1), 2)))
    _render(app)
    assert "—" in _rows(app, plans)[0] and "Below → Below" in _rows(app, plans)[0]
    assert "2025-11-04" not in str(_rows(app, title))
    entries[0] = replace(entries[0], low_usd="", high_usd="")
    app.checkbox(key="hp-forecast-ranges").check()
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert len(_rows(app, title)) == 1 and "2025-11-04" not in str(_rows(app, title))
    assert not _rows(app, plans)
    assert not any("Missed operating test · FICT · 8.58%" in c.value for c in app.caption)
    readings.append(replace(readings[-1], amount="-20", saved_at="2025-11-06T00:00:00Z"))
    _render(app)
    assert not _rows(app, title)
    readings.append(replace(readings[-1], amount="-30", unit="USD", saved_at="2025-11-07T00:00:00Z"))
    _render(app)
    assert not _rows(app, title)
    readings.pop()
    readings.pop()
    checks[KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert not _rows(app, title)


def test_daily_valuation_shortcut_uses_only_visible_later_comparisons_and_clears_on_price_hide(
        tmp_path, portfolio, results, review, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from src import holdings_growth_review as growth, holdings_review_ui as ui
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_daily import _daily

    keys, entries = results
    tracked, _ = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    saved, inventories = review
    reads = []
    first, second = keys[:2]
    entries[1] = replace(entries[1], low_usd="131")
    plan = SimpleNamespace(saved_at="2025-10-01T00:00:00+00:00")
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, 1, 5), (30, 1, 3)),
                                 ((15, 1, 6), (30, 1, 4)), dict(annual, price_date="2025-09-30"),
                                 dict(annual, price_date="2025-11-04"))

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    def comparison(*args, **kwargs):
        reads.append(True)
        return {second: plan}, {second: change}, {k: "No plan" for k in keys if k != second}

    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(growth, "compare_saved_growth", comparison)
    app = _open(tmp_path)
    cue = "Higher annual EPS growth required at both exit P/Es"
    assert not reads and cue not in _daily(app)
    assert _daily(app).index("<strong>FICT") < _daily(app).index("<strong>MOCK")
    app.button(key="hp-daily-growth").click().run()
    assert not app.exception and reads == [True] and app.checkbox(key="hp-forecast-growth").value
    assert _daily(app).count(cue) == 1 and "2025-11-04" in _daily(app)
    assert _daily(app).index("<strong>MOCK") < _daily(app).index("<strong>FICT")
    assert "Checks coincide" in _daily(app) and _rows(app, "Quarterly results and annual growth requirements")
    change.current["price_date"] = "2025-11-03"
    _render(app)
    assert any("verified close after SEC acceptance" in c.value for c in app.caption)
    assert cue not in _daily(app)
    assert "Checks coincide" not in _daily(app)
    change.current["price_date"] = "2025-11-04"
    change = replace(change, updated=((15, 1, 6), (30, 1, 3)))
    _render(app)
    assert cue not in _daily(app) and _rows(app, "Quarterly results and annual growth requirements")
    change = replace(change, updated=((15, 1, 6), (30, 1, 4)))
    _render(app)
    assert cue in _daily(app)
    reads.clear()
    app.button(key="hp-daily-results-" + first[1]).click().run()
    assert app.checkbox(key="hp-post-business-first").value and not reads and cue not in _daily(app)
    assert not any(b.key == "hp-daily-growth" for b in app.button)


def test_daily_decline_can_recheck_a_pre_filing_plan_without_creating_a_forecast(
        tmp_path, portfolio, review, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from src import holdings_growth_review as growth, holdings_review_ui as ui
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_daily import _daily
    from test_holdings_post_earnings import _checked_decline

    tracked, checks = portfolio
    initial = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, initial.positions, project_root=tmp_path, as_of=initial.as_of)
    _checked_decline(portfolio, review)
    saved, inventories = review
    reads = []
    plan = SimpleNamespace(saved_at="2025-10-01T00:00:00Z")
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, 1, 5), (30, 1, 3)),
                                 ((15, 1, 6), (30, 1, 4)), dict(annual, price_date="2025-09-30"),
                                 dict(annual, price_date="2025-11-04"))

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    def compare(*args, **kwargs):
        reads.append(True)
        return {KEY: plan}, {KEY: change}, {p.identity: "No plan" for p in profile.positions if p.identity != KEY}

    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(growth, "compare_saved_growth", compare)
    title = "Quarterly results and annual growth requirements"
    cue = "Higher annual EPS growth required at both exit P/Es"
    app = _open(tmp_path)
    assert not reads and cue not in _daily(app)
    assert "Revenue −13.33% YoY" in _daily(app)
    app.button(key="hp-daily-growth").click().run()
    row, = _rows(app, title)
    assert row[:2] == ["FICT", "2025-09-30"]
    assert all(t in row[2] for t in ("No forecast", "Revenue −13.33%", "Margin −6.00 pp"))
    assert reads == [True] and row[-1] == "Higher at both P/Es"
    assert cue in _daily(app) and "Checks coincide" in _daily(app)
    assert "below estimate" not in _daily(app) and not _rows(app)
    assert any("Lower revenue or margin without a forecast" in c.value and "8.58%" in c.value for c in app.caption)
    assert any("10-Q" in b.label and "000000123425000003" in b.proto.url for b in app.get("link_button"))
    plan.saved_at = "2025-11-03T22:11:00Z"
    _render(app)
    assert not _rows(app, title) and cue not in _daily(app)
    plan.saved_at = "2025-10-01T00:00:00Z"
    change.current["price_date"] = "2025-11-03"
    _render(app)
    assert not _rows(app, title) and "Checks coincide" not in _daily(app)
    change.current["price_date"] = "2025-11-04"
    _render(app)
    assert cue in _daily(app)
    reads.clear()
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert not reads and not _rows(app, title) and cue not in _daily(app)
    app.checkbox(key="hp-post-business-first").uncheck()
    checks[KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert not _rows(app, title) and cue not in _daily(app)
    assert not any(b.key == "hp-daily-growth" for b in app.button)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


@pytest.fixture
def linked_results(tmp_path, portfolio, results, monkeypatch):
    from datetime import date

    from src import holdings_hypothesis_store as store, holdings_review_ui as ui
    from src.holdings_drivers import _displayed_evidence
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_drivers import _summary

    keys, entries = results
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    summaries = {k: _summary("Data center orders rose.") for k in keys}
    for summary in summaries.values():
        summary["facts"] = [(date(2025, 1, 15), text, url) for _, text, url in summary["facts"]]
    release = summaries[KEY]
    release.update(end=date(2025, 9, 30), released=date(2025, 10, 31), accession="0000001234-25-000003")
    release["history"] = [dict(release["history"][-1], end=release["end"])]
    monkeypatch.setattr(ui, "load_disclosures", lambda *a, **kw: (summaries, ()))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, keys, summaries)
    groups = []
    for members, event, stamp in [((0, 1), "Demand", "2025-03-01T20:00:00Z"),
                                  ((1, 3), "Costs", "2025-11-03T22:11:00Z")]:
        links = tuple(store.HypothesisLink(*keys[i], "A private role", "Check orders.", evidence[keys[i]])
                      for i in members)
        groups.append(store.Hypothesis(question, event, links, stamp))
    monkeypatch.setattr(store, "load_hypotheses", lambda *a: (tuple(groups), (1,)))
    return profile, summaries, groups


def test_portfolio_forecast_baseline_requires_a_comparable_filing_before_each_lock(
        tmp_path, results, review, linked_results, monkeypatch):
    from src import holdings_review_ui
    from src.holdings_expectations import prior_year_estimate_basis
    from src.online_research_context_store import _digest, _validate_snapshot
    from test_holdings_fundamentals import FICT

    _, entries = results
    saved, inventories = review
    retained = []

    def research(*args, history=None, **kwargs):
        if history is not None:
            history[KEY] = [saved[KEY], *retained]
        return saved, inventories, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    app = _open(tmp_path)
    _show(app)
    label = "Forecast accuracy versus prior-year filings"
    assert not _rows(app, label)
    app.checkbox(key="hp-forecast-prior-year").check()
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    rows = _rows(app, label)
    assert len(rows) == 3 and {r[0] for r in rows} == {"FICT", "SAMP"}
    assert any(r[:2] == ["FICT", "Revenue"] and r[-4:] == ["$100.00", "$140.00", "$130.00", "+$20.00"]
               for r in rows)
    assert any(r[1] == "Net income" and r[-1] == "+$1.00" for r in rows)
    assert any("3 of 4" in c.value and "year-ago" in c.value for c in app.caption)
    direction = "Right direction, larger error than a flat year"
    assert not _rows(app, direction)
    entries[1] = replace(entries[1], usd="164", high_usd="165", review_when="Below", review_usd="130",
                         reason="Contract expansion <b>.", alternative="Slower rollouts.")
    _render(app)
    assert _rows(app, direction) == [["FICT", "Revenue", ENTRY.end, "+$64.00", "+$30.00", "$132.00",
                                      "$4.00", "Inside", "Not met"]]
    next(s for s in app.selectbox if s.label == "Revisit the expected change").select_index(0)
    _render(app)
    assert any("Original assumption · Contract expansion <b>." in t.value and "Slower rollouts." in t.value
               for t in app.text)
    assert not any("Contract expansion" in m.value for m in app.markdown)
    assert len([b for b in app.get("link_button") if b.label.startswith("Year-ago baseline · FICT")]) == 1
    prior = prior_year_estimate_basis(FICT, [entries[0]], saved[KEY], inventories[KEY], _NOW)
    entries[0] = replace(entries[0], saved_at=prior.accepted_at.isoformat())
    _render(app)
    assert [r[1] for r in _rows(app, label)] == ["Revenue", "Revenue"]
    picker = next(w for w in app.multiselect if w.label == "Focus on a shared business assumption")
    picker.set_value([g.saved_at for g in linked_results[2]])
    _render(app)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
    _render(app)
    assert [r[0] for r in _rows(app, label)] == ["FICT"]
    context = deepcopy(saved[KEY]["context"])
    previous = next(p for p in context["business_trend"]["periods"] if p["period_end"] == "2024-09-30")
    previous["fields"]["revenue"]["value"] = 99
    correction = _snapshot(context)
    correction["saved_at"] = correction["observed_at"]
    correction.pop("snapshot_sha256")
    correction["snapshot_sha256"] = _digest(correction)
    _validate_snapshot(correction)
    retained.append(correction)
    _render(app)
    assert not _rows(app, label) and not _rows(app)
    next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
    _render(app)
    assert not _rows(app, label) and _rows(app)
    assert not _rows(app, direction) and not any(s.label == "Revisit the expected change" for s in app.selectbox)
    assert not any("Original assumption · Contract expansion" in t.value for t in app.text)
    assert any("My assumption · Contract expansion" in t.value for t in app.text)
    assert any("0 of 3" in c.value and "year-ago" in c.value for c in app.caption)


def test_portfolio_lesson_revisions_count_each_figure_once_and_refresh_the_review(
        tmp_path, results, linked_results, monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace
    from src import holdings_expectations as forecasts

    keys, entries = results
    groups = linked_results[2]
    for i, initial in enumerate(("0", "", "144", "150")):
        entries[i] = replace(entries[i], before_lesson_usd=initial, lesson_ref=str(i) * 64,
                             lesson_change=f"Private revision {i}.")
    entries[1] = replace(entries[1], review_when="Below", review_usd="131")
    missing = set()
    inspected = []

    def verify(row, issuer, active, snapshot, inventory, cutoff, root):
        inspected.append(row)
        assert row in active and snapshot and inventory and root == tmp_path
        assert (issuer.ticker, issuer.sec_cik) == (row.ticker, row.sec_cik)
        if row.ticker in missing:
            return None
        prior = replace(row, start="2024-07-16" if row.ticker == "SAMP" else "2024-07-01",
                        end="2024-09-30", saved_at="2024-06-29T08:00:00Z",
                        lesson_change="", lesson_ref="", before_lesson_usd="", review_when="", review_usd="")
        lesson = SimpleNamespace(learning=f"Earlier {row.ticker} test <b>.", reviewed_at="2024-11-01T10:00:00Z")
        return forecasts.MatchedEstimate(prior, Decimal("30")), lesson, f"https://example.org/{row.ticker}/earlier"

    monkeypatch.setattr(forecasts, "_lesson_at_lock", verify)
    app = _open(tmp_path)
    _show(app)
    title = "Forecast revisions across holdings"
    assert not inspected and not _rows(app, title)
    app.checkbox(key="hp-post-business-first").check()
    app.checkbox(key="hp-forecast-lessons").check()
    _render(app)
    rows = _rows(app, title)
    assert len(rows) == 3 and len(inspected) == 4
    conditions = "Review conditions after verified lessons"
    assert _rows(app, conditions) == [
        ["FICT", "Revenue", "2024-09-30", "No rule", "$30.00 · Below · No rule",
         ENTRY.end, "Below $131.00", "Added · No rule → Met", "$130.00 · Inside · Met"]]
    assert rows[0][:2] == ["FICT", "Net income"] and rows[0][-4:] == ["$0.00", "$10.00", "$13.00", "+$10.00"]
    assert rows[1][0] == "MOCK" and rows[1][-1] == "$0.00"
    assert rows[2][0] == "SAMP" and rows[2][-1] == "+$20.00"
    assert any("3 of 4" in c.value and "1 missing earlier amount" in c.value for c in app.caption)
    assert any("2 closer" in c.value and "1 tied" in c.value and "0 farther" in c.value for c in app.caption)
    assert not any("Private revision 2" in t.value for t in app.text)
    assert any("Too low again" in c.value and "Closer but still too low · 1" in c.value for c in app.caption)
    assert any("Too high again" in c.value and "Closer but still too high · 0" in c.value for c in app.caption)

    def revisit():
        return next(s for s in app.selectbox if s.label == "Revisit a lesson and revision")

    assert "Different length" in rows[2]
    assert revisit().value is None and not any("Earlier MOCK test" in t.value for t in app.text)
    revisit().select_index(1)
    _render(app)
    assert any("Earlier MOCK test <b>." in t.value for t in app.text)
    assert any("Private revision 2" in t.value for t in app.text)
    assert not any("Earlier MOCK test" in t.value for t in app.markdown)
    assert any("Locked only" in text for text in _rows(app, title)[1])
    app.checkbox(key="hp-forecast-prior-year").check()
    _render(app)
    assert any("2 of 2" in c.value and "closer than both" in c.value for c in app.caption)
    entries[0] = replace(entries[0], usd="8", low_usd="7")
    _render(app)
    assert any("1 of 2" in c.value and "closer than both" in c.value for c in app.caption)
    assert any("FICT · Net income" in c.value and "year-ago figure was closer" in c.value for c in app.caption)
    picker = next(w for w in app.multiselect if w.label == "Focus on a shared business assumption")
    picker.set_value([g.saved_at for g in groups])
    _render(app)
    assert not _rows(app, title)

    def confirm():
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    assert [r[0] for r in confirm()] == ["FICT", "MOCK"]
    assert revisit().value is None
    assert _rows(app, conditions)
    entries[1] = replace(entries[1], review_usd="130")
    _render(app)
    assert not _rows(app, conditions) and confirm()
    assert _rows(app, conditions)[0][-1] == "$130.00 · Inside · Not met"
    assert not any("SAMP" in b.label for b in app.get("link_button") if "Earlier lesson" in b.label)
    missing.add("MOCK")
    _render(app)
    assert not _rows(app, title)
    assert [r[0] for r in confirm()] == ["FICT"]
    assert len(revisit().options) == 1 and not any("Private revision 2" in t.value for t in app.text)
    assert any("1 unverified" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    assert not confirm() and not any(c.key == "hp-forecast-lessons" for c in app.checkbox)
    assert not _rows(app, conditions)


def test_lesson_revision_compares_one_crossed_guidance_bound_at_lock(tmp_path, results, linked_results, monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace
    from src import holdings_expectations as forecasts, holdings_guidance
    from test_holdings_guidance import _guide

    _, entries = results
    for i, initial in enumerate(("12", "110", "144", "155")):
        entries[i] = replace(entries[i], before_lesson_usd=initial, lesson_ref=str(i) * 64,
                             lesson_change=f"Rechecked revision {i}.")

    def lesson(row, *args):
        prior = replace(row, start="2024-07-01", end="2024-09-30", saved_at="2024-06-29T08:00:00Z",
                        lesson_change="", lesson_ref="", before_lesson_usd="")
        note = SimpleNamespace(learning="Check the range.", reviewed_at="2024-11-01T10:00:00Z")
        return forecasts.MatchedEstimate(prior, Decimal("30")), note, "https://example.org/earlier"

    def guide(entry, low, high, day):
        return replace(_guide(), ticker=entry.ticker, sec_cik=entry.sec_cik, start=entry.start, end=entry.end,
                       low=low, high=high, withdrawn=not low, published=f"2025-06-{day}",
                       saved_at=f"2025-06-{day}T12:00:00Z")

    history = [guide(entries[1], "110", "130", 20), guide(entries[2], "148", "150", 21),
               guide(entries[3], "125", "135", 22), guide(entries[3], "", "", 23)]
    monkeypatch.setattr(forecasts, "_lesson_at_lock", lesson)
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (tuple(history), (1,)))
    app = _open(tmp_path)
    _show(app)
    app.checkbox(key="hp-forecast-lessons").check()
    _render(app)

    def summary():
        return [c.value for c in app.caption if "guidance after a lesson" in c.value]

    def picker():
        return next(w for w in app.selectbox if w.label == "Revisit a lesson and revision")

    assert not summary()
    app.checkbox(key="hp-forecast-guidance").check()
    _render(app)
    assert set(summary()) == {"Moved outside guidance after a lesson · 0 of 1 closer than both the earlier amount "
                              "and the crossed boundary · FICT",
                              "Moved inside guidance after a lesson · 0 of 1 closer than both the earlier amount "
                              "and the crossed boundary · MOCK"}
    picker().select_index(1)
    _render(app)
    outside = "Crossed $130.00 · Absolute errors · Recalled $20.00 · At boundary $0.00 · Locked $10.00"
    assert any(outside in c.value for c in app.caption)
    # Guidance recorded at lock cannot replace the earlier version. Later changes cannot rescore the revision.
    history.append(replace(guide(entries[1], "135", "145", 26), saved_at=entries[1].saved_at))
    holdings_guidance._validate(history)
    _render(app)
    assert any(outside in c.value for c in app.caption)
    picker().select_index(2)
    _render(app)
    assert any("Crossed $148.00 · Absolute errors · Recalled $3.00 · At boundary $1.00 · Locked $3.00"
               in c.value for c in app.caption)
    # A move across both endpoints has no single boundary. The other revision now beats both references.
    entries[1] = replace(entries[1], before_lesson_usd="109")
    entries[2] = replace(entries[2], usd="147", low_usd="146")
    history[1] = guide(entries[2], "146", "150", 21)
    _render(app)
    assert picker().value is None and len(summary()) == 1 and "1 of 1 closer" in summary()[0]
    assert any("Below to above guidance · 0 of 1" in c.value for c in app.caption)
    picker().select_index(1)
    _render(app)
    assert any("Recalled $21.00 · Lower bound $20.00 · Upper bound $0.00 · Locked $10.00" in c.value
               and "upper bound was closer" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-guidance").uncheck()
    _render(app)
    assert not summary() and _rows(app, "Forecast revisions across holdings")
    assert not any("Below to above guidance" in c.value or "upper bound was closer" in c.value for c in app.caption)


def test_linked_misses_use_comparable_figures_and_count_rule_outcomes_without_hidden_double_counts(
        tmp_path, portfolio, results, linked_results):
    from src.holdings_profile import load_position_profile

    profile, _, groups = linked_results
    keys, entries = results
    tracked, checks = portfolio
    # Two assumptions include the same two companies. MOCK's fiscal window differs.
    extra = groups[1].links[1]
    groups[0] = replace(groups[0], links=(*groups[0].links, extra))
    groups[1] = replace(groups[1], links=(groups[0].links[0], extra), saved_at="2025-04-01T00:00:00Z")
    entries[1] = replace(entries[1], reason="Private renewals case.", alternative="Prices rose.",
                         review_when="Below", review_usd="130")
    entries[4] = replace(entries[4], basis="Revenues", usd="135", low_usd="132", high_usd="139",
                         review_when="Below", review_usd="131", reason="Private order case.")
    title = "Shared forecast misses"
    app = _open(tmp_path)
    _show(app)
    assert not _rows(app, title)
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    _render(app)

    def confirm():
        assert not _rows(app, title)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    fields = [ENTRY.start, ENTRY.end, "Revenue", "Before", "Below", "2 of 2", "TEST", "FICT", "—"]
    assert confirm() == [[name, *fields, "51.42%"] for name in ("Demand", "Costs")]
    assert any("2 distinct holdings" in c.value and "51.42%" in c.value for c in app.caption)
    assert not any("Private order case" in t.value for t in app.text if "Disproof" in t.value)
    next(w for w in app.selectbox if w.label == "Revisit a shared forecast miss").select_index(0)
    _render(app)
    assert any("Private order case." in t.value and "Check orders." in t.value for t in app.text)
    assert any("Prices rose." in t.value and "condition not met" in t.value for t in app.text)
    assert len([b for b in app.get("link_button") if "Shared miss" in b.label]) == 2
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    assert not confirm()  # FICT landed exactly on the lower bound.
    entries[1] = replace(entries[1], low_usd="130.01", review_when="", review_usd="")
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert confirm() == [[name, *fields[:-2], "—", "FICT"] for name in ("Demand", "Costs")]
    checks[keys[3]]["filing_comparison_incomplete"] = True
    _render(app)
    assert not confirm()
    assert not any(b.label.startswith("Shared miss") for b in app.get("link_button"))
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_shared_operating_misses_count_checked_passes_and_hold_missing_readings_apart(linked_results):
    from decimal import Decimal
    from types import SimpleNamespace
    from src.holdings_estimate_exposure import _gaps, _shared_operating_misses
    from src.holdings_expectations import MatchedEstimate

    _, _, groups = linked_results
    group = replace(groups[0], links=(*groups[0].links, groups[1].links[1]))
    entries = [replace(ENTRY, ticker=link.ticker, sec_cik=link.sec_cik, measure_ref="a" * 64,
                       measure_rule="range", reason="Volume stayed stable.") for link in group.links]
    results = {e: SimpleNamespace(met=False) for e in entries[:2]}

    def check(selected=group):
        comparisons = {link.identity: _gaps([MatchedEstimate(entry, Decimal("10"))], False)
                       for link, entry in zip(selected.links, entries, strict=True)}
        return list(_shared_operating_misses([selected], comparisons, results))

    (_, _, misses, passed, pending), = check()
    assert list(misses) == list(group.links[:2]) and not passed and pending == ["TEST"]
    results[entries[2]] = SimpleNamespace(met=None)
    assert check()[0][-2:] == ([], ["TEST"])
    results[entries[2]] = SimpleNamespace(met=True)
    assert check()[0][-2:] == (["TEST"], [])
    entries[2] = replace(entries[2], measure_rule="", measure_ref="")
    assert check()[0][-2:] == ([], [])
    assert not check(replace(group, saved_at=ENTRY.saved_at))
    entries[0] = replace(entries[0], saved_at="2025-07-02T12:00:00Z")
    results[entries[0]] = SimpleNamespace(met=False)
    assert not check()


def _linked_operating_examples(results, linked_results, monkeypatch):
    from src import holdings_operating_test
    from src.holdings_measure_guidance import measure_reference
    from test_holdings_business_store import READING, _outlook

    _, _, groups = linked_results
    keys, entries = results
    pair = (groups[0].links[0], groups[1].links[1])
    groups[0] = replace(groups[0], links=pair)
    groups[1] = replace(groups[1], links=pair, saved_at="2025-04-01T00:00:00Z")
    target = replace(_outlook(), start=ENTRY.start, end=ENTRY.end, published="2025-06-25",
                     saved_at="2025-06-26T10:00:00Z", source="https://example.org/initial")
    lower = replace(target, low="-22", published="2025-08-01", saved_at="2025-08-02T10:00:00Z",
                    source="https://example.org/lowered", excerpt="Updated minimum of minus 22.")
    costs = dict(ticker=keys[3][0], sec_cik=keys[3][1], metric="Churn", definition="Share of customers lost.",
                 unit="Percent")
    ceiling = replace(target, **costs, low="0", high="5", excerpt="Churn up to five percent.")
    first = replace(READING, start=ENTRY.start, end=ENTRY.end, published="2025-11-03", amount="-21",
                    saved_at="2025-11-04T10:00:00Z", excerpt="Net deposits of minus 21.")
    second = replace(first, **costs, amount="5.01", excerpt="Churn of 5.01%.", saved_at="2025-11-04T11:00:00Z")
    readings = [first, second]
    monkeypatch.setattr(holdings_operating_test, "operating_evidence",
                        lambda *a, **kw: ((target, ceiling, lower), readings))
    entries[1] = replace(entries[1], measure_ref=measure_reference(target), measure_rule="floor",
                         reason="Deposits hold up.")
    entries[4] = replace(entries[4], basis="Revenues", usd="135", low_usd="132", high_usd="139",
                         measure_ref=measure_reference(ceiling), measure_rule="ceiling", reason="Customers renew.")
    return readings, target, lower


def test_shared_operating_misses_expose_in_range_results_once_and_recheck_corrected_evidence(
        tmp_path, results, linked_results, portfolio, monkeypatch):
    from src.holdings_profile import load_position_profile

    profile, _, groups = linked_results
    keys, _ = results
    readings, target, lower = _linked_operating_examples(results, linked_results, monkeypatch)
    first, second = readings
    title = "Operating misses under a shared assumption"
    app = _open(tmp_path)
    _show(app)
    assert not _rows(app, title)
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    _render(app)

    def confirm():
        assert not _rows(app, title)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    fields = [ENTRY.start, ENTRY.end, "Revenue", "Before", "2 of 2", "FICT, TEST", "FICT", "FICT", "—"]
    assert confirm() == [[name, *fields, "51.42%"] for name in ("Demand", "Costs")]
    assert any("2 distinct holdings missed" in c.value and "51.42%" in c.value for c in app.caption)
    next(w for w in app.selectbox if w.label == "Inspect linked operating misses").select_index(0)
    _render(app)
    assert any("Churn" in t.value and "at most 5%" in t.value and "5.01%" in t.value for t in app.text)
    assert any("Deposits hold up." in t.value and "at least −22 million USD" in t.value for t in app.text)
    assert any("My estimate · $140.00" in t.value and "My range · USD 130 to 144" in t.value for t in app.text)
    assert {lower.source, first.source, target.source} <= {b.proto.url for b in app.get("link_button")}
    assert len([b for b in app.get("link_button") if b.label.startswith("Operating miss filing")]) == 2
    app.checkbox(key="hp-forecast-ranges").check()
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    assert confirm() == [[name, *fields] for name in ("Demand", "Costs")]
    readings.append(replace(second, amount="5", saved_at="2025-11-05T10:00:00Z"))
    _render(app)
    assert not confirm()
    readings.pop()
    portfolio[1][keys[3]]["filing_comparison_incomplete"] = True
    _render(app)
    assert not confirm()
    assert not any(b.label.startswith("Operating miss filing") for b in app.get("link_button"))
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == profile


@pytest.fixture
def candidate_tests(tmp_path, portfolio, results, linked_results, monkeypatch):
    from src import holdings_hypothesis_ui, holdings_review_ui
    from src.holdings_profile import save_positions
    from test_holdings_fundamentals import _context
    from test_holdings_post_earnings import _after_close
    from test_holdings_review_ui import _section
    from test_holdings_watchlist_fit import _open_shortlist, _research

    tracked, checks = portfolio
    original, summaries, groups = linked_results
    keys, _ = results
    readings, _, _ = _linked_operating_examples(results, linked_results, monkeypatch)
    groups.pop()
    monkeypatch.setattr(holdings_hypothesis_ui, "load_hypotheses", lambda *a: (tuple(groups), (1,)))
    sheet = save_positions("local", tracked, tuple(p for p in original.positions if p.identity != keys[2]),
                           project_root=tmp_path, as_of=original.as_of)

    def quarter(facts, filings):
        _after_close(facts, filings)
        filings[:] = [f for f in filings if f["reportDate"] <= ENTRY.end]

    stamp = checks[KEY]["filing_success_at"]
    records = {key: _research(key, _context(quarter), stamp) for key in (keys[0], keys[2], keys[3])}
    checks[keys[2]]["closes"] = []

    def load(warn, issuers, scope, *, history=None):
        wanted = {(c.ticker, c.sec_cik) for c in issuers}
        return ({k: s for k, (s, _) in records.items() if k in wanted},
                {k: i for k, (_, i) in records.items() if k in wanted}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", load)
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    next(w for w in app.selectbox if w.label == "Unheld company to compare").select(keys[2])
    _open_shortlist(app)
    assert len(_rows(app, "Watchlist business changes")) == 3
    return app, readings, records, sheet


def test_candidate_checks_linked_operating_misses_without_prices_and_excludes_stale_or_later_periods(
        tmp_path, candidate_tests, results, portfolio, linked_results):
    from src.holdings_profile import load_position_profile
    from test_holdings_fundamentals import _context
    from test_holdings_watchlist_fit import _open_shortlist, _research

    app, readings, records, sheet = candidate_tests
    keys, _ = results
    _, summaries, groups = linked_results
    original = tuple(groups)
    title = "Operating tests behind the candidate comparison"
    assert not _rows(app, title)
    next(c for c in app.checkbox if c.label == "Check operating tests behind this assumption").check()
    _open_shortlist(app)

    def review():
        assert not _rows(app, title)
        next(c for c in app.checkbox if c.label.endswith("before comparing SAMP")).check()
        _open_shortlist(app)
        return _rows(app, title)

    first = ["FICT", ENTRY.end, "Revenue", "Net deposits", "at least −20 million USD", "−21 million USD",
             "Missed", "Within", "Met"]
    second = ["TEST", ENTRY.end, "Revenue", "Churn", "at most 5%", "5.01%", "Missed", "Below", "—"]
    assert review() == [first, second]
    assert any("FICT, TEST" in c.value and "missed" in c.value and "SAMP" in c.value for c in app.caption)
    assert any("FICT" in c.value and "inside" in c.value for c in app.caption)
    assert {readings[0].source, "https://example.org/lowered"} <= {b.proto.url for b in app.get("link_button")}
    readings.append(replace(readings[-1], amount="5", saved_at="2025-11-05T10:00:00Z"))
    _open_shortlist(app)
    assert review() == [first, [*second[:5], "5%", "Met", "Below", "—"]]
    assert not any("FICT, TEST" in c.value and "missed" in c.value for c in app.caption)
    portfolio[1][keys[3]]["filing_comparison_incomplete"] = True
    _open_shortlist(app)
    assert review() == [first]
    assert any("1 of 2" in c.value and "linked holdings" in c.value for c in app.caption)
    records[KEY] = _research(KEY, _context(), portfolio[1][KEY]["filing_success_at"])
    _open_shortlist(app)
    assert not _rows(app, title) and not any(c.label.endswith("before comparing SAMP") for c in app.checkbox)
    assert _rows(app, "Watchlist business changes")
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == sheet and tuple(groups) == original
    summaries.pop(KEY)
    _open_shortlist(app)
    assert not app.exception and not any("behind this assumption" in c.label for c in app.checkbox)


def test_candidate_skips_late_links_and_clears_operating_review_when_company_only(candidate_tests, results):
    from test_holdings_watchlist_fit import _open_shortlist

    app, readings, _, _ = candidate_tests
    _, entries = results
    entries[1] = replace(entries[1], saved_at="2025-03-01T20:00:00Z")
    readings.append(replace(readings[-1], definition="Other customers.", saved_at="2025-11-06T10:00:00Z"))
    next(c for c in app.checkbox if c.label == "Check operating tests behind this assumption").check()
    _open_shortlist(app)
    next(c for c in app.checkbox if c.label.endswith("before comparing SAMP")).check()
    _open_shortlist(app)
    assert not _rows(app, "Operating tests behind the candidate comparison")
    assert any("TEST · Revenue · Basis changed" in c.value for c in app.caption)
    assert any("0 of 2 linked holdings" in c.value for c in app.caption)
    next(s for s in app.selectbox if s.label == "Saved assumption to test").select_index(1)
    _open_shortlist(app)
    assert not any("behind this assumption" in c.label or "before comparing SAMP" in c.label for c in app.checkbox)
    assert len(_rows(app, "Watchlist business changes")) == 1


def test_candidate_mix_keeps_the_possible_link_separate_from_missed_test_weights(candidate_tests, portfolio, results):
    from test_holdings_review_ui import _DAYS
    from test_holdings_watchlist_fit import _open_shortlist

    app, readings, _, _ = candidate_tests
    keys, _ = results
    for key, price in zip(keys, (100, 100, 10, 50), strict=True):
        closes = [(d, price) for d in _DAYS]
        if key == keys[2]:
            closes[-1] = _DAYS[-1], 20
        portfolio[1][key].update(closes=closes, close=closes[-1][1])
    title = "Operating tests at the final mix weights"

    def render():
        _open_shortlist(app)
        return _rows(app, title)

    def check(label):
        next(w for w in app.checkbox if w.label.startswith(label)).check()
        return render()

    assert not check("Check operating tests behind this assumption")
    assert not check("I reviewed the existing holdings")
    assert not check("Compare on portfolio down days")
    next(w for w in app.number_input if w.label.startswith("Hypothetical opening weight")).set_value(20.)
    assert not render()
    approval = "I reviewed these links and excerpts"
    rows = check(approval)
    # The candidate doubled. The closing weight of the proposed link is now a third, not the opening fifth.
    assert rows == [
        ["Miss inside financial range", "FICT", "20.00%", "13.33%", "−6.67 pp"],
        ["Other miss", "TEST", "40.00%", "26.67%", "−13.33 pp"],
        ["Possible new link", "SAMP", "—", "33.33%", "+33.33 pp"]]
    assert any("60.00%" in c.value and "40.00%" in c.value and "missed" in c.value for c in app.caption)
    assert "MOCK" not in str(rows)
    timing = "When the current operating miss evidence arrived"
    assert [row[-1] for row in _rows(app, timing)] == ["Before first close", "Before first close"]
    readings.append(replace(readings[-1], source="https://example.org/correction", saved_at="2026-12-15T21:00:00Z"))
    assert not render() and not _rows(app, timing)
    assert check("I reviewed the existing holdings") == rows
    assert _rows(app, timing)[1][-2:] == ["2026-12-15 21:00:00", "At or after final close"]
    assert any("before the final close" in c.value and "20.00%" in c.value and "13.33%" in c.value
               for c in app.caption)
    readings.append(replace(readings[-1], amount="5", saved_at="2026-12-15T21:20:00Z"))
    assert not render()
    assert check("I reviewed the existing holdings") == [
        rows[0], ["Tests met", *rows[1][1:]], rows[-1]]
    assert len(_rows(app, timing)) == 1
    next(w for w in app.number_input if w.label.startswith("Hypothetical opening weight")).set_value(50.)
    assert not render()
    assert check(approval)[-1][3] == "66.67%"
    portfolio[1][keys[1]]["closes"] = []
    assert not render() and _rows(app, "Operating tests behind the candidate comparison")


def test_candidate_miss_timing_uses_both_inputs_and_excludes_ties_at_early_closes():
    from datetime import datetime
    from src.holdings_watchlist_scenario import _miss_timing

    def date_time(stamp):
        return datetime.fromisoformat(stamp + "+00:00")

    early, late = "2026-11-03", "2026-11-27"
    prior = date_time(early + "T20:59:59")
    opening = date_time(early + "T21:00:00")
    closing = date_time(late + "T18:00:00")
    other = ("MOCK", "0000005678")
    inputs = [(KEY, "Revenue", prior, prior), (KEY, "Net income", prior, closing),
              (other, "Revenue", closing, prior), (other, "Net income", prior, opening)]
    rows, by_close = _miss_timing(early, late, inputs)
    assert [r[-1] for r in rows] == ["Before first close", "At or after final close",
                                    "At or after final close", "During window"]
    assert by_close == {KEY, other}
    assert _miss_timing(early, late, inputs[:-1])[1] == {KEY}
    assert not _miss_timing(early, late, inputs[1:3])[1]


def test_candidate_miss_groups_count_each_issuer_once_and_keep_unchecked_names_apart():
    from decimal import Decimal
    from types import SimpleNamespace
    from src.holdings_expectations import MatchedEstimate
    from src.holdings_watchlist_fit import _test_groups

    keys = (KEY, ("MOCK", "0000005678"), ("SAMP", "0000007755"), ("TEST", "0000008755"))
    inside = MatchedEstimate(replace(ENTRY, low_usd="8", high_usd="11"), Decimal("11"))
    outside = MatchedEstimate(replace(ENTRY, basis="Revenues"), Decimal("12"))
    passed, failed = SimpleNamespace(met=True), SimpleNamespace(met=False)
    selected = [(keys[0], outside, failed), (keys[0], inside, failed), (keys[0], inside, failed),
                (keys[1], inside, passed), (keys[1], outside, None), (keys[2], inside, passed)]
    expected = {"Miss inside financial range": [keys[0]], "Unresolved": [keys[1]], "Tests met": [keys[2]],
                "No qualifying test": [keys[3]]}
    assert _test_groups(keys, selected) == expected
    assert _test_groups(keys, selected[::-1]) == expected


def test_linked_repeats_use_each_verified_lesson_and_date_the_link_against_both_locks(
        tmp_path, results, linked_results, monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace
    from src import holdings_expectations as forecasts

    keys, entries = results
    _, _, groups = linked_results
    pair = groups[0].links[0], groups[1].links[1]
    groups[0] = replace(groups[0], links=pair, saved_at="2024-05-01T00:00:00Z")
    groups[1] = replace(groups[1], links=pair, saved_at="2024-06-29T08:00:00Z")
    entries[1] = replace(entries[1], lesson_ref="a" * 64, lesson_change="Checked orders <again>.")
    entries[4] = replace(entries[4], basis="Revenues", usd="135", before_lesson_usd="135.00",
                         lesson_ref="b" * 64, lesson_change="Kept pricing.")
    held = set()

    def verify(row, *args):
        if row.ticker in held:
            return None
        earlier = replace(row, start="2024-07-01", end="2024-09-30", saved_at="2024-06-29T08:00:00Z",
                          lesson_change="", lesson_ref="", before_lesson_usd="")
        note = SimpleNamespace(learning=f"Review {row.ticker} volumes.", reviewed_at="2024-11-01T10:00:00Z")
        return forecasts.MatchedEstimate(earlier, Decimal("120")), note, f"https://example.org/{row.ticker}/prior"

    monkeypatch.setattr(forecasts, "_lesson_at_lock", verify)
    app = _open(tmp_path)
    _show(app)
    title = "Repeated misses across linked holdings"
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    _render(app)

    def confirm():
        assert not _rows(app, title)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    assert not confirm()
    app.checkbox(key="hp-forecast-lessons").check()
    _render(app)
    fields = [ENTRY.start, ENTRY.end, "Revenue", "Before", "Too high", "2 of 2",
              "FICT · 2024-09-30, TEST · 2024-09-30"]
    assert confirm() == [["Demand", *fields, "FICT, TEST", "51.42%"], ["Costs", *fields, "—", "51.42%"]]
    assert any("2 distinct holdings repeated" in c.value and "51.42%" in c.value for c in app.caption)
    assert not any("Review FICT volumes." in t.value for t in app.text)
    next(w for w in app.selectbox if w.label == "Revisit a shared forecast miss").select_index(0)
    _render(app)
    assert any("Checked orders <again>." in t.value and "Review FICT volumes." in t.value for t in app.text)
    assert len([b for b in app.get("link_button") if b.label.startswith("Shared miss lesson")]) == 2
    held.add(keys[3][0])
    _render(app)
    assert not confirm() and _rows(app, "Shared forecast misses")
    assert not any("Review FICT volumes." in t.value for t in app.text)
    assert not any(b.label.startswith("Shared miss lesson") for b in app.get("link_button"))


def test_lesson_directions_require_comparable_locks_and_distinguish_exact_hits():
    from decimal import Decimal
    from src.holdings_expectations import MatchedEstimate, lesson_directions

    current = MatchedEstimate(ENTRY, Decimal("13"))
    old = replace(ENTRY, start="2025-01-01", end="2025-03-31", saved_at="2024-11-30T12:00:00Z")

    def compare(entry):
        return lesson_directions(MatchedEstimate(entry, Decimal("10")), current)

    assert compare(old) == ("Matched", "Too low")
    assert compare(replace(old, usd="9")) == ("Too low", "Too low")
    assert compare(replace(old, usd="11")) == ("Too high", "Too low")
    assert not compare(replace(old, start="2025-01-18"))
    assert not compare(replace(old, saved_at="2025-01-01T00:00:00Z"))
    assert not compare(replace(old, basis="ProfitLoss"))
    assert not compare(replace(old, sec_cik="0000000099"))
    assert not compare(ENTRY)


def test_shared_misses_include_nonmisses_in_the_comparable_count_and_reject_late_links(linked_results):
    from decimal import Decimal
    from src.holdings_estimate_exposure import _gaps, _shared_misses
    from src.holdings_expectations import MatchedEstimate

    _, _, groups = linked_results
    group = replace(groups[0], links=(*groups[0].links, groups[1].links[1]))

    def compare(third, stamp=group.saved_at):
        entries = [replace(ENTRY, ticker=link.ticker, sec_cik=link.sec_cik, usd=amount)
                   for link, amount in zip(group.links, ("-8", "-6", third), strict=True)]
        comparisons = {link.identity: _gaps([MatchedEstimate(entry, Decimal("-5"))], False)
                       for link, entry in zip(group.links, entries, strict=True)}
        return list(_shared_misses([replace(group, saved_at=stamp)], comparisons))

    for other in ("-5", "-2"):
        (_, _, side, peers, misses), = compare(other)
        assert side == "Above" and len(peers) == 3 and len(misses) == 2
    assert not compare("-5", ENTRY.saved_at)


def test_forecast_contrast_needs_the_same_definition_window_timing_and_a_preexisting_link(linked_results):
    from decimal import Decimal
    from src.holdings_estimate_exposure import _gaps, _opposite_forecast_gaps
    from src.holdings_expectations import MatchedEstimate

    _, _, groups = linked_results
    group = groups[0]
    left, right = (link.identity for link in group.links)
    peer = replace(ENTRY, ticker=right[0], sec_cik=right[1], usd="15")

    def split(other, links=(group,)):
        pairs = {key: _gaps([MatchedEstimate(entry, Decimal("13"))], False)
                 for key, entry in ((left, ENTRY), (right, other))}
        return list(_opposite_forecast_gaps(links, pairs))

    assert split(peer, groups) == [("Demand", ENTRY.start, ENTRY.end, "Net income", "Before",
                                    "MOCK −$2.00", "FICT +$3.00")]
    assert not split(replace(peer, basis="ProfitLoss"))
    assert not split(replace(peer, start="2025-07-02"))
    assert not split(replace(peer, end="2025-09-29"))
    assert not split(replace(peer, saved_at="2025-07-01T00:00:00Z"))
    assert not split(replace(peer, saved_at=group.saved_at))
    assert not split(peer, (replace(group, saved_at="2025-07-02T00:00:00Z"),))
    assert not split(replace(peer, usd="13"))


def test_opposite_forecast_gaps_survive_mixed_company_results_and_recheck_at_range_boundaries(
        tmp_path, portfolio, results, linked_results):
    _, _, groups = linked_results
    keys, entries = results
    groups[0] = replace(groups[0], links=(*groups[0].links, groups[1].links[1]))
    entries[4] = replace(entries[4], basis="Revenues", usd="120", low_usd="115", high_usd="125")
    title = "Opposite forecast gaps under one assumption"
    app = _open(tmp_path)
    _show(app)
    assert not _rows(app, title)
    app.checkbox(key="hp-post-business-first").check()
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    _render(app)

    def confirm():
        assert not _rows(app, title)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    group = ["Demand", ENTRY.start, ENTRY.end, "Revenue", "Before"]
    assert confirm() == [[*group, "FICT −$10.00", "TEST +$10.00"]]
    assert ["Mixed", "FICT"] in _rows(app)
    # FICT's reported revenue is exactly on its lower bound. Its income beat stays separate.
    app.checkbox(key="hp-forecast-ranges").check()
    _render(app)
    assert not confirm()
    entries[1] = replace(entries[1], low_usd="130.01")
    _render(app)
    assert confirm() == [[*group, "FICT −$0.01", "TEST +$5.00"]]
    portfolio[1][keys[3]]["filing_comparison_incomplete"] = True
    _render(app)
    assert not confirm()


def test_linked_operating_changes_use_unique_holdings_and_only_visible_valuation_closes(
        tmp_path, portfolio, review, results, linked_results, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from src import holdings_growth_review as growth, holdings_review_ui as ui
    from test_holdings_fundamentals import _context
    from test_holdings_post_earnings import _after_close

    _, _, groups = linked_results
    keys, _ = results
    saved, inventories = review
    prior_margin = [15]

    def prior(facts, filings):
        _after_close(facts, filings)
        old = facts["Revenues"]["units"]["USD"][-1]
        facts["OperatingIncomeLoss"]["units"]["USD"].append(dict(old, val=prior_margin[0]))

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    plan = SimpleNamespace(saved_at="2025-10-31T12:00:00Z")
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, 1, 5), (30, 1, 3)),
                                 ((15, 1, 6), (30, 1, 4)), dict(annual, price_date="2025-09-30"),
                                 dict(annual, price_date="2025-11-04"))
    saved[KEY] = _snapshot(_context(prior))
    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(growth, "compare_saved_growth", lambda *a, **kw: (
        {KEY: plan}, {KEY: change}, {k: "No plan" for k in keys if k != KEY}))
    title = "Operating changes across linked holdings"
    cue = "Lower revenue or margin and higher required growth"
    app = _open(tmp_path)
    _show(app)
    assert not _rows(app, title)
    app.checkbox(key="hp-forecast-growth").check()
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    _render(app)

    def confirm():
        assert not _rows(app, title)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    rows = confirm()
    assert [r[0] for r in rows] == ["FICT", "MOCK", "TEST"]
    assert all(v in str(rows[0]) for v in ("Demand", "2025-09-30", "+30.00%", "−5.00 pp",
                                          "Higher at both P/Es", "2025-11-04"))
    assert "Demand, Costs" in rows[1] and "2025-09-28" in str(rows[1]) and "Unavailable" in rows[2]
    assert any(cue in c.value and "FICT" in c.value and "8.58%" in c.value for c in app.caption)
    assert any("2024-09-30" in w.label and "000000123424000003" in w.proto.url for w in app.get("link_button"))
    app.checkbox(key="hp-forecast-before-release").check()
    _render(app)
    assert "2025-11-04" not in str(confirm()) and not any(cue in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-before-release").uncheck()
    _render(app)
    assert "2025-11-04" in str(confirm())
    prior_margin[0] = 7
    saved[KEY] = _snapshot(_context(prior))
    _render(app)
    assert "+3.00 pp" in str(confirm()) and not any(cue in c.value for c in app.caption)
    app.checkbox(key="hp-post-business-first").check()
    _render(app)
    hidden = str(confirm())
    assert "+3.00 pp" in hidden and "2025-11-04" not in hidden and "Higher at" not in hidden
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert "Unavailable" in confirm()[0] and "+3.00 pp" not in str(_rows(app, title))


def test_linked_decline_keeps_the_checked_quarter_separate_from_forecast_scores_and_market_data(
        tmp_path, portfolio, review, results, linked_results, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from src import holdings_growth_review as growth, holdings_review_ui as ui
    from test_holdings_daily import _daily
    from test_holdings_post_earnings import _checked_decline

    keys, entries = results
    _, _, groups = linked_results
    del entries[:2]
    entries.pop()
    groups[0] = replace(groups[0], links=(*groups[0].links, groups[1].links[1]))
    _checked_decline(portfolio, review)
    saved, inventories = review

    def research(*args, history, **kwargs):
        history.update({k: [snapshot] for k, snapshot in saved.items()})
        return saved, inventories, set()

    plan = SimpleNamespace(saved_at="2025-10-31T12:00:00Z")
    annual = dict(period_end="2024-12-31", filing_ref="https://example.org/annual")
    change = growth.GrowthChange(plan, date(2028, 12, 31), 3, ((15, 1, 5), (30, 1, 3)),
                                 ((15, 1, 6), (30, 1, 4)), dict(annual, price_date="2025-09-30"),
                                 dict(annual, price_date="2025-11-04"))
    monkeypatch.setattr(ui, "_saved_research", research)
    monkeypatch.setattr(growth, "compare_saved_growth", lambda *a, **kw: (
        {KEY: plan}, {KEY: change}, {k: "No plan" for k in keys if k != KEY}))
    cue = "Higher annual EPS growth required at both exit P/Es"
    app = _open(tmp_path)
    _show(app)
    app.checkbox(key="hp-forecast-growth").check()
    next(w for w in app.multiselect if w.label == "Focus on a shared business assumption").set_value(
        [g.saved_at for g in groups])
    contrast = "Opposite operating changes when required EPS growth rose"

    def confirm():
        _render(app)
        assert cue not in _daily(app) and not _rows(app, contrast)
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, "Operating changes across linked holdings")

    rows = confirm()
    assert rows[0][:7] == ["FICT", "Demand", "2025-07-01", "2025-09-30", "−13.33%", "−6.00 pp", "No forecast"]
    assert "Higher at both P/Es" in rows[0] and cue in _daily(app)
    assert any("FICT" in r[1] and r[0] == "Unavailable" for r in _rows(app))
    assert "No forecast" in _rows(app, "Shared assumptions and forecast timing")[0]
    assert _rows(app, contrast) == [["Demand", "2025-09-30", "Revenue YoY", "FICT −13.33%", "TEST +30.00%"]]
    app.checkbox(key="hp-forecast-before-release").check()
    assert confirm()[0][-2:] == ["Unavailable", "—"] and cue not in _daily(app)
    assert not _rows(app, contrast)
    app.checkbox(key="hp-post-business-first").check()
    assert confirm()[0] == rows[0][:7]
    assert not any("8.58%" in c.value for c in app.caption) and not _rows(app, contrast)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    assert confirm()[0][2:7] == ["—", "—", "—", "—", "Unavailable"]


def test_opposing_results_need_one_pre_filing_link_matching_bases_and_both_fiscal_windows():
    from types import SimpleNamespace
    from src.holdings_estimate_exposure import _opposing_results
    from src.holdings_hypothesis_store import Hypothesis, HypothesisLink
    from src.holdings_post_earnings import _PeerFiling

    other = ("PEER", "0000008765")
    links = tuple(HypothesisLink(*key, "Test role", "Check orders", "a" * 64) for key in (KEY, other))
    group = Hypothesis("Question", "Demand", links, (_NOW - timedelta(seconds=1)).isoformat())
    period = dict(comparison_window=("10-Q", "2025-07-01", "2025-09-30", "2024-07-01", "2024-09-30"),
                  end="2025-09-30", revenue_label="Revenue", currency="USD", source_url="https://example.org/q",
                  prior_operating_margin_pct=10)
    weak = SimpleNamespace(**period, revenue_yoy_pct=-2, operating_margin_pct=7)
    peer = SimpleNamespace(**period, revenue_yoy_pct=0.004, operating_margin_pct=11)
    filings = {k: _PeerFiling(q.end, _NOW, q.source_url) for k, q in ((KEY, weak), (other, peer))}
    changes = {KEY: SimpleNamespace(increases=2)}

    def rows():
        return list(_opposing_results((group,), {KEY: weak, other: peer}, filings, changes))

    assert rows() == [("Demand", "2025-09-30", "Margin YoY", "FICT −3.00 pp", "PEER +1.00 pp")]
    changes[KEY].increases = 1
    assert not rows()
    changes[KEY].increases = 2
    for field, value in (("comparison_window", (*weak.comparison_window[:-1], "2024-09-29")),
                         ("comparison_window", None), ("revenue_label", "Other revenue"), ("source_url", "changed")):
        setattr(peer, field, value)
        assert not rows()
        setattr(peer, field, getattr(weak, field))
    filings[other] = replace(filings[other], accepted_at=_NOW - timedelta(seconds=1))
    assert not rows()


def test_linked_results_include_checked_positive_peers_without_turning_them_into_forecasts(
        tmp_path, portfolio, results, linked_results, review, monkeypatch):
    from test_holdings_daily import _daily
    from test_holdings_post_earnings import _checked_decline

    keys, entries = results
    _, _, groups = linked_results
    entries.clear()
    app = _open(tmp_path)
    _render(app)
    title = "Operating changes across linked holdings"
    picker = next(w for w in app.multiselect if w.label == "Focus on a shared business assumption")
    picker.set_value([group.saved_at for group in groups])

    def confirm():
        _render(app)
        assert not _rows(app, title)
        next(w for w in app.checkbox if w.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app, title)

    peers = confirm()
    assert [r[0] for r in peers] == ["FICT", "MOCK", "TEST"]
    assert all(r[-1] == "No forecast" for r in peers)
    assert not _rows(app) and not any(c.key == "hp-forecast-growth" for c in app.checkbox)
    assert peers[0][4] == "+30.00%" and "Checks coincide" not in _daily(app)
    assert peers[1][3] == "2025-09-28" and "Demand, Costs" in peers[1]
    assert any("MOCK · 10-Q" in b.label for b in app.get("link_button"))
    _checked_decline(portfolio, review)
    updated = confirm()
    assert updated[0][4] == "−13.33%" and updated[1:] == peers[1:]
    assert all("No forecast" in row for row in _rows(app, "Shared assumptions and forecast timing"))
    entries.append(replace(ENTRY, start="2025-06-29", end="2025-09-28"))
    assert confirm()[0][2:] == ["—", "—", "—", "—", "Unavailable"]
    assert "−13.33%" not in _daily(app)
    entries.clear()
    portfolio[1][keys[1]]["filing_success_at"] = _NOW.isoformat()
    assert confirm()[1][2:] == ["—", "—", "—", "—", "Unavailable"]
    assert not any("MOCK · 10-Q" in b.label for b in app.get("link_button"))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: None)
    _render(app)
    assert not _rows(app, title)
    assert not any(w.label == "Focus on a shared business assumption" for w in app.multiselect)


def test_linked_results_keep_timing_and_full_weights_and_reopen_on_changed_evidence(
        tmp_path, portfolio, results, linked_results, monkeypatch):
    from datetime import date
    from src.holdings_profile import load_position_profile
    from test_holdings_drivers import _summary

    profile, summaries, groups = linked_results
    keys, entries = results
    tracked, checks = portfolio
    release = summaries[KEY]
    app = _open(tmp_path)
    all_rows = _show(app)
    picker = next(w for w in app.multiselect if w.label == "Focus on a shared business assumption")
    picker.set_value([g.saved_at for g in groups])
    _render(app)
    assert not _rows(app)
    assert any("A private role" in t.value for t in app.text)
    assert any("Operating disclosure notes" in h.proto.body and h.proto.body.count("Data center orders") == 3
               for h in app.get("html"))

    def confirm():
        next(c for c in app.checkbox if c.label.startswith("I reviewed the business links")).check()
        _render(app)
        return _rows(app)

    assert confirm() == [r for r in all_rows if r[1] != "SAMP"]
    readings = _link_deposits(entries, monkeypatch)
    _render(app)
    assert not _rows(app) and confirm()
    assert len(_rows(app, "Missed operating tests by forecast")) == 2
    readings.append(replace(readings[0], excerpt="Updated wording.", saved_at="2025-11-04T01:00:00Z"))
    _render(app)
    assert not _rows(app, "Missed operating tests by forecast") and not _rows(app)
    assert confirm()
    timeline = _rows(app, "Shared assumptions and forecast timing")
    assert len(timeline) == 4 and [r[0] for r in timeline].count("MOCK") == 2
    assert timeline[0][-2:] == ["2 of 2", "Before"]
    assert timeline[2][-2:] == ["0 of 1", "At or after"]
    assert timeline[3][-2:] == ["—", "—"]
    assert timeline[0][-3] == "Before · 2025-10-31" and timeline[1][-3] == "Unknown"
    release["released"] = date(2025, 11, 1)
    _render(app)
    assert not _rows(app) and confirm()
    assert _rows(app, "Shared assumptions and forecast timing")[0][-3] == "Before · 2025-11-01"
    assert any("3 linked" in c.value and "stock value" in c.value for c in app.caption)
    from src import holdings_guidance
    from test_holdings_guidance import _guide
    history = [replace(_guide(), published="2025-06-20", saved_at="2025-06-21T12:00:00+00:00")]
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda root: (history, (1,)))
    app.checkbox(key="hp-forecast-guidance").check()
    _render(app)
    assert not _rows(app) and confirm()
    label = "Revenue vs guidance on file at forecast lock"
    assert [r[0] for r in _rows(app, label)] == ["FICT", "MOCK"]
    comparison = "Outside revenue estimates across holdings"
    assert [r[0] for r in _rows(app, comparison)] == ["FICT"]
    history[0] = replace(history[0], high="131")
    _render(app)
    assert not _rows(app, label) and not _rows(app) and not _rows(app, comparison)
    assert confirm() and _rows(app, label)[0][-1] == "Within range"
    assert _rows(app, comparison)[0][-1] == "Farther by $9.00"
    entries[0] = replace(entries[0], usd="11")
    _render(app)
    assert not _rows(app)
    assert confirm()
    checks[keys[2]].pop("last_split")
    _render(app)
    assert not _rows(app) and all(len(r) == 2 for r in confirm())
    summaries[keys[0]] = _summary("Data center orders fell.")
    _render(app)
    assert len(_rows(app)) == 4 and not _rows(app, "Shared assumptions and forecast timing")
    assert not any("A private role" in t.value for t in app.text)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
