"""排除名单的 ID 匹配：数字后缀即 ID 本体的编号不得塌成整队列（回归）。

实案（yt_RDL_DD，2026-12-14）：名单写 `zjl_CT_GW_0013` 时，名单侧 key 含
`_norm_patient_id` 剥掉 `_0013` 后的 `zjlctgw`，与队列表里**每个** zjl ID 的行侧 key
相同 → 259 例外验整队被剔。修正后名单侧保留原文数字后缀（人级匹配仍靠行侧的人级 key）。
"""
from __future__ import annotations

import pandas as pd
import pytest

from modules.stats import data_io
from modules.stats.data_io import (
    _EXCLUDE_CACHE,
    _row_id_is_excluded,
    apply_sample_exclusion,
    load_exclude_id_keys,
)


def _settings(**over) -> dict:
    base = {
        "DO_EXCLUDE_SAMPLES": True,
        "EXCLUDE_FILE": "",
        "EXCLUDE_SHEET": "exc",
        "EXCLUDE_COL": "exc",
        "EXCLUDE_ROW": "",
        "EXCLUDE_IDS": [],
    }
    base.update(over)
    return base


def _write(tmp_path, col, ids):
    path = tmp_path / "exc.xlsx"
    pd.DataFrame({col: list(ids)}).to_excel(path, sheet_name="exc", index=False)
    return str(path)


def test_numeric_suffix_ids_are_not_collapsed(tmp_path):
    """名单写一个 zjl 编号：只剔该例，绝不连带同族。"""
    f = _write(tmp_path, "exc", ["zjl_CT_GW_0013"])
    _EXCLUDE_CACHE.clear()
    keys = load_exclude_id_keys(None, _settings(EXCLUDE_FILE=f))
    assert _row_id_is_excluded("zjl_CT_GW_0013", keys)
    assert not _row_id_is_excluded("zjl_CT_GW_0014", keys)
    assert not _row_id_is_excluded("zjl_CT_GW_0196", keys)
    assert not _row_id_is_excluded("zjl_CT_GW_0202", keys)


def test_exclude_ids_hard_list_uses_the_same_rule():
    _EXCLUDE_CACHE.clear()
    keys = load_exclude_id_keys(
        None, _settings(EXCLUDE_IDS=["zjl_CT_GW_0127"]),
    )
    assert _row_id_is_excluded("zjl_CT_GW_0127", keys)
    assert not _row_id_is_excluded("zjl_CT_GW_0128", keys)


def test_person_level_entry_still_matches_all_nodules():
    """名单写人级字符串（无数字）→ 该人各结节都命中。"""
    _EXCLUDE_CACHE.clear()
    keys = load_exclude_id_keys(None, _settings(EXCLUDE_IDS=["cao xiao hong"]))
    assert _row_id_is_excluded("cao xiao hong 1", keys)
    assert _row_id_is_excluded("cao xiao hong 2", keys)
    assert not _row_id_is_excluded("cao xiao ming 1", keys)


def test_numbered_entry_does_not_spread_to_siblings():
    """名单写「cao xiao hong 1」→ 不连带「cao xiao hong 2」。"""
    _EXCLUDE_CACHE.clear()
    keys = load_exclude_id_keys(None, _settings(EXCLUDE_IDS=["cao xiao hong 1"]))
    assert _row_id_is_excluded("cao xiao hong 1", keys)
    assert not _row_id_is_excluded("cao xiao hong 2", keys)


def test_apply_sample_exclusion_drops_only_listed_rows(tmp_path, monkeypatch):
    """集成：259 例里只剔名单上的那几例，其余行数/顺序保持。"""
    ids = [f"zjl_CT_GW_{i:04d}" for i in (13, 32, 51, 127, 158, 171, 196, 202)]
    base = [f"zjl_CT_GW_{i:04d}" for i in range(1, 31)]
    all_ids = sorted(set(base) | set(ids))          # 37 例，其中 8 例在名单上
    f = _write(tmp_path, "exc", ids)
    _EXCLUDE_CACHE.clear()
    monkeypatch.setattr(data_io.cfg, "DO_EXCLUDE_SAMPLES", True, raising=False)
    monkeypatch.setattr(data_io.cfg, "EXCLUDE_FILE", f, raising=False)
    monkeypatch.setattr(data_io.cfg, "EXCLUDE_SHEET", "exc", raising=False)
    monkeypatch.setattr(data_io.cfg, "EXCLUDE_COL", "exc", raising=False)
    monkeypatch.setattr(data_io.cfg, "EXCLUDE_ROW", "", raising=False)
    monkeypatch.setattr(data_io.cfg, "EXCLUDE_IDS", [], raising=False)

    rad = pd.DataFrame({"Patient_ID": all_ids, "f1": range(len(all_ids))})
    clin = pd.DataFrame({
        "Patient_ID": all_ids,
        "Group": [i % 2 for i in range(len(all_ids))],
    })
    rad2, clin2 = apply_sample_exclusion(rad, clin, stage="test")
    assert len(rad2) == len(all_ids) - len(ids)
    assert len(clin2) == len(all_ids) - len(ids)
    assert not set(ids) & set(rad2["Patient_ID"])
    assert list(rad2["Patient_ID"]) == [
        x for x in all_ids if x not in set(ids)
    ]


def test_exclude_cache_is_per_spec(tmp_path):
    """cache key 不同 → 不串味（同一函数两次不同名单）。"""
    f1 = _write(tmp_path, "exc", ["A_0001"])
    f2 = tmp_path / "exc2.xlsx"
    pd.DataFrame({"exc": ["A_0002"]}).to_excel(f2, sheet_name="exc", index=False)
    _EXCLUDE_CACHE.clear()
    k1 = load_exclude_id_keys(None, _settings(EXCLUDE_FILE=f1))
    k2 = load_exclude_id_keys(None, _settings(EXCLUDE_FILE=str(f2)))
    assert _row_id_is_excluded("A_0001", k1) and not _row_id_is_excluded("A_0002", k1)
    assert _row_id_is_excluded("A_0002", k2) and not _row_id_is_excluded("A_0001", k2)
