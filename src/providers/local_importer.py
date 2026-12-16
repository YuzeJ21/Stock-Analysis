from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from src.csv_publication import atomic_write_frame, backup_csv
from src.paths import resolve_data_dir, resolve_data_profile
from src.peer_evidence_quality import has_peer_candidate_state, peer_review_gaps
from src.providers.local_schemas import LOCAL_DATASET_SCHEMAS, normalize_columns, validate_local_dataframe


IMPORT_FILE_SPECS: dict[str, dict[str, Any]] = {
    "fundamentals.csv": {"dataset_name": "fundamentals", "merge_keys": ("ticker",)},
    "earnings.csv": {"dataset_name": "earnings", "merge_keys": ("ticker",)},
    "earnings_history.csv": {"dataset_name": "earnings", "merge_keys": ("ticker",)},
    "analyst_estimates.csv": {"dataset_name": "analyst_estimates", "merge_keys": ("ticker",)},
    "estimates.csv": {"dataset_name": "analyst_estimates", "merge_keys": ("ticker",)},
    "peers.csv": {"dataset_name": "peers", "merge_keys": ("ticker", "peer_ticker")},
    "peer_candidates.csv": {"dataset_name": "peer_candidates", "merge_keys": ("ticker", "peer_ticker")},
}


def _resolve_import_paths(
    base_dir: Path | None, data_dir: Path | str | None, import_dir: Path | str | None
) -> tuple[Path, Path]:
    """Keep staged files with their canonical data unless a staging directory is explicit."""
    data_path = resolve_data_dir(data_dir, project_root=base_dir)
    import_path = data_path / "imports" if import_dir is None else resolve_data_dir(import_dir, project_root=base_dir)
    return data_path, import_path


def _dataset_allowed_columns(dataset_name: str) -> list[str]:
    schema = LOCAL_DATASET_SCHEMAS[dataset_name]
    columns = list(schema.required_columns)
    for column in schema.optional_columns:
        if column not in columns:
            columns.append(column)
    return columns


def _normalize_ticker_filter(tickers: list[str] | tuple[str, ...] | set[str] | str | None) -> set[str] | None:
    if tickers is None:
        return None
    if isinstance(tickers, str):
        values = tickers.split(",")
    else:
        values = list(tickers)
    normalized = {str(value).strip().upper() for value in values if str(value).strip()}
    return normalized


def _normalize_file_filter(files: list[str] | tuple[str, ...] | set[str] | str | None) -> set[str] | None:
    if files is None:
        return None
    if isinstance(files, str):
        values = files.split(",")
    else:
        values = list(files)
    normalized = {str(value).strip() for value in values if str(value).strip()}
    return normalized


_NULL_MARKERS = frozenset({"n/a", "null", "nan", "na", "<na>", "none"})
DUPLICATE_HEADERS = "Remove duplicate CSV headers, including names that differ only by case or punctuation."
MALFORMED_CSV = "Check the CSV header, quoting and number of values in each row."
SAVED_DATE_ERROR = "Repair invalid dates in the saved fundamentals file before merging."


class InvalidImportCSV(ValueError):
    """A fixed, display-safe CSV validation failure."""


def _read_import_csv(path: Path) -> pd.DataFrame:
    # Read the header as data in the same pass. Otherwise pandas silently renames
    # exact duplicates before we can check for normalized column collisions.
    try:
        frame = pd.read_csv(path, header=None, dtype=str, keep_default_na=False, na_values=[""])
    except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeError) as exc:
        raise InvalidImportCSV(MALFORMED_CSV) from exc
    header = frame.iloc[0]
    if header.isna().any() or header.str.strip().eq("").any():
        raise InvalidImportCSV(MALFORMED_CSV)
    columns = normalize_columns(header.tolist())
    if len(set(columns)) != len(columns):
        raise InvalidImportCSV(DUPLICATE_HEADERS)
    frame.columns = header.tolist()
    return frame.iloc[1:].reset_index(drop=True)


