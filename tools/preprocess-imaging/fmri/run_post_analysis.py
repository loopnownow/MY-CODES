#!/usr/bin/env python
"""Post-analysis entry point: ALFF/fALFF, ReHo, VMHC, DC, seed FC, ROI FC.

The data-use contract is explicit: ALFF/fALFF read the denoised, unfiltered
series; ReHo, VMHC, DC and connectivity read the filtered series.  Metric maps
are saved unsmoothed and then once with 6 mm FWHM; ROI matrices are never
smoothed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import ensure_repo_root  # noqa: E402

ensure_repo_root()

from modules.imaging import metrics, seeds, smoothing  # noqa: E402
from modules.imaging.config import ConfigError, load_config  # noqa: E402
from modules.imaging.report import render_qc_report, write_report  # noqa: E402

FILTERED_METRICS = {"reho", "vmhc", "dc", "seed_fc", "roi_fc"}
MAP_METRICS = ("alff", "falff", "reho", "vmhc", "dc")


def _load_nifti(path: str | Path):
    try:
        import nibabel as nib
    except ImportError as exc:
        raise RuntimeError("nibabel is required to read/write NIfTI files") from exc
    image = nib.load(str(path))
    return np.asanyarray(image.dataobj, dtype=float), np.asarray(image.affine, dtype=float), nib


def _save(nib, data: np.ndarray, affine: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    nib.save(nib.Nifti1Image(np.asarray(data, dtype=np.float32), affine), str(path))


def _select_metrics(raw: str) -> tuple[str, ...]:
    selected = tuple(item.strip().lower() for item in raw.split(",") if item.strip())
    allowed = set(MAP_METRICS) | {"seed_fc", "roi_fc"}
    unknown = sorted(set(selected) - allowed)
    if unknown:
        raise ValueError(f"unknown metric(s): {', '.join(unknown)}")
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--bold-unfiltered", help="denoised, unfiltered 4D series (ALFF/fALFF)")
    parser.add_argument("--bold-filtered", help="filtered 4D series (ReHo/VMHC/DC/connectivity)")
    parser.add_argument("--mask")
    parser.add_argument("--labels", help="integer ROI atlas for the ROI FC matrix")
    parser.add_argument("--out-dir")
    parser.add_argument("--metrics", default="alff,falff,reho,vmhc,dc,seed_fc")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        config.validate_for_run()
        selected = _select_metrics(args.metrics)
    except (ConfigError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    needs_unfiltered = bool({"alff", "falff"} & set(selected))
    needs_filtered = bool(FILTERED_METRICS & set(selected))
    if needs_unfiltered and not args.bold_unfiltered:
        print("error: ALFF/fALFF require --bold-unfiltered (denoised, unfiltered)", file=sys.stderr)
        return 2
    if needs_filtered and not args.bold_filtered:
        print("error: ReHo/VMHC/DC/connectivity require --bold-filtered", file=sys.stderr)
        return 2
    if "roi_fc" in selected and not args.labels:
        print("error: --labels is required for the ROI FC matrix", file=sys.stderr)
        return 2
    if not args.execute:
        print(f"study: {config.study_name}")
        print(f"TR: {config.acquisition.tr:g} s")
        print(f"metrics: {', '.join(selected)}")
        print(f"unfiltered input: {args.bold_unfiltered or '-'}")
        print(f"filtered input: {args.bold_filtered or '-'}")
        print(f"out-dir: {args.out_dir or '(none; dry run)'}")
        print(f"metric smoothing: {config.smoothing.metric_fwhm_mm:g} mm FWHM after computation")
        print(f"voxel inference: {config.group_stats.voxel.label}")
        print("status: dry run; pass --execute and --out-dir to write maps")
        return 0

    if not args.out_dir:
        print("error: --out-dir is required with --execute", file=sys.stderr)
        return 2
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    unfiltered = filtered = None
    affine = None
    nib = None
    if needs_unfiltered:
        unfiltered, affine, nib = _load_nifti(args.bold_unfiltered)
    if needs_filtered:
        filtered, affine_filtered, nib = _load_nifti(args.bold_filtered)
        affine = affine_filtered if affine is None else affine
        if unfiltered is not None and affine_filtered.shape != unfiltered.shape:
            print("error: unfiltered and filtered series must have the same shape", file=sys.stderr)
            return 2
    if affine is None:
        print("error: no input series loaded", file=sys.stderr)
        return 2

    mask = None
    if args.mask:
        mask, _, _ = _load_nifti(args.mask)
        mask = np.asarray(mask, dtype=bool)
    voxel_size = smoothing.voxel_sizes(affine)
    summary: dict[str, object] = {
        "study": config.study_name,
        "tr": config.acquisition.tr,
        "metrics": list(selected),
        "metric_fwhm_mm": config.smoothing.metric_fwhm_mm,
        "voxel_inference": config.group_stats.voxel.label,
        "table_inference": "two-sample t; BH FDR per table; Cohen's d",
        "maps": {},
        "seeds": [seed.name for seed in config.seeds.seeds],
    }
    maps: dict[str, np.ndarray] = {}
    try:
        if "alff" in selected or "falff" in selected:
            alff, falff = metrics.alff_falff(unfiltered, config.acquisition.tr, config.denoise.bandpass_hz)
            if "alff" in selected:
                maps["alff"] = alff
            if "falff" in selected:
                maps["falff"] = falff
        if "reho" in selected:
            maps["reho"] = metrics.reho(filtered, mask=mask, neighbourhood=config.analysis.reho_neighbourhood)
        if "vmhc" in selected:
            maps["vmhc"] = metrics.vmhc(filtered, mask=mask)
        if "dc" in selected:
            maps["dc"] = metrics.degree_centrality(
                filtered, mask=mask, r_threshold=config.analysis.dc_correlation_threshold
            )
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    for name, data in maps.items():
        _save(nib, data, affine, out / f"{name}.nii.gz")
        _save(
            nib,
            smoothing.smooth_maps(data, config.smoothing.metric_fwhm_mm, voxel_size),
            affine,
            out / f"{name}_smooth{config.smoothing.metric_fwhm_mm:g}mm.nii.gz",
        )
        summary["maps"][name] = {"path": str(out / f"{name}.nii.gz")}

    if "seed_fc" in selected:
        for seed in config.seeds.seeds:
            try:
                fc = seeds.seed_to_voxel_fc(filtered, affine, seed, mask=mask)
            except ValueError as exc:
                print(f"error: seed {seed.name}: {exc}", file=sys.stderr)
                return 2
            _save(nib, fc, affine, out / f"seed_{seed.name}.nii.gz")
            _save(
                nib,
                smoothing.smooth_maps(fc, config.smoothing.metric_fwhm_mm, voxel_size),
                affine,
                out / f"seed_{seed.name}_smooth{config.smoothing.metric_fwhm_mm:g}mm.nii.gz",
            )
            summary["maps"][f"seed_{seed.name}"] = {"path": str(out / f"seed_{seed.name}.nii.gz")}

    if "roi_fc" in selected:
        labels, _, _ = _load_nifti(args.labels)
        try:
            kept, matrix = seeds.roi_fc_matrix(filtered, labels)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        import pandas as pd

        frame = pd.DataFrame(matrix, index=kept, columns=kept)
        frame.to_csv(out / "roi_fc_matrix.csv")
        summary["roi_fc"] = {"path": str(out / "roi_fc_matrix.csv"), "n_rois": int(len(kept))}

    (out / "metrics_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_report(render_qc_report(summary, title=f"{config.study_name} post-analysis"), out / "post_analysis_report.html")
    print(json.dumps(summary, indent=2, ensure_ascii=False) if args.json else f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
