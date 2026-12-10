"""运行回执 — 记录规范 v0.2（{RULES} core/run-receipt.md），已启用门禁。

只记录事实：谁、用什么代码与配置、吃什么输入、产出什么。
门禁：必填字段缺失（`validate_receipt()`）即判本次运行失败——`main()` 把 exit code 置 1；
「拿不到」的字段允许写 null，但必须在 note 里说明，不算缺字段。
回执模块自身崩溃同样算失败（宁可红，不可静默丢账）。

落点：唯一结果夹时写进该结果夹；多结局 / 多配对（多个结果夹）或无结果夹时写
``<工程>/ref/pipeline/run-receipt-<YYYYMMDD-HHMMSS>.json``。一次进程一份，
多个结局在 ``outputs[].outcome`` 里区分，不按 outcome 拆文件。``--dry-run`` 不写。

配置：无。工程根按 ``RAD_PROJECT`` 或 cwd 解析（``modules.config.ini_io.resolve_project_dir``）。

用法：
    ``run_pipeline`` 建好 ``RunStatus`` 后调 ``track(run_status)``；
    ``main`` 的 ``finally`` 里调 ``emit_run_receipt(started_at=...)`` 一次。
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TZ = timezone(timedelta(hours=8))
PREFIX = "run-receipt-"
CONFIG_KEYS = ("SEED", "TRAIN_RATIO", "SPLIT_COL", "VAL_MODE")
OUTPUT_KIND = {
    ".xlsx": "table",
    ".csv": "table",
    ".png": "figure",
    ".html": "report",
    ".pdf": "report",
}
SKIP_SUFFIXES = (".bak", ".bk")
SKIP_PREFIXES = ("~$", "_tmp")
# RunStatus 内部状态 → 回执 status
STATUS_MAP = {"OK": "ok", "INCOMPLETE": "partial", "FAILED": "failed"}
_STATUS_ORDER = {"ok": 0, "partial": 1, "failed": 2}

_tracked: List[Any] = []
_last_missing: List[str] = []
STATUSES = {"ok", "partial", "failed"}


def track(status: Any) -> None:
    """登记本进程的 RunStatus 账本；进程结束汇总成 status / status_reason。"""
    _tracked.append(status)


def reset_tracking() -> None:
    """清空登记与门禁结果（测试用）。"""
    _tracked.clear()
    _last_missing.clear()


def incomplete_fields() -> List[str]:
    """最近一次回执的缺字段清单；空列表表示过门（v0.2 门禁）。"""
    return list(_last_missing)


def gate_exit_code(code: int) -> int:
    """把回执门禁并进进程退出码：已有非零码保持，缺字段则至少 1。"""
    if code:
        return code
    return 1 if _last_missing else 0


def validate_receipt(record: Dict[str, Any]) -> List[str]:
    """v0.2 门禁判据：返回缺失或不可信的必填字段，空列表即过门。

    「拿不到就写 null + note」的字段不在这里判死（规范 §1 允许），
    但 note 必须写；真缺失（路径、哈希、种子来源、时间戳、状态）一律算缺。
    """
    missing: List[str] = []
    if not str(record.get("task") or "").strip():
        missing.append("task")
    codes = record.get("codes") or {}
    for key in ("version", "modules_dir"):
        if not str(codes.get(key) or "").strip():
            missing.append(f"codes.{key}")
    if "canonical" not in codes or codes.get("canonical") is None:
        missing.append("codes.canonical")
    config = record.get("config") or {}
    if not str(config.get("path") or "").strip():
        missing.append("config.path")
    if not str(config.get("sha256") or "").strip():
        missing.append("config.sha256")
    keys = config.get("keys") or {}
    for key in CONFIG_KEYS:
        if key not in keys:
            missing.append(f"config.keys.{key}")
    seed = record.get("seed") or {}
    if not str(seed.get("source") or "").strip():
        missing.append("seed.source")
    inputs = record.get("inputs") or []
    if not inputs:
        missing.append("inputs")
    for index, entry in enumerate(inputs):
        if not str(entry.get("path") or "").strip():
            missing.append(f"inputs[{index}].path")
        elif not str(entry.get("sha256") or "").strip() and not str(entry.get("note") or "").strip():
            missing.append(f"inputs[{index}].sha256或note")
    status = str(record.get("status") or "")
    if status not in STATUSES:
        missing.append("status")
    elif status == "ok" and not (record.get("outputs") or []):
        missing.append("outputs")
    for key in ("started_at", "finished_at"):
        if not str(record.get(key) or "").strip():
            missing.append(key)
    return missing


def _cfg() -> Any:
    from modules import config as cfg

    return cfg


def _sha256(path: Path) -> Optional[str]:
    try:
        if not path.is_file():
            return None
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception:
        return None


def _size(path: Path) -> Optional[int]:
    try:
        return path.stat().st_size if path.is_file() else None
    except Exception:
        return None


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).isoformat(timespec="seconds")


def _json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _table_rows(path: Path, sheet: str = "") -> Optional[int]:
    """数据行数（不含表头）；读不到返回 None。sheet 空则用 CLIN_SHEET，再回退首个有数据的 sheet。"""
    try:
        if not path.is_file():
            return None
        suffix = path.suffix.lower()
        if suffix == ".csv":
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                return max(0, sum(1 for _ in fh) - 1)
        if suffix not in {".xlsx", ".xlsm"}:
            return None
        from modules.utils.xlsx_sheet import workbook_info

        info = workbook_info(path)
        wanted = [
            sheet,
            str(getattr(_cfg(), "CLIN_SHEET", "") or ""),
        ]
        by_name = {item["name"]: item.get("n_rows") for item in info}
        for name in wanted:
            if name and by_name.get(name):
                return int(by_name[name])
        for item in info:
            if item.get("n_rows"):
                return int(item["n_rows"])
        return None
    except Exception:
        return None


def _codes() -> Dict[str, Any]:
    try:
        from modules import __version__ as version
        from modules.provenance import collect

        rec = collect(Path(__file__).resolve().parent, version=version)
        return {
            "version": _json_safe(rec.get("version")),
            "commit": _json_safe(rec.get("commit")) or None,
            "modules_dir": _json_safe(rec.get("modules_dir")),
            "canonical": bool(rec.get("canonical")),
        }
    except Exception as exc:
        return {
            "version": None,
            "commit": None,
            "modules_dir": None,
            "canonical": None,
            "note": f"provenance unavailable: {exc}",
        }


def _settings_path() -> Tuple[Path, str]:
    from modules.config.ini_io import find_settings_ini, resolve_project_dir

    proj = resolve_project_dir()
    hit = find_settings_ini()
    path = Path(hit) if hit is not None else Path(proj) / "ref" / "settings.ini"
    text = ""
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8-sig", errors="replace")
    except Exception:
        text = ""
    return path, text


def _config_entry(path: Path) -> Dict[str, Any]:
    cfg = _cfg()
    return {
        "path": str(path),
        "sha256": _sha256(path),
        "keys": {key: _json_safe(getattr(cfg, key, None)) for key in CONFIG_KEYS},
    }


def _seed_entry(ini_text: str) -> Dict[str, Any]:
    value = getattr(_cfg(), "SEED", None)
    if value is None:
        return {"value": None, "source": "unset"}
    in_ini = bool(re.search(r"^\s*SEED\s*=", ini_text, re.M))
    return {"value": _json_safe(value), "source": "config" if in_ini else "code default"}


def _input_entries() -> List[Dict[str, Any]]:
    cfg = _cfg()
    clin_sheet_default = str(getattr(cfg, "CLIN_SHEET", "") or "")
    ext_sheet_default = str(getattr(cfg, "EXTERNAL_CLIN_SHEET", "") or clin_sheet_default)
    specs: List[Tuple[str, str]] = [
        (str(getattr(cfg, "INPUT", "") or "").strip(), clin_sheet_default),
        (str(getattr(cfg, "EXTERNAL_FILE", "") or "").strip(), ext_sheet_default),
    ]
    for spec in getattr(cfg, "EXTERNAL_TESTS", None) or []:
        if isinstance(spec, dict):
            sheet = str(spec.get("clin_sheet") or ext_sheet_default)
            specs.append((str(spec.get("file") or "").strip(), sheet))
    entries: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw, sheet in specs:
        if not raw or raw in seen:
            continue
        seen.add(raw)
        path = Path(raw)
        exists = path.is_file()
        entry: Dict[str, Any] = {
            # 落绝对路径：回执要能独立定位被吃的那份输入；找不到时保留配置里的原样
            "path": str(path.resolve()) if exists else str(path),
            "sha256": _sha256(path),
            "bytes": _size(path),
            "rows": _table_rows(path, sheet),
        }
        if not exists:
            entry["note"] = "file not found at receipt time"
        entries.append(entry)
    return entries


def _scan_dir(out_dir: Path, outcome: str, seen: set[str]) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if not out_dir.is_dir():
        return entries
    candidates = list(out_dir.iterdir())
    png_dir = out_dir / "PNG"
    if png_dir.is_dir():
        candidates.extend(png_dir.iterdir())
    for path in sorted(candidates):
        try:
            if not path.is_file():
                continue
            name = path.name
            if name.startswith(SKIP_PREFIXES) or name.lower().endswith(SKIP_SUFFIXES):
                continue
            if name.startswith(PREFIX) or "- copy" in name or "副本" in name:
                continue
            kind = OUTPUT_KIND.get(path.suffix.lower())
            if kind is None:
                continue
            key = str(path.resolve())
            if key in seen:
                continue
            seen.add(key)
            entries.append({
                "path": str(path.resolve()),
                "sha256": _sha256(path),
                "bytes": _size(path),
                "kind": kind,
                "outcome": outcome,
            })
        except Exception:
            continue
    return entries


def _output_entries() -> List[Dict[str, Any]]:
    targets: List[Tuple[Path, str]] = []
    try:
        from modules.stats.report import written_results_html

        targets = [
            (Path(str(item.get("out_dir") or "")), str(item.get("outcome") or ""))
            for item in written_results_html()
            if item.get("out_dir")
        ]
    except Exception:
        targets = []
    if not targets:
        out_dir = _configured_out_dir()
        if out_dir is not None:
            targets = [(out_dir, "")]
    entries: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for out_dir, outcome in targets:
        entries.extend(_scan_dir(out_dir, outcome, seen))
    return entries


def _configured_out_dir() -> Optional[Path]:
    out_dir = str(getattr(_cfg(), "OUT_DIR", "") or "").strip()
    return Path(out_dir) if out_dir else None


def _result_dirs() -> List[Path]:
    """本次已写出的结果夹（去重、按序）；没有结果页时退回 OUT_DIR。"""
    dirs: List[Path] = []
    try:
        from modules.stats.report import written_results_html

        for item in written_results_html():
            raw = str(item.get("out_dir") or "").strip()
            if not raw:
                continue
            path = Path(raw)
            if path.is_dir() and path not in dirs:
                dirs.append(path)
    except Exception:
        dirs = []
    if not dirs:
        out_dir = _configured_out_dir()
        if out_dir is not None and out_dir.is_dir():
            dirs = [out_dir]
    return dirs


def _receipt_dir() -> Path:
    """回执落点：唯一结果夹时落该夹；多结局 / 多配对或无结果夹落 ref\\pipeline。"""
    dirs = _result_dirs()
    if len(dirs) == 1:
        return dirs[0]
    from modules.config.ini_io import project_pipeline_dir

    return Path(project_pipeline_dir())


def _env_entry() -> Dict[str, Any]:
    packages: Dict[str, Optional[str]] = {}
    try:
        from importlib import metadata

        for name in ("numpy", "pandas", "scipy", "scikit-learn", "matplotlib", "statsmodels"):
            try:
                packages[name] = metadata.version(name)
            except Exception:
                packages[name] = None
    except Exception:
        packages = {}
    return {"python": platform.python_version(), "packages": packages}


def _status_summary() -> Tuple[str, str]:
    status = "ok"
    names: List[str] = []
    for tracked in _tracked:
        try:
            record = tracked.as_dict()
        except Exception:
            continue
        mapped = STATUS_MAP.get(str(record.get("status") or "").upper(), "partial")
        if _STATUS_ORDER[mapped] > _STATUS_ORDER[status]:
            status = mapped
        for failure in record.get("failures") or []:
            name = str(failure.get("name") or "?")
            if name not in names:
                names.append(name)
    return status, ("failures: " + ", ".join(names)) if names else ""


def _task_name() -> str:
    try:
        from modules.config.ini_io import resolve_project_dir

        return Path(resolve_project_dir()).name or "pipeline"
    except Exception:
        return "pipeline"


def build_receipt(
    *,
    started_at: float,
    finished_at: Optional[float] = None,
    failed: bool = False,
) -> Dict[str, Any]:
    """组装一份回执（不落盘）；字段对齐 run-receipt.md §1。"""
    settings_path, ini_text = _settings_path()
    status, reason = _status_summary()
    if failed:
        status = "failed"
        reason = reason or "unhandled exception in main"
    return {
        "task": _task_name(),
        "fine_ids": [],
        "codes": _codes(),
        "config": _config_entry(settings_path),
        "seed": _seed_entry(ini_text),
        "inputs": _input_entries(),
        "outputs": _output_entries(),
        "env": _env_entry(),
        "started_at": _iso(started_at),
        "finished_at": _iso(finished_at if finished_at is not None else started_at),
        "status": status,
        "status_reason": reason,
    }


def emit_run_receipt(
    *,
    started_at: float,
    finished_at: Optional[float] = None,
    failed: bool = False,
) -> Optional[Path]:
    """写一份回执并打印落点；任何异常只 warn，不阻断、不改 exit code。"""
    try:
        from modules.config.ini_io import project_pipeline_dir
        from modules.utils import dry_run

        _last_missing.clear()
        if dry_run.enabled():
            return None
        record = build_receipt(started_at=started_at, finished_at=finished_at, failed=failed)
        _last_missing.extend(validate_receipt(record))
        stamp = datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
        name = f"{PREFIX}{stamp}.json"
        target = _receipt_dir() / name
        try:
            _write(target, record)
        except OSError:
            # 结果夹不可写时退回 ref\pipeline，不让回执默默消失
            target = Path(project_pipeline_dir()) / name
            _write(target, record)
        print(f"  ◆ run-receipt: {target}", flush=True)
        if _last_missing:
            print(
                "  ⚠ run-receipt INCOMPLETE（v0.2 门禁）: " + ", ".join(_last_missing),
                flush=True,
            )
        return target
    except Exception as exc:
        print(f"  ⚠ run-receipt skipped: {exc}", flush=True)
        _last_missing.append("receipt")
        return None


def _write(target: Path, record: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
