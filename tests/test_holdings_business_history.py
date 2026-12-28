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


def test_corrected_yoy_uses_only_unambiguous_periods_and_versions_available_at_each_cutoff():
    from decimal import Decimal

    from src.company_sec_online_preview import _utc_timestamp
    from src.holdings_business_history import _as_of, _corrections
    from src.holdings_expectations import MatchedEstimate
    from test_holdings_expectations import ENTRY

    lock = replace(ENTRY, start=READING.start, end=READING.end, saved_at="2026-03-01T08:00:00Z")
    prior = replace(READING, start="2025-01-01", end="2025-03-31", published="2025-05-01",
                    amount="-20", saved_at="2025-05-02T01:00:00Z")
    latest = replace(prior, amount="-10", saved_at="2026-03-20T00:00:00Z")
    future = replace(prior, amount="-99", saved_at="2026-05-16T00:00:00Z")

    def compare(rows, entry=lock):
        series = _as_of(rows, READING.identity, READING.end, _utc_timestamp(READING.saved_at))
        figures = [MatchedEstimate(entry, Decimal("10"))]
        return list(_corrections(rows, READING.identity, READING, figures, [READING], series))

    rows = [prior, latest, READING, future]
    assert [item[2:] for item in compare(rows)] == [("YoY", prior, latest)]
    tied = replace(prior, amount="-15", saved_at=lock.saved_at)
    assert [item[2:] for item in compare([prior, tied, latest, READING])] == [("YoY", prior, latest)]
    assert not compare([tied, latest, READING])
    assert not compare([prior, tied, READING])
    assert not compare([latest, READING])  # Nothing known at lock.
    assert not compare(rows, replace(lock, start="2026-01-02"))
    assert not compare(rows, replace(lock, sec_cik="0000005678"))
    assert not compare([prior, latest, replace(latest, end="2025-04-01", saved_at="2026-03-21T00:00:00Z"), READING])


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


def _flows():
    sales = replace(READING, metric="Service revenue", amount="108", definition="Revenue on completed jobs.",
                    excerpt="Revenue totaled USD 108 million.")
    jobs = replace(READING, metric="Jobs", unit="Count", amount="1200000", definition="Completed service jobs.",
                   excerpt="Completed 1,200,000 service jobs.")
    dates = dict(start="2025-10-01", end="2025-12-31")
    return (sales, jobs, replace(sales, amount="100", excerpt="USD 100 million of revenue.", **dates),
            replace(jobs, amount="1000000", excerpt="Completed 1,000,000 jobs.", **dates))


def _balances():
    closing = replace(READING, metric="Client assets", definition="All client assets.", timing="Quarter end",
                      amount="105", excerpt="Assets of USD 105 million.")
    opening = replace(closing, start="2025-10-01", end="2025-12-31", amount="100",
                      excerpt="Assets of USD 100 million.")
    net = replace(READING, unit="USD", amount="-2500000", excerpt="Net outflow of USD 2.5 million.")
    return opening, closing, net


def test_balance_change_requires_a_comparable_opening_and_one_exact_quarter_of_net_flows():
    from decimal import Decimal
    from src.holdings_business_history import _balance_change

    opening, closing, net = _balances()
    assert _balance_change(opening, closing, net) == (100000000, 105000000, 5000000, -2500000, 7500000)
    assert _balance_change(opening, opening, net) is None
    small = replace(net, amount="5000000.000001")
    assert _balance_change(opening, closing, small)[-1] == Decimal("-0.000001")
    for correction in (dict(start="2026-01-02"), dict(unit="Percent"), dict(timing="Quarter end"),
                       dict(metric=closing.metric), dict(sec_cik="0000002222")):
        assert _balance_change(opening, closing, replace(net, **correction)) is None
    for change in (dict(definition="Retail only."), dict(end="2025-12-30"), dict(unit="USD"),
                   dict(timing="During quarter"), dict(ticker="OTHER")):
        assert _balance_change(replace(opening, **change), closing, net) is None


