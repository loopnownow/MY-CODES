# -*- coding: utf-8 -*-
"""t2777u: agreement gold survives SKIP-drop via cox_clin + CLIN_LEVEL_MAPS decode."""
from __future__ import annotations

import pandas as pd

from modules.stats import data_io as dio
from modules.stats import reader_agreement as ra


def test_decode_clin_level_maps_restores_reader_labels(monkeypatch):
    monkeypatch.setattr(
        dio,
        "CLIN_LEVEL_MAPS",
        {"D1_woAI": {0.0: "AK", 1.0: "BCC", 2.0: "CN"}},
        raising=False,
    )
    clin = pd.DataFrame(
        {
            "files": ["a.jpg", "b.jpg", "c.jpg"],
            "Pathology": ["BCC", "CN", "AK"],
            "D1_woAI": [1.0, 2.0, 0.0],
        }
    )
    out = ra.decode_clin_level_maps(clin)
    assert out["D1_woAI"].tolist() == ["BCC", "CN", "AK"]
    assert out["Pathology"].tolist() == ["BCC", "CN", "AK"]


def test_run_reader_agreement_after_decode_matches_strings(monkeypatch):
    monkeypatch.setattr(
        dio,
        "CLIN_LEVEL_MAPS",
        {"D1_woAI": {0.0: "SCC", 1.0: "BCC"}},
        raising=False,
    )
    clin = pd.DataFrame(
        {
            "files": [f"{i}.jpg" for i in range(6)],
            "Pathology": ["SCC", "BCC", "SCC", "BCC", "SCC", "BCC"],
            "D1_woAI": [0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        }
    )
    circles = [
        {
            "name": "A",
            "gold_col": "Pathology",
            "reader_cols": ["D1_woAI"],
            "exclude_flag_col": "",
            "paired": False,
        }
    ]
    info = ra.run_reader_agreement(
        clin,
        circles=circles,
        id_col="files",
        n_boot=20,
        seed=1,
        train_ratio=1.0,
        load_exclusion=False,
    )
    met = info["circles"]["A"]["readers"]["D1_woAI"]
    assert met["n"] == 6
    assert met["accuracy"] == 5 / 6
