"""Attribute a change in assumed common value across two dated capital and operating models."""
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_drivers import checked_annual_drivers
from src.holdings_sales_progress import compare_sales_periods
from src.holdings_valuation import valuation_row
from src.holdings_valuation_history import _replay
from src.online_research_tools import run_online_scenario


@dataclass(frozen=True)
class Effects:
    opening: Decimal
    sales: Decimal
    inputs: Decimal
    extra_assets: Decimal
    claims: Decimal
    share_count: Decimal
    closing: Decimal


def attribute(values, old, new):
    """Average sales/input orders, then average the two orders of numerator and share count."""
    with localcontext() as ctx:
        ctx.prec = 64
        start, new_sales, new_inputs, end = (Decimal(str(x)) for x in values)
        if any(not x.is_finite() or x <= 0 for x in (start, new_sales, new_inputs, end)):
            raise ValueError("Check both operating models.")
        a, b = start-old.net, end-new.net
        if min(a, b) <= 0:
            return None
        left, right = 1/Decimal(old.shares), 1/Decimal(new.shares)
        scale = (left+right)/2
        revenue = ((new_sales-start)+(end-new_inputs))/2
        return Effects(a*left, revenue*scale, (end-start-revenue)*scale,
                       (Decimal(new.assets)-Decimal(old.assets))*scale,
                       (Decimal(old.claims)-Decimal(new.claims))*scale, (a+b)*(right-left)/2, b*right)


def _pinned(record, saves):
    candidates = [s for s in saves if s["context"].get("scenario") and
                  _utc_timestamp(s["saved_at"]) == _utc_timestamp(record.model_saved)]
    if len(candidates) != 1:
        return
    row = candidates[0]
    if (row["snapshot_id"], row["snapshot_sha256"]) == (record.snapshot_id, record.snapshot_sha256):
        return row


def _previous(first, latest, before, after, saves, context, state, sheet):
    key = first.identity
    if first.period == latest.annual.end:
        prior, _ = verified_dcf(key, saves, context, state, sheet, saved_through=_utc_timestamp(first.model_saved))
        if (prior and first.matches(key, prior) and prior.filing == latest.filing
                and prior.annual.start == latest.annual.start
                and prior.annual.facts["revenue"] == latest.annual.facts["revenue"]):
            return prior
        return
    issuer, now = context["issuers"][key], context["now"]
    inv = latest.inventory
    anchor = original_period_filing(inv, first.period)
    if (not anchor or anchor["form"] != "10-K" or first.period >= latest.annual.end
            or _utc_timestamp(first.saved_at) >= _utc_timestamp(latest.filing["accepted_at"])
            or not _utc_timestamp(anchor["accepted_at"]) <= _utc_timestamp(before["observed_at"])
            <= _utc_timestamp(first.model_saved)):
        return
    earlier = valuation_row(issuer, before, profile_key="local", today=now.date(), history=saves)
    annual = earlier["annual"]
    if (not annual or annual.end != first.period or annual.accession != anchor["accession"]
            or annual.source_url != anchor["source_url"] or annual.currency != "USD" or not earlier["inputs"]):
        return
    subject = dict(latest.filing, ticker=key[0], sec_cik=key[1], filing_ref=latest.filing["source_url"])
    inspected = checked_annual_drivers(state, issuer, subject, inv, sheet, now)
    matched = compare_sales_periods(annual, latest.annual, before["context"], after["context"], inv,
                                    saves=saves, now=now, inspected=inspected)
    replay = _replay(before, earlier)
    if matched and replay:
        return replace(latest, saved=first.model_saved, filing=anchor, annual=annual, inputs=replay[0], model=replay[1],
                       snapshot_id=first.snapshot_id, snapshot_sha256=first.snapshot_sha256)


