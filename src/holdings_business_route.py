"""Open one action from the portfolio comparison, with the issuer and evidence bound to the click."""
from src.holdings_business_history import _scope


_ACTIVE = "hp-next-business"


def _route(company, profile, readings, target=None):
    stamp = _scope("next-check", profile.revision, company, readings is not None)
    return company.key, stamp, target or company.action()[0]


def _button(st, label, route):
    st.button(label, key=_scope("open-check", route), on_click=st.session_state.__setitem__, args=(_ACTIVE, route))


def open_check(st, root, profile, companies, context, readings, history, review_sources):
    if any(st.session_state.get(k) for k in ("hp-portfolio-focus", "hp-new-linked-test", "hp-follow-focus",
                                              "hp-investigation-saved")):
        st.session_state.pop(_ACTIVE, None)
    active = st.session_state.get(_ACTIVE)
    if not active:
        with st.container(horizontal=True):
            for c in companies.values():
                _button(st, f"Next check · {c.key[0]}", _route(c, profile, readings))
        return False
    key, stamp, target = active
    company = companies.get(key)
    st.button("Back to business overview", key="hp-business-overview", on_click=st.session_state.pop,
              args=(_ACTIVE, None))
    if (not company or _route(company, profile, readings)[1] != stamp
            or target not in (company.action()[0], "prices")):
        st.warning("The company, operating evidence or filings changed. Return to the overview to choose a fresh check.")
        return True
    from src.holdings_business_review import company_detail

    name = key[0]
    now = context["now"]
    issuers = tuple(context["issuers"].values())
    if target == "prices":
        from src.holdings_business_prices import render_business_prices
        _button(st, f"Return to {name} next check", _route(company, profile, readings))
        render_business_prices(st, companies, key, issuers, profile, root, now, checks=context["checks"],
                               inventories=context["inventories"], history=history, coverage=context["coverage"],
                               context=context, review_sources=review_sources, common=True)
        return True
    st.text(f"{name} · {company.next_check()}", width="stretch")
    if company.latest:
        _button(st, f"Test {name} against both valuations", _route(company, profile, readings, "prices"))
    if target in ("measure", "coverage"):
        company_detail(st, company, root, profile, readings, now, stamp, focused=True)
        return True
    from src.holdings_business_review import _statements
    _statements(st, company)
    if target == "investigate":
        from src.holdings_business_question import answer, parse
        from src.holdings_investigation import investigate
        pair = answer(company, parse("Revenue rose while operating margin fell YoY"),
                      context["inventories"].get(key), context["incomplete"])
        if not pair.issue:
            st.text(pair.text, width="stretch")
        else:
            st.caption(f"Check the original year-over-year comparison. {pair.issue}")
        investigate(st, companies, key, root, profile, context)
    elif target == "cash":
        from src.holdings_reinvestment import render_reinvestment
        st.caption("Compare the quarterly signal above with annual operating cash and spending below. "
                   "The annual periods differ from the quarterly test.")
        render_reinvestment(st, key, profile, context, history)
    return True
