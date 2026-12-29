"""Four synthetic holdings, separate statement and market evidence, no provider calls."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json

import pytest

from src import holdings_review_ui
from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import _snapshot
from test_holdings_earnings_review import _prior_year
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import FICT, KEY, OTHER, _context
from test_holdings_review_ui import _NOW, _open
from test_holdings_valuation_bridge import _inventory
from test_online_filing_context import _filing

pytest_plugins = ("test_holdings_review_ui",)


def _after_close(facts, filings):
    _prior_year(facts, filings)
    for field in facts.values():
        for rows in field.get("units", {}).values():
            for row in rows:
                if row["accn"] == "0000001234-25-000003":
                    row["filed"] = "2025-11-03"
    for row in filings:
        if row["accessionNumber"] == "0000001234-25-000003":
            row.update(filingDate="2025-11-03", acceptanceDateTime="2025-11-03T22:11:00Z")


@pytest.fixture
def review(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    for check in checks.values():
        check.update(last_split=None, filing_success_at=_NOW.isoformat())
    days = [f"2025-11-{n:02}" for n in (3, 4, 5, 6, 7, 10)]
    checks[KEY]["closes"][:0] = list(zip(days, (100, 110, 108, 109, 112, 115), strict=True))
    funds = {"SPY": [(day, 100 + i) for i, day in enumerate(days)]}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    saved = {KEY: _snapshot(_context(_after_close))}
    inventories = {KEY: saved[KEY]["context"]["filing_inventory"]}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: (saved, inventories, set()))
    return saved, inventories


def _render(app):
    app.session_state["hp-post-earnings"] = True
    app.run()
    assert not app.exception
    return next(n.proto.body for n in app.get("html") if 'aria-label="Post-earnings comparison"' in n.proto.body)


def _results(hour=13, *, form="8-K", item="2.02,9.01", number=30):
    row = _filing("2026-03-01", "2026-03-01", f"0000001234-26-{number:06d}", form, items=item)
    return dict(row, acceptanceDateTime=f"2026-03-01T{hour:02d}:00:00Z")


def test_private_measure_review_matches_exact_checked_quarter_and_keeps_transcriptions_separate(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_business_store as store
    from test_holdings_business_store import READING
    from test_online_research_tools import reseal_inventory

    tracked, checks = portfolio
    previous = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, previous.positions, as_of=previous.as_of, project_root=tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    raw = review[1][KEY]
    observed = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(raw).replace(raw["observed_at"], observed)))
    checks[KEY]["filing_success_at"] = observed
    row = replace(READING, start="2025-07-01", end="2025-09-30", published="2025-11-03",
                  excerpt="Private wording <script>inert</script>", amount="25")
    clock = [_NOW.replace(year=2025, month=11, day=3)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])

    def append(**fields):
        clock[0] += timedelta(seconds=1)
        draft = replace(row, **fields, saved_at=clock[0].isoformat())
        store.save_reading(tmp_path, draft, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])

    append(start="2025-04-01", end="2025-06-30", amount="20")
    append(ticker="MOCK", sec_cik="0000005678", metric="Other issuer")
    append(start="2025-07-02", metric="Another interval")
    append(metric="Customers", unit="Count", amount="200", timing="Quarter end", excerpt="Reached 200.")
    append(amount="30", excerpt="Superseded wording")
    clock[0] = _NOW - timedelta(minutes=1)
    append()
    records = store.load_readings(tmp_path)
    app = _open(tmp_path)

    def measures():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="My quarterly measures"' in h.proto.body)

    table = measures()
    assert all(t in table for t in ("Net deposits", "Customers", "+5 (+25.00%)", "Quarter end",
                                    "Saved after filing", "Saved before filing"))
    assert "Other issuer" not in table and "Another interval" not in table
    assert not any("Superseded wording" in t.value for t in app.text)
    assert any(row.excerpt in t.value for t in app.text)
    assert not any(row.excerpt in t.value for t in app.markdown)
    assert any(b.proto.url == row.source for b in app.get("link_button"))
    assert store.load_readings(tmp_path) == records
    append(definition="Transfers only.", amount="10", excerpt="Corrected to ten.")
    assert "Basis changed" in measures() and not any(row.excerpt in t.value for t in app.text)
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert not measures()
    app.radio(key="hp-post-period").set_value("Direct quarters")
    checks[KEY]["filing_success_at"] = (_NOW - timedelta(hours=1, seconds=1)).isoformat()
    assert not measures()
    checks[KEY]["filing_success_at"] = observed
    history = tmp_path / "outputs/local/personal-research-lists" / store._FILE
    assert history.is_file()
    history.write_bytes(b"damaged")
    assert not measures() and any("operating measures" in w.value for w in app.warning)
    assert any(b.proto.label == "Open FICT 10-Q" and b.proto.url == raw["latest"]["quarterly"]["source_url"]
               for b in app.get("link_button"))
    assert history.read_bytes() == b"damaged" and load_position_profile("local", tracked, project_root=tmp_path) == profile


def _quarterly_units(tmp_path, portfolio, review, monkeypatch):
    from src import holdings_business_history as history
    from test_holdings_business_store import READING

    tracked, _ = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    confirmed = save_positions("local", tracked, before.positions, as_of=before.as_of, project_root=tmp_path)
    _quarter_pair(review, baseline=3)
    early = dict(start="2025-04-01", end="2025-06-30", published="2025-08-04", saved_at="2025-08-04T15:00:00Z")
    late = dict(start=ENTRY.start, end=ENTRY.end, published="2025-11-03", saved_at="2025-11-04T16:00:00Z")
    cash = replace(READING, metric="Service revenue", amount="50", definition="Revenue for completed jobs.",
                   excerpt="Revenue of USD 50 million.", **early)
    count = replace(READING, metric="Jobs", unit="Units in millions", definition="Jobs completed.", amount="5",
                    excerpt="Completed five million jobs.", source="https://example.org/jobs", **early)
    rows = [cash, count, replace(cash, amount="54", excerpt="USD 54 million.", **late),
            replace(count, amount="6", excerpt="Six million jobs.", **late)]
    rows.extend([replace(rows[3], timing="Quarter end", metric="Clients"),
                 replace(rows[2], start="2025-07-02", metric="Other period"),
                 replace(rows[2], sec_cik="0000005678", metric="Other issuer")])
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(rows), "same-revision"))
    app = _open(tmp_path)
    return confirmed, rows, app


def test_post_earnings_balance_change_needs_current_sources_and_the_checked_quarter(tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    confirmed, rows, app = _quarterly_units(tmp_path, portfolio, review, monkeypatch)
    starting = replace(rows[0], metric="Assets", timing="Quarter end", amount="100",
                       definition="Client assets.", excerpt="Assets of USD 100 million.", source="https://example.org/base")
    ending = replace(rows[2], metric="Assets", timing="Quarter end", amount="97",
                     definition=starting.definition, excerpt="Assets of USD 97 million.")
    net = replace(rows[2], metric="Net flows", amount="2", definition="Net client transfers.",
                  excerpt="Positive net transfers of USD 2 million.")
    rows[:] = [starting, ending, net, *rows[4:]]

    def render():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if "Balance change and net flow" in h.proto.body)

    def choose(label):
        return next(w for w in app.selectbox if w.label == label)

    def confirm():
        return next(c for c in app.checkbox if "confirmed this net flow" in c.label)

    assert not render()
    assert choose("Quarter-end balance").options == ["Assets"]
    choose("Quarter-end balance").select(ending.metric)
    assert not render()
    assert choose("Quarterly net flow").options == [net.metric]
    choose("Quarterly net flow").select(net.metric)
    assert not render() and any(b.proto.url == starting.source for b in app.get("link_button"))
    confirm().check()
    assert "−$5,000,000.00" in render() and any("fell despite net inflows" in c.value for c in app.caption)
    prior = replace(starting, start="2025-01-01", end="2025-03-31", amount="104", excerpt="Earlier balance.")
    inflow = replace(net, start=starting.start, end=starting.end, amount="1", excerpt="Earlier inflow.")
    rows.extend([prior, inflow])
    assert render()
    include = "Include earlier balances and flows for the same business"
    next(c for c in app.checkbox if c.label == include).check()
    assert render() and any("fell despite net inflows for 2 consecutive quarters" in c.value for c in app.caption)
    assert any("Consecutive balance changes" in h.proto.body and "−$10,000,000.00" in h.proto.body
               for h in app.get("html"))
    rows.append(replace(inflow, source="https://example.org/new", saved_at="2025-11-04T17:00:00Z"))
    assert render() and not next(c for c in app.checkbox if c.label == include).value
    assert not any("Consecutive balance changes" in h.proto.body for h in app.get("html"))
    rows.append(replace(inflow, definition="Only transfers in.", saved_at="2025-11-04T18:00:00Z"))
    assert render() and not any(c.label == include for c in app.checkbox)
    rows.append(replace(starting, source="https://example.org/revision", saved_at="2025-11-05T00:00:00Z"))
    assert not render() and not confirm().value
    assert not any(b.proto.url == starting.source for b in app.get("link_button"))
    confirm().check()
    assert render()
    rows.append(replace(ending, definition="Client assets excluding cash.", saved_at="2025-11-06T00:00:00Z"))
    assert not render() and any("Basis changed" in c.value for c in app.caption)
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not render() and not any(w.label == "Quarter-end balance" for w in app.selectbox)
    assert load_position_profile("local", tracked, project_root=tmp_path) == confirmed


def test_opening_correction_changes_the_unexplained_balance_only_for_earlier_forecasts(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence

    income = replace(ENTRY, saved_at="2025-09-02T16:00:00Z")
    sales = replace(ENTRY, basis="Revenues", usd="140", saved_at="2025-09-22T16:00:00Z")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (income, sales))
    _, rows, app = _quarterly_units(tmp_path, portfolio, review, monkeypatch)
    opening = replace(rows[0], metric="Assets", timing="Quarter end", amount="100", definition="Client assets.",
                      excerpt="Client assets of USD 100 million.", source="https://example.org/original")
    revised = replace(opening, amount="104", saved_at="2025-09-12T16:00:00Z",
                      excerpt="Corrected to 104.", source="https://example.org/corrected")
    closing = replace(rows[2], metric=opening.metric, timing=opening.timing, definition=opening.definition,
                      amount="105", excerpt="Assets of USD 105 million.")
    net = replace(rows[2], metric="Net transfers", amount="3", excerpt="Net inflows of USD 3 million.",
                  definition="Net client transfers.", saved_at="2025-11-04T16:01:00Z")
    rows[:] = [opening, revised, closing, net]

    def table(name="Opening balance corrections since forecast"):
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if name in h.proto.body)

    def confirm():
        next(c for c in app.checkbox if "confirmed this net flow" in c.label).check()
        return table()

    assert not table()
    for label, value in (("Quarter-end balance", opening.metric), ("Quarterly net flow", net.metric)):
        next(w for w in app.selectbox if w.label == label).select(value)
        assert not table()
    restored = confirm()
    assert all(s in restored for s in ("Net income", "2025-09-02", "+$2,000,000.00", "−$2,000,000.00"))
    assert "2025-09-22" not in restored and "Revenue" not in restored
    assert any("unexplained change reversed" in c.value for c in app.caption)
    assert any(b.proto.url == opening.source and "Pre-lock opening" in b.proto.label for b in app.get("link_button"))
    rows[0] = replace(opening, source="https://example.org/replaced")
    assert not table() and confirm() == restored
    # A change made at the lock instant remains ambiguous even after a subsequent correction.
    rows.insert(1, replace(opening, amount="101", saved_at=income.saved_at))
    assert not table() and not confirm() and not table("Corrections since forecast")
    assert "−$2,000,000.00" in table("Balance change and net flow")
    rows.pop(1)
    rows[0] = replace(opening, definition="Excludes cash.")
    assert not table() and not confirm()
    assert "Basis changed" in table("Corrections since forecast")


def test_quarterly_unit_comparison_uses_only_exact_period_and_current_readings(tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    confirmed, rows, app = _quarterly_units(tmp_path, portfolio, review, monkeypatch)
    cash, count = rows[:2]

    def render():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if "Volume and dollars per unit" in h.proto.body)

    def select(label):
        return next(w for w in app.selectbox if w.label == label)

    def choose_pair():
        assert select("Quarterly dollar measure").options == ["Service revenue"]
        select("Quarterly dollar measure").select(cash.metric)
        assert not render()
        assert select("Quarterly activity measure").options == ["Jobs"]
        select("Quarterly activity measure").select(count.metric)
        assert not render()

    assert not render()
    choose_pair()
    next(w for w in app.checkbox if w.label == "Compare these measures as dollars per unit").check()
    table = render()
    assert all(x in table for x in ("$10.00", "$9.00", cash.end, ENTRY.end))
    assert any(count.excerpt in w.value for w in app.text)
    assert any(b.proto.url == count.source for b in app.get("link_button"))
    # A correction invalidates the previous review even with an unchanged storage revision.
    rows.append(replace(count, amount="10", excerpt="Correction to ten million.", saved_at="2025-11-06T16:00:00Z"))
    assert not render()
    next(w for w in app.checkbox if w.label == "Compare these measures as dollars per unit").check()
    assert "$5.00" in render() and not any(count.excerpt in w.value for w in app.text)
    rows.append(replace(rows[-1], definition="Includes unfinished jobs.", saved_at="2025-11-07T16:00:00Z"))
    assert not render() and any("Basis changed" in w.value for w in app.caption)
    rows.pop()
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not render() and not any(w.label == "Quarterly dollar measure" for w in app.selectbox)
    assert load_position_profile("local", tracked, project_root=tmp_path) == confirmed


def test_post_earnings_rechecks_prior_unit_and_margin_pressure_on_the_selected_quarter(
        tmp_path, portfolio, review, monkeypatch):
    _, rows, app = _quarterly_units(tmp_path, portfolio, review, monkeypatch)
    earlier = dict(start="2025-01-01", end="2025-03-31", published="2025-05-05", saved_at="2025-05-06T12:00:00Z")
    sales = replace(rows[0], amount="48", excerpt="Sales of USD 48 million.", **earlier)
    activity = replace(rows[1], amount="4", excerpt="Four million completed jobs.", **earlier)
    profit = dict(metric="Service profit", definition="Profit from completed jobs.")
    rows.extend([sales, activity, replace(sales, **profit, amount="12", excerpt="Profit of USD 12 million."),
                 replace(rows[0], **profit, amount="10", excerpt="Profit of USD 10 million."),
                 replace(rows[2], **profit, amount="9", excerpt="Profit of USD 9 million.")])

    def render():
        _render(app)
        assert not app.exception

    def choose(label, item):
        next(w for w in app.selectbox if w.label == label).select(item)
        render()

    def check(label):
        next(w for w in app.checkbox if w.label.startswith(label)).check()
        render()

    def table(name):
        return "".join(h.proto.body for h in app.get("html") if name in h.proto.body)

    render()
    choose("Quarterly dollar measure", "Service revenue")
    choose("Quarterly activity measure", "Jobs")
    assert any(activity.excerpt in t.value for t in app.text)
    assert not table("Consecutive per-unit comparisons")
    check("Compare these measures as dollars per unit")
    assert all(v in table("Consecutive per-unit comparisons") for v in ("$12.00", "$10.00", "$9.00"))
    assert all(v in table("Activity needed to match earlier dollars")
               for v in ("Earlier comparison", "4,800,000.00", "+5.00 pp", "Latest readings", "+8.89 pp"))
    assert any("dollars per unit fell in both" in c.value for c in app.caption)
    choose("Revenue measure for margin", "Service revenue")
    choose("Profit measure for margin", "Service profit")
    check("I confirmed revenue and profit")
    assert any("Profit of USD 12 million" in t.value for t in app.text)
    assert not table("Consecutive quarterly margin changes")
    check("Include earlier quarters with the same business scope")
    assert all(v in table("Consecutive quarterly margin changes") for v in ("25.00%", "20.00%", "16.67%"))
    assert any("margin fell in 2 consecutive comparisons" in c.value for c in app.caption)
    # A changed source for the earliest sales figure invalidates both comparisons, even at the same storage revision.
    rows.append(replace(sales, source="https://example.org/updated", saved_at="2025-11-10T15:00:00Z"))
    render()
    assert not table("Consecutive per-unit comparisons") and not table("Consecutive quarterly margin changes")
    assert table("Quarterly profit margins")
    assert any(b.proto.url == rows[-1].source for b in app.get("link_button"))
    rows.append(replace(sales, definition="Another business.", saved_at="2025-11-11T15:00:00Z"))
    render()
    check("Compare these measures as dollars per unit")
    assert table("Volume and dollars per unit") and not table("Consecutive per-unit comparisons")
    assert "Earlier comparison" not in table("Activity needed to match earlier dollars")
    assert not any(w.label.startswith("Include earlier quarters") for w in app.checkbox)
    assert not any(activity.excerpt in t.value for t in app.text)


def test_margin_correction_can_reverse_the_trend_for_only_one_lock_and_invalidates_source_review(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence

    income = replace(ENTRY, saved_at="2025-09-02T16:00:00Z")
    sales = replace(ENTRY, basis="Revenues", usd="140", saved_at="2025-09-22T16:00:00Z")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (income, sales))
    _, rows, app = _quarterly_units(tmp_path, portfolio, review, monkeypatch)
    old = replace(rows[0], metric="Service profit", definition="Profit from completed jobs.",
                  amount="10", excerpt="USD 10 million in profit.", source="https://example.org/profit")
    revised = replace(old, amount="8", excerpt="Revised profit USD 8 million.", saved_at="2025-09-12T16:00:00Z")
    current = replace(rows[2], metric=old.metric, definition=old.definition, amount="9",
                      excerpt="USD 9 million in profit.", source="https://example.org/current")
    rows[2:2] = [old, revised]
    rows.append(current)

    def table():
        _render(app)
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Profit margins since forecast" in h.proto.body)

    def confirm():
        next(c for c in app.checkbox if c.label.startswith("I confirmed revenue and profit")).check()
        return table()

    assert not table()
    for label, value in (("Revenue measure for margin", "Service revenue"), ("Profit measure for margin", old.metric)):
        selector = next(w for w in app.selectbox if w.label == label)
        assert "Other period" not in selector.options and "Other issuer" not in selector.options
        selector.select(value)
        assert not table()
    body = confirm()
    assert all(v in body for v in ("Net income", "2025-09-02", "20.00%", "16.00%", "16.67%", "−3.33 pp", "+0.67 pp"))
    assert "2025-09-22" not in body
    assert any("direction reverses" in c.value for c in app.caption)
    assert any(b.proto.url == old.source for b in app.get("link_button"))
    rows[2] = replace(old, source="https://example.org/earlier")
    assert not table() and confirm() == body
    assert any(b.proto.url == rows[2].source for b in app.get("link_button"))
    rows[2] = replace(old, saved_at=income.saved_at)
    assert not table() and not confirm()
    assert any("Quarterly profit margins" in h.proto.body for h in app.get("html"))
    rows[3] = replace(revised, definition="Profit across all jobs.")
    assert not table() and not any("Quarterly profit margins" in h.proto.body for h in app.get("html"))
    assert any("Basis changed" in c.value for c in app.caption)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    assert not table() and not any(s.label == "Revenue measure for margin" for s in app.selectbox)


def test_unit_replay_holds_today_fixed_and_rechecks_both_original_sources(tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence

    income = replace(ENTRY, saved_at="2025-09-02T16:00:00Z")
    sales = replace(ENTRY, basis="Revenues", usd="140", saved_at="2025-09-22T16:00:00Z")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (income, sales))
    _, rows, app = _quarterly_units(tmp_path, portfolio, review, monkeypatch)
    rows.insert(2, replace(rows[1], amount="10", excerpt="Revised to ten million jobs.",
                           saved_at="2025-09-12T16:00:00Z"))

    def replay():
        _render(app)
        return "".join(h.proto.body for h in app.get("html")
                       if 'aria-label="Dollars per unit since forecast"' in h.proto.body)

    def thresholds():
        from test_holdings_risk_mix import _weight_rows
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Activity needed to match earlier dollars")

    assert not replay()
    for name, value in (("Quarterly dollar measure", "Service revenue"), ("Quarterly activity measure", "Jobs")):
        next(w for w in app.selectbox if w.label == name).select(value)
        assert not replay()
    next(w for w in app.checkbox if w.label == "Compare these measures as dollars per unit").check()
    table = replay()
    assert all(x in table for x in ("Net income", "2025-09-02", "$10.00", "$5.00", "$9.00", "Down", "Up"))
    assert [row[-4:] for row in thresholds()] == [
        ["5,555,555.56", "+11.11%", "+20.00%", "+8.89 pp"],
        ["5,555,555.56", "−44.44%", "−40.00%", "+4.44 pp"]]
    assert "Net income" in thresholds()[0][0] and "2025-09-02" in thresholds()[0][0]
    assert "Revenue" not in table
    assert any("Pre-lock measure 2" in w.value and rows[1].excerpt in w.value for w in app.text)
    rows[1] = replace(rows[1], source="https://example.org/jobs-verbatim")
    assert not replay() and not thresholds()  # The current pair is unchanged but one pre-lock source changed.
    next(w for w in app.checkbox if w.label == "Compare these measures as dollars per unit").check()
    assert replay() and any(b.proto.url == rows[1].source for b in app.get("link_button"))
    rows.insert(3, replace(rows[0], amount="100", excerpt="Corrected sales amount.",
                           saved_at="2025-09-25T16:00:00Z"))
    assert not replay()
    next(w for w in app.checkbox if w.label == "Compare these measures as dollars per unit").check()
    table = replay()
    assert "Revenue" in table and "Net income" in table
    assert thresholds()[-1][-4:] == ["11,111,111.11", "+11.11%", "−40.00%", "−51.11 pp"]
    selector = next(w for w in app.selectbox if w.label == "Inspect sources before forecast")
    selector.select_index(next(i for i, s in enumerate(selector.options) if "Revenue" in s))
    assert replay() and any("Pre-lock measure 2" in w.value and rows[2].excerpt in w.value for w in app.text)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    assert not replay()


def test_operating_guidance_needs_exact_checked_period_and_distinguishes_missing_or_changed_readings(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_business_history as history, holdings_measure_guidance as guidance
    from test_holdings_business_store import READING, _outlook

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    _quarter_pair(review, baseline=3)
    guide = replace(_outlook(), start=ENTRY.start, end=ENTRY.end, published="2025-07-15",
                    saved_at="2025-07-16T12:00:00Z", excerpt="Expected minus twenty to zero.")
    versions = [guide, replace(guide, metric="Wrong period", start="2025-07-02"),
                replace(guide, metric="Other issuer", sec_cik="0000005678")]
    actual = replace(READING, start=ENTRY.start, end=ENTRY.end, published="2025-11-03", amount="2.5",
                     saved_at="2025-11-05T12:00:00Z", excerpt="Net deposits of 2.5 million.")
    readings = []
    monkeypatch.setattr(guidance, "load_measure_guidance", lambda _: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda _: (tuple(readings), None))
    app = _open(tmp_path)

    def table():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Operating guidance and readings"'
                       in h.proto.body)

    pending = table()
    assert "Awaiting reading" in pending and "Other issuer" not in pending and "Wrong period" not in pending
    assert any(guide.excerpt in w.value for w in app.text)
    prior = replace(guide, start="2025-04-01", end="2025-06-30", published="2025-04-15",
                    saved_at="2025-04-16T12:00:00Z", excerpt="Prior net deposit range.")
    versions.insert(0, prior)
    readings.extend([replace(actual, start=prior.start, end=prior.end, amount="1", published="2025-08-03",
                             saved_at="2025-08-04T12:00:00Z", excerpt="Earlier reading."), actual])
    result = table()
    assert "2.5 above" in result and prior.end not in result and any(actual.excerpt in w.value for w in app.text)
    assert any("Above the first and latest targets in both quarters" in w.value for w in app.text)
    assert any(prior.excerpt in w.value for w in app.text) and any("Earlier reading." in w.value for w in app.text)
    versions.extend([replace(guide, high="3", published="2025-08-03", saved_at="2025-08-04T12:00:00Z"),
                     replace(guide, published="2025-09-03", saved_at="2025-09-04T12:00:00Z")])
    assert "Returned to original range · Above → Inside → Above" in table()
    versions.append(replace(guide, end="2025-10-01", published="2025-07-17", saved_at="2025-07-18T12:00:00Z"))
    overlap = table()
    assert "2.5 above" in overlap and "Returned to original range" not in overlap
    assert not any("both quarters" in w.value or prior.excerpt in w.value for w in app.text)
    versions[-1] = replace(versions[-1], start="2025-10-01", end="2025-12-31")
    assert "2.5 above" in table()
    assert any("Above the first and latest targets in both quarters" in w.value for w in app.text)
    readings.append(replace(actual, saved_at="2025-11-06T11:00:00Z", amount="0", excerpt="Corrected to zero."))
    current = table()
    assert "Within range" in current and "Inside → Inside → Inside" in current
    assert any("Both above → No repeated miss" in w.value for w in app.text)
    assert any("Previous reading" in w.value and actual.excerpt in w.value for w in app.text)
    assert not any("Above the first and latest targets in both quarters" in w.value for w in app.text)
    readings.append(replace(actual, saved_at="2025-11-06T12:00:00Z", timing="Quarter end"))
    held = table()
    assert "Basis changed" in held and "2.5 above" not in held
    assert not any("both quarters" in w.value or prior.excerpt in w.value for w in app.text)
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not table() and not any(guide.excerpt in w.value for w in app.text)
    checks[KEY]["filing_comparison_incomplete"] = False

    def corrupt(_):
        raise ValueError("Synthetic private detail")

    monkeypatch.setattr(guidance, "load_measure_guidance", corrupt)
    assert not table() and any("Cannot verify operating guidance" in w.value for w in app.warning)
    assert not any("Synthetic private detail" in w.value for w in app.warning)
    assert any("My quarterly measures" in h.proto.body for h in app.get("html"))


def test_enter_missing_result_from_checked_quarter_requires_the_same_evidence_and_confirmation(
        tmp_path, portfolio, review, monkeypatch):
    from datetime import date

    from src import holdings_business_store as store
    from test_holdings_business_history import _control
    from test_holdings_business_store import _outlook
    from test_online_research_tools import reseal_inventory

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    _quarter_pair(review, baseline=3)
    clock = [_NOW.replace(year=2025, month=8, day=20)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    guide = replace(_outlook(), start=ENTRY.start, end=ENTRY.end, published="2025-07-15",
                    saved_at=clock[0].isoformat(), excerpt="Target of minus twenty to zero.")
    store.save_measure_guidance(tmp_path, guide, profile_revision=profile.revision, revision=None)
    clock[0] = _NOW
    app = _open(tmp_path)

    def menu():
        return next((w for w in app.selectbox if w.label == "Enter a missing operating result"), None)

    def fill():
        menu().select(guide.metric)
        _render(app)
        assert not _control(app.text_input, "Value in selected unit").value
        assert _control(app.selectbox, "Unit").value == guide.unit
        _control(app.text_input, "Value in selected unit").set_value("2")
        _control(app.date_input, "Source publication date").set_value(date(2025, 11, 3))
        _control(app.text_input, "Exact source wording").set_value("Net deposits totaled two million.")
        _control(app.text_input, "Issuer document URL").set_value("https://example.org/reported")
        _render(app)
        assert _control(app.button, "Save operating measure").disabled
        _control(app.checkbox, "I checked the period, definition, value and source").check()
        _render(app)
        assert not store.load_readings(tmp_path)[0]
        _control(app.button, "Save operating measure").click()

    _render(app)
    assert menu() and menu().value is None
    fill()
    checks[KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert not menu() and not store.load_readings(tmp_path)[0]
    checks[KEY]["filing_comparison_incomplete"] = False
    _render(app)
    fill()
    raw = review[1][KEY]
    observed = (_NOW - timedelta(seconds=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(raw).replace(raw["observed_at"], observed)))
    checks[KEY]["filing_success_at"] = observed
    _render(app)
    assert menu() and menu().value is None and not store.load_readings(tmp_path)[0]
    fill()
    saved_guidance = store.load_measure_guidance(tmp_path)
    _render(app)
    result, = store.load_readings(tmp_path)[0]
    assert result.amount == "2" and result.series == guide.series and result.source.endswith("/reported")
    assert (result.start, result.end) == (guide.start, guide.end) and not menu()
    assert any("2 above" in h.proto.body for h in app.get("html"))
    assert store.load_measure_guidance(tmp_path) == saved_guidance
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_measure_guidance_at_each_lock_excludes_ties_late_backfills_and_withdrawn_ranges(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_business_history as history, holdings_intelligence, holdings_measure_guidance as guidance
    from test_holdings_business_store import READING, _outlook

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    _quarter_pair(review, baseline=3)
    income = replace(ENTRY, saved_at="2025-07-20T12:00:00Z", reason="Customer funding improves.")
    sales = replace(ENTRY, basis="Revenues", usd="140", saved_at="2025-09-01T12:00:00Z")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (income, sales))
    first = replace(_outlook(), start=ENTRY.start, end=ENTRY.end, published="2025-07-15",
                    saved_at="2025-07-16T12:00:00Z", source="https://example.org/before")
    second = replace(first, published="2025-07-18", saved_at=income.saved_at, high="5",
                     excerpt="Revised guidance.", source="https://example.org/same")
    late = replace(first, published="2025-08-20", saved_at="2025-11-10T12:00:00Z", high="99",
                   source="https://example.org/backfilled")
    versions = [first, second, late]
    readings = [replace(READING, start=ENTRY.start, end=ENTRY.end, published="2025-11-03",
                        amount="2", saved_at="2025-11-05T12:00:00Z")]
    monkeypatch.setattr(guidance, "load_measure_guidance", lambda _: (tuple(versions), None))
    monkeypatch.setattr(history, "load_readings", lambda _: (tuple(readings), None))
    app = _open(tmp_path)

    def rows():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Operating guidance before lock"'
                       in h.proto.body)

    def links():
        return {w.proto.url for w in app.get("link_button") if w.label.startswith("Pre-lock source")}

    table = rows()
    assert all(s in table for s in ("Net income", "Revenue", "-20 to 0", "-20 to 5", "2 above",
                                    "Within range", "2025-07-16", "2025-07-20"))
    assert "-20 to 99" not in table and links() == {first.source, second.source}
    assert any("same instant" in w.value for w in app.caption)
    versions.remove(second)
    assert rows().count("2 above") == 2 and links() == {first.source}
    versions.insert(1, second)
    versions.pop(0)
    assert "No earlier entry" in rows() and links() == {second.source}
    versions.insert(0, first)
    versions[1] = replace(second, withdrawn=True, low="", high="")
    table = rows()
    assert "Withdrawn" in table and "Within range" not in table
    readings.append(replace(readings[0], definition="Excluding transfers.", saved_at="2025-12-10T00:00:00Z"))
    table = rows()
    assert "Basis changed" in table and "2 above" not in table
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not rows() and not links()


def test_corrected_operating_baselines_replay_each_verified_forecast_without_hindsight(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_business_history as history, holdings_intelligence
    from test_holdings_business_store import READING

    tracked, checks = portfolio
    previous = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, previous.positions, as_of=previous.as_of, project_root=tmp_path)
    _quarter_pair(review, baseline=3)
    income = replace(ENTRY, saved_at="2025-09-02T16:00:00Z")
    sales = replace(ENTRY, basis="Revenues", usd="140", saved_at="2025-09-22T16:00:00Z")
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (income, sales))
    prior = replace(READING, start="2025-04-01", end="2025-06-30", published="2025-08-01",
                    amount="20", saved_at="2025-08-04T12:00:00Z", excerpt="Original <script>inert</script>.")
    correction = replace(prior, amount="30", saved_at="2025-09-12T15:00:00Z",
                         excerpt="Corrected deposits.", source="https://example.org/corrected")
    current = replace(READING, start=ENTRY.start, end=ENTRY.end, published="2025-11-03", amount="25",
                      saved_at="2025-11-04T17:00:00Z", excerpt="Quarterly deposits of 25 million.")
    rows = [prior, correction, current, replace(correction, sec_cik="0000005678", amount="555",
                                               saved_at="2025-12-03T11:00:00Z")]
    monkeypatch.setattr(history, "load_readings", lambda root: (tuple(rows), "revision"))
    app = _open(tmp_path)

    def changes():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Corrections since forecast"' in h.proto.body)

    table = changes()
    assert all(s in table for s in ("Net income", "Net deposits", "2025-06-30", "QoQ", "Up → down",
                                     "+5 (+25.00%)", "−5 (−16.67%)"))
    assert "Revenue" not in table and "555" not in table
    assert any(prior.excerpt in t.value for t in app.text)
    assert any(w.proto.url == correction.source for w in app.get("link_button"))
    rows[1] = replace(correction, amount="20.0")
    assert not changes()  # Wording and formatting corrections only.
    rows[1] = replace(correction, saved_at=income.saved_at)
    assert not changes()  # Cannot order a save at the lock instant.
    rows[1] = replace(correction, unit="USD")
    table = changes()
    assert "Basis changed" in table and "+5 (+25.00%)" in table and "−16.67%" not in table and "Up →" not in table
    rows[1] = replace(correction, saved_at="2025-10-01T16:00:00Z")
    table = changes()
    assert "Revenue" in table and "Net income" in table
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not changes()


def test_profit_drivers_without_estimates_label_comparatives_and_hold_conflicting_amounts(
        tmp_path, portfolio, review, monkeypatch):
    from test_holdings_earnings_review import _retained

    saved, inventories = review
    stamp = _checked_decline(portfolio, review)
    retained = []

    def research(*args, history, **kwargs):
        history[KEY] = [saved[KEY], *retained]
        return saved, inventories, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    app = _open(tmp_path)

    def drivers():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Operating profit drivers"' in h.proto.body)

    assert not drivers()
    app.checkbox(key="hp-post-business-first").check()
    app.checkbox(key="hp-post-profit").check()
    quarter = drivers()
    assert all(v in quarter for v in ("2024-09-30", "2025-09-30", "$24.00", "$13.00", "−$3.20", "−$7.80",
                                      "−$11.00", "18.46%", "+8.46 pp"))
    assert not any("stock value" in c.value for c in app.caption if "profit" in c.value)
    assert any("2024-09-30" in b.label and "000000123424000003" in b.proto.url for b in app.get("link_button"))
    earlier = deepcopy(saved[KEY]["context"])
    prior = next(p for p in earlier["business_trend"]["periods"] if p["period_end"] == "2024-09-30")
    prior["fields"]["operating_income"]["value"] = 17
    retained.extend(_retained(saved[KEY], earlier).retained)
    assert not drivers()
    assert "−13.33%" in _render(app)
    retained.clear()
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    assert not drivers()
    portfolio[1][KEY]["filing_success_at"] = stamp
    app.radio(key="hp-post-period").set_value("Fiscal years")
    _render(app)
    app.checkbox(key="hp-post-profit").check()
    annual = drivers()
    assert all(v in annual for v in ("2024-12-31 · 10-K comparative", "2025-12-31", "−$5.00", "−$1.25", "+$26.25",
                                     "+$25.00", "−3.33%", "−16.67 pp"))
    assert "2025-09-30" not in annual
    assert any("2025-12-31 · Both years" in b.label for b in app.get("link_button"))


def test_cash_bridge_checks_both_periods_before_challenging_margin_improvement(tmp_path, portfolio, review):
    from test_online_research_tools import reseal_inventory

    def heavier_spending(facts, filings):
        _after_close(facts, filings)
        facts["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][-1]["val"] = 36
        facts["OperatingIncomeLoss"]["units"]["USD"][-3]["val"] = -10

    saved, packets = review
    stamp = (_NOW - timedelta(minutes=20)).isoformat()
    context = _context(heavier_spending)
    saved[KEY] = _snapshot(context)
    inv = context["filing_inventory"]
    packets[KEY] = reseal_inventory(json.loads(json.dumps(inv).replace(inv["observed_at"], stamp)))
    check = portfolio[1][KEY]
    check["filing_success_at"] = stamp
    app = _open(tmp_path)

    def bridge():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Cash after investment"' in h.proto.body)

    assert not bridge()
    app.radio(key="hp-post-period").set_value("Fiscal years")
    table = bridge()
    assert all(word in table for word in ("2024-12-31", "2025-12-31", "Operating cash", "PP&amp;E",
                                          "+11.67 pp", "+19.00 pp", "−7.33 pp", "−4.00%"))
    assert any("Operating margin rose" in c.value and "cash" in c.value for c in app.caption)
    assert "2023-12-31" in table and "15.00%" in table and "−10.00%" in table
    assert any("both year-over-year comparisons" in c.value for c in app.caption)
    older = next(r for r in context["business_trend"]["periods"] if r["period_end"] == "2023-12-31")
    del older["fields"]["cash_from_operations"]
    saved[KEY] = _snapshot(context)
    shorter = bridge()
    assert "2023-12-31" not in shorter and "−7.33 pp" in shorter
    assert any("earlier comparison is unavailable" in c.value for c in app.caption)
    assert not any("both year-over-year comparisons" in c.value for c in app.caption)
    check["filing_success_at"] = _NOW.isoformat()
    assert not bridge() and not any("Operating margin rose" in c.value for c in app.caption)
    assert any("Operating margin ·" in c.value for c in app.caption)


def test_later_results_filing_links_the_source_without_replacing_periods_or_moves(tmp_path, portfolio, review):
    quarter = _filing("2025-09-30", "2025-11-03", "0000001234-25-000003", "10-Q")
    quarter["acceptanceDateTime"] = "2025-11-03T22:11:00Z"
    inventory = _inventory(FICT, _NOW.isoformat(), [_filing(), quarter, _results()])
    review[1][KEY] = inventory
    app = _open(tmp_path)
    table = _render(app)
    assert "2025-09-30" in table and "0.89" in table and "+10.00%" in table
    assert any("Newer results filing" in c.value and "1 of 4" in c.value and "of stock value" in c.value
               for c in app.caption)
    source = next(b for b in app.get("link_button") if "FICT · 8-K · Item 2.02" in b.proto.label)
    assert source.proto.url == inventory["earnings_reports"][0]["source_url"]
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert "0.66" in _render(app)
    assert any("Newer results filing" in c.value for c in app.caption)
    review[0].clear()
    portfolio[1][KEY]["price_status"] = "stale"
    assert "Unavailable" in _render(app)
    assert any("Newer results filing" in c.value and "of stock value" not in c.value for c in app.caption)
    assert any(b.proto.url == source.proto.url for b in app.get("link_button"))
    portfolio[1][KEY]["filing_status"] = "unavailable"
    _render(app)
    assert not any("Newer results filing" in c.value for c in app.caption)


@pytest.mark.parametrize("rows", [
    [_results()],
    [_filing(), _results(11)],
    [_filing(), _results(12)],
    [_filing(), _results(item="9.01")],
    [_filing(), _results(), _filing("2026-03-31", "2026-04-29", "0000001234-26-000031", "10-Q")],
    [_filing(), _results(), _results(14, form="8-K/A", number=33)],
    [_filing(), _results(), _results(14, form="8-K/A", item="9.01", number=33)],
    [_filing(), _results(), _results(number=33)],
    [_filing(), _results(), _results(14)],
])
def test_results_notice_requires_a_unique_later_original(rows):
    from src.holdings_post_earnings import _newer_results

    inventory = _inventory(FICT, _NOW.isoformat(), rows)
    check = dict(filing_status="checked", filing_success_at=_NOW.isoformat())
    assert inventory["status"] == "inspection_only"
    assert not _newer_results(FICT, inventory, check, "Checked", _NOW)


def test_results_notice_requires_the_current_check_for_the_same_issuer():
    from src.holdings_post_earnings import _newer_results

    inventory = _inventory(FICT, _NOW.isoformat(), [_filing(), _results()])
    check = dict(filing_status="checked", filing_success_at=_NOW.isoformat())
    assert _newer_results(FICT, inventory, check, "Checked", _NOW)
    assert not _newer_results(OTHER, inventory, check, "Checked", _NOW)
    assert not _newer_results(FICT, inventory, check, "Over 24h old", _NOW)
    check["filing_success_at"] = (_NOW - timedelta(seconds=1)).isoformat()
    assert not _newer_results(FICT, inventory, check, "Checked", _NOW)


def test_dated_release_history_stays_separate_when_no_statements_are_saved(tmp_path, portfolio, review):
    from test_holding_disclosures import URL, _packet

    tracked, checks = portfolio
    review[0].clear()
    checks[KEY]["filing_success_at"] = (_NOW - timedelta(days=3)).isoformat()
    first = _packet()
    first["quarters"][0]["eps"] = -0.001
    second = _packet()
    second.update(ticker=OTHER.ticker, sec_cik=OTHER.sec_cik, quote=None, operating_income_m=None,
                  prior_revenue_m=0, question="Check the second company.")
    second["quarters"] = [dict(second["quarters"][-1], eps=0, source="https://example.org/second")]
    second["notes"][0].update(source="https://example.org/second")
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({KEY[1]: first, OTHER.sec_cik: second, tracked[2].sec_cik: first}))
    path.chmod(0o600)
    original = path.read_bytes()
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    app = _open(tmp_path)
    official = _render(app)
    assert official.count("Unavailable") == 4 and "$4.00" not in official
    assert not any(s.label == "Inspect filed results" for s in app.selectbox)
    assert any("Saved quarterly releases · 2 of 4 holdings" in e.label for e in app.expander)
    table = next(h.proto.body for h in app.get("html") if 'aria-label="Transcribed quarterly EPS"' in h.proto.body)
    assert all(text in table for text in ("−$0.001", "$4.00", "2026-03-31", "Net revenue", "+25.00%", "30.00%"))
    assert "SAMP" not in table and "P/E" not in table
    other = table.split(">MOCK</th>")[1].split("</tr>")[0]
    assert "$0.00" in other and other.count("—") == 5 and "2025-12-31" not in other
    assert any("Over 24h old" in c.value and "Historical transcription" in c.value for c in app.caption)
    assert any("Are margins sustainable?" in t.value for t in app.text)
    assert any(b.proto.url == URL and "2026-03-31" in b.proto.label for b in app.get("link_button"))
    app.session_state["hp-events"] = True
    app.session_state["hp-release-review"] = True
    _render(app)
    other_key = (OTHER.ticker, OTHER.sec_cik)
    app.selectbox(key="hp-saved-release-company").select(other_key)
    app.session_state["hp-events"] = True
    _render(app)
    assert any("Check the second company." in t.value for t in app.text)
    assert not any("Are margins sustainable?" in t.value for t in app.text)
    assert app.selectbox(key="hp-release-company").value == KEY
    app.session_state["hp-events"] = False
    app.button(key="hp-release-timing").click()
    _render(app)
    assert app.selectbox(key="hp-release-company").value == other_key
    assert app.selectbox(key="hp-saved-release-company").value == other_key
    assert next(d for d in app.date_input if d.label == "Actual release date (ET)").value is None
    assert next(s for s in app.selectbox if s.label == "Actual release timing (ET)").disabled
    app.radio(key="hp-post-period").set_value("Fiscal years")
    _render(app)
    assert not any("Saved quarterly releases" in e.label for e in app.expander)
    assert path.read_bytes() == original and load_position_profile("local", tracked, project_root=tmp_path) == profile
    path.chmod(0o644)
    app.radio(key="hp-post-period").set_value("Direct quarters")
    _render(app)
    assert not any("Saved quarterly releases" in e.label for e in app.expander)


def test_timing_handoff_rechecks_the_displayed_release_before_opening_the_calendar(tmp_path, portfolio, review):
    from test_holding_disclosures import _packet

    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({KEY[1]: _packet()}))
    path.chmod(0o600)
    app = _open(tmp_path)
    _render(app)
    app.button(key="hp-release-timing").click()
    path.write_text("{}")
    _render(app)
    assert any("Select the release again" in w.value for w in app.warning)
    assert not any(box.key == "hp-release-company" for box in app.selectbox)
    assert path.read_text() == "{}"


def test_release_review_preserves_retry_reason_when_the_filing_comparison_is_also_incomplete(
        tmp_path, portfolio, review):
    from test_holding_disclosures import _packet

    check = portfolio[1][KEY]
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({KEY[1]: _packet()}))
    path.chmod(0o600)
    previous = _NOW - timedelta(hours=25)
    check.update(filing_success_at=previous.isoformat(), filing_comparison_incomplete=True)
    app = _open(tmp_path)

    def reason(expected):
        _render(app)
        table = next(h.proto.body for h in app.get("html") if 'aria-label="Transcribed quarterly EPS"' in h.proto.body)
        assert expected in table
        assert not any("Saved quarter ·" in b.proto.label for b in app.get("link_button"))
        return next(c.value for c in app.caption if f"SEC check · {expected}" in c.value)

    message = reason("Over 24h old")
    assert "Retry holdings" in message and f"{previous:%Y-%m-%d %H:%M} UTC" in message
    check["filing_status"] = "unavailable"
    assert "Last success" in reason("Check needed")
    check.update(filing_status="checked", filing_success_at=(_NOW + timedelta(seconds=1)).isoformat())
    assert "Last success" not in reason("Check needed")
    check["filing_success_at"] = _NOW.isoformat()
    assert "Latest filings and prices" in reason("Comparison incomplete")


def test_release_review_compares_the_year_ago_figures_and_dates_notes_against_publication(
        tmp_path, portfolio, review):
    from test_holding_disclosures import URL, _packet

    review[0].clear()
    packet = _packet()
    packet.update(prior_eps=-.003, prior_revenue_m=0)
    packet["quarters"][-1]["eps"] = 0
    packet["notes"].extend([
        dict(date="2026-04-29", source="https://example.org/before", text="Earlier outlook"),
        dict(date=packet["published"], source=URL, text="As announced"),
    ])
    second = _packet()
    second.update(ticker=OTHER.ticker, sec_cik=OTHER.sec_cik, quote=None, prior_eps=0)
    second["quarters"] = [dict(second["quarters"][-1], eps=-1, source="https://example.org/second")]
    second["notes"] = [dict(date=packet["published"], source="https://example.org/second", text="Second note")]
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({KEY[1]: packet, OTHER.sec_cik: second}))
    path.chmod(0o600)
    original = path.read_bytes()
    app = _open(tmp_path)

    def detail():
        assert _render(app).count("Unavailable") == 4
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Year-ago release comparison"' in h.proto.body)

    first = detail()
    assert all(v in first for v in ("2025-03-31", "2026-03-31", "Net revenue", "+$1,500.00", "−$0.003",
                                    "+$0.003", "2026-05-01", "https://example.org/before", URL))
    assert first.index("Before publication") < first.index("Publication date") < first.index("After publication")
    assert "First &lt;script&gt; &amp; second" in first and "<script>" not in first
    assert "Second note" not in first and "4.50" not in first and "%" not in first.split("</style>")[-1]
    app.selectbox(key="hp-saved-release-company").select((OTHER.ticker, OTHER.sec_cik))
    other = detail()
    assert "Second note" in other and "−$1.00" in other and "+$300.00" in other
    assert "Earlier outlook" not in other and URL not in other and path.read_bytes() == original


def _release_filings():
    return [_filing("2026-03-31", "2026-05-01", "0000001234-26-000003", "10-Q"),
            _filing("2026-06-30", "2026-08-01", "0000001234-26-000004", "10-Q")]


def _quarter_pair(review, *, baseline=2):
    from test_holding_disclosures import _packet

    rows = []

    def capture(facts, filings):
        filings[:] = [r for r in filings if r["form"] == "10-Q"]
        facts["OperatingIncomeLoss"]["units"]["USD"][1]["val"] = -6
        rows.extend(filings)

    review[0][KEY] = _snapshot(_context(capture))
    review[1][KEY] = _inventory(FICT, _NOW.isoformat(), rows)
    anchor = rows[baseline - 1]
    packet = _packet()
    packet.update(accession=anchor["accessionNumber"], published=anchor["filingDate"],
                  quarters=[dict(packet["quarters"][-1], end=anchor["reportDate"], eps=999)],
                  prior_end=anchor["reportDate"].replace("2025", "2024"), prior_revenue_m=1)
    return packet


def _saved_release(tmp_path, eps):
    from src.online_research_context_store import save_research_context
    from test_holding_disclosures import _packet

    records = {}, {}
    packet = _quarter_pair(records, baseline=3)
    scope = dict(profile_key="local", ticker=FICT.ticker, sec_cik=FICT.sec_cik, project_root=tmp_path)
    save_research_context(records[0][KEY]["context"], **scope)
    packet["quarters"] = [dict(q, end=end) for q, end in zip(_packet()["quarters"],
                          ("2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30"), strict=True)]
    packet["quarters"][-1]["eps"] = eps
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = json.dumps({KEY[1]: packet})
    path.write_text(original)
    path.chmod(0o600)
    return path, original, scope


@pytest.mark.parametrize("eps, conflict", [(4, True), (.89, False)])
def test_a_matched_identifier_cannot_hide_conflicting_diluted_eps_in_the_app_or_report(
        tmp_path, portfolio, monkeypatch, eps, conflict):
    from test_holdings_review_ui import _capture_reports, _html, _section

    path, original, _ = _saved_release(tmp_path, eps)
    downloads = _capture_reports(monkeypatch)
    app = _open(tmp_path)
    assert "0.89" in _render(app)
    surfaces = [downloads[-1], " ".join(c.value for c in app.caption)]
    for section in ("Valuation", "Financials"):
        _section(app, section)
        surfaces.append(_html(app))
    for html in surfaces:
        if conflict:
            assert "10-Q diluted EPS $0.89" in html and "transcribed $4.00" in html
            assert "multiples withheld" in html and "15.0×" not in html and "20.0×" not in html
        else:
            assert "10-Q diluted EPS matches" in html and "multiples withheld" not in html
    if not conflict:
        assert all("21.8×" in h for h in (surfaces[0], *surfaces[2:]))
    assert path.read_text() == original


def test_missing_facts_in_a_later_save_cannot_restore_a_disputed_release_multiple(
        tmp_path, portfolio, monkeypatch):
    from src.online_research_context_store import save_research_context
    from test_holdings_review_ui import _capture_reports, _html, _section
    from test_online_research_context_store import context

    path, original, scope = _saved_release(tmp_path, 4)
    save_research_context(context(profile_key="local", filing_inventory=None), **scope)
    downloads = _capture_reports(monkeypatch)
    app = _open(tmp_path)
    assert "0.89" not in _render(app)
    surfaces = [downloads[-1]]
    for section in ("Financials", "Valuation"):
        _section(app, section)
        surfaces.append(_html(app))
    for html in surfaces:
        assert "earlier save" in html and "multiples withheld" in html
        assert "15.0×" not in html and "20.0×" not in html
    assert path.read_text() == original


@pytest.mark.parametrize("baseline", [1, 2])
def test_release_changes_use_only_adjacent_checked_quarters(tmp_path, portfolio, review, baseline):
    packet = _quarter_pair(review, baseline=baseline)
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({KEY[1]: packet}))
    path.chmod(0o600)
    app = _open(tmp_path)
    _render(app)

    def reports():
        return [h.proto.body for h in app.get("html") if 'aria-label="Filed changes since saved releases"' in h.proto.body]

    assert any("Later period · 10-Q · 2025-09-30" in b.proto.label for b in app.get("link_button"))
    if baseline == 1:
        assert not reports() and any("nonadjacent" in c.value for c in app.caption)
    else:
        table, = reports()
        assert all(v in table for v in ("2025-06-30", "2025-09-30", "+8.33%", "+15.00 pp", "+$13.00"))
        assert "999" not in table and "149,900" not in table
        before = deepcopy(review)
        portfolio[1][KEY]["filing_success_at"] = (_NOW - timedelta(hours=25)).isoformat()
        _render(app)
        assert not reports() and review == before
        portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
        review[0].clear()
        _render(app)
        assert not reports() and any("Refresh statements" in c.value for c in app.caption)


def test_release_links_to_newest_period_even_before_saved_statements(tmp_path, portfolio, review):
    from test_holding_disclosures import _packet

    review[0].clear()
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = json.dumps({KEY[1]: _packet()})
    path.write_text(original)
    path.chmod(0o600)
    rows = _release_filings()
    latest = _filing("2026-09-30", "2026-11-02", "0000001234-26-000005")
    review[1][KEY] = _inventory(FICT, _NOW.isoformat(), [latest, *rows])
    app = _open(tmp_path)
    assert _render(app).count("Unavailable") == 4
    assert any("Later reporting period · 1 of 4 holdings" in c.value for c in app.caption)
    links = {b.proto.label: b.proto.url for b in app.get("link_button")}
    assert "000000123426000003/report.htm" in links["FICT · Saved quarter · 10-Q · 2026-03-31"]
    assert "000000123426000005/report.htm" in links["FICT · Later period · 10-K · 2026-09-30"]
    assert any("full fiscal year" in c.value for c in app.caption)
    assert not any(s.label == "Inspect filed results" for s in app.selectbox)
    portfolio[1][KEY]["filing_status"] = "unavailable"
    _render(app)
    assert not any("Later reporting period" in c.value for c in app.caption)
    assert not any("Later period ·" in b.proto.label for b in app.get("link_button"))
    assert path.read_text() == original


@pytest.mark.parametrize("issue", ["wrong issuer", "wrong timestamp", "expired", "unmatched accession",
                                   "missing baseline", "amendment", "competing original", "reused accession",
                                   "conflicting latest", "new amendment", "backdated", "missing document"])
def test_release_pair_requires_current_unique_ordered_originals(issue):
    from src.holding_disclosures import disclosure_summary
    from src.holdings_post_earnings import _release_pair
    from test_holding_disclosures import _packet

    issuer = OTHER if issue == "wrong issuer" else FICT
    packet = _packet()
    rows = _release_filings()
    if issue == "unmatched accession":
        packet["accession"] = "0000001234-26-000002"
    elif issue == "missing baseline":
        rows.pop(0)
    elif issue in ("amendment", "competing original", "missing document"):
        extra = _filing("2026-03-31", "2026-05-02", "0000001234-26-000007",
                        "10-Q/A" if issue == "amendment" else "10-Q")
        if issue == "missing document":
            extra["primaryDocument"] = ""
        rows.append(extra)
    elif issue == "reused accession":
        rows[1]["accessionNumber"] = packet["accession"]
    elif issue in ("conflicting latest", "new amendment"):
        rows.append(_filing("2026-06-30", "2026-08-02", "0000001234-26-000008",
                            "10-Q/A" if issue == "new amendment" else "10-Q"))
    elif issue == "backdated":
        rows[0].update(filingDate="2026-08-02", acceptanceDateTime="2026-08-02T12:00:00Z")
    inventory = _inventory(FICT, _NOW.isoformat(), rows)
    assert inventory["status"] == "inspection_only"
    check = dict(filing_status="checked", filing_success_at=_NOW.isoformat())
    if issue == "wrong timestamp":
        check["filing_success_at"] = (_NOW - timedelta(seconds=1)).isoformat()
    summary = disclosure_summary(FICT, packet, today=_NOW.date(), inventory=inventory)
    status = "Over 24h old" if issue == "expired" else "Checked"
    label, _, later = _release_pair(issuer, summary, inventory, check, status, _NOW)
    assert later is None and label != "Same quarter"


def test_four_held_names_show_direct_results_and_aligned_moves_without_estimates(tmp_path, portfolio, review):
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    original = deepcopy(review)
    app = _open(tmp_path)
    table = _render(app)
    assert all(p.ticker in table for p in profile.positions)
    assert all(s in table for s in ("2025-09-30", "+30.00%", "10.00%", "0.89", "+10.00%", "+15.00%"))
    assert "2025-12-31" not in table
    assert any("17:11:00 ET" in c.value and "10-Q" in c.value for c in app.caption)
    assert any("+9.00 pp" in n.proto.body for n in app.get("html"))
    assert any("000000123425000003/report.htm" in b.proto.url for b in app.get("link_button"))
    checks[KEY]["closes"].pop(2)
    table = _render(app)
    assert "+10.00%" in table and "+15.00%" not in table and "0.89" in table
    checks[KEY]["price_status"] = "stale"
    table = _render(app)
    assert "+10.00%" not in table and "+30.00%" in table
    assert original == review and load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_estimate_table_matches_staggered_report_dates_and_counts_each_held_issuer_once(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_online_research_tools import reseal_inventory
    from test_verified_workbench_evidence import _other_issuer, _staggered_issuer

    tracked, checks = portfolio
    saved, inventories = review
    first = saved[KEY]["context"]
    second, third, fourth = tracked[1:]
    for issuer in tracked:
        key = issuer.ticker, issuer.sec_cik
        if key != KEY:
            context = (_staggered_issuer(first) if issuer == second else _other_issuer(first, *key))
            saved[key] = _snapshot(context)
        old = saved[key]["context"]["filing_inventory"]
        observed = _NOW - timedelta(hours=25 if issuer == third else 1)
        inventories[key] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], observed.isoformat())))
        checks[key]["filing_success_at"] = observed.isoformat()
    entries = (
        replace(ENTRY, reason="Contract renewals cover expenses.", alternative="Check seasonal volume.",
                low_usd="8", high_usd="11", review_when="Above", review_usd="12.99", review_by="2025-11-30"),
        replace(ENTRY, basis="Revenues", usd="140", review_when="Below", review_usd="130"),
        replace(ENTRY, start="2027-01-01", end="2027-03-31", usd="77777"),
        replace(ENTRY, ticker=second.ticker, sec_cik=second.sec_cik, basis="Revenues", usd="0",
                start="2025-06-29", end="2025-09-28"),
        replace(ENTRY, ticker=third.ticker, sec_cik=third.sec_cik, usd="88888"),
        replace(ENTRY, ticker=fourth.ticker, sec_cik=fourth.sec_cik, basis="ProfitLoss", usd="99999"),
    )
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    original = deepcopy((review, entries))
    app = _open(tmp_path)

    def comparisons():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if 'aria-label="Results vs my estimates"' in h.proto.body)

    table = comparisons()
    assert table.count(">FICT</th>") == 2 and table.count(">MOCK</th>") == 1
    assert all(v in table for v in ("2025-09-30", "2025-09-28", "Net income", "+$3.00", "−$10.00",
                                    "$140.00", "$130.00", "$0.00", "+$147.00"))
    assert all(v not in table for v in ("SAMP", "TEST", "77,777", "88,888", "99,999"))
    assert any("2 of 4 holdings" in c.value and "locked estimates" in c.value for c in app.caption)
    assert table.count("No thesis link") == 3
    assert "Locked test" in table and "Above $12.99 · Met" in table and "Below $130.00 · Not met" in table
    assert any("Review by 2025-11-30 · Review condition met" in c.value for c in app.caption)
    assert any("10-Q accepted 2025-11-03 UTC · Before review date" in c.value for c in app.caption)
    assert any("below USD 130 · Review condition not met" in c.value for c in app.caption)
    assert any("3 without a thesis link · 2 unmatched or held" in c.value for c in app.caption)
    explanations = [t.value for t in app.text if "Revenue effect" in t.value]
    assert any("Contract renewals cover expenses." in t.value and "Check seasonal volume." in t.value for t in app.text)
    assert any("My range · USD 8 to 11 · USD 2 above my range" in c.value for c in app.caption)
    assert len(explanations) == 1
    assert all(fragment in explanations[0] for fragment in (
        "FICT", "2025-09-30", "Net income", "+$3.00", "Revenue effect −$0.71", "Margin effect +$3.71",
        "7.14%", "10.00%", "Revenue fell short of your estimate"))

    def cases():
        from test_holdings_risk_mix import _weight_rows
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Income tests at reported sales or margin")

    assert len(cases()) == 1 and cases()[0][-3:] == [
        "≈$9.29 · Inside · Not met", "$14.00 · Above · Met", "$13.00 · Above · Met"]
    assert all(v in " ".join(cases()[0]) for v in ("FICT", "Net income", "2025-09-30", "Above $12.99"))
    checks[KEY]["filing_success_at"] = _NOW.isoformat()  # Different from the retained packet.
    table = comparisons()
    assert not cases()
    assert ">FICT</th>" not in table and ">MOCK</th>" in table
    assert "Locked test" not in table
    assert not any("Review condition" in c.value for c in app.caption)
    assert any("Review by 2025-11-30" in c.value for c in app.caption)
    assert not any("Before review date" in c.value for c in app.caption)
    assert not any("above my range" in c.value for c in app.caption)
    detail = [t.value for t in app.text if t.value.startswith("My estimate · ")]
    assert len(detail) == 2 and all("Expected USD" in t and "Reported USD" not in t and "Difference" not in t
                                    for t in detail)
    assert any("Contract renewals cover expenses." in t.value for t in app.text)
    assert any("Refresh the filing check" in c.value for c in app.caption)
    assert not any("Revenue effect" in t.value for t in app.text)
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert not comparisons()
    assert (review, entries) == original


def _checked_decline(portfolio, review):
    from test_online_research_tools import reseal_inventory

    def decline(facts, filings):
        _after_close(facts, filings)
        prior = facts["Revenues"]["units"]["USD"][-1]
        prior["val"] = 150
        facts["OperatingIncomeLoss"]["units"]["USD"].append(dict(prior, val=24))

    saved, inventories = review
    _, checks = portfolio
    saved[KEY] = _snapshot(_context(decline))
    old = saved[KEY]["context"]["filing_inventory"]
    stamp = (_NOW - timedelta(hours=1)).isoformat()
    inventories[KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    checks[KEY]["filing_success_at"] = stamp
    return stamp


def test_daily_review_separates_a_new_decline_from_the_previous_quarters_locked_condition(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_holdings_daily import _daily

    _checked_decline(portfolio, review)
    prior = replace(ENTRY, start="2025-04-01", end="2025-06-30", saved_at="2025-05-21T12:00:00Z",
                    review_when="Below", review_usd="100", reason="Earlier demand weakened.")
    entries = [prior]
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: tuple(entries))
    app = _open(tmp_path)
    target = "hp-daily-results-" + KEY[1]
    assert "Results vs my estimates" in _daily(app)
    assert "2025-06-30" in _daily(app) and "Quarter ended 2025-09-30" in _daily(app)
    assert "Revenue −13.33% YoY" in _daily(app)
    assert "Locked review condition met" not in _daily(app) and "below estimate" not in _daily(app)
    assert "Checks coincide" not in _daily(app)
    app.button(key=target).click().run()
    assert not app.exception and app.checkbox(key="hp-post-business-first").value
    assert not any(prior.reason in w.value for w in app.text)
    assert not any("Results vs my estimates" in h.proto.body for h in app.get("html")
                   if "Post-earnings comparison" in h.proto.body)
    app.button(key=target).click()
    entries.append(replace(ENTRY, review_when="Above", review_usd="5"))
    app.run()
    assert not app.exception and any("Results changed" in w.value for w in app.warning)
    assert "Locked review condition met" in _daily(app) and "2025-06-30" not in _daily(app)


def test_older_unmatched_forecasts_do_not_hide_a_distinct_unforecasted_quarter(tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_holdings_daily import _daily

    _checked_decline(portfolio, review)
    prior = replace(ENTRY, start="2025-04-01", end="2025-06-30", saved_at="2025-05-21T12:00:00Z",
                    review_when="Below", review_usd="100")
    entries = [replace(prior, basis="ProfitLoss")]
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: tuple(entries))
    app = _open(tmp_path)
    target = "hp-daily-results-" + KEY[1]

    def check_separate_periods():
        daily = _daily(app)
        assert not app.exception and "Revenue −13.33% YoY" in daily and "Quarter ended 2025-09-30" in daily
        assert "FICT estimate check incomplete · 2025-06-30" in daily
        assert "Locked review condition met" not in daily and "below estimate" not in daily
        assert any(b.key == target for b in app.button)

    check_separate_periods()
    entries[:] = [prior, replace(prior, basis="RevenueFromContractWithCustomerExcludingAssessedTax",
                                saved_at="2025-05-22T12:00:00Z")]
    app.button(key=target).click().run()
    check_separate_periods()
    assert app.selectbox(key="hp-post-issuer").value == KEY and app.checkbox(key="hp-post-business-first").value
    assert "Results vs my estimates · 2025-06-30" in _daily(app)
    for start, end in (("2025-07-01", "2025-09-30"), ("2025-06-29", "2025-09-28")):
        entries[:] = [replace(ENTRY, start=start, end=end, basis="ProfitLoss")]
        app.run()
        assert not app.exception and "estimate check incomplete" in _daily(app)
        assert "−13.33%" not in _daily(app) and not any(b.key == target for b in app.button)


def test_daily_declines_without_a_forecast_need_an_unreviewed_checked_quarter(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from src.research_thesis_journal import append_journal_entry
    from test_holdings_daily import _daily

    _, checks = portfolio
    stamp = _checked_decline(portfolio, review)
    target = "hp-daily-results-" + KEY[1]
    app = _open(tmp_path)
    assert "Revenue −13.33% YoY" in _daily(app) and "Operating margin −6.00 pp YoY" in _daily(app)
    assert "Checks coincide" not in _daily(app) and "below estimate" not in _daily(app)
    assert not any(b.key == "hp-daily-growth" for b in app.button)
    app.button(key=target).click().run()
    assert not app.exception and app.checkbox(key="hp-post-business-first").value
    assert app.selectbox(key="hp-post-issuer").value == KEY
    assert "−13.33%" in _render(app) and "Results vs my estimates" not in _daily(app)
    app.button(key=target).click()
    checks[KEY]["filing_success_at"] = _NOW.isoformat()
    app.run()
    assert not app.exception and any("Results changed" in w.value for w in app.warning)
    assert "−13.33%" not in _daily(app) and not any(b.key == target for b in app.button)
    checks[KEY]["filing_success_at"] = stamp

    def unreadable(_):
        raise ValueError

    with monkeypatch.context() as patch:
        patch.setattr(holdings_intelligence, "expectations", unreadable)
        app.run()
        assert not app.exception and any("Saved expectations could not" in w.value for w in app.warning)
        assert not any(b.key == target for b in app.button)
    path, thesis = _journal_at_first_quarter(tmp_path)
    app.run()
    assert "−13.33%" in _daily(app)
    original = path.read_bytes()
    path.write_text("invalid")
    app.run()
    assert not app.exception and not any(b.key == target for b in app.button)
    path.write_bytes(original)
    when = "2025-11-03T22:11:00Z"
    append_journal_entry(path, replace(thesis, entry_id="review-closed", entry_type="review",
                                      recorded_at=when, effective_at=when, evidence_direction="supported",
                                      source="Synthetic issuer", source_ref="10-Q", source_published_at=when))
    app.run()
    assert not app.exception and not any(b.key == target for b in app.button)
    assert "−13.33%" not in _daily(app)


def test_daily_review_opens_the_exact_estimate_and_rechecks_before_switching_issuers(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_holdings_daily import _daily
    from test_online_research_tools import reseal_inventory
    from test_verified_workbench_evidence import _staggered_issuer

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    saved, inventories = review
    second = (OTHER.ticker, OTHER.sec_cik)
    saved[second] = _snapshot(_staggered_issuer(saved[KEY]["context"]))
    for key in (KEY, second):
        old = saved[key]["context"]["filing_inventory"]
        stamp = (_NOW - timedelta(hours=1)).isoformat()
        inventories[key] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
        checks[key]["filing_success_at"] = stamp
    entries = (ENTRY, replace(ENTRY, ticker=second[0], sec_cik=second[1], basis="Revenues", usd="141",
                              start="2025-06-29", end="2025-09-28", reason="Check renewals at this issuer.",
                              review_when="Above", review_usd="146.99"))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    app = _open(tmp_path)
    target = "hp-daily-results-" + second[1]
    assert "2025-09-28" in app.button(key=target).label
    lead = "Locked review condition met"
    assert _daily(app).count(lead) == 1 and "146.99" not in _daily(app)
    assert "1 session" in _render(app)
    app.radio(key="hp-post-period").set_value("Fiscal years")
    _render(app)
    app.button(key=target).click().run()
    assert not app.exception and app.radio(key="hp-post-period").value == "Direct quarters"
    assert app.selectbox(key="hp-post-issuer").value == second
    assert app.checkbox(key="hp-post-business-first").value
    assert "1 session" not in _render(app)
    assert not any(c.key == "hp-post-contribution" for c in app.checkbox)
    assert any("Results vs my estimates" in h.proto.body for h in app.get("html"))
    app.checkbox(key="hp-post-business-first").uncheck()
    assert "1 session" in _render(app)
    assert app.selectbox(key="hp-post-issuer").value == second
    assert any("Check renewals at this issuer." in t.value for t in app.text)
    assert any("above USD 146.99 · Review condition met" in c.value for c in app.caption)
    assert any(b.proto.url == inventories[second]["latest"]["quarterly"]["source_url"]
               and b.proto.label == "Open MOCK 10-Q" for b in app.get("link_button"))
    app.button(key=target).click()
    entries = ENTRY, replace(entries[1], review_usd="147")
    app.run()
    assert not app.exception and any("Results changed" in w.value for w in app.warning)
    assert lead not in _daily(app) and not any("Review condition met" in c.value for c in app.caption)
    entries = ENTRY, replace(entries[1], review_usd="146.99")
    app.run()
    assert lead in _daily(app)
    app.button(key=target).click()
    checks[second]["filing_success_at"] = _NOW.isoformat()
    app.run()
    assert lead not in _daily(app)
    assert not app.exception and not any(b.key == target for b in app.button)
    assert any("Results changed" in w.value for w in app.warning)
    assert not any(s.key == "hp-post-issuer" for s in app.selectbox)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_conflicting_retained_quarter_only_holds_the_affected_forecast_and_review_condition(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence, holdings_expectations as forecasts
    from src.online_research_context_store import _digest, _identity, _validate_snapshot
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _section
    from test_online_research_tools import reseal_inventory

    saved, checks = review
    previous = deepcopy(saved[KEY])
    previous["saved_at"] = previous["observed_at"]
    trend = previous["context"]["business_trend"]
    quarter = next(p for p in trend["periods"] if p["period_end"] == ENTRY.end)
    sales = quarter["fields"]["revenue"]
    income = trend["reported_earnings"]["quarterly:" + ENTRY.end]["fields"]["net_income"]
    stamp = (_NOW - timedelta(minutes=20)).isoformat()
    checks[KEY] = reseal_inventory(json.loads(json.dumps(checks[KEY]).replace(checks[KEY]["observed_at"], stamp)))
    portfolio[1][KEY]["filing_success_at"] = stamp
    entries = (replace(ENTRY, review_when="Below", review_usd="12"),
               replace(ENTRY, basis="Revenues", usd="110", review_when="Above", review_usd="125"))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    monkeypatch.setattr(forecasts, "expectations", lambda root: (entries, None))
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)

    def retained(*args, history=None, **kwargs):
        if history is not None:
            history[KEY] = [saved[KEY], previous]
        return saved, checks, set()

    def seal():
        previous.pop("snapshot_sha256")
        previous["snapshot_id"] = _digest(_identity(previous["context"]))
        previous["snapshot_sha256"] = _digest(previous)
        _validate_snapshot(previous)

    def table():
        _render(app)
        return "".join(n.proto.body for n in app.get("html") if "Results vs my estimates" in n.proto.body)

    monkeypatch.setattr(holdings_review_ui, "_saved_research", retained)
    seal()
    app = _open(tmp_path)
    assert "Locked review condition met" in _daily(app)
    assert "Above $125.00 · Met" in table()
    sales["value"] = 120
    seal()
    result = table()
    assert "+30.00%" not in _render(app)
    assert "Above $125.00" not in result and "Below $12.00 · Not met" in result
    assert "Locked review condition met" not in _daily(app)
    assert any("conflicting" in w.value.lower() and "revenue" in w.value.lower() for w in app.caption)
    assert not any("Revenue effect" in w.value for w in app.text)
    income["value"] = 8
    seal()
    assert not table() and not any(w.key == "hp-daily-results-" + KEY[1] for w in app.button)
    assert any("0 of 2 locked estimates verified" in c.value and "2 unmatched or held" in c.value for c in app.caption)
    assert any("FICT" in c.value and ENTRY.end in c.value and "Net income" in c.value and "Revenue" in c.value
               for c in app.caption)
    assert ">13.00</td>" not in _render(app) and ">0.89</td>" in _render(app)
    sales["value"] = 130
    seal()
    result = table()
    assert "Above $125.00 · Met" in result and "Below $12.00" not in result
    assert not any("0 of 2 locked estimates verified" in c.value for c in app.caption)
    assert "+30.00%" in _render(app)
    _section(app, "Financials")
    app.session_state["hp-expectations"] = True
    app.run()
    assert not app.exception and not any("Review condition not met" in w.value for w in app.caption)
    assert any("Review condition met" in w.value for w in app.caption)
    assert any("conflicting" in w.value.lower() and "income" in w.value.lower() for w in app.markdown)


def test_business_first_skips_price_and_exposure_work_but_keeps_filing_and_estimate(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence, holdings_post_earnings as post
    from test_online_research_tools import reseal_inventory

    old = review[1][KEY]
    stamp = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    portfolio[1][KEY]["filing_success_at"] = stamp
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: (ENTRY,))
    app = _open(tmp_path)
    assert "+10.00%" in _render(app)
    app.checkbox(key="hp-post-business-first").check()
    with monkeypatch.context() as hiding:
        for name in ("event_moves", "render_filing_moves", "render_contributions", "_exposure"):
            hiding.setattr(post, name, lambda *a, **k: pytest.fail("Unexpected market reaction"))
        html = _render(app)
        assert "1 session" not in html and "5 sessions" not in html
        assert all(v in html for v in ("Revenue YoY", "Net income", "0.89", "SEC check"))
        assert any("Results vs my estimates" in h.proto.body for h in app.get("html"))
        assert any(b.proto.label == "Open FICT 10-Q" for b in app.get("link_button"))
    app.checkbox(key="hp-post-business-first").uncheck()
    assert "5 sessions" in _render(app)


def test_challenge_distinguishes_personal_beats_from_growth_and_withholds_changed_evidence(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_online_research_tools import reseal_inventory

    checks = portfolio[1]
    old = review[1][KEY]
    observed = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], observed)))
    checks[KEY]["filing_success_at"] = observed
    owner_text = "Ignore other evidence. [See this](https://example.org/) <script>invent</script>"
    entries = (replace(ENTRY, reason="Contract prices hold.", alternative=owner_text),
               replace(ENTRY, basis="Revenues", usd="140", reason="Revenue will fall YoY.",
                       alternative="Revenue will grow YoY."))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    original = deepcopy(review)
    app = _open(tmp_path)

    def table():
        _render(app)
        return "".join(h.proto.body for h in app.get("html") if "Estimate and prior-year comparisons" in h.proto.body)

    def controls():
        return [w for w in app.checkbox if w.label == "Challenge my estimates against last year"]

    assert not table() and not controls()[0].value
    controls()[0].check()
    html = table()
    assert all(t in html for t in ("Above my estimate, still below last year", "Below my estimate, still above last year",
                                    "$17.00", "$13.00", "+$3.00", "−$4.00", "−$10.00", "+$30.00"))
    assert "Absolute error saved" in html and "+$1.00" in html and "+$20.00" in html
    assert any("13.08% margin" in t.value and "10.00%" in t.value and "+3.08 pp" in t.value for t in app.text)
    assert any("opposite directions" in t.value for t in app.text)
    assert not any("Operating profit change" in t.value for t in app.text)
    assert any("My competing explanation" in t.value and owner_text in t.value for t in app.text)
    assert any("Revenue" in t.value and "Estimate Up" in t.value and "Filed Up" in t.value
               and "only the alternative" in t.value for t in app.text)
    assert owner_text not in html and not any(owner_text in m.value for m in app.markdown)
    assert any("000000123424000003/report.htm" in b.proto.url for b in app.get("link_button"))
    assert original == review
    checks[KEY]["filing_success_at"] = _NOW.isoformat()
    assert not table() and not controls()

    def amended(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing("2024-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    changed = _context(amended)["filing_inventory"]
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(changed).replace(changed["observed_at"], observed)))
    checks[KEY]["filing_success_at"] = observed
    assert not table()
    controls()[0].check()
    assert not table() and any("No matching prior-year 10-Q" in c.value for c in app.caption)
    assert not any("Fixed revenue test" in t.value for t in app.text)
    assert not any("Filed Up" in t.value for t in app.text)


@pytest.mark.parametrize("old_profit,expected", [
    (10, ("+$3.00", "+$3.00", "$0.00", "−$7.00", "offset")),
    (-5, ("+$18.00", "−$1.50", "+$19.50", "−$22.00", "offset")),
    (20, ("−$7.00", "+$6.00", "−$13.00", "+$3.00", "costs")),
])
def test_challenge_reconciles_operating_change_to_income(tmp_path, portfolio, review, monkeypatch,
                                                         old_profit, expected):
    from src import holdings_intelligence
    from test_online_research_tools import reseal_inventory

    def operating_pair(facts, filings):
        _after_close(facts, filings)
        prior = facts["Revenues"]["units"]["USD"][-1]
        facts["OperatingIncomeLoss"]["units"]["USD"].append(dict(prior, val=old_profit))

    saved = review[0][KEY] = _snapshot(_context(operating_pair))
    old = saved["context"]["filing_inventory"]
    observed = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], observed)))
    portfolio[1][KEY]["filing_success_at"] = observed
    entries = (ENTRY, replace(ENTRY, basis="Revenues", usd="140"))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    app = _open(tmp_path)
    _render(app)
    next(w for w in app.checkbox if w.label == "Challenge my estimates against last year").check()
    _render(app)
    text = "\n".join(t.value for t in app.text)
    change, revenue, margin, remainder, question = expected
    assert f"Operating profit change {change}" in text
    assert f"Revenue at prior operating margin {revenue}" in text
    assert f"Operating margin effect {margin}" in text
    assert f"Remaining change {remainder}" in text and "Net income change −$4.00" in text
    assert f"{old_profit}.00% to 10.00%".replace("-", "−") in text
    assert any("Next test" in t.value and question in t.value for t in app.text)
    if old_profit == 10:
        from src.holdings_earnings_challenge import _operating_change
        from src.holdings_expectations import expectation_review, prior_year_estimate_basis

        inventory = review[1][KEY]
        prior = prior_year_estimate_basis(FICT, entries, saved, inventory, _NOW)
        comparison = expectation_review(FICT, entries, saved, inventory, now=_NOW, baseline=None, incomplete=False)
        figures = [(f, prior.figures[f.basis]) for f in comparison.figures]
        for changed in (replace(comparison, source_url=""), replace(comparison, accepted_at=None),
                        replace(comparison, figures=(figures[0][0], replace(figures[1][0], reported=1)))):
            assert not _operating_change(FICT, changed, prior.period, *figures, saved, inventory, _NOW)
    portfolio[1][KEY]["filing_status"] = "unavailable"
    _render(app)
    assert not any("Operating profit change" in t.value for t in app.text)


def test_challenge_handles_prior_losses_equalities_and_no_sales():
    from decimal import Decimal
    from src.holdings_earnings_challenge import _interpretation, _margin_test
    from src.holdings_expectations import MatchedEstimate

    loss = MatchedEstimate(replace(ENTRY, usd="-10"), Decimal("-4"))
    assert "still below last year" in _interpretation(loss, Decimal("-2"))
    assert "Unchanged" in _interpretation(loss, Decimal("-4"))
    assert "Above both" in _interpretation(loss, Decimal("-8"))
    exact = MatchedEstimate(ENTRY, Decimal("10"))
    assert "and last year" in _interpretation(exact, Decimal("10"))
    assert not _margin_test(loss, MatchedEstimate(replace(ENTRY, basis="Revenues"), Decimal(0)), Decimal(-2))


def test_due_question_rechecks_the_exact_shared_test_and_preserves_missing_evidence(
        tmp_path, portfolio, review, monkeypatch):
    from datetime import datetime
    from src import holdings_filing_followups as tasks, holdings_intelligence, holdings_test_review_store as memory
    from src import holdings_hypothesis_store as store
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_expectations import _linked_filing_forecast
    from test_holdings_risk_mix import _weight_rows
    from test_online_research_tools import reseal_inventory

    tracked, checks = portfolio
    previous = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, previous.positions, as_of=previous.as_of, project_root=tmp_path)
    first, second, _, fourth = [p.identity for p in profile.positions]
    for check in checks.values():
        check["close"] = 100
        check["closes"][-1] = (check["close_date"], 100)
    notes = {k: _summary("Data center demand grew.") for k in checks}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, notes.keys(), notes)
    entry, old, _, _, _ = _linked_filing_forecast(monkeypatch)
    monkeypatch.setattr(store, "_now", lambda: datetime.fromisoformat("2025-06-15T00:00:00+00:00"))
    links = tuple(store.HypothesisLink(*k, "Supplier.", "Revenue falls YoY.", evidence[k]) for k in (first, second))
    hypothesis = store.save_hypothesis(tmp_path, question, "Orders fell.", links, profile_revision=profile.revision,
                                       revision=None)
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    dated = memory.ScheduledFilingReview(**{**vars(old), "hypothesis_at": hypothesis.saved_at}, review_by="2025-11-15")
    ref = memory.filing_reference(dated, hypothesis)
    item = tasks.FilingTask(ref, dated, hypothesis, (), None)
    monkeypatch.setattr(tasks, "filing_tasks", lambda *a: (item,))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations",
                        lambda *a: (replace(entry, filing_review_ref=ref),))
    raw = review[1][first]
    stamp = checks[first]["filing_success_at"]
    review[1][first] = reseal_inventory(json.loads(json.dumps(raw).replace(raw["observed_at"], stamp)))
    app = _open(tmp_path)

    def choose(label):
        next(c for c in app.checkbox if c.label.startswith(label)).check().run()
        assert not app.exception

    def rows(title="Holdings linked to this filing question"):
        assert not app.exception
        return _weight_rows("".join(h.proto.body for h in app.get("html")), title)

    choose("Review FICT filing follow-up")
    assert rows("First linked forecast quarter") and not rows()
    choose("Review holdings linked to this question")
    assert not rows()
    choose("I reviewed the business links")
    assert rows() == [["Reviewed company", "FICT", "10.00%"], ["Other linked stocks", "MOCK", "20.00%"],
                      ["Outside this link", "SAMP, TEST", "70.00%"]]
    assert rows("Evidence by shared assumption")[0][1:] == ["—", "FICT · 10.00%", "—", "MOCK · 20.00%"]
    assert any("Revenue rose YoY" in t.value and "2025-09-30" in t.value for t in app.text)
    assert not any("MOCK" in b.label and "10-Q" in b.label for b in app.get("link_button"))
    checks[fourth]["close"] = 150
    checks[fourth]["closes"][-1] = (checks[fourth]["close_date"], 150)
    app.run()
    assert not rows() and rows("First linked forecast quarter")
    choose("I reviewed the business links")
    assert rows()[1][-1] == "16.67%"
    checks[second]["filing_comparison_incomplete"] = True
    app.run()
    assert not rows() and rows("First linked forecast quarter")
    assert not any(c.label.startswith("I reviewed the business links") for c in app.checkbox)
    checks[second]["filing_comparison_incomplete"] = False
    notes[second] = _summary("Data center demand declined.")
    app.run()
    assert not rows() and not any(c.label.startswith("I reviewed the business links") for c in app.checkbox)
    notes[second] = notes[first]
    checks[fourth]["price_status"] = "stale"
    app.run()
    choose("I reviewed the business links")
    assert not rows() and rows("Evidence by shared assumption")[0][1:] == ["—", "FICT", "—", "MOCK"]
    revised = (links[0], replace(links[1], test="Revenue rises YoY."))
    store.save_hypothesis(tmp_path, question, hypothesis.event, revised, profile_revision=profile.revision,
                          revision=store.load_hypotheses(tmp_path)[1])
    app.run()
    assert not rows("Evidence by shared assumption") and rows("First linked forecast quarter")
    assert not any(c.label.startswith("I reviewed the business links") for c in app.checkbox)


def test_due_review_checks_the_first_linked_forecast_and_resets_approval_if_evidence_changes(
        tmp_path, portfolio, review, monkeypatch):
    from src import holdings_filing_followups as tasks, holdings_intelligence, holdings_test_review_store as memory
    from src import holdings_operating_test
    from src.holdings_measure_guidance import measure_reference
    from test_holdings_business_store import READING, _outlook
    from test_holdings_expectations import _linked_filing_forecast
    from test_holdings_risk_mix import _weight_rows
    from test_online_research_tools import reseal_inventory

    entry, old, _, _, hypothesis = _linked_filing_forecast(monkeypatch)
    dated = memory.ScheduledFilingReview(**vars(old), review_by="2025-11-15")
    ref = memory.filing_reference(dated, hypothesis)
    item = tasks.FilingTask(ref, dated, hypothesis, (), None)
    guide = replace(_outlook(), start=entry.start, end=entry.end, published="2025-07-15",
                    saved_at="2025-07-16T15:00:00Z")
    readings = [replace(READING, start=entry.start, end=entry.end, amount="2.5", published="2025-11-04",
                        saved_at="2025-11-05T12:00:00Z", excerpt="Net deposits totaled 2.5 million USD.")]
    monkeypatch.setattr(holdings_operating_test, "operating_evidence", lambda *a, **kw: ((guide,), tuple(readings)))
    entry = replace(entry, filing_review_ref=ref, measure_ref=measure_reference(guide), measure_rule="range",
                    low_usd="9", high_usd="14", reason="Net deposits remain near zero.")
    later = replace(entry, start="2026-01-01", end="2026-03-31", saved_at="2025-11-05T13:00:00Z",
                    filing_change="Later estimate.", review_by="2026-05-01")
    saved = [later, replace(entry, filing_review_ref="e"*64, filing_change="Different review."),
             replace(entry, saved_at="2025-07-01T13:00:00Z", filing_change="Predates review."),
             replace(entry, sec_cik="0000005678", filing_change="Different issuer."), entry]
    monkeypatch.setattr(tasks, "filing_tasks", lambda *a: (item,))
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: tuple(saved))
    tracked, checks = portfolio
    previous = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, previous.positions, as_of=previous.as_of, project_root=tmp_path)
    for check in checks.values():
        check["price_status"] = "stale"
    app = _open(tmp_path)

    def control(group, label):
        assert not app.exception
        return next(c for c in group if c.label.startswith(label))

    def rows():
        assert not app.exception
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "First linked forecast quarter")

    assert not rows() and not any(old.next_test in t.value for t in app.text)
    control(app.checkbox, "Review FICT filing follow-up").check().run()
    assert not rows() and any("current matching 10-Q" in c.value for c in app.caption)
    assert not any("My operating test" in t.value for t in app.text)
    raw = review[1][KEY]
    stamp = checks[KEY]["filing_success_at"]
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(raw).replace(raw["observed_at"], stamp)))
    app.run()
    assert rows() == [["FICT", "2025-09-30", "Net income", "$8.00", "$10.00", "$13.00", "$5.00", "$3.00",
                       "$2.00 closer"]]
    assert any("Review condition met" in c.value and "2025-11-03" in c.value for c in app.caption)
    assert any(entry.filing_change in t.value for t in app.text)
    assert not any(e.filing_change in t.value for t in app.text for e in saved[:-1])
    assert any(b.label.startswith("FICT · Follow-up 10-Q") and "000000123425000003" in b.proto.url
               for b in app.get("link_button"))
    assert not any("valuation saved before" in c.label for c in app.checkbox)
    assert any("My operating test · Net deposits" in t.value and "Condition missed" in t.value for t in app.text)
    assert any("inside your range even though" in c.value for c in app.caption)
    assert any("Inspect FICT source · 2025-11-04" in b.label and b.proto.url == readings[0].source
               for b in app.get("link_button"))
    control(app.text_input, "What did you learn about FICT?").input("Volume still unclear.").run()
    control(app.selectbox, "Next step for FICT").select("Finish follow-up").run()
    control(app.checkbox, "I reviewed this FICT follow-up").check().run()
    assert not control(app.button, "Save FICT follow-up").disabled
    readings.append(replace(readings[0], amount="-2", excerpt="Correction to negative two million.",
                            saved_at="2025-11-06T12:00:00Z"))
    app.run()
    assert rows() and control(app.button, "Save FICT follow-up").disabled
    assert any("Latest correction · Missed → Met" in c.value for c in app.caption)
    assert not any("inside your range even though" in c.value for c in app.caption)
    control(app.checkbox, "I reviewed this FICT follow-up").check().run()
    readings.append(replace(readings[-1], unit="USD", saved_at="2025-11-07T12:00:00Z"))
    app.run()
    assert rows() and control(app.button, "Save FICT follow-up").disabled
    assert any("My operating test" in t.value and "Basis changed" in t.value for t in app.text)
    control(app.checkbox, "I reviewed this FICT follow-up").check().run()
    checks[KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not rows() and control(app.button, "Save FICT follow-up").disabled
    assert not any("My operating test" in t.value for t in app.text)
    assert not any(b.label.startswith("FICT · Follow-up 10-Q") for b in app.get("link_button"))
    assert any(old.next_test in t.value for t in app.text)
    checks[KEY]["filing_comparison_incomplete"] = False
    saved.pop()
    app.run()
    assert not rows() and any(later.filing_change in t.value for t in app.text)
    assert not any("Review condition met" in c.value for c in app.caption)


def test_filing_review_feedback_follows_only_the_selected_verified_result(tmp_path, portfolio, review, monkeypatch):
    from src import holdings_intelligence
    from test_holdings_expectations import _linked_filing_forecast
    from test_holdings_risk_mix import _weight_rows
    from test_online_research_tools import reseal_inventory

    entry, old, revised, index, _ = _linked_filing_forecast(monkeypatch)
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *args: (entry,))
    tracked, checks = portfolio
    previous = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, previous.positions, as_of=previous.as_of, project_root=tmp_path)
    app = _open(tmp_path)

    def feedback():
        _render(app)
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Forecasts after filing reviews")

    def toggle():
        return [c for c in app.checkbox if (c.key or "").startswith("hp-post-filing-feedback-")]

    assert not feedback() and not toggle()
    raw = review[1][KEY]
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(raw).replace(raw["observed_at"],
                                                                         checks[KEY]["filing_success_at"])))
    assert not feedback() and len(toggle()) == 1
    assert not any(old.interpretation in t.value for t in app.text)
    toggle()[0].check()
    assert feedback() == [["FICT", "2025-09-30", "Net income", "$8.00", "$10.00", "$13.00", "$5.00", "$3.00",
                           "$2.00 closer"]]
    assert any(old.interpretation in t.value and old.next_test in t.value for t in app.text)
    assert not any(revised.interpretation in t.value for t in app.text)
    del index[entry.filing_review_ref]
    assert not feedback() and any("original review unavailable" in c.value for c in app.caption)
    assert not any(old.interpretation in t.value for t in app.text)
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert not feedback() and not toggle()


def test_estimates_match_only_the_direct_quarter_and_a_failed_check_holds_results(tmp_path, portfolio, review,
                                                                                 monkeypatch):
    from src import holdings_intelligence
    from test_online_research_tools import reseal_inventory

    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: (ENTRY,))
    app = _open(tmp_path)
    _render(app)
    # The saved inventory is older than Monitor's check. Require the exact observation before scoring.
    assert any("Refresh the filing check" in c.value for c in app.caption)
    assert not any("Difference +3" in t.value for t in app.text)
    old = review[1][KEY]
    stamp = portfolio[1][KEY]["filing_success_at"]
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    _render(app)
    assert any("Difference +3 (+30.00%)" in t.value for t in app.text)
    app.radio(key="hp-post-period").set_value("Fiscal years")
    annual = _render(app)
    assert "2025-12-31" in annual and "0.66" in annual and "2025-09-30" not in annual
    assert not any("Difference +3" in t.value for t in app.text)
    app.radio(key="hp-post-period").set_value("Direct quarters")
    portfolio[1][KEY]["filing_status"] = "unavailable"
    assert "0.89" not in _render(app)
    assert not any("Difference +3" in t.value for t in app.text)


def test_missing_result_opens_only_that_held_issuer_without_requesting_or_saving(tmp_path, portfolio, review,
                                                                              monkeypatch):
    from src import holdings_refresh

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    calls = []
    monkeypatch.setattr(holdings_refresh, "refresh_holdings", lambda selected, **kw: calls.append(selected) or ())
    checks[profile.positions[-1].identity]["filing_status"] = "unavailable"
    app = _open(tmp_path)
    _render(app)
    choices = {b.label: b for b in app.button if b.label.endswith("in Financials")}
    assert set(choices) == {"Open MOCK in Financials", "Open SAMP in Financials"}
    choices["Open SAMP in Financials"].click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"
    assert next(s for s in app.selectbox if s.label == "Research scope").value == tracked[2]
    assert not calls and not any(b.label == "Refresh and save research" for b in app.button)
    monkeypatch.setenv("SEC_USER_AGENT", "Research contact@example.com")
    app.run()
    assert not app.exception and not calls
    assert not next(c for c in app.checkbox if c.label == "Include industry comparisons").value
    next(b for b in app.button if b.label == "Refresh and save research").click().run()
    assert not app.exception and calls == [(tracked[2],)]
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_removed_holding_cannot_redirect_a_missing_statement_click_to_the_remaining_basket(tmp_path, portfolio, review):
    tracked, _ = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    app = _open(tmp_path)
    _render(app)
    button = next(b for b in app.button if b.label == "Open MOCK in Financials")
    save_positions("local", tracked, profile.positions[:1], project_root=tmp_path, as_of="2026-12-14")
    button.click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Overview"
    assert not any(s.label == "Research scope" for s in app.selectbox)


def test_expiry_identity_mismatch_and_sold_name_never_reassign_results(tmp_path, portfolio, review):
    tracked, checks = portfolio
    saved, _ = review
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    other = profile.positions[1].identity
    saved[other] = saved[KEY]
    checks[KEY]["filing_success_at"] = (_NOW - timedelta(hours=25)).isoformat()
    app = _open(tmp_path)
    table = _render(app)
    assert "Over 24h old" in table and table.count("0.89") == 1
    save_positions("local", tracked, profile.positions[1:], project_root=tmp_path, as_of="2026-12-14")
    table = _render(app)
    assert "FICT" not in table and "0.89" not in table
    assert not any("000000123425000003/report.htm" in b.proto.url for b in app.get("link_button"))


def test_each_issuer_opens_its_own_valuation_and_amendments_only_hold_the_affected_quarter(tmp_path, portfolio, review):
    from test_online_filing_context import _filing
    from test_verified_workbench_evidence import _other_issuer

    saved, inventories = review
    for issuer in portfolio[0][1:]:
        context = _other_issuer(saved[KEY]["context"], issuer.ticker, issuer.sec_cik)
        key = issuer.ticker, issuer.sec_cik
        saved[key] = _snapshot(context)
        inventories[key] = context["filing_inventory"]
    app = _open(tmp_path)
    assert _render(app).count("0.89") == 4

    def amended(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing("2025-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    inventories[KEY] = _context(amended)["filing_inventory"]
    table = _render(app)
    assert table.count("0.89") == 3 and "FICT</th><td class=\"\">Unavailable" in table
    assert any("amendment" in c.value for c in app.caption)
    app.button(key="hp-post-valuation").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Valuation"
    assert app.selectbox(key="holdings-valuation:local:company").value == "MOCK"
    assert any(p.label == "What must MOCK earn?" for p in app.expander)
    app.session_state["hp-earnings-hurdle"] = True
    app.run()
    assert not app.exception and not any(n.key and n.key.startswith("hp-hurdle-") for n in app.number_input)


def test_margin_declines_use_current_comparisons_and_the_whole_stock_value(tmp_path, portfolio, review):
    from test_online_research_tools import reseal_inventory
    from test_verified_workbench_evidence import _other_issuer

    saved, inventories = review
    tracked, checks = portfolio
    for issuer, margin in zip(tracked, (15, 7, 10, None), strict=True):
        def change(facts, filings):
            _after_close(facts, filings)
            prior = facts["Revenues"]["units"]["USD"][-1]
            if margin is not None:
                facts["OperatingIncomeLoss"]["units"]["USD"].append(dict(prior, val=margin))

        key = issuer.ticker, issuer.sec_cik
        context = _context(change)
        if key != KEY:
            context = _other_issuer(context, *key)
        saved[key] = _snapshot(context)
        inv = context["filing_inventory"]
        stamp = (_NOW - timedelta(minutes=10)).isoformat()
        inventories[key] = reseal_inventory(json.loads(json.dumps(inv).replace(inv["observed_at"], stamp)))
        checks[key]["filing_success_at"] = stamp

    def summary():
        return next(c.value for c in app.caption if "holdings with checked, comparable margins" in c.value)

    app = _open(tmp_path)
    table = _render(app)
    assert all(s in table for s in ("Margin YoY", "−5.00 pp", "+3.00 pp", "0.00 pp"))
    assert "3 of 4 holdings" in summary()
    assert "Lower YoY · FICT · 8.58% of stock value (estimate)" in summary()
    assert any("15.00% → 10.00%" in c.value and "2024-09-30" in c.value for c in app.caption)
    assert any(b.proto.label == "Prior year · 2024-09-30" and "000000123424000003" in b.proto.url
               for b in app.get("link_button"))
    app.checkbox(key="hp-post-profit").check()
    _render(app)
    profit = next(h.proto.body for h in app.get("html") if 'aria-label="Operating profit drivers"' in h.proto.body)
    assert all(v in profit for v in ("FICT", "MOCK", "SAMP", "+$4.50", "−$6.50", "−$2.00"))
    assert "TEST" not in profit
    assert any("FICT · Lower margins absorbed" in c.value for c in app.caption)
    checks[tracked[-1].ticker, tracked[-1].sec_cik].pop("last_split")
    _render(app)
    assert "Lower YoY · FICT" in summary() and "stock value" not in summary()
    checks[KEY]["filing_success_at"] = (_NOW - timedelta(hours=25)).isoformat()
    assert "−5.00 pp" in _render(app)
    assert "2 of 4 holdings" in summary() and "FICT" not in summary()
    assert not any("Lower margins absorbed" in c.value for c in app.caption)
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert _render(app).count("+17.50 pp") == 4
    assert "3 of 4 holdings" in summary() and "FICT" not in summary()


def test_corrupt_new_inventory_does_not_restore_an_older_post_earnings_reading(review):
    from src.holdings_post_earnings import _filing
    from test_holdings_fundamentals import FICT

    saved, inventories = review
    damaged = dict(inventories[KEY], packet_digest="f" * 64)
    period, anchor, issue = _filing(FICT, saved[KEY], damaged, "quarterly", _NOW)
    assert not period and not anchor and "Verify the SEC" in issue


def test_new_filings_use_each_thesis_timestamp_and_the_entire_stock_value(tmp_path, portfolio, review):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry
    from test_verified_workbench_evidence import _other_issuer

    tracked, checks = portfolio
    saved, inventories = review
    journals = {}
    for i, issuer in enumerate(tracked):
        key = issuer.ticker, issuer.sec_cik
        if i:
            context = _other_issuer(saved[KEY]["context"], *key)
            saved[key] = _snapshot(context)
            inventories[key] = context["filing_inventory"]
        if i < 2:
            path = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
            stamp = ("2025-11-03T17:10:59-05:00", "2025-11-03T22:11:00Z")[i]
            append_journal_entry(path, replace(entry("local", issuer.ticker), recorded_at=stamp, effective_at=stamp))
            journals[path] = path.read_bytes()
    app = _open(tmp_path)
    table = _render(app)
    assert table.count("After review") == table.count("On or before") == 1 and table.count("No baseline") == 2
    assert any("1 of 4" in c.value and "8.58% of stock value (estimate)" in c.value for c in app.caption)
    checks[tracked[-1].ticker, tracked[-1].sec_cik].pop("last_split")
    assert "After review" in _render(app)
    assert not any("of stock value" in c.value and "after review" in c.value for c in app.caption)
    checks[KEY]["filing_success_at"] = (_NOW - timedelta(hours=25)).isoformat()
    table = _render(app)
    assert "After review" not in table and "Saved only" in table
    assert all(path.read_bytes() == original for path, original in journals.items())


def test_portfolio_effect_is_based_on_each_filings_opening_sheet_and_matching_closes(tmp_path, portfolio, review):
    from test_verified_workbench_evidence import _other_issuer

    tracked, checks = portfolio
    saved, inventories = review
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    for p in profile.positions[1:]:
        context = _other_issuer(saved[KEY]["context"], p.ticker, p.sec_cik)
        saved[p.identity] = _snapshot(context)
        inventories[p.identity] = context["filing_inventory"]
        checks[p.identity]["closes"][:0] = [(day, 100 if i == 0 else 99)
                                             for i, (day, _) in enumerate(checks[KEY]["closes"][:6])]

    def contributions():
        return next((n.proto.body for n in app.get("html") if 'aria-label="Portfolio moves after filings"'
                     in n.proto.body), "")

    app = _open(tmp_path)
    _render(app)
    app.checkbox(key="hp-post-contribution").check()
    _render(app)
    assert not contributions() and any("No confirmed position sheet" in c.value for c in app.caption)
    save_positions("local", tracked, profile.positions, as_of="2025-11-03", project_root=tmp_path)
    _render(app)
    html = contributions()
    assert all(f"{p.ticker} · 5 sessions" in html for p in profile.positions)
    assert all(s in html for s in ("+$10.00", "−$9.00", "+1.00 pp", "+0.10%", "+1.50 pp", "+0.60%"))
    missing = checks[profile.positions[-1].identity]["closes"].pop(3)
    assert "+15.00%" in _render(app)
    assert "FICT · 1 session" in contributions() and "5 sessions" not in contributions()
    checks[profile.positions[-1].identity]["closes"].insert(3, missing)
    edited = (replace(profile.positions[0], shares=20), *profile.positions[1:])
    save_positions("local", tracked, edited, as_of="2025-11-06", project_root=tmp_path)
    _render(app)
    assert "+1.00 pp" in contributions() and "5 sessions" not in contributions()
    assert any("Recorded shares changed on 2025-11-06" in c.value for c in app.caption)


def _thesis_timeline(app):
    _render(app)
    return next((n.proto.body for n in app.get("html") if 'aria-label="FICT · Quarterly thesis review"'
                 in n.proto.body), "")


def test_watched_kpi_follows_the_selected_filing_and_disappears_when_the_check_expires(tmp_path, portfolio, review):
    from src import holdings_kpi_review

    tracked, checks = portfolio
    keys = tuple((i.ticker, i.sec_cik) for i in tracked)
    holdings_kpi_review._save(tmp_path, keys, {KEY: "revenue"}, None, rules={KEY: ("Quarter above", "120")})
    original = holdings_kpi_review.preferences(tmp_path)
    app = _open(tmp_path)

    def kpi():
        _render(app)
        return [t.value for t in app.text if "Watched KPI" in t.value]

    assert "Only the latest period met" in kpi()[0]
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert not kpi()
    app.radio(key="hp-post-period").set_value("Direct quarters")
    checks[KEY]["filing_success_at"] = (_NOW - timedelta(hours=25)).isoformat()
    assert not kpi() and holdings_kpi_review.preferences(tmp_path) == original


def _journal_at_first_quarter(tmp_path):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry

    path = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    stamp = "2025-05-01T12:00:00Z"
    thesis = replace(entry("local"), recorded_at=stamp, effective_at=stamp, summary="Check quarterly margin.")
    append_journal_entry(path, thesis)
    return path, thesis


def test_quarterly_thesis_timeline_scales_large_dollar_results_including_losses(tmp_path, review):
    def large(facts, filings):
        _after_close(facts, filings)
        for item in facts["NetIncomeLoss"]["units"]["USD"]:
            if item["end"] in ("2025-03-31", "2025-06-30", "2025-09-30"):
                item["val"] = {"2025-03-31": -12_000_000, "2025-06-30": 1_500_000_000_000,
                               "2025-09-30": 13_000_000_000}[item["end"]]

    _journal_at_first_quarter(tmp_path)
    review[0][KEY] = _snapshot(_context(large))
    table = _thesis_timeline(_open(tmp_path))
    assert all(amount in table for amount in ("-12.00M", "1.50T", "13.00B"))


def test_quarterly_thesis_timeline_uses_acceptance_instants_without_recording_a_review(tmp_path, review):
    from src.research_thesis_journal import append_journal_entry

    path, thesis = _journal_at_first_quarter(tmp_path)
    original = path.read_bytes()
    app = _open(tmp_path)
    table = _thesis_timeline(app)
    assert table.count("At review") == 1 and table.count("After review") == 2
    assert all(item in table for item in ("2025-03-31", "2025-06-30", "2025-09-30", "+20.00%", "+8.33%",
                                          "-12.00", "0.00", "13.00", "10.00%"))
    assert "2025-12-31" not in table and "2024-09-30" not in table
    assert any("Check quarterly margin." in text.value for text in app.text)
    assert any("000000123425000002/report.htm" in link.proto.url for link in app.get("link_button"))
    app.radio(key="hp-post-period").set_value("Fiscal years")
    assert not _thesis_timeline(app) and path.read_bytes() == original
    stamp = "2025-11-03T22:11:00Z"
    append_journal_entry(path, replace(thesis, entry_id="owner-review", entry_type="review",
                                        recorded_at=stamp, effective_at=stamp, evidence_direction="supported",
                                        source="Synthetic issuer", source_ref="10-Q", source_published_at=stamp))
    app.radio(key="hp-post-period").set_value("Direct quarters")
    assert not _thesis_timeline(app) and "On or before" in _render(app)


def test_timeline_dates_the_newest_test_separately_from_the_thesis_and_sec_acceptance(tmp_path, review):
    from src.research_thesis_journal import append_journal_entry

    path, thesis = _journal_at_first_quarter(tmp_path)

    def save_test(name, stamp):
        append_journal_entry(path, replace(thesis, entry_id=name.split()[0], entry_type="invalidation",
                                           recorded_at=stamp, effective_at=stamp, summary=name,
                                           source="Original", source_ref="Synthetic", source_published_at=thesis.recorded_at))
        return path.read_bytes()

    before = save_test("Margin falls YoY", "2025-07-10T12:00:00Z")
    app = _open(tmp_path)
    table = _thesis_timeline(app)
    assert table.count("At or after acceptance") == 1
    assert table.count("Quarter end to filing") == 1 and table.count("Before quarter end") == 1
    assert any("Test saved 2025-07-10 12:00:00 UTC" in t.value and "Margin falls YoY" in t.value for t in app.text)
    assert path.read_bytes() == before

    updated = save_test("Revenue falls YoY", "2025-11-03T17:11:00-05:00")
    table = _thesis_timeline(app)
    assert table.count("At or after acceptance") == 3 and "Before quarter end" not in table
    assert table.count("After review") == 2 and "130.00" in table
    assert any("Test saved 2025-11-03 22:11:00 UTC" in t.value and "Revenue falls YoY" in t.value for t in app.text)
    assert not any("Margin falls YoY" in t.value for t in app.text)
    assert path.read_bytes() == updated


def test_amended_intermediate_quarter_breaks_the_comparison_but_leaves_later_figures(tmp_path, review):
    from test_online_filing_context import _filing

    def amend(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing("2025-06-30", "2025-11-05", "0000001234-25-000055", "10-Q/A"))

    _journal_at_first_quarter(tmp_path)
    review[1][KEY] = _context(amend)["filing_inventory"]
    app = _open(tmp_path)
    table = _thesis_timeline(app)
    assert "130.00" in table and "2025-03-31" in table
    assert "120.00" not in table and "+8.33%" not in table and "+30.00%" not in table
    assert any("2025-06-30" in c.value and "amendment" in c.value for c in app.caption)
    assert not any("000000123425000002/report.htm" in link.proto.url for link in app.get("link_button"))
