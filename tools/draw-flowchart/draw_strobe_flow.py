# -*- coding: utf-8 -*-
"""Figure 1 — default type A study workflow (STROBE enrolment + analysis under the split).

兼容入口：``python draw_strobe_flow.py --json spec.json --out Figure1_flow.png``。
实际实现已收敛到 ``modules.flowfigure``（spec v2 / layout / render_mpl / cli）；
本脚本只做参数转发，只接受来源标记为 published-a 的 spec。
spec 带 analysis_under_training 时，在 Training Cohort 下继续竖排分析步骤，
并由 Test Cohort 引出标为 Validation 的箭头进入评估框（validation_arrow.route：
straight 默认直线；elbow 投稿老版直角，先向下再向左）。不带分析步骤时，
仍画停在 Training Cohort / Test Cohort 的旧入组版式。

版式：目标宽 16.0 cm、Arial 12 pt、PNG 300 dpi + 矢量 PDF；n-audit fail-closed。
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from modules.flowfigure import cli  # noqa: E402
from modules.flowfigure import spec as spec_mod  # noqa: E402
from modules.flowfigure.audit import AuditError  # noqa: E402

DESCRIPTION = (
    "Draw default type A Figure 1 (STROBE enrolment; analysis steps under Training "
    "and a Validation arrow from Test when the spec has them)"
)


def draw_strobe_flow(spec: dict, out_path, audit: bool = True) -> Path:
    """Programmatic entry（兼容）：只接受 published-a 来源标记，失败抛异常且不落盘。"""
    return cli.render_spec(
        spec, out_path, audit=audit, expected_layout=spec_mod.LAYOUT_PUBLISHED,
    )


def main(argv=None) -> int:
    """CLI：--json / --out / --no-audit；返回进程退出码。"""
    return cli.main(
        argv, expected_layout=spec_mod.LAYOUT_PUBLISHED, description=DESCRIPTION,
    )


__all__ = ["AuditError", "draw_strobe_flow", "main"]


if __name__ == "__main__":
    sys.exit(main())
