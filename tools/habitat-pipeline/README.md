# habitat-pipeline

**Not** part of the stats engine under `modules/` — keep here under `tools/habitat-pipeline/`.

## OR-CODES 目录

- `habitat_core/`, `entry/`, `tools/`, `external/` — OR-CODES code and docs.
- `README-or-codes.md` — original OR-CODES README (public-copy wrapper at the top; source-tree paths in the body).

The scripts read `HABITAT_CORE_ROOT` for the live path; set it to this directory when running. A missing or unset variable resolves to this group root.

Current work uses `habitat_core/`, `entry/`, and `tools/`. The `habitat_pipeline/`, `delta_habitat_pipeline/`, and `utility/` trees are kept for compatibility.

## Layout
- `habitat_pipeline/` — multi-sequence habitat pipeline (config, load, preproc, register, habitat, radiomics, test)
- `delta_habitat_pipeline/` — delta/timepoint habitat pipeline (paired timepoints)
  - 与 `habitat_pipeline/` 同名的 7 个模块（config/data_loader/habitat/pipeline/preprocessing/radiomics/registration）**暂不合并**；新改动只进 `habitat_pipeline/`，`delta_` 保留独立行为。
- `utility/` — helpers (ROI expand, matching, viz, LASSO helper, ROC line, log reader, validate_delta_habitat, …)

## 与 `modules/` 的边界
`pipeline.py` / `radiomics.py` exist under `modules/` but are a different package (stats console engine) — **do not merge into modules/**.
