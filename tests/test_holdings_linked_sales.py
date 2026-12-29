"""Post-save quarterly evidence for overlapping, owner-reviewed business links."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_hypothesis_store as hypotheses
from src.holdings_drivers import _displayed_evidence
from src.holdings_linked_sales import TITLE, signal
from src.holdings_profile import Position, PositionProfile
from src.holdings_repeat_evidence import matched_sales
from src.holdings_repeat_links import boundary
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_linked_shortfalls import _idea
from test_holdings_repeat_links import _panel
from test_holdings_sales_pace import _example, KEY


def _data():
    progress, issuer, source, inventory, now = _example(target="600")
    annual = SimpleNamespace(start=progress.base_start, facts={"revenue": SimpleNamespace(value=400)})
    case = SimpleNamespace(saved=progress.saved, annual=annual, filing=progress.filing, inventory=inventory,
                           inputs=dict(fcf_margin=.12, wacc=.1, terminal_growth=.03), snapshot_sha256="a"*64,
                           model=dict(assumptions=dict(growth_path=[.5]), enterprise_value=500))
    result = SimpleNamespace(original=Decimal(500), temporary=Decimal(496), persistent=Decimal(390),
                             revised=Decimal(460))
    context = dict(issuers={KEY: issuer}, now=now)
    matches = matched_sales(context, {KEY: (source,)}, {KEY: progress.year}, {KEY[0]: case})
    return case, result, matches, now


def test_sales_require_exact_issuer_dates_and_eligibility_after_each_save():
    case, result, matches, now = _data()
    start = now.replace(year=2024)
    q = matches[KEY][0].year.reports[-1]
    window = ("2025-07-01", "2025-09-30", "2024-07-01", "2024-09-30")

    def read(stamp=start, revised=460, dates=window, checked=matches):
        return signal(KEY, stamp, dates, checked, {KEY[0]: SimpleNamespace(revised=Decimal(revised))})

    ev = boundary(result, 5)
    assert read().status(ev) == "Repeat nearer"
    assert read(revised=440).status(ev) == "Tied"
    assert read(revised=400).status(ev) == "Saved nearer"
    assert read().status(None) == "Unknown"
    assert read().status(boundary(result, 25)) == "No crossing"
    assert read(dates=(*window[:2], "2024-07-02", window[-1])).check is None
    assert read(stamp=q.accepted_at).status(ev) == "Unknown"
    old, pace = matches[KEY]
    assert read(checked={KEY: (replace(old, saved=q.accepted_at.isoformat()), pace)}).check is None
    wrong = replace(pace.pairs[-1].prior, identity=(KEY[0], "0000005678"))
    changed = replace(pace, pairs=(*pace.pairs[:-1], replace(pace.pairs[-1], prior=wrong)))
    assert read(checked={KEY: (old, changed)}).check is None
    assert read(dates=("2025-01-01", "2025-03-31", "2024-01-01", "2024-03-31")).check is None


def test_joint_review_counts_overlap_once_requires_later_link_and_expires_on_replaced_receipt(tmp_path, monkeypatch):
    case, result, matches, now = _data()
    positions = (Position(*KEY, 1), Position("LEFT", "0000001511", 1), Position("RIGHT", "0000001512", 1),
                 Position("UNLINKED", "0000001513", 1))
    profile = PositionProfile(positions, "2026-10-29", True, (), "test")
    summaries = {p.identity: _summary("Capital spending grew.") for p in positions}
    evidence = _displayed_evidence("Infrastructure spending across holdings", summaries, summaries)
    progress, pace = matches[KEY]
    latest = progress.year.reports[-1].accepted_at
    links = (_idea(positions[:2], latest-timedelta(days=1), evidence), _idea(positions[:3:2], latest, evidence))
    monkeypatch.setattr(hypotheses, "load_hypotheses", lambda _: (links, "test"))
    values = {p.ticker: Decimal(v) for p, v in zip(positions, [40, 20, 10, 30], strict=True)}
    data = dict(profile=profile, root=tmp_path, summaries=summaries, now=now, cases={KEY[0]: case},
                results={KEY[0]: result}, outcomes={KEY[0]: SimpleNamespace(saved="2024-03-01T12:00:00Z")},
                values=values, day="2026-10-30", limit=5., matches=matches)
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = data
    app.run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in links]).run()
    consent = "I reviewed the business links and current disclosures"
    _widget(app.checkbox, consent).check().run()
    _widget(app.checkbox, "Which shared risks also show up in new sales reports?").check().run()
    rows = _table(app, TITLE)
    assert rows[0] == ["#1", "EV", "40.00%", "0.00%", "0.00%", "0.00%", "20.00%"]
    assert rows[1][-1] == "60.00%" and rows[-2][-1] == rows[-1][-1] == "70.00%"
    detail = "Quarterly sales behind the exposure"
    assert _table(app, detail)[0][5] == "Already public at save"
    _widget(app.selectbox, "Trace a linked exposure").select("#1").run()
    assert _table(app, detail)[0][2:] == ["$130.00", "$150.00", "$115.00", "Repeat", "Repeat nearer", "Unknown"]
    assert len(app.get("link_button")) == 3
    for field, value in zip(app.text_input, ("0", "50", "10", "Fictional test."), strict=True):
        field.set_value(value)
    app.run()
    assert _table(app, TITLE)[1][2] == "40.00%"
    changed = replace(pace.pairs[-1].prior, accepted_at=pace.pairs[-1].prior.accepted_at+timedelta(seconds=1))
    matches[KEY] = progress, replace(pace, pairs=(*pace.pairs[:-1], replace(pace.pairs[-1], prior=changed)))
    app.run()
    assert not app.exception and not _table(app, TITLE) and not _widget(app.checkbox, consent).value
