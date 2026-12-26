"""The owner's KPI picks survive reopening without saving copied financial values."""

from dataclasses import replace
import json

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_kpi_review as watch
from src.online_research_context_store import _snapshot
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _amended, _context
from test_holdings_profile import _add, _position, _save
from test_online_filing_context import _filing
from test_verified_workbench_evidence import _other_issuer


def _app():
    from pathlib import Path

    import streamlit as st

    from src.holdings_kpi_review import render_kpi_review
    state = st.session_state
    render_kpi_review(st, state.issuers, state.snapshots, today=state.today,
                      profile_key="local", project_root=Path(state.root), inventories=state.inventories)


def _open(tmp_path, issuers, snapshots=None, inventories=None):
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(root=str(tmp_path), issuers=issuers, snapshots=snapshots or {},
                           inventories=inventories or {}, today=NOW.date()).items():
        app.session_state[key] = value
    app.run()
    assert not app.exception
    return app


def _markup(app):
    return " ".join(x.value for x in (*app.markdown, *app.caption, *app.warning))


def _held(root):
    _add(root)
    issuers = _add(root, OTHER.ticker, OTHER.sec_cik)
    _save(root, issuers, tuple(_position(i) for i in issuers))
    return issuers


def _path(root):
    return root / "outputs/local/personal-research-lists" / watch._FILE


def test_select_per_holder_and_reopen_without_copying_values_or_touching_positions(tmp_path):
    issuers = _held(tmp_path)
    folder = _path(tmp_path).parent
    original = {f.name: f.read_bytes() for f in folder.iterdir()}
    app = _open(tmp_path, issuers)
    for field in app.selectbox:
        field.select("Operating margin" if "FICT" in field.label else "Cash after PP&E")
    assert not _path(tmp_path).exists()
    app.button[0].click().run()
    assert not app.exception and "No saved Workbench statements" in _markup(app)
    assert {f.name: f.read_bytes() for f in folder.iterdir() if f != _path(tmp_path)} == original
    assert _path(tmp_path).stat().st_mode & 0o777 == 0o600
    assert "source_url" not in _path(tmp_path).read_text()
    picks = _path(tmp_path).read_bytes()
    saved = {KEY: _snapshot(_context()), (OTHER.ticker, OTHER.sec_cik): _snapshot(_other_issuer(_context()))}
    reopened = _open(tmp_path, issuers, saved)
    html = _markup(reopened)
    assert "13.33%" in html and "+17.50 pp" in html and "2024-12-31" in html
    assert "USD 23.00" in html and "+475.00%" in html and "2025-09-30" in html
    assert "/edgar/data/1234/" in html and "/edgar/data/5678/" in html
    assert "USD 15.00" not in html  # No substitution from the older reported quarter.
    assert picks == _path(tmp_path).read_bytes()
    for field in reopened.selectbox:
        field.select("Off")
    reopened.button[0].click().run()
    assert "13.33%" not in _markup(_open(tmp_path, issuers, saved))


def test_amendment_or_different_issuer_cannot_supply_a_watched_measure():
    saved = _snapshot(_context())
    inventory = _context(_amended)["filing_inventory"]
    cells = watch._cells(FICT, "revenue", saved, inventory, NOW.date())
    assert "USD 130.00" in cells and "USD 150.00" not in cells and "amendment" in cells
    other = replace(FICT, sec_cik="0000009988")
    assert "USD" not in watch._cells(other, "revenue", saved, None, NOW.date())


def test_no_growth_claim_for_mismatched_definitions_or_nonpositive_base():
    context = _context()
    prior = next(p for p in context["business_trend"]["periods"] if p["period_end"] == "2024-12-31")
    prior["fields"]["revenue"]["concept"] = "RevenueFromContractWithCustomerExcludingAssessedTax"
    saved = _snapshot(context)
    html = watch._cells(FICT, "revenue", saved, None, NOW.date())
    assert "USD 150.00" in html and "+25.00%" not in html
    assert "YoY" not in watch._cells(FICT, "operating_income", saved, None, NOW.date())


def test_prior_period_amendment_preserves_observation_but_withholds_change():
    def amend_prior(facts, filings):
        filings.append(_filing("2024-12-31", "2026-05-01", "0000001234-26-000038", "10-K/A"))

    inventory = _context(amend_prior)["filing_inventory"]
    cells = watch._cells(FICT, "revenue", _snapshot(_context()), inventory, NOW.date())
    assert "Observed 2026-10-30" in cells and "USD 150.00" in cells
    assert "Prior filing amended" in cells and "+25.00%" not in cells


def test_missing_direct_cash_and_conflicting_earnings_stay_unverified():
    data = _context()
    data["earnings_components"]["fields"]["diluted_eps"]["value"] = 22
    saved = _snapshot(data)
    eps = watch._cells(FICT, "diluted_eps", saved, None, NOW.date())
    assert "USD 0.89 per share" in eps and "No verified figure" in eps and "0.66" not in eps
    cash = watch._cells(FICT, "cash_generation", saved, None, NOW.date())
    assert "No verified figure" in cash and "USD 23.00" in cash
    assert "10-Q filed" in cash and "10-K filed" in cash


def test_changed_sheet_or_concurrent_edit_rejects_stale_save(tmp_path):
    issuers = _held(tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in issuers)
    picks = {ids[0]: "revenue"}
    watch._save(tmp_path, ids, picks, None)
    saved = _path(tmp_path).read_bytes()
    with pytest.raises(ValueError):
        watch._save(tmp_path, ids, {}, None)
    _, revision = watch._load(tmp_path)
    _save(tmp_path, issuers, (_position(issuers[0]),))
    with pytest.raises(ValueError):
        watch._save(tmp_path, ids, {}, revision)
    assert saved == _path(tmp_path).read_bytes()


def test_corrupt_or_unverified_private_preferences_are_never_replaced(tmp_path):
    issuers = _held(tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in issuers)
    watch._save(tmp_path, ids, {ids[0]: "revenue"}, None)
    path = _path(tmp_path)
    packet = json.loads(path.read_bytes())
    packet["sha256"] = "0" * 64
    path.write_text(json.dumps(packet))
    app = _open(tmp_path, issuers)
    assert app.warning and not app.button
    assert json.loads(path.read_bytes()) == packet


@pytest.mark.parametrize("name", ("STOCK_RESEARCH_WORKSPACE_ID", "COMMERCIAL_RESEARCH_MODE"))
def test_no_private_reads_or_writes_outside_local_research(monkeypatch, name):
    monkeypatch.setenv(name, "true")
    watch.render_kpi_review(None, (FICT,), {}, today=NOW.date(), profile_key="local",
                            project_root=None, inventories={})
    with pytest.raises(ValueError):
        watch._save(None, (KEY,), {KEY: "revenue"}, None)
