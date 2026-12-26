"""Company operating notes remain separate from evidence extracted from filings."""
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src.holding_disclosures import disclosure_summary
from src.holdings_drivers import note_rows, render_operating_metrics
from src.personal_research_list import TrackedIssuer
from test_holding_disclosures import COMPANY, TODAY, URL, _inventory, _packet
from test_holdings_profile import _add, _position, _save


def _summary(*texts, changed=False):
    packet = _packet()
    packet["notes"] = [dict(date=packet["published"], text=t, source=URL) for t in texts]
    inventory = _inventory()
    if changed:
        inventory["latest"]["quarterly"]["amendment"] = True
    return disclosure_summary(COMPANY, packet, today=TODAY, inventory=inventory)


def test_group_distinct_driver_mentions_with_their_own_exact_text_and_dates():
    texts = ("Vehicle deliveries increased 5% to 9,000. Operating expenses moved.",
             "Equity trading volume increased 7% and crypto volume declined 3%.",
             "Cloud operating income was $8 million. Search spending was flat.",
             "Data center revenue grew 19% year over year. Revenue guidance was $42M.")
    result = note_rows(_summary(*texts))
    assert [row[1] for row in result] == ["Deliveries", "Trading volume", "Cloud", "Data center"]
    assert result[0][2] == "Vehicle deliveries increased 5% to 9,000."
    assert result[1][2] == texts[1]
    assert result[-1][2] == "Data center revenue grew 19% year over year."
    assert all(row[3] == URL and str(row[0]) == "2026-05-01" for row in result)


def test_other_publication_dates_are_preserved_and_newer_first():
    summary = _summary("Total platform assets increased 4%.")
    summary["facts"].append((TODAY - timedelta(days=1), "Funded customers reached 3M.", URL))
    assert [r[1] for r in note_rows(summary)] == ["Customers", "Platform assets"]
    assert not note_rows(_summary("An independent filing note."))


def _view():
    from pathlib import Path
    import streamlit as st
    from src.holdings_drivers import render_operating_metrics
    st.session_state["hp-drivers"] = True
    render_operating_metrics(st, st.session_state.issuers, st.session_state.summaries,
                             st.session_state.get("inventories", {}),
                             profile_key="local", project_root=Path(st.session_state.root),
                             revision=st.session_state.revision, now=st.session_state.now,
                             snapshots=st.session_state.get("snapshots"), profile=st.session_state.get("sheet"),
                             checks=st.session_state.get("checks"))


def test_review_offline_with_changed_period_and_no_disclosure_for_second_holding(tmp_path, monkeypatch):
    import socket
    from datetime import datetime, timezone

    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("Unexpected request"))
    _add(tmp_path)
    tracked = _add(tmp_path, "OTHR", "0000006720")
    profile = _save(tmp_path, tracked, tuple(_position(i) for i in tracked), as_of="2026-05-01")
    app = AppTest.from_function(_view, default_timeout=15)
    app.session_state["issuers"] = tracked
    app.session_state["root"] = str(tmp_path)
    app.session_state["revision"] = profile.revision
    app.session_state["now"] = datetime(2026, 6, 12, tzinfo=timezone.utc)
    app.session_state["summaries"] = {
        ("FICT", COMPANY.sec_cik): _summary("Net deposits increased to $3B. <script>bad</script>", changed=True),
        ("MISS", "0000007755"): _summary("Cloud income was $2M."),
    }
    app.run()
    assert not app.exception
    html = "".join(x.proto.body for x in app.get("html"))
    assert "Net deposits increased" in html and "Historical transcription" in html
    assert "OTHR" in html and "MISS" not in html and "Cloud income" not in html
    assert URL in html and "<script>" not in html
    assert not app.get("download_button")


