"""Golden coverage 场景的确定性夹具生成（工作簿不进仓，跑时写进临时工作区）。

场景
----
fallback : 复用 `test.xlsx`（与 main 场景同一份数据），只靠 settings 关掉联合模型段，
           让 `_combined_fallback` 这条无联合模型回退被真正执行。
branches : `test.xlsx` 的 cln 追加 `Subgroup` / `OS_months` / `Pathology` / `Reader_A` /
           `Reader_B`，另生成外验表 `external.xlsx`（cln + rad 同列），用来真正跑到
           `_combined_validate` 的亚组 / 外验两条分支与 survival / cox / reader 相路径。

配置
----
SEED 固定全部随机量。改动本文件的生成逻辑等于改基线，必须同时 `--refresh` 两个场景的
golden，否则对拍会红。

说明
----
`external.xlsx` 取自主表后半段 80 行并重编 ID（EXT###）。这是**覆盖夹具**，不是独立
外验研究的真实设计；它只保证外验分支有合法的输入形状与列域。
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261211
MAIN_WORKBOOK = Path(__file__).resolve().parent / "test.xlsx"
EXT_N = 80
GOLD_CATEGORIES = ("SCC", "BCC", "AK")
READER_FLIP_RATE = 0.2


def _read_sheets(path: Path) -> dict[str, pd.DataFrame]:
    book = pd.ExcelFile(path)
    return {name: book.parse(name) for name in book.sheet_names}


def _write_sheets(path: Path, sheets: dict[str, pd.DataFrame]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)


def build_fallback(workdir: Path) -> None:
    """fallback 场景沿用主表数据，只换配置。"""
    workdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(MAIN_WORKBOOK, workdir / "test.xlsx")


def _add_branch_columns(clin: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    n = len(clin)
    out = clin.copy()
    # 专用行标识：临床建模帧会强制丢掉 CLIN_ID_COL（Patient_ID），
    # 读者一致性却要一个仍在 clin 里的 id 列，故单列一份 CaseID。
    out["CaseID"] = out["Patient_ID"].astype(str)
    out["Subgroup"] = np.where(np.arange(n) % 2 == 0, "S1", "S2")
    out["OS_months"] = np.round(rng.uniform(3.0, 60.0, n), 1)
    gold = rng.choice(np.asarray(GOLD_CATEGORIES), n)
    out["Pathology"] = gold
    for col in ("Reader_A", "Reader_B"):
        values = gold.copy()
        flip = rng.random(n) < READER_FLIP_RATE
        values[flip] = rng.choice(np.asarray(GOLD_CATEGORIES), int(flip.sum()))
        out[col] = values
    return out


def _external_tables(sheets: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """从主表尾段取 EXT_N 行，重编 ID，保持列域与列序。"""
    clin = sheets["cln"].tail(EXT_N).reset_index(drop=True).copy()
    rad = sheets["rad"].tail(EXT_N).reset_index(drop=True).copy()
    ids = [f"EXT{i:03d}" for i in range(1, len(clin) + 1)]
    clin["Patient_ID"] = ids
    rad["Patient_ID"] = ids
    return {"cln": clin, "rad": rad}


def build_branches(workdir: Path) -> None:
    """branches 场景：亚组 / 外验 / 生存 / 读者列。"""
    workdir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    sheets = _read_sheets(MAIN_WORKBOOK)
    sheets["cln"] = _add_branch_columns(sheets["cln"], rng)
    _write_sheets(workdir / "test.xlsx", sheets)
    _write_sheets(workdir / "external.xlsx", _external_tables(sheets))


BUILDERS = {"fallback": build_fallback, "branches": build_branches}


def build(kind: str, workdir: Path) -> None:
    if kind not in BUILDERS:
        raise SystemExit(f"unknown fixture builder: {kind!r}")
    BUILDERS[kind](workdir)
