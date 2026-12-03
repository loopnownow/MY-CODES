#!/usr/bin/env python
"""Preprocessing entry point for the all-Python rs-fMRI chain.

Default mode is a dry run: it resolves the TR, validates the unified config and
prints the ordered plan.  ``--execute`` runs discard, slice timing, rigid
realignment, ANTsPy segmentation/coregistration/normalization, the T x 36
denoising regression and the 0.01-0.08 Hz filter.  ANTsPy is optional and must
be installed in the imaging environment; the entry refuses to pretend that a
MATLAB or CAT12 batch was executed.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import ensure_repo_root  # noqa: E402

ensure_repo_root()

from modules.imaging.config import ConfigError, dump_config, load_config  # noqa: E402
from modules.imaging.plan import build_plan  # noqa: E402
from modules.imaging.tr import TrError, resolve_tr  # noqa: E402


def _resolve(config, args):
    if args.dicom or args.ledger:
        resolution = resolve_tr(
            dicom_path=args.dicom,
            ledger_path=args.ledger,
            series_key=args.series_key,
            source=config.acquisition.tr_source,
        )
        acquisition = dataclasses.replace(config.acquisition, tr=resolution.tr)
        config = dataclasses.replace(config, acquisition=acquisition)
        return config, resolution
    return config, None


def _override_acquisition(config, args):
    changes = {}
    if args.tr is not None:
        changes["tr"] = args.tr
    if args.n_slices is not None:
        changes["n_slices"] = args.n_slices
    if not changes:
        return config
    return dataclasses.replace(config, acquisition=dataclasses.replace(config.acquisition, **changes))


def _print_plan(config, plan) -> None:
    print(f"study: {config.study_name}")
    print(f"raw_root: {config.raw_path}")
    print(f"output_root: {config.output_path}")
    print(f"TR: {config.acquisition.tr:g} s (discard {config.acquisition.discard_vol} volumes)")
    print(f"denoise: T x {config.denoise.regressor_count}; GSR={config.denoise.do_gsr}")
    print(
        "smoothing: preprocess=0 mm; metric maps="
        f"{config.smoothing.metric_fwhm_mm:g} mm; ROI matrices=0 mm"
    )
    print(f"voxel inference: {config.group_stats.voxel.label}")
    print(f"table inference: two-sample t; BH FDR per table q={config.group_stats.table.q:g}; Cohen's d")
    print("steps:")
    for i, step in enumerate(plan.steps, start=1):
        suffix = f" smooth={step.smoothing_mm:g}mm" if step.smoothing_mm else ""
        print(f"  {i:>2}. {step.name} [{step.stage}] uses={step.uses}{suffix}")
        if step.note:
            print(f"      {step.note}")


def _execute(config, args) -> int:
    from modules.imaging.ants_backend import AntsUnavailable
    from modules.imaging.preprocess import PreprocessError
    from modules.imaging.runner import run_python_pipeline

    missing = [name for name, value in (("--bold", args.bold), ("--t1", args.t1), ("--mni-template", args.mni_template)) if not value]
    if missing:
        print(f"error: --execute requires {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        result = run_python_pipeline(
            config,
            bold_path=args.bold,
            t1_path=args.t1,
            mni_template_path=args.mni_template,
            out_dir=args.out_dir or config.output_path,
        )
    except (AntsUnavailable, PreprocessError, OSError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    payload = {
        "out_dir": str(result.out_dir),
        "paths": {name: str(path) for name, path in result.paths.items()},
        "motion": result.motion,
        "exclusion": result.exclusion,
        "qc": result.qc,
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="unified JSON config")
    parser.add_argument("--dicom", help="DICOM file used to read TR")
    parser.add_argument("--ledger", help="series ledger beside the images")
    parser.add_argument("--series-key", help="series key in the ledger")
    parser.add_argument("--tr", type=float, help="explicit TR override (seconds); normally read from DICOM/ledger")
    parser.add_argument("--n-slices", type=int, help="explicit slice count override")
    parser.add_argument("--dump-config", help="write the resolved config here")
    parser.add_argument("--json", action="store_true", help="print plan and config as JSON")
    parser.add_argument("--execute", action="store_true", help="run the all-Python chain")
    parser.add_argument("--bold", help="4D BOLD NIfTI for --execute")
    parser.add_argument("--t1", help="T1 NIfTI for --execute")
    parser.add_argument("--mni-template", help="MNI template NIfTI for --execute")
    parser.add_argument("--out-dir", help="output directory for --execute (default: config output_root)")
    parser.add_argument("--resolve-tr", action="store_true", help="print only the TR resolution")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        config, resolution = _resolve(config, args)
        config = _override_acquisition(config, args)
        if args.resolve_tr:
            if resolution is None:
                if config.acquisition.tr is None:
                    print("TR is unresolved", file=sys.stderr)
                    return 2
                resolution = {
                    "tr": config.acquisition.tr,
                    "source": "config",
                    "detail": args.config,
                    "warnings": [],
                }
            print(json.dumps(dataclasses.asdict(resolution) if dataclasses.is_dataclass(resolution) else resolution, indent=2))
            return 0
        config.validate_for_run()
        plan = build_plan(config)
    except (ConfigError, TrError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.dump_config:
        dump_config(config, args.dump_config)
    if args.json:
        payload = {
            "config": config.to_dict(),
            "plan": [
                {
                    "name": step.name,
                    "stage": step.stage,
                    "uses": step.uses,
                    "applies_to": list(step.applies_to),
                    "smoothing_mm": step.smoothing_mm,
                    "note": step.note,
                }
                for step in plan.steps
            ],
            "tr_resolution": resolution,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        _print_plan(config, plan)
    if args.execute:
        return _execute(config, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