def _earlier_balances():
    opening, _, net = _balances()
    first = replace(opening, start="2025-07-01", end="2025-09-30", amount="97",
                    excerpt="Assets of USD 97 million.")
    flow = replace(net, start=opening.start, end=opening.end, amount="-1000000",
                   excerpt="Net outflow of USD 1 million.")
    return first, flow


def test_balance_history_stops_at_the_first_break_in_either_series():
    from src.holdings_business_history import _earlier_balances as earlier

    opening, _, net = _balances()
    first, flow = _earlier_balances()
    older = replace(first, start="2025-04-01", end="2025-06-30", amount="94")
    older_flow = replace(flow, start=first.start, end=first.end)

    def history(*rows):
        return [item.other for _, _, item in earlier(opening, net, [*rows, older, older_flow])]

    assert history(first, flow) == [4000000, 4000000]
    assert not history(first) and not history(flow)
    for change in (dict(definition="Only payments."), dict(unit="USD millions"), dict(start="2025-10-02"),
                   dict(sec_cik="0000004444"), dict(timing="Quarter end")):
        assert not history(first, replace(flow, **change))
    assert not history(replace(first, definition="Other assets."), flow)
    assert not history(first, replace(first, start="2025-07-02"), flow)


def test_balance_review_requires_explicit_net_flow_confirmation_and_rechecks_corrections(tmp_path, owner):
    tracked, profile, clock, _ = owner
    opening, closing, net = _balances()

    def save(row):
        clock[0] += timedelta(minutes=1)
        store.save_reading(tmp_path, row, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])

    first, flow = _earlier_balances()
    for row in (first, flow, opening, net, closing):
        save(row)
    app = _open(tmp_path, tracked, profile, clock[0])
    label = "I confirmed this net flow contributes to the balance change for the same business"

    def table():
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Balance change and net flow" in h.proto.body)

    _control(app.selectbox, "Compare with another measure").select(net.metric).run()
    assert not table() and any(opening.excerpt in t.value for t in app.text)
    _control(app.checkbox, label).check().run()
    assert all(x in table() for x in (opening.end, closing.end, "+$5,000,000.00", "−$2,500,000.00", "+$7,500,000.00"))
    assert any("balance rose despite net outflows" in c.value for c in app.caption)
    include = "Include earlier balances and flows for the same business"
    assert any(first.excerpt in t.value for t in app.text)
    assert not any("Consecutive balance changes" in h.proto.body for h in app.get("html"))
    _control(app.checkbox, include).check().run()
    trend, = [h.proto.body for h in app.get("html") if "Consecutive balance changes" in h.proto.body]
    assert all(v in trend for v in (first.end, opening.end, closing.end, "+$8,000,000.00",
                                   "−$3,500,000.00", "+$11,500,000.00"))
    assert any("rose despite net outflows for 2 consecutive quarters" in c.value for c in app.caption)
    _control(app.radio, "Compare changes against").set_value("Same quarter last year").run()
    assert not table() and not any(w.label == label for w in app.checkbox)
    _control(app.radio, "Compare changes against").set_value("Prior quarter").run()
    _control(app.checkbox, label).check().run()
    assert table()
    save(replace(opening, amount="110", excerpt="Opening assets corrected."))
    saved = store.load_readings(tmp_path)
    app.session_state.now = clock[0]
    app.run()
    assert not table()
    _control(app.selectbox, "Compare with another measure").select(net.metric).run()
    _control(app.checkbox, label).check().run()
    assert "−$5,000,000.00" in table() and "+$7,500,000.00" not in table()
    assert not _control(app.checkbox, include).value
    _control(app.checkbox, include).check().run()
    assert not any("rose despite net outflows for" in c.value for c in app.caption)
    assert any("Consecutive balance changes" in h.proto.body and "+$11,500,000.00" in h.proto.body
               for h in app.get("html"))
    assert store.load_readings(tmp_path) == saved and _load(tmp_path, tracked) == profile


