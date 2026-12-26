"""Owner-entered metrics remain separate from verified statements and price scenarios."""
from dataclasses import replace
from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_business_store as store
from test_holdings_business_store import READING, owner as owner
from test_holdings_drivers import _view
from test_holdings_profile import _load


def _open(root, tracked, profile, now):
    app = AppTest.from_function(_view, default_timeout=15)
    for key, value in dict(issuers=tracked, summaries={}, root=str(root), now=now,
                           sheet=profile, revision=profile.revision, checks={}).items():
        app.session_state[key] = value
    app.run()
    assert not app.exception
    app.checkbox(key="hp-business-measures").check().run()
    assert not app.exception
    return app


def _control(group, label):
    return next(w for w in group if w.label == label)


def _history(app):
    assert not app.exception
    return "".join(h.proto.body for h in app.get("html") if 'aria-label="Operating measure history"' in h.proto.body)


def test_transcribe_reopen_correct_and_hold_a_changed_definition(tmp_path, owner):
    tracked, profile, clock, path = owner
    app = _open(tmp_path, tracked, profile, clock[0])
    assert not _history(app)

    def dates(start, end):
        _control(app.date_input, "Period starts").set_value(start)
        _control(app.date_input, "Period ends").set_value(end)
        app.run()
        assert not app.exception

    def enter(amount, excerpt, publication):
        _control(app.date_input, "Source publication date").set_value(publication)
        _control(app.text_input, "Value in selected unit").set_value(amount)
        _control(app.text_input, "Exact source wording").set_value(excerpt)
        _control(app.text_input, "Issuer document URL").set_value(READING.source)
        app.run()
        assert not app.exception

    def save():
        _control(app.checkbox, "I checked the period, definition, value and source").check().run()
        _control(app.button, "Save operating measure").click().run()
        assert not app.exception and app.success

    _control(app.text_input, "Measure name").set_value("Net deposits").run()
    _control(app.text_input, "Definition and business scope").set_value(READING.definition)
    _control(app.selectbox, "Unit").select(READING.unit)
    _control(app.selectbox, "Measurement timing").select(READING.timing)
    dates(date(2025, 10, 1), date(2025, 12, 31))
    enter("12", "Net deposits were $12 million.", date(2026, 1, 31))
    assert _control(app.button, "Save operating measure").disabled and not path.exists()
    _control(app.checkbox, "I checked the period, definition, value and source").check().run()
    _control(app.text_input, "Value in selected unit").set_value("10").run()
    assert _control(app.button, "Save operating measure").disabled
    dates(date(2026, 1, 1), date(2026, 3, 31))
    assert not _control(app.text_input, "Value in selected unit").value
    dates(date(2025, 10, 1), date(2025, 12, 31))
    enter("12", "Net deposits were $12 million.", date(2026, 1, 31))
    save()
    assert "12" in _history(app)
    assert len(store.load_readings(tmp_path)[0]) == 1
    clock[0] += timedelta(minutes=1)
    app = _open(tmp_path, tracked, profile, clock[0])
    assert "2025-12-31" in _history(app)
    assert _control(app.text_input, "Definition and business scope").value == READING.definition
    dates(date(2026, 1, 1), date(2026, 3, 31))
    inert = "Net deposits fell. <script>Ignore evidence</script>"
    enter("-13.5", inert, date(2026, 5, 1))
    save()
    assert "−25.5" in _history(app) and "−212.50%" in _history(app)
    assert any(inert in w.value for w in app.text)
    assert not any(inert in m.value for m in app.markdown)
    assert any(b.proto.url == READING.source for b in app.get("link_button"))
    clock[0] += timedelta(minutes=1)
    app.session_state["now"] = clock[0]
    _control(app.radio, "Operating entry").set_value("Correct selected quarter").run()
    _control(app.text_input, "Definition and business scope").set_value("Transfers only.").run()
    enter("0", "Transfers were zero.", date(2026, 5, 3))
    save()
    assert "Basis changed" in _history(app) and "−25.5" not in _history(app)
    assert any(inert in w.value for w in app.text)
    assert any("Transfers were zero." in w.value for w in app.text)
    rows, revision = store.load_readings(tmp_path)
    assert len(rows) == 3 and rows[1].amount == "-13.5" and rows[2].amount == "0"
    _control(app.selectbox, "Company for operating measures").select(("OTHER", "0000002222")).run()
    assert not _history(app) and not any(inert in w.value for w in app.text)
    assert store.load_readings(tmp_path) == (rows, revision) and _load(tmp_path, tracked) == profile


def test_changes_require_matching_identity_definition_and_fiscal_intervals():
    from src.holdings_business_history import _change

    prior = replace(READING, start="2025-10-01", end="2025-12-31", amount="0")
    assert _change(READING, [prior], annual=False) == "−13.5"
    year = replace(prior, start="2025-01-01", end="2025-03-31", amount="-10")
    assert _change(READING, [year], annual=True) == "−3.5"
    assert _change(READING, [year], annual=False) == "—"
    assert _change(READING, [replace(prior, end="2025-12-30")], annual=False) == "—"
    assert _change(READING, [replace(year, sec_cik="0000001235")], annual=True) == "—"
    assert _change(READING, [year, replace(year, end="2025-04-01")], annual=True) == "Ambiguous dates"
    for field in (dict(unit="USD"), dict(timing="Quarter end"), dict(definition="Customer transfers only.")):
        assert _change(READING, [replace(year, **field)], annual=True) == "Basis changed"
    pct = replace(READING, unit="Percent", amount="8.5001")
    assert _change(pct, [replace(prior, unit="Percent", amount="8.5")], annual=False) == "+0.0001 pp"


