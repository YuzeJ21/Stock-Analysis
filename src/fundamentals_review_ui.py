"""Read-only inspection of the owner's saved readiness report and staged fundamentals."""

from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path

import pandas as pd

from src.dashboard_navigation import RESEARCH_MODE
from src.paths import resolve_data_profile
from src.providers.local_importer import (
    DUPLICATE_HEADERS, MALFORMED_CSV, SAVED_DATE_ERROR, InvalidImportCSV,
    _read_import_csv, _validate_staged_dataset, preview_import_merge,
)
from src.workspace_authorization import MODE_ENV, protected_workspace_mode


@dataclass(frozen=True)
class FundamentalsReview:
    tracked: int
    reported_ready: int
    held: int
    new: int
    updates: int
    unchanged: int
    details: pd.DataFrame


class _ReviewUnavailable(ValueError):
    """A fixed message safe to display without a file path or private values."""


def _version(path: Path) -> tuple[int, ...] | None:
    if path.resolve() != path or (path.exists() and not path.is_file()):
        raise _ReviewUnavailable("Use regular local files from this profile to review fundamentals.")
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _saved_readiness(path: Path) -> dict[str, str]:
    try:
        report = _read_import_csv(path)
    except InvalidImportCSV as exc:
        raise _ReviewUnavailable(str(exc)) from exc
    symbols = report["ticker"].str.strip().str.upper()
    labels = report["fundamentals_ready"].str.strip().str.lower().map({"true": "Ready", "false": "Incomplete"})
    if report.empty or symbols.duplicated().any() or symbols.eq("").any() or labels.isna().any():
        raise _ReviewUnavailable("Check the ticker and fundamentals columns of the saved readiness report.")
    return dict(zip(symbols, labels, strict=True))


def _missing_inputs(row: dict) -> str:
    # Match the saved coverage report's four numeric inputs. Never infer a missing margin.
    missing = []
    for label, keys in (
        ("Revenue", ("revenue",)), ("Free cash flow", ("free_cash_flow", "fcf")),
        ("FCF margin", ("fcf_margin",)), ("Shares outstanding", ("shares_outstanding",)),
    ):
        if not any(pd.notna(row.get(key)) and isfinite(row[key]) for key in keys):
            missing.append(label)
    return ", ".join(missing)


def _reason(code: str) -> str:
    if code == "conflicting_free_cash_flow":
        return "free_cash_flow and fcf would disagree"
    return (
        code.replace("sec_filed_date", "filing date").replace("sec_cik", "SEC CIK")
        .replace("sec_accession", "SEC accession").replace("sec_form", "SEC form").replace("_", " ")
    )