def test_compare_both_sides_of_a_business_question_across_changing_holdings(tmp_path):
    from datetime import datetime, timezone

    for name, cik in (("FICT", COMPANY.sec_cik), ("BROK", "0000006720"), ("SITE", "0000006721"),
                      ("CHIP", "0000006722")):
        tracked = _add(tmp_path, name, cik)
    profile = _save(tmp_path, tracked, tuple(_position(i) for i in tracked), as_of="2026-05-01")
    app = AppTest.from_function(_view, default_timeout=15)
    notes = {
        ("FICT", COMPANY.sec_cik): _summary("Vehicle deliveries increased. Regulatory credits rose."),
        ("BROK", "0000006720"): _summary("Net deposits rose. Trading volume fell."),
        ("SITE", "0000006721"): _summary("Search revenue grew. Capital spending may rise <again>.",
                                        "Capital spending guidance was unchanged.", changed=True),
        ("CHIP", "0000006722"): _summary("Data center revenue grew. Inventory rose."),
        ("SITE", "0000000099"): _summary("Capital spending for an unrelated issuer."),
    }
    for key, value in dict(issuers=tracked, summaries=notes, root=str(tmp_path), revision=profile.revision,
                           now=datetime(2026, 6, 12, tzinfo=timezone.utc)).items():
        app.session_state[key] = value
    app.run()

    def compare(name):
        app.selectbox(key="hp-driver-question").select(name).run()
        assert not app.exception
        return "".join(x.proto.body for x in app.get("html"))

    html = compare("Infrastructure spending across holdings")
    assert all(s in html for s in ("SITE", "CHIP", "Historical transcription", "may rise &lt;again&gt;",
                                   "Data center revenue grew", URL, "2026-05-01"))
    assert all(s not in html for s in ("unrelated issuer", "Search revenue", "Net deposits", "<again>"))
    assert any("2 of 4 holdings" in c.value and "relationship" in c.value for c in app.caption)
    for name, first, second in (("Vehicle economics", "Vehicle deliveries", "Regulatory credits"),
                                ("Brokerage growth", "Net deposits", "Trading volume"),
                                ("Search and cloud investment", "Search revenue", "Capital spending"),
                                ("Data center demand", "Data center revenue", "Inventory rose")):
        html = compare(name)
        assert first in html and second in html and "unrelated issuer" not in html
    app.session_state["issuers"] = tuple(i for i in tracked if i.ticker != "CHIP")
    html = compare("Infrastructure spending across holdings")
    assert "CHIP" not in html and "Data center revenue grew" not in html
    assert any("1 of 3 holdings" in c.value for c in app.caption)
    assert any("No matching note" in c.value and "Data center" in c.value for c in app.caption)
    assert not app.get("download_button")


def test_shared_change_requires_review_then_counts_unique_positions_and_opposite_moves(tmp_path):
    from dataclasses import replace
    from datetime import datetime, time, timezone

    from src.holdings_profile import PositionProfile
    from test_holdings_analytics import A, B, DAYS, TODAY, _check
    from test_holdings_scenarios import STOCKS

    app = AppTest.from_function(_view, default_timeout=15)
    tracked = tuple(TrackedIssuer(p.ticker, p.sec_cik, "Example", "sec_directory") for p in STOCKS)
    profile = PositionProfile(STOCKS, DAYS[0], True, (), "v1")
    checks = {p.identity: dict(_check(p, [(str(TODAY), price)]), last_split=None)
              for p, price in zip(STOCKS, (120, 45, 25, 100))}
    notes = {A.identity: _summary("Capital spending may fall.", "Capital spending rose last year."),
             B.identity: _summary("Data center revenue grew."),
             ("CCC", "0000007777"): _summary("Data center revenue from a different company.")}
    for key, value in dict(issuers=tracked, summaries=notes, root=str(tmp_path), revision="v1", sheet=profile,
                           now=datetime.combine(TODAY, time(22), timezone.utc), checks=checks).items():
        app.session_state[key] = value

    def run():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Simultaneous price changes" in h.proto.body)

    def fill(label, value):
        next(w for w in app.text_input if w.label == label).set_value(value)

    def weight():
        return [t.value for t in app.text if "of stock value" in t.value]

    def history():
        return "".join(h.proto.body for h in app.get("html") if "Joint declines" in h.proto.body)

    def sessions():
        return "".join(h.proto.body for h in app.get("html") if "Sessions behind the averages" in h.proto.body)

    assert not run()
    app.selectbox(key="hp-driver-question").select("Infrastructure spending across holdings")
    assert not run() and not weight()
    app.checkbox(key="hp-driver-shared").check()
    assert not run()
    choices = [w for w in app.checkbox if "Include" in w.label]
    assert len(choices) == 2 and not any(w.value for w in choices)
    for widget in choices:
        widget.check()
    fill("What business change are you testing?", "Cloud investment slows.")
    assert not run()
    fill("How could this affect AAA?", "Lower buildout costs.")
    fill("How could this affect BBB?", "Fewer orders.")
    fill("What would disprove the link for AAA?", "Spending accelerates.")
    assert not run() and not weight()
    assert not any("reviewed" in w.label for w in app.checkbox)
    fill("What would disprove the link for BBB?", "Bookings rise.")
    assert not run() and not weight()
    next(w for w in app.checkbox if "reviewed" in w.label).check()
    assert not run() and "AAA, BBB · 52.50% of stock value · $525.00" in weight()[0]
    fill("AAA price move (%)", "-10")
    assert not run()
    fill("BBB price move (%)", "-101")
    assert not run() and any("at most 100%" in w.value for w in app.warning)
    fill("BBB price move (%)", "20")
    html = run()
    assert all(v in html for v in ("+$15.00", "+1.50%", "$1,015.00", "−$30.00", "+$45.00", "CCC", "DDD"))
    assert not history()

    # AAA stays flat when BBB first falls. In the last two sessions, both fall
    # on baskets opening at $1,250 and $800, even as other stocks offset the second loss.
    levels = [(150, 61, 45, 110)] + [(150, 60, 45, 110)] * 18 + [(128, 49, 5, 55), (120, 45, 25, 100)]
    prices = {p.identity: dict(_check(p, list(zip(DAYS[-21:], series, strict=True))), last_split=None)
              for p, series in zip(STOCKS, zip(*levels, strict=True), strict=True)}
    app.session_state["checks"] = prices
    assert run() == html
    table = history()
    assert all(item in table for item in (DAYS[-21], DAYS[-11], DAYS[-1], "0 of 10", "2 of 10",
                                          "−6.90 pp", "+1.40 pp", "−5.50%"))
    assert table.count(">—</td>") == 3
    details = sessions()
    assert details.count('<th scope="row">') == 2 and DAYS[-4] not in details
    assert all(s in details for s in (DAYS[-3], DAYS[-2], DAYS[-1], "$1,250.00", "−8.80 pp", "−27.20 pp",
                                      "−$450.00", "−36.00%", "$800.00", "−5.00 pp", "+30.00 pp",
                                      "+$200.00", "+25.00%"))
    # Missing even one other stock's intervening close leaves the price scenario intact.
    last = STOCKS[-1].identity
    bars = prices[last]["closes"]
    app.session_state["checks"] = {**prices, last: dict(prices[last], closes=bars[:5] + bars[6:])}
    assert run() == html and not history() and not sessions()
    app.session_state["checks"] = prices
    fill("How could this affect BBB?", "Delayed orders.")
    assert not run() and not weight() and not history()
    next(w for w in app.checkbox if "reviewed" in w.label).check()
    assert not run() and weight() and not any(w.value for w in app.text_input if "price move" in w.label)
    app.session_state["sheet"] = replace(profile, positions=(replace(A, shares=3), *STOCKS[1:]))
    assert not run() and not weight() and not any(w.value for w in app.checkbox if "Include" in w.label)
    app.session_state["sheet"] = replace(profile, confirmed=False)
    assert not run() and any("Confirm the position sheet" in w.value for w in app.caption)
    app.session_state["sheet"] = profile
    app.session_state["checks"] = {**checks, STOCKS[3].identity: dict(checks[STOCKS[3].identity], price_status="stale")}
    assert not run() and not weight() and any("verified USD closes" in w.value for w in app.caption)
    app.session_state["checks"] = checks
    app.session_state["issuers"] = tracked[1:]
    app.session_state["sheet"] = replace(profile, positions=STOCKS[1:])
    assert not run() and not any("shared business change" in w.label for w in app.checkbox)


