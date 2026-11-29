# lab-align

只读化验列对齐：把各子库 `clin` 列对照 `_library\lab-ref-ranges` 的 canonical 与单位，做命名缺口、单位混装扫描和参考区间软检查。不写库、不写 `dict`、不改 `qc`、不并入 gates。

## Scripts

| 脚本 | 作用 |
|---|---|
| `align_build.py` | 列映射、命名缺口、已见表头单位 |
| `unit_mix_scan.py` | 单位混装扫描 |
| `range_soft_check.py` | 参考区间软检查（只报不改） |
| `make_deliverables.py` | 汇总交付表 |

在**工作目录**里按顺序跑（产物写当前工作目录，不要把一次盘点的 TSV 提交进本仓）。这样 `cd <work> && python -B <repo>/tools/db-library/lab-align/align_build.py` 与当初在批次目录就地跑的落点一致：

```text
python -B <repo>/tools/db-library/lab-align/align_build.py
python -B <repo>/tools/db-library/lab-align/unit_mix_scan.py
python -B <repo>/tools/db-library/lab-align/range_soft_check.py
python -B <repo>/tools/db-library/lab-align/make_deliverables.py
```

路径由 `lab_align_paths.py` 解析。默认复用 `db5t.paths.RAW`，并把参考区间席推导为 `<raw 的上一级>/_Docs/_library/lab-ref-ranges`。覆盖方式：

- `DB5T_RAW` 或 `LAB_ALIGN_DB_ROOT`：`_DataBase` 根
- `LAB_REF_RANGES` 或 `LAB_ALIGN_KB`：lab-ref-ranges 目录

差异走这些环境变量或以后的 CLI，不要平行复制脚本变体。单位回填禁止自动换算 D-dimer 的 DDU/FEU 与 HE4，见技能 `db-library` 的 `leaf-and-align.md`。
