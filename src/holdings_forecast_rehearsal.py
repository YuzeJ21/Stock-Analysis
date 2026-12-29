"""Revisit an earlier first estimate while keeping the final answer and later 10-Q out of the prompt."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_passage_review as local, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_first_estimates import _same, first_estimates
from src.holdings_profile import positions_enabled


@dataclass(frozen=True)
class Earlier:
    day: str
    line: str
    url: str


def _original(quarter, entry, inventory):
    if not quarter or entry.basis not in quarter.figures or entry.basis in quarter.conflicts:
        return False
    period = quarter.period
    anchor = original_period_filing(inventory, period.end)
    return bool(anchor and anchor["form"] == "10-Q" and anchor["accession"] == period.accession
                and anchor["source_url"] == period.source_url
                and _utc_timestamp(anchor["accepted_at"]) == quarter.accepted_at)


def inputs(issuer, snapshot, inventory, now, first, lock):
    if not inventory or not snapshot or not _same(first, lock):
        return
    saved = _utc_timestamp(lock.saved_at)
    if not _utc_timestamp(first.saved_at) < saved <= now:
        return
    outcome, _ = forecasts._direct_quarter(issuer, snapshot, inventory, now, lock.end)
    if (not _original(outcome, lock, inventory) or not outcome.matches(lock)
            or not saved < outcome.accepted_at <= now):
        return
    past = {}
    for name, prior in (
        ("Year ago", forecasts.prior_year_estimate_basis(issuer, [lock], snapshot, inventory, now)),
        ("Previous quarter", forecasts.prior_quarter_estimate_basis(issuer, lock, snapshot, inventory, now)),
    ):
        if not _original(prior, lock, inventory) or prior.accepted_at >= saved:
            continue
        p = prior.period
        amount = view.exact_usd(prior.figures[lock.basis])
        past[name] = Earlier(prior.accepted_at.isoformat(), f"{lock.basis} · {p.start} to {p.end} · "
                            f"Reported {amount}.", p.source_url)
    return (past, outcome) if past else None


def _challenge(st, passages, key):
    st.caption("Optional. Enter your own competing explanations. Only these two lines and the displayed "
               "earlier observations go to Apple’s on-device model. It can choose a question or abstain.")
    why = st.text_input("My explanation for this exercise", max_chars=240, key=key+"-why").strip()
    other = st.text_input("My alternative for this exercise", max_chars=240, key=key+"-other").strip()
    if not why or not other or why.casefold() == other.casefold():
        return
    ticket = _scope(key, why, other, passages)
    state = "hp-rehearsal-question"
    if st.button("Challenge my replay using earlier filings only", key=ticket):
        st.session_state[state] = ticket, local.select_passage(why, other, passages)
    recorded, answer = st.session_state.get(state, (None, None))
    if recorded != ticket:
        return
    if isinstance(answer, tuple) and answer[0] in passages and answer[1] in local._TESTS:
        st.text(f"Check observation {answer[0]} · " + "\n".join(local._TESTS[answer[1]]), width="stretch")
    else:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


def _reveal(st, first, lock, outcome, guess, revision, token):
    actual = outcome.figures[lock.basis]
    rows = []
    for title, point in (("Saved first", Decimal(first.usd)), ("Replay", guess), ("Replay after review", revision),
                         ("Original final", Decimal(lock.usd))):
        if point is not None:
            rows.append((title, view.exact_usd(point), view.exact_usd(actual-point, signed=True),
                         view.exact_usd(abs(actual-point))))
    st.text(f"Reported {view.exact_usd(actual)} · 10-Q accepted {outcome.accepted_at.isoformat()}", width="stretch")
    fields = ("Estimate", "Amount", "Filed less estimate", "Absolute error")
    st.html(view._wrap(view._table("Replay against the same filed result", fields, rows)))
    st.text(f"Original final lock · {lock.saved_at}\n{lock.reason or 'No saved explanation'}", width="stretch")
    if lock.alternative:
        st.text(f"Original alternative · {lock.alternative}", width="stretch")
    st.link_button(f"{first.ticker} · Check the filed amount for {lock.end}", outcome.period.source_url,
                   key=token+"-result")
    st.caption("These practice answers are retrospective. Memory can affect them. A change in error cannot "
               "establish that a question helped. The original record and accuracy history remain unchanged.")


def _amount(st, label, key, *, optional=False):
    raw = st.text_input(label, max_chars=20, key=key).strip()
    if not raw and optional:
        return None
    if not forecasts._USD.fullmatch(raw):
        if raw:
            st.caption("Enter a signed dollar amount with at most two decimal places.")
        return False
    return Decimal(raw)


def _clear(st):
    st.session_state.pop("hp-rehearsal-response", None)
    st.session_state.pop("hp-rehearsal-question", None)


def render(st, root, companies, snapshots, inventories, checks, coverage, incomplete, now, profile):
    if not positions_enabled("local") or not profile.confirmed or profile.unmatched:
        _clear(st)
        return False
    issuers = {(i.ticker, i.sec_cik): i for i in companies}
    try:
        firsts, _ = first_estimates(root)
        if not firsts:
            _clear(st)
            return False
        entries, _ = forecasts.expectations(root)
    except (ValueError, OSError, RecursionError):
        _clear(st)
        return False
    locked = {(e.ticker, e.sec_cik, e.basis, e.start, e.end): e for e in entries}
    choices = []
    for first in firsts:
        final = locked.get((first.ticker, first.sec_cik, first.basis, first.start, first.end))
        if (final and (first.ticker, first.sec_cik) in issuers and first.end < now.date().isoformat()
                and _utc_timestamp(first.saved_at) < _utc_timestamp(final.saved_at) <= now):
            choices.append((first, final))
    if not choices or not st.checkbox("Replay a past estimate with the outcome hidden",
                                      key=_scope("hp-rehearse", profile.revision)):
        _clear(st)
        return False
    st.caption("This exercise hides the original final forecast and reported result here until you reveal them. "
               "It cannot hide information you have seen elsewhere. Answers stay in this session.")
    labels = [f"{r.ticker} · {forecasts._BASES[r.basis]} · {r.end}" for r, _ in choices]
    which = st.selectbox("Quarter to reconsider", range(len(labels)), key=_scope(profile.revision, labels),
                         format_func=lambda i: labels[i])
    first, lock = choices[which]
    key = first.ticker, first.sec_cik
    inventory = None if key in incomplete else forecasts._current_inventory(
        key, inventories.get(key), now, checks=checks, coverage=coverage)
    case = inputs(issuers[key], snapshots.get(key), inventory, now, first, lock)
    if not case:
        _clear(st)
        st.caption("Need a current verified result and a comparable original 10-Q accepted before the final lock.")
        return True
    past, outcome = case
    token = _scope("rehearse", profile.revision, first, lock, past, outcome)
    st.text(f"First estimate · {first.saved_at} · {view.exact_usd(Decimal(first.usd))}\n"
            f"{first.reason or 'No saved first explanation'}\nInformation cutoff · {lock.saved_at}", width="stretch")
    passages = {}
    for code, (label, observation) in zip("AB", past.items()):
        stamp = _utc_timestamp(observation.day)
        passages[code] = stamp.date(), observation.line, ""
        first_save = _utc_timestamp(first.saved_at)
        timing = ("After first estimate" if first_save < stamp else "Before first estimate"
                  if first_save > stamp else "Same timestamp · order unknown")
        st.text(f"{code} · {label} · {timing}\n{observation.line} · Accepted {observation.day}", width="stretch")
        st.link_button(f"{code} · Earlier 10-Q", observation.url, key=token+"-"+code)

    state = "hp-rehearsal-response"
    previous, guess, revised, revealed = st.session_state.get(state, (None, None, None, False))
    if previous != token:
        _clear(st)
        amount = _amount(st, "My replay estimate in USD", token+"-initial")
        if st.button("Keep my answer before a challenge", key=token+"-keep", disabled=amount is False):
            st.session_state[state] = token, amount, None, False
            st.rerun()
    elif revealed:
        _reveal(st, first, lock, outcome, guess, revised, token)
    else:
        st.text(f"My replay estimate · {view.exact_usd(guess)}")
        _challenge(st, passages, token)
        changed = _amount(st, "Reconsidered amount in USD (optional)", token+"-changed", optional=True)
        if st.button("Reveal my original forecast and filed result", disabled=changed is False, key=token+"-reveal"):
            st.session_state[state] = token, guess, changed, True
            st.rerun()
    return True
