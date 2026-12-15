# lab-ste — Lab-STE 规范示例检查与单文件 HTML 构建

Lab-STE 数据留在 MY-SKILLS 的 `05_manuscript/advanced/lab-ste/`
（`Lab-STE-SPEC.md`、`config.yaml`、`approved-en.tsv`、`term-lock-default.tsv`、
`CHANGELOG.md`、`lexicons/` 等）；本目录只放脚本。数据目录由环境变量
`SKILLS_ROOT`（或别名 `MY_SKILLS`）解析；未设置、或缺少脚本所需的文件时，
打印明确错误并以非零状态退出，不做路径猜测或回退。

## 跑法

```powershell
$env:SKILLS_ROOT = "<path to MY-SKILLS checkout>"
python -B tools/lab-ste/check_spec_examples.py
python -B tools/lab-ste/build_spec_html.py
```

## 脚本

| 脚本 | 作用 |
|---|---|
| `check_spec_examples.py` | 检查 `Lab-STE-SPEC.md` 中每个英文正例（`EN-*` / `AI-L01`）是否只用已批准词表、默认锁定表或示例假定的项目锁词；有失败即 exit 1 |
| `build_spec_html.py` | 从 `Lab-STE-SPEC.md`、`config.yaml`、`CHANGELOG.md` 构建单文件 `spec.html`（输出到解析到的 lab-ste 数据目录；无外部资源）；需 PyYAML（`pip install pyyaml`） |

`build_spec_html.py` 按 LF 写字节，不随平台转换行尾。