def _margin_flows():
    sales, _, prior, _ = _flows()
    sales = replace(sales, amount="120", excerpt="USD 120 million in service revenue.")
    profit = replace(sales, metric="Service operating income", definition="Operating income from completed jobs.",
                     unit="USD", amount="21000000", excerpt="Service operating income rose to USD 21 million.")
    earlier = replace(profit, start=prior.start, end=prior.end, amount="20000000",
                      excerpt="Service operating income was USD 20 million.")
    return sales, profit, prior, earlier


def test_quarter_margin_separates_growth_from_margin_on_matching_flows_including_losses():
    from decimal import Decimal
    from src.holdings_business_history import _margin_bridge

    sales, profit, old, earlier = _margin_flows()

    def calculate(*records, annual=False):
        return _margin_bridge(records, sales.metric, annual=annual)

    result = calculate(profit, sales, earlier, old)
    assert result == calculate(sales, profit, old, earlier)
    before, after, growth, margin = result
    assert before.margin == 20 and after.margin == Decimal("17.5")
    assert growth == 4_000_000 and margin == -3_000_000
    assert growth + margin == after.profit - before.profit
    assert not calculate(sales, profit, old, earlier, annual=True)
    for wrong in (dict(amount="0"), dict(amount="-1"), dict(metric="Other"), dict(unit="USD"),
                  dict(start="2025-10-02"), dict(ticker="OTHER"), dict(sec_cik="0000002222"),
                  dict(timing="Quarter end"), dict(definition="Gross billings.")):
        assert not calculate(sales, profit, replace(old, **wrong), earlier)
    assert not calculate(sales, profit, old)
    year = dict(start="2025-01-01", end="2025-03-31")
    before, after, growth, margin = calculate(
        sales, replace(profit, amount="-6000000"), replace(old, **year), replace(earlier, amount="-10000000", **year),
        annual=True)
    assert before.margin == -10 and after.margin == -5
    assert growth == -2_000_000 and margin == 6_000_000


def test_margin_view_requires_explicit_roles_and_new_confirmation_after_a_correction(tmp_path, owner):
    tracked, profile, clock, _ = owner
    sales, profit, prior, earlier = _margin_flows()

    def save(row):
        clock[0] += timedelta(minutes=1)
        store.save_reading(tmp_path, row, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])

    for row in (earlier, prior, profit, sales):
        save(row)
    app = _open(tmp_path, tracked, profile, clock[0])
    label = "I confirmed revenue and profit cover the same business in both quarters"

    def table():
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Quarterly profit margins" in h.proto.body)

    def choose():
        _control(app.selectbox, "Compare with another measure").select(profit.metric).run()
        assert not table() and not any(c.label == label for c in app.checkbox)
        _control(app.selectbox, "Revenue measure for margin").select(sales.metric).run()
        assert not table()
        _control(app.checkbox, label).check().run()

    choose()
    assert all(s in table() for s in (prior.end, sales.end, "$120,000,000.00", "20.00%", "17.50%"))
    assert any("−2.50 pp" in c.value and "profit rose" in c.value for c in app.caption)
    assert any(all(v in t.value for v in ("+$4,000,000.00", "−$3,000,000.00", "+$1,000,000.00")) for t in app.text)
    _control(app.selectbox, "Revenue measure for margin").select(profit.metric).run()
    assert not table()
    save(replace(sales, amount="105", excerpt="Revised service revenue was USD 105 million."))
    saved = store.load_readings(tmp_path)
    app.session_state.now = clock[0]
    app.run()
    assert not table()
    choose()
    assert "17.50%" not in table() and table().count("20.00%") == 2
    assert not any("−2.50 pp" in c.value for c in app.caption)
    assert store.load_readings(tmp_path) == saved and _load(tmp_path, tracked) == profile


