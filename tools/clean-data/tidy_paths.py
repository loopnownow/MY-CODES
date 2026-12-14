# -*- coding: utf-8 -*-
"""tidy_paths — 统一路径解析。

合并来源：`lxj_AN/*.py` 里的 `BASE` 常量 + `ssd/ssd_paths.py`。

目录约定（见 `<GROK_ROOT>\\drafting\\lxj_AN\\ref\\AGENTS.md`）::

    脚本   → tools\\clean-data\\                       本包（{CODES}）
    数据   → <GROK_ROOT>\\<阶段>\\<子工程>\\            如 <GROK_ROOT>\\drafting\\lxj_AN
    临时   → <GROK_ROOT> 之外的 {DEL} 根              临时/备份共用根，只搬不删（DEL_ROOT 可覆盖；活 runtime 见 DB_RUNTIME）

ORAD_ROOT（准备中课题根）::

    ZERAD_ROOT → ORAD_ROOT → MS_ORAD_ROOT → <grok>\\drafting（不存在即报错）

子工程根：PROFILE_ENV 环境变量 → 项目 `ref/settings.ini` 的 `PROFILE` 声明（改名免疫）→
`PROFILE_DIRNAME` 兜底表；设了 ORAD_ROOT 类变量时只在该目录下找，
否则在 <grok> 各阶段目录（drafting/pre-submit/…）中查找；找不到或重名即报错。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Optional, Union

_REPO_ROOT = Path(__file__).resolve().parents[2]  # tools/clean-data -> 仓根
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from modules.console.paths import (  # C1: 唯一文档化 lab 默认
    DEFAULT_GROK_ROOT,
    STAGE_ROOT_NAMES,
    stage_root_dirs,
)
GROK_DEFAULT = Path(os.environ.get("GROK_ROOT") or DEFAULT_GROK_ROOT)

#: 准备中课题根目录名（<grok>\drafting）
ORAD_DIRNAME = "drafting"  # was preparing
#: 课题所在的阶段目录（canonical 来自 modules/console/paths.py；旧 in-review 仅读侧兼容）
STAGE_NAMES = (ORAD_DIRNAME, *STAGE_ROOT_NAMES)


def get_orad_root() -> Path:
    """返回准备中课题根目录：环境变量优先，否则 <grok>/drafting（不存在即报错）。"""
    raw = (
        os.environ.get("ZERAD_ROOT")
        or os.environ.get("ORAD_ROOT")
        or os.environ.get("MS_ORAD_ROOT")
    )
    if raw:
        return Path(raw)
    grok = Path(os.environ.get("GROK_ROOT") or GROK_DEFAULT)
    p = grok / ORAD_DIRNAME
    if not p.is_dir():
        raise FileNotFoundError(f"准备中课题根不存在，应为: {p}")
    return p


ORAD_ROOT: Path = get_orad_root()
_ORAD_FROM_ENV = bool(os.environ.get("ZERAD_ROOT") or os.environ.get("ORAD_ROOT") or os.environ.get("MS_ORAD_ROOT"))


def _resolve_grok_root(orad: Path) -> Path:
    explicit = os.environ.get("GROK_ROOT")
    if explicit:
        return Path(explicit)
    return orad.parent if orad.name == ORAD_DIRNAME else orad


GROK_ROOT: Path = _resolve_grok_root(ORAD_ROOT)
#: 全子工程共用的临时/删除区（与 `{DEL}` 对齐；环境变量 DEL_ROOT 可覆盖）。
#: 仅临时/备份/park；活工作默认走 `{RAW}/_lab/db-runtime`（DB_RUNTIME），不得把活路径默认落此处。
DEL_ROOT: Path = Path(os.environ.get("DEL_ROOT") or r"D:\MyProjects\.Del")
#: 历史 `0del` 源表根。`0del` 已于 2026-11 全部并入 `{DEL}` 并退役；脚本不再写死旧布局。
#: 2026-11-13 t20261113l：原默认落在 `{DEL}\_by-project\downloads-ssd-20261108`（暂存区，
#: 会被清理），已把该批 14 件旧源表归位到消费方子工程 `drafting\lxj_ACN\ref\data\_legacy-src-20261108`；
#: 默认改指此处，仍可用环境变量 `LEGACY_SRC_ROOT` 覆盖为任意存放旧源表的目录。
LEGACY_SRC_ROOT: Path = Path(
    os.environ.get("LEGACY_SRC_ROOT")
    or (GROK_ROOT / "drafting" / "lxj_ACN" / "ref" / "data" / "_legacy-src-20261108" / "data")
)


def legacy_src(name: str) -> str:
    """历史 `0del` 源表的绝对路径（`0del` 已退役，仅按遗留归档位解析；不存在的源会被跳过）。"""
    return str(LEGACY_SRC_ROOT / name)

# ── 子工程根目录 ────────────────────────────────────────────────
#: profile → 环境变量名（用户在外部覆盖数据位置）
PROFILE_ENV = {
    "lxj_AN": "LXJ_AN_ROOT",
    "ssd": "SSD_ROOT",
    "ssd_dti_ivim": "SSD_DTI_IVIM_ROOT",
    "ssd_dki": "SSD_DKI_ROOT",
    "yt_RDL": "YT_RDL_ROOT",
    "lxf_PP": "LXF_PP_ROOT",
    "lya_WML": "LYA_WML_ROOT",
    "wkl_UGIB": "WKL_UGIB_ROOT",
    "zyp_OV": "ZYP_OV_ROOT",
}
#: profile → 课题目录名（位于 <grok>\<阶段> 下）
PROFILE_DIRNAME = {
    "lxj_AN": "lxj_AN",
    "ssd": "jfl_SSD_ASL",
    "ssd_dti_ivim": "jfl_SSD_DTI_IVIM",
    "ssd_dki": "jfl_SSD_DKI",
    "yt_RDL": "yt_RDL_DD",
    "lxf_PP": "lxf_RP",  # downsample 源表 lxf_LG.xlsx 在 lxf_RP；产出 lxf_PP.xlsx
    "lya_WML": "lya_WML",
    "wkl_UGIB": "wkl_UGIB",
    "zyp_OV": "zyp_OV",
}


#: 项目 `ref/settings.ini` 里的稳定别名键。项目声明后，改夹名不再需要改代码；
#: 未声明的老题继续走下面的 PROFILE_DIRNAME 兜底表（两张表都留着，声明被删也不致命）。
PROFILE_DECL_KEY = "PROFILE"


def _declared_alias(ini: Path) -> Optional[str]:
    """读 `ref/settings.ini` 的 ``PROFILE = "..."`` 声明；无声明或不可读返回 None。

    只需一行文本，故不 import 算法库（本模块保持独立）。
    """
    try:
        text = ini.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        m = re.match(r"\s*" + PROFILE_DECL_KEY + r"\s*=\s*(.+?)\s*$", line)
        if m:
            return m.group(1).strip().strip('"').strip("'")
    return None


def declared_project_root(profile: str, roots: list[Path]) -> list[Path]:
    """在给定阶段根下，找出 `ref/settings.ini` 申报了该 profile 的课题根（改名免疫）。"""
    hits: list[Path] = []
    for r in roots:
        if not r.is_dir():
            continue
        for ini in sorted(r.glob("*/ref/settings.ini")):
            if _declared_alias(ini) == profile:
                hits.append(ini.parent.parent)
    return hits


def _stage_roots() -> list[Path]:
    """搜课题目录用的阶段根：ORAD 覆盖时只查该根，否则查各阶段目录（含旧 in-review，读兼容）。"""
    if _ORAD_FROM_ENV:
        return [ORAD_ROOT]
    # canonical stages + legacy in-review dirs still on disk (read compat, t1817u)
    return stage_root_dirs(GROK_ROOT, include_drafting=True)


def project_root(profile: str) -> Path:
    """子工程根目录：环境变量 → 项目 `PROFILE` 声明 → `PROFILE_DIRNAME` 兜底表（找不到/重名即报错）。"""
    key = PROFILE_ENV.get(profile)
    if key:
        raw = os.environ.get(key)
        if raw:
            return Path(raw)
    roots = _stage_roots()
    declared = declared_project_root(profile, roots)
    if len(declared) > 1:
        raise FileNotFoundError(f"profile 声明重名: {profile} → {', '.join(str(h) for h in declared)}")
    if declared:
        return declared[0]
    if profile not in PROFILE_DIRNAME:
        raise KeyError(f"unknown profile: {profile!r} (known: {sorted(PROFILE_DIRNAME)})")
    name = PROFILE_DIRNAME[profile]
    hits = [r / name for r in roots if (r / name).is_dir()]
    if not hits:
        raise FileNotFoundError(f"课题目录不存在: {name}（已查 {', '.join(str(r) for r in roots)}）")
    if len(hits) > 1:
        raise FileNotFoundError(f"课题目录重名: {name} → {', '.join(str(h) for h in hits)}")
    return hits[0]


def source_dir(profile: str) -> Path:
    """原始文件目录：``<子工程根>/ref``。"""
    return project_root(profile) / "ref"


def del_path(*parts: Union[str, Path]) -> Path:
    """``D:\\MyProjects\\.Del\\<parts...>``（DEL_ROOT 下按 parts 逐级拼接）。"""
    p = DEL_ROOT
    for x in parts:
        p = p / str(x)
    return p


def ensure_dir(path: Path, dry_run: bool = False) -> Path:
    if not dry_run:
        path.mkdir(parents=True, exist_ok=True)
    return path


def backup_to_del(
    src: Union[str, Path],
    name: Optional[str] = None,
    subdir: Optional[str] = None,
    move: bool = False,
    overwrite: bool = False,
) -> Optional[Path]:
    r"""把文件搬到/复制到 `{DEL}`（`DEL_ROOT`，默认 `<lab_root>\.Del`）。默认「仅首次备份」，已存在则原样保留。

    与旧 `ssd/impute_ssd_dti_ivim.py` 的 ``BACKUP`` 语义一致：重复运行不会
    覆盖第一次的备份（那才是插补前的原始态）。

    Returns
    -------
    Path | None
        目标路径；``src`` 不存在或已存在同名备份且非 overwrite 时返回 None。
    """
    src = Path(src)
    if not src.exists():
        return None
    dst_dir = del_path(subdir) if subdir else DEL_ROOT
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / (name or src.name)
    if dst.exists() and not overwrite:
        return None
    if move:
        shutil.move(str(src), str(dst))
    else:
        shutil.copy2(src, dst)
    return dst
