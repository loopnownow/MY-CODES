"""Head-motion QC: Jenkinson frame-wise displacement, report-only by default.

The chain reports mean FD, maximum FD and the fraction of frames above
0.25 mm.  It does not scrub frames and does not exclude subjects unless the
owner names exclusion for that round; then the agreed rule is applied by
:func:`exclusion_decision`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import MotionConfig

HEAD_RADIUS_MM = 50.0


@dataclass(frozen=True)
class MotionSummary:
    n_frames: int
    mean_fd: float
    max_fd: float
    fraction_over_threshold: float
    max_translation_mm: float
    max_rotation_deg: float
    threshold_mm: float

    def as_dict(self) -> dict[str, float | int]:
        return {
            "n_frames": self.n_frames,
            "mean_fd": self.mean_fd,
            "max_fd": self.max_fd,
            "fraction_over_threshold": self.fraction_over_threshold,
            "max_translation_mm": self.max_translation_mm,
            "max_rotation_deg": self.max_rotation_deg,
            "threshold_mm": self.threshold_mm,
        }


@dataclass(frozen=True)
class ExclusionDecision:
    exclude: bool
    reasons: tuple[str, ...]


def jenkinson_fd(
    translations_mm: np.ndarray,
    rotations_deg: np.ndarray,
    head_radius_mm: float = HEAD_RADIUS_MM,
) -> np.ndarray:
    """Frame-wise displacement with the Jenkinson formula (mm per frame)."""
    trans = np.asarray(translations_mm, dtype=float)
    rot = np.radians(np.asarray(rotations_deg, dtype=float))
    if trans.ndim != 2 or trans.shape[1] != 3:
        raise ValueError("translations_mm must have shape (n_frames, 3)")
    if rot.shape != trans.shape:
        raise ValueError("rotations_deg must have shape (n_frames, 3)")
    if trans.shape[0] < 2:
        return np.zeros(0, dtype=float)
    dtrans = np.diff(trans, axis=0)
    drot = np.diff(rot, axis=0) * head_radius_mm
    return np.sum(np.abs(dtrans) + np.abs(drot), axis=1)


def motion_summary(
    translations_mm: np.ndarray,
    rotations_deg: np.ndarray,
    *,
    threshold_mm: float = 0.25,
    head_radius_mm: float = HEAD_RADIUS_MM,
) -> MotionSummary:
    trans = np.asarray(translations_mm, dtype=float)
    rot = np.asarray(rotations_deg, dtype=float)
    fd = jenkinson_fd(trans, rot, head_radius_mm=head_radius_mm)
    fraction = float(np.mean(fd > threshold_mm)) if fd.size else 0.0
    return MotionSummary(
        n_frames=int(trans.shape[0]),
        mean_fd=float(np.mean(fd)) if fd.size else 0.0,
        max_fd=float(np.max(fd)) if fd.size else 0.0,
        fraction_over_threshold=fraction,
        max_translation_mm=float(np.max(np.abs(trans))) if trans.size else 0.0,
        max_rotation_deg=float(np.max(np.abs(rot))) if rot.size else 0.0,
        threshold_mm=float(threshold_mm),
    )


def exclusion_decision(
    summary: MotionSummary,
    *,
    report_only: bool = True,
    fd_threshold_mm: float = 0.25,
    frame_fraction: float = 0.20,
    translation_limit_mm: float = 3.0,
    rotation_limit_deg: float = 3.0,
    stricter: bool = False,
) -> ExclusionDecision:
    """Apply the named-exclusion rule, or report-only when not named.

    The stricter alternative (mean FD > 0.20 mm or >10% frames) exists only as
    an opt-in; it is never the default.
    """
    if report_only:
        return ExclusionDecision(False, ("report-only: no automatic exclusion or scrubbing",))
    if stricter:
        fd_threshold_mm = 0.20
        frame_fraction = 0.10
    reasons: list[str] = []
    if summary.mean_fd > fd_threshold_mm:
        reasons.append(f"mean FD {summary.mean_fd:.3f} mm > {fd_threshold_mm:g} mm")
    if summary.fraction_over_threshold > frame_fraction:
        reasons.append(
            f"{summary.fraction_over_threshold:.1%} frames > {summary.threshold_mm:g} mm "
            f"(limit {frame_fraction:.0%})"
        )
    if summary.max_translation_mm > translation_limit_mm:
        reasons.append(f"translation {summary.max_translation_mm:.2f} mm > {translation_limit_mm:g} mm")
    if summary.max_rotation_deg > rotation_limit_deg:
        reasons.append(f"rotation {summary.max_rotation_deg:.2f} deg > {rotation_limit_deg:g} deg")
    return ExclusionDecision(bool(reasons), tuple(reasons))


def decision_from_config(summary: MotionSummary, cfg: MotionConfig) -> ExclusionDecision:
    return exclusion_decision(
        summary,
        report_only=cfg.report_only,
        fd_threshold_mm=cfg.fd_threshold_mm,
        frame_fraction=cfg.fd_frame_fraction,
        translation_limit_mm=cfg.translation_limit_mm,
        rotation_limit_deg=cfg.rotation_limit_deg,
    )
