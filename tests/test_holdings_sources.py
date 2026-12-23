"""The searchable records are bounded to the selected local issuers and verified references."""
from dataclasses import replace
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src.holding_disclosures import disclosure_summary
from src.holdings_sources import search_sources, source_items
from src.personal_research_list import FilingFollowUps, OpenFilingQuestion, _workbench_query
from test_holding_disclosures import _packet
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context


def _inputs():
    query = _workbench_query(FICT, review_ids=("1" * 64, "2" * 64))
    question = OpenFilingQuestion("Is spending <higher>?", NOW.isoformat(),
                                  SimpleNamespace(period_end="2024-12-31"),
                                  SimpleNamespace(period_end="2025-12-31"), query)
    follow = FilingFollowUps(open_questions=(question, replace(question, text="Wrong company",
                              workbench_query=dict(query, notes_cik=OTHER.sec_cik))))
    summary = disclosure_summary(FICT, _packet(), today=NOW.date())
    return dict(issuers=(FICT,), rows=((FICT, None, follow),), summaries={KEY: summary},
                inventories={KEY: _context()["filing_inventory"]}, today=NOW.date())


def test_results_keep_categories_dates_issuer_scope_and_unique_sources():
    args = _inputs()
    items = source_items(**args)
    assert [item.day for item in items] == sorted([item.day for item in items], reverse=True)
    assert len(search_sources(items, "fiCT INVESTMENT eps")) == 4
    assert search_sources(items, "2026-03", category="Quarter end")[0].url.endswith("earnings.htm")
    assert len(search_sources(items, "10-Q", category="SEC filing")) == 1
    assert not search_sources(items, "Wrong company") and not search_sources(items, "", ticker="OTHER")
    question, = search_sources(items, "higher")
    assert question.query["notes_cik"] == FICT.sec_cik and question.query["sec_pair"]
    assert not search_sources(source_items(**args, prior_checks={KEY}), "", category="SEC filing")
    assert not source_items(**dict(args, issuers=(OTHER,)))
    args["inventories"][KEY]["latest"]["annual"]["source_url"] = "https://example.org/invalid"
    assert not search_sources(source_items(**args), "", category="SEC filing")


def _render():
    import streamlit as st
    from src.holdings_sources import render_source_search
    st.session_state["hp-search-sources"] = True
    render_source_search(st, **st.session_state["sample"], profile_key=st.session_state["scope"])


def test_search_opens_the_right_pair_and_never_renders_user_content_as_a_link():
    app = AppTest.from_function(_render, default_timeout=12)
    app.session_state["sample"] = _inputs()
    app.session_state["scope"] = "local"
    app.run()
    assert not app.exception and len(app.text) == 8
    app.text_input[0].set_value("second").run()
    assert not app.exception and [t.value for t in app.text] == ["First <script> & second"]
    assert all("<script>" not in m.value for m in app.markdown)
    app.text_input[0].set_value("no result").run()
    assert not app.text and not app.get("link_button") and not app.button
    app.text_input[0].set_value("spending").run()
    assert app.text[0].value.endswith("Is spending <higher>?")
    app.button[0].click().run()
    assert app.query_params["notes_cik"] == [FICT.sec_cik]
    assert app.query_params["sec_pair"] == ["1" * 64 + "." + "2" * 64]
    app.session_state["scope"] = "default"
    app.run()
    assert not app.exception and not app.text_input and not app.text and not app.expander


def test_pair_routes_reject_repeated_receipts_future_dates_and_unexpected_parameters():
    from src.holdings_sources import question_items

    follow = _inputs()["rows"][0][2]
    one = follow.open_questions[0]
    bad = [replace(one, workbench_query=dict(one.workbench_query, **change)) for change in (
        {"sec_pair": "1" * 64 + "." + "1" * 64}, {"sec_pair": "truncated"},
        {"ticker": OTHER.ticker}, {"online": "1"}, {"page": "other"},
    )]
    bad.append(replace(one, recorded_at="2099-01-01T00:00:00Z"))
    assert not list(question_items(FICT, replace(follow, open_questions=tuple(bad)), today=NOW.date()))


def _thesis_questions():
    import streamlit as st
    from src.holdings_sources import render_thesis_questions

    render_thesis_questions(st, **st.session_state["sample"])


