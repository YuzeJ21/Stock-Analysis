"""From Daily research to the business review and a private operating result, on fictional records."""
from dataclasses import replace
from datetime import date, datetime

from src import holdings_business_store as store, holdings_review_ui
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_store import READING, _outlook
from test_holdings_earnings_review import _prior_year
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_risk_mix import _weight_rows
from test_holdings_watchlist_fit import _research


def _table(app, title):
    assert not app.exception
    return _weight_rows("".join(h.proto.body for h in app.get("html")), title)


def _widget(group, label):
    return next(w for w in group if w.label == label)


def test_business_review_compares_all_companies_and_closes_an_operating_gap_from_daily(
        tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    old = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, old.positions, as_of=old.as_of, project_root=tmp_path)
    first, second, third, last = (p.identity for p in profile.positions)
    records = {first: _research(first, _context(_prior_year), _NOW.isoformat())}

    def research(*args, history=None):
        if history is not None:
            history.update({k: [s] for k, (s, _) in records.items()})
        return {k: s for k, (s, _) in records.items()}, {k: i for k, (_, i) in records.items()}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    for check in checks.values():
        check.update(price_status="stale", filing_success_at=_NOW.isoformat(), last_split=None)
    guide = _outlook()
    for row in (guide, replace(guide, low="-30", published="2026-06-01", saved_at="2026-06-02T12:00:00Z")):
        monkeypatch.setattr(store, "_now", lambda row=row: datetime.fromisoformat(row.saved_at))
        store.save_measure_guidance(tmp_path, row, profile_revision=profile.revision,
                                    revision=store.load_measure_guidance(tmp_path)[1])
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    store.save_reading(tmp_path, replace(READING, saved_at=_NOW.isoformat()), profile_revision=profile.revision,
                       revision=None)
    monkeypatch.setattr(store, "_now", lambda: _NOW.replace(second=1))
    monkeypatch.setattr(holdings_review_ui, "datetime", type("Clock", (datetime,), {
        "now": classmethod(lambda cls, tz: _NOW.replace(second=2))}))
    app = _open(tmp_path)
    board = "Portfolio business review"
    assert not _table(app, board)
    app.button(key="hp-daily-business").click().run()

    def all_rows():
        return {r[0]: r[1:] for r in _table(app, board)}

    assert set(all_rows()) == {k[0] for k in (first, second, third, last)}
    assert "2025-09-30" in all_rows()["FICT"] and "+30.00%" in all_rows()["FICT"]
    assert "Awaiting reading" in " ".join(all_rows()["FICT"])
    assert all_rows()["MOCK"][0] == "—"
    assert len(_table(app, "Direct quarterly business history")) == 4
    assert any("000000123425000003" in b.proto.url for b in app.get("link_button"))
    assert not app.get("download_button")
    _widget(app.checkbox, "Compare business results with the price").check().run()
    assert any("Price comparison unavailable" in w.value for w in app.caption)
    assert len(all_rows()) == 4 and not _table(app, "Business results and price requirements")
    _widget(app.button, "Next check · FICT").click().run()
    assert _widget(app.selectbox, "Enter a missing operating result").value == 0
    assert not any(b.label == "Save investigation" for b in app.button)
    assert not _widget(app.text_input, "Value in selected unit").value
    _widget(app.date_input, "Source publication date").set_value(date(2026, 7, 20))
    _widget(app.text_input, "Value in selected unit").input("-25")
    _widget(app.text_input, "Exact source wording").input("Net deposits were negative 25 million USD.")
    _widget(app.text_input, "Issuer document URL").input("https://example.org/deposits").run()
    assert _widget(app.button, "Save operating measure").disabled
    _widget(app.checkbox, "I checked the period, definition, value and source").check().run()
    _widget(app.button, "Save operating measure").click().run()
    assert "Only inside revised range" in " ".join(all_rows()["FICT"])
    assert "−25 million USD" in " ".join(_table(app, "Operating history and guidance")[0])
    assert len(store.load_readings(tmp_path)[0]) == 2
    assert not any(w.label == "Enter a missing operating result" for w in app.selectbox)
    checks[first]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, "Direct quarterly business history")
    assert "+30.00%" not in all_rows()["FICT"] and "Only inside revised range" in " ".join(all_rows()["FICT"])
    save_positions("local", tracked, old.positions[1:], as_of=old.as_of, project_root=tmp_path)
    app.run()
    assert "FICT" not in all_rows() and not _table(app, "Operating history and guidance")
    assert not any(b.proto.url.endswith("/deposits") for b in app.get("link_button"))


def test_guidance_review_uses_comparable_closed_periods_and_keeps_revisions_separate():
    from src.holdings_business_review import business_measures

    original = _outlook()
    revised = replace(original, low="-30", published="2026-05-22", saved_at="2026-05-23T12:00:00Z")
    reading = replace(READING, start=original.start, end=original.end, amount="-25", published="2026-08-01",
                      saved_at="2026-08-02T12:00:00Z")
    key = original.identity

    def outcome(last=revised, rows=(reading,)):
        return business_measures(key, (original, last), rows, _NOW)[0].status

    assert outcome() == "Only inside revised range"
    assert outcome(replace(revised, saved_at="2026-06-30T01:00:00Z")) == "Retrospective"
    assert outcome(replace(revised, withdrawn=True, low="", high="")) == "Withdrawn"
    assert outcome(rows=(reading, replace(reading, unit="USD", saved_at="2026-08-03T00:00:00Z"))) == "Basis changed"
    assert outcome(rows=(reading, replace(reading, unit="USD", saved_at="2027-01-01T00:00:00Z"))) == "Only inside revised range"
    assert outcome(rows=(replace(reading, sec_cik="0000002222"),)) == "Awaiting reading"
    assert outcome(rows=(replace(reading, amount="0"),)) == "Inside both ranges"
    assert outcome(rows=(replace(reading, amount="5"),)) == "Above both ranges"
