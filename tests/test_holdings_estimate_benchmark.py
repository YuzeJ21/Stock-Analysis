"""Locked quarterly forecast, original annual path and a later revision with the answer in view."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from src import holdings_daily_repeat as daily, holdings_estimate_benchmark as benchmark
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_expectations import Expectation
from src.holdings_repeat_evidence import matched_sales
from test_holdings_business_review import _table
from test_holdings_daily_repeat import KEY, _setup, portfolio as portfolio, sales_pair as sales_pair, pair as pair
from test_holdings_review_ui import _open, _section


def _sample(tmp_path, portfolio, monkeypatch, sales_pair):
    profile, history, context, entries, cutoffs = _setup(tmp_path, portfolio, monkeypatch, sales_pair)
    # This panel lists each stored statement by its snapshot ID.
    history[KEY] = history[KEY][:1]
    entries[0] = replace(entries[0], usd="32")
    entry = entries[0]
    original, _ = daily.verified_dcf(KEY, (), context, {}, profile.revision,
                                     saved_through=_utc_timestamp(entry.saved_at))
    cutoffs.clear()
    terms = dict(original.model["assumptions"], growth_path=[.04])
    current = replace(original, model=dict(original.model, assumptions=terms), saved="2026-08-04T12:00:00Z")

    def get_model(*args, saved_through=None):
        if saved_through is None:
            return current, ""
        return daily.verified_dcf(*args, saved_through=saved_through)

    monkeypatch.setattr(benchmark, "verified_dcf", get_model)
    return history, context, entries, original, current, cutoffs


def test_exact_scores_exclude_unavailable_model_issuer_and_changed_basis(tmp_path, portfolio, monkeypatch, sales_pair):
    history, context, entries, original, current, _ = _sample(tmp_path, portfolio, monkeypatch, sales_pair)
    year = benchmark._interim(original, KEY, history[KEY], context)
    _, pace = matched_sales(context, history, {KEY: year}, {KEY[0]: original})[KEY]
    entry = entries[0]

    def score(lock=entry, model=original, later=current, pair=pace.pairs[-1]):
        return benchmark.score(lock, model, year.reports[-1], pair, later, context["now"])

    row = score()
    assert row.advantage == Fraction(32, 15) and row.winner(row.original) == "My estimate"
    assert row.winner(row.revised) == "Model mix"
    tied = score(Expectation(*KEY, entry.start, entry.end, entry.basis, "29.36", entry.saved_at))
    assert tied.winner(tied.original) == "Tied" and tied.advantage == 0
    assert not score(model=replace(original, saved=entry.saved_at))
    assert not score(lock=replace(entry, sec_cik="0000008888"))
    assert not score(pair=replace(pace.pairs[-1], previous=Decimal(0)))
    assert score(later=replace(current, filing=dict(current.filing, accession="changed"))).revised is None
    assert score(later=original).revised is None


def test_valuation_opens_independent_benchmark_with_stale_prices_and_no_credit_for_later_model(
        tmp_path, portfolio, monkeypatch, sales_pair):
    _, context, entries, _, _, cutoffs = _sample(tmp_path, portfolio, monkeypatch, sales_pair)
    entry = entries[0]
    entries.append(replace(entry, start="2026-10-01", end="2026-12-31", saved_at="2026-11-03T12:00:00Z"))
    app = _open(tmp_path)
    _section(app, "Valuation")
    assert not _table(app, benchmark.TITLE)
    app.checkbox(key="hp-sales-benchmark").check().run()
    assert cutoffs[-1] == _utc_timestamp(entry.saved_at)-timedelta(microseconds=1)
    rows = _table(app, "Sales forecast comparison by holding")
    assert rows[0] == ["FICT", "1", "1", "0", "0", "1", "1"]
    assert len(rows) == 4 and all(r[1] == "0" for r in rows[1:])
    assert _table(app, benchmark.TITLE)[0][1:] == ["$31.00", "$32.00", "$32.64", "My estimate",
                                                 "+2.13 pp", "Model mix"]
    assert any("at or after the filing" in c.value for c in app.caption)
    context["checks"][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, benchmark.TITLE) and _table(app, "Sales forecast comparison by holding")[0][-1] == "2"