def test_consecutive_margin_history_stops_at_an_unmatched_baseline_or_changed_definition():
    from src.holdings_business_history import _earlier_margins

    sales, profit, old, earlier = _margin_flows()
    first = dict(start="2025-01-01", end="2025-03-31")
    fourth = dict(start="2024-10-01", end="2024-12-31")
    current = sales, profit, replace(old, **first), replace(earlier, **first)
    earlier = old, earlier, replace(old, **fourth), replace(earlier, **fourth)

    def prior(pair):
        return list(_earlier_margins(current, (pair, earlier), sales.metric, annual=True))

    assert len(prior(earlier)) == 1
    assert not prior(earlier[:3])
    assert not prior((*earlier[:2], *(replace(r, end="2024-12-30") for r in earlier[2:])))
    assert not prior(tuple(replace(r, definition="Different scope.") for r in earlier))
    assert not prior((*earlier[:2], replace(earlier[2], amount="0"), earlier[3]))


def test_margin_trend_counts_only_the_latest_consecutive_declines_and_rechecks_all_sources(tmp_path, owner):
    tracked, profile, clock, _ = owner
    sales, profit, prior, earlier = _margin_flows()

    def save(row):
        clock[0] += timedelta(minutes=1)
        store.save_reading(tmp_path, row, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])

    for start, end, revenue, income in (("2025-04-01", "2025-06-30", "80", "16000000"),
                                       ("2025-07-01", "2025-09-30", "90", "20000000")):
        save(replace(sales, start=start, end=end, amount=revenue, excerpt=f"Quarter sales of {revenue} million."))
        save(replace(profit, start=start, end=end, amount=income, excerpt=f"Quarter profit of {income}."))
    for row in (earlier, prior, profit, sales):
        save(row)
    app = _open(tmp_path, tracked, profile, clock[0])
    _control(app.selectbox, "Compare with another measure").select(profit.metric).run()

    def table():
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Consecutive quarterly margin changes" in h.proto.body)

    def confirm():
        _control(app.selectbox, "Revenue measure for margin").select(sales.metric).run()
        _control(app.checkbox, "I confirmed revenue and profit cover the same business in both quarters").check().run()
        assert not table()
        _control(app.checkbox, "Include earlier quarters with the same business scope").check().run()

    confirm()
    assert table().count("<tr>") == 4
    assert all(v in table() for v in ("+2.22 pp", "−2.22 pp", "−2.50 pp", "2025-06-30", "2026-03-31"))
    assert any("2 consecutive comparisons" in c.value and "margin fell" in c.value for c in app.caption)
    assert any("Quarter sales of 80 million." in t.value for t in app.text)
    _control(app.selectbox, "Inspect pair ending").select(1).run()
    assert not table()
    confirm()
    assert table().count("<tr>") == 3 and "2026-03-31" not in table()
    assert not any("2 consecutive comparisons" in c.value for c in app.caption)
    save(replace(sales, start="2025-07-01", end="2025-09-30", amount="90", definition="Gross service sales."))
    app.session_state.now = clock[0]
    app.run()
    assert not table()
    _control(app.selectbox, "Compare with another measure").select(profit.metric).run()
    _control(app.selectbox, "Revenue measure for margin").select(sales.metric).run()
    _control(app.checkbox, "I confirmed revenue and profit cover the same business in both quarters").check().run()
    assert not table() and not any(c.label.startswith("Include earlier quarters") for c in app.checkbox)


