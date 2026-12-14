"""
modules.pipeline — 主管线
═══════════════════════════════════════════════════════════════════
三层架构（All → Train → Test）：
    1. ALL   — 全队列仅 Baseline Table 1
    2. TRAIN — 组学（LASSO 或 Logistic）+ clin_select（训练集拟合）
    3. TEST  — 复用 TRAIN 特征；内部 / 亚组 / 外部验证各自决定套公式、锁定阈值或重拟合。
              组学 Logistic 在「重新拟合」时锁定入选特征和训练集预处理参数（RAD_NORMALIZE 控制是否 z-score），只重估系数。
    4. COMBINED — Nomogram / ROC / Cal / DCA / NRI
    5. Advanced + Results{子项目}.html

结构（三层，单向依赖）：
    引擎原语（RunStatus / 分数与模型 / run_analysis / NRI 与验证切点解析）→ modules.pipeline_core
    流程步骤（12 个 phase + 联合模型主路径）→ modules.pipeline_phases
    本文件只留 CLI / main / console overlay / 结局与配对解析 / 薄编排
    单向依赖：modules.pipeline → modules.pipeline_phases → modules.pipeline_core

运行（在项目根目录）：
    python -m modules.pipeline
    python -m modules.pipeline --input pipeline_data.xlsx
    # 日志默认 UTF-8 写入 ref/pipeline/pipeline_run.log（勿再用 PowerShell Tee-Object，易中文乱码）
    python -m modules.pipeline --log ref/pipeline/pipeline_run.log
    python -m modules.pipeline --no-log

配置：工程根目录 settings.ini
算法：<repo root>/modules
═══════════════════════════════════════════════════════════════════
"""

from __future__ import annotations
import argparse
import io
import os
import sys
import time
from functools import partial
from pathlib import Path
from typing import Optional, TextIO

import pandas as pd

from modules import config as cfg
from modules import receipt

from modules.config.ini_io import project_pipeline_dir
from modules.stats import data_io
from modules.stats import clinical as clin_select
from modules.stats.report import (
    clear_written_results_html,
    generate_multi_outcome_summary_html,
)
from modules.stats.val_mode import (
    resolve_val_mode,
    val_mode_label,
)

from modules.pipeline_core import (
    RunStatus,
    _parse_pairwise,
    _apply_train_radscore,
    _merged_roc_models,
    _overlay_unknown_keys,
    _subgroup_eval_mode,
    empty_radiomics_result,
    run_analysis,
)

from modules.pipeline_phases import (
    PipelineContext,
    phase_apply_radscore_all,
    phase_emit_results,
    phase_correlation,
    phase_combined_models,
    phase_false_classification,
    phase_false_classification_external,
    phase_figure_panels,
    phase_load_external,
    phase_advanced,
    phase_assoc,
    phase_load_test,
    phase_reader_agreement,
    phase_summary,
    phase_survival,
)



class _TeeTextIO(io.TextIOBase):
    """同时写入控制台与日志文件（UTF-8），避免 PowerShell Tee-Object 中文乱码。"""

    def __init__(self, *streams: TextIO):
        self._streams = streams

    def write(self, s: str) -> int:  # type: ignore[override]
        if not s:
            return 0
        n = 0
        for st in self._streams:
            try:
                n = st.write(s)
                st.flush()
            except Exception as e:
                # best-effort tee: one stream may be closed; keep the other
                sys.__stderr__.write(f"  ⚠ tee write: {e}\n")
        return n if n else len(s)

    def flush(self) -> None:  # type: ignore[override]
        for st in self._streams:
            try:
                st.flush()
            except Exception as e:
                sys.__stderr__.write(f"  ⚠ tee flush: {e}\n")

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return "utf-8"

    def isatty(self) -> bool:  # type: ignore[override]
        try:
            return bool(self._streams[0].isatty())
        except Exception:
            return False


