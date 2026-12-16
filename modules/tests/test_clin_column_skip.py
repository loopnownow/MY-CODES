"""LABEL_COL retired: the configured ID column is the label column."""
from __future__ import annotations

import warnings

import pandas as pd

from modules.tests.test_config_defaults import _fresh_modules_under


def test_label_col_retired_and_legacy_ini_ignored(tmp_path, monkeypatch):
    with _fresh_modules_under(tmp_path, monkeypatch):
        from modules.config import ini_io
        from modules.config.defaults import DEFAULT_SETTINGS

        assert "LABEL_COL" not in DEFAULT_SETTINGS
        p = tmp_path / "settings.ini"
        p.write_text('[io]\nLABEL_COL = "Name"\n', encoding="utf-8")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            got = ini_io.read_ini(p)
        assert "LABEL_COL" not in got
        assert any(issubclass(w.category, DeprecationWarning) for w in caught)
        out = tmp_path / "written.ini"
        ini_io.write_ini(out, {"CLIN_ID_COL": "Patient_ID", "LABEL_COL": "Name"})
        assert "LABEL_COL" not in out.read_text(encoding="utf-8")


def test_skip_nonfeature_cols_independent_of_label_default(tmp_path, monkeypatch):
    with _fresh_modules_under(tmp_path, monkeypatch):
        import modules.config as cfg
        from modules.stats.data_io import _skip_nonfeature_cols

        cfg.CLIN_ID_COL = "Patient_ID"
        cfg.SKIP_CLIN_FEATURES = []
        cfg.SPLIT_COL = ""

        df = pd.DataFrame(
            {
                "Patient_ID": [1],
                "PatientId": [1],
                "Pateint_ID": [1],
                "PatientName": ["a"],
                "Name": ["a"],
                "name": ["a"],
                "StudyDate": ["20200101"],
                "Group": ["pos"],
                "Age": [60],
            }
        )
        skipped = _skip_nonfeature_cols(df)
        for col in (
            "Patient_ID",
            "PatientId",
            "Pateint_ID",
            "PatientName",
            "Name",
            "name",
            "StudyDate",
            "Group",
        ):
            assert col in skipped, col
        assert "Age" not in skipped