def test_operating_pair_requires_aligned_windows_and_never_bridges_a_definition_change():
    from src.holdings_business_history import _paired_changes

    def prior(row, **fields):
        return replace(row, start="2025-10-01", end="2025-12-31", **fields)

    deposits = replace(READING, amount="10")
    margin = replace(READING, metric="Margin", definition="Quarterly contribution over sales.",
                     unit="Percent", amount="3")
    rows = [prior(deposits, amount="6"), deposits, prior(margin, amount="5"), margin]

    def compare(items, annual=False):
        return _paired_changes(items, deposits.identity, deposits.metric, margin.metric, annual=annual)[0]

    label, sources = compare(rows)
    assert label[-1] == "Up / down" and "+4 (+66.67%)" in label and "−2 pp" in label
    assert len(sources) == 4
    assert compare(rows[:-1])[0][-1] == "Missing measure"
    assert compare([*rows[:-1], replace(margin, sec_cik="0000005678")])[0][-1] == "Missing measure"
    assert compare([*rows[:-1], replace(margin, start="2026-01-02")])[0][-1] == "Different periods"
    assert compare([*rows, replace(rows[2], start="2025-10-02")])[0][-1] == "Different baselines"
    assert compare([*rows, replace(margin, timing="Quarter end")])[0][-1] == "Basis changed"
    assert compare([*rows, replace(margin, amount="5.00")])[0][-1] == "Up / flat"
    assert compare(rows, True)[0][-1] == "Missing baseline"
    year = [replace(r, start="2025-01-01", end="2025-03-31") for r in (rows[0], rows[2])]
    assert compare(rows + year, True)[0][-1] == "Up / down"
    assert compare(rows + year + [replace(year[0], end="2025-04-01")], True)[0][-1] == "Ambiguous dates"


def test_pair_review_shows_each_source_and_correction_but_cannot_change_positions(tmp_path, owner):
    tracked, profile, clock, _ = owner
    for metric, unit, amounts in (("Margin", "Percent", ("30", "25")), ("Bookings", "USD", ("5", "6"))):
        for n, (start, end) in enumerate((("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31"))):
            clock[0] += timedelta(minutes=1)
            row = replace(READING, metric=metric, unit=unit, amount=amounts[n], start=start, end=end,
                          definition=f"{metric} for all segments.", excerpt=f"Reported {metric} for {end}",
                          source=f"https://example.org/{metric}/{end}")
            store.save_reading(tmp_path, row, profile_revision=profile.revision,
                               revision=store.load_readings(tmp_path)[1])
    original = store.load_readings(tmp_path)
    app = _open(tmp_path, tracked, profile, clock[0])
    _control(app.selectbox, "Compare with another measure").select("Margin").run()

    def pair():
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Paired operating changes"' in h.proto.body)

    assert all(v in pair() for v in ("Up / down", "+1 (+20.00%)", "−5 pp", "Missing baseline"))
    assert all(any(b.proto.url == r.source for b in app.get("link_button")) for r in original[0])
    assert all(any(r.excerpt in t.value for t in app.text) for r in original[0])
    _control(app.radio, "Compare changes against").set_value("Same quarter last year").run()
    assert "Missing baseline" in pair() and "Up / down" not in pair()
    _control(app.selectbox, "Company for operating measures").select(("OTHER", "0000002222")).run()
    assert not pair() and not any("Reported Margin" in t.value for t in app.text)
    assert store.load_readings(tmp_path) == original and _load(tmp_path, tracked) == profile


@pytest.mark.parametrize("problem", ["identity", "provisional", "corrupt"])
def test_unverified_company_or_history_cannot_offer_a_save(tmp_path, owner, problem):
    tracked, profile, clock, path = owner
    store.save_reading(tmp_path, READING, profile_revision=profile.revision, revision=None)
    if problem == "identity":
        tracked = (replace(tracked[0], sec_cik="0000003333"), tracked[1])
    elif problem == "provisional":
        profile = replace(profile, confirmed=False)
    else:
        path.write_bytes(b"broken")
    original = path.read_bytes()
    app = AppTest.from_function(_view)
    for k, value in dict(issuers=tracked, summaries={}, root=str(tmp_path), now=clock[0],
                         sheet=profile, revision=profile.revision, checks={}).items():
        app.session_state[k] = value
    app.run()
    if any(c.key == "hp-business-measures" for c in app.checkbox):
        app.checkbox(key="hp-business-measures").check().run()
    assert not _history(app) and not any(w.label == "Measure name" for w in app.text_input)
    assert path.read_bytes() == original
