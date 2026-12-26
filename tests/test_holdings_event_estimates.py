"""Preview personal estimates against one eligible prior-year quarter without changing private data."""

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from src import holdings_events as events, holdings_expectations as estimates
from src.online_research_context_store import _snapshot, save_research_context
from test_holdings_events import _event, _open
from test_holdings_fundamentals import FICT, KEY, OTHER, _context
from test_holdings_review_ui import _NOW
from test_online_filing_context import _filing, _inventory

pytest_plugins = ("test_holdings_events",)
LOCKED = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)
TARGET = estimates.Expectation(*KEY, "2026-07-01", "2026-09-30", "Revenues", "156", LOCKED.isoformat())


def _preview(app):
    return "".join(n.proto.body for n in app.get("html") if "My estimates for" in n.proto.body)


def test_preview_only_uses_this_issuer_and_period_and_opens_the_exact_locked_entries(tmp_path, sheet, monkeypatch):
    keys = tuple(p.identity for p in sheet.positions)
    events._save(tmp_path, sheet.revision, None, KEY, replace(_event(), period=TARGET.end))
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: LOCKED)
        for key, start, end, basis, amount in (
            (KEY, TARGET.start, TARGET.end, "Revenues", "156"),
            (KEY, TARGET.start, TARGET.end, "NetIncomeLoss", "0"),
            (keys[1], TARGET.start, TARGET.end, "NetIncomeLoss", "99137"),
            (KEY, "2026-10-01", "2026-12-31", "Revenues", "88443"),
        ):
            bounds = dict(low_usd="142", high_usd="160") if amount == "156" else {}
            estimates._save(tmp_path, keys, estimates.expectations(tmp_path)[1], key, start, end, basis, amount, **bounds)
    original = events.announcements(tmp_path), estimates.expectations(tmp_path)
    no_data = _preview(_open(tmp_path))
    assert "156" in no_data and "+20.00%" not in no_data
    save_research_context(_context(), profile_key="local", ticker=KEY[0], sec_cik=KEY[1], project_root=tmp_path)
    app = _open(tmp_path)
    preview = _preview(app)
    assert "My estimates for FICT" in preview and "Revenue" in preview and "Net income" in preview
    assert "156" in preview and "130" in preview and "+26" in preview and "+20.00%" in preview
    assert preview.count("My range · USD 142 to 160") == 1 and "Within my range" not in preview
    assert "-13" in preview and "-100.00%" in preview
    assert "99137" not in preview and "88443" not in preview
    assert any("2025-09-30" in link.proto.label and "000000123425000003/report.htm" in link.proto.url
               for link in app.get("link_button"))
    app.button(key="hp-event-estimates-" + KEY[1]).click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"
    text = " ".join(m.value for m in app.markdown)
    assert "Revenue · USD 156" in text and "Net income · USD 0" in text
    assert "99137" not in text and "88443" not in text
    assert original == (events.announcements(tmp_path), estimates.expectations(tmp_path))


def test_earlier_estimates_do_not_follow_a_changed_period_or_issuer(tmp_path, sheet, monkeypatch):
    ids = tuple(p.identity for p in sheet.positions)
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: LOCKED)
        estimates._save(tmp_path, ids, None, KEY, TARGET.start, TARGET.end, TARGET.basis, TARGET.usd)
    events._save(tmp_path, sheet.revision, None, KEY, _event())
    events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], ids[1],
                 replace(_event(ids[1]), period=TARGET.end))
    app = _open(tmp_path)
    assert not _preview(app) and not any(str(b.key).startswith("hp-event-estimates-") for b in app.button)


def test_mixed_estimate_bases_and_changed_dates_do_not_share_an_unverified_comparison(tmp_path, sheet, monkeypatch):
    from src import holdings_intelligence

    events._save(tmp_path, sheet.revision, None, KEY, replace(_event(), period=TARGET.end))
    save_research_context(_context(), profile_key="local", ticker=KEY[0], sec_cik=KEY[1], project_root=tmp_path)
    income = replace(TARGET, basis="ProfitLoss", usd="-13")
    entries = [TARGET, income]
    monkeypatch.setattr(holdings_intelligence, "expectations", lambda root: (entries, None))
    app = _open(tmp_path)
    preview = _preview(app)
    assert "+20.00%" in preview and "Profit or loss" in preview and "-200.00%" not in preview
    entries[1] = replace(income, start="2026-07-02")
    app.run()
    assert not app.exception and not _preview(app)
    assert any("conflicting start dates" in c.value for c in app.caption)