def _configure_stdio_utf8() -> None:
    """Windows 控制台尽量用 UTF-8，减少打印中文时的替换符。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception as e:
            sys.__stderr__.write(f"  ⚠ stdio utf8 reconfigure: {e}\n")
    # 子进程 / 部分库读取该环境变量
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def _default_run_log_path() -> str:
    """Default run log: <project>/ref/pipeline/pipeline_run.log (layout SSOT)."""
    try:
        return str(project_pipeline_dir() / "pipeline_run.log")
    except OSError as e:
        print(f"  ⚠ 无法创建 ref/pipeline/，改用相对路径: {e}", flush=True)
        return os.path.join("ref", "pipeline", "pipeline_run.log")


def _attach_run_log(log_path: str) -> TextIO:
    """
    将 stdout/stderr 双写到 UTF-8-SIG 日志文件（带 BOM，Windows 记事本可正确打开）。
    返回已打开的文件对象，调用方负责 close。
    """
    _configure_stdio_utf8()
    log_path = os.path.abspath(log_path)
    parent = os.path.dirname(log_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    log_f = open(log_path, "w", encoding="utf-8-sig", newline="\n", buffering=1)
    sys.stdout = _TeeTextIO(sys.__stdout__, log_f)  # type: ignore[assignment]
    sys.stderr = _TeeTextIO(sys.__stderr__, log_f)  # type: ignore[assignment]
    print(f"  ◆ Run log (UTF-8): {log_path}", flush=True)
    return log_f




def run_pipeline(input_file: Optional[str] = None) -> None:
    """执行完整管线：All / Train / Test / Combined / Correlation / HTML 报告。"""
    input_file = input_file or cfg.INPUT
    cfg.ensure_output_dirs()
    run_status = RunStatus()
    receipt.track(run_status)
    for key in list(_overlay_unknown_keys):
        run_status.warn(
            f"overlay:{key}",
            f"unknown overlay key {key!r} was ignored",
            critical=False,
        )

    data = data_io.load_data(file=input_file, ratio=cfg.TRAIN_RATIO, seed=cfg.SEED)

    print("\n" + "━" * 70)
    print("LAYER: ALL DATA — 总表 only")
    print("━" * 70)
    base_clin = getattr(data, "baseline_clin", None)
    base_grp = getattr(data, "baseline_group", None)
    if base_clin is not None and base_grp is not None and len(base_clin) and len(base_grp):
        # 选两组时建模队列已筛成阳/阴；总表仍用筛前全水平。
        # ≥3 个原始水平时一律 ANOVA + Fisher LSD，不看选两组 / 全部组 / 全部两两。
        from modules.stats.clinical import build_table1_by_groups
        n_levels = len({str(x).strip() for x in base_grp if str(x).strip() and str(x).strip().lower() != "nan"})
        tbl_all = build_table1_by_groups(base_clin, base_grp)
        print(
            f"  总表: {len(tbl_all)} rows  levels={sorted(set(map(str, base_grp)))}  "
            f"pairwise={'ANOVA+LSD' if n_levels >= 3 else 'off'}"
        )
        clin_all = clin_select.ClinSelectResult(
            features=[],
            uni_res=pd.DataFrame(),
            table1=tbl_all,
            clinscore=None,
            model=None,
        )
    else:
        clin_all = clin_select.select_clinical(
            data.all.clin, data.all.label, data.all.group,
            force_inter_features=cfg.FORCE_INTER_FEATURES,
            force_remove_features=cfg.FORCE_REMOVE_FEATURES,
            p_threshold=cfg.TABLE1_P_THRESHOLD,
            dataset_label="all",
            table1_only=True,
        )
    res_all = {"clin": clin_all, "rad": empty_radiomics_result()}

    val_mode = resolve_val_mode()
    subgroup_results: list = []
    print(f"  VAL_MODE={val_mode}  ({val_mode_label(val_mode)})")

    print("\n" + "━" * 70)
    print("LAYER: TRAIN")
    print("━" * 70)
    # ROC 统一延后绘制（mv p 过滤 + 可选合并 Clinical/Combined）
    res_train = run_analysis(data.train, "train", skip_roc=True)
    # Selected clinical = 手动 FORCE_MODEL，否则多因素 p 默认
    train_clin_feat = list(res_train["clin"].features)
    p_cut = getattr(cfg, "ROC_MV_P_THRESHOLD", 0.05)
    roc_clin_feats = clin_select.features_for_roc(res_train["clin"], p_cut=p_cut)
    if not roc_clin_feats and train_clin_feat:
        roc_clin_feats = list(train_clin_feat)
    src = getattr(res_train["clin"], "select_source", None) or ""
    print(f"  Train selected clinical ({src or 'none'}, for ROC/Combined/Test): {train_clin_feat}")

    # 训练公式在本层的绑定：radscore 计算已移到 pipeline_core（res_train 显式传参）
    apply_train_rad = partial(_apply_train_radscore, res_train=res_train)

    # 全队列 RadScore = train 公式应用（供 IDI / correlation / combined score）
    ctx = PipelineContext(
        input_file=input_file,
        data=data,
        res_all=res_all,
        res_train=res_train,
        res_test=None,
        external_layers=[],
        external_results=[],
        subgroup_results=subgroup_results,
        val_mode=val_mode,
        run_status=run_status,
        train_clin_feat=train_clin_feat,
        roc_clin_feats=roc_clin_feats,
    )

    phase_apply_radscore_all(ctx)

    # ── 内部 hold-out test（可能为空：当 EXTERNAL_TESTS 接管时）──
    phase_load_test(ctx)

    # ── 外部验证层（只加载；评估走锁死主模型，同亚组）──
    phase_load_external(ctx)

    merged_roc = partial(_merged_roc_models, roc_clin_feats=roc_clin_feats)

    # ── false_classification：打印宽表 + 写本次结果夹（与 Results*.html 同目录）──
    phase_false_classification(ctx)

    phase_combined_models(ctx, merged_roc, apply_train_rad)

    # ── 外验逐例错分（FALSE_CLASS_EXTERNAL）：追加 false_classification_ext 工作表 ──
    phase_false_classification_external(ctx)

    phase_correlation(ctx)

    # ── Kaplan–Meier（时间与 IPCW 共用；事件=状态列，空则当前结局）──
    phase_survival(ctx)

    # ── VIF / DAG / SHAP / Mediation（train）──
    phase_advanced(ctx)

    # 拼板（在 HTML 之前，保证 panel_*.png 可嵌入）
    phase_figure_panels(ctx)

    phase_summary(ctx)

    phase_reader_agreement(ctx)

    phase_assoc(ctx)

    phase_emit_results(ctx)


def _resolve_pairwise() -> list[tuple[str, str]]:
    pairs = _parse_pairwise(getattr(cfg, "PAIRWISE_GROUPS", None))
    if pairs:
        return pairs
    if not bool(getattr(cfg, "PAIRWISE_ALL", False)):
        return []
    keep = [str(x).strip() for x in (getattr(cfg, "GROUP_KEEP", None) or []) if str(x).strip()]
    if len(keep) >= 2:
        labels = keep
    else:
        return []
    out = []
    for i, a in enumerate(labels):
        for b in labels[i + 1 :]:
            out.append((a, b))
    return out


def _resolve_outcomes(outcome_arg: str | None) -> list[str] | None:
    """结局列表。优先 --outcome，否则 OUTCOME_COLS；再退到 GROUP_SOURCE_COL / GROUP_COL_KEYWORD。"""
    cols = [str(x).strip() for x in (getattr(cfg, "OUTCOME_COLS", None) or []) if str(x).strip()]
    if outcome_arg:
        items = [x.strip() for x in str(outcome_arg).split(",") if x.strip()]
        if not items:
            raise ValueError("--outcome 为空")
        return items
    if cols:
        return cols
    fallback = (
        str(getattr(cfg, "GROUP_SOURCE_COL", "") or "").strip()
        or str(getattr(cfg, "GROUP_COL_KEYWORD", "") or "").strip()
        or "Group"
    )
    if bool(getattr(cfg, "OUTCOME_OUT_SUBDIR", True)) and fallback:
        return [fallback]
    return None


def _declared_overlay_keys() -> set[str]:
    """Whitelist: DEFAULT_SETTINGS plus already-declared uppercase settings on cfg/S."""
    from modules.config.defaults import DEFAULT_SETTINGS
    from modules.config import settings as S
    keys = set(DEFAULT_SETTINGS)
    for obj in (cfg, S):
        for name in dir(obj):
            if not str(name).isidentifier() or str(name).startswith("_"):
                continue
            if not name.isupper():
                continue
            try:
                val = getattr(obj, name)
            except Exception:
                continue
            if callable(val):
                continue
            keys.add(name)
    return keys


def _apply_console_overlay() -> list[str]:
    """console.html / JSON 覆盖配置优先于 settings.py。

    Unknown keys are not setattr'd. They are returned and stored in
    `_overlay_unknown_keys` so `run_pipeline` can mark RunStatus INCOMPLETE.
    """
    # 仅当控制台显式设置环境变量时才覆盖；命令行默认只用 settings.py
    _overlay_unknown_keys.clear()
    path = os.environ.get("RAD_CONSOLE_OVERLAY") or ""
    if not path:
        return []
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"RAD_CONSOLE_OVERLAY points to a missing overlay file: {path}"
        )
    import json
    with open(path, encoding="utf-8") as f:
        obj = json.load(f)
    ov = obj.get("overlay") if isinstance(obj, dict) and isinstance(obj.get("overlay"), dict) else obj
    if not isinstance(ov, dict):
        return []
    from modules.config import settings as S
    known = _declared_overlay_keys()
    n = 0
    unknown: list[str] = []
    for k, v in ov.items():
        if not str(k).isidentifier() or str(k).startswith("_"):
            continue
        if k not in known:
            print(f"  ⚠ unknown overlay key {k!r} ignored (not a declared setting)")
            unknown.append(str(k))
            continue
        if k in ("DAG_EDGES", "DAG_MEDIATION_HIGHLIGHT") and isinstance(v, list):
            v = [tuple(x) if isinstance(x, list) else x for x in v]
        setattr(cfg, k, v)
        setattr(S, k, v)
        n += 1
    _overlay_unknown_keys[:] = unknown
    out_dir = getattr(cfg, "OUT_DIR", None)
    if out_dir:
        png = os.path.join(str(out_dir), "PNG")
        cfg.PNG_DIR = png
        S.PNG_DIR = png
    print(
        f"  ◆ Console overlay: {n} keys from {os.path.abspath(path)}"
        f"  (HTML/JSON 优先于 settings.py)",
        flush=True,
    )
    try:
        from modules.config.style import apply_fig_palette
        applied = apply_fig_palette(S)
        if applied:
            print(
                f"  ◆ Fig palette: {applied.get('palette')}  "
                f"main={applied.get('main')}  aux={applied.get('aux')}",
                flush=True,
            )
    except Exception as e:
        print(f"  ⚠ Fig palette skipped: {e}", flush=True)
    return unknown


def main(argv: list[str] | None = None) -> None:
    started_at = time.time()
    parser = argparse.ArgumentParser(description="Radiomics + Clinical Pipeline")
    parser.add_argument(
        "--input", type=str, default=None,
        help="Excel 数据文件路径（默认 settings.ini INPUT）",
    )
    parser.add_argument(
        "--outcome", type=str, default=None,
        help="结局列名；逗号分隔多个；仅当 config.OUTCOME_COLS 存在时使用",
    )
    parser.add_argument(
        "--log", type=str, default=None,
        help="运行日志路径（UTF-8 BOM，默认工程 ref/pipeline/pipeline_run.log）。"
             "空字符串禁用写文件",
    )
    parser.add_argument(
        "--no-log", action="store_true",
        help="不写日志文件（仅控制台）",
    )
    parser.add_argument(
        "--no-overlay", action="store_true",
        help="忽略 console.html 覆盖配置，只用 settings.py",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="只打印将执行的步骤与写出路径，不拟合、不写结果",
    )
    args = parser.parse_args(argv)
    if not args.no_overlay:
        _apply_console_overlay()

    if args.dry_run:
        from modules.utils import dry_run as _dry
        _dry.set_dry_run(True)
        cfg.DRY_RUN = True
        print("  ◆ pipeline --dry-run enabled", flush=True)
        if args.input:
            cfg.INPUT = args.input
        xlsx = args.input or getattr(cfg, "INPUT", "")
        outcomes = _resolve_outcomes(args.outcome)
        _dry.plan("pipeline", [
            f"cwd={os.getcwd()}",
            f"input={xlsx}",
            f"outcomes={outcomes or ['(default Group)']}",
            "load → table1 → radiomics/clinical → val → report (not executed)",
        ])
        return

    log_f = None
    if not args.no_log and args.log is None:
        args.log = _default_run_log_path()
    if not args.no_log and args.log:
        try:
            log_f = _attach_run_log(args.log)
        except Exception as e:
            _configure_stdio_utf8()
            print(f"  ⚠ 无法打开日志 {args.log!r}: {e}", flush=True)
    else:
        _configure_stdio_utf8()

    # C2: write modules provenance into run log / stdout (warn or block non-canonical).
    # N6: RuntimeError from RAD_MODULES_STRICT must propagate; only soft failures skip.
    try:
        from modules import __version__ as _mod_ver
        from modules.provenance import emit_to_stdout as _emit_prov

        _emit_prov(Path(__file__).resolve().parent, version=_mod_ver)
    except RuntimeError:
        raise
    except Exception as _prov_err:
        print(f"  modules provenance skipped: {_prov_err}", flush=True)

    code = 0
    try:
        if args.input:
            cfg.INPUT = args.input

        outcomes = _resolve_outcomes(args.outcome)

        def _run_pairs(pairs: list[tuple[str, str]], title: str) -> None:
            print("=" * 70)
            print(f"  {title}  |  n_pairs={len(pairs)}")
            print("=" * 70)
            for i, (pos, neg) in enumerate(pairs, 1):
                print(f"\n>>> [{i}/{len(pairs)}] {pos} vs {neg}")
                if hasattr(cfg, "set_pairwise"):
                    cfg.set_pairwise(pos, neg)
                else:
                    from modules.config.outcome import set_pairwise
                    set_pairwise(pos, neg)
                run_pipeline(input_file=args.input)
            print("\n" + "=" * 70)
            print("  ALL PAIRS COMPLETE")
            print("=" * 70)

        if outcomes is None:
            if _subgroup_eval_mode():
                run_pipeline(input_file=args.input)
                return
            pairs = _parse_pairwise(getattr(cfg, "PAIRWISE_GROUPS", None)) or _resolve_pairwise()
            if pairs:
                fallback = str(getattr(cfg, "GROUP_SOURCE_COL", "") or "").strip() or "Group"
                if hasattr(cfg, "set_outcome"):
                    cfg.set_outcome(fallback)
                _run_pairs(pairs, "PAIRWISE PIPELINE")
            else:
                run_pipeline(input_file=args.input)
            return

        if not hasattr(cfg, "set_outcome"):
            raise RuntimeError(
                "config.OUTCOME_COLS 已设置但缺少 set_outcome()；请检查 settings.py"
            )
        print("=" * 70)
        print(f"  MULTI-OUTCOME PIPELINE  |  n_outcomes={len(outcomes)}")
        print("=" * 70)
        clear_written_results_html()
        for i, outcome in enumerate(outcomes, 1):
            print(f"\n>>> [{i}/{len(outcomes)}] OUTCOME = {outcome}")
            cfg.set_outcome(outcome)
            if _subgroup_eval_mode():
                run_pipeline(input_file=args.input)
                continue
            pairs = _parse_pairwise(getattr(cfg, "PAIRWISE_GROUPS", None)) or _resolve_pairwise()
            if pairs:
                _run_pairs(pairs, f"PAIRWISE [{outcome}]")
            else:
                run_pipeline(input_file=args.input)
        print("\n" + "=" * 70)
        print("  ALL OUTCOMES COMPLETE")
        print("=" * 70)
        if len(outcomes) > 1:
            generate_multi_outcome_summary_html()
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    finally:
        # 运行回执：一次进程一份；失败路径也留档（status=failed）。
        # v0.2 门禁：回执缺必填字段 = 本次运行失败（模型内 exit code 置 1）。
        receipt.emit_run_receipt(
            started_at=started_at,
            finished_at=time.time(),
            failed=bool(code),
        )
        code = receipt.gate_exit_code(code)
        # 恢复 stdio 并关闭日志
        if log_f is not None:
            try:
                print(f"  ◆ Log saved: {os.path.abspath(args.log)}", flush=True)
            except Exception as e:
                sys.__stderr__.write(f"  ⚠ log saved banner: {e}\n")
            sys.stdout = sys.__stdout__
            sys.stderr = sys.__stderr__
            try:
                log_f.close()
            except Exception as e:
                sys.__stderr__.write(f"  ⚠ close pipeline log: {e}\n")
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
