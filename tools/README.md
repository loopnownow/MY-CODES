# MY-CODES\tools — 运维 / 加工脚本（全席位可执行层）

算法库是 `modules/`（验证 CLI 在 `modules/validation/`）；本层放**能直接跑的数据加工与写稿辅助脚本**。

| 目录 | 作用 | 入口 / 备注 |
|---|---|---|
| `clean-data/` | Excel 清洗主链（tidy 合并/拆分/校验、插补、随访补齐、`_selftest` 夹具） | `setup_cln_only.py`、`tidy_complete.py`；`_selftest/README.md` 说夹具怎么造 |
| `db-library/` | `_DataBase` 家族库建库 / 归档入库 / 散表归并 / 校验（`<family>\_db\<family>db`，`_share` 归档解入，三层去重 + sha256 台账） | `build_code_db.py`、`merge_tables.py`、`verify_db.py`；契约见 `{SKILLS}\…\db-library` |
| `db-library/`（`phi`） | 现行子工程工作簿补固定 `phi` 工作单（OOXML 直改；一行一个 `person`；从家族 `_PHI` 镜像身份列；默认 dry-run 只计数/哈希） | `add_phi_sheets.py --root <DataBase> --dry-run`；`--apply` 才写；`--json`/`--report-md` 仅计数与哈希 |
| `habitat-pipeline/` | Habitat 影像/表型流水线（多序列 + delta 双时点；`modules/` 之外，不与统计引擎合并） | `habitat_core/`、`entry/`、`tools/`、`external/` |
| `sync/` | 课题侧同步与巡检：`settings.ini` 对齐、多课题批量重跑、smoke | `sync_modules.py`、`batch_rerun_pipelines.py`、`smoke_test.py`、`project-shim/` |
| `preprocess-imaging/` | 影像预处理（`fmri/` 全 Python rs-fMRI 链、`t1vbm/` CAT12 XML 提取与测试） | `fmri/run_preprocess.py`、`fmri/run_post_analysis.py`、`t1vbm/cat12_xml_extract.py` |
| `fill-protocol/` | 伦理/方案模板的 Word 批量填充 | `docx_cell_replace.py`、`word_find_replace.py` |
| `lab-reference/` | 检验参考区间 / 扫描仪参数登记表的抽取与建表 | `*_extract.py` → `*_rows.py` → `*_build.py` |
| `write-paper/` | 稿件侧小工具（docx 抽文本、改稿证据汇总） | `docx_extract.py`、`diff_harvest.py` |
| `revise/` | 回修包打包 | `pack_docx.py` |
| `templates/` | 软编码 + dry-run 模板 | `soft_code_template.py` |
| `orchestrator/` | 00 层 QC 子检查：AI-tell 风格 linter（G-05） | `style_lint.py`；需 `SKILLS_ROOT`（读技能树的 `ban-terms.yaml`） |
| `office/` | Word 修订机制：`unpack` / `validate` / `pack` + `helpers/` + `validators/` + `schemas/`（Anthropic docx skill，Apache-2.0，见 `LICENSE.txt`、`NOTICE.txt`；schema 来源见 `schemas/LICENSE_NOTE.txt`） | `validate.py --original <pre-edit.docx> --author <executing-seat-name>` 是硬门；契约在 `{SKILLS}\06_review\base\track-changes\MODULE.md` |
| `verify-refs/` | 引用核验与 BibTeX：OpenAlex / PubMed / Scholar 检索、元数据抽取、格式化、核验、撤稿扫描 | `_common.py` + 8 个 CLI；上游 MIT 见 `LICENSE_NOTE.txt`；联网脚本过网络闸（见下节） |
| `lit-fulltext/` | OA 全文批量取回（Unpaywall / PMC / EuropePMC / OpenAlex / Crossref / arXiv） | `fetch.py`；付费墙只写 `manual_needed.txt`；`LICENSE_NOTE.txt` 记上游 |
| `manuscript-qc/` | 稿面 QC 检测器：改写保真（数字/引用不漂移）、句长多样性与 Introduction/Discussion 引用覆盖/配额 | `check_rewrite_fidelity.py`、`check_sentence_variety.py`、`check_citation_coverage.py`；离线、stdlib；`--json` 输出机器可读结果 |
| `checks/` | 投稿包上传件四查（非投稿用语、批注、修订与内部元数据、AI 使用一致性）+ 上传件文件名检查（首尾/重复空格、扩展名前空格、非 ASCII、临时/重复后缀）+ 稿件内部命名检查（ePIC/iPIC 等数据集短名、本地路径、文件扩展名、内部版本/clean 后缀） | `check_submission_hygiene.py <submission-folder> [--include GLOB] [--exclude GLOB] [--internal-terms TERMS] [--json]`；离线，需 `openpyxl` 与 `pypdf`（PDF 文本/批注）；逐文件 PASS/FAIL + 命中清单 + 文件名问题清单 + `internal_names_pass` |
| `checks/`（效应量） | 效应量措辞 report-only 扫描：含 odds ratio/OR 时列出 relative risk、risk ratio、RR、risk of、increased risk、风险百分比等命中供人工复核 | `check_effect_size_wording.py <file-or-folder> [--json]`；支持 docx/pdf/xlsx/md/txt；只报告、不改文件、发现命中仍 exit 0（输入错误 exit 2）；规则见 `{RULES}\projects\manuscript-docx.md` §M6 |
| `vocab-harvest/` | 语料措辞计数：重建 IMRAD 段落层、统计句首/句尾短语；另含 glossary 索引生成器 | `harvest_sections.py`、`harvest_write_phrases.py`、`sync_glossary_index.py`；需 `GLOSSARY_ROOT`（`<GROK_ROOT>\_DataBase\_glossary`，读 `banks\paras.jsonl`）与 `SKILLS_ROOT`（ban 词表），缺则 exit 1；`sync_glossary_index.py` 默认 dry-run，`--apply` 才写回 `index.csv` |
| `draw-flowchart/` | STROBE 流程图生成（type B expanded；`--json` + `--out`，n-audit 缺数即非零）。默认 A 走 `python -m modules.flowfigure.cli`。`draw_strobe_flow.py` 已退役 | `draw_strobe_flow_expanded.py`；项目常量留在课题 `ref/figure1_strobe.json` |
| `visualization/` | 技能树可视化编译器（registry / runtime-flow / gates / ARCHITECTURE → typed IR → HTML） | `gen_visualization.py`；需 `SKILLS_ROOT`/`MY_SKILLS`，输出用 `--out` 或 `MY_SKILLS_VIZ_OUT`；需 `pyyaml` |
| `lab-ste/` | Lab-STE 规范英文正例检查与单文件 `spec.html` 构建（数据在技能树 `05_manuscript/advanced/lab-ste/`） | `check_spec_examples.py`、`build_spec_html.py`；需 `SKILLS_ROOT`/`MY_SKILLS`，缺数据即非零退出；`build_spec_html.py` 需 `pyyaml` |
| `stats-analysis/` | 统计假设程序化检查（正态性 / 方差 / 离群点） | `assumption_checks.py`；离线、stdlib |
| `response-qc/` | 审稿回复包 QC：包一致性审计 + tone-polish 机械打磨 | `check_package_consistency.py`、`tone_polish_main.py`；MIT（AIPOCH）见 `LICENSE_NOTE.txt`；离线、stdlib |