def test_thesis_pages_question_history_and_ignores_a_superseded_click():
    first = _inputs()["rows"][0][2].open_questions[0]
    questions = tuple(replace(first, text=f"Question <{i}>", workbench_query=_workbench_query(
        FICT, review_ids=("1" * 64, str(i + 2) * 64))) for i in range(4))
    follow = FilingFollowUps(open_questions=questions)
    app = AppTest.from_function(_thesis_questions)
    app.session_state["sample"] = dict(issuer=FICT, follow=follow, today=NOW.date())
    app.run()
    assert not app.exception and len(app.button) == len(app.text) == 3
    app.selectbox[0].select(3).run()
    assert len(app.button) == 1 and app.text[0].value.endswith("Question <3>")
    assert not any("Question <3>" in m.value for m in app.markdown)
    app.session_state["sample"] = dict(issuer=FICT, follow=replace(follow, open_questions=questions[:3]),
                                       today=NOW.date())
    app.button[0].click().run()
    assert not app.exception and not app.query_params and len(app.text) == 3
    app.button[1].click().run()
    assert not app.exception and app.query_params["sec_pair"] == [questions[1].workbench_query["sec_pair"]]


def _checked_filings(tmp_path):
    from src.personal_research_list import FilingInboxRow, SavedFilingInventory
    from test_online_filing_context import _filing, _inventory
    from test_personal_filing_check import CLOSE_CHECK_TIME, _current_filing, check, response

    before = _inventory([_filing(), _filing("2026-09-30", "2026-11-02", "0000001234-26-000002", "10-Q")])
    saved = SavedFilingInventory(before)
    filings = [_filing("2025-12-31", "2026-11-08", "0000001234-26-000003", "10-K/A"),
               _filing("2026-09-30", "2026-11-09", "0000001234-26-000004", "10-Q/A"),
               _current_filing(5, "2026-11-10", items="2.02")]
    row, = check(tmp_path, response(filings), FICT, observed_at=CLOSE_CHECK_TIME, saved_inventories={KEY: saved})
    return dict(issuer=FICT, evidence=FilingInboxRow(FICT, "one_saved_filing", saved_inventory=saved),
                row=row, now=CLOSE_CHECK_TIME)


def test_only_official_documents_matching_both_the_check_and_saved_baseline_are_offered(tmp_path):
    from src.holdings_sources import thesis_documents

    args = _checked_filings(tmp_path)
    matches = thesis_documents(**args)
    assert [doc["form"] for doc in matches] == ["8-K", "10-Q/A", "10-K/A"]
    assert not thesis_documents(**dict(args, issuer=OTHER))
    for change in ({"status": "unavailable"}, {"observed_at": "2026-11-09T00:00:00Z"},
                   {"_saved_baseline": ("different", False)}):
        assert not thesis_documents(**dict(args, row=dict(args["row"], **change)))
    args["row"]["_filing_inventory"]["latest"]["annual"]["source_url"] = "https://other.invalid/"
    assert not thesis_documents(**args)
    assert not list(tmp_path.iterdir())


def _documents():
    import streamlit as st
    from src.holdings_sources import render_thesis_documents

    render_thesis_documents(st, **st.session_state["args"])


def test_thesis_shows_dated_document_targets_and_an_older_check_notice(tmp_path):
    from datetime import timedelta

    args = _checked_filings(tmp_path)
    app = AppTest.from_function(_documents)
    app.session_state["args"] = args
    app.run()
    assert not app.exception and len(app.get("link_button")) == 3
    urls = [link.proto.url for link in app.get("link_button")]
    assert all(url.startswith("https://www.sec.gov/Archives/edgar/data/1234/") for url in urls)
    assert any("10-Q/A" in link.proto.label and "2026-09-30" in link.proto.label for link in app.get("link_button"))
    assert not any("over 24 hours" in c.value for c in app.caption)
    app.session_state["args"] = dict(args, now=args["now"] + timedelta(days=2))
    app.run()
    assert any("over 24 hours" in c.value for c in app.caption)
    assert [link.proto.url for link in app.get("link_button")] == urls
    assert not list(tmp_path.iterdir())
