"""Local Research form for the owner's dated USD positions."""

from datetime import date
from decimal import Decimal
from hashlib import sha256
import re

from src.company_sec_online_preview import _iso_date
from src.holdings_profile import (
    Position, PositionChange, PositionHistoryFull, load_position_profile, position_changes, positions_enabled,
    save_positions,
)
from src.personal_refresh_store import RefreshConflict


_NUMBER = re.compile(r"(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?")
_HEADER = "ticker,shares,cost_per_share_usd"
_PREVIEW = "holdings-paste-preview"


def _number(text):
    # Allow pasted thousands separators, but never round a tiny cost down to a zero basis.
    if not _NUMBER.fullmatch(text):
        raise ValueError("Enter a number")
    value = Decimal(text.replace(",", ""))
    if value and not Decimal("1e-20") <= value <= Decimal("1e20"):
        raise ValueError("Number out of range")
    stored = float(value)
    if Decimal(str(stored)) != value:
        raise ValueError("Too many significant digits")
    return stored


def _snapshot_name(history, index):
    item = history[index]
    state = "Confirmed" if item.confirmed else "Provisional"
    return f"{item.as_of} · Save {index + 1} · {state} · {len(item.positions)} holdings"


def _difference(change):
    delta = change.shares_delta
    return format(delta, "+f").removesuffix(".0") if delta else "0"


def _comparison(before, after):
    def quantity(row):
        return str(row.shares) if row else "—"

    def basis(row):
        return str(row.cost_basis) if row and row.cost_basis is not None else "—"

    rows = []
    for change in position_changes(before, after):
        old, new = change.before, change.after
        kind = ("Added" if old is None else "Removed" if new is None else
                "Shares and basis" if change.shares_delta and old.cost_basis != new.cost_basis else
                "Shares" if change.shares_delta else "Basis")
        rows.append({"Company": change.identity[0], "CIK": change.identity[1], "Change": kind,
                     "Earlier shares": quantity(old), "Later shares": quantity(new),
                     "Difference": _difference(change),
                     "Earlier cost/share ($)": basis(old), "Later cost/share ($)": basis(new)})
    return rows


def _history(st, profile, checks, today):
    history = profile.history
    if not history:
        return
    if len(history) == 1:
        st.caption("One position sheet saved. Future saves keep this version for comparison.")
        return
    with st.expander(f"Position history · {len(history)} saves", expanded=True):
        st.caption("Compare saved quantities and USD costs. Differences can include corrections or splits. "
                   "These records do not establish trades or realized gains. A dash means absent or unknown.")
        key = "holdings-history:" + profile.revision
        later = st.selectbox("Later save", range(len(history) - 1, 0, -1),
                             format_func=lambda i: _snapshot_name(history, i), key=key + ":later")
        earlier = st.selectbox("Earlier save", range(later - 1, -1, -1),
                               format_func=lambda i: _snapshot_name(history, i), key=f"{key}:{later}:earlier")
        before, after = history[earlier], history[later]
        if before.as_of == after.as_of:
            st.caption("These versions have the same effective date.")
        changes = _comparison(before, after)
        if changes:
            st.dataframe(changes, hide_index=True, width="stretch")
        else:
            st.caption("Quantities and cost bases match across these saves.")
        if checks is not None:
            from src.holdings_value_change import render_value_change
            render_value_change(st, before, after, checks, today=today)


def _paste_amount(text):
    if len(text) > 32 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError
    return _number(text)


def _paste_rows(text, tracked, profile):
    """Only the manual three-column template. Never interpret quotes, formulae or account exports."""
    if profile.unmatched or not text or len(text) > 2048 or not text.isascii():
        raise ValueError("Use the three-column template for your tracked companies.")
    lines = text.replace("\r\n", "\n").removesuffix("\n").split("\n")
    delimiter = "\t" if "\t" in lines[0] else ","
    if lines[0] != _HEADER.replace(",", delimiter) or not 1 <= len(lines) - 1 <= len(tracked):
        raise ValueError("Include the exact header and one row per company you want to update.")
    issuers = {issuer.ticker: issuer.sec_cik for issuer in tracked}
    existing = {row.identity: row for row in profile.positions}
    updates = {}
    for number, line in enumerate(lines[1:], 2):
        cells = [part.strip(" ") for part in line.split(delimiter)]
        if len(cells) != 3 or cells[0] not in issuers:
            raise ValueError(f"Row {number} needs exactly three columns and a tracked ticker.")
        ticker, shares, cost = cells
        key = ticker, issuers[ticker]
        if key in updates:
            raise ValueError(f"Row {number} repeats a ticker.")
        try:
            updates[key] = Position(*key, _paste_amount(shares), None if cost == "unknown" else _paste_amount(cost))
        except ValueError:
            raise ValueError(f"Row {number} needs positive shares and a nonnegative USD cost or unknown.") from None
    combined = existing | updates
    return tuple(combined.values()), _preview_rows(tracked, existing, combined, updates)