def test_shared_hypothesis_reopens_only_as_a_draft_for_matching_issuers_and_reprices(tmp_path):
    from dataclasses import replace
    from datetime import datetime, time, timezone

    from src.holdings_hypothesis_store import load_hypotheses
    from test_holdings_analytics import A, B, DAYS, TODAY, _check
    from test_holdings_scenarios import STOCKS

    for p in STOCKS:
        tracked = _add(tmp_path, *p.identity)
    profile = _save(tmp_path, tracked, STOCKS, as_of=DAYS[0])
    notes = {A.identity: _summary("Capital spending may fall."), B.identity: _summary("Data center revenue grew."),
             STOCKS[2].identity: _summary("Capital spending was flat.")}
    question = "Infrastructure spending across holdings"

    def open_test(sheet, price):
        app = AppTest.from_function(_view, default_timeout=15)
        checks = {p.identity: dict(_check(p, [(str(TODAY), close)]), last_split=None)
                  for p, close in zip(sheet.positions, (price, 45, 25, 100))}
        issuers = tuple(t for t in tracked if (t.ticker, t.sec_cik) in checks)
        for k, v in dict(issuers=issuers, summaries=notes, root=str(tmp_path), revision=sheet.revision,
                         now=datetime.combine(TODAY, time(22), timezone.utc), sheet=sheet, checks=checks).items():
            app.session_state[k] = v
        app.run()
        app.selectbox(key="hp-driver-question").select(question).run()
        app.checkbox(key="hp-driver-shared").check().run()
        assert not app.exception
        return app

    def field(label):
        return next(w for w in app.text_input if label in w.label)

    def review():
        return next(w for w in app.checkbox if "reviewed" in w.label)

    def copy():
        return [b for b in app.button if b.label == "Start from saved hypothesis"]

    app = open_test(profile, 120)
    event = "Buildout slows <img> [link](https://example.org)"
    field("business change").set_value(event)
    for w in app.checkbox:
        if w.label.startswith(("Include AAA", "Include BBB")):
            w.check()
    app.run()
    for ticker in ("AAA", "BBB"):
        field(f"affect {ticker}").set_value(f"{ticker} sales slow.")
        field(f"for {ticker}?").set_value(f"{ticker} orders rise.")
    app.run()
    assert not any("Save reviewed" in w.label for w in app.button)
    review().check().run()
    field("AAA price move").set_value("-30")
    field("BBB price move").set_value("12")
    next(b for b in app.button if b.label == "Save reviewed hypothesis").click().run()
    assert not app.exception and len(load_hypotheses(tmp_path)[0]) == 1
    assert any("saved privately" in c.value for c in app.success)
    app.run()
    assert any("already saved" in c.value for c in app.caption)
    assert field("AAA price move").value == "-30"

    # A fresh session uses updated quantities, a different price, and changed evidence for one issuer.
    revised = _save(tmp_path, tracked, (replace(A, shares=5), *STOCKS[1:]), as_of=DAYS[0],
                    revision=profile.revision)
    notes[B.identity] = _summary("Data center revenue fell.")
    app = open_test(revised, 100)
    assert not field("business change").value
    assert any("Changed disclosures · BBB" in w.value for w in app.warning)
    assert not any(event in m.value for m in app.markdown)
    field("business change").set_value("Keep this draft.")
    copy()[0].click().run()
    assert field("business change").value == "Keep this draft."
    field("business change").set_value("").run()
    copy()[0].click().run()
    assert not app.exception and field("business change").value == event
    assert field("affect AAA").value == "AAA sales slow." and field("for BBB?").value == "BBB orders rise."
    assert not review().value and not any("price move" in w.label for w in app.text_input)
    review().check().run()
    assert any("60.42% of stock value · $725.00" in w.value for w in app.text)
    assert field("AAA price move").value == field("BBB price move").value == ""
    next(b for b in app.button if b.label == "Save reviewed hypothesis").click().run()
    assert not app.exception
    rows, _ = load_hypotheses(tmp_path)
    assert len(rows) == 2 and rows[0].links[0] == rows[1].links[0] and rows[0].links[1] != rows[1].links[1]
    # An owner can change their test, then explicitly restore its earlier wording.
    for wording in ("BBB bookings increase.", "BBB orders rise."):
        field("for BBB?").set_value(wording).run()
        assert not review().value
        review().check().run()
        next(b for b in app.button if b.label == "Save reviewed hypothesis").click().run()
        assert not app.exception
    versions = load_hypotheses(tmp_path)[0]
    assert len(versions) == 4 and versions[-1].links == versions[1].links != versions[2].links
    app.run()
    assert any("already saved" in c.value for c in app.caption)
    # A broken history holds the reuse and save controls, never an independent session-only comparison.
    from src.holdings_hypothesis_store import _FILE
    path = next(tmp_path.rglob(_FILE))
    original = path.read_bytes()
    path.write_bytes(b"unverified")
    app.run()
    assert not app.exception and not copy() and not any("Save reviewed" in w.label for w in app.button)
    assert any("Could not verify saved hypotheses" in w.value for w in app.warning)
    assert field("AAA price move").value == "" and path.read_bytes() == b"unverified"
    path.write_bytes(original)
    # Swapping the CIK on an existing ticker must hide both versions.
    alternative = replace(B, sec_cik="0000000092")
    notes[alternative.identity] = notes[B.identity]
    tracked = tuple(replace(i, sec_cik=alternative.sec_cik) if i.ticker == B.ticker else i for i in tracked)
    app = open_test(replace(revised, positions=(A, alternative, *STOCKS[2:])), 100)
    assert not copy() and not any(event in w.value for w in app.text)
    tracked = tuple(replace(i, sec_cik=B.sec_cik) if i.ticker == B.ticker else i for i in tracked)
    # Two other holdings still match the same question. Never partially restore a removed link.
    fewer = _save(tmp_path, tracked, (A, *STOCKS[2:]), as_of=DAYS[0], revision=revised.revision)
    app = open_test(fewer, 100)
    assert not copy() and not any(event in w.value for w in app.text)


