# MY-CODES（可运行代码主库 / 02 席位脚本半）

2026-10-23 提升为**独立主库**；**2026-11-01 由 `stats-analysis` 更名为 `MY-CODES`**（GitHub 旧 URL 保留
redirect）。技能 fine-id `stats-analysis` 与别名 `{CODES}` / `STATS_ROOT` **不随仓名改**，两者已解耦。

## 三仓分工（2026-10-27 站立）

| 仓 | 放什么 | 不放什么 |
|---|---|---|
| **MY-RULES** | 站立运营政策：本机布局、交付落点、新建禁区、网络红线、技能库契约 | 专业技能正文、可运行代码 |
| **MY-SKILLS** | 专业技能（`NN_slug/base/` 能力正文 + `advanced/` 个人层 + `qc/` 门控标准），全部是 prose | 可运行的分析/清洗代码 |
| **MY-CODES**（本仓） | 可运行代码：`modules/` 算法库（含 `modules/validation/` 验证 CLI）+ `tools/` 脚本 | 任何 skill 正文、患者数据、课题配置 |

`MY-CODES` 是 **02_data-processing 席位的脚本半**：`MY-SKILLS/02_data-processing/` 说「怎么做、按什么规则」，
本仓是它真正跑的那部分。技能正文引用本仓的路径别名（`{CODES}` / `{code_modules}` / `{code_model_validation}`），
不 vendor 任何 `.py`。反方向同样成立：本仓不写 skill 规则，规则改动进 MY-SKILLS。

## 远端

`origin` = `https://github.com/loopnownow/MY-CODES.git`（**public**；旧名 `stats-analysis` 已 redirect）。
默认分支 `main`；推送 / fetch / 改可见性都属**联网动作**，须当轮点名才做。

- 公网可读：不要把本机绝对路径、未发表课题代号、具体分析变量名写进代码、用例或文档。
- `modules/console/console.override.json` / `console.port.json` 是**本机会话状态**（控制台每次保存重写），已 gitignore；键结构示例见 `modules/console/console.override.example.json`。

## 内容

| 目录 | 角色 |
|---|---|
| `modules/` | 可复用算法库：`config` / `console`（含 `strobe/` 页；控制台已拆为 `schema_ui` / `settings_layer` / `preview` / `dryrun` / `run` / `serve` + `http_impl` 零注入）/ `stats` / `imaging` / `flowfigure` / `utils` / `validation`（验证 CLI，**不进 wheel**） |
| `tools/` | 运维 / 加工脚本（`clean-data`（含 `impute_excel.py` / `mi_impute.py`）/ `sync` / `preprocess-imaging` / `fill-protocol` / `lab-reference` / `write-paper` / `revise` / `templates` / `orchestrator` / `office` / `verify-refs` / `lit-fulltext` / `manuscript-qc` / `vocab-harvest` / `response-qc` / `draw-flowchart` / `visualization` / `stats-analysis`）。索引与路径口径见 `tools/README.md`。2026-11-01 由资料库已退役旧树 `_code` 并入；`verify-refs` / `lit-fulltext`（P3-B）与 `manuscript-qc` / `vocab-harvest` / `response-qc`（P3-C）、`draw-flowchart` / `visualization` / `stats-analysis`（P3-A）同批从 MY-SKILLS 迁入。t2312u 吸收 OR-CODES 的独特代码与说明到 `tools/or-codes/`（见该夹 `INTAKE-t2312u.md`；不含第三方树与审计数据）。 |

运行时要求 **Python ≥ 3.10**（`pyproject.toml` `requires-python`）。标准库 `tomllib` 仅 3.11+；3.10 下测试依赖可选 `tomli`（`pip install -e ".[dev]"`）。

测试用 `pyproject.toml` 的 `[tool.pytest.ini_options]`（`testpaths = modules/tests`，`pythonpath = ["."]`），
仓根直接 `pytest` 即可，不另设 `pytest.ini`。

### 跑全量测试要装哪些 optional 组

六个 optional 组里，`dev` + `swap-stats` + `swap-refs` + `partial` 是**测试必需**（缺了不是跳过，而是 collect / 调用时直接 `ImportError`）；

```powershell
pip install -e ".[test]"    # 全量 pytest 的最小集合（等同 dev,swap-stats,swap-refs,partial）
```

