"""Show which future results a changed directional condition would catch or miss."""
from dataclasses import replace
from decimal import localcontext

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_business_review import _company
from src.holdings_explanation_search import _RISING
from src.holdings_question_retest import baseline
from src.holdings_staggered_results import segments
from src.holdings_thesis_filings import filing_prediction


def reference(company, old, new, now):
    if old.identity != new.identity or old.test == new.test:
        return ()
    return (baseline(company, replace(new, test=old.test), now), baseline(company, new, now))


def from_context(context, old, start, end, test):
    if test == old.test:
        return ()
    key, now = old.identity, context["now"]
    new = journal.Link(*key, "Company under review", test, start, end)
    issuer = context["issuers"].get(key)
    if not issuer or key in context["incomplete"]:
        return (None, None)
    company = _company(issuer, context["snapshots"].get(key), context["inventories"].get(key),
                       context["checks"].get(key, {}), context["coverage"].get(key), (), (), now)
    return reference(company, old, new, now)


def _triggers(link, threshold, amount):
    return amount > threshold if filing_prediction(link.test)[1] in _RISING else amount < threshold


def regions(old, new, bases, pair=None):
    """Partition by strict challenge thresholds and inclusive owner ranges, retaining single-point ties."""
    before, after = bases
    if (not before or not after or (before.subject, before.basis) != (after.subject, after.basis)
            or old.identity != new.identity or (pair and pair.basis != after.basis)):
        return ()
    sales = after.subject == "revenue"
    if sales and min(before.value, after.value) < 0:
        return ()
    points = (before.value, after.value, *(pair.values if pair else ()))

    def classify(amount):
        a, b = _triggers(old, before.value, amount), _triggers(new, after.value, amount)
        result = "Both" if a and b else "Earlier only" if a else "New only" if b else "Neither"
        return result + (" · " + pair.fit(amount, amount) if pair else "")

    # The reported margin can have up to 60 significant digits.
    with localcontext() as ctx:
        ctx.prec = 120
        return segments(points, sales, classify)


def render(st, old, new, bases, token, pair=None):
    if not bases:
        return
    st.text(f"Earlier challenge · {old.test}\nNew challenge · {new.test}", width="stretch")
    for title, base in zip(("Earlier", "New"), bases, strict=True):
        if not base:
            st.caption(f"{title} challenge · No verified comparison quarter for this future period.")
            continue
        st.text(f"{title} challenge · {base.label}", width="stretch")
        st.link_button(f"{title} challenge · Check {base.report.period.end}", base.report.period.source_url,
                       key=_scope(token, title, base))
    if not all(bases):
        st.caption("No disagreement is inferred. A test can be assessed only if its comparison quarter was "
                   "already filed when the test was saved.")
        return
    spans = regions(old, new, bases, pair)
    if not spans:
        st.caption("The measures or sales definitions cannot share one amount. Review their baselines separately.")
        return
    unit = "%" if bases[1].subject == "operating margin" else "USD"
    fields = (f"Possible {bases[1].subject} ({unit})", "Which test triggers?", *(("Which range fits?",) if pair else ()))
    rows = [(r.label(), *r.fit.split(" · ")) for r in spans]
    st.html(view._wrap(view._table("What changes if I replace the challenge?", fields, rows)))
    st.caption("Both conditions use the proposed quarter. A flat result does not trigger a directional test. "
               "Square brackets include the endpoint. Parentheses exclude it. Only the new test will be saved "
               "for that period.")
    if pair and any(b.fit == "Earlier only · Alternative only" for b in spans):
        st.text("The new condition would miss a result that fits only your alternative and would have triggered "
                "the earlier test. Which evidence justifies that change?")
    elif any(r.fit.startswith("Earlier only") for r in spans):
        st.text("Which earlier warning would you be comfortable losing, and why?")