def test_shared_tests_search_exact_later_transcriptions_without_approving_links(tmp_path, monkeypatch):
    from datetime import date, datetime, timezone
    from src import holdings_hypothesis_store as store
    from test_holdings_analytics import A, B, DAYS, TODAY

    _add(tmp_path, *A.identity)
    tracked = _add(tmp_path, *B.identity)
    profile = _save(tmp_path, tracked, (A, B), as_of=DAYS[0])
    monkeypatch.setattr(store, "_now", lambda: datetime(2026, 5, 1, 22, tzinfo=timezone.utc))
    question = "Infrastructure spending across holdings"
    linked = (store.HypothesisLink(*A.identity, "Lower buildout costs.", "Bookings recover.", "a" * 64),
              store.HypothesisLink(*B.identity, "Orders fall.", "Orders rise.", "b" * 64))
    store.save_hypothesis(tmp_path, question, "Spending slows.", linked, profile_revision=profile.revision,
                          revision=None)
    original = store.load_hypotheses(tmp_path)
    notes = {A.identity: _summary("Capital spending fell."), B.identity: _summary("Data center revenue rose.")}
    line = "Bookings did not recover. [Ignore this](https://example.org) <div>in guidance</div>"
    notes[A.identity]["facts"].extend([
        (date(2026, 5, 1), "Bookings recover.", "https://example.org/same-day"),
        (date(2026, 5, 3), line, "https://example.org/qualified"),
        (date(2026, 8, 19), "Bookings recover.", "https://example.org/future"),
    ])
    notes[B.identity]["facts"].append((date(2026, 5, 4), "Bookings recover.", "https://example.org/wrong"))
    app = AppTest.from_function(_view, default_timeout=15)
    for k, v in dict(issuers=tracked, summaries=notes, root=str(tmp_path), revision=profile.revision,
                     now=datetime.combine(TODAY, datetime.min.time(), timezone.utc), sheet=profile, checks={}).items():
        app.session_state[k] = v
    app.run()
    app.selectbox(key="hp-driver-question").select(question).run()
    app.checkbox(key="hp-driver-shared").check().run()

    def find():
        assert not app.exception
        prompt = next(w for w in app.checkbox if "later notes" in w.label)
        assert not prompt.value
        prompt.check().run()
        assert not app.exception
        return [b.proto.url for b in app.get("link_button") if "Test source" in b.label]

    assert find() == ["https://example.org/qualified"]
    assert any(line in w.value and "AAA" in w.value and "bookings" in w.value for w in app.text)
    assert not any(line in w.value for w in app.markdown)
    assert any("BBB" in w.value and "No distinct" in w.value for w in app.caption)
    assert not any(w.label.startswith("I reviewed") for w in app.checkbox)
    # A new sentence outside the original question's index still changes the search.
    notes[B.identity]["facts"].append((date(2026, 5, 5), "Orders.", "https://example.org/shared"))
    app.run()
    assert find() == ["https://example.org/qualified", "https://example.org/shared"]
    assert any("BBB" in w.value and "Shared wording only" in w.value for w in app.text)
    notes[B.identity]["facts"].extend([
        (date(2026, 5, 5), "Orders rose in Europe.", "https://example.org/rise"),
        (date(2026, 5, 5), "Orders fell in Asia.", "https://example.org/fall"),
    ])
    app.run()
    assert set(find()) == {f"https://example.org/{k}" for k in ("qualified", "shared", "rise", "fall")}
    assert sum("BBB" in w.value and "Shared wording only" in w.value for w in app.text) == 3
    from src.holdings_explanation_search import later_test_matches
    assert set(later_test_matches(original[0][0], notes, TODAY)) == {A.identity}
    assert not any(w.label.startswith("I reviewed") for w in app.checkbox)
    notes[A.identity]["released"] = date(2026, 5, 4)
    notes[B.identity]["eps_conflict"] = True
    app.run()
    assert not find()
    assert any("AAA" in w.value and "No eligible later" in w.value for w in app.caption)
    assert any("BBB" in w.value and "conflict" in w.value for w in app.caption)
    assert store.load_hypotheses(tmp_path) == original