def test_unit_effects_match_the_two_quarters_and_keep_dollar_totals_exact():
    from decimal import Decimal
    from src.holdings_business_history import _unit_bridge

    sales, jobs, prior, old = _flows()
    result = _unit_bridge(_flows(), annual=False)
    assert result == _unit_bridge((jobs, sales, old, prior), annual=False)
    money, activity, rows, volume, per_unit, change = result
    assert (money, activity) == ("Service revenue", "Jobs")
    assert rows == [(prior.end, 1000000, 100000000, 100), (sales.end, 1200000, 108000000, 90)]
    assert (volume, per_unit, change) == (20000000, -12000000, 8000000)
    assert not _unit_bridge(_flows(), annual=True)
    assert not _unit_bridge(_flows()[:3], annual=False)
    for wrong in (dict(start="2025-10-02"), dict(definition="Including cancellations."),
                  dict(amount="0"), dict(sec_cik="0000002222"), dict(unit="Percent")):
        assert not _unit_bridge((sales, jobs, prior, replace(old, **wrong)), annual=False)
    for wrong in (dict(timing="Quarter end"), dict(unit="Percent"), dict(unit="USD")):
        assert not _unit_bridge((sales, replace(jobs, **wrong), prior, replace(old, **wrong)), annual=False)
    year = dict(start="2025-01-01", end="2025-03-31")
    flows = (replace(sales, unit="USD", amount="11"), replace(jobs, unit="Units in millions", amount="0.000004"),
             replace(prior, unit="USD", amount="10", **year),
             replace(old, unit="Units in millions", amount="0.000003", **year))
    assert _unit_bridge(flows, annual=True)[-3:] == (Decimal("3.33"), Decimal("-2.33"), 1)
    assert not _unit_bridge((flows[0], replace(flows[1], amount="-1"), *flows[2:]), annual=True)


def test_volume_to_match_earlier_dollars_uses_unrounded_averages_and_positive_flows():
    from src.holdings_business_history import _flat_dollars, _unit_bridge

    sales, jobs, prior, old = _flows()

    def compare(current, earlier="100", count="1200000"):
        pair = (replace(sales, amount=current), replace(jobs, amount=count), replace(prior, amount=earlier), old)
        return _flat_dollars(_unit_bridge(pair, annual=False))

    assert compare("108") == ("1,111,111.11", "+11.11%", "+20.00%", "+8.89 pp")
    assert compare("96") == ("1,250,000.00", "+25.00%", "+20.00%", "−5.00 pp")
    assert compare("100") == ("1,200,000.00", "+20.00%", "+20.00%", "0.00 pp")
    assert compare("120", count="900000") == ("750,000.00", "−25.00%", "−10.00%", "+15.00 pp")
    assert compare("99.999999")[-1] == "down <0.005 pp"
    assert compare("100.000001")[-1] == "up <0.005 pp"
    assert compare("10000000000", "0.000001", "1")[0] == "<0.01"
    for amount in ("-10", "0"):
        assert compare(amount) is None and compare("100", amount) is None


def test_unit_replay_requires_a_complete_baseline_strictly_before_each_forecast():
    from decimal import Decimal

    from src.holdings_business_history import _unit_replays
    from src.holdings_expectations import MatchedEstimate
    from test_holdings_expectations import ENTRY

    sales, jobs, prior, old = _flows()
    first = replace(ENTRY, start=sales.start, end=sales.end, saved_at="2026-03-05T08:00:00Z")
    second = replace(first, basis="Revenues", saved_at="2026-03-05T10:00:00Z")
    amounts = replace(prior, published="2026-02-02", saved_at="2026-02-02T10:00:00Z")
    counts = replace(old, published="2026-02-02", saved_at="2026-02-02T10:01:00Z")
    corrected = replace(counts, amount="2000000", saved_at="2026-03-05T09:00:00Z")

    def replay(before=(amounts, counts), after=(amounts, corrected), entries=(first, second), annual=False):
        figures = [MatchedEstimate(e, Decimal(10)) for e in entries]
        rows = sorted([*before, *(r for r in after if r not in before), sales, jobs], key=lambda r: r.saved_at)
        return list(_unit_replays(rows, figures, (sales, jobs, *after), annual))

    (figure, sources, bridge), = replay()
    assert figure.entry == first and sources == (amounts, counts)
    assert [p.per_unit for p in bridge.periods] == [100, 90]
    assert bridge.volume_effect == 20000000 and bridge.unit_effect == -12000000
    assert not replay(before=(amounts,))  # No earlier activity count.
    assert not replay(before=(amounts, replace(counts, amount="0")))
    assert not replay(before=(amounts, replace(counts, definition="Includes incomplete jobs.")))
    assert not replay(after=(amounts, replace(corrected, amount=counts.amount)))
    assert not replay(after=(replace(amounts, saved_at=first.saved_at), corrected))
    assert not replay(after=(amounts, replace(corrected, saved_at=first.saved_at)))
    assert not replay(before=(amounts, counts, replace(counts, amount="750000", saved_at=first.saved_at)))
    assert not replay(entries=(replace(first, sec_cik="0000002222"), replace(first, start="2026-01-02")))
    # Equal proportional revisions still alter volume attribution.
    revised = replace(amounts, amount="200", saved_at="2026-03-05T11:00:00Z")
    both = replay(after=(revised, corrected))
    assert [b[2].periods[0].per_unit for b in both] == [100, 50]
    assert both[1][1] == (amounts, corrected)
    year = dict(start="2025-01-01", end="2025-03-31")
    a, b, c = [replace(r, **year) for r in (amounts, counts, corrected)]
    assert replay((a, b), (a, c), annual=True)
    assert not replay((a, b, replace(b, end="2025-04-01")), (a, c), annual=True)


