"""t2679u: new-project LABEL_COL follows the ID column; implicit skip list."""
from __future__ import annotations

import pandas as pd

from modules.tests.test_config_defaults import _fresh_modules_under


def test_label_col_default_follows_id_column(tmp_path, monkeypatch):
    with _fresh_modules_under(tmp_path, monkeypatch):
        from modules import config as cfg
        from modules.config.defaults import DEFAULT_SETTINGS

        assert DEFAULT_SETTINGS["LABEL_COL"] == "Patient_ID"
        assert DEFAULT_SETTINGS["LABEL_COL"] == DEFAULT_SETTINGS["CLIN_ID_COL"]
        assert DEFAULT_SETTINGS["LABEL_COL"] != "Name"
        assert getattr(cfg, "LABEL_COL", None) == "Patient_ID"


def test_skip_nonfeature_cols_independent_of_label_default(tmp_path, monkeypatch):
    with _fresh_modules_under(tmp_path, monkeypatch):
        import modules.config as cfg
        from modules.stats.data_io import _skip_nonfeature_cols

        cfg.LABEL_COL = "Patient_ID"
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