def review_staged_fundamentals(data_dir: Path, *, focus: str = "") -> FundamentalsReview:
    """Use the importer's decisions and normalized fields without applying changes."""
    staged = data_dir / "imports/fundamentals.csv"
    report = data_dir / "reports/ticker_readiness_report.csv"
    paths = (staged, report, data_dir / "fundamentals.csv")
    before = tuple(map(_version, paths))
    if before[0] is None:
        raise _ReviewUnavailable("No fundamentals are staged in this profile.")
    if before[1] is None:
        raise _ReviewUnavailable("A saved ticker readiness report is needed to check coverage.")
    saved = _saved_readiness(report)
    result = preview_import_merge(data_dir=data_dir, files=["fundamentals.csv"])
    if len(result["preview"]) != 1:
        raise _ReviewUnavailable("The staged fundamentals could not be checked. Review the file and try again.")
    item = result["preview"][0]
    if item["status"] == "invalid" and not item["holds"]:
        for message in (DUPLICATE_HEADERS, MALFORMED_CSV, SAVED_DATE_ERROR):
            if message in item["warnings"]:
                raise _ReviewUnavailable(message)
        raise _ReviewUnavailable("Check the saved and staged fundamentals for missing or duplicate ticker keys.")
    _, frame = _validate_staged_dataset("fundamentals", staged, None, private=True)
    saved_dates = {}
    if before[2] is not None and item["updated_rows"]:
        _, original = _validate_staged_dataset("fundamentals", paths[2], None)
        if "as_of_date" in original:
            saved_dates = {
                symbol: value.date().isoformat()
                for symbol, value in original.set_index("ticker")["as_of_date"].dropna().items()
            }
    if before != tuple(map(_version, paths)):
        raise _ReviewUnavailable("A file changed during review. Run the check again.")
    if frame.empty or not frame["ticker"].str.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", na=False).all():
        raise _ReviewUnavailable("Check the staged fundamentals for missing or invalid ticker symbols.")

    holds = {entry["ticker"]: entry for entry in item["holds"]}
    actions = {key.removeprefix("ticker="): "New" for key in item["new_keys"]}
    actions.update({key.removeprefix("ticker="): "Update" for key in item["overwrite_keys"]})
    actions.update({symbol: "Held" for symbol in holds})
    if len(actions) + item["unchanged_rows"] != len(frame) or not actions.keys() <= set(frame["ticker"]):
        raise _ReviewUnavailable("The staged tickers could not be matched to the preview. Check the file again.")

    details = []
    for row in frame.loc[frame["ticker"].isin(actions)].to_dict("records"):
        symbol = row["ticker"]
        hold = holds.get(symbol, {})
        as_of = row.get("as_of_date")
        details.append({
            "Ticker": symbol,
            "Review": actions[symbol],
            "Saved report": saved.get(symbol, "Untracked"),
            "Reason": ", ".join(_reason(code) for code in hold.get("reasons", ())),
            "Missing in staging": _missing_inputs(row),
            "Retained fields": ", ".join(field.replace("_", " ") for field in hold.get("retained_fields", ())),
            "Saved as of": hold.get("saved_as_of") or saved_dates.get(symbol, ""),
            "Staged as of": as_of.date().isoformat() if pd.notna(as_of) else "",
        })
    selected = focus.strip().upper()
    details.sort(key=lambda row: (row["Ticker"] != selected, row["Review"] != "Held", row["Ticker"]))
    return FundamentalsReview(
        len(saved), sum(label == "Ready" for label in saved.values()),
        item["held_rows"], item["new_rows"], item["updated_rows"], item["unchanged_rows"], pd.DataFrame(details),
    )


def render_fundamentals_review(st, root: Path, *, focus: str, workspace_mode: str) -> None:
    if workspace_mode != RESEARCH_MODE or os.getenv(MODE_ENV) != "local" or protected_workspace_mode():
        return
    profile = resolve_data_profile(project_root=root)
    if profile.name != "local" or profile.data_dir != root.resolve() / "data/local":
        return
    profile_id = sha256(os.fsencode(profile.data_dir)).hexdigest()
    with st.expander("Review staged fundamentals"):
        st.caption("Compare the staged file with saved fundamentals and the last readiness report. Nothing is written.")
        if not st.button("Check staged fundamentals", key=f"review-fundamentals-{profile_id}"):
            return
        try:
            with st.spinner("Checking filing dates, sources and missing inputs…"):
                review = review_staged_fundamentals(profile.data_dir, focus=focus)
        except _ReviewUnavailable as exc:
            st.info(str(exc))
            return
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError):
            st.error("Could not read the local fundamentals or readiness report. Check the files and try again.")
            return
        st.caption(
            f"The saved report marks {review.reported_ready:,} of {review.tracked:,} tickers ready. "
            f"Staged review · {review.held:,} held · {review.new:,} new · {review.updates:,} updates · "
            f"{review.unchanged:,} unchanged."
        )
        if review.held:
            st.warning(
                "The full import is blocked. Check for invalid or older dates and missing source details. Mixed evidence means "
                "a different source or filing would inherit the listed fields from the saved record."
            )
        if review.details.empty:
            st.caption("No staged changes to review.")
            return
        candidates = review.details.loc[review.details["Review"] != "Held"]
        if not candidates.empty:
            untracked = int(candidates["Saved report"].eq("Untracked").sum())
            incomplete = int(candidates["Missing in staging"].ne("").sum())
            st.caption(
                f"Of {len(candidates):,} proposed changes, {incomplete:,} lack one or more inputs in staging "
                f"and {untracked:,} are outside the saved list. These counts can overlap. Coverage has not changed."
            )
        st.dataframe(review.details, hide_index=True, width="stretch")
        st.caption("Search the table for a ticker or field. Verify the original filing and its reporting period before using a change.")
