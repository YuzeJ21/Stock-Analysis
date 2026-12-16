"""Local Research form for the owner's dated USD positions."""

from datetime import date
from decimal import Decimal
import re

from src.holdings_profile import Position, load_position_profile, positions_enabled, save_positions


_NUMBER = re.compile(r"(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?")


def _number(text):
    # Allow pasted thousands separators, but never round a tiny cost down to a zero basis.
    if not _NUMBER.fullmatch(text):
        raise ValueError("Enter a number")
    value = Decimal(text.replace(",", ""))
    if value and not Decimal("1e-20") <= value <= Decimal("1e20"):
        raise ValueError("Number out of range")
    return float(value)


def _form(st, tracked, profile):
    previous = {row.identity: row for row in profile.positions}
    prefix = f"holdings:{profile.revision}"
    inputs = []
    with st.form(prefix, border=False, enter_to_submit=False):
        if profile.as_of and not profile.confirmed:
            st.caption(f"Provisional positions from {profile.as_of} · Check the quantities and costs before confirming.")
        st.caption("Enter positive shares, including fractions. Leave shares blank for watchlist-only companies. "
                   "Leave unknown costs blank. A zero means the shares cost $0.")
        position_date = date.fromisoformat(profile.as_of) if profile.as_of else date.today()
        as_of = st.date_input("Positions as of", key=f"{prefix}:date", format="YYYY-MM-DD",
                              value=position_date, min_value=min(date(1900, 1, 1), position_date),
                              max_value=date.today())
        for issuer in tracked:
            ticker, cik = issuer.ticker, issuer.sec_cik
            saved = previous.get((ticker, cik))
            shares, basis, action = st.columns((3, 4, 2), vertical_alignment="bottom")
            quantity = shares.text_input(f"{ticker} shares", value=str(saved.shares) if saved else "",
                                         key=f"{prefix}:{cik}:shares", max_chars=32, help=f"SEC CIK {cik}")
            cost = basis.text_input(f"{ticker} cost per share (USD)",
                                    value=str(saved.cost_basis) if saved and saved.cost_basis is not None else "",
                                    key=f"{prefix}:{cik}:cost", max_chars=32)
            if saved and action.checkbox(f"Remove {ticker}", key=f"{prefix}:{cik}:remove"):
                continue
            if saved or quantity.strip() or cost.strip():
                inputs.append((issuer, quantity.strip(), cost.strip()))
        remove = False
        if profile.unmatched:
            names = ", ".join(f"{row.ticker} (CIK {row.sec_cik})" for row in profile.unmatched)
            st.warning(f"Saved positions outside this list · {names}. Track the same issuers again or "
                       "remove these positions to restore portfolio totals.")
            remove = st.checkbox("Remove the unmatched positions when saving", key=f"{prefix}:unmatched")
        if not st.form_submit_button("Confirm and save positions", type="primary", key=f"{prefix}:save"):
            return None
    if profile.unmatched and not remove:
        st.error("Track the previous issuer again or confirm removal of unmatched positions before saving.")
        return None
    if not inputs and not previous and not remove:
        st.error("Enter shares for at least one company.")
        return None
    if not as_of:
        st.error("Choose the date of these positions.")
        return None
    rows = []
    for issuer, quantity, cost in inputs:
        try:
            rows.append(Position(issuer.ticker, issuer.sec_cik, _number(quantity), _number(cost) if cost else None))
        except ValueError:
            st.error(f"Check {issuer.ticker}. Enter positive shares and a nonnegative cost per share, "
                     "or leave the cost blank. Select Remove to clear a saved holding.")
            return None
    return rows, as_of.isoformat(), remove


def render_positions_editor(st, tracked, *, profile_key, project_root):
    """Return the saved profile, never an unsaved draft. Unmatched rows hold aggregate analysis."""
    if not positions_enabled(profile_key):
        return None
    tracked = tuple(tracked)
    try:
        profile = load_position_profile(profile_key, tracked, project_root=project_root)
    except (OSError, ValueError):
        st.warning("Saved positions could not be verified. Reopen Monitor and check your tracked companies.")
        return None
    if not tracked and not profile.unmatched:
        return profile
    if st.session_state.pop("holdings-saved", None) == profile.revision:
        st.success("Positions saved on this Mac.")
    with st.expander("Edit positions" if profile.as_of else "Set up positions",
                     expanded=bool(profile.unmatched or not profile.positions or not profile.confirmed),
                     key="holdings-editor"):
        draft = _form(st, tracked, profile)
        if draft is None:
            return profile
        rows, as_of, remove = draft
        try:
            updated = save_positions(profile_key, tracked, rows, project_root=project_root,
                                     as_of=as_of, revision=profile.revision, remove_unmatched=remove)
        except (OSError, ValueError):
            st.warning("Could not verify the save. Reopen Monitor to check the latest positions.")
            return None
        st.session_state["holdings-saved"] = updated.revision
        st.rerun()
