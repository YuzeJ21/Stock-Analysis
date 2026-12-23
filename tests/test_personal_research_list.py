"""The personal list keeps exact issuer scope, and inbox checks only saved evidence."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src import personal_research_list as research_list
from src.online_company_search import ONLINE_COMPANY_SESSION_KEY, SEC_ASSOCIATION_URL
from src.online_research_context_store import save_research_context
from src.sec_review_disposition import SUPPORTED_DISPOSITION_COMPANIES


def search_session(*candidates):
    return {ONLINE_COMPANY_SESSION_KEY: dict(status="ready", source_url=SEC_ASSOCIATION_URL,
        observed_at="2026-11-20T12:00:00Z", payload_sha256="a" * 64,
        candidates=[dict(ticker=ticker, cik=cik, title=ticker + " company", ambiguous=ambiguous)
                    for ticker, cik, ambiguous in candidates])}


def add_reviewed(root, ticker, profile="local"):
    return research_list.add_research_issuer(profile, ticker, SUPPORTED_DISPOSITION_COMPANIES[ticker], {}, project_root=root)


def _inbox_app():
    from pathlib import Path
    import streamlit as st
    from src.personal_research_list_ui import render_filing_inbox, render_personal_research_list

    root = Path(st.session_state["test_root"])
    profile_key = st.session_state.get("test_profile", "local")
    render_personal_research_list(st, profile_key, project_root=root)
    render_filing_inbox(st, profile_key, project_root=root)


def _discover_app():
    import streamlit as st
    from src.dashboard import render_online_company_search

    with st.container(key="discover-lookup"):
        search, _ = st.columns((1.7, 1), gap="large")
        results = st.empty()
        with search:
            render_online_company_search(saved_tickers=tuple, discover_results=results)


def test_discover_keeps_exact_match_and_identity_when_other_companies_follow():
    app = AppTest.from_function(_discover_app, default_timeout=20)
    matches = search_session(("FICT", "0000001234", False), ("FICTB", "0000001234", False),
                             ("HELD", "0000002345", True), ("OTHER", "0000009999", False))
    app.session_state[ONLINE_COMPANY_SESSION_KEY] = dict(matches[ONLINE_COMPANY_SESSION_KEY], query="FICT")
    app.run()
    assert not app.exception
    actions = [button for button in app.button if button.label.startswith("Open ")]
    assert [button.label for button in actions] == [
        "Open FICT company evidence", "Open FICTB company evidence", "Open OTHER company evidence",
    ]
    markup = "\n".join(row.value for row in app.markdown)
    assert "SEC CIK 0000001234" in markup and "SEC CIK 0000009999" in markup
    assert "Ambiguous SEC association" in markup
    actions[0].click().run()
    assert not app.exception
    assert app.query_params == dict(mode=["research"], page=["company-workbench"], ticker=["FICT"], online=["1"])


def _launchpad_app():
    from pathlib import Path
    from types import SimpleNamespace
    import streamlit as st
    from src import dashboard
    from src.personal_research_list_ui import render_personal_research_list

    if st.query_params.get("page") == "company-workbench":
        dashboard.render_company_workbench(None, SimpleNamespace(profile_key="local"), {}, None)
    else:
        dashboard.render_online_company_search(profile_key="local")
        render_personal_research_list(st, "local", project_root=Path(st.session_state["test_root"]))


def test_local_list_starts_empty_and_profile_scopes_never_leak(tmp_path):
    assert research_list.load_research_list("local", project_root=tmp_path) == ()
    choices, held = research_list.research_issuer_choices("local", {}, project_root=tmp_path)
    assert {row.ticker for row in choices} == set(SUPPORTED_DISPOSITION_COMPANIES)
    assert not held and not list(tmp_path.iterdir())

    saved = add_reviewed(tmp_path, "AMD")
    assert [row.sec_cik for row in saved] == [SUPPORTED_DISPOSITION_COMPANIES["AMD"]]
    assert add_reviewed(tmp_path, "AMD") == saved
    assert research_list.load_research_list("default", project_root=tmp_path) == ()
    assert [row.ticker for row in add_reviewed(tmp_path, "DUK", profile="default")] == ["DUK"]
    assert research_list.remove_research_issuer("local", saved[0].sec_cik, project_root=tmp_path) == ()
    assert research_list.remove_research_issuer("local", saved[0].sec_cik, project_root=tmp_path) == ()
    assert [row.ticker for row in research_list.load_research_list("default", project_root=tmp_path)] == ["DUK"]
    store = tmp_path / "outputs/local/personal-research-lists"
    assert store.stat().st_mode & 0o777 == 0o700
    assert all(file.stat().st_mode & 0o777 == 0o600 for file in store.iterdir())


def test_verified_search_identity_owns_the_list_row(tmp_path):
    session = search_session(("FICT", "0000001234", False), ("HELD", "0000009999", True),
                             ("FIC.A", "0000001234", False))
    with pytest.raises(ValueError, match="does not match"):
        research_list.add_research_issuer("local", "FICT", "0000009999", session, project_root=tmp_path)
    with pytest.raises(ValueError, match="does not match"):
        research_list.add_research_issuer("local", "HELD", "0000009999", session, project_root=tmp_path)
    saved = research_list.add_research_issuer("local", "FICT", "0000001234", session, project_root=tmp_path)
    assert saved[0].origin == "sec_directory"
    with pytest.raises(ValueError, match="different ticker"):
        research_list.add_research_issuer("local", "FIC.A", "0000001234", session, project_root=tmp_path)
    assert research_list.load_research_list("local", project_root=tmp_path) == saved


def test_tracked_launchpad_opens_the_latest_exact_saved_snapshot_without_refresh(tmp_path, monkeypatch):
    from src import company_workbench_ui, dashboard, online_research_context_store
    from test_archive_filing_pair import CIK, _context

    monkeypatch.setattr(online_research_context_store, "PROJECT_ROOT", tmp_path)
    def unexpected_provider_access(*args, **kwargs):
        pytest.fail("launching saved evidence requested a provider")
    monkeypatch.setattr(dashboard, "search_sec_company_candidates", unexpected_provider_access)
    monkeypatch.setattr(company_workbench_ui, "load_workbench_observations", unexpected_provider_access)
    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    save_research_context({**_context(), "profile_key": "local"}, **scope)
    latest = save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)

    at = AppTest.from_function(_launchpad_app)
    at.session_state["test_root"] = str(tmp_path)
    at.session_state["personal-research-list"] = True
    at.run()
    assert not at.exception
    assert any("Saved Workbench snapshot" in item.value and "2026-09-30" in item.value for item in at.caption)
    at.button(key="tracked-research-open:" + CIK).click().run()
    assert not at.exception
    assert at.query_params["research_cik"] == [CIK]
    assert at.query_params["ticker"] == ["FICT"]
    assert at.query_params["research_snapshot"] == [latest["snapshot_id"]]
    assert at.query_params["section"] == ["overview"]
    assert any("Historical replay" in item.value for item in at.info)


def test_tracked_launchpad_prefills_search_without_fetch_and_preserves_remove(tmp_path, monkeypatch):
    from src import dashboard

    monkeypatch.setattr(dashboard, "BASE_DIR", tmp_path)
    monkeypatch.setattr(dashboard, "search_sec_company_candidates",
                        lambda *args, **kwargs: pytest.fail("unexpected SEC search"))
    tracked, = add_reviewed(tmp_path, "AMD")
    wrong_cik = "0000009999"
    at = AppTest.from_function(_launchpad_app)
    at.session_state["test_root"] = str(tmp_path)
    at.session_state["personal-research-list"] = True
    at.session_state[ONLINE_COMPANY_SESSION_KEY] = search_session(("AMD", wrong_cik, False))[ONLINE_COMPANY_SESSION_KEY]
    at.session_state["online-company-query"] = "Another company"
    at.query_params["page"] = "discover"
    at.run()
    assert not at.exception
    assert any("different CIK" in item.value for item in at.caption)
    assert not any(node.key == "tracked-research-open:" + tracked.sec_cik for node in at.button)
    at.button(key="tracked-research-search:" + tracked.sec_cik).click().run()
    assert not at.exception
    assert at.query_params["page"] == ["discover"]
    assert "online" not in at.query_params and "ticker" not in at.query_params
    assert at.text_input(key="online-company-query").value == "AMD"
    assert ONLINE_COMPANY_SESSION_KEY not in at.session_state
    assert any(f"CIK {tracked.sec_cik}" in item.value for item in at.text)
    assert any(f"CIK {tracked.sec_cik}" in item.value for item in at.caption)
    at.session_state[ONLINE_COMPANY_SESSION_KEY] = dict(
        search_session(("AMD", wrong_cik, False))[ONLINE_COMPANY_SESSION_KEY], query="AMD",
    )
    at.run()
    assert not any(b.label == "Open AMD company evidence" for b in at.button)
    assert any("Check the company in Monitor" in item.value for item in at.warning)

    at.selectbox(key="remove-research-issuer:local").select(tracked).run()
    at.button(key="personal-research-list-remove:local").click().run()
    assert not at.exception
    assert research_list.load_research_list("local", project_root=tmp_path) == ()


def test_tracked_workbench_rechecks_search_and_never_falls_back_to_ticker(tmp_path, monkeypatch):
    from src import dashboard
    from src.personal_research_list_ui import TRACKED_SEARCH_KEY, TrackedSearch
    from tests.test_research_mode_dashboard_contract import _capture_integrated_company_route

    query, context, view, _, calls = _capture_integrated_company_route(monkeypatch)
    monkeypatch.setattr(dashboard, "BASE_DIR", tmp_path)
    monkeypatch.setattr(dashboard, "render_research_workspace_header", lambda *a, **kw: None)
    monkeypatch.setattr(dashboard, "search_sec_company_candidates", lambda *a, **kw: pytest.fail("ticker-only lookup"))
    issuer, = add_reviewed(tmp_path, "AMD", profile=context.profile_key)
    query.update(ticker="AMD", online="1")
    session = dashboard.st.session_state
    session[TRACKED_SEARCH_KEY] = TrackedSearch(context.profile_key, issuer)
    for cik in (issuer.sec_cik, "0000009999", None):
        if cik:
            session[ONLINE_COMPANY_SESSION_KEY] = dict(
                search_session(("AMD", cik, False))[ONLINE_COMPANY_SESSION_KEY], query="AMD",
            )
        else:
            session.pop(ONLINE_COMPANY_SESSION_KEY)
        view.clear()
        calls.clear()
        dashboard.render_company_workbench(None, context, {}, object())
        if cik == issuer.sec_cik:
            assert view["online_candidate"]["cik"] == issuer.sec_cik
        else:
            assert not view and any("Online SEC identity is unavailable" in value for _, value in calls)


def test_tracked_launchpad_withholds_wrong_issuer_wrong_profile_and_ambiguous_search(tmp_path):
    from test_online_research_context_store import context

    ticker, cik, different_cik = "FICT", "0000001234", "0000009999"
    states = search_session((ticker, cik, False))
    tracked, = research_list.add_research_issuer("local", ticker, cik, states, project_root=tmp_path)
    for profile_key, sec_cik in (("default", cik), ("local", different_cik)):
        scope = dict(profile_key=profile_key, ticker=ticker, sec_cik=sec_cik)
        save_research_context(context(**scope), **scope, project_root=tmp_path)

    ambiguous = search_session((ticker, cik, False), (ticker, different_cik, False))
    access = research_list.tracked_research_access("local", tracked, ambiguous, project_root=tmp_path)
    assert access.status == "search_ambiguous" and access.workbench_query is None
    assert not access.period_end and not access.observed_at
    assert research_list.tracked_research_access("local", tracked, states, project_root=tmp_path).status == "search_match"
    assert research_list.tracked_research_access("default", tracked, {}, project_root=tmp_path).status == "snapshot"


def test_tracked_launchpad_distinguishes_damaged_store_and_uses_exact_saved_notes_or_review(tmp_path):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from src.sec_research_review import capture_review, save_review
    from test_company_research_notes import entry
    from test_multi_company_sec_review import issuer_view
    from test_online_research_context_store import context, snapshot_path

    tracked, = add_reviewed(tmp_path, "AMD")
    scope = dict(profile_key="local", ticker=tracked.ticker, sec_cik=tracked.sec_cik)
    packet = save_research_context(context(**scope), **scope, project_root=tmp_path)
    snapshot_path(tmp_path, packet).write_text("{}")
    held = research_list.tracked_research_access("local", tracked, {}, project_root=tmp_path)
    assert held.workbench_query is None and held.unavailable_evidence == ("Workbench snapshots",)

    notes = notes_paths(CompanyNotesScope(**scope), project_root=tmp_path)
    append_journal_entry(notes.journal, entry("local", tracked.ticker))
    exact = research_list.tracked_research_access("local", tracked, {}, project_root=tmp_path)
    assert exact.status == "notes"
    assert exact.workbench_query == dict(mode="research", page="company-workbench", ticker="AMD", section="notes",
                                        notes_cik=tracked.sec_cik)
    assert exact.unavailable_evidence == held.unavailable_evidence

    receipt = capture_review(issuer_view(), profile_key="local", saved_at="2026-11-02T22:00:00Z")
    save_review(receipt, tmp_path)
    exact = research_list.tracked_research_access("local", tracked, {}, project_root=tmp_path)
    assert exact.status == "review" and exact.period_end == receipt["period_end"]
    assert exact.workbench_query["notes_cik"] == receipt["sec_cik"]


def test_list_limit_and_concurrent_updates(tmp_path):
    entries = [(f"FICT{i}", f"{i + 1:010}", False) for i in range(11)]
    session = search_session(*entries)
    def add(data):
        ticker, cik, _ = data
        return research_list.add_research_issuer("local", ticker, cik, session, project_root=tmp_path)

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(add, entries[:10]))
    with pytest.raises(ValueError, match="full"):
        add(entries[10])
    stored = research_list.load_research_list("local", project_root=tmp_path)
    assert {row.ticker for row in stored} == {row[0] for row in entries[:10]}
    assert len(stored) == research_list.MAX_TRACKED_ISSUERS


def test_failed_publication_keeps_prior_list_and_cleans_partial_file(tmp_path, monkeypatch):
    saved = add_reviewed(tmp_path, "AMD")
    with monkeypatch.context() as patch:
        def failed(*args, **kwargs):
            raise OSError("write interrupted")
        patch.setattr(research_list.os, "replace", failed)
        with pytest.raises(OSError, match="interrupted"):
            add_reviewed(tmp_path, "NEM")
    assert research_list.load_research_list("local", project_root=tmp_path) == saved
    directory = tmp_path / "outputs/local/personal-research-lists"
    assert sorted(file.name for file in directory.iterdir()) == ["local.json"]
    assert len(add_reviewed(tmp_path, "NEM")) == 2


def test_demo_hosted_and_invalid_research_list_bytes_are_held(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="local research profile"):
        research_list.load_research_list("demo", project_root=tmp_path)
    with monkeypatch.context() as patch:
        patch.setenv("STOCK_RESEARCH_ACCESS_MODE", "workspace")
        with pytest.raises(ValueError, match="local research profile"):
            research_list.load_research_list("local", project_root=tmp_path)
    add_reviewed(tmp_path, "AMD")
    store = tmp_path / "outputs/local/personal-research-lists/local.json"
    store.write_bytes(store.read_bytes().replace(b"AMD", b"DUK"))
    with pytest.raises(ValueError, match="scope"):
        research_list.load_research_list("local", project_root=tmp_path)


def test_verified_retained_snapshot_exact_pair_and_no_baseline(tmp_path):
    from test_archive_filing_pair import CIK, _context

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    before = save_research_context({**_context(), "profile_key": "local"}, **scope)
    choices, held = research_list.research_issuer_choices("local", {}, project_root=tmp_path)
    assert any(row.ticker == "FICT" and row.origin == "saved_research" for row in choices)
    assert not held
    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    first, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert first.status == "one_saved_filing" and first.baseline is None
    assert first.workbench_query["research_snapshot"] == before["snapshot_id"]
    after = save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
    paths_before = {path: path.read_bytes() for path in tmp_path.rglob("*.json")}
    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.status == "exact_pair" and row.issuer.sec_cik == CIK
    assert row.current.period_end == "2026-09-30" and row.baseline.period_end == "2026-06-30"
    assert row.current.source_url.startswith("https://www.sec.gov/Archives/edgar/data/")
    assert row.workbench_query["research_snapshot"] == after["snapshot_id"]
    assert row.workbench_query["research_baseline"] == before["snapshot_id"]
    assert row.comparison.basis == "quarter_over_quarter"
    fields = {figure.field: figure for figure in row.comparison.figures}
    assert (fields["revenue"].previous, fields["revenue"].current, fields["revenue"].status) == (
        "USD 1,234,000,000", "USD 1,500,000,000", "increased")
    assert fields["operating_income"].status == "unchanged"
    assert fields["cash_from_operations"].previous is None and fields["cash_from_operations"].current is None
    assert fields["cash_from_operations"].reason == "Both filings report only a year-to-date figure"
    assert {path: path.read_bytes() for path in tmp_path.rglob("*.json")} == paths_before


@pytest.mark.parametrize(("changes", "status"), [
    ({}, "same_filing"),
    ({"accessionNumber": "0000001234-26-000002"}, "ordering_unverified"),
    ({"primaryDocument": "different.htm"}, "ordering_unverified"),
    ({"form": "10-K/A"}, "ordering_unverified"),
    ({"reportDate": "2024-12-31"}, "ordering_unverified"),
    ({"acceptanceDateTime": "2026-03-01T12:00:01Z"}, "ordering_unverified"),
])
def test_saved_filing_comparison_normalizes_only_the_utc_acceptance_instant(tmp_path, changes, status):
    from datetime import timedelta

    from src.online_filing_context import build_filing_inventory
    from test_online_filing_context import CIK, NOW, _filing, _profile, _receipt
    from test_online_research_context_store import context

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK)
    before = _filing()
    after = {**before, "acceptanceDateTime": "2026-03-01T12:00:00+00:00", **changes}
    for day, filing in enumerate((before, after)):
        observed_at = NOW + timedelta(days=day)
        receipt = _receipt(_profile([filing]))
        receipt["observed_at"] = observed_at.isoformat().replace("+00:00", "Z")
        inventory = build_filing_inventory(receipt, ticker="FICT", expected_cik=CIK, as_of=observed_at)
        assert inventory["status"] == "inspection_only"
        snapshot = save_research_context(context(**scope, observed_at=inventory["observed_at"],
            filing_inventory=inventory), **scope, project_root=tmp_path)

    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.status == status
    assert row.workbench_query["research_snapshot"] == snapshot["snapshot_id"]
    item = research_list.filing_review_item(row.issuer, row, research_list.FilingFollowUps())
    if status == "same_filing":
        assert item is None
    else:
        assert item.held_status == status


def test_unqualified_saved_snapshot_cannot_supply_issuer_identity(tmp_path):
    from test_online_research_context_store import context

    data = context(profile_key="local")
    save_research_context(data, profile_key="local", ticker=data["ticker"], sec_cik=data["sec_cik"],
                          project_root=tmp_path)
    choices, held = research_list.research_issuer_choices("local", {}, project_root=tmp_path)
    assert all(row.ticker != data["ticker"] for row in choices)
    assert held


def test_awaiting_baselines_and_damaged_issuers_stay_independent(tmp_path, monkeypatch):
    from src.sec_research_review import capture_review, save_review
    from test_sec_research_review import view

    before = capture_review(view(), profile_key="local", saved_at="2026-11-02T22:00:00Z")
    after = capture_review(view(), profile_key="local", saved_at="2026-11-02T22:01:00Z")
    save_review(before, tmp_path)
    save_review(after, tmp_path)
    add_reviewed(tmp_path, "NEM")
    add_reviewed(tmp_path, "AMD")
    add_reviewed(tmp_path, "DUK")

    real_load = research_list.list_research_contexts
    def load(**scope):
        if scope["ticker"] == "AMD":
            raise ValueError("damaged snapshot")
        return real_load(**scope)
    monkeypatch.setattr(research_list, "list_research_contexts", load)
    rows = {row.issuer.ticker: row for row in research_list.check_saved_filing_inbox("local", project_root=tmp_path)}
    assert rows["AMD"].status == "unavailable"
    assert rows["DUK"].status == "no_saved_filing"
    same = rows["NEM"]
    assert same.status == "same_filing"
    assert same.current.period_end == before["period_end"]
    assert same.workbench_query["sec_pair"] == before["receipt_id"] + "." + after["receipt_id"]


def test_user_add_is_explicit_and_saved_evidence_reads_without_provider_calls(tmp_path, monkeypatch):
    from src import personal_filing_check

    monkeypatch.setenv("SEC_USER_AGENT", "Test contact researcher@example.invalid")
    for fetch in ("fetch_sec_json_receipt", "fetch_online_company_prices"):
        monkeypatch.setattr(personal_filing_check, fetch,
                            lambda *args, **kwargs: pytest.fail("unexpected provider request"))
    at = AppTest.from_function(_inbox_app)
    at.session_state["test_root"] = str(tmp_path)
    at.session_state["personal-research-list"] = True
    at.run()
    assert not at.exception and not list(tmp_path.iterdir())
    assert at.button(key="personal-filing-inbox-discover:local")
    options, _ = research_list.research_issuer_choices("local", {}, project_root=tmp_path)
    at.selectbox(key="add-research-issuer:local").select(options[0]).run()
    assert not list(tmp_path.iterdir())
    at.button(key="personal-research-list-add:local").click().run()
    assert not at.exception
    assert research_list.load_research_list("local", project_root=tmp_path) == (options[0],)
    assert not any("No verified filing saved" in item.value for item in at.markdown)
    assert not any(button.key == "personal-filing-inbox-check:local:submit" for button in at.button)
    at.session_state["filing-inbox-evidence-details"] = True
    at.run()
    assert not at.exception
    assert any("No verified filing saved" in item.value for item in at.markdown)


@pytest.mark.parametrize("conflicting_concept", [False, True])
def test_annual_figures_use_reviewed_basis_and_preserve_withheld_fields(tmp_path, conflicting_concept, monkeypatch):
    from src.sec_research_review import capture_review, save_review
    from test_multi_company_sec_review import issuer_view

    before = capture_review(issuer_view(), profile_key="local", saved_at="2026-11-02T22:00:00Z")
    later = issuer_view()
    later["companyfacts_identity"]["payload_sha256"] = "c" * 64
    later["approved_direct_fields"][0]["value"] = 120
    if conflicting_concept:
        later["approved_direct_fields"][0]["concept"] = "SalesRevenueNet"
    after = capture_review(later, profile_key="local", saved_at="2026-11-02T22:01:00Z")
    for packet in (before, after):
        save_review(packet, tmp_path)
    add_reviewed(tmp_path, "AMD")

    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.status == "same_filing"
    assert row.comparison.basis == "same_period_annual"
    figures = {figure.field: figure for figure in row.comparison.figures}
    queue_item = research_list.filing_review_item(row.issuer, row, research_list.FilingFollowUps())
    assert queue_item.new_filing is None and queue_item.workbench_query == row.workbench_query
    if conflicting_concept:
        assert figures["revenue"].reason == "concept_mismatch"
        assert all(figure.previous is None and figure.current is None for figure in figures.values())
        assert not queue_item.changed_fields and set(queue_item.held_fields) == set(figures)
    else:
        assert (figures["revenue"].previous, figures["revenue"].current) == ("USD 100", "USD 120")
        assert figures["revenue"].status == "changed"
        assert figures["operating_income"].status == "unchanged"
        assert queue_item.changed_fields == ("revenue",) and not queue_item.held_fields
        assert row.current.filing_url.endswith(after["accession"] + "-index.html")

        def snapshot_failed(**scope):
            raise ValueError("damaged online snapshot")
        monkeypatch.setattr(research_list, "list_research_contexts", snapshot_failed)
        assert research_list.check_saved_filing_inbox("local", project_root=tmp_path) == (row,)


def test_native_figure_comparison_keeps_reported_precision_and_omits_a_held_concept(tmp_path):
    from test_native_filing_pair import _contexts

    before, after = _contexts()
    ticker, cik = before["ticker"], before["sec_cik"]
    scope = dict(profile_key="local", ticker=ticker, sec_cik=cik, project_root=tmp_path)
    for context in (before, after):
        save_research_context({**context, "profile_key": "local"}, **scope)
    research_list.add_research_issuer("local", ticker, cik, search_session((ticker, cik, False)), project_root=tmp_path)
    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.comparison.basis == "same_quarter"
    fields = {figure.field: figure for figure in row.comparison.figures}
    income = fields["operating_income"]
    assert (income.previous, income.current) == ("123 TWD million", "123,164 TWD thousand")
    assert income.status == "agrees_at_baseline_precision"
    assert fields["revenue"].previous is None and fields["revenue"].current is None
    assert fields["revenue"].reason == "Filing field definitions differ"


def test_monitor_shows_the_exact_saved_review_before_opening_filing_details(tmp_path, monkeypatch):
    from src import personal_filing_check, personal_research_list_ui
    from test_archive_filing_pair import CIK, _context

    for fetch in ("fetch_sec_json_receipt", "fetch_online_company_prices"):
        monkeypatch.setattr(personal_filing_check, fetch,
                            lambda *args, **kwargs: pytest.fail("unexpected provider request"))
    saved_checks = []
    def check_saved_once(profile_key, *, project_root):
        saved_checks.append(profile_key)
        return research_list.check_saved_filing_inbox(profile_key, project_root=project_root)
    monkeypatch.setattr(personal_research_list_ui, "check_saved_filing_inbox", check_saved_once)
    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    before = save_research_context({**_context(), "profile_key": "local"}, **scope)
    after = save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    retained = {path: path.read_bytes() for path in tmp_path.rglob("*.json")}
    at = AppTest.from_function(_inbox_app)
    at.session_state["test_root"] = str(tmp_path)
    at.run()
    assert not at.exception and not at.table
    assert saved_checks == ["local"]
    assert at.button(key="filing-review-evidence:" + CIK)
    captions = [item.value for item in at.caption]
    assert any("New filing in saved evidence · 10-Q filed 2026-10-29" in value for value in captions)
    assert "Comparable figures changed · Revenue" in captions
    assert "Figures held · Cash from operations, Capital expenditures" in captions
    assert any(item.label == "Saved filing figures, sources, and questions" for item in at.expander)
    assert not any(button.key == "filing-inbox-workbench:" + CIK for button in at.button)
    at.session_state["filing-inbox-evidence-details"] = True
    at.run()
    assert not at.exception
    assert saved_checks == ["local", "local"]
    table = at.table[0].value.set_index("Reported figure")
    assert table.loc["Revenue", "Previous"] == "USD 1,234,000,000"
    assert table.loc["Revenue", "Current"] == "USD 1,500,000,000"
    assert table.loc["Operating income", "Comparison"] == "Unchanged"
    assert table.loc["Cash from operations", "Current"] == "—"
    assert any("2026-04-01 through 2026-06-30" in item.value for item in at.caption)
    assert any("2026-07-01 through 2026-09-30" in item.value for item in at.caption)
    assert at.button(key="filing-inbox-workbench:" + CIK).label == "Reopen exact filing pair"
    at.button(key="filing-review-evidence:" + CIK).click().run()
    assert at.query_params["research_cik"] == [CIK]
    assert at.query_params["research_baseline"] == [before["snapshot_id"]]
    assert at.query_params["research_snapshot"] == [after["snapshot_id"]]
    assert {path: path.read_bytes() for path in tmp_path.rglob("*.json")} == retained


def test_review_queue_rejects_another_scope_and_revalidates_after_list_edits(tmp_path):
    from test_archive_filing_pair import CIK, _context

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    save_research_context({**_context(), "profile_key": "local"}, **scope)
    save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
    issuer, = research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    separate_issuer = replace(issuer, sec_cik="0000005678")
    assert research_list.filing_review_item(separate_issuer, row, research_list.FilingFollowUps()) is None

    at = AppTest.from_function(_inbox_app)
    at.session_state["test_root"] = str(tmp_path)
    at.session_state["personal-research-list"] = True
    at.run()
    assert not at.exception and at.button(key="filing-review-evidence:" + CIK)
    at.selectbox(key="remove-research-issuer:local").select(issuer).run()
    at.button(key="personal-research-list-remove:local").click().run()
    assert not at.exception and at.button(key="personal-filing-inbox-discover:local")
    assert not any(button.key == "filing-review-evidence:" + CIK for button in at.button)
    at.selectbox(key="add-research-issuer:local").select(issuer).run()
    at.button(key="personal-research-list-add:local").click().run()
    assert not at.exception and at.button(key="filing-review-evidence:" + CIK)


def test_monitor_recovers_exact_historical_pair_after_a_save_without_filing_metadata(tmp_path, monkeypatch):
    from src import personal_filing_check
    from src.online_research_tools import build_online_research_context
    from test_archive_filing_pair import CIK, OBSERVED, _context, _financial
    from test_online_research_context_store import snapshot_path

    for fetch in ("fetch_sec_json_receipt", "fetch_online_company_prices"):
        monkeypatch.setattr(personal_filing_check, fetch,
                            lambda *args, **kwargs: pytest.fail("unexpected provider request"))
    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    before = save_research_context({**_context(), "profile_key": "local"}, **scope)
    after = save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
    issuer, = research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    financial = _financial()
    del financial["filing_inventory"]
    assert financial["companyfacts_identity"]["status"] == "source_matched"
    partial = build_online_research_context(financial, {}, ticker="FICT", profile_key="local", as_of=OBSERVED)
    assert partial["filing_inventory"]["status"] == "withheld"
    latest = save_research_context(partial, **scope)
    retained = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    item = research_list.filing_review_item(issuer, row, research_list.FilingFollowUps())
    assert row.status == "historical_pair"
    assert row.saved_inventory.inventory == after["context"]["filing_inventory"]
    assert item.new_filing is None and not item.changed_fields and not item.held_fields
    assert item.workbench_query["research_snapshot"] == after["snapshot_id"]
    assert item.workbench_query["research_baseline"] == before["snapshot_id"]
    assert item.workbench_query["research_cik"] == CIK
    assert item.workbench_query["ticker"] == "FICT"
    latest_route = research_list.tracked_research_access("local", issuer, {}, project_root=tmp_path)
    assert latest_route.workbench_query["research_snapshot"] == latest["snapshot_id"]

    at = AppTest.from_function(_inbox_app)
    at.session_state["test_root"] = str(tmp_path)
    at.run()
    assert not at.exception
    assert any("Latest snapshot" in c.value and "historical" in c.value for c in at.caption)
    assert not any("New filing in saved evidence" in c.value or "Comparable figures changed" in c.value
                   for c in at.caption)
    at.session_state["filing-inbox-evidence-details"] = True
    at.run()
    assert not at.exception and not at.table
    assert at.button(key="filing-inbox-workbench:" + CIK).label == "Reopen historical filing pair"
    replay = "filing-review-evidence:" + CIK
    at.button(key=replay).click().run()
    assert not at.exception
    assert dict(at.query_params) == {key: [value] for key, value in item.workbench_query.items()}
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == retained

    snapshot_path(tmp_path, after).write_bytes(b"{}")
    at.run()
    assert not at.exception and not any(b.key == replay for b in at.button)
    assert any("could not be verified" in c.value for c in at.caption)


def test_monitor_does_not_skip_a_newer_verified_inventory_to_find_a_historical_pair(tmp_path):
    from test_archive_filing_pair import CIK, _context
    from test_online_filing_context import _inventory
    from test_online_research_context_store import context

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    for later in (False, True):
        save_research_context({**_context(later=later), "profile_key": "local"}, **scope)
    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    inventory = _inventory()
    save_research_context(context(profile_key="local", filing_inventory=inventory,
                                  observed_at=inventory["observed_at"]), **scope)
    save_research_context(context(profile_key="local", filing_inventory=None), **scope)
    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.saved_inventory.inventory == inventory
    assert row.status != "historical_pair"
    assert not row.workbench_query or "research_baseline" not in row.workbench_query


def test_older_observation_saved_last_cannot_reinstate_an_exact_pair(tmp_path):
    from test_archive_filing_pair import CIK, _context
    from test_online_filing_context import _filing, _inventory
    from test_online_research_context_store import context

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    save_research_context(dict(_context(), profile_key="local"), **scope)
    issuer, = research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    amendment = _inventory([_filing(), _filing("2026-09-30", "2026-11-03", "0000001234-26-000038", "10-Q/A")])
    save_research_context(context(profile_key="local", observed_at=amendment["observed_at"],
                                  filing_inventory=amendment), **scope)
    latest = save_research_context(dict(_context(later=True), profile_key="local"), **scope)

    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.saved_inventory.inventory == amendment
    assert row.status == "ordering_unverified" and row.comparison is None and row.current is None
    item = research_list.filing_review_item(issuer, row, research_list.FilingFollowUps())
    assert item.new_filing is None and not item.changed_fields
    assert item.workbench_query["research_snapshot"] == latest["snapshot_id"]
    assert "research_baseline" not in item.workbench_query


def test_filing_restrictions_outlast_the_ten_save_comparison_window(tmp_path):
    from test_archive_filing_pair import CIK, _context
    from test_online_research_context_store import context

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    save_research_context(dict(_context(), profile_key="local"), **scope)
    after = save_research_context(dict(_context(later=True), profile_key="local"), **scope)
    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    for i in range(10):
        save_research_context(context(profile_key="local", filing_inventory=None,
                                      notes={"thesis": f"Observation {i}"}), **scope)
    row, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.saved_inventory.inventory == after["context"]["filing_inventory"]
    assert row.status != "historical_pair" and row.comparison is None and row.current is None
    assert not row.workbench_query or "research_baseline" not in row.workbench_query


def test_inventory_order_uses_verified_observation_times_and_respects_both_cutoffs(monkeypatch):
    from datetime import timedelta
    from src.online_research_context_store import _snapshot
    from test_archive_filing_pair import CIK, _context
    from test_online_filing_context import NOW, _inventory
    from test_online_research_context_store import context

    issuer = research_list.TrackedIssuer("FICT", CIK, "Fictional company", "saved_research")
    older = _snapshot(_context())
    inventory = _inventory()
    recent = _snapshot(context(filing_inventory=inventory, observed_at=inventory["observed_at"]))
    pick = research_list.latest_saved_filing_inventory
    assert pick([older, recent], replace(issuer, sec_cik="0000009999")) is None
    assert pick([older, recent], replace(issuer, ticker="OTHER")) is None
    assert pick([older, recent], issuer, as_of=NOW - timedelta(days=1)) == older["context"]["filing_inventory"]
    assert pick([_snapshot(context(filing_inventory=inventory))], issuer, as_of=NOW) is None
    corrupt = _snapshot(context(filing_inventory=dict(inventory, packet_digest="0" * 64),
                                observed_at=inventory["observed_at"]))
    assert pick([corrupt, older], issuer) == older["context"]["filing_inventory"]

    validated = []
    validate = research_list.validated_filing_inventory

    def counted(candidate, **kwargs):
        validated.append(candidate)
        return validate(candidate, **kwargs)

    monkeypatch.setattr(research_list, "validated_filing_inventory", counted)
    assert pick([recent, older], issuer) == inventory
    assert validated == [inventory]


def test_review_queue_revalidates_changed_saved_files_and_keeps_profiles_separate(tmp_path, monkeypatch):
    from src import personal_filing_check
    from test_archive_filing_pair import CIK, _context
    from test_online_research_context_store import snapshot_path

    for fetch in ("fetch_sec_json_receipt", "fetch_online_company_prices"):
        monkeypatch.setattr(personal_filing_check, fetch,
                            lambda *args, **kwargs: pytest.fail("unexpected provider request"))
    ticker = "FICT"
    scope = dict(profile_key="local", ticker=ticker, sec_cik=CIK, project_root=tmp_path)
    save_research_context({**_context(), "profile_key": "local"}, **scope)
    current = save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
    research_list.add_research_issuer("local", ticker, CIK, {}, project_root=tmp_path)
    research_list.add_research_issuer("default", ticker, CIK, search_session((ticker, CIK, False)),
                                      project_root=tmp_path)
    path = snapshot_path(tmp_path, current)
    before = path.read_bytes()
    replay_key = "filing-review-evidence:" + CIK

    at = AppTest.from_function(_inbox_app)
    at.session_state["test_root"] = str(tmp_path)
    at.run()
    assert not at.exception and at.button(key=replay_key)
    at.session_state["test_profile"] = "default"
    at.run()
    assert not at.exception and not any(button.key == replay_key for button in at.button)

    at.session_state["test_profile"] = "local"
    path.write_bytes(b"{}")
    corrupt = {file: file.read_bytes() for file in tmp_path.rglob("*.json")}
    at.run()
    assert not at.exception and not any(button.key == replay_key for button in at.button)
    assert any("Saved filing evidence could not be verified" in item.value for item in at.caption)
    assert {file: file.read_bytes() for file in tmp_path.rglob("*.json")} == corrupt

    path.write_bytes(before)
    at.run()
    assert not at.exception and at.button(key=replay_key)
    assert path.read_bytes() == before


def test_review_queue_reconciles_cached_sec_check_with_current_saved_evidence(tmp_path, monkeypatch):
    from src import monitor_brief_ui, personal_filing_check, personal_refresh_store
    from src.online_company_prices import price_source_url
    from src.online_filing_context import build_filing_inventory
    from test_online_filing_context import CIK, NOW, PROFILE, _filing, _profile, _receipt
    from test_online_research_context_store import context, snapshot_path
    from test_personal_filing_check import CLOSE_CHECK_TIME, _price_response, response

    ticker = "FICT"
    scope = dict(profile_key="local", ticker=ticker, sec_cik=CIK, project_root=tmp_path)
    old_annual = _filing()
    old_quarter = _filing("2026-09-30", "2026-11-02", "0000001234-26-000002", "10-Q")
    inventory = build_filing_inventory(_receipt(_profile([old_annual, old_quarter])),
                                       ticker=ticker, expected_cik=CIK, as_of=NOW)
    saved_context = context(profile_key="local", observed_at=inventory["observed_at"], filing_inventory=inventory)
    save_research_context(saved_context, **scope)
    research_list.add_research_issuer("local", ticker, CIK, {}, project_root=tmp_path)
    research_list.add_research_issuer("default", ticker, CIK, search_session((ticker, CIK, False)), project_root=tmp_path)
    retained = {path: path.read_bytes() for path in tmp_path.rglob("*.json")}

    new_annual = _filing("2025-12-31", "2026-11-08", "0000001234-26-000003", "10-K/A")
    new_quarter = _filing("2026-09-30", "2026-11-09", "0000001234-26-000004", "10-Q/A")
    current_report = _filing("", "2026-11-10", "0000001234-26-000005", "8-K")
    calls = []

    def fetch_sec(url, agent):
        calls.append(url)
        return response([new_annual, new_quarter, current_report])(url, agent)

    def fetch_price(url):
        calls.append(url)
        return _price_response()(url)

    class MonitorClock(personal_filing_check.datetime):
        @classmethod
        def now(cls, tz=None):
            return CLOSE_CHECK_TIME.replace(day=13).astimezone(tz)

    monkeypatch.setattr(personal_filing_check, "datetime", MonitorClock)
    monkeypatch.setattr(monitor_brief_ui, "datetime", MonitorClock)
    monkeypatch.setattr(personal_refresh_store, "datetime", MonitorClock)
    run_check = personal_filing_check.check_latest_sec_filings
    def check_at(tracked, **kwargs):
        return run_check(tracked, **kwargs, observed_at=CLOSE_CHECK_TIME, fetcher=fetch_sec, price_fetcher=fetch_price)
    def duplicate_snapshot_scan(**kwargs):
        pytest.fail('Monitor already read the saved submissions inventory')
    monkeypatch.setattr(personal_filing_check, "check_latest_sec_filings", check_at)
    monkeypatch.setattr(personal_filing_check, 'list_research_contexts', duplicate_snapshot_scan)
    monkeypatch.setenv("SEC_USER_AGENT", "Fixture researcher fixture@example.invalid")
    app = AppTest.from_function(_inbox_app)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception and not calls
    assert not any(node.value.startswith("Newer SEC filing") for node in app.caption)

    app.button(key="personal-sec-filings:local:check").click().run()
    assert not app.exception and calls == [PROFILE, price_source_url(ticker)]
    assert [node.value for node in app.caption if node.value.startswith("Newer SEC filing")] == [
        "Newer SEC filing · 10-Q/A filed 2026-11-09 · Observed 2026-11-10T22:00:00Z",
        "Newer SEC filing · 10-K/A filed 2026-11-08 · Observed 2026-11-10T22:00:00Z"]
    documents = {form: f"https://www.sec.gov/Archives/edgar/data/1234/00000012342600000{suffix}/report.htm"
                 for form, suffix in (("10-Q/A", 4), ("10-K/A", 3))}

    def queue_links(view):
        return [(node.proto.label, node.proto.url) for node in view.get("link_button")
                if node.proto.label.startswith("Open FICT SEC filing")]

    assert queue_links(app) == [(f"Open FICT SEC filing · {form}", url) for form, url in documents.items()]
    assert any("New current report" in node.value for node in app.caption)
    assert not any("Comparable figures changed" in node.value for node in app.caption)
    assert not any(button.key == "filing-review-evidence:" + CIK for button in app.button)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*.json")} == retained

    # A fresh session must reconstruct both amendments and the current report from the cache.
    app = AppTest.from_function(_inbox_app)
    app.session_state["test_root"] = str(tmp_path)
    app.session_state["monitor-brief:local"] = True
    app.run()
    app.radio(key="monitor-period:local").set_value("Weekly")
    app.session_state["monitor-brief:local"] = True
    app.run()
    assert not app.exception and calls == [PROFILE, price_source_url(ticker)]
    watchlist = next(node.proto.body for node in app.get("html") if "My watchlist" in node.proto.body)
    assert "1 with new filings" in watchlist
    assert [url for _, url in queue_links(app)] == list(documents.values())
    for form, url in documents.items():
        assert [node.proto.url for node in app.get("link_button")
                if node.proto.label.startswith(f"Open FICT {form} ·")] == [url]

    def save_updated_inventory(day, *filings):
        observed_at = CLOSE_CHECK_TIME.replace(day=day)
        receipt = {**_receipt(_profile(filings)), 'observed_at': observed_at.isoformat().replace('+00:00', 'Z')}
        updated = build_filing_inventory(receipt, ticker=ticker, expected_cik=CIK, as_of=observed_at)
        return save_research_context(context(profile_key='local', observed_at=updated['observed_at'],
                                             filing_inventory=updated), **scope)

    save_updated_inventory(11, old_annual, new_quarter)
    app.run()
    assert not app.exception and calls == [PROFILE, price_source_url(ticker)]
    assert not any(node.value.startswith("Newer SEC filing") for node in app.caption)
    assert [node.value for node in app.caption if node.value.startswith("Earlier SEC check")] == [
        "Earlier SEC check · 10-K/A filed 2026-11-08 · Observed 2026-11-10T22:00:00Z"]
    assert any("verify the difference" in node.value for node in app.caption)
    watchlist = next(node.proto.body for node in app.get("html") if "My watchlist" in node.proto.body)
    assert "SEC check predates saved evidence" in watchlist and "with new filings" not in watchlist
    assert any(node.proto.url.endswith("/000000123426000003/report.htm")
               for node in app.get("link_button") if node.proto.label == "Open FICT SEC filing")
    assert any('Quarterly** · Matches saved filing' in node.value for node in app.markdown)

    updated = save_updated_inventory(12, new_annual, new_quarter, current_report)
    app.run()
    assert not app.exception and calls == [PROFILE, price_source_url(ticker)]
    assert not any(node.value.startswith('Newer SEC filing') for node in app.caption)
    assert not any(node.value.startswith("Earlier SEC check") for node in app.caption)
    assert any('Annual** · Matches saved filing' in node.value for node in app.markdown)
    assert any('Previously saved' in node.value for node in app.markdown)
    assert not any("New current report" in node.value for node in app.caption)
    assert app.table[0].value.iloc[0]['Yahoo close'] == 'USD 11.00 · 2026-11-10'
    assert any('SEC filings observed 2026-11-10T22:00:00Z' in node.value for node in app.caption)

    path = snapshot_path(tmp_path, updated)
    original = path.read_bytes()
    path.write_bytes(b'{}')
    app.run()
    assert not app.exception and calls == [PROFILE, price_source_url(ticker)]
    assert not any(node.value.startswith('Newer SEC filing') for node in app.caption)
    assert any('The saved SEC submissions inventory could not be verified.' in node.value for node in app.caption)
    assert not any("New current report" in node.value for node in app.caption)
    assert app.table[0].value.iloc[0]['Quarterly filed'] == '2026-11-09'
    path.write_bytes(original)

    app.session_state["test_profile"] = "default"
    app.run()
    assert not any(node.value.startswith("Newer SEC filing") for node in app.caption)
    app.session_state["test_profile"] = "local"
    research_list.remove_research_issuer("local", CIK, project_root=tmp_path)
    other_cik = "0000005678"
    research_list.add_research_issuer("local", ticker, other_cik, search_session((ticker, other_cik, False)),
                                      project_root=tmp_path)
    app.run()
    assert not app.exception and calls == [PROFILE, price_source_url(ticker)]
    assert "personal-sec-filings:local" not in app.session_state
    assert not any(node.value.startswith("Newer SEC filing") for node in app.caption)


def test_open_question_is_current_exact_and_independent_of_journal_and_older_pairs(tmp_path, monkeypatch):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from src.sec_research_review import capture_review, save_review
    from src.sec_review_disposition import save_disposition
    from test_company_research_notes import entry
    from test_multi_company_sec_review import issuer_view

    def save_question(ticker, profile, text):
        cik = SUPPORTED_DISPOSITION_COMPANIES[ticker]
        ids = []
        for minute in range(3):
            packet = capture_review(issuer_view(ticker, cik), profile_key=profile,
                                    saved_at=f"2026-11-02T22:0{minute}:00Z")
            save_review(packet, tmp_path)
            ids.append(packet["receipt_id"])
        save_disposition(tmp_path, profile, *ids[:2], "still_open", text, ticker=ticker)
        save_disposition(tmp_path, profile, *ids[1:], "reviewed", "Already reviewed.", ticker=ticker)
        return ids[:2]

    monkeypatch.setenv("SEC_USER_AGENT", "Fixture research researcher@example.invalid")
    from src import personal_filing_check
    monkeypatch.setattr(personal_filing_check, "fetch_sec_json_receipt",
                        lambda *args, **kwargs: pytest.fail("unexpected SEC network request"))
    ticker = "AMD"
    cik = SUPPORTED_DISPOSITION_COMPANIES[ticker]
    add_reviewed(tmp_path, ticker)
    text = "What explains the margin change? <review this>"
    ids = save_question(ticker, "local", text)
    save_question(ticker, "default", "Private question in the other profile.")
    save_question("DUK", "local", "Open question for an untracked issuer.")
    notes = notes_paths(CompanyNotesScope("local", ticker, cik), project_root=tmp_path)
    append_journal_entry(notes.journal, replace(entry("local", ticker), review_due_date="2026-01-02"))

    at = AppTest.from_function(_inbox_app)
    at.session_state["test_root"] = str(tmp_path)
    at.run()
    assert not at.exception
    assert "1 open filing question" in {node.value for node in at.caption}
    assert text not in {node.value for node in at.text}
    at.session_state["filing-inbox-evidence-details"] = True
    at.run()
    assert not at.exception
    assert text in {node.value for node in at.text}
    assert not any("other profile" in node.value or "untracked issuer" in node.value for node in at.text)
    assert any("Journal review overdue" in node.value for node in at.caption)
    assert [node.value for node in at.caption].count("1 open filing question") == 1
    token = ".".join(ids)
    assert at.button(key="filing-inbox-question:" + token)
    at.button(key="filing-review-question:" + cik).click().run()
    assert at.query_params["notes_cik"] == [cik]
    assert at.query_params["sec_pair"] == [token]
    save_disposition(tmp_path, "local", *ids, "reviewed", "Checked the margin evidence.", ticker=ticker)
    at.run()
    assert not at.exception
    assert text not in {node.value for node in at.text}
    assert not any(button.key == "filing-review-question:" + cik for button in at.button)
    at.session_state["filing-inbox-evidence-details"] = True
    at.run()
    assert any("No saved filing questions are marked open" in node.value for node in at.caption)


def _saved_monitor_app():
    import streamlit as st
    from src.online_research_tools_ui import render_online_research_monitor
    from src.research_workspace import _MONITOR_ORIGIN_KEY
    from src.personal_research_list_ui import render_filing_inbox
    from pathlib import Path

    retained = st.session_state.get("retained", False)
    if not retained:
        render_filing_inbox(st, "local", project_root=Path(st.session_state["test_root"]))
    render_online_research_monitor(st, profile_key="local", retained_only=retained,
                                   monitor_origin=st.session_state.get(_MONITOR_ORIGIN_KEY))


def test_monitor_tracks_the_selected_saved_issuer_offline_and_preserves_replay(tmp_path, monkeypatch):
    from src import online_research_tools_ui, personal_filing_check
    from src import online_research_context_store
    from src.research_workspace import MonitorOrigin, _MONITOR_ORIGIN_KEY
    from test_archive_filing_pair import CIK, _context

    monkeypatch.setattr(online_research_tools_ui, "PROJECT_ROOT", tmp_path)
    for fetch in ("fetch_sec_json_receipt", "fetch_online_company_prices"):
        monkeypatch.setattr(personal_filing_check, fetch, lambda *a, **kw: pytest.fail("Unexpected provider request"))
    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    monkeypatch.setattr(online_research_context_store, "PROJECT_ROOT", tmp_path)
    before, after = [save_research_context({**_context(later=later), "profile_key": "local"}, **scope)
                     for later in (False, True)]
    snapshots = {path: path.read_bytes() for path in tmp_path.rglob("*.json")}
    app = AppTest.from_function(_saved_monitor_app)
    app.session_state["test_root"] = str(tmp_path)
    app.session_state[_MONITOR_ORIGIN_KEY] = MonitorOrigin("local", "FICT", "overview", None,
        research_cik=CIK, research_snapshot=before["snapshot_id"])
    app.query_params.update(mode="research", page="monitor", return_ticker="FICT", return_section="overview",
                            return_research_cik=CIK, return_research_snapshot=before["snapshot_id"])
    app.run()
    assert not app.exception and research_list.load_research_list("local", project_root=tmp_path) == ()
    assert any("Saved research" in item.value for item in app.caption)
    checks = []
    read = research_list.load_research_context

    def verify(snapshot_id, **kwargs):
        checks.append((snapshot_id, kwargs))
        return read(snapshot_id, **kwargs)

    monkeypatch.setattr(research_list, "load_research_context", verify)
    button, = [b for b in app.button if b.label == "Track FICT"]
    button.click().run()
    assert not app.exception and checks == [(before["snapshot_id"], scope)]
    tracked, = research_list.load_research_list("local", project_root=tmp_path)
    assert (tracked.ticker, tracked.sec_cik, tracked.origin) == ("FICT", CIK, "saved_research")
    assert research_list.load_research_list("default", project_root=tmp_path) == ()
    assert not any(b.label == "Track FICT" for b in app.button)
    assert app.button(key="personal-sec-filings:local:check")
    assert app.button(key="filing-review-evidence:" + CIK)
    app.button(key="online-research-monitor-open:local").click().run()
    assert app.query_params["research_snapshot"] == [before["snapshot_id"]]
    assert app.query_params["research_snapshot"] != [after["snapshot_id"]]
    assert {path: path.read_bytes() for path in snapshots} == snapshots


@pytest.mark.parametrize("case", ["retained", "unverified", "replaced", "revoked", "first"])
def test_monitor_tracks_only_explicit_current_selections(tmp_path, monkeypatch, case):
    from src import online_research_tools_ui
    from test_online_research_context_store import context
    from test_archive_filing_pair import CIK, _context

    monkeypatch.setattr(online_research_tools_ui, "PROJECT_ROOT", tmp_path)
    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    data = context() if case == "unverified" else _context()
    save_research_context({**data, "profile_key": "local"}, **scope)
    app = AppTest.from_function(_saved_monitor_app)
    app.session_state["test_root"] = str(tmp_path)
    app.session_state["retained"] = case == "retained"
    app.run()
    assert not app.exception
    actions = [b for b in app.button if b.label == "Track FICT"]
    if case in {"retained", "unverified"}:
        assert not actions
    else:
        if case == "replaced":
            save_research_context({**_context(later=True), "profile_key": "local"}, **scope)
        if case == "revoked":
            def revoked(*args, **kwargs):
                raise ValueError("Snapshot no longer available")
            monkeypatch.setattr(research_list, "load_research_context", revoked)
        actions[0].click().run()
        assert not app.exception
        if case == "revoked":
            assert any("could not be added" in item.value for item in app.warning)
    if case == "first":
        assert any("One verified saved filing" in item.value for item in app.caption)
        assert app.button(key="personal-sec-filings:local:check")
        assert len(research_list.load_research_list("local", project_root=tmp_path)) == 1
    else:
        assert research_list.load_research_list("local", project_root=tmp_path) == ()


def test_monitor_surfaces_verified_current_reports_without_a_periodic_change(tmp_path, monkeypatch):
    from src import personal_filing_check
    from src.online_company_prices import price_source_url
    from test_online_filing_context import CIK, PROFILE, _filing, _inventory
    from test_online_research_context_store import context
    from test_personal_filing_check import CLOSE_CHECK_TIME, _current_filing, _price_response, response

    scope = dict(profile_key="local", ticker="FICT", sec_cik=CIK, project_root=tmp_path)
    initial = _inventory()
    save_research_context(context(profile_key="local", observed_at=initial["observed_at"], filing_inventory=initial), **scope)
    research_list.add_research_issuer("local", "FICT", CIK, {}, project_root=tmp_path)
    retained = {path: path.read_bytes() for path in tmp_path.rglob("*.json")}
    rows = [_filing(), _current_filing(10, "2026-11-09", items="2.02"),
            _current_filing(11, "2026-11-10", "6-K", items="2.02"),
            _current_filing(12, "2026-11-07"), _current_filing(13, "2026-11-08"),
            {**_current_filing(14, "2026-11-09"), "primaryDocument": ""}]
    calls = []

    def fetch_sec(url, agent):
        calls.append(url)
        return response(rows)(url, agent)

    def fetch_price(url):
        calls.append(url)
        return _price_response()(url)

    check = personal_filing_check.check_latest_sec_filings

    def check_at(tracked, **kwargs):
        return check(tracked, **kwargs, observed_at=CLOSE_CHECK_TIME, fetcher=fetch_sec, price_fetcher=fetch_price)

    monkeypatch.setattr(personal_filing_check, "check_latest_sec_filings", check_at)
    monkeypatch.setenv("SEC_USER_AGENT", "Fixture user fixture@example.invalid")
    app = AppTest.from_function(_inbox_app)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception and not calls
    app.button(key="personal-sec-filings:local:check").click().run()
    app.run()
    assert not app.exception and calls == [PROFILE, price_source_url("FICT")]
    reports = [node.value for node in app.caption if node.value.startswith("New current report")]
    assert len(reports) == 2
    assert "6-K filed 2026-11-10" in reports[0] and "Item 2.02" not in reports[0]
    assert "8-K filed 2026-11-09" in reports[1] and "Item 2.02" in reports[1]
    assert "https://www.sec.gov/Archives/edgar/data/1234/000000123426000010/report.htm" in reports[1]
    assert all("Observed 2026-11-10T22:00:00Z" in report for report in reports)
    assert not any("Comparable figures changed" in node.value for node in app.caption)
    assert not any("Save a comparable filing" in node.value for node in app.caption)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*.json")} == retained