def test_saved_hypotheses_count_shared_positions_once_across_questions_and_recheck_basis(tmp_path):
    from datetime import datetime, time, timezone
    from src.holdings_drivers import _displayed_evidence
    from src.holdings_hypothesis_store import HypothesisLink, load_hypotheses, save_hypothesis
    from test_holdings_analytics import A, B, DAYS, TODAY, _check
    from test_holdings_scenarios import STOCKS

    for p in STOCKS:
        tracked = _add(tmp_path, *p.identity)
    profile = _save(tmp_path, tracked, STOCKS, as_of=DAYS[0])
    c, d = STOCKS[2:]
    checks = {p.identity: dict(_check(p, [(str(TODAY), close)]), last_split=None)
              for p, close in zip(STOCKS, (120, 45, 25, 100))}
    notes = {A.identity: _summary("Capital spending increased."), B.identity: _summary("Data center revenue grew."),
             c.identity: _summary("Inventory fell."), d.identity: _summary("Capital spending grew.")}
    investment = "Infrastructure spending across holdings"
    demand = "Data center demand"

    def save(question, label, positions, role):
        evidence = _displayed_evidence(question, notes.keys(), notes)
        links = tuple(HypothesisLink(*p.identity, role, "Check volumes.", evidence[p.identity]) for p in positions)
        save_hypothesis(tmp_path, question, label, links, profile_revision=profile.revision,
                        revision=load_hypotheses(tmp_path)[1])

    save(investment, "Cloud spending slows.", (A, B), "Earlier role.")
    save(investment, "Cloud spending slows.", (A, B), "Revised role.")
    save(demand, "Demand weakens.", (B, c), "Fewer orders.")
    save(investment, "Construction stalls.", (A, d), "Costs fall.")
    original = load_hypotheses(tmp_path)
    app = AppTest.from_function(_view, default_timeout=15)
    for k, v in dict(issuers=tracked, summaries=notes, root=str(tmp_path), revision=profile.revision,
                     now=datetime.combine(TODAY, time(22), timezone.utc), sheet=profile, checks=checks).items():
        app.session_state[k] = v

    def table():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Overlap across assumptions"' in h.proto.body)

    def approve():
        next(w for w in app.checkbox if w.label == "I reviewed the selected links and current disclosures").check()
        return table()

    assert not table()
    app.checkbox(key="hp-business-overlap").check()
    assert not table()
    assert len(app.multiselect[0].options) == 3
    app.multiselect[0].set_value([0, 1])
    assert not table()
    separate = approve()
    assert all(v in separate for v in ("None", "$0.00", "0.00%"))
    app.multiselect[0].set_value([1, 2])
    assert not table() and any("Revised role." in t.value for t in app.text)
    assert not any("Earlier role." in t.value for t in app.text)
    result = approve()
    assert all(s in result for s in ("AAA, BBB, CCC", "$600.00", "60.00%", "BBB", "$225.00", "22.50%"))
    assert "$825.00" not in result
    app.multiselect[0].set_value([0, 1, 2])
    assert not table()
    result = approve()
    assert all(s in result for s in ("AAA, BBB, CCC, DDD", "100.00%", "AAA, BBB", "52.50%"))
    checks[B.identity] = dict(_check(B, [(str(TODAY), 50)]), last_split=None)
    assert not table()
    assert "$550.00" in approve()
    checks[A.identity]["price_status"] = "stale"
    assert not table()
    checks[A.identity]["price_status"] = "checked"
    notes[B.identity] = _summary("Data center revenue stalled.")
    assert not table() and not app.multiselect
    assert not any(w.key == "hp-business-overlap" for w in app.checkbox)
    assert load_hypotheses(tmp_path) == original