def _fundamentals_dates(frame: pd.DataFrame) -> dict[str, list[str]]:
    """Check dates before coercion and preserve failures separately from absent fields."""
    issues: dict[str, list[str]] = {}
    if "ticker" not in frame:
        return issues
    for field in LOCAL_DATASET_SCHEMAS["fundamentals"].date_columns:
        if field not in frame:
            continue
        values = frame[field].astype("string").str.strip()
        if field == "updated_at":
            valid = values.str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ].+)?", na=False)
            parsed = pd.to_datetime(values.where(valid), format="ISO8601", errors="coerce", utc=True)
        else:
            # Local SEC exports also serialize calendar dates as midnight timestamps.
            valid = values.str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ]00:00:00)?", na=False)
            parsed = pd.to_datetime(values.where(valid).str[:10], format="%Y-%m-%d", errors="coerce")
        for ticker in frame.loc[values.notna() & parsed.isna(), "ticker"]:
            issues.setdefault(str(ticker).strip().upper(), []).append(f"invalid_{field}")
        frame[field] = parsed
    return issues


def _validate_staged_dataset(
    dataset_name: str, staged_path: Path, tickers: set[str] | None, *, private: bool = False,
    date_issues: dict[str, list[str]] | None = None,
):
    try:
        raw_frame = _read_import_csv(staged_path)
    except InvalidImportCSV as exc:
        result, frame = validate_local_dataframe(dataset_name, staged_path, pd.DataFrame())
        result.warnings = [str(exc)]
        return result, frame
    raw_frame.columns = normalize_columns(list(raw_frame.columns))
    # Null markers in source fields must never replace real evidence. Keep
    # ticker symbols (including NA) and unrelated saved text literal.
    for column in ("source", "sec_cik", "sec_accession", "sec_form", "period", "currency"):
        if column in raw_frame:
            markers = raw_frame[column].str.strip().str.casefold().isin(_NULL_MARKERS)
            raw_frame.loc[markers, column] = None
    if tickers is not None and "ticker" in raw_frame.columns:
        ticker_series = raw_frame["ticker"].astype("string").str.upper().str.strip()
        raw_frame = raw_frame.loc[ticker_series.isin(tickers)].copy()
    if private and dataset_name == "fundamentals":
        issues = _fundamentals_dates(raw_frame)
        if issues:
            if date_issues is not None:
                date_issues.update(issues)
            result, frame = validate_local_dataframe(dataset_name, staged_path, raw_frame)
            result.status = "invalid"
            result.warnings.append("Correct invalid fundamentals dates. Use YYYY-MM-DD for reporting and filing dates.")
            return result, frame
    # A candidate flag must never be silently dropped as an unknown column.
    if dataset_name == "peers" and "candidate_state" in raw_frame:
        if raw_frame["candidate_state"].map(has_peer_candidate_state).any():
            result, frame = validate_local_dataframe(dataset_name, staged_path, raw_frame)
            result.status = "invalid"
            result.warnings.append("Keep peer candidates in peer_candidates.csv until each relationship is reviewed.")
            return result, frame
    if private and dataset_name == "peers" and "as_of_date" in raw_frame:
        # Check the original spelling before pandas can resolve ambiguous dates.
        try:
            raw_frame["as_of_date"] = raw_frame["as_of_date"].map(_peer_source_date)
        except InvalidImportCSV:
            raw_frame["as_of_date"] = None
            result, frame = validate_local_dataframe(dataset_name, staged_path, raw_frame)
            result.status = "invalid"
            result.warnings.append("Use valid YYYY-MM-DD source dates for staged peer relationships.")
            return result, frame
    return validate_local_dataframe(dataset_name, staged_path, raw_frame)