def test_per_unit_trend_rechecks_both_prior_year_windows_and_never_joins_different_series():
    from src.holdings_business_history import _preceding_unit_bridge

    sales, jobs, prior, old = _flows()
    q1 = dict(start="2025-01-01", end="2025-03-31")
    q4 = dict(start="2024-10-01", end="2024-12-31")
    current = sales, jobs, replace(prior, **q1), replace(old, **q1)
    earlier = prior, old, replace(prior, amount="99", **q4), replace(old, amount="800000", **q4)
    assert _preceding_unit_bridge(current, earlier, annual=True)
    assert not _preceding_unit_bridge(current, earlier, annual=False)
    assert not _preceding_unit_bridge(current, earlier[:3], annual=True)
    # Each comparison is valid on its own, but the two earlier-year periods are not adjacent.
    gap = (*earlier[:2], *(replace(r, end="2024-12-30") for r in earlier[2:]))
    assert not _preceding_unit_bridge(current, gap, annual=True)
    redefined = tuple(replace(r, definition="Only domestic jobs.") if r.metric == "Jobs" else r for r in earlier)
    assert not _preceding_unit_bridge(current, redefined, annual=True)


def test_unit_review_distinguishes_repeated_dilution_from_a_change_in_direction(tmp_path, owner):
    tracked, profile, clock, _ = owner
    sales, jobs, prior, old = _flows()
    q3 = dict(start="2025-07-01", end="2025-09-30")
    previous = replace(prior, amount="90", excerpt="Revenue totaled USD 90 million.", **q3)
    volume = replace(old, amount="750000", excerpt="Completed 750,000 jobs.", **q3)

    def save(row):
        clock[0] += timedelta(minutes=1)
        store.save_reading(tmp_path, row, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])

    for row in (volume, previous, old, jobs, prior, sales):
        save(row)
    app = _open(tmp_path, tracked, profile, clock[0])
    label = "Compare these measures as dollars per unit"

    def compare():
        _control(app.selectbox, "Compare with another measure").select("Jobs").run()
        _control(app.checkbox, label).check().run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Consecutive per-unit comparisons" in h.proto.body)

    table = compare()
    assert all(x in table for x in (volume.end, old.end, jobs.end, "$120.00", "$100.00", "$90.00",
                                     "+$30,000,000.00", "−$20,000,000.00"))
    assert any("Total dollars rose while dollars per unit fell in both" in c.value for c in app.caption)
    _control(app.selectbox, "Inspect pair ending").select(1).run()
    _control(app.checkbox, label).check().run()
    assert not any("Consecutive per-unit comparisons" in h.proto.body for h in app.get("html"))
    save(replace(previous, amount="60", excerpt="Revised revenue was USD 60 million."))
    app.session_state.now = clock[0]
    app.run()
    updated = compare()
    assert "$80.00" in updated and "$120.00" not in updated
    assert not any("Total dollars rose while dollars per unit fell in both" in c.value for c in app.caption)