以下工具组不是 fine-id 目录名；`MY-CODES` 内容归 Loopnow（02 默认编码席位），本表列使用方，避免被当成无主代码。fine-id 同名工具组由 registry `code` 字段登记。

| 工具组 | 使用方（fine-id / advanced / seat） |
|---|---|
| `habitat-pipeline/` | 02 `preprocess-imaging`（advanced delta-habitat） |
| `lab-reference/` | 02 `preprocess-imaging`（scanner registry）；06 `self-review`（lab-ref audit） |
| `lab-ste/` | 05 `vocab` local pack / advanced `lab-ste`（spec 示例检查与 HTML） |
| `manuscript-qc/` | 05 advanced `process`（去 AI 改写保真 / 句长多样性）；05/G-05 与 00 final QC（引用覆盖 / 配额） |
| `office/` | 06 `track-changes`（Word pack/unpack/validate）；05 `journal-format-compliance` 复用 |
| `orchestrator/` | 00 `gates.md`（G-05 style lint）；05 `style-qc` 复用 |
| `response-qc/` | 07 `tighten-response`（包一致性 / tone-polish） |
| `restore-from-summary/` | 02 advanced `restore-from-summary` |
| `sync/` | 02 课题运维（`settings.ini` 对齐 / 批量重跑 / smoke）与仓库维护（CODE-MANIFEST） |
| `templates/` | 02 advanced `coding`（软编码模板） |
| `visualization/` | 00 运行期 / 技能树可视化；契约在 02 advanced `visualization` |
| `vocab-harvest/` | 05 `vocab` local pack / advanced `vocab`（语料与 glossary 索引） |

## 网络闸（`verify-refs` / `lit-fulltext`）

这两个包会打 PubMed / OpenAlex / Crossref / Unpaywall / Retraction Watch，**默认拒绝运行**
（exit 1，stderr `network disabled`）。opt-in 两种：每次加 `--allow-network`，或整壳设
`SKILLS_ALLOW_NETWORK=1`。`format_bibtex.py`、`search_google_scholar.py` 不出网，无需开关。
`modules/tests/test_tools_lit_verify.py` 卡住这条闸（只在本地跑，不联网）。

## 路径与环境（软编码，无绝对盘符）

脚本不写死本机盘符（公开仓）。解析顺序：

| 变量 | 用途 | 未设时的解析 |
|---|---|---|
| `STATS_ROOT` | 本仓根（`modules/` 所在） | `Path(__file__).resolve().parents[2]`（脚本在 `tools/<tool>/`） |
| `GROK_ROOT` | 课题阶段根父目录 | `modules.console.paths.grok_root()` → `modules.config.paths.DEFAULT_GROK_ROOT`（C1 唯一文档例外） |
| `DEL_ROOT` | 临时/删除区 | `{DEL}`（`<lab_root>\.Del`；默认已设，可留） |
| `ZERAD_ROOT` / `ORAD_ROOT` | 单个阶段根（只扫该阶段） | 未设则扫 `GROK_ROOT` 下所有阶段目录 |

`tools/sync/project-shim/console.html`、`strobe.html` 里的示例路径同样写作 `%GROK_ROOT%\…`。

## 跑法（门）

```bash
python -B tools/sync/smoke_test.py          # ALL SMOKE OK
python -B -m pytest -q -p no:cacheprovider  # 仓测试（含 C1 公开路径策略）
```

## 纪律

- 患者数据、课题 `ref/settings.ini`、稿件一律不进本仓。
- 本层只放**能跑**的东西；怎么用、按什么规则写在 MY-SKILLS（`{SKILLS}\02_data-processing\` 等）。
- 新增/改动 `modules\` 前须先获同意（见 `{RULES}\workspace-layout.md`）。
