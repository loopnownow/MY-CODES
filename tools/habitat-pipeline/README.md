# habitat-pipeline

**Not** part of the stats engine under `modules/` — keep here under `tools/habitat-pipeline/`.

## OR-CODES 目录

- `habitat_core/`, `entry/`, `tools/`, `external/` — OR-CODES code and docs.
- `README-or-codes.md` — original OR-CODES README (public-copy wrapper at the top; source-tree paths in the body).

The scripts read `HABITAT_CORE_ROOT` for the live path; set it to this directory when running. A missing or unset variable resolves to this group root.

## Layout
- `habitat_core/` — shared core for multi-sequence and delta pipelines
- `entry/` — shared launchers
- `tools/` — scripts and their READMEs
- `external/` — third-party pointers and notes (not vendored)

## 与 `modules/` 的边界
`pipeline.py` / `radiomics.py` exist under `modules/` but are a different package (stats console engine) — **do not merge into modules/**.