def test_unit_bridge_renders_small_declines_and_large_effects_without_losing_precision():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from src.holdings_business_history import _show_unit_bridge

    output = []
    st = SimpleNamespace(checkbox=lambda *a, **kw: True, html=output.append, caption=output.append,
                         expander=nullcontext, link_button=lambda *a, **kw: None,
                         text=lambda value, **kw: output.append(value))
    sales, jobs, prior, old = _flows()
    q3 = dict(start="2025-07-01", end="2025-09-30")
    current = (replace(sales, amount="12"), replace(jobs, amount="12000003"),
               replace(prior, amount="11"), replace(old, amount="11000001"))
    previous = (*current[2:], replace(prior, amount="10", **q3), replace(old, amount="10000000", **q3))
    _show_unit_bridge(st, current, "test", False, previous)
    table = next(t for t in output if "Consecutive per-unit comparisons" in t)
    assert "$1.00" in table and "$0.9999999" in table and "$0.9999997" in table
    assert any("dollars per unit fell in both" in line for line in output)

    output.clear()
    huge = (sales, replace(jobs, amount="10000000000"), replace(prior, amount="1000000000000"),
            replace(old, amount="1"))
    _show_unit_bridge(st, huge, "test", False, ())
    assert any("+$9,999,999,999,000,000,000,000,000,000.00" in line for line in output)
    output.clear()
    small = (replace(sales, unit="USD", amount="-0.000001"), replace(jobs, amount="10000000000"),
             replace(prior, unit="USD", amount="0"), old)
    _show_unit_bridge(st, small, "test", False, ())
    assert any("Rounding hides" in line for line in output)
    assert any("−$1" in line and "e-16" in line for line in output)


def test_unit_review_uses_the_selected_sources_and_clears_on_correction(tmp_path, owner):
    tracked, profile, clock, _ = owner
    sales, jobs, prior, old = _flows()

    def save(row):
        clock[0] += timedelta(minutes=1)
        store.save_reading(tmp_path, row, profile_revision=profile.revision, revision=store.load_readings(tmp_path)[1])

    for reading in (old, jobs, prior, sales):
        save(reading)
    original = store.load_readings(tmp_path)
    app = _open(tmp_path, tracked, profile, clock[0])
    _control(app.selectbox, "Compare with another measure").select("Jobs").run()

    def bridge():
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Volume and dollars per unit" in h.proto.body)

    def threshold():
        return "".join(h.proto.body for h in app.get("html") if "Activity needed to match earlier dollars" in h.proto.body)

    label = "Compare these measures as dollars per unit"
    assert not bridge() and not threshold()
    _control(app.checkbox, label).check().run()
    assert all(s in bridge() for s in ("1,200,000", "$100.00", "$90.00", "Service revenue", "Jobs"))
    assert all(s in threshold() for s in ("1,111,111.11", "+11.11%", "+20.00%", "+8.89 pp"))
    assert any(all(s in t.value for s in ("+$20,000,000.00", "−$12,000,000.00", "+$8,000,000.00"))
               for t in app.text)
    assert all(any(r.excerpt in t.value for t in app.text) for r in original[0])
    assert store.load_readings(tmp_path) == original and _load(tmp_path, tracked) == profile
    _control(app.selectbox, "Inspect pair ending").select(1).run()
    assert not bridge() and not any(w.label == label for w in app.checkbox)
    _control(app.selectbox, "Inspect pair ending").select(0).run()
    _control(app.checkbox, label).check().run()
    save(replace(sales, amount="120", excerpt="Corrected revenue was USD 120 million."))
    app.session_state.now = clock[0]
    app.run()
    assert not bridge() and not threshold()
    _control(app.selectbox, "Compare with another measure").select("Jobs").run()
    assert not _control(app.checkbox, label).value
    _control(app.checkbox, label).check().run()
    assert "$90.00" not in bridge() and "$120,000,000.00" in bridge()
    assert "1,000,000.00" in threshold() and "0.00%" in threshold() and "+11.11%" not in threshold()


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
