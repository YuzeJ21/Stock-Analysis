"""Read-only daily price comparisons in the owner's local Data Health view."""

from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re

from src.dashboard_navigation import RESEARCH_MODE
from src.observation_recency import tracked_price_symbols
from src.paths import resolve_data_profile
from src.price_export_review import MAX_EXPORT_BYTES, PriceExportReview, review_price_export
from src.saved_price_quality import check_saved_price_bars
from src.workspace_authorization import MODE_ENV, protected_workspace_mode


def render_price_export_review(st, root: Path, *, workspace_mode: str, focus: str, expanded: bool) -> None:
    if workspace_mode != RESEARCH_MODE or os.getenv(MODE_ENV) != "local" or protected_workspace_mode():
        return
    profile = resolve_data_profile(project_root=root)
    if profile.name != "local":
        return
    profile_id = sha256(os.fsencode(profile.data_dir)).hexdigest()
    _render_chooser(st, profile.data_dir, profile_id, focus, expanded)
    with st.expander("Check saved daily prices"):
        st.caption("Check daily price ranges, adjusted closes and volume on this Mac. No files will change.")
        if not st.button("Check saved prices", key=f"price-check-{profile_id}"):
            return
        try:
            with st.spinner("Checking saved prices…"):
                result = check_saved_price_bars(profile.data_dir / "prices.csv")
        except ValueError as exc:
            st.error(str(exc))
            return
        if result.flagged:
            row_label = "row needs" if result.rows == 1 else "rows need"
            company_label = "ticker" if result.tickers == 1 else "tickers"
            recent_label = "ticker" if result.latest_flagged == 1 else "tickers"
            st.caption(
                f"{result.flagged:,} of {result.rows:,} {row_label} review across {result.tickers:,} {company_label}. "
                f"The most recent row is flagged for {result.latest_flagged:,} {recent_label}."
            )
            st.dataframe(result.summary, hide_index=True, width="stretch")
            st.caption("A usable close can still have an incomplete daily record. Verify flagged dates with the source before importing changes.")
        else:
            passed = f"All {result.rows:,} rows" if result.rows > 1 else "One row"
            st.caption(f"{passed} passed the daily value checks. Check price age separately.")


def _render_chooser(st, data_dir: Path, profile_id: str, focus: str, expanded: bool) -> None:
    symbols = tracked_price_symbols(data_dir / "reports/ticker_readiness_report.csv")
    choices = [symbol for symbol in symbols if re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", symbol)]
    if not choices:
        return

    with st.expander("Preview a daily price CSV", expanded=expanded):
        st.caption("Compare one company with saved prices on this Mac. Nothing is staged or saved.")
        ticker = st.selectbox(
            "Company to compare", choices, index=choices.index(focus) if focus in choices else None,
            key=f"price-export-company-{profile_id}-{focus}",
        )
        if ticker not in choices:
            return
        scope = f"{profile_id}-{ticker}"
        upload = st.file_uploader(
            f"Daily prices for {ticker}", type=["csv"], max_upload_size=1, key=f"price-csv-{scope}",
            help="Include date, open, high, low, close and volume. Use YYYY-MM-DD or YYYYMMDD. Up to 10,000 rows.",
        )
        if upload is None:
            return
        try:
            upload.seek(0)
            raw = upload.read(MAX_EXPORT_BYTES + 1)
        except (ValueError, OSError):
            st.error("The CSV could not be read. Choose the file again.")
            return
        if len(raw) > MAX_EXPORT_BYTES:
            st.error("Choose a CSV up to 1 MiB.")
            return
        # Never carry a symbol-free confirmation or button click to a different file.
        revision = f"{scope}-{sha256(raw).hexdigest()}"
        confirmed = st.checkbox(
            f"If the CSV has no ticker or symbol, I confirm every row belongs to {ticker}.",
            key=f"price-confirm-{revision}",
        )
        if not st.button(f"Preview {ticker} prices", key=f"price-preview-{revision}"):
            return
        today = datetime.now(timezone.utc).date()
        try:
            result = review_price_export(
                raw, ticker=ticker, data_dir=data_dir, as_of=today, confirm_tickerless=confirmed,
            )
        except ValueError as exc:
            st.error(str(exc))
            return
        except OSError:
            st.error("The saved prices could not be read. Check the local price file.")
            return
        _render_comparison(st, result, today.isoformat())


def _render_comparison(st, result: PriceExportReview, today: str) -> None:
    states = {"current": "recent", "stale_review_only": "historical", "unavailable": "unavailable"}
    unit = "row" if result.row_count == 1 else "rows"
    st.markdown(
        f"**{result.ticker} · {result.row_count:,} {unit} through {result.export_through}**  \n"
        f"{result.new_rows:,} new · {result.changed_rows:,} changed · {result.unchanged_rows:,} unchanged"
    )
    saved = (
        f"Saved prices end on {result.saved_through} ({states[result.saved_state]})."
        if result.saved_through else "There is no usable saved close."
    )
    st.caption(
        f"{saved} With this CSV, prices would run through {result.projected_through} "
        f"({states[result.projected_state]} as of {today} UTC)."
    )
    st.caption("Price values only. Import still requires checks on the original source, retrieval time and saved records.")
    if result.changes.empty:
        st.caption("All CSV dates and prices match the saved records.")
    else:
        if len(result.changes) > 20:
            st.caption(f"Showing the 20 most recent new or changed rows of {len(result.changes):,}.")
        st.table(result.changes.head(20), hide_index=True)