def _preview_rows(tracked, existing, proposed, updates=None):
    """Show every pasted or retained row for paste, and just the changes for individual edits."""
    preview = []
    identities = [(issuer.ticker, issuer.sec_cik) for issuer in tracked]
    # Include any previously saved companies explicitly removed during reconciliation.
    identities.extend(key for key in existing if key not in identities)
    for key in identities:
        old, new = existing.get(key), proposed.get(key)
        if updates is None and new == old:
            continue
        change = ("Removed" if old and new is None else "Watchlist only" if new is None else
                  "Retained" if updates is not None and key not in updates else
                  "Added" if old is None else "Unchanged" if old == new else "Updated")
        if old and new and old.cost_basis is not None and new.cost_basis is None:
            change = "Cost cleared" if old.shares == new.shares else "Shares updated, cost cleared"
        preview.append({"Ticker": key[0], "CIK": key[1], "Change": change,
                        "Saved shares": str(old.shares) if old else "—",
                        "New shares": str(new.shares) if new else "—",
                        "Difference": _difference(PositionChange(key, old, new)) if old or new else "—",
                        "Saved cost/share ($)": _cost_label(old), "New cost/share ($)": _cost_label(new)})
    return preview


def _cost_label(row):
    if row is None:
        return "—"
    return "Unknown" if row.cost_basis is None else str(row.cost_basis)


def _review_splits(st, profile, checks, as_of, draft, *, mode):
    """Advancing a sheet date also re-dates rows left untouched by the edit."""
    if not profile.as_of or not as_of:
        return True
    saved = {row.identity: row for row in profile.positions}
    affected = []
    for identity, shares, cost in draft:
        if identity not in saved:
            continue
        check = (checks or {}).get(identity) or {}
        split = _iso_date(check.get("last_split") or check.get("split_review_date"))
        if split and profile.as_of < split.isoformat():
            if split > as_of:
                st.caption(f"{identity[0]} · Shares dated before the {split} split remain excluded from valuation.")
            else:
                affected.append((identity, split, shares, cost))
    if not affected:
        return True
    st.warning("Review the split before saving. The new date applies to every retained holding. "
               "No shares or costs were adjusted automatically.")
    token = sha256(repr((mode, profile.revision, as_of, draft, affected)).encode()).hexdigest()
    reviewed = True
    for identity, split, shares, cost in affected:
        ticker, cik = identity
        prior = saved[identity]
        st.text(f"{ticker} · CIK {cik} · Split on {split}\n"
                f"Saved {profile.as_of} · {prior.shares} shares · USD cost/share {_cost_label(prior)}\n"
                f"Proposed {as_of} · {shares} shares · USD cost/share {cost or 'Unknown'}")
        if not st.checkbox(f"I checked {ticker} shares and cost per share after the split",
                           key=f"holdings-split:{token}:{cik}"):
            reviewed = False
    return reviewed


def _position_date(st, profile):
    # Position storage uses the Mac's calendar day. Market freshness uses UTC.
    today = date.today()
    saved = date.fromisoformat(profile.as_of) if profile.as_of else None
    earliest = saved or date(1900, 1, 1)
    if saved and not profile.confirmed:
        st.caption(f"Provisional positions from {saved} · Check the quantities and costs before confirming.")
    as_of = st.date_input("Positions as of", key=f"holdings:{profile.revision}:date", format="YYYY-MM-DD",
                          value=saved if saved and not profile.confirmed else today,
                          min_value=earliest, max_value=today)
    if not as_of or not earliest <= as_of <= today:
        st.error("Choose a valid position date.")
        return None
    if as_of == saved:
        st.caption(f"Correction for {as_of} · Performance uses the final save on this date. "
                   "Earlier versions stay in Position history.")
    elif saved:
        st.caption(f"Update for {as_of} · This date applies to all holdings. "
                   f"Choose {saved} to correct the previous sheet instead.")
    return as_of


