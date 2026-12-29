"""Follow a single fictional company's reassessment without treating it as a portfolio conclusion."""
from dataclasses import replace

from src import holdings_hypothesis_store as store, holdings_portfolio_tests as journal
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def _review(tmp_path, profile, portfolio, monkeypatch, key, records, *, alternative=False):
    link = journal.Link(*key, "Company under review", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
    plan = journal.Investigation("Volume improved.", "Discounts pulled orders ahead.", (link,),
                                 "2025-11-05", "a"*64, BEFORE.isoformat(), ("Original report.",))
    monkeypatch.setattr(journal, "_now", lambda: BEFORE)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    issuer = next(i for i in portfolio[0] if (i.ticker, i.sec_cik) == key)
    snapshot, inventory = records[key]
    obs = journal.observe(plan, link, issuers={key: issuer}, snapshots={key: snapshot},
                          inventories={key: inventory}, checks=portfolio[1], coverage={key: "Checked"},
                          incomplete=set(), now=_NOW)
    review = journal.Judgment(journal.reference(plan), *key, obs.evidence, obs.reading, "Check renewal timing.",
                              _NOW.isoformat(), "Revise my explanation", "Sales exceeded my range.",
                              "Contracts changed.", (), (), ())
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (plan, review))
    app = _open(tmp_path)
    app.session_state["hp-portfolio-focus"] = profile.revision, journal.reference(plan), key
    app.button(key="hp-daily-business").click().run()
    label = "Compare this judgment with a watchlist company" if alternative else "Trace this judgment across holdings"
    _widget(app.checkbox, label).check().run()
    assert not app.exception
    return app, review


def test_review_separates_other_holdings_and_reopens_the_exact_assumption(tmp_path, portfolio, monkeypatch):
    profile, saved, key, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in portfolio[1].values():
        check["last_split"] = None
    app, _ = _review(tmp_path, profile, portfolio, monkeypatch, key, records)
    original = journal.load_tests(tmp_path, profile, _NOW)
    target = journal.reference(saved[0][0])
    _widget(app.selectbox, "Which shared assumption deserves another look?").select(target).run()
    assert not any(w.label == "Show linked exposure at checked prices" for w in app.checkbox)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    rows = _table(app, "Filing evidence across the shared assumption")
    assert rows[0][0:2] == ["FICT", "Starting company"]
    assert rows[0][3:5] == ["Original filing", "Challenge occurred"]
    assert rows[1][4] == "Needs your review"
    assert any("0 of 1 other holdings" in w.value for w in app.caption)
    _widget(app.checkbox, "Show linked exposure at checked prices").check().run()
    exposure = _table(app, "Exposure outside the reviewed company")
    assert [r[1] for r in exposure] == ["—", "—", "MOCK"]
    _widget(app.checkbox, "Stress the linked operating plans").check().run()
    assert any("No plan saved before SEC acceptance" in c.value for c in app.caption)
    _widget(app.button, "Plan a new test for these companies").click().run()
    assert not app.exception
    assert _widget(app.selectbox, "Start from a saved assumption").value == target
    assert any("MOCK · Supplier." == t.value for t in app.text)
    assert journal.load_tests(tmp_path, profile, _NOW) == original