| 组 | 内容 | 谁需要它 |
|---|---|---|
| `dev` | `pytest`、`ruff`、`pyyaml`（3.10 另需 `tomli`） | 测试框架本身 |
| `swap-stats` | `tableone`、`dcurves`、`lifelines` | 三个对拍 oracle：`modules/stats/table1_crosscheck.py`、`modules/tests/test_firth_dca_crosscheck.py`、`modules/tests/test_ipcw_lifelines_parity.py`（模块级 import，缺即 collect 失败）。`lifelines` **不进生产**：`curves_ipcw.py` 的删失 KM 保持自写（换库会丢「事件时间必须在删失表里」的严格查表守卫，且 1e-16 漂移会动 IPCW 数字） |
| `partial` | `pingouin` | `modules/stats/assoc.py` 的 `partial_corr`（函数内**懒导入**，缺库在调用处响亮报错，不静默回退）+ `modules/tests/test_partial_corr_pingouin_parity.py`（模块级 import，缺即 collect 失败） |
| `swap-refs` | `pyalex`、`habanero`、`arxiv`、`bibtexparser` | `modules/tests/test_tools_refs_snapshots.py` 走真实库的分支（脚本内**懒导入**，缺库在调用处响亮报错，不静默回退） |
| `mi-forest` | `miceforest`、`lightgbm<4.7` | **测试不需要**：只有 `method="miceforest"` 才用；`lightgbm<4.7` 是上游兼容 pin（miceforest 6.0.5 调 `Booster.__inner_predict(0)`，4.7 去掉了该参数，issue #104 未修） |
| `shap` | `shap` | **测试不需要**：`modules/stats/shap_analysis.py` 在函数内部懒导入，未装时 `DO_SHAP` 分支不启用 |

## 与 `_code` 的关系（该层 2026-11-01 整层退役）

```
<this-repo>/modules                         ← 运行时真源 + git（唯一）
_code                                       ← 2026-11-01 P4 退役（壳/索引移 {DEL}，台账 MOVED-_code.tsv）
```

- **本仓是运行时的唯一真源**：各课题 `ref/settings.ini` 的 `MODULES_DIR` 指向本仓 `modules/`。`MODULES_DIR` 不是目录时 console 与 `import modules` 直接报错，不回退。
- 改算法 → 直接改本仓 → `git commit`；需要远端时再 `git push`（须点名）。
- **不再有 `--promote` / 镜像同步**：旧 `sync_modules.py --promote` 已删除，`sync_modules.py --check` 也不再存在。

实验根目录用环境变量 `GROK_ROOT`（未设置时本机 lab 有冻结默认）；算法库根用 `STATS_ROOT` 或 `MODULES_DIR`。

## 校验

```bash
cd <this-repo>
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest -q -p no:cacheprovider
```

2026-11-14 实测基线：**723 passed / 2 skipped / 0 failed**（`pytest modules/tests`，本机 66 秒；statsmodels / sklearn 的告警不算失败）。
装齐 optional 组后本机实测 37–45 秒跑完；数字基线另由 `test/run_golden.py` 端到端对拍（FAIL 0 / WARN 0）。

版本号只有两个位置：`modules/__init__.py` 的 `__version__`（运行时，课题看到的就是它）与
`pyproject.toml` 的 `version`（打包元数据）。两者必须相同，`modules/tests/test_version_consistency.py` 会卡住。
技能正文（MY-SKILLS）不复写版本号以外的细节，只引用同一个数字。

## 纪律

- 本仓只放代码与测试，**不放**患者数据、`ref/settings.ini`、项目稿。
- `__pycache__` / `*.pyc` / `*.egg-info` 由 `.gitignore` 挡住，不要提交。
- 公网仓：示例课题名用 `demo_study`；路径用相对路径或 `GROK_ROOT` / `STATS_ROOT` / `PROJECT_ROOT` / `RAD_MODULES`。
- **Public-path policy (C1)**：README、代码注释、测试夹具优先写 env / 相对路径 / 示例名；不要把本机绝对盘符（如 lab drive under `MyProjects`，旧名 `0Grok`）散落到公开路径。唯一文档化的 lab 例外是 `modules.config.paths.DEFAULT_GROK_ROOT`（`GROK_ROOT` 未设时的冻结回退；`modules.console.paths` 只做 re-export）。Lab 拓扑与 `{CODES}` / `{code_modules}` 以 `{RULES}\paths.yaml` 为 SSOT，本仓不另起一套。
  - 算法库默认值**不在模板里写死**：`modules/console/project.html` 只留 `__MODULES_DEFAULT__` 占位，`serve` 时由 `http_impl.py` 注入 `json.dumps(str(MODULES_ROOT))`（同一范式已在用的 `__CONSOLE_TOKEN__`）；因此换机器不用改文件。`console.override.example.json` 同样只放空模板。
  - 守卫：`modules/tests/test_public_path_policy.py` 的 `LAB_ABS` **同时**盖住单反斜杠与转义成两个反斜杠两种写法（旧版只认单反斜杠，JSON/JS 里转义过的路径因此一直漏网），并起服务实测 `/project.html` 已被注入。除 `ALLOW_FILES`（`paths.py` 的 lab 回退）外，另有 `LOCAL_STATE_FILES` 例外：`console.override.json` / `console.port.json` / `console.projects.json` 是 console 运行时自己写的**本机会话态**，已被 `.gitignore` 忽略，不属于仓库内容。