def _paste_form(st, tracked, profile, checks, as_of):
    prefix = f"holdings-paste:{profile.revision}"
    st.caption("Paste only manually prepared rows. Use the exact header with commas or tabs, uppercase tracked "
               "tickers and plain decimals without thousands separators. Enter unknown to clear a cost explicitly. "
               "Omitted holdings keep their shares and cost. Use individual fields for removals.")
    st.code(_HEADER, language=None)
    text = st.text_area("Position rows", key=prefix + ":rows")
    if as_of is None:
        st.session_state.pop(_PREVIEW, None)
        return None
    token = sha256(f"{prefix}:{as_of}:{text}".encode()).hexdigest()
    if st.session_state.get(_PREVIEW) != token:
        st.session_state.pop(_PREVIEW, None)
    if not st.button("Preview positions", key=prefix + ":preview") and _PREVIEW not in st.session_state:
        return None
    try:
        rows, preview = _paste_rows(text, tracked, profile)
    except ValueError as error:
        st.error(str(error))
        return None
    st.session_state[_PREVIEW] = token
    st.markdown(f"**Review all {len(rows)} holdings for {as_of}**")
    st.dataframe(preview, hide_index=True, width="stretch")
    st.caption("Saving confirms every holding shown, including provisional and retained rows. "
               "Unknown costs prevent a complete unrealized gain or loss calculation.")
    draft = [(row.identity, str(row.shares), _cost_label(row)) for row in rows]
    reviewed = _review_splits(st, profile, checks, as_of, draft, mode="paste")
    if st.button("Confirm all holdings and save", key=prefix + ":save:" + token, type="primary",
                 disabled=not reviewed) and reviewed:
        st.session_state.pop(_PREVIEW, None)
        return rows, as_of.isoformat(), False
    return None


def _field_rows(inputs):
    rows = []
    for issuer, quantity, cost in inputs:
        try:
            rows.append(Position(issuer.ticker, issuer.sec_cik, _number(quantity), _number(cost) if cost else None))
        except ValueError:
            raise ValueError(
                f"Check {issuer.ticker}. Enter positive shares and a nonnegative cost per share, "
                "or leave the cost blank. Avoid excess precision. Select Remove to clear a saved holding."
            ) from None
    return rows


def _form(st, tracked, profile, checks, as_of):
    previous = {row.identity: row for row in profile.positions + profile.unmatched}
    prefix = f"holdings:{profile.revision}"
    inputs = []
    st.caption("Enter positive shares, including fractions. Leave shares blank for watchlist-only companies. "
               "Leave unknown costs blank. A zero means the shares cost $0.")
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
    if as_of is None:
        return None
    draft = [((issuer.ticker, issuer.sec_cik), qty, cost) for issuer, qty, cost in inputs]
    reviewed = _review_splits(st, profile, checks, as_of, draft, mode="fields")
    try:
        rows = _field_rows(inputs)
    except ValueError as error:
        rows = None
        message = str(error)
    if rows is not None and (not profile.unmatched or remove):
        proposed = {row.identity: row for row in rows}
        if proposed != previous:
            st.markdown(f"**Review changes for {as_of}**")
            st.dataframe(_preview_rows(tracked, previous, proposed), hide_index=True, width="stretch")
    if not st.button("Confirm and save positions", type="primary", key=f"{prefix}:save"):
        return None
    if not reviewed:
        st.error("Positions unchanged. Check each post-split holding above and submit again.")
        return None
    if profile.unmatched and not remove:
        st.error("Track the previous issuer again or confirm removal of unmatched positions before saving.")
        return None
    if not inputs and not previous and not remove:
        st.error("Enter shares for at least one company.")
        return None
    if rows is None:
        st.error(message)
        return None
    return rows, as_of.isoformat(), remove


def render_positions_editor(st, tracked, *, profile_key, project_root, checks=None, today=None):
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
        st.success(f"Positions saved on this Mac for {profile.as_of}.")
    _history(st, profile, None if profile.unmatched else checks, today or date.today())
    with st.expander("Edit positions" if profile.as_of else "Set up positions",
                     expanded=bool(profile.unmatched or not profile.positions or not profile.confirmed),
                     key="holdings-editor"):
        as_of = _position_date(st, profile)
        paste = not profile.unmatched and st.toggle("Paste position rows", key="holdings-paste-mode:" + profile.revision)
        if not paste:
            st.session_state.pop(_PREVIEW, None)
        draft = (_paste_form if paste else _form)(st, tracked, profile, checks, as_of)
        if draft is None:
            return profile
        rows, as_of, remove = draft
        stored = st.session_state.get(f"personal-sec-filings:{profile_key}")
        reviewed_cache = None
        if stored and stored[0] == tuple((i.ticker, i.sec_cik) for i in tracked) and stored[2]:
            reviewed_cache = stored[2][1]
        try:
            updated = save_positions(profile_key, tracked, rows, project_root=project_root,
                                     as_of=as_of, revision=profile.revision, remove_unmatched=remove,
                                     reviewed_cache=reviewed_cache)
        except RefreshConflict:
            st.warning("Positions unchanged. Monitor checks changed during the save. "
                       "Reopen Setup and review any new splits before saving again.")
            return None
        except PositionHistoryFull:
            st.warning("Position history is full. No records were removed. Preserve a private backup before continuing.")
            return None
        except (OSError, ValueError):
            st.warning("Could not verify the save. Reopen Monitor to check the latest positions.")
            return None
        st.session_state["holdings-saved"] = updated.revision
        st.rerun()
