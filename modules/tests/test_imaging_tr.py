"""TR resolution: DICOM first, ledger second, never a default."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modules.imaging.tr import (
    TrConflictError,
    TrUnavailableError,
    read_tr_from_dicom,
    read_tr_from_ledger,
    resolve_tr,
    tr_seconds_from_dataset,
)


def test_dicom_milliseconds_are_converted_to_seconds() -> None:
    assert tr_seconds_from_dataset(SimpleNamespace(RepetitionTime=2000)) == 2.0


def test_dicom_seconds_are_accepted_when_already_seconds() -> None:
    assert tr_seconds_from_dataset(SimpleNamespace(RepetitionTime=2.0)) == 2.0


def test_missing_dicom_tr_returns_none() -> None:
    assert tr_seconds_from_dataset(SimpleNamespace()) is None


def test_dicom_reader_can_be_injected(tmp_path) -> None:
    path = tmp_path / "one.dcm"
    path.write_bytes(b"")
    assert read_tr_from_dicom(path, reader=lambda _: SimpleNamespace(RepetitionTime=1500)) == 1.5


def test_ledger_tr_ms(tmp_path) -> None:
    ledger = tmp_path / "ledger.tsv"
    ledger.write_text("series_key\ttr_ms\nbold_run1\t2000\n", encoding="utf-8")
    assert read_tr_from_ledger(ledger, series_key="bold_run1") == 2.0


def test_ledger_tr_s(tmp_path) -> None:
    ledger = tmp_path / "ledger.csv"
    ledger.write_text("series_key,tr_s\nbold_run1,1.8\n", encoding="utf-8")
    assert read_tr_from_ledger(ledger, series_key="bold_run1") == 1.8


def test_ledger_can_match_by_dicom_name(tmp_path) -> None:
    ledger = tmp_path / "ledger.csv"
    ledger.write_text("dicom,tr_ms\nsub-01_bold.nii,2500\n", encoding="utf-8")
    assert read_tr_from_ledger(ledger, dicom_name="sub-01_bold.nii") == 2.5


def test_dicom_wins_when_both_agree(tmp_path) -> None:
    dicom = tmp_path / "one.dcm"
    dicom.write_bytes(b"")
    ledger = tmp_path / "ledger.csv"
    ledger.write_text("series_key,tr_ms\nbold,2000\n", encoding="utf-8")
    result = resolve_tr(
        dicom_path=dicom,
        ledger_path=ledger,
        series_key="bold",
        reader=lambda _: SimpleNamespace(RepetitionTime=2000),
    )
    assert result.tr == 2.0
    assert result.source == "dicom"


def test_disagreement_is_an_error(tmp_path) -> None:
    dicom = tmp_path / "one.dcm"
    dicom.write_bytes(b"")
    ledger = tmp_path / "ledger.csv"
    ledger.write_text("series_key,tr_ms\nbold,3000\n", encoding="utf-8")
    with pytest.raises(TrConflictError, match="disagree"):
        resolve_tr(
            dicom_path=dicom,
            ledger_path=ledger,
            series_key="bold",
            reader=lambda _: SimpleNamespace(RepetitionTime=2000),
        )


def test_ledger_is_used_when_dicom_has_no_tr(tmp_path) -> None:
    dicom = tmp_path / "one.dcm"
    dicom.write_bytes(b"")
    ledger = tmp_path / "ledger.csv"
    ledger.write_text("series_key,tr_ms\nbold,2000\n", encoding="utf-8")
    result = resolve_tr(
        dicom_path=dicom,
        ledger_path=ledger,
        series_key="bold",
        reader=lambda _: SimpleNamespace(),
    )
    assert result.tr == 2.0
    assert result.source == "ledger"
    assert any("no RepetitionTime" in warning for warning in result.warnings)


def test_no_source_is_an_error() -> None:
    with pytest.raises(TrUnavailableError, match="no default TR"):
        resolve_tr()
