"""Head motion: Jenkinson FD, report-only default, named exclusion rule."""

from __future__ import annotations

import numpy as np
import pytest

from modules.imaging.config import MotionConfig
from modules.imaging.motion import (
    decision_from_config,
    exclusion_decision,
    jenkinson_fd,
    motion_summary,
)


def test_jenkinson_fd_for_one_translation_step() -> None:
    trans = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
    rot = np.zeros((3, 3))
    np.testing.assert_allclose(jenkinson_fd(trans, rot), [1.0, 0.0])


def test_jenkinson_fd_includes_rotation_arc() -> None:
    trans = np.zeros((2, 3))
    rot = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
    np.testing.assert_allclose(jenkinson_fd(trans, rot), [np.deg2rad(1.0) * 50.0])


def test_summary_reports_mean_max_and_fraction() -> None:
    trans = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
    rot = np.zeros((4, 3))
    summary = motion_summary(trans, rot)
    assert summary.n_frames == 4
    assert summary.mean_fd == pytest.approx(1.0 / 3.0)
    assert summary.max_fd == 1.0
    assert summary.fraction_over_threshold == pytest.approx(1.0 / 3.0)
    assert summary.max_translation_mm == 1.0


def test_default_is_report_only() -> None:
    trans = np.array([[0.0, 0.0, 0.0], [5.0, 0.0, 0.0]])
    summary = motion_summary(trans, np.zeros((2, 3)))
    decision = exclusion_decision(summary)
    assert decision.exclude is False
    assert "report-only" in decision.reasons[0]


def test_named_exclusion_applies_mean_fd_and_frame_fraction() -> None:
    trans = np.array([[0.3 * i, 0.0, 0.0] for i in range(6)])
    summary = motion_summary(trans, np.zeros((6, 3)))
    decision = exclusion_decision(summary, report_only=False)
    assert decision.exclude is True
    assert any("mean FD" in reason for reason in decision.reasons)
    assert any("frames >" in reason for reason in decision.reasons)


def test_named_exclusion_applies_translation_limit() -> None:
    trans = np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]])
    summary = motion_summary(trans, np.zeros((2, 3)))
    decision = exclusion_decision(summary, report_only=False)
    assert decision.exclude is True
    assert any("translation" in reason for reason in decision.reasons)


def test_stricter_option_is_opt_in() -> None:
    trans = np.array([[0.21 * i, 0.0, 0.0] for i in range(6)])
    summary = motion_summary(trans, np.zeros((6, 3)))
    assert exclusion_decision(summary, report_only=False).exclude is False
    stricter = exclusion_decision(summary, report_only=False, stricter=True)
    assert stricter.exclude is True
    assert any("mean FD" in reason for reason in stricter.reasons)


def test_decision_from_config() -> None:
    trans = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0]])
    summary = motion_summary(trans, np.zeros((2, 3)))
    assert decision_from_config(summary, MotionConfig()).exclude is False
    assert decision_from_config(summary, MotionConfig(report_only=False)).exclude is False
