"""Separate market prices, recorded share changes and the owner's changing view of a dependency."""
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import analyze_holdings, opening_paths
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_drivers import reviewed_business_groups
from src.holdings_risk import _values_at
from src.holdings_scenarios import _hold, scenario_rate, scenario_weight
from src.holdings_sessions import close_time
from src.holdings_value_change import confirmed_opening


def _effects(baskets, before, after):
    """Apply membership last, so removing a position and its link never removes its weight twice."""
    with localcontext() as ctx:
        ctx.prec = 128
        start, priced, counted = (stock_exposure(values, before & values.keys())[1] for values in baskets)
        end = stock_exposure(baskets[-1], after)[1]
        return start, priced, counted, end


def _weights(st, baskets, earlier, later):
    old, new = ({link.ticker: link for link in group.links} for group in (earlier, later))
    opening, priced, counted, closing = _effects(baskets, set(old), set(new))
    with localcontext() as ctx:
        ctx.prec = 128
        table = [("Earlier prices, quantities and links", scenario_weight(opening), "—")]
        for label, prior, current in (("Update prices", opening, priced), ("Use latest quantities", priced, counted),
                                      ("Use later links", counted, closing)):
            table.append((label, scenario_weight(current), scenario_rate(current-prior, " pp")))
        table.append(("Total change", "—", scenario_rate(closing-opening, " pp")))
        st.html(view._wrap(view._table("Why the dependency weight changed",
                                      ("Step", "Share of all stocks", "Effect"), table)))
        detail = []
        for name in sorted(old.keys() | new.keys()):
            if name not in new:
                state = "Removed from link" if name in baskets[-1] else "Left holdings"
            elif name not in old:
                state = "Added to link" if name in baskets[0] else "New holding and link"
            elif (old[name].role, old[name].test) != (new[name].role, new[name].test):
                state = "Role or test changed"
            else:
                state = "Retained"
            weight = stock_exposure(baskets[-1], (name,))[1] if name in baskets[-1] else Decimal(0)
            effect = weight * (int(name in new)-int(name in old))
            detail.append((name, state, scenario_weight(weight), scenario_rate(effect, " pp")))
        st.html(view._wrap(view._table("Companies behind the change in links",
                                      ("Company", "Membership", "Latest weight", "Link effect"), detail)))
    st.caption("Price effects keep opening quantities. Quantity effects include departures and changes to the "
               "stock total. Link effects use latest quantities, so a departed company adds no second effect. "
               "A role change alone does not change a weight. These steps depend on their order.")


def compare_membership(st, profile, root, checks, now, summaries, choices, rows, revision):
    token = _scope("dependency-history", profile.revision, revision)
    if not st.checkbox("Explain a change in who shares a dependency", key=token):
        return
    ending = {r.saved_at: r for r in choices if any(
        old.question == r.question and _utc_timestamp(old.saved_at) < _utc_timestamp(r.saved_at) for old in rows)}
    if not ending:
        st.caption("This needs two saved descriptions of the same business question and current disclosures.")
        return
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(reason)
        return
    period = st.selectbox("Closes to compare", ("21", "5", "1"), format_func=lambda n: f"Last {n} trading "
                          + ("session" if n == "1" else "sessions"), key=token+"-period")
    horizon = result["horizons"][period]
    opening = confirmed_opening(profile.history, result, period)
    if horizon["reason"] or not opening:
        st.caption("Check confirmed sheets and common closes at both ends of this window.")
        return
    paths, issue = opening_paths(opening, result, period, checks, today=now.date())
    if issue:
        st.caption(issue)
        return
    from src.holdings_hypothesis_ui import _description, _show_links

    def select(label, options):
        pick = st.selectbox(label, tuple(options), index=None, key=_scope(token, label, tuple(options)),
                            format_func=lambda stamp: f"{options[stamp].event} · {_description(options[stamp])}")
        return options.get(pick)

    after = select("Later description with current disclosures", ending)
    if not after:
        return
    opening_ids = {p.identity for p in opening.positions}
    earlier = {r.saved_at: r for r in reversed(rows) if r.question == after.question
               and _utc_timestamp(r.saved_at) < _utc_timestamp(after.saved_at) and opening_ids.issuperset(r.group[2])}
    if not earlier:
        st.caption("No earlier description matches the companies on the opening sheet.")
        return
    before = select("Earlier description to compare", earlier)
    if not before:
        return
    start, end = horizon["start"], horizon["end"]
    st.text(f"{after.question}\nEarlier owner record · {before.saved_at}", width="stretch")
    _show_links(st, before)
    st.caption(f"Opening sheet · {opening.as_of} · Latest sheet · {profile.as_of}. "
               "Earlier roles and tests are historical notes. Only the later disclosures are verified here.")
    for label, record, day in (("Earlier", before, start), ("Later", after, end)):
        timing = ("Saved by the close" if _utc_timestamp(record.saved_at) <= close_time(_iso_date(day)) else
                  "Retrospective scenario · Saved after the close")
        st.caption(f"{label} description · {day} · {timing}")
    baskets = (_values_at(paths, 0), _values_at(paths, -1), stock_values(result["positions"]))
    receipt = _scope(token, before, after, start, end, baskets)
    if not st.checkbox("I consider these descriptions the same underlying dependency", key=receipt+"-same"):
        return
    chosen = reviewed_business_groups(st, root, profile, summaries, tuple(p.identity for p in profile.positions), now,
                                      prefix=receipt, inputs=(before, after, baskets), exact=after,
                                      explanation="Review the later links against current disclosures. This comparison "
                                      "cannot establish historical knowledge, causation or losses.")
    if chosen == (after,):
        _weights(st, baskets, before, after)
