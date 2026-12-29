"""Hypothetical common equity under the same operating-asset stress. No traded price inference."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
import re

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_scenarios import scenario_weight


@dataclass(frozen=True)
class Capital:
    assets: str
    claims: str
    shares: str
    basis: str

    def __post_init__(self):
        if (not all(isinstance(x, str) and re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", x)
                    for x in (self.assets, self.claims))
                or not isinstance(self.shares, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", self.shares)
                or not isinstance(self.basis, str) or not self.basis.strip() or len(self.basis) > 240
                or not self.basis.isprintable()):
            raise ValueError("Enter full nonnegative USD, positive whole company shares and a basis for the inputs.")

    @property
    def net(self):
        return Decimal(self.claims) - Decimal(self.assets)


@dataclass(frozen=True)
class Bridge:
    capital: Capital
    original: Decimal
    ending: Decimal

    @property
    def drop(self):
        if self.original > 0 and self.ending > 0:
            return 100 * (self.original-self.ending) / self.original

    def flag(self, limit):
        if self.original <= 0:
            return "No starting residual"
        if self.ending <= 0:
            return "Residual exhausted"
        return "Flagged" if (self.original-self.ending)*100 >= self.original*Decimal(str(limit)) else "Below threshold"

    def per_share(self, value):
        return value / Decimal(self.capital.shares) if value > 0 else None


def bridge(scenario, capital):
    with localcontext() as ctx:
        ctx.prec = 64
        initial, end = Decimal(str(scenario.original)), Decimal(str(scenario.ending))
        if not (initial.is_finite() and end.is_finite() and initial > 0 and end > 0):
            raise ValueError("Check the two enterprise values.")
        return Bridge(capital, initial-capital.net, end-capital.net)


def _input(st, name, case, token, *, saved=()):
    with st.expander(f"{name} · Enter a hypothetical capital structure"):
        revenue = case.annual.facts["revenue"].value
        st.text(f"Model saved {case.saved} · Annual revenue {view.money(revenue)}", width="stretch")
        st.link_button(f"{name} · Check annual filing {case.filing['period_end']}", case.filing["source_url"],
                       key=token+"-source")
        if saved:
            choices = {r.saved_at: r.capital for r in reversed(saved)}
            selected = st.selectbox(f"{name} · Recall a version on this model", list(choices), index=None,
                                    key=token+"-recall", placeholder="Enter assumptions below")
            if selected in choices:
                stored = choices[selected]
                st.text(f"Saved {selected} · {stored.basis}\nExtra assets {view.money(Decimal(stored.assets))} · "
                        f"Claims {view.money(Decimal(stored.claims))} · {stored.shares} common shares", width="stretch")
                return stored
        a, b = st.columns(2)
        assets = a.text_input(f"{name} · Excess cash and other nonoperating assets (USD)", key=token+"-assets",
                              max_chars=19)
        claims = b.text_input(f"{name} · Debt and other claims ahead of common equity (USD)", key=token+"-claims",
                              max_chars=19)
        shares = st.text_input(f"{name} · Assumed common shares outstanding", key=token+"-shares", max_chars=16)
        basis = st.text_input(f"{name} · Assumption date and basis for claims and shares", key=token+"-basis",
                              max_chars=240)
        fields = (assets.strip(), claims.strip(), shares.strip(), basis.strip())
        if not all(fields):
            if any(fields):
                st.caption("Complete all four assumptions. Enter zero explicitly where appropriate.")
            return None
        try:
            return Capital(*fields)
        except ValueError as exc:
            st.warning(str(exc))


def _exposure(st, basket, results, measured, decline):
    values = stock_values(basket["positions"])
    rows = []
    for name, b in measured.items():
        ev = results[name].drop >= decline
        flag = b.flag(decline)
        if flag in ("No starting residual", "Residual exhausted"):
            label = flag
        else:
            eq = flag == "Flagged"
            label = "Both" if eq and ev else "Equity only" if eq else "Enterprise only" if ev else "Neither"
        rows.append((name, label))
    categories = ("Both", "Equity only", "Enterprise only", "Neither", "Residual exhausted", "No starting residual")
    groups = [(label, [n for n, bucket in rows if bucket == label]) for label in categories]
    groups.append(("Unmeasured", sorted(values.keys()-measured.keys())))
    listing = [(label, ", ".join(names), scenario_weight(stock_exposure(values, names)[1]))
               for label, names in groups if names]
    st.html(view._wrap(view._table("Does the capital structure change the flag?",
                                  ("At the same decline threshold", "Holdings", "Stock weight"), listing)))
    st.caption(f"All stock positions at {basket['as_of']} closes form the denominator. Prices supply weights only. "
               "These figures measure exposure to assumptions, not expected portfolio losses.")


def render(st, cases, results, basket, decline, token, *, root=None, profile=None, context=None,
           versions=None, rates=None):
    if not st.checkbox("How does financing stress reach common equity?", key=token+"-equity"):
        return
    st.caption("Owner assumptions in full USD and full company shares. Include only assets outside "
               "the operating cash flows. Include debt on the WACC basis, preferred and minority claims as applicable. "
               "Use one common share basis without double counting dilution. Do not enter your own holding quantity "
               "or a period-average EPS denominator. No market price comparison or share-class target is implied.")
    history, revision = (), None
    can_save = bool(root and profile and context)
    if can_save:
        from src import holdings_capital_history as store
        from src.holdings_hypothesis_ui import _monitor_revision
        try:
            history, revision = store.history(root)
        except (ValueError, OSError, RecursionError):
            can_save = False
            st.warning("Private capital history unavailable. Calculations remain temporary.")
    if can_save:
        st.caption("Only Save retains the initial capital assumptions and basis on this Mac. Rate shocks and "
                   "revised financing cases remain temporary. Recall requires the same verified model and 10-K.")
        if history and versions and rates:
            from src.holdings_equity_changes import render as explain
            explain(st, history, cases, versions, context, profile, *rates, token)
            if basket:
                from src.holdings_capital_exposure import render as exposure_changes
                exposure_changes(st, history, cases, versions, context, profile, basket, *rates, decline, token)
    measured, rows = {}, []
    for name, s in results.items():
        case = cases[name]
        saved = ()
        if can_save:
            key = next(p.identity for p in profile.positions if p.ticker == name)
            saved = tuple(r for r in history if r.matches(key, case))
            if not saved and any(r.identity == key for r in history):
                st.caption(f"{name} · Earlier assumptions belong to another model. Check the basis again.")
        prefix = _scope(token, name, case.snapshot_sha256, "structure")
        capital = _input(st, name, case, prefix, saved=saved)
        if not capital:
            continue
        if can_save and not any(r.capital == capital for r in saved):
            monitor = _monitor_revision(st)
            if st.button(f"{name} · Save initial capital assumptions", key=_scope(prefix, capital, monitor, revision)):
                try:
                    store.save(root, key, capital, case, context, st.session_state, profile.revision, monitor, revision)
                    st.rerun()
                except (OSError, ValueError, RecursionError):
                    st.warning("Capital assumptions were not confirmed. Recheck the model, filings and saved versions.")
        elif saved:
            st.caption(f"{name} · Matches a version saved on this model.")
        b = measured[name] = bridge(s, capital)
        rows.append((name, view.money(capital.net), view.money(b.original), view.money(b.ending),
                     view.money(b.per_share(b.original)), view.money(b.per_share(b.ending)),
                     view.pct(s.drop, signed=False), view.pct(b.drop, signed=False), b.flag(decline)))
    if not rows:
        st.caption("Enterprise values remain available above. Missing assumptions are never treated as zero.")
        return
    fields = ("Company", "Net claims", "Base residual", "Stressed residual", "Base per share", "Stressed per share",
              "EV decline", "Equity decline", "Equity flag")
    st.html(view._wrap(view._table("From enterprise value to assumed common equity", fields, rows)))
    st.caption(f"Subtract claims net of extra assets from each enterprise value. Divide a positive residual by "
               f"assumed common shares. Both flags use a decline of at least {decline:g}% before rounding. "
               "Nonpositive residuals are funding shortfalls or zero, with per-share values and declines withheld. "
               "Claims, extra assets and share count stay fixed across the stress.")
    if basket:
        _exposure(st, basket, results, measured, decline)
    else:
        st.caption("Stock weights withheld until all holdings have comparable closing prices.")
    if st.checkbox("Could operating performance offset a change in share count?", key=token+"-capital-change"):
        from src.holdings_equity_recovery import render_recovery
        render_recovery(st, cases, results, measured, basket, token)
    return measured