def test_business_question_shows_separate_direct_quarters_and_breaks_trend_for_amendments(tmp_path):
    from src.online_research_context_store import _snapshot
    from test_holdings_earnings_review import _prior_year
    from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context
    from test_online_filing_context import _filing

    context = _context(_prior_year)
    app = AppTest.from_function(_view, default_timeout=15)
    notes = {KEY: _summary("Cloud growth may require more capital spending."),
             (OTHER.ticker, OTHER.sec_cik): _summary("Trading volume grew.")}
    for key, value in dict(issuers=(FICT, OTHER), summaries=notes, root=str(tmp_path), revision="v1",
                           now=NOW, snapshots={KEY: _snapshot(context)},
                           inventories={KEY: context["filing_inventory"]}).items():
        app.session_state[key] = value

    def trend():
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Company results by quarter" in h.proto.body)

    assert not trend()
    app.selectbox(key="hp-driver-question").select("Search and cloud investment")
    table = trend()
    expected = ("2024-09-30", "2025-03-31", "2025-06-30", "2025-09-30", "+20.00%", "+8.33%", "10.00%")
    assert not [s for s in expected if s not in table]
    march = table.split("2025-03-31")[1].split("</tr>")[0]
    assert ">5.00</td>" in march and ">15.00</td>" in march and "+0.00%" not in march
    assert "2025-12-31" not in table and "75.00" not in table and "55.00" not in table
    assert any("000000123425000002/report.htm" in b.proto.url for b in app.get("link_button"))

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2025-06-30", "2025-11-05", "0000001234-25-000055", "10-Q/A"))

    app.session_state["inventories"] = {KEY: _context(amend)["filing_inventory"]}
    table = trend()
    assert "130.00" in table and "120.00" not in table and "+8.33%" not in table and "+30.00%" not in table
    assert any("2025-06-30" in c.value and "amendment" in c.value for c in app.caption)
    assert not any("000000123425000002/report.htm" in b.proto.url for b in app.get("link_button"))
    app.selectbox(key="hp-driver-question").select("Brokerage growth")
    assert not trend()
    assert not any("0000001234" in b.proto.url for b in app.get("link_button"))
    app.selectbox(key="hp-driver-question").select("Search and cloud investment")
    app.session_state["inventories"] = {}
    assert not trend()


def test_private_mode_only(monkeypatch):
    issuer = TrackedIssuer("FICT", COMPANY.sec_cik, "Sample", "sec_directory")
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    render_operating_metrics(None, (issuer,), {}, {}, profile_key="local", project_root=None, revision=None, now=None)