def changes(first, last, latest, saves, context, state, sheet, rise, cut):
    if (first.identity != last.identity or not last.matches(first.identity, latest)
            or _utc_timestamp(first.model_saved) > _utc_timestamp(last.model_saved)
            or _utc_timestamp(first.saved_at) >= _utc_timestamp(last.saved_at)
            or _utc_timestamp(last.saved_at) > context["now"]):
        return
    before, after = _pinned(first, saves), _pinned(last, saves)
    if not before or not after:
        return
    old = _previous(first, latest, before, after, saves, context, state, sheet)
    if not old:
        return

    def cross(case, target):
        model = run_online_scenario(target["context"], case.inputs)
        if model["status"] != "calculated":
            raise ValueError("Check the operating assumptions.")
        return replace(case, model=model)

    models = old, cross(old, after), cross(latest, before), latest
    stressed = [stress(c, rise, cut) for c in models]
    base = attribute([x.original for x in stressed], first.capital, last.capital)
    scenario = attribute([x.ending for x in stressed], first.capital, last.capital)
    return old, base, scenario


def render(st, rows, cases, history, context, profile, rise, cut, token):
    choices = {}
    for p in profile.positions:
        name = p.ticker
        entries = [r for r in rows if r.identity == p.identity]
        if len(entries) > 1 and name in cases and entries[-1].matches(p.identity, cases[name]):
            choices[name] = entries
    if not choices or not st.checkbox("Why did my saved value per assumed share change?", key=token+"-revisions"):
        return
    name = st.selectbox("Compare saved capital assumptions for", list(choices), key=_scope(token, tuple(choices)))
    entries = choices[name]
    last = entries[-1]
    prior = {r.saved_at: r for r in reversed(entries[:-1])}
    first = prior[st.selectbox("Earlier capital assumption (UTC)", list(prior), key=_scope(token, entries))]
    for label, r in (("Earlier", first), ("Latest", last)):
        st.text(f"{label} · Capital saved {r.saved_at} · Model saved {r.model_saved} · 10-K {r.period}\n"
                f"Extra assets {view.money(Decimal(r.assets))} · Claims {view.money(Decimal(r.claims))} · "
                f"{r.shares} shares · {r.basis}", width="stretch")
    scope = _scope(first, last, token)
    if not st.checkbox("Both assumptions use comparable common shares on the same split basis", key=scope):
        return
    try:
        comparison = changes(first, last, cases[name], history[first.identity], context, st.session_state,
                             profile.revision, rise, cut)
    except (ValueError, ArithmeticError, AttributeError, KeyError, TypeError, IndexError):
        comparison = None
    if not comparison:
        st.warning("Cannot reconcile the exact models under this stress. Check the saved versions, supported rates "
                   "and original 10-Ks. A new annual base needs the matching later comparative.")
        return
    old, base, scenario = comparison
    labels = ("Earlier amount", "Annual sales base", "Operating and discount assumptions", "Extra assets",
              "Claims", "Company share count", "Latest amount")

    def amounts(item):
        if item is None:
            return ["Withheld"]*len(labels)
        values = (item.opening, item.sales, item.inputs, item.extra_assets, item.claims, item.share_count, item.closing)
        return [view.money(n, signed=0 < i < 6) for i, n in enumerate(values)]

    fields = ("Per assumed share", "Saved models", f"WACC +{rise} bp · Growth −{cut} bp")
    st.html(view._wrap(view._table("What changed common value per share?", fields,
                                  list(zip(labels, amounts(base), amounts(scenario), strict=True)))))
    st.caption("The comparison uses saved capital versions, independent of unsaved entries. Both models receive "
               "the same rate shock. Annual sales and model inputs change in both orders. Each dollar effect uses "
               "the average of the two inverse share counts. Contributions sum before rounding. A nonpositive "
               "residual withholds that column. These are changes between models, not investment returns.")
    for p in dict.fromkeys((old.filing["source_url"], cases[name].filing["source_url"])):
        end = old.annual.end if p == old.filing["source_url"] else cases[name].annual.end
        st.link_button(f"{name} · Check sales for {end}", p, key=_scope(scope, p))