def _staged_entries(import_path: Path, data_path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not import_path.exists():
        return entries
    for file_name, spec in IMPORT_FILE_SPECS.items():
        staged_path = import_path / file_name
        if not staged_path.exists():
            continue
        entries.append(
            {
                "file_name": file_name,
                "dataset_name": spec["dataset_name"],
                "merge_keys": list(spec["merge_keys"]),
                "staged_path": staged_path,
                "canonical_path": data_path / file_name,
            }
        )
    return entries


def _normalize_merge_frame(
    dataset_name: str,
    frame: pd.DataFrame,
    *,
    preserve_unknown_columns: bool = False,
) -> tuple[pd.DataFrame, list[str], int]:
    schema = LOCAL_DATASET_SCHEMAS[dataset_name]
    allowed_columns = _dataset_allowed_columns(dataset_name)
    dropped_columns = [column for column in frame.columns if column not in allowed_columns]
    if preserve_unknown_columns:
        normalized = frame.copy()
    else:
        normalized = frame[[column for column in frame.columns if column in allowed_columns]].copy()

    valid_mask = pd.Series(True, index=normalized.index)
    for key in schema.ticker_columns:
        if key in normalized.columns:
            valid_mask &= normalized[key].notna()
            valid_mask &= normalized[key].astype(str).str.strip().ne("")
    skipped_missing_key_rows = int((~valid_mask).sum())
    normalized = normalized.loc[valid_mask].copy()

    duplicate_rows = 0
    merge_keys = [key for key in schema.ticker_columns if key in normalized.columns]
    if merge_keys:
        duplicate_rows = int(normalized.duplicated(subset=merge_keys, keep="last").sum())
        normalized = normalized.drop_duplicates(subset=merge_keys, keep="last").copy()

    for column in schema.date_columns:
        if column not in normalized.columns:
            continue
        normalized[column] = normalized[column].apply(_serialize_date_value)
    if dataset_name == "fundamentals" and "sec_cik" in normalized.columns:
        normalized["sec_cik"] = normalized["sec_cik"].apply(_serialize_identifier_value)

    return normalized, dropped_columns, skipped_missing_key_rows + duplicate_rows


def _serialize_date_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    timestamp = pd.to_datetime(value, errors="coerce")
    if pd.isna(timestamp):
        return value
    if timestamp.hour == 0 and timestamp.minute == 0 and timestamp.second == 0 and timestamp.microsecond == 0:
        return timestamp.date().isoformat()
    return timestamp.isoformat()


def _serialize_identifier_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    text = str(value).strip()
    if text.endswith(".0"):
        head = text[:-2]
        if head.isdigit():
            return head
    return text


def _has_import_value(value: Any) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    return not (isinstance(value, str) and value.strip() == "")


def _values_match(left: Any, right: Any) -> bool:
    if not _has_import_value(left) and not _has_import_value(right):
        return True
    if _has_import_value(left) != _has_import_value(right):
        return False
    return left == right


def _key_series(frame: pd.DataFrame, merge_keys: list[str]) -> pd.Series:
    return frame[merge_keys].astype(str).agg("||".join, axis=1)


def _fundamentals_hold(
    staged: pd.Series, saved: pd.Series | None, today: date, date_issues: list[str],
) -> dict[str, Any] | None:
    """A saved row has one source and filing identity for all its numeric values."""
    reasons = list(date_issues)
    previous = {} if saved is None else saved
    fields = LOCAL_DATASET_SCHEMAS["fundamentals"].numeric_columns
    retained = [
        field for field in fields
        if _has_import_value(previous.get(field)) and not _has_import_value(staged.get(field))
    ]
    # These columns are aliases. Check the row a sparse patch would actually
    # produce, including a saved value retained when one alias is omitted.
    cash_flows = set()
    for field in ("free_cash_flow", "fcf"):
        value = staged.get(field) if _has_import_value(staged.get(field)) else previous.get(field)
        if _has_import_value(value):
            cash_flows.add(value)
    if len(cash_flows) > 1:
        reasons.append("conflicting_free_cash_flow")
    identity = ("source", "as_of_date", "period", "currency", "sec_cik", "sec_accession", "sec_form", "sec_filed_date")
    changed_source = False
    for key in identity:
        old, new = previous.get(key), staged.get(key)
        if not _has_import_value(new):
            if key in ("source", "as_of_date") or _has_import_value(old):
                reasons.append(f"missing_{key}")
            continue
        if key in ("as_of_date", "sec_filed_date"):
            day = pd.Timestamp(new).date()
            if day > today:
                reasons.append(f"future_{key}")
            if _has_import_value(old) and day < pd.Timestamp(old).date():
                reasons.append(f"older_{key}")
        if not _values_match(old, new):
            changed_source = True
    if changed_source and retained:
        reasons.append("mixed_evidence")
    if not reasons:
        return None
    return {
        "ticker": str(staged["ticker"]),
        "reasons": reasons,
        "retained_fields": retained,
        "saved_as_of": previous.get("as_of_date") if _has_import_value(previous.get("as_of_date")) else None,
        "staged_as_of": staged.get("as_of_date") if _has_import_value(staged.get("as_of_date")) else None,
    }


def _peer_source_date(value: Any, *, saved: bool = False) -> str | None:
    if not _has_import_value(value):
        return None
    text = str(value).strip()
    if saved and text[10:] in {" 00:00:00", "T00:00:00"}:
        text = text[:10]
    try:
        if date.fromisoformat(text).isoformat() == text:
            return text
    except ValueError:
        pass
    raise InvalidImportCSV("Use valid YYYY-MM-DD source dates for peer relationships.")


def _changed_import_fields(
    staged: Mapping[str, Any], saved: Mapping[str, Any], columns: tuple[str, ...],
) -> tuple[str, ...]:
    """Merging a sparse patch retains omitted or empty fields in the saved row."""
    return tuple(
        column for column in columns
        if _has_import_value(staged.get(column)) and not _values_match(staged.get(column), saved.get(column))
    )


def peer_patch_review(
    staged: Mapping[str, Any], saved: Mapping[str, Any] | None, today: date,
) -> tuple[tuple[str, ...], dict[str, Any] | None]:
    """Evaluate both raw review rows and the importer's normalized private peer rows."""
    staged = dict(staged)
    if str(staged.get("source", "")).strip().casefold() in _NULL_MARKERS:
        staged["source"] = None
    invalid = []
    try:
        staged["as_of_date"] = _peer_source_date(staged.get("as_of_date"))
    except InvalidImportCSV:
        invalid.append("invalid_as_of_date")
    if saved is not None:
        try:
            saved = {**saved, "as_of_date": _peer_source_date(saved.get("as_of_date"), saved=True)}
        except InvalidImportCSV:
            invalid.append("invalid_saved_as_of_date")
    fields = _changed_import_fields(
        staged, {} if saved is None else saved, LOCAL_DATASET_SCHEMAS["peers"].optional_columns,
    )
    if invalid:
        return fields, {"ticker": staged["ticker"], "peer_ticker": staged["peer_ticker"], "reasons": invalid}
    if saved is not None and not fields:
        return (), None
    return fields, _peer_hold(staged, saved, today)


def _peer_hold(staged: Mapping[str, Any], saved: Mapping[str, Any] | None, today: date) -> dict[str, Any] | None:
    """A changed pair cannot reuse an earlier source's review or valuation decision."""
    previous = {} if saved is None else saved
    reasons = []
    if staged["ticker"] == staged["peer_ticker"]:
        reasons.append("self_peer")
    review_fields = ("peer_role", "relationship_rationale", "comparability_basis", "valuation_anchor_eligible")
    reviewed = any(_has_import_value(row.get(name)) for name in review_fields for row in (previous, staged))
    gaps = peer_review_gaps(staged, today)
    old_date, new_date = previous.get("as_of_date"), staged.get("as_of_date")
    new_day = pd.Timestamp(new_date).date() if _has_import_value(new_date) else None
    if new_day and new_day > today:
        reasons.append("future_as_of_date")
    elif new_day and _has_import_value(old_date) and new_day < pd.Timestamp(old_date).date():
        reasons.append("older_as_of_date")
    for field in gaps:
        if field == "as_of_date" and "future_as_of_date" in reasons:
            continue
        if reviewed or _has_import_value(previous.get(field)):
            reasons.append(("invalid_" if _has_import_value(staged.get(field)) else "missing_") + field)
    if not reasons:
        return None
    return {
        "ticker": str(staged["ticker"]), "peer_ticker": str(staged["peer_ticker"]),
        "reasons": reasons, "saved_as_of": old_date if _has_import_value(old_date) else None,
        "staged_as_of": new_date if _has_import_value(new_date) else None,
    }


def _hold_summary(holds: list[dict[str, Any]]) -> str:
    examples = []
    for hold in holds[:3]:
        reason = ", ".join(r.replace("_", " ") for r in hold["reasons"])
        if "mixed_evidence" in hold["reasons"]:
            reason += " for " + ", ".join(hold["retained_fields"])
        pair = f"{hold['ticker']}/{hold['peer_ticker']}" if "peer_ticker" in hold else hold["ticker"]
        examples.append(f"{pair} ({reason})")
    return (
        f"{len(holds)} held. Check the reporting dates and source for " + ", ".join(examples)
        + ". Preview a narrower selection or correct the staged evidence before applying."
    )


def _personal_data(path: Path, root: Path | None) -> bool:
    return path.parts[-2:] == ("data", "local") or path == resolve_data_profile("local", project_root=root).data_dir


def _validated_staging(
    import_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    base_dir: Path | None = None,
    tickers: list[str] | tuple[str, ...] | set[str] | str | None = None,
    files: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> tuple[dict[str, Any], dict[str, pd.DataFrame]]:
    data_path, import_path = _resolve_import_paths(base_dir, data_dir, import_dir)
    entries = _staged_entries(import_path, data_path)
    ticker_filter = _normalize_ticker_filter(tickers)
    file_filter = _normalize_file_filter(files)
    if file_filter is not None:
        entries = [entry for entry in entries if entry["file_name"] in file_filter]

    warnings = []
    if ticker_filter == set() or file_filter == set():
        warnings.append("An explicit import selection cannot be empty.")
    if file_filter:
        missing = file_filter - {item["file_name"] for item in entries}
        if missing:
            warnings.append(f"Missing staged files: {', '.join(sorted(missing))}.")
    if not entries or warnings:
        fallback = "No staged files found in the import directory." if import_path.exists() else "Import directory does not exist."
        return {
            "status": "invalid" if warnings else "no_staged_files",
            "import_dir": str(import_path),
            "files": [],
            "warnings": warnings or [fallback],
        }, {}

    file_results: list[dict[str, Any]] = []
    frames: dict[str, pd.DataFrame] = {}
    seen: set[str] = set()
    overall_status = "valid"
    private = _personal_data(data_path, base_dir)
    for entry in entries:
        date_issues: dict[str, list[str]] = {}
        validation, frame = _validate_staged_dataset(
            entry["dataset_name"], entry["staged_path"], ticker_filter, private=private, date_issues=date_issues,
        )
        frames[entry["file_name"]] = frame
        symbols = set(frame["ticker"].dropna()) if "ticker" in frame else set()
        seen.update(symbols)
        ticker_count = len(symbols)
        if validation.status == "invalid":
            overall_status = "invalid"
        elif validation.status == "valid_with_warnings" and overall_status != "invalid":
            overall_status = "valid_with_warnings"
        file_results.append(
            {
                "file_name": entry["file_name"],
                "dataset_name": entry["dataset_name"],
                "merge_keys": entry["merge_keys"],
                "staged_path": str(entry["staged_path"]),
                "canonical_path": str(entry["canonical_path"]),
                "ticker_count": ticker_count,
                "validation": validation.to_dict(),
                "date_issues": date_issues,
            }
        )
    if ticker_filter and (missing := ticker_filter - seen):
        warnings.append(f"No staged rows for: {', '.join(sorted(missing))}.")
        overall_status = "invalid"
    return {
        "status": overall_status,
        "import_dir": str(import_path),
        "import_tickers": sorted(ticker_filter or ()),
        "import_files": sorted(file_filter or ()),
        "files": file_results,
        "warnings": warnings,
    }, frames


def validate_imports(
    import_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    base_dir: Path | None = None,
    tickers: list[str] | tuple[str, ...] | set[str] | str | None = None,
    files: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> dict[str, Any]:
    return _validated_staging(import_dir, data_dir, base_dir, tickers, files)[0]


def preview_import_merge(
    import_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    base_dir: Path | None = None,
    tickers: list[str] | tuple[str, ...] | set[str] | str | None = None,
    files: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> dict[str, Any]:
    return _prepare_merge(import_dir, data_dir, base_dir, tickers, files)[0]


def _prepare_merge(
    import_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    base_dir: Path | None = None,
    tickers: list[str] | tuple[str, ...] | set[str] | str | None = None,
    files: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> tuple[dict[str, Any], dict[str, pd.DataFrame]]:
    validation_summary, frames = _validated_staging(import_dir, data_dir, base_dir, tickers, files)
    prepared: dict[str, pd.DataFrame] = {}
    if not validation_summary["files"]:
        return {**validation_summary, "preview": []}, prepared

    preview_rows: list[dict[str, Any]] = []
    overall_status = validation_summary["status"]
    today = datetime.now(timezone.utc).date()
    for item in validation_summary["files"]:
        dataset_name = item["dataset_name"]
        merge_keys = item["merge_keys"]
        canonical_path = Path(item["canonical_path"])
        private = _personal_data(canonical_path.parent, base_dir)
        check_evidence = private and dataset_name in {"fundamentals", "peers"}
        staged_validation = item["validation"]

        preview = {
            "file_name": item["file_name"],
            "dataset_name": dataset_name,
            "merge_keys": merge_keys,
            "staged_path": item["staged_path"],
            "canonical_path": str(canonical_path),
            "status": staged_validation["status"],
            "missing_required_columns": list(staged_validation["missing_required_columns"]),
            "new_rows": 0,
            "updated_rows": 0,
            "unchanged_rows": 0,
            "skipped_rows": 0,
            "held_rows": 0,
            "holds": [],
            "overwrite_keys": [],
            "new_keys": [],
            "warnings": list(staged_validation["warnings"]),
            "dropped_unknown_columns": list(staged_validation["unknown_columns"]),
        }
        # Keep row-specific date failures visible alongside other holds.
        if staged_validation["status"] == "invalid" and not item["date_issues"]:
            preview_rows.append(preview)
            continue

        staged_frame = frames[item["file_name"]]
        staged_normalized, dropped_columns, skipped_rows = _normalize_merge_frame(dataset_name, staged_frame)
        preview["dropped_unknown_columns"] = sorted(set(preview["dropped_unknown_columns"] + dropped_columns))
        preview["skipped_rows"] = skipped_rows
        if check_evidence and skipped_rows:
            overall_status = preview["status"] = "invalid"
            preview["warnings"].append(f"Fix missing or duplicate staged ticker keys before merging {dataset_name}.")
            preview_rows.append(preview)
            continue
        if staged_normalized.empty:
            preview_rows.append(preview)
            continue

        # Compare typed values, but write against the original text so a narrow
        # update never reformats unrelated values or discards extra columns.
        canonical_raw = pd.DataFrame()
        canonical_normalized = pd.DataFrame()
        if canonical_path.exists():
            try:
                canonical_raw = _read_import_csv(canonical_path)
                comparison = canonical_raw.copy()
                if check_evidence:
                    comparison.columns = normalize_columns(list(comparison.columns))
                    if dataset_name == "fundamentals" and _fundamentals_dates(comparison):
                        raise InvalidImportCSV(SAVED_DATE_ERROR)
                    if dataset_name == "peers" and "as_of_date" in comparison:
                        comparison["as_of_date"] = comparison["as_of_date"].map(
                            lambda value: _peer_source_date(value, saved=True)
                        )
            except InvalidImportCSV as exc:
                overall_status = preview["status"] = "invalid"
                preview["warnings"].append(str(exc))
                preview_rows.append(preview)
                continue
            canonical_result, canonical_frame = validate_local_dataframe(dataset_name, canonical_path, comparison)
            canonical_normalized, _, skipped = _normalize_merge_frame(dataset_name, canonical_frame)
            if canonical_result.status == "invalid" or skipped:
                overall_status = preview["status"] = "invalid"
                preview["warnings"].append("Repair missing or duplicate keys in the saved file before merging.")
                preview_rows.append(preview)
                continue
            allowed = set(_dataset_allowed_columns(dataset_name))
            canonical_raw.columns = [
                normalized if normalized in allowed else original
                for original, normalized in zip(canonical_raw.columns, canonical_frame.columns, strict=True)
            ]
            for key in merge_keys:
                canonical_raw[key] = canonical_frame[key]
            preview["canonical_status"] = canonical_result.status
        else:
            preview["canonical_status"] = "missing"
        staged_keys = _key_series(staged_normalized, merge_keys)
        canonical_keys = _key_series(canonical_normalized, merge_keys) if not canonical_normalized.empty else pd.Series(dtype="object")

        canonical_lookup = canonical_normalized.assign(_merge_key=canonical_keys).set_index("_merge_key") if not canonical_normalized.empty else pd.DataFrame()
        allowed_columns = _dataset_allowed_columns(dataset_name)
        compare_columns = tuple(
            column
            for column in allowed_columns
            if column not in {*merge_keys, "updated_at"} and column in staged_normalized.columns
        )

        changed_indices = []
        for idx, staged_row in staged_normalized.assign(_merge_key=staged_keys).iterrows():
            merge_key = staged_row["_merge_key"]
            key_text = ", ".join(f"{key}={staged_row[key]}" for key in merge_keys)
            saved = canonical_lookup.loc[merge_key] if merge_key in canonical_lookup.index else None
            hold = None
            if check_evidence and dataset_name == "peers":
                fields, hold = peer_patch_review(staged_row, saved, today)
                if saved is not None and not fields and hold is None:
                    preview["unchanged_rows"] += 1
                    continue
            else:
                invalid_dates = item["date_issues"].get(staged_row["ticker"], [])
                if saved is not None and not invalid_dates and not _changed_import_fields(staged_row, saved, compare_columns):
                    preview["unchanged_rows"] += 1
                    continue
                if check_evidence:
                    hold = _fundamentals_hold(staged_row, saved, today, invalid_dates)
            if hold is not None:
                preview["holds"].append(hold)
                continue
            changed_indices.append(idx)
            if saved is None:
                preview["new_rows"] += 1
                preview["new_keys"].append(key_text)
            else:
                preview["updated_rows"] += 1
                preview["overwrite_keys"].append(key_text)

        if preview["holds"]:
            overall_status = preview["status"] = "invalid"
            preview["held_rows"] = len(preview["holds"])
            preview["warnings"].append(_hold_summary(preview["holds"]))
        elif changed_indices:
            prepared[item["file_name"]] = _merge_frames(
                dataset_name, canonical_raw, staged_normalized.loc[changed_indices], merge_keys
            )
        preview_rows.append(preview)

    return {
        **{key: value for key, value in validation_summary.items() if key != "files"},
        "status": overall_status,
        "preview": preview_rows,
    }, prepared


def _merge_frames(dataset_name: str, canonical_frame: pd.DataFrame, staged_frame: pd.DataFrame, merge_keys: list[str]) -> pd.DataFrame:
    allowed_columns = _dataset_allowed_columns(dataset_name)
    supported_stage_columns = [column for column in staged_frame.columns if column in allowed_columns]
    output_columns = list(canonical_frame.columns)
    for column in supported_stage_columns:
        if column not in output_columns:
            output_columns.append(column)
    if not output_columns:
        output_columns = supported_stage_columns

    canonical_frame = canonical_frame.reindex(columns=output_columns)
    staged_output_frame = staged_frame.reindex(columns=output_columns)

    if canonical_frame.empty:
        return staged_output_frame.reset_index(drop=True)

    canonical_indexed = canonical_frame.set_index(merge_keys, drop=False).astype(object)
    staged_indexed = staged_frame.set_index(merge_keys, drop=False).astype(object)
    staged_output_indexed = staged_output_frame.set_index(merge_keys, drop=False).astype(object)

    overlapping = canonical_indexed.index.intersection(staged_indexed.index)
    if not overlapping.empty:
        update_columns = [
            column
            for column in staged_indexed.columns
            if column in canonical_indexed.columns and column not in merge_keys
        ]
        if update_columns:
            for column in update_columns:
                staged_values = staged_indexed.loc[overlapping, column]
                import_value_mask = staged_values.map(_has_import_value)
                if not import_value_mask.any():
                    continue
                target_index = staged_values.index[import_value_mask]
                canonical_indexed.loc[target_index, column] = staged_values.loc[target_index]
    new_rows = staged_output_indexed.loc[~staged_output_indexed.index.isin(canonical_indexed.index)]
    merged = pd.concat([canonical_indexed, new_rows], axis=0)
    return merged.reset_index(drop=True)[output_columns]


def apply_import_merge(
    import_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    base_dir: Path | None = None,
    backup: bool = True,
    tickers: list[str] | tuple[str, ...] | set[str] | str | None = None,
    files: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> dict[str, Any]:
    preview, prepared = _prepare_merge(import_dir, data_dir, base_dir, tickers, files)
    if preview["status"] == "no_staged_files":
        return {
            **preview,
            "applied": [],
        }
    if preview["status"] == "invalid":
        return {
            **preview,
            "status": "refused_invalid_imports",
            "applied": [],
        }

    applied_rows: list[dict[str, Any]] = []
    for item in preview["preview"]:
        canonical_path = Path(item["canonical_path"])
        merged = prepared.get(item["file_name"])
        backup_path = None
        if merged is not None:
            if backup:
                backup_path = backup_csv(canonical_path, canonical_path.parent)
            atomic_write_frame(merged, canonical_path)
        applied_rows.append({**item, "applied": merged is not None, "backup_path": backup_path})

    return {
        "status": "applied",
        "import_dir": preview["import_dir"],
        "import_tickers": preview["import_tickers"],
        "import_files": preview["import_files"],
        "applied": applied_rows,
        "warnings": preview["warnings"],
    }