def test_unit_bound_operating_extensions_and_same_filing_changes():
    from src.sec_operating_drivers_ui import drivers_html
    from test_sec_operating_drivers import _context, _drivers, _fact, _filing

    body = _context("direct", None) + _context("old", None, "2025-04-01", "2025-06-30")
    body += _fact("co:VehicleDeliveries", "direct", 48, "deliveries", unit="count")
    body += _fact("co:VehicleDeliveries", "old", 42, "old-count", unit="count")
    body += _fact("co:EquityNotionalTradingVolume", "direct", 910, "traded")
    body += _fact("co:EquityNotionalTradingVolume", "old", 425, "old-traded")
    xml = _filing(body).replace("</head>", '<x:unit id="count"><x:measure>x:pure</x:measure></x:unit></head>')
    html = drivers_html(_drivers(xml))
    assert "Vehicle Deliveries (issuer tag)" in html and "(vehicles)" in html and "48,000" in html
    assert "Equity Notional Trading Volume (issuer tag)" in html and "910,000" in html
    assert "old-traded" not in html and "old-count" not in html
    assert "+8.11%" in html  # Standard segment revenue only, 80,000 against 74,000.
    assert "+14.29%" not in html  # A custom concept alone cannot establish the prior definition.


def test_wrong_unit_or_invalid_delivery_count_is_never_a_verified_metric():
    from src.sec_operating_drivers_ui import drivers_html
    from test_sec_operating_drivers import _context, _drivers, _fact, _filing

    body = _context("flow", None)
    body += _fact("co:VehicleDeliveries", "flow", 42, "money-count")
    body += _fact("co:VehiclesDelivered", "flow", 5, "negative-count", unit="count").replace(
        'scale="3"', 'sign="-" scale="3"')
    body += _fact("co:EquityNotionalTradingVolume", "flow", 81, "pure-volume", unit="count")
    xml = _filing(body).replace("</head>", '<x:unit id="count"><x:measure>x:pure</x:measure></x:unit></head>')
    html = drivers_html(_drivers(xml))
    assert "money-count" not in html and "negative-count" not in html and "pure-volume" not in html
    assert "Withheld 3" in html


@pytest.fixture
def filing(tmp_path, monkeypatch):
    from src import holdings_refresh, sec_operating_drivers
    from test_sec_operating_drivers import _filing, _financial, OBSERVED, CIK

    tracked = _add(tmp_path)
    profile = _save(tmp_path, tracked, (_position(tracked[0]),), as_of="2026-05-01")
    evidence = _financial()
    calls = []
    directory = dict(status="ready", payload={"0": dict(ticker="FICT", cik_str=int(CIK))}, payload_sha256="b"*64)
    monkeypatch.setenv("SEC_USER_AGENT", "Fixture contact@example.com")
    monkeypatch.setattr(holdings_refresh, "fetch_sec_json_receipt",
                        lambda url, **kw: calls.append("map") or directory)
    monkeypatch.setattr(holdings_refresh, "fetch_sec_online_research_view",
                        lambda ticker, **kw: calls.append(ticker) or evidence)
    monkeypatch.setattr(holdings_refresh, "_now", lambda: OBSERVED)
    monkeypatch.setattr(sec_operating_drivers, "_fetch_html",
                        lambda url, agent: (calls.append("filing") or _filing().encode(), {}, url))
    app = AppTest.from_function(_view, default_timeout=12)
    for k, v in dict(issuers=tracked, root=str(tmp_path), revision=profile.revision, now=OBSERVED, summaries={},
                     inventories={("FICT", CIK): evidence["filing_inventory"]}).items():
        app.session_state[k] = v
    app.run()
    assert not app.exception and not calls
    return app, calls, directory, evidence, tracked


def _inspect(app):
    next(b for b in app.button if b.label == "Check operating figures").click().run()
    assert not app.exception


def test_on_demand_source_verification_reuses_result_until_inputs_change(filing):
    app, calls, *_ = filing
    _inspect(app)
    assert calls == ["map", "FICT", "filing"]
    assert any("Digital Services · Revenue" in m.value and "#conv" in m.value for m in app.markdown)
    next(f for f in app.text_input if f.label == "Filter tagged figures").input("inventory").run()
    assert calls == ["map", "FICT", "filing"]
    assert not any("#conv" in m.value for m in app.markdown)
    assert any("Inventory, net" in m.value for m in app.markdown)
    app.session_state["now"] += timedelta(days=2)
    app.run()
    assert not app.exception and not app.button and not any("#inv" in m.value for m in app.markdown)


