"""Early filing cues use metadata only and reopen the exact selected pair."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from src import holdings_research_priority as memory, holdings_review_ui, personal_research_list_ui
from src.holdings_priority_filings import discover
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_priority_interim import _priority, OTHER, FICT, KEY, _CANDIDATE
from test_holdings_review_ui import _DAYS, _NOW, _open, portfolio as portfolio


def _metadata(records):
    return [dict(ticker=k[0], sec_cik=k[1], status="checked", _filing_inventory=r.inventory)
            for k, r in records.items()]


def test_only_fresh_unambiguous_paired_reports_reopen_and_the_due_date_takes_over(tmp_path, monkeypatch):
    records, decision, checks = _priority()
    context = dict(now=_NOW, checks=checks, incomplete=set(), inventories={})
    monitor = _metadata(records)
    evidence = SimpleNamespace(inventory=None)
    rows = [(i, SimpleNamespace(issuer=i, saved_inventory=evidence), None) for i in (OTHER, FICT)]

    def cues(packets=monitor, row=decision):
        return discover([row], context, packets, rows, {})

    cue, = cues()
    assert cue.interim and cue.end == "2026-06-30"
    assert not cues(monitor[:1]) and not cues([*monitor, monitor[0]])
    current = tuple(memory.basis(key, records[key].statement) for key in decision.pair)
    assert cue.matches(current) and not cue.matches(current[::-1])
    assert not cues(row=replace(decision, saved_at=current[0].accepted))
    assert cue.reading("revision").version == cue.reading("another").version
    assert cue.reading("revision").holdings == ("FICT",)
    checks[_CANDIDATE]["filing_comparison_incomplete"] = True
    assert not cues()
    checks[_CANDIDATE].pop("filing_comparison_incomplete")
    context["now"] += timedelta(days=2)
    assert not cues()
    monkeypatch.setattr(memory, "load_priorities", lambda *args: ((decision,), None))
    sheet = SimpleNamespace(confirmed=True, unmatched=(), positions=[SimpleNamespace(
        identity=KEY, ticker=KEY[0], sec_cik=KEY[1])])
    upcoming = []
    assert not memory.due_priorities(tmp_path, sheet, records, _NOW, upcoming=upcoming)
    assert upcoming == [decision]
    upcoming.clear()
    assert memory.due_priorities(tmp_path, sheet, records, _NOW+timedelta(days=35), upcoming=upcoming)
    assert not upcoming


def test_daily_opens_only_the_selected_candidate_and_automatic_interim_view_is_read_only(
        tmp_path, portfolio, monkeypatch):
    records, decision, checked = _priority()
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions[:1], project_root=tmp_path, as_of=_DAYS[0])
    assert profile.positions[0].identity == KEY
    for k in checked:
        checks[k].update(checked[k], price_status="stale", last_split=None)
    reads = []

    def research(warn, issuers, scope, *, history=None):
        keys = {(i.ticker, i.sec_cik) for i in issuers} & records.keys()
        reads.extend(keys)
        if history is not None:
            history.update({k: list(records[k].saves) for k in keys})
        return {k: records[k].saves[0] for k in keys}, {k: records[k].inventory for k in keys}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    monkeypatch.setattr(memory, "load_priorities", lambda *args: ((decision,), "test"))
    def stored(st, issuers, **kwargs):
        keys = tuple((i.ticker, i.sec_cik) for i in issuers)
        st.session_state["personal-sec-filings:local"] = keys, _metadata(records), None
        return {}

    monkeypatch.setattr(personal_research_list_ui, "render_latest_sec_filing_check", stored)
    app = _open(tmp_path)
    assert not app.exception and _CANDIDATE not in reads
    _widget(app.button, "Compare new 10-Qs · MOCK vs FICT · 2026-06-30").click().run()
    assert not app.exception and _CANDIDATE in reads
    assert _widget(app.selectbox, "Unheld company to compare").value == _CANDIDATE
    assert len(_table(app, "Interim evidence for the annual research priority")) == 4
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