def test_other_company_needs_its_own_evidence_and_changed_evidence_clears_review(tmp_path, portfolio, monkeypatch):
    profile, (groups, revision), key, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    first, second = groups[0].links
    links = (first, replace(second, test="Revenue rises YoY."))
    store.save_hypothesis(tmp_path, groups[0].question, "Supplier demand.", links,
                          profile_revision=profile.revision, revision=revision)
    target = journal.reference(store.load_hypotheses(tmp_path)[0][-1])
    app, _ = _review(tmp_path, profile, portfolio, monkeypatch, key, records)
    _widget(app.selectbox, "Which shared assumption deserves another look?").select(target).run()
    label = "I reviewed the business links and current disclosures"
    _widget(app.checkbox, label).check().run()
    assert any("1 of 1 other holdings" in c.value and "1 moved" in c.value for c in app.caption)
    _widget(app.checkbox, "Show linked exposure at checked prices").check().run()
    assert any("Weights and valuation unavailable" in c.value for c in app.caption)
    def corrected(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][-1]["val"] = 110

    records[second.identity] = _research(second.identity, _context(corrected), _NOW.isoformat())
    app.run()
    assert not app.exception and not _widget(app.checkbox, label).value
    _widget(app.checkbox, label).check().run()
    assert "110.00" in _table(app, "Filing evidence across the shared assumption")[1][-1]
    portfolio[1][second.identity]["filing_status"] = "stale"
    app.run()
    assert not app.exception and not any(w.label == label for w in app.checkbox)
    portfolio[1][key]["filing_status"] = "stale"
    app.run()
    assert not app.exception and not any(w.label == "Trace this judgment across holdings" for w in app.checkbox)


def test_judgment_guides_a_watchlist_review_and_returns_from_daily_without_a_position(tmp_path, portfolio, monkeypatch):
    from src import holdings_research_priority as memory, holdings_review_ui
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_review_ui import _DAYS, _section
    from test_holdings_watchlist_fit import _open_shortlist

    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions[:1], project_root=tmp_path, as_of=_DAYS[0])
    key, _, candidate, other = (p.identity for p in start.positions)
    records = {k: _research(k, _context(_linked_quarters), _NOW.isoformat()) for k in (key, candidate)}
    for check in checks.values():
        check.update(filing_success_at=_NOW.isoformat(), price_status="stale")
    loaded = set()

    def research(warn, issuers, scope, *, history=None):
        keys = {(i.ticker, i.sec_cik) for i in issuers}
        loaded.update(keys)
        keys &= records.keys()
        if history is not None:
            history.update({k: [records[k][0]] for k in keys})
        return {k: records[k][0] for k in keys}, {k: records[k][1] for k in keys}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    monkeypatch.setattr(memory, "list_research_contexts", lambda ticker, sec_cik, **kw: [records[ticker, sec_cik][0]])
    app, review = _review(tmp_path, profile, portfolio, monkeypatch, key, records, alternative=True)
    assert loaded == {key}
    _widget(app.selectbox, "Unheld alternative to FICT").select(candidate).run()
    assert loaded == {key, candidate} and len(_table(app, "Research priority comparison")) == 4
    assert not any(w.label == "Compare research priority against a holding" for w in app.selectbox)
    _widget(app.checkbox, "Record where to spend research time").check().run()
    _widget(app.selectbox, "Research first").select(candidate[0])
    _widget(app.text_input, "Why this priority?").input("Compare the contract renewals.")
    _widget(app.selectbox, "Measure to revisit").select("Revenue growth")
    _widget(app.selectbox, "Revisit if SAMP is").select("Above FICT")
    _widget(app.date_input, "Revisit research priority on (ET)").set_value(_NOW.date()).run()
    assert _widget(app.button, "Save research priority").disabled
    _widget(app.checkbox, "I checked the pair, evidence and revisit condition").check().run()
    _widget(app.button, "Save research priority").click().run()
    saved, = memory.load_priorities(tmp_path, _NOW)[0]
    assert saved.pair == (candidate, key) and saved.origin == journal.reference(review)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
    _section(app, "Overview")
    checks[candidate]["filing_comparison_incomplete"] = True
    next(b for b in app.button if b.label.startswith("Revisit SAMP vs FICT")).click().run()
    assert not any(review.reason in x.value for x in app.text)
    _widget(app.checkbox, "Recall the judgment behind this comparison").check()
    _open_shortlist(app)
    assert any(review.reason in x.value and review.revised in x.value for x in app.text)
    assert not any(w.label == "Record where to spend research time" for w in app.checkbox)
    _widget(app.selectbox, "Unheld company to compare").select(other)
    _open_shortlist(app)
    assert not any(review.reason in x.value for x in app.text)