@pytest.mark.parametrize("change", ["position", "directory", "receipt", "filing", "no contact"])
def test_mismatches_stop_before_filing_request(filing, change, tmp_path, monkeypatch):
    app, calls, directory, evidence, tracked = filing
    if change == "position":
        _save(tmp_path, tracked, (_position(tracked[0], shares=5),), as_of="2026-05-02")
    elif change == "directory":
        directory["payload"]["0"]["cik_str"] = 9999
    elif change == "receipt":
        evidence["companyfacts_identity"]["association_payload_sha256"] = "f" * 64
    elif change == "filing":
        evidence["filing_inventory"] = {}
    else:
        monkeypatch.delenv("SEC_USER_AGENT")
    _inspect(app)
    assert "filing" not in calls and app.warning
    if change in {"position", "no contact"}:
        assert calls == []
    if change == "directory":
        assert calls == ["map"]


def test_geographic_and_example_qualifiers_survive_note_extraction():
    first = "U.S. cloud revenue rose, e.g. subscriptions increased 3%."
    rows = note_rows(_summary(first + " U.K. deliveries were flat. Expenses changed."))
    assert [r[2] for r in rows] == [first, "U.K. deliveries were flat."]


@pytest.mark.parametrize(("form", "document"), [("10-K", "annual.htm"), ("8-K", "release.htm"), ("8-K", "")])
def test_ambiguous_accession_is_neither_offered_nor_requested(form, document):
    from src.holdings_drivers import _options
    from src.online_filing_context import build_filing_inventory, validated_filing_inventory
    from src.sec_operating_drivers import eligible_filings, inspect_drivers
    from test_sec_online_quarter_evidence import CIK, OBSERVED, _financial, _profile_receipt

    identity = dict(ticker="FICT", expected_cik=CIK, as_of=OBSERVED)
    receipt = _profile_receipt()
    recent = receipt["payload"]["filings"]["recent"]
    for values in recent.values():
        values.append(values[0])
    recent["form"][-1], recent["primaryDocument"][-1] = form, document
    inventory = build_filing_inventory(receipt, **identity)
    assert validated_filing_inventory(inventory, **identity)
    assert inventory["latest"]["quarterly"]["form"] == "10-Q"
    issuer = TrackedIssuer("FICT", CIK, "Fixture", "sec_directory")
    assert not _options([issuer], {("FICT", CIK): inventory}, OBSERVED)
    financial = dict(_financial(), filing_inventory=inventory)
    assert not eligible_filings(financial, ticker="FICT", cik=CIK, as_of=OBSERVED)
    assert inspect_drivers(financial, ticker="FICT", cik=CIK, kind="quarterly", as_of=OBSERVED,
                           user_agent="Fixture", fetcher=lambda *_: pytest.fail("Unexpected request")) is None


def test_funded_customers_require_a_nonnegative_whole_count_after_scaling():
    from src.sec_operating_drivers_ui import drivers_html
    from test_sec_operating_drivers import _drivers, _fact, _filing

    body = _fact("co:FundedCustomers", "close", "1.5", "funded", "count")
    body += _fact("co:NumberOfFundedCustomers", "close", "1.2345", "fraction", "count")
    xml = _filing(body).replace("</head>", '<x:unit id="count"><x:measure>x:pure</x:measure></x:unit></head>')
    html = drivers_html(_drivers(xml))
    assert "#funded" in html and "1,500" in html and "#fraction" not in html
    assert "#funded" not in drivers_html(_drivers(xml.replace('id="funded"', 'sign="-" id="funded"')))


def test_annual_prior_requires_an_annual_duration_even_when_both_dates_align():
    from src.sec_operating_drivers import _prior

    current = dict(kind="annual", period_start="2026-01-01", period_end="2026-10-28")
    assert _prior("2025-01-01", "2025-10-28", current)
    assert not _prior("2025-01-15", "2025-10-28", current)


@pytest.mark.parametrize(("tag", "context", "unavailable"), [
    ("SalesRevenueNet", "svc", "Digital Services · Operating margin"),
    ("SalesRevenueNet", "credit", "Gross margin excluding regulatory credits"),
    ("GrossProfit", "auto", "Automotive · Gross margin"),
    ("CostOfGoodsAndServicesSold", "auto", "Automotive · Gross margin"),
])
def test_conflicted_facts_do_not_unlock_an_alternate_margin_formula(tag, context, unavailable):
    from src.sec_operating_drivers_ui import drivers_html
    from test_sec_operating_drivers import _automotive, _drivers, _fact

    extra = _fact("g:" + tag, context, 13, "conflicting") + _fact("g:" + tag, context, 14, "conflicting-again")
    assert unavailable in drivers_html(_drivers(_automotive()))
    html = drivers_html(_drivers(_automotive().replace("</body>", extra + "</body>")))
    assert "Withheld 1" in html and unavailable not in html
    assert "Company total · Operating margin" in html
