"""Repetition-time resolution: DICOM first, then the series ledger.

No default TR exists in this chain.  A missing TR is an error, not a reason to
fall back to 3 s.  The ledger lives beside the images (same folder) and is a
CSV/TSV with ``series_key`` and ``tr_ms`` columns; ``tr`` / ``tr_s`` are also
accepted for older ledgers.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable


class TrError(ValueError):
    """Base class for TR-resolution problems."""


class TrUnavailableError(TrError):
    """No usable TR was found in DICOM or in the ledger."""


class TrConflictError(TrError):
    """DICOM and ledger disagree beyond tolerance."""


@dataclass(frozen=True)
class TrResolution:
    tr: float
    source: str
    detail: str
    warnings: tuple[str, ...] = ()


Reader = Callable[[Path], Any]


def _default_reader(path: Path) -> Any:
    try:
        import pydicom
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise TrUnavailableError(
            "pydicom is not installed, so the DICOM TR cannot be read; provide the series ledger"
        ) from exc
    return pydicom.dcmread(str(path), stop_before_pixels=True, force=True)


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        value = value[0]
    if hasattr(value, "__iter__") and not isinstance(value, (str, bytes)):
        try:
            value = list(value)[0]
        except (TypeError, IndexError):
            return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def tr_seconds_from_dataset(dataset: Any) -> float | None:
    """Return TR in seconds from a pydicom dataset (or a dict-like stand-in)."""
    value = getattr(dataset, "RepetitionTime", None)
    if value is None and isinstance(dataset, dict):
        value = dataset.get("RepetitionTime")
    number = _to_float(value)
    if number is None:
        try:
            number = _to_float(dataset[0x0018, 0x0080].value)
        except Exception:
            number = None
    if number is None:
        return None
    if number <= 0:
        raise TrError(f"DICOM RepetitionTime is not positive: {number}")
    # DICOM stores milliseconds; a value above 50 ms is unambiguously ms.
    seconds = number / 1000.0 if number > 50.0 else number
    if not 0.01 <= seconds <= 20.0:
        raise TrError(f"DICOM RepetitionTime is outside 0.01-20 s: {seconds}")
    return seconds


def read_tr_from_dicom(path: str | Path, reader: Reader | None = None) -> float | None:
    """Read TR from one DICOM file; ``None`` when the tag is absent."""
    reader = reader or _default_reader
    dataset = reader(Path(path))
    return tr_seconds_from_dataset(dataset)


def _normalise(name: str) -> str:
    return name.strip().lower().replace(" ", "_")


def _ledger_rows(path: str | Path) -> Iterable[dict[str, str]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    sample = text[:4096]
    delimiter = "\t" if "\t" in sample.splitlines()[0] else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    for row in reader:
        yield {_normalise(k): (v or "").strip() for k, v in row.items() if k is not None}


def read_tr_from_ledger(
    path: str | Path,
    *,
    series_key: str | None = None,
    dicom_name: str | None = None,
) -> float | None:
    """Read TR from the series ledger; match ``series_key`` first, then filename."""
    rows = list(_ledger_rows(path))
    if not rows:
        return None
    columns = set(rows[0])
    if "tr_ms" in columns:
        tr_column, unit = "tr_ms", "ms"
    elif "tr_s" in columns:
        tr_column, unit = "tr_s", "s"
    elif "tr" in columns:
        tr_column, unit = "tr", "guess"
    else:
        return None
    key_columns = [c for c in ("series_key", "dicom", "file", "series") if c in columns]
    chosen: dict[str, str] | None = None
    for row in rows:
        if series_key and any(row.get(c) == series_key for c in key_columns):
            chosen = row
            break
    if chosen is None and dicom_name:
        stem = Path(dicom_name).name
        for row in rows:
            if any(Path(row.get(c, "")).name == stem for c in key_columns):
                chosen = row
                break
    if chosen is None and series_key is None and dicom_name is None and len(rows) == 1:
        chosen = rows[0]
    if chosen is None:
        return None
    number = _to_float(chosen.get(tr_column))
    if number is None:
        return None
    if unit == "ms" or (unit == "guess" and number > 50.0):
        number /= 1000.0
    if not 0.01 <= number <= 20.0:
        raise TrError(f"ledger TR is outside 0.01-20 s: {number}")
    return number


def resolve_tr(
    *,
    dicom_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    series_key: str | None = None,
    source: str = "dicom_then_ledger",
    reader: Reader | None = None,
    tolerance_s: float = 1e-3,
) -> TrResolution:
    """Resolve TR according to the configured source, refusing silent defaults."""
    if source not in {"dicom", "ledger", "dicom_then_ledger"}:
        raise TrError(f"unknown TR source: {source}")
    dicom_value: float | None = None
    warnings: list[str] = []
    if dicom_path is not None and source in {"dicom", "dicom_then_ledger"}:
        dicom_value = read_tr_from_dicom(dicom_path, reader=reader)
        if dicom_value is None:
            warnings.append(f"DICOM has no RepetitionTime: {dicom_path}")
    ledger_value: float | None = None
    if ledger_path is not None and source in {"ledger", "dicom_then_ledger"}:
        ledger_value = read_tr_from_ledger(ledger_path, series_key=series_key)
        if ledger_value is None:
            warnings.append(f"ledger has no matching TR: {ledger_path}")
    if dicom_value is not None and ledger_value is not None:
        if abs(dicom_value - ledger_value) > tolerance_s:
            raise TrConflictError(
                f"DICOM TR {dicom_value:.4f} s and ledger TR {ledger_value:.4f} s disagree; resolve by hand"
            )
        return TrResolution(dicom_value, "dicom", str(dicom_path), tuple(warnings))
    if dicom_value is not None:
        return TrResolution(dicom_value, "dicom", str(dicom_path), tuple(warnings))
    if ledger_value is not None:
        return TrResolution(ledger_value, "ledger", str(ledger_path), tuple(warnings))
    raise TrUnavailableError(
        "no TR found: read the DICOM tag or the series ledger beside the images; "
        "this chain has no default TR"
    )