@pytest.mark.parametrize("problem", ["issuer", "wrong year", "later acceptance", "amended", "two periods",
                                    "missing document", "different definition", "changed dates"])
def test_prior_year_comparison_requires_one_exact_eligible_direct_quarter(problem):
    context = _context()
    inventory = context["filing_inventory"]
    target = TARGET
    prior = _filing("2025-09-30", "2025-11-01", "0000001234-25-000003", "10-Q")
    if problem == "issuer":
        target = replace(target, sec_cik=OTHER.sec_cik)
    elif problem == "wrong year":
        target = replace(target, start="2027-07-01", end="2027-09-30")
    elif problem == "later acceptance":
        target = replace(target, saved_at="2025-11-01T11:59:59Z")
    elif problem == "amended":
        inventory = _inventory([prior, _filing("2025-09-30", "2026-04-01", "0000001234-26-000010", "10-Q/A")])
    elif problem == "two periods":
        inventory = _inventory([prior, _filing("2025-10-01", "2025-11-02", "0000001234-25-000010", "10-Q")])
    elif problem == "missing document":
        inventory = _inventory([dict(prior, primaryDocument=""),
                                _filing("2026-03-31", "2026-04-29", "0000001234-26-000010", "10-Q")])
    elif problem == "different definition":
        target = replace(target, basis="ProfitLoss")
    elif problem == "changed dates":
        target = replace(target, start="2026-07-16")
    assert estimates.prior_year_estimate_basis(FICT, [target], _snapshot(context), inventory, _NOW) is None


def test_past_release_opens_its_own_estimate_and_stops_comparing_when_the_10q_is_amended(
        tmp_path, sheet, monkeypatch):
    from src import holdings_review_ui
    from test_holdings_events import _summary
    from test_holdings_expectations import BEFORE, ENTRY
    from test_holdings_review_ui import _html

    ids = tuple(p.identity for p in sheet.positions)
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: BEFORE)
        estimates._save(tmp_path, ids, None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, ENTRY.usd)
        recorded = datetime(2025, 10, 22, 19, tzinfo=timezone.utc)
        clock.setattr(events, "_now", lambda: recorded)
        event = events.Announcement(*KEY, ENTRY.end, "2025-10-28", "After close", "2025-10-21",
                                    _event().source, recorded.isoformat())
        events._save(tmp_path, sheet.revision, None, KEY, event)
        assert events._status(event, recorded.date(), None) == "Upcoming"
        clock.setattr(estimates, "_now", lambda: LOCKED)
        estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], KEY,
                        TARGET.start, TARGET.end, TARGET.basis, TARGET.usd)
    original = events.announcements(tmp_path), estimates.expectations(tmp_path)
    app = _open(tmp_path)
    assert "Past date" in _html(app) and not _summary(app) and not _preview(app)
    action = "hp-event-estimates-" + KEY[1]

    def check_estimate():
        app.button(key=action).click().run()
        assert not app.exception and app.radio(key="hp-section").value == "Financials"
        text = " ".join(m.value for m in app.markdown)
        assert "Net income · USD 10" in text and "Revenue · USD 156" not in text
        app.radio(key="hp-section").set_value("Overview").run()
        assert not app.exception and not _summary(app)
        return text

    assert "No matching direct 10-Q" in check_estimate()
    context = _context()
    saved = save_research_context(context, profile_key="local", ticker=KEY[0], sec_cik=KEY[1], project_root=tmp_path)
    app.run()
    assert "Period already filed" in _html(app) and "10-Q · 2025-11-01" in _html(app)
    assert "Reported USD 13 · Difference +3 (+30.00%)" in check_estimate()
    with monkeypatch.context() as interrupted:
        interrupted.setattr(holdings_review_ui, "_apply_prior_filing_checks",
                            lambda state, issuers, inventories, now: (inventories, {KEY}))
        app.run()
        text = check_estimate()
        assert "Refresh filings" in text and "Difference +3" not in text

    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    amended = _context(amend)["filing_inventory"]
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({KEY: saved}, {KEY: amended}, set()))
    app.run()
    assert "Review amendment" in _html(app) and "10-Q/A · 2026-05-01" in _html(app)
    text = check_estimate()
    assert "amendment requires review" in text and "Difference +3" not in text
    assert original == (events.announcements(tmp_path), estimates.expectations(tmp_path))
